"""--board の受け口と --settle が持ち回る値の形。作るのは board.py と boardsettle.py で、読むのは boardhttp.py・boardsettle.py・
--settle を呼ぶ viewcmds.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    import api_core
    import api_tokens
    import boardhttp


class BoardApi(typing.TypedDict):
    """/api/v1/ の部品の組（board._api_wiring）。"""

    core: api_core.Core
    tokens: api_tokens.Tokens
    fails: boardhttp.Fails


class SettleOut(typing.TypedDict, total=False):
    """--settle の結果の値（API の値を返す入口が読む）。"""

    closed: int
    already: bool
    answer_to: str
    answer_status: str


class Mark(typing.TypedDict):
    """1 つの結果報告に書く閉じた印の材料。n は何番目の問いかの集まり。"""

    ask: AskId | None
    file: str | None
    n: set[int]
    why: str | None


class TokenOwner(typing.TypedDict):
    """Bearer トークンの持ち主（api_tokens.Tokens.who）。"""

    name: str
    scope: str


class BoardHealth(typing.TypedDict, total=False):
    """動いている --board の /health の中身。ポートを使うのがほかの物なら、フィールドの無い空の表。"""

    app: str
    version: str | None
    pid: int
    cwd: str


class ApiBody(typing.TypedDict, total=False):
    """/api/v1/ の POST の本文のうち受け手が読むフィールド。値の形は受け口の層（api_core.Core）が見る。"""

    claimant: object
    ttl_seconds: object
    fence: object
