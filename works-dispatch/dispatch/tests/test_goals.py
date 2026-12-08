"""目標（docs/ledger.md の「目標」。設計は docs/specs/2026-12-05-goals-board-design.md の 1〜4 章と 7 章）: 行の種類 goal・goal_update・
goal_link の射影（時刻の順の重ね合わせ・2 段の親・進みの記録・タスクとの結び）、目標のコマンド（--goal・--goal-set・--goal-update・
--goal-link・--goals・--goal-import）と --by-owner の規則・行の置き場、--ask の結び忘れの規則（--under・--single）。領域（設計 10 章。行の
種類 area・area_link と goal の行の moved_to）の射影とコマンド（--area-add・--area-set・--area-link・--areas・--goal-move）と --ask … --area。
ログは一時のフォルダの本物。"""

import contextlib
import io
import os
import pathlib
import re
import tempfile
import types
import unittest

from . import schemacheck
from .worlds import FlowWorld
import dispatch
import deptstart
import goals
import goals_import
import orders
import wakequeue
from nodes import deliver, provision
from taskcore import ledger
from taskcore import goal as G
from taskcore import area as AR

A, B = "20261201-000001-aaaaaa", "20261201-000002-bbbbbb"
G1, G2, G3, G4 = "g-111111", "g-222222", "g-333333", "g-444444"
GID = re.compile(r"^g-[0-9a-f]{6}$")
AID = re.compile(r"^a-[0-9a-f]{6}$")
R1, R2 = "a-aaaaaa", "a-bbbbbb"

KANBAN = """# TODO

## 今日

### 書類を出す
  - due: 2026-12-05
  - tags: [事務, 税]
  - priority: high
  - steps:
      - [x] 用紙を取る
      - [ ] 書いて出す（調べ aaaaaa）
    ```md
    ## 見出しに見えるメモ
    ### これも札ではない
    ```

### 人と話す
  - tags: []

## 完了

### 終わった札
  - due: 2026-12-01
"""


def ask(i, at, **kw):
    return {"id": i, "kind": "ask", "at": at, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
            "to": {"company": "co", "name": "担当", "path": "/co/dept"}, "file": None, **kw}


def goal(i, at, **kw):
    return {"id": i, "kind": G.GOAL, "at": at, **kw}


def update(i, at, gid, text, **kw):
    return {"id": i, "kind": G.UPDATE, "at": at, "goal": gid, "summary": text, "by": "相談", **kw}


def link(i, at, ask_id, gid):
    return {"id": i, "kind": G.LINK, "at": at, "ask": ask_id, "goal": gid, "by": "相談"}


def area(i, at, **kw):
    return {"id": i, "kind": AR.AREA, "at": at, **kw}


def area_link(i, at, ask_id, aid):
    return AR.link_row(i, at, ask_id, aid, "相談")


def valid(rows):
    return schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger"))


class Kinds(unittest.TestCase):
    """3 つの種類はログの一覧と行の形に載り、タスクの木・タスクの状態に入らない（--todo・待ち受け・Stop フックが飛ばす）。"""

    def test_the_three_kinds_are_in_the_catalog_and_the_schema(self):
        enum = schemacheck.schema("ledger")["properties"]["rows"]["items"]["properties"]["kind"]["enum"]
        for kind in (G.GOAL, G.UPDATE, G.LINK):
            self.assertIn(kind, ledger.KINDS)
            self.assertIsNone(ledger.KINDS[kind])   # タスクを指さない（ledger.subject が None を返す）
            self.assertIn(kind, enum)
        self.assertEqual((G.GOAL, G.UPDATE, G.LINK), ("goal", "goal_update", "goal_link"))

    def test_the_area_kinds_are_in_the_catalog_and_the_schema_and_leave_the_tree_alone(self):
        enum = schemacheck.schema("ledger")["properties"]["rows"]["items"]["properties"]["kind"]["enum"]
        for kind in (AR.AREA, AR.LINK):
            self.assertIn(kind, ledger.KINDS)
            self.assertIsNone(ledger.KINDS[kind])
            self.assertIn(kind, enum)
        self.assertEqual((AR.AREA, AR.LINK), ("area", "area_link"))
        asks = [ask(A, 1), ask(B, 2, cause=A)]
        extra = [area(R1, 3, title="仕組み", summary=None, status="active", order=None, by="相談"),
                 area_link("20261205-000002-dddddd", 4, A, R1), area_link("20261205-000003-eeeeee", 5, B, None),
                 goal(G1, 6, title="一", done_when="main に入る", moved_to=R1)]
        self.assertEqual(ledger.build(asks + extra)["tasks"], ledger.build(asks)["tasks"])
        for r in extra:
            self.assertIsNone(ledger.subject(r), r)
        self.assertEqual(valid(asks + extra), [])

    def test_prototype_fields_are_gone_from_the_schema(self):
        props = schemacheck.schema("ledger")["properties"]["rows"]["items"]["properties"]
        for field in ("tags", "priority", "state", "link"):
            self.assertNotIn(field, props)

    def test_rows_of_the_three_kinds_pass_the_schema_with_nulls(self):
        rows = [goal(G1, 1, title="ABCD に近づく", summary="…", parent=None, source="owner", status="active", due="2026-12-20", order=3,
                     momentum="at_risk", momentum_note="手土産の案が未決のまま 3 日", by="owner",
                     **{"from": {"name": "相談", "session": "s", "place": "/p"}}),
                goal(G1, 2, due=None, order=None, momentum=None, momentum_note=None, summary=None),
                update("20261205-000001-cccccc", 3, G1, "調べ直しの結果報告が来た", ask=A),
                link("20261205-000002-dddddd", 4, A, G1), link("20261205-000003-eeeeee", 5, A, None)]
        self.assertEqual(valid(rows), [])

    def test_by_keeps_the_object_form_of_the_existing_kinds(self):
        # 既存の種類（taken・withdrawn・reordered・remind-done）は by を {"session", "place"} の object で書く。目標の行の文字列の by を
        # 足しても、既存の行の形は変えない（docs/ledger.md の taken・remind-done の行）
        rows = [{"id": A, "kind": "taken", "at": 1, "from": "/p", "to": {"ask": "調べ"}, "name": "調べ", "by": {"session": "s", "place": "/desk"}},
                link("20261205-000002-dddddd", 2, A, G1)]
        self.assertEqual(valid(rows), [])

    def test_the_rows_leave_the_ask_tree_and_its_states_alone(self):
        asks = [ask(A, 1), ask(B, 2, cause=A)]
        extra = [goal(G1, 3, title="一"), update("20261205-000001-cccccc", 4, G1, "進んだ", ask=A),
                 link("20261205-000002-dddddd", 5, A, G1), link("20261205-000003-eeeeee", 6, B, None)]
        self.assertEqual(ledger.build(asks + extra)["tasks"], ledger.build(asks)["tasks"])
        self.assertEqual(ledger.build(extra)["tasks"], {})
        for r in extra:
            self.assertIsNone(ledger.subject(r), r)   # goal_link・goal_update の ask はタスクの行の鍵として読まない


class Project(unittest.TestCase):
    def test_rows_overlay_in_time_order_only_present_fields_and_null_clears(self):
        rows = [goal(G1, 1, title="調べる", summary="要約", due="2026-12-06", order=2, momentum="at_risk", momentum_note="遅い",
                     source="owner", by="owner"),
                goal(G1, 2, due=None, momentum="on_track"),
                goal(G1, 3, title="調べ直す")]
        g = G.project(rows)[G1]
        self.assertEqual((g["title"], g["summary"], g["due"], g["order"]), ("調べ直す", "要約", None, 2))
        self.assertEqual((g["momentum"], g["momentum_note"], g["source"], g["status"]), ("on_track", "遅い", "owner", "active"))
        self.assertEqual((g["created"], g["updated"]), (1, 3))

    def test_defaults_are_active_and_ai_and_unknown_values_are_ignored(self):
        g = G.project([goal(G1, 1, title="一"), goal(G2, 2, title="二", status="paused"), goal(G2, 3, status="done")])
        self.assertEqual((g[G1]["status"], g[G1]["source"], g[G1]["parent"], g[G1]["momentum"]), ("active", "ai", None, None))
        self.assertEqual(g[G2]["status"], "paused")   # 試作の state の値（done）は status にならない

    def test_closed_is_set_by_completed_or_retired_and_cleared_on_reopen(self):
        rows = [goal(G1, 1, title="一"), goal(G1, 4, status="completed")]
        self.assertEqual(G.project(rows)[G1]["closed"], 4)
        self.assertEqual(G.project(rows + [goal(G1, 5, status="retired")])[G1]["closed"], 4)   # 閉じたままなら最初に閉じた時刻
        self.assertIsNone(G.project(rows + [goal(G1, 6, status="active")])[G1]["closed"])

    def test_only_goal_ids_are_projected(self):
        g = G.project([goal(G1, 1, title="一"), goal("20261205-000001-111111", 2, title="試作のタスク番号の形")])
        self.assertEqual(list(g), [G1])

    def test_parents_are_two_levels_and_bad_parents_become_top_level(self):
        rows = [goal(G1, 1, title="上"), goal(G2, 2, title="子", parent=G1), goal(G3, 3, title="孫", parent=G2),
                goal(G4, 4, title="自分", parent=G4), goal("g-555555", 5, title="無い親", parent="g-999999")]
        g = G.project(rows)
        self.assertEqual(g[G2]["parent"], G1)
        for i in (G3, G4, "g-555555"):   # 親が親を持つ・自分を指す・親がログに無い
            self.assertIsNone(g[i]["parent"], i)
        self.assertEqual(g[G1]["children"], [G2])
        self.assertEqual(g[G2]["children"], [])

    def test_times_that_are_not_numbers_become_zero(self):
        g = G.project([goal(G1, "x", title="一", status="completed"), goal(G2, None, title="二"), goal(G3, 3, title="三")])
        self.assertEqual([(g[i]["created"], g[i]["closed"]) for i in (G1, G2, G3)], [(0, 0), (0, None), (3, None)])
        self.assertEqual([x["id"] for x in sorted(g.values(), key=G.sort_key)], [G1, G2, G3])   # 並べても落ちない

    def test_a_goal_whose_parent_was_dropped_can_be_a_parent(self):
        g = G.project([goal(G1, 1, title="親", parent="g-999999"), goal(G2, 2, title="子", parent=G1)])
        self.assertEqual((g[G1]["parent"], g[G2]["parent"]), (None, G1))   # 親を外された G1 は親の無い目標なので、G2 の親になれる
        self.assertEqual(g[G1]["children"], [G2])

    def test_a_two_goal_cycle_leaves_both_top_level(self):
        g = G.project([goal(G1, 1, title="一", parent=G2), goal(G2, 2, title="二", parent=G1)])
        self.assertEqual((g[G1]["parent"], g[G2]["parent"]), (None, None))   # 行の順で片方だけ切らない

    def test_top_of_and_descendants_follow_the_two_levels(self):
        g = G.project([goal(G1, 1, title="上"), goal(G2, 2, title="子", parent=G1), goal(G3, 3, title="子 2", parent=G1)])
        self.assertEqual(G.descendants(g, G1), [(G2, 1), (G3, 1)])
        self.assertEqual((G.top_of(g, G2), G.top_of(g, G1)), (G1, G1))

    def test_updates_are_listed_per_goal_in_time_order(self):
        rows = [goal(G1, 1, title="一"), update("20261205-000002-dddddd", 3, G1, "二つ目"),
                update("20261205-000001-cccccc", 2, G1, "一つ目", ask=A), update("20261205-000003-eeeeee", 4, "g-999999", "無い目標")]
        g = G.project(ledger.merge(rows))
        self.assertEqual([u["summary"] for u in g[G1]["updates"]], ["一つ目", "二つ目"])
        self.assertEqual(g[G1]["updates"][0]["ask"], A)

    def test_links_latest_row_wins_null_unlinks_and_unknown_goals_are_dropped(self):
        C = "20261201-000003-cccccc"
        rows = [goal(G1, 1, title="一"), goal(G2, 2, title="二"),
                link("20261205-000001-000001", 3, A, G1), link("20261205-000002-000002", 4, A, G2),   # 結び直し
                link("20261205-000003-000003", 5, B, G1), link("20261205-000004-000004", 6, B, None),   # 外す
                link("20261205-000005-000005", 7, C, G1), link("20261205-000006-000006", 8, C, "g-999999")]   # 無い目標は捨てる
        self.assertEqual(G.links(rows, G.project(rows)), {A: G2, C: G1})

    def test_prototype_ask_goal_and_goal_link_fields_are_not_read(self):
        rows = [goal(G1, 1, title="一", link=[B]), ask(A, 2, goal=G1)]
        self.assertEqual(G.links(rows, G.project(rows)), {})

    def test_resolve_takes_the_g_id_or_its_six_hex_chars(self):
        g = G.project([goal("g-1a2b3c", 1, title="一")])
        self.assertEqual(G.resolve(g, "g-1a2b3c")[0], "g-1a2b3c")
        self.assertEqual(G.resolve(g, "1a2b3c")[0], "g-1a2b3c")
        self.assertIsNone(G.resolve(g, "20261205-000000-1a2b3c")[0])   # タスク番号の末尾と取り違えない
        self.assertIsNone(G.resolve(g, "ffffff")[0])


class AreaProject(unittest.TestCase):
    """領域の射影（taskcore/area）と、目標から領域へ移した目標（goal の行の moved_to）。設計 10 章。"""

    def test_rows_overlay_in_time_order_and_bad_rows_are_skipped(self):
        rows = [area(R1, 1, title="仕組み", summary="要約", order=2), area(R1, 2, summary=None, status="archived"),
                area("a-zz", 3, title="壊れた id"), area(R2, 4, title="ノート", status="bogus")]
        got = AR.project(rows)
        self.assertEqual(set(got), {R1, R2})
        self.assertEqual((got[R1]["title"], got[R1]["summary"], got[R1]["order"], got[R1]["status"]), ("仕組み", None, 2, "archived"))
        self.assertEqual(got[R2]["status"], "active")   # 知らない status は捨てる
        self.assertEqual([x["id"] for x in sorted(got.values(), key=AR.sort_key)], [R1, R2])   # order の有る方が上

    def test_links_take_the_newest_row_and_null_unlinks(self):
        areas = AR.project([area(R1, 1, title="一"), area(R2, 2, title="二")])
        rows = [area_link("x1", 3, A, R1), area_link("x2", 4, A, R2), area_link("x3", 5, B, R1), area_link("x4", 6, B, None),
                area_link("x5", 7, A, "a-ffffff")]   # ログに無い領域は捨てて前の結びを残す
        self.assertEqual(AR.links(rows, areas), {A: R2})

    def test_a_moved_goal_leaves_the_goal_list_and_its_tasks_go_to_the_area(self):
        rows = [area(R1, 1, title="仕組み"), goal(G1, 2, title="仕組みの直し", source="ai", status="active"),
                goal(G2, 3, title="残る", source="ai", status="active", done_when="main に入る"),
                link("l1", 4, A, G1), link("l2", 5, B, G2), goal(G1, 6, moved_to=R1)]
        self.assertEqual(set(G.project(rows)), {G2})
        self.assertEqual(G.project(rows)[G2]["done_when"], "main に入る")
        self.assertEqual(G.moved(rows), {G1: R1})
        areas = AR.project(rows)
        self.assertEqual(AR.ties(rows, areas), {A: R1})
        # 直の結び（area_link）は移した目標の結びに勝つ
        rows.append(area(R2, 7, title="ノート"))
        rows.append(area_link("l3", 8, A, R2))
        self.assertEqual(AR.ties(rows, AR.project(rows)), {A: R2})

    def test_resolve_takes_the_id_the_six_letters_or_the_exact_title(self):
        areas = AR.project([area(R1, 1, title="仕組み"), area(R2, 2, title="仕組み"), area("a-cccccc", 3, title="ノート")])
        self.assertEqual(AR.resolve(areas, R1), (R1, 1))
        self.assertEqual(AR.resolve(areas, "bbbbbb"), (R2, 1))
        self.assertEqual(AR.resolve(areas, " ノート "), ("a-cccccc", 1))
        self.assertEqual(AR.resolve(areas, "仕組み"), (None, 2))
        self.assertEqual(AR.resolve(areas, "無い"), (None, 0))


class Import(unittest.TestCase):
    def test_kanban_reads_cards_due_steps_and_memo(self):
        cards = goals_import.kanban(KANBAN)
        self.assertEqual([c["title"] for c in cards], ["書類を出す", "人と話す", "終わった札"])   # コードブロックの中の見出しはカードにしない
        first = cards[0]
        self.assertEqual(first["due"], "2026-12-05")
        self.assertEqual(first["steps"], [[True, "用紙を取る"], [False, "書いて出す（調べ aaaaaa）"]])
        self.assertIn("見出しに見えるメモ", first["note"])
        self.assertEqual([c["done"] for c in cards], [False, False, True])   # 完了の列のカード
        self.assertIsNone(goals_import.kanban("## a\n### b\n  - due: 来週\n")[0]["due"])

    def test_refs_ignore_unknown_and_ambiguous_numbers(self):
        tasks = {"20261201-000005-abcdef": {}, "20261202-000006-abcdef": {}, A: {}}
        self.assertEqual(goals_import.refs(f"abcdef と 123456 と {A}", tasks), [A])


class Commands(unittest.TestCase):
    """目標のコマンドを入口（dispatch.main の引数の定義と振り分け）から。会社 co と、co の受信箱を指す行を持つ会社 other。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name).resolve()
        self.root, self.other = base / "co", base / "other"
        self.inbox = self.root / ".git" / "company" / "inbox"
        self.other_inbox = self.other / ".git" / "company" / "inbox"
        for d in (self.inbox, self.other_inbox):
            d.mkdir(parents=True)
        self.now = 1000.0

        def common(cwd):
            for r in (self.root, self.other):
                if str(cwd).startswith(str(r)):
                    return str(r / ".git")
            return None
        self.ports = types.SimpleNamespace(
            git=types.SimpleNamespace(common_dir=common, git_dir=common),
            env={"CLAUDE_CODE_SESSION_ID": "s1"}, now=self.tick, attrs=lambda here: {}, same_process=lambda pid: False,
            cwd=os.getcwd)

    def tick(self):
        self.now += 1
        return self.now

    def run_at(self, where, *argv):
        buf = io.StringIO()
        with contextlib.chdir(where), contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            try:
                rc = dispatch.main(list(argv), ports=self.ports)
            except SystemExit as e:   # 引数の定義が受けない値（argparse）
                rc = e.code
        return rc, buf.getvalue()

    def cmd(self, *argv):
        return self.run_at(self.root, *argv)

    def rows(self, kind=None, inbox=None):
        got = deliver.records(str(inbox or self.inbox))
        return [r for r in got if kind is None or r.get("kind") == kind]

    def goals(self):
        return G.project(self.rows())

    def made(self, *argv):
        """--goal <argv> を打ち、立った目標の id。AI の目標には終わりの条件（--done-when）が要るので、argv に無ければ足す。"""
        before = set(self.goals())
        if "--done-when" not in argv and "owner" not in argv:
            argv += ("--done-when", "終わりの条件")
        rc, out = self.cmd("--goal", *argv)
        self.assertEqual(rc, 0, out)
        (gid,) = set(self.goals()) - before
        return gid

    def owner_goal(self, title="持ち主の目標", *argv):
        return self.made(title, "--goal-source", "owner", "--by-owner", *argv)

    # ---- --goal ----

    def test_goal_writes_one_goal_row_with_a_g_id_and_ai_by_default(self):
        gid = self.made("工場を作る", "--text", "要約", "--on", "2026-12-06", "--order", "3")
        self.assertRegex(gid, GID)
        g = self.goals()[gid]
        self.assertEqual((g["title"], g["summary"], g["due"], g["order"], g["source"], g["status"]),
                         ("工場を作る", "要約", "2026-12-06", 3, "ai", "active"))
        (row,) = self.rows(G.GOAL)
        self.assertNotEqual(row.get("by"), "owner")
        self.assertEqual(row["from"]["session"], "s1")
        self.assertEqual(valid(self.rows()), [])

    def test_an_ai_goal_needs_a_one_line_done_when(self):
        # 終わりの無い分類（「〇〇の直し」）は目標にせず領域にする（設計 10）。AI の目標は、何をしたら終わるかを 1 行で書ける物だけ
        rc, out = self.cmd("--goal", "仕組みの直し")
        self.assertEqual(rc, 2, out)
        self.assertIn("--done-when", out)
        self.assertIn("--area-add", out)
        rc, out = self.cmd("--goal", "仕組みの直し", "--done-when", "一行目\n二行目")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.rows(), [])
        gid = self.made("領域を入れる", "--done-when", "領域の行が main に入る")
        self.assertEqual(self.goals()[gid]["done_when"], "領域の行が main に入る")
        owner = self.owner_goal("持ち主の目標")   # 持ち主の目標には要らない
        self.assertIsNone(self.goals()[owner]["done_when"])
        self.assertEqual(self.cmd("--goal-set", gid, "--done-when", "-")[0], 0)
        self.assertIsNone(self.goals()[gid]["done_when"])
        rc, out = self.cmd("--goals")
        self.assertEqual(rc, 0, out)

    def test_goal_dry_run_writes_nothing(self):
        rc, out = self.cmd("--goal", "見るだけ", "--dry-run", "--done-when", "見たら終わり")
        self.assertEqual((rc, self.rows()), (0, []), out)

    def test_an_owner_goal_needs_by_owner(self):
        rc, out = self.cmd("--goal", "持ち主の", "--goal-source", "owner")
        self.assertEqual(rc, 2, out)
        self.assertIn("--by-owner", out)
        self.assertEqual(self.rows(), [])
        gid = self.owner_goal()
        g, (row,) = self.goals()[gid], self.rows(G.GOAL)
        self.assertEqual((g["source"], row["by"]), ("owner", "owner"))

    def test_bad_values_are_refused_and_write_nothing(self):
        for argv in (("--goal", "  "), ("--goal", "a", "--on", "来週"), ("--goal", "a", "--under", "ffffff"),
                     ("--goal", "a", "--goal-source", "human"), ("--goal", "a", "--order", "上")):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(self.rows(), [])

    def test_prototype_options_are_gone(self):
        gid = self.made("一")
        for argv in (("--goal-done", gid), ("--goal", "a", "--tag", "札"), ("--goal", "a", "--priority", "high"),
                     ("--goal", "a", "--link", A)):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(len(self.rows()), 1)

    def test_md_is_refused_and_points_to_goal_import(self):
        rc, out = self.cmd("--board", "--md", "todo.md")
        self.assertEqual(rc, 2, out)
        self.assertIn("--goal-import", out)

    # ---- 2 段の親 ----

    def test_a_child_goal_under_a_top_goal(self):
        top = self.made("上")
        child = self.made("下", "--under", top[2:])   # g- の後の 6 文字でも引く
        self.assertEqual(self.goals()[child]["parent"], top)

    def test_parents_beyond_two_levels_are_refused(self):
        top = self.made("上")
        child = self.made("下", "--under", top)
        other = self.made("別")
        n = len(self.rows())
        for argv in (("--goal", "孫", "--under", child),   # 親が親を持つ
                     ("--goal-set", other, "--under", other),   # 自分を親にする
                     ("--goal-set", other, "--under", child),   # 親が親を持つ
                     ("--goal-set", top, "--under", other)):   # 子を持つ目標を子にする
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 2, (argv, out))
        self.assertEqual(len(self.rows()), n)

    def test_under_dash_removes_the_parent(self):
        top = self.made("上")
        child = self.made("下", "--under", top)
        self.assertEqual(self.cmd("--goal-set", child, "--under", "-")[0], 0)
        self.assertIsNone(self.goals()[child]["parent"])

    # ---- --goal-set ----

    def test_goal_set_changes_only_the_given_fields_and_dash_clears(self):
        gid = self.made("一", "--text", "要約", "--on", "2026-12-06", "--order", "2")
        rc, out = self.cmd("--goal-set", gid, "--title", "一改め", "--on", "-", "--momentum", "at_risk", "--momentum-note", "遅れ気味")
        self.assertEqual(rc, 0, out)
        g = self.goals()[gid]
        self.assertEqual((g["title"], g["summary"], g["due"], g["order"], g["momentum"], g["momentum_note"]),
                         ("一改め", "要約", None, 2, "at_risk", "遅れ気味"))
        self.assertEqual(self.cmd("--goal-set", gid, "--text", "-", "--order", "-", "--momentum", "-", "--momentum-note", "-")[0], 0)
        g = self.goals()[gid]
        self.assertEqual((g["summary"], g["order"], g["momentum"], g["momentum_note"]), (None, None, None, None))
        self.assertEqual(self.cmd("--goal-set", gid, "--goal-status", "paused")[0], 0)
        self.assertEqual(self.goals()[gid]["status"], "paused")
        self.assertEqual(valid(self.rows()), [])

    def test_goal_set_refuses_bad_values_and_unknown_goals(self):
        gid = self.made("一")
        n = len(self.rows())
        for argv in (("--goal-set", "ffffff", "--title", "x"), ("--goal-set", gid, "--goal-status", "done"),
                     ("--goal-set", gid, "--momentum", "fast"), ("--goal-set", gid, "--on", "来週"), ("--goal-set", gid)):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(len(self.rows()), n)

    def test_goal_set_dry_run_writes_nothing(self):
        gid = self.made("一")
        n = len(self.rows())
        self.assertEqual(self.cmd("--goal-set", gid, "--title", "二", "--dry-run")[0], 0)
        self.assertEqual(len(self.rows()), n)

    def test_owner_goal_changes_that_need_by_owner(self):
        gid = self.owner_goal()
        top = self.made("上")
        n = len(self.rows())
        for argv in (("--goal-set", gid, "--goal-status", "completed"), ("--goal-set", gid, "--goal-status", "retired"),
                     ("--goal-set", gid, "--under", top)):
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 2, (argv, out))
            self.assertIn("--by-owner", out)
        self.assertEqual(len(self.rows()), n)
        ai = self.made("AI の")
        n = len(self.rows())
        rc, out = self.cmd("--goal-set", ai, "--goal-source", "owner")   # ai から owner に上げる
        self.assertEqual(rc, 2, out)
        self.assertEqual(len(self.rows()), n)
        rc, out = self.cmd("--goal-set", gid, "--goal-status", "completed", "--by-owner")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.goals()[gid]["status"], "completed")
        self.assertEqual(self.rows(G.GOAL)[-1]["by"], "owner")

    def test_owner_goal_wording_order_momentum_and_updates_need_no_by_owner(self):
        gid = self.owner_goal()
        for argv in (("--goal-set", gid, "--title", "言い直し"), ("--goal-set", gid, "--text", "要約"),
                     ("--goal-set", gid, "--on", "2026-12-20"), ("--goal-set", gid, "--order", "1"),
                     ("--goal-set", gid, "--momentum", "behind"), ("--goal-update", gid, "--text", "進んだ")):
            rc, out = self.cmd(*argv)
            self.assertEqual(rc, 0, (argv, out))

    def test_ai_goal_status_changes_need_no_by_owner(self):
        gid = self.made("AI の")
        self.assertEqual(self.cmd("--goal-set", gid, "--goal-status", "completed")[0], 0)
        self.assertEqual(self.goals()[gid]["status"], "completed")
        self.assertNotEqual(self.rows(G.GOAL)[-1].get("by"), "owner")

    # ---- --goal-update ----

    def test_goal_update_writes_a_note_on_the_goal(self):
        gid = self.made("一")
        deliver.log(str(self.inbox), ask(A, 1))
        rc, out = self.cmd("--goal-update", gid, "--text", "調べ直しの結果報告が来た", "--about", A[-6:])
        self.assertEqual(rc, 0, out)
        (row,) = self.rows(G.UPDATE)
        self.assertEqual((row["goal"], row["summary"], row["ask"]), (gid, "調べ直しの結果報告が来た", A))
        self.assertNotRegex(row["id"], GID)   # 行の id はタスク番号
        self.assertEqual([u["summary"] for u in self.goals()[gid]["updates"]], ["調べ直しの結果報告が来た"])
        self.assertEqual(valid(self.rows()), [])

    def test_goal_update_needs_text_and_a_known_ask(self):
        gid = self.made("一")
        for argv in (("--goal-update", gid), ("--goal-update", gid, "--text", "x", "--about", "ffffff"),
                     ("--goal-update", "ffffff", "--text", "x")):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(self.rows(G.UPDATE), [])
        self.assertEqual(self.cmd("--goal-update", gid, "--text", "x", "--dry-run")[0], 0)
        self.assertEqual(self.rows(G.UPDATE), [])

    # ---- --goal-link ----

    def test_goal_link_links_relinks_and_unlinks(self):
        one, two = self.made("一"), self.made("二")
        deliver.log(str(self.inbox), ask(A, 1))
        self.assertEqual(self.cmd("--goal-link", A[-6:], "--under", one)[0], 0)
        self.assertEqual(G.links(self.rows(), self.goals()), {A: one})
        self.assertEqual(self.cmd("--goal-link", A, "--under", two[2:])[0], 0)
        self.assertEqual(G.links(self.rows(), self.goals()), {A: two})
        self.assertEqual(self.cmd("--goal-link", A, "--single")[0], 0)
        self.assertEqual(G.links(self.rows(), self.goals()), {})
        self.assertEqual(self.rows(G.LINK)[-1]["goal"], None)
        self.assertEqual(valid(self.rows()), [])

    def test_goal_link_refuses_bad_combinations_and_unknowns(self):
        gid = self.made("一")
        deliver.log(str(self.inbox), ask(A, 1))
        for argv in (("--goal-link", A), ("--goal-link", A, "--under", gid, "--single"), ("--goal-link", "ffffff", "--under", gid),
                     ("--goal-link", A, "--under", "ffffff")):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(self.cmd("--goal-link", A, "--under", gid, "--dry-run")[0], 0)
        self.assertEqual(self.rows(G.LINK), [])

    def test_single_on_an_unlinked_ask_writes_nothing(self):
        self.made("一")
        deliver.log(str(self.inbox), ask(A, 1))
        self.assertEqual(self.cmd("--goal-link", A, "--single")[0], 0)
        self.assertEqual(self.rows(G.LINK), [])

    # ---- 領域（--area-add・--area-set・--area-link・--areas・--goal-move） ----

    def areas(self):
        return AR.project(self.rows())

    def made_area(self, title, *argv):
        before = set(self.areas())
        rc, out = self.cmd("--area-add", title, *argv)
        self.assertEqual(rc, 0, out)
        (aid,) = set(self.areas()) - before
        return aid

    def test_area_add_writes_one_area_row_and_refuses_the_same_title(self):
        aid = self.made_area("仕組み", "--text", "ツールの直し", "--order", "2")
        self.assertRegex(aid, AID)
        x = self.areas()[aid]
        self.assertEqual((x["title"], x["summary"], x["order"], x["status"]), ("仕組み", "ツールの直し", 2, "active"))
        self.assertEqual(self.cmd("--area-add", " 仕組み ")[0], 2)
        self.assertEqual(self.cmd("--area-add", "見るだけ", "--dry-run")[0], 0)
        self.assertEqual(len(self.rows(AR.AREA)), 1)
        self.assertEqual(valid(self.rows()), [])

    def test_area_set_changes_only_the_given_fields(self):
        aid, other = self.made_area("仕組み", "--text", "ツール"), self.made_area("ノート")
        self.assertEqual(self.cmd("--area-set", aid[2:], "--title", "ツールの手入れ")[0], 0)
        self.assertEqual(self.cmd("--area-set", aid, "--area-status", "archived", "--text", "-")[0], 0)
        x = self.areas()[aid]
        self.assertEqual((x["title"], x["summary"], x["status"]), ("ツールの手入れ", None, "archived"))
        for argv in (("--area-set", aid), ("--area-set", aid, "--title", "ノート"), ("--area-set", "ffffff", "--title", "x"),
                     ("--area-set", other, "--area-status", "done")):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(self.areas()[other]["title"], "ノート")

    def test_area_link_links_relinks_unlinks_and_refuses_archived(self):
        one, two = self.made_area("一"), self.made_area("二")
        deliver.log(str(self.inbox), ask(A, 1))
        self.assertEqual(self.cmd("--area-link", A[-6:], "--area", "一")[0], 0)
        self.assertEqual(AR.links(self.rows(), self.areas()), {A: one})
        self.assertEqual(self.cmd("--area-link", A, "--area", two)[0], 0)
        self.assertEqual(AR.links(self.rows(), self.areas()), {A: two})
        self.assertEqual(self.cmd("--area-link", A, "--area", "-")[0], 0)
        self.assertEqual(AR.links(self.rows(), self.areas()), {})
        n = len(self.rows(AR.LINK))
        self.assertEqual(self.cmd("--area-link", A, "--area", "-")[0], 0)   # 結んでいないタスクを外しても書かない
        self.assertEqual(self.cmd("--area-set", one, "--area-status", "archived")[0], 0)
        for argv in (("--area-link", A), ("--area-link", A, "--area", one), ("--area-link", A, "--area", "ffffff"),
                     ("--area-link", "ffffff", "--area", two)):
            self.assertEqual(self.cmd(*argv)[0], 2, argv)
        self.assertEqual(len(self.rows(AR.LINK)), n)
        self.assertEqual(valid(self.rows()), [])

    def test_area_only_goes_with_ask_area_link_and_goal_move(self):
        aid = self.made_area("一")
        self.assertEqual(self.cmd("--goals", "--area", aid)[0], 2)

    def test_areas_lists_active_areas_with_open_task_counts(self):
        rc, out = self.cmd("--areas")
        self.assertEqual(rc, 0, out)
        self.assertIn("--area-add", out)
        one, two = self.made_area("一"), self.made_area("二")
        deliver.log(str(self.inbox), ask(A, 1))
        deliver.log(str(self.inbox), ask(B, 2, cause=A))   # 子は木で親の領域に入る
        self.assertEqual(self.cmd("--area-link", A, "--area", one)[0], 0)
        self.assertEqual(self.cmd("--area-set", two, "--area-status", "archived")[0], 0)
        rc, out = self.cmd("--areas")
        self.assertEqual(rc, 0, out)
        self.assertIn("一", out)
        self.assertIn("終わっていないタスク 2 件", out)
        self.assertNotIn(two, out)
        rc, out = self.cmd("--areas", "--all")
        self.assertIn(two, out)

    def test_goal_move_turns_a_goal_into_an_area_and_keeps_owner_goals_and_parents(self):
        aid = self.made_area("仕組み")
        gid = self.made("仕組みの直し")
        deliver.log(str(self.inbox), ask(A, 1))
        self.assertEqual(self.cmd("--goal-link", A, "--under", gid)[0], 0)
        self.assertEqual(self.cmd("--goal-move", gid, "--area", aid, "--dry-run")[0], 0)
        self.assertIn(gid, self.goals())
        rc, out = self.cmd("--goal-move", gid, "--area", "仕組み")
        self.assertEqual(rc, 0, out)
        self.assertNotIn(gid, self.goals())
        self.assertEqual(AR.ties(self.rows(), self.areas()), {A: aid})
        self.assertEqual(self.rows(G.GOAL)[-1]["moved_to"], aid)
        owner = self.owner_goal()
        self.assertEqual(self.cmd("--goal-move", owner, "--area", aid)[0], 2)   # 持ち主の目標は --by-owner が要る
        top = self.made("上")
        self.made("下", "--under", top)
        self.assertEqual(self.cmd("--goal-move", top, "--area", aid)[0], 2)   # 子の目標を持つ目標は先に子を移す
        self.assertEqual(self.cmd("--goal-move", top)[0], 2)
        shelf = self.made_area("もう使わない")
        self.assertEqual(self.cmd("--area-set", shelf, "--area-status", "archived")[0], 0)
        self.assertEqual(self.cmd("--goal-move", self.made("移す"), "--area", shelf)[0], 2)   # archived の領域へは移さない
        self.assertEqual(self.cmd("--goal-move", owner, "--area", aid, "--by-owner")[0], 0)
        self.assertNotIn(owner, self.goals())
        self.assertEqual(valid(self.rows()), [])

    # ---- 置き場 ----

    def test_rows_for_an_existing_goal_go_to_the_inbox_of_its_first_row(self):
        gid = self.made("co の目標")
        deliver.log(str(self.inbox), ask(A, 1))
        # 会社 other のログから co の受信箱をたどれる（行の file が co の受信箱を指す）
        deliver.log(str(self.other_inbox), ask(B, 2) | {"file": str(self.inbox / "b.md")})
        mine = self.made_at_other("other の目標")
        for argv in (("--goal-set", gid, "--title", "直した"), ("--goal-update", gid, "--text", "進んだ"),
                     ("--goal-link", A, "--under", gid)):
            rc, out = self.run_at(self.other, *argv)
            self.assertEqual(rc, 0, (argv, out))
        self.assertEqual([r["kind"] for r in self.rows(inbox=self.other_inbox)], ["ask", G.GOAL])   # other には other の目標だけ
        self.assertEqual(self.rows(inbox=self.other_inbox)[-1]["id"], mine)
        self.assertEqual([r["kind"] for r in self.rows()], [G.GOAL, "ask", G.GOAL, G.UPDATE, G.LINK])

    def made_at_other(self, title):
        rc, out = self.run_at(self.other, "--goal", title, "--done-when", "終わりの条件")
        self.assertEqual(rc, 0, out)
        (row,) = self.rows(G.GOAL, inbox=self.other_inbox)
        return row["id"]

    # ---- --goals ----

    def test_goals_lists_open_goals_and_all_shows_closed_ones(self):
        top = self.made("上の目標")
        self.made("下の目標", "--under", top)
        done = self.made("完了した目標")
        self.cmd("--goal-set", done, "--goal-status", "completed")
        deliver.log(str(self.inbox), ask(A, 1, title="結んだタスク"))
        self.cmd("--goal-link", A, "--under", top)
        rc, out = self.cmd("--goals")
        self.assertEqual(rc, 0, out)
        for text in ("上の目標", "下の目標"):
            self.assertIn(text, out)
        self.assertNotIn("完了した目標", out)
        self.assertLess(out.index("上の目標"), out.index("下の目標"))
        rc, out = self.cmd("--goals", "--all")
        self.assertEqual(rc, 0, out)
        self.assertIn("完了した目標", out)

    # ---- --goal-import ----

    def write_md(self):
        md = pathlib.Path(self.tmp.name, "todo.md")
        md.write_text(KANBAN, encoding="utf-8")
        return str(md)

    def test_import_makes_owner_goals_with_summary_completed_and_links(self):
        deliver.log(str(self.inbox), ask(A, 1))
        rc, out = self.cmd("--goal-import", self.write_md())
        self.assertEqual(rc, 0, out)
        g = self.goals()
        by_title = {x["title"]: x for x in g.values()}
        self.assertEqual(sorted(by_title), sorted(["書類を出す", "人と話す", "終わった札"]))   # チェックリストの行は目標にしない
        self.assertEqual({x["source"] for x in g.values()}, {"owner"})
        self.assertEqual({r.get("by") for r in self.rows(G.GOAL)}, {"owner"})
        self.assertEqual({x["parent"] for x in g.values()}, {None})
        first = by_title["書類を出す"]
        self.assertEqual(first["due"], "2026-12-05")
        for text in ("用紙を取る", "書いて出す", "見出しに見えるメモ"):
            self.assertIn(text, first["summary"])
        self.assertEqual((by_title["終わった札"]["status"], by_title["人と話す"]["status"]), ("completed", "active"))
        self.assertEqual(G.links(self.rows(), g), {A: first["id"]})
        self.assertEqual(valid(self.rows()), [])

    def test_import_skips_owner_goals_with_the_same_title_and_dry_run_writes_nothing(self):
        md = self.write_md()
        rc, out = self.cmd("--goal-import", md, "--dry-run")
        self.assertEqual((rc, self.rows()), (0, []), out)
        self.assertIn("書類を出す", out)
        self.owner_goal("人と話す")
        self.assertEqual(self.cmd("--goal-import", md)[0], 0)
        self.assertEqual(sorted(x["title"] for x in self.goals().values()), sorted(["人と話す", "書類を出す", "終わった札"]))
        n = len(self.rows())
        rc, out = self.cmd("--goal-import", md)   # 打ち直しても重ならない
        self.assertEqual((rc, len(self.rows())), (0, n), out)


class AskUnder(FlowWorld, unittest.TestCase):
    """--ask の結び忘れの規則（設計 3 章）を入口から。依頼元は本社の窓（self.src）、宛先は立っている部署「調べ」。"""

    GOAL_ID = "g-1a2b3c"

    def put_goal(self):
        deliver.log(self.inbox, goal(self.GOAL_ID, 1.0, title="ABCD に近づく", source="owner", status="active", by="owner"))

    def rows(self, kind):
        return [r for r in deliver.records(self.inbox) if r.get("kind") == kind]

    def nothing_sent(self):
        self.assertEqual(self.rows("ask"), [])
        self.assertEqual(wakequeue.queued(self.inbox, self.g.git_dir(self.place)), [])
        self.assertEqual(self.prompts(), [])

    def test_a_company_without_goals_needs_neither(self):
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.rows(G.LINK), [])

    def test_a_root_ask_without_under_or_single_is_refused_before_sending(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 2, out)
        self.assertIn("--under", out)
        self.assertIn("--single", out)
        self.nothing_sent()

    def test_under_writes_a_goal_link_with_the_ask(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", "1a2b3c")
        self.assertEqual(rc, 0, out)
        (row,) = self.rows("ask")
        (tie,) = self.rows(G.LINK)
        self.assertEqual((tie["ask"], tie["goal"]), (row["id"], self.GOAL_ID))
        self.assertNotIn("goal", row)   # タスクの行に goal は書かない
        self.assertEqual(G.links(deliver.records(self.inbox), G.project(deliver.records(self.inbox))), {row["id"]: self.GOAL_ID})
        self.assertEqual(valid(deliver.records(self.inbox)), [])

    def test_the_same_ask_queued_again_is_linked_to_the_returned_id(self):
        # 同じ本文の打ち直しは順番待ちのタスク番号を返す（新しく積まない）。結ぶと出すので、そのタスク番号への goal_link も書く
        self.put_goal()
        under = ("--ask", "調べ", "--text", "調べて", "--under", "1a2b3c")
        self.assertEqual(self.main(self.src, *under)[0], 0)
        rc, out = self.main(self.src, *under)
        self.assertEqual(rc, 0, out)
        (row,) = self.rows("ask")
        self.assertEqual([(r["ask"], r["goal"]) for r in self.rows(G.LINK)], [(row["id"], self.GOAL_ID)] * 2)
        rc, out = self.main(self.src, *under, "--dry-run")   # dry-run の打ち直しは書かない
        self.assertEqual((rc, len(self.rows(G.LINK))), (0, 2), out)

    def test_the_same_ask_already_taken_is_linked_to_the_held_id(self):
        # 部署が受けて動いているタスクと同じ本文を打ち直すと、動いているタスク番号を返す。そのタスク番号を目標に結ぶ
        self.put_goal()
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "調べて", "--single")[0], 0)
        first = self.take_queued()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", "1a2b3c")
        self.assertEqual(rc, 0, out)
        (tie,) = self.rows(G.LINK)
        self.assertEqual((tie["ask"], tie["goal"]), (first["id"], self.GOAL_ID))
        self.assertEqual(G.links(deliver.records(self.inbox), G.project(deliver.records(self.inbox))), {first["id"]: self.GOAL_ID})
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", "1a2b3c", "--dry-run")
        self.assertEqual((rc, len(self.rows(G.LINK))), (0, 1), out)

    def test_an_unknown_goal_is_refused_before_sending(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", "ffffff")
        self.assertEqual(rc, 2, out)
        self.nothing_sent()
        self.assertEqual(self.rows(G.LINK), [])

    def test_dry_run_writes_no_link(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", self.GOAL_ID, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.rows(G.LINK), [])
        self.assertEqual(self.rows("ask"), [])

    def test_single_writes_nothing_extra(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--single")
        self.assertEqual(rc, 0, out)
        (row,) = self.rows("ask")
        self.assertNotIn("goal", row)
        self.assertEqual(self.rows(G.LINK), [])

    def test_under_and_single_together_are_refused(self):
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--under", self.GOAL_ID, "--single")
        self.assertEqual(rc, 2, out)
        self.nothing_sent()

    def test_an_ask_with_a_cause_needs_neither(self):
        self.put_goal()
        held = "20261201-000009-999999"
        provision.mark(self.src, self.src, {"ask": held}, self.g)   # 打った場所が受けていて、まだ結果報告していないタスク
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        (row,) = self.rows("ask")
        self.assertEqual(row["cause"], held)
        self.assertEqual(self.rows(G.LINK), [])

    # ---- 領域（設計 10 章） ----

    AREA_ID = "a-1a2b3c"

    def put_area(self, status="active"):
        deliver.log(self.inbox, area(self.AREA_ID, 1.0, title="仕組み", status=status, by="相談"))

    def test_a_root_ask_without_area_is_refused_where_areas_exist(self):
        self.put_area()
        self.put_goal()
        for extra in ((), ("--single",), ("--under", self.GOAL_ID)):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", *extra)
            self.assertEqual(rc, 2, (extra, out))
            self.assertIn("--area", out)
        self.nothing_sent()

    def test_area_writes_an_area_link_with_the_ask_and_under_is_optional(self):
        self.put_area()
        self.put_goal()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--area", "仕組み")
        self.assertEqual(rc, 0, out)
        (row,) = self.rows("ask")
        (tie,) = self.rows(AR.LINK)
        self.assertEqual((tie["ask"], tie["area"]), (row["id"], self.AREA_ID))
        self.assertEqual(self.rows(G.LINK), [])
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "別の調べ", "--area", "1a2b3c", "--under", self.GOAL_ID)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.rows(AR.LINK)), 2)
        self.assertEqual(len(self.rows(G.LINK)), 1)
        self.assertEqual(valid(deliver.records(self.inbox)), [])

    def test_an_unknown_or_archived_area_is_refused_before_sending(self):
        self.put_area("archived")
        for key in ("ffffff", self.AREA_ID):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--area", key)
            self.assertEqual(rc, 2, out)
        self.nothing_sent()
        self.assertEqual(self.rows(AR.LINK), [])

    def test_an_ask_with_a_cause_needs_no_area(self):
        self.put_area()
        held = "20261201-000009-999999"
        provision.mark(self.src, self.src, {"ask": held}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.rows(AR.LINK), [])

    def test_internal_callers_are_not_held_by_the_rule(self):
        # リマインダー・起動・合図・PR のスレッドのタスクは vars(a) を写して orders.ask を呼ぶ。規則は入口の --ask だけに掛かる
        self.put_goal()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orders.ask(self.ask_args(ask="調べ", text="調べて"), self.ports, self.src, deptstart._task)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual(len(self.rows("ask")), 1)


if __name__ == "__main__":
    unittest.main()
