#!/usr/bin/env python3
"""area ノード: 領域（ログの行の種類 area・area_link）の射影。外には書かない。流れは areas.py（--area-add・--area-set・--area-link・
--areas・--goal-move）と --ask … --area、形と決めた事は docs/ledger.md の「領域」と docs/specs/2026-12-05-goals-board-design.md の 10。

領域は終わりの無い分類（「チームの製品リポジトリ」など）で、終わりの有る目標（goal）と分けて持つ。どのタスクも領域を 1 つ持つ: ルートの
タスクは --ask … --area で結び（area_link の行）、子と続きはタスクの木で親の領域に入る。目標から領域へ移した目標（goal の行の moved_to）に
結んだタスクは、移した先の領域に入る。2 つの種類はどちらもタスクの木に入らず、タスクの状態も変えない。

同じ id の行を時刻の順に当て、行に在るフィールドだけを上書きする（目標の goal の行と同じ。taskcore/goal の project）。
"""

from __future__ import annotations

import re
import typing
import uuid
from collections.abc import Container, Iterable, Mapping, Sequence

from taskcore import goal as G

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Area, LogRow

AREA = "area"
LINK = "area_link"
ACTIVE = "active"
ARCHIVED = "archived"   # もう使わない領域（新しいタスクを結べない。結んだタスクはそのまま領域に出る）
STATUSES = (ACTIVE, ARCHIVED)
TEXTS = ("title", "summary", "by")   # 文字か null のフィールド
FIELDS = TEXTS + ("status", "order")
ID = re.compile(r"^a-[0-9a-f]{6}$")
SHORT = re.compile(r"^[0-9a-f]{6}$")


def _fits(key: str, value: object) -> bool:
    if key == "status":
        return isinstance(value, str) and value in STATUSES
    if key == "order":
        return value is None or (isinstance(value, int) and not isinstance(value, bool))
    return value is None or isinstance(value, str)


def project(rows: Iterable[LogRow]) -> dict[str, Area]:
    """行の並びから {領域の id: 領域}。領域は {"id", "title", "summary", "status", "order", "by", "created", "updated"}。"""
    out: dict[str, Area] = {}
    for r in rows:
        if not G.mine(r, AREA) or not ID.match(str(r.get("id") or "")):
            continue
        i, at = r["id"], G.stamp(r.get("at"))
        a = out.get(i)
        if a is None:
            a = out[i] = {"id": i, "title": None, "summary": None, "status": ACTIVE, "order": None, "by": None, "created": at, "updated": at}
        a.update(typing.cast("Area", {k: r[k] for k in FIELDS if k in r and _fits(k, r[k])}))
        a["updated"] = max(a["updated"], at)
    return out


def links(rows: Iterable[LogRow], areas: Container[str]) -> dict[str, str]:
    """タスク番号 → 結んだ領域の id（area_link の行から）。1 つのタスクについては一番新しい行が効き、area が null の行は外す。ログに無い
    領域を指す行は捨てる（前の結びを残す）。"""
    out: dict[str, str] = {}
    for r in sorted((r for r in rows if G.mine(r, LINK) and isinstance(r.get("ask"), str) and "area" in r), key=lambda r: G.stamp(r.get("at"))):
        if r["area"] is None:
            out.pop(r["ask"], None)
        elif isinstance(r["area"], str) and r["area"] in areas:
            out[r["ask"]] = r["area"]
    return out


def ties(rows: Sequence[LogRow], areas: Container[str]) -> dict[str, str]:
    """タスク番号 → 領域の id（木で下へ広げる前の、タスクごとに決めた物）。area_link で結んだ領域が先で、結んでいないタスクのうち、
    領域へ移した目標（goal の行の moved_to。taskcore/goal の moved）に goal_link で結んだ物は、移した先の領域に入れる。"""
    moved = {gid: aid for gid, aid in G.moved(rows).items() if aid in areas}
    out = {ask: moved[gid] for ask, gid in G.links(rows, G.overlay(rows)).items() if gid in moved}
    out.update(links(rows, areas))
    return out


def resolve(areas: Mapping[str, Area], key: str | None) -> tuple[str | None, int]:
    """領域の id（a- 付きか、a- の後の 6 文字）か題（ちょうど同じ字）から (領域の id か None, 当たった数)。"""
    key = " ".join((key or "").split())
    aid = key if ID.match(key) else f"a-{key}" if SHORT.match(key) else None
    if aid in areas:
        return aid, 1
    hits = [i for i, a in areas.items() if a["title"] == key]
    return (hits[0] if len(hits) == 1 else None), len(hits)


def sort_key(a: Area) -> tuple[bool, int, float]:
    """領域の並び: order（小さいほど上。無ければ後ろ）→ 立てた順。"""
    return (a["order"] is None, a["order"] or 0, a["created"] or 0)


def new_id(areas: Container[str]) -> str:
    while True:
        aid = "a-" + uuid.uuid4().hex[:6]
        if aid not in areas:
            return aid


def link_row(row_id: str, at: float, ask_id: str, aid: str | None, by: str | None) -> dict[str, typing.Any]:
    """タスク ask_id を領域 aid に結ぶ（aid が None なら外す）area_link の行。"""
    return {"id": row_id, "kind": LINK, "at": at, "ask": ask_id, "area": aid, "by": by}
