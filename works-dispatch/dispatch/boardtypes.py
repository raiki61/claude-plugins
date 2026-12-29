"""--board の受け口と --settle が持ち回る値の形。作るのは board.py と boardsettle.py で、読むのは boardhttp.py・boardsettle.py・
--settle を呼ぶ viewcmds.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.wordtypes import ToldStatus
    import boardanswer
    import boardhttp


class BoardApi(typing.TypedDict):
    """「答える」の口の部品の組（board.answer_api）。key はページに埋めた使い捨ての鍵。"""

    settler: boardanswer.Settler
    key: str
    fails: boardhttp.Fails


class SettleOut(typing.TypedDict, total=False):
    """--settle の結果の値（--result に書き、boardanswer が読む）。"""

    closed: int
    already: bool
    answer_to: str
    answer_status: ToldStatus


class Mark(typing.TypedDict):
    """1 つの結果報告に書く閉じた印の材料。n は何番目の問いかの集まり。"""

    ask: AskId | None
    file: str | None
    n: set[int]


class BoardHealth(typing.TypedDict, total=False):
    """動いている --board の /health の中身。ポートを使うのがほかの物なら、フィールドの無い空の表。"""

    app: str
    version: str | None
    pid: int
    cwd: str
