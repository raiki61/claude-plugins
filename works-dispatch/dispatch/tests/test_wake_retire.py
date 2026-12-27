"""終えた部署の片付け（retire）・窓の見つけ方・待ち受けの版の引き継ぎ・フックの宣言（wake_hook.py）と、入口を別の処理として起動する試験。"""

from __future__ import annotations

import io
from taskcore.ids import AskId, SessionId
import wake_wait
import itertools
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from .portstubs import swap
from . import DISPATCH
from .gitworld import git
import gitx
import health
import inboxio
import placeattrs
import role_hook
import wake_check
import wake_hook
import wake_warm
import wake_window
import wake_spawn
import windows
import wakemark
import wakenames
import wakequeue
import wakestate
from ports import chat
from nodes import deliver, keys, provision, role, wake
from . import scratch
from .wake_cases import write_line, ME, Window, HookBase
from .typed import given, noted, pane, wake_plan

if typing.TYPE_CHECKING:
    from porttypes import Proc
    from porttypes import Payload
    from collections.abc import Callable, MutableMapping
    from contextlib import AbstractContextManager
    from typing import Any
    from porttypes import Pane
    from waketypes import Spawn, Verdict
    from wake_wait import Jump


def no_jump(*_: object) -> typing.NoReturn:
    """呼ばれないはずの、替わる口。"""
    raise ZeroDivisionError("division by zero")


class HookRetire(HookBase):
    """終えた部署の片付け・窓・版の引き継ぎ・フックの宣言。"""

    def spawner(self, fail: OSError | None = None) -> tuple[list[tuple[list[str], dict[str, typing.Any]]], Spawn]:
        seen: list[tuple[list[str], dict[str, Any]]] = []

        def spawn(argv: list[str], **kw: Any) -> subprocess.Popen[Any]:
            if fail:
                raise fail
            seen.append((argv, kw))
            return mock.Mock(spec=subprocess.Popen)
        return seen, spawn

    def test_a_finished_department_starts_retire_apart_from_the_talk_at_the_end_of_the_turn(self) -> None:
        # 畳む部署が終わりと印した（--done）ターンの終わりに、印を外し、--retire を会話から切り離して走らせる（会話を止めるので待たない）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH, wakenames.FINISHED: "s1"}, self.g)
        seen, spawn = self.spawner()
        w = Window(self.place)
        got = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(w), wake_spawn.Runs(spawn=spawn),
                                 sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(got(), ("end", None))
        [(argv, kw)] = seen
        self.assertEqual(argv[1:2] + argv[3:], ["-u", "--retire", "co/調べ"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(os.path.realpath(kw["cwd"]), os.path.realpath(self.src))   # 消える部署の場所の外で走らせる
        self.assertTrue(kw["stdout"].name.startswith(os.path.join(self.inbox, wake_spawn.RETIRES)))
        self.assertEqual(w.writes, [], "fresh の部署でも /clear は打たない（空にすると印の会話が居なくなる）")
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))   # 印は 1 度で外れる

    @unittest.skipIf(os.name == "nt", "切り離す殻は POSIX だけ")
    def test_retire_apart_from_the_talk_writes_its_exit_code(self) -> None:
        # 切り離した --retire の終わりの値を .done に書く（0 でなければ --tree と --todo が出す。前は出力のログしか残らなかった）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        got = wake_plan(self.place, self.inbox, root=self.src)

        def spawn(argv: list[str], **kw: Any) -> subprocess.Popen[Any]:   # --retire の代わりに、終わりの値 3 で終わる物を殻で走らせる
            return subprocess.Popen(argv[:argv.index(sys.executable)] + ["/bin/sh", "-c", "echo gone; exit 3"], **kw)
        self.assertTrue(wake_spawn.retire_later(got, Attrs.of({"name": "調べ"}), wake_spawn.Spawner(spawn, now=lambda: 7, detach=True)))
        done = os.path.join(self.inbox, wake_spawn.RETIRES, "調べ-7.done")
        for _ in range(100):
            if os.path.isfile(done) and open(done).read().strip():
                break
            time.sleep(0.05)
        self.assertEqual(open(done).read().strip(), "3")
        self.assertIn("終わりの値 3", "\n".join(health.background(self.inbox, 8)))

    def test_a_finished_mark_waits_for_delivery_background_work_and_the_stop_of_the_turn(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", wakenames.FINISHED: "s1"}, self.g)
        seen, spawn = self.spawner()

        def check(payload: Payload) -> Verdict | None:
            return wake_check.checker(wakestate.Turn(self.plan(), payload), keys.Hands(Window(self.place)), wake_spawn.Runs(spawn=spawn),
                                      sight=placeattrs.Sight(now=lambda: 5))()
        self.assertIsNone(check({"hook_event_name": "Stop"}))   # a0 を結果報告していない
        provision.mark(self.place, self.src, {"delivered": "a0"}, self.g)
        log = os.path.join(scratch(), "t.jsonl")
        write_line(log, {"type": "assistant", "message": {"content": "done"}})
        self.assertEqual(check({"hook_event_name": "Stop", "transcript_path": log, "background_tasks": [{"id": "b"}]}),
                         wake.HOLD)   # 裏の処理が残る（見直す）
        self.assertIsNone(check({"hook_event_name": "SessionStart"}))   # ターンの終わりでない
        self.assertEqual(seen, [])
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.FINISHED], "s1")

    def test_a_finished_department_retires_after_the_grace_when_background_work_does_not_end(self) -> None:
        # 終わらない裏の処理（入力を待つ cat など）を残すと、終わりの知らせのターンが来ない。猶予を過ぎたら会話ごと止めて畳む
        # （タスク番号 471732。前は見送ったまま誰も畳まず、約 1 日残った）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              wakenames.FINISHED: "s1"}, self.g)
        seen, spawn = self.spawner()
        clock = [100.0]
        log = os.path.join(scratch(), "t.jsonl")
        write_line(log, {"type": "assistant", "message": {"content": "done"}})
        payload: Payload = {"hook_event_name": "Stop", "transcript_path": log, "background_tasks": [{"id": "b1", "status": "running"}]}
        check = wake_check.checker(wakestate.Turn(self.plan(), payload), keys.Hands(Window(self.place)), wake_spawn.Runs(spawn=spawn),
                                   sight=placeattrs.Sight(now=lambda: clock[0]))
        self.assertEqual(check(), wake.HOLD)
        clock[0] += wakestate.STOP_GRACE - 1
        self.assertEqual(check(), wake.HOLD)
        self.assertEqual(seen, [])
        clock[0] += 1
        self.assertEqual(check(), ("end", None))
        [(argv, _)] = seen
        self.assertEqual(argv[3:], ["--retire", "co/調べ"])
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") == "retiring"]
        self.assertEqual([(r["status"], r["tasks"]) for r in rows], [("waiting", ["b1"]), ("late", ["b1"])])

    def test_a_talk_that_moves_while_waiting_to_retire_is_left_to_its_own_turn_end(self) -> None:
        # 待つ間に裏の処理の終わりの知らせで次のターンが始まったら、古い待ち受けは動いている会話を止めない（そのターンの終わりの
        # 待ち受けが、今の裏の処理の一覧で決める）。会話の記録の場所が分からなければ待たない（前と同じく次のターンの終わりに任せる）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              wakenames.FINISHED: "s1"}, self.g)
        seen, spawn = self.spawner()
        clock = [100.0]
        log = os.path.join(scratch(), "t.jsonl")
        write_line(log, {"type": "assistant", "message": {"content": "done"}})
        tasks = [{"id": "b1", "status": "running"}]
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "transcript_path": log, "background_tasks": tasks}),
                                   keys.Hands(Window(self.place)), wake_spawn.Runs(spawn=spawn),
                                   sight=placeattrs.Sight(now=lambda: clock[0]))
        self.assertEqual(check(), wake.HOLD)
        write_line(log, {"type": "user", "message": {"content": "<task-notification>"}})
        clock[0] += wakestate.STOP_GRACE
        self.assertIsNone(check())
        self.assertIsNone(check())
        self.assertEqual(seen, [])
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.FINISHED], "s1")   # 次のターンの終わりの待ち受けが畳む
        blind = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "background_tasks": tasks}),
                                   keys.Hands(Window(self.place)), wake_spawn.Runs(spawn=spawn),
                                   sight=placeattrs.Sight(now=lambda: clock[0]))
        self.assertIsNone(blind())
        self.assertEqual(seen, [])

    def test_a_finished_mark_taken_off_while_waiting_on_background_work_stops_the_wait(self) -> None:
        # 待つ間に人の文で印が外れたら、畳まず、空にもしない（次のターンの終わりに任せる）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH, wakenames.FINISHED: "s1"}, self.g)
        seen, spawn = self.spawner()
        clock = [100.0]
        w = Window(self.place)
        log = os.path.join(scratch(), "t.jsonl")
        write_line(log, {"type": "assistant", "message": {"content": "done"}})
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "transcript_path": log, "background_tasks": [{"id": "b1"}]}),
                                   keys.Hands(w), wake_spawn.Runs(spawn=spawn), sight=placeattrs.Sight(now=lambda: clock[0]))
        self.assertEqual(check(), wake.HOLD)
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s1")})
        clock[0] += wakestate.STOP_GRACE
        self.assertIsNone(check())
        self.assertEqual((seen, w.writes), ([], []))

    def test_a_queued_ask_is_handed_instead_of_retiring_and_takes_the_mark_off(self) -> None:
        # 終わりと印した後に追いのタスクが積まれたら、畳まずに渡す（終わりは、そのタスクを済ませてから印し直す）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              wakenames.FINISHED: "s1"}, self.g)
        self.put("a1")
        seen, spawn = self.spawner()
        got = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place)),
                                 wake_spawn.Runs(spawn=spawn), sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(got(), ("wake", "タスクです（タスク番号 a1）"))
        self.assertEqual(seen, [])
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))

    def test_a_retire_that_cannot_start_leaves_the_room_with_the_reason(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", wakenames.FINISHED: "s1"}, self.g)
        _, spawn = self.spawner(fail=OSError("no python"))
        got = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place)),
                                 wake_spawn.Runs(spawn=spawn), sight=placeattrs.Sight(now=lambda: 5))
        self.assertIsNone(got())
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(wakenames.FINISHED, attrs)   # 打ち直しはしない
        self.assertIn("no python", attrs[wakenames.RETIRE_KEPT])

    def test_a_typed_prompt_takes_the_finished_mark_off(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", wakenames.FINISHED: "s1"}, self.g)
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s9")})
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.FINISHED], "s1")
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s1")})
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))

    def test_the_window_is_the_pane_of_this_talk_when_the_place_has_several(self) -> None:
        # 本社には持ち主のほかの会話も居るので、ペインの会話の印で窓口の窓を決める
        class Many(Window):
            def panes(self) -> list[Pane]:
                return [pane("p1", cwd=self.cwd, agent="claude", agent_session="s0"),
                        pane("p2", cwd=self.cwd, agent="claude", agent_session="s1")]
        self.assertEqual(windows.own_pane(self.place, SessionId("s1"), Many(self.place).panes()), "p2")
        self.assertIsNone(windows.own_pane(self.place, SessionId("s7"), Many(self.place).panes()))   # 結べなければ打たない
        self.assertEqual(windows.own_pane(self.place, SessionId("s7"), Window(self.place).panes()), "p1")   # 場所に 1 つなら、それ

    def test_clear_goes_only_to_a_window_where_this_talk_is_seen_running(self) -> None:
        # 会話を消す打ち込みは、窓の前のプロセスにこの会話が居ると確かめたときだけ打つ（印も、場所だけの代わりも使わない）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a1", "delivered": "a1", "fresh": role.FRESH,
                                              "job": "abcd1234"}, self.g)
        stranger = Window(self.place, front=[{"pid": ME + 1, "argv": ["claude"]}])
        stranger.panes = lambda: [pane("p1", cwd=self.place, agent="claude", agent_session="s1")]
        self.assertEqual(self.checker(window=stranger)(), wake.HOLD)   # 印が合っても、前に居るのが別の会話なら打たない
        self.assertEqual(stranger.writes, [])
        attached = Window(self.place, front=[{"pid": ME + 1, "argv": ["claude", "attach", "abcd1234"]}])   # 裏の会話を開いた窓
        self.assertEqual(wake_window.talk_window(self.place, attached, [ME], ["abcd1234"]), "p1")
        self.assertIsNone(wake_window.talk_window(self.place, attached, [ME], ["zzzz9999"]))
        no_pid = Window(self.place, front=[typing.cast("Proc", {"argv": ["claude"]})])   # 処理の番号の無い行（Windows では自分の番号も取れない）
        self.assertIsNone(wake_window.talk_window(self.place, no_pid, [None], []))

    def test_the_window_attached_to_this_job_is_found_even_when_the_job_attr_is_old(self) -> None:
        # 裏の会話を起動し直すと短い id が替わる（2026-10-17 の割り振り: 属性は a5b0bc07、窓は 8c4a1102 に attach、会話の id は
        # 081f72dd）。フックが継ぐ CLAUDE_JOB_DIR の名前で窓を確かめ、属性も書き直す
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a1", "delivered": "a1", "fresh": role.FRESH,
                                              "job": "a5b0bc07"}, self.g)
        self.put("a2")
        self.env["CLAUDE_JOB_DIR"] = "/home/u/.claude/jobs/8c4a1102/"
        got = self.plan()
        self.assertEqual(got["job"], "8c4a1102")
        attached = self.emptied()
        attached.front = [{"pid": ME + 1, "argv": ["claude", "attach", "8c4a1102"]}]
        verdict = wake_check.checker(wakestate.Turn(got, {"hook_event_name": "Stop"}), keys.Hands(attached, lambda: ME),
                                     sight=placeattrs.Sight(now=lambda: 5))()
        self.assertEqual(verdict, ("end", None))   # 空にした（空にした後の待ち受けが渡す）
        self.assertEqual(attached.writes, [keys.CLEAR])
        wake_wait.keep_job(got)
        self.assertEqual(self.g.worktree_attrs(self.place)["job"], "8c4a1102")
        self.assertIsNone(chat.job_of({}))   # 裏の会話でなければ無い

    def test_a_pane_of_another_place_is_not_the_window_even_with_this_talk_mark(self) -> None:
        # herdr の印は別の部署の会話の id のまま残ることがある（2026-10-17 に my_notes で、ノートの手入れの待ち受けが印の合った
        # 調べものの窓に /clear を打った）。場所の違う窓は、印が合っても打ち先にしない
        other = scratch()

        class Stale(Window):
            def panes(self) -> list[Pane]:
                return [pane("p9", cwd=other, agent="claude", agent_session="s1"),
                        pane("p1", cwd=self.cwd, agent="claude", agent_session="s-old")]

        class Alone(Window):
            def panes(self) -> list[Pane]:
                return [pane("p9", cwd=other, agent="claude", agent_session="s1")]
        self.assertEqual(windows.own_pane(self.place, SessionId("s1"), Stale(self.place).panes()), "p1")
        self.assertIsNone(windows.own_pane(self.place, SessionId("s1"), Alone(self.place).panes()))
        os.makedirs(os.path.join(self.place, "sub"), exist_ok=True)   # 会話が作業場の下のフォルダに居ても、同じ場所と見る
        self.assertEqual(windows.own_pane(os.path.join(self.place, "sub"), SessionId("s1"), Stale(self.place).panes()), "p1")

    def test_a_typed_prompt_pauses_the_watcher(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a1", "waiting": "a1"}, self.g)
        place = self.g.admin_dir(self.place)
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/調べ"], SessionId("s1"), os.getppid()), "t", 0)
        with mock.patch.dict(os.environ, self.env):
            wake_hook.main(["--pause"], io.StringIO(json.dumps({"cwd": self.place, "session_id": "s1"})))
        self.assertEqual(given(wakemark.read_mark(self.inbox, place))["token"], "paused")
        # 裏で走る --pause は回答待ちの印に触らない（同じターンの中で会話が打った --wait より後に走りうる）
        self.assertEqual(self.g.worktree_attrs(self.place)["waiting"], "a1")

    def test_a_typed_prompt_takes_the_wait_mark_off_before_the_talk_reads_it(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a1", "waiting": "a1",
                                              "waiting-why": "持ち主の答え"}, self.g)
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(wake_hook.main(["--resume"], io.StringIO(json.dumps({"cwd": self.place, "session_id": "s1"}))), 0)
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn("waiting", attrs)
        self.assertNotIn("waiting-why", attrs)

    def test_a_subagent_compacting_starts_no_waiter(self) -> None:
        # 2026-10-24、my_notes のタスク 5ccb69 の部署で、サブエージェントの compact の SessionStart が本体と同じ会話の id で待ち受けを
        # 立て直し、本体の待ち受けを替えて keepalive の時計を 21 分間に 9 回戻した
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a1"}, self.g)
        place = self.g.admin_dir(self.place)
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/調べ"], SessionId("s1"), os.getppid()), "t", 0)
        payload: Payload = {"cwd": self.place, "session_id": SessionId("s1"), "hook_event_name": "SessionStart", "source": "compact", "agent_id": "a9de"}
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wake_hook, "plan", side_effect=AssertionError("待ち受けを立てた")):
            self.assertEqual(wake_hook.main([], io.StringIO(json.dumps(payload)), io.StringIO(), env={}), 0)
        self.assertEqual(given(wakemark.read_mark(self.inbox, place))["token"], "t")

    def hop_main(self, newer: Callable[[], str | None], jump: Jump, env: MutableMapping[str, str] | None = None) -> tuple[int, Payload, str]:
        payload: Payload = {"cwd": self.place, "session_id": SessionId("s1"), "hook_event_name": "Stop"}
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wake, "GRACE", 0), mock.patch.object(wake, "POLL", 0.05):
            rc = wake_hook.main([], io.StringIO(json.dumps(payload)), err, wake_wait.Hopper(newer, jump, lambda: 5), env=env or {})
        return rc, payload, err.getvalue()

    def after_the_first_look(self, act: Callable[[], object]) -> AbstractContextManager[object]:
        """待ち受けの check が空の順番待ちを 1 度見た後に act を呼ぶ形にする（with で使う）。時計で差し込むと、遅い Windows の runner では
        読み始めの check より前に起きた（main の CI の run 40811028939。タスク 4af520）。"""
        real = wake_check.checker

        def checker(*a: Any, **k: Any) -> Callable[[], Verdict | None]:
            seen: list[int] = []
            inner = real(*a, **k)

            def look() -> Verdict | None:
                verdict = inner()
                if not seen:
                    seen.append(1)
                    act()
                return verdict
            return look
        return swap(wake_check, "checker", wake_check.checker)(checker)

    def test_a_waiter_of_an_older_version_hands_over_to_the_installed_one_before_it_hands_an_ask(self) -> None:
        # 2026-10-21 に、版を上げる前に立った待ち受けが、/reload-plugins の後も前の版のままタスクを渡した（my_notes のタスク 35aa1b）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        place, there = self.g.admin_dir(self.place), "/c/works-dispatch/9.9.9/dispatch/wake_hook.py"
        self.assertIn("co/調べ", self.plan()["names"])   # 下の知らせの宛先（違うと待ち受けが渡さずに待ち続ける）

        def queue_an_ask() -> None:   # ログの知らせで、次の check が版を見直す
            self.put("a1")
            deliver.log(self.inbox, wake.notice("co/調べ", wake.QUEUED, wake.Letter(AskId("a1"), "/a1.md", "a1"), 1))
        newer = mock.Mock(side_effect=itertools.chain([None], itertools.repeat(there)))   # 起動の直後の確かめではまだ今の版。その後に版が上がる
        jump = mock.Mock(return_value=2)
        with self.after_the_first_look(queue_an_ask):
            rc, payload, _ = self.hop_main(newer, jump)
        self.assertEqual(rc, 2)
        jump.assert_called_once()
        to, argv, got, token = jump.call_args.args
        self.assertEqual((to, argv, got), (there, [], payload))
        self.assertEqual(given(wakemark.read_mark(self.inbox, place))["token"], token)   # 替わった先は、印がまだこの token なら続ける
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, place)], ["a1"])   # 渡さずに替わった
        (row,) = [r for r in inboxio.watch_records(self.inbox) if r.get("kind") == "hopped"]
        self.assertEqual((row["to"], row["session"]), (str(pathlib.Path("/c/works-dispatch/9.9.9")), "s1"))   # Windows は \ 区切り

    def test_an_older_waiter_hands_over_before_it_asks_the_keepalive(self) -> None:
        # 2026-10-24 に、前の版の待ち受けが keepalive を聞いてから替わり、替わった先が同じ判断を聞き直した（my_notes のタスク b527a1）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        there = "/c/works-dispatch/9.9.9/dispatch/wake_hook.py"
        jumps: list[tuple[object, ...]] = []
        with mock.patch.object(wake_warm, "warm_for") as warm_for:
            rc, payload, _ = self.hop_main(lambda: there, lambda *a: noted(jumps, a, 2))
        self.assertEqual(rc, 2)
        warm_for.assert_not_called()   # 聞かずに替わった
        self.assertEqual(jumps, [(there, [], payload, None)])   # 印を渡さないので、替わった先がフックの入力を初めから扱う
        (row,) = [r for r in inboxio.watch_records(self.inbox) if r.get("kind") == "hopped"]
        self.assertEqual(row["to"], str(pathlib.Path("/c/works-dispatch/9.9.9")))   # Windows は \ 区切り

    def test_a_waiter_that_hops_right_after_it_starts_hands_over_no_token(self) -> None:
        seen = []
        with mock.patch.dict(os.environ, {wakenames.HANDED_OVER: "stale"}), mock.patch.object(os, "dup2"):
            wake_wait.hop("/x/wake_hook.py", [], {}, None, execv=lambda *a: seen.append(a[2]))
        self.assertNotIn(wakenames.HANDED_OVER, seen[0])

    def test_a_waiter_that_cannot_hand_over_keeps_waiting_in_its_own_version(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        self.put("a1")

        def jump(*_: object) -> int | None:
            raise OSError("exec できない")
        rc, _, err = self.hop_main(lambda: "/c/works-dispatch/9.9.9/dispatch/wake_hook.py", jump)
        self.assertEqual(rc, 2)   # この版のまま、順番待ちのタスクを渡した
        self.assertIn("タスクです（タスク番号 a1）", err)
        # 替われなかった先と訳を注記に出す（注記の言い回しは人と会話が読むだけ）
        self.assertIn("/c/works-dispatch/9.9.9/dispatch/wake_hook.py", err)
        self.assertIn("exec できない", err)
        self.assertEqual([r.get("status") for r in inboxio.watch_records(self.inbox)], [None, "failed"])

    def test_a_waiter_hands_an_ask_even_when_it_cannot_decide_the_keepalive(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        self.put("a1")
        with mock.patch.object(wake_warm, "warm_for", side_effect=ValueError("形が違う")):
            rc, _, err = self.hop_main(lambda: None, no_jump)
        self.assertEqual(rc, 2)   # keepalive を決められなくても、待ち受けを落とさずにタスクを渡した
        self.assertIn("タスクです（タスク番号 a1）", err)
        self.assertIn("ValueError: 形が違う", err)   # 決められなかった訳を注記に出す

    def test_a_waiter_that_cannot_read_the_record_keeps_waiting_in_its_own_version(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1"}, self.g)
        self.put("a1")

        def newer() -> str | None:
            raise TypeError("installPath が文字列でない")   # 控えの形が思っていたのと違う
        rc, _, err = self.hop_main(newer, no_jump)
        self.assertEqual(rc, 2)   # 待ち受けを落とさず、この版のまま渡した
        self.assertIn("タスクです（タスク番号 a1）", err)
        self.assertIn("TypeError: installPath が文字列でない", err)   # 探せなかった訳を注記に出す

    def test_a_handed_over_waiter_stops_when_the_talk_was_paused_meanwhile(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "limit-hold": "x"}, self.g)
        self.put("a1")
        place = self.g.admin_dir(self.place)
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/調べ"], SessionId("s1"), os.getppid()), "paused", 0)   # 替わる間に人の文で --pause が書き替えた
        env = {wakenames.HANDED_OVER: "old-token"}
        rc, _, _ = self.hop_main(lambda: None, no_jump, env)
        self.assertEqual((rc, env), (0, {}))   # 渡さずに終わり、印は子に継がせない
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, place)], ["a1"])
        self.assertEqual(given(wakemark.read_mark(self.inbox, place))["token"], "paused")
        self.assertEqual(self.g.worktree_attrs(self.place)["limit-hold"], "x")   # 何時間も前の Stop の後始末を繰り返さない
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/調べ"], SessionId("s1"), os.getppid()), "old-token", 0)
        rc, _, err = self.hop_main(lambda: None, no_jump, {wakenames.HANDED_OVER: "old-token"})
        self.assertEqual(rc, 2)   # 印がまだ前の待ち受けの物なら、続けて渡す
        self.assertIn("タスクです（タスク番号 a1）", err)

    def test_a_waiter_finds_the_installed_version_of_itself(self) -> None:
        root = pathlib.Path(scratch()) / "plugins"
        mine = root / "cache" / "raiki61" / "works-dispatch" / "0.1.0" / "dispatch" / "wake_hook.py"
        new = root / "cache" / "raiki61" / "works-dispatch" / "0.2.0" / "dispatch" / "wake_hook.py"
        for f in (mine, new):
            f.parent.mkdir(parents=True)
            f.write_text("", encoding="utf-8")

        def record(version: str) -> None:
            (root / "installed_plugins.json").write_text(json.dumps({"plugins": {"works-dispatch@raiki61": [
                {"scope": "user", "installPath": str(new.parent.parent.parent / version)}]}}), encoding="utf-8")
        record("0.2.0")
        self.assertEqual(wake_wait.newer_self(str(mine), posix=True), str(new))   # 探し方は OS によらない（Windows の CI でも確かめる）
        self.assertIsNone(wake_wait.newer_self(str(new), posix=True))
        # dispatch.py の乗り換えた先から起動した会話にも継がれる印では止めない
        with mock.patch.dict(os.environ, {"WORKS_DISPATCH_HOPPED": "1"}):
            self.assertEqual(wake_wait.newer_self(str(mine), posix=True), str(new))
        self.assertIsNone(wake_wait.newer_self(str(mine), posix=False))   # Windows は替わらない
        record("0.1.0")
        self.assertIsNone(wake_wait.newer_self(str(mine), posix=True))
        self.assertIsNone(wake_wait.newer_self(str(DISPATCH / "wake_hook.py"), posix=True))   # リポジトリの checkout

    def test_plugin_declares_the_waiter_on_stop_and_session_start_and_the_pause_on_prompts(self) -> None:
        hooks = json.loads((DISPATCH.parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        for event in ("Stop", "SessionStart"):
            (h,) = [h for g in hooks[event] for h in g["hooks"] if h.get("asyncRewake")]
            self.assertIn('"${CLAUDE_PLUGIN_ROOT}/dispatch/wake_hook.py"', h["command"])
            # 持ち時間の既定（600 秒）では手の空いた会話の待ち受けがすぐ切れるので、長く取る
            self.assertGreaterEqual(h["timeout"], 86400)
        prompt = {h["command"].rsplit(" ", 1)[-1]: h for g in hooks["UserPromptSubmit"] for h in g["hooks"]
                  if "wake_hook.py" in h["command"]}
        self.assertEqual(set(prompt), {"--resume", "--pause"})
        # 印を外すのは会話が文を読む前（裏で走らせると、同じターンの中で打った --wait の印を後から外しうる）
        self.assertFalse(prompt["--resume"].get("async"))
        self.assertTrue(prompt["--pause"]["async"])   # 待ち受けを止めるのは裏で（人の入力を遅らせない）


class HookProcess(unittest.TestCase):
    """入口 wake_hook.py を別の処理として起動する（ファイルの入口・標準入出力・終了の値の境目）。別の処理には偽物を渡せないので、git は
    一時のフォルダの本物。"""

    def setUp(self) -> None:
        d = pathlib.Path(scratch())
        self.src = str(d / "co")
        git("init", "-q", "-b", "main", self.src)
        git("-C", self.src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        self.place = str(d / "dept")
        git("-C", self.src, "worktree", "add", "-q", "-b", "dept/a", self.place)
        self.inbox = deliver.inbox_of(given(gitx.common_dir(self.src)))
        self.env = {"WORKS_DISPATCH_CONFIG": "/none/c.toml"}

    def test_hook_process_wakes_on_its_notice_and_is_quiet_elsewhere(self) -> None:
        p = subprocess.run([sys.executable, str(DISPATCH / "wake_hook.py")], input=json.dumps({"cwd": scratch()}),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ"}, gitx)
        env = {**os.environ, **self.env, "TMPDIR": scratch()}
        role_hook.remember(SessionId("s1"), given(role_hook.text_for(self.place, env)), env)   # 会話の始まりに足した役の文のまま（替わっていない）
        proc = subprocess.Popen([sys.executable, str(DISPATCH / "wake_hook.py")], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
        given(proc.stdin).write(json.dumps({"cwd": self.place, "session_id": "s1", "hook_event_name": "Stop"}))
        given(proc.stdin).close()
        place = gitx.git_dir(self.place)
        for _ in range(100):
            if wakemark.read_mark(self.inbox, given(place)):
                break
            time.sleep(0.1)
        self.assertIsNotNone(wakemark.read_mark(self.inbox, given(place)), "待ち受けの印が出ない")
        time.sleep(wake.GRACE + 0.5)   # 読み始めの所（ログの終わり）を決めた後に書く
        deliver.log(self.inbox, wake.notice("co/調べ", "deliver", wake.Letter(AskId("d1"), "/d1.md", "結果報告です（タスク番号 d1）"), 1))
        try:
            rc = proc.wait(30)
        finally:
            proc.kill()
        self.assertEqual((rc, given(proc.stderr).read()), (2, "結果報告です（タスク番号 d1）\n"))
        given(proc.stdout).close()
        given(proc.stderr).close()


    @unittest.skipIf(os.name == "nt", "Windows は exec でなく子として起動する")
    def test_an_older_waiter_execs_the_installed_one_in_the_same_process_with_the_same_input(self) -> None:
        root = pathlib.Path(scratch()) / "plugins"
        old = root / "cache" / "raiki61" / "works-dispatch" / "0.1.0" / "dispatch"
        shutil.copytree(DISPATCH, old, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        new = root / "cache" / "raiki61" / "works-dispatch" / "0.2.0" / "dispatch" / "wake_hook.py"
        new.parent.mkdir(parents=True)
        new.write_text("import os, sys\nsys.stderr.write(f'{os.getpid()} {sys.argv[1:]} {sys.stdin.read()}')\nsys.exit(2)\n",
                       encoding="utf-8")
        (root / "installed_plugins.json").write_text(json.dumps({"plugins": {"works-dispatch@raiki61": [
            {"scope": "user", "installPath": str(new.parent.parent)}]}}), encoding="utf-8")
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ"}, gitx)
        payload = json.dumps({"cwd": self.place, "session_id": "s1", "hook_event_name": "Stop"})
        proc = subprocess.Popen([sys.executable, str(old / "wake_hook.py"), "--x"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", env={**os.environ, **self.env})
        try:
            _, err = proc.communicate(payload, timeout=30)
        finally:
            proc.kill()
        self.assertEqual((proc.returncode, err), (2, f"{proc.pid} ['--x'] {payload}"))
        (row,) = [r for r in inboxio.watch_records(self.inbox) if r.get("kind") == "hopped"]
        self.assertEqual([os.path.realpath(str(row[k])) for k in ("from", "to")], [os.path.realpath(x) for x in (old.parent, new.parent.parent)])

    @unittest.skipIf(os.name == "nt", "Windows は替わらない")
    def test_the_installed_waiter_goes_on_from_the_same_queue_after_the_hop(self) -> None:
        root = pathlib.Path(scratch()) / "plugins"
        versions = root / "cache" / "raiki61" / "works-dispatch"
        for v in ("0.1.0", "0.2.0"):
            shutil.copytree(DISPATCH, versions / v / "dispatch", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        (root / "installed_plugins.json").write_text(json.dumps({"plugins": {"works-dispatch@raiki61": [
            {"scope": "user", "installPath": str(versions / "0.2.0")}]}}), encoding="utf-8")
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ"}, gitx)
        place = gitx.git_dir(self.place)
        line = "タスクです（タスク番号 a1）"   # 渡す字は順番待ちに積んだ字のまま
        wakequeue.enqueue(self.inbox, given(place), {"id": AskId("a1"), "line": line, "marks": {"ask": "a1", "boss": "窓口"}})
        payload = json.dumps({"cwd": self.place, "session_id": "s1", "hook_event_name": "Stop"})
        proc = subprocess.Popen([sys.executable, str(versions / "0.1.0" / "dispatch" / "wake_hook.py")], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                env={**os.environ, **self.env, "TMPDIR": scratch()})
        try:
            _, err = proc.communicate(payload, timeout=60)
        finally:
            proc.kill()
        self.assertEqual((proc.returncode, err.splitlines()[-1]), (2, line), err)   # 頭に役の文が足されることがある
        self.assertEqual(wakequeue.queued(self.inbox, given(place)), [])
        self.assertEqual([r["kind"] for r in inboxio.watch_records(self.inbox)], ["hopped"])
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "handed"], ["a1"])
        self.assertEqual(gitx.worktree_attrs(self.place)["ask"], "a1")


if __name__ == "__main__":
    unittest.main()
