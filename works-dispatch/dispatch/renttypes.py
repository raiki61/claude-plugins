"""借りるか買うかの部品（rent-or-buy）の答えと、待ち受けの判断と集計がそこから組み直した形。答えを読むのは rentx.py、判断に組み直すのは
wake_compact.py で、読むのは wake_warm.py。会話の記録の要求の行と集計（--rent-effect）を作って読むのは renttalk.py と rentfx.py。
compact の費用の元が取れるかの判断の形は delivertypes.CompactJudged。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from kit.outcome import Refused

    from talktypes import SaidEvent


class RentPrep(typing.TypedDict, total=False):
    """compact を打つ前の用意（会話の答えた焦点）。"""

    focus: str | None


RentAction = typing.Literal["rent", "buy"]          # 温め続ける（借りる）・止めて compact する（買う）
RentScene = typing.Literal["keepalive", "compact"]   # 部品に聞く場面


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


class Rates(typing.TypedDict):
    """モデルの 1 トークンの額（ドル）。"""

    input: float
    write_5m: float
    write_1h: float
    read: float
    output: float


RateName = typing.Literal["input", "write_5m", "write_1h", "read", "output"]


class PriceAnswer(typing.TypedDict, total=False):
    """部品の prices の答えのうち、ここが読むフィールド。"""

    rates: Rates


class JudgedFacts(typing.TypedDict, total=False):
    """判断の記録の行の input のうち、結果を結ぶ所が読むフィールド。key は判断の鍵（<会話の id>/…）。"""

    key: object


class JudgedAnswer(typing.TypedDict, total=False):
    """判断の記録の行の output のうち、結果を結ぶ所が読むフィールド。error は答えられなかった判断にだけ在る。"""

    action: RentAction
    error: str
    rent: object


class RentRecord(typing.TypedDict, total=False):
    """部品の判断の記録の 1 行（rentx.records）。"""

    scene: RentScene | typing.Literal["decide"]   # 部品のほかの場面の行も同じ記録に在る
    ts: str
    input: JudgedFacts
    output: JudgedAnswer


class OutcomeCount(typing.TypedDict, total=False):
    """部品の outcome の答え。足した行の数と、前から在って飛ばした行の数。"""

    recorded: int
    duplicates: int


class OutcomeDetail(typing.TypedDict):
    """結果の行に添える、判断の答えと待ちの長さ（秒）。"""

    action: RentAction | None
    gap: float | None


class Outcome(typing.TypedDict):
    """閉じた待ちの結果。paid は払った額、alternative はほかを選んだときの額（見積もれなければ None）。"""

    paid: float
    alternative: float | None
    detail: OutcomeDetail


class OutcomeRow(Outcome):
    """部品に渡す結果の行。"""

    key: str


class RequestRow(typing.TypedDict):
    """会話の記録の要求 1 回（renttalk.turns）。life はこの要求の後のキャッシュの寿命（秒）、opens はターンを始めた文の直後の要求か。"""

    type: typing.Literal["request"]
    at: float
    model: str
    input: int
    write_1h: int
    write_5m: int
    read: int
    output: int
    life: int
    opens: bool


TurnKind = typing.Literal["ping", "ask", "real"]   # ターンの種類: keepalive の文・焦点の問い・ほか（本当のターン）
CompactHow = typing.Literal["judged", "cut", "auto", "person"]


class CompactRow(typing.TypedDict):
    """会話の記録の compact 1 回（renttalk.turns）。how は、部品の判断・区切り・自動・人のどれが打ったか。"""

    type: typing.Literal["compact"]
    at: float
    trigger: str | None
    pre: int
    post: int
    how: CompactHow


if typing.TYPE_CHECKING:
    TalkTurn = tuple[TurnKind | typing.Literal["compact", "clear"], RequestRow | CompactRow | SaidEvent]   # (種類, 行)。SaidEvent は /clear


class Wait(typing.TypedDict):
    """本当の要求の間の待ち（renttalk.Session.waits。フィールドの意味はそちら）。after と gap は、次の本当の要求が無ければどちらも None。"""

    before: RequestRow
    after: RequestRow | None
    gap: float | None
    warmers: list[tuple[str, RequestRow]]
    cut: bool


class WaitSum(typing.TypedDict):
    """待ちの長さと温めた物ごとの、keepalive の集計の行（renttalk.blank_waits）。"""

    waits: int
    sent: int
    sent_cost: float
    avoided: float
    avoided_low: float
    failed: int
    failed_sent_cost: float


class CompactCount(typing.TypedDict):
    """実際だけが打った compact の数。"""

    judged: int
    cut: int
    auto: int


class CompactSide(typing.TypedDict):
    """compact の線の片方の端での集計（フィールドの意味は renttalk.Session.compacts）。net と break_even_redo は、数え終えてから足す。"""

    count: CompactCount
    cold: int
    shared: int
    summary: float
    first: float
    kept: float
    base_auto: int
    base_summary: float
    base_first: float
    net: typing.NotRequired[float]
    break_even_redo: typing.NotRequired[float | None]


class CompactSides(typing.TypedDict):
    """線の下の端と上の端の集計。"""

    low: CompactSide
    high: CompactSide


class BaseWorld(typing.TypedDict):
    """部品の無かった世界の compact の見積もりに使う値（rentfx._base_world）。トークンと、見た自動の compact の数。"""

    seen_line: int
    auto_post: int
    auto_seen: int
    turn_new: int
    rebuild: int
    rebuild_over_summary: int | None


class CompactEffect(CompactSides, BaseWorld):
    """集計の compact の部分。"""


class Band(typing.TypedDict):
    """額の下の端と上の端（ドル）。"""

    low: float
    high: float


class Expired(typing.TypedDict):
    """温めずに寿命を超えた待ちの数と、そのうち書き直した数・割合。"""

    rewrote: int
    waits: int
    share: float | None


class KeepaliveEffect(typing.TypedDict):
    """集計の keepalive の部分。rows の鍵は「<待ちの長さ>・<温めた物>」。"""

    rows: dict[str, WaitSum]
    total: WaitSum
    net: Band
    expired_without_warming: Expired


class AskedEffect(typing.TypedDict):
    """焦点を問うたターンの要求の数と額。"""

    turns: int
    cost: float


class Recorded(OutcomeCount):
    """判断の記録に結果の行を足した結末。keyless は鍵の無い判断の数、why は足せなかった訳。"""

    keyless: int
    why: str | None


class Effect(typing.TypedDict):
    """--rent-effect の集計の点（rentfx.measure）。形の説明は docs/rent-effect.md の「出力」。outcomes は rentfx.main が足す。"""

    since: str
    until: str
    sessions: int
    keepalive: KeepaliveEffect
    asks: AskedEffect
    linger: float
    compact: CompactEffect
    net: Band
    unknown_models: dict[str, str]
    outcomes: typing.NotRequired[Recorded]
