"""結果報告（--deliver）と、部署の会話のターンの終わりが持ち回る値の形: 頭書きの未解決の質問、保留にしたタスク、引き継ぎの後継、compact の判断など。

作るのは deliver_front.py（頭書き）・nodes/deliver.py（保留）・nodes/handover.py（後継）・wake_compact.py（判断）・prcheck_hook.py（gh の呼び出し）で、
読むのは結果報告の流れ（delivers.py と deliver_*.py）と部署の会話のフック。どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, PaneId, SessionId
    from taskcore.logs import InboxDir
    import subprocess
    from collections.abc import Callable
    from taskcore.viewtypes import Review


class OpenQuestion(typing.TypedDict, total=False):
    """頭書きの [[open]] の 1 件（未解決の質問）。形は deliver_front.front_problems が確かめる。"""

    question: str
    holder: str
    of: str
    severity: str


class FrontData(typing.TypedDict, total=False):
    """タスクと要約の頭書き。どのフィールドを使えるかは文書で違う（deliver_front.ASK_FIELDS・DELIVER_FIELDS）。"""

    title: str
    type: str
    open: list[OpenQuestion]
    review: Review


# `-` の入る名前は、クラスの形では書けない
_ParkedBoss = typing.TypedDict("_ParkedBoss", {
    "boss": "str | None", "boss-session": "str | None", "boss-account": "str | None", "boss-pane": "str | None", "boss-inbox": "InboxDir | None",
}, total=False)


class Parked(_ParkedBoss, total=False):
    """保留にしたタスク 1 件（部署の属性 company.parked の並びの 1 つ）。boss で始まる物は依頼元の属性の写し（deliver.BOSS_KEYS）。"""

    id: typing.Required[AskId]
    why: str
    at: float


class Heir(typing.TypedDict, total=False):
    """--handover で受け持ちを移した依頼元の後継（handover.successor）。via は引き継ぎの番号、path は後継の作業場。"""

    name: typing.Required[str | None]
    session: typing.Required[SessionId | None]
    account: typing.Required[str | None]
    pane: typing.Required[PaneId | None]
    via: typing.Required[str]
    path: typing.Required[str | None]


class HandedCall(typing.TypedDict):
    """PR を人に渡す gh の呼び出し 1 つ（prcheck_hook.handed）。kind は ready・create・reviewer。"""

    kind: typing.Literal["ready", "create", "reviewer"]
    target: str | None
    repo: str | None
    base: str | None
    head: str | None


class CompactJudged(typing.TypedDict):
    """compact の費用の元が取れるかの判断（wake_compact.mark_judge）。worth が None なら決められなかった。"""

    worth: bool | None
    context: int | None
    spent: float | None
    compact_cost: float | None
    reason: str | None
    why: str | None


class BlockedStart(typing.TypedDict):
    """確認の画面で止まった起動の印（属性 company.blocked-start の JSON。書くのは deptstart.py、読むのは roleseat.py）。"""

    pane: PaneId
    command: typing.NotRequired[str | None]


if typing.TYPE_CHECKING:
    ShellRun = Callable[..., subprocess.CompletedProcess[str]]   # subprocess.run と同じ引数で呼ぶ起動の口
    CompanyOf = Callable[[InboxDir], str | None]                       # 受信箱 → その会社の名前
