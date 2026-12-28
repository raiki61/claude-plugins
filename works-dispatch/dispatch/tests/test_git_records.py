"""ほかの処理が worktree を消している最中でも、git の口（gitx）の手が落ちないこと（gitcore.past_records）。git の断り方そのものを見るので、git は本物。

本物の競争は千回に 1 回も起きないので、git が「在ると見てから開いたら読めない」のと同じ所で落ちる形を置く: 中身が空の commondir を持つ記録。
git を 1 回打つと、その記録が消える（消していた処理が消し終えた）。
"""

from __future__ import annotations

import os
import pathlib
import shutil
import typing
import unittest
from unittest import mock

import gitcore
import gitx
from kit import cmdrun

from .gitworld import git, make_world
from .typed import given

if typing.TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Mapping, Sequence
    from kit.cmdrun import Runner


class Racing:
    """本物の git を打つ runner。読めない記録は、git を gone_after 回打つと消える（None なら消えない）。"""

    def __init__(self, source: str, gone_after: int | None) -> None:
        self.record, self.left = pathlib.Path(source, ".git", "worktrees", "going"), gone_after
        self.ran: list[subprocess.CompletedProcess[str]] = []
        self.record.mkdir(parents=True)
        (self.record / "HEAD").write_text(git("-C", source, "rev-parse", "HEAD") + "\n", encoding="utf-8")
        (self.record / "gitdir").write_text(os.path.join(source, "going", ".git") + "\n", encoding="utf-8")
        (self.record / "commondir").write_text("", encoding="utf-8")

    def __call__(self, argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        self.ran.append(cmdrun.run(argv, env))
        if len(self.ran) == self.left:
            shutil.rmtree(self.record)
        return self.ran[-1]

    def failed(self) -> int:
        """置いた記録が読めずに落ちた回数。"""
        return sum(p.returncode != 0 and self.record.name in p.stderr for p in self.ran)


class WhileAnotherWorktreeGoes(unittest.TestCase):
    def setUp(self) -> None:
        self.src, self.top = make_world()
        for name, value in (("maintenance.auto", "false"), ("gc.auto", "0")):   # fetch のついでの手入れが、置いた記録を先に消さないように
            git("-C", self.src, "config", name, value)
        self.place = os.path.join(self.top, "place")
        self.head = given(gitx.rev(self.src, "HEAD"))

    def add(self, runner: Runner, paths: Sequence[str] = ()) -> None:
        with mock.patch.object(gitcore, "default_runner", runner):
            gitx.add_detached(self.src, self.place, self.head, paths=paths)

    def test_every_command_that_reads_the_records_gets_through(self) -> None:
        def paths(runner: Runner) -> list[str]:
            return [os.path.basename(w["path"]) for w in gitx.listed_worktrees(self.src, runner)]
        git("-C", self.src, "branch", "old")
        steps: list[tuple[str, Callable[[Runner], object], object]] = [
            ("作る", self.add, None),
            ("一覧", paths, ["src", "place"]),
            ("消す", lambda r: gitx.remove_detached(self.src, self.place, r), None),
            ("フォルダを絞って作る", lambda r: self.add(r, paths=["docs"]), None),
            ("force なしで消す", lambda r: gitx.remove_worktree(self.src, self.place, r), None),
            ("取る", lambda r: gitx.fetch(self.src, "main", r), None),
            ("まとめて取る", lambda r: gitx.fetch_heads(self.src, ["feat/1", "feat/2"], r), None),
            ("ブランチを消す", lambda r: gitx.delete_branch(self.src, "old", self.head, r), "deleted"),
        ]
        met = 0
        for name, step, want in steps:
            with self.subTest(name):
                # delete_branch だけは、先頭を読む git（記録を読まない）の後に消すので、2 回目までに消えないようにする
                runner = Racing(self.src, gone_after=2 if want == "deleted" else 1)
                self.assertEqual(step(runner), want)
                met += runner.failed()
        self.assertGreater(met, 0)   # 置いた記録で、git が本当に落ちている
        self.assertEqual([os.path.basename(w["path"]) for w in gitx.listed_worktrees(self.src)], ["src"])

    def test_a_record_that_never_becomes_readable_is_an_error_not_a_hang(self) -> None:
        self.add(cmdrun.run)
        with self.assertRaisesRegex(gitx.GitError, "going"):
            gitx.remove_detached(self.src, self.place, Racing(self.src, gone_after=None))
        self.assertTrue(os.path.isdir(self.place))

    def test_a_branch_is_not_moved_while_it_is_unknown_who_has_it_open(self) -> None:
        git("-C", self.src, "worktree", "add", "-q", "-b", "open", self.place)
        ahead = git("-C", self.src, "-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", "-p", self.head, "-m", "次", "HEAD^{tree}")
        with self.assertRaises(gitx.GitError):
            gitx.advance_branch(self.src, "open", ahead, Racing(self.src, gone_after=None))
        self.assertEqual(gitx.rev(self.src, "open"), self.head)

    def test_a_refusal_about_the_worktree_itself_is_not_tried_again(self) -> None:
        self.add(cmdrun.run)
        pathlib.Path(self.place, ".gitignore").write_text("書きかけ", encoding="utf-8")
        ran: list[Sequence[str]] = []

        def counting(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            ran.append(argv)
            return cmdrun.run(argv, env)
        with self.assertRaises(gitx.GitError):
            gitx.remove_worktree(self.src, self.place, counting)
        self.assertEqual(len(ran), 1)


if __name__ == "__main__":
    unittest.main()
