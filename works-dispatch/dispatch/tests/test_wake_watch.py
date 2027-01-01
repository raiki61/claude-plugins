"""待ち受けの本体（wake.py の watch と印・順番待ち・宛先）と、入口 wake_hook.py が部署・窓口・席の空いた本社にだけ待ちを張る道。
git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import pathlib
import shutil
import time
import typing
import unittest
from unittest import mock

from gitcore import GitDir
from taskcore import logs
from taskcore.ids import AskId, PaneId, SessionId
from deptattrs import Attrs
import config
import placeattrs
import wake_check
import wake_handoff
import wake_hook
import wake_spawn
import wake_vacant
import wake_knot
import nudges
import roleseat
import unstick
from kit import filex
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, role, tree, wake
from ports import chat
from .portstubs import swap
from . import scratch
from .wake_cases import write_line, dept_line, stuck_of, dead_pid, posix_kill, ME, Window, HookBase
from .typed import department, dept_pane, given, noted, scratch_inbox, scratch_place

if typing.TYPE_CHECKING:
    from _typeshed import StrPath
    from claudex_hook import StartSource
    from taskcore.viewtypes import LogRow
    from stucktypes import DeptLook, DeptSeen
    from porttypes import Payload
    import deptattrs
    from collections.abc import Callable, Mapping, Sequence
    from companytypes import Department
    from porttypes import Session
    from waketypes import Verdict, WakePlan


class Watch(unittest.TestCase):
    """待ち受けの本体を、時計と待ちを偽物にして回す。ログへの書き込みは待ちのターンごとに差し込む。"""

    def setUp(self) -> None:
        self.inbox = scratch_inbox()
        self.log = os.path.join(self.inbox, wakenames.LOG)
        self.place = scratch_place()
        self.names = ["co/調べ", "co/前の名前"]
        self.clock = [1000.0]

    def run_watch(self, steps: Sequence[Callable[[], object]], token: str = "t1", parent: Callable[[], int] = lambda: 7, owner: int = 7,
                  check: Callable[[], Verdict | None] | None = None, ready: Callable[[], bool] | None = None) -> tuple[int, str]:
        """steps は待ちのターンごとに呼ぶ関数の並び。尽きたら止める（試験が終わらないのを防ぐ）。(終了の値, stderr)。"""
        err, todo = io.StringIO(), list(steps)

        def pause(sec: float) -> None:
            self.clock[0] += sec
            if not todo:
                raise AssertionError("待ち受けが終わらない")
            todo.pop(0)()
        rc = wake.watch(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), owner), token, err, wake.Asks(check=check, ready=ready),
                        wake.Clock(now=lambda: self.clock[0], pause=pause, parent=parent))
        return rc, err.getvalue()

    def test_wakes_only_on_its_own_notice_and_says_one_line(self) -> None:
        write_line(self.log, wake.notice("co/調べ", "deliver", wake.Letter(AskId("old"), "/old.md", "古い結果報告"), 1))   # 張る前の行は読まない
        rc, err = self.run_watch([
            lambda: None,
            lambda: write_line(self.log, wake.notice("co/ほか", "deliver", wake.Letter(AskId("x"), "/x.md", "ほか宛て"), 2)),
            lambda: write_line(self.log, {"id": "r", "kind": "ask", "to": {"name": "調べ"}}),   # 送った記録（to が辞書）
            lambda: write_line(self.log, wake.notice("co/前の名前", "deliver", wake.Letter(AskId("d1"), "/d1.md", "結果報告です（タスク番号 d1）: 完了した\n続き"), 3)),
        ])
        self.assertEqual((rc, err), (2, "結果報告です（タスク番号 d1）: 完了した 続き\n"))
        # 読んだ所が残り、次の待ち受けは同じ行で起動しない
        rc, _ = self.run_watch([lambda: None, lambda: wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), 7), "t3", 0)],
                               token="t2")
        self.assertEqual(rc, 0)

    def test_queued_notice_asks_the_check_and_wakes_with_what_it_hands(self) -> None:
        seen = []

        def check() -> Verdict | None:
            seen.append(1)
            return ("wake", "タスクです（タスク番号 q1）") if len(seen) > 1 else None
        rc, err = self.run_watch([lambda: None, lambda: write_line(self.log, wake.notice("co/調べ", wake.QUEUED, wake.Letter(AskId("q1"), "/q1.md", None), 1))], check=check)
        self.assertEqual((rc, err, len(seen)), (2, "タスクです（タスク番号 q1）\n", 2))   # 張った時に 1 回、知らせで 1 回

    def test_a_note_on_the_held_ask_wakes_with_its_line_even_while_an_ask_is_undelivered(self) -> None:
        # 足しは結果報告と同じに字をそのまま渡す（check は未結果報告なら None を返すが、足しは待たない）
        rc, err = self.run_watch([lambda: None, lambda: write_line(self.log, wake.notice("co/調べ", wake.NOTE, wake.Letter(AskId("n1"), "/n1.md", "タスクの足しです（タスク番号 a0 への）"), 1))],
                                 check=lambda: None)
        self.assertEqual((rc, err), (2, "タスクの足しです（タスク番号 a0 への）\n"))

    def test_a_notice_told_after_it_is_not_handed_again_but_one_told_before_it_is(self) -> None:
        # 渡したかは TOLD の行で決める: 知らせの後に、その番号と宛先の組の TOLD が在れば渡さない（--deliver が先に出力で渡した足し）。
        # 前に在る TOLD・ほかの宛先の TOLD は、その知らせを渡したことにならない
        def lines() -> None:
            write_line(self.log, wake.told_line([{"id": AskId("n2")}], ["co/調べ"], 1))
            for n in ("n1", "n2", "n3"):
                write_line(self.log, wake.notice("co/調べ", wake.NOTE, wake.Letter(AskId(n), f"/{n}.md", f"足し {n}"), 2))
            write_line(self.log, wake.told_line([{"id": AskId("n1")}, {"id": AskId("n3")}], ["co/調べ"], 3))
            write_line(self.log, wake.told_line([{"id": AskId("n2")}], ["co/ほか"], 3))
        rc, err = self.run_watch([lambda: None, lines])
        self.assertEqual((rc, err), (2, "足し n2\n"))

    def write_broken_then_notice(self) -> None:
        with open(self.log, "a", encoding="utf-8", newline="\n") as f:
            f.write('{"id": "cut", "kind": "mi\n')
        write_line(self.log, wake.notice("co/調べ", "deliver", wake.Letter(AskId("d1"), "/d1.md", "結果報告です（タスク番号 d1）"), 1))

    def test_a_broken_line_does_not_hold_back_later_notices_and_a_department_is_not_told_of_it(self) -> None:
        rc, err = self.run_watch([lambda: None, self.write_broken_then_notice])
        self.assertEqual((rc, err), (2, "結果報告です（タスク番号 d1）\n"))

    def test_the_head_office_is_told_of_a_broken_line_once_along_with_later_notices(self) -> None:
        self.place = GitDir(scratch())   # 本社の git の場所は、会社の共通の .git と同じ
        self.inbox = logs.inbox_of(self.place)
        os.makedirs(self.inbox)
        self.log = os.path.join(self.inbox, wakenames.LOG)
        rc, err = self.run_watch([lambda: None, self.write_broken_then_notice])
        self.assertEqual(rc, 2)
        told, broken = err.splitlines()
        self.assertEqual(told, "結果報告です（タスク番号 d1）")
        self.assertIn("0 バイト目の行が読めない", broken)
        self.assertIn('{"id": "cut"', broken)
        rc, err = self.run_watch([lambda: None, lambda: wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), 7), "t3", 0)],
                                 token="t2")
        self.assertEqual((rc, err), (0, ""))   # 次の待ち受けは、同じ行をもう知らせない

    def test_a_notice_waits_while_the_read_position_cannot_be_written_and_is_handed_once_it_can(self) -> None:
        # ディスクが満杯の間に待ち受けが落ちると、空きが戻っても次のターンまで渡す者が居ない。渡す前に読んだ所を書く順は変えない
        full, real = [False], filex.replace

        def replace(path: StrPath, text: str) -> None:
            if full[0]:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            real(path, text)

        def fill() -> None:
            full[0] = True
            write_line(self.log, wake.notice("co/調べ", "deliver", wake.Letter(AskId("d1"), "/d1.md", "結果報告です（タスク番号 d1）"), 1))
        pos = []
        with swap(filex, "replace", real)(replace), contextlib.redirect_stderr(io.StringIO()):
            rc, err = self.run_watch([lambda: None, fill, lambda: pos.append(wakestate.read_pos(self.inbox, self.place)),
                                      lambda: full.__setitem__(0, False)])
        self.assertEqual((rc, err, pos), (2, "結果報告です（タスク番号 d1）\n", [0]))

    def test_waits_until_the_talk_can_take_text_without_losing_what_came_meanwhile(self) -> None:
        # 起き切る前の会話に渡した字は落ちる（my_notes のタスク 4bae53）。受けられるまで check もログも見ず、受けられたら同じ行で起動する
        up, seen = [False], []

        def check() -> Verdict | None:
            seen.append(1)
            return ("wake", "タスクです（タスク番号 q1）") if len(seen) > 1 else None
        rc, err = self.run_watch([
            lambda: write_line(self.log, wake.notice("co/調べ", "deliver", wake.Letter(AskId("d1"), "/d1.md", "結果報告です（タスク番号 d1）"), 1)),
            lambda: write_line(self.log, wake.notice("co/調べ", wake.QUEUED, wake.Letter(AskId("q1"), "/q1.md", None), 2)),
            lambda: self.assertEqual(seen, []),
            lambda: up.__setitem__(0, True),
        ], check=check, ready=lambda: up[0])
        # 同じ回に知らせと順番待ちが来たら、知らせだけを渡し、順番待ちはそのターンの終わりに見る（知らせを受ける前に空にしない）
        self.assertEqual((rc, err, len(seen)), (2, "結果報告です（タスク番号 d1）\n", 1))

    def test_check_can_end_the_watch_at_the_start(self) -> None:
        rc, err = self.run_watch([lambda: None], check=lambda: ("end", None))
        self.assertEqual((rc, err), (0, ""))

    def test_notice_without_text_names_the_kind_and_file(self) -> None:
        self.assertEqual(wake.wake_text([{"to": "co/a", "id": AskId("d1"), "kind": "deliver", "file": "/in/d1.md"}]),
                         "結果報告です（タスク番号 d1）: /in/d1.md を読む")

    def test_a_new_watcher_at_the_same_place_ends_the_old_one(self) -> None:
        rc, err = self.run_watch([lambda: None, lambda: wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), 7), "new", 0),
                                  lambda: write_line(self.log, wake.notice("co/調べ", "deliver", wake.Letter(AskId("a"), "/a.md", "結果報告"), 1))])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(given(wakemark.read_mark(self.inbox, self.place))["token"], "new")   # 新しい物の印は消さない

    def test_ends_and_clears_the_mark_when_the_conversation_process_is_gone(self) -> None:
        parents = iter([7, 1])
        rc, err = self.run_watch([lambda: None, lambda: None], parent=lambda: next(parents))
        self.assertEqual((rc, err), (0, ""))
        self.assertIsNone(wakemark.read_mark(self.inbox, self.place))

    def test_ends_and_clears_the_mark_when_the_place_is_gone(self) -> None:
        # 場所（worktree の git の置き場）を消された部署の待ち受けは、7 日の timeout まで待たずに抜ける（タスク b90cb0）
        rc, err = self.run_watch([lambda: None, lambda: shutil.rmtree(self.place)])
        self.assertEqual((rc, err), (0, ""))
        self.assertIsNone(wakemark.read_mark(self.inbox, self.place))

    def test_listening_needs_the_name_and_a_living_conversation(self) -> None:
        with posix_kill():
            self.check_listening()

    def check_listening(self) -> None:
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), os.getpid()), "t", 0)
        self.assertTrue(wakestate.has_history(self.inbox, self.place))   # 張ったら跡が残る
        self.assertEqual(given(wakemark.listening(self.inbox, "co/前の名前", posix=True))["token"], "t")
        self.assertIsNone(wakemark.listening(self.inbox, "co/ほか", posix=True))
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), dead_pid()), "t", 0)
        self.assertIsNone(wakemark.listening(self.inbox, "co/調べ", posix=True))   # 会話の処理が居ない
        self.assertIsNone(wakemark.read_mark(self.inbox, self.place))   # 死んだ印は見つけたときに消す
        # Windows は印の更新で見る（消さない）
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), dead_pid()), "t", 0)
        now = time.time()
        self.assertIsNotNone(wakemark.listening(self.inbox, "co/調べ", now, posix=False))
        self.assertIsNone(wakemark.listening(self.inbox, "co/調べ", now + wakemark.FRESH + 1, posix=False))
        wakemark.release(self.inbox, self.place, "other")   # ほかの待ち受けの token では消えない
        self.assertIsNotNone(wakemark.read_mark(self.inbox, self.place))
        wakemark.release(self.inbox, self.place, "t")
        self.assertIsNone(wakemark.read_mark(self.inbox, self.place))

    def test_looking_for_a_listener_leaves_the_notes_beside_the_marks(self) -> None:
        # keepalive・compact・待ちの控えは印と同じ置き場に在る。前は印と読み、持ち主の無い印として消していた（keepalive の本数の上限が効かない）
        with posix_kill():
            wakestate.warm_note(self.inbox, self.place, SessionId("s1"), ["t1"], wakestate.WarmNote(3, stopped=True))
            wakestate.compact_note(self.inbox, self.place, SessionId("s1"), wakestate.CompactNote(deferred=2))
            notes = [wakestate.warm_path(self.inbox, self.place), wakestate.compact_path(self.inbox, self.place)]
            self.assertIsNone(wakemark.listening(self.inbox, "co/調べ", posix=True))
            self.assertIsNone(wakemark.listening(self.inbox, "co/調べ", time.time(), posix=False), "Windows でも控えを待ち受けと読まない")
        self.assertTrue(all(os.path.exists(p) for p in notes))
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["t1"]).sent, 3)

    @unittest.skipIf(os.name == "nt", "死んだ印を消すのは POSIX だけ")
    def test_a_dead_mark_is_not_removed_while_a_new_one_is_being_written(self) -> None:
        import threading
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), dead_pid()), "old", 0)
        path = wakemark.mark_path(self.inbox, self.place)
        with wakemark._mark_lock(path):   # 新しい待ち受けが印を書いている間
            t = threading.Thread(target=wakemark._drop_dead, args=(path, "old"))
            t.start()
            t.join(0.3)
            self.assertTrue(t.is_alive())   # 消す側は錠を待つ
            filex.replace(path, json.dumps({"token": "new"}))
        t.join(5)
        self.assertEqual(given(wakemark.read_mark(self.inbox, self.place))["token"], "new")

    def test_the_ask_lock_lets_one_holder_at_a_time(self) -> None:
        import threading
        got = []

        def other() -> None:
            with wakemark.ask_lock(self.inbox, self.place):
                got.append("other")
        with wakemark.ask_lock(self.inbox, self.place):
            t = threading.Thread(target=other)
            t.start()
            t.join(0.3)
            self.assertEqual(got, [])   # 持っている間は待つ
            got.append("first")
        t.join(5)
        self.assertEqual(got, ["first", "other"])
        with wakemark.ask_lock(None, self.place):   # 受信箱の無い部署（前の版）では何もしない
            pass

    def watched_by(self, pid: int) -> None:
        """この会話の待ち受けの印。待ち受けの台本の処理の番号は pid。"""
        os.makedirs(os.path.dirname(wakemark.mark_path(self.inbox, self.place)), exist_ok=True)
        with open(wakemark.mark_path(self.inbox, self.place), "w", encoding="utf-8") as f:
            json.dump({"names": self.names, "session": "s1", "owner": os.getpid(), "pid": pid, "token": "t", "since": 0}, f)

    def stalled(self, attrs: Mapping[str, str], now: float | None = None, posix: bool = True, gone: bool = False) -> bool:
        with posix_kill():
            return wake.stalled(wakequeue.Spot(self.inbox, self.place), Attrs.of(attrs), now, posix=posix, gone=gone)

    DONE = {"ask": "a0", "delivered": "a0"}   # 前のタスクを結果報告し終えた部署の属性

    def test_stalled_needs_a_queue_a_delivered_ask_and_no_running_watcher(self) -> None:
        # 会話は生きているのに待ち受けの台本が居ない（2026-10-17 に my_notes のノートの手入れで約 70 分止まった形）
        self.watched_by(dead_pid())
        self.assertFalse(self.stalled(self.DONE))   # 順番待ちが無い
        wakequeue.enqueue(self.inbox, self.place, {"id": AskId("a1"), "line": "a1"})
        self.assertTrue(self.stalled(self.DONE))
        self.assertTrue(self.stalled({}))   # タスクを受けたことの無い部署
        with posix_kill():
            self.assertIsNotNone(wakemark.listening(self.inbox, "co/調べ", posix=True))   # 送る側は居ると見る
        self.assertFalse(self.stalled({"ask": "a0"}))   # ターンの終わりに張られる
        # 受けたままのタスクを持つ会話がもう居なければ、張る者が居ない（2026-10-31 の example-app の本社）
        self.assertTrue(self.stalled({"ask": "a0"}, gone=True))
        self.watched_by(os.getpid())
        self.assertFalse(self.stalled(self.DONE))   # 待ち受けが動いている
        now = time.time()   # Windows は印の更新で見る
        self.assertFalse(self.stalled(self.DONE, now, posix=False))
        self.assertTrue(self.stalled(self.DONE, now + wakemark.FRESH + 1, posix=False))
        os.unlink(wakemark.mark_path(self.inbox, self.place))
        self.assertTrue(self.stalled(self.DONE))

    def test_the_tree_warns_of_a_stalled_queue_and_says_how_to_move_it(self) -> None:
        line = dept_line(queue=1, queue_dir="/q", facts={"stalled": True})
        quiet = dept_line(queue=1, queue_dir="/q", facts={"stalled": False})
        self.assertIn("/q", quiet)
        self.assertNotIn("!", quiet)   # 止まっていなければ警告も動かす手も出ない
        self.assertNotIn("--nudge", quiet)
        self.assertIn("!", line)
        self.assertIn("--nudge 調べ", line)
        self.assertNotIn("--dry-run", line)   # 待ち受けが居ないだけなら --nudge でそのまま動かせる

    def test_talk_gone_needs_the_accounts_list_and_no_living_entry(self) -> None:
        a = {"session": "s1", "account": "p1"}
        self.assertTrue(tree.talk_gone(Attrs.of(a), {"p1": [{"sessionId": SessionId("s2")}]}))   # 一覧から消えた手前の会話
        self.assertTrue(tree.talk_gone(Attrs.of(a), {"p1": [{"sessionId": SessionId("s1"), "state": "stopped"}]}))
        self.assertFalse(tree.talk_gone(Attrs.of(a), {"p1": [{"sessionId": SessionId("s1"), "status": "idle"}]}))
        self.assertFalse(tree.talk_gone(Attrs.of(a), {"p1": [], "p2": [{"sessionId": SessionId("s1"), "state": "done"}]}))   # --move の後のアカウント
        self.assertFalse(tree.talk_gone(Attrs.of(a), {"p2": []}))   # 属性のアカウントの一覧を読めていない
        self.assertFalse(tree.talk_gone(Attrs.of({"account": "p1"}), {"p1": []}))   # 会話の id が無い
        self.assertFalse(tree.talk_gone(Attrs.of(a), None))
        self.assertFalse(tree.talk_gone(Attrs.of({**a, wakenames.RESTARTING: "s1"}), {"p1": []}))   # 待ち受けが起動し直している途中

        def desk(talk_gone: bool = False, attrs: Attrs = Attrs()) -> str:
            return dept_line(head_office=True, name="窓口", branch="main", state="idle", queue=1, queue_dir="/q", facts={"stalled": True},
                             talk_gone=talk_gone, attrs=attrs)
        line = desk(talk_gone=True, attrs=Attrs.of({"ask": "a1"}))
        # 受けたままのタスクを持つ会話が居ない形は --nudge で動かせないことがあるので、先に --dry-run で動かし方を見せる（unstick.seat_lost）
        self.assertIn("--nudge 窓口 --dry-run", line)
        self.assertNotIn("--dry-run", desk())
        self.assertNotEqual(stuck_of(line), stuck_of(desk()))   # 訳も、ただの待ち受けの不在と分けて出す
        held = dept_line(queue=1, queue_dir="/q", talk_gone=True, attrs=Attrs.of({"ask": "a1"}), facts={"stalled": True})   # 本社でない部署
        self.assertIn("--nudge 調べ --dry-run", held)
        self.assertIn("受けたままのタスクを持つ会話がもう居ない", stuck_of(held))
        self.assertNotIn("--dry-run", dept_line(queue=1, queue_dir="/q", attrs=Attrs.of({"ask": "a1"}), facts={"stalled": True}))   # 会話は居る

    def test_seat_lost_is_only_where_a_line_or_attach_cannot_raise_a_waiter(self) -> None:
        attrs = {"session": "s1", "ask": "a1", "boss-inbox": scratch()}
        office: Department = department(head_office=True, talk_gone=True, attrs=Attrs.of(attrs), panes=[dept_pane("w1:p1", agent_session="s2")])
        said = unstick.seat_lost(office, PaneId("w1:p1"))
        for part in ("w1:p1", "s2", "a1", "--desk", "--deliver"):   # 窓と会話を名指し、席に付いて受けたタスクを結果報告する手を言う
            self.assertIn(part, given(said))
        self.assertNotIn("--nudge", given(said))   # 窓口の会話は --nudge では戻らない
        brief = os.path.join(attrs["boss-inbox"], "a1-ask.md")
        self.assertNotIn(brief, given(said))   # 本文のファイルが無ければ指さない
        pathlib.Path(brief).write_text("x", encoding="utf-8")
        self.assertIn(brief, given(unstick.seat_lost(office, PaneId("w1:p1"))))
        no_window = unstick.seat_lost(office, None)   # 窓口の会話は attach で戻らない
        self.assertIn("--desk", given(no_window))
        self.assertNotIn("w1:p1", given(no_window))
        dept: Department = {**office, "head_office": False}
        other = unstick.seat_lost(dept, PaneId("w1:p1"))
        for part in ("w1:p1", "s2", "s1", "--nudge"):   # 部署は窓の会話を確かめてから --nudge で部署の会話（s1）を戻す
            self.assertIn(part, given(other))
        self.assertNotIn("--desk", given(other))
        self.assertIsNone(unstick.seat_lost(dept, None))   # 部署は attach で戻す（revive）
        self.assertIsNone(unstick.seat_lost({**office, "panes": [dept_pane("w1:p1", agent_session="s1")]}, PaneId("w1:p1")))
        self.assertIsNone(unstick.seat_lost({**office, "talk_gone": False}, PaneId("w1:p1")))
        self.assertIsNone(unstick.seat_lost({**office, "attrs": Attrs.of({**attrs, "delivered": "a1"})}, PaneId("w1:p1")))   # 結果報告済みはいつもの道

    def test_vacant_desk_says_how_asks_reach_a_desk_whose_seated_talk_is_gone(self) -> None:
        # 本社の窓口の席の会話がもう居ないときは「窓口の会話の次のターンの終わりに張られる」と言わない（タスク番号 cbc737）
        attrs = {"session": "s1", "pid": "7"}
        office: Department = department(head_office=True, talk_gone=True, attrs=Attrs.of(attrs), panes=[dept_pane("w1:p1", agent_session="s2")])
        said = unstick.vacant_desk(office, PaneId("w1:p1"), wakequeue.Spot(self.inbox, self.place))
        self.assertIn("窓口の席の会話 s1 はもう終わっている", given(said))
        self.assertIn("窓 w1:p1 の会話 s2 は席に付いていないので、その会話のターンの終わりにも窓口の待ち受けは張られない", given(said))
        self.assertIn("--take <タスク番号> --ask <会社>/<受ける仕事>", given(said))
        self.assertNotIn("次のターンの終わりに張られる", given(said))
        self.assertIn("本社で会話を起動して --desk で席に付くまで渡らない", given(unstick.vacant_desk(office, None, wakequeue.Spot(self.inbox, self.place))))
        self.assertIn("窓 w1:p1 の会話を特定できない", given(unstick.vacant_desk({**office, "panes": [dept_pane("w1:p1")]}, PaneId("w1:p1"))))
        wakestate.write_vacant(self.inbox, self.place, {"token": "t", "session": SessionId("s2"), "pid": os.getpid(), "since": time.time()})
        # 席が空いたときの待ち受けの処理を見るのは POSIX だけ（Windows は処理を見る口が無く、wakemark.vacant_watcher がいつも None）
        self.assertIn("席が空いたときの待ち受けがその会話を再開させ" if os.name != "nt" else "待ち受けもまだ居ない",
                      given(unstick.vacant_desk(office, PaneId("w1:p1"), wakequeue.Spot(self.inbox, self.place))))
        wakestate.write_vacant(self.inbox, self.place, {"token": "paused", "session": SessionId("s2"), "pid": os.getpid(), "since": time.time()})
        self.assertIn("待ち受けもまだ居ない", given(unstick.vacant_desk(office, PaneId("w1:p1"), wakequeue.Spot(self.inbox, self.place))))   # 人の文で止めた
        self.assertIsNone(unstick.vacant_desk({**office, "talk_gone": False}, PaneId("w1:p1")))
        self.assertIsNone(unstick.vacant_desk({**office, "head_office": False}, PaneId("w1:p1")))
        self.assertIsNone(unstick.vacant_desk({**office, "panes": [dept_pane("w1:p1", agent_session="s1")]}, PaneId("w1:p1")))
        line = dept_line(head_office=True, name="窓口", branch="main", state="idle", queue=1, queue_dir="/q", talk_gone=True,
                         attrs=Attrs.of(attrs), facts={"stalled": True})
        self.assertIn("! 渡す待ち受けが居ない（窓口の席の会話がもう居ない。窓の会話が --desk で席に付くまで渡らない）"
                      "（--nudge 窓口 --dry-run で動かし方を見る）", line)

    def test_seat_state_compares_the_window_talk_with_the_seated_talk(self) -> None:
        # 席の会話（company.session）がもう居ないときだけ、窓の会話を席の会話と比べて形を決める。seat_lost と vacant_desk はこの形から言葉を組む
        def seat(head: bool, gone: bool = True, panes: Sequence[tuple[str, str | None]] = (("w1:p1", "s2"),)) -> Department:
            return department(head_office=head, talk_gone=gone, attrs=Attrs.of({"session": "s1"}), panes=[dept_pane(p, agent_session=s) for p, s in panes])
        window = PaneId("w1:p1")
        table = ((seat(True), window, ("desk_other", "s2")),
                 (seat(False), window, ("dept_other", "s2")),
                 (seat(True), None, ("desk_no_window", None)),
                 (seat(True, panes=(("w1:p1", None),)), window, ("desk_unknown", None)),
                 (seat(False), None, (None, None)),   # 部署は attach で戻せば属性の会話に待ち受けが張られる
                 (seat(False, panes=(("w1:p1", None),)), window, (None, None)),
                 (seat(True, panes=(("w1:p1", "s1"),)), window, (None, "s1")),   # 窓の会話が席の会話のまま
                 (seat(True, gone=False), window, (None, "s2")))   # 席の会話が居る
        for dept, pane, want in table:
            with self.subTest(head=dept["head_office"], gone=dept["talk_gone"], pane=pane, panes=dept["panes"]):
                self.assertEqual(unstick.seat_state(dept, pane), want)

    def test_dept_state_decides_one_kind_that_both_the_tree_and_nudge_read(self) -> None:
        # 部署の形は、順番待ちの止まり（stalled → wait_blocks → held）→ 窓に会話が居ない → 手の空いた、受けたタスクを持つ部署 → fine の順で
        # 先に当たった 1 つ。--tree（treelines）と --nudge（nudges.NUDGE）は、どの種類にも手と字を持つ
        task, waiting, done = {"ask": "a0"}, {"ask": "a0", "waiting": "a0", "waiting-why": "答え待ち"}, {"ask": "a0", "delivered": "a0"}
        table: tuple[tuple[DeptLook, dict[str, str], DeptSeen, str], ...] = (({}, done, {"stalled": True, "wait_blocks": ("a0", "w"), "held": "h", "talk_away": True}, "stalled"),
                 ({}, waiting, {"wait_blocks": ("a0", "答え待ち"), "held": "h", "talk_away": True}, "wait_blocks"),
                 ({}, done, {"held": "窓を確かめられない", "talk_away": True}, "held"),
                 ({}, done, {"talk_away": True}, "away_done"),
                 ({}, {}, {"talk_away": True}, "away_done"),
                 ({}, waiting, {"talk_away": True}, "away_waiting"),
                 ({}, task, {"talk_away": True}, "away"),
                 ({}, task, {}, "idle_holder"),   # 窓に会話が居て、受けたタスクを結果報告していない（--nudge は nudge_idle で促す）
                 ({}, waiting, {}, "idle_waiting"),
                 ({"head_office": True}, task, {}, "fine"),   # 本社の窓口は促さない
                 ({}, done, {}, "fine"))
        for extra, attrs, seen, want in table:
            with self.subTest(dept=extra, attrs=attrs, seen=seen):
                kind, x = unstick.dept_state({**extra, "attrs": Attrs.of(attrs)}, {**seen, "queue": 1})
                self.assertEqual(kind, want)
                self.assertIn(kind, nudges.NUDGE)
                self.assertEqual((x["task"], x["away"], x["queue"]), (wake.pending(Attrs.of(attrs)), bool(seen.get("talk_away")), 1))
                line = dept_line(queue=1, queue_dir="/q", attrs=Attrs.of(attrs), facts=seen, head_office=extra.get("head_office", False))
                self.assertEqual("! " in line, kind in unstick.STUCK)   # 止まっている形だけが警告と動かす手を出す
                (self.assertIn if x["away"] else self.assertNotIn)("・会話が居ない", line)
                # 窓に会話が居ない部署に「--nudge で戻す」と出すのは、--nudge が戻す形（止まっている・away）だけ
                (self.assertIn if kind in unstick.STUCK + ("away",) else self.assertNotIn)("--nudge 調べ で戻", line)
        gone: DeptLook = {"talk_gone": True, "head_office": True, "attrs": Attrs.of({**task, "session": "s1"})}
        kind, x = unstick.dept_state(gone, {"stalled": True})
        self.assertEqual((kind, x["holder_gone"], x["seat_vacant"], x["session"]), ("stalled", True, True, "s1"))
        self.assertIn("a0", given(unstick.stuck_text(kind, x)))   # 受けたままのタスクと居ない会話を名指す
        self.assertIn("s1", given(unstick.stuck_text(kind, x)))
        self.assertIsNone(unstick.stuck_text(*unstick.dept_state(gone, {"talk_away": True})))

    def test_held_is_the_last_hold_of_the_place_while_its_watcher_runs(self) -> None:
        # 待ち受けは居るが渡さずに待っている（2026-10-17 の割り振り）。ログのその場所の最後の行が held のときだけ
        cwd = scratch()
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), os.getpid()), "t", 0)
        write_line(self.log, {"id": "a1", "kind": "held", "place": cwd, "session": "s1", "detail": "窓を確かめられない"})
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), cwd))   # 順番待ちが無い
        wakequeue.enqueue(self.inbox, self.place, {"id": AskId("a2"), "line": "a2"})
        self.assertEqual(wake.held(wakequeue.Spot(self.inbox, self.place), cwd), "窓を確かめられない")
        self.assertEqual(wake.held(wakequeue.Spot(self.inbox, self.place), os.path.dirname(cwd) + os.sep + os.path.basename(cwd)),
                         "窓を確かめられない")
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), scratch()))   # ほかの場所の行
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), cwd, Attrs.of({"ask": "a9"})))   # 取ったタスクをまだ結果報告していない（--take）
        self.assertEqual(wake.held(wakequeue.Spot(self.inbox, self.place), cwd, Attrs.of({"ask": "a9"}), gone=True), "窓を確かめられない")   # 受けた会話がもう居ない
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s2"), os.getpid()), "t", 0)
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), cwd))   # 前の会話の行（/clear で会話が替わった）
        wakemark.claim(wakemark.Seat(self.inbox, self.place, self.names, SessionId("s1"), os.getpid()), "t", 0)
        write_line(self.log, {"id": "a1", "kind": "handed", "place": cwd, "session": "s1"})
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), cwd))   # 渡した後
        write_line(self.log, {"id": "a2", "kind": "held", "place": cwd, "session": "s1", "detail": "x"})
        os.unlink(wakemark.mark_path(self.inbox, self.place))
        self.assertIsNone(wake.held(wakequeue.Spot(self.inbox, self.place), cwd))   # 待ち受けが居ないのは stalled の方

    def test_the_tree_shows_why_a_queue_is_held_and_which_attr_is_missing(self) -> None:
        line = dept_line(queue=1, queue_dir="/q", facts={"stalled": False, "held": "窓を確かめられない"})
        self.assertIn("窓を確かめられない", stuck_of(line))   # ログの held の訳を出す
        self.assertIn("--nudge 調べ", line)
        self.assertNotIn("--dry-run", line)
        self.assertNotEqual(stuck_of(line), stuck_of(dept_line(queue=1, queue_dir="/q", facts={"stalled": True})))
        line = dept_line(no_talk_id=True)
        self.assertIn("!", line)
        self.assertIn("company.session", line)   # 無い属性の鍵を名指す
        self.assertNotIn("!", dept_line())

    def test_only_notice_kinds_with_a_text_address_wake_the_talk(self) -> None:
        # 記録の行に字の to を書いても、空の知らせで会話を再開させない（c52730 の 3）
        self.assertTrue(wake.mine({"to": "co/調べ", "kind": "deliver"}, self.names))
        self.assertFalse(wake.mine({"to": "co/調べ", "kind": "moved"}, self.names))
        self.assertFalse(wake.mine({"to": {"name": "調べ"}, "kind": "deliver"}, self.names))

    def test_queue_hands_out_in_the_order_it_was_put(self) -> None:
        for i in ("20261017-000002-bbbbbb", "20261017-000001-aaaaaa"):
            wakequeue.enqueue(self.inbox, self.place, {"id": AskId(i), "line": i})
        self.assertEqual([x["id"] for x in wakequeue.queued(self.inbox, self.place)],
                         ["20261017-000001-aaaaaa", "20261017-000002-bbbbbb"])
        self.assertEqual(given(wakequeue.pull(wakequeue.queued(self.inbox, self.place)[0]))["id"], "20261017-000001-aaaaaa")
        self.assertEqual(len(wakequeue.queued(self.inbox, self.place)), 1)

    def test_half_written_line_waits_for_its_end(self) -> None:
        with open(self.log, "w", encoding="utf-8") as f:
            f.write('{"to": "co/調べ"')
        self.assertEqual(wake.read_new(self.log, 0), ([], 0, []))

    def test_addresses_take_the_name_then_former_names(self) -> None:
        self.assertEqual(wakenames.addresses("co", Attrs.of({"name": "調べ"}), ["前", "調べ"]), ["co/調べ", "co/前"])
        self.assertEqual(wakenames.addresses("co", Attrs.of({}), ["前"]), [])


class HookPlan(HookBase):
    """入口 wake_hook.py: 部署と窓口でだけ待ち、同じ場所の別の会話は待たない。"""

    def test_waits_only_in_a_named_department_and_names_the_company(self) -> None:
        self.assertIsNone(self.seat())
        provision.mark(self.place, self.src, {"role": "作業"}, self.g)
        self.assertIsNone(self.seat())   # 名前が無ければ宛てられない
        provision.mark(self.place, self.src, {"name": "調べ", "former-names": '["前"]'}, self.g)
        got = self.plan()
        self.assertEqual(got["names"], ["co/調べ", "co/前"])
        self.assertEqual(os.path.realpath(got["inbox"]), os.path.realpath(self.inbox))
        self.assertFalse(got["adopt"])

    def test_a_pr_department_waits_like_any_department_and_a_role_less_place_does_not(self) -> None:
        # dispatch が開いた PR の会話は、組み込みの役「PR」の部署（名前 #<番号>）として部署と同じ待ち受けを張る。開いた印だけの
        # 役の無い作業場（前の版が開いた会話の場所）には張らない（2026-12-10 に役の無い会話の待ち受けを消した。タスク 957fdb）
        os.makedirs(self.inbox, exist_ok=True)
        provision.mark(self.place, self.src, {"opened": "pr"}, self.g)   # 前の版の開いた印
        self.assertIsNone(self.seat())
        provision.mark(self.place, self.src, {"role": role.PR, "name": "#3"}, self.g)
        got = self.plan()
        self.assertEqual(got["names"], ["co/#3"])
        self.assertNotIn("plain", got)

    def test_the_desk_needs_its_conversation_id(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口"}, self.g)
        self.assertIsNone(self.seat(cwd=self.src))   # 代表の clone のほかの会話に横取りさせない
        provision.mark(self.src, self.src, {"session": "s1"}, self.g)
        self.assertEqual(self.plan(cwd=self.src)["names"], ["co/窓口"])

    # /clear・resume の後の会話の始まりでは、役の本文のフックと待ち受けのフックが並んで走る。待ち受けの親はフックごとに違うシェルなので、
    # 前の待ち受けの印の親では見分けられない。役の本文のフックが属性の会話の id を書き直す前に待ち受けが属性を読んでも、同じ決まり
    # （roleseat.renews）で決める（2026-12-08 の点検・見渡しは、待ち受けが張られず /clear が十数秒ごとに打ち直された。タスク 267afc）
    def start(self, source: StartSource, cwd: str | None = None, env: Mapping[str, str] | None = None,
              same: Callable[[str | None], bool] = lambda pid: False) -> tuple[WakePlan | None, bool]:
        """会話 s9 の始まり（source）の待ち受けの plan と、役の本文のフックの決まり renews の答え。"""
        cwd, env = cwd or self.place, env or self.env
        payload: Payload = {"cwd": cwd, "session_id": SessionId("s9"), "hook_event_name": "SessionStart", "source": source}
        return (wake_hook.plan(payload, env=env, parent=lambda: 8, same=same),
                roleseat.renews(payload, cwd, Attrs.of(self.g.worktree_attrs(cwd)), env, lambda a: same(a.pid)))

    def test_a_restarted_department_talk_is_followed_whichever_hook_reads_first(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        for source in roleseat.RENEWED:
            got, renews = self.start(source)
            self.assertTrue(given(got)["adopt"])
            self.assertTrue(renews)   # 役の本文のフックも同じ答え

    def test_another_talk_at_the_place_does_not_wait_whatever_the_mark_says(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        self.assertIsNone(self.seat(sid="s9"))   # 同じ場所で開いた別の会話のターンの終わり
        wakemark.claim(wakemark.Seat(self.inbox, self.g.admin_dir(self.place), ["co/調べ"], SessionId("s1"), 7), "t", 0)
        self.assertIsNone(self.seat(sid="s9"))   # 印の親が同じでも、やり直しの始まりでない会話は待たない
        with swap(chat, "sessions", chat.sessions)(lambda *a, **k: [{"sessionId": "s1", "pid": 10, "state": "working"}]):
            self.assertEqual(self.start("startup"), (None, False))   # 部署の会話が動いている場所で起動した別の会話

    # 決まり: 部署の作業場で新しく起動した会話は、属性の会話がもう動いていないと会話の一覧で分かったときだけ席を取る。役の本文のフック
    # （seated）が部署の役の本文を足す会話と、待ち受けが張られる会話をそろえる。一覧が読めなければ取らない（2026-12-21、my_notes の
    # 部署 ABCD で、止まった裏の会話の後に窓で起動し直した会話が、役の本文を受けて部署として動いたのに、待ち受けが張られなかった）
    def test_a_new_talk_takes_the_seat_only_when_the_recorded_talk_is_known_gone(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "job": "j1", "account": "a"}, self.g)
        attrs = self.g.worktree_attrs(self.place)
        payload: Payload = {"cwd": self.place, "session_id": SessionId("s9"), "hook_event_name": "SessionStart", "source": "startup"}

        def start(listed: list[Session] | Exception) -> tuple[WakePlan | None, bool, bool]:
            def sessions(*a: object, **k: object) -> list[Session]:
                if isinstance(listed, Exception):
                    raise listed
                return listed
            with swap(chat, "sessions", chat.sessions)(sessions):
                got, renews = self.start("startup")
                return got, renews, roleseat.seated(payload, self.place, Attrs.of(attrs), env=self.env)
        alive: list[Session] = [{"sessionId": SessionId("s1"), "pid": 10, "state": "working"}]
        gones: tuple[list[Session], ...] = ([], [{**alive[0], "state": "stopped"}], [{"sessionId": SessionId("s7"), "pid": 11, "status": "idle"}])
        for gone in gones:
            got, renews, seated = start(gone)
            self.assertTrue(given(got)["adopt"] and renews and seated, gone)   # 役の本文を受ける会話が席も取る
        self.assertEqual(start(alive)[:2], (None, False))
        self.assertEqual(start(chat.Error("読めない"))[:2], (None, False))   # 分からなければ動いている部署の会話から席を奪わない
        self.assertEqual(start(OSError("claude が無い"))[:2], (None, False))
        # 席を取った新しい会話は手で起動した会話（roleseat.hand_seat。機械は起動の前に前の会話の id を消す）。前の会話の裏の短い id を
        # 残さず（裏でない会話なら無し。--move と落ちた部署の戻しが前の会話を指さない）、起動した設定は機械が知らないので起動した値と
        # 前の会話で起動し直さずに残した値を消し（区切りで会社の形の設定で起動し直す）、アカウントはこの会話の物にする（どのアカウントの
        # コマンドで起動してもよい）。部署だけの値（company.model・company.move-to）は書き替えない。やり直しは会話の id だけを替える
        p3 = config.Account("p3", "claude-p3", "/x/p3")
        hand = {"session": "s9", wakenames.LAUNCHED: None, wakenames.RESTART_KEPT: None}
        with swap(roleseat, "_accounts", roleseat._accounts)(lambda *a: (p3,)):
            self.assertEqual(roleseat.seat_marks(payload, Attrs.of(attrs), {}), {**hand, "job": None})   # 設定に無いアカウントなら替えない
            self.assertEqual(roleseat.seat_marks(payload, Attrs.of(attrs), {chat.JOB_ENV: "/x/jobs/k2", chat.CONFIG_ENV: "/x/p3"}),
                             {**hand, "job": "k2", "account": "p3"})
        self.assertEqual(roleseat.seat_marks({**payload, "source": "clear"}, Attrs.of(attrs), {}), {"session": "s9", "job": "j1"})

    def test_a_new_talk_does_not_take_the_desk_seat(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s1", "pid": "7"}, self.g)
        with swap(chat, "sessions", chat.sessions)(lambda *a, **k: []):
            self.assertEqual(self.start("startup", cwd=self.src), (None, False))   # 窓口の席は --desk で取る

    def test_a_stood_down_second_talk_does_not_take_the_seat_on_clear(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        job = scratch()
        pathlib.Path(job, roleseat.STANDDOWN).write_text("2 本目", encoding="utf-8")
        self.assertEqual(self.start("clear", env={**self.env, chat.JOB_ENV: job}), (None, False))
        with swap(chat, "sessions", chat.sessions)(lambda *a, **k: []):
            self.assertEqual(self.start("startup", env={**self.env, chat.JOB_ENV: job}), (None, False))   # 属性の会話が止まっていても

    # 部署の会話が Bash から起動した入れ子の claude -p（takt の子など）は、同じ作業場で別の処理として動く。takt は段ごとに子の会話を
    # resume で続けるので、始まりの source だけでは部署の会話のやり直しと見分けられず、子が属性の id を書き直した（2026-12-17、タスク 94f04f）。
    # 決まり: 属性の会話がこの会話の処理（CLAUDE_PID）と別の処理でまだ動いていれば、どの始まりでも席を取らず、役の本文も足さない
    def test_a_talk_in_another_process_does_not_take_the_seat_while_the_department_talk_runs(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "account": "a"}, self.g)
        attrs = self.g.worktree_attrs(self.place)

        def start(source: StartSource, mine: str | None, listed: list[Session]) -> tuple[WakePlan | None, bool, bool]:
            env = {**self.env, **({chat.PID_ENV: mine} if mine else {})}
            payload: Payload = {"cwd": self.place, "session_id": SessionId("s9"), "hook_event_name": "SessionStart", "source": source}
            with swap(chat, "sessions", chat.sessions)(lambda *a, **k: listed):
                got, renews = self.start(source, env=env)
                return got, renews, roleseat.seated(payload, self.place, Attrs.of(attrs), env=env)
        running: list[Session] = [{"sessionId": SessionId("s1"), "pid": 10, "state": "working"}]
        sources: tuple[StartSource, ...] = (*roleseat.RENEWED, "startup")
        for source in sources:
            self.assertEqual(start(source, "20", running), (None, False, False), source)   # 部署の会話は処理 10 で動いている
        for source in roleseat.RENEWED:
            got, renews, seated = start(source, "10", running)   # 同じ処理の /clear・compact（一覧が前の id を残していても）
            self.assertTrue(given(got)["adopt"] and renews and seated, source)
            got, renews, seated = start(source, "20", [{**running[0], "state": "stopped"}])   # 前の会話の処理が終わった後の resume
            self.assertTrue(given(got)["adopt"] and renews and seated, source)
            got, renews, seated = start(source, None, running)   # 処理の番号の無い版の Claude Code は前からの扱い
            self.assertTrue(given(got)["adopt"] and renews and seated, source)

    def test_the_desk_follows_a_clear_only_in_the_process_desk_recorded(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s1", "pid": "7"}, self.g)
        got, renews = self.start("clear", cwd=self.src, same=lambda pid: pid == "7")
        self.assertTrue(given(got)["adopt"] and renews)
        self.assertEqual(self.start("clear", cwd=self.src), (None, False))   # 持ち主のほかの会話に窓口の待ち受けを横取りさせない

    def test_the_desk_follows_a_clear_in_its_own_process_without_the_mark(self) -> None:
        # 窓口の /clear で前の待ち受けが TERM を受けて印を消しても、--desk が書いた会話の処理の会話なら続きと見る
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s1", "pid": "7"}, self.g)
        self.assertIsNone(self.seat(sid="s9", cwd=self.src))   # 会話の処理が違う（持ち主のほかの会話）
        self.assertTrue(self.plan(sid="s9", cwd=self.src, same=lambda pid: pid == "7")["adopt"])
        # 部署は印で見分ける（部署の場所には会話の処理の番号が無い。--desk は部署の worktree で止まり、写った物は --task が消す）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        self.assertIsNone(self.seat(sid="s9", same=lambda pid: True))

    def vacant_seat(self) -> tuple[GitDir, Callable[..., WakePlan | None]]:
        """窓口の会話が終わった本社（席の会話の処理は死んでいる）。場所と、席の無い会話の待ち受けの計画 vacant(...) を返す。"""
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s1", "pid": str(dead_pid())}, self.g)
        place = self.g.admin_dir(self.src)

        def vacant(sid: str = "s9", running: Callable[[str | None], bool] | None = lambda pid: False, cwd: str | None = None,
                   attrs_of: deptattrs.Reader | None = None) -> WakePlan | None:
            kw = {"attrs_of": attrs_of} if attrs_of else {}
            return wake_vacant.vacant_plan({"cwd": cwd or self.src, "session_id": SessionId(sid)}, env=self.env, parent=lambda: 8,
                                         running=running, **kw)
        return place, vacant

    def vacant_watch(self, got: WakePlan) -> Callable[..., tuple[int, str]]:
        """席の無い会話の待ち受け（wake_vacant.watch_vacant）を 1 回回す watch(...)。終わりの値と、会話へ言った字を返す。"""
        def watch(window: Window | None = None, pause: Callable[[float], object] = lambda s: None, attrs_of: deptattrs.Reader | None = None,
                  now: Callable[[], float] = time.time) -> tuple[int, str]:
            err = io.StringIO()
            kw = {"attrs_of": attrs_of} if attrs_of else {}
            code = wake_vacant.watch_vacant(got, err, keys.Hands(window or Window(self.src), lambda: ME),
                                            wake.Clock(now=now, pause=pause, parent=lambda: 8), **kw)
            return code, err.getvalue()
        return watch

    def vacant_ready(self) -> tuple[GitDir, WakePlan, Callable[..., tuple[int, str]]]:
        """席が空いて受信箱が在り、待ち受けの計画が出る所まで進める。場所・計画 got・watch を返す。"""
        place, vacant = self.vacant_seat()
        os.makedirs(self.inbox, exist_ok=True)
        got = vacant()
        return place, given(got), self.vacant_watch(given(got))

    @unittest.skipIf(os.name == "nt", "Windows は会話の処理が動いているかを見る口が無く、席の空いた本社の待ち受けを張らない（vacant_plan が None）")
    def test_a_vacant_desk_seat_wakes_the_unseated_talk_once_per_id_without_handing(self) -> None:
        # 窓口の会話が終わり、同じ窓で起動した席の無い会話には、窓口宛ての物が届いたら席が空いていると知らせて会話を再開させる。
        # 渡さず、窓にも打たない（タスク番号 cbc737。2026-11-28 の example-app の本社）
        place, vacant = self.vacant_seat()
        self.assertIsNone(self.seat(sid="s9", cwd=self.src))   # 席の無い会話に窓口の待ち受けは張らない（今までどおり）
        self.assertIsNone(vacant())   # 会社の受信箱がまだ無い（誰も頼んでいない）
        os.makedirs(self.inbox, exist_ok=True)
        self.assertIsNone(vacant(running=lambda pid: True))   # 席の会話の処理がまだ動いている
        self.assertIsNone(vacant(sid="s1"))   # 席の会話そのもの
        self.assertIsNone(vacant(attrs_of=lambda cwd: Attrs.of({"role": "窓口", "name": "窓口", "session": "s1"})))   # 処理の番号の無い席
        # 部署の場所（本社の clone でない worktree）の会話には張らない
        self.assertIsNone(vacant(cwd=self.place, attrs_of=lambda cwd: Attrs.of({"role": "作業", "name": "調べ", "session": "s1", "pid": "7"})))
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/窓口"], SessionId("s1"), os.getpid()), "t", time.time())
        self.assertIsNone(vacant())   # 席の待ち受けの印の会話が生きている
        os.remove(wakemark.mark_path(self.inbox, place))
        got = vacant()
        self.assertEqual((given(got)["names"], given(got)["desk"], given(got)["seat"], given(got)["session"], given(got)["owner"]), (["co/窓口"], "窓口", "s1", "s9", 8))
        self.assertEqual(os.path.realpath(given(got)["place"]), os.path.realpath(place))

    @unittest.skipIf(os.name == "nt", "Windows は会話の処理が動いているかを見る口が無く、席の空いた本社の待ち受けを張らない（vacant_plan が None）")
    def test_a_vacant_desk_seat_wakes_the_unseated_talk_once_per_id_without_handing_a_window_not_in_front(self) -> None:
        place, got, watch = self.vacant_ready()
        self.assertEqual(watch(window=Window(self.src, front=[{"pid": ME + 1, "argv": ["claude"]}]))[0], 0)   # 窓の前に居ない会話

    @unittest.skipIf(os.name == "nt", "Windows は会話の処理が動いているかを見る口が無く、席の空いた本社の待ち受けを張らない（vacant_plan が None）")
    def test_a_vacant_desk_seat_wakes_the_unseated_talk_once_per_id_without_handing_a_notice_wakes_once_per_id(self) -> None:
        place, got, watch = self.vacant_ready()
        wakequeue.enqueue(self.inbox, place, {"id": AskId("a1")})
        window = Window(self.src)
        code, said = watch(window)
        self.assertEqual(code, 2)
        self.assertIn("New ones arrived: a1 (1 ask(s) wait in the queue)", said)
        self.assertIn("--desk", said)
        self.assertEqual(window.writes, [])   # 窓には打たない
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, place)], ["a1"])   # 渡さない
        self.assertEqual(wakestate.read_vacant(self.inbox, place)["told"], ["a1"])
        self.assertIsNone(wakemark.read_mark(self.inbox, place))   # 渡す待ち受けの印は書かない（送る側が渡す待ち受けと数えない）
        # 同じタスク番号は 2 度知らせず、ログに足された窓口宛ての知らせで再開させる
        log = os.path.join(self.inbox, wakenames.LOG)
        said_once: list[int] = []

        def say(seconds: float) -> None:
            if not said_once:
                said_once.append(1)
                write_line(log, {"id": "n1", "kind": "say", "to": "co/窓口"})
                write_line(log, {"id": "x1", "kind": "say", "to": "co/ほか"})
        code, said = watch(pause=say)
        self.assertEqual(code, 2)
        self.assertIn("New ones arrived: n1 (", said)
        self.assertEqual(wakestate.read_vacant(self.inbox, place)["told"], ["a1", "n1"])

    @unittest.skipIf(os.name == "nt", "Windows は会話の処理が動いているかを見る口が無く、席の空いた本社の待ち受けを張らない（vacant_plan が None）")
    def test_a_vacant_desk_seat_wakes_the_unseated_talk_once_per_id_without_handing_it_stops_on_a_prompt_or_a_seated_talk(self) -> None:
        place, got, watch = self.vacant_ready()
        wakequeue.enqueue(self.inbox, place, {"id": AskId("a1")})
        self.assertEqual(watch(Window(self.src))[0], 2)   # a1 を知らせ済みにする（前の試験の続きの状態）
        # 人の文でターンが始まったら止まる（--pause）。席に会話が付いたら抜ける
        with swap(wake_vacant, "vacant_plan", wake_vacant.vacant_plan)(lambda payload, *rest, **named: got):
            self.assertEqual(watch(pause=lambda s: wake_hook.pause_here({"cwd": self.src, "session_id": SessionId("s9")}))[0], 0)
        self.assertEqual(wakestate.read_vacant(self.inbox, place)["token"], "paused")
        clock = [1000.0]

        def tick(seconds: float) -> None:
            clock[0] += wake.BEAT
        self.assertEqual(watch(pause=tick, now=lambda: clock[0], attrs_of=lambda cwd: Attrs.of({"session": "s9"}))[0], 0)

    def test_a_vacant_desk_seat_is_not_watched_on_windows(self) -> None:
        # Windows では席の会話の処理が動いているかを見られない（chat_proc.running がいつも偽）ので、席が空いたと見ずに張らない
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s1", "pid": "7"}, self.g)
        os.makedirs(self.inbox, exist_ok=True)
        def vacant(posix: bool) -> WakePlan | None:
            return wake_vacant.vacant_plan({"cwd": self.src, "session_id": SessionId("s9")}, env=self.env, parent=lambda: 8,
                                           running=(lambda pid: False) if posix else None)
        self.assertIsNotNone(vacant(True))   # 同じ形でも POSIX では席が空いたと見る
        self.assertIsNone(vacant(False))

    def test_a_fresh_department_is_not_cleared_while_an_ask_it_made_has_no_answer(self) -> None:
        # 受けたタスクも、そこから出した子のタスクも全部閉じたターンの終わりに空にする（持ち主の承認 dc0aa2。標準 6c364c が子の結果報告を待つ間）
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        w = self.emptied()
        self.assertIsNone(self.checker(window=w)())   # 子の回答待ち: 空にしない
        self.assertEqual(w.writes, [])
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d1"), "ask": AskId("c1"), "status": "sent"})   # 子の結果報告が届いた
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker(window=w)(), ("end", None))   # 空にした（空にした後の待ち受けが次のタスクを渡す）
        self.assertEqual(w.writes[0], keys.CLEAR)

    def test_a_fresh_department_waiting_on_a_child_hands_the_next_ask_to_the_same_conversation(self) -> None:
        # 子の回答待ちで順番待ちを止めると、子の先が自分の回答待ちのときに輪になり、何時間も止まった（2026-10-18 の割り振り・見渡し）。
        # 空にはせず（子の返事をこの会話で受ける）、次のタスクを渡し、空にしない訳を頭に付ける
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH, "session": "s1"}, self.g)
        deliver.log(self.inbox, {"kind": "handed", "id": AskId("a0"), "at": 0, "place": self.place})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place, "session": SessionId("s1")}, "to": {"company": "co", "name": "点検"}})
        self.put("a1")
        w = self.emptied()
        tried: list[str] = []
        kind, text = given(wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(w, lambda: ME),
                                        wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                        wake_handoff.Handoff(key_of=lambda cwd, a: "other"), placeattrs.Sight(now=lambda: 5))())
        self.assertEqual(tried, [], "起動し直すと、子の返事を受ける会話が居なくなる")
        self.assertEqual(kind, "wake")
        self.assertTrue(given(text).endswith("タスクです（タスク番号 a1）"))
        self.assertEqual(w.writes, [], "子の返事を受ける会話を空にしない")
        handed = [r for r in deliver.records(self.inbox) if r.get("kind") == "handed"]
        self.assertIn("タスク番号 c1", handed[-1]["kept"])
        # 空にしない訳（ログの kept と同じ物）を、タスクの文より前の行で会話に添える
        self.assertIn(handed[-1]["kept"], given(text).splitlines()[0])
        self.assertNotIn("a1", given(text).splitlines()[0])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "held"], [])
        # 次のタスクを受けた後も、同じ会話が前のタスクで出した子は数える
        self.assertEqual(wake_knot.open_children(self.plan(), Attrs.of(self.g.worktree_attrs(self.place))), ["c1"])
        provision.mark(self.place, self.src, {"session": "s2"}, self.g)   # compact・resume で会話の id が替わっても数える
        self.assertEqual(wake_knot.open_children(self.plan(sid="s2"), Attrs.of(self.g.worktree_attrs(self.place))), ["c1"])
        # 空にしてから渡したタスク（kept の無い handed）より前の物は、前の会話の子なので数えない
        deliver.log(self.inbox, {"kind": "handed", "id": AskId("a2"), "at": 9, "place": self.place, "session": SessionId("s3")})
        provision.mark(self.place, self.src, {"session": "s3", "ask": "a2"}, self.g)
        self.assertEqual(wake_knot.open_children(self.plan(sid="s3"), Attrs.of(self.g.worktree_attrs(self.place))), [])

    def test_children_count_only_since_the_ask_and_close_only_in_what_the_waiter_has_read(self) -> None:
        attrs = {"name": "調べ", "ask": "a0"}
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        got = self.plan()

        def log(r: LogRow) -> None:
            deliver.log(self.inbox, r)
        log({"kind": "ask", "id": AskId("old"), "status": "queued", "at": 1, "from": {"name": "調べ", "place": self.place}})   # 前の会話の古いタスク
        log({"kind": "handed", "id": AskId("a0"), "at": 5, "place": self.place})
        log({"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 6, "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}})
        self.assertEqual(wake_knot.open_children(got, Attrs.of(attrs)), ["c1"])   # 今のタスクを受けた後の物だけ（作業場の下のフォルダも）
        place = self.g.admin_dir(self.place)
        size = os.path.getsize(os.path.join(self.inbox, wakenames.LOG))
        os.makedirs(os.path.dirname(wakestate.pos_path(self.inbox, place)), exist_ok=True)
        pathlib.Path(wakestate.pos_path(self.inbox, place)).write_text(str(size))   # 待ち受けはここまで読んだ
        log({"kind": "deliver", "id": AskId("d1"), "ask": AskId("c1"), "status": "sent", "at": 7})
        self.assertEqual(wake_knot.open_children(got, Attrs.of(attrs), read=wake_handoff.read_part(got)), ["c1"])   # 返事をまだ会話が受けていない
        pathlib.Path(wakestate.pos_path(self.inbox, place)).write_text(str(os.path.getsize(os.path.join(self.inbox, wakenames.LOG))))
        self.assertEqual(wake_knot.open_children(got, Attrs.of(attrs), read=wake_handoff.read_part(got)), [])


if __name__ == "__main__":
    unittest.main()
