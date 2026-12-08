"""PR ごとの場所の一生を 1 つのコマンドで回す（設計書のセクション 2 の 3・セクション 3 の片付け）。
- 自分が作者でレビュアーの付いていない PR は、一覧からは開かない（--pr で指せば開く）
- 会話の開いている PR は、自分以外の動きが前に送った時より後に有り、会話が手すきで手元の作業も無ければ、会話を終えてペインを畳み、
  同じ場所（checkout）に新しい作業場と会話を立てて /catchup から送り直す
- 自分の番でなくなった開いている PR は、dispatch が一覧の回で送った会話が手すきで手元の作業も無ければ、会話を終えて作業場を閉じる
  （worktree は残す）
- 閉じた PR のブランチの場所は、会話が手すきで手元の作業も無ければ会話を終えて消す。元の clone の linked worktree だけを見る
- 1 ターン目の終わりは Claude Code 自身の状態で見る（herdr の画面の見立てだけに頼らない）
"""

import contextlib
import io
import json
import os
import pathlib
import subprocess
import unittest
from unittest import mock

from . import DISPATCH, fakegit  # noqa: F401
from .test_dispatch import FakeHerdr, FakePorts, fake_cfg, gitx_source, pr, typed
from .test_launch_turn import CATCHUP, SECOND
from .test_launch_turn import FakeHerdr as TurnHerdr
import claudex
import claudex_talk
import dispatch
import catchup_depts
import catchups
import filex
import wiring
import ghx
import herdr as real_herdr
from nodes import clean, fresh, report, turn
from . import scratch


def session(status="idle", started=100.0):
    return {"status": status, "started": started}


class Decide(unittest.TestCase):
    def test_news_after_the_last_send_refreshes(self):
        self.assertEqual(fresh.decide(session(), {"last_other": 300.0}, 200.0, True, False), "refresh")

    def test_no_news_since_the_later_of_send_and_start_keeps_the_session(self):
        self.assertEqual(fresh.decide(session(started=400.0), {"last_other": 300.0}, 200.0, True, False), "no_news")
        self.assertEqual(fresh.decide(session(), {"last_other": 150.0}, 200.0, True, False), "no_news")
        self.assertEqual(fresh.decide(session(), {"last_other": None}, None, True, False), "no_news")

    def test_a_moved_head_is_news_even_without_newer_activity(self):
        # 作者の push（force-push で古い時刻の commit が来ても）。会話の無い PR の判断（quiet_since_sent）と同じ見方
        moved = {"last_other": 150.0, "head_sha": "b" * 40}
        self.assertEqual(fresh.decide(session(), moved, 200.0, True, False, sent_head="a" * 40), "refresh")
        self.assertEqual(fresh.decide(session(), moved, 200.0, True, False, sent_head="b" * 40), "no_news")
        self.assertEqual(fresh.decide(session(), moved, 200.0, True, False), "no_news")   # 古い控え（head 無し）
        self.assertEqual(fresh.decide(session("busy"), moved, 200.0, True, False, sent_head="a" * 40), "busy")

    def test_a_named_pr_is_refreshed_without_news_but_never_over_work(self):
        # --pr で名指した PR は、相手の新しい返事が無くても立て直す（タスク 2d6839）。作業中と手元の作業は名指しでも守る
        self.assertEqual(fresh.decide(session(), {}, 200.0, True, False, named=True), "refresh")
        self.assertEqual(fresh.decide(session("busy"), {}, 200.0, True, False, named=True), "busy")
        self.assertEqual(fresh.decide(session(), {}, 200.0, False, False, named=True), "dirty")
        self.assertEqual(fresh.decide(session(), {}, 200.0, True, True, named=True), "unpushed")

    def test_busy_or_local_work_is_never_refreshed(self):
        news = {"last_other": 999.0}
        self.assertEqual(fresh.decide(session("busy"), news, None, True, False), "busy")
        self.assertEqual(fresh.decide(session(), news, None, False, False), "dirty")
        self.assertEqual(fresh.decide(session(), news, None, True, True), "unpushed")

    def test_inside_follows_symlinks_like_clean(self):
        import os
        real = pathlib.Path(scratch()).resolve()
        (real / "feat-1").mkdir()
        link = pathlib.Path(scratch()) / "w"
        os.symlink(real, link)
        self.assertTrue(filex.inside(str(real / "feat-1" / "sub"), str(link / "feat-1")))
        self.assertFalse(filex.inside(str(real / "feat-10"), str(link / "feat-1")))

    def test_own_pr_without_reviewers_is_held(self):
        self.assertTrue(fresh.own_unreviewed({"role": "implementer"}, {"reviewers": False}))
        self.assertFalse(fresh.own_unreviewed({"role": "implementer"}, {"reviewers": True}))
        self.assertFalse(fresh.own_unreviewed({"role": "reviewer"}, {"reviewers": False}))


class Activity(unittest.TestCase):
    def run_with(self, pull):
        def runner(argv, env=None):
            return subprocess.CompletedProcess(argv, 0, json.dumps({"data": {"repository": {"pullRequest": pull}}}), "")
        return ghx.pr_activity("o/r", 1, "me", runner=runner)

    def test_bots_are_neither_reviewers_nor_news(self):
        got = self.run_with({
            "author": {"login": "me"},
            "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "Bot"}}]},
            "reviews": {"nodes": [{"author": {"__typename": "Bot", "login": "copilot-pull-request-reviewer"},
                                   "submittedAt": "2026-10-15T01:00:00Z"}]},
            "comments": {"nodes": [{"author": {"__typename": "Bot", "login": "ci"}, "createdAt": "2026-10-15T02:00:00Z"}]},
            "commits": {"nodes": []}})
        self.assertEqual(got, {"reviewers": False, "last_other": None, "head_sha": None})

    def test_people_count_and_my_own_moves_do_not(self):
        got = self.run_with({
            "author": {"login": "me"},
            "reviewRequests": {"nodes": []},
            "reviews": {"nodes": [{"author": {"__typename": "User", "login": "ann"}, "submittedAt": "2026-10-15T01:00:00Z"},
                                  {"author": {"__typename": "User", "login": "me"}, "submittedAt": "2026-10-15T05:00:00Z"}]},
            "comments": {"nodes": []},
            "commits": {"nodes": [{"commit": {"committedDate": "2026-10-15T06:00:00Z",
                                              "authors": {"nodes": [{"user": {"login": "me"}}]}}}]}})
        self.assertTrue(got["reviewers"])
        self.assertEqual(got["last_other"], 1792026000.0)

    def test_head_of_the_pr_is_read(self):
        got = self.run_with({"author": {"login": "me"}, "headRefOid": "c" * 40, "reviewRequests": {"nodes": []},
                             "reviews": {"nodes": []}, "comments": {"nodes": []}, "commits": {"nodes": []}})
        self.assertEqual(got["head_sha"], "c" * 40)

    def test_a_pending_request_to_a_person_is_a_reviewer(self):
        got = self.run_with({"author": {"login": "me"},
                             "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User"}}]},
                             "reviews": {"nodes": []}, "comments": {"nodes": []}, "commits": {"nodes": []}})
        self.assertTrue(got["reviewers"])


class TurnEnd(unittest.TestCase):
    def test_turn_end_comes_from_claude_not_from_the_herdr_screen(self):
        # herdr は「動き出した」だけを返し、終わりは Claude Code が idle を返した所（herdr が作業中と見続けても進む）
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})
        states = iter(["busy", "busy", "idle"])
        got = turn.catchup_then_second(7, "p", SECOND, h, catchup=CATCHUP, state=lambda: next(states), pause=lambda: None)
        self.assertEqual(got, "sent")
        prompts = [c for c in h.calls if c[0] == "prompt"]
        self.assertEqual([c[2] for c in prompts], [f"{CATCHUP} 7", turn.with_carry(SECOND, CATCHUP)])

    def test_blocked_on_screen_stops_before_the_second_turn(self):
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "blocked"})
        got = turn.catchup_then_second(7, "p", SECOND, h, catchup=CATCHUP, state=lambda: "busy", pause=lambda: None)
        self.assertEqual(got, "blocked")
        self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), 1)

    def test_waiting_from_claude_stops_before_the_second_turn(self):
        # Claude Code が waiting（確かめの画面で人の答えを待つ）を返せば、herdr が作業中と見ていても blocked で止める
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})
        got = turn.catchup_then_second(7, "p", SECOND, h, catchup=CATCHUP, state=lambda: "waiting", pause=lambda: None)
        self.assertEqual(got, "blocked")
        self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), 1)

    def test_a_pane_that_goes_away_during_the_first_turn_is_send_failed(self):
        # 1 ターン目の間に窓が閉じると herdr が Error を投げる。dispatch の全体を traceback で止めず、その PR を send_failed にする
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})

        def gone(pane):
            raise TurnHerdr.Error(["herdr", "agent"], "pane_not_found")
        h.agent = gone
        got = turn.catchup_then_second(7, "p", SECOND, h, catchup=CATCHUP, state=lambda: "busy", pause=lambda: None)
        self.assertEqual(got, "send_failed")

    def test_close_session_sends_exit_and_reads_the_shell_back(self):
        h = FakeHerdr()
        h.talking.add("P0")
        self.assertEqual(turn.close_session("P0", h, pause=lambda: None), "closed")
        self.assertEqual(h.writes, [("prompt", "P0", "/exit", False)])

    def test_close_session_does_not_type_exit_into_an_attach_window(self):
        # 窓の前が裏の会話の attach なら /exit を打たない（打つと attach だけが閉じ、窓に会話の一覧の画面が残る。タスク番号 9dccfe）
        h = FakeHerdr()
        h.talking.add("P0")
        h.front = {"P0": ["claude attach 1a2b3c4d"]}
        self.assertEqual(turn.close_session("P0", h, pause=lambda: None), turn.ATTACHED)
        self.assertEqual(h.writes, [])

    def test_close_session_that_never_returns_is_close_failed(self):
        h = FakeHerdr()
        h.talking.add("P0")
        h.prompt = lambda *a, **k: "sent"   # /exit が効かない
        self.assertEqual(turn.close_session("P0", h, tries=3, pause=lambda: None), "close_failed")


def run_main(cfg, ports, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dispatch.main(["--config", cfg, *argv], ports=ports)
    return rc, buf.getvalue()


def line(out, n):
    return next(l for l in out.splitlines() if l.startswith(f"#{n} "))


class Flow(unittest.TestCase):
    """git（tests/fakegit.py）・herdr・claude・gh は偽物で回す。"""

    def setUp(self):
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)

    def place(self, n):
        """そのブランチの場所（元の clone の worktree）を作っておく（前の回が作った形）。"""
        return self.g.add_worktree(str(pathlib.Path(self.root, f"feat-{n}")), f"feat/{n}", f"origin/feat/{n}")

    def advance(self, branch):
        """origin のブランチに、手元に無い commit を 1 つ積む（ほかの人が push した形。手元の origin/<branch> も取った後）。積んだ commit を返す。"""
        sha = self.g.push_origin(branch, {}, "theirs")
        self.g.tracking[branch] = sha
        return sha

    def force_pushed(self, branch, old):
        """作者が old を書き直して origin の branch に force-push し、持ち主が取った後の形。書き直した commit を返す。"""
        rewritten = self.g._new(self.g.commits[old]["parent"], self.g.files(old), "rewritten")
        self.g.origin[branch] = self.g.tracking[branch] = rewritten
        return rewritten

    def talking_in(self, ports, path, status="idle", started=100.0):
        """その場所で会話が開いている形を作る（herdr のペインと claude agents の行）。"""
        pane = ports.term.open_at(path, agent="claude")
        ports.term.talking.add(pane["pane_id"])
        ports.agents = list(ports.agents) + [{"cwd": path, "status": status, "startedAt": started * 1000,
                                              "pane": pane["pane_id"]}]
        return pane

    def linked(self, ports):
        return [w for w in ports.term.worktrees(self.src) if w["linked"]]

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

    BOX = "─" * 20 + "\n❯ \n" + "─" * 20   # 入力フィールドが空の画面

    def then_record(self):
        return json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.THEN_FILE).read_text())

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
        # 作者が force-push した: 手元の HEAD は前に送った時の head のまま、origin の祖先ではない。手元で積んだ commit とは見分け、
        # 送り直して origin の head に揃える
        self.advance("feat/1")
        path = self.place(1)
        old = self.g.head_sha(path)
        rewritten = self.force_pushed("feat/1", old)   # 持ち主が取った後でも、手元だけの commit とはみなさない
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

    def sent(self, record):
        limits = pathlib.Path(self.root).parent / "limits"
        limits.mkdir(exist_ok=True)
        (limits / wiring.SENT_FILE).write_text(json.dumps(record))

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

    def merged(self, ports, n, path, state="MERGED"):
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": state, "head_sha": self.g.head_sha(path)}}

    def test_closed_pr_with_an_idle_clean_session_is_closed_and_removed(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        old = self.talking_in(ports, path)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())
        self.assertEqual(self.g.local.get("feat/5"), None)
        self.assertEqual(ports.term.writes, [("prompt", old["pane_id"], "/exit", False), ("remove_worktree", path)])

    def test_closed_pr_with_a_busy_session_or_local_work_is_kept_and_named(self):
        for status, local, want in (("busy", None, "会話が作業中か手元の作業が有るので残した"),
                                    ("idle", "commit", "会話が作業中か手元の作業が有るので残した"),
                                    (None, "file", "手元の作業が有るので残した")):
            with self.subTest(status=status, local=local):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if status:
                    self.talking_in(ports, path, status=status)
                self.merged(ports, 5, path)
                if local == "commit":
                    self.g.commit(path, {}, "x")
                if local == "file":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                rc, out = run_main(self.cfg, ports)
                self.assertIn(f"#5 feat/5: 閉じた PR だが、{want}", out)
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_place_is_only_behind_the_pr_head_is_removed(self):
        # 2026-10-20: 手元が origin のブランチより遅れているだけ（手元の先頭が PR の head の祖先）なら、手元の作業ではない。
        # 会話が無くても、手すきの会話が 1 つ開いていても片付け、手元のブランチも消す
        for talking in (False, True):
            with self.subTest(talking=talking):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if talking:
                    self.talking_in(ports, path)
                tip = self.advance("feat/5")
                ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": tip}}
                rc, out = run_main(self.cfg, ports)
                self.assertIn("#5 feat/5: 片付けた", out)
                self.assertFalse(pathlib.Path(path).exists())
                self.assertEqual(self.g.local.get("feat/5"), None)

    def test_closed_pr_whose_head_commit_is_not_in_the_clone_is_kept(self):
        # PR の head の commit が手元に無ければ、手元の先頭がその祖先かを確かめられないので残す
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": "f" * 40}}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、手元の作業が有るので残した", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_closed_pr_whose_place_has_its_own_commit_behind_the_pr_head_is_kept(self):
        # PR の head が先に進んでいても、手元にしか無い commit が有れば（手元の先頭が PR の head の祖先でない）残す
        for talking, want in ((False, "手元の作業が有るので残した"), (True, "会話が作業中か手元の作業が有るので残した")):
            with self.subTest(talking=talking):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if talking:
                    self.talking_in(ports, path)
                tip = self.advance("feat/5")
                self.g.commit(path, {}, "mine")
                ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": tip}}
                rc, out = run_main(self.cfg, ports)
                self.assertIn(f"#5 feat/5: 閉じた PR だが、{want}", out)
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual(ports.term.writes, [])

    def test_closed_pr_with_two_conversations_is_kept(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.talking_in(ports, path)
        ports.agents = list(ports.agents) + [{"cwd": path + "/backend", "status": "idle"}]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、会話が 2 つ開いているので残した", out)
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_conversation_is_outside_herdr_is_kept(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        ports.term.open_at(path)   # herdr にはシェルだけ
        ports.agents = [{"cwd": path, "status": "idle"}]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR の会話を終えられなかったので残した", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_conversation_is_still_listed_after_exit_is_kept(self):
        # /exit の後に会話の一覧を取り直し、その場所にまだ会話が見えれば消さない
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.talking_in(ports, path)
        ports.agents = [{k: v for k, v in x.items() if k != "pane"} for x in ports.agents]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 会話を終えた後も、その場所に会話が見えるので残した", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_closed_pr_with_a_changed_copied_file_is_kept_and_named(self):
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("CHANGED=1\n")
        pathlib.Path(path, "node_modules").mkdir()   # 依存や生成物は捨ててよい（理由にならない）
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、写したファイルが写し元と違うので残した: frontend/.env.local", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_ignored_dependencies_alone_do_not_keep_the_place(self):
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("SECRET=1\n")   # 写し元と同じ
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())

    def test_unreadable_conversations_skip_tidying_with_a_note(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        calls = []

        def flaky(config_dir):
            calls.append(1)
            if len(calls) > 1:   # 1 回目（流れの始め）は読めて、片付けの時に読めない
                raise claudex.Error("claude agents --json（x）: boom")
            return []
        ports.list_sessions = flaky
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0)
        self.assertIn("片付けを飛ばした（開いている会話を読めない: claude agents --json（x）: boom）", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_branch_without_a_pr_is_never_tidied(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("feat/5", out)

    def test_other_repos_and_the_previous_versions_clones_are_never_touched(self):
        # 持ち主の注意（2026-10-15「関係ないリポジトリの Clone を巻き込まないように」）: 見るのは元の clone の linked worktree だけ。
        # 同じ置き場に在る別のリポジトリの worktree も、前の版が作った <名前>-pr-<番号> の clone も並びに入らない
        other_git, _, _ = fakegit.world()
        other = other_git.add_worktree(str(pathlib.Path(self.root, "feat-6")), "feat/6", "origin/feat/6")
        old_clone = fakegit.FakeGit(str(pathlib.Path(self.root).parent / "r-pr-6"), {}).source   # 前の版が作った clone
        ports = FakePorts([], git=fakegit.Repos(self.g, other_git))
        ports.branch_prs = {"feat/6": {"number": 6, "state": "MERGED", "head_sha": other_git.head_sha(other)}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(other).exists())
        self.assertTrue(pathlib.Path(old_clone).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("#6", out)

    def test_dry_run_names_what_it_would_tidy_and_removes_nothing(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path, "CLOSED")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#5 feat/5: 閉じた PR なので片付ける", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])


    def off_turn(self, n=3, started=100.0, record=None):
        """自分の番でない開いている PR（一覧に無い）の場所に、dispatch が前に送った会話が開いている形。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.talking_in(ports, path, started=started)
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": "OPEN", "head_sha": self.g.head_sha(path)}}
        self.sent({f"o/r#{n}": record or {"at": 200.0, "head": self.g.head_sha(path), "via": "listing"}})
        return path, ports, pane

    def test_off_turn_pr_with_an_idle_clean_session_is_closed_and_the_worktree_kept(self):
        path, ports, pane = self.off_turn()
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)
        self.assertEqual(ports.term.writes, [("prompt", pane["pane_id"], "/exit", False),
                                              ("close_workspace", pane["workspace_id"])])
        self.assertTrue(pathlib.Path(path).exists())
        self.assertIn("feat/3", self.g.local)

    def test_off_turn_pr_with_a_busy_session_or_local_work_is_kept_and_named(self):
        for status, local in (("busy", None), ("idle", "commit"), ("idle", "file")):
            with self.subTest(status=status, local=local):
                self.setUp()
                path, ports, _ = self.off_turn()
                ports.agents = [{**x, "status": status} for x in ports.agents]
                if local == "commit":
                    self.g.commit(path, {}, "x")
                if local == "file":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                rc, out = run_main(self.cfg, ports)
                self.assertIn("#3 feat/3: 自分の番でない PR だが、会話が作業中か手元の作業が有るので会話を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_conversations_dispatch_did_not_open_are_left_alone_and_named(self):
        # 控えが無い・一覧の回の印が無い（--pr で送った物か前の版の物）・送った後に起動した（持ち主が自分で開いた）・起動の時刻が
        # 分からない・会話が 2 つ、のどれも触らず、触らない訳を 1 行に出す（2026-10-20 に、前の版で送った会話が何も出さずに残った）
        for started, record, extra, why in ((100.0, {}, False, "送った記録が無い"),
                                            (100.0, {"at": 200.0}, False, "送った記録に一覧の回の印 via: listing が無い"),
                                            (300.0, None, False, "記録より後に起動された会話"),
                                            (None, None, False, "会話の起動の時刻が分からない"),
                                            (100.0, None, True, "同じ手元に会話が 2 つ開いている")):
            with self.subTest(started=started, record=record, extra=extra):
                self.setUp()
                path, ports, _ = self.off_turn(started=started or 100.0, record=record)
                if started is None:
                    ports.agents = [{k: v for k, v in x.items() if k != "startedAt"} for x in ports.agents]
                if record == {}:
                    self.sent({})
                if extra:
                    ports.agents = list(ports.agents) + [{"cwd": path, "status": "idle", "startedAt": 100000}]
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(ports.term.writes, [])
                self.assertIn("#3 feat/3: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（" + why, out)

    def test_off_turn_pr_whose_materials_hit_the_scan_limit_is_kept_and_named(self):
        # whose-turn の limited に入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                self.setUp()
                path, ports, _ = self.off_turn()
                ports._limited = {3}
                rc, out = run_main(self.cfg, ports, *(["--dry-run"] if dry_run else []))
                self.assertEqual(rc, 0, out)
                self.assertIn("#3 feat/3: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので会話を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_pr_is_closed_when_only_another_pr_hit_the_scan_limit(self):
        path, ports, pane = self.off_turn()
        ports._limited = {4}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)
        self.assertIn(("close_workspace", pane["workspace_id"]), ports.term.writes)

    def test_on_turn_pr_is_not_closed_as_off_turn(self):
        path, ports, _ = self.off_turn()
        ports._prs = [pr(3)]   # 自分の番に居る（相手の新しい返事は無い）
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 3).endswith("no_news"), out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_conversations_are_not_closed_without_the_full_list(self):
        # whose-turn を読めなければ止まり、--pr・--issue の回は一覧を読まないので、自分の番でない会話を閉じない
        path, ports, _ = self.off_turn()

        def boom(repo):
            raise catchups.prs.PrsError("whose-turn --json（o/r）が読めない: boom")
        ports.fetch_prs = boom
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 1)
        self.assertEqual(ports.term.writes, [])
        path, ports, _ = self.off_turn(n=4)
        ports.pr_info = lambda repo, n: {**pr(n), "state": "OPEN", "fork": False}
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertNotIn("#4", out)
        self.assertFalse([w for w in ports.term.writes if w[0] == "close_workspace"])

    def test_dry_run_names_the_off_turn_conversation_and_closes_nothing(self):
        path, ports, _ = self.off_turn()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じる（worktree は残す）", out)
        self.assertEqual(ports.term.writes, [])

    def test_only_a_listing_send_is_marked_as_closable_later(self):
        ports = FakePorts([pr(1)], git=self.g)
        run_main(self.cfg, ports)
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: {**pr(n), "state": "OPEN", "fork": False}
        run_main(self.cfg, ports, "--pr", "2")
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertEqual(sent["o/r#1"].get("via"), "listing")
        self.assertNotIn("via", sent["o/r#2"])

    def test_off_turn_stash_on_the_branch_keeps_the_conversation(self):
        # HEAD が送った時の head のままでも、そのブランチの stash は手元の作業
        path, ports, _ = self.off_turn()
        self.g.stashes.append("On feat/3: wip")   # 書きかけのファイルを stash に入れた（git stash push -u -m wip）
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR だが、会話が作業中か手元の作業が有るので会話を残した", out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_branch_force_pushed_by_the_author_is_not_local_work(self):
        # 作者の force-push で、手元の HEAD（送った時の head）が origin に無くなった。送り直しと同じく、手元で積んだ commit とは見分ける
        self.advance("feat/3")
        path, ports, pane = self.off_turn()
        self.force_pushed("feat/3", self.g.head_sha(path))
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)

    def test_off_turn_workspace_with_another_busy_pane_is_named(self):
        path, ports, pane = self.off_turn()
        extra = ports.term.add_pane(pane["workspace_id"], path)
        ports.term.busy.add(extra["pane_id"])
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR の会話を終えたが、作業場を閉じられなかった", out)
        self.assertNotIn(("close_workspace", pane["workspace_id"]), ports.term.writes)
        self.assertTrue(pathlib.Path(path).exists())


    def department(self, path, name="部署の作業"):
        self.g.set_worktree_attr(path, "role", "作業")
        self.g.set_worktree_attr(path, "name", name)

    def test_departments_place_is_never_refreshed_closed_or_tidied_by_the_listing(self):
        # 部署の作業場（属性 company.role を持つ worktree）の会話は、一覧の回のどの道でも /exit しない（2026-10-29、guided-resolver）
        for case in ("refresh", "off_turn", "merged"):
            with self.subTest(case):
                self.setUp()
                if case == "off_turn":
                    path, ports, _ = self.off_turn()
                else:
                    path = self.place(3)
                    ports = FakePorts([pr(3)] if case == "refresh" else [], git=self.g)
                    self.talking_in(ports, path)
                    ports.acts = {3: {"reviewers": True, "last_other": 500.0}}
                    if case == "merged":
                        self.merged(ports, 3, path)
                self.department(path)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                self.assertEqual(ports.term.writes, [], out)
                self.assertTrue(pathlib.Path(path).exists())
                if case == "refresh":
                    self.assertIn("#3: 部署「部署の作業」の作業場のブランチなので開かない（レビューの返しは --ask '部署の作業' --text <タスク> で部署へ回す）", out)

    def dept_line(self, out, n=3, name="部署の作業"):
        """出力のうち、部署 name の PR #n を開かない訳の行（1 行だけ在る）。"""
        got = [x for x in out.splitlines() if f"#{n}: 部署「{name}」" in x]
        self.assertEqual(len(got), 1, out)
        return got[0]

    def owed_department(self):
        """返していない人のスレッドが 2 本残る部署の PR（#3）の形。(場所, ports)"""
        path = self.place(3)
        ports = FakePorts([{**pr(3), "owed_threads": 2}], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {3: {"reviewers": True, "last_other": None}}
        self.department(path)
        return path, ports

    def test_a_departments_pr_with_threads_i_owe_is_asked_of_the_department(self):
        # 持ち主 2026-11-02 の決め: 返していない人のスレッドが残る部署の PR は、「開かない」の 1 行で済ませずに部署に頼む
        path, ports = self.owed_department()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある → 部署に頼む（試し打ちなので頼んでいない）", out)
        self.assertNotIn("作業場のブランチなので開かない", out)
        self.assertEqual(ports.term.writes, [])
        # 部署が前のタスクをまだ結果報告していなければ、重ねて頼まない
        self.g.set_worktree_attr(path, "ask", "q9")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある。タスク番号 q9 をまだ結果報告していないので、重ねて頼まない", out)
        # 窓に会話が居なければ、--nudge で戻す案内も同じ行に添える
        for x in ports.term._panes:
            x["agent"] = None
        ports.term.talking.clear()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("重ねて頼まない。部署の窓に会話が居ない。タスク番号 q9 を結果報告していないので、--nudge '部署の作業' で戻して結果報告を促す", out)

    def test_asking_a_department_writes_the_record_and_waits_for_new_words(self):
        path, ports = self.owed_department()
        asked = []

        def ask(ns, ports_, source, task):
            asked.append(ns)
            print(f"タスク番号 {ns.ask_id} を部署「{ns.ask}」に積んだ")
            return 0
        limits = pathlib.Path(self.root).parent / "limits"
        with mock.patch.object(dispatch.orders, "ask", side_effect=ask):
            rc, out = run_main(self.cfg, ports)
            self.assertEqual(rc, 0, out)
            self.assertEqual([(ns.ask, ns.dry_run) for ns in asked], [("部署の作業", False)])
            # タスクの文は 1 行で、PR の番号・URL・返していないスレッドの本数（外から渡した値）が届く
            self.assertNotIn("\n", asked[0].text)
            self.assertIn("PR #3（u3）に、返事を待たれている人のレビューのスレッドが 2 本ある", asked[0].text)
            self.assertIn(f"→ 部署に頼んだ（タスク番号 {asked[0].ask_id}）", out)
            rec = json.loads((limits / wiring.SENT_FILE).read_text())["o/r#3/department"]
            self.assertEqual((rec["ask"], rec["via"]), (asked[0].ask_id, "department"))
            # 部署が結果報告した後も、頼んだ後に自分のほかの人の動きが無ければ頼み直さない。head が替わっても（部署の push）数えない
            self.g.set_worktree_attr(path, "ask", asked[0].ask_id)
            self.g.set_worktree_attr(path, "delivered", asked[0].ask_id)
            ports.acts = {3: {"reviewers": True, "last_other": rec["at"], "head_sha": "b" * 40}}
            rc, out = run_main(self.cfg, ports)
            self.assertIn(f"前に頼んだ（タスク番号 {asked[0].ask_id}）後に自分のほかの人の動きが無いので、頼み直さない", out)
            self.assertEqual(len(asked), 1)
            # 頼んだ後に人が動いたら、もう一度頼む
            ports.acts = {3: {"reviewers": True, "last_other": rec["at"] + 1}}
            rc, out = run_main(self.cfg, ports)
            self.assertEqual(len(asked), 2, out)

    def test_a_department_that_fails_to_take_the_ask_leaves_no_record(self):
        path, ports = self.owed_department()
        limits = pathlib.Path(self.root).parent / "limits"
        with mock.patch.object(dispatch.orders, "ask", side_effect=lambda *a: (print("止めた: 名前が無い"), 1)[1]):
            rc, out = run_main(self.cfg, ports)
        self.assertIn("部署に頼めなかった（終了の値 1。次の回で頼み直す）。--ask の出力:\n  止めた: 名前が無い", out)
        sent = limits / wiring.SENT_FILE
        self.assertNotIn("o/r#3/department", json.loads(sent.read_text()) if sent.exists() else {})

    def test_listing_says_when_a_departments_window_has_no_talk(self):
        # PC の再起動で部署の窓がシェルだけになった（2026-11-01、guided-resolver の部署「1911の詳しさの列」。タスク番号 29b389）。
        # 開かない訳の行に、窓に会話が居ないことを添える。窓には何も打たない
        path = self.place(3)
        ports = FakePorts([pr(3)], git=self.g)
        pane = self.talking_in(ports, path)
        ports.acts = {3: {"reviewers": True, "last_other": 500.0}}
        self.department(path)
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        talking = self.dept_line(out)   # 窓に会話が居る形の行（添える言葉が無い）
        self.assertNotIn("--nudge", talking)
        ports.term.talking.discard(pane["pane_id"])
        for p in ports.term._panes:
            if p["pane_id"] == pane["pane_id"]:
                p["agent"] = None
        # 会話が居なければ、同じ行の括弧の中に言葉を添える。受けたタスクを結果報告し終えていれば、戻す手（--nudge）は出さない
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        away = self.dept_line(out)
        self.assertTrue(away.startswith(talking[:-1]) and away != talking, (talking, away))
        self.assertNotIn("--nudge", away)
        self.g.set_worktree_attr(path, "ask", "q9")   # 結果報告していないタスクを持つなら、--nudge で戻す手を出す（--ask は戻しても新しいタスクを送らない）
        rc, out = run_main(self.cfg, ports)
        held = self.dept_line(out)
        self.assertTrue(held.startswith(talking[:-1]) and held not in (talking, away), (talking, away, held))
        self.assertIn("q9", held)
        self.assertIn("--nudge '部署の作業'", held)
        self.assertEqual(ports.term.writes, [], out)
        # herdr が窓を答えなければ、言葉を添えないだけで、ほかは今までどおり（行は会話が居る形と同じ）
        with mock.patch.object(ports.term, "panes", side_effect=dispatch.term.Error(["herdr"], "答えない")):
            rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.dept_line(out), talking)
        self.assertEqual(ports.term.writes, [], out)

    def switched_department(self, owed=0):
        """部署が作業場 feat-3 で #3（feat/3）を出した後、同じ作業場で feat/9 に替えた形（タスク 759276）。(場所, ports)"""
        path = self.place(3)
        self.department(path)
        self.g.checkout(path, "feat/9", 100, start="origin/main")
        ports = FakePorts([{**pr(3), "owed_threads": owed}] if owed else [pr(3)], git=self.g)
        ports.acts = {3: {"reviewers": True, "last_other": None}}
        return path, ports

    def test_a_branch_the_department_left_is_still_the_departments(self):
        # 2026-11-02 に guided-resolver の部署「設計書の書き直し」が PR ごとに同じ作業場でブランチを替え、前の PR を自分の番の作業場として
        # 開いた（#2365）か、作業場の置き場の名前がぶつかって止まった（#2362）
        path, ports = self.switched_department()
        before = set(self.g.heads)
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」が前に作業場で開いていたブランチなので開かない（レビューの返しは --ask '部署の作業' --text <タスク> で部署へ回す）", out)
        self.assertEqual(set(self.g.heads), before, out)   # 新しい worktree を作らない
        self.assertEqual(ports.term.writes, [], out)

    def test_a_left_branch_open_in_another_worktree_is_that_places(self):
        # 部署が離れたブランチを、今ほかの worktree が開いていれば、その場所の物として今までどおりに扱う
        path, ports = self.switched_department()
        self.g.add_worktree(str(pathlib.Path(self.root, "mine-3")), "feat/3")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 3).endswith("reuse"), out)   # その場所を使い直す見込みの行になり、新しい worktree は作らない
        self.assertNotIn("部署「部署の作業」", out)   # 部署の物として名指さない
        self.assertEqual(ports.term.writes, [], out)

    def test_threads_i_owe_on_a_left_branch_are_asked_of_the_department(self):
        path, ports = self.switched_department(owed=2)
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある → 部署に頼む（試し打ちなので頼んでいない）", out)
        self.g.set_worktree_attr(path, "ask", "q9")   # 部署の属性は、部署の今の場所から読む
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("タスク番号 q9 をまだ結果報告していないので、重ねて頼まない", out)

    def test_the_department_that_left_last_owns_the_branch(self):
        path, ports = self.switched_department()
        other = self.g.add_worktree(str(pathlib.Path(self.root, "dept-b")), "feat/8", "origin/main")
        self.department(other, name="部署B")
        self.g.checkout(other, "feat/3", 200)
        self.g.checkout(other, "feat/7", 300, start="origin/main")
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3: 部署「部署B」が前に作業場で開いていたブランチなので開かない", out)

    def test_a_pr_place_beside_a_department_is_still_refreshed(self):
        # 部署の作業場を外しても、同じ回の部署でない PR の作業場は今までどおり送り直す（絞りすぎない）
        dept, path = self.place(3), self.place(1)
        ports = FakePorts([pr(1), pr(3)], git=self.g)
        self.talking_in(ports, dept)
        old = self.talking_in(ports, path)
        ports.acts = {n: {"reviewers": True, "last_other": 500.0} for n in (1, 3)}
        self.department(dept)
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        self.assertEqual([x for x in ports.term.writes if x[0] == "prompt" and x[2] == "/exit"],
                         [("prompt", old["pane_id"], "/exit", False)])

    def off_turn_department(self, n=3):
        """自分の番でない開いている PR の部署の作業場で、部署の窓に attach の画面が開き、裏の会話が手すきの形。Ctrl+Z で attach が終わる。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.talking_in(ports, path)
        ports.term.front = {pane["pane_id"]: ["claude attach abc12345"]}

        def keys(target, *k):
            ports.term.writes.append(("send_keys", target, *k))
            if "ctrl+z" in k:
                ports.term.talking.discard(target)
        ports.term.send_keys = keys
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": "OPEN", "head_sha": self.g.head_sha(path)}}
        self.department(path)
        return path, ports, pane

    def test_off_turn_departments_window_is_closed_and_its_conversation_and_worktree_kept(self):
        # 持ち主「部署も同じ扱いにして」（2026-10-29、guided-resolver）: 窓だけ閉じ、裏の会話は /exit も stop もしない
        path, ports, pane = self.off_turn_department()
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3 部署「部署の作業」: 自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。返しは --ask '部署の作業' で回す）", out)
        self.assertEqual(ports.term.writes, [("send_keys", pane["pane_id"], "ctrl+z"), ("close_workspace", pane["workspace_id"])])
        self.assertTrue(pathlib.Path(path).exists())
        self.assertIn("feat/3", self.g.local)

    def test_a_department_with_a_left_branch_pr_in_my_turn_keeps_its_window(self):
        # 今のブランチ feat/3 の PR は自分の番でないが、前に開いていた feat/5 の PR #5 が自分の番に居る（タスク 759276。inspector の指摘）
        path, ports, pane = self.off_turn_department()
        self.g.local["feat/5"] = self.g.local["feat/3"]
        self.g.visits[path] = {"feat/5": 50, "feat/3": 50}
        ports._prs = [pr(5)]
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#5: 部署「部署の作業」が前に作業場で開いていたブランチなので開かない", out)
        self.assertNotIn("部署の窓を閉じる", out)

    def test_dry_run_names_the_off_turn_departments_window_and_closes_nothing(self):
        path, ports, _ = self.off_turn_department()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3 部署「部署の作業」: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）", out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_departments_window_with_work_left_is_kept_and_named(self):
        for case, why in (("busy", "会話が作業中か回答待ち"), ("blocked", "会話が作業中か回答待ち"),
                          ("ask", "結果報告していないタスク（タスク番号 a1b2c3）が在る"), ("commit", "手元にしか無い commit か stash が有る"),
                          ("file", "未コミットの変更が有る"), ("editor", "attach の画面でない物が動いている"),
                          ("limited", "whose-turn が材料を取り切れなかった")):
            with self.subTest(case):
                self.setUp()
                path, ports, pane = self.off_turn_department()
                if case == "busy":
                    ports.agents = [{**x, "status": "busy"} for x in ports.agents]
                if case == "blocked":
                    ports.agents = [{**x, "state": "blocked"} for x in ports.agents]
                if case == "ask":
                    self.g.set_worktree_attr(path, "ask", "a1b2c3")
                if case == "commit":
                    self.g.commit(path, {}, "x")
                if case == "file":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                if case == "editor":
                    ports.term.front = {pane["pane_id"]: ["vim"]}
                if case == "limited":
                    ports._limited = {3}
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                got = next((x for x in out.splitlines() if x.startswith("#3 ")), "")
                self.assertIn(why, got, out)
                self.assertIn("残した", got)
                self.assertEqual(ports.term.writes, [])

    def test_dry_run_keeps_the_departments_window_with_an_editor_in_front(self):
        path, ports, pane = self.off_turn_department()
        ports.term.front = {pane["pane_id"]: ["vim"]}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("attach の画面でない物が動いているので残した", out)
        self.assertNotIn("部署の窓を閉じる", out)

    def test_departments_window_that_cannot_be_closed_or_is_already_gone_is_named(self):
        for status, said in (("close_failed", "部署の窓を閉じられなかった（boom）"), ("none", "部署の窓は herdr にもう開いていなかった")):
            with self.subTest(status):
                self.setUp()
                path, ports, pane = self.off_turn_department()
                real_release = clean.release
                clean.release = lambda source, path, h, status=status: {"status": status, "workspace": None, "detail": "boom"}
                self.addCleanup(setattr, clean, "release", real_release)
                rc, out = run_main(self.cfg, ports)
                self.assertIn(said, out)
                self.assertNotIn(("close_workspace", pane["workspace_id"]), ports.term.writes)
                self.assertTrue(pathlib.Path(path).exists())

    def test_delivered_departments_window_is_closed(self):
        path, ports, pane = self.off_turn_department()
        self.g.set_worktree_attr(path, "ask", "a1b2c3")
        self.g.set_worktree_attr(path, "delivered", "a1b2c3")
        rc, out = run_main(self.cfg, ports)
        self.assertIn(("close_workspace", pane["workspace_id"]), ports.term.writes)

    def test_on_turn_or_merged_departments_window_is_left_open(self):
        for case in ("on_turn", "merged"):
            with self.subTest(case):
                self.setUp()
                path, ports, _ = self.off_turn_department()
                if case == "on_turn":
                    ports._prs = [pr(3)]
                else:
                    self.merged(ports, 3, path)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(ports.term.writes, [], out)
                self.assertNotIn("部署の窓", out)


if __name__ == "__main__":
    # 偽の --ask が日本語を print する。Windows の既定の cp1252 で落ちないよう、直に走らせたときは標準出力を utf-8 にする
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
