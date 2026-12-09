"""--move が部署の窓の前に居る物ごとに窓をシェルに戻す形（movelaunch._clear_window）と、戻せないときの訳（launch.front_note）と、
裏の会話が無いときの claude stop（claudex.stop_session）。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

import types
import unittest
from unittest import mock

import claudex
import deptstart
import movelaunch
from nodes import deliver, launch, provision
from .move_cases import MoveWorld


class MoveFront(MoveWorld, unittest.TestCase):
    def setUp(self):
        super().setUp()
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)

    def test_the_departments_own_talk_in_front_of_its_window_is_ended_with_exit_and_moved(self):
        # 窓の前で、部署自身の会話が裏でなく動いている（`claude --resume <id>` で開き直した形）。窓口と同じく /exit で終えてから移す
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("/exit", self.typed_lines())
        self.assertNotIn("ctrl+z", [w[2] for w in self.ports.term.writes if w[0] == "send_keys"])   # attach の閉じ方は使わない
        self.assertEqual(self.stopped, [("c1", "d")])
        self.assertEqual(len(seen), 1)

    def test_the_own_talk_is_found_by_whole_words_of_the_command_line(self):
        # herdr は前のコマンドを 1 本の字（cmdline）で返すことがある。--resume=<id> の形も同じ会話
        dept = {"panes": [{"pane_id": "P", "agent_session": None}]}
        attrs = {"session": "s-dept", "job": "d"}
        self.assertTrue(movelaunch._own_talk(dept, attrs, "P", ["claude --resume s-dept"]))
        self.assertTrue(movelaunch._own_talk(dept, attrs, "P", ["claude", "--resume=s-dept"]))
        self.assertFalse(movelaunch._own_talk(dept, attrs, "P", ["claude --resume s-dept-2"]))
        self.assertTrue(movelaunch._own_talk({"panes": [{"pane_id": "P", "agent_session": "s-dept"}]}, attrs, "P", ["claude"]))

    def test_the_departments_own_talk_is_not_ended_in_the_middle_of_a_turn(self):
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        self.ports.term.agent = lambda pane: {"agent": "claude", "agent_status": "working"}
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertNotIn("/exit", self.typed_lines())
        self.assertEqual((seen, self.stopped), ([], []))

    def test_a_talk_in_front_that_is_not_the_departments_own_is_left_and_the_reason_says_how_to_close_it(self):
        # 短い id（d）が語の一部（claude-a1 の d）に重なるだけでは、部署自身の会話と見ない
        self.ports.term.front[self.window] = ["claude-a1", "--name", "べつの会話"]
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("/exit", self.typed_lines())
        self.assertEqual((seen, self.stopped), ([], []))
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertIn("裏でない会話（claude-a1・--name・べつの会話）", moved["detail"])
        self.assertIn("/exit を打って閉じ", moved["detail"])

    def test_a_talk_ended_with_exit_is_brought_back_with_resume_when_the_new_talk_does_not_rise(self):
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        listed = self.ports.list_sessions
        # 移る先のアカウント（a2）に新しい会話が立っていない
        self.ports.list_sessions = lambda cdir, include_done=False: [] if (cdir or "").endswith("c2") else listed(cdir, include_done)
        seen, task = self.fake_task(rc=1)
        with mock.patch.object(deptstart, "_task", task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 1, out)
        runs = [w[2] for w in self.ports.term.writes if w[0] == "run" and w[1] == self.window]
        self.assertEqual(runs, ["claude-a1 --resume s-dept"])   # 裏の会話は無いので attach でなく --resume で戻す


class FrontNote(unittest.TestCase):
    """窓の前の物ごとに、何が居て、持ち主が窓でどう閉じるかを言う。"""

    def term(self, front, agent=None, shell=False):
        return types.SimpleNamespace(Error=RuntimeError, shell_in_front=lambda pane: shell, foreground=lambda pane: front,
                                     agent=lambda pane: {"agent": agent})

    def test_each_kind_of_front_gets_its_own_way_to_close(self):
        self.assertIn("Ctrl+Z", launch.front_note("P", self.term(["claude", "attach", "d"], "claude")))
        self.assertIn("/exit", launch.front_note("P", self.term(["claude", "--resume", "s"], "claude")))
        note = launch.front_note("P", self.term(["vim", "a.txt"]))
        self.assertIn("会話でない物（vim・a.txt）", note)
        self.assertEqual(launch.front_kind("P", self.term([], shell=True)), (launch.SHELL, []))


class StopSession(unittest.TestCase):
    def test_stop_counts_a_missing_background_talk_as_stopped(self):
        # 2.1.303 は「No job matching」、2.1.340 は「No session matching」と断る。どちらも止める会話がもう無い
        for said in ("No job matching 'd'", "No session matching 'd'. Run 'claude agents' to list running sessions."):
            def runner(argv, env=None, said=said):
                return types.SimpleNamespace(returncode=1, stdout="", stderr=said)
            self.assertEqual(claudex.stop_session(None, "d", runner=runner, base_env={}), (True, said))

    def test_stop_reports_other_refusals(self):
        def runner(argv, env=None):
            return types.SimpleNamespace(returncode=1, stdout="", stderr="busy")
        self.assertEqual(claudex.stop_session(None, "d", runner=runner, base_env={}), (False, "busy"))


if __name__ == "__main__":
    unittest.main()
