"""部署が受けているタスクの属性（company.ask・delivered・waiting・parked と依頼元）と順番待ちの件を、受信箱のログに合わせる所。

ログが正本で、属性と順番待ちはその写し（docs/ledger.md の「正本を先に書き、写しは作り直す」）。タスクの状態を変える道は、属性を直に
書かない: 出来事の行をログに書いてから（record・take_out）、写しをログから作り直す（rebuild・receive）。行を書いた後に処理が落ちても、会話の始まりと
ターンの終わりの待ち受けか --due が同じ rebuild を回して揃える。落ちた後だけに通る直しの道は無い。

属性だけが持つ物（会話の id・区切りの印・--move の印など。ログから作れない）はここで触らない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import typing

import deptattrs
import gitx
from kit import filex
from kit.outcome import Refused
import startrows
import wakemark
import wakequeue
from nodes import deliver, provision
from taskcore import ledger, states

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from asktypes import Marks
    from gittypes import Git
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from taskcore.viewtypes import LogRow


LATER = "印は、会話の始まりとターンの終わりに待ち受けがログから書き直す（手で書かない）"   # 行は書けたのに写しを書けなかったときに添える文


class MarksBehind(gitx.GitError):
    """出来事の行はログに書けたが、写しの属性を書けなかった（Receiver.record）。行も書けなかった失敗と、打った会話に出す文を分けるための型。"""


def take_out(item: wakequeue.Found, row: LogRow, inboxes: Iterable[InboxDir | None], then: Callable[[wakequeue.Found], object] = lambda now: None) -> wakequeue.Found | None:
    """順番待ちの件 item を、出来事 row（渡した・取った・中止した）で順番待ちから出す: 件を手元に取り、row を inboxes のログに書き、写し（受けた部署の属性など）を
    then で作り、件を消す。行を書いてから落ちた件と、then が書けなかった件は順番待ちに戻り、次に順番待ちを見る者が同じ事をやり直すか捨てる
    （receive）。出した件を返す。ほかが先に取っていれば、何も書かずに None。"""
    with wakequeue.hold(item) as held:
        if held is None:
            return None
        deliver.log_each(inboxes, row)
        then(held.item)
        held.handed()
    return held.item


@dataclasses.dataclass(frozen=True)
class Receiver:
    """タスクを受ける部署か窓口の場所: 作業場 cwd・元の clone root・会社の受信箱 inbox・git の口。属性を書き換える口（record・rebuild・receive）は、この場所の
    タスクの錠（lock）を持って呼ぶ。"""

    cwd: str
    root: str
    inbox: InboxDir
    git: Git

    @classmethod
    def at(cls, cwd: str, git: Git) -> Receiver | None:
        """場所 cwd の物。git の場所でなければ None。"""
        common = git.common_dir(cwd)
        return cls(cwd, gitx.root_of(common), deliver.inbox_of(common), git) if common else None

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """この場所のタスクの錠（wakemark.ask_lock）を持つ。同じ処理の中で 2 度取らない（待ち合う）。"""
        with wakemark.ask_lock(self.inbox, self.git.git_dir(self.cwd)):
            yield

    def attrs(self) -> deptattrs.Attrs:
        return deptattrs.Attrs.of(self.git.worktree_attrs(self.cwd))

    def record(self, row: LogRow, also: Iterable[InboxDir | None] = ()) -> None:
        """受けているタスクの出来事 row（回した・回答待ちにした）を、会社のログと、在る受信箱 also のログに書いてから、属性を合わせる。
        行を書けなければ OSError、行は書けて属性を書けなければ MarksBehind。"""
        deliver.log(self.inbox, row)
        deliver.log_each([x for x in also if x != self.inbox], row)
        try:
            self.rebuild()
        except (gitx.GitError, OSError) as e:
            raise MarksBehind(str(e)) from e

    def rebuild(self, also: Iterable[InboxDir | None] = ()) -> Marks:
        """受けているタスクの属性を、ログから作り直す。書いた属性（合っていれば空）。何度回しても同じ。書けなければ GitError か OSError。"""
        marks = self.behind(self.attrs(), also)
        if marks:
            provision.mark(self.cwd, self.root, marks, self.git)
        return marks

    def behind(self, attrs: deptattrs.Attrs, also: Iterable[InboxDir | None] = ()) -> Marks:
        """属性 attrs のうち、ログより遅れている物の書き直し（読むだけ。合っていれば空）。結果報告していないタスクと保留のタスクだけを見る。読むログは、
        会社・依頼元・結果報告を書いた受信箱と also。ログにそのタスクの行が 1 つも無ければ、比べられないので触らない。"""
        inboxes = [self.inbox, *deliver.place_inboxes(None, attrs), *also]
        marks: Marks = {}
        if attrs.ask and attrs.delivered != attrs.ask:
            marks = _behind_ask(attrs, ledger.standing(deliver.rows_about(inboxes, attrs.ask), attrs.ask))
        parked = deliver.parked_of(attrs.over(marks))
        left = [p for p in parked if not _closed(ledger.standing(deliver.rows_about([*inboxes, p.get("boss-inbox")], p["id"]), p["id"]))]
        if len(left) < len(parked):
            marks[deliver.PARKED] = json.dumps(left, ensure_ascii=False) if left else None
        return marks

    def receive(self, item: wakequeue.Found, row: LogRow, marks: Marks, inboxes: Iterable[InboxDir | None]) -> wakequeue.Found | Refused | None:
        """順番待ちの件 item をこの部署が受ける: 受けた行 row を inboxes のログに書き、件の依頼元と marks を属性に書く。受けた件を返す。ほかが先に取っていれば
        None、渡し終えたのに順番待ちへ戻っていた件なら、消して訳（Refused）。
        受けたタスクの番号（ask）は最後に書く。途中で落ちて番号の無いまま件が戻れば、次の回が初めから書き直す（番号を先に書くと、依頼元が前のタスクの
        物のまま受けたことになる）。"""
        spent = self.spent(item)
        if spent:
            wakequeue.pull(item)
            return Refused(spent)

        def put(now: wakequeue.Found) -> None:
            theirs = {k: v for k, v in (now.get("marks") or {}).items() if k != "ask"}
            provision.mark(self.cwd, self.root, {**theirs, **marks, "ask": now["id"]}, self.git)
        return take_out(item, row, inboxes, put)

    def spent(self, item: wakequeue.Found) -> str | None:
        """順番待ちの件 item が、もう渡してはいけない物なら、その訳。中止か渡し終えた行をログに書いた処理が、件を消す前に落ちると順番待ちに戻る
        （wakequeue.hold）。ほかの部署が受けたとは、ログの行と、その部署の属性の両方がそう言うときだけ見る。"""
        task = item["id"]
        rows = deliver.rows_about([self.inbox, deptattrs.Attrs.of(item.get("marks") or {}).boss_inbox], task)
        if _closed(ledger.standing(rows, task)):
            return "ログでは、このタスクはもう閉じている"
        begun = startrows.unfinished(rows).get(task)
        place = startrows.started_at(self.git, begun) if begun else ledger.received_at(rows, task)
        if not place or not os.path.isdir(place) or filex.same(place, self.git.toplevel(self.cwd) or self.cwd):
            return None
        other = deptattrs.Attrs.of(self.git.worktree_attrs(place))
        return f"{place} の部署が、このタスクをもう受けている" if startrows.holds(other, task) else None


def _closed(now: ledger.Standing | None) -> bool:
    return now is not None and now.state in states.FINAL


def _behind_ask(attrs: deptattrs.Attrs, now: ledger.Standing | None) -> Marks:
    """結果報告していないタスク（attrs の ask）の属性のうち、ログの今 now と違う物の書き直し。"""
    if now is None:
        return {}
    if _closed(now):
        return {"delivered": attrs.ask, deliver.WAITING: None, deliver.WAITING_WHY: None}
    if now.state != "waiting":
        # 回答待ちの行が 1 つも無いのに印の在る物は、印を属性にだけ書いていた前の版の物なので、残す（docs/ledger.md の「古い行の扱い」）
        return {deliver.WAITING: None, deliver.WAITING_WHY: None} if attrs.waiting and now.at is not None else {}
    why = now.why or "回答待ち"
    if now.parked:
        return deliver.park_marks(attrs, why, now.at or 0)[0]
    return {} if (attrs.waiting, attrs.waiting_why) == (attrs.ask, why) else {deliver.WAITING: attrs.ask, deliver.WAITING_WHY: why}


def told(marks: Marks) -> str:
    """作り直した属性 marks を、人に見せる 1 続きの字にする。"""
    if marks.get("delivered"):
        return f"タスク {marks['delivered']} を結果報告済みにした"
    if deliver.PARKED in marks:
        return "保留のタスクの並びを直した"
    return f"タスク {marks[deliver.WAITING]} を回答待ちにした" if marks.get(deliver.WAITING) else "回答待ちの印を外した"
