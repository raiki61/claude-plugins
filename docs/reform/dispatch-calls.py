#!/usr/bin/env python3
"""my_notes の会話の記録から、dispatch.py の打ち方を数える（台帳の頼み 0903d3）。

使い方: python3 docs/reform/dispatch-calls.py [--split YYYY-MM-DDTHH:MM] [--since 日] [--until 日]
--split の前と後に分けて、次を出す（時刻は手元の時刻）。
- dispatch.py を打った会話の数と、そのうちスキルを呼ばず、スキルのファイル（skills/dispatch/ の下）も開かずに打った会話の数
- dispatch.py を打った回数・--help（-h）を打った回数・引数の誤り（argparse の「dispatch.py: error:」）の回数・
  形の誤り（dispatch.py が終わりの値 2 で「送らなかった」「止めた」などと断った回数。引数の誤りは除く。
  フックのゲート〔外部投稿ゲートなど〕に止められた回は、dispatch.py が走っていないので数えない）
会話は、最初に dispatch.py を打った時刻で前か後に分ける。回数は打った時刻で分ける。
読むのは ~/.claude-*/projects/ の、my_notes の本社と作業場（名前に my-notes を含み、/private/tmp でない物）の
会話のログ（*.jsonl。サブエージェントのログは数えない）。
"""

import argparse
import datetime as dt
import glob
import json
import os
import re

import measure

CALL = re.compile(r"python[0-9.]*\s+\S*dispatch\.py(\s|$)|\$\{?D\}?\s+--|dispatch\.py\s+--")
HELP = re.compile(r"\s(--help|-h)(\s|$)")
ERROR = "dispatch.py: error:"


def parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()


def opens_skill(name, inp):
    if name == "Skill":
        return "dispatch" in str(inp.get("skill", ""))
    text = json.dumps(inp, ensure_ascii=False)
    if name in ("Read", "Grep", "Glob"):
        return "skills/dispatch" in text
    if name == "Bash":
        cmd = inp.get("command", "")
        return "skills/dispatch" in cmd and not CALL.search(cmd)
    return False


def records(path):
    """会話の記録の、時刻の在る行の中身の塊を、(時刻, 塊) で順に返す。"""
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            content = (rec.get("message") or {}).get("content")
            if not isinstance(content, list) or "timestamp" not in rec:
                continue
            at = parse_time(rec["timestamp"])
            for c in content:
                if isinstance(c, dict):
                    yield at, c


def dispatch_command(c):
    """tool_use の塊が dispatch.py を打った Bash なら、打った字を返す（そうでなければ空）。"""
    cmd = (c.get("input") or {}).get("command", "") if c.get("name") == "Bash" else ""
    return cmd if cmd and "dispatch.py" in cmd and CALL.search(cmd) else ""


def failure(c):
    """dispatch.py の tool_result の塊が、引数の誤り（error）か形の誤り（refused）か（どちらでもなければ None）。"""
    body = json.dumps(c.get("content"), ensure_ascii=False)
    if ERROR in body:
        return "error"
    if c.get("is_error") and "Exit code 2" in body:
        return "refused"
    return None


def scan(path):
    calls = {}  # tool_use id -> (time, is_help)
    failed = {"error": [], "refused": []}
    first = None
    opened = False
    for at, c in records(path):
        if c.get("type") == "tool_use":
            opened = opened or opens_skill(c.get("name"), c.get("input") or {})
            cmd = dispatch_command(c)
            if cmd:
                calls[c.get("id")] = (at, bool(HELP.search(cmd)))
                first = first or at
        elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
            kind = failure(c)
            if kind:
                failed[kind].append(calls[c["tool_use_id"]][0])
    return first, opened, list(calls.values()), failed["error"], failed["refused"]


class Sides:
    """時刻を --split の前か後か（「前」「後」）に分ける。--since・--until の外なら None。"""

    def __init__(self, a):
        self.split = dt.datetime.fromisoformat(a.split).astimezone()
        self.since = dt.datetime.fromisoformat(a.since).astimezone() if a.since else None
        self.until = dt.datetime.fromisoformat(a.until).astimezone() if a.until else None

    def __call__(self, t):
        if (self.since and t < self.since) or (self.until and t >= self.until):
            return None
        return "後" if t >= self.split else "前"


def log_paths():
    """my_notes の本社と作業場（/private/tmp を除く）の会話のログ（サブエージェントのログは除く）。"""
    return [
        p
        for d in glob.glob(os.path.expanduser("~/.claude-*/projects/*my-notes*"))
        if "private-tmp" not in d
        for p in glob.glob(os.path.join(d, "*.jsonl"))
    ]


def add(out, side, key, n=1):
    if side:
        out[side][key] += n


def count(paths, side):
    keys = ("会話", "スキルを開かずに打った会話", "打った回数", "--help", "引数の誤り", "形の誤り")
    out = {s: dict.fromkeys(keys, 0) for s in ("前", "後")}
    for p in paths:
        first, opened, calls, errors, refused = scan(p)
        if first:
            add(out, side(first), "会話")
            add(out, side(first), "スキルを開かずに打った会話", not opened)
        for t, is_help in calls:
            add(out, side(t), "打った回数")
            add(out, side(t), "--help", is_help)
        for t in errors:
            add(out, side(t), "引数の誤り")
        for t in refused:
            add(out, side(t), "形の誤り")
    return out


def main():
    measure.utf8_output()
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="2026-10-20T19:44")
    ap.add_argument("--since")
    ap.add_argument("--until")
    out = count(log_paths(), Sides(ap.parse_args()))
    for s in ("前", "後"):
        print(s, " ".join(f"{k}={v}" for k, v in out[s].items()))


if __name__ == "__main__":
    main()
