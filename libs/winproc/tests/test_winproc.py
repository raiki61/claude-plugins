"""winproc の約束: Windows では、この処理と子の番号・親・起きた時刻・コマンド行・居るかを読み、親をたどって会話の Claude Code を見つける。
ほかの OS では、どの関数も「何も読めない」と答える。境目（標準ライブラリだけ・3.8 で読める）。"""

from __future__ import annotations

import ast
import os
import pathlib
import subprocess
import sys
import time
import unittest
from unittest import mock

PART = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PART))
import winproc  # noqa: E402

ME = os.getpid()


@unittest.skipUnless(os.name == "nt", "Windows の処理を読む")
class OnWindows(unittest.TestCase):
    def setUp(self) -> None:
        self.before = time.time()
        self.said = "a b\"c 日本語 " + "x" * 9000   # 空白・引用符・日本語・長い行でも、コマンド行は切れずに読める
        self.child = subprocess.Popen([sys.executable, "-c", "input()", self.said], stdin=subprocess.PIPE)
        self.addCleanup(self.child.communicate, b"\n")

    def test_reads_this_process_and_its_child(self) -> None:
        procs = winproc.table()
        self.assertEqual(procs[ME].parent, os.getppid())
        self.assertIn(self.child.pid, procs)
        above = winproc.ancestors(ME, procs)
        self.assertEqual(winproc.ancestors(self.child.pid, procs)[-len(above):], above)
        born = winproc.started(self.child.pid)
        assert born is not None
        self.assertAlmostEqual(born, self.before, delta=60)

    def test_the_command_line_is_read_whole(self) -> None:
        self.assertEqual(winproc.command(self.child.pid), subprocess.list2cmdline([sys.executable, "-c", "input()", self.said]))

    def test_a_process_that_is_not_there_has_nothing_to_read(self) -> None:
        self.assertFalse(winproc.alive(ME + 1))   # 4 の倍数でない番号の処理は無い（OpenProcess は切り捨てて ME を開く）
        self.assertIsNone(winproc.command(0))
        self.assertIsNone(winproc.started(0))

    def test_a_parent_younger_than_its_child_is_another_process(self) -> None:
        # 親を名乗る番号の処理が子より後に起きていれば、番号を使い回した別の処理なので、たどらない
        procs = {ME: winproc.Proc(self.child.pid, "x"), self.child.pid: winproc.Proc(0, "y")}
        self.assertEqual(winproc.ancestors(ME, procs), [ME])


@unittest.skipIf(os.name == "nt", "Windows の外の答え")
class Elsewhere(unittest.TestCase):
    def test_nothing_can_be_read(self) -> None:
        self.assertEqual((winproc.table(), winproc.ancestors(ME), winproc.claude_chain(), winproc.started(ME), winproc.command(ME), winproc.alive(ME)),
                         ({}, [], ([], None), None, None, False))


class ClaudeChain(unittest.TestCase):
    def test_the_talk_is_the_nearest_claude_above_or_the_one_claude_code_names(self) -> None:
        # Bash のツールで打ったコマンドの親の鎖は途中の Git Bash の処理で切れるので、CLAUDE_PID の処理から続ける
        talk = {20: winproc.Proc(10, "Claude.exe"), 10: winproc.Proc(5, "claude.exe"), 5: winproc.Proc(4, "powershell.exe")}   # 10 は daemon
        hook = {**talk, ME: winproc.Proc(31, "python3.exe"), 31: winproc.Proc(20, "bash.exe")}
        tool = {**talk, ME: winproc.Proc(99, "python3.exe")}   # 99 はもう終わっている
        reused = {**tool, 20: winproc.Proc(10, "notepad.exe")}   # 番号を使い回した別の処理
        for procs, told, want in ((hook, "", ([ME, 31, 20, 10, 5], 20)), (tool, "20", ([ME, 20, 10, 5], 20)), (tool, "", ([ME], None)),
                                  (reused, "20", ([ME], None))):
            with self.subTest(told=told), mock.patch.object(winproc, "table", lambda procs=procs: procs), \
                    mock.patch.object(winproc, "started", lambda pid: None), mock.patch.dict(os.environ, {"CLAUDE_PID": told}):
                self.assertEqual(winproc.claude_chain(), want)

    def test_claude_code_is_known_by_its_file_name(self) -> None:
        for name, want in (("claude.exe", True), ("Claude.EXE", True), ("2.1.358", True), ("2.1.358.exe", True), ("bash.exe", False), ("claude-x.exe", False)):
            self.assertEqual(winproc.is_claude(name), want, name)


class Boundary(unittest.TestCase):
    def test_standard_library_only_and_readable_by_3_8(self) -> None:
        tree = ast.parse((PART / "winproc.py").read_text(encoding="utf-8"), feature_version=(3, 8))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(names, {"__future__", "ctypes", "os", "re", "sys", "typing"})


if __name__ == "__main__":
    unittest.main()
