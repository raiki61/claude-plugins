"""会話 1 つの記録の上で、借りるか買うかの部品（rent-or-buy）が足した・変えた物と、部品の無かった世界の差を測る（--rent-effect の部品）。

会話の記録の出来事（会話の口の talk_events）をターンの種類ごとの要求に分け（turns）、待ちの間に送った keepalive の得と、打った compact の
得失を会話ごとに数える（Session）。期間の全部の会話をまとめて出すのは rentfx.py。指標の定義は docs/rent-effect.md。
"""

from __future__ import annotations

import dataclasses
import math
import typing

from kit.outcome import Refused
import rentx
from ports import chat
import wakenames

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from talktypes import Event, RequestEvent, SaidEvent
    from collections.abc import Callable, Iterable
    from renttypes import CompactRow, CompactSide, PriceAnswer, RateName, Rates, RequestRow, TalkTurn, TurnKind, Wait, WaitSum
    AskPrices = Callable[[str], PriceAnswer | Refused]   # モデルの名前 → 部品の答えか、答えられない訳

# 会話の記録の中で、待ち受けが渡した文を見分ける印（試験 test_rentfx が、今の文に含まれることを確かめる）
ASK_MARK = "good time to compact"                      # compact の焦点の問い（wake_compact.CONSULT_TEXT。前の版のターンの終わりの問いも同じ字を持つ）
PING_HEAD = "keepalive"                                # keepalive の文の頭（rolelaunch.KEEPALIVE_TEXT。10-23 の版は「（keepalive: …」）
JUDGED_MARK = "費用の判断で会話を compact した"         # 部品の判断で打った compact の後の続き（wake_compact._resumed）
CUT_MARK = "区切り〔--compact〕で会話を compact した"   # 区切りで打った compact の後の続き（同じ）
MARKS = (ASK_MARK, PING_HEAD, JUDGED_MARK, CUT_MARK)

FIVE_MIN, HOUR = 300, 3600
WARM_SHARE = 0.5      # 要求の文脈のうち読みがこの割合以上なら、キャッシュが生きていたと見る
BUCKETS = (("≤5分", FIVE_MIN), ("5分〜1時間", HOUR), ("1〜12時間", 12 * HOUR), ("12時間超", math.inf))
OPEN = "終わらなかった"   # 次の本当の要求が記録に無い待ち
RATE_NAMES: tuple[RateName, ...] = ("input", "write_5m", "write_1h", "read", "output")   # 額の付くトークンの種類


def context(r: RequestRow) -> int:
    return r["input"] + r["write_5m"] + r["write_1h"] + r["read"]


def fresh_part(r: RequestRow) -> int:
    return r["input"] + r["write_5m"] + r["write_1h"]


def was_warm(r: RequestRow) -> bool:
    return r["read"] >= WARM_SHARE * max(1, context(r))


class Prices:
    """モデルごとの 1 トークンの額（部品の prices）。引けないモデルの要求は数えず、その数を unknown に残す。"""

    def __init__(self, ask: AskPrices = rentx.prices) -> None:
        self.ask = ask
        self.rates: dict[str, Rates | None] = {}
        self.unknown: dict[str, str] = {}

    def of(self, model: str) -> Rates | None:
        if model not in self.rates:
            got = self.ask(model)
            if isinstance(got, Refused):
                self.rates[model], self.unknown[model] = None, got.why
            else:
                self.rates[model] = got.get("rates")
        return self.rates[model]

    def cost(self, r: RequestRow) -> float:
        p = self.of(r["model"])
        return 0.0 if p is None else sum(r[k] * p[k] for k in RATE_NAMES)

    def rate(self, r: RequestRow, name: RateName) -> float:
        p = self.of(r["model"])
        return 0.0 if p is None else p[name]


def _turn_kind(e: SaidEvent) -> TurnKind:
    """said の出来事が始めるターンの種類（ask・ping・real）。hook の文だけが ask か ping になる。"""
    if e["by"] == "hook" and ASK_MARK in e["text"]:
        return "ask"
    if e["by"] == "hook" and e["text"].lstrip("（(").startswith(PING_HEAD):
        return "ping"
    return "real"


def _mark_how(pending: CompactRow | None, e: SaidEvent) -> None:
    """compact の後に続くフックの文 e の印で、その compact pending の種類 how を決め直す。"""
    if pending is not None and e["by"] == "hook":
        text = e["text"]
        pending["how"] = "judged" if JUDGED_MARK in text else "cut" if CUT_MARK in text else pending["how"]


def _life_after(e: RequestEvent, before: int) -> int:
    """要求 e の後のキャッシュの寿命の秒。何も書かない要求は before のまま。"""
    if e["write_1h"] or e["write_5m"]:
        return HOUR if e["write_1h"] else FIVE_MIN
    return before


def turns(events: Iterable[Event]) -> list[TalkTurn]:
    """出来事を要求ごとに (要求, そのターンの種類) にする。種類は ping（keepalive の文で始まったターン）・ask（焦点の問いで始まった
    ターン）・real（ほか）。compact は ("compact", 出来事) で並べ、その種類（judged・cut・auto・person）は後に続く文の印で決める。
    /clear は ("clear", 出来事)。要求には life（キャッシュの寿命の秒。その要求か前の要求のうち、最後に書いた物の書き込みの寿命）と、
    opens（ターンを始めた文の直後の要求か）を足す。"""
    out: list[TalkTurn] = []
    pending: CompactRow | None = None
    kind: TurnKind = "real"
    life, opens = HOUR, False
    for e in events:
        at = e["at"]
        if at is None:   # 時刻の無い行は待ちの長さを測れない
            continue
        if e["type"] == "said":
            opens = True
            kind = _turn_kind(e)
            _mark_how(pending, e)
            if e["by"] == "command" and e["text"] == chat.CLEAR:
                out.append(("clear", e))
        elif e["type"] == "compact":
            pending = {**e, "at": at, "how": "auto" if e["trigger"] == "auto" else "person"}
            out.append(("compact", pending))
        elif e["type"] == "request":
            pending = None if kind == "real" else pending
            life = _life_after(e, life)
            out.append((kind, {**e, "at": at, "life": life, "opens": opens}))
            opens = False
    return out


def _bucket(gap: float | None) -> str:
    return OPEN if gap is None else next(name for name, top in BUCKETS if gap <= top)


def blank_waits() -> WaitSum:
    return {"waits": 0, "sent": 0, "sent_cost": 0.0, "avoided": 0.0, "avoided_low": 0.0, "failed": 0, "failed_sent_cost": 0.0}


class Session:
    """1 つの会話の記録の上の比べ。"""

    def __init__(self, sid: SessionId, rows: list[TalkTurn], prices: Prices, since: float, until: float) -> None:
        self.sid, self.rows, self.p, self.since, self.until = sid, rows, prices, since, until

    def within(self, t: float | None) -> bool:
        return t is not None and self.since <= t < self.until

    def write_rate(self, r: RequestRow) -> float:
        return self.p.rate(r, "write_1h" if r["life"] == HOUR else "write_5m")

    def waits(self) -> list[Wait]:
        """本当の要求の間の待ちごとに {before, after（次の本当の要求。無ければ None）, gap, warmers（その間の ping・ask の要求）,
        cut（間に compact か /clear が在ったか。在れば after は作り直した文脈を読むので、寿命の比べに使わない）}。"""
        out: list[Wait] = []
        last: RequestRow | None = None
        between: list[tuple[str, RequestRow]] = []
        cut = False
        for kind, r in self.rows:
            if r["type"] != "request":   # compact か /clear
                cut = True
            elif kind in ("ping", "ask"):
                between.append((kind, r))
            elif kind == "real":
                if last is not None:
                    out.append({"before": last, "after": r, "gap": r["at"] - last["at"], "warmers": between, "cut": cut})
                last, between, cut = r, [], False
        if last is not None:
            out.append({"before": last, "after": None, "gap": None, "warmers": between, "cut": cut})
        return out

    def linger(self) -> float:
        """送った keepalive と問いのターンが文脈に足したトークンを、後の本当の要求が読み続けた額（compact・/clear まで）。"""
        total, carried = 0.0, 0
        prev: RequestRow | None = None
        for kind, r in self.rows:
            if r["type"] != "request":   # compact か /clear
                carried = 0
                continue
            if kind in ("ping", "ask") and prev is not None:
                carried += max(0, context(r) + r["output"] - context(prev) - prev["output"])
            elif kind == "real" and self.within(r["at"]) and carried:
                total += carried * (self.p.rate(r, "read") if was_warm(r) else self.write_rate(r))
            prev = r
        return total

    def keepalive(self, table: dict[str, WaitSum], rewrote: list[int]) -> None:
        """待ちの長さと温めた物ごとの表に足す。rewrote は温めなかった待ちで寿命を超えた物の [書き直した数, 数]。
        - avoided: 寿命を超えた待ちの後の要求が実際は読めた（WARM_SHARE）とき、読んだトークンを書き直さずに完了した額
        - failed・failed_sent_cost: 寿命を超えた待ちで、送ったのに後の要求が書き直した数と、その待ちで送った額（両方払った分）"""
        for w in self.waits():
            if not self.within(w["before"]["at"]):
                continue
            pings = [r for k, r in w["warmers"] if k == "ping"]
            warmer = "keepalive" if pings else "問いだけ" if w["warmers"] else None
            life, after, gap = w["before"]["life"], w["after"], w["gap"]
            if warmer is None:
                if after is not None and gap is not None and not w["cut"] and gap > life:
                    rewrote[0] += not was_warm(after)
                    rewrote[1] += 1
                continue
            row = table.setdefault(f"{_bucket(gap)}・{warmer}", blank_waits())
            sent = sum(self.p.cost(r) for r in pings)
            row["waits"] += 1
            row["sent"] += len(pings)
            row["sent_cost"] += sent
            if after is None or gap is None or w["cut"] or gap <= life:
                continue
            if was_warm(after):
                row["avoided"] += after["read"] * (self.write_rate(w["before"]) - self.p.rate(after, "read"))
            else:
                row["failed"] += 1
                row["failed_sent_cost"] += sent

    def asks(self) -> tuple[int, float]:
        """問いのターンの数と額（問いの答えで compact したか延ばしたかは数えない。compact は compacts が数える）。"""
        reqs = [r for k, r in self.rows if r["type"] == "request" and k == "ask" and self.within(r["at"])]
        return len(reqs), sum(self.p.cost(r) for r in reqs)

    def turn_news(self) -> list[int]:
        """ターンの最初の本当の要求のうち、読めて、compact か /clear の直後でない物の新しい部分（ターンを始めた文と前の答えなど、
        どちらの世界でも書く分）。"""
        out: list[int] = []
        after_cut = False
        for kind, r in self.rows:
            if r["type"] != "request":   # compact か /clear
                after_cut = True
                continue
            if kind == "real" and r["opens"] and not after_cut and self.within(r["at"]) and was_warm(r):
                out.append(fresh_part(r))
            after_cut = False
        return out

    def rebuilds(self, g: int) -> list[tuple[str, int, int]]:
        """compact ごとに (種類, 縮めた後の最初の本当の要求の文脈 − ターンの分 g, 要約 post)。要約のほかに、Claude Code が compact の後に足し直す物
        （指示ファイル・読んでいたファイル・スキルの一覧など）も入る、compact の後に書き直す大きさ。"""
        out: list[tuple[str, int, int]] = []
        c: CompactRow | None = None
        for kind, r in self.rows:
            if r["type"] == "compact":
                c = r
            elif r["type"] == "said":   # /clear
                c = None
            elif c is not None and kind == "real":
                out.append((c["how"], context(r) - min(fresh_part(r), g), c["post"]))
                c = None
        return out

    def compacts(self, out: CompactSide, base: Baseline) -> None:
        """部品の無かった世界（基準）の文脈を、実際の文脈との差 delta で追い、compact の得失を out に足す（docs/rent-effect.md の「compact」）。
        base（Baseline）は、部品の無かった世界の compact の見積もり。
        実際の compact のうち、基準でも同じ所で打つ物（人の compact・基準の文脈が COMPACT_FLOOR 以上の区切り・delta が 0 以上のときの自動）は
        delta を 0 に戻して差に数えない。ほか（部品の判断・基準の文脈が COMPACT_FLOOR 未満の区切り・基準ではまだ線に着かない自動）は、実際
        だけが打つ compact で、その後の最初の本当の要求で、基準の文脈を「前の文脈 pre + ターンの分」にする（ターンの分は、その要求の新しい
        部分と turn_new の小さい方。turn_new はターンの最初の要求の新しい部分の中央値）。基準の文脈（実際の文脈 + delta）が auto_line に着いた本当の要求の
        前で、基準だけが自動の compact を打ち、基準の文脈を rebuild（実際の自動の compact の後に書き直した大きさの中央値）とその要求の新しい
        部分にする（delta は負になりうる。早く縮めた世界は次も早く縮める）。
        - summary・base_summary: 実際だけ・基準だけが打った compact の要約の見積もり（前の文脈を読み、要約 post か auto_post を書き出す額）
        - first: 実際だけが compact した後の最初の要求の、基準の額（前の文脈を読み〔寿命の内なら〕、ターンの分を書く）− 実際の額
        - base_first: 基準だけが compact した後の最初の要求の、基準の額（全部を書く）− 実際の額
        - kept: ほかの本当の要求の delta × 単価（読めた要求は読み、書き直した要求は書き込みの単価）
        差はどれも「基準の額 − 実際の額」で、正なら部品が安くした。"""
        walk = _CompactWalk(self, out, base)
        for kind, r in self.rows:
            if r["type"] == "said":   # /clear
                walk.reset()
            elif r["type"] == "compact":
                walk.on_compact(r)
            elif kind == "real":
                walk.on_real(r)
            else:
                walk.prev = r


@dataclasses.dataclass(frozen=True)
class Baseline:
    """部品の無かった世界の compact の見積もり。auto_line は自動の compact を打つ文脈の線、auto_post はその要約、turn_new はターンの最初の要求の
    新しい部分、rebuild は自動の compact の後に書き直す大きさ（どれもトークン）。"""
    auto_line: int
    auto_post: int
    turn_new: int
    rebuild: int


@dataclasses.dataclass(frozen=True)
class _Step:
    """本当の要求 r を差の計算に読んだ値。ctx は文脈の量、warm はキャッシュが生きていたか、turn はターンの分、p_r・p_w は読みと書き込みの
    単価、actual は実際の額。"""
    r: RequestRow
    ctx: int
    warm: bool
    turn: int
    p_r: float
    p_w: float
    actual: float


class _CompactWalk:
    """Session.compacts の 1 回分の歩き。基準の文脈との差 delta と、実際だけが打った compact の後の状態（fresh_a・fresh_b）、
    直前の要求 prev を持ち、行ごとの段（clear・compact・本当の要求）で更新して out に足す。"""

    def __init__(self, sess: Session, out: CompactSide, base: Baseline) -> None:
        self.s, self.out, self.base = sess, out, base
        self.delta = 0
        self.fresh_a: tuple[CompactRow, RequestRow | None, int] | None = None   # (compact, その前の要求, その時の delta)
        self.fresh_b = False
        self.prev: RequestRow | None = None

    def reset(self) -> None:
        """基準と実際がそろった（clear か、基準でも同じ所で打つ compact の後）。delta と実際だけの compact の印を戻す。"""
        self.delta, self.fresh_a, self.fresh_b = 0, None, False

    def on_compact(self, r: CompactRow) -> None:
        """compact の行。基準でも打つ物は差に数えず戻し、ほか（実際だけが打つ物）は要約の額を足して fresh_a に覚える。"""
        out, prev, fresh_a = self.out, self.prev, self.fresh_a
        inside = self.s.within(r["at"])
        # 間に本当の要求の無い 2 回目の compact は、基準の前の文脈（pre + delta）と最後に触れた要求を 1 回目の物のまま持つ
        d = self.delta if fresh_a is None else fresh_a[0]["pre"] + fresh_a[2] - r["pre"]
        if r["how"] == "person" or r["how"] == "cut" and r["pre"] + d >= wakenames.COMPACT_FLOOR or r["how"] == "auto" and d >= 0:
            out["shared"] += inside
            self.reset()
            return
        if inside and prev is not None:
            # 要約の要求は、キャッシュが生きていれば前の文脈を読み、切れていれば書き直す（Claude Code の prompt caching の文書）
            cold = r["at"] - prev["at"] > prev["life"]
            out["count"][r["how"]] += 1
            out["cold"] += cold
            out["summary"] += r["pre"] * self.s.p.rate(prev, "write_5m" if cold else "read") + r["post"] * self.s.p.rate(prev, "output")
        self.fresh_a = (r, prev if fresh_a is None else fresh_a[1], d)

    def on_real(self, r: RequestRow) -> None:
        """本当の要求の行。delta を更新し（基準だけの自動 compact を含む）、差を first・base_first・kept のどれかのキーに足して状態を戻す。"""
        inside, step = self.s.within(r["at"]), self._read(r)
        self._advance(step, inside)
        diff, slot = self._diff(step)
        if inside:
            self.out[slot] += diff
        self.fresh_a, self.fresh_b, self.prev = None, False, r

    def _read(self, r: RequestRow) -> _Step:
        """本当の要求 r の _Step。"""
        s = self.s
        p_r = s.p.rate(r, "read")
        actual = r["input"] * s.p.rate(r, "input") + r["write_5m"] * s.p.rate(r, "write_5m") \
            + r["write_1h"] * s.p.rate(r, "write_1h") + r["read"] * p_r
        return _Step(r, context(r), was_warm(r), min(fresh_part(r), self.base.turn_new), p_r, s.write_rate(r), actual)

    def _advance(self, step: _Step, inside: bool) -> None:
        """この要求の前までの delta を決める。実際だけが compact した後なら基準の文脈を組み直し、基準が自動の線に着けば基準だけが自動 compact を打つ。"""
        out, fresh_a, r, ctx = self.out, self.fresh_a, step.r, step.ctx
        if fresh_a is not None:
            self.delta = fresh_a[2] + fresh_a[0]["pre"] + step.turn - ctx
        if not self.fresh_b and ctx + self.delta >= self.base.auto_line:
            if inside:
                out["base_auto"] += 1
                out["base_summary"] += (ctx + self.delta) * step.p_r + self.base.auto_post * self.s.p.rate(r, "output")
            base_ctx = self.base.rebuild + (step.turn if fresh_a else fresh_part(r))
            self.delta, self.fresh_b = base_ctx - ctx, True

    def _diff(self, step: _Step) -> tuple[float, typing.Literal["first", "base_first", "kept"]]:
        """(基準の額 − 実際の額, 足す先のキー)。実際だけが compact した後は first、基準だけは base_first、ほかは kept。"""
        if self.fresh_a is not None and not self.fresh_b:
            c, before, was = self.fresh_a
            alive = before is not None and step.r["at"] - before["at"] <= before["life"]
            return (c["pre"] + was) * (step.p_r if alive else step.p_w) + step.turn * step.p_w - step.actual, "first"
        if self.fresh_b:
            return (step.ctx + self.delta) * step.p_w - step.actual, "base_first"
        return self.delta * (step.p_r if step.warm else step.p_w), "kept"
