"""部署が deep-review・review-docs を無駄になりやすい形で起動するのを、訳を書かせて止める、ツールを使う前のフック（reviewlaunch_hook.py）と、
ファイルを丸ごと見た実行を見分ける部品（arsenalx.read_change）の仕様。

git は本物の場所で確かめる（祖先・メインブランチの取り直しは git の振る舞いそのもの）。arsenal は起動せず、実行の記録の並び
（Archon の `workflow runs --json` の runs の形）を口の束の偽物から渡す。持ち主への問いは、問いの行を返す偽物を渡す。
"""

import io
import json
import os
import pathlib
import shlex
import unittest
from unittest import mock

from . import DISPATCH
import arsenalx
import gitx
import reviewlaunch_hook as hook
import selfreview

from . import write
from .land_cases import LandCase, World, commit, git

LAUNCH = "bun /p/arsenal/engine/launch/arsenal.ts workflow run deep-review --no-worktree --detach --json"
DOCS = LAUNCH.replace("deep-review", "review-docs")


def record(commit_, run="r", workflow="deep-review", paths=""):
    return {"id": run, "workflow_name": workflow, "status": "completed",
            "metadata": {"inputs": {"paths": paths, "against": ""}},
            "checkout_baseline": {"kind": "git", "commit": commit_, "worktree": {"status": "clean"}}}


def no_questions(place, attrs):
    return [], 0


def open_question(place, attrs):
    return ["- `d1#1`: 案 A と案 B のどちらにするか"], 2


class Launches(unittest.TestCase):
    def test_arsenal_launches_of_the_heavy_reviews_are_read_with_their_place_inputs_and_reason(self):
        cases = {
            LAUNCH: {"workflow": "deep-review", "place": "/w", "from": None, "against": None, "paths": False, "reason": None},
            "cd /x && bun a.ts workflow run review-docs --no-worktree --input purpose=/t/p.md":
                {"workflow": "review-docs", "place": "/x"},
            "bash launch_auth.py run bun /p/arsenal.ts workflow run deep-review --input against=feat/base":
                {"against": "feat/base"},
            "bun a.ts workflow run deep-review --input 'paths=docs README.md'": {"paths": True},
            "bun a.ts workflow run deep-review --input=paths=docs": {"paths": True},
            "bun a.ts workflow run deep-review --input paths=": {"paths": False},
            "WORKS_DISPATCH_REVIEW_REASON='設計を作り直した' bun a.ts workflow run deep-review": {"reason": "設計を作り直した"},
            "env WORKS_DISPATCH_REVIEW_REASON=作り直した bun a.ts workflow run deep-review": {"reason": "作り直した"},
            "WORKS_DISPATCH_REVIEW_REASON='  ' bun a.ts workflow run deep-review": {"reason": None},
            "WORKS_DISPATCH_REVIEW_REASON=x cd /x && bun a.ts workflow run deep-review": {"reason": None},
            "bun a.ts workflow run deep-review --from feat/b": {"from": "feat/b"},
            "bun a.ts workflow run deep-review --no-worktree --from feat/b": {"from": None},
            "archon workflow run deep-review": {"workflow": "deep-review"},
            "bash -c 'cd /y && bun a.ts workflow run deep-review'": {"place": "/y"},
        }
        for command, want in cases.items():
            with self.subTest(command=command):
                [got] = hook.launches(command, "/w")
                self.assertEqual({k: got[k] for k in want}, want)

    def test_other_commands_and_other_workflows_are_not_launches(self):
        for command in ("bun a.ts workflow run find-removable --no-worktree", "bun a.ts workflow wait 1 --json",
                        "bun a.ts workflow result 1", "echo 'workflow run deep-review'",
                        "git commit -m 'workflow run deep-review'", "bun a.ts workflow run 'unclosed",
                        "echo workflow run deep-review", "grep -rn workflow run deep-review"):
            with self.subTest(command=command):
                self.assertEqual(hook.launches(command, "/w"), [])


class ReadChange(unittest.TestCase):
    def test_runs_given_paths_did_not_read_the_change(self):
        self.assertTrue(arsenalx.read_change(record("c")))
        self.assertTrue(arsenalx.read_change({"id": "r"}))
        self.assertFalse(arsenalx.read_change(record("c", paths="docs")))


class Ports:
    def __init__(self, records=(), broken=False):
        self.records, self.broken, self.asked = list(records), broken, []

    def review_runs(self, path):
        self.asked.append(path)
        if self.broken:
            raise arsenalx.ArsenalError("arsenal を読めない")
        return self.records


class NoMainBranch:
    """メインブランチの名前を読めない git（ほかは本物）。"""

    def __getattr__(self, name):
        return getattr(gitx, name)

    def default_branch(self, place):
        raise gitx.GitError("origin/HEAD が無い")


class Verdict(LandCase):
    def branch(self, role="作業"):
        """役の在る部署の作業場に 1 つ commit した場所。(World, その commit)。"""
        w = World(self.tmp)
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        if role:
            gitx.set_worktree_attr(w.dept, "role", role)
        return w, w.work("a.txt", "a\n")

    def verdict(self, w, ports=None, command=LAUNCH, questions=no_questions, cwd=None, g=gitx):
        payload = {"cwd": cwd or w.dept, "tool_input": {"command": command}}
        return hook.verdict(payload, ports or Ports(), g, questions)

    def test_a_first_run_on_a_branch_with_the_main_tip_and_no_open_question_passes(self):
        w, _ = self.branch()
        self.assertIsNone(self.verdict(w))
        self.assertIsNone(self.verdict(w, command=DOCS))

    def test_an_open_owner_question_stops_every_launch_even_on_given_paths(self):
        w, _ = self.branch()
        for command in (LAUNCH, LAUNCH + " --input paths=docs"):
            with self.subTest(command=command):
                why = self.verdict(w, command=command, questions=open_question)
                self.assertIn("持ち主への問い", why)
                self.assertIn("d1#1", why)
                self.assertIn("2 件", why)
                self.assertIn(hook.REASON, why)

    def test_a_branch_without_the_main_tip_stops_until_it_is_merged(self):
        w, _ = self.branch()
        w.move_main()   # 部署の場所の origin/main はまだ古い。フックが origin に問うて気づく
        before = git("-C", w.dept, "rev-parse", "origin/main")
        why = self.verdict(w)
        self.assertIn("origin/main を取り込んでいない", why)
        self.assertIn("git merge origin/main", why)
        self.assertEqual(git("-C", w.dept, "rev-parse", "origin/main"), before, "フックが手元の ref を書いた")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "merge", "-q", "--no-edit", "origin/main")
        self.assertIsNone(self.verdict(w))

    def test_against_names_the_branch_to_contain(self):
        w, _ = self.branch()
        write(os.path.join(w.source, "base.txt"), "b\n")
        commit(w.source, "土台のブランチ")
        git("-C", w.source, "push", "-q", "origin", "HEAD:refs/heads/feat/base")
        why = self.verdict(w, command=LAUNCH + " --input against=feat/base")
        self.assertIn("origin/feat/base を取り込んでいない", why)

    def test_a_run_that_already_covers_the_change_asks_for_a_reason_and_names_the_run(self):
        w, reviewed = self.branch()
        write(os.path.join(w.dept, "b.txt"), "b\n")
        commit(w.dept, "指摘の直し")
        why = self.verdict(w, Ports([record(reviewed, "r1")]))
        for said in ("前の実行が在る", "r1", "指摘の直し", "/code-review", f"git diff {reviewed[:12]}", hook.REASON, selfreview.COST):
            self.assertIn(said, why)
        docs = self.verdict(w, Ports([record(reviewed, "r2", workflow="review-docs")]), command=DOCS)
        self.assertIn("r2", docs)
        self.assertNotIn(selfreview.COST, docs, "review-docs の止める文に deep-review の費用を出した")

    def test_the_same_change_after_a_rebase_still_counts_as_covered(self):
        w, reviewed = self.branch()
        w.move_main()
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "rebase", "-q", "origin/main")
        self.assertIn("前の実行が在る", self.verdict(w, Ports([record(reviewed)])))

    def test_runs_that_do_not_cover_this_change_with_this_workflow_do_not_count(self):
        w, reviewed = self.branch()
        cases = {
            "ほかのワークフロー": [record(reviewed, workflow="review-docs")],
            "ファイルを丸ごと見た実行": [record(reviewed, paths="docs")],
        }
        for why, records in cases.items():
            with self.subTest(why):
                self.assertIsNone(self.verdict(w, Ports(records)))

    def test_from_reviews_the_named_branch_not_the_workspace(self):
        w, reviewed = self.branch()
        git("-C", w.dept, "branch", "feat/b", "origin/main")
        ports = Ports([record(reviewed)])
        self.assertIsNotNone(self.verdict(w, ports))
        self.assertIsNone(self.verdict(w, ports, command=LAUNCH.replace(" --no-worktree", "") + " --from feat/b"))
        self.assertIsNotNone(self.verdict(w, ports, command=LAUNCH + " --from feat/b"), "--no-worktree の実行は HEAD を見る")

    def test_a_reason_lets_it_through_and_a_blank_one_does_not(self):
        w, reviewed = self.branch()
        w.move_main()
        ports = Ports([record(reviewed)])
        self.assertIsNone(self.verdict(w, ports, f"{hook.REASON}='直した 2 件に新しい穴が無いかを見る' {LAUNCH}",
                                       questions=open_question))
        self.assertIsNotNone(self.verdict(w, ports, f"{hook.REASON}='' {LAUNCH}"))

    def test_the_place_is_where_the_command_changes_into(self):
        w, reviewed = self.branch()
        ports = Ports([record(reviewed)])
        self.assertIsNone(self.verdict(w, ports, cwd=w.source), "役の無い元の clone で止めた")
        self.assertIsNotNone(self.verdict(w, ports, f"cd {shlex.quote(str(w.dept))} && {LAUNCH}", cwd=w.source))

    def test_places_without_a_role_are_left_alone(self):
        w, reviewed = self.branch(role=None)
        ports = Ports([record(reviewed)])
        self.assertIsNone(self.verdict(w, ports, questions=open_question))
        self.assertEqual(ports.asked, [])

    def test_what_cannot_be_read_is_not_held_against_the_launch(self):
        w, reviewed = self.branch()
        err = io.StringIO()

        def broken_inbox(place, attrs):
            raise KeyError("受信箱の行が壊れている")

        with mock.patch("sys.stderr", err):
            self.assertIsNone(self.verdict(w, Ports(broken=True)))
            self.assertIsNone(self.verdict(w, Ports([record(reviewed)]), g=NoMainBranch()))
            why = self.verdict(w, Ports([record(reviewed)]), questions=broken_inbox)
        self.assertIn("前の実行が在る", why, "受信箱が読めないことで、ほかの形の確かめを落とした")
        for said in ("arsenal を読めない", "origin/HEAD が無い", "受信箱の行が壊れている"):
            self.assertIn(said, err.getvalue())

    def test_the_hook_answers_deny_and_never_breaks_the_conversation(self):
        out = io.StringIO()
        with mock.patch.object(hook, "verdict", lambda payload: "止めた訳"), mock.patch("sys.stdout", out):
            self.assertEqual(hook.main(io.StringIO("{}")), 0)
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual((got["permissionDecision"], got["permissionDecisionReason"]), ("deny", "止めた訳"))

        def broken(payload):
            raise RuntimeError("壊れた")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(hook, "verdict", broken), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            self.assertEqual(hook.main(io.StringIO("{}")), 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("壊れた", err.getvalue())

    def test_plugin_declares_the_hook_only_for_workflow_runs(self):
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        got = [h for grp in hooks["PreToolUse"] if grp.get("matcher") == "Bash" for h in grp["hooks"]
               if "reviewlaunch_hook.py" in h["command"]]
        self.assertEqual([h["if"] for h in got], ["Bash(* workflow run *)"])


if __name__ == "__main__":
    unittest.main()
