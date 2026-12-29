"""借りるか買うかの部品（rent-or-buy）の答えと、待ち受けの判断がそこから組み直した形。答えを読むのは rentx.py、判断に組み直すのは
wake_compact.py で、読むのは wake_warm.py。
compact の費用の元が取れるかの判断の形は delivertypes.CompactJudged。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from kit.outcome import Refused


class RentPrep(typing.TypedDict, total=False):
    """compact を打つ前の用意（会話の答えた焦点）。"""

    focus: str | None


RentAction = typing.Literal["rent", "buy"]          # 温め続ける（借りる）・止めて compact する（買う）


class RentAnswer(typing.TypedDict, total=False):
    """部品の場面（keepalive か compact）の答え。action は rentx.ask が rent か buy と確かめた物で、ほかは部品の版によって無いことがある。
    rent と next_at は、読む側が形を確かめてから使う（読めなければ、聞けなかったのと同じに扱う）。"""

    action: typing.Required[RentAction]
    reason: str
    why: str
    rent: object
    next_at: object
    spent: float | None
    compact_cost: float | None
    consult: bool
    prep: RentPrep | None
    context: int


if typing.TYPE_CHECKING:
    RentHeard = RentAnswer | Refused   # 部品の答えか、答えられない訳
    RentAsk = Callable[[str, Mapping[str, object], str | None], RentHeard]   # (場面, 事実, 会話の記録のファイル) → 答え（rentx.ask）


class KeepPlan(typing.TypedDict):
    """keepalive を送るか（action が rent なら送る、buy なら止める）と、送る時刻 due（秒）・1 本の費用 rent（ドル）。"""

    action: RentAction
    due: float
    rent: float
    reason: str | None
    why: str | None
