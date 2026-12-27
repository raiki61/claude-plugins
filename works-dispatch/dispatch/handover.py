#!/usr/bin/env python3
"""引き継ぎの流れ（入口の dispatch.py --handover <前の名前>）。同じ会社の部署か窓口（前の部署）の受け持ちを、今いる部署（後継）へ移す。

後継の場所の会話が、そのターンの中で打つ（後継の待ち受けが動いていない間に、読んだ所を決める）。前の部署は待ち受けを止めておく
（会話を止めるか、ターンの途中にする）。--dry-run は何も書かずに、移す物と止める訳を出す。

移す物と、移さずに残す物:
- 宛先: 前の名前（と前の部署の former-names）を後継の company.former-names に足す。会社の名前だけの宛先と会社の形の desk も、
  後継の company.inherited の desk（本社の窓口を継いだ）か前の名前で後継へ届く（deliver_target.find_target）。前の場所の company.* は全部消す。
- 未読の知らせ: 前の部署の待ち受けが読んだ所からログの終わりまでの、前の宛先宛ての知らせを、後継の宛先宛てに写し直す。後継の待ち受けは、
  前の宛先宛ての知らせを、移した時のログの終わり（since）より後の物だけ拾う（wake.watch の since）。重ねず、取りこぼさない。
- 順番待ち: 前の部署の順番待ちの件を、後継の役の ask_check を通してから後継の順番待ちへ移す（通らない件が 1 つでも在れば移さずに止める）。
- 保留にしたタスク（--wait --park）: 後継の company.parked へ移す。答えは後継が --deliver --for <タスク番号> で返す。
- タスク番号・タスクの親子（cause・forwarded の行）・依頼元の属性: 替えない。結果報告の返し先は、依頼元が前の部署で、移すより前に頼んだ物なら、
  依頼元の受信箱のログの handover の行で後継へ読み替える（delivers.deliver_summary）。担当者の検査（役の holders）と結果報告の検査も、読み替えた後の
  依頼元で見る。読み替えた先がこの部署自身なら送らずに閉じる（status self）。
- 前の部署が結果報告していないタスクを持つ間は止める（そのタスクは前の部署の会話が結果報告で閉じる。打ち直しの続きでも、前の場所の属性が残っていれば見る）。
- 移す物（読んだ所と順番待ち）は錠を取る前に読み、錠の中で読み直して替わっていれば止める。続きで、始めた後に積まれた順番待ちの件も
  後継の役の ask_check を通す。後継に読んだ所が無ければ、移した時のログの終わりを書く（写した行を取りこぼさない）。

途中で落ちたら、同じコマンドを打ち直すと、ログの started で done の無い handover の行から、残りの手順を続ける（どの手順も 2 度打って同じ。
書く手順は handoversteps.py が持つ）。
"""

from __future__ import annotations

import contextlib
import os
import typing

import config
from kit import filex
import deptattrs
import gitx
from ports import term
import delivers
import roster
import reorg
from handoversteps import Begun, Company, Heir, Prev, Steps, unread
import shaperole
import windows
import wakemark
import wakenames
from taskcore import logrow
from nodes import deliver, handover as ho, tree, wake

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Sequence
    from delivertypes import Parked
    from taskcore.viewtypes import LogRow
    from wiring import Ports
    import companytypes
    from wakequeue import Found


def _plan_names(prev: Prev, heir_name: str, names: Iterable[str]) -> list[str]:
    """移す物の一覧のうち、宛先と前の場所の行。"""
    return [f"- 移す宛先: {'、'.join(names)} → {heir_name}（後継の company.former-names に足す）",
            f"- 前の場所 {prev.path} の company.* を全部消す" + ("（本社の窓口を解く）" if prev.head else "")]


def _plan_items(copies: Sequence[LogRow], since: int, queue: Sequence[Found], parked: Sequence[Parked]) -> list[str]:
    """移す物の一覧のうち、1 件ずつ移す物の行（未読の知らせ copies・順番待ち queue・保留のタスク parked）。since は後継が前の宛先宛てを拾い
    始めるログの位置。"""
    return [f"- 写し直す未読の知らせ: {len(copies)} 件（後継はログの {since} バイトより後の、前の宛先宛ての知らせを拾う）",
            f"- 移す順番待ち: {'、'.join(q['id'] for q in queue) or 'なし'}",
            f"- 移す保留のタスク: {'、'.join(p['id'] for p in parked) or 'なし'}"]


def _plan_returns(old: str, children: Sequence[str], owed: Sequence[str], mine: Sequence[str]) -> list[str]:
    """移す物の一覧のうち、動かさずに返し先だけが後継へ替わるタスクの行。"""
    out = []
    if children:
        out.append(f"- 依頼元が {old} の部署（結果報告の返し先を後継に読み替える）: " + "、".join(children))
    if owed:
        out.append(f"- {old} が回して、まだ --for で返していないタスク（後継が --deliver --for <タスク番号> で返す）: " + "、".join(owed))
    if mine:
        out.append(f"- この部署が持つタスクのうち依頼元が {old} の物（結果報告すると依頼元が自分になり、送らずに閉じる）: " + "、".join(mine))
    return out


def _owed(records: Sequence[LogRow], old: str, prev_path: str | None) -> list[str]:
    """前の部署が --forward で回し、まだ --for で返していないタスク（回した元の番号）の並び。"""
    back = {r.get("for") for r in records if r.get("kind") == "deliver" and r.get("for") and r.get("status") != "failed"}
    out: list[str] = []
    for r in records:
        sender, task = logrow.party_of(r.get("from")), r.get("id")
        if r.get("kind") == "forwarded" and task and (sender.get("name") == old
                                                      or prev_path is not None and filex.same(sender.get("place") or "-", prev_path)) \
                and not {task, r.get("child")} & back:
            out.append(task)
    return list(dict.fromkeys(out))


def _children(companies: Iterable[companytypes.Company], old: str, inbox: str) -> list[str]:
    """依頼元が前の部署で、まだ結果報告していない部署（どの会社でも）の「会社/名前（タスク番号）」の並び。"""
    return [f"{c['name']}/{d['attrs'].name or d['branch']}（{d['attrs'].ask}）" for c in companies for d in c["departments"]
            if wake.pending(d["attrs"]) and d["attrs"].boss == old
            and filex.same(d["attrs"].boss_inbox or "-", inbox)]


def _find_prev(ports: Ports, source: str, old: str, here: str) -> tuple[list[Prev], list[Prev]]:
    """同じ会社の場所のうち、今の名前が old の物（Prev）の並びと、old を前の名前に持つほかの場所の並び。"""
    hits: list[Prev] = []
    former: list[Prev] = []
    for w in ports.git.listed_worktrees(source):
        if filex.same(w["path"], here):
            continue
        got = ports.attrs(w["path"])
        if not got.role:
            continue
        one = Prev(old, w["path"], ports.git.git_dir(w["path"]), got, ports.git.is_main_worktree(w["path"]) is True)
        if got.name == old:
            hits.append(one)
        elif old in gitx.former_names(got) or old in gitx.inherited_names(got):
            former.append(one)
    return hits, former


def _line_end(log: str, pos: int | None) -> int:
    """ログの、書き終わった最後の行の終わり（バイト）。待ち受けが読む切れ目に使うので、書きかけの行の途中を指さない。"""
    if not os.path.isfile(log):
        return 0
    start = pos if pos is not None and pos <= os.path.getsize(log) else 0
    return filex.read_jsonl(log, start).pos


def _own_pane(ports: Ports, here: str, sid: str | None) -> str | None:
    try:
        listed = ports.term.panes()
    except term.Error:
        return None
    return windows.own_pane(here, sid, listed) if sid else None


def handover(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--handover <前の名前>。終了の値（2 は使い方の誤りか、移せない訳がある）。"""
    run = _Handover(a, ports, cwd)
    for stage in (run.check_here, run.find_prev, run.check_prev, run.read_plan, run.show_plan, run.move_locked):
        done = stage()
        if done is not None:
            return done
    return run.finish()


class _Handover:
    """handover の 1 回の状態（後継の場所と属性・前の部署・移す物・出す行）と、その段。段は、続けるなら None、止めるなら終了の値を返す。
    notes は shaperole.shape_role が返した list で、段は同じ list に足す。"""

    def __init__(self, a: argparse.Namespace, ports: Ports, cwd: str) -> None:
        self.a, self.ports, self.cwd = a, ports, cwd

    def check_here(self) -> int | None:
        """前の名前と、打った場所が後継の部署かを確かめ、後継の場所・受信箱・会社の名前・ログの行を読む。"""
        a, ports, cwd = self.a, self.ports, self.cwd
        self.old = old = (a.handover or "").strip()
        self.attrs = attrs = ports.attrs(cwd)
        common = ports.git.common_dir(cwd)
        if not old:
            print("止めた: --handover に前の部署か窓口の名前を渡す")
            return 2
        if not attrs.role or not attrs.name or not common:
            print(f"止めた: {cwd} は部署でない（git の設定 company.role と company.name が無い）。引き継ぎは後継の部署の場所から打つ")
            return 2
        if old == attrs.name:
            print(f"止めた: {old} はこの部署の今の名前。--handover には移す元（前の部署か窓口）の名前を渡す")
            return 2
        source = gitx.root_of(common)
        self.here = ports.git.toplevel(cwd) or cwd
        place = ports.git.git_dir(self.here)
        if not place:
            print(_no_git_dir(self.here))
            return 2
        self.place, self.name, self.role = place, attrs.name, attrs.role
        inbox = deliver.inbox_of(common)
        self.settings = settings = config.folder_of(a.config, os.environ)
        self.company = Company(tree.company_name(source, tree.read_info(source, settings, ports.git)), source, inbox)
        self.records = deliver.records(inbox) if os.path.isdir(inbox) else []
        return None

    def find_prev(self) -> int | None:
        """前の部署を決める。続き（ログの started で done の無い handover の行）ならその行から、初めてなら同じ会社の場所から探す。"""
        old, place, company = self.old, self.place, self.company.name
        row = ho.unfinished(self.records, old, place)
        if row:
            src = logrow.party_of(row.get("from"))
            self.prev = Prev(old, src.get("path"), src.get("place"), deptattrs.Attrs.of(src.get("attrs") or {}), src.get("head"))
            self.begun: Begun | None = Begun.of(row)
            return None
        hits, former = _find_prev(self.ports, self.company.root, old, self.here)
        if not hits:
            done = [r for r in ho.rows_of(self.records) if r.get("status") == ho.DONE and logrow.party_of(r.get("from")).get("name") == old
                    and filex.same(logrow.party_of(r.get("to")).get("place") or "-", place)]
            if done:
                print(f"{old} はもうこの部署へ移してある（引き継ぎ {done[-1]['id']}）。移す物は無い")
                return 0
            print(f"止めた: 会社 {company} に今の名前が {old} の部署も窓口も無い（--tree で名前を見る）")
            return 2
        if len(hits) > 1:
            print(f"止めた: 会社 {company} に名前 {old} の場所が 2 つ以上ある（{'、'.join(str(h.path) for h in hits)}）。"
                  "片方の名前を --reorg で替えてから打つ")
            return 2
        if former:
            print(f"止めた: {old} を前の名前に持つほかの場所が在る（{'、'.join(str(f.path) for f in former)}）。移すと、{old} 宛ての"
                  "タスクが 1 つに決まらない")
            return 2
        self.prev, self.begun = hits[0], None
        return None

    def check_prev(self) -> int | None:
        """前の宛先と後継の宛先を決め、属性の読めない所と移せない訳（_blockers）が無いかを見る。"""
        begun, prev, attrs = self.begun, self.prev, self.attrs
        if not begun and not prev.place:
            print(_no_git_dir(prev.path))
            return 2
        self.names = begun.names if begun else wakenames.addresses(self.company.name, prev.attrs, gitx.former_names(prev.attrs))
        try:
            self.parked_prev = deliver.parked_of(prev.attrs, strict=True)
            deliver.parked_of(attrs, strict=True)
            gitx.former_names(attrs, strict=True)
        except gitx.AttrError as e:
            print(f"止めた: {e}")
            return 2
        why = _blockers(self.company.inbox, prev, self.place, self.ports.attrs(prev.path) if begun and prev.path else prev.attrs)
        if why:
            print("\n".join(why))
            return 2
        return None

    def read_plan(self) -> int | None:
        """後継の役で順番待ちを通し、読んだ所と写す未読の知らせを読み、移す物の行（plan）を作る。"""
        ports, old, prev, attrs, company, inbox = self.ports, self.old, self.prev, self.attrs, self.company, self.company.inbox
        the_role, notes = shaperole.shape_role(company.root, self.settings, self.role, ports.git)
        self.notes = notes
        self.queue = queue = prev.queued(inbox)
        bad = delivers.gate_queued(queue, the_role, f"{company.name}/{attrs.name}", company.root, ports)
        if bad:
            print("\n".join(notes + ["止めた: 前の部署の順番待ちに、後継の役が受けないタスクが在る（移さない）"] + [f"  {x}" for x in bad]
                            + ["- その件を前の部署か依頼元が中止するか、後継の役の ask_check が受ける形にしてから打ち直す"]))
            return 2
        self.heir = Heir(self.name, self.here, self.place, wakenames.address(company.name, self.name), the_role)
        self.pos = pos = prev.read_pos(inbox)
        self.end = end = _line_end(company.log, pos)
        copies = unread(company.log, end if pos is None else pos, end, self.names)
        try:
            survey = roster.survey(self.a.config, ports)
            companies = survey.companies
            self.notes += survey.notes
        except term.Error as e:
            companies = []
            self.notes.append(f"{term.NAME} を読めないので、依頼元が {old} の部署の一覧は出さない（{e}）")
        held = wake.pending(attrs)
        self.plan = (_plan_names(prev, self.name, self.names) + _plan_items(copies, end, queue, self.parked_prev)
                     + _plan_returns(old, _children(companies, old, inbox), _owed(self.records, old, prev.path),
                                     [held] if held and attrs.boss == old else []))
        return None

    def show_plan(self) -> int | None:
        """--dry-run なら移す物を出して 0。"""
        if self.a.dry_run:
            print("\n".join(self.notes + [f"{self.old} を {self.attrs.name} へ移す（空打ち。何も書かない）:"] + self.plan
                            + ([f"- 続き: 引き継ぎ {self.begun.id} の残りの手順を続ける"] if self.begun else [])))
            return 0
        return None

    def move_locked(self) -> int | None:
        """後継と前の部署の錠を取り、錠の中で読み直してから、始めの行を書いて手順（handoversteps.Steps.carry_out）を回し、done の行を書く。"""
        inbox, place = self.company.inbox, self.place
        with contextlib.ExitStack() as stack:
            for p in sorted({p for p in (place, self.prev.place) if p is not None}, key=wakenames.key):
                stack.enter_context(wakemark.ask_lock(inbox, p))
            why = self._recheck()
            if why:
                print("\n".join(why))
                return 2
            self.begun = begun = self.begun or self._log_started()
            try:
                self.out, ok = Steps(self.ports, self.company, begun, self.prev, self.heir).carry_out(self.parked_prev)
            except (gitx.GitError, OSError) as e:
                print("\n".join(self.notes + [f"止めた: 引き継ぎ {begun.id} の途中で書けなかった（{e}）。訳を直して同じコマンドを打ち直すと、残りの手順を"
                                              "続ける（完了した手順は 2 度しない）"]))
                return 1
            if not ok:
                print("\n".join(self.notes + self.out))
                return 2
            deliver.log(inbox, {"id": begun.id, "kind": ho.KIND, "at": self.ports.now(), "status": ho.DONE, "from": {"name": self.old},
                                "to": {"name": self.attrs.name, "place": place}})
        return None

    def _recheck(self) -> list[str]:
        """錠の中で、移せない訳を読み直す（前の場所の今の属性・今の保留・錠の前に読んだ所と順番待ち）。止める訳の並び（空なら移せる）。"""
        inbox, prev, old = self.company.inbox, self.prev, self.old
        live = self.ports.attrs(prev.path) if prev.path else deptattrs.NONE
        why = _blockers(inbox, prev, self.place, live)
        if live and live.name != old:
            why.append(f"止めた: 前の場所 {prev.path} に、今は別の名前 {live.name or '-'} が付いている（引き継ぎを始めた後に --desk か"
                       " --reorg で名付けた）。その名前の部署か窓口を畳まずに残すなら、その場所の属性を --reorg で戻してから打ち直す")
        if live:
            try:
                self.parked_prev = deliver.parked_of(live, strict=True)   # 錠の中の今の保留（読んでから足した物も移す）
            except gitx.AttrError as e:
                why.append(f"止めた: {e}")
        if not self.begun and not why:
            # 錠を取る前に読んだ所と順番待ちが、錠の中でも同じか（その間に前の待ち受けが読み進めるか、タスクが積まれたら、
            # 写す知らせと ask_check を通した順番待ちが替わる）
            if prev.read_pos(inbox) != self.pos or [q["id"] for q in prev.queued(inbox)] != [q["id"] for q in self.queue]:
                why = ["止めた: 移す物を読んだ後に、前の部署の待ち受けがログを読み進めたか、順番待ちにタスクが積まれた。前の待ち受けを止めて"
                       "から打ち直す（--dry-run で移す物を読み直す）"]
        return why

    def _log_started(self) -> Begun:
        """初めての引き継ぎ: 引き継ぎの番号を決め、ログに started の行を書く。始めた引き継ぎ（Begun）。"""
        ports, prev, attrs = self.ports, self.prev, self.attrs
        begun = Begun(deliver.new_id(ports.now()), self.names, self.pos, self.end, [q["id"] for q in self.queue])
        sid = attrs.session
        assert prev.place is not None   # 初めての引き継ぎでは、check_prev が前の場所の git ディレクトリが読めることを確かめた
        deliver.log(self.company.inbox, {
            "id": begun.id, "kind": ho.KIND, "at": ports.now(), "status": ho.STARTED,
            "from": {"name": self.old, "former": gitx.former_names(prev.attrs), "names": begun.names, "role": prev.attrs.role,
                     "session": prev.attrs.session, "account": prev.attrs.account, "path": prev.path, "place": prev.place,
                     "head": prev.head, "attrs": prev.attrs.raw(), "pos": begun.pos, "end": begun.end},
            "to": {"name": attrs.name, "role": attrs.role, "session": sid, "account": attrs.account,
                   "pane": _own_pane(ports, self.here, sid), "path": self.here, "place": self.place},
            "queue": begun.queue, "parked": [p["id"] for p in self.parked_prev]})
        return begun

    def finish(self) -> int:
        """錠を放した後に、後継と前の場所の属性をそろえ直し（reorg._resync）、移した物を出す。0。"""
        a, ports, prev, notes = self.a, self.ports, self.prev, self.notes
        out = self.out
        assert self.begun is not None   # move_locked が始めたか、続きの行から読んだ
        out += reorg._resync(a, ports, self.here, notes) + (reorg._resync(a, ports, prev.path, notes) if prev.path else [])
        print("\n".join(notes + [f"{self.old} を {self.attrs.name} へ移した（引き継ぎ {self.begun.id}）:"] + self.plan + out))
        return 0


def _no_git_dir(path: str | None) -> str:
    """場所 path の git ディレクトリを読めないので止める言葉。順番待ちと読んだ所の置き場は git ディレクトリで決まるので、読めないまま移すと、前の
    部署の順番待ちと未読の知らせを残したまま、前の場所の属性を消してしまう。"""
    return (f"止めた: {path} の git ディレクトリを読めないので、順番待ちと未読の知らせの置き場が決まらない（この回は何も移していない）。そこで "
            "git rev-parse --git-dir が通るようにしてから打ち直す")


def _blockers(inbox: str, prev: Prev, place: str | None, prev_attrs: deptattrs.Attrs) -> list[str]:
    """移せない訳の並び（空なら移せる）。prev_attrs は前の場所の今の属性（続きで、もう消してあれば空）。"""
    out = []
    if prev.place and wakemark.watching(inbox, prev.place):
        out.append(f"止めた: 前の部署（{prev.path}）の待ち受けが動いている。前の会話を止める（/exit）か、その会話のターンの途中にしてから打つ"
                   "（待ち受けが知らせを読み進めると、移す未読の知らせが決まらない）")
    if place and wakemark.watching(inbox, place):
        out.append("止めた: この部署の待ち受けが動いている。この部署の会話のターンの中で打つ（ターンの外の別の処理から打つと、待ち受けが"
                   "読み進めて、前の宛先宛ての知らせを取りこぼす）")
    held = wake.pending(prev_attrs)
    if held:
        out.append(f"止めた: 前の部署が受けたタスク（タスク番号 {held}）をまだ結果報告していない。前の部署の会話が結果報告で閉じるか、--wait <訳> --park で"
                   "保留にしてから打つ")
    return out
