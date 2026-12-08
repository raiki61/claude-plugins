"""--pr で開く・--open-only・--then・立て直し（refresh）を入口から。"""

import json
import os
import pathlib
import unittest

from .dispatch_cases import FakePorts, pr, typed
from .test_launch_turn import CATCHUP
import claudex_talk
import catchup_depts
import catchups
import filex
import wiring
import herdr as real_herdr
from nodes import report, turn
from .lifecycle_cases import LifecycleWorld, run_main, line


class LifecycleOpen(LifecycleWorld, unittest.TestCase):

    def test_own_pr_without_reviewers_is_opened_with_catchup_only(self):
        ports = FakePorts([pr(1)], git=self.g)
        ports.acts = {1: {"reviewers": False, "last_other": None}}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"], [f"{CATCHUP} 1"])  # 2 ターン目は送らない
        self.assertIn("/catchup だけ", out)

    def test_naming_the_pr_opens_it_even_without_reviewers(self):
        ports = FakePorts([], git=self.g)
        ports.acts = {1: {"reviewers": False, "last_other": None}}
        ports.pr_info = lambda repo, n: pr(n)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"], [f"{CATCHUP} 1"])

    def test_naming_a_pr_with_an_open_idle_conversation_reopens_it_without_news(self):
        # 持ち主 2026-11-23「開いてっていったときに絶対にcatchupうつの修正させて」（タスク 2d6839）。前は already_open で黙って飛ばした
        path = self.place(1)
        self.sent({"o/r#1": {"at": 1000.0, "head": self.g.head_sha(path), "via": "listing"}})
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        old = self.talking_in(ports, path, started=900.0)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        w = ports.term.writes
        self.assertEqual(w[0], ("prompt", old["pane_id"], "/exit", False))
        self.assertIn(f"{CATCHUP} 1", [x[2] for x in w if x[0] == "prompt"])
        self.assertNotIn(report.SKIPPED, out)
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertNotIn("via", sent["o/r#1"])   # 名指しで立て直した会話は、後の一覧の回で閉じない

    def test_open_only_opens_the_pr_place_without_catchup_and_marks_the_record(self):
        # タスク 4f95ed。持ち主「dispatch させるだけなのに catchup まで打ってほしくない場合がある」
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        ports.now = lambda: 4242.0
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--open-only")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("opened"), out)
        self.assertIn(("run", ports.term.panes()[0]["pane_id"], typed("claude-a1")), ports.term.writes)
        self.assertEqual([x for x in ports.term.writes if x[0] == "prompt"], [])
        self.assertNotIn(report.SKIPPED, out)
        self.assertFalse(hasattr(ports, "saved_cost"))   # /catchup を待っていないので 1 件あたりの使用率を測らない
        path = self.linked(ports)[0]["path"]
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertEqual(sent["o/r#1"], {"at": 4242.0, "head": self.g.head_sha(path), "via": catchup_depts.OPEN_ONLY})

    def test_open_only_conversation_is_not_refreshed_by_the_listing_but_naming_it_does(self):
        # 印が控えに残る間は、相手の新しい返事が有っても一覧の回は /catchup を送り直さない。--pr で名指せば送り直し、印を消す
        path = self.place(1)
        self.sent({"o/r#1": {"at": 100.0, "head": self.g.head_sha(path), "via": catchup_depts.OPEN_ONLY}})
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("open_only"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn(f"- #1: {report.WHY['open_only']}（open_only）", out)
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        self.talking_in(ports, path)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertNotIn("via", sent["o/r#1"])

    def test_open_only_leaves_an_open_conversation_as_it_is(self):
        path = self.place(1)
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        self.talking_in(ports, path)
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--open-only")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("already_open"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn("#1: 会話がもう開いているので、--open-only は会話に触らずに残した", out)

    def test_open_only_conversation_is_never_closed_as_off_turn(self):
        # 持ち主が手で打つ会話なので、自分の番でなくなっても一覧の回は閉じない（一覧の回の印 via: listing が無い）
        path, ports, _ = self.off_turn()
        self.sent({"o/r#3": {"at": 200.0, "head": self.g.head_sha(path), "via": catchup_depts.OPEN_ONLY}})
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn("#3 feat/3: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（"
                      "送った記録に一覧の回の印 via: listing が無い", out)

    def test_then_types_commands_in_order_into_an_open_idle_conversation_without_reopening_it(self):
        # タスク 96bf89。開いている手すきの会話は閉じて開き直さず、その会話に 1 本ずつ順に打つ。2 ターン目の文も /catchup も打たない
        path = self.place(1)
        self.sent({"o/r#1": {"at": 1000.0, "head": self.g.head_sha(path)}})
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        old = self.talking_in(ports, path, started=900.0)
        ports.term.screen = self.BOX
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/attention:check-world 1", "--then", "/code-review high")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        # 1 本目は終わりを待ち（wait が真）、2 本目はその後に待たずに打つ
        self.assertEqual(ports.term.writes, [("prompt", old["pane_id"], "/attention:check-world 1", True),
                                             ("prompt", old["pane_id"], "/code-review high", False)])
        self.assertIn("#1: 開いていた会話に --then の 2 本のうち 2 本を打った", out)
        self.assertNotIn(report.SKIPPED, out)
        got = self.then_record()["o/r#1"]
        self.assertEqual((got["commands"], got["typed"], got["outcome"], got["conversation"]),
                         (["/attention:check-world 1", "/code-review high"], 2, "sent", "open"))
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertEqual(sent["o/r#1"]["at"], 1000.0)   # /catchup を打っていないので、送った時刻は動かさない

    def test_then_does_not_type_over_typed_text_or_into_a_busy_conversation(self):
        for status, screen, want in (("idle", "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20, "typing"), ("idle", "", "typing"),
                                     ("busy", self.BOX, "busy")):
            with self.subTest(want=want, screen=screen):
                self.setUp()
                path = self.place(1)
                ports = FakePorts([], git=self.g)
                ports.pr_info = lambda repo, n: pr(n)
                self.talking_in(ports, path, status=status)
                ports.term.screen = screen
                rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a", "--then", "/b")
                self.assertEqual(rc, 0, out)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])
                self.assertIn(f"- #1: {report.WHY[want]}（{want}）", out)

    def test_then_on_a_pr_without_a_conversation_opens_it_and_types_after_catchup(self):
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        ports.term.screen = self.BOX
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a 1", "--then", "/b")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2:] for x in ports.term.writes if x[0] == "prompt"],
                         [(f"{CATCHUP} 1", True), ("/a 1", True), ("/b", False)])   # 2 ターン目の文は送らない
        self.assertIn("#1: 開いた会話に /catchup と --then の計 3 本のうち 3 本を打った", out)
        self.assertEqual(self.then_record()["o/r#1"]["conversation"], "opened")
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertIn("o/r#1", sent)

    def test_then_in_a_dry_run_says_it_would_type_into_the_open_conversation(self):
        path = self.place(1)
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        self.talking_in(ports, path)
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith(catchups.THEN_IN), out)
        self.assertEqual(ports.term.writes, [])

    def test_naming_a_pr_whose_conversation_has_work_keeps_it_and_says_why_at_the_end(self):
        for status, dirty, want in (("busy", False, "busy"), ("idle", True, "dirty")):
            with self.subTest(want):
                self.setUp()
                path = self.place(1)
                if dirty:
                    pathlib.Path(path, "draft.py").write_text("x = 1\n")
                    self.g.dirty.add(path)
                ports = FakePorts([], git=self.g)
                ports.pr_info = lambda repo, n: pr(n)
                self.talking_in(ports, path, status=status)
                rc, out = run_main(self.cfg, ports, "--pr", "1")
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])
                tail = out.splitlines()
                self.assertEqual(tail[-2:], [report.SKIPPED, f"- #1: {report.WHY[want]}（{want}）"])

    def test_naming_a_pr_in_a_departments_place_leaves_the_department_alone(self):
        # 会話が居ても居なくても、部署の場所で PR の会話を立てない（居ない部署の場所に /catchup の会話を起動しない）
        for talking in (True, False):
            with self.subTest(talking=talking):
                self.setUp()
                path = self.place(1)
                self.department(path)
                ports = FakePorts([], git=self.g)
                ports.pr_info = lambda repo, n: pr(n)
                if talking:
                    self.talking_in(ports, path)
                rc, out = run_main(self.cfg, ports, "--pr", "1")
                self.assertTrue(line(out, 1).endswith("department"), out)
                self.assertEqual(ports.term.writes, [])
                self.assertIn(f"- #1: {report.WHY['department']}（department）", out)

    def test_two_conversations_in_the_place_are_many_open_and_named_at_the_end(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("many_open"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn(f"- #1: {report.WHY['many_open']}（many_open）", out)

    def test_news_in_an_idle_clean_session_reopens_it_in_the_same_place(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        w = ports.term.writes
        self.assertEqual(w[0], ("prompt", old["pane_id"], "/exit", False))
        self.assertEqual(w[1], ("close_workspace", old["workspace_id"]))
        self.assertEqual(w[2], ("open_worktree", path, "r/feat/1"))   # checkout は残し、同じ場所を開き直す
        new = ports.term.panes()[0]["pane_id"]
        self.assertNotEqual(new, old["pane_id"])
        self.assertIn(("run", new, typed("claude-a1")), w)
        self.assertEqual([x[2] for x in w if x[0] == "prompt"][1:], [f"{CATCHUP} 1", turn.with_carry("二手目", CATCHUP)])
        self.assertEqual([x["path"] for x in self.linked(ports)], [path])
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertIn("o/r#1", sent)

    def test_reopening_leaves_the_old_conversations_report_and_passes_its_place(self):
        # 前の回の報告（GitHub に出していない下書きを含む）を、次の会話が読めるように場所の git の置き場に残して渡す（タスク 98e76d）
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        talks = pathlib.Path(claudex_talk.talk_dir(str(pathlib.Path(self.root).parent / "c1"), path, {}))
        talks.mkdir(parents=True)
        rows = [{"type": "user", "message": {"content": f"{CATCHUP} 1"}}, {"type": "assistant", "message": {"content": [{"type": "text", "text": "PR の今"}]}},
                {"type": "user", "message": {"content": "二手目"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "下書き: helm test に寄せる"}]}}]
        (talks / "old.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        (talks / "new.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[:2]), encoding="utf-8")
        os.utime(talks / "old.jsonl", (1000, 1000))
        os.utime(talks / "new.jsonl", (2000, 2000))   # いちばん新しい会話が /catchup だけで終わっていても、その前の報告を渡す
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        kept = os.path.join(self.g.git_dir(path), "works-dispatch", "reports", "old.md")
        self.assertFalse(filex.inside(kept, path), "作業ツリーを汚さない")
        self.assertIn("下書き: helm test に寄せる", pathlib.Path(kept).read_text(encoding="utf-8"))
        self.assertEqual(os.listdir(os.path.dirname(kept)), ["old.md"])
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"][-1], turn.with_carry("二手目", CATCHUP, kept))

    def test_reopening_without_an_earlier_report_adds_nothing(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        talks = pathlib.Path(claudex_talk.talk_dir(str(pathlib.Path(self.root).parent / "c1"), path, {}))
        talks.mkdir(parents=True)
        (talks / "old.jsonl").write_text(json.dumps({"type": "user", "message": {"content": f"{CATCHUP} 1"}}) + "\n"
                                         + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "PR の今"}]}}) + "\n",
                                         encoding="utf-8")
        rc, out = run_main(self.cfg, ports)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"][-1], turn.with_carry("二手目", CATCHUP))
        self.assertFalse(os.path.exists(os.path.join(self.g.git_dir(path), "works-dispatch")))

    def test_refresh_records_the_send_time_before_the_first_turn_and_the_head(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        ports.now = lambda: float(len(ports.term.writes))   # 時計を「それまでに外へ書いた数」にする
        run_main(self.cfg, ports, "--no-second")   # --no-second の回も控えを書く
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        first = next(i for i, w in enumerate(ports.term.writes) if w[0] == "prompt" and w[2] == f"{CATCHUP} 1")
        self.assertEqual(sent["o/r#1"], {"at": float(first), "head": self.g.head_sha(path), "via": "listing"})   # 1 ターン目を送る直前

    def test_old_send_record_with_only_a_time_is_still_read(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 150.0}}
        limits = pathlib.Path(self.root).parent / "limits"
        limits.mkdir(exist_ok=True)
        (limits / wiring.SENT_FILE).write_text(json.dumps({"o/r#1": 200.0}))
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("no_news"), out)

    def test_force_pushed_branch_is_refreshed_and_reset_to_origin(self):
        # 作者が force-push した: ローカルの HEAD は前に送った時の head のまま、origin の祖先ではない。ローカルで積んだ commit とは見分け、
        # 送り直して origin の head に揃える
        self.advance("feat/1")
        path = self.place(1)
        old = self.g.head_sha(path)
        rewritten = self.force_pushed("feat/1", old)   # 持ち主が取った後でも、ローカルだけの commit とはみなさない
        limits = pathlib.Path(self.root).parent / "limits"
        limits.mkdir(exist_ok=True)
        (limits / wiring.SENT_FILE).write_text(json.dumps({"o/r#1": {"at": 100.0, "head": old}}))
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path, started=50.0)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        self.assertEqual(self.g.head_sha(path), rewritten)
        self.assertIn("force-push", out)

    def test_refresh_does_not_close_a_workspace_with_another_busy_pane(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.talking_in(ports, path)
        extra = ports.term.add_pane(old["workspace_id"], path)
        ports.term.busy.add(extra["pane_id"])
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertNotIn(("close_workspace", old["workspace_id"]), ports.term.writes)
        self.assertFalse([w for w in ports.term.writes if w[0] in ("run", "open_worktree", "create_worktree")])

    def test_refresh_does_not_type_exit_into_an_attach_window(self):
        # 窓の前が裏の会話の attach なら、送り直しの /exit を打たずに残す（打つと attach だけが閉じ、窓に会話の一覧の画面が残る。タスク番号 9dccfe）
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.talking_in(ports, path)
        ports.term.front = {old["pane_id"]: ["claude attach 1a2b3c4d"]}
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn("attach の窓なので /exit を打たない", out)
        self.assertFalse([w for w in ports.term.writes if w[0] in ("prompt", "send_keys", "close_workspace")], ports.term.writes)

    def test_conversation_outside_herdr_is_not_closed_for_refresh(self):
        # 会話は herdr の外（VS Code の端末など）に居て、herdr のその場所にはシェルだけがある
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        ports.term.open_at(path)
        ports.agents = [{"cwd": path, "status": "idle", "startedAt": 100000}]
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn("herdr の外の会話は終えない", out)
        self.assertEqual(ports.term.writes, [])

    def test_unreadable_herdr_panes_make_the_pr_close_failed_not_a_traceback(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}

        def boom():
            raise real_herdr.Error(["herdr", "pane", "list"], "server_unreachable")
        ports.term.panes = boom
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn("server_unreachable", out)

    def test_without_a_conversation_an_earlier_send_without_news_is_not_reopened(self):
        # 持ち主の決め（2026-10-15）: 回答待ちの PR は、持ち主が会話を閉じただけでは開き直さない
        H = "a" * 40
        cases = (
            ("控えあり・動き無し", {"o/r#1": {"at": 100.0, "head": H}}, {"last_other": 90.0, "head_sha": H}, (), "no_news"),
            ("控えあり・動きあり", {"o/r#1": {"at": 100.0, "head": H}}, {"last_other": 500.0, "head_sha": H}, (), "create"),
            ("head が違う", {"o/r#1": {"at": 100.0, "head": H}}, {"last_other": None, "head_sha": "b" * 40}, (), "create"),
            ("--pr で名指し", {"o/r#1": {"at": 100.0, "head": H}}, {"last_other": None, "head_sha": H}, ("--pr", "1"), "create"),
            ("控え無し", {}, {"last_other": None, "head_sha": H}, (), "create"),
            ("時刻だけの古い控え・動き無し", {"o/r#1": 100.0}, {"last_other": None, "head_sha": H}, (), "no_news"),
        )
        for name, record, act, argv, want in cases:
            with self.subTest(name):
                self.setUp()
                self.sent(record)
                ports = FakePorts([{**pr(1), "role": "reviewer"}], git=self.g)
                ports.pr_info = lambda repo, n: pr(n)
                ports.acts = {1: {"reviewers": True, **act}}
                rc, out = run_main(self.cfg, ports, "--dry-run", *argv)
                self.assertEqual(rc, 0, out)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])

    def test_threads_i_owe_reopen_a_pr_even_without_news(self):
        # 持ち主 2026-11-02 の決め: 返していない人のスレッドが 1 本でもあれば、前に送った後に相手が動いていなくても開く（#1931）
        H = "a" * 40
        self.sent({"o/r#1": {"at": 100.0, "head": H}})
        ports = FakePorts([{**pr(1), "role": "reviewer", "owed_threads": 2}], git=self.g)
        ports.pr_info = lambda repo, n: pr(n)
        ports.acts = {1: {"reviewers": True, "last_other": 90.0, "head_sha": H}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("create"), out)
        self.assertIn("#1: 返していない人のスレッドが 2 本あるので、前に送った後に相手の動きが無くても開く", out)

    def test_no_news_pr_takes_no_account_and_makes_no_place(self):
        self.sent({"o/r#1": {"at": 100.0, "head": "a" * 40}})
        ports = FakePorts([pr(1), pr(2)], git=self.g)
        ports.acts = {1: {"reviewers": True, "last_other": None, "head_sha": "a" * 40}}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(line(out, 1).split()[-2:], ["-", "no_news"])
        self.assertTrue(line(out, 2).endswith("sent"), out)
        self.assertEqual([w["branch"] for w in self.linked(ports)], ["feat/2"])

    def test_open_conversation_with_a_moved_head_is_refreshed(self):
        path = self.place(1)
        self.sent({"o/r#1": {"at": 1000.0, "head": self.g.head_sha(path)}})
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": None, "head_sha": "b" * 40}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertTrue(line(out, 1).endswith("refresh"), out)

    def test_dry_run_says_refresh_and_touches_nothing(self):
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {1: {"reviewers": True, "last_other": 500.0}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertTrue(line(out, 1).endswith("refresh"), out)
        self.assertEqual(ports.term.writes, [])

    def test_sessions_without_news_or_with_work_are_left_alone(self):
        for status, dirty, news, want in (("idle", False, None, "no_news"), ("busy", False, 500.0, "busy"),
                                          ("idle", True, 500.0, "dirty")):
            with self.subTest(want):
                self.setUp()
                path = self.place(1)
                if dirty:
                    pathlib.Path(path, "draft.py").write_text("x = 1\n")
                    self.g.dirty.add(path)
                ports = FakePorts([pr(1)], git=self.g)
                self.talking_in(ports, path, status=status)
                ports.acts = {1: {"reviewers": True, "last_other": news}}
                rc, out = run_main(self.cfg, ports)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
