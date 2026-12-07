#!/usr/bin/env python3
"""claude-plugins の部署の会話の、タスク 1 件あたりの費用・compact・やり直しの兆しを数える（業務改革の測り。タスク e1c4f1）。

会社の形の役「担当」と「作業」の autoCompactWindow（会話がこの長さに達したら自動で compact する）を 200000 から 100000 に
下げる前と後を、同じ物差しで比べるために置いた。2026-12-06 から会社の形は窓に対する割合（autoCompactPercent。50% で約 50 万）で書くが、
このスクリプトは線の値を持たず、記録の compact の前の文脈（preTokens）から効いていた線を読むので、そのまま使える。

タスクの区切り: 代表の clone の受信箱の台帳（.git/company/inbox/log.jsonl）の、タスクの行（kind が ask）と、そのタスクへの最初の
通った結果報告の行（kind が deliver で、行の ask がそのタスク番号、status が failed でない物）を組にする。数えるのは、結果報告を
送った会話（行の from.session）の、タスクの行の時刻（同じ会話の前の結果報告の方が後ならその時刻）から結果報告の時刻までの間。
役はタスクの行の to.role。期間（--since・--until）には結果報告の時刻で入れる。

タスクごとに出す物（要求は requestId で 1 回）:
- 費用: 入力・キャッシュの書き込み（5 分と 1 時間の和）・キャッシュの読み・出力のトークン（会話の記録の message.usage の実数）と、
  ドル（単価は rent-or-buy のコマンド `rent-or-buy prices <モデル>`。LiteLLM の値段表で、ccusage と同じ引き方。値段表に無いモデルの要求は
  ドルに入れず、回数を出す）。本体の会話とサブエージェント（<会話>/subagents/*.jsonl）を分けて持ち、和も出す
- compact: 本体の会話の compact_boundary の行の数（trigger が auto と manual）と、auto の compact の直前の文脈の長さ（preTokens）。
  preTokens の中央値で、その会話に効いていた autoCompactWindow がどちらかを確かめる
- 読み直し: compact より前に Read で開いたファイルを、同じタスクの compact より後にもう一度 Read で開いた数（compact の後の
  やり直しの兆し）。compact と関わりの無い読み直しとの区別のために、タスクの中の同じファイルの Read の 2 回目以降の数も出す
- 照合役の差し戻し: サブエージェントのうち、最後の文が needs_work で始まる物の数（inspector・初見の読み手などに、判定を頭に
  書かせている）

まとめ: 役ごとに、タスクの件数・ドルとトークンの中央値と平均・compact のあったタスクの割合と 1 件あたりの compact の数・
読み直しと差し戻しの 1 件あたりの数。費用は裾が重いので、中央値を主に見る。

使い方: python3 docs/reform/compact-window.py [--since 2026-11-05] [--until 2026-12-07] [--json <出力>]
（時刻は手元の時刻。2026-12-06T12:00 の形も可）
"""
import argparse
import collections
import datetime
import glob
import importlib.util
import json
import os
import statistics
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

_spec = importlib.util.spec_from_file_location(
    "dispatch_overhead", os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch-overhead.py"))
oh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oh)

ROLES = ("担当", "作業")


def rows():
    for path in oh.LOGS["claude-plugins"]:
        if not os.path.isfile(path):
            continue
        for line in open(path, encoding="utf-8", errors="replace"):  # 壊れたバイトの行は json で読めずに飛ばす
            try:
                yield json.loads(line)
            except ValueError:
                continue


def asks():
    """[(タスク番号, 役, 会話, 始まり, 終わり)]。終わりは最初の通った結果報告の時刻。"""
    sent, role, done = {}, {}, {}
    for r in rows():
        if r.get("kind") == "ask" and r.get("status") != "failed" and isinstance(r.get("id"), str):
            sent.setdefault(r["id"], r.get("at"))
            role.setdefault(r["id"], (r.get("to") or {}).get("role"))
        elif r.get("kind") == "deliver" and r.get("status") != "failed" and isinstance(r.get("ask"), str):
            sid = (r.get("from") or {}).get("session")
            if sid and r["ask"] not in done:
                done[r["ask"]] = (sid, r.get("at"))
    by_session = collections.defaultdict(list)
    for aid, (sid, end) in done.items():
        if aid in sent and isinstance(end, (int, float)) and isinstance(sent[aid], (int, float)):
            by_session[sid].append((end, aid))
    out = []
    for sid, ends in by_session.items():
        ends.sort()
        prev = None
        for end, aid in ends:
            start = sent[aid] if prev is None else max(sent[aid], prev)
            out.append((aid, role[aid], sid, start, end))
            prev = end
    return out


def ts(d):
    s = d.get("timestamp")
    if not isinstance(s, str):
        return None
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


# 単価は rent-or-buy の値段表（LiteLLM の表。ccusage と同じ引き方）を、コマンド `rent-or-buy prices <モデル>` で引く（呼ぶのは
# dispatch-overhead.py の rob_prices）。自前の表や、名前が合わないときの決め打ちは持たない。送る文が 10 万トークンを超えると上がる単価は、
# 出力の entry の LiteLLM の項目（名前の末尾が _above_100k_tokens）から取る（項目の名前と境は rent-or-buy/docs/design.md の 4.1 Prices）
FIELDS = {"input": "input_cost_per_token", "write_5m": "cache_creation_input_token_cost",
          "write_1h": "cache_creation_input_token_cost_above_1hr", "read": "cache_read_input_token_cost",
          "output": "output_cost_per_token"}
TIER_SUFFIX, TIER_LIMIT = "_above_100k_tokens", 100_000


class Price:
    def __init__(self, out):
        self.rates, self.entry = out["rates"], out.get("entry") or {}
        self.source, self.origin = out.get("source"), out.get("origin") or {}  # 出力の終わりに出す単価の出どころ

    def rate(self, kind, prompt_tokens=0):
        tier = FIELDS[kind] + TIER_SUFFIX
        if prompt_tokens > TIER_LIMIT and tier in self.entry:
            return self.entry[tier]
        return self.rates[kind]


_PRICE = {}


def price(model):
    """rent-or-buy の値段表の単価（知らないモデルは None で、ドルに足さずに数える）。"""
    if model not in _PRICE:
        out = oh.rob_prices(model)
        _PRICE[model] = None if out is None else Price(out)
    return _PRICE[model]


def usage_cost(d, price):
    """トークンは会話の記録の message.usage の実数をそのまま使う（字の数から推さない）。"""
    u = (d.get("message") or {}).get("usage") or {}
    cc = u.get("cache_creation") or {}
    w1h = cc.get("ephemeral_1h_input_tokens", 0) or 0
    w5m = cc.get("ephemeral_5m_input_tokens")
    if w5m is None:
        w5m = (u.get("cache_creation_input_tokens", 0) or 0) - w1h
    inp, rd, outp = u.get("input_tokens", 0) or 0, u.get("cache_read_input_tokens", 0) or 0, u.get("output_tokens", 0) or 0
    out = collections.Counter(input=inp, write=w5m + w1h, read=rd, output=outp)
    p = price((d.get("message") or {}).get("model"))
    if p is None:
        out["unpriced"] = 1
        return out
    prompt = inp + w5m + w1h + rd
    out["usd"] = (inp * p.rate("input", prompt) + w5m * p.rate("write_5m", prompt) + w1h * p.rate("write_1h", prompt)
                  + rd * p.rate("read", prompt) + outp * p.rate("output", prompt))
    return out


class Task:
    """1 件のタスクの間（start〜end）に出た要求・compact・読み直し・サブエージェントを数える。

    要求は requestId ごとに、記録の最後の行の usage を採る（1 つの要求は内容の塊ごとに何行も出て、途中の行の出力のトークンは
    少ない）。last は requestId → 最後の行（本体とサブエージェントで別の鍵の空間にはならないので、1 つの表で重ねて数えない）、
    where は requestId → "main" か "sub"。"""

    def __init__(self, start, end):
        self.start, self.end = start, end
        self.m = collections.Counter()
        self.pre = []
        self.last = {}
        self.where = {}
        self.last_epoch = {}     # ファイル → 最後に Read した時の compact の数
        self.epoch = 0

    def inside(self, d):
        t = ts(d)
        return t is not None and self.start <= t <= self.end

    def note_request(self, d, side):
        rid = d.get("requestId") or (d.get("message") or {}).get("id")
        if rid:
            self.last[rid] = d
            self.where.setdefault(rid, side)

    def read_main(self, path):
        for d in oh.read_jsonl(path):
            if d.get("isSidechain") or not self.inside(d):
                continue
            if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                self.compact(d.get("compactMetadata") or {})
            elif d.get("type") == "assistant":
                self.note_request(d, "main")
                self.reads(d)

    def compact(self, meta):
        trigger = meta.get("trigger") or "auto"
        self.m["compacts"] += 1
        self.m["compact_" + str(trigger)] += 1
        if trigger == "auto" and meta.get("preTokens"):
            self.pre.append(meta["preTokens"])
        self.epoch += 1

    def reads(self, d):
        for b in (d.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Read":
                fp = (b.get("input") or {}).get("file_path")
                if not fp:
                    continue
                if fp in self.last_epoch:
                    self.m["reread_any"] += 1
                    # 前の compact より前に読んだファイルを、compact の後に初めて読み直した（1 つのファイルは compact ごとに 1 回）
                    if self.last_epoch[fp] < self.epoch:
                        self.m["reread_after_compact"] += 1
                self.last_epoch[fp] = self.epoch

    def read_subagents(self, path):
        for sp in glob.glob(os.path.join(path[:-6], "subagents", "*.jsonl")):
            used = False
            last_text = ""
            for d in oh.read_jsonl(sp):
                if not self.inside(d) or d.get("type") != "assistant":
                    continue
                used = True
                self.note_request(d, "sub")
                for b in (d.get("message") or {}).get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip():
                        last_text = b["text"].strip()
            if used:
                self.m["subagents"] += 1
                if last_text.lstrip("`*# ").lower().startswith("needs_work"):
                    self.m["needs_work"] += 1

    def cost(self, price):
        """要求ごとの usage を本体とサブエージェントに分けて足し、本体で一番多く使ったモデルを返す。"""
        model = collections.Counter()
        for rid, d in self.last.items():
            self.m.update({self.where[rid] + "_" + k: v for k, v in usage_cost(d, price).items()})
            if self.where[rid] == "main":
                self.m["requests"] += 1
                model[(d.get("message") or {}).get("model")] += 1
        return model.most_common(1)[0][0] if model else None


def measure(path, start, end, price):
    """1 件のタスクの数。(Counter, auto の compact の直前の文脈の長さの一覧, 本体で一番多く使ったモデル)。"""
    task = Task(start, end)
    task.read_main(path)
    task.read_subagents(path)
    model = task.cost(price)
    return task.m, task.pre, model


def started(path):
    """会話の記録の最初の行の時刻（会話を起動した時。会社の形の設定は起動した時の物が効く）。"""
    for d in oh.read_jsonl(path):
        t = ts(d)
        if t is not None:
            return t
    return None


def summary(items):
    def med(key):
        return statistics.median([x[key] for x in items]) if items else 0

    def mean(key):
        return statistics.mean([x[key] for x in items]) if items else 0
    n = len(items)
    pre = [p for x in items for p in x["pre"]]
    return {
        "n": n,
        "usd_median": med("usd"), "usd_mean": mean("usd"),
        "input_median": med("input"), "write_median": med("write"), "read_median": med("read"), "output_median": med("output"),
        "sub_usd_median": med("sub_usd"),
        "compacted_share": (sum(1 for x in items if x["compacts"]) / n) if n else 0,
        "compacts_per_ask": mean("compacts"),
        "auto_pretokens_median": statistics.median(pre) if pre else None,
        "models": dict(collections.Counter(str(x["model"]) for x in items)),
        "reread_after_compact_per_ask": mean("reread_after_compact"),
        "reread_any_per_ask": mean("reread_any"),
        "needs_work_per_ask": mean("needs_work"),
    }


def options(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-05")
    ap.add_argument("--until", default="2026-12-07")
    ap.add_argument("--json")
    ap.add_argument("--started-after", help="会話を起動した時刻がこれより後のタスクだけを数える（設定を替えた後に起動した部署だけを見る）")
    return ap.parse_args(argv[1:])


def collect(since, until, after):
    """役 → タスクごとの数の一覧と、会話の記録が無く数えなかったタスクの数。"""
    paths = oh.transcripts()
    items = collections.defaultdict(list)
    missing = 0
    for aid, role, sid, start, end in asks():
        if role not in ROLES or not (since <= end < until):
            continue
        if sid not in paths:
            missing += 1
            continue
        path = max(paths[sid], key=os.path.getsize)
        if after is not None and (started(path) or 0) <= after:
            continue
        m, pre, model = measure(path, start, end, price)
        if not m["requests"]:
            missing += 1
            continue
        x = {k: m["main_" + k] + m["sub_" + k] for k in ("input", "write", "read", "output", "usd", "unpriced")}
        x.update(ask=aid, model=model, sub_usd=m["sub_usd"], compacts=m["compacts"],
                 pre=pre, reread_after_compact=m["reread_after_compact"], reread_any=m["reread_any"],
                 needs_work=m["needs_work"])
        items[role].append(x)
    return items, missing


def report(a, result, items, missing):
    unpriced = sum(x["unpriced"] for r in ROLES for x in items[r])
    unknown = sorted(str(k) for k, v in _PRICE.items() if v is None)
    print(f"期間 {a.since} 〜 {a.until}（結果報告の時刻）。会話の記録が無く数えなかったタスク: {missing} 件")
    for k, v in sorted(((str(k), v) for k, v in _PRICE.items() if v is not None), key=lambda kv: kv[0]):
        # 値段表は 1 日に 1 回 LiteLLM の最新を取り直すので、比べる 2 回の測りで同じ表かを見られるように、使った表を出す
        print(f"単価 {k}: {v.source}・commit {v.origin.get('commit')}・取得 {v.origin.get('fetched')}")
    if unpriced:
        print(f"値段表に無いモデルの要求 {unpriced} 回はドルに入れていない（{'・'.join(unknown)}）")
    for k, s in result.items():
        if not s["n"]:
            print(f"- {k}: 0 件")
            continue
        print(f"- {k}: {s['n']} 件 / ドルの中央値 {s['usd_median']:.2f}（平均 {s['usd_mean']:.2f}、うちサブエージェントの中央値 {s['sub_usd_median']:.2f}）"
              f" / トークンの中央値 入力 {s['input_median']:.0f}・書き込み {s['write_median']:.0f}・読み {s['read_median']:.0f}・出力 {s['output_median']:.0f}")
        pt = s["auto_pretokens_median"]
        print(f"  compact のあったタスク {s['compacted_share']:.0%}・1 件あたり {s['compacts_per_ask']:.2f} 回"
              f"（auto の直前の長さの中央値 {pt if pt is None else int(pt)}）"
              f" / compact の後の読み直し {s['reread_after_compact_per_ask']:.2f}・読み直し全体 {s['reread_any_per_ask']:.2f}"
              f" / 照合役の needs_work {s['needs_work_per_ask']:.2f}（どれも 1 件あたり）")
        print("  モデル（本体の会話で一番多く使った物）: " + "・".join(f"{k} {v} 件" for k, v in s["models"].items()))


def main(argv):
    a = options(argv)
    tz = datetime.datetime.now().astimezone().tzinfo
    since = datetime.datetime.fromisoformat(a.since).replace(tzinfo=tz).timestamp()
    until = datetime.datetime.fromisoformat(a.until).replace(tzinfo=tz).timestamp()
    after = datetime.datetime.fromisoformat(a.started_after).replace(tzinfo=tz).timestamp() if a.started_after else None
    items, missing = collect(since, until, after)
    result = {role: summary(items[role]) for role in ROLES}
    result["all"] = summary([x for r in ROLES for x in items[r]])
    report(a, result, items, missing)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"summary": result, "asks": {r: items[r] for r in ROLES}}, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
