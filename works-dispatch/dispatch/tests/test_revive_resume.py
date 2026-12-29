"""落ちた部署の会話を戻す（convos.revive）とき、裏の会話の一覧から消えた会話（VM や PC が落ちた後）を `--bg --resume` で裏の会話として
続けさせてから attach で戻す形を、--nudge の入口から。場の作りは tests/worlds.py の FlowWorld。"""

from __future__ import annotations

import json
import os
import shlex
import typing
import unittest

from taskcore.ids import JobId, SessionId
from .worlds import FlowWorld
from nodes import deliver, provision

if typing.TYPE_CHECKING:
    from porttypes import Session

FULL = "d86de8bd-6d41-42c0-ad94-c0f5eadbbfa3"


class ReviveResume(FlowWorld):
    def setUp(self) -> None:
        super().setUp()
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk", "session": FULL, "job": "d86de8bd",
                                              "launched": json.dumps({"model": "opus", "effort": "medium"})}, self.g)
        self.fall()

    def listing(self, *talks: Session) -> None:
        """会話の一覧を talks だけにする。"""
        self.ports.list_sessions = lambda config_dir, include_done=False: list(talks)

    def runs(self) -> list[str]:
        return [w[2] for w in self.ports.term.writes if w[0] == "run" and w[1] == self.window]

    @unittest.skipIf(os.name == "nt", "起動の 1 行を POSIX のシェルの語に割って比べる")
    def test_a_talk_missing_from_the_background_list_is_resumed_in_the_background_and_attached(self) -> None:
        self.listing()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        resume, attach = self.runs()
        # 同じ会話を同じ id のまま裏で続けさせる。名前・設定・model・effort は部署を立てたときと同じで、最初の文は付けない
        self.assertEqual(shlex.split(resume), ["claude-a1", "--bg", "--resume", FULL, "--name", "調べ", "--settings",
                                               self.ports.department_settings(), "--model", "opus", "--effort", "medium"])
        self.assertEqual(attach, "claude-a1 attach d86de8bd")
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([r["status"] for r in nudged], ["revived"])

    def test_the_id_claude_gives_the_resumed_talk_becomes_the_departments(self) -> None:
        # 続けた会話の短い id が前と違っても、claude が出した id で窓に開き、属性もその id にする
        self.listing()
        real = self.ports.run_account

        def renamed(line: str, cwd: str) -> tuple[bool, str]:
            ok, said = real(line, cwd)
            return ok, said.replace("d86de8bd", "0a1b2c3d")
        self.ports.run_account = renamed
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.runs()[-1], "claude-a1 attach 0a1b2c3d")
        self.assertEqual(self.g.worktree_attrs(self.place)["job"], "0a1b2c3d")

    def test_a_talk_still_running_elsewhere_is_not_resumed_as_a_second_copy(self) -> None:
        # 同じ id の会話が一覧に動いていれば（手で別の窓に --resume で開いた形）、--bg --resume は写しを立てるので打たない
        self.listing({"pid": 63340, "sessionId": SessionId(FULL), "name": "調べ", "kind": "interactive", "status": "idle"})
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.runs(), [])
        self.assertIn("ほかで動いている（処理 63340）", out)

    def test_a_listed_talk_whose_attach_ends_is_not_resumed(self) -> None:
        # 裏の会話が一覧に在るのに窓に戻らない（attach の画面が終わった）なら、--bg --resume で 2 つ目を立てない
        self.listing({"id": JobId("d86de8bd"), "sessionId": SessionId(FULL), "name": "調べ", "kind": "background", "state": "stopped"})
        self.ports.term.screen = "Session d86de8bd has exited."
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.runs(), ["claude-a1 attach d86de8bd"])


if __name__ == "__main__":
    unittest.main()
