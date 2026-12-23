"""機械窓口のツールを走らせる場所を、同時に走る本数とディスクの空きで絞る部品（toolplace.py。タスク 59ec24）。git の worktree と
ファイルのロックの振る舞いそのものを見るので、git は一時のフォルダの本物。"""

import os
import pathlib
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

from . import DISPATCH, rmtree, scratch
from .test_provision import git
import gitx
import toolplace
from nodes import landqueue, provision, tools

DEADLINE = 60   # 起きるはずの事を待つ期限（秒）。過ぎたら照合で赤にする


def until(happened):
    end = time.monotonic() + DEADLINE
    while not happened() and time.monotonic() < end:
        time.sleep(0.01)
    return happened()


class Place(unittest.TestCase):
    def setUp(self):
        top = scratch()
        self.origin, self.src = os.path.join(top, "origin.git"), os.path.join(top, "src")
        git("init", "-q", "--bare", "-b", "main", self.origin)
        git("clone", "-q", self.origin, self.src)
        git("-C", self.src, "switch", "-q", "-C", "main")
        self.commit("初め")
        git("-C", self.src, "remote", "set-head", "origin", "main")
        self.inbox = os.path.join(self.src, ".git", "company", "inbox")
        self.free = 1 << 50
        self.ports = types.SimpleNamespace(git=gitx, free_bytes=lambda paths: self.free)
        self.said = []
        for where, name, value in ((toolplace, "PARALLEL", 2), (toolplace, "POLL", 0.01), (toolplace, "ROOM_POLL", 0.01), (landqueue, "POLL", 0.01)):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)

    def commit(self, text):
        pathlib.Path(self.src, "a.txt").write_text(text, encoding="utf-8")
        git("-C", self.src, "add", "a.txt")
        git("-C", self.src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", text)
        git("-C", self.src, "push", "-q", "origin", "main")

    def place(self, tool="copy"):
        return toolplace.place(self.src, self.inbox, tool, self.ports, say=self.said.append)

    def places(self):
        return [e["path"] for e in gitx.listed_worktrees(self.src) if tools.is_place(e["path"])]

    def drop_places(self):
        """残った場所を消す（Windows では sweep が残すので、試験の一時の親に残さない）。"""
        for path in self.places():
            gitx.remove_detached(self.src, path)
            rmtree(os.path.dirname(path))

    def start(self, body, tool="copy"):
        """別のスレッドで、場所を取って body(場所) を走らせる。"""
        def run():
            with self.place(tool) as (here, _):
                body(here)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_calls_over_the_limit_wait_and_all_of_them_run(self):
        lock, now, most, done = threading.Lock(), [0], [0], []

        def work(here):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0], len(self.places()))
            time.sleep(0.05)
            with lock:
                now[0] -= 1
                done.append(here)
        running = [self.start(work) for _ in range(6)]
        for t in running:
            t.join(DEADLINE)
        self.assertEqual((len(done), len(set(done))), (6, 6))   # 落とした呼びは無く、場所は呼びごとに別
        self.assertEqual(most[0], 2)
        self.assertEqual(self.places(), [])   # 終われば場所は残らない

    def test_a_waiting_call_is_told_and_sees_the_main_branch_of_when_it_starts(self):
        go, seen = threading.Event(), []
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

    def test_a_busy_tool_does_not_hold_back_another_tool(self):
        go = threading.Event()
        busy = [self.start(lambda here: go.wait(DEADLINE)) for _ in range(3)]
        self.assertTrue(until(lambda: len(self.places()) == 2))
        ran = []
        self.start(ran.append, tool="spread").join(DEADLINE)
        self.assertEqual(len(ran), 1)
        go.set()
        for t in busy:
            t.join(DEADLINE)

    def test_a_short_disk_makes_the_call_wait_until_there_is_room(self):
        self.free = toolplace.RESERVE   # 場所の分が足りない
        ran = []
        t = self.start(ran.append)
        self.assertTrue(until(lambda: bool(self.said)))   # 待っていると知らせる
        self.assertEqual((ran, self.places()), ([], []))
        self.free = toolplace.RESERVE + provision.GIB
        t.join(DEADLINE)
        self.assertEqual(len(ran), 1)

    def test_an_unreadable_disk_does_not_make_the_call_wait(self):
        self.free = None
        with self.place() as (here, _):
            self.assertTrue(os.path.isdir(here))

    def test_a_failure_in_the_tool_gives_the_slot_back(self):
        for _ in range(3):   # 枠は 2 つなので、返さなければ 3 本目が止まる
            with self.assertRaises(RuntimeError), self.place():
                raise RuntimeError("ツールが落ちた")
        self.assertEqual(self.places(), [])

    def test_killed_calls_leave_neither_slots_nor_the_queue(self):
        ran_dir = scratch()
        self.addCleanup(self.drop_places)
        code = ("import os, sys, time, types; sys.path.insert(0, sys.argv[1]); import gitx, toolplace; toolplace.PARALLEL = 2\n"
                "ports = types.SimpleNamespace(git=gitx, free_bytes=lambda paths: None)\n"
                "with toolplace.place(sys.argv[2], sys.argv[3], 'copy', ports):\n    open(os.path.join(sys.argv[4], str(os.getpid())), 'w').close(); time.sleep(600)\n")
        killed = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, str(DISPATCH), self.src, self.inbox, ran_dir], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL) for _ in range(3)]   # 2 本が走り、1 本が待つ
        try:
            self.assertTrue(until(lambda: len(os.listdir(ran_dir)) == 2))
        finally:
            for p in killed:
                p.kill()
                p.wait()
        ran = []
        with mock.patch.object(landqueue, "GRACE", 0):
            self.start(ran.append).join(DEADLINE)
        self.assertEqual(len(ran), 1, self.said)
        if os.name != "nt":   # Windows では作った処理が居るかを確かめないので、残った場所を消さない（tools.leftovers）
            self.assertEqual(self.places(), [])


if __name__ == "__main__":
    unittest.main()
