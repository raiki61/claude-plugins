"""部署が PR を人に渡す gh のコマンドを、先頭につながる deep-review の実行が無ければ止める、ツールを使う前のフック（selfreview_hook.py）。"""

import io
import json
import pathlib
import unittest
from unittest import mock

from . import DISPATCH
import ghx
import gitx
import selfreview
import selfreview_hook

HEAD = "a" * 40


class Handed(unittest.TestCase):
    def kinds(self, command):
        return [(c["kind"], c["target"]) for c in selfreview_hook.handed(command)]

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
        [call] = selfreview_hook.handed("gh pr create -B release/1 -H feat/b --fill")
        self.assertEqual((call["base"], call["head"]), ("release/1", "feat/b"))


class FakeGit:
    GitError = gitx.GitError

    def __init__(self, role="作業", local=(HEAD,)):
        self.role, self.local = role, set(local)

    def worktree_attrs(self, place):
        return {"role": self.role} if self.role else {}

    def toplevel(self, place):
        return place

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


class Ports:
    def __init__(self, missing=None):
        self.missing, self.asked = missing, []

    def self_review(self, place, base, head):
        self.asked.append((place, base, head))
        if self.missing:
            raise selfreview.Missing(self.missing)
        return {"run": "r", "reviewed": head, "after": []}


class Verdict(unittest.TestCase):
    def verdict(self, command, ports=None, g=None, gh=None):
        payload = {"cwd": "/w/a", "tool_input": {"command": command}}
        return selfreview_hook.verdict(payload, ports or Ports(), g or FakeGit(), gh or FakeGh())

    def test_a_pull_request_whose_head_was_reviewed_passes(self):
        ports, gh = Ports(), FakeGh()
        self.assertIsNone(self.verdict("gh pr ready 12", ports, gh=gh))
        self.assertEqual(gh.asked, [("o/r", "12")])
        self.assertEqual(ports.asked, [("/w/a", "origin/main", HEAD)])

    def test_the_current_branch_is_the_pull_request_when_none_is_named(self):
        gh = FakeGh()
        self.verdict("gh pr ready", gh=gh)
        self.assertEqual(gh.asked, [("o/r", "feat/a")])

    def test_create_reviews_the_local_head_against_its_base(self):
        ports, gh = Ports(), FakeGh()
        self.assertIsNone(self.verdict("gh pr create -B release/1 --fill", ports, gh=gh))
        self.assertEqual(gh.asked, [])
        self.assertEqual(ports.asked, [("/w/a", "origin/release/1", HEAD)])

    def test_create_with_a_head_reviews_that_branch_not_the_workspace(self):
        ports = Ports()
        self.assertIn("読めない", self.verdict("gh pr create -H feat/b --fill", ports))   # この clone に無いブランチ
        self.assertEqual(ports.asked, [])

    def test_no_review_or_no_way_to_tell_stops_with_how_and_the_cost(self):
        cases = {
            "実行が無い": dict(ports=Ports(missing="実行が無い")),
            "読めない": dict(gh=FakeGh(tip=None)),
            "この clone に無い": dict(gh=FakeGh(tip=("b" * 40, "main"))),
        }
        for said, kw in cases.items():
            with self.subTest(said):
                why = self.verdict("gh pr ready 12", **kw)
                self.assertIn(said, why)
                self.assertIn("arsenal:deep-review", why)
                self.assertIn(selfreview.COST, why)

    def test_places_without_a_role_and_other_commands_are_left_alone(self):
        ports = Ports(missing="実行が無い")
        self.assertIsNone(self.verdict("gh pr ready 12", ports, g=FakeGit(role=None)))
        self.assertIsNone(self.verdict("gh pr view 12", ports))
        self.assertEqual(ports.asked, [])

    def test_the_hook_answers_deny_with_the_reason_and_never_breaks_the_conversation(self):
        out = io.StringIO()
        with mock.patch.object(selfreview_hook, "verdict", lambda payload: "止めた訳"), \
                mock.patch("sys.stdout", out):
            self.assertEqual(selfreview_hook.main(io.StringIO("{}")), 0)
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual((got["permissionDecision"], got["permissionDecisionReason"]), ("deny", "止めた訳"))

        def broken(payload):
            raise RuntimeError("壊れた")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(selfreview_hook, "verdict", broken), mock.patch("sys.stdout", out), \
                mock.patch("sys.stderr", err):
            self.assertEqual(selfreview_hook.main(io.StringIO("{}")), 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("壊れた", err.getvalue())

    def test_plugin_declares_the_hook_only_for_gh_pull_request_and_api_commands(self):
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        got = [h for grp in hooks["PreToolUse"] if grp.get("matcher") == "Bash" for h in grp["hooks"]
               if "selfreview_hook.py" in h["command"]]
        self.assertEqual(sorted(h["if"] for h in got), ["Bash(gh api *)", "Bash(gh pr *)"])
        self.assertTrue((pathlib.Path(DISPATCH) / "selfreview_hook.py").is_file())


if __name__ == "__main__":
    unittest.main()
