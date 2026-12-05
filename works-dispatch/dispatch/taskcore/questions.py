"""持ち主への質問（結果報告の未解決の質問のうち、担当者が持ち主の物）と、それを閉じた印（種類 settled の行。--settle）の射影。I/O を持たず、
要約のファイルを読む関数は呼ぶ側（board.py）から受ける。設計は docs/specs/2026-12-06-task-core-design.md。"""

import os

OWNER_KEYS = {"owner:choose": "持ち主（価値で選ぶ）", "owner:confirm": "持ち主（確認してからやる）"}   # 担当者の持ち主の値 → 見せる字
SETTLED = "settled"   # ログの行の種類: 持ち主の未解決の質問を閉じた（--settle）
OWNER = {v: k.split(":", 1)[1] for k, v in OWNER_KEYS.items()}   # 見せる字（ログの holders）→ choose・confirm
OWNER.update({k: k.split(":", 1)[1] for k in OWNER_KEYS})       # 頭書きの値（owner:choose）もそのまま引く


def company_of_file(path):
    """本文・要約のファイルのパスから会社の名前（受信箱のフォルダの上の clone の名前）。受信箱の中でなければ None。"""
    if not path:
        return None
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 3):
        if parts[i + 1:i + 4] == [".git", "company", "inbox"]:
            return parts[i] or None
    return None


def settled_of(rows):
    """種類 settled の行から {結果報告の番号: {"all": 時刻か None, "n": {番号: 時刻}}}。n の無い行は、その結果報告の持ち主の問いを全部閉じる。"""
    out = {}
    for r in rows:
        if r.get("kind") != SETTLED or not r.get("deliver"):
            continue
        got = out.setdefault(r["deliver"], {"all": None, "n": {}})
        if r.get("n"):
            for n in r["n"]:
                got["n"].setdefault(n, r.get("at"))
        elif got["all"] is None:
            got["all"] = r.get("at")
    return out


def _owner_rows(rows):
    """持ち主の問いを持つ結果報告の行と、その問いの種類の並び [(行, [choose か confirm])]。本物の結果報告（失敗の行と、待ち受けへの知らせを
    除く）で、同じ番号の行は最初の 1 つだけ（2 つのログに在っても 1 度だけ数える）。"""
    seen, out = set(), []
    for r in rows:
        if r.get("kind") != "deliver" or isinstance(r.get("to"), str) or r.get("status") == "failed" \
                or not isinstance(r.get("holders"), list) or not r.get("id") or r["id"] in seen:
            continue
        kinds = [OWNER[h.get("holder")] for h in r["holders"] if isinstance(h, dict) and OWNER.get(h.get("holder"))]
        if kinds:
            seen.add(r["id"])
            out.append((r, kinds))
    return out


def _settled(mark, n):
    return min((t for t in (mark["all"], mark["n"].get(n)) if t is not None), default=None)


def asking(rows):
    """閉じていない持ち主の問いが在るタスクの番号の集まり。行だけで決まる（問いの数はログの holders の数）ので、要約のファイルを読まない。
    --todo の開いているか（ledger.build）と --board の入力待ち（views.states）が同じ答えを出すのに使う（設計 6 の 5）。"""
    settled = settled_of(rows)
    return {r.get("ask") for r, kinds in _owner_rows(rows)
            if any(_settled(settled.get(r["id"], {"all": None, "n": {}}), n) is None for n in range(1, len(kinds) + 1))}


def questions(rows, view, owner_qs):
    """結果報告の未解決の質問のうち、担当者が持ち主の物の並び（閉じた物も含む。各々に settled〔閉じた時刻か None〕）。1 つの結果報告の行が
    2 つのログに在っても 1 度だけ数える。問いの字は owner_qs（要約のファイルのパス → [(choose か confirm, 問い)] か、読めなければ None。流れの board.py が渡す）で引き、
    読めないか数がログの holders と合わなければ None。"""
    settled, out = settled_of(rows), []
    for r, kinds in _owner_rows(rows):
        qs = owner_qs(r.get("file"))
        if qs is None or len(qs) != len(kinds):
            qs = [(k, None) for k in kinds]
        task = view["tasks"].get(r.get("ask")) or {}
        company = (task.get("to") or {}).get("company") or company_of_file(r.get("file"))
        mark = settled.get(r["id"], {"all": None, "n": {}})
        for n, (kind, question) in enumerate(qs, 1):
            out.append({"id": f"{r['id']}#{n}", "deliver": r["id"], "n": n, "kind": kind, "ask": r.get("ask"),
                        "company": company, "who": (r.get("from") or {}).get("name") if isinstance(r.get("from"), dict) else None,
                        "title": task.get("title"), "text": question, "since": r.get("at"), "file": r.get("file"),
                        "settled": _settled(mark, n)})
    return out


def pick(qs, target):
    """--settle <タスク番号>[#番号] の番号に当たる持ち主の問いの並び。タスク番号は結果報告の番号かタスク番号（どちらも末尾の 6 文字でもよい）。タスク番号
    なら、そのタスクの結果報告の全部の持ち主の問い。#番号は、その結果報告の持ち主の問いの何番目か（1 から）。"""
    key, _, n = target.partition("#")
    key = key.strip()
    if not key:
        return []

    def hit(i):
        return bool(i) and (i == key or i.endswith("-" + key))
    got = [q for q in qs if hit(q["deliver"])] or [q for q in qs if hit(q["ask"])]
    if n:
        got = [q for q in got if str(q["n"]) == n.strip()]
    return got
