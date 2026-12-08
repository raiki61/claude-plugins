"""/reflect の提案の台帳（状態の置き場の JSON）と、提案の並べ方（reflect.py から分けた。分け方は
attention/docs/code-layout.md）。台帳の状態を変えるのは decide（--decide）だけで、描く回は新しい id を足して
last_seen を進め、却下の id を落とす。
"""

import datetime as dt
import json
import os
import pathlib

import atomic  # 書きかけを残さない書き方。/catchup と共用

SCHEMA = 1  # 台帳の形の版（材料の形の版 reflect.SCHEMA とは別に変わる）
STATUSES = ("open", "adopted", "dismissed", "held")


# ---- 台帳 ------------------------------------------------------------------------


def ledger_path(env=None):
    env = os.environ if env is None else env
    base = env.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return pathlib.Path(base) / "attention" / "reflect-ledger.json"


def read_ledger(path):
    """台帳。なければ空。あるのに読めない・形が違うなら ValueError——空として上書きすると、却下の記録が消えて
    同じ提案が戻る（台帳をキャッシュでなく状態の置き場に置いた狙いと逆になる）。"""
    path = pathlib.Path(path)
    if not path.exists():
        return {"schema": SCHEMA, "proposals": []}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"台帳 {path} が読めない（{e}）。直すか、別の名前に退けてから走らせ直す") from None
    if not isinstance(obj, dict) or not isinstance(obj.get("proposals"), list):
        raise ValueError(f"台帳 {path} の形が違う（proposals の並びがない）。直すか、別の名前に退けてから走らせ直す")
    return obj


def write_ledger(path, ledger):
    atomic.write_text(pathlib.Path(path), json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")


def decide(path, pid, status, note="", today=None):
    if status not in STATUSES:
        raise ValueError(f"状態は {'・'.join(STATUSES)} のどれか: {status}")
    ledger = read_ledger(path)
    for p in ledger["proposals"]:
        if p.get("id") == pid:
            p["status"] = status
            p["decided"] = (today or dt.date.today()).isoformat()
            if note:
                p["note"] = note
            write_ledger(path, ledger)
            return p
    raise ValueError(f"台帳にない id: {pid}")


# ---- 提案の並べ方と台帳への足し ---------------------------------------------------------


def score(p):
    c, m = p.get("count"), p.get("minutes")
    return (c * m) if isinstance(c, (int, float)) and isinstance(m, (int, float)) else None


def rank(proposals):
    """回数 × 手間の大きい順。両方有るものが先で、ないものは AI の並びのまま後ろ。"""
    scored = [p for p in proposals if score(p) is not None]
    rest = [p for p in proposals if score(p) is None]
    return sorted(scored, key=score, reverse=True) + rest


def merge_ledger(ledger, proposals, today):
    """新しい id を open で足し、前からの id は last_seen だけ進める。却下の id は落とし、落とした id を返す。"""
    known = {p.get("id"): p for p in ledger["proposals"]}
    kept, dropped = [], []
    for p in proposals:
        old = known.get(p["id"])
        if old and old.get("status") == "dismissed":
            dropped.append(p["id"])
            continue
        if old:
            old["last_seen"] = today
            old["title"] = p["title"]
        else:
            ledger["proposals"].append({"id": p["id"], "title": p["title"], "status": "open",
                                        "first_seen": today, "last_seen": today, "decided": None, "note": ""})
        kept.append({**p, "status": (old or {}).get("status", "open")})
    return kept, dropped
