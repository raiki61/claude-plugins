"""部署の会話に添える、その部署が出した結果報告の開いた持ち主の問い（roleopen.owner_open）と、その作業場から打つ --settle の試験。
結果報告の行は依頼元の受信箱にだけ在るので、どの会社の受信箱に書いても、依頼の無い結果報告（ask が null）でも、その部署の会話に
添えられ、同じ作業場から閉じられること（タスク 7e5ec5）。ログは一時のフォルダの本物、git は偽物。"""

import argparse
import contextlib
import io
import os
import tempfile
import unittest

from taskcore.ids import AskId, SessionId
from taskcore.logs import InboxDir
from deptattrs import Attrs
import boardsettle
from ports import chat
import deliver_close
import roleopen
from nodes import deliver, provision
from taskcore import ledger
from taskcore.questions import OWNER_KEYS
from .fakegit import FakeGit
from .portstubs import BarePorts, swap
from .typed import given


SID = "s-dept"
QUESTION = "名前を A と B のどちらにするか"


def summary(question: str) -> str:
    return (f'+++\n[[open]]\nquestion = "{question}"\nholder = "{OWNER_KEYS["owner:choose"]}"\n+++\n'
            "## 結論\n決めた\n## 決め手\nhttps://example.com/\n")


class OwnerOpen(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.g = FakeGit(os.path.join(self.tmp, "own"), {"README.md": "x"})
        self.dept = self.g.add_worktree(os.path.join(self.tmp, "dept"), "work/a", "origin/main")
        self.common = self.g.common_dir(self.dept)
        provision.mark(self.dept, self.g.source, {"role": "作業", "name": "設計", "session": SID}, self.g)
        # 依頼元はほかの会社。その受信箱は作業場の会社のログのどの行からも指されない
        self.other = InboxDir(os.path.join(self.tmp, "other", ".git", "company", "inbox"))
        os.makedirs(self.other)
        self.now = 1000.0
        self.ports = BarePorts(git=self.g, now=self.now)

    def deliver_to(self, inbox: InboxDir, did: str, place: str, ask_id: AskId | None = None) -> list[str]:
        """--deliver が書くのと同じ形の結果報告の行を inbox に書き、作業場が部署なら書いた先を控える（deliver_close.sent_to）。"""
        path = deliver.put(inbox, f"{did}-deliver.md", summary(QUESTION))
        deliver.log(inbox, {"id": AskId(did), "kind": "deliver", "ask": ask_id, "at": self.now, "status": "sent", "from": {"name": "設計", "place": place},
                            "to": {"name": "相談"}, "file": path, "holders": [{"holder": OWNER_KEYS["owner:choose"], "ask": None}]})
        return deliver_close.sent_to(deliver_close.Dept(self.ports, place, self.g.common_dir(place), Attrs.of(self.g.worktree_attrs(place))), inbox)

    def note(self, sid: str = SID) -> str | None:
        return roleopen.owner_open({"session_id": SessionId(sid)}, self.dept, Attrs.of(self.g.worktree_attrs(self.dept)), "RUN", git=self.g)

    def settle(self, target: str) -> int:
        a = argparse.Namespace(settle=[target], before=None, text="持ち主が A と答えた", dry_run=False, copies=False, answer=False, config=None)
        with swap(chat, "session_of", chat.session_of)(lambda env: SessionId(SID)), contextlib.redirect_stdout(io.StringIO()):
            return boardsettle.settle(a, self.ports, self.dept)

    def test_delivery_to_another_company_without_ask_is_listed_and_settled_here(self) -> None:
        """依頼の無い結果報告を、作業場の会社のログからたどれない受信箱に書いても、部署の会話に問いが添えられ、その作業場の --settle で閉じる。"""
        did = AskId("20261206-075041-280b7e")
        self.assertEqual(self.deliver_to(self.other, did, self.dept), [])
        got = self.note()
        self.assertIsNotNone(got)
        self.assertIn(f"`{did}#1`: {QUESTION}", given(got))
        self.assertEqual(self.settle(f"{did}#1"), 0)
        settled = [r for r in deliver.records(self.other) if r.get("kind") == "settled"]
        self.assertEqual([r["deliver"] for r in settled], [did])   # 閉じた印は結果報告の置き場の受信箱に書く
        self.assertIsNone(self.note())

    def test_a_question_closed_through_its_copy_in_another_company_is_no_longer_listed(self) -> None:
        """依頼元が問いを上へ返した写し（of）はほかの会社の受信箱に在る。部署のログからそこをたどらなくても、写しを閉じれば元にも印が付き、添えなくなる。"""
        did, up = AskId("20261206-075041-280b7e"), AskId("20261206-080000-0c0c0c")
        own = ledger.inbox_of(given(self.common))
        os.makedirs(own, exist_ok=True)
        self.deliver_to(own, did, self.dept)
        path = deliver.put(self.other, f"{up}-deliver.md", summary(QUESTION))
        deliver.log(self.other, {"id": up, "kind": "deliver", "ask": None, "at": self.now + 1, "status": "sent", "from": {"name": "相談", "place": "/elsewhere"},
                                 "to": {"name": "司令塔"}, "file": path,
                                 "holders": [{"holder": OWNER_KEYS["owner:choose"], "ask": None, "of": f"{did}#1"}]})
        self.assertIn(f"`{did}#1`", given(self.note()))
        with swap(deliver, "place_inboxes", deliver.place_inboxes)(lambda common, attrs: [own, self.other]):   # 写しの在る会社から打った --settle
            self.assertEqual(self.settle(f"{up}#1"), 0)
        self.assertIsNone(self.note())

    def test_each_inbox_is_kept_once(self) -> None:
        """同じ受信箱へ何度結果報告しても控えは 1 つ。別の会社の受信箱も足され、どちらの問いも添えられる。"""
        own = ledger.inbox_of(given(self.common))
        os.makedirs(own, exist_ok=True)
        self.deliver_to(self.other, "20261206-075041-111111", self.dept)
        self.deliver_to(self.other, "20261206-083435-222222", self.dept)
        self.deliver_to(own, "20261206-084714-333333", self.dept)
        self.assertEqual(deliver.delivered_to(Attrs.of(self.g.worktree_attrs(self.dept))), [self.other, own])
        got = self.note()
        for did in ("20261206-075041-111111", "20261206-083435-222222", "20261206-084714-333333"):
            self.assertIn(f"`{did}#1`", given(got))

    def test_unreadable_record_is_not_overwritten(self) -> None:
        """控えが読めない（JSON の並びでない）ときは、空として上書きせずに注記を返す（前の控えを消さない）。"""
        provision.mark(self.dept, self.g.source, {deliver.DELIVERED_TO: "{broken"}, self.g)
        got = self.deliver_to(self.other, "20261206-092000-666666", self.dept)
        self.assertEqual(len(got), 1)
        self.assertIn(f"company.{deliver.DELIVERED_TO}", got[0])
        self.assertEqual(self.g.worktree_attrs(self.dept)[deliver.DELIVERED_TO], "{broken")

    def test_not_listed_without_own_delivery(self) -> None:
        """結果報告していない部署・ほかの作業場が出した結果報告・席の無い会話には添えない。"""
        self.assertIsNone(self.note())
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        deliver.log(self.other, {"id": AskId("20261206-090000-444444"), "kind": "deliver", "ask": None, "at": self.now, "from": {"place": elsewhere},
                                 "file": deliver.put(self.other, "x-deliver.md", summary(QUESTION)),
                                 "holders": [{"holder": OWNER_KEYS["owner:choose"], "ask": None}]})
        provision.mark(self.dept, self.g.source, {deliver.DELIVERED_TO: f'["{self.other}"]'}, self.g)
        self.assertIsNone(self.note())   # 控えた受信箱に在っても、この作業場から出した行でなければ出さない
        self.deliver_to(self.other, "20261206-091000-555555", self.dept)
        self.assertIsNone(self.note(sid="s-another"))


if __name__ == "__main__":
    unittest.main()
