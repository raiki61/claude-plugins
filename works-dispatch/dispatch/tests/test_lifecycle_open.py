"""--pr で開く・--open-only・--then・立て直し（refresh）を入口から。"""

from __future__ import annotations

import itertools
import json
import os
import pathlib
import typing
import unittest

from taskcore.ids import SessionId
from .dispatch_cases import FakePorts, bg_starts, pr
from .test_launch_turn import CATCHUP
import claudex_talk
import catchup_sent
import catchups
import config
from kit import filex
import herdr as real_herdr
from nodes import prs, report, role, turn
from .lifecycle_cases import LifecycleWorld, run_main, line
from .typed import acted, given

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from plantypes import FreshWord
    from depttypes import SendWord
    from porttypes import TalkStatus


class LifecycleOpen(LifecycleWorld):

    def test_own_pr_without_reviewers_is_opened_with_catchup_only(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        ports.acts = {1: acted(reviewers=False)}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"], [f"{CATCHUP} 1"])  # 2 ターン目は送らない
        self.assertIn("/catchup だけ", out)

    def test_naming_the_pr_opens_it_even_without_reviewers(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.acts = {1: acted(reviewers=False)}
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"][0], f"{CATCHUP} 1")

    def test_naming_an_own_pr_without_reviewers_sends_only_catchup(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.acts = {1: acted(reviewers=False)}
        run_main(self.cfg, ports, "--pr", "1")
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"], [f"{CATCHUP} 1"])   # 2 ターン目は送らない

    def test_naming_someone_elses_pr_without_reviewers_sends_both_turns(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.acts, ports.others = {1: acted(reviewers=False)}, {1}
        run_main(self.cfg, ports, "--pr", "1")
        sent = [x[2] for x in ports.term.writes if x[0] == "prompt"]
        self.assertEqual((len(sent), sent[0]), (2, f"{CATCHUP} 1"))

    def test_naming_several_prs_decides_each_by_its_own_role(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.acts, ports.others = {1: acted(reviewers=False), 2: acted(reviewers=False)}, {2}
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--pr", "2")
        self.assertEqual(rc, 0, out)
        panes = [x[1] for x in ports.term.writes if x[0] == "prompt"]
        first = {x[2]: x[1] for x in ports.term.writes if x[0] == "prompt"}
        self.assertEqual((panes.count(first[f"{CATCHUP} 1"]), panes.count(first[f"{CATCHUP} 2"])), (1, 2))

    def test_a_role_that_cannot_be_read_stops_before_opening_anything(self) -> None:
        ports = FakePorts([], git=self.g)

        def unread(repo: config.Repo, numbers: Sequence[int]) -> dict[int, str]:
            raise prs.PrsError("whose-turn（o/r）が読めない")
        ports.pr_roles = unread
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertEqual(rc, 1, out)
        self.assertIn("止めた: whose-turn（o/r）が読めない", out)
        self.assertEqual(ports.term.writes, [])

    def test_naming_a_pr_with_an_open_idle_conversation_reopens_it_without_news(self) -> None:
        # 持ち主 2026-11-23「開いてっていったときに絶対にcatchupうつの修正させて」（タスク 2d6839）。前は already_open で黙って飛ばした
        path = self.place(1)
        self.sent(path, at=1000.0)
        ports = FakePorts([], git=self.g)
        old = self.pr_department(ports, path, 1, started=900.0)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        w = ports.term.writes
        self.assertEqual(ports.stopped, ["s-pr1"])   # 前の会話を claude stop で止める
        self.assertEqual(w[0], ("close_workspace", old["workspace_id"]))
        self.assertIn(f"{CATCHUP} 1", [x[2] for x in w if x[0] == "prompt"])
        self.assertNotIn(report.SKIPPED, out)
        self.assertFalse(self.sent_record(path)["listed"])   # 名指しで立て直した会話には、一覧の回の印を付けない

    def test_open_only_opens_the_pr_place_without_catchup_and_marks_the_record(self) -> None:
        # タスク 4f95ed。持ち主「dispatch させるだけなのに catchup まで打ってほしくない場合がある」
        ports = FakePorts([], git=self.g)
        ports.now = lambda: 4242.0
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--open-only")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("opened"), out)
        self.assertEqual(bg_starts(ports), [(ports.term.panes()[0]["pane_id"], "#1")])   # PR の部署は立てる
        self.assertEqual([x for x in ports.term.writes if x[0] == "prompt"], [])
        self.assertNotIn(report.SKIPPED, out)
        self.assertIsNone(ports.saved_cost)   # /catchup を待っていないので 1 件あたりの使用率を測らない
        path = self.linked(ports)[0]["path"]
        self.assertEqual(self.sent_record(path), {"at": 4242.0, "head": self.g.head_sha(path), "listed": False, "open_only": True})

    def test_open_only_conversation_is_not_refreshed_by_the_listing_but_naming_it_does(self) -> None:
        # 印が控えに残る間は、相手の新しい返事が有っても一覧の回は /catchup を送り直さない。--pr で名指せば送り直し、印を消す
        path = self.place(1)
        self.sent(path, at=100.0, via=catchup_sent.OPEN_ONLY)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("open_only"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn(f"- #1: {report.WHY['open_only']}（open_only）", out)
        ports = FakePorts([], git=self.g)
        self.pr_department(ports, path, 1)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        self.assertFalse(self.sent_record(path)["open_only"])

    def test_open_only_leaves_an_open_conversation_as_it_is(self) -> None:
        path = self.place(1)
        ports = FakePorts([], git=self.g)
        self.pr_department(ports, path, 1)
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--open-only")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("already_open"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertIn("#1: 会話がもう開いているので、--open-only は会話に触らずに残した", out)

    def test_then_types_commands_in_order_into_an_open_idle_conversation_without_reopening_it(self) -> None:
        # タスク 96bf89。開いている手すきの会話は閉じて開き直さず、その会話に 1 本ずつ順に打つ。2 ターン目の文も /catchup も打たない
        path = self.place(1)
        self.sent(path, at=1000.0, via=None)
        ports = FakePorts([], git=self.g)
        old = self.pr_department(ports, path, 1, started=900.0)
        ports.term.screen = self.BOX
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/attention:my-turn 1", "--then", "/code-review high")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        # 1 本目は終わりを待ち（wait が真）、2 本目はその後に待たずに打つ
        self.assertEqual(ports.term.writes, [("prompt", old["pane_id"], "/attention:my-turn 1", True),
                                             ("prompt", old["pane_id"], "/code-review high", False)])
        self.assertIn("#1: 開いていた会話に --then の 2 本のうち 2 本を打った", out)
        self.assertNotIn(report.SKIPPED, out)
        got = self.then_record()["o/r#1"]
        self.assertEqual((got["commands"], got["typed"], got["outcome"], got["conversation"]),
                         (["/attention:my-turn 1", "/code-review high"], 2, "sent", "open"))
        self.assertEqual(self.sent_record(path)["at"], 1000.0)   # /catchup を打っていないので、送った時刻は動かさない

    def test_then_does_not_type_over_typed_text_or_into_a_busy_conversation(self) -> None:
        cases: tuple[tuple[TalkStatus, str, SendWord], ...] = (("idle", "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20, "typing"), ("idle", "", "typing"),
                                                          ("busy", self.BOX, "busy"))
        for status, screen, want in cases:
            with self.subTest(want=want, screen=screen):
                self.setUp()
                path = self.place(1)
                ports = FakePorts([], git=self.g)
                self.pr_department(ports, path, 1, status=status)
                ports.term.screen = screen
                rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a", "--then", "/b")
                self.assertEqual(rc, 0, out)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])
                self.assertIn(f"- #1: {report.WHY[want]}（{want}）", out)

    def test_then_on_a_pr_without_a_conversation_opens_it_and_types_after_catchup(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.term.screen = self.BOX
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a 1", "--then", "/b")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("sent"), out)
        self.assertEqual([x[2:] for x in ports.term.writes if x[0] == "prompt"],
                         [(f"{CATCHUP} 1", True), ("/a 1", True), ("/b", False)])   # 2 ターン目の文は送らない
        self.assertIn("#1: 開いた会話に /catchup と --then の計 3 本のうち 3 本を打った", out)
        self.assertEqual(self.then_record()["o/r#1"]["conversation"], "opened")
        self.assertIsNotNone(self.sent_record(self.linked(ports)[0]["path"])["at"])

    def test_then_in_a_dry_run_says_it_would_type_into_the_open_conversation(self) -> None:
        path = self.place(1)
        ports = FakePorts([], git=self.g)
        self.pr_department(ports, path, 1)
        rc, out = run_main(self.cfg, ports, "--pr", "1", "--then", "/a", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith(catchups.THEN_IN), out)
        self.assertEqual(ports.term.writes, [])

    def test_naming_a_pr_whose_conversation_has_work_keeps_it_and_says_why_at_the_end(self) -> None:
        cases: tuple[tuple[TalkStatus, bool, FreshWord], ...] = (("busy", False, "busy"), ("idle", True, "dirty"))
        for status, dirty, want in cases:
            with self.subTest(want):
                self.setUp()
                path = self.place(1)
                if dirty:
                    pathlib.Path(path, "draft.py").write_text("x = 1\n")
                    self.g.dirty.add(path)
                ports = FakePorts([], git=self.g)
                self.pr_department(ports, path, 1, status=status)
                rc, out = run_main(self.cfg, ports, "--pr", "1")
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])
                tail = out.splitlines()
                self.assertEqual(tail[-2:], [report.SKIPPED, f"- #1: {report.WHY[want]}（{want}）"])

    def test_naming_a_pr_in_a_departments_place_leaves_the_department_alone(self) -> None:
        # 会話が居ても居なくても、部署の場所で PR の会話を立てない（居ない部署の場所に /catchup の会話を起動しない）。前の版が PR を
        # 開いた場所の印（company.opened）が残る作業の部署も同じ（PR の部署かは役だけで決まる。タスク 18d4d2）
        for talking, leftover in itertools.product((True, False), ({}, {"opened": "pr"})):
            with self.subTest(talking=talking, leftover=leftover):
                self.setUp()
                path = self.place(1)
                self.department(path)
                for k, v in leftover.items():
                    self.g.set_worktree_attr(path, k, v)
                ports = FakePorts([], git=self.g)
                if talking:
                    self.talking_in(ports, path)
                rc, out = run_main(self.cfg, ports, "--pr", "1")
                self.assertTrue(line(out, 1).endswith("department"), out)
                self.assertEqual(ports.term.writes, [])
                self.assertIn(f"- #1: {report.WHY['department']}（department）", out)

    def test_a_conversation_that_is_not_the_pr_department_is_left_alone_and_named(self) -> None:
        # 前の版が開いた役の無い会話・持ち主が自分で開いた会話・herdr の外の会話は、止めてよいかを決められないので触らない
        # （部署の会話と並んでいても。閉じれば、次の回に PR の部署で開く）
        for case in ("role_less", "beside_department", "outside_herdr", "no_ids"):
            with self.subTest(case):
                self.setUp()
                path = self.place(1)
                ports = FakePorts([pr(1)], git=self.g)
                if case == "no_ids":   # 属性にも会話にも id が無ければ、部署の会話と言い切れない
                    self.mark_pr(path, 1)
                if case == "beside_department":
                    self.pr_department(ports, path, 1)
                if case == "outside_herdr":
                    self.mark_pr(path, 1, "s-pr1")
                    ports.term.open_at(path)
                    ports.agents = [{"sessionId": SessionId("s-other"), "cwd": path, "status": "idle", "startedAt": 100000}]
                else:
                    self.talking_in(ports, path)
                ports.acts = {1: acted(500.0)}
                rc, out = run_main(self.cfg, ports)
                self.assertTrue(line(out, 1).endswith("not_department"), out)
                self.assertEqual((ports.term.writes, ports.stopped), ([], ()))
                self.assertIn(f"- #1: {report.WHY['not_department']}（not_department）", out)

    def test_news_in_an_idle_clean_session_reopens_it_in_the_same_place(self) -> None:
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        w = ports.term.writes
        # 前の部署の会話は --move と同じ手で止める（claude stop。attach の画面も終わる）。/exit は打たない
        self.assertEqual(w[0], ("close_workspace", old["workspace_id"]))
        self.assertEqual(ports.stopped, ["s-pr1"])
        self.assertEqual(w[1], ("open_worktree", path, "r/feat/1"))   # checkout は残し、同じ場所を開き直す
        new = ports.term.panes()[0]["pane_id"]
        self.assertNotEqual(new, old["pane_id"])
        self.assertEqual(bg_starts(ports), [(new, "#1")])
        self.assertIn(("run", new, "claude-a1 attach bg0"), w)
        self.assertEqual([x[2] for x in w if x[0] == "prompt"], [f"{CATCHUP} 1", turn.with_carry("二手目", CATCHUP)])
        self.assertFalse([x for x in w if x[0] == "prompt" and x[2] == "/exit"])
        self.assertEqual([x["path"] for x in self.linked(ports)], [path])
        attrs = self.g.worktree_attrs(path)
        self.assertEqual((attrs["role"], attrs["name"], attrs["session"]), (role.PR, "#1", "bg0-full"))
        self.assertTrue(self.sent_record(path)["listed"])

    def test_reopening_leaves_the_old_conversations_report_and_passes_its_place(self) -> None:
        # 前の回の報告（GitHub に出していない下書きを含む）を、次の会話が読めるように場所の git の置き場に残して渡す（タスク 98e76d）
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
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
        kept = os.path.join(self.g.admin_dir(path), "works-dispatch", "reports", "old.md")
        self.assertFalse(filex.inside(kept, path), "作業ツリーを汚さない")
        self.assertIn("下書き: helm test に寄せる", pathlib.Path(kept).read_text(encoding="utf-8"))
        self.assertEqual(os.listdir(os.path.dirname(kept)), ["old.md"])
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"][-1], turn.with_carry("二手目", CATCHUP, kept))

    def test_reopening_without_an_earlier_report_adds_nothing(self) -> None:
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
        talks = pathlib.Path(claudex_talk.talk_dir(str(pathlib.Path(self.root).parent / "c1"), path, {}))
        talks.mkdir(parents=True)
        (talks / "old.jsonl").write_text(json.dumps({"type": "user", "message": {"content": f"{CATCHUP} 1"}}) + "\n"
                                         + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "PR の今"}]}}) + "\n",
                                         encoding="utf-8")
        rc, out = run_main(self.cfg, ports)
        self.assertEqual([x[2] for x in ports.term.writes if x[0] == "prompt"][-1], turn.with_carry("二手目", CATCHUP))
        self.assertFalse(os.path.exists(os.path.join(self.g.admin_dir(path), "works-dispatch")))

    def test_refresh_records_the_send_time_before_the_first_turn_and_the_head(self) -> None:
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
        ports.now = lambda: float(len(ports.term.writes))   # 時計を「それまでに外へ書いた数」にする
        run_main(self.cfg, ports, "--no-second")   # --no-second の回も控えを書く
        first = next(i for i, w in enumerate(ports.term.writes) if w[0] == "prompt" and w[2] == f"{CATCHUP} 1")
        self.assertEqual(self.sent_record(path), {"at": float(first), "head": self.g.head_sha(path), "listed": True, "open_only": False})   # 1 ターン目を送る直前

    def test_force_pushed_branch_is_refreshed_and_reset_to_origin(self) -> None:
        # 作者が force-push した: ローカルの HEAD は前に送った時の head のまま、origin の祖先ではない。ローカルで積んだ commit とは見分け、
        # 送り直して origin の head に揃える
        self.advance("feat/1")
        path = self.place(1)
        old = self.g.head_sha(path)
        rewritten = self.force_pushed("feat/1", given(old))   # 持ち主が取った後でも、ローカルだけの commit とはみなさない
        self.sent(path, at=100.0, head=old, via=None)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1, started=50.0)
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        self.assertEqual(self.g.head_sha(path), rewritten)
        self.assertIn("force-push", out)

    def test_refresh_does_not_stop_the_conversation_or_close_a_workspace_with_another_busy_pane(self) -> None:
        # 作業場を閉じられないなら、会話を止める前に断る（止めた後に閉じられず、会話の無い窓が残るのを防ぐ）
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.pr_department(ports, path, 1)
        extra = ports.term.add_pane(old["workspace_id"], path)
        ports.term.busy.add(extra["pane_id"])
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn(f"ペイン {extra['pane_id']} の前でシェルでない物が動いているので、会話を止めずに残した", out)
        self.assertEqual((ports.term.writes, ports.stopped), ([], ()))
        self.assertEqual(self.g.worktree_attrs(path)["session"], "s-pr1")

    def test_refresh_keeps_the_conversation_when_something_else_is_in_front_of_its_window(self) -> None:
        # 窓の前で attach の画面でない物（エディタなど）が動いていれば、前の会話を止めず、作業場も閉じない（新しい会話を重ねない）
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        old = self.pr_department(ports, path, 1)
        ports.term.front[old["pane_id"]] = ["vim", "a.txt"]
        ports.term.agent = lambda target: {"agent": None, "agent_status": None}
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn(f"ペイン {old['pane_id']} の前でシェルでない物が動いているので、会話を止めずに残した", out)
        self.assertEqual(ports.stopped, ())
        self.assertEqual(self.g.worktree_attrs(path)["session"], "s-pr1")
        self.assertFalse([w for w in ports.term.writes if w[0] in ("prompt", "close_workspace", "run")], ports.term.writes)

    def test_unreadable_herdr_panes_make_the_pr_close_failed_not_a_traceback(self) -> None:
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}

        def boom() -> typing.NoReturn:
            raise real_herdr.Error(["herdr", "pane", "list"], "server_unreachable")
        ports.term.panes = boom
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0)
        self.assertTrue(line(out, 1).endswith("close_failed"), out)
        self.assertIn("server_unreachable", out)

    def test_without_a_conversation_an_earlier_send_without_news_is_not_reopened(self) -> None:
        # 持ち主の決め（2026-10-15）: 回答待ちの PR は、持ち主が会話を閉じただけでは開き直さない。控えは会話の居ない PR の部署の属性に在る
        H = "a" * 40
        cases = (
            ("控えあり・動き無し", True, acted(90.0, H), (), "no_news"),
            ("控えあり・動きあり", True, acted(500.0, H), (), "reuse"),
            ("head が違う", True, acted(None, "b" * 40), (), "reuse"),
            ("--pr で名指し", True, acted(None, H), ("--pr", "1"), "reuse"),
            ("控え無し", False, acted(None, H), (), "reuse"),
        )
        for name, record, act, argv, want in cases:
            with self.subTest(name):
                self.setUp()
                path = self.place(1)
                self.mark_pr(path, 1)
                if record:
                    self.sent(path, at=100.0, head=H)
                ports = FakePorts([{**pr(1), "role": "reviewer"}], git=self.g)
                ports.acts = {1: act}
                rc, out = run_main(self.cfg, ports, "--dry-run", *argv)
                self.assertEqual(rc, 0, out)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])

    def test_a_folded_department_takes_its_send_record_with_it(self) -> None:
        # 控えは部署の属性なので、部署の場所が無ければ控えも無く、PR を開く（dispatch-sent.json は 2026-12-10 に消した）
        ports = FakePorts([{**pr(1), "role": "reviewer"}], git=self.g)
        ports.acts = {1: {"reviewers": True, "last_other": None, "head_sha": "a" * 40}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertTrue(line(out, 1).endswith("create"), out)

    def test_threads_i_owe_reopen_a_pr_even_without_news(self) -> None:
        # 持ち主 2026-11-02 の決め: 返していない人のスレッドが 1 本でもあれば、前に送った後に相手が動いていなくても開く（#1931）
        H = "a" * 40
        path = self.place(1)
        self.mark_pr(path, 1)
        self.sent(path, at=100.0, head=H)
        ports = FakePorts([{**pr(1), "role": "reviewer", "owed_threads": 2}], git=self.g)
        ports.acts = {1: {"reviewers": True, "last_other": 90.0, "head_sha": H}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("reuse"), out)
        self.assertIn("#1: 返していない人のスレッドが 2 本あるので、前に送った後に相手の動きが無くても開く", out)

    def test_no_news_pr_takes_no_account_and_starts_no_conversation(self) -> None:
        path = self.place(1)
        self.mark_pr(path, 1)
        self.sent(path, at=100.0, head="a" * 40)
        ports = FakePorts([pr(1), pr(2)], git=self.g)
        ports.acts = {1: {"reviewers": True, "last_other": None, "head_sha": "a" * 40}}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(line(out, 1).split()[-2:], ["-", "no_news"])
        self.assertTrue(line(out, 2).endswith("sent"), out)
        self.assertEqual([name for _, name in bg_starts(ports)], ["#2"])

    def test_open_conversation_with_a_moved_head_is_refreshed(self) -> None:
        path = self.place(1)
        self.sent(path, at=1000.0, via=None)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: {"reviewers": True, "last_other": None, "head_sha": "b" * 40}}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertTrue(line(out, 1).endswith("refresh"), out)

    def test_dry_run_says_refresh_and_touches_nothing(self) -> None:
        path = self.place(1)
        ports = FakePorts([pr(1)], git=self.g)
        self.pr_department(ports, path, 1)
        ports.acts = {1: acted(500.0)}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertTrue(line(out, 1).endswith("refresh"), out)
        self.assertEqual((ports.term.writes, ports.stopped), ([], ()))

    def test_sessions_without_news_or_with_work_are_left_alone(self) -> None:
        cases: tuple[tuple[TalkStatus, bool, float | None, str], ...] = (("idle", False, None, "no_news"), ("busy", False, 500.0, "busy"),
                                                                         ("idle", True, 500.0, "dirty"))
        for status, dirty, news, want in cases:
            with self.subTest(want):
                self.setUp()
                path = self.place(1)
                if dirty:
                    pathlib.Path(path, "draft.py").write_text("x = 1\n")
                    self.g.dirty.add(path)
                ports = FakePorts([pr(1)], git=self.g)
                self.pr_department(ports, path, 1, status=status)
                ports.acts = {1: acted(news)}
                rc, out = run_main(self.cfg, ports)
                self.assertTrue(line(out, 1).endswith(want), out)
                self.assertEqual(ports.term.writes, [])


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
