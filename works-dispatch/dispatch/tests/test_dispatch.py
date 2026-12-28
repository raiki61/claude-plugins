"""report ノードと入口（dispatch.py）。herdr・claude・gh は偽物で、流れを回す。git は、流れの組（Main・Issue）は偽物（tests/fakegit.py）。
設定と元の clone の読み方を見る組（Preflight・Init・Check など）は test_dispatch_preflight.py（一時のフォルダの本物の git）。共通の物は dispatch_cases.py。"""

from __future__ import annotations

import json
import pathlib
import subprocess
import typing
import unittest

from . import DISPATCH
from . import fakegit
import config
import ghx
import herdr as real_herdr
import wakenames
from nodes import provision, role
from nodes import prs as prs_node
from nodes import report
from nodes import turn

from .dispatch_cases import bg_starts, fake_cfg, FakeHerdr, FakePorts, gitx_source, pr, run_main, by_number
from .typed import given, pr_info

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from plantypes import PlanRow
    from porttypes import AgentStatus, IssueState, PrInfo, Session
    from vendor.multi_account_lib.ranking import Row, Window
    from vendor.multi_account_lib.usage import SnapshotWindow


def account_row(name: str) -> Row:
    """計画の行の account（報告が読むのは name だけ）。"""
    window: Window = {"used": None, "resets_at": None}
    return {"name": name, "command": "", "config_dir": None, "seven_day": window, "five_hour": window, "known": False, "absent": [],
            "stale": False, "stale_over": False, "eligible": False, "reason": None, "named_only": False, "named_ok": False,
            "eligible_at": None, "hours": None, "shut": False, "score": None, "held": False, "peak": None, "running": 0}


class IssueExtra(typing.TypedDict, total=False):
    """偽物の issue に、題のほかに書くフィールド。"""

    state: IssueState
    branches: list[str]
    prs: list[int]


class Report(unittest.TestCase):
    def test_no_prs_is_one_line(self) -> None:
        self.assertEqual(report.lines([], {}, []), ["自分の番の PR は無い"])

    def test_notes_come_first_and_one_line_per_pr(self) -> None:
        plan: list[PlanRow] = [{"number": 7, "kind": "pr", "title": "直す", "head": "feat/7", "outcome": "assigned", "path": "/w/feat-7",
                                "account": account_row("p1"), "url": None, "fork": False},
                               {"number": 9, "kind": "pr", "title": "見る", "head": "feat/9", "outcome": "already_open", "path": None,
                                "account": None, "url": None, "fork": False},
                               {"number": 12, "kind": "issue", "title": "直したい", "head": "12-fix", "outcome": "assigned", "path": None,
                                "account": account_row("p2"), "url": None, "fork": False}]
        got = report.lines(plan, {7: "sent", 12: "sent"}, ["使用率の控えが無い: p3"])
        self.assertEqual(got[0], "使用率の控えが無い: p3")
        self.assertEqual(len(got), 6)
        self.assertEqual(got[1], "#7 直す  feat/7  p1  sent")
        self.assertEqual(got[2], "#9 見る  feat/9  -  already_open")
        self.assertEqual(got[3], "issue #12 直したい  12-fix  p2  sent")
        # /catchup が届かなかった PR は、終わりに 1 本 1 行で訳を出す（黙って飛ばさない。タスク 2d6839）
        self.assertEqual(got[4], report.SKIPPED)
        self.assertEqual(got[5], f"- #9: {report.WHY['already_open']}（already_open）")

    def test_every_word_that_is_not_a_send_has_a_reason(self) -> None:
        words = ("already_open no_news busy dirty unpushed department not_department unread_news close_failed no_account provision_failed "
                 "branch_busy pane_busy launch_failed blocked stalled send_failed issue_closed open_only typing").split()
        self.assertEqual(sorted(report.WHY), sorted(words))
        plan: list[PlanRow] = [{"number": n, "kind": "pr", "title": "t", "head": "b", "outcome": "assigned", "account": None, "url": None, "fork": False,
                                "path": None} for n in (1, 2, 3)]
        self.assertEqual(report.skipped(plan, {1: "sent", 2: "refreshed", 3: "reuse"}), [])


class Prs(unittest.TestCase):
    def test_read_runs_vendored_whose_turn_with_json(self) -> None:
        calls = []

        def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps({"schema": 1, "prs": [{"number": 1}], "limited": [1, 7]}), "")

        self.assertEqual(prs_node.read("o/r", runner=runner), ([{"number": 1}], {1, 7}))
        self.assertTrue(pathlib.PurePath(calls[0][1]).as_posix().endswith("vendor/whose-turn/whose-turn.py"))
        self.assertEqual(calls[0][2:], ["--repo", "o/r", "--json"])

    def test_read_passes_env_to_whose_turn(self) -> None:
        seen = []

        def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            seen.append(env)
            return subprocess.CompletedProcess(argv, 0, json.dumps({"schema": 1, "prs": [], "limited": []}), "")

        self.assertEqual(prs_node.read("o/r", runner=runner, env={"GH_TOKEN": "t"}), ([], set()))
        self.assertEqual(seen, [{"GH_TOKEN": "t"}])

    def test_roles_are_asked_of_whose_turn_by_number(self) -> None:
        calls: list[Sequence[str]] = []

        def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps({"schema": 1, "roles": [
                {"number": 7, "role": "implementer"}, {"number": 9, "role": "reviewer"}]}), "")

        self.assertEqual(prs_node.roles("o/r", [7, 9], runner=runner), {7: "implementer", 9: "reviewer"})
        self.assertEqual(calls[0][2:], ["--repo", "o/r", "--role", "7", "--role", "9"])

    def test_a_missing_role_raises_instead_of_reading_as_not_mine(self) -> None:
        bodies: list[object] = [{"schema": 1}, {"schema": 1, "roles": []}, {"schema": 1, "roles": [{"number": 7, "role": None}]}, []]
        for body in bodies:
            with self.subTest(body=body):
                def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None, body: object = body) -> subprocess.CompletedProcess[str]:
                    return subprocess.CompletedProcess(argv, 0, json.dumps(body), "")

                with self.assertRaises(prs_node.PrsError):
                    prs_node.roles("o/r", [7], runner=runner)

    def test_read_failure_raises(self) -> None:
        def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 1, "", "gh: not logged in")

        with self.assertRaises(prs_node.PrsError) as e:
            prs_node.read("o/r", runner=runner)
        self.assertIn("not logged in", str(e.exception))

    def test_read_without_a_list_of_numbers_in_limited_raises(self) -> None:
        # 無いのを空と読むと、取りこぼしの上の「自分の番でない」で会話を閉じる
        for limited in (None, "1", [1, "2"], [True]):
            with self.subTest(limited=limited):
                body = {"schema": 1, "prs": []} if limited is None else {"schema": 1, "prs": [], "limited": limited}

                def runner(argv: Sequence[str], /, env: Mapping[str, str] | None = None, body: object = body) -> subprocess.CompletedProcess[str]:
                    return subprocess.CompletedProcess(argv, 0, json.dumps(body), "")

                with self.assertRaises(prs_node.PrsError) as e:
                    prs_node.read("o/r", runner=runner)
                self.assertIn("limited", str(e.exception))




class Main(unittest.TestCase):
    """git（tests/fakegit.py）・herdr・claude・gh は偽物で回す。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)

    def checkout(self, branch: str) -> None:
        """元の clone で git checkout -b <branch> origin/<branch> した形。"""
        self.g.local[branch] = self.g.tracking[branch]
        self.g.heads[self.g.source] = branch

    def test_usage_is_refreshed_before_and_after_and_the_cost_is_learned(self) -> None:
        # 全部の PR は同時に走るので、始める前の使用率で件数を決め、/catchup が終わった後の使用率との差で 1 件あたりを覚える
        ports = FakePorts([pr(1), pr(2)], git=self.g)

        def win(u: float) -> SnapshotWindow:
            return {"used_percentage": u, "resets_at": 10**10}
        ports.limits_seq = [{"a1": {"seven_day": win(40), "five_hour": win(5)}},
                            {"a1": {"seven_day": win(41), "five_hour": win(9)}}]
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(ports.refreshed, [["a1"], ["a1"]])
        self.assertEqual(ports.saved_cost, {"seven_day": [1.0], "five_hour": [2.5]})
        self.assertIn("1 件あたりの使用率をまだ測っていない", out)

    def test_sent_pages_are_opened_once_after_all_are_sent(self) -> None:
        # 起動した会話には開かせない（ATTENTION_CATCHUP_OPEN=0）ので、送り終えた件のページを dispatch が 1 回扱う（開くかは vscode.open_pages が旗で決める）
        ports = FakePorts([pr(1), pr(2)], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(given(ports.opened)), [1, 2])
        self.assertIn("開いた: ", out)

    def test_dry_run_opens_nothing(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        run_main(["--config", self.cfg, "--dry-run"], ports)
        self.assertIsNone(ports.opened)

    def test_measured_cost_is_named_in_the_report(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        ports.cost_history = {"seven_day": [0.5, 0.7, 0.9], "five_hour": [2.0]}
        rc, out = run_main(["--config", self.cfg, "--dry-run"], ports)
        self.assertIn("1 件あたりの使用率の見積もり（3 回の測りの中央値）: 週 0.7%・5 時間 2.0%", out)

    def test_account_with_fewer_running_conversations_goes_first(self) -> None:
        # 使用率が同じ（ここでは控えが無い）なら、動いている会話の少ないアカウントに先に配る。a0 は設定の順では先だが、会話が 2 件動いている
        d = pathlib.Path(self.cfg).parent
        text = pathlib.Path(self.cfg).read_text(encoding="utf-8").replace(
            "accounts = [", f"accounts = [{{ name = \"a0\", command = \"claude-a0\", config_dir = '{d}/c0' }}, ", 1)
        pathlib.Path(self.cfg).write_text(text, encoding="utf-8")
        ports = FakePorts([pr(1)], git=self.g)
        busy: dict[str | None, list[Session]] = {f"{d}/c0": [{"cwd": "/elsewhere", "state": "working"}, {"cwd": "/elsewhere2", "status": "busy"}]}

        def listed(config_dir: str | None, include_done: bool = False) -> list[Session]:
            return busy.get(config_dir, [])
        ports.list_sessions = listed
        ports.origin = ports.branch = lambda cwd: None
        rc, out = run_main(["--config", self.cfg, "--dry-run"], ports)
        self.assertEqual(rc, 0, out)
        self.assertIn(" a1 ", by_number(out)["#1"])

    def test_dry_run_does_not_ask_for_fresh_usage(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        run_main(["--config", self.cfg, "--dry-run"], ports)
        self.assertEqual(ports.refreshed, [])
        self.assertIsNone(ports.saved_cost)

    def test_dry_run_writes_nothing_and_says_create_or_reuse(self) -> None:
        src = gitx_source(self.cfg)
        self.g.add_worktree(f"{self.root}/feat-2", "feat/2", "origin/feat/2")
        self.checkout("feat/3")
        ports = FakePorts([pr(1), pr(2), pr(3)], git=self.g)
        rc, out = run_main(["--config", self.cfg, "--dry-run"], ports)
        self.assertEqual(rc, 0)
        self.assertEqual(ports.term.writes, [])
        self.assertEqual(len(ports.term.worktrees(src)), 2)
        lines = by_number(out)
        self.assertTrue(lines["#1"].endswith("create"))
        self.assertTrue(lines["#2"].endswith("reuse"))
        self.assertTrue(lines["#3"].endswith("branch_busy"))

    def test_preflight_problem_stops_before_anything(self) -> None:
        ports = FakePorts([pr(1)], problems=["herdr に届かない"], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 2)
        self.assertEqual(ports.term.writes, [])
        self.assertIn("herdr に届かない", out)

    def test_unreadable_prs_stop_with_one_line_not_a_traceback(self) -> None:
        ports = FakePorts([], git=self.g)

        def boom(repo: config.Repo) -> typing.NoReturn:
            raise prs_node.PrsError("whose-turn --json（o/r）が読めない: Could not resolve")
        ports.fetch_prs = boom
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 1)
        self.assertIn("止めた: whose-turn --json（o/r）が読めない", out)
        self.assertEqual(ports.term.writes, [])

    def test_no_prs_does_nothing(self) -> None:
        ports = FakePorts([], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual((rc, ports.term.writes), (0, []))
        self.assertIn("自分の番の PR は無い", out)

    def test_creates_the_branch_place_then_launches_and_sends_two_turns(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 0)
        place = [w for w in ports.term.worktrees(gitx_source(self.cfg)) if w["linked"]]
        self.assertEqual([w["branch"] for w in place], ["feat/1"])
        path = place[0]["path"]
        # 作業場を作り、PR の部署を --task と同じ手で立て（裏の会話を最初の文なしに起動し、同じ窓で attach）、その窓に 2 ターンを送る
        key = [w for w in ports.term.writes if w[0] in ("create_worktree", "trust", "run", "prompt")]
        self.assertEqual(key[:2], [("create_worktree", "feat/1", "r/feat/1"), ("trust", "c1", gitx_source(self.cfg), path)])
        self.assertEqual(bg_starts(ports), [("P0", "#1")])
        self.assertEqual(key[3:], [
            ("run", "P0", "claude-a1 attach bg0"),
            ("prompt", "P0", "/attention:catchup 1", True),
            ("prompt", "P0", turn.with_carry("二手目", "/attention:catchup"), False),
        ])
        attrs = self.g.worktree_attrs(path)
        self.assertEqual((attrs["role"], attrs["name"], attrs["account"], attrs["session"]), (role.PR, "#1", "a1", "bg0-full"))
        self.assertNotIn("base", attrs)   # PR の部署は main に入れない
        self.assertTrue(by_number(out)["#1"].endswith("sent"))

    def test_a_new_pr_place_drops_the_desk_attrs_git_copied_from_the_head_office(self) -> None:
        # git worktree add は本社の config.worktree を写す。残ると、PR の会話が窓口の役の本文を受けて窓口として振る舞った（3d3ccc）
        src = gitx_source(self.cfg)
        provision.mark(src, src, {"role": "窓口", "name": "窓口", "session": "s-desk", "pid": "777"}, self.g)
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 0, out)
        place = next(w["path"] for w in ports.term.worktrees(src) if w["linked"])
        # 写しは読み飛ばすだけでなく、消す。残るのは PR の部署の属性だけ
        got = self.g.worktree_attrs(place, copies=True)
        self.assertEqual((got["role"], got["name"], got["session"]), (role.PR, "#1", "bg0-full"))
        self.assertNotIn("pid", got)
        self.assertEqual(self.g.worktree_attrs(src)["role"], "窓口")

    def test_a_pr_place_gets_the_repos_gh_user(self) -> None:
        # 会話の gh のアカウント。書かないと role_hook が GH_TOKEN を入れず、会話の gh が今のアカウントで動き、読めないリポジトリで
        # /catchup が止まった（2026-11-05、example-app。タスク 4a8deb）。開き直す回（作業場が在る）でも、抜けていれば書く
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('gh_user = "me-at-work"\n')
        src = gitx_source(self.cfg)
        provision.mark(src, src, {"role": "窓口", "name": "窓口", "gh-user": "someone-else"}, self.g)
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0, out)
        place = next(w["path"] for w in ports.term.worktrees(src) if w["linked"])
        self.assertEqual(self.g.worktree_attrs(place, copies=True)["gh-user"], "me-at-work")
        self.g.unset_worktree_attr(place, "gh-user")
        rc, out = run_main(["--config", self.cfg, "--pr", "1", "--no-second"], FakePorts([pr(1)], git=self.g))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(place).get("gh-user"), "me-at-work")

    def test_without_a_gh_user_the_pr_place_has_none(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0, out)
        place = next(w["path"] for w in ports.term.worktrees(gitx_source(self.cfg)) if w["linked"])
        self.assertNotIn("gh-user", self.g.worktree_attrs(place))

    def test_untrusted_source_still_launches_and_says_the_dialog_will_show(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        ports.trust_outcome = "source_untrusted"
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0)
        self.assertIn("#1: どのアカウントも元の clone を信頼していないので、Claude Code がフォルダの信頼の確認を出す", out)
        self.assertEqual(bg_starts(ports), [("P0", "#1")])

    def test_no_second_sends_only_catchup(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0)
        self.assertEqual([w for w in ports.term.writes if w[0] == "prompt"], [("prompt", "P0", "/attention:catchup 1", False)])
        self.assertTrue(by_number(out)["#1"].endswith("sent"))

    def test_catchup_is_typed_only_after_the_window_shows_the_talk(self) -> None:
        # attach を打った直後の窓は、herdr がまだ会話を見つけておらず、打つと agent_not_found で断られる。窓に会話が出て入力を
        # 待つのを待ってから /catchup を打つ（2026-12-16 の example-app の #3033。タスク 472c7a）
        ports = FakePorts([pr(1)], git=self.g)
        marks: list[int] = []

        def ready(pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
            marks.append(len(ports.term.writes))
            return "idle"
        ports.term.wait_ready = ready
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0, out)
        writes = ports.term.writes
        attach = max(i for i, w in enumerate(writes) if w[0] == "run" and " attach " in w[2])
        prompt = min(i for i, w in enumerate(writes) if w[0] == "prompt")
        self.assertTrue(any(attach < m <= prompt for m in marks), (marks, attach, prompt))
        self.assertTrue(by_number(out)["#1"].endswith("sent"))

    def test_a_window_that_shows_no_ready_talk_gets_no_catchup(self) -> None:
        def blocked(pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
            return "blocked"

        def never_starts(pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
            raise real_herdr.Error(["herdr", "agent", "wait", pane], "会話が始まらなかった")
        for ready, word in ((blocked, "blocked"), (never_starts, "launch_failed")):
            with self.subTest(word=word):
                ports = FakePorts([pr(1)], git=self.g)
                ports.term.wait_ready = ready
                _, out = run_main(["--config", self.cfg, "--no-second"], ports)
                self.assertEqual([w for w in ports.term.writes if w[0] == "prompt"], [])
                self.assertTrue(by_number(out)["#1"].endswith(word), out)

    def test_open_only_does_not_wait_for_the_window(self) -> None:
        # --open-only は窓に打たないので、窓に会話が出るのを待たない（herdr が会話を見つけない窓でも戻る）
        ports = FakePorts([pr(1)], git=self.g)

        def no_wait(pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
            self.fail("--open-only は窓を待たない")
        ports.term.wait_ready = no_wait
        rc, out = run_main(["--config", self.cfg, "--pr", "1", "--open-only"], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual([w for w in ports.term.writes if w[0] == "prompt"], [])
        self.assertTrue(by_number(out)["#1"].endswith("opened"), out)

    def test_a_pr_department_is_marked_as_launched_without_a_first_text(self) -> None:
        # 起動したばかりの会話の待ち受けが、来ない最初の文を待たない（wake_handoff.unready。タスク 472c7a）
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg, "--no-second"], ports)
        self.assertEqual(rc, 0, out)
        place = next(w["path"] for w in ports.term.worktrees(gitx_source(self.cfg)) if w["linked"])
        self.assertEqual(self.g.worktree_attrs(place).get(wakenames.BARE_START), "1")

    def test_open_only_needs_a_named_pr_or_issue_and_not_no_second(self) -> None:
        for argv, want in ((["--open-only"], "--open-only は --pr か --issue と一緒にだけ使う"),
                           (["--pr", "1", "--open-only", "--no-second"], "--open-only と --no-second は一緒に使えない")):
            with self.subTest(argv):
                ports = FakePorts([pr(1)], git=self.g)
                rc, out = run_main(["--config", self.cfg, *argv], ports)
                self.assertEqual(rc, 2, out)
                self.assertIn(want, out)
                self.assertEqual(ports.term.writes, [])

    def test_then_needs_a_named_pr_and_one_line_slash_commands(self) -> None:
        for argv, want in ((["--then", "/a"], "--then は --pr と一緒にだけ使い"),
                           (["--pr", "1", "--then", "/a", "--open-only"], "--then は --pr と一緒にだけ使い"),
                           (["--pr", "1", "--then", "/a", "--no-second"], "--then は --pr と一緒にだけ使い"),
                           (["--pr", "1", "--then", "レビューして"], "1 行のスラッシュコマンドだけ"),
                           (["--pr", "1", "--then", "/a\n/b"], "1 行のスラッシュコマンドだけ")):
            with self.subTest(argv):
                ports = FakePorts([pr(1)], git=self.g)
                rc, out = run_main(["--config", self.cfg, *argv], ports)
                self.assertEqual(rc, 2, out)
                self.assertIn(want, out)
                self.assertEqual(ports.term.writes, [])

    def test_pr_opens_only_the_named_prs_without_reading_the_list(self) -> None:
        ports = FakePorts([pr(1), pr(2)], git=self.g)
        ports.fetch_prs = lambda repo: self.fail("--pr では自分の番の一覧を読まない")
        rc, out = run_main(["--config", self.cfg, "--pr", "5", "--dry-run"], ports)
        self.assertEqual(rc, 0)
        self.assertEqual(list(by_number(out)), ["#5"])

    def test_pr_that_cannot_be_read_stops_with_one_line(self) -> None:
        ports = FakePorts([], git=self.g)

        def no_pr(repo: config.Repo, number: int) -> PrInfo:
            raise ghx.GhError(f"#{number} を読めない")
        ports.pr_info = no_pr
        rc, out = run_main(["--config", self.cfg, "--pr", "99999"], ports)
        self.assertEqual(rc, 1)
        self.assertIn("止めた: #99999 を読めない", out)
        self.assertEqual(ports.term.writes, [])

    def test_fork_pr_from_the_list_is_provision_failed_and_nothing_is_made(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        ports.pr_info = lambda repo, number: pr_info(number, title=f"t{number}", head=f"feat/{number}", url=f"u{number}", fork=True)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertTrue(by_number(out)["#1"].endswith("provision_failed"), out)
        self.assertIn("fork の PR", out)
        self.assertEqual(ports.term.writes, [])

    def test_branch_open_in_the_source_clone_is_branch_busy(self) -> None:
        src = gitx_source(self.cfg)
        self.checkout("feat/1")
        ports = FakePorts([pr(1)], git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertTrue(by_number(out)["#1"].endswith("branch_busy"), out)
        self.assertEqual(ports.term.writes, [])
        self.assertEqual(self.g.branch(src), "feat/1")

    def test_one_launch_failure_does_not_stop_the_other(self) -> None:
        ports = FakePorts([pr(1), pr(2)], herdr=FakeHerdr(fail_run_for={"P0"}, g=self.g), git=self.g)
        rc, out = run_main(["--config", self.cfg], ports)
        self.assertEqual(rc, 0)
        lines = by_number(out)
        self.assertTrue(lines["#1"].endswith("launch_failed"))
        self.assertTrue(lines["#2"].endswith("sent"))
        self.assertIn(("prompt", "P1", "/attention:catchup 2", True), ports.term.writes)


class Issue(unittest.TestCase):
    """--issue N: issue に結んだブランチの場所を開き、1 ターン目の /catchup N まで送って止める。git（tests/fakegit.py）も偽物で回す。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)

    def ports(self, **issue: typing.Unpack[IssueExtra]) -> FakePorts:
        ports = FakePorts([], git=self.g)
        ports.fetch_prs = lambda repo: self.fail("--issue では whose-turn を呼ばない")
        ports.source = gitx_source(self.cfg)
        ports.issues = {12: {"title": "ログインを直す", **issue}}
        return ports

    def line(self, out: str) -> str:
        return next(l for l in out.splitlines() if l.startswith("issue #12 "))

    def test_linked_branch_is_opened_and_only_the_first_turn_is_sent(self) -> None:
        ports = self.ports(branches=["feat/5", "feat/6"])
        rc, out = run_main(["--config", self.cfg, "--issue", "12"], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.line(out), "issue #12 ログインを直す  feat/5  a1  sent")
        self.assertEqual([w for w in ports.term.writes if w[0] == "prompt"], [("prompt", "P0", "/attention:catchup 12", False)])
        self.assertIn("ほかにも有る（使ったのは feat/5）: feat/6", out)
        self.assertEqual(ports.gh.developed, [])
        self.assertIsNone(ports.saved_cost)   # 待たずに送った件では 1 件あたりの使用率を測らない

    def test_without_a_linked_branch_one_is_made_from_the_default_branch_and_read_back(self) -> None:
        ports = self.ports()
        rc, out = run_main(["--config", self.cfg, "--issue", "12"], ports)
        self.assertEqual(ports.gh.developed, [("o/r", 12, "main")])
        self.assertEqual(self.line(out), "issue #12 ログインを直す  12-fix  a1  sent")
        self.assertIn(("create_worktree", "12-fix", "r/12-fix"), ports.term.writes)

    def test_branch_replaced_by_its_pr_is_found_through_the_pr(self) -> None:
        # issue に結んだブランチから PR を作ると、GitHub はブランチの結びつきを PR に置き換える。ブランチを作り直さず、PR のブランチを使う
        ports = self.ports(prs=[3])
        rc, out = run_main(["--config", self.cfg, "--issue", "12"], ports)
        self.assertEqual(ports.gh.developed, [])
        self.assertEqual(self.line(out), "issue #12 ログインを直す  feat/3  a1  sent")

    def test_dry_run_makes_no_branch(self) -> None:
        ports = self.ports()
        rc, out = run_main(["--config", self.cfg, "--issue", "12", "--dry-run"], ports)
        self.assertEqual(ports.gh.developed, [])
        self.assertEqual(ports.term.writes, [])
        self.assertEqual(self.line(out), "issue #12 ログインを直す  -  a1  create")
        self.assertIn("gh issue develop", out)

    def test_closed_issue_gets_no_branch_and_stops(self) -> None:
        ports = self.ports(state="CLOSED")
        rc, out = run_main(["--config", self.cfg, "--issue", "12"], ports)
        self.assertEqual(rc, 0)
        self.assertEqual(self.line(out), "issue #12 ログインを直す  -  -  issue_closed")
        self.assertEqual(ports.gh.developed, [])
        self.assertEqual(ports.term.writes, [])

    def test_issue_and_pr_together_stop(self) -> None:
        rc, out = run_main(["--config", self.cfg, "--issue", "12", "--pr", "1"], self.ports())
        self.assertEqual(rc, 2)
        self.assertIn("--issue と --pr は一緒に使えない", out)

    def test_open_only_opens_the_issue_place_and_sends_nothing(self) -> None:
        # タスク 4f95ed。作業場と会話を開くだけで、/catchup も打たない（持ち主が会話で手で打つ）
        ports = self.ports(branches=["feat/5"])
        rc, out = run_main(["--config", self.cfg, "--issue", "12", "--open-only"], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.line(out), "issue #12 ログインを直す  feat/5  a1  opened")
        self.assertEqual(bg_starts(ports), [("P0", "#12")])
        self.assertEqual([w for w in ports.term.writes if w[0] == "prompt"], [])
        self.assertNotIn(report.SKIPPED, out)

    def test_issue_does_not_tidy(self) -> None:
        ports = self.ports(branches=["feat/5"])
        ports.pr_for_branch = lambda repo, branch: self.fail("--issue では片付けない")
        rc, out = run_main(["--config", self.cfg, "--issue", "12"], ports)
        self.assertEqual(rc, 0, out)



if __name__ == "__main__":
    unittest.main()
