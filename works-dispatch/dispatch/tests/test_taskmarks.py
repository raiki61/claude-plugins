"""ログが正本で、部署の属性と順番待ちはその写し（taskmarks.py・startrows.py。docs/ledger.md の「正本を先に書き、写しは作り直す」）。

確かめる仕様: 出来事の行をログに書いた後のどこで処理が落ちても、ログから作り直せば、落ちなかったときと同じ属性になる。順番待ちに戻った件は、もう 1 度
受け直すか、渡し終えた物なら捨てる。部署を立てる途中で落ちたタスクには、--due が結末の行を書く。"""

from __future__ import annotations

import errno
import os
import pathlib
import typing
from unittest import mock

import gitx
import startrows
import taskmarks
import treeasks
import wakequeue
from nodes import deliver, provision, wake
from taskcore import ledger
from taskcore.ids import AskId
from .deliver_cases import GOOD
from .portstubs import swap_start
from .typed import company, department, given
from .wake_cases import HookBase
from .worlds import FlowWorld
from deptattrs import Attrs

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from rounds import Round
    from taskcore.logs import InboxDir
    from taskcore.viewtypes import LogRow


class CutShort(FlowWorld):
    """受けているタスクの出来事の行をログに書いた後、属性を書く前に落ちた部署。"""

    def setUp(self) -> None:
        super().setUp()
        self.summary = self.ask_then_summary(GOOD)
        self.ask = given(self.attrs().ask)

    def attrs(self, place: str | None = None) -> Attrs:
        return Attrs.of(self.g.worktree_attrs(place or self.place))

    def receiver(self, place: str | None = None) -> taskmarks.Receiver:
        return given(taskmarks.Receiver.at(place or self.place, self.g))

    def cut(self, cwd: str, *typed: str) -> None:
        """typed を打ち、行を書いた後の属性の書き込みを落とす。"""
        with mock.patch.object(taskmarks.Receiver, "rebuild", side_effect=OSError("落ちた")):
            self.main(cwd, *typed)

    def mended(self, place: str | None = None) -> Attrs:
        """ログから作り直した後の属性。もう 1 度回しても、書く物は無い。"""
        here = self.receiver(place)
        self.assertTrue(here.rebuild(), "落ちた後の属性が、ログより遅れていない")
        self.assertEqual(here.rebuild(), {})
        return self.attrs(place)

    def test_the_attributes_of_a_running_ask_never_need_mending(self) -> None:
        for typed in (["--wait", "持ち主の答え"], ["--deliver", self.summary]):
            with self.subTest(typed):
                self.expect(0, self.place, *typed)
                self.assertEqual(self.receiver().behind(self.attrs()), {})

    def test_a_wait_cut_short_is_marked_from_the_ledger(self) -> None:
        self.cut(self.place, "--wait", "持ち主の答え")
        self.assertIsNone(self.attrs().waiting)
        got = self.mended()
        self.assertEqual((got.ask, got.waiting, got.waiting_why), (self.ask, self.ask, "持ち主の答え"))

    def test_a_park_cut_short_frees_the_department_and_keeps_the_asker(self) -> None:
        boss = self.attrs().boss
        self.cut(self.place, "--wait", "持ち主の答え", "--park")
        got = self.mended()
        self.assertEqual((got.ask, got.boss), (None, None))
        [parked] = deliver.parked_of(got)
        self.assertEqual((parked["id"], parked["why"], parked["boss"]), (self.ask, "持ち主の答え", boss))

    def test_a_delivery_cut_short_does_not_leave_the_department_asked_again(self) -> None:
        self.expect(0, self.place, "--wait", "持ち主の答え")
        self.cut(self.place, "--deliver", self.summary)
        self.assertEqual(wake.pending(self.attrs()), self.ask)
        got = self.mended()
        self.assertEqual((got.delivered, got.waiting), (self.ask, None))

    def test_a_delivery_for_a_parked_ask_cut_short_takes_it_off_the_shelf(self) -> None:
        self.expect(0, self.place, "--wait", "持ち主の答え", "--park")
        self.cut(self.place, "--deliver", self.summary, "--for", self.ask)
        self.assertEqual(deliver.parked_of(self.mended()), [])

    def test_a_forward_cut_short_closes_the_ask_it_passed_on(self) -> None:
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "ask": "x-1", "boss": "社長室"}, self.g)
        self.cut(self.src, "--ask", "調べ", "--text", "回すタスク", "--forward")
        self.assertEqual(self.mended(self.src).delivered, "x-1")

    def test_a_row_that_cannot_be_logged_is_not_told_as_written(self) -> None:
        # ディスクの空きが無いなどで出来事の行を書けなければ、0 でない終了の値で、書けなかったと出す。属性も変えない
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "ask": "x-1", "boss": "社長室"}, self.g)
        real = deliver.log

        def full_at(kind: str) -> Callable[[InboxDir, LogRow], None]:
            def log(inbox: InboxDir, record: LogRow) -> None:
                if record.get("kind") == kind:
                    raise OSError(errno.ENOSPC, "空きが無い")
                real(inbox, record)
            return log
        for kind, cwd, typed in (("waiting", self.place, ["--wait", "持ち主の答え"]), ("waiting", self.place, ["--wait", "持ち主の答え", "--park"]),
                                 ("forwarded", self.src, ["--ask", "調べ", "--text", "回すタスク", "--forward"])):
            with self.subTest(typed), mock.patch.object(deliver, "log", full_at(kind)):
                before = self.attrs(cwd)
                code, out = self.main(cwd, *typed)
                self.assertEqual(code, 1, out)
                self.assertIn("ログに書けなかった", out)
                self.assertIn("空きが無い", out)
                self.assertEqual((self.attrs(cwd).ask, self.attrs(cwd).waiting, self.attrs(cwd).delivered), (before.ask, before.waiting, before.delivered))

    def test_an_ask_the_ledger_does_not_know_is_left_alone(self) -> None:
        # 依頼元の受信箱が読めない部署など。比べる行が無いのに印を外すと、受けているタスクを手放す
        provision.mark(self.place, self.src, {"ask": "知らない番号", "waiting": "知らない番号"}, self.g)
        self.assertEqual(self.receiver().rebuild(), {})

    def test_a_waiting_mark_from_before_the_ledger_had_such_rows_is_kept(self) -> None:
        # 回答待ちの行を書かなかった版の印。ログからは進行中に見えるが、外すと待っている部署に結果報告を促す
        provision.mark(self.place, self.src, {"waiting": self.ask, "waiting-why": "持ち主の答え"}, self.g)
        self.assertEqual(self.receiver().rebuild(), {})

    def test_due_mends_a_department_whose_conversation_is_not_running(self) -> None:
        self.cut(self.place, "--wait", "持ち主の答え")
        self.expect(0, self.src, "--due", "--dry-run")   # 試しは書かない
        self.assertIsNone(self.attrs().waiting)
        self.assertIn("調べ の属性をログに合わせた", self.expect(0, self.src, "--due"))
        self.assertEqual(self.attrs().waiting, self.ask)
        self.assertNotIn("ログに合わせた", self.expect(0, self.src, "--due"))

    def noted(self) -> list[str]:
        """--tree が出す、会社の注記。"""
        companies = [company("src", self.src, department(self.place, "dept/a", attrs=self.attrs()))]
        treeasks.annotate(companies, os.path.dirname(self.cfg), self.g, {})
        return companies[0]["health"]

    def test_tree_shows_a_department_behind_the_ledger_and_writes_nothing(self) -> None:
        usual = self.noted()
        self.cut(self.place, "--wait", "持ち主の答え")
        before = self.attrs()
        [note] = [x for x in self.noted() if x not in usual]
        self.assertIn("調べ", note)
        self.assertEqual(self.attrs(), before)

    def test_tree_names_a_department_whose_attributes_it_cannot_read(self) -> None:
        self.cut(self.place, "--wait", "持ち主の答え", "--park")
        usual = self.noted()
        provision.mark(self.place, self.src, {"parked": "{"}, self.g)
        [note] = [x for x in self.noted() if x not in usual]
        self.assertIn("company.parked", note)

    def test_tree_shows_an_ask_the_ledger_handed_over_but_no_department_holds(self) -> None:
        usual = self.noted()
        provision.mark(self.place, self.src, {"ask": None}, self.g)
        [note] = [x for x in self.noted() if x not in usual]
        self.assertIn(f"--withdraw {self.ask}", note)


class Handed(HookBase):
    """順番待ちの件を渡す途中で落ちた後の、次の待ち受け。"""

    def setUp(self) -> None:
        super().setUp()
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0", "boss": "前の依頼元"}, self.g)

    def waiting(self) -> list[str]:
        return [q["id"] for q in wakequeue.queued(self.inbox, self.g.admin_dir(self.place))]

    def test_an_ask_is_received_only_when_its_number_is_written(self) -> None:
        # 番号を先に書くと、依頼元を書く前に落ちたときに、前のタスクの依頼元へ結果報告が届く
        self.put("a1")
        real = self.g.set_worktree_attr

        def dies(cwd: str, name: str, value: str) -> None:
            if name == "ask":
                raise gitx.GitError("落ちた")
            real(cwd, name, value)
        self.g.set_worktree_attr = dies
        with self.assertRaises(gitx.GitError):
            self.checker()()
        self.assertEqual((self.g.worktree_attrs(self.place)["ask"], self.waiting()), ("a0", ["a1"]))
        self.g.set_worktree_attr = real
        self.assertEqual(self.checker()(), ("wake", "タスクです（タスク番号 a1）"))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"], self.waiting()), ("a1", "窓口", []))

    def assert_dropped(self) -> None:
        """順番待ちの先頭の a1 を渡さずに捨て、次の a2 を渡す。"""
        self.assertEqual(self.checker()(), wake.HOLD)
        self.assertEqual(self.waiting(), ["a2"])
        self.assertEqual([r["id"] for r in self.logged("held")], ["a1"])
        self.assertEqual(self.checker()(), ("wake", "タスクです（タスク番号 a2）"))

    def test_an_ask_withdrawn_in_the_ledger_is_dropped_when_it_comes_back(self) -> None:
        self.put("a1")
        self.put("a2")
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "withdrawn", "at": 1})
        self.assert_dropped()

    def test_an_ask_another_department_received_is_dropped_when_it_comes_back(self) -> None:
        other = self.g.add_worktree(str(pathlib.Path(self.place).parent / "other"), "dept/b", "main")
        os.makedirs(other, exist_ok=True)
        provision.mark(other, self.src, {"role": "作業", "name": "ほか", "ask": "a1"}, self.g)
        self.put("a1")
        self.put("a2")
        # 立てる途中で落ちて、結末の行がまだ無い
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "starting", "at": 1, "to": {"company": "co", "name": "ほか", "branch": "dept/b", "path": None, "root": self.src}})
        self.assert_dropped()


class Starting(FlowWorld):
    """部署を立ててタスクを渡す途中で落ちた --ask。"""

    def die_starting(self, reached: bool) -> AskId:
        """立てる道が落ちる。reached なら、部署がタスクを受けた後。"""
        self.shape('[[roles]]\nname = "作業"\n')

        def start(rnd: Round, *, extra_attrs: Mapping[str, str | None] | None = None, **kw: object) -> int:
            if reached:
                path = self.g.add_worktree(str(pathlib.Path(self.root) / "new"), given(rnd.a.branch), "origin/main")
                provision.mark(path, self.src, {**given(extra_attrs), "role": "作業", "name": rnd.a.task}, self.g)
            raise RuntimeError("落ちた")
        with swap_start(start), self.assertRaises(RuntimeError):
            self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        [begun] = self.logged("starting")
        self.assertEqual(self.logged("ask"), [])
        return given(begun["id"])

    def state(self, task: AskId) -> str:
        return ledger.build(deliver.records(self.inbox))["tasks"][task]["state"]

    def test_due_writes_how_a_start_cut_short_ended(self) -> None:
        for reached, state in ((True, "working"), (False, "failed")):
            with self.subTest(state):
                if not reached:
                    self.doCleanups()
                    self.setUp()
                task = self.die_starting(reached)
                self.expect(0, self.src, "--due")
                self.assertEqual(self.state(task), state)
                before = deliver.records(self.inbox)
                self.expect(0, self.src, "--due")   # 結末は 1 度だけ書く
                self.assertEqual(deliver.records(self.inbox), before)

    def test_due_leaves_a_start_still_running_alone(self) -> None:
        task = self.die_starting(False)
        with wakequeue.in_hand(self.inbox, task) as mine:   # 立てている処理が持つ錠
            self.assertTrue(mine)
            self.expect(0, self.src, "--due")
            self.assertEqual(self.logged("ask"), [])


class Across(FlowWorld):
    """頼んだ会社と受けた会社が別のとき（どちらの代表の clone も同じ名前のフォルダなので、会社の名前では見分けられない）。"""

    def setUp(self) -> None:
        super().setUp()
        self.there = str(pathlib.Path(self.root) / "elsewhere" / "src")
        other = self.other_clone(self.there)
        self.started = other.add_worktree(str(pathlib.Path(self.root) / "started"), "dept/b", "main")
        self.their_inbox = deliver.inbox_of(given(other.common_dir(self.there)))
        for inbox in (self.inbox, self.their_inbox):
            os.makedirs(inbox, exist_ok=True)
        self.here = given(taskmarks.Receiver.at(self.place, self.ports.git))

    def hold(self, task: str | None) -> None:
        """立てた先の部署が、タスク task を受けている形にする。"""
        provision.mark(self.started, self.there, {"role": "作業", "name": "直し", "ask": task}, self.ports.git)

    def begin(self) -> None:
        """もう 1 つの会社の受信箱から、そこに部署を立ててタスク x1 を渡し始めて、途中で落ちた。"""
        startrows.begin({"id": AskId("x1"), "at": 1, "to": {"company": "src", "name": "直し", "branch": "dept/b", "path": None}},
                        self.there, [self.their_inbox, self.inbox])

    def states(self) -> list[str]:
        """2 つの会社のログの、それぞれから見たタスク x1 の状態。"""
        return [given(ledger.standing(deliver.records(x), AskId("x1"))).state or "" for x in (self.inbox, self.their_inbox)]

    def test_a_start_cut_short_is_ended_by_the_company_that_asked_and_told_to_both(self) -> None:
        for held, state in (("x1", "working"), (None, "failed")):
            with self.subTest(state):
                if held is None:
                    self.doCleanups()
                    self.setUp()
                self.hold(held)
                self.begin()
                self.assertEqual(startrows.recover(self.inbox, self.ports), [])   # 立てる処理の錠は、頼んだ会社の受信箱に在る
                self.assertEqual(len(startrows.recover(self.their_inbox, self.ports)), 1)
                self.assertEqual(self.states(), [state, state])

    def test_an_ask_a_department_of_another_company_received_is_not_handed_again(self) -> None:
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId("x1"), "line": "タスク"})
        item = given(wakequeue.find(self.inbox, AskId("x1")))
        self.begin()
        self.hold(None)
        self.assertIsNone(self.here.spent(item))
        self.hold("x1")
        self.assertIsNotNone(self.here.spent(item))
        startrows.recover(self.their_inbox, self.ports)   # 結末の行を書いた後も同じ
        self.assertIsNotNone(self.here.spent(item))

    def test_an_ask_closed_only_in_the_askers_ledger_is_closed_in_the_department(self) -> None:
        provision.mark(self.place, self.src, {"ask": "x2", "boss": "ほかの会社の窓口", "boss-inbox": self.their_inbox}, self.ports.git)
        deliver.log(self.inbox, {"id": AskId("x2"), "kind": "handed", "at": 1, "place": self.place})
        self.assertEqual(self.here.rebuild(), {})
        deliver.log(self.their_inbox, {"id": AskId("d"), "kind": "deliver", "ask": AskId("x2"), "at": 2, "status": "sent"})
        self.assertEqual(self.here.rebuild()["delivered"], "x2")
