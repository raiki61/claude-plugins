"""--move が部署の窓の前に居る物ごとに窓をシェルに戻す形（movelaunch._clear_window）と、戻せないときの訳（launch.front_note）と、
裏の会話が無いときの claude stop（claudex.stop_session）と、窓口の窓の探し方（movelaunch._desk_pane）と、起動し直した部署の連絡の道。
git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

import json
import os
import pathlib
import types
import unittest
from unittest import mock

import claudex
import deptstart
import movelaunch
import wakenames
import wakestate
from nodes import deliver, launch, provision
from . import scratch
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

    def test_the_own_talk_that_ended_its_turn_with_background_work_is_ended_after_the_grace(self):
        # 窓の前の部署自身の会話も、裏の処理を残してターンを終えた控えが在れば、herdr の working をターンの途中と見ない。猶予の間は
        # /exit を打たずに予約し、過ぎたら /exit で終えて移す（attach の窓と同じ決まり。test_move の
        # test_a_turn_ended_with_background_work_is_not_mid_turn_and_is_stopped_after_the_grace）
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        h.screen = self.READY
        h.agent = lambda pane: {"agent": "claude", "agent_status": "working"}
        log = os.path.join(scratch(), "talk.jsonl")
        pathlib.Path(log).write_text(json.dumps({"type": "assistant"}) + "\n", encoding="utf-8")
        place = self.g.git_dir(self.place)
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            wakestate.waiting_note(self.inbox, place, "s-dept", None, ["b1"], self.ports.now() - wakestate.STOP_GRACE + 1, log)
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
            self.assertEqual(rc, movelaunch.NOT_NOW, out)
            self.assertNotIn("/exit", self.typed_lines())
            wakestate.waiting_note(self.inbox, place, "s-dept", None, ["b1"], self.ports.now() - wakestate.STOP_GRACE, log)
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertIn("/exit", self.typed_lines())
        self.assertIn("裏の処理 1 本", seen[0]["brief"])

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

    def test_a_talk_in_front_that_is_not_the_departments_own_is_not_reserved_even_mid_turn(self):
        # 待ち受けは部署の会話（属性 company.session）にしか張られないので、窓の前の別の会話がターンの途中でも予約せず、閉じる手を出す。
        # その会話の中から打っても（cwd が部署の作業場）、外から打っても同じ
        h = self.ports.term
        h.front[self.window] = ["claude-a1"]
        h.agent = lambda pane: {"agent": "claude", "agent_status": "working"}
        for p in h._panes:
            if p["pane_id"] == self.window:
                p["agent_session"] = "s-hand"
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            for cwd in (self.place, self.src):
                rc, out = self.main(cwd, "--move", "調べ", "--account", "a2")
                self.assertEqual(rc, 1, out)
                self.assertIn("会話 s-hand は部署の会話（属性 company.session の s-dept）でない", out)
                self.assertIn("予約しない", out)
                self.assertIn("/exit を打って閉じ", out)
                self.assertNotIn("予約した", out)
                self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))
        self.assertNotIn("/exit", self.typed_lines())
        self.assertEqual((seen, self.stopped), ([], []))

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


class MoveRoute(MoveWorld, unittest.TestCase):
    def test_the_moved_department_reports_to_its_asker_not_to_the_talk_that_moved_it(self):
        # ほかの会社の窓口が --move を打っても、起動し直した部署の報告の宛先は部署の依頼元（company.boss）
        provision.mark(self.place, self.src, {"job": "d", "boss": "相談", "boss-account": "a1"}, self.g)
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertEqual((seen[0]["ns"].from_name, seen[0]["ns"].from_account), ("相談", "a1"))

    def test_an_asker_on_an_account_not_in_the_settings_is_not_named(self):
        # 設定に無いアカウントを渡すと --task の道が止めるので、依頼元を名指さない（今までどおり打った会話から読む）
        provision.mark(self.place, self.src, {"job": "d", "boss": "相談", "boss-account": "ほか"}, self.g)
        seen, task = self.fake_task()
        with mock.patch.object(deptstart, "_task", task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertEqual((seen[0]["ns"].from_name, seen[0]["ns"].from_account), (None, None))

    def test_the_desk_window_is_found_by_its_process_when_the_talk_mark_is_stale(self):
        # herdr の会話の印が前の会話の id のまま残っても、--desk が書いた会話の処理（company.pid）が前に居る窓を窓口の窓とする
        self.desk_world(pid="4242")
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = "s-old"
        self.ports.term.front_pid = {self.desk: 4242}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertIn(("prompt", self.desk, "/exit"), [w[:3] for w in self.ports.term.writes])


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
