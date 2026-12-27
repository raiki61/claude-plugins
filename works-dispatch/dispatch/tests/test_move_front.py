"""--move が部署の窓の前に居る物ごとに窓をシェルに戻す形（movestop.DeptTalk._clear_window）と、戻せないときの訳（launch.front_note）と、
裏の会話が無いときの claude stop（claudex.stop_session）と、窓口の窓の探し方（movestop._desk_pane）と、起動し直した部署の連絡の道。
git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import typing
import unittest

from taskcore.ids import JobId, PaneId, SessionId
import claudex
import movelaunch
import movestop
import wakestate
from nodes import deliver, launch, provision
from . import scratch
from .move_cases import MoveWorld
from .portstubs import BarePorts, TermStub, swap_start
from .typed import department, dept_pane, given

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from porttypes import PaneAgent


class MoveFront(MoveWorld):
    def setUp(self) -> None:
        super().setUp()
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)

    def test_the_departments_own_talk_in_front_of_its_window_is_ended_with_exit_and_moved(self) -> None:
        # 窓の前で、部署自身の会話が裏でなく動いている（`claude --resume <id>` で開き直した形）。窓口と同じく /exit で終えてから移す
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("/exit", self.typed_lines())
        self.assertNotIn("ctrl+z", [w[2] for w in self.ports.term.writes if w[0] == "send_keys"])   # attach の閉じ方は使わない
        self.assertEqual(self.stopped, [("c1", "d")])
        self.assertEqual(len(seen), 1)

    def test_the_own_talk_that_ended_its_turn_with_background_work_is_ended_after_the_grace(self) -> None:
        # 窓の前の部署自身の会話も、裏の処理を残してターンを終えた控えが在れば、herdr の working をターンの途中と見ない。猶予の間は
        # /exit を打たずに予約し、過ぎたら /exit で終えて移す（attach の窓と同じ決まり。test_move の
        # test_a_turn_ended_with_background_work_is_not_mid_turn_and_is_stopped_after_the_grace）
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        h.screen = self.READY
        h.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        log = os.path.join(scratch(), "talk.jsonl")
        pathlib.Path(log).write_text(json.dumps({"type": "assistant"}) + "\n", encoding="utf-8")
        place = self.g.admin_dir(self.place)
        seen, task = self.fake_task()
        with swap_start(task):
            wakestate.waiting_note(self.inbox, place,
                                   wakestate.EndedTurn(SessionId("s-dept"), None, ["b1"], self.ports.now() - wakestate.STOP_GRACE + 1, log))
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
            self.assertEqual(rc, movelaunch.NOT_NOW, out)
            self.assertNotIn("/exit", self.typed_lines())
            wakestate.waiting_note(self.inbox, place,
                                   wakestate.EndedTurn(SessionId("s-dept"), None, ["b1"], self.ports.now() - wakestate.STOP_GRACE, log))
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertIn("/exit", self.typed_lines())
        self.assertIn("裏の処理 1 本", seen[0]["brief"])

    def test_the_own_talk_is_found_by_whole_words_of_the_command_line(self) -> None:
        # herdr は前のコマンドを 1 本の字（cmdline）で返すことがある。--resume=<id> の形も同じ会話
        attrs = {"session": "s-dept", "job": "d"}
        dept = department(attrs=attrs, panes=[dept_pane("P")])
        self.assertTrue(movestop._own_talk(dept, PaneId("P"), ["claude --resume s-dept"]))
        self.assertTrue(movestop._own_talk(dept, PaneId("P"), ["claude", "--resume=s-dept"]))
        self.assertFalse(movestop._own_talk(dept, PaneId("P"), ["claude --resume s-dept-2"]))
        self.assertTrue(movestop._own_talk(department(attrs=attrs, panes=[dept_pane("P", agent_session="s-dept")]), PaneId("P"), ["claude"]))

    def test_the_departments_own_talk_is_not_ended_in_the_middle_of_a_turn(self) -> None:
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertNotIn("/exit", self.typed_lines())
        self.assertEqual((seen, self.stopped), ([], []))

    def test_a_talk_in_front_that_is_not_the_departments_own_is_left_and_the_reason_says_how_to_close_it(self) -> None:
        # 短い id（d）が語の一部（claude-a1 の d）に重なるだけでは、部署自身の会話と見ない
        self.ports.term.front[self.window] = ["claude-a1", "--name", "べつの会話"]
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("/exit", self.typed_lines())
        self.assertEqual((seen, self.stopped), ([], []))
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertIn("裏でない会話（claude-a1・--name・べつの会話）", given(moved["detail"]))
        self.assertIn("/exit を打って閉じ", given(moved["detail"]))

    def test_a_talk_in_front_that_is_not_the_departments_own_is_refused_without_a_reservation_even_mid_turn(self) -> None:
        # 窓の前の会話が部署の会話でなければ、機械はその会話を閉じず、その会話の待ち受けも予約を拾わない。ターンの途中でも予約せずに断り、
        # 訳に閉じ方を言う（予約の出力が「ターンの終わりに移す」と言い切らない。2026-12-21、my_notes の部署 ABCD）
        self.ports.term.front[self.window] = ["claude-a1"]
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("予約", out)
        self.assertIsNone(self.g.worktree_attrs(self.place).get("move-to"))
        self.assertEqual((seen, self.stopped), ([], []))
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertIn("部署の会話（属性 company.session の s-dept）でない", given(moved["detail"]))
        self.assertIn("/exit を打って閉じ", given(moved["detail"]))

    def test_a_talk_ended_with_exit_is_brought_back_with_resume_when_the_new_talk_does_not_rise(self) -> None:
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        listed = self.ports.list_sessions
        # 移る先のアカウント（a2）に新しい会話が立っていない
        self.ports.list_sessions = lambda config_dir, include_done=False: [] if (config_dir or "").endswith("c2") else listed(config_dir, include_done)
        seen, task = self.fake_task(rc=1)
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 1, out)
        runs = [w[2] for w in self.ports.term.writes if w[0] == "run" and w[1] == self.window]
        self.assertEqual(runs, ["claude-a1 --resume s-dept"])   # 裏の会話は無いので attach でなく --resume で戻す


class MoveRoute(MoveWorld):
    def test_the_moved_department_reports_to_its_asker_not_to_the_talk_that_moved_it(self) -> None:
        # ほかの会社の窓口が --move を打っても、起動し直した部署の報告の宛先は部署の依頼元（company.boss）
        provision.mark(self.place, self.src, {"job": "d", "boss": "相談", "boss-account": "a1"}, self.g)
        seen, task = self.fake_task()
        with swap_start(task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertEqual((seen[0]["ns"].from_name, seen[0]["ns"].from_account), ("相談", "a1"))

    def test_an_asker_on_an_account_not_in_the_settings_is_not_named(self) -> None:
        # 設定に無いアカウントを渡すと --task の道が止めるので、依頼元を名指さない（今までどおり打った会話から読む）
        provision.mark(self.place, self.src, {"job": "d", "boss": "相談", "boss-account": "ほか"}, self.g)
        seen, task = self.fake_task()
        with swap_start(task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertEqual((seen[0]["ns"].from_name, seen[0]["ns"].from_account), (None, None))

    def test_the_desk_window_is_found_by_its_process_when_the_talk_mark_is_stale(self) -> None:
        # herdr の会話の印が前の会話の id のまま残っても、--desk が書いた会話の処理（company.pid）が前に居る窓を窓口の窓とする
        self.desk_world(pid="4242")
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-old")
        self.ports.term.front_pid = {self.desk: 4242}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertIn(("prompt", self.desk, "/exit"), [w[:3] for w in self.ports.term.writes])


class FrontTerm(TermStub):
    """窓の前の物を答えるだけの端末。"""

    def __init__(self, front: list[str], agent: str | None, shell: bool) -> None:
        self.front, self.talk, self.shell = front, agent, shell

    def shell_in_front(self, pane: str) -> bool:
        return self.shell

    def foreground(self, pane: str) -> list[str]:
        return self.front

    def agent(self, target: str) -> PaneAgent:
        return {"agent": self.talk, "agent_status": None}


class FrontNote(unittest.TestCase):
    """窓の前の物ごとに、何が居て、持ち主が窓でどう閉じるかを言う。"""

    def term(self, front: list[str], agent: str | None = None, shell: bool = False) -> FrontTerm:
        return FrontTerm(front, agent, shell)

    def test_each_kind_of_front_gets_its_own_way_to_close(self) -> None:
        self.assertIn("Ctrl+Z", launch.front_note(PaneId("P"), self.term(["claude", "attach", "d"], "claude")))
        self.assertIn("/exit", launch.front_note(PaneId("P"), self.term(["claude", "--resume", "s"], "claude")))
        note = launch.front_note(PaneId("P"), self.term(["vim", "a.txt"]))
        self.assertIn("会話でない物（vim・a.txt）", note)
        self.assertEqual(launch.front_kind(PaneId("P"), self.term([], shell=True)), (launch.SHELL, []))


class StopSession(unittest.TestCase):
    def test_stop_counts_a_missing_background_talk_as_stopped(self) -> None:
        # 2.1.303 は「No job matching」、2.1.340 は「No session matching」と断る。どちらも止める会話がもう無い
        for said in ("No job matching 'd'", "No session matching 'd'. Run 'claude agents' to list running sessions."):
            def runner(argv: Sequence[str], env: Mapping[str, str] | None = None, said: str = said) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(argv, 1, "", said)
            self.assertEqual(claudex.stop_session(None, JobId("d"), runner=runner, base_env={}), (True, said))

    def test_a_department_without_the_short_id_attribute_is_reached_by_a_short_id(self) -> None:
        # claude は会話の id（UUID）を「No session matching」と断り、stop_session はその答えを「もう居ない」と読む。会話の id を渡すと、
        # 動いている会話を止めたと見て、移した先と 2 つの会話が並ぶ
        talk = SessionId("35f0e1c2-aaaa-bbbb-cccc-dddddddddddd")
        dept = department(attrs={"session": talk}, panes=[dept_pane("P")])
        ports = BarePorts()
        ports.list_sessions = lambda config_dir, include_done=False: []
        moved = movestop.DeptTalk(movestop.Target({"name": "co", "root": "/src"}, dept), None, ports)
        self.assertEqual(moved.job, "35f0e1c2")
        self.assertEqual(moved.way_back(False, talk), "claude attach 35f0e1c2")
        # /clear の後は、会話の id の頭が短い id と違う。会話の一覧に在れば、一覧の短い id を使う
        # 止めた会話は、終わった物も出す一覧にだけ在る。止めた後に attach で戻すので、止めた後も同じ id を返す
        ports.list_sessions = lambda config_dir, include_done=False: [{"id": JobId("0a1b2c3d"), "sessionId": talk}] if include_done else []
        self.assertEqual(moved.job, "0a1b2c3d")

    def test_stop_reports_other_refusals(self) -> None:
        def runner(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 1, "", "busy")
        self.assertEqual(claudex.stop_session(None, JobId("d"), runner=runner, base_env={}), (False, "busy"))


if __name__ == "__main__":
    unittest.main()
