"""provision ノード: ブランチごとの作業場（元の clone の git worktree と herdr の作業場）を、無ければ作り、有れば使い直す（設計書のセクション 3）。

git は本物を使う。一時のフォルダに、GitHub に見立てた裸のリポジトリ `<tmp>/o/r.git` と、それを origin にした元の clone を作る。
herdr だけ偽物にする。偽物の worktree の口は、本物の `git worktree` で作り・並べ・消し、herdr アダプタと同じ形（場所の言葉）で返す
（herdr アダプタが herdr の実物の JSON をその形に読むことは、test_ports の試験が実物の写しで縛る）。
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import typing
import unittest

from . import DISPATCH  # noqa: F401
from . import schemacheck
import gitattrs
import gitx
from config import Repo
from nodes import provision
from .gitworld import WorktreeHerdr, _same, advance, git, make_world
from .portstubs import GhStub
from .typed import given, place

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from depttypes import BranchRow, PlaceRow
    from kit.cmdrun import Runner


class Prepare(unittest.TestCase):
    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.repo = Repo("o/r", "second", self.src, ("frontend/.env.local", "deploy/missing.yaml"))
        self.row: PlaceRow = {"number": 7, "head": "feat/7", "fork": False}

    def test_label_starts_with_the_repo_name(self) -> None:
        # herdr は数字で始まる表示名を受け付けなかった、という報告がある（設計書のセクション 3）。issue の番号で始まるブランチでも数字で始めない
        self.assertEqual(provision.label(self.repo, "12-fix-login"), "r/12-fix-login")

    def test_creates_a_worktree_of_the_branch_copies_files_and_opens_it(self) -> None:
        h = WorktreeHerdr(self.root)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertTrue(got["created"])
        path = got["path"]
        self.assertEqual(gitx.branch(given(path)), "feat/7")
        self.assertEqual(gitx.origin_repo(given(path)), "o/r")
        self.assertEqual((pathlib.Path(given(path)) / "frontend" / ".env.local").read_text(), "SECRET=1\n")
        self.assertEqual(h.writes, [("create_worktree", "feat/7", "r/feat/7")])
        self.assertEqual(got["pane"], "P0")
        self.assertIn("deploy/missing.yaml", given(got["detail"]))
        self.assertEqual(gitx.branch(self.src), "main")  # 元の clone のブランチは替えない

    def test_copy_from_takes_files_from_that_folder_not_the_source(self) -> None:
        keep = pathlib.Path(self.root).parent / "keep"
        (keep / "frontend").mkdir(parents=True)
        (keep / "frontend" / ".env.local").write_text("KEPT=1\n")
        repo = self.repo._replace(copy_from=str(keep))
        got = provision.prepare(self.row, repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual((pathlib.Path(given(got["path"])) / "frontend" / ".env.local").read_text(), "KEPT=1\n")

    def test_second_time_reuses_the_place_and_its_open_workspace(self) -> None:
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual((got["status"], got["created"], got["path"], got["pane"]), ("ready", False, first["path"], "P0"))
        self.assertEqual([w[0] for w in h.writes], ["create_worktree", "open_worktree"])

    def test_closed_workspace_is_opened_again_on_the_same_place(self) -> None:
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        h.close_workspace(given(first["workspace"]))
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual((got["status"], got["created"], got["path"]), ("ready", False, first["path"]))
        self.assertNotEqual(got["pane"], first["pane"])

    def test_the_place_is_found_by_branch_not_by_folder_name(self) -> None:
        # 置き場は herdr の既定に任せ、こちらは名前で探さない。持ち主が別の場所に作った worktree でも、そのブランチの場所として使う
        elsewhere = str(pathlib.Path(self.root).parent / "hand-made")
        git("-C", self.src, "worktree", "add", "-q", "-b", "feat/7", elsewhere, "origin/feat/7")
        got = provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual((got["status"], got["created"]), ("ready", False))
        self.assertTrue(_same(got["path"], elsewhere))

    def test_reused_place_is_fast_forwarded_to_origin(self) -> None:
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        theirs = advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(given(first["path"])), theirs)

    def test_existing_local_branch_behind_origin_is_fast_forwarded_when_created(self) -> None:
        # 前の片付けで場所は消えたがローカルのブランチが残っている形。herdr はローカルのブランチを開くので、その後で origin に揃える
        git("-C", self.src, "branch", "-q", "feat/7", "origin/feat/7")
        theirs = advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(given(got["path"])), theirs)

    def test_local_only_commits_are_not_moved_and_are_noted(self) -> None:
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        git("-C", given(first["path"]), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "mine")
        mine = gitx.head_sha(given(first["path"]))
        advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(given(first["path"])), mine)
        self.assertIn("ローカルにしか無い commit", given(got["detail"]))

    def test_force_pushed_branch_is_reset_only_when_head_is_what_was_sent(self) -> None:
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        old = gitx.head_sha(given(first["path"]))
        rewritten = git("-C", self.src, "-c", "user.name=o", "-c", "user.email=o@o", "commit-tree", f"{old}^{{tree}}",
                        "-m", "rewritten")
        git("-C", self.src, "push", "-q", "--force", "origin", f"{rewritten}:refs/heads/feat/7")
        got = provision.prepare({**self.row, "sent_head": "f" * 40}, self.repo, h, gitx)   # 送った時の head と違う
        self.assertEqual(gitx.head_sha(given(first["path"])), old)
        self.assertIn("ローカルにしか無い commit", given(got["detail"]))
        pathlib.Path(given(first["path"]), "draft.py").write_text("x\n")                         # 場所がきれいでない
        provision.prepare({**self.row, "sent_head": old}, self.repo, h, gitx)
        self.assertEqual(gitx.head_sha(given(first["path"])), old)
        os.remove(os.path.join(given(first["path"]), "draft.py"))
        got = provision.prepare({**self.row, "sent_head": old}, self.repo, h, gitx)
        self.assertEqual(gitx.head_sha(given(first["path"])), rewritten)
        self.assertIn("force-push", given(got["detail"]))

    def test_branch_open_in_the_source_clone_is_branch_busy(self) -> None:
        git("-C", self.src, "checkout", "-q", "-b", "feat/7", "origin/feat/7")
        h = WorktreeHerdr(self.root)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "branch_busy")
        self.assertEqual(h.writes, [])
        self.assertEqual(gitx.branch(self.src), "feat/7")

    def test_fork_pr_is_not_provisioned(self) -> None:
        h = WorktreeHerdr(self.root)
        got = provision.prepare({**self.row, "fork": True}, self.repo, h, gitx)
        self.assertEqual(got["status"], "provision_failed")
        self.assertIn("fork", given(got["detail"]))
        self.assertEqual(h.writes, [])

    def test_branch_missing_on_origin_is_provision_failed(self) -> None:
        got = provision.prepare({"number": 7, "head": "nowhere", "fork": False}, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "provision_failed")
        self.assertIn("fetch", given(got["detail"]))

    def test_output_matches_schema(self) -> None:
        out = {"schema": 1, "provision": provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)}
        self.assertEqual(schemacheck.check(out, schemacheck.schema("provision")), [])


def merge_of(src: str, branch: str) -> str | None:
    """ローカルのブランチの upstream（git の設定 branch.<名前>.merge）。無ければ None。"""
    p = subprocess.run(["git", "-C", src, "config", "--get", f"branch.{branch}.merge"], capture_output=True, text=True,
                       encoding="utf-8")
    return p.stdout.strip() if p.returncode == 0 else None


class Upstream(unittest.TestCase):
    """部署の作業場のブランチが upstream に origin/main を持たない（タスク 83ef4d）。本物の git の branch.autoSetupMerge の既定（true）は、
    origin/main を元に作ったブランチの upstream を origin/main にする。引数なしの git push がメインブランチに入らないよう、場所を用意するときに外す。"""

    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.repo = Repo("o/r", "second", self.src, ())

    def test_new_task_branch_made_from_the_default_branch_has_no_upstream(self) -> None:
        got = provision.prepare_task({"head": "task/new", "label": "x"}, self.repo, "main", WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertIsNone(merge_of(self.src, "task/new"))

    def test_other_places_lose_a_stray_upstream_when_another_place_is_prepared(self) -> None:
        h = WorktreeHerdr(self.root)
        # 直す前の部署の形（herdr が origin/main を元に作り、git の既定で upstream が付いた）。--track で、試験を回す機械の git の設定によらず付ける
        git("-C", self.src, "worktree", "add", "-q", "--track", "-b", "work/old", str(pathlib.Path(self.root) / "old"), "origin/main")
        self.assertEqual(merge_of(self.src, "work/old"), "refs/heads/main")
        got = provision.prepare({"number": 7, "head": "feat/7", "fork": False}, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertIsNone(merge_of(self.src, "work/old"))

    def test_drop_stray_upstreams_returns_what_it_dropped_and_skips_unknown_branches(self) -> None:
        git("-C", self.src, "branch", "--track", "work/a", "origin/main")
        git("-C", self.src, "branch", "--no-track", "work/b", "origin/main")
        git("-C", self.src, "branch", "--track", "feat/2", "origin/feat/2")   # 同じ名前のブランチを指す upstream（PR の場所の形）は残す
        got = gitx.drop_stray_upstreams(self.src, ["work/a", "work/b", "feat/2", "nowhere", None, "work/a"])
        self.assertEqual(got, [("work/a", "refs/heads/main")])
        self.assertIsNone(merge_of(self.src, "work/a"))
        self.assertEqual(merge_of(self.src, "feat/2"), "refs/heads/feat/2")


if typing.TYPE_CHECKING:
    class _IssueRow(BranchRow):
        kind: str


class Would(unittest.TestCase):
    def test_dry_run_says_create_reuse_or_branch_busy(self) -> None:
        places = [place("/s", "main", linked=False), place("/w/feat-8", "feat/8")]
        self.assertEqual(provision.would({"head": "feat/7", "fork": False}, places), "create")
        self.assertEqual(provision.would({"head": "feat/8", "fork": False}, places), "reuse")
        self.assertEqual(provision.would({"head": "main", "fork": False}, places), "branch_busy")
        self.assertEqual(provision.would({"head": "feat/8", "fork": True}, places), "provision_failed")
        issue: _IssueRow = {"head": None, "fork": False, "kind": "issue"}
        self.assertEqual(provision.would(issue, places), "create")


class LinkBranch(unittest.TestCase):
    def test_links_then_reads_the_branches_back(self) -> None:
        calls: list[tuple[object, ...]] = []

        class Gh(GhStub):
            def issue_develop(self, repo: str, number: int, base: str, *, env: Mapping[str, str] | None = None) -> None:
                calls.append(("develop", repo, number, base, env))

            def issue_branches(self, repo: str, number: int, *, env: Mapping[str, str] | None = None) -> list[str]:
                calls.append(("list", repo, number, env))
                return ["12-fix-login"]

        got = provision.link_branch(Repo("o/r", "s", "/s"), 12, "main", Gh(), {"GH_TOKEN": "t"})
        self.assertEqual(got, ["12-fix-login"])
        self.assertEqual(calls, [("develop", "o/r", 12, "main", {"GH_TOKEN": "t"}), ("list", "o/r", 12, {"GH_TOKEN": "t"})])


class ConfigLock(unittest.TestCase):
    """部署の属性を書く git config が、ほかの処理の鍵（config.worktree.lock）で断ったら打ち直す（2026-10-20、部署を立てた直後に会話の
    フックの書き込みとぶつかり、company.session が書かれなかった）。"""

    def runner(self, fails: int, code: int = 255, err: str = "error: could not lock config file x/config.worktree: File exists") -> tuple[Runner, list[Sequence[str]]]:
        calls: list[Sequence[str]] = []

        def run(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            bad = len(calls) <= fails
            return subprocess.CompletedProcess(argv, code if bad else 0, "", err if bad else "")
        return run, calls

    def test_a_locked_config_is_written_again(self) -> None:
        run, calls = self.runner(3)
        real = gitattrs.CONFIG_PAUSE
        gitattrs.CONFIG_PAUSE = 0
        self.addCleanup(setattr, gitattrs, "CONFIG_PAUSE", real)
        gitx.set_worktree_attr("/w", "session", "s", runner=run)
        self.assertEqual(len(calls), 4)

    def test_other_errors_and_a_lock_that_stays_are_errors(self) -> None:
        real = gitattrs.CONFIG_PAUSE
        gitattrs.CONFIG_PAUSE = 0
        self.addCleanup(setattr, gitattrs, "CONFIG_PAUSE", real)
        run, calls = self.runner(1, err="error: invalid key")
        with self.assertRaises(gitx.GitError):
            gitx.set_worktree_attr("/w", "session", "s", runner=run)
        self.assertEqual(len(calls), 1)
        run, calls = self.runner(99)
        with self.assertRaises(gitx.GitError):
            gitx.unset_worktree_attr("/w", "session", runner=run)
        self.assertEqual(len(calls), gitx.CONFIG_TRIES)


if __name__ == "__main__":
    unittest.main()
