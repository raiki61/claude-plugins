"""部署が PR を人に渡す gh のコマンドの前に、会社の形の pr_check を走らせ、通らなければ止める、ツールを使う前のフック（prcheck_hook.py）。"""

import io
import json
import pathlib
import unittest
from unittest import mock

from . import DISPATCH
import ghx
import gitx
import prcheck_hook

HEAD = "a" * 40
SHAPE = '[land]\nmode = "pr"\npr_check = "見る"\n'


class Handed(unittest.TestCase):
    def kinds(self, command):
        return [(c["kind"], c["target"]) for c in prcheck_hook.handed(command)]

    def test_commands_that_hand_a_pull_request_to_people(self):
        cases = {
            "gh pr ready": [("ready", None)],
            "gh pr ready 12 --repo o/r": [("ready", "12")],
            "gh pr ready https://github.com/o/r/pull/12": [("ready", "https://github.com/o/r/pull/12")],
            "gh pr create --fill": [("create", None)],
            "gh pr edit 12 --add-reviewer alice": [("reviewer", "12")],
            "gh pr edit --add-reviewer=alice": [("reviewer", None)],
            "gh api -X POST repos/o/r/pulls/12/requested_reviewers -f 'reviewers[]=alice'": [("reviewer", "12")],
            "gh api repos/o/r/pulls/12/requested_reviewers -f 'reviewers[]=alice'": [("reviewer", "12")],
            "git push && gh pr ready": [("ready", None)],
            "GH_TOKEN=x gh pr ready 3": [("ready", "3")],
            "git add a\ngh pr create --base main --fill": [("create", None)],
            "env GH_TOKEN=x gh pr ready 3": [("ready", "3")],
            "command gh pr ready 3": [("ready", "3")],
            "time /usr/bin/gh pr ready": [("ready", None)],
            "bash -c 'git push && gh pr ready 3'": [("ready", "3")],
            "gh pr ready feat/x": [("ready", "feat/x")],
            "gh pr ready --repo o/r feat/x": [("ready", "feat/x")],
            "gh pr edit --add-reviewer alice 12": [("reviewer", "12")],
            "gh pr edit feat/x --add-reviewer alice": [("reviewer", "feat/x")],
            "gh pr ready 2>&1": [("ready", None)],
            "gh pr ready >out": [("ready", None)],
            "bash -lc 'gh pr ready 3'": [("ready", "3")],
        }
        for command, want in cases.items():
            with self.subTest(command=command):
                self.assertEqual(self.kinds(command), want)

    def test_commands_that_do_not_hand_it_over(self):
        for command in ("gh pr ready --undo", "gh pr create --draft --fill", "gh pr create -d", "gh pr view 12",
                        "gh pr edit 12 --title x", "gh pr comment 12 -b 'gh pr ready'",
                        "gh api repos/o/r/pulls/12/requested_reviewers",
                        "gh api -X DELETE repos/o/r/pulls/12/requested_reviewers -f 'reviewers[]=a'",
                        "echo gh pr ready", "git commit -m 'gh pr ready'", "gh pr ready 'unclosed"):
            with self.subTest(command=command):
                self.assertEqual(self.kinds(command), [])

    def test_create_carries_its_base_and_head(self):
        [call] = prcheck_hook.handed("gh pr create -B release/1 -H feat/b --fill")
        self.assertEqual((call["base"], call["head"]), ("release/1", "feat/b"))


class FakeGit:
    GitError = gitx.GitError

    def __init__(self, role="作業", local=(HEAD,), shape=SHAPE):
        self.role, self.local, self.shape = role, set(local), shape

    def worktree_attrs(self, place):
        return {"role": self.role} if self.role else {}

    def toplevel(self, place):
        return place

    def common_dir(self, place):
        return "/w/src/.git"

    def origin_head(self, root):
        return "origin/main"

    def file_at(self, root, ref, path):
        """origin の既定のブランチに commit された会社の形。"""
        return self.shape

    def rev(self, place, ref):
        return HEAD if ref == "HEAD" else (ref if ref in self.local else None)

    def default_branch(self, place):
        return "main"

    def origin_repo(self, place):
        return "o/r"

    def branch(self, place):
        return "feat/a"


class FakeGh:
    GhError = ghx.GhError

    def __init__(self, tip=(HEAD, "main")):
        self.tip, self.asked = tip, []

    def pr_tip(self, repo, target):
        self.asked.append((repo, target))
        if self.tip is None:
            raise ghx.GhError("読めない")
        return self.tip


class Checker:
    """会社の形の pr_check を走らせる口（本物は landgate.run_check）。code と said を返し、問われた (コマンド, 場所, 環境変数) を残す。"""

    def __init__(self, code=0, said=""):
        self.code, self.said, self.asked = code, said, []

    def __call__(self, command, place, env):
        self.asked.append((command, place, env))
        return self.code, self.said


def asked(base, head=HEAD):
    return [("見る", "/w/a", {"WORKS_PR_HEAD": head, "WORKS_PR_BASE": base})]


class Verdict(unittest.TestCase):
    def verdict(self, command, checker=None, g=None, gh=None):
        payload = {"cwd": "/w/a", "tool_input": {"command": command}}
        return prcheck_hook.verdict(payload, g or FakeGit(), gh or FakeGh(), checker or Checker())

    def test_a_pull_request_that_passes_the_company_check_goes_on(self):
        checker, gh = Checker(), FakeGh()
        self.assertIsNone(self.verdict("gh pr ready 12", checker, gh=gh))
        self.assertEqual(gh.asked, [("o/r", "12")])
        self.assertEqual(checker.asked, asked("origin/main"))

    def test_the_current_branch_is_the_pull_request_when_none_is_named(self):
        gh = FakeGh()
        self.verdict("gh pr ready", gh=gh)
        self.assertEqual(gh.asked, [("o/r", "feat/a")])

    def test_create_checks_the_local_head_against_its_base(self):
        checker, gh = Checker(), FakeGh()
        self.assertIsNone(self.verdict("gh pr create -B release/1 --fill", checker, gh=gh))
        self.assertEqual(gh.asked, [])
        self.assertEqual(checker.asked, asked("origin/release/1"))

    def test_create_with_a_head_checks_that_branch_not_the_workspace(self):
        checker = Checker()
        self.assertIn("読めない", self.verdict("gh pr create -H feat/b --fill", checker))   # この clone に無いブランチ
        self.assertEqual(checker.asked, [])

    def test_a_check_that_fails_stops_with_what_it_said(self):
        why = self.verdict("gh pr ready 12", Checker(3, "直し方: 見直しをかける\n"))
        self.assertIn("直し方: 見直しをかける", why)
        self.assertIn("終わりの値 3", why)

    def test_a_pull_request_it_cannot_read_stops(self):
        for said, gh in (("読めない", FakeGh(tip=None)), ("この clone に無い", FakeGh(tip=("b" * 40, "main")))):
            with self.subTest(said):
                self.assertIn(said, self.verdict("gh pr ready 12", gh=gh))

    def test_a_company_that_writes_no_check_is_asked_for_nothing(self):
        for shape in ("", '[land]\nmode = "pr"\n'):
            with self.subTest(shape=shape):
                checker, gh = Checker(1), FakeGh(tip=None)
                self.assertIsNone(self.verdict("gh pr ready 12", checker, FakeGit(shape=shape), gh))
                self.assertEqual((checker.asked, gh.asked), ([], []))

    def test_the_role_of_the_place_picks_the_check(self):
        shape = '[land]\nmode = "pr"\n[land.roles.PR]\npr_check = "見る"\n'
        self.assertIsNotNone(self.verdict("gh pr ready 12", Checker(1), FakeGit(role="PR", shape=shape)))
        self.assertIsNone(self.verdict("gh pr ready 12", Checker(1), FakeGit(role="作業", shape=shape)))

    def test_rules_it_cannot_read_stop_instead_of_dropping_the_check(self):
        for shape, key in (('[land]\nmode = "pr"\npr_chek = "見る"\n', "pr_chek"), ("[land\n", "TOML")):
            with self.subTest(shape=shape):
                self.assertIn(key, self.verdict("gh pr ready 12", g=FakeGit(shape=shape)))

    def test_places_without_a_role_and_other_commands_are_left_alone(self):
        checker = Checker(1)
        self.assertIsNone(self.verdict("gh pr ready 12", checker, g=FakeGit(role=None)))
        self.assertIsNone(self.verdict("gh pr view 12", checker))
        self.assertEqual(checker.asked, [])

    def test_the_hook_answers_deny_with_the_reason_and_never_breaks_the_conversation(self):
        out = io.StringIO()
        with mock.patch.object(prcheck_hook, "verdict", lambda payload: "止めた訳"), \
                mock.patch("sys.stdout", out):
            self.assertEqual(prcheck_hook.main(io.StringIO("{}")), 0)
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual((got["permissionDecision"], got["permissionDecisionReason"]), ("deny", "止めた訳"))

        def broken(payload):
            raise RuntimeError("壊れた")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(prcheck_hook, "verdict", broken), mock.patch("sys.stdout", out), \
                mock.patch("sys.stderr", err):
            self.assertEqual(prcheck_hook.main(io.StringIO("{}")), 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("壊れた", err.getvalue())

    def test_plugin_declares_the_hook_only_for_gh_pull_request_and_api_commands(self):
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        got = [h for grp in hooks["PreToolUse"] if grp.get("matcher") == "Bash" for h in grp["hooks"]
               if "prcheck_hook.py" in h["command"]]
        self.assertEqual(sorted(h["if"] for h in got), ["Bash(gh api *)", "Bash(gh pr *)"])
        self.assertTrue((pathlib.Path(DISPATCH) / "prcheck_hook.py").is_file())


if __name__ == "__main__":
    unittest.main()
