"""人にレビューを頼む前の見直し（deep-review）の記録を探す部品（selfreview.py）と、arsenal の実行の記録への口（arsenalx.py）の仕様。

find の仕様は本物の git の場所で確かめる（祖先かどうか・分かれ目・patch-id は git の振る舞いそのもの）。arsenal は起動せず、実行の
記録の並び（Archon の `workflow runs --json` の runs の形）を渡す。
"""

import json
import os
import types

from . import DISPATCH  # noqa: F401
import arsenalx
import selfreview

from . import write
from .land_cases import LandCase, World, commit, git


def record(commit_, run="r", workflow="deep-review", status="completed"):
    return {"id": run, "workflow_name": workflow, "status": status,
            "checkout_baseline": {"kind": "git", "commit": commit_, "worktree": {"status": "clean"}}}


class Find(LandCase):
    def branch(self):
        """メインブランチ m0 から、部署のブランチに c1・c2・c3 を積んだ場所。(World, [m0, c1, c2, c3])。"""
        w = World(self.tmp)
        m0 = git("-C", w.dept, "rev-parse", "HEAD")
        line = [m0]
        for i in (1, 2, 3):
            write(os.path.join(w.dept, f"f{i}.txt"), f"{i}\n")
            line.append(commit(w.dept, f"c{i}"))
        return w, line

    def find(self, w, records):
        return selfreview.find(w.dept, "origin/main", git("-C", w.dept, "rev-parse", "HEAD"), records)

    def test_a_review_of_the_head_passes_with_nothing_after(self):
        w, (_, _, _, c3) = self.branch()
        self.assertEqual(self.find(w, [record(c3, "r3")]), {"run": "r3", "reviewed": c3, "after": []})

    def test_a_review_of_an_earlier_commit_passes_and_lists_the_commits_after_it(self):
        w, (_, _, c2, c3) = self.branch()
        got = self.find(w, [record(c2, "r2")])
        self.assertEqual((got["run"], got["reviewed"]), ("r2", c2))
        self.assertEqual([x.split(" ", 1)[1] for x in got["after"]], ["c3"])
        self.assertTrue(got["after"][0].startswith(c3[:7]))

    def test_the_review_closest_to_the_head_wins_whatever_the_order(self):
        w, (_, c1, _, c3) = self.branch()
        for order in ([record(c1, "r1"), record(c3, "r3")], [record(c3, "r3"), record(c1, "r1")]):
            with self.subTest(first=order[0]["id"]):
                self.assertEqual(self.find(w, order)["run"], "r3")

    def test_runs_that_did_not_review_this_change_do_not_count(self):
        w, (m0, c1, _, _) = self.branch()
        other = "f" * 40
        cases = {
            "メインブランチの commit を見た": [record(m0)],
            "ほかのワークフロー": [record(c1, workflow="find-removable")],
            "終わっていない": [record(c1, status="failed")],
            "この clone に無い commit": [record(other)],
            "見た commit が無い": [{"id": "r", "workflow_name": "deep-review", "status": "completed"}],
            "ファイルを丸ごと見た（--input paths=）": [dict(record(c1), metadata={"inputs": {"paths": "docs"}})],
        }
        for why, records in cases.items():
            with self.subTest(why):
                self.assertIsNone(self.find(w, records))

    def test_a_review_of_a_commit_off_the_branch_does_not_count(self):
        w, (_, c1, _, _) = self.branch()
        git("-C", w.dept, "reset", "-q", "--hard", c1)
        write(os.path.join(w.dept, "g.txt"), "g\n")
        off = commit(w.dept, "別の道")
        git("-C", w.dept, "reset", "-q", "--hard", "HEAD~1")
        write(os.path.join(w.dept, "h.txt"), "h\n")
        commit(w.dept, "今の道")
        self.assertIsNone(self.find(w, [record(off)]))

    def test_a_rebased_branch_keeps_the_review_while_the_change_is_the_same(self):
        w, (_, _, _, c3) = self.branch()
        write(os.path.join(w.source, "other.txt"), "o\n")
        commit(w.source, "ほかの部署")
        git("-C", w.source, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "rebase", "-q", "origin/main")
        self.assertEqual(self.find(w, [record(c3, "r3")]), {"run": "r3", "reviewed": c3, "after": []})
        write(os.path.join(w.dept, "f3.txt"), "変えた\n")
        git("-C", w.dept, "commit", "-q", "--amend", "--all", "--no-edit")
        self.assertIsNone(self.find(w, [record(c3, "r3")]), "リベースの時に中身を変えたのに、前の見直しで通した")


class Check(LandCase):
    def test_check_says_why_when_nothing_covers_the_head_or_arsenal_cannot_be_read(self):
        w = World(self.tmp)
        head = git("-C", w.dept, "rev-parse", "HEAD")

        def broken(path, folder):
            raise arsenalx.ArsenalError("arsenal の実行の一覧を読めない")

        for runs, said in ((lambda path, folder: [], "実行が arsenal の記録に無い"), (broken, "一覧を読めない")):
            with self.subTest(said=said), self.assertRaises(selfreview.Missing) as e:
                selfreview.check(w.dept, "origin/main", head, "/no/folder", runs=runs)
            self.assertIn(said, str(e.exception))

    def test_the_texts_name_the_run_the_commits_after_it_and_the_cost(self):
        line = selfreview.found_text({"run": "r9", "reviewed": "a" * 40, "after": ["bbbbbbb 直した"]}, "b" * 40)
        self.assertIn("r9", line)
        self.assertIn("a" * 12, line)
        self.assertIn("1 件: bbbbbbb 直した", line)
        said = "\n".join(selfreview.missing_text("無い"))
        self.assertIn("無い", said)
        self.assertIn("arsenal:deep-review", said)
        self.assertIn("30 ドル", said)


class Arsenal(LandCase):
    def folder(self, launchers=({"program": "bun", "script": "engine/launch/arsenal.ts"},)):
        """設定のフォルダ（入れた物の控えが arsenal の置き場を指す）と、その置き場。"""
        folder, root = os.path.join(self.tmp, "conf"), os.path.join(self.tmp, "cache", "arsenal", "v1")
        write(os.path.join(root, ".claude-plugin", "plugin.json"), json.dumps({"name": "arsenal", "metadata": {"launchers": list(launchers)}}))
        write(os.path.join(folder, "plugins", "installed_plugins.json"),
              json.dumps({"plugins": {"arsenal@m": [{"scope": "user", "installPath": root}]}}))
        return folder, root

    def test_the_launcher_is_the_one_arsenal_declares(self):
        folder, root = self.folder()
        self.assertEqual(arsenalx.launcher(folder), ["bun", os.path.join(root, "engine/launch/arsenal.ts")])

    def test_no_arsenal_or_no_declaration_is_an_error_that_says_how_to_install(self):
        for folder in (os.path.join(self.tmp, "none"), self.folder(launchers=())[0]):
            with self.subTest(folder=folder), self.assertRaises(arsenalx.ArsenalError) as e:
                arsenalx.launcher(folder)
            self.assertIn("arsenal", str(e.exception))

    def test_completed_runs_are_read_in_the_place_and_failures_are_errors(self):
        folder, root = self.folder()
        seen = []

        def run(argv, cwd=None, **kw):
            seen.append((argv, cwd))
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"runs": [record("c" * 40), "x"]}), stderr="")

        self.assertEqual(arsenalx.completed_runs("/w/a", folder, run), [record("c" * 40)])
        [(argv, cwd)] = seen
        self.assertEqual(cwd, "/w/a")   # プロジェクトは打った場所で決まる
        self.assertEqual(argv[:4], ["bun", os.path.join(root, "engine/launch/arsenal.ts"), "workflow", "runs"])
        self.assertIn("--json", argv)
        for p in (types.SimpleNamespace(returncode=1, stdout="", stderr="no project"),
                  types.SimpleNamespace(returncode=0, stdout="not json", stderr="")):
            with self.subTest(p=p), self.assertRaises(arsenalx.ArsenalError):
                arsenalx.completed_runs("/w/a", folder, lambda argv, p=p, **kw: p)

        def absent(argv, **kw):
            raise FileNotFoundError(argv[0])

        with self.assertRaises(arsenalx.ArsenalError):
            arsenalx.completed_runs("/w/a", folder, absent)
