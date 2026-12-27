#!/usr/bin/env python3
"""領域（ログの行の種類 area・area_link）の流れ。入口の dispatch.py から呼ぶ。射影は taskcore/area、形と決めた事は docs/ledger.md の
「領域」と docs/specs/2026-12-05-goals-board-design.md の 10。

領域は終わりの無い分類で、終わりの有る目標（goals.py）と分けて持つ。どのタスクも領域を 1 つ持つ（ルートのタスクは --ask … --area で
結び、子と続きはタスクの木で親の領域に入る）。

--area-add <題> [--text <要約>] [--order <数>]（add）: 領域を立てる。
--area-set <領域> [--title <題>] [--text <要約>|-] [--order <数>|-] [--area-status active|archived]（change）: 書いたフィールドだけ直す。
--area-link <タスク番号> --area <領域>|-（link）: タスクを領域に結ぶ・結び直す（- で外す。外したタスクは木の親の領域に戻る）。
--areas [--all]（show）: 領域の並びと、領域ごとの終わっていないタスクの数を出す（--all で archived も）。
--goal-move <目標> --area <領域> [--by-owner]（move）: 終わりの無い分類だった目標を領域へ移す。目標は目標の一覧から消え、結んだタスクは
  移した先の領域に入る（goal の行に moved_to を書く。持ち主の目標は --by-owner が要る。子の目標を持つ目標は先に子を移す。archived の領域へは移さない）。

行は領域を立てた会社の受信箱に置く: --area-add は打った場所の会社の受信箱、--area-set・--area-link はその領域の最初の行が在る受信箱、
--goal-move はその目標の最初の行が在る受信箱。
"""

from __future__ import annotations

import re
import typing

from kit.outcome import Refused
import goals as GS
from nodes import deliver
from taskcore import ledger
from taskcore import area as A
from taskcore import goal as G
from taskcore import views as V
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping
    from taskcore.viewtypes import Area, Goal, LogRow
    from wiring import Ports


def _area(areas: Mapping[str, Area], key: str | None, what: str = "領域") -> str | None:
    """領域の id か、引けなければ誤りを出して None。"""
    aid, hits = A.resolve(areas, key)
    if aid is None:
        print(f"止めた: {what} {key} が" + ("ログに無い" if not hits else f" {hits} 件に当たる")
              + "（a- 付きの id か a- の後の 6 文字か題で渡す。--areas で見る）")
    return aid


def _active_area(areas: Mapping[str, Area], key: str | None, hint: str = "") -> str | None:
    """使っている領域の id。引けないか archived なら、訳（archived の訳の後ろに hint）を出して None。"""
    aid = _area(areas, key)
    if aid is not None and areas[aid]["status"] != A.ACTIVE:
        print(f"止めた: 領域 {aid}（{areas[aid]['title']}）はもう使わない（archived）{hint}")
        return None
    return aid


def _fields(a: argparse.Namespace) -> LogRow | Refused:
    """--title・--text・--order・--area-status から、行に書くフィールド。誤りなら、その文。"""
    row: LogRow = {}
    stop = GS.title_and_text(a, row)
    if stop:
        return stop
    if a.order is not None:
        gone, text = GS._clearable(a.order)
        if not gone and not re.fullmatch(r"-?\d+", text):
            return Refused(f"止めた: --order {a.order} は整数（小さいほど上。消すなら -）")
        row["order"] = None if gone else int(text)
    if getattr(a, "area_status", None) is not None:
        if a.area_status not in A.STATUSES:
            return Refused(f"止めた: --area-status は {'・'.join(A.STATUSES)} のどれか")
        row["status"] = a.area_status
    return row


def add(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--area-add <題>。終了の値を返す。"""
    title = " ".join((a.area_add or "").split())
    if not title:
        print("止めた: 領域の題を --area-add に書く")
        return 2
    got = GS.inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, _, rows = got
    areas = A.project(rows)
    same = [i for i, x in areas.items() if x["title"] == title]
    if same:
        print(f"止めた: 同じ題の領域 {same[0]} がもうログに在る（--areas で見る）")
        return 2
    fields = _fields(a)
    if isinstance(fields, Refused):
        print(fields.why)
        return 2
    origin = GS.origin_of(ports, cwd)
    aid = A.new_id(areas)
    row: LogRow = {"id": AskId(aid), "kind": A.AREA, "at": ports.now(), "by": GS._by(a, origin), "title": title, "status": A.ACTIVE, **fields, "from": origin}
    if a.dry_run:
        print(f"領域を立てる: {title}（--dry-run なので書いていない）")
        return 0
    deliver.log(here, row)
    print(f"領域を立てた: {aid}  {title}。タスクを結ぶのは --ask … --area {aid}")
    return 0


def change(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--area-set <領域>。終了の値を返す。"""
    got = GS.inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    areas = A.project(rows)
    aid = _area(areas, a.area_set)
    if aid is None:
        return 2
    fields = _fields(a)
    if isinstance(fields, Refused):
        print(fields.why)
        return 2
    if not fields:
        print("止めた: 直すフィールドが無い（--title・--text・--order・--area-status）")
        return 2
    if fields.get("title") and any(i != aid and x["title"] == fields["title"] for i, x in areas.items()):
        print("止めた: 同じ題の領域がもうログに在る（--areas で見る）")
        return 2
    shown = "・".join(f"{k}={v}" for k, v in fields.items())
    if a.dry_run:
        print(f"領域 {aid}（{areas[aid]['title']}）を直す: {shown}（--dry-run なので書いていない）")
        return 0
    origin = GS.origin_of(ports, cwd)
    deliver.log(GS._home(inboxes, aid, A.AREA) or here, {"id": AskId(aid), "kind": A.AREA, "at": ports.now(), "by": GS._by(a, origin), **fields,
                                                         "from": origin})
    print(f"領域 {aid}（{areas[aid]['title']}）を直した: {shown}")
    return 0


def link(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--area-link <タスク番号> --area <領域>|-。終了の値を返す。"""
    if a.area is None:
        print("止めた: --area-link は --area <領域>（結ぶ・結び直す）か --area -（外す）と一緒に打つ")
        return 2
    got = GS.inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    areas = A.project(rows)
    ask_id = GS._ask_id(ledger.build(rows)["tasks"], a.area_link)
    if isinstance(ask_id, Refused):
        print(ask_id.why)
        return 2
    now = A.links(rows, areas).get(ask_id)
    gone, _ = GS._clearable(a.area)
    aid = None if gone else _active_area(areas, a.area)
    if not gone and aid is None:
        return 2
    if gone and now is None:
        print(f"タスク {ask_id} はどの領域にも直に結ばれていない（書いていない）")
        return 0
    tie = aid or now
    assert tie is not None   # 結ぶ先も今の結びも無い形は、上で返した
    what = f"領域 {tie}（{areas[tie]['title']}）" + ("に結ぶ" if aid else "から外す")
    if a.dry_run:
        print(f"タスク {ask_id} を{what}（--dry-run なので書いていない）")
        return 0
    origin = GS.origin_of(ports, cwd)
    deliver.log(GS._home(inboxes, aid or now, A.AREA) or here,
                A.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, aid, GS._by(a, origin)))
    print(f"タスク {ask_id} を{what}")
    return 0


def _move_refused(g: Goal, gid: str, by_owner: bool) -> int | None:
    """目標 g（id は gid）を領域へ移せなければ、訳を出して終了の値。移せれば None。"""
    if g["source"] == G.OWNER and not by_owner:
        return GS._refuse_owner("持ち主の目標を領域へ移す")
    if g["children"]:
        print(f"止めた: 目標 {gid}（{g['title']}）は子の目標を持つ。先に子を移すか親を外す（--goal-set <子> --under -）")
        return 2
    return None


def move(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goal-move <目標> --area <領域> [--by-owner]。終了の値を返す。"""
    if a.area is None:
        print("止めた: --goal-move は --area <移す先の領域> と一緒に打つ")
        return 2
    got = GS.inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals, areas = G.project(rows), A.project(rows)
    gid = GS._goal(goals, a.goal_move)
    if gid is None:
        return 2
    aid = _active_area(areas, a.area, "。移す先には使っている領域を渡す")
    if aid is None:
        return 2
    g = goals[gid]
    stopped = _move_refused(g, gid, a.by_owner)
    if stopped is not None:
        return stopped
    tied = sum(1 for x in G.links(rows, goals).values() if x == gid)
    what = f"目標 {gid}（{g['title']}）を領域 {aid}（{areas[aid]['title']}）へ移す（結んだタスク {tied} 件も移る）"
    if a.dry_run:
        print(f"{what}（--dry-run なので書いていない）")
        return 0
    origin = GS.origin_of(ports, cwd)
    deliver.log(GS._home(inboxes, gid) or here, {"id": AskId(gid), "kind": G.GOAL, "at": ports.now(), "by": GS._by(a, origin), "moved_to": aid,
                                                 "from": origin})
    print(what.replace("移す（", "移した（", 1))
    return 0


def show(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--areas [--all]。終了の値を返す。"""
    got = GS.inbox_rows(ports, cwd)
    if got is None:
        return 2
    _, _, rows = got
    areas = A.project(rows)
    view = ledger.build(rows)
    tasks = view["tasks"]
    shown = sorted((x for x in areas.values() if a.all or x["status"] == A.ACTIVE), key=A.sort_key)
    if not shown:
        print("領域は無い（--area-add <題> で立てる）" if not areas else "使っている領域は無い（--all で archived も出す）")
        return 0
    owner, state = V.assign(tasks, A.ties(rows, areas)), V.states(rows, view)
    count: dict[str, int] = {}
    for i, aid in owner.items():
        if state[i] not in V.CLOSED:
            count[aid] = count.get(aid, 0) + 1
    lines = []
    for x in shown:
        bits = [f"終わっていないタスク {count.get(x['id'], 0)} 件", "もう使わない" if x["status"] == A.ARCHIVED else ""]
        lines.append(f"- {x['title'] or '（題なし）'}  {x['id']}  " + "  ".join(b for b in bits if b))
        lines += [f"  {x['summary']}"] if x["summary"] else []
    print("\n".join(lines))
    return 0
