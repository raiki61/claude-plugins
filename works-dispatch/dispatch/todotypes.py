"""--todo --json が、タスクの木（taskcore/viewtypes の Node）に添えて出す物の形。作るのは todo.py で、読むのは works-dispatch の外のツールと依頼元。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId

# from は Python の予約語で、クラスの形では書けない
_Sender = typing.TypedDict("_Sender", {"from": "str | None"})


class ReportRef(_Sender):
    """結果報告の要約のファイル 1 つ（todo.reports）。"""

    id: AskId | None
    at: float | None
    path: str


class OpenLine(typing.TypedDict):
    """閉じていない持ち主の問い 1 件（todo.open_questions）。id は --settle の番号、group は束の id。"""

    id: str
    group: str
    ask: AskId | None
    at: float | None
    place: str | None
    path: str | None
