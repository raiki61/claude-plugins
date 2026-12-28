"""芯の口を通る値の型。入る物はログの行（LogRow）、出る物は ledger.build の射影（LedgerView）と、
目標・領域・持ち主の問い・--todo の木と数えなどの、JSON にそのまま出す辞書。

射影は JSON（--todo --json・API）にそのまま出し、芯の外の画面とコマンドも辞書として読むので、出口の型は辞書の形（TypedDict）で書く。
実行時は普通の dict と同じで、フィールドの名前は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持ち、値を作る所は持たない。
型の部品を TYPE_CHECKING の下に置かないのは、ボードのページの JS の型を、ここの型を実行時に読んで作るため（pagetypes の頭）。
"""

from __future__ import annotations

import typing

from taskcore.ids import AskId, PaneId, SessionId
from taskcore.logs import InboxDir
from taskcore.wordtypes import ActedHow, AreaStatus, ClaimOp, ClaimRefusal, GoalSource, GoalStatus, Momentum, OwnerAct, ParentBy, RowKind, RowStatus, Severity, TaskState


class RowParty(typing.TypedDict, total=False):
    """行の from・to・by・boss・cause_boss（だれが・どこで）。行の種類で在るフィールドが違う。"""

    company: str
    name: str | None
    role: str | None
    branch: str | None
    session: SessionId | None
    account: str | None
    pane: PaneId | None
    place: str          # 打った場所（作業場のパス。handover の行では worktree の git の置き場）
    path: str | None    # 作業場のパス（to の行。立てられなかった部署は None）
    root: str           # 部署を立てる元の clone（starting の行の to）
    wake: str | None    # 待ち受けの宛先「会社/名前」
    inbox: InboxDir | None   # 依頼元の受信箱（boss・cause_boss）
    ask: str              # 頼み直した先に打った宛先の字（前の版の taken の行の to）
    former: list[str]   # ここから下は handover の started の行の from
    names: list[str]
    head: bool | None   # 前の場所が本社の窓口か
    attrs: dict[str, str]
    pos: int | None
    end: int


class HolderRow(typing.TypedDict):
    """結果報告の行の holders の 1 件（未解決の質問の担当者。作るのは deliver_front.holders_of）。"""

    holder: str
    ask: AskId | None
    of: typing.NotRequired[str]
    severity: typing.NotRequired[str]


class Review(typing.TypedDict, total=False):
    """main に入れる前の見直し（要約の頭書きの [review] を写した物）。"""

    by: str
    verdict: str
    why: str


class SettledAnswer(typing.TypedDict, total=False):
    """--settle --answer で持ち主の答えを届けた先と届け方（settled の行の answer）。"""

    to: str
    id: AskId
    file: str
    status: str
    detail: str | None


class ConsultReply(typing.TypedDict, total=False):
    """compact の焦点の問いへの会話の答え（keepalive の行の answer。wake_compact.reply_answer）。"""

    go: bool
    why: str
    prep: dict[str, str]


# from と for は Python の予約語で、クラスの形では書けない
_RowWords = typing.TypedDict("_RowWords", {"from": "RowParty | str | None", "for": "str"}, total=False)


class LogRow(_RowWords, total=False):
    """受信箱のログ（log.jsonl）の 1 行。書く側（inboxio.log に渡す行）と読む側（inboxio.records の返す行）が同じ形を見る。種類（kind）ごとに
    在るフィールドは docs/ledger.md と logrow.KINDS。

    値の型は書く側が書く形で、行は外から来る JSON なので、前の版の行や手で直した行ではフィールドが無い・形の違うことがある。読む側は .get で読み、
    形に頼る所は isinstance で確かめる（to は知らせの行では字、ほかの行では辞書か null）。"""

    kind: RowKind
    id: AskId | None
    at: float
    status: RowStatus | None
    detail: str | None
    to: RowParty | str | None
    by: RowParty | str | None
    via: str
    ask: AskId | None
    file: str | None
    title: str | None
    text: str | None
    why: str | None
    place: str              # 行を書いた待ち受けか部署の作業場
    session: SessionId | None
    pane: PaneId | None
    name: str | None
    path: str | None
    # 頼む・渡す・取り出す・閉じる
    cause: AskId | None
    causes: list[AskId]
    cause_boss: RowParty
    assignee: str
    boss: RowParty
    child: AskId
    relay: bool
    was: TaskState
    skipped: list[AskId]
    passed: list[AskId]
    unrested: str
    kept: str
    followed: str
    again: str
    auto: str
    next: str | None
    parked: bool | list[AskId]   # handover の行では保留のタスク番号の並び
    inboxes: list[InboxDir]      # starting の行と、その結末の ask の行を書く受信箱（頭が頼んだ場所の物）
    # 結果報告と、持ち主の問いを閉じる
    holders: list[HolderRow]
    review: Review | None
    deliver: str
    n: list[int] | None
    answer: SettledAnswer | ConsultReply
    # 待ち受けが渡した印・回答待ちの輪・畳むのを待った裏の処理
    ids: list[str | None]
    names: list[str]
    chain: list[str]
    edges: list[str]
    out: str
    lost: bool
    tasks: list[str] | int     # id を読めなければ数
    # 引き継ぎ
    handover: str
    copied: list[object]       # 元の行の鍵（nodes/handover.copy_key）
    queue: list[AskId]
    # 機械窓口のツールと、受け持ちの起動
    role: str | None
    tool: str
    input: typing.Any          # ツールに渡した JSON のまま
    code: int
    tail: str
    rerun_of: AskId
    skill: str
    report_to: str
    # compact の判断
    worth: bool | None
    context: int | None
    spent: float | None
    compact_cost: float | None
    reason: str | None
    mouth: str
    focus: bool
    when: str
    # タスクを期限つきで取る
    op: ClaimOp
    claimant: str
    lease_expires_at: float
    ttl_seconds: int
    fence: int
    # リマインダー
    holder: str | None
    on: float | None
    after: list[AskId]
    # 目標と領域
    goal: str | None
    area: str | None
    parent: str | None
    summary: str | None
    source: GoalSource
    due: str | None
    order: int | None
    momentum: Momentum | None
    momentum_note: str | None
    done_when: str | None
    moved_to: str | None


class WatchRow(LogRow, total=False):
    """待ち受けの動きの記録（watch.jsonl）の 1 行。種類は keepalive と hopped（logs.WATCH_KINDS）。inboxio.log が種類で書き先を分けるので、
    ログの行の形に足して持つ。"""

    sent: int
    limit: int
    fixed: str | None
    unpriced: str
    compact: str | None
    reply: str


class Lease(typing.TypedDict):
    """タスクの取り手と期限（taskcore/claim）。"""

    claimant: str
    lease_expires_at: float
    ttl_seconds: typing.Any   # 行に書かれたまま（無い行も在る）。長さとして使う所で整数かを見る
    fence: int


class Awaited(typing.TypedDict):
    """リマインダーの待つ物: 見る日と、閉じるのを待つタスク。"""

    on: float | None
    after: list[AskId]


class Reminder(Awaited):
    """リマインダー（taskcore/remind）。"""

    id: AskId
    text: str
    holder: str | None
    created: float | None
    reminded: float | None
    closed: float | None


class DueReminder(Reminder):
    """リマインダーに、見る時が来た訳（来ていなければ None）を添えた物（todo.reminders）。"""

    due: str | None


class HolderView(typing.TypedDict):
    """結果報告の未解決の質問 1 件の担当者と、担当者の指すタスクかリマインダーの番号。"""

    holder: str | None
    ask: AskId | None


class PartyView(typing.TypedDict):
    """タスクの宛先。"""

    company: str | None
    name: str | None


# from は Python の予約語で、クラスの形では書けない
_Sender = typing.TypedDict("_Sender", {"from": "str | None"})


class ForwardedMark(typing.TypedDict, total=False):
    """回して閉じたタスクだけが持つ印。"""

    forwarded: bool


class PublicTask(_Sender, ForwardedMark):
    """射影のタスク 1 件のうち、会社の外（API）にも出す物。"""

    id: AskId
    title: str | None
    state: TaskState
    created: float | None
    updated: float | None
    parent: AskId | None
    parent_by: ParentBy | None
    children: list[AskId]
    follows: list[AskId]
    reminders: list[AskId]
    questions: list[HolderView]
    notes: int
    to: PartyView
    why: str | None
    closed: float | None
    assignee: str | None
    lease: Lease | None
    open: bool
    label: str
    progress: str


class TaskView(PublicTask):
    """射影のタスク 1 件。file は受信箱の本文のファイル。"""

    file: str | None


class LedgerView(typing.TypedDict):
    """ledger.build の射影。"""

    schema: int
    tasks: dict[AskId, TaskView]
    roots: list[AskId]
    reminders: dict[AskId, Reminder]


class Answer(typing.TypedDict):
    """入口の答え（decide の docstring）。"""

    code: int
    reason: ClaimRefusal | None
    lease: Lease | None
    row: LogRow | None
    ttl_seconds: int | None


class Update(typing.TypedDict):
    """目標の進みの一言（goal_update の行）。"""

    id: AskId | None
    at: float
    summary: str | None
    ask: AskId | None
    by: RowParty | str | None   # 行に書かれたまま


class Goal(typing.TypedDict):
    """目標（project の docstring）。"""

    id: str
    title: str | None
    summary: str | None
    parent: str | None
    source: GoalSource
    status: GoalStatus
    due: str | None
    order: int | None
    momentum: Momentum | None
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
    status: AreaStatus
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
    deliver: AskId
    ask: AskId | None
    n: int
    kind: OwnerAct
    severity: Severity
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
    severity: Severity


class Reply(typing.TypedDict):
    """答えを届ける先（_reply）。"""

    wake: str | None
    name: str | None


class QuestionRef(typing.TypedDict):
    """束の問い 1 つを指す番号と、その要約のファイル。"""

    deliver: AskId
    ask: AskId | None
    n: int
    file: str | None
    severity: Severity


class Question(typing.TypedDict):
    """持ち主の問い 1 件（questions の docstring）。"""

    id: str
    deliver: str
    n: int
    kind: OwnerAct
    severity: Severity
    ask: AskId | None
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

    how: ActedHow
    what: str
    id: AskId | None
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
    follows: list[AskId]
    reminders: list[Reminder]


class Oldest(typing.TypedDict):
    """開いているタスクのうち、更新のいちばん古い物。"""

    id: AskId
    updated: float | None
    age: float


class Tally(typing.TypedDict):
    """タスクの数え（tally）。"""

    counts: dict[TaskState, int]
    total: int
    done_ratio: float | None
    oldest_open: Oldest | None


class FileRef(_Sender):
    """/text が出してよいファイル 1 つ（files_of）。"""

    kind: typing.Literal["ask", "deliver"]
    id: AskId | None
    at: float | None
    path: str
    to: str | None
