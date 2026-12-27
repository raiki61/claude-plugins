"""機械窓口のツールを走らせる場所を、同時に走る本数とディスクの空きで絞る部品（toolplace.py。タスク 59ec24）。git の worktree と
ファイルのロックの振る舞いそのものを見るので、git は一時のフォルダの本物。"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import subprocess
import sys
import threading
import time
import typing
import unittest
from unittest import mock

from taskcore.logs import InboxDir
from . import DISPATCH, scratch
from .gitworld import git
from .portstubs import BarePorts
from .typed import given, tool as tool_of
import gitx
import toolplace
from kit import filex
from nodes import landqueue, provision, tools

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager

DEADLINE = 60   # 起きるはずの事を待つ期限（秒）。過ぎたら照合で赤にする


def until(happened: Callable[[], bool]) -> bool:
    end = time.monotonic() + DEADLINE
    while not happened() and time.monotonic() < end:
        time.sleep(0.01)
    return happened()


class Place(unittest.TestCase):
    def setUp(self) -> None:
        top = scratch()
        self.origin, self.src = os.path.join(top, "origin.git"), os.path.join(top, "src")
        git("init", "-q", "--bare", "-b", "main", self.origin)
        git("clone", "-q", self.origin, self.src)
        git("-C", self.src, "switch", "-q", "-C", "main")
        self.commit("初め")
        git("-C", self.src, "remote", "set-head", "origin", "main")
        self.inbox = InboxDir(os.path.join(self.src, ".git", "company", "inbox"))
        self.free: int | None = 1 << 50
        self.ports = BarePorts(git=gitx)
        self.ports.free_bytes = lambda paths: self.free
        self.said: list[str] = []
        for where, name, value in ((toolplace, "PARALLEL", 2), (toolplace, "POLL", 0.01), (toolplace, "ROOM_POLL", 0.01), (landqueue, "POLL", 0.01)):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)

    def commit(self, text: str) -> None:
        pathlib.Path(self.src, "a.txt").write_text(text, encoding="utf-8")
        git("-C", self.src, "add", "a.txt")
        git("-C", self.src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", text)
        git("-C", self.src, "push", "-q", "origin", "main")

    def place(self, tool: str = "copy", paths: Iterable[str] = ()) -> AbstractContextManager[tuple[str, str | None]]:
        return toolplace.place(self.src, self.inbox, tool_of(tool, paths=paths), self.ports, toolplace.Wait(say=self.said.append))

    def places(self) -> list[str]:
        return [e["path"] for e in gitx.listed_worktrees(self.src) if tools.is_place(e["path"])]

    def drop_places(self) -> None:
        """残った場所を消す（Windows では sweep が残すので、試験の一時の親に残さない）。"""
        _, failed = tools.sweep(self.src, gitx, alive=lambda pid: False)
        self.assertEqual((failed, self.places()), ([], []))

    def start(self, body: Callable[[str], object], tool: str = "copy", paths: Iterable[str] = ()) -> threading.Thread:
        """別のスレッドで、場所を取って body(場所) を走らせる。"""
        def run() -> None:
            with self.place(tool, paths) as (here, _):
                body(here)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_calls_over_the_limit_wait_and_all_of_them_run(self) -> None:
        go = threading.Event()
        ran: list[str] = []

        def work(here: str) -> None:
            ran.append(here)
            go.wait(DEADLINE)
        running = [self.start(work) for _ in range(2)]
        self.assertTrue(until(lambda: len(ran) == 2))   # 上限までは同時に走る
        self.said.clear()
        running += [self.start(work) for _ in range(3)]
        self.assertTrue(until(lambda: len(self.said) >= 3), self.said)   # 上限を超えた 3 本が、どれも待っている
        self.assertEqual((len(ran), len(self.places())), (2, 2))
        go.set()
        for t in running:
            t.join(DEADLINE)
        self.assertEqual((len(ran), len(set(ran))), (5, 5))   # 落とした呼びは無く、場所は呼びごとに別
        self.assertEqual(self.places(), [])   # 終われば場所は残らない

    def test_waiting_calls_run_in_the_order_they_came(self) -> None:
        go = threading.Event()
        order: list[int] = []
        queue = pathlib.Path(os.path.dirname(self.inbox), toolplace.FOLDER, "tool-copy", "queue")
        with mock.patch.object(toolplace, "PARALLEL", 1):
            def first(here: str) -> None:
                order.append(0)
                go.wait(DEADLINE)
            running = [self.start(first)]
            self.assertTrue(until(lambda: order == [0]))
            for n in (1, 2, 3):
                def later(here: str, n: int = n) -> None:
                    order.append(n)
                running.append(self.start(later))
                self.assertTrue(until(lambda: len(list(queue.glob("*.ticket"))) == n))   # 前の呼びが列に入ってから次を打つ
            go.set()
            for t in running:
                t.join(DEADLINE)
        self.assertEqual(order, [0, 1, 2, 3])

    def test_a_waiting_call_is_told_and_sees_the_main_branch_of_when_it_starts(self) -> None:
        go = threading.Event()
        seen: list[str] = []
        busy = [self.start(lambda here: go.wait(DEADLINE)) for _ in range(2)]
        self.assertTrue(until(lambda: len(self.places()) == 2))
        self.said.clear()   # 先の 2 本が列で待った行を除く
        late = self.start(lambda here: seen.append(pathlib.Path(here, "a.txt").read_text(encoding="utf-8")))
        self.assertTrue(until(lambda: bool(self.said)))   # 待っていると知らせる
        self.assertEqual((seen, len(self.places())), ([], 2))   # 待つ間は場所を作らない
        self.commit("待つ間に入った物")
        go.set()
        for t in [*busy, late]:
            t.join(DEADLINE)
        self.assertEqual(seen, ["待つ間に入った物"])

    def test_a_busy_tool_does_not_hold_back_another_tool(self) -> None:
        go = threading.Event()
        busy = [self.start(lambda here: go.wait(DEADLINE)) for _ in range(3)]
        self.assertTrue(until(lambda: len(self.places()) == 2))
        ran: list[str] = []
        self.start(ran.append, tool="spread").join(DEADLINE)
        self.assertEqual(len(ran), 1)
        go.set()
        for t in busy:
            t.join(DEADLINE)

    def test_a_short_disk_makes_the_call_wait_until_there_is_room(self) -> None:
        self.free = toolplace.RESERVE   # 場所の分が足りない
        ran: list[str] = []
        t = self.start(ran.append)
        self.assertTrue(until(lambda: bool(self.said)))   # 待っていると知らせる
        self.assertEqual((ran, self.places()), ([], []))
        self.free = toolplace.RESERVE + provision.GIB
        t.join(DEADLINE)
        self.assertEqual(len(ran), 1)

    def test_a_tool_that_names_its_folders_gets_only_them_and_is_not_held_by_the_limit(self) -> None:
        for name in ("tools/in.txt", "big/out.txt"):
            pathlib.Path(self.src, name).parent.mkdir()
            pathlib.Path(self.src, name).write_text(name, encoding="utf-8")
        git("-C", self.src, "add", "tools", "big")
        self.commit("フォルダを足す")
        go = threading.Event()
        seen: list[list[str]] = []

        def work(here: str) -> None:
            seen.append(sorted(p.relative_to(here).as_posix() for p in pathlib.Path(here).rglob("*.txt")))
            go.wait(DEADLINE)
        running = [self.start(work, paths=["tools"]) for _ in range(3)]
        self.assertTrue(until(lambda: len(seen) == 3), seen)   # 上限の 2 本を超えて、同時に走る
        self.assertEqual(seen, [["a.txt", "tools/in.txt"]] * 3)
        go.set()
        for t in running:
            t.join(DEADLINE)
        self.assertEqual(self.places(), [])
        # 全部要る段では、場所の中で全部を出せる
        with self.place(paths=["tools"]) as (here, _):
            self.assertTrue(gitx.is_clean(here))
            git("-C", here, "sparse-checkout", "disable")
            self.assertTrue(pathlib.Path(here, "big", "out.txt").exists())
        self.assertTrue(pathlib.Path(self.src, "big", "out.txt").exists())   # 代表の clone には響かない

    def test_what_a_tool_wrote_outside_its_folders_is_kept_when_the_place_is_removed(self) -> None:
        pathlib.Path(self.src, "big").mkdir()
        for name in ("one.txt", "two.txt"):
            pathlib.Path(self.src, "big", name).write_text("元", encoding="utf-8")
        git("-C", self.src, "add", "big")
        self.commit("フォルダを足す")
        with self.place(paths=["tools"]) as (here, _):
            pathlib.Path(here, "big").mkdir()
            for name in ("one.txt", "new.txt"):   # 出していないファイルの書き換えと、新しいファイル
                pathlib.Path(here, "big", name).write_text("書いた", encoding="utf-8")
        self.assertEqual(self.places(), [])
        kept = git("-C", self.src, "for-each-ref", "--format=%(refname)", tools.KEPT_REF)
        self.assertEqual({n: git("-C", self.src, "show", f"{kept}:big/{n}.txt") for n in ("one", "two", "new")},
                         {"one": "書いた", "two": "元", "new": "書いた"})   # 触っていない two は、消した物にならない

    def test_an_unreadable_disk_does_not_make_the_call_wait(self) -> None:
        self.free = None
        with self.place() as (here, _):
            self.assertTrue(os.path.isdir(here))

    def test_a_failure_in_the_tool_gives_the_slot_back(self) -> None:
        for _ in range(3):   # 枠は 2 つなので、返さなければ 3 本目が止まる
            with self.assertRaises(RuntimeError), self.place():
                raise RuntimeError("ツールが落ちた")
        self.assertEqual(self.places(), [])

    def test_a_place_that_cannot_be_emptied_stays_on_record_until_a_sweep_finishes_it(self) -> None:
        def kept() -> list[str]:
            return git("-C", self.src, "for-each-ref", "--format=%(refname)", tools.KEPT_REF).splitlines()
        err = io.StringIO()
        with mock.patch.object(filex, "rmtree", return_value=False), contextlib.redirect_stderr(err):   # ほかの処理が中のファイルを使っている
            with self.place() as (here, _):
                pathlib.Path(here, "half.txt").write_text("書きかけ", encoding="utf-8")
            done, failed = tools.sweep(self.src, gitx)
        self.assertIn(here, err.getvalue())   # 黙って残さない
        self.assertEqual((done, [why for _, why, _ in failed]), ([], [tools.IN_THE_WAY]))
        self.assertTrue([p for p in self.places() if filex.same(p, here)])   # git の記録は、場所が消え切るまで残る
        saved = kept()
        self.assertEqual([git("-C", self.src, "show", f"{ref}:half.txt") for ref in saved], ["書きかけ"])
        done, failed = tools.sweep(self.src, gitx)   # 場所を作った処理（この試験）が居るままでも、手放した場所は消す
        self.assertEqual(([tools.KEPT_REF + given(e["keep"]) for e in done], failed, self.places()), (saved, [], []))   # どこに残したかを、消し終えた回にも返す
        self.assertFalse(os.path.exists(os.path.dirname(here)))
        self.assertEqual(kept(), saved)   # 消しかけの場所を、書きかけとしてもう一度は残さない
        with self.assertRaises(gitx.GitError):   # 同じ場所を見ていた別の処理が、遅れて片付けに来た
            tools.settle({"path": here, "head": None}, gitx, self.src)
        self.assertFalse(os.path.exists(os.path.dirname(here)))   # 誰も消さないフォルダを作り直さない

    def test_killed_calls_leave_neither_slots_nor_the_queue(self) -> None:
        ran_dir = scratch()
        self.addCleanup(self.drop_places)
        code = ("import os, sys, time, types; sys.path.insert(0, sys.argv[1]); import gitx, toolplace; toolplace.PARALLEL = 2\n"
                "ports = types.SimpleNamespace(git=gitx, free_bytes=lambda paths: None)\n"
                "with toolplace.place(sys.argv[2], sys.argv[3], {'name': 'copy', 'paths': ()}, ports):\n    open(os.path.join(sys.argv[4], str(os.getpid())), 'w').close(); time.sleep(600)\n")
        killed = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, str(DISPATCH), self.src, self.inbox, ran_dir], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL) for _ in range(3)]   # 2 本が走り、1 本が待つ
        try:
            self.assertTrue(until(lambda: len(os.listdir(ran_dir)) == 2))
        finally:
            for p in killed:
                p.kill()
                p.wait()
        ran: list[str] = []
        with mock.patch.object(landqueue, "GRACE", 0):
            self.start(ran.append).join(DEADLINE)
        self.assertEqual(len(ran), 1, self.said)
        if os.name != "nt":   # Windows では作った処理が居るかを確かめないので、残った場所を消さない（tools.leftovers）
            self.assertEqual(self.places(), [])


if __name__ == "__main__":
    unittest.main()
