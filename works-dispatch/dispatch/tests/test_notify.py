"""電話への通知（notify）の試験。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 4。ネットワークには出ない（送り手を差し替える）。"""

from __future__ import annotations

import io
import json
import os
import tempfile
import typing
import unittest
import urllib.error

from taskcore.ids import AskId
import notify
from taskcore import ledger
from .typed import given, refusal, taken

if typing.TYPE_CHECKING:
    from taskcore.wordtypes import Severity
    from collections.abc import Sequence
    from typing import Any, Unpack
    from notifytypes import NoticeEvent, NotifyConfig
    from taskcore.viewtypes import LogRow, Question

T1 = AskId("20261207-010203-aaaaaa")
T2 = AskId("20261207-010204-bbbbbb")
T3 = AskId("20261207-010205-cccccc")
T4 = AskId("20261207-010206-dddddd")
TITLE = "秘密の題 secret-title"
TEXT = "秘密の問い secret-question"
CONF: NotifyConfig = {"base": "https://ntfy.example", "topic": "works-test", "token": "tk_secret", "click_base": None}


def ask(i: str, at: float, /, **kw: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": "sent", "title": TITLE, "from": {"name": "窓口"},
            "to": {"company": "co", "name": "担当"}, **kw}


def deliver_row(i: str, task: str, at: float) -> LogRow:
    return {"id": AskId(i), "kind": "deliver", "ask": AskId(task), "at": at, "from": {"name": "担当"}, "to": {"name": "窓口"}, "file": "x.md"}


def question(qid: str, task: AskId, severity: Severity = "P2", settled: float | None = None) -> Question:
    return {"id": qid, "kind": "choose", "severity": severity, "ask": task, "title": TITLE, "text": TEXT, "settled": settled, "deliver": "", "n": 1,
            "company": None, "who": None, "since": None, "at": None, "file": None, "reply": {"wake": None, "name": None}, "members": []}


def ev(key: str, priority: int = 3, task: AskId = T1) -> NoticeEvent:
    return notify._event(key, priority, task, "問い（P2）", "問い 1 件（P2）")


class Sender:
    """送った物を覚える送り手。fail が真の間は送れない。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.fail = False

    def __call__(self, url: str, body: bytes, headers: dict[str, str]) -> None:
        if self.fail:
            raise urllib.error.URLError("down")
        self.sent.append((url, json.loads(body.decode("utf-8")), dict(headers)))


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.record = os.path.join(self.tmp.name, "state", notify.RECORD)
        self.send, self.clock = Sender(), Clock()

    def notifier(self, send: notify.Send | None = None) -> notify.Notifier:
        return notify.Notifier(CONF.copy(), self.record, send=send or self.send, now=self.clock, err=io.StringIO())

    def started(self, evs: Sequence[NoticeEvent] = ()) -> notify.Notifier:
        """控えを作った（初めの回を済ませた）送り手。"""
        n = self.notifier()
        n.observe(list(evs))
        return n


class Config(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config"), "XDG_STATE_HOME": os.path.join(self.tmp.name, "state")}

    def write(self, text: str) -> None:
        path = notify.config_path(self.env)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_missing_file_disables_quietly(self) -> None:
        self.assertIsNone(notify.load(self.env))
        n, note = notify.from_env(self.env)
        self.assertFalse(n.enabled)
        self.assertEqual(n.state(), {"enabled": False})
        n.observe([ev("question:a")])   # 何もしない
        self.assertFalse(os.path.exists(notify.record_path(self.env)))

    def test_missing_topic_or_base_disables_with_a_note_that_hides_the_token(self) -> None:
        self.write('base = "https://ntfy.example"\ntoken = "tk_hidden"\n')
        note = refusal(notify.load(self.env))
        self.assertIn("topic", note)
        self.assertNotIn("tk_hidden", note)
        self.write('topic = "works"\n')
        refusal(notify.load(self.env))   # base が無いので使わない

    def test_ntfy_base_overrides_and_public_server_drops_click(self) -> None:
        self.write('base = "https://ntfy.example"\ntopic = "works-x"\ntoken = "tk_hidden"\nclick_base = "https://m.t.ts.net"\n')
        conf = taken(notify.load(self.env))
        self.assertEqual(conf["base"], "https://ntfy.example")
        self.assertEqual(conf["click_base"], "https://m.t.ts.net")
        n, note = notify.from_env({**self.env, "NTFY_BASE": "https://ntfy.sh/"})
        self.assertTrue(n.enabled)
        self.assertEqual(given(n.conf)["base"], "https://ntfy.sh")
        self.assertIsNone(given(n.conf)["click_base"])
        self.assertNotIn("tk_hidden", given(note))
        self.assertNotIn("works-x", given(note))   # 公開のサーバーのトピックは鍵なので出さない


class Events(unittest.TestCase):
    def build(self, rows: list[LogRow], qs: Sequence[Question] = ()) -> dict[str | None, NoticeEvent]:
        view = ledger.build(rows)
        return {e["key"]: e for e in notify.events(rows, view, list(qs))}

    def test_priorities_and_which_deliveries(self) -> None:
        rows: list[LogRow] = [ask(T1, 1), ask(T2, 2, via="api"), {**ask(T3, 3), "status": "failed"}, ask(T4, 4),
                {"id": AskId("g-aaaaaa"), "kind": "goal", "at": 1, "title": "目標", "source": "owner", "status": "active"},
                {"id": AskId("l1"), "kind": "goal_link", "at": 5, "ask": T1, "goal": "g-aaaaaa", "by": "owner"},
                deliver_row("20261207-020000-111111", T1, 10), deliver_row("20261207-020001-222222", T2, 11),
                deliver_row("20261207-020002-333333", T4, 12)]
        qs = [question("q0", T1, "P0"), question("q1", T1, "P1"), question("q2", T4), question("q3", T4, "P0", settled=5)]
        got = self.build(rows, qs)
        self.assertEqual({k: e["priority"] for k, e in got.items()},
                         {"question:q0": 5, "question:q1": 4, "question:q2": 3, f"failed:{T3}": 4,
                          "deliver:20261207-020000-111111": 2, "deliver:20261207-020001-222222": 3})
        # 部署どうしの結果報告（T4）と閉じた問い（q3）は知らせない
        self.assertNotIn("deliver:20261207-020002-333333", got)
        self.assertNotIn("question:q3", got)
        order = [e["priority"] for e in notify.events(rows, ledger.build(rows), qs)]
        self.assertEqual(order, sorted(order, reverse=True))

    def test_ai_goal_delivery_is_not_sent(self) -> None:
        rows: list[LogRow] = [ask(T1, 1), {"id": AskId("g-bbbbbb"), "kind": "goal", "at": 1, "title": "AI", "source": "ai", "status": "active"},
                {"id": AskId("l1"), "kind": "goal_link", "at": 2, "ask": T1, "goal": "g-bbbbbb", "by": "ai"},
                deliver_row("20261207-020000-111111", T1, 10)]
        self.assertEqual(self.build(rows), {})

    def test_content_has_only_kind_and_short_id(self) -> None:
        rows = [ask(T2, 2, via="mcp"), deliver_row("20261207-020001-222222", T2, 11)]
        evs = notify.events(rows, ledger.build(rows), [question("q0", T1, "P0")])
        for e in evs + [notify.summary(evs)]:
            url, body, headers = notify.payload(CONF, e)
            text = body.decode("utf-8")
            self.assertNotIn("secret", text)
            self.assertNotIn("秘密", text)
            self.assertNotIn(T1, text)   # 番号は短い 6 字だけ
            self.assertNotIn("tk_secret", text)
            self.assertEqual(headers["Authorization"], "Bearer tk_secret")
            data = json.loads(text)
            self.assertNotIn("click", data)
            self.assertNotIn("actions", data)
            self.assertEqual(url, CONF["base"])
        data = json.loads(notify.payload(CONF, evs[0])[1].decode("utf-8"))
        self.assertEqual(data, {"topic": "works-test", "title": "問い（P0）", "message": "問い 1 件（P0）: aaaaaa", "priority": 5})

    def test_click_and_view_only_with_click_base(self) -> None:
        e = ev("question:a")
        data = json.loads(notify.payload({**CONF, "click_base": "https://m.t.ts.net"}, e)[1].decode("utf-8"))
        self.assertEqual(data["click"], "https://m.t.ts.net/?id=aaaaaa")
        self.assertEqual(data["actions"], [{"action": "view", "label": "開く", "url": "https://m.t.ts.net/?id=aaaaaa"}])


class Sending(Base):
    def test_first_run_seeds_without_sending(self) -> None:
        n = self.notifier()
        n.observe([ev("question:a"), ev("question:b")])
        self.assertEqual(self.send.sent, [])
        self.assertTrue(os.path.exists(self.record))
        n.observe([ev("question:a"), ev("question:b"), ev("question:c")])
        self.assertEqual([s[1]["message"] for s in self.send.sent], ["問い 1 件（P2）: aaaaaa"])
        self.assertEqual(len(self.send.sent), 1)
        n.observe([ev("question:a"), ev("question:b"), ev("question:c")])
        self.assertEqual(len(self.send.sent), 1)   # 同じ物を 2 度送らない

    def test_first_run_with_nothing_open_still_creates_the_record(self) -> None:
        n = self.notifier()
        n.observe([])
        n.observe([ev("question:a")])
        self.assertEqual(len(self.send.sent), 1)

    def test_two_notifiers_sharing_the_record_send_once(self) -> None:
        self.started()
        a, b = self.notifier(), self.notifier()
        a.observe([ev("question:x")])
        b.observe([ev("question:x")])
        self.assertEqual(len(self.send.sent), 1)
        # 立て直した送り手も送らない（控えはファイル）
        self.notifier().observe([ev("question:x")])
        self.assertEqual(len(self.send.sent), 1)

    def test_sends_highest_priority_first(self) -> None:
        n = self.started()
        n.observe([ev("question:p0", 5), ev("failed:t", 4), ev("question:p2", 3)])
        self.assertEqual([s[1]["priority"] for s in self.send.sent], [5, 4, 3])

    def test_stops_after_three_failures_and_probes_every_ten_minutes(self) -> None:
        n = self.started()
        self.send.fail = True
        evs = [ev("question:a", 5), ev("question:b", 3)]
        for i in range(3):
            self.assertFalse(n.stopped)
            n.observe(evs)
            self.clock.t += 1
        self.assertTrue(n.stopped)
        self.assertEqual(n.failures, 3)
        state = n.state()
        self.assertTrue(state["stopped"])
        self.assertEqual(state["pending"], 2)
        self.assertEqual(state["last_error"], "URLError")
        self.assertNotIn("tk_secret", json.dumps(state))
        # 止めている間は、差分が来ても送らない
        self.send.fail = False
        n.observe(evs + [ev("question:c", 4)])
        self.assertEqual(self.send.sent, [])
        self.assertEqual(n.pending, 3)
        self.assertFalse(n.due())
        # 10 分たったら 1 通だけ試し、通れば残りを優先度の高い順に送る
        self.clock.t += notify.PROBE_GAP
        self.assertTrue(n.due())
        n.observe(evs + [ev("question:c", 4)])
        self.assertEqual([s[1]["priority"] for s in self.send.sent], [5, 4, 3])
        self.assertFalse(n.stopped)
        self.assertEqual(n.pending, 0)

    def test_probe_tries_only_one_message_while_down(self) -> None:
        n = self.started()
        self.send.fail = True
        evs = [ev("question:a", 5), ev("question:b", 3)]
        calls: list[tuple[str, bytes, dict[str, str]]] = []
        orig = self.send.__call__

        def counting(url: str, body: bytes, headers: dict[str, str]) -> None:
            calls.append((url, body, headers))
            return orig(url, body, headers)
        n.send = counting
        for _ in range(3):
            n.observe(evs)
        self.assertEqual(len(calls), 3)   # 1 回に 1 通だけ試す
        self.clock.t += notify.PROBE_GAP
        n.observe(evs)
        self.assertEqual(len(calls), 4)
        self.assertEqual(n.state()["next_try"], self.clock.t + notify.PROBE_GAP)

    def test_more_than_five_pending_become_one_summary(self) -> None:
        n = self.started()
        evs = [ev(f"question:{i}", 5 if i == 0 else 3) for i in range(3)] + [ev(f"failed:{i}", 4) for i in range(4)]
        n.observe(evs)
        self.assertEqual(len(self.send.sent), 1)
        body = self.send.sent[0][1]
        self.assertEqual(body["message"], "問い 3 件・失敗 4 件")
        self.assertEqual(body["priority"], 5)
        n.observe(evs)
        self.assertEqual(len(self.send.sent), 1)   # まとめた物も控えに入る

    def test_unsent_retry_on_next_diff_and_after_retry_gap(self) -> None:
        n = self.started()
        self.send.fail = True
        n.observe([ev("question:a")])
        self.assertEqual(n.pending, 1)
        self.assertFalse(n.due())
        self.clock.t += notify.RETRY_GAP
        self.assertTrue(n.due())
        self.send.fail = False
        n.observe([ev("question:a")])
        self.assertEqual(len(self.send.sent), 1)
        self.assertEqual(n.failures, 0)
        self.assertFalse(n.due())


if __name__ == "__main__":
    unittest.main()
