"""--board のページに渡す JSON（views.model）の形。作るのは taskcore/views で、読むのはページと、数えて配る boardsnap・boardview。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。中身の意味は views.model の docstring に在る。
ページの JS の側の型 templates/board/page-data.d.ts は、ここから scripts/js-types.sh が作る。形を変えたら `bash scripts/js-types.sh --write` で作り直し、
同じ commit に入れる。作る段は型を実行時に読むので、型の部品（viewtypes の import も）は TYPE_CHECKING の下に置かない。
"""

from __future__ import annotations

import typing

from taskcore.ids import AskId
from taskcore.viewtypes import Acted, Answered, FileRef, Update
from taskcore.wordtypes import AreaStatus, BoardState, GoalSource, GoalStatus, Momentum, OwnerAct, Severity


class OpenQuestion(typing.TypedDict):
    """閉じていない持ち主の問い 1 つ。"""

    id: str
    deliver: str
    n: int
    kind: OwnerAct
    severity: Severity
    text: str | None
    since: float | None
    at: float | None
    after: Answered | None
    forgot: Acted | None
    reply: str | None


class AskEntry(typing.TypedDict):
    """タスクの項目。"""

    id: AskId
    title: str | None
    state: BoardState
    own: BoardState
    below: dict[BoardState, int]
    company: str | None
    updated: float | None
    closed: float | None
    questions: list[OpenQuestion]
    why: str | None
    files: list[FileRef]
    area: str | None
    key: str
    children: list[AskEntry]


class ClosedAsk(AskEntry):
    """閉じた時刻を足したタスクの項目。"""

    at: float | None


class DoneAsk(ClosedAsk):
    """「完了」のセクションのタスク（type は ask）。"""

    type: typing.Literal["ask"]


class DoneGoal(typing.TypedDict):
    """「完了」のセクションの目標（type は goal）。"""

    type: typing.Literal["goal"]
    id: str
    title: str | None
    source: GoalSource
    status: GoalStatus
    parent: str | None
    due: str | None
    closed: float | None
    at: float | None


class GoalEntry(typing.TypedDict):
    """目標の項目。"""

    id: str
    title: str | None
    summary: str | None
    done_when: str | None
    source: GoalSource
    status: GoalStatus
    momentum: Momentum | None
    momentum_note: str | None
    due: str | None
    order: int | None
    created: float
    closed: float | None
    latest_update: Update | None
    asks: list[AskEntry]
    children: list[GoalEntry]


class PromoteEntry(GoalEntry):
    """目標に上げる候補。count は割り振ったタスクの数。"""

    count: int


class Turn(typing.TypedDict):
    """「要対応」のセクション。"""

    asks: list[AskEntry]
    goals: list[GoalEntry]
    promote: list[PromoteEntry]


class Tracking(typing.TypedDict):
    """AI が追っている物。"""

    count: int
    goals: list[GoalEntry]


class AreaEntry(typing.TypedDict):
    """領域のセクション 1 つ。"""

    id: str
    title: str | None
    summary: str | None
    status: AreaStatus
    asks: list[AskEntry]
    last_done: ClosedAsk | None


class Done(typing.TypedDict):
    """「完了」のセクション。total は切る前の件数。"""

    items: list[DoneAsk | DoneGoal]
    total: int


class InboxItem(typing.TypedDict):
    """お知らせ 1 件（views._Derived.inbox）。"""

    key: str
    kind: typing.Literal["input_required", "completed"]
    id: AskId
    title: str | None
    company: str | None
    at: float | None
    group: str | None
    note: str | None


class InboxRef(typing.TypedDict):
    """読んだ受信箱 1 つ。"""

    path: str
    company: str | None


class Page(typing.TypedDict):
    """ページに渡す JSON の全体。"""

    schema: int
    made: float
    turn: Turn
    goals: list[GoalEntry]
    tracking: Tracking
    areas: list[AreaEntry]
    unsorted: list[AskEntry]
    done: Done
    inbox: list[InboxItem]
    inboxes: list[InboxRef]
    notes: list[str]
