"""部署を立ててタスクを渡す（新しい部署への --ask）ときの、ログの 2 行: 立てる前の「する」（種類 starting）と、立てた後の「した」（種類 ask で、
status は sent か failed）。端末と会話の起動はログから作り直せないので、始めた印を先に残し、間で処理が落ちた物を後から見つけられるようにする
（docs/ledger.md の「正本を先に書き、写しは作り直す」）。

「する」の行を書いた処理は、立て終えるまでタスクを手元に持つ錠（wakequeue.in_hand）を持つ。錠を取れて「した」の行が無ければ、その処理は途中で
落ちている。落ちた物は --due（recover）が、立てた先の作業場の属性を見て「した」の行を書く。
"""

from __future__ import annotations

import os
import typing

import deptattrs
import wakequeue
from kit import filex
from nodes import deliver
from taskcore import logrow

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from deptattrs import Attrs
    from gittypes import Git
    from taskcore.viewtypes import LogRow
    from wiring import Ports

CUT = "部署を立てる途中で処理が落ちた"   # 「した」の行を後から書いたときの detail の頭


def begin(row: LogRow, root: str, inboxes: Iterable[InboxDir | None]) -> LogRow:
    """「する」の行を書いて返す。row は立てた後に書くタスクの行のうち、先に決まっている物、root は部署を立てる元の clone。inboxes の頭は頼んだ場所の
    受信箱で、残り（依頼元・頼み直す件の在った順番待ち）のうち在る物にも書く。「した」の行も同じ受信箱に書く。"""
    first, *more = dict.fromkeys(x for x in inboxes if x)
    begun: LogRow = {**row, "kind": "starting", "to": {**logrow.party_of(row.get("to")), "root": root},
                     "inboxes": [first, *(x for x in more if os.path.isdir(x))]}
    _log(begun, begun)
    return begun


def end(begun: LogRow, done: LogRow) -> None:
    """「する」の行 begun に、結末 done（status・detail・at・to の作業場のパス）を重ねた「した」の行を書く。"""
    to = {k: v for k, v in {**logrow.party_of(begun.get("to")), **logrow.party_of(done.get("to"))}.items() if k != "root"}
    _log(begun, typing.cast("LogRow", {k: v for k, v in {**begun, **done, "kind": "ask", "to": to}.items() if k != "inboxes"}))


def _log(begun: LogRow, row: LogRow) -> None:
    """begun を書いた受信箱のそれぞれに、行 row を足す。"""
    for inbox in begun["inboxes"]:
        deliver.log(inbox, row)


def place_of(git: Git, source: str, branch: str | None) -> str | None:
    """clone source の、ブランチ branch の作業場のパス。無ければ None。属性と同じく git から引く（端末の口が答えないときに、届いたタスクを届いていないと
    書かない）。"""
    return next((os.path.normpath(w["path"]) for w in git.listed_worktrees(source) if branch and w["branch"] == branch), None)


def started_at(git: Git, begun: LogRow) -> str | None:
    """「する」の行 begun が立てた作業場のパス。clone は行に控えた物で引く（同じ名前の会社の clone が 2 つ在っても、別の会社の部署でも取り違えない）。
    clone か作業場がもう無ければ None。"""
    to = logrow.party_of(begun.get("to"))
    root = to.get("root")
    return place_of(git, root, to.get("branch")) if root and os.path.isdir(root) else None


def unfinished(rows: Iterable[LogRow]) -> dict[AskId, LogRow]:
    """「する」の行のうち、後に「した」の行（同じ番号の ask の行）が無い物。{タスク番号: 行}。rows はログの順。"""
    left: dict[AskId, LogRow] = {}
    for r in rows:
        i = r.get("id")
        if i and r.get("kind") == "starting":
            left[i] = r
        elif i and r.get("kind") == "ask":
            left.pop(i, None)
    return left


def holds(attrs: Attrs, task: AskId) -> bool:
    """部署の属性 attrs が、タスク task を受けた物か（今のタスクか、保留のタスク。結果報告した後も、次を受けるまでは受けた物）。"""
    return attrs.ask == task or any(p["id"] == task for p in deliver.parked_of(attrs))


def recover(inbox: InboxDir, ports: Ports) -> list[str]:
    """受信箱 inbox から打った、途中で落ちた「する」の行に「した」の行を書く: 立てた先の作業場がタスクを受けていれば届いた（sent）、受けていなければ
    届いていない（failed）。立てている途中の物と、ほかの受信箱から打った物（錠はその受信箱に在る）は触らない。書いた物の行を返す。"""
    said = []
    for task in unfinished(deliver.records(inbox, ("starting", "ask"))):
        with wakequeue.in_hand(inbox, task) as free:
            begun = unfinished(deliver.rows_about([inbox], task)).get(task) if free else None   # 錠を取るまでの間に書いた行も見る
            if begun is None or not filex.same(begun["inboxes"][0], inbox):
                continue
            place = started_at(ports.git, begun)
            attrs = ports.attrs(place) if place else deptattrs.NONE
            reached = holds(attrs, task)
            how = "部署に届いていない" if not reached else "作業場の部署は受けている" if attrs.session else \
                "作業場の部署は受けているが、会話の id が無い。会話が始まったかを --tree で確かめる"
            end(begun, {"at": ports.now(), "status": "sent" if reached else "failed", "to": {"path": place}, "detail": f"{CUT}（{how}）"})
            said.append(f"タスク {task}: {CUT}（{how}）とログに書いた" + (f"。作業場 {place}" if reached else ""))
    return said
