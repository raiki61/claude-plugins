#!/usr/bin/env python3
"""goal ノード: 目標（ログの行の種類 goal・goal_update・goal_link）の射影。外には書かない。流れは goals.py（--goal・--goal-set・
--goal-update・--goal-link・--goals）と --ask … --under、形と決めた事は docs/ledger.md の「目標」と
docs/specs/2026-12-05-goals-board-design.md。

目標は持ち主の目標（source owner）と AI が追っている物（source ai）を同じ形の行で持ち、終わりの有る物だけを目標にする（終わりの無い
分類は領域。taskcore/area）。親（parent）で 2 段まで畳む。タスクは goal_link の
行で目標に結ぶ（結んだタスクの子と続きは、タスクの木で同じ目標の下に出る）。goal_update は目標の進みの一言。3 つの種類はどれもタスクの木に
入らず、タスクの状態も変えない。

ログは足すだけなので、1 つの目標の行は何度でも書く。同じ id の行を時刻の順に当て、行に在るフィールドだけを上書きする（無い
フィールドは前のまま。null を書けば消す）。Muse の目標の一覧（親の id を持つ項目）と、出来事の記録を正本にして今の形を射影で組み直す
作りに倣った（my_notes の reference/primary/ai/meta-muse-*.md・reference/tertiary/ai/agent-task-persistence-*.md）。
"""

import math
import re
import uuid

GOAL = "goal"
UPDATE = "goal_update"
LINK = "goal_link"
ACTIVE = "active"
PAUSED = "paused"
RETIRED = "retired"
COMPLETED = "completed"
STATUSES = (ACTIVE, PAUSED, RETIRED, COMPLETED)   # Muse の GoalStatus の 4 値
OPEN = (ACTIVE, PAUSED)
CLOSED = (RETIRED, COMPLETED)
OWNER = "owner"   # 持ち主の目標（source）・持ち主の言葉で書いた行（by）
AI = "ai"         # AI が追っている物（source）
SOURCES = (OWNER, AI)
MOMENTUM = ("on_track", "at_risk", "behind")
TEXTS = ("title", "summary", "parent", "due", "momentum_note", "by", "done_when", "moved_to")   # 文字か null のフィールド
FIELDS = TEXTS + ("source", "status", "order", "momentum")   # 行に在れば上書きするフィールド
ID = re.compile(r"^g-[0-9a-f]{6}$")
SHORT = re.compile(r"^[0-9a-f]{6}$")


def _fits(key, value):
    """行のフィールドの値が決まりに合うか（合わない値は射影で無視する。試作の state の値などを読まない）。"""
    if key == "status":
        return isinstance(value, str) and value in STATUSES
    if key == "source":
        return isinstance(value, str) and value in SOURCES
    if key == "momentum":
        return value is None or (isinstance(value, str) and value in MOMENTUM)
    if key == "order":
        return value is None or (isinstance(value, int) and not isinstance(value, bool))
    return value is None or isinstance(value, str)


def _mine(row, kind):
    """種類 kind の、知らせでない行か。"""
    return row.get("kind") == kind and not isinstance(row.get("to"), str)


def overlay(rows):
    """同じ id の goal の行を時刻の順に当てた {目標の id: 目標}（領域へ移した目標も含み、親の置き直しと updates は無い）。"""
    out = {}
    for r in rows:
        if not _mine(r, GOAL) or not ID.match(str(r.get("id") or "")):
            continue
        i, at = r["id"], stamp(r.get("at"))
        g = out.get(i)
        if g is None:
            g = out[i] = {"id": i, "title": None, "summary": None, "parent": None, "source": AI, "status": ACTIVE, "due": None,
                          "order": None, "momentum": None, "momentum_note": None, "by": None, "done_when": None, "moved_to": None,
                          "children": [], "updates": [], "created": at, "updated": at, "closed": None}
        for k in FIELDS:
            if k in r and _fits(k, r[k]):
                g[k] = r[k]
        g["updated"] = max(g["updated"], at)
        g["closed"] = (g["closed"] or at) if g["status"] in CLOSED else None
    return out


def moved(rows):
    """領域へ移した目標 → 移した先の領域の id（goal の行の moved_to。--goal-move が書く）。"""
    return {i: g["moved_to"] for i, g in overlay(rows).items() if g["moved_to"]}


def project(rows):
    """行の並び（ledger.merge した物）から {目標の id: 目標}。目標は {"id", "title", "summary", "parent", "source", "status", "due",
    "order", "momentum", "momentum_note", "by", "done_when"〔終わりの条件の 1 行〕, "moved_to"〔常に None〕, "children"〔子の目標の id。
    立てた順〕, "updates"〔goal_update の {"id", "at", "summary", "ask", "by"}。時刻の順〕, "created", "updated", "closed"〔completed か
    retired にした時刻〕}。結んだタスクは links で引く。
    領域へ移した目標（moved_to の在る物。終わりの無い分類だった物）は目標でなくなったので入れない（移した先は moved で引く）。
    親は 2 段まで: 書いた親がログに無い・自分を指す・その親が射影で親を持つ目標は、親の無い目標として扱う（親を外された目標は、自分の子の親になれる）。"""
    out = {i: g for i, g in overlay(rows).items() if not g["moved_to"]}
    placed = _placed_parents({i: g["parent"] for i, g in out.items()})
    for g in sorted(out.values(), key=lambda g: g["created"]):
        g["parent"] = placed[g["id"]]
        if g["parent"]:
            out[g["parent"]]["children"].append(g["id"])
    updates = (r for r in rows if _mine(r, UPDATE) and isinstance(r.get("goal"), str) and r["goal"] in out)
    for r in sorted(updates, key=lambda r: stamp(r.get("at"))):
        out[r["goal"]]["updates"].append({"id": r.get("id"), "at": stamp(r.get("at")), "summary": r.get("summary"), "ask": r.get("ask"),
                                          "by": r.get("by")})
    return out


def _placed_parents(written):
    """ログに書いた親の表 written（{目標: 書いた親}）から、射影の親の表（None は親の無い目標）。親になれるのは、射影で親を持たない目標だけ。"""
    placed = dict.fromkeys(_in_loops(written))

    def parent_of(i):
        if i not in placed:
            p = written[i]
            placed[i] = p if p in written and parent_of(p) is None else None
        return placed[i]

    return {i: parent_of(i) for i in written}


def _in_loops(written):
    """親を辿ると輪になる目標の集まり。輪の全部を入れる（行の順で片方だけ切らない）。"""
    looped, seen = set(), set()
    for i in written:
        path, j = [], i
        while j in written and j not in seen and j not in path:
            path.append(j)
            j = written[j]
        if j in path:
            looped.update(path[path.index(j):])
        seen.update(path)
    return looped


def links(rows, goals):
    """タスク番号 → 結んだ目標の id（goal_link の行から）。1 つのタスクについては一番新しい行が効き、goal が null の行は外す。ログに無い
    目標を指す行は捨てる（前の結びを残す）。"""
    out = {}
    for r in sorted((r for r in rows if _mine(r, LINK) and isinstance(r.get("ask"), str) and "goal" in r), key=lambda r: stamp(r.get("at"))):
        if r["goal"] is None:
            out.pop(r["ask"], None)
        elif isinstance(r["goal"], str) and r["goal"] in goals:
            out[r["ask"]] = r["goal"]
    return out


def stamp(v):
    """並べるための時刻（数でない物は 0。崩れた行で並べ替えが落ちないように）。"""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else 0


def resolve(goals, key):
    """目標の id（g- 付きか、g- の後の 6 文字）から (目標の id か None, 当たった数)。タスク番号の形は引かない。"""
    key = (key or "").strip()
    gid = key if ID.match(key) else f"g-{key}" if SHORT.match(key) else None
    return (gid, 1) if gid in goals else (None, 0)


def top_of(goals, i):
    """目標 i の一番上（親が在れば親、無ければ i）。"""
    return goals[i]["parent"] or i


def descendants(goals, i):
    """目標 i の子の目標の id の並び（立てた順）と、各々の深さ（子は 1。目標は 2 段までなので孫は無い）。"""
    return [(c, 1) for c in goals[i]["children"]]


def sort_key(g):
    """目標の並び: order（小さいほど上。無ければ後ろ）→ due（無ければ後ろ）→ 立てた順。"""
    return (g["order"] is None, g["order"] or 0, g["due"] or "9999-99-99", g["created"] or 0)


def new_id(goals):
    """ログに無い目標の id（g- と 16 進の 6 文字）。"""
    while True:
        gid = "g-" + uuid.uuid4().hex[:6]
        if gid not in goals:
            return gid


def link_row(row_id, at, ask_id, gid, by):
    """タスク ask_id を目標 gid に結ぶ（gid が None なら外す）goal_link の行。"""
    return {"id": row_id, "kind": LINK, "at": at, "ask": ask_id, "goal": gid, "by": by}
