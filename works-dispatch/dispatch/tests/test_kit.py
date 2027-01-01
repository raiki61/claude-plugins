"""使い回せる部品（kit/）の仕様。ファイルのロックと JSON Lines の読みは test_silent.py の FileX が見る。"""

import contextlib
import io
import os
import subprocess
import sys
import time
import typing
import unittest
from unittest import mock

from kit import cmdrun, filex, outcome, procx, timex, winproc
from . import scratch


class Files(unittest.TestCase):
    def setUp(self) -> None:
        self.path = os.path.join(scratch(), "a.json")

    def write(self, text: str) -> None:
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_what_write_json_writes_read_dict_reads(self) -> None:
        value = {"名前": "部署", "n": [1, None]}
        for form in ({}, {"indent": 1, "sort_keys": True}):
            filex.write_json(self.path, value, **form)
            self.assertEqual(filex.read_dict(self.path), value)
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("部署", f.read())   # 人が開いて読める字のまま書く

    def test_stream_dict_tells_empty_from_unreadable(self) -> None:
        got = [filex.stream_dict(io.StringIO(text)) for text in ("", "null", '{"a": 1}', "{", "[1]")]
        self.assertEqual(got, [{}, {}, {"a": 1}, None, None])

    def test_tail_is_the_end_of_the_file(self) -> None:
        self.write("0123456789")
        self.assertEqual((filex.tail(self.path, 3), filex.tail(self.path, 99)), (b"789", b"0123456789"))
        with self.assertRaises(OSError):
            filex.tail(self.path + ".none", 3)

    def test_read_rows_skips_an_unreadable_line_and_says_so(self) -> None:
        self.write('{"a": 1}\nこわれた行\n{"b": 2}\n')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(filex.read_rows(self.path), [{"a": 1}, {"b": 2}])
        self.assertIn(self.path, err.getvalue())

    def test_rmtree_waits_out_a_file_in_use_and_tells_when_it_stays(self) -> None:
        unlink, refusals = os.unlink, 0

        def in_use(path: str, *a: int, **kw: int) -> None:   # Windows と同じく、ほかの処理が開いているファイルは消せない
            nonlocal refusals
            if refusals:
                refusals -= 1
                raise PermissionError(13, "The process cannot access the file", path)
            return unlink(path, *a, **kw)
        self.write("x")
        folder = os.path.dirname(self.path)
        with mock.patch.object(os, "unlink", in_use), mock.patch.object(os, "name", "nt"):
            refusals = 10 ** 6
            waits: list[float] = []
            self.assertFalse(filex.rmtree(folder, pause=waits.append))
            self.assertAlmostEqual(sum(waits), filex.REMOVE_WAIT)   # 待つ長さには限りが在る
            refusals, waits = 5, []
            self.assertTrue(filex.rmtree(folder, pause=waits.append))
        self.assertTrue(waits)
        self.assertFalse(os.path.exists(folder))

    def test_same_ignores_how_the_path_is_written(self) -> None:
        here = os.path.dirname(self.path)
        self.assertTrue(filex.same(here, os.path.join(here, "x", os.pardir)))
        self.assertFalse(filex.same(here, self.path))


class Processes(unittest.TestCase):
    def test_alive(self) -> None:
        self.assertTrue(procx.alive(os.getpid()))
        for pid in (10 ** 30, None, "12"):
            self.assertFalse(procx.alive(typing.cast("int", pid)), pid)

    def test_a_finished_process_is_not_alive(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        self.assertFalse(procx.alive(child.pid))

    def test_winproc_reads_this_process_and_its_parent_on_windows_and_nothing_elsewhere(self) -> None:
        me, parent = os.getpid(), os.getppid()
        if os.name != "nt":
            self.assertEqual((winproc.table(), winproc.ancestors(me), winproc.started(me), winproc.alive(me)), ({}, [], None, False))
            return
        before = time.time()
        child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            procs = winproc.table()
            self.assertEqual(procs[me].parent, parent)
            self.assertIn(child.pid, procs)
            self.assertEqual(winproc.ancestors(child.pid, procs)[-len(winproc.ancestors(me, procs)):], winproc.ancestors(me, procs))
            born = winproc.started(child.pid)
            assert born is not None
            self.assertAlmostEqual(born, before, delta=60)
            # 親を名乗る番号の処理が子より後に起きていれば、番号を使い回した別の処理なので、たどらない
            self.assertEqual(winproc.ancestors(me, {me: winproc.Proc(child.pid, "x"), child.pid: winproc.Proc(0, "y")}), [me])
        finally:
            child.communicate(b"\n")
        self.assertFalse(winproc.alive(me + 1))   # 4 の倍数でない番号の処理は無い（OpenProcess は切り捨てて me を開く）

    def test_command_text_quotes_each_word_for_a_shell(self) -> None:
        self.assertEqual(procx.command_text(("/usr/bin/python3", "/a b/x.py")), "/usr/bin/python3 '/a b/x.py'")


class Commands(unittest.TestCase):
    def test_a_missing_command_is_named(self) -> None:
        with self.assertRaises(outcome.CommandMissing) as got:
            cmdrun.run(["no-such-command-here", "x"])
        self.assertIn("no-such-command-here", str(got.exception))
        self.assertNotIn("\n", str(got.exception))

    def test_a_failing_command_is_not_a_missing_one(self) -> None:
        self.assertEqual(cmdrun.run([sys.executable, "-c", "raise SystemExit(3)"]).returncode, 3)


class Times(unittest.TestCase):
    def test_utc_and_epoch_are_inverse(self) -> None:
        self.assertEqual(timex.utc(0), "1970-01-01T00:00:00Z")
        self.assertEqual(timex.epoch(timex.utc(1_800_000_000)), 1_800_000_000)

    def test_epoch_reads_offsets_and_refuses_the_rest(self) -> None:
        self.assertEqual(timex.epoch("1970-01-01T09:00:00.500+09:00"), 0.5)
        self.assertEqual([timex.epoch(x) for x in (None, 12, "", "昨日")], [None] * 4)

    def test_when_shows_a_missing_time_as_a_dash(self) -> None:
        self.assertEqual((timex.when(None), timex.when(86400 * 30)), ("-", timex.local(86400 * 30)))


if __name__ == "__main__":
    unittest.main()
