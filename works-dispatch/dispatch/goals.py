#!/usr/bin/env python3
"""目標（ログの行の種類 goal・goal_update・goal_link）の流れ。入口の dispatch.py から呼ぶ。射影は taskcore/goal、形と決めた事は
docs/ledger.md の「目標」と docs/specs/2026-12-05-goals-board-design.md。

--goal <題>（add）: 目標を立てる。--goal-source owner|ai（既定 ai。owner は --by-owner が要る）、--under <目標> で親、--text に要約、
  --on <YYYY-MM-DD> に期限、--order <数> に並び、--done-when <1 行> に終わりの条件（AI の目標〔source ai〕では要る。何をしたら終わるかを
  1 行で書けない物は目標にせず、領域〔--area-add。areas.py〕にする）。
--goal-set <目標>（change）: 書いたフィールドだけ直す。値を - にすると消す（--under - で親を外す）。持ち主の目標の親を変える・completed か
  retired にする・owner に上げるには --by-owner が要る。
--goal-update <目標> --text <一言> [--about <タスク番号>]（note）: 進みの記録を書く。
--goal-link <タスク番号> (--under <目標> | --single)（link）: タスクを目標に結ぶ・結び直す・外す。
--goals [--all]（show）: 開いている目標の木と、結んだタスクの数と状態を出す。
--ask … [--area <領域>] [--under <目標> | --single]（for_ask）: 入口の --ask の結び忘れの規則を作る（判じるのは askflow._Asking）。ログに
  領域の在る会社のルートのタスクは --area が要り、領域の無い会社でログに目標の在る物は --under か --single が要る。

行は目標を立てた会社の受信箱に置く: --goal は打った場所の会社の受信箱、--goal-set・--goal-update・--goal-link・
--ask … --under はその目標の最初の行が在る受信箱。
"""

from __future__ import annotations

import collections
import re
import time
import typing

from kit.outcome import Refused
import roster
import todo
from ports import chat
from nodes import deliver
from taskcore import ledger
from taskcore import goal as G
from taskcore import area as A
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    import argparse
    from asktypes import GoalRule
    from collections.abc import Iterable, Mapping, Sequence
    from taskcore.viewtypes import Goal, LogRow, RowParty, TaskView
    from wiring import Ports

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLEAR = "-"   # --goal-set で値を消す字
STATUS_WORDS = {G.ACTIVE: "進行中", G.PAUSED: "一時停止", G.COMPLETED: "達成", G.RETIRED: "中止"}
MOMENTUM_WORDS = {"on_track": "順調", "at_risk": "危うい", "behind": "遅れ"}


def date_of(text: str | None) -> str | typing.Literal[False]:
    """期限の字（YYYY-MM-DD）を確かめた物か、読めなければ False。"""
    text = (text or "").strip()
    if not DATE.match(text):
        return False
    try:
        time.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return text


def inbox_rows(ports: Ports, cwd: str) -> tuple[InboxDir, list[InboxDir], list[LogRow]] | None:
    """(打った場所の受信箱, たどった受信箱の並び, 全部の行) か、git でなければ None。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return None
    here = deliver.inbox_of(common)
    inboxes, rows = todo.inboxes_from([here], ports.git.common_dir)
    return here, inboxes, rows


def _ask_id(tasks: Iterable[str], key: str | None) -> AskId | Refused:
    """タスク番号（全部か末尾の 6 文字）をログのタスク番号に引く。引けなければ誤りの文。"""
    key = (key or "").strip()
    hits = [i for i in tasks if i == key or (len(key) == 6 and i.endswith("-" + key))]
    if len(hits) != 1:
        return Refused(f"止めた: タスク番号 {key} がログに" + ("無い" if not hits else f" {len(hits)} 件ある（長いタスク番号で渡す）"))
    return AskId(hits[0])


def _goal(goals: Mapping[str, Goal], key: str | None, what: str = "目標") -> str | None:
    """目標の id か、引けなければ誤りを出して None。"""
    gid = _goal_id(goals, key, what)
    if isinstance(gid, Refused):
        print(gid.why)
        return None
    return gid


def _goal_id(goals: Mapping[str, Goal], key: str | None, what: str) -> str | Refused:
    """目標の id か、引けなければ誤りの文。"""
    gid, _ = G.resolve(goals, key)
    return gid or Refused(f"止めた: {what} {key} がログに無い（g- 付きの id か g- の後の 6 文字で渡す。--goals で見る）")


def origin_of(ports: Ports, cwd: str) -> RowParty:
    sid = chat.session_of(ports.env)
    return {"name": roster.place_name(cwd, sid, ports), "session": sid, "place": cwd}


def _by(a: argparse.Namespace, origin: RowParty) -> str | None:
    """行の by: --by-owner なら owner（持ち主の言葉で書いた）、ほかは書いた会話の名前。"""
    return G.OWNER if a.by_owner else origin["name"]


def _home(inboxes: Iterable[InboxDir], gid: str | None, kind: str = G.GOAL) -> InboxDir | None:
    """目標 gid（kind が area なら領域）の最初の行が在る受信箱（無ければ None）。"""
    for inbox in inboxes:
        if any(r.get("kind") == kind and r.get("id") == gid for r in deliver.records(inbox)):
            return inbox
    return None


def _clearable(value: str | None) -> tuple[bool, str]:
    """--goal-set の値: (消すなら True, 字)。"""
    value = (value or "").strip()
    return value == CLEAR, value


def _fields(a: argparse.Namespace, goals: Mapping[str, Goal], me: str | None = None) -> LogRow | Refused:
    """--title・--text・--on・--order・--under・--goal-status・--goal-source・--momentum・--momentum-note・--done-when から、行に書くフィールド。
    me は直す目標（--goal-set）。誤りなら、その文。"""
    row: LogRow = {}
    for step in (_title_text_on_order, _status_source, _momentum_done_when):
        stop = step(a, row)
        if stop:
            return stop
    if a.under is not None:
        stop = _under_field(a, goals, me, row)
        if stop:
            return stop
    return row


def _fields_or_say(a: argparse.Namespace, goals: Mapping[str, Goal], me: str | None = None) -> LogRow | None:
    """_fields の行のフィールド。誤りなら、文を出して None。"""
    fields = _fields(a, goals, me)
    if isinstance(fields, Refused):
        print(fields.why)
        return None
    return fields


def title_and_text(a: argparse.Namespace, row: LogRow) -> Refused | None:
    """--title・--text を row に書く。誤りなら、その文。領域（areas）の行も同じ書き方。"""
    if getattr(a, "goal_title", None) is not None:
        title = " ".join(a.goal_title.split())
        if not title:
            return Refused("止めた: --title が空")
        row["title"] = title
    if a.text is not None:
        gone, text = _clearable(a.text)
        row["summary"] = None if gone or not text else text
    return None


def _title_text_on_order(a: argparse.Namespace, row: LogRow) -> Refused | None:
    """--title・--text・--on・--order を row に書く。誤りなら、その文。"""
    stop = title_and_text(a, row)
    if stop:
        return stop
    if a.on is not None:
        gone, text = _clearable(a.on)
        due = None if gone else date_of(text)
        if due is False:
            return Refused(f"止めた: 期限 --on {a.on} を日付に読めない（YYYY-MM-DD。消すなら -）")
        row["due"] = due
    if a.order is not None:
        gone, text = _clearable(a.order)
        if not gone and not re.fullmatch(r"-?\d+", text):
            return Refused(f"止めた: --order {a.order} は整数（小さいほど上。消すなら -）")
        row["order"] = None if gone else int(text)
    return None


def _status_source(a: argparse.Namespace, row: LogRow) -> Refused | None:
    """--goal-status・--goal-source を row に書く。誤りなら、その文。"""
    if a.goal_status is not None:
        if a.goal_status not in G.STATUSES:
            return Refused(f"止めた: --goal-status は {'・'.join(G.STATUSES)} のどれか")
        row["status"] = a.goal_status
    if a.goal_source is not None:
        if a.goal_source not in G.SOURCES:
            return Refused(f"止めた: --goal-source は {'・'.join(G.SOURCES)} のどれか")
        row["source"] = a.goal_source
    return None


def _momentum_done_when(a: argparse.Namespace, row: LogRow) -> Refused | None:
    """--momentum・--momentum-note・--done-when を row に書く。誤りなら、その文。"""
    if a.momentum is not None:
        gone, text = _clearable(a.momentum)
        known = next((m for m in G.MOMENTUM if m == text), None)
        if not gone and known is None:
            return Refused(f"止めた: --momentum は {'・'.join(G.MOMENTUM)} のどれか（消すなら -）")
        row["momentum"] = known
    if a.momentum_note is not None:
        gone, text = _clearable(a.momentum_note)
        row["momentum_note"] = None if gone or not text else " ".join(text.split())
    if getattr(a, "done_when", None) is not None:
        gone, text = _clearable(a.done_when)
        if "\n" in text:
            return Refused("止めた: --done-when は 1 行で書く（何をしたら終わるか。1 行で書けないなら目標でなく領域にする）")
        row["done_when"] = None if gone or not text else " ".join(text.split())
    return None


def _under_field(a: argparse.Namespace, goals: Mapping[str, Goal], me: str | None, row: LogRow) -> Refused | None:
    """--under（親の目標）を row に書く。誤りなら、その文。"""
    gone, text = _clearable(a.under)
    if gone:
        row["parent"] = None
        return None
    parent = _goal_id(goals, text, "親の目標")
    if isinstance(parent, Refused):
        return parent
    why = _two_levels(goals, parent, me)
    if why:
        return Refused(why)
    row["parent"] = parent
    return None


def _two_levels(goals: Mapping[str, Goal], parent: str, me: str | None) -> str | None:
    """目標は 2 段まで: 親にできない訳か None。"""
    if parent == me:
        return f"止めた: 目標 {parent} を自分の親にはできない"
    if goals[parent]["parent"]:
        return f"止めた: 目標 {parent}（{goals[parent]['title']}）は親を持つので親にできない（目標は 2 段まで）"
    if me and goals[me]["children"]:
        return f"止めた: 目標 {me}（{goals[me]['title']}）は子を持つので子にできない（目標は 2 段まで）"
    return None


def _refuse_owner(what: str) -> int:
    print(f"止めた: {what}のは、持ち主の言葉があった時だけ。持ち主が言ったなら --by-owner を付けて打ち直す（行の by が owner になる）")
    return 2


def add(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goal <題>。終了の値を返す。"""
    title = " ".join((a.goal or "").split())
    if not title:
        print("止めた: 目標の題を --goal に書く")
        return 2
    got = inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, _, rows = got
    goals = G.project(rows)
    fields = _fields_or_say(a, goals)
    if fields is None:
        return 2
    source = fields.pop("source", G.AI)
    if source == G.OWNER and not a.by_owner:
        return _refuse_owner("持ち主の目標（--goal-source owner）を立てる")
    if source == G.AI and not fields.get("done_when"):
        print("止めた: AI の目標は、何をしたら終わるかを 1 行で書ける物だけ立てる。--done-when <終わりの条件の 1 行> を足して打ち直す。"
              "終わりの無い分類（「〇〇の直し」のような、続けて来るタスクの束）なら、目標でなく領域にする（--area-add <題>。--areas で見る）")
        return 2
    origin = origin_of(ports, cwd)
    gid = G.new_id(goals)
    row: LogRow = {"id": AskId(gid), "kind": G.GOAL, "at": ports.now(), "by": _by(a, origin), "title": title, "source": source,
           "status": G.ACTIVE, **fields, "from": origin}
    parent = fields.get("parent")
    where = f"（{goals[parent]['title']} の下）" if parent else ""
    if a.dry_run:
        print(f"目標を立てる: {title}{where}  source {source}（--dry-run なので書いていない）")
        return 0
    deliver.log(here, row)
    print(f"目標を立てた: {gid}  {title}{where}  source {source}。タスクを結ぶのは --ask … --under {gid}")
    return 0


def change(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goal-set <目標>。終了の値を返す。"""
    got = inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    gid = _goal(goals, a.goal_set)
    if gid is None:
        return 2
    fields = _fields_or_say(a, goals, me=gid)
    if fields is None:
        return 2
    if not fields:
        print("止めた: 直すフィールドが無い（--title・--text・--on・--order・--under・--goal-status・--goal-source・--momentum・--momentum-note・"
              "--done-when）")
        return 2
    g = goals[gid]
    why = None if a.by_owner else _owner_only(g, fields)
    if why:
        return _refuse_owner(why)
    shown = "・".join(f"{k}={v}" for k, v in fields.items())
    if a.dry_run:
        print(f"目標 {gid}（{g['title']}）を直す: {shown}（--dry-run なので書いていない）")
        return 0
    origin = origin_of(ports, cwd)
    deliver.log(_home(inboxes, gid) or here, {"id": AskId(gid), "kind": G.GOAL, "at": ports.now(), "by": _by(a, origin), **fields, "from": origin})
    print(f"目標 {gid}（{g['title']}）を直した: {shown}")
    return 0


def _owner_only(g: Goal, fields: LogRow) -> str | None:
    """持ち主の目標の直しのうち、持ち主だけが打てる物（--by-owner が要る物）なら、断る訳の字。ほかは None。"""
    if G.OWNER not in (g["source"], fields.get("source")):
        return None
    if "parent" in fields:
        return "持ち主の目標の親を変える"
    status = fields.get("status")
    if status in G.CLOSED:
        return f"持ち主の目標を {status} にする"
    if fields.get("source") == G.OWNER and g["source"] != G.OWNER:
        return "ai の目標を持ち主の目標（owner）に上げる"
    return None


def note(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goal-update <目標> --text <一言> [--about <タスク番号>]。終了の値を返す。"""
    text = " ".join((a.text or "").split())
    if not text:
        print("止めた: 進みの一言を --text に書く")
        return 2
    got = inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    gid = _goal(goals, a.goal_update)
    if gid is None:
        return 2
    about: AskId | None = None
    if a.about is not None:
        found = _ask_id(ledger.build(rows)["tasks"], a.about)
        if isinstance(found, Refused):
            print(found.why)
            return 2
        about = found
    if a.dry_run:
        print(f"目標 {gid}（{goals[gid]['title']}）に進みを書く: {text}（--dry-run なので書いていない）")
        return 0
    deliver.log(_home(inboxes, gid) or here, {"id": deliver.new_id(ports.now()), "kind": G.UPDATE, "at": ports.now(), "goal": gid,
                                              "summary": text, "ask": about, "by": _by(a, origin_of(ports, cwd))})
    print(f"目標 {gid}（{goals[gid]['title']}）に進みを書いた: {text}")
    return 0


def link(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goal-link <タスク番号> (--under <目標> | --single)。終了の値を返す。"""
    if (a.under is None) == (not a.single):
        print("止めた: --goal-link は --under <目標>（結ぶ・結び直す）か --single（外す）のどちらか 1 つと一緒に打つ")
        return 2
    got = inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    ask_id = _ask_id(ledger.build(rows)["tasks"], a.goal_link)
    if isinstance(ask_id, Refused):
        print(ask_id.why)
        return 2
    now = G.links(rows, goals).get(ask_id)
    gid = None if a.under is None else _goal(goals, a.under)
    if a.under is not None and gid is None:
        return 2
    if a.under is None and now is None:
        print(f"タスク {ask_id} はどの目標にも結ばれていない（書いていない）")
        return 0
    tie = gid or now
    assert tie is not None   # 結ぶ先も今の結びも無い形は、上で返した
    what = f"目標 {tie}（{goals[tie]['title']}）" + ("に結ぶ" if gid else "から外す")
    if a.dry_run:
        print(f"タスク {ask_id} を{what}（--dry-run なので書いていない）")
        return 0
    origin = origin_of(ports, cwd)
    deliver.log(_home(inboxes, gid or now) or here, G.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, gid, _by(a, origin)))
    print(f"タスク {ask_id} を{what}" + (f"。報告に「目標『{goals[gid]['title']}』の下」と添える" if gid else ""))
    return 0


def _line(g: Goal) -> str:
    bits = [STATUS_WORDS[g["status"]], f"期限 {g['due']}" if g["due"] else "",
            MOMENTUM_WORDS[g["momentum"]] + (f"（{g['momentum_note']}）" if g["momentum_note"] else "") if g["momentum"] else "",
            "持ち主" if g["source"] == G.OWNER else "AI"]
    return "  ".join(b for b in bits if b)


def _task_lines(mine: Sequence[TaskView], depth: int) -> list[str]:
    """目標に結んだタスク mine の行（状態ごとの件数の行と、1 件ずつの行）。"""
    if not mine:
        return []
    counts = collections.Counter(t["label"] for t in mine)
    pad = "  " * depth
    return ([f"{pad}タスク {len(mine)} 件（" + "・".join(f"{k} {n}" for k, n in counts.items()) + "）"]
            + [f"{pad}- [{t['label']}] {t['title'] or '（題なし）'}  {t['id']}" for t in mine])


def _goal_lines(g: Goal, depth: int, mine: Sequence[TaskView]) -> list[str]:
    """目標 1 つの行（題・終わりの条件・結んだタスク）。"""
    pad = "  " * depth
    return ([f"{pad}- {g['title'] or '（題なし）'}  {g['id']}  {_line(g)}"]
            + ([f"{pad}  終わりの条件: {g['done_when']}"] if g["done_when"] else [])
            + _task_lines(mine, depth + 1))


def show(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--goals。終了の値を返す。"""
    got = inbox_rows(ports, cwd)
    if got is None:
        return 2
    _, _, rows = got
    goals, tasks = G.project(rows), ledger.build(rows)["tasks"]
    by_goal: dict[str, list[TaskView]] = collections.defaultdict(list)
    for ask_id, gid in G.links(rows, goals).items():
        if ask_id in tasks:
            by_goal[gid].append(tasks[ask_id])
    keep = {i for i, g in goals.items() if a.all or g["status"] in G.OPEN}
    tops = sorted((g for g in goals.values() if not g["parent"] and g["id"] in keep), key=G.sort_key)
    if not tops:
        print("開いている目標は無い" if not a.all else "目標は無い")
        return 0
    lines = []
    for g in tops:
        lines += _goal_lines(g, 0, by_goal[g["id"]])
        for c in sorted((goals[c] for c, _ in G.descendants(goals, g["id"]) if c in keep), key=G.sort_key):
            lines += _goal_lines(c, 1, by_goal[c["id"]])
    print("\n".join(lines))
    return 0


def for_ask(a: argparse.Namespace, ports: Ports, cwd: str) -> GoalRule | Refused | None:
    """入口の --ask の結び忘れの規則（askflow.send の goal）。規則は {"required"〔打った場所の会社の
    ログに goal の行が在る〕, "goal"〔--under の目標の id か None〕, "title", "inbox"〔その目標の最初の行が在る受信箱〕, "single",
    "area_required"〔打った場所の会社のログに area の行が在る〕, "area"〔--area の領域の id か None〕, "area_title", "area_inbox"〔その
    領域の最初の行が在る受信箱〕}。--under の目標・--area の領域が引けないか、もう使わない（archived）領域なら、タスクを出す前に断る文を
    返す。git でなければ規則を作らずに None（askflow._Asking がその場所を断る）。"""
    common = ports.git.common_dir(cwd)
    if not common:
        return None
    here = deliver.inbox_of(common)
    mine = deliver.records(here)
    rule: GoalRule = {"required": any(r.get("kind") == G.GOAL for r in mine), "goal": None, "title": None, "inbox": None,
            "single": bool(a.single), "area_required": any(r.get("kind") == A.AREA for r in mine), "area": None, "area_title": None,
            "area_inbox": None}
    if a.under is None and getattr(a, "area", None) is None:
        return rule
    inboxes, rows = todo.inboxes_from([here], ports.git.common_dir)
    if a.under is not None:
        why = _goal_rule(rule, a.under, rows, inboxes, here)
        if why:
            return Refused(why)
    if getattr(a, "area", None) is not None:
        why = _area_rule(rule, a.area, rows, inboxes, here)
        if why:
            return Refused(why)
    return rule


def _goal_rule(rule: GoalRule, under: str, rows: Sequence[LogRow], inboxes: Iterable[InboxDir], here: InboxDir) -> str | None:
    """for_ask の規則 rule に --under の目標の分を書く。断るなら、その文。"""
    goals = G.project(rows)
    gid, _ = G.resolve(goals, under)
    if gid is None:
        return f"止めた: --under の目標 {under} がログに無い（g- 付きの id か g- の後の 6 文字で渡す。--goals で見る）。タスクは出していない"
    rule["goal"], rule["title"], rule["inbox"] = gid, goals[gid]["title"], _home(inboxes, gid) or here
    return None


def _area_rule(rule: GoalRule, area: str, rows: Sequence[LogRow], inboxes: Iterable[InboxDir], here: InboxDir) -> str | None:
    """for_ask の規則 rule に --area の領域の分を書く。断るなら、その文。"""
    areas = A.project(rows)
    aid, hits = A.resolve(areas, area)
    if aid is None:
        return (f"止めた: --area の領域 {area} が" + ("ログに無い" if not hits else f" {hits} 件に当たる")
                + "（a- 付きの id か a- の後の 6 文字か題で渡す。--areas で見る）。タスクは出していない")
    if areas[aid]["status"] != A.ACTIVE:
        return f"止めた: 領域 {aid}（{areas[aid]['title']}）はもう使わない（archived）。ほかの領域を --area に渡す。タスクは出していない"
    rule["area"], rule["area_title"], rule["area_inbox"] = aid, areas[aid]["title"], _home(inboxes, aid, A.AREA) or here
    return None
