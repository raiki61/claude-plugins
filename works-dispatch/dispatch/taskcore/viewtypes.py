"""芯の口を通る値の型。入る物はログの行（LogRow）、出る物は ledger.build の射影（LedgerView）と、
目標・領域・持ち主の問い・--todo の木と数えなどの、JSON にそのまま出す辞書。

射影は JSON（--todo --json・API）にそのまま出し、芯の外の画面とコマンドも辞書として読むので、出口の型は辞書の形（TypedDict）で書く。
実行時は普通の dict と同じで、フィールドの名前は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持ち、値を作る所は持たない。
"""

from __future__ import annotations

import typing
from collections.abc import Mapping

LogRow = Mapping[str, typing.Any]   # ログの 1 行（JSON の物のまま）。どのフィールドも、無い・形の違うことがある


class Lease(typing.TypedDict):
    """タスクの取り手と期限（taskcore/claim）。"""

    claimant: str
    lease_expires_at: float
    ttl_seconds: typing.Any   # 行に書かれたまま（無い行も在る）。長さとして使う所で整数かを見る
    fence: int


class Reminder(typing.TypedDict):
    """リマインダー（taskcore/remind）。"""

    id: str
    text: str
    holder: str | None
    on: float | None
    after: list[str]
    created: float | None
    reminded: float | None
    closed: float | None


class HolderView(typing.TypedDict):
    """結果報告の未解決の質問 1 件の担当者と、担当者の指すタスクかリマインダーの番号。"""

    holder: str | None
    ask: str | None


class PartyView(typing.TypedDict):
    """タスクの宛先。"""

    company: str | None
    name: str | None


# from は Python の予約語で、クラスの形では書けない
_Sender = typing.TypedDict("_Sender", {"from": "str | None"})


class ForwardedMark(typing.TypedDict, total=False):
    """回して閉じたタスクだけが持つ印。"""

    forwarded: bool


class TaskView(_Sender, ForwardedMark):
    """射影のタスク 1 件。"""

    id: str
    title: str | None
    state: str
    created: float | None
    updated: float | None
    parent: str | None
    parent_by: str | None
    children: list[str]
    follows: list[str]
    reminders: list[str]
    questions: list[HolderView]
    notes: int
    to: PartyView
    file: str | None
    why: str | None
    closed: float | None
    assignee: str | None
    lease: Lease | None
    open: bool
    label: str
    progress: str


class LedgerView(typing.TypedDict):
    """ledger.build の射影。"""

    schema: int
    tasks: dict[str, TaskView]
    roots: list[str]
    reminders: dict[str, Reminder]


class Answer(typing.TypedDict):
    """入口の答え（decide の docstring）。"""

    code: int
    reason: str | None
    lease: Lease | None
    row: dict[str, typing.Any] | None
    ttl_seconds: int | None


class Update(typing.TypedDict):
    """目標の進みの一言（goal_update の行）。"""

    id: str | None
    at: float
    summary: str | None
    ask: str | None
    by: str | None


class Goal(typing.TypedDict):
    """目標（project の docstring）。"""

    id: str
    title: str | None
    summary: str | None
    parent: str | None
    source: str
    status: str
    due: str | None
    order: int | None
    momentum: str | None
    momentum_note: str | None
    by: str | None
    done_when: str | None
    moved_to: str | None
    children: list[str]
    updates: list[Update]
    created: float
    updated: float
    closed: float | None


class Area(typing.TypedDict):
    """領域（project の返す物）。"""

    id: str
    title: str | None
    summary: str | None
    status: str
    order: int | None
    by: str | None
    created: float
    updated: float


class Settled(typing.TypedDict):
    """1 つの結果報告の閉じた印: 全部を閉じた時刻と、番号ごとの閉じた時刻。"""

    all: float | None
    n: dict[int, float | None]


class Member(typing.TypedDict):
    """束（Group）に入る問い 1 つ。row はその問いを載せた結果報告の行。"""

    key: str
    deliver: str
    ask: str | None
    n: int
    kind: str
    severity: str
    at: float | None
    file: str | None
    row: LogRow
    closed: float | None


class Group(typing.TypedDict):
    """同じ問いの元と写しの束（groups の docstring）。"""

    id: str
    members: list[Member]
    rep: Member
    settled: float | None
    severity: str


class Reply(typing.TypedDict):
    """答えを届ける先（_reply）。"""

    wake: str | None
    name: str | None


class QuestionRef(typing.TypedDict):
    """束の問い 1 つを指す番号と、その要約のファイル。"""

    deliver: str
    ask: str | None
    n: int
    file: str | None
    severity: str


class Question(typing.TypedDict):
    """持ち主の問い 1 件（questions の docstring）。"""

    id: str
    deliver: str
    n: int
    kind: str
    severity: str
    ask: str | None
    company: str | None
    who: str | None
    title: str | None
    text: str | None
    since: float | None
    at: float | None
    file: str | None
    reply: Reply
    settled: float | None
    members: list[QuestionRef]


class Acted(typing.TypedDict):
    """閉じ忘れの疑いの訳（forgotten）。"""

    how: str
    what: str
    id: str | None
    at: float | None


class Answered(typing.TypedDict):
    """前に答えた問い（answered_before）。"""

    id: str
    text: str | None
    settled: float | None


class Node(typing.TypedDict):
    """見せる木の項目 1 つ（select と flat の返す並びの物）。"""

    task: TaskView
    kids: list[Node]
    follows: list[str]
    reminders: list[Reminder]


class Oldest(typing.TypedDict):
    """開いているタスクのうち、更新のいちばん古い物。"""

    id: str
    updated: float | None
    age: float


class Tally(typing.TypedDict):
    """タスクの数え（tally）。"""

    counts: dict[str, int]
    total: int
    done_ratio: float | None
    oldest_open: Oldest | None


class FileRef(_Sender):
    """/text が出してよいファイル 1 つ（files_of）。"""

    kind: str
    id: str | None
    at: float | None
    path: str
    to: str | None
