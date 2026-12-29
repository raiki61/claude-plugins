"""待ちだけの見立て（taskcore/blocked）: 返事の期限を過ぎたタスクと、--todo --blocked の一覧。"""

from __future__ import annotations

import typing
import unittest

from . import DISPATCH  # noqa: F401
from taskcore import blocked, ledger
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow

DAY = blocked.REPLY_WITHIN


def ask(i: str, at: float, on: float | None = None, queued: bool = False) -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": "queued" if queued else "sent", "on": on, "title": f"題 {i}", "from": {"name": "段取り", "place": "/desk"},
            "to": {"company": "co", "name": "仕組み", "path": "/co/dept"}, "file": None, "cause": None}


class Late(unittest.TestCase):
    def late(self, *rows: LogRow, now: float) -> list[str]:
        return [x.id for x in blocked.late(rows, now)]

    def test_the_deadline_is_the_one_asked_for_or_a_day_after_the_ask(self) -> None:
        rows = (ask("a", 1), ask("b", 1, on=50), ask("c", 1, on=9 * DAY), ask("d", 1, queued=True))
        self.assertEqual(self.late(*rows, now=49), [])
        self.assertEqual(self.late(*rows, now=50), ["b"])
        self.assertEqual(self.late(*rows, now=DAY + 1), ["a", "b", "d"])

    def test_asking_again_keeps_a_deadline_that_is_still_ahead_and_restarts_the_default(self) -> None:
        self.assertEqual(self.late(ask("a", 1, on=5 * DAY), ask("a", DAY), now=3 * DAY), [])
        self.assertEqual(self.late(ask("a", 1, on=5 * DAY), ask("a", DAY), now=5 * DAY), ["a"])
        self.assertEqual(self.late(ask("a", 1, on=50), ask("a", DAY), now=2 * DAY - 1), [])   # 頼み直した時に、もう過ぎていた
        failed: LogRow = {**ask("a", 2, on=50), "status": "failed"}
        self.assertEqual(self.late(ask("a", 1, on=5 * DAY), failed, now=3 * DAY), [])   # 通らなかった頼み直しは、期限を替えない

    def test_an_ask_is_told_once_for_each_time_it_was_asked(self) -> None:
        told: LogRow = {"id": AskId("a"), "kind": "reminded", "at": 2 * DAY}
        again = ask("a", 3 * DAY)
        for rows, want in (([ask("a", 1)], ["a"]), ([ask("a", 1), told], []), ([ask("a", 1), told, again], ["a"])):
            self.assertEqual([x.id for x in blocked.late(rows, 5 * DAY, untold=True)], want)

    def test_only_an_ask_its_department_can_move_is_late(self) -> None:
        wait: LogRow = {"id": AskId("a"), "kind": "waiting", "at": 2, "why": "どちらにするか"}
        self.assertEqual(self.late(ask("a", 1), wait, now=2 * DAY), [])   # 人の回答待ち
        self.assertEqual(self.late(ask("a", 1), wait, {"id": AskId("a"), "kind": "resumed", "at": 3}, now=2 * DAY), ["a"])
        self.assertEqual(self.late(ask("a", 1), {"id": AskId("f"), "kind": "deliver", "ask": AskId("a"), "at": 2, "status": "sent"}, now=2 * DAY), [])
        self.assertEqual(self.late(ask("a", 1), {"id": AskId("a"), "kind": "withdrawn", "at": 2}, now=2 * DAY), [])


class Listing(unittest.TestCase):
    def test_waits_come_longest_first_with_who_moves_next(self) -> None:
        rows: list[LogRow] = [
            ask("late", 1), ask("fresh", 2 * DAY), ask("asked", 2), {"id": AskId("asked"), "kind": "waiting", "at": 5, "why": "どちらにするか"}]
        got = blocked.listing(ledger.build(rows), rows, 2 * DAY)
        self.assertEqual([(b["reason"], b["id"], b["who"], b["since"], b["why"]) for b in got], [
            ("回答待ち", "asked", "人", 5, "どちらにするか"),
            ("期限切れ", "late", "co/仕組み", DAY + 1, None)])


if __name__ == "__main__":
    unittest.main()
