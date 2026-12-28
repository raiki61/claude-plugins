"""新しい部署を立てて頼む段（`--ask` の宛先の部署が無いとき）。部署の名前とブランチを決め、作業場を用意して会話を起動する処理（deptstart._task）に渡し、届いたかをログに書く。
立っている部署への順番待ち（askqueue.py）と、--ask の段の並び（askflow.py の `_Asking`）は持たない。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。`NewDept` は `askflow._Asking` の
段の一部で、`_Asking` が継ぐ（`self` の値〔a・ports・cwd・company・role・boss・notes ほか〕は `_Asking` の段が決めた物を読む）。
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import functools
import io
import sys
import typing

from kit import filex
import config
import deptattrs
import gitx
import queues
import rounds
import startrows
import wakequeue
from nodes import deliver, provision, role

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import taskclaim
    from asktypes import GoalRule, Marks, StartDept, Target
    from gittypes import Git
    from companytypes import Company
    from taskcore.viewtypes import LogRow, RowParty
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Asked:
    """--ask の答え。code は終了の値。タスクが宛先に届いた（送った・積んだ・同じ中身が動いている）なら、id はそのタスク番号、to は宛先
    {"company", "name", "role"}。届かなければどちらも None。"""
    code: int
    id: AskId | None = None
    to: RowParty | None = None


def asked_name(target: Target, ask_id: AskId) -> str:
    """頼まれたときだけ立てる受け持ちへのタスク（deliver_target.find_target が asked を付けた宛先）で立てる部署の名前。受け持ちの名前か、
    lifetime = "per-ask" ならタスクごとの部署の名前（role.per_ask_name）。"""
    return role.per_ask_name(target["asked"], ask_id) if target.get("per_ask") else target["asked"]


def own_branch(cwd: str, branch: str, source: str, g: Git = gitx) -> bool:
    """頼んだ会話の居る場所（cwd）が、同じリポジトリのブランチの作業場（linked worktree）で、そのブランチ（branch）を開いているか。"""
    common, theirs = g.common_dir(cwd), g.common_dir(source)
    if not common or not theirs or not filex.same(common, theirs):
        return False
    return g.is_main_worktree(cwd) is False and g.branch(cwd) == branch


def why_not(said: str) -> str | None:
    """部署を立てる道（deptstart._task）が画面に書いた物から、立たなかった訳の 1 行（ログの detail）。止めた行が有ればその最後、
    無ければ箇条（「- 」で始まる行）でない行を「；」でつないだ物（起動に失敗した訳は要約の行より前の行に在る）。何も書いていなければ None。"""
    lines = [x.strip() for x in said.splitlines() if x.strip()]
    told = [x for x in lines if not x.startswith("- ")]
    return next((x for x in reversed(lines) if x.startswith("止めた")), None) or ("；".join(told) or None)


class NewDept:
    """`--ask` の宛先の役の部署が無いときの段（`to_new` から）。`askflow._Asking` が継ぐ。"""

    # 継いだ `_Asking` の段が決めて、ここの段が読む値
    a: argparse.Namespace
    ports: Ports
    cwd: str
    task: StartDept
    goal: GoalRule | None
    body: str
    title: str | None
    cfg: config.Config | None
    notes: list[str]
    target: Target
    company: Company
    role: str | None
    own: list[str]
    required: list[str]
    ask_id: AskId
    inbox: InboxDir
    name: str | None
    boss: Marks
    links: LogRow
    origin: RowParty

    def reached(self, code: int, task_id: AskId, name: str | None) -> Asked:
        """タスク task_id が、宛先の会社の部署 name に届いた答え。"""
        return Asked(code, task_id, {"company": self.company["name"], "name": name, "role": self.role})

    def to_new(self) -> Asked:
        """宛先の役の部署が無い: タスクごとに新しい部署を立て、最初の文でタスクを渡す。答えは Asked。"""
        # 宛先の役の部署が無い: タスクごとに新しい部署を立てる（会社の形の設計 4.10 の 2。ブランチの名前は頼む側が渡す）
        if self.target.get("asked"):
            self._name_asked()
        rc = self._check_new()
        if rc is not None:
            return Asked(rc)
        if self.a.dry_run:
            print("\n".join(self.notes + [f"頼む先: {self.company['name']} に部署 {self.a.task}（役 {self.role}、ブランチ {self.a.branch}）を立て、最初の文で頼む"
                                          + (f"（部署だけの値: {'、'.join(self.own)}）" if self.own else ""),
                                          f"- 受信箱: {self.inbox}",
                                          "- 書く属性: " + "、".join(f"company.{k}={v}" for k, v in self.boss.items() if v)]))
            return Asked(0)
        return self._start_new()

    def _name_asked(self) -> None:
        """頼まれたときだけ立てる受け持ちへのタスク: 部署の名前とブランチを決めて a に入れる。"""
        # 頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask）: 部署の名前は受け持ちの名前、ブランチはタスク番号から作る
        # （--task・--branch を渡さなくてよい）。部署は畳む部署で立ち（deptstart._task が role.lifetime_at を見る）、結果報告してメインブランチに
        # 入れたら --done で畳まれる。per-ask の受け持ちは、タスクごとに「<受け持ち>：<タスク番号の終わり 6 字>」の部署を立てる（並べて進む）
        # 既定のブランチ名は、在るブランチと ref の名前でぶつかれば次の候補にする（ブランチ work の在るリポジトリでは work/ask-… を
        # 作れない。my_notes のタスク e77306）
        a, target, ask_id = self.a, self.target, self.ask_id
        branch = a.branch
        if not branch:
            first, names = gitx.ASK_BRANCHES[0].format(ask_id[-6:]), self.ports.git.branch_names(self.company["root"])
            branch = gitx.ask_branch(ask_id[-6:], names)
            if branch != first:
                self.notes.append(f"既定のブランチ名 {first} は在るブランチ {gitx.clash(names, first)} とぶつかるので、{branch} にする")
        a = self.a = argparse.Namespace(**{**vars(a), "task": asked_name(target, ask_id), "branch": branch})
        self.notes.append(f"{target["asked"]} は " + ("per-ask の受け持ち（タスクごとに別の部署で受ける）" if target.get("per_ask")
                                                          else "until-idle の受け持ち（頼まれたときに立て、手が空いたら畳む）")
                          + f"なので、部署 {a.task}（ブランチ {a.branch}）を立てる")

    def _check_new(self) -> int | None:
        """新しく立てる部署の名前・ブランチ・dispatch の設定を確かめ、repo を決める。頼んだ会話の居るブランチには立てない。"""
        a, notes, company = self.a, self.notes, self.company
        if not (a.task and a.task.strip() and a.branch):
            print("\n".join(notes + [f"止めた: {company['name']} に役「{self.role}」の always の部署が無いので新しく立てる。"
                                     "部署の名前を --task <名前>、ブランチを --branch <ブランチ> で渡す"]))
            return 2
        if self.cfg is None:
            print("\n".join(notes + ["止めた: 部署を立てるには、読める dispatch の設定が要る（アカウントと使用率の上限を読む。"
                                     "ファイルが無ければ既定で動くが、在って読めない物は直す）"]))
            return 2
        self.repo = config.repo_at(self.cfg, company["root"], self.ports.origin)
        if own_branch(self.cwd, a.branch, self.repo.source, self.ports.git):
            # 部署はブランチの作業場で起動するので、頼んだ会話の居るブランチには立たない。前は立てる道が「会話がもう開いている」で
            # 何もせず、ログに訳の無い failed を残し、会話は道を持ち主に問い直した（3d3ccc）
            print("\n".join(notes + [f"止めた: ブランチ {a.branch} は、このタスクを打った会話の居る作業場 {self.cwd} が開いている。部署は"
                                     "ブランチの作業場で起動するので、同じブランチには立てない。この会話がそのブランチの作業場に居るので、"
                                     "部署を立てずにこの会話で進める（別の仕事なら別の --branch で頼む）"]))
            return 2
        return None

    def _start_new(self) -> Asked:
        """タスクを取り（taskclaim）、本文を受信箱に置いて部署を立て（task）、届いたかをログに書く。答えは Asked。"""
        # 同じタスクに会話を 2 本立てない（taskclaim。my_notes のタスク f0e56a）: 立てる前に、立てる部署（clone とブランチ）がタスクを取る。
        # 頼み直し（--take --ask）のタスクはログに在るので、ほかの部署が生きた lease を持てば止める。新しい番号はまだログに無いので、
        # 立てた後に取る
        import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
        a, ports, ask_id, company = self.a, self.ports, self.ask_id, self.company
        book = taskclaim.Book([deliver.inbox_at(company["root"], ports.git), self.inbox, deptattrs.Attrs.of(self.boss).boss_inbox], ports.git, ports.env)
        claimed = taskclaim.take(ask_id, self.repo.source, a.branch, book)
        if isinstance(claimed, taskclaim.Held):
            print("\n".join(self.notes + [f"止めた: {claimed.why}"]))
            return Asked(1)
        path = deliver.put(self.inbox, f"{ask_id}-ask.md", self.body)
        with wakequeue.in_hand(self.inbox, ask_id):   # 頼み直し（--take --ask）では、順番待ちの件を手元に持つ側がもう持っている
            begun = self._log_begin(path)
            rc, said = self._run_task(path)
            place, status = self._log_new(begun, rc, said)
        self._settle_claim(status, place, claimed, book)
        print("\n".join(self.notes + [f"タスク {ask_id} → {company['name']}/{a.task}（新しく立てた部署）  {status}", f"- 本文: {path}"]
                        + (["- タスクはこの部署が持っているので、頼み直さない。上の訳（確認の画面など）は、この部署のペインで片付ける"]
                           if status == "sent" and rc != 0 else [])))
        return self.reached(rc, ask_id, a.task) if status == "sent" else Asked(rc or 1)

    def _run_task(self, path: str) -> tuple[int, io.StringIO]:
        """部署を立てる道（task）を、画面に書いた物を拾いながら走らせる。(終了の値, 拾った物の StringIO)。"""
        ns = argparse.Namespace(**{**vars(self.a), "brief": path, "role": self.role})
        said = io.StringIO()
        assert self.cfg is not None   # _check_new が、設定を読めたときだけ通す
        try:
            with contextlib.redirect_stdout(said):
                rc = self.task(rounds.Round(ns, self.cfg, self.repo, self.ports), extra_attrs=self.boss,
                               tail=functools.partial(deliver.tail, self.required), refreshed=True)
        finally:
            sys.stdout.write(said.getvalue())   # 立てる道が誤りで抜けても、そこまでに書いた物を捨てない
        return rc, said

    def _log_begin(self, path: str) -> LogRow:
        """部署を立ててタスクを渡し始める印（startrows の「する」の行）をログに書いて返す。この後のどこで処理が落ちても、--due が見つけて結末を書く。"""
        a = self.a
        held = getattr(a, "hand", None)   # 頼み直し（--take --ask）なら、件の在った順番待ちの会社のログにも書く（その会社の待ち受けが見る）
        return startrows.begin({
            "id": self.ask_id, "at": self.ports.now(), **self.links, "from": self.origin,
            "to": {"company": self.company["name"], "name": a.task, "role": self.role, "branch": a.branch, "path": None, "pane": None},
            "file": path, "title": self.title}, self.repo.source,
            [self.inbox, deptattrs.Attrs.of(self.boss).boss_inbox, wakequeue.inbox_of(held.item) if held else None])

    def _log_new(self, begun: LogRow, rc: int, said: io.StringIO) -> tuple[str | None, typing.Literal["sent", "failed"]]:
        """立てた部署の作業場を引き、届いたか（sent か failed）を決めてタスクの行（begun の「した」の行）と goal_link をログに書く。(作業場のパス, 届いたかの語)。"""
        ports, ask_id = self.ports, self.ask_id
        place = startrows.place_of(ports.git, self.repo.source, self.a.branch)
        attrs = ports.attrs(place) if place else deptattrs.NONE
        # 届いたか（sent）は、部署の属性 company.ask がこのタスクかだけで決める。立てる道が、届いたときだけ残す（deptstart の start）。終了の値
        # rc では決めない: 起動が確認の画面で止まった部署は、rc は 1 でもタスクを持ち、人が答えれば始める。会話の id が無いまま届いたとき
        # （確認で止まったなど）と届かなかったときは、立てる道の訳を detail に残す
        status: typing.Literal["sent", "failed"] = "sent" if attrs.ask == ask_id else "failed"
        startrows.end(begun, {"at": ports.now(), "status": status, "to": {"path": place},
                              "detail": None if status == "sent" and attrs.session else (why_not(said.getvalue()) or f"rc={rc}")})
        queues.log_goal_link(self.goal, ask_id, self.name, ports)
        return place, status

    def _settle_claim(self, status: typing.Literal["sent", "failed"], place: str | None, claimed: taskclaim.Claimed, book: taskclaim.Book) -> None:
        """タスクの取り（claimed。台帳 book で taskclaim.take が返した物）の後始末: 届けば取り（まだなら今取る）を部署（作業場 place）の属性に書き、届かなければ放す。"""
        import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
        ports = self.ports
        if status == "sent" and not isinstance(claimed, taskclaim.Taken):
            claimed = taskclaim.take(self.ask_id, self.repo.source, self.a.branch, book)
            if isinstance(claimed, taskclaim.Held):   # 番号を知る者がほかに無いので起きないはず。起きたら訳を出す（立てた部署は止めない）
                self.notes.append(f"注記: {claimed.why}")
        if not isinstance(claimed, taskclaim.Taken):
            return
        if status == "sent" and place:
            try:
                provision.mark(place, self.repo.source, {taskclaim.ATTR: claimed.stamp}, ports.git)
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"タスクの取り（claim）を部署の属性に書けなかった（{e}）。期限〔{taskclaim.TTL // 60} 分〕を延ばせない")
        else:
            self.notes += [f"注記: {x}" for x in [taskclaim.release(claimed.stamp, book)] if x]
