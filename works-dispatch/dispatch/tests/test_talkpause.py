"""窓口が持ち主と話している間は差し戻さず、話が途切れたら待たせた物を 1 度知らせる（talkpause・stops・待ち受けの idle）。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
import typing
import unittest

import placeattrs
import stops
import talkpause
import wake_compact
import wakestate
from deptattrs import Attrs
from nodes import deliver, wake
from ports import chat_talk
from taskcore.ids import AskId, SessionId
from taskcore.logs import InboxDir

from . import scratch, write
from .typed import given, wake_plan

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from porttypes import Payload

HUMAN: Mapping[str, object] = {"origin": {"kind": "human"}}


def git(cwd: str, *args: str) -> None:
    subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True, capture_output=True)


def said(at: float, **row: object) -> dict[str, object]:
    """時刻 at にターンを始めた文の行（row に origin を渡さなければ、コマンドの行と同じく出どころが無い）。"""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
    return {"type": "user", "timestamp": stamp, "message": {"content": "文"}, **row}


class TalkPause(unittest.TestCase):
    def setUp(self) -> None:
        self.desk = scratch()
        git(self.desk, "init", "-q")
        git(self.desk, "commit", "-q", "--allow-empty", "-m", "m")
        self.inbox = InboxDir(os.path.join(self.desk, ".git", "company", "inbox"))
        os.makedirs(self.inbox)
        self.log = os.path.join(scratch(), "talk.jsonl")
        self.now = time.time()
        self.tmp = scratch()
        self.attrs: dict[str, str | None] = {"role": "窓口", "name": "窓口", "session": "s1", "ask": "a1", "boss": "調べ", "boss-inbox": self.inbox}
        self.payload: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1"), "cwd": self.desk, "transcript_path": self.log,
                                 "background_tasks": []}

    def talked(self, *rows: Mapping[str, object]) -> None:
        write(self.log, "".join(json.dumps(r) + "\n" for r in rows))

    def add(self, *rows: Mapping[str, object]) -> None:
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))

    def stop(self, cwd: str | None = None) -> str:
        """会話のターンの終わりに Stop フックが出す答え（差し戻さなければ空）。"""
        out = io.StringIO()
        payload = {**self.payload, "cwd": cwd or self.desk}
        stops.stop_hook(io.StringIO(json.dumps(payload)), out,
                        stops.Reads(lambda _cwd: Attrs.of(self.attrs), lambda: 0, company_of=lambda _inbox: "co"), self.tmp)
        return out.getvalue()

    def pause(self) -> talkpause.Pause | None:
        got = wake_plan(self.desk, self.inbox, names=["co/窓口"])
        return talkpause.pause_for(wakestate.Turn(got, self.payload), placeattrs.Sight(lambda _cwd: Attrs.of(self.attrs), lambda: self.now))

    def told(self, ask: str, at: float, to: str = "co/窓口") -> None:
        """待ち受けが、時刻 at に to の会話へ、タスク ask の結果報告の知らせを渡した。"""
        deliver.log(self.inbox, wake.notice(to, "deliver", wake.Letter(AskId(ask), f"/in/{ask}-deliver.md", "結果報告です"), at))
        deliver.log(self.inbox, wake.told_line([{"id": AskId(ask)}], [to], at))

    # ---- 差し戻し ----

    def test_a_desk_in_a_talk_is_never_sent_back_nor_reported_as_stopped(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        self.assertEqual([self.stop() for _ in range(deliver.STOP_LIMIT + 2)], [""] * (deliver.STOP_LIMIT + 2))
        self.assertEqual(deliver.records(self.inbox), [])

    def test_the_result_of_a_forwarded_ask_also_waits_for_the_pause(self) -> None:
        self.attrs["delivered"] = "a1"
        deliver.log(self.inbox, {"id": AskId("a0"), "kind": "forwarded", "relay": True, "child": AskId("c0"), "at": 1.0,
                                 "from": {"name": "窓口", "place": self.desk}, "boss": {"name": "調べ", "inbox": self.inbox}})
        deliver.log(self.inbox, {"id": AskId("d0"), "kind": "deliver", "ask": AskId("c0"), "at": 2.0, "status": "sent", "from": {"name": "作業"}})
        self.talked(said(self.now - 60, **HUMAN))
        self.assertEqual(self.stop(), "")
        self.talked(said(self.now - talkpause.PAUSE - 60, **HUMAN))
        self.assertIn("--for a0", json.loads(self.stop())["reason"])

    def test_after_the_pause_the_desk_gets_the_full_number_of_send_backs(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        self.stop()
        self.talked(said(self.now - talkpause.PAUSE - 60, **HUMAN), said(self.now, origin={"kind": "task-notification"}))
        outs = [self.stop() for _ in range(deliver.STOP_LIMIT + 1)]
        self.assertEqual([json.loads(o)["decision"] for o in outs[:-1]], ["block"] * deliver.STOP_LIMIT)
        self.assertEqual(outs[-1], "")

    def test_a_department_is_sent_back_even_right_after_the_owner_typed(self) -> None:
        dept = os.path.join(scratch(), "dept")
        git(self.desk, "worktree", "add", "-q", "-b", "work", dept)
        self.talked(said(self.now - 60, **HUMAN))
        self.assertEqual(json.loads(self.stop(dept))["decision"], "block")

    def test_without_a_marked_human_message_the_desk_is_sent_back_as_before(self) -> None:
        for rows in ((), (said(self.now - 60),), (said(self.now - 60, origin={"kind": "task-notification"}),)):
            with self.subTest(rows=rows):
                self.tmp = scratch()
                self.talked(*rows)
                self.assertEqual(json.loads(self.stop())["decision"], "block")

    # ---- 話が途切れたときの知らせ ----

    def test_it_tells_once_what_was_held_when_the_talk_pauses(self) -> None:
        start, last = self.now - 40 * 60, self.now - 20 * 60   # 20 分おきの 2 つの発言は一続きの話
        self.talked(said(start, **HUMAN), said(last, **HUMAN))
        self.told("old", start - 60)
        self.told("new", start + 60)
        self.told("other", start + 60, to="co/作業")
        pause = given(self.pause())
        self.assertIsNone(pause())
        self.now = last + talkpause.PAUSE + 1
        text = given(pause())
        for part in ("ask a1 is not delivered yet", "/in/new-deliver.md"):
            self.assertIn(part, text)
        for part in ("/in/old-deliver.md", "/in/other-deliver.md"):
            self.assertNotIn(part, text)
        self.assertTrue(wake_compact.sent(f"Stop hook blocking error from command: {text}"), "この知らせは、人の答えを待つ印（--wait）を外さない")
        self.assertIsNone(pause())
        self.add(said(self.now, origin={"kind": "task-notification"}, message={"content": f"<task-notification>{text}"}))
        self.assertIsNone(self.pause(), "知らせたターンの終わりの待ち受けは、もう知らせない")
        self.add(said(self.now + 1, **HUMAN))
        self.assertIsNotNone(self.pause(), "持ち主がまた話せば、次の話の途切れを知らせる")

    def test_a_turn_that_ends_after_the_pause_still_tells_the_notices_of_the_talk(self) -> None:
        last = self.now - talkpause.PAUSE - 5
        self.talked(said(last, **HUMAN))
        self.told("in-talk", last + 60)
        self.told("after", self.now)
        pause = given(self.pause())
        self.assertIsNone(pause(), "Stop フックの差し戻しが会話を再開させるのを待つ")
        self.now += talkpause.SETTLE
        text = given(pause())
        self.assertIn("/in/in-talk-deliver.md", text)
        self.assertNotIn("/in/after-deliver.md", text)
        self.assertNotIn("ask a1", text)   # 結果報告していないタスクは、そのターンの終わりの Stop フックが差し戻している

    def test_a_local_command_typed_after_the_turn_does_not_swallow_the_notice(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        pause = given(self.pause())
        self.add(said(self.now, isMeta=True, message={"content": "<local-command-caveat>…"}), said(self.now, message={"content": "<command-name>/reload-plugins</command-name>"}),
                 {"type": "system", "subtype": "local_command"})
        self.now += talkpause.PAUSE
        self.assertIn("ask a1", given(pause()))

    def test_nothing_held_or_a_talk_that_went_on_tells_nothing(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        self.attrs["delivered"] = "a1"
        pause = given(self.pause())
        self.now += talkpause.PAUSE
        self.assertIsNone(pause(), "待たせた物が無い")
        self.attrs["delivered"], self.now = None, time.time()
        pause = given(self.pause())
        self.add(said(self.now, **HUMAN))
        self.now += talkpause.PAUSE
        self.assertIsNone(pause(), "会話が動いた。そのターンの終わりの待ち受けが決め直す")

    def test_an_ask_waiting_for_the_owners_answer_is_not_listed(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        self.attrs["waiting"] = "a1"
        pause = given(self.pause())
        self.now += talkpause.PAUSE
        self.assertIsNone(pause())

    def test_many_notices_are_cut_to_a_limit_with_the_count_of_the_rest(self) -> None:
        self.talked(said(self.now - 60, **HUMAN))
        for n in range(talkpause.SHOWN + 3):
            self.told(f"n{n:02}", self.now)
        pause = given(self.pause())
        self.now += talkpause.PAUSE
        text = given(pause())
        self.assertNotIn("/in/n02-", text)
        self.assertIn("/in/n03-", text)
        self.assertIn("3 earlier notices", text)

    # ---- 人の文の見分け ----

    def test_human_times_reads_messages_typed_before_and_during_a_turn(self) -> None:
        during = {"type": "attachment", "timestamp": "1970-01-01T00:00:20Z", "attachment": {"type": "queued_command", **HUMAN}}
        self.talked(said(10, **HUMAN), during, {**during, "attachment": {"type": "queued_command", "origin": {"kind": "task-notification"}}},
                    said(40, **HUMAN, isSidechain=True), said(50), {"type": "assistant", "timestamp": "1970-01-01T00:01:00Z", "message": {"content": "human"}})
        self.assertEqual(chat_talk.human_times(self.log, "合図"), ([10.0, 20.0], False))
        self.assertEqual(chat_talk.human_times(self.log + ".missing", "合図"), ([], False))


if __name__ == "__main__":
    unittest.main()
