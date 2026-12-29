"""部署がタスクを取る所（taskclaim）の試験。同じタスクに会話を 2 本立てない（my_notes のタスク f0e56a）。"""

from __future__ import annotations

import json
import os
import tempfile
import types
import typing
import unittest

from taskcore.ids import AskId
from taskcore.logs import InboxDir
import taskclaim
from deptattrs import Attrs
from nodes import deliver
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Mapping

TID = AskId("20261207-010203-abcdef")
GIT = types.SimpleNamespace(common_dir=lambda path: None)


class TaskClaim(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"XDG_STATE_HOME": os.path.join(self.tmp.name, "state")}
        self.box = InboxDir(os.path.join(self.tmp.name, "co", ".git", "company", "inbox"))
        os.makedirs(self.box)
        deliver.log(self.box, {"id": TID, "kind": "ask", "at": 1.0, "status": "queued", "title": "t",
                               "to": {"company": "co", "name": "dept"}, "from": {"name": "相談"}})
        self.now = [1000.0]
        self.src = os.path.join(self.tmp.name, "co")

    def book(self) -> taskclaim.Book:
        """この場の受信箱と時計で取る台帳。"""
        return taskclaim.Book([self.box], GIT, self.env, clock=lambda: self.now[0])

    def take(self, branch: str | None, ask_id: str = TID) -> taskclaim.Claimed:
        return taskclaim.take(AskId(ask_id), self.src, branch, self.book())

    def stamp(self, branch: str | None) -> str:
        """branch の部署が取った印。取れなければ試験を赤にする。"""
        got = self.take(branch)
        assert isinstance(got, taskclaim.Taken), got
        return got.stamp

    def test_the_claimant_is_a_valid_short_name_per_clone_and_branch(self) -> None:
        a = taskclaim.claimant_of(self.src, "work/ask-f0e56a")
        self.assertRegex(given(a), r"\Alocal/dept-work-ask-f0e56a-[0-9a-f]{8}\Z")
        self.assertEqual(a, taskclaim.claimant_of(self.src, "work/ask-f0e56a"))
        self.assertNotEqual(a, taskclaim.claimant_of(os.path.join(self.tmp.name, "other"), "work/ask-f0e56a"))
        self.assertRegex(given(taskclaim.claimant_of(self.src, "仕組み/" + "x" * 80)), r"\Alocal/dept-x{40}-[0-9a-f]{8}\Z")
        self.assertIsNone(taskclaim.claimant_of(self.src, None))

    def test_another_department_cannot_take_a_task_held_by_a_live_department(self) -> None:
        mine = json.loads(self.stamp("work/a"))
        self.assertEqual((mine["ask"], mine["fence"], mine["until"]), (TID, 1, 1000.0 + taskclaim.TTL))
        self.assertIsInstance(self.take("work/a"), taskclaim.Taken, "同じ部署の起動し直しは通る")
        held = self.take("work/b")
        assert isinstance(held, taskclaim.Held), held
        self.assertIn(mine["claimant"], held.why)
        self.now[0] += taskclaim.TTL   # 落ちた部署の lease は期限で切れる
        self.assertIsInstance(self.take("work/b"), taskclaim.Taken)

    def test_release_lets_another_department_take_it_at_once(self) -> None:
        self.assertIsNone(taskclaim.release(self.stamp("work/a"), self.book()))
        self.assertIsInstance(self.take("work/b"), taskclaim.Taken)
        rows = [r for r in deliver.records(self.box) if r.get("kind") == "claim"]
        self.assertEqual([(r["op"], r["id"], r["from"]) for r in rows],
                         [("acquire", TID, {"name": "local"}), ("release", TID, {"name": "local"}), ("acquire", TID, {"name": "local"})])

    def test_a_claim_is_kept_with_the_task_after_another_company_refused_it(self) -> None:
        # ほかの会社 co2 への頼み直しが断られ、その行だけが co2 のログに在る。co2 から見て取っても、取りは co に残り、co から見える
        refused = InboxDir(os.path.join(self.tmp.name, "co2", ".git", "company", "inbox"))
        os.makedirs(refused)
        deliver.log(refused, {"id": TID, "kind": "ask", "at": 2.0, "status": "failed", "to": {"company": "co2", "name": "作業"}, "from": {"name": "相談"}})
        both = taskclaim.Book([refused, self.box], GIT, self.env, clock=lambda: self.now[0])
        self.assertIsInstance(taskclaim.take(TID, self.src, "work/a", both), taskclaim.Taken)
        self.assertIsInstance(self.take("work/b"), taskclaim.Held)

    def test_unknown_or_closed_tasks_are_handed_without_a_claim(self) -> None:
        self.assertIsInstance(self.take("work/a", "20261207-010203-000000"), taskclaim.Skipped)
        deliver.log(self.box, {"id": TID, "kind": "withdrawn", "at": 2.0})
        self.assertIsInstance(self.take("work/a"), taskclaim.Skipped)
        self.assertIsInstance(taskclaim.take(TID, self.src, None, taskclaim.Book([self.box], GIT, self.env)), taskclaim.Skipped)

    def keep(self, attrs: Mapping[str, str | None]) -> tuple[str | types.EllipsisType | None, str | None]:
        return taskclaim.keep(Attrs.of(attrs), self.tmp.name, GIT, self.env, clock=lambda: self.now[0])

    def test_keep_renews_only_past_half_the_ttl_and_retakes_a_lapsed_lease(self) -> None:
        stamp = self.stamp("work/a")
        attrs: dict[str, str | None] = {"ask": TID, "claim": stamp, "boss-inbox": self.box}
        self.assertEqual(self.keep(attrs), (..., None))   # まだ半分より長く残る
        self.now[0] += taskclaim.TTL * 0.75
        stamp2, told = self.keep(attrs)
        self.assertIsNone(told)
        assert isinstance(stamp2, str)
        self.assertEqual(json.loads(stamp2)["until"], self.now[0] + taskclaim.TTL)
        self.now[0] += taskclaim.TTL * 2   # 長いターンで切れた: 誰も持たなければ取り直す
        stamp3, told = self.keep({**attrs, "claim": stamp2})
        self.assertIsNone(told)
        assert isinstance(stamp3, str)
        self.assertEqual(json.loads(stamp3)["fence"], 2)

    def test_keep_drops_the_mark_when_another_holds_the_task_or_it_closed(self) -> None:
        stamp = self.stamp("work/a")
        attrs: dict[str, str | None] = {"ask": TID, "claim": stamp, "boss-inbox": self.box}
        self.now[0] += taskclaim.TTL
        self.assertIsInstance(self.take("work/b"), taskclaim.Taken)
        stamp2, told = self.keep(attrs)
        self.assertIsNone(stamp2)
        self.assertIn("ほかの取り手", given(told))
        self.assertEqual(self.keep({**attrs, "ask": "20261207-010203-111111"}), (None, None), "前のタスクの印は消す")
        self.assertEqual(self.keep({"ask": TID}), (..., None), "印が無ければ何もしない")
        stamp_b = self.stamp("work/b")
        deliver.log(self.box, {"id": TID, "kind": "withdrawn", "at": 3.0})
        self.now[0] += taskclaim.TTL * 0.75   # 延ばす時刻まで進める
        self.assertEqual(self.keep({**attrs, "claim": stamp_b}), (None, None), "閉じたタスクの印は消す")


if __name__ == "__main__":
    unittest.main()
