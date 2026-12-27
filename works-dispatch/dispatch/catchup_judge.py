"""自分の番の PR の場所に開いている会話を見て、その PR をどう扱うかを決める（Judge）。受け持つのは、送り直してよい時・開き直さない時・触らない時の決まり。
決めるだけで、会話も場所も動かさない（開く・送る・止めるのは catchups.py）。catchups.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import typing

import catchup_depts
import catchup_sent
from kit import filex
import deptattrs
import ghx
import gitx
from nodes import fresh, role, sessions
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Iterable, Mapping, Sequence
    from plantypes import OpenItem, OpenWord, SessionRow
    from porttypes import PrActivity, Term
    from rounds import Round


def _pane_at(h: Term, path: str) -> PaneId | None:
    """作業フォルダがちょうど path で、herdr が Claude Code の会話を見ているペインの ID（無ければ None）。読めなければ HerdrError。"""
    return next((p["pane_id"] for p in h.panes()
                 if p.get("agent") == chat.AGENT and filex.same(p.get("cwd") or "", path)), None)


class Judge:
    """PR の番号ごとの判定。judge が 1 件ずつ、次のどれか 1 つに書く（どれにも無い PR は開く）。
    - quiet: 会話が開いておらず、前に送った後に動きが無いので開き直さない。
    - in_dept: 作業の部署の作業場なので開かない。
    - verdicts: 会話が開いていて、そのままにする訳（結末の語）。
    - refresh: 部署の会話を止めて新しく立て直す PR → sessions の行。
    - direct: --then で、開いている手すきの会話に立て直さずに打つ PR → (ペイン, sessions の行)。
    ほかに、/catchup だけを送る PR（catchup_only）。rnd は入口の 1 回（rounds.Round）、places は {ブランチ: 場所}、sess は開いている会話
    （sessions.collect）、notes は報告の頭に足す行の並び（呼んだ側と同じ list に足す）。"""

    def __init__(self, rnd: Round, places: Mapping[str, str], sess: Sequence[SessionRow], notes: list[str]) -> None:
        self.rnd, self.places, self.sess, self.notes = rnd, places, sess, notes
        self.acts: dict[int, PrActivity] = {}   # 読んだ PR の動き（ghx.activity）の控え
        self.catchup_only: set[int] = set()
        self.quiet: set[int] = set()
        self.in_dept: set[int] = set()
        self.verdicts: dict[int, OpenWord] = {}
        self.refresh: dict[int, SessionRow] = {}
        self.direct: dict[int, tuple[PaneId, SessionRow]] = {}
        self.open_keys = sessions.open_keys(sess)
        self.named = bool(rnd.a.pr)   # --pr で名指した PR は、会話が開いていても手すきでローカルの作業が無ければ立て直して /catchup を打つ（タスク 2d6839）

    def judge(self, my_prs: Sequence[OpenItem]) -> None:
        """自分の番の PR を 1 件ずつ決める。--issue の回は会話の判定をしない。"""
        self._find_catchup_only(my_prs)
        # PR の部署の会話が開いている PR: 自分以外の動きが前に送った時より後に有れば、部署の会話を止めて新しく立て直す
        for p in (my_prs if self.rnd.a.issue is None else []):
            self._judge(p)

    def _find_catchup_only(self, my_prs: Iterable[OpenItem]) -> None:
        # 自分の PR（whose-turn の role が implementer）でレビュアーの付いていない物は、一覧でも名指しでも、開くが /catchup だけ送る（2 ターン目の文は
        # レビューの進め方なので送らない）。role は PR に必ず在る（.get で読まない。欠けた物を「自分の PR でない」と読むと、黙って 2 ターン目まで送る）
        self.acts, self.catchup_only = {}, set()
        for p in my_prs:
            if p.get("kind", "pr") == "pr" and p["role"] == "implementer":
                try:
                    self.acts[p["number"]] = self.rnd.ports.activity(self.rnd.repo, p["number"])
                except ghx.GhError as e:
                    self.notes.append(f"#{p['number']}: {e}（レビュアーの有無が分からないので、レビュアーの居る PR として扱う）")
                if p["number"] in self.acts and fresh.own_unreviewed(p, self.acts[p["number"]]):
                    self.catchup_only.add(p["number"])

    def attrs(self, path: str | None) -> deptattrs.Attrs:
        """場所の属性（場所が無ければ空。読めなければ空として読み、訳を notes に足す）。"""
        if not path:
            return deptattrs.NONE
        try:
            return self.rnd.ports.attrs(path)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"{path}: 属性を読めない（{e}）。前に送った控えが無いものとして読む")
            return deptattrs.NONE

    def _judge(self, p: OpenItem) -> None:
        """PR 1 件の場所の会話を見て、判定を quiet・in_dept・verdicts・direct・refresh のどれかに書く（どれにも書かなければ開く）。"""
        path = self.places.get(p["head"] or "")
        attrs = self.attrs(path)
        inside = catchup_depts.sessions_at(self.sess, path) if path else []
        if attrs.role and not role.is_pr(attrs):
            # 作業の部署の作業場（一覧の回は前で外す）。会話が居ても居なくても、部署の場所で PR の部署を立てず、部署の会話も止めない
            # （部署は --clean・--retire が畳む）
            self.in_dept.add(p["number"])
            return
        if not path or not inside:
            self._judge_unopened(p, attrs)
            return
        if not attrs.role or catchup_depts.not_own([s["session_id"] for s in inside], attrs):
            # PR の部署の会話でない会話（前の版が開いた役の無い会話・持ち主が自分で開いた会話）。止めてよいかを決められないので、
            # 触らずに名指す（閉じれば、次の回に部署で開く）
            self.verdicts[p["number"]] = "not_department"
            return
        if self.rnd.a.open_only:
            # 開くだけの回は、開いている会話を終えて立て直さない（割り振り〔assign.plan〕が already_open にする）
            self.notes.append(f"#{p['number']}: 会話がもう開いているので、--open-only は会話に触らずに残した")
            return
        if self.rnd.a.then:
            self._judge_then(p, path, inside)
            return
        self._judge_refresh(p, path, attrs, inside)

    def _judge_unopened(self, p: OpenItem, attrs: deptattrs.Attrs) -> None:
        # 会話が開いていない PR: 前に送った後に動きが無ければ、開き直さない（回答待ちの PR を、持ち主が会話を閉じただけで
        # もう一度レビューしない。持ち主 2026-10-15）。--pr で名指したときは開く
        if self.named:
            return
        rec = catchup_sent.sent_of(attrs)
        if rec["at"] is None or (self.rnd.repo.repo, p["head"]) in self.open_keys:
            return
        if p.get("owed_threads"):
            # 返していない人のスレッドが残る PR は、相手が動いていなくても開く（持ち主 2026-11-02。返さずに閉じると次の回でまた開く）
            self.notes.append(f"#{p['number']}: 返していない人のスレッドが {p['owed_threads']} 本あるので、前に送った後に相手の動きが無くても開く")
            return
        try:
            act = self.acts.get(p["number"]) or self.rnd.ports.activity(self.rnd.repo, p["number"])
        except ghx.GhError as e:
            self.notes.append(f"#{p['number']}: {e}（前に送った後の動きが分からないので開く）")
            return
        if fresh.quiet_since_sent(rec, act):
            self.quiet.add(p["number"])

    def _judge_then(self, p: OpenItem, path: str, inside: Sequence[SessionRow]) -> None:
        # --then は、開いている会話を立て直さずにその会話へ打つ（前のレビューの報告が会話に残る。タスク 96bf89）。ローカルの作業が有っても
        # 会話を終えないので止めない。手すきかと入力フィールドの打ちかけの字は、1 本ずつ打つ直前にも見る（turn.in_order）
        if inside[0].get("status") != "idle":
            self.verdicts[p["number"]] = "busy"
            return
        try:
            pane = _pane_at(self.rnd.ports.term, path)
            why = f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話には打たない）"
        except term.Error as e:
            pane, why = None, f"{term.NAME} のペインを読めない（{e}）"
        if not pane:
            self.verdicts[p["number"]] = "send_failed"
            self.notes.append(f"#{p['number']}: --then のコマンドを打たなかった（{why}）")
            return
        self.direct[p["number"]] = (pane, inside[0])

    def _judge_refresh(self, p: OpenItem, path: str, attrs: deptattrs.Attrs, inside: Sequence[SessionRow]) -> None:
        """部署の会話が 1 つ開いている PR を、送り直す（refresh）か、そのままにする訳（verdicts）に決める（fresh.decide）。"""
        rec = catchup_sent.sent_of(attrs)
        if rec["open_only"] and not self.named:
            # --open-only で開いた会話（持ち主が手で打つ前提）。印が残る間は、相手の新しい返事が有っても /catchup を送り直さない
            # （相手の動きは読まない。読めなくても送らないことは同じ）
            self.verdicts[p["number"]] = catchup_sent.OPEN_ONLY
            return
        try:
            # 名指しの PR は相手の動きを見ずに決める（fresh.decide の named）ので読まない
            act = None if self.named else self.acts.get(p["number"]) or self.rnd.ports.activity(self.rnd.repo, p["number"])
        except ghx.GhError as e:
            self.notes.append(f"#{p['number']}: {e}（送り直さない）")
            self.verdicts[p["number"]] = "unread_news"
            return
        head = p["head"]
        assert head is not None   # 場所はブランチで引くので、場所の在る PR はブランチを持つ
        local = catchup_sent.local_work(self.rnd.ports, path, head, rec)
        v = fresh.decide(inside[0], act, fresh.Sent(rec["at"], rec["head"]),
                         fresh.Local(self.rnd.ports.is_clean(path), local), named=self.named)
        if v == "refresh":
            self.refresh[p["number"]] = inside[0]
        else:
            self.verdicts[p["number"]] = v
