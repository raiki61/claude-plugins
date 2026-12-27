"""1 つの部品の中だけで作って読む、小さい控えの形: 一時の置き場の知らせの控え（tmproom）、/catchup を送った控え（catchup_sent）、
拡張の窓の返事（vscode）。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from plantypes import PlanRow


class RoomKept(typing.TypedDict, total=False):
    """前の知らせの控え。base は次に比べる大きさ、told と at は前に知らせた大きさと時刻。"""

    base: int
    told: int
    at: float


class SentRecord(typing.TypedDict):
    """PR の部署に /catchup を送った控え（部署の属性から読んだ物）。"""

    at: float | None
    head: str | None
    listed: bool
    open_only: bool


class ReviewAsked(typing.TypedDict):
    """部署に、PR の返していないスレッドを頼んだ控え（部署の属性から読んだ物。catchup_ask.review_of）。ask はタスク番号。"""

    at: float
    ask: AskId | None


class OpenerAck(typing.TypedDict, total=False):
    """attention の拡張の窓が返す返事。"""

    ok: bool
    error: str


class TierCheck(typing.TypedDict, total=False):
    """段の点検（tiers の --json）の 1 件。"""

    ok: bool
    tier: int
    name: str
    problem: str
    fix: list[str]
    guide: list[object]


class TierResult(typing.TypedDict, total=False):
    """段の点検の結果（tiers の --json）。"""

    schema: int
    ok: bool
    checks: typing.Required[list[TierCheck]]


class PlanFile(typing.TypedDict):
    """計画の JSON（nodes/assign.py が書き、nodes/report.py が読む）のうち報告が読むフィールド。"""

    plan: list[PlanRow]


class SizeNote(typing.TypedDict, total=False):
    """役の本文が上限を超えた場所の控え（health.note_size が書き、health._oversize_note が読む）。"""

    place: str
    name: str | None
    chars: int
    at: float
