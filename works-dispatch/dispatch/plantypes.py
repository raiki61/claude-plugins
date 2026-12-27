"""PR と issue を開く回と部署を立てる回の、割り振りの値の形: 開く物の項目・開いている会話の行・計画の行。

項目を作るのは whose-turn と gh の口（porttypes の MinePr・PrInfo）と catchup_open.py（--pr の NamedPr・issue）と deptstart.py（部署）、会話の行を作るのは
nodes/sessions.py、計画の行を作るのは nodes/assign.py と catchup_open.py（held_row）で、読むのは catchups.py・deptstart.py・nodes/provision.py・
nodes/report.py などの流れ。どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from depttypes import PlaceStatus, SendWord, StartWord
    from porttypes import OpenKind, TalkState, TalkStatus
    from typing_extensions import ReadOnly

    from vendor.multi_account_lib.ranking import Row

Number = typing.TypeVar("Number", int, None)   # PR か issue の番号。部署を立てる回（--task）の行は番号を持たない


# 計画の行の結末: 割り当てた・会話がもう開いている・使えるアカウントが無い・閉じた issue・相手の動きが無い・部署の作業場
PlanOutcome = typing.Literal["assigned", "already_open", "no_account", "issue_closed", "no_news", "department"]


# --dry-run の見込み: 作る・使い直す・立て直して送る・開いている会話に打つ
ForeseenWord = typing.Literal["create", "reuse", "refresh", "type_in"]
FreshWord = typing.Literal["refresh", "busy", "dirty", "unpushed", "no_news"]   # 部署の会話を立て直して送るか、そのままにする訳（nodes/fresh.py）
# 開いている会話をそのままにした訳（catchup_judge）と、開いただけ・立て直して送った・前の会話を終えられない
KeptWord = typing.Literal["not_department", "unread_news", "open_only", "opened", "refreshed", "close_failed"]
if typing.TYPE_CHECKING:
    OpenWord = PlanOutcome | PlaceStatus | StartWord | SendWord | ForeseenWord | FreshWord | KeptWord   # PR・issue 1 件の結末（nodes/report.py の WHY）


class PlanItem(typing.TypedDict, typing.Generic[Number]):
    """割り振る物 1 件（assign.plan の prs）。kind は pr・issue・task で、無ければ pr。読むだけなので、フィールドの多い項目も受ける。"""

    number: ReadOnly[Number]
    title: ReadOnly[str]
    head: ReadOnly[str | None]
    kind: typing.NotRequired[ReadOnly[OpenKind | typing.Literal["task"]]]
    url: typing.NotRequired[ReadOnly[str | None]]
    fork: typing.NotRequired[ReadOnly[bool]]


class OpenItem(PlanItem[int]):
    """PR と issue を開く回の項目 1 件（一覧の MinePr・--pr の NamedPr・--issue の IssueItem のどれか）を読む形。role は PR の
    どちらにも必ず在り、issue には無い。owed_threads は一覧の PR だけ、closed は閉じた issue だけが持つ。"""

    role: typing.NotRequired[ReadOnly[str]]
    owed_threads: typing.NotRequired[ReadOnly[int]]
    closed: typing.NotRequired[ReadOnly[bool]]


class IssueItem(typing.TypedDict):
    """--issue の 1 件（catchup_open.issue_item）。closed は閉じた issue にだけ在る。"""

    number: int
    kind: OpenKind
    title: str
    head: str | None
    url: str | None
    closed: typing.NotRequired[bool]
    fork: typing.NotRequired[bool]   # この 3 つは issue には無い（PR と同じ並びで読む。OpenItem）
    role: typing.NotRequired[str]
    owed_threads: typing.NotRequired[int]


class Planned(typing.TypedDict, typing.Generic[Number]):
    """計画の 1 行。outcome は assigned・already_open・no_account など。account は assigned の行の、割り当てたアカウントの行（ranking.rank）。"""

    number: Number
    kind: OpenKind | typing.Literal["task"]
    title: str
    head: str | None
    url: str | None
    fork: bool
    outcome: PlanOutcome
    account: Row | None
    path: str | None
    label: typing.NotRequired[str]              # 部署の名前（deptstart.py が足す）
    sent_head: typing.NotRequired[str | None]   # 前に /catchup を送った時の PR の head（catchups.py が足す）
    earlier: typing.NotRequired[str | None]     # 前の会話の報告のパス（catchups.py が足す）


PlanRow: typing.TypeAlias = Planned[int]    # PR か issue の行
TaskRow: typing.TypeAlias = Planned[None]   # 部署の行


class SessionRow(typing.TypedDict):
    """開いている会話の 1 行（nodes/sessions.py の collect）。started は起動した Unix 時刻。"""

    account: str
    session_id: SessionId | None
    cwd: str | None
    status: TalkStatus | TalkState | None
    started: float | None
    repo: str | None
    branch: str | None
