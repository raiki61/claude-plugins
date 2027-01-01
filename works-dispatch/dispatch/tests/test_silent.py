"""壊れた入力・文言の違い・人向けの出力で、黙って結果を変えない（タスク番号 e3915a）。filex と、それを使う読み手の倒れ方。"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import pathlib
import subprocess
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from kit import filex
import gitx
import terms
import wakenames
import wakequeue
from nodes import tools, wake
from . import scratch
from .typed import refusal, role, scratch_inbox, tool as tool_of

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from companytypes import ToolSchema


class FileX(unittest.TestCase):
    def setUp(self) -> None:
        self.d = scratch()
        self.path = os.path.join(self.d, "log.jsonl")

    def test_replace_keeps_the_mode_and_leaves_no_temp_file(self) -> None:
        p = os.path.join(self.d, "a.json")
        filex.replace(p, "1")
        os.chmod(p, 0o600)
        filex.replace(p, "2")
        self.assertEqual(pathlib.Path(p).read_text(), "2")
        if os.name != "nt":   # Windows の chmod は読み取り専用の印しか持たず、0o600 は 0o666 と読める（POSIX の権限が無い）
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(self.d), ["a.json"])

    def test_append_line_ends_a_cut_line_before_adding(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"a": 1}\n{"b": ')   # 前に書いた処理が行の途中で落ちた
        filex.append_line(self.path, json.dumps({"c": 3}))
        got = filex.read_jsonl(self.path)
        self.assertEqual(got.rows, [{"a": 1}, {"c": 3}])
        self.assertEqual([b["text"] for b in got.bad], ['{"b":'])

    def test_append_line_leaves_nothing_when_it_cannot_finish(self) -> None:
        # 空きが足りないと、write は書けた分だけを書いて返り、次の write が断られる（write(2)）。行は全部入るか、全く入らないか
        real = os.write
        for before in (b"", b'{"a": 1}\n', b'{"a": 1}\n{"b": '):   # 無い・揃った行・前に落ちた処理の切れた行
            for room in (0, 5):
                with self.subTest(before=before, room=room):
                    pathlib.Path(self.path).write_bytes(before)
                    left = [room]

                    def write(fd: int, data: bytes) -> int:
                        if not left[0]:
                            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
                        n = real(fd, data[:left[0]])
                        left[0] -= n
                        return n
                    with mock.patch.object(os, "write", write), self.assertRaises(OSError) as got:
                        filex.append_line(self.path, json.dumps({"c": 3}))
                    self.assertEqual((got.exception.errno, got.exception.filename), (errno.ENOSPC, self.path))
                    self.assertEqual(pathlib.Path(self.path).read_bytes(), before)
                    filex.append_line(self.path, json.dumps({"d": 4}))   # 空きが戻れば、次の行は読める形で入る
                    self.assertEqual(filex.read_jsonl(self.path).rows[-1], {"d": 4})

    def test_read_skips_a_bad_line_and_names_it(self) -> None:
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:   # 書く側（filex）と同じ \n の行末で書く（Windows の文字の書きの既定は \r\n に替える）
            f.write('{"a": 1}\n[1]\n{"c": 3}\n{"d"')
        whole = filex.read_jsonl(self.path)
        self.assertEqual(whole.rows, [{"a": 1}, {"c": 3}])
        self.assertEqual(whole.pos, len(b'{"a": 1}\n[1]\n{"c": 3}\n'))   # 書きかけの行の頭まで
        self.assertEqual([b["at"] for b in whole.bad], [len(b'{"a": 1}\n')])
        self.assertIn("list", whole.bad[0]["why"])
        self.assertEqual(filex.read_jsonl(os.path.join(self.d, "none")).rows, [])

    def test_lock_without_waiting_says_it_is_held(self) -> None:
        p = os.path.join(self.d, "x.lock")
        with filex.lock(p) as first:
            self.assertTrue(first)
            out = subprocess.run(
                ["python3", "-c", "import sys; sys.path.insert(0, sys.argv[1]); from kit import filex\n"
                 "with filex.lock(sys.argv[2], wait=False) as got: print(got)", os.path.dirname(os.path.dirname(filex.__file__)), p],
                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.stdout.strip(), "False", out.stderr)


class WakeReads(unittest.TestCase):
    def setUp(self) -> None:
        self.inbox = scratch_inbox()
        self.log = os.path.join(self.inbox, wakenames.LOG)

    def test_read_new_moves_past_a_bad_line_and_names_it(self) -> None:
        with open(self.log, "w", encoding="utf-8", newline="\n") as f:   # 書く側（filex）と同じ \n の行末で書く（Windows の文字の書きの既定は \r\n に替える）
            f.write('{"to": "co/a"}\nnot json\n{"to": "co/b"}\n')
        rows, pos, bad = wake.read_new(self.log, 0)
        self.assertEqual((rows, pos), ([{"to": "co/a"}, {"to": "co/b"}], os.path.getsize(self.log)))
        self.assertEqual([b["at"] for b in bad], [len(b'{"to": "co/a"}\n')])
        self.assertEqual(wake.read_new(self.log, pos), ([], pos, []))   # 同じ行は 2 度出ない

    def test_a_broken_queue_item_is_skipped_aloud(self) -> None:
        d = os.path.join(self.inbox, "q")
        os.makedirs(d)
        pathlib.Path(d, "1.json").write_text('{"id": "a"}', encoding="utf-8")
        pathlib.Path(d, "2.json").write_text('{"id": ', encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual([x["id"] for x in wakequeue.listed(d)], ["a"])
        self.assertIn("2.json が読めない", err.getvalue())


class FormerNames(unittest.TestCase):
    def test_worktree_attrs_reads_values_with_newlines(self) -> None:
        where = "file:/r/.git/worktrees/x/config.worktree\0"   # --show-origin の置き場
        out = f"{where}company.name\n調べ\0{where}company.wait\n一行目\n二行目\0"

        def run(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 0, out, "")
        self.assertEqual(gitx.worktree_attrs("/x", run), {"name": "調べ", "wait": "一行目\n二行目"})

    def test_broken_json_attrs_stop_the_writers(self) -> None:
        bad = {"name": "調べ", "former-names": "[1"}
        with self.assertRaises(gitx.AttrError):
            gitx.former_names(Attrs.of(bad), strict=True)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(gitx.former_names(Attrs.of(bad)), [])   # 読むだけの道は知らせて空
        self.assertEqual(gitx.former_names(Attrs.of({"former-names": '["前"]'}), strict=True), ["前"])


class Schema(unittest.TestCase):
    def test_words_the_check_does_not_read_are_named(self) -> None:
        ok = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"], "additionalProperties": False}
        self.assertEqual(tools.schema_problems(ok), [])
        got = tools.schema_problems({"type": "object", "properties": {"a": {"type": "string", "enum": ["x"]},
                                                                        "b": {"type": "date"}}, "oneOf": []})
        self.assertEqual(got, ["keyword oneOf", "properties.a の keyword enum",
                               "properties.b の type（array・boolean・integer・null・number・object・string のどれか）"])

    def test_a_tool_with_unchecked_words_is_not_run(self) -> None:
        schema = typing.cast("ToolSchema", {"type": "object", "properties": {"a": {"type": "string", "enum": ["x"]}}})   # 検査の読まない語 enum をわざと入れる
        found = tools.find({"担当": role("担当", tools=[tool_of("t", schema=schema)])}, "担当", "t")
        self.assertIn("enum", refusal(found))


class Terms(unittest.TestCase):
    def test_a_path_that_cannot_be_read_ends_with_2(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(terms.main([os.path.join(scratch(), "none.md")]), 2)
        self.assertIn("読めない", err.getvalue())


if __name__ == "__main__":
    unittest.main()
