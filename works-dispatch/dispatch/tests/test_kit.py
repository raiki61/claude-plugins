"""使い回せる部品（kit/）の仕様。ファイルのロックと JSON Lines の読みは test_silent.py の FileX が見る。"""

import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

from kit import filex, procx, timex
from . import scratch


class Files(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(scratch(), "a.json")

    def write(self, text):
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_what_write_json_writes_read_dict_reads(self):
        value = {"名前": "部署", "n": [1, None]}
        for form in ({}, {"indent": 1, "sort_keys": True}):
            filex.write_json(self.path, value, **form)
            self.assertEqual(filex.read_dict(self.path), value)
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("部署", f.read())   # 人が開いて読める字のまま書く

    def test_stream_dict_tells_empty_from_unreadable(self):
        got = [filex.stream_dict(io.StringIO(text)) for text in ("", "null", '{"a": 1}', "{", "[1]")]
        self.assertEqual(got, [{}, {}, {"a": 1}, None, None])

    def test_tail_is_the_end_of_the_file(self):
        self.write("0123456789")
        self.assertEqual((filex.tail(self.path, 3), filex.tail(self.path, 99)), (b"789", b"0123456789"))
        with self.assertRaises(OSError):
            filex.tail(self.path + ".none", 3)

    def test_read_rows_skips_an_unreadable_line_and_says_so(self):
        self.write('{"a": 1}\nこわれた行\n{"b": 2}\n')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(filex.read_rows(self.path), [{"a": 1}, {"b": 2}])
        self.assertIn(self.path, err.getvalue())

    def test_rmtree_waits_out_a_file_in_use_and_tells_when_it_stays(self):
        unlink, refusals = os.unlink, 0

        def in_use(path, *a, **kw):   # Windows と同じく、ほかの処理が開いているファイルは消せない
            nonlocal refusals
            if refusals:
                refusals -= 1
                raise PermissionError(13, "The process cannot access the file", path)
            return unlink(path, *a, **kw)
        self.write("x")
        folder = os.path.dirname(self.path)
        with mock.patch.object(os, "unlink", in_use), mock.patch.object(os, "name", "nt"):
            refusals, waits = 10 ** 6, []
            self.assertFalse(filex.rmtree(folder, pause=waits.append))
            self.assertAlmostEqual(sum(waits), filex.REMOVE_WAIT)   # 待つ長さには限りが在る
            refusals, waits = 5, []
            self.assertTrue(filex.rmtree(folder, pause=waits.append))
        self.assertTrue(waits)
        self.assertFalse(os.path.exists(folder))

    def test_same_ignores_how_the_path_is_written(self):
        here = os.path.dirname(self.path)
        self.assertTrue(filex.same(here, os.path.join(here, "x", os.pardir)))
        self.assertFalse(filex.same(here, self.path))


class Processes(unittest.TestCase):
    def test_alive(self):
        self.assertTrue(procx.alive(os.getpid()))
        self.assertTrue(procx.alive(10 ** 30, posix=False))   # 確かめられない OS では居るとみなす
        for pid in (10 ** 30, None, "12"):
            self.assertFalse(procx.alive(pid, posix=True), pid)

    @unittest.skipIf(os.name == "nt", "Windows では処理が居るかを確かめない")
    def test_a_finished_process_is_not_alive(self):
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        self.assertFalse(procx.alive(child.pid))

    def test_command_text_quotes_each_word_for_a_shell(self):
        self.assertEqual(procx.command_text(("/usr/bin/python3", "/a b/x.py")), "/usr/bin/python3 '/a b/x.py'")


class Times(unittest.TestCase):
    def test_utc_and_epoch_are_inverse(self):
        self.assertEqual(timex.utc(0), "1970-01-01T00:00:00Z")
        self.assertEqual(timex.epoch(timex.utc(1_800_000_000)), 1_800_000_000)

    def test_epoch_reads_offsets_and_refuses_the_rest(self):
        self.assertEqual(timex.epoch("1970-01-01T09:00:00.500+09:00"), 0.5)
        self.assertEqual([timex.epoch(x) for x in (None, 12, "", "昨日")], [None] * 4)

    def test_when_shows_a_missing_time_as_a_dash(self):
        self.assertEqual((timex.when(None), timex.when(86400 * 30)), ("-", timex.local(86400 * 30)))


if __name__ == "__main__":
    unittest.main()
