#!/usr/bin/env python3
"""入口の --rent-effect（借りるか買うかの部品〔rent-or-buy〕が効いたかの集計の点）。dispatch.py の一部で、landorder.py と同じ入口の層に置く。

期間を渡すと、会話の記録（会話の口の talk_files・talk_events）を読み、部品が足した・変えた物を、部品の無かった世界（keepalive は
送らない、compact は区切りで文脈が wakenames.COMPACT_FLOOR 以上のときと自動の compact だけ）と同じ記録の上で比べた差を出す。
指標の定義・分け方・比べる基準・見積もれない物の前提は docs/rent-effect.md。数え方を変えるときはそちらも直す。
閉じた待ちの結果は、部品の判断の記録の鍵（wake_compact.decision_key）に結果の行として足す（rent-or-buy outcome。同じ鍵は重ねない）。
"""

from __future__ import annotations

import calendar
import json
import time
import typing

from kit.outcome import Refused
import renttalk
import rentx
from kit import timex
from ports import chat, chat_talk

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from collections.abc import Iterable, Mapping, Sequence
    from renttypes import (AskedEffect, BaseWorld, CompactSide, CompactSides, Effect, JudgedAnswer, JudgedFacts, KeepaliveEffect, Outcome,
                           OutcomeCount, OutcomeRow, RentRecord, WaitSum)

# 期間に自動の compact が 1 回も無いときの、基準の世界の自動の compact の線の下の端。会社の形の既定の割合（autoCompactPercent）×
# モデルの窓（chat.AUTO_COMPACT_PCT_DEFAULT・chat.MODEL_WINDOW。今は 50% × 1M = 50 万）。モデルの窓が広がれば一緒に上がる
BASE_AUTO_LINE = chat.MODEL_WINDOW * chat.AUTO_COMPACT_PCT_DEFAULT // 100
# 線の上の端: 窓をモデルの上限まで使ったときに Claude Code が打つ所（今は 1M − 約 3.3 万 = 約 967K。chat.AUTO_COMPACT_BUFFER の注の文書）
DEFAULT_LINE = chat.MODEL_WINDOW - chat.AUTO_COMPACT_BUFFER


def _median(xs: Iterable[int]) -> int | None:
    line = sorted(xs)
    return line[len(line) // 2] if line else None


def _comp_blank() -> CompactSide:
    return {"count": {"judged": 0, "cut": 0, "auto": 0}, "cold": 0, "shared": 0, "summary": 0.0, "first": 0.0, "kept": 0.0,
            "base_auto": 0, "base_summary": 0.0, "base_first": 0.0}


def lines_of(s: renttalk.Session, seen_line: int) -> tuple[int, int]:
    """基準の世界の自動の compact の線の幅 (下, 上)。会話に実際の自動の compact が在ればその pre の中央値（上も下も同じ）。無ければ、
    下は全体の中央値 seen_line と、その会話で縮まずに着いた最大の文脈の大きい方（線はそれより上に在る）、上は線を書いていない会話の
    既定 DEFAULT_LINE（線を書いたかは記録から読めない）。"""
    own = _median([r["pre"] for _, r in s.rows if r["type"] == "compact" and r["how"] == "auto"])
    if own:
        return own, own
    top = max([renttalk.context(r) for k, r in s.rows if r["type"] == "request" and k == "real"] or [0])
    return max(seen_line, top), max(DEFAULT_LINE, top)


def _read_sessions(files: Mapping[SessionId, str], prices: renttalk.Prices, since: float, until: float) -> dict[str, renttalk.Session]:
    """部品の文の印の在る会話の記録を読む。{会話の id: Session}（id の順）。"""
    out: dict[str, renttalk.Session] = {}
    for sid, path in sorted(files.items()):
        events = chat_talk.talk_events(path, renttalk.MARKS)
        if events is not None:
            out[sid] = renttalk.Session(sid, renttalk.turns(events), prices, since, until)
    return out


def _base_world(sessions: Sequence[renttalk.Session]) -> BaseWorld:
    """部品の無かった世界の compact の見積もりに使う、期間の全部の会話から取る値。返す表の鍵は measure の compact と同じ名前。"""
    compacts = [r for s in sessions for _, r in s.rows if r["type"] == "compact"]
    autos = [r for r in compacts if r["how"] == "auto"]
    # 基準の世界の自動の compact の後の文脈は、実際の自動の compact の post の中央値（無ければ compact 全部の post の中央値）
    auto_post = _median([c["post"] for c in autos]) or _median([r["post"] for r in compacts]) or 0
    # ターンの分 g と、compact の後に書き直す大きさ（実際の自動の compact の物の中央値。無ければ compact の全部、それも無ければ要約）
    g = _median([n for s in sessions for n in s.turn_news()]) or 0
    built = [b for s in sessions for b in s.rebuilds(g)]
    return {"seen_line": _median([c["pre"] for c in autos]) or BASE_AUTO_LINE, "auto_post": auto_post, "auto_seen": len(autos), "turn_new": g,
            "rebuild": _median([n for how, n, _ in built if how == "auto"]) or _median([n for _, n, _ in built]) or auto_post,
            "rebuild_over_summary": _median([n - post for _, n, post in built])}


def _compact_effect(sessions: Iterable[renttalk.Session], base: BaseWorld, asked_cost: float) -> CompactSides:
    """compact の線の下と上それぞれの集計 {"low", "high"}。asked_cost は焦点を問うたターンの費用。"""
    comp: CompactSides = {"low": _comp_blank(), "high": _comp_blank()}
    sides = (comp["low"], comp["high"])
    for s in sessions:
        for side, line in zip(sides, lines_of(s, base["seen_line"])):
            s.compacts(side, renttalk.Baseline(line, base["auto_post"], base["turn_new"], base["rebuild"]))
    for c in sides:
        net = c["net"] = c["kept"] + c["first"] + c["base_first"] + c["base_summary"] - c["summary"] - asked_cost
        n_comp = c["count"]["judged"] + c["count"]["cut"]
        c["break_even_redo"] = net / n_comp if n_comp else None
    return comp


def _keepalive_effect(sessions: Iterable[renttalk.Session]) -> KeepaliveEffect:
    """keepalive の集計（measure の keepalive）。"""
    table: dict[str, WaitSum] = {}
    rewrote = [0, 0]
    for s in sessions:
        s.keepalive(table, rewrote)
    share = rewrote[0] / rewrote[1] if rewrote[1] else None
    for row in table.values():
        row["avoided_low"] = row["avoided"] * (share if share is not None else 0)
    rows = table.values()
    total: WaitSum = {"waits": sum(r["waits"] for r in rows), "sent": sum(r["sent"] for r in rows),
                      "sent_cost": sum(r["sent_cost"] for r in rows), "avoided": sum(r["avoided"] for r in rows),
                      "avoided_low": sum(r["avoided_low"] for r in rows), "failed": sum(r["failed"] for r in rows),
                      "failed_sent_cost": sum(r["failed_sent_cost"] for r in rows)}
    return {"rows": dict(sorted(table.items())), "total": total,
            "net": {"low": total["avoided_low"] - total["sent_cost"], "high": total["avoided"] - total["sent_cost"]},
            "expired_without_warming": {"rewrote": rewrote[0], "waits": rewrote[1], "share": share}}


def measure(since: float, until: float, home: str | None = None, prices: renttalk.Prices | None = None, files: Mapping[SessionId, str] | None = None) -> tuple[Effect, dict[str, renttalk.Session]]:
    """期間 [since, until)（秒）の集計の点。返す表の形は docs/rent-effect.md の「出力」。"""
    p = prices or renttalk.Prices()
    by_id = _read_sessions(files if files is not None else chat_talk.talk_files(home, since), p, since, until)
    sessions = list(by_id.values())
    keep = _keepalive_effect(sessions)
    asked = [s.asks() for s in sessions]
    asks: AskedEffect = {"turns": sum(n for n, _ in asked), "cost": sum((cost for _, cost in asked), 0.0)}
    base = _base_world(sessions)
    comp = _compact_effect(sessions, base, asks["cost"])
    linger = sum((s.linger() for s in sessions), 0.0)
    nets = sorted((comp["low"]["net"], comp["high"]["net"]))
    return {"since": timex.utc(since), "until": timex.utc(until), "sessions": len(sessions), "keepalive": keep, "asks": asks, "linger": linger,
            "compact": {**comp, **base},
            "net": {"low": keep["net"]["low"] - linger + nets[0], "high": keep["net"]["high"] - linger + nets[1]},
            "unknown_models": p.unknown}, by_id


def outcomes(sessions: Mapping[str, renttalk.Session], records: Iterable[RentRecord], prices: renttalk.Prices) -> tuple[list[OutcomeRow], int]:
    """判断の記録の行（鍵の付いた keepalive と compact）に結ぶ結果の行。閉じた待ちの物だけ。返すのは (行の並び, 鍵の無い判断の数)。"""
    out: list[OutcomeRow] = []
    keyless = 0
    for row in records:
        scene = row.get("scene")
        facts: JudgedFacts = row.get("input") or {}
        said: JudgedAnswer = row.get("output") or {}
        if scene is None or scene not in ("keepalive", "compact") or said.get("error"):
            continue
        key = facts.get("key")
        if not isinstance(key, str):
            keyless += 1
            continue
        s = sessions.get(key.split("/", 1)[0])
        at = _epoch(row.get("ts"))
        if s is None or at is None:
            continue
        got = _outcome(s, scene, said, at, prices)
        if got is not None:
            out.append({"key": key, **got})
    return out, keyless


def _epoch(text: object) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def _outcome(s: renttalk.Session, scene: str, said: JudgedAnswer, at: float, p: renttalk.Prices) -> Outcome | None:
    w = next((w for w in s.waits() if w["after"] and w["before"]["at"] <= at < w["after"]["at"]), None)
    if w is None or w["cut"] and scene == "keepalive":
        return None
    after = w["after"]
    assert after is not None   # 次の要求の在る待ちだけを上で選んだ
    if scene == "compact":
        return {"paid": 0.0, "alternative": None, "detail": {"action": said.get("action"), "gap": w["gap"]}}
    prev = max([w["before"]] + [r for _, r in w["warmers"] if r["at"] <= at], key=lambda r: r["at"])
    life = prev["life"]
    w_rate = s.write_rate(prev)
    lapse = after["read"] * (w_rate - p.rate(after, "read")) if after["at"] > prev["at"] + life else 0.0
    if said.get("action") == "rent":
        sent = next((r for k, r in w["warmers"] if k == "ping" and r["at"] > at), None)
        return {"paid": p.cost(sent) if sent else 0.0, "alternative": lapse, "detail": {"action": "rent", "gap": w["gap"]}}
    need = int((after["at"] - prev["at"]) // life)
    rewrite = 0.0 if renttalk.was_warm(after) else p.cost(after)
    rent = said.get("rent")
    return {"paid": rewrite, "alternative": need * rent if isinstance(rent, (int, float)) else None, "detail": {"action": "buy", "gap": w["gap"]}}


def _money(x: float) -> str:
    return f"${x:,.2f}"


def render(got: Effect) -> str:
    """集計の点を人が読む行にする。"""
    ka, comp = got["keepalive"], got["compact"]
    ex = ka["expired_without_warming"]
    lines = [f"期間 {got['since']} 〜 {got['until']}（読んだ会話 {got['sessions']} 本）", "",
             "keepalive（待ちの長さ・温めた物: 待ち / 送った数 / 送った額 / 避けた書き直し 下〜上 / 送ったのに書き直した数・その待ちで送った額）"]
    for name, r in ka["rows"].items():
        lines.append(f"- {name}: {r['waits']} / {r['sent']} / {_money(r['sent_cost'])} / "
                     f"{_money(r['avoided_low'])}〜{_money(r['avoided'])} / {r['failed']}・{_money(r['failed_sent_cost'])}")
    share = "測れない" if ex["share"] is None else f"{ex['share']:.0%}"
    lines += [f"- 温めずに寿命を超えた待ち {ex['waits']} 本のうち、書き直した割合 {share}（避けた額の下の端に掛ける）",
              f"- keepalive の差（避けた額 − 送った額）: {_money(ka['net']['low'])}〜{_money(ka['net']['high'])}", "",
              f"送った文と答えが文脈に残って読まれた額: {_money(got['linger'])}", "",
              f"compact（基準の世界の自動の compact の線の、下の端 / 上の端。線は会話の実際の自動の compact の中央値か、無ければ下は全体の"
              f"中央値 {comp['seen_line']} とその会話の最大の文脈の大きい方、上は {DEFAULT_LINE}。基準の自動の compact の要約 {comp['auto_post']}）",
              f"- compact の後に書き直す大きさ（縮めた後の最初の本当の要求の文脈 − ターンの分 {comp['turn_new']}）: {comp['rebuild']}（実際の自動の "
              f"compact の中央値。無ければ compact 全部の中央値、それも無ければ要約。基準だけが打つ compact の後の文脈）。要約より大きい分の中央値 {comp['rebuild_over_summary']}",
              f"- 問いのターン {got['asks']['turns']} 要求・{_money(got['asks']['cost'])}"]
    for edge, c in (("下", comp["low"]), ("上", comp["high"])):
        lines += [f"- {edge}の端: 実際だけが打った compact（部品の判断 {c['count']['judged']}・区切り "
                  f"{c['count']['cut']}・自動 {c['count']['auto']}。両方で打った {c['shared']}）の要約 {_money(c['summary'])}"
                  f"（うちキャッシュの切れた後 {c['cold']} 回）"
                  f"・基準だけが打った自動の compact {c['base_auto']} 回の要約 {_money(c['base_summary'])}"
                  f"・縮めた後の最初の要求の差 {_money(c['first'])}（基準だけ {_money(c['base_first'])}）"
                  f"・文脈の大きさの差 {_money(c['kept'])}・計 {_money(c['net'])}"
                  + ("" if c["break_even_redo"] is None else f"（部品の compact 1 回あたり {_money(c['break_even_redo'])} を超えるやり直しで損）")]
    lines += ["",
              f"部品が無かった世界との差（得が正）: {_money(got['net']['low'])}〜{_money(got['net']['high'])}"]
    if got["unknown_models"]:
        lines.append("単価を引けず数えなかったモデル: " + "、".join(sorted(got["unknown_models"])))
    if "outcomes" in got:
        o = got["outcomes"]
        lines.append(f"判断の記録の結果の行: 足した {o.get('recorded', 0)}・前から在った {o.get('duplicates', 0)}・"
                     f"鍵の無い昔の判断 {o['keyless']}" + (f"（{o['why']}）" if o.get("why") else ""))
    return "\n".join(lines)


def main(since: str | None, until: str | None, as_json: bool = False, home: str | None = None) -> int:
    """--rent-effect の本体。since・until は YYYY-MM-DDTHH:MM:SSZ の字（until を省けば今）。"""
    now = time.time()
    t0 = _epoch(since) if since else now - 7 * 86400
    t1 = _epoch(until) if until else now
    if t0 is None or t1 is None or t0 >= t1:
        print("止めた: --since・--until は YYYY-MM-DDTHH:MM:SSZ の字で、--since が前")
        return 2
    p = renttalk.Prices()
    got, sessions = measure(t0, t1, home, p)
    records = rentx.records(timex.utc(t0), timex.utc(t1))
    rows, keyless = outcomes(sessions, [] if isinstance(records, Refused) else records, p)
    none_added: OutcomeCount = {"recorded": 0, "duplicates": 0}
    written = rentx.outcome(rows) if rows else none_added
    why = next((x.why for x in (records, written) if isinstance(x, Refused)), None)
    got["outcomes"] = {**(none_added if isinstance(written, Refused) or not written else written), "keyless": keyless, "why": why}
    print(json.dumps(got, ensure_ascii=False, indent=1) if as_json else render(got))
    return 0
