"""Claude Code が書くファイルの形（会話の記録 <会話の id>.jsonl の行・入れたプラグインの控え・信頼の印）と、会話の口（claudex_talk.py・
claudex_proc.py）がそこから読み替えた形。記録の行の形を知るのは claudex_talk.py だけで、口の外（借りるか買うかの集計など）は出来事（Event）だけを読む。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing


class CacheCreation(typing.TypedDict, total=False):
    ephemeral_1h_input_tokens: int
    ephemeral_5m_input_tokens: int


class Usage(typing.TypedDict, total=False):
    """要求 1 回の使用量（トークン）。"""

    input_tokens: int
    output_tokens: int
    cache_creation: CacheCreation
    cache_creation_input_tokens: int
    cache_read_input_tokens: int


class Block(typing.TypedDict, total=False):
    """message.content の塊 1 つ。"""

    type: str
    text: str


Content = str | list[Block] | None


class Message(typing.TypedDict, total=False):
    id: str
    model: str
    content: Content
    usage: Usage


class CompactMeta(typing.TypedDict, total=False):
    trigger: str
    preTokens: int
    postTokens: int


class TalkOrigin(typing.TypedDict, total=False):
    """ユーザーの行の出どころ。kind は human（入力フィールドに打った文）・task-notification など。"""

    kind: str


class TalkRow(typing.TypedDict, total=False):
    """記録の 1 行。origin はユーザーの行のうち、コマンドの行でない物が持つ。"""

    origin: TalkOrigin
    type: str
    subtype: str
    timestamp: str
    isMeta: bool
    isSidechain: bool
    isCompactSummary: bool
    requestId: str
    operation: str
    message: Message
    compactMetadata: CompactMeta


class RequestEvent(typing.TypedDict):
    """要求 1 回の出来事（claudex_talk.talk_events）。input から output まではトークン。"""

    type: typing.Literal["request"]
    at: float | None
    model: str
    input: int
    write_1h: int
    write_5m: int
    read: int
    output: int


SaidBy = typing.Literal["hook", "notice", "command", "person"]   # ターンを始めた文を打った者


class SaidEvent(typing.TypedDict):
    """ターンを始めた文の出来事。by は hook・notice・command・person のどれかで、event はフックの出来事の名前（フックでなければ None）。"""

    type: typing.Literal["said"]
    at: float | None
    by: SaidBy
    event: str | None
    text: str


class CompactEvent(typing.TypedDict):
    """会話の要約の出来事。pre と post は前と後のトークン。"""

    type: typing.Literal["compact"]
    at: float | None
    trigger: str | None
    pre: int
    post: int


Event = RequestEvent | SaidEvent | CompactEvent   # 記録から読み替えた出来事（claudex_talk.talk_events の表）


class PluginEntry(typing.TypedDict, total=False):
    """入れたプラグインの控え（plugins/installed_plugins.json の plugins の値の並び）の 1 件。projectPath は scope が project の物だけ。"""

    scope: str
    installPath: str
    projectPath: str
    lastUpdated: str
    installedAt: str


class PluginRecord(typing.TypedDict, total=False):
    """入れたプラグインの控え（plugins/installed_plugins.json）。plugins の鍵は「<プラグイン>@<marketplace>」。値は、古い版では並びでなく 1 件。"""

    plugins: dict[str, list[PluginEntry] | PluginEntry]


class Project(typing.TypedDict, total=False):
    """全体の設定のファイル .claude.json の projects の 1 件。信頼の印だけを読み書きし、ほかの鍵は Claude Code の物なので落とさずに書き戻す。"""

    hasTrustDialogAccepted: bool


class StoppedShells(typing.TypedDict, total=False):
    """止めた会話が残したシェル（claudex_proc.stop_shells）。stopped は子孫まで止まったシェルの数、left は残った処理の組の番号。裏の会話を
    止めていなければ空（movestop.NO_SHELLS）。"""

    stopped: int
    left: list[int]
