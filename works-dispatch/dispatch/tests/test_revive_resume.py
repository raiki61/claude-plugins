"""落ちた部署の会話を戻す（convos.revive）とき、裏の会話の一覧から消えた会話（VM や PC が落ちた後）を `--bg --resume` で裏の会話として
続けさせてから attach で戻す形を、--nudge の入口から。場の作りは tests/worlds.py の FlowWorld。"""

import json
import os
import shlex
import unittest

from taskcore.ids import SessionId
from .worlds import FlowWorld
from nodes import deliver, provision

FULL = "d86de8bd-6d41-42c0-ad94-c0f5eadbbfa3"
GONE = "No session matching 'd86de8bd'. Run 'claude agents' to list running sessions."


class ReviveResume(FlowWorld):
    def setUp(self) -> None:
        super().setUp()
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk", "session": FULL, "job": "d86de8bd",
                                              "launched": json.dumps({"model": "opus", "effort": "medium"})}, self.g)
        self.fall()

    def job_lost(self, refusal: str = GONE) -> None:
        """attach が裏の会話を見つけない形: `--bg --resume` を打つまでの attach は refusal を出してシェルに戻り、その後の attach で会話が戻る。"""
        h, real_run = self.ports.term, self.ports.term.run
        resumed: list[str] = []

        def run(pane: str, command: str) -> None:
            if " --bg --resume " in command:
                resumed.append(command)
                h.screen = ""
            if " attach " in command and not resumed:
                h.writes.append(("run", pane, command))
                h.screen = refusal
                return
            real_run(pane, command)
        h.run = run

    def runs(self) -> list[str]:
        return [w[2] for w in self.ports.term.writes if w[0] == "run" and w[1] == self.window]

    @unittest.skipIf(os.name == "nt", "起動の 1 行を POSIX のシェルの語に割って比べる")
    def test_a_talk_missing_from_the_background_list_is_resumed_in_the_background_and_attached(self) -> None:
        self.job_lost()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        attach, resume, again = self.runs()
        self.assertEqual(attach, "claude-a1 attach d86de8bd")
        # 同じ会話を同じ id のまま裏で続けさせる。名前・設定・model・effort は部署を立てたときと同じで、最初の文は付けない
        self.assertEqual(shlex.split(resume), ["claude-a1", "--bg", "--resume", FULL, "--name", "調べ", "--settings",
                                               self.ports.department_settings(), "--model", "opus", "--effort", "medium"])
        self.assertEqual(again, "claude-a1 attach d86de8bd")
        self.assertIn("--bg --resume", out)
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([r["status"] for r in nudged], ["revived"])

    def test_a_talk_still_running_elsewhere_is_not_resumed_as_a_second_copy(self) -> None:
        # 同じ id の会話が一覧に動いていれば（手で別の窓に --resume で開いた形）、--bg --resume は写しを立てるので打たない
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: listed(config_dir, include_done) + [
            {"pid": 63340, "sessionId": SessionId(FULL), "name": "調べ", "kind": "interactive", "status": "idle"}]
        self.job_lost()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.runs(), ["claude-a1 attach d86de8bd"])
        self.assertIn("ほかで動いている（処理 63340）", out)

    def test_an_attach_that_fails_for_another_reason_is_not_resumed(self) -> None:
        # 裏の会話が在るのに戻らない（attach の画面が終わった）なら、--bg --resume で 2 つ目を立てない
        self.job_lost("Session d86de8bd has exited.")
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.runs(), ["claude-a1 attach d86de8bd"])


if __name__ == "__main__":
    unittest.main()
