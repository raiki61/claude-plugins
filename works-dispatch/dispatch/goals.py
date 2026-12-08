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
--goal-import <md>（migrate）: Markdown Kanban の md（~/todo/todo.md）のカードを持ち主の目標に移す（1 度だけ）。
--ask … [--area <領域>] [--under <目標> | --single]（for_ask）: 入口の --ask の結び忘れの規則を作る（判じるのは orders._ask）。ログに
  領域の在る会社のルートのタスクは --area が要り、領域の無い会社でログに目標の在る物は --under か --single が要る。

行は目標を立てた会社の受信箱に置く: --goal・--goal-import は打った場所の会社の受信箱、--goal-set・--goal-update・--goal-link・
--ask … --under はその目標の最初の行が在る受信箱。
"""

import os
import re
import time

import roster
import todo
from ports import chat
from nodes import deliver
from taskcore import ledger
from taskcore import goal as G
from taskcore import area as A

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLEAR = "-"   # --goal-set で値を消す字
REF = re.compile(r"(?<![0-9A-Za-z-])((?:\d{8}-\d{6}-)?[0-9a-f]{6})(?![0-9A-Za-z])")   # md に書いたタスク番号（全部か末尾の 6 文字）
STATUS_WORDS = {G.ACTIVE: "進行中", G.PAUSED: "一時停止", G.COMPLETED: "達成", G.RETIRED: "中止"}
MOMENTUM_WORDS = {"on_track": "順調", "at_risk": "危うい", "behind": "遅れ"}


def _due(text):
    """期限の字（YYYY-MM-DD）を確かめた物か、読めなければ False。"""
    text = (text or "").strip()
    if not DATE.match(text):
        return False
    try:
        time.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return text


def _ledger(ports, cwd):
    """(打った場所の受信箱, たどった受信箱の並び, 全部の行) か、git でなければ None。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return None
    here = deliver.inbox_of(common)
    inboxes, rows = todo.inboxes_from([here], ports.git.common_dir)
    return here, inboxes, rows


def _ask_id(tasks, key):
    """タスク番号（全部か末尾の 6 文字）をログのタスク番号に引く。(タスク番号か None, 誤りの文か None)。"""
    key = (key or "").strip()
    hits = [i for i in tasks if i == key or (len(key) == 6 and i.endswith("-" + key))]
    if len(hits) != 1:
        return None, f"止めた: タスク番号 {key} がログに" + ("無い" if not hits else f" {len(hits)} 件ある（長いタスク番号で渡す）")
    return hits[0], None


def _goal(goals, key, what="目標"):
    """目標の id か、引けなければ誤りを出して None。"""
    gid, _ = G.resolve(goals, key)
    if gid is None:
        print(f"止めた: {what} {key} がログに無い（g- 付きの id か g- の後の 6 文字で渡す。--goals で見る）")
    return gid


def _origin(ports, cwd):
    sid = chat.session_of(ports.env)
    return {"name": roster.place_name(cwd, sid, ports), "session": sid, "place": cwd}


def _by(a, origin):
    """行の by: --by-owner なら owner（持ち主の言葉で書いた）、ほかは書いた会話の名前。"""
    return G.OWNER if a.by_owner else origin["name"]


def _home(inboxes, gid, kind=G.GOAL):
    """目標 gid（kind が area なら領域）の最初の行が在る受信箱（無ければ None）。"""
    for inbox in inboxes:
        if any(r.get("kind") == kind and r.get("id") == gid for r in deliver.records(inbox)):
            return inbox
    return None


def _clearable(value):
    """--goal-set の値: (消すなら True, 字)。"""
    value = (value or "").strip()
    return value == CLEAR, value


def _fields(a, goals, me=None):
    """--title・--text・--on・--order・--under・--goal-status・--goal-source・--momentum・--momentum-note・--done-when から、行に書くフィールド。
    me は直す目標（--goal-set）。誤りなら (None, 文)。"""
    row = {}
    for step in (_title_text_on_order, _status_source, _momentum_done_when):
        stop = step(a, row)
        if stop:
            return stop
    if a.under is not None:
        stop = _under_field(a, goals, me, row)
        if stop:
            return stop
    return row, None


def _title_text_on_order(a, row):
    """--title・--text・--on・--order を row に書く。誤りなら (None, 文)、無ければ None。"""
    if getattr(a, "goal_title", None) is not None:
        title = " ".join(a.goal_title.split())
        if not title:
            return None, "止めた: --title が空"
        row["title"] = title
    if a.text is not None:
        gone, text = _clearable(a.text)
        row["summary"] = None if gone or not text else text
    if a.on is not None:
        gone, text = _clearable(a.on)
        due = None if gone else _due(text)
        if due is False:
            return None, f"止めた: 期限 --on {a.on} を日付に読めない（YYYY-MM-DD。消すなら -）"
        row["due"] = due
    if a.order is not None:
        gone, text = _clearable(a.order)
        if not gone and not re.fullmatch(r"-?\d+", text):
            return None, f"止めた: --order {a.order} は整数（小さいほど上。消すなら -）"
        row["order"] = None if gone else int(text)
    return None


def _status_source(a, row):
    """--goal-status・--goal-source を row に書く。誤りなら (None, 文)、無ければ None。"""
    if a.goal_status is not None:
        if a.goal_status not in G.STATUSES:
            return None, f"止めた: --goal-status は {'・'.join(G.STATUSES)} のどれか"
        row["status"] = a.goal_status
    if a.goal_source is not None:
        if a.goal_source not in G.SOURCES:
            return None, f"止めた: --goal-source は {'・'.join(G.SOURCES)} のどれか"
        row["source"] = a.goal_source
    return None


def _momentum_done_when(a, row):
    """--momentum・--momentum-note・--done-when を row に書く。誤りなら (None, 文)、無ければ None。"""
    if a.momentum is not None:
        gone, text = _clearable(a.momentum)
        if not gone and text not in G.MOMENTUM:
            return None, f"止めた: --momentum は {'・'.join(G.MOMENTUM)} のどれか（消すなら -）"
        row["momentum"] = None if gone else text
    if a.momentum_note is not None:
        gone, text = _clearable(a.momentum_note)
        row["momentum_note"] = None if gone or not text else " ".join(text.split())
    if getattr(a, "done_when", None) is not None:
        gone, text = _clearable(a.done_when)
        if "\n" in text:
            return None, "止めた: --done-when は 1 行で書く（何をしたら終わるか。1 行で書けないなら目標でなく領域にする）"
        row["done_when"] = None if gone or not text else " ".join(text.split())
    return None


def _under_field(a, goals, me, row):
    """--under（親の目標）を row に書く。誤りなら (None, 文か None)、無ければ None。"""
    gone, text = _clearable(a.under)
    if gone:
        row["parent"] = None
        return None
    parent = _goal(goals, text, "親の目標")
    if parent is None:
        return None, None
    why = _two_levels(goals, parent, me)
    if why:
        return None, why
    row["parent"] = parent
    return None


def _two_levels(goals, parent, me):
    """目標は 2 段まで: 親にできない訳か None。"""
    if parent == me:
        return f"止めた: 目標 {parent} を自分の親にはできない"
    if goals[parent]["parent"]:
        return f"止めた: 目標 {parent}（{goals[parent]['title']}）は親を持つので親にできない（目標は 2 段まで）"
    if me and goals[me]["children"]:
        return f"止めた: 目標 {me}（{goals[me]['title']}）は子を持つので子にできない（目標は 2 段まで）"
    return None


def _refuse_owner(what):
    print(f"止めた: {what}のは、持ち主の言葉があった時だけ。持ち主が言ったなら --by-owner を付けて打ち直す（行の by が owner になる）")
    return 2


def add(a, ports, cwd):
    """--goal <題>。終了の値を返す。"""
    title = " ".join((a.goal or "").split())
    if not title:
        print("止めた: 目標の題を --goal に書く")
        return 2
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    here, _, rows = got
    goals = G.project(rows)
    fields, err = _fields(a, goals)
    if fields is None:
        if err:
            print(err)
        return 2
    source = fields.pop("source", G.AI)
    if source == G.OWNER and not a.by_owner:
        return _refuse_owner("持ち主の目標（--goal-source owner）を立てる")
    if source == G.AI and not fields.get("done_when"):
        print("止めた: AI の目標は、何をしたら終わるかを 1 行で書ける物だけ立てる。--done-when <終わりの条件の 1 行> を足して打ち直す。"
              "終わりの無い分類（「〇〇の直し」のような、続けて来るタスクの束）なら、目標でなく領域にする（--area-add <題>。--areas で見る）")
        return 2
    origin = _origin(ports, cwd)
    gid = G.new_id(goals)
    row = {"id": gid, "kind": G.GOAL, "at": ports.now(), "by": _by(a, origin), "title": title, "source": source,
           "status": G.ACTIVE, **fields, "from": origin}
    where = f"（{goals[fields['parent']]['title']} の下）" if fields.get("parent") else ""
    if a.dry_run:
        print(f"目標を立てる: {title}{where}  source {source}（--dry-run なので書いていない）")
        return 0
    deliver.log(here, row)
    print(f"目標を立てた: {gid}  {title}{where}  source {source}。タスクを結ぶのは --ask … --under {gid}")
    return 0


def change(a, ports, cwd):
    """--goal-set <目標>。終了の値を返す。"""
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    gid = _goal(goals, a.goal_set)
    if gid is None:
        return 2
    fields, err = _fields(a, goals, me=gid)
    if fields is None:
        if err:
            print(err)
        return 2
    if not fields:
        print("止めた: 直すフィールドが無い（--title・--text・--on・--order・--under・--goal-status・--goal-source・--momentum・--momentum-note・"
              "--done-when）")
        return 2
    g = goals[gid]
    owner = G.OWNER in (g["source"], fields.get("source"))
    if owner and not a.by_owner:
        if "parent" in fields:
            return _refuse_owner("持ち主の目標の親を変える")
        if fields.get("status") in G.CLOSED:
            return _refuse_owner(f"持ち主の目標を {fields['status']} にする")
        if fields.get("source") == G.OWNER and g["source"] != G.OWNER:
            return _refuse_owner("ai の目標を持ち主の目標（owner）に上げる")
    shown = "・".join(f"{k}={v}" for k, v in fields.items())
    if a.dry_run:
        print(f"目標 {gid}（{g['title']}）を直す: {shown}（--dry-run なので書いていない）")
        return 0
    origin = _origin(ports, cwd)
    deliver.log(_home(inboxes, gid) or here, {"id": gid, "kind": G.GOAL, "at": ports.now(), "by": _by(a, origin), **fields, "from": origin})
    print(f"目標 {gid}（{g['title']}）を直した: {shown}")
    return 0


def note(a, ports, cwd):
    """--goal-update <目標> --text <一言> [--about <タスク番号>]。終了の値を返す。"""
    text = " ".join((a.text or "").split())
    if not text:
        print("止めた: 進みの一言を --text に書く")
        return 2
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    gid = _goal(goals, a.goal_update)
    if gid is None:
        return 2
    about = None
    if a.about is not None:
        about, err = _ask_id(ledger.build(rows)["tasks"], a.about)
        if err:
            print(err)
            return 2
    if a.dry_run:
        print(f"目標 {gid}（{goals[gid]['title']}）に進みを書く: {text}（--dry-run なので書いていない）")
        return 0
    deliver.log(_home(inboxes, gid) or here, {"id": deliver.new_id(ports.now()), "kind": G.UPDATE, "at": ports.now(), "goal": gid,
                                              "summary": text, "ask": about, "by": _by(a, _origin(ports, cwd))})
    print(f"目標 {gid}（{goals[gid]['title']}）に進みを書いた: {text}")
    return 0


def link(a, ports, cwd):
    """--goal-link <タスク番号> (--under <目標> | --single)。終了の値を返す。"""
    if (a.under is None) == (not a.single):
        print("止めた: --goal-link は --under <目標>（結ぶ・結び直す）か --single（外す）のどちらか 1 つと一緒に打つ")
        return 2
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    here, inboxes, rows = got
    goals = G.project(rows)
    ask_id, err = _ask_id(ledger.build(rows)["tasks"], a.goal_link)
    if err:
        print(err)
        return 2
    now = G.links(rows, goals).get(ask_id)
    gid = None
    if a.under is not None:
        gid = _goal(goals, a.under)
        if gid is None:
            return 2
    elif now is None:
        print(f"タスク {ask_id} はどの目標にも結ばれていない（書いていない）")
        return 0
    what = f"目標 {gid}（{goals[gid]['title']}）に結ぶ" if gid else f"目標 {now}（{goals[now]['title']}）から外す"
    if a.dry_run:
        print(f"タスク {ask_id} を{what}（--dry-run なので書いていない）")
        return 0
    origin = _origin(ports, cwd)
    deliver.log(_home(inboxes, gid or now) or here, G.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, gid, _by(a, origin)))
    print(f"タスク {ask_id} を{what}" + (f"。報告に「目標『{goals[gid]['title']}』の下」と添える" if gid else ""))
    return 0


def _line(g):
    bits = [STATUS_WORDS[g["status"]], f"期限 {g['due']}" if g["due"] else "",
            MOMENTUM_WORDS[g["momentum"]] + (f"（{g['momentum_note']}）" if g["momentum_note"] else "") if g["momentum"] else "",
            "持ち主" if g["source"] == G.OWNER else "AI"]
    return "  ".join(b for b in bits if b)


def show(a, ports, cwd):
    """--goals。終了の値を返す。"""
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    _, _, rows = got
    goals, tasks = G.project(rows), ledger.build(rows)["tasks"]
    by_goal = {}
    for ask_id, gid in G.links(rows, goals).items():
        by_goal.setdefault(gid, []).append(ask_id)
    keep = (lambda g: True) if a.all else (lambda g: g["status"] in G.OPEN)
    tops = sorted((g for g in goals.values() if not g["parent"] and keep(g)), key=G.sort_key)
    if not tops:
        print("開いている目標は無い" if not a.all else "目標は無い")
        return 0

    def asks_of(gid, depth):
        mine = [tasks[i] | {"id": i} for i in by_goal.get(gid, []) if i in tasks]
        if not mine:
            return []
        counts = {}
        for t in mine:
            counts[t["label"]] = counts.get(t["label"], 0) + 1
        out = [f"{'  ' * depth}タスク {len(mine)} 件（" + "・".join(f"{k} {n}" for k, n in counts.items()) + "）"]
        return out + [f"{'  ' * depth}- [{t['label']}] {t['title'] or '（題なし）'}  {t['id']}" for t in mine]
    lines = []
    for g in tops:
        lines.append(f"- {g['title'] or '（題なし）'}  {g['id']}  {_line(g)}")
        lines += [f"  終わりの条件: {g['done_when']}"] if g["done_when"] else []
        lines += asks_of(g["id"], 1)
        for c in sorted((goals[c] for c, _ in G.descendants(goals, g["id"]) if keep(goals[c])), key=G.sort_key):
            lines.append(f"  - {c['title'] or '（題なし）'}  {c['id']}  {_line(c)}")
            lines += [f"    終わりの条件: {c['done_when']}"] if c["done_when"] else []
            lines += asks_of(c["id"], 2)
    print("\n".join(lines))
    return 0


# ---- todo.md から移す（--goal-import） ----

H2 = re.compile(r"^##\s+(.+?)\s*$")
H3 = re.compile(r"^###\s+(.+?)\s*$")
DUE = re.compile(r"^\s{1,4}-\s+due\s*:\s*(.*?)\s*$")
STEP = re.compile(r"^\s+-\s+\[([ xX])\]\s+(.*?)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
DONE_COLUMNS = ("済", "完了", "done", "Done", "DONE")


def kanban(text):
    """Markdown Kanban（VS Code の拡張 holooooo.markdown-kanban）の形の md からカードの並び。## が列、### がカード、カードの下の
    「- due:」と「- [ ]」「- [x]」の行、``` で囲んだメモを読む（tags・priority などほかの行は読まない）。完了の列（DONE_COLUMNS）の
    カードは done。[{"title", "column", "done", "due", "steps": [[完了か, 字]], "note"}]。"""
    cards, column, card, fence = [], None, None, False
    for line in (text or "").splitlines():
        if FENCE.match(line):
            fence = not fence
            continue
        if fence:
            if card is not None:
                card["note"].append(line.strip())
            continue
        m = H2.match(line)
        if m:
            column, card = m.group(1), None
            continue
        m = H3.match(line)
        if m:
            card = {"title": m.group(1), "column": column, "done": (column or "").strip() in DONE_COLUMNS, "due": None, "steps": [], "note": []}
            cards.append(card)
            continue
        if card is None:
            continue
        m = STEP.match(line)
        if m:
            card["steps"].append([m.group(1) != " ", m.group(2)])
            continue
        m = DUE.match(line)
        if m:
            card["due"] = _due(m.group(1)) or None
    for c in cards:
        c["note"] = "\n".join(c["note"]).strip() or None
    return cards


def refs(text, tasks):
    """字に書いたタスク番号（全部か末尾の 6 文字）のうち、ログのタスクにちょうど 1 つ当たる物の番号の並び（書いた順）。"""
    tails = {}
    for i in tasks:
        tails.setdefault(i.rsplit("-", 1)[-1], []).append(i)
    out = []
    for m in REF.finditer(text or ""):
        key = m.group(1)
        hit = [key] if key in tasks else tails.get(key, []) if len(key) == 6 else []
        if len(hit) == 1 and hit[0] not in out:
            out.append(hit[0])
    return out


def plan_import(cards, goals, tasks, now, row_id, origin):
    """移す行の並びと、移さないカードの題の並び。カード 1 枚を持ち主の目標（source owner・by owner）1 件にし、チェックリストとメモを
    summary に写す（チェックリストの行は目標にしない）。カードの題・チェックリスト・メモに書いたタスク番号のタスクを goal_link で結ぶ。
    同じ題の持ち主の目標がログに在るカードは移さない。row_id は goal_link の行のタスク番号を作る関数。"""
    have = {g["title"] for g in goals.values() if g["source"] == G.OWNER}
    made, rows, skipped = set(goals), [], []
    for c in cards:
        if c["title"] in have:
            skipped.append(c["title"])
            continue
        have.add(c["title"])
        gid = G.new_id(made)
        made.add(gid)
        checks = [f"- [{'x' if done else ' '}] {step}" for done, step in c["steps"]]
        summary = "\n".join(checks + ([c["note"]] if c["note"] else [])) or None
        rows.append({"id": gid, "kind": G.GOAL, "at": now, "by": G.OWNER, "title": c["title"], "summary": summary, "parent": None,
                     "source": G.OWNER, "status": G.COMPLETED if c["done"] else G.ACTIVE, "due": c["due"], "from": origin})
        text = "\n".join([c["title"], *(s[1] for s in c["steps"]), c["note"] or ""])
        rows += [G.link_row(row_id(), now, ask_id, gid, G.OWNER) for ask_id in refs(text, tasks)]
    return rows, skipped


def migrate(a, ports, cwd):
    """--goal-import <md>。終了の値を返す。"""
    path = os.path.abspath(os.path.expanduser(a.goal_import))
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        print(f"止めた: {path} を読めない（{e}）")
        return 2
    got = _ledger(ports, cwd)
    if got is None:
        return 2
    here, _, rows = got
    cards = kanban(text)
    if not cards:
        print(f"止めた: {path} にカード（### の見出し）が無い")
        return 2
    plan, skipped = plan_import(cards, G.project(rows), ledger.build(rows)["tasks"], ports.now(), lambda: deliver.new_id(ports.now()),
                                _origin(ports, cwd))
    made = [r for r in plan if r["kind"] == G.GOAL]
    for r in made:
        tied = sum(1 for x in plan if x["kind"] == G.LINK and x["goal"] == r["id"])
        print(f"{'移す' if not a.dry_run else '移す見込み'}: {r['title']}（結ぶタスク {tied} 件"
              + (f"・期限 {r['due']}" if r["due"] else "") + ("・完了" if r["status"] == G.COMPLETED else "") + "）")
    for t in skipped:
        print(f"移さない: {t}（同じ題の持ち主の目標がもうログに在る）")
    if a.dry_run:
        print(f"全 {len(made)} 件（--dry-run なので書いていない）")
        return 0
    for r in plan:
        deliver.log(here, r)
    print(f"移した: 持ち主の目標 {len(made)} 件（結びを含めて {len(plan)} 行）を {here} のログへ。この md はもう読まない")
    return 0


def for_ask(a, ports, cwd):
    """入口の --ask の結び忘れの規則（orders.ask の goal）。(規則か None, 誤りの文か None)。規則は {"required"〔打った場所の会社の
    ログに goal の行が在る〕, "goal"〔--under の目標の id か None〕, "title", "inbox"〔その目標の最初の行が在る受信箱〕, "single",
    "area_required"〔打った場所の会社のログに area の行が在る〕, "area"〔--area の領域の id か None〕, "area_title", "area_inbox"〔その
    領域の最初の行が在る受信箱〕}。--under の目標・--area の領域が引けないか、もう使わない（archived）領域なら、タスクを出す前に断る文を
    返す。git でなければ規則を作らない（orders._ask がその場所を断る）。"""
    common = ports.git.common_dir(cwd)
    if not common:
        return None, None
    here = deliver.inbox_of(common)
    mine = deliver.records(here)
    rule = {"required": any(r.get("kind") == G.GOAL for r in mine), "goal": None, "title": None, "inbox": None,
            "single": bool(a.single), "area_required": any(r.get("kind") == A.AREA for r in mine), "area": None, "area_title": None,
            "area_inbox": None}
    if a.under is None and getattr(a, "area", None) is None:
        return rule, None
    inboxes, rows = todo.inboxes_from([here], ports.git.common_dir)
    if a.under is not None:
        goals = G.project(rows)
        gid, _ = G.resolve(goals, a.under)
        if gid is None:
            return None, f"止めた: --under の目標 {a.under} がログに無い（g- 付きの id か g- の後の 6 文字で渡す。--goals で見る）。タスクは出していない"
        rule.update(goal=gid, title=goals[gid]["title"], inbox=_home(inboxes, gid) or here)
    if getattr(a, "area", None) is not None:
        areas = A.project(rows)
        aid, hits = A.resolve(areas, a.area)
        if aid is None:
            return None, (f"止めた: --area の領域 {a.area} が" + ("ログに無い" if not hits else f" {hits} 件に当たる")
                          + "（a- 付きの id か a- の後の 6 文字か題で渡す。--areas で見る）。タスクは出していない")
        if areas[aid]["status"] != A.ACTIVE:
            return None, f"止めた: 領域 {aid}（{areas[aid]['title']}）はもう使わない（archived）。ほかの領域を --area に渡す。タスクは出していない"
        rule.update(area=aid, area_title=areas[aid]["title"], area_inbox=_home(inboxes, aid, A.AREA) or here)
    return rule, None
