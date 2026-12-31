"""fresh の部署を空にする・起動し直す・区切り（break）の扱い（wake_window・wake_check）。"""

from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, JobId, SessionId
import installed
import movetext
from deptattrs import Attrs
import placeattrs
import wake_check
import wake_compact
import wake_handoff
import wake_hook
import wake_move
import wake_window
import wake_spawn
import unstick
import rolelaunch
import roleparked
import roleseat
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, role, wake
from ports import chat
from .portstubs import swap
from . import scratch
from .wake_cases import ME, accounts_config, busy_reason, Window, HookBase
from .typed import given, noted, role as role_of, scratch_inbox

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any
    from porttypes import Payload, Session
    from waketypes import Verdict, WakePlan
    from accounttypes import MoveChoice


class HookBreak(HookBase):
    """fresh の部署を空にする・起動し直す・区切りの印の扱い。"""

    def test_a_parked_ask_keeps_the_conversation_from_being_cleared_or_restarted(self) -> None:
        # --wait --park の保留が在る間は、待ち受けの判断では空にも起動し直しもしない（保留の答えを返す会話の中身が消える）。会話が自分で区切りと
        # 印した（at_rest）なら、起動し直さなくても /clear で空にするので、起動し直しを止めない
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        attrs = self.fresh_dept(launched=rolelaunch.launch_key(None), cleared=None)
        self.put("a1")
        stop: Payload
        got, stop = self.plan(), {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        self.assertEqual(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus), opus)
        self.assertTrue(wake_handoff.must_clear(stop, Attrs.of(attrs)))
        parked = {**attrs, deliver.PARKED: json.dumps([{"id": "c1", "boss": "段取り"}])}
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(parked), key_of=lambda cwd, a: opus))
        self.assertEqual(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(parked), key_of=lambda cwd, a: opus, at_rest=True), opus)
        self.assertFalse(wake_handoff.must_clear(stop, Attrs.of(parked)))

    def test_a_break_clears_the_talk_even_with_a_parked_ask(self) -> None:
        # 会話が自分で区切りと印した（--rest）なら、保留が在っても空にする。保留の一覧と返し方は空にした後の会話の始まりに足される
        # （my_notes の司令塔が、持ち主の席外しが長いときに始め直せるように。タスク番号 7b8dff）
        parked = json.dumps([{"id": "c1", "boss": "段取り", "why": "持ち主の答え"}], ensure_ascii=False)
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1",
                                              deliver.PARKED: parked}, self.g)
        w = self.emptied()
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker({"hook_event_name": "Stop", "session_id": SessionId("s1")}, w)(), ("end", None))
        self.assertEqual(w.writes[0], keys.CLEAR)
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(wakenames.REST, attrs)
        self.assertIn("タスク番号 c1", roleparked.parked_text(Attrs.of(attrs)))

    # 決まり: 手で起動して席を取った会話（roleseat.hand_seat）は、起動した設定を機械が知らないので、会社の形の起動の設定と違えば次の
    # タスクを渡す前に起動し直す。前の会話が会社の形と同じ値で起動していても、前の会話で起動し直さずに残した値が今の値でも同じ
    def test_a_talk_started_by_hand_that_took_the_seat_restarts_to_the_shape_settings(self) -> None:
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        before = self.fresh_dept(launched=opus, **{wakenames.RESTART_KEPT: opus})
        self.put("a1")
        stop: Payload
        got, stop = self.plan(), {"hook_event_name": "Stop"}
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(before), key_of=lambda cwd, a: opus))   # 機械が会社の形の値で起動した会話
        provision.mark(self.place, self.src, roleseat.hand_seat(got["session"], None), self.g)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs.get("launched"), attrs.get(wakenames.RESTART_KEPT)), (None, None))
        self.assertEqual(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus), opus)

    # /clear は起動したときの --model・--effort を残すので、会社の形の値が起動したときと違えば起動し直す（6bdc72）
    def test_fresh_department_restarts_before_the_next_ask_when_the_shape_changed_its_model(self) -> None:
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        stop: Payload
        attrs, got, stop = self.fresh_dept(launched=rolelaunch.launch_key(None)), self.plan(), {"hook_event_name": "Stop"}

        def due(payload: Payload = stop, key: str | None = opus, **changed: str | None) -> str | None:
            return wake_handoff.restart_due(wakestate.Turn(got, payload), Attrs.of({**attrs, **changed}), key_of=lambda cwd, a: key)
        self.assertIsNone(due())   # 渡すタスクが無い
        self.put("a1")
        self.assertEqual(due(), opus)
        # 前の会話の id の印は残り物（/clear の後）。起動し直してよい
        self.assertEqual(due(stop, opus, **{wakenames.RESTARTING: "old"}), opus)
        for why, no in (("起動したときと同じ", {"key": rolelaunch.launch_key(None)}),
                        ("前に起動し直さなかった値", {wakenames.RESTART_KEPT: opus}),
                        ("会社の形を読めない", {"key": None}),
                        ("裏の処理が残る", {"payload": {**stop, "background_tasks": [{"id": "b"}]}}),
                        ("会話を引き継ぐ部署", {"fresh": None}),
                        ("この会話の起動し直しが走っている", {wakenames.RESTARTING: got["session"]}),
                        # 属性の無い部署（この版より前に起動した）は旗なしで起動したと見る
                        ("旗なしのまま", {"launched": None, "key": rolelaunch.launch_key(None)})):
            with self.subTest(why=why):
                self.assertIsNone(due(**no))

    def test_the_restarted_talk_hands_the_ask_and_the_former_talk_does_when_it_cannot_restart(self) -> None:
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        self.fresh_dept(launched=rolelaunch.launch_key(None))
        self.put("a1")
        tried: list[object] = []

        def check(restarted: bool) -> Verdict | None:
            return wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                      wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, restarted)),
                                      wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))()
        self.assertEqual(check(True), ("end", None))   # 起動し直した会話の待ち受けが渡す
        self.assertEqual(tried, [opus])
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)
        self.assertEqual(check(False), ("wake", "タスクです（タスク番号 a1）"))   # 起動し直せなければ、前の会話に渡す

    def test_fresh_department_restarts_before_the_next_ask_to_move_early_off_a_hot_account(self) -> None:
        # 起動の設定が同じでも、上限に当たる前の区切りで移すときは起動し直す（タスク番号 215886）
        same = rolelaunch.launch_key(None)
        attrs = self.fresh_dept(launched=same, account="a1")
        got = self.plan()
        stop: Payload = {"hook_event_name": "Stop"}
        self.put("a1")
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: same,
                                                   early_of=lambda g, a: False))
        self.assertEqual(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: same, early_of=lambda g, a: True), same)
        # 作業場がブランチに居ない部署は起動し直せないので、--move を走らせない（provision.task_blockers）
        self.g.heads[os.path.realpath(self.place)] = None
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: same, early_of=lambda g, a: True))

    def department_near_the_limit(self) -> tuple[dict[str, str], WakePlan]:
        """使用率が目安を超えたアカウント a1 で動く部署。a2 には空きが在る。(属性, 待ち受けの計画)。"""
        cfg = accounts_config({"a1": {"five_hour": {"used_percentage": 94, "resets_at": 10 ** 10}, "seven_day": {"used_percentage": 50}},
                               "a2": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 40}}})
        return self.fresh_dept(launched=rolelaunch.launch_key(None), account="a1", config=cfg), self.plan()

    def test_the_time_to_move_early_is_read_from_the_settings_and_the_usage_notes(self) -> None:
        # 控えは取り直さない
        attrs, got = self.department_near_the_limit()
        for why, due, changed in (
                ("目安に達した", True, {}),
                ("移る先の側は目安に届かない", False, {"account": "a2"}),
                ("名指し", True, {"account": "a2", wakenames.MOVE_TO: "a1"}),
                ("今のアカウントの名指し（そのまま起動し直す）", True, {"account": "a2", wakenames.MOVE_TO: "a2"}),
                ("設定が無ければ控えも無い", False, {"config": os.path.join(scratch(), "無い.toml")}),
                ("前に起動できなかった先は選ばない", False, {wakenames.MOVE_KEPT: "a2"})):
            with self.subTest(why=why):
                self.assertEqual(bool(wake_handoff.early_due(got, Attrs.of({**attrs, **changed}), env={})), due)

    def test_a_department_near_the_limit_with_nowhere_to_move_logs_why_once(self) -> None:
        _, got = self.department_near_the_limit()
        for _ in range(2):
            self.assertFalse(wake_handoff.early_due(got, Attrs.of({**self.g.worktree_attrs(self.place), wakenames.MOVE_KEPT: "a2"}), env={}))
        (row,) = self.logged("moved")
        self.assertEqual((row["status"], row["to"], row["why"]), ("skipped", None, wakenames.EARLY))
        self.assertIn("ほかのアカウントが無い", given(row["detail"]))

    def test_a_just_started_background_talk_is_unready_until_its_transcript_exists(self) -> None:
        path = os.path.join(self.place, "t.jsonl")
        start: Payload = {"hook_event_name": "SessionStart", "source": "startup", "transcript_path": path}
        self.assertTrue(wake_handoff.unready(start, JobId("j1")))
        self.assertFalse(wake_handoff.unready(start, None))   # 人が端末で起動した会話は、最初の文を打つまで知らせを止めない
        payloads: tuple[Payload, ...] = ({**start, "source": "clear"}, {**start, "hook_event_name": "Stop"},
                                         typing.cast("Payload", {**start, "transcript_path": None}))
        for payload in payloads:
            self.assertFalse(wake_handoff.unready(payload, JobId("j1")))
        pathlib.Path(path).write_text('{"type":"custom-title"}\n', encoding="utf-8")
        self.assertTrue(wake_handoff.unready(start, JobId("j1")))   # 記録のファイルはできたが、最初の文の行がまだ無い
        pathlib.Path(path).write_text('{"type":"custom-title"}\n{"type":"user","message":{}}\n', encoding="utf-8")
        self.assertFalse(wake_handoff.unready(start, JobId("j1")))

    def test_a_department_launched_without_a_first_text_is_never_unready(self) -> None:
        # 最初の文を付けずに起動する部署（PR の部署）では、来ない最初の文を待たない。待つと --say も渡らない（タスク 472c7a）
        path = os.path.join(self.place, "t.jsonl")
        start: Payload = {"hook_event_name": "SessionStart", "source": "startup", "transcript_path": path}
        self.assertTrue(wake_handoff.unready(start, JobId("j1")))
        self.assertFalse(wake_handoff.unready(start, JobId("j1"), bare=True))
        self.fresh_dept()
        self.assertFalse(self.plan()["bare"])
        provision.mark(self.place, self.src, {wakenames.BARE_START: "1"}, self.g)
        got = self.plan()
        self.assertTrue(got["bare"])
        self.assertFalse(wake_handoff.unready(start, got["job"] or JobId("j1"), bare=got["bare"]))

    def test_an_ask_whose_text_never_reached_the_talk_is_handed_once_again(self) -> None:
        # my_notes のタスク 4bae53: 渡した字は殺された会話の処理と消え、起動し直した会話は move-brief.md の「タスクは無い」だけを読んだ
        boss_inbox = scratch_inbox()
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "q1", "delivered": "q0", "session": "s1",
                                              "boss": "段取り", "boss-inbox": boss_inbox}, self.g)
        brief = os.path.join(self.g.admin_dir(self.place), "move-brief.md")
        pathlib.Path(brief).write_text("起動し直した。受けているタスクは無い。次のタスクを待つ。\n", encoding="utf-8")
        talk = os.path.join(self.place, "t.jsonl")
        pathlib.Path(talk).write_text('{"content": "move-brief.md を読んで進めてください。"}\n', encoding="utf-8")
        stop: Payload = {"hook_event_name": "Stop", "transcript_path": talk}
        kind, text = given(self.checker(stop)())
        self.assertEqual(kind, "wake")
        self.assertIn("タスク番号 q1、段取り から", given(text))
        self.assertIn("本文は 段取り に問い合わせる", given(text))   # 本文のファイルが無ければ、無いパスを指さない
        pathlib.Path(boss_inbox, "q1-ask.md").write_text("タスク", encoding="utf-8")
        self.assertIn(os.path.join(boss_inbox, "q1-ask.md"), wake_handoff.again_text(Attrs.of(self.g.worktree_attrs(self.place)), "/d.py"))
        self.assertIn("--deliver", given(text))
        (again,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "handed"]
        self.assertEqual((again["id"], again["session"]), ("q1", "s1"))
        self.assertTrue(again["again"])
        self.assertIsNone(self.checker(stop)())   # 同じ会話へは 1 度まで
        self.assertIsNone(self.checker(typing.cast("Payload", {**stop, "transcript_path": None}))())   # 記録の場所が無ければ届いたと見る

    def test_an_ask_the_talk_saw_is_not_handed_again(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "q1", "delivered": "q0", "session": "s1"}, self.g)
        talk = os.path.join(self.place, "t.jsonl")
        stop: Payload = {"hook_event_name": "Stop", "transcript_path": talk}
        pathlib.Path(talk).write_text('{"content": "タスクです（タスク番号 q1）"}\n', encoding="utf-8")
        self.assertIsNone(self.checker(stop)())
        # --move の最初の文で渡したタスク（move-brief.md にタスク番号が在る）
        pathlib.Path(talk).write_text('{"content": "move-brief.md を読んで進めてください。"}\n', encoding="utf-8")
        pathlib.Path(self.g.admin_dir(self.place), "move-brief.md").write_text("受け持ちのタスク（タスク番号 q1）を続ける", encoding="utf-8")
        self.assertIsNone(self.checker(stop)())
        # タスクを持つ会話がこの会話でなければ見ない
        pathlib.Path(talk).write_text("{}\n", encoding="utf-8")
        got = self.plan()
        self.assertTrue(wake_handoff.unseen(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place))))
        provision.mark(self.place, self.src, {"session": "s9"}, self.g)
        self.assertFalse(wake_handoff.unseen(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place))))
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "handed"], [])

    def test_restart_first_waits_for_the_move_and_hands_the_ask_back_when_the_talk_was_not_stopped(self) -> None:
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        self.fresh_dept()
        got = self.plan(sid="j1")
        seen = []

        done = mock.Mock(spec=subprocess.Popen, **{"poll.return_value": 0})

        def spawn(argv: list[str], **kw: Any) -> subprocess.Popen[Any]:
            seen.append((argv, kw["cwd"]))
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.RESTARTING], "j1")   # 走らせる前に印を付ける
            return done
        self.assertFalse(wake_spawn.restart_first(got, opus, spawner=wake_spawn.Spawner(spawn, now=lambda: 5)))
        (argv, cwd), = seen
        self.assertEqual(argv[1:], ["-u", installed.DISPATCH_PY, "--move", "co/調べ", "--if-changed"])
        self.assertEqual(cwd, self.place)
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(wakenames.RESTARTING, attrs)
        self.assertEqual(attrs[wakenames.RESTART_KEPT], opus)   # 同じ値では試し直さない

        def stopped(argv: list[str], **kw: Any) -> subprocess.Popen[Any]:   # --move が前の会話を止めて印を外した
            provision.mark(self.place, self.src, {wakenames.RESTARTING: None}, self.g)
            return done
        self.assertTrue(wake_spawn.restart_first(got, opus, spawner=wake_spawn.Spawner(stopped, now=lambda: 5)))

        later = mock.Mock(spec=subprocess.Popen, **{"poll.return_value": wakenames.NOT_NOW})   # --move が今は起動し直さない（ターンの途中・打ちかけの字）で終わった
        provision.mark(self.place, self.src, {wakenames.RESTART_KEPT: None}, self.g)
        self.assertFalse(wake_spawn.restart_first(got, opus, spawner=wake_spawn.Spawner(lambda argv, **kw: later, now=lambda: 5)))
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(wakenames.RESTARTING, attrs)
        self.assertNotIn(wakenames.RESTART_KEPT, attrs)   # 次の区切りでまた試す

    def test_a_restart_that_a_person_interrupts_leaves_no_mark_that_blocks_the_next_one(self) -> None:
        # 走らせている間に人が打って待ち受けが替わっても、起動し直しの印（company.restarting）は、走る間は残り（2 本走らせない）、止めずに終われば外れる
        # （残ると、この会話は二度と起動し直されない）
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        self.fresh_dept()
        got = self.plan(sid="j1")
        wakemark.claim(wakemark.Seat(got["inbox"], got["place"], got["names"], got["session"], got["owner"]), "t1", 0)
        polls: list[int | None] = [None, None, wakenames.NOT_NOW, wakenames.NOT_NOW]
        running = mock.Mock(spec=subprocess.Popen, **{"poll.side_effect": polls})
        marks: list[str | None] = []

        def interrupt(_: float) -> None:
            wakemark.claim(wakemark.Seat(got["inbox"], got["place"], got["names"], got["session"], got["owner"]), "paused", 0)
            marks.append(self.g.worktree_attrs(self.place).get(wakenames.RESTARTING))
        self.assertTrue(wake_spawn.restart_first(got, opus, spawner=wake_spawn.Spawner(lambda argv, **kw: running, now=lambda: 5),
                                                 clock=wake.Clock(pause=interrupt, parent=lambda: got["owner"])))
        self.assertEqual(marks, ["j1", "j1"])
        self.assertNotIn(wakenames.RESTARTING, self.g.worktree_attrs(self.place))

    @unittest.skipIf(os.name == "nt", "切り離しは /bin/sh の殻で、Windows では使わない（wake_hook・limit_hook は Windows で切り離さずに起動する）")
    def test_the_move_runs_detached_from_the_talk_and_writes_its_output_and_end(self) -> None:
        # 会話を止めると Claude Code はフックの子孫も止める。--move は切り離して走らせ、前の会話を止めても最後まで走る
        d = scratch()
        log, done = os.path.join(d, "m.log"), os.path.join(d, "m.done")
        p = subprocess.Popen(wake.detached([sys.executable, "-c", "print('動いた')"], log, done), start_new_session=True)
        p.wait()
        for _ in range(200):
            if os.path.exists(done) and pathlib.Path(done).read_text().strip():   # 殻は走らせる前に空の .done を作る
                break
            time.sleep(0.05)
        self.assertEqual(pathlib.Path(done).read_text().strip(), "0")
        self.assertEqual(pathlib.Path(log).read_text(encoding="utf-8").strip(), "動いた")
        self.assertIsNone(wake_spawn._DoneFile(log + ".x").poll())
        self.assertEqual(wake_spawn._DoneFile(done).poll(), 0)
        pathlib.Path(done).write_text("75\n")
        self.assertEqual(wake_spawn._DoneFile(done).poll(), wakenames.NOT_NOW)   # 終わりの値を読む（今は起動し直さない、を見分ける）
        pathlib.Path(done).write_text("")
        self.assertIsNone(wake_spawn._DoneFile(done).poll())   # 殻が書いている途中

    def test_a_break_marked_by_an_earlier_talk_does_not_restart_this_one(self) -> None:
        # 区切りの印は打った会話の id。前の会話の印が残っていても、今の会話（持ち主と話している）を起動し直さない（16:03 の段取り）
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s0"}, self.g)
        tried: list[str] = []
        w = Window(self.place)
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "session_id": SessionId("s1")}), keys.Hands(w, lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))
        self.assertIsNone(check())
        self.assertEqual((tried, w.writes), ([], []))

    def test_fresh_department_is_not_cleared_while_busy_typed_or_waiting_on_background_work(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        cases: tuple[tuple[Payload, Window], ...] = (({"hook_event_name": "Stop", "background_tasks": [{"id": "b"}]}, Window(self.place)),
                                                     ({"hook_event_name": "Stop"}, Window(self.place, status="working")),
                                                     ({"hook_event_name": "Stop"}, Window(self.place, box="打ちかけ")))
        for payload, window in cases:
            self.assertEqual(self.checker(payload, window)(), wake.HOLD)   # 空にせず、空にできるまで待つ
            self.assertEqual(window.writes, [])
        self.assertNotIn("cleared", self.g.worktree_attrs(self.place))

    def test_a_window_shown_working_is_cleared_only_when_the_talks_own_listing_says_the_turn_is_over(self) -> None:
        # herdr の working は画面の見立てで、ターンが終わった後も出続けることがある（2026-12-23 の my_notes の部署「業務改革」は、終わった
        # サブエージェントを数え続けた画面の印で 4 時間 working と出て、次のタスクが渡らなかった）。Claude Code 自身の一覧と突き合わせる
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "session": "s1", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        w = self.emptied()
        w.status = "working"
        busy: Session = {"sessionId": SessionId("s1"), "status": "busy"}   # ターンの途中か、止まる前のフックが走っている
        rested: Session = {"sessionId": SessionId("s1"), "status": "idle"}
        other: Session = {"sessionId": SessionId("s9"), "status": "idle"}   # 同じアカウントのほかの会話
        cases: tuple[tuple[list[Session], Verdict, list[str]], ...] = (
            ([busy], wake.HOLD, []), ([other], wake.HOLD, []),
            ([rested, busy], wake.HOLD, []),   # 1 つの会話を 2 つの処理が開いている（止めた前の処理が idle のまま残る）
            ([other, rested], ("end", None), [keys.CLEAR]))
        for listed, verdict, writes in cases:
            with self.subTest(listed=listed), swap(chat, "sessions", chat.sessions)(lambda *a, now=listed, **k: now):
                self.assertEqual(self.checker(window=w)(), verdict)
                self.assertEqual(w.writes, writes)

    def test_fresh_department_that_cannot_be_cleared_holds_the_next_ask(self) -> None:
        # 空にできない間は、前の会話のまま次のタスクを渡さない（my_notes のタスク 6f32b7 が 26 万トークンの会話のまま渡った）。
        # 渡さない訳はログに 1 度だけ残し、空にできたら次のターンに回す
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        self.put("a1")
        place = self.g.admin_dir(self.place)
        cases: tuple[tuple[Payload, Window], ...] = (({"hook_event_name": "Stop"}, Window(self.place, status="working")),
                                                     ({"hook_event_name": "Stop"}, Window(self.place, box="打ちかけ")),
                                                     ({"hook_event_name": "Stop"}, Window(self.place, front=[])))
        for payload, window in cases:
            check = self.checker(payload, window)
            self.assertEqual(check(), wake.HOLD)
            self.assertEqual(check(), wake.HOLD)
            self.assertEqual(window.writes, [])
            self.assertEqual(len(wakequeue.queued(self.inbox, place)), 1)
            self.assertEqual(self.g.worktree_attrs(self.place)["ask"], "a0")
        held = [r for r in deliver.records(self.inbox) if r["kind"] == "held"]
        self.assertEqual(len(held), 3)   # 訳ごとに 1 度
        self.assertIn(busy_reason(self.place), given(held[0]["detail"]))
        # 会話が動いている・打ちかけの字の訳は、--nudge がすぐ替わる訳（unstick.PASSING）と読んで起動し直さない。窓を確かめられない訳は読まない
        self.assertEqual([any(p in given(r["detail"]) for p in unstick.PASSING) for r in held], [True, True, False])
        # 裏の処理が残るだけなら止めない（知らせをこの会話で受ける）。前の会話のまま、訳を頭に付けて渡し、起動し直さない
        tried: list[str] = []
        kind, text = given(wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "background_tasks": [{"id": "b"}]}),
                                        keys.Hands(Window(self.place), lambda: ME),
                                        wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                        wake_handoff.Handoff(key_of=lambda cwd, a: "other"), placeattrs.Sight(now=lambda: 5))())
        self.assertEqual(kind, "wake")
        self.assertIn(wake_window.NOT_CLEARED_BACKGROUND, given(text).splitlines()[0])
        self.assertEqual(tried, [])
        provision.mark(self.place, self.src, {"delivered": "a1"}, self.g)
        self.put("a2")
        # 会話が前の会話を持って始まった（resume・compact）ときも空にしてから。空で始まった時は渡す
        self.assertEqual(self.checker({"hook_event_name": "SessionStart", "source": "resume"}, Window(self.place, status="working"))(),
                         wake.HOLD)
        got = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "SessionStart", "source": "startup"}),
                                 keys.Hands(Window(self.place)), sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(got(), ("wake", "タスクです（タスク番号 a2）"))

    def test_a_held_watcher_tries_again_each_beat_until_it_can_clear(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        self.put("a1")
        w = Window(self.place, status="working", on_clear=self.emptied().on_clear)
        got = self.plan()
        clock = [0.0]

        def pause(sec: float) -> None:
            clock[0] += sec
            if clock[0] > 60:
                raise AssertionError("待ち受けが終わらない")
            if clock[0] > 10:
                w.status = "idle"   # ターンが終わって手が空いた
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            rc = wake.watch(wakemark.Seat(got["inbox"], got["place"], got["names"], SessionId("s1"), 7), "t1", io.StringIO(),
                            wake.Asks(check=wake_check.checker(wakestate.Turn(got, {"hook_event_name": "Stop"}), keys.Hands(w, lambda: ME),
                                                               sight=placeattrs.Sight(now=lambda: 5))),
                            wake.Clock(now=lambda: clock[0], pause=pause, parent=lambda: 7))
        self.assertEqual(rc, 0)
        self.assertEqual(w.writes[0], keys.CLEAR)
        self.assertEqual(self.g.worktree_attrs(self.place)["cleared"], "a0")
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)   # 渡すのは空にした後の待ち受け

    def test_a_resident_talk_is_cleared_at_the_end_of_the_turn_it_marked_a_break(self) -> None:
        # 会話を引き継ぐ部署と窓口は、会話が自分で区切りと印した（--rest）ターンの終わりに、機械が窓に /clear を打つ（持ち主が手で打たない）
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1"}, self.g)
        self.put("a1")
        w = self.emptied()
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker({"hook_event_name": "Stop", "session_id": SessionId("s1")}, w)(), ("end", None))
        self.assertEqual(w.writes[0], keys.CLEAR)
        self.assertNotIn(wakenames.REST, self.g.worktree_attrs(self.place))   # 印は 1 度で外れる
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)   # 次は空にした後の会話に渡す

    def test_a_break_restarts_the_talk_instead_of_clearing_it_when_the_shape_changed_its_launch(self) -> None:
        # 窓口の役の起動の設定を替えたら、区切りのターンの終わりに /clear でなく起動し直す（順番待ちが空でも。持ち主の手で起動し直さない）
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1"}, self.g)
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        got = self.plan()
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus, at_rest=True), opus)
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus))   # 区切りでなければ引き継ぐ
        self.assertIsNone(wake_handoff.restart_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: rolelaunch.launch_key(None),
                                                   at_rest=True))
        tried: list[str] = []
        w = Window(self.place)
        check = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(w, lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))
        self.assertEqual(check(), ("end", None))
        self.assertEqual((tried, w.writes), ([opus], []))
        w = self.emptied()   # 起動し直せなければ、前と同じく /clear で空にする
        check = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(w, lambda: ME), wake_spawn.Runs(restart=lambda got_, key, light=True: False),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(check(), ("end", None))
        self.assertEqual(w.writes[0], keys.CLEAR)

    def test_a_break_clears_over_a_faint_suggestion_and_says_why_when_it_hands_without_clearing(self) -> None:
        # 入力フィールドの薄字（SGR 2）は Claude Code の次の文の候補で、打てば消える。2026-10-18 に my_notes の段取りで、候補を打ちかけと見て
        # 区切りの /clear を 1 時間打たず、訳を残さないまま前の会話に 12 回渡した
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1"}, self.g)
        self.put("a1")
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        w = self.emptied()
        w.box = "\x1b[0m\x1b[2m消していいよ\x1b[0m"
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker(stop, w)(), ("end", None))
        self.assertEqual(w.writes[0], keys.CLEAR)
        # 人の打ちかけの字は消さない。前の会話のまま渡すなら、空にできなかった訳を会話とログに添える
        provision.mark(self.place, self.src, {wakenames.REST: "s1"}, self.g)
        w = Window(self.place, box="打ちかけ")
        kind, text = given(self.checker(stop, w)())
        self.assertEqual((kind, w.writes), ("wake", []))
        self.assertTrue(given(text).endswith("タスクです（タスク番号 a1）"), text)
        handed = [r for r in deliver.records(self.inbox) if r["kind"] == "handed"]
        self.assertIn("打ちかけ", handed[-1]["unrested"])
        # 空にできなかった訳（ログの unrested と同じ物）を、どの区切り〔--rest〕かと一緒に、タスクの文より前の行で会話に添える
        head = given(text).splitlines()[0]
        self.assertIn(handed[-1]["unrested"], head)
        self.assertIn("--rest", head)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s1")   # 印は残る（次のターンの終わりにまた試す）

    def test_a_break_is_not_cleared_with_an_open_ask_typed_text_or_outside_stop(self) -> None:
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1"}, self.g)
        cases: tuple[tuple[Payload, Window], ...] = (({"hook_event_name": "Stop"}, Window(self.place, box="打ちかけ")),   # 持ち主が打っている途中
                                                     ({"hook_event_name": "Stop"}, Window(self.place, status="working")),
                                                     ({"hook_event_name": "SessionStart"}, Window(self.place)))
        for payload, window in cases:
            self.assertIsNone(self.checker(payload, window)())
            self.assertEqual(window.writes, [])
        provision.mark(self.place, self.src, {"ask": "a0"}, self.g)   # 結果報告していないタスクが在る
        w = Window(self.place)
        self.assertIsNone(self.checker(window=w)())
        self.assertEqual(w.writes, [])
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s1")

    def test_a_reserved_move_happens_at_the_end_of_any_turn_even_before_delivery(self) -> None:
        # --move がターンの途中で移せずに予約（company.move-to）しても、区切り（--rest）は結果報告の後にしか打てず、タスクが長いと移す時が
        # 来なかった（タスク番号 f39d00。2026-12-08 にも窓口が打ち直しを繰り返した）。予約の在る会話は、結果報告の前でも区切りの印が無くても、
        # そのターンの終わりに移り、新しい会話がタスクを続ける。タスクの途中の会話は空にしない
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "ask": "a0",
                                              wakenames.MOVE_TO: "a2", wakenames.LAUNCHED: opus}, self.g)
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        got = self.plan()
        tried: list[tuple[str, bool]] = []
        w = Window(self.place)

        def reserved(got_: WakePlan, attrs: Attrs, light: bool) -> MoveChoice | None:
            return {"to": attrs.move_to, "kind": "wish", "why": "予約"} if attrs.move_to else None

        check = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(w, lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, (key, light), True)),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))
        with swap(wake_move, "judge", wake_move.judge)(lambda got_, attrs, light, *rest: reserved(got_, attrs, light)):
            self.assertEqual(check(), ("end", None))
            self.assertEqual((tried, w.writes), ([(opus, False)], []))   # タスクの途中なので --mid-task を付ける
            check = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(w, lambda: ME),
                                       wake_spawn.Runs(restart=lambda got_, key, light=True: False),
                                       wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: 5))
            kind, _ = given(check())   # 移せなければ、空にせず、この会話のまま続ける（訳を会話に知らせる）
            self.assertEqual(kind, "wake")
            # 終わりの印（--done）の在る会話と、ターンの終わりでない始まり（SessionStart）では移さない
            provision.mark(self.place, self.src, {wakenames.FINISHED: "s1"}, self.g)
            self.assertIsNone(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place)),
                                                    key_of=lambda cwd, a: opus))
            provision.mark(self.place, self.src, {wakenames.FINISHED: None}, self.g)
            start: Payload = {"hook_event_name": "SessionStart", "session_id": SessionId("s1"), "source": "compact"}
            self.assertIsNone(wake_handoff.move_due(wakestate.Turn(got, start), Attrs.of(self.g.worktree_attrs(self.place)),
                                                    key_of=lambda cwd, a: opus))
            self.assertEqual(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place)), key_of=lambda cwd, a: opus), (opus, False, "wish"))
        self.assertEqual(w.writes, [])

    def test_a_parked_ask_holds_back_only_the_move_that_can_wait(self) -> None:
        # 保留のタスクは会話の中身を残すために起動し直しを止めるが、急ぐ移し（人の予約・時間帯・選ばない線）は止めない。止めても、上限か時間帯で
        # 止まれば移るので、中身は残らない。急がない目安の腕だけを止める
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.LAUNCHED: opus,
                                              deliver.PARKED: json.dumps([{"id": "c1", "boss": "段取り"}])}, self.g)
        turn = wakestate.Turn(self.plan(), {"hook_event_name": "Stop", "session_id": SessionId("s1")})
        attrs = Attrs.of(self.g.worktree_attrs(self.place))
        for kind, want in (("wish", (opus, True, "wish")), ("hours", (opus, True, "hours")), ("limit", (opus, True, "limit")), (wake_handoff.EASY, None)):
            with self.subTest(kind):
                choice = typing.cast("MoveChoice", {"to": "a2", "kind": kind, "why": ""})
                self.assertEqual(wake_handoff.move_due(turn, attrs, key_of=lambda cwd, a: opus, judge_of=lambda *_, c=choice: c), want)

    def reserved_turn(self, restart: Callable[[], bool], key: str | None) -> Verdict | None:
        """予約（a1 から a2 へ）の在る会話の、1 回のターンの終わりの確かめ。restart は移すコマンドの代わり、key は会社の形の今の値（読めなければ None）。"""
        got = self.plan()

        def reserved(attrs: Attrs) -> MoveChoice | None:
            return {"to": "a2", "kind": "wish", "why": "予約"} if attrs.move_to else None
        check = wake_check.checker(wakestate.Turn(got, {"hook_event_name": "Stop", "session_id": SessionId("s1")}), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key_, light=True: restart()),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: key), placeattrs.Sight(now=lambda: 5))
        with swap(wake_move, "judge", wake_move.judge)(lambda got_, attrs, *rest: reserved(attrs)):
            return check()

    def moved_rows(self) -> list[str | None]:
        return [r.get("detail") for r in deliver.records(self.inbox) if r["kind"] == "moved"]

    def test_a_reservation_that_cannot_move_says_why_once(self) -> None:
        # 予約は人の頼みなので、移せなければ訳をログに残し、会話に知らせる（黙って残さない）。同じ予約では 1 度だけで、ターンの終わりのたびに会話を
        # 起動しない。予約し直せば（--move は控えを外す）また知らせる
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "account": "a1", wakenames.MOVE_TO: "a2",
                                              wakenames.LAUNCHED: opus}, self.g)

        def never() -> bool:
            return self.fail("起動し直せない形で、移すコマンドを走らせた")
        for case, key, restart in (("移す前に止めた（会社の形を読めない）", None, never), ("移すコマンドが訳を残さずに終わった", opus, lambda: False)):
            with self.subTest(case):
                provision.mark(self.place, self.src, {wakenames.MOVE_FAILED: None, wakenames.MOVE_TOLD: None}, self.g)
                before = len(self.moved_rows())
                kind, text = given(self.reserved_turn(restart, key))
                (why,) = self.moved_rows()[before:]
                self.assertEqual(kind, "wake")
                self.assertTrue(given(text).startswith(wakenames.UNMOVED))
                self.assertIn(given(why), given(text))
                self.assertIsNone(self.reserved_turn(restart, key))
                self.assertEqual(len(self.moved_rows()), before + 1)

    def test_the_reason_the_move_command_logged_reaches_the_talk(self) -> None:
        # 移すコマンド（--move --if-changed）が残した訳は、そのまま会話に知らせる。打ちかけの字のように回ごとに替わる訳では重ねて知らせず、予約が
        # 外れた時はもう 1 度知らせる
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "account": "a1", wakenames.MOVE_TO: "a2",
                                              wakenames.LAUNCHED: opus}, self.g)

        def command(why: str, **marks: str | None) -> Callable[[], bool]:
            def run() -> bool:
                deliver.log(self.inbox, {"kind": "moved", "at": 5, "name": "割り振り", "path": self.place, "from": "a1", "to": "a2",
                                         "why": wakenames.EARLY, "status": "failed", "detail": why})
                provision.mark(self.place, self.src, {wakenames.MOVE_FAILED: why, **marks}, self.g)
                return False
            return run
        self.assertIn("字「あ」", given(given(self.reserved_turn(command("字「あ」"), opus))[1]))
        self.assertIsNone(self.reserved_turn(command("字「あい」"), opus))
        self.assertIn("使えない先", given(given(self.reserved_turn(command("使えない先", **{wakenames.MOVE_TO: None}), opus))[1]))

    def test_a_reason_not_yet_told_is_told_at_a_later_turn_end(self) -> None:
        # 移せなかったターンの終わりに会話を空にしたなどで知らせられなくても、予約の残る限り、同じ訳を次のターンの終わりに知らせる
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "account": "a1", wakenames.MOVE_TO: "a2",
                                              wakenames.LAUNCHED: opus, wakenames.MOVE_FAILED: "a1/a2/None/窓の/字"}, self.g)
        self.assertIn("窓の/字", given(given(self.reserved_turn(lambda: False, opus))[1]))
        self.assertIsNone(self.reserved_turn(lambda: False, opus))

    def test_the_reason_goes_along_with_the_next_ask(self) -> None:
        # 渡すタスクが在れば、訳はその字の頭に添えて 1 度で渡す
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "account": "a1", wakenames.MOVE_TO: "a2",
                                              wakenames.LAUNCHED: opus}, self.g)
        self.put("a7")
        kind, text = given(self.reserved_turn(lambda: False, opus))
        self.assertEqual(kind, "wake")
        self.assertIn(given(self.moved_rows()[-1]), given(text).splitlines()[0])
        self.assertIn("a7", given(text).splitlines()[-1])
        self.assertFalse(wake_compact.sent(text))   # タスクの字は待ち受けの文と数えない（印を外す）
        self.assertTrue(wake_compact.sent(movetext.unmoved_text("訳", True)))

    def test_a_due_move_waits_out_the_grace_for_background_work_and_then_moves(self) -> None:
        # 裏の処理は新しい会話へ引き継げず、移すときに会話と一緒に止める。急ぐ移し（予約・時間帯・選ばない線）は、裏の処理を
        # 残したターンの終わり（控え waiting_note）から猶予（STOP_GRACE）の間は待ち（HOLD）、過ぎたら移す。会話が動けば待つのをやめ、
        # 次のターンの終わりに任せる。急がない目安の腕は、裏の処理が残る間は移さない（2026-12-11 の my_notes の部署 1 つは、終わらない
        # 裏の処理を残して予約のまま移らなかった）
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "ask": "a0", "delivered": "a0",
                                              wakenames.MOVE_TO: "a2", wakenames.LAUNCHED: opus}, self.g)
        log = os.path.join(scratch(), "talk.jsonl")
        pathlib.Path(log).write_text(json.dumps({"type": "assistant"}) + "\n", encoding="utf-8")
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1"), "transcript_path": log, "background_tasks": [{"id": "b1", "status": "running"}]}
        got = self.plan()
        wakestate.waiting_note(got["inbox"], got["place"], wakestate.EndedTurn(SessionId("s1"), AskId("a0"), ["b1"], 1000, log))
        tried: list[str] = []
        clock = [1000 + wakestate.STOP_GRACE - 1]
        def reserved(got_: WakePlan, attrs: Attrs, light: bool) -> MoveChoice:
            return {"to": "a2", "kind": "wish", "why": "予約"}

        check = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: clock[0]))
        with swap(wake_move, "judge", wake_move.judge)(lambda got_, attrs, light, *rest: reserved(got_, attrs, light)):
            self.assertEqual(check(), wake.HOLD)
            self.assertEqual(tried, [])
            clock[0] += 1
            self.assertEqual(check(), ("end", None))
            self.assertEqual(tried, [opus])
            with open(log, "a", encoding="utf-8") as f:   # 裏の処理の終わりの知らせで次のターンが動いた
                f.write(json.dumps({"type": "user"}) + "\n")
            moved = wake_check.checker(wakestate.Turn(got, stop), keys.Hands(Window(self.place), lambda: ME),
                                       wake_spawn.Runs(restart=lambda *a, **k: self.fail("動いた会話を移した")),
                                       wake_handoff.Handoff(key_of=lambda cwd, a: opus), placeattrs.Sight(now=lambda: clock[0]))()
            self.assertIsNone(moved)   # 移さず、順番待ちも無いので待つ

        def early(got_: WakePlan, attrs: Attrs, light: bool) -> MoveChoice:
            return {"to": "a2", "kind": wake_handoff.EASY, "why": "目安"}
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: None}, self.g)   # 目安の腕が答えるのは、予約の無い会話だけ（accounts.early は予約を先に見る）
        self.assertIsNone(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place)), key_of=lambda cwd, a: opus,
                                                judge_of=early))

    def test_the_early_mark_moves_only_when_the_moment_is_cheap(self) -> None:
        # 使用率の目安の腕（kind move）は、移す費用の安い時（wake_move.light）だけ移す。安くなければ judge を light 偽で聞き直し、その答えに従う
        opus = rolelaunch.launch_key(role_of("担当", model="opus"))
        provision.mark(self.place, self.src, {"role": "担当", "name": "割り振り", "session": "s1", "ask": "a0", wakenames.LAUNCHED: opus}, self.g)
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        got, asked = self.plan(), []

        def judge(got_: WakePlan, attrs: Attrs, light: bool) -> MoveChoice:
            asked.append(light)
            return {"to": "a2", "kind": "move", "why": ""} if light else {"to": None, "kind": "heavy", "why": ""}

        attrs = self.g.worktree_attrs(self.place)
        self.assertIsNone(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus, judge_of=judge,
                                                light_of=lambda p, a: False))
        self.assertEqual(asked, [True, False])
        self.assertEqual(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus, judge_of=judge,
                                               light_of=lambda p, a: True),
                         (opus, True, "move"))
        # 予約・選ばない線の腕は、文脈の長さを読まない（タスクの区切りかだけを返す）

        def limit(got_: WakePlan, attrs: Attrs, light: bool) -> MoveChoice:
            return {"to": "a2", "kind": "limit", "why": ""}
        self.assertEqual(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(attrs), key_of=lambda cwd, a: opus, judge_of=limit,
                                               light_of=lambda p, a: self.fail("文脈を読んだ")), (opus, False, "limit"))
        provision.mark(self.place, self.src, {"delivered": "a0"}, self.g)   # 結果報告し終えた区切りでは、目安の腕も文脈を読まずに移す
        self.assertEqual(wake_handoff.move_due(wakestate.Turn(got, stop), Attrs.of(self.g.worktree_attrs(self.place)), key_of=lambda cwd, a: opus,
                                               judge_of=judge, light_of=lambda p, a: self.fail("文脈を読んだ")), (opus, True, "move"))

    def test_a_typed_prompt_takes_the_break_mark_off(self) -> None:
        # 人の文でターンが始まったら、区切りの印を外す（人と話している途中の会話を空にしない）
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.REST: "s1"}, self.g)
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s9")})   # 場所のほかの会話の文では外さない
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s1")
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s1")})
        self.assertNotIn(wakenames.REST, self.g.worktree_attrs(self.place))


if __name__ == "__main__":
    unittest.main()
