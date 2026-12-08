#!/usr/bin/env python3
"""目標の `--goal-import <md>`（Markdown Kanban の md のカードを持ち主の目標に 1 度だけ移す）の流れ。md を読んでカードにする部品
（`kanban`・`refs`）と、移す行を決める部品（`plan_import`）と入口（`migrate`）を持つ。ほかの目標のコマンドと `--ask` の規則は goals.py。"""

import os
import re

import goals
from nodes import deliver
from taskcore import ledger
from taskcore import goal as G

REF = re.compile(r"(?<![0-9A-Za-z-])((?:\d{8}-\d{6}-)?[0-9a-f]{6})(?![0-9A-Za-z])")   # md に書いたタスク番号（全部か末尾の 6 文字）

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
        if card is not None:
            _card_line(card, line)
    for c in cards:
        c["note"] = "\n".join(c["note"]).strip() or None
    return cards


def _card_line(card, line):
    """カードの下の 1 行を読む: チェックリストの行は steps に、「- due:」の行は due に入れる。ほかの行は読まない。"""
    m = STEP.match(line)
    if m:
        card["steps"].append([m.group(1) != " ", m.group(2)])
        return
    m = DUE.match(line)
    if m:
        card["due"] = goals.date_of(m.group(1)) or None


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
    got = goals.inbox_rows(ports, cwd)
    if got is None:
        return 2
    here, _, rows = got
    cards = kanban(text)
    if not cards:
        print(f"止めた: {path} にカード（### の見出し）が無い")
        return 2
    plan, skipped = plan_import(cards, G.project(rows), ledger.build(rows)["tasks"], ports.now(), lambda: deliver.new_id(ports.now()),
                                goals.origin_of(ports, cwd))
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


