"""順番待ち（wakequeue）とログの射影（taskcore）を、でたらめな順の操作で動かし、いつも成り立つはずの条件を確かめる試験の入口。操作と条件は
queue_machine.py・ledger_machine.py・start_machine.py（部署を立てる道）。

操作の列は Hypothesis（https://hypothesis.readthedocs.io/en/latest/stateful.html ）が作り、条件が崩れたら短く縮めた列を出す。Hypothesis は試験だけの
依存で、版は tests/py/requirements.txt。入っていないローカルでは見送り、CI は .github/workflows/test.yml が入れる（入れ忘れは
tests/run/70-attention-plugins.sh の「# SKIP hypothesis」の行が赤にする）。
"""

from __future__ import annotations

import importlib.util
import os
import threading
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId
from gitcore import GitDir
from taskcore.logs import InboxDir
import wakequeue
from . import scratch
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from hypothesis.stateful import RuleBasedStateMachine

HAS_HYPOTHESIS = importlib.util.find_spec("hypothesis") is not None


class Overlap(unittest.TestCase):
    """状態の機械は操作を 1 つずつ動かすので、1 つの操作の中の、読んでから書くまでの間には何も挟めない。そこはスレッドで重ねて確かめる。"""

    def overlap(self, change: Callable[[wakequeue.Found, InboxDir, GitDir, wakequeue.Change], object]) -> tuple[wakequeue.Found | None, wakequeue.Found | None]:
        """件 a1 を change（wakequeue の書き換えの入口）で書き換えている途中に、ほかが同じ件を取る。(ほかが取れた件, 終わった後に順番待ちに在る件)。"""
        root = scratch(prefix="dispatch-overlap-")
        inbox, place = InboxDir(os.path.join(root, "inbox")), GitDir(os.path.join(root, "甲", ".git"))
        wakequeue.enqueue(inbox, place, {"id": AskId("a1")})
        item, got = wakequeue.find(inbox, AskId("a1")), []
        other = threading.Thread(target=lambda: got.append(wakequeue.pull(given(item))))

        def during(now: wakequeue.Item) -> wakequeue.Item:   # 今の件を読んだ後で、書く前
            other.start()
            other.join(0.3)   # 入口が錠を持たなければ、この間に取り終える
            return {**now, "front": 1.0}
        change(given(item), inbox, place, during)
        other.join(30)
        self.assertFalse(other.is_alive(), "錠が放されない")
        return got[0], wakequeue.find(inbox, AskId("a1"))

    def test_a_task_pulled_while_it_is_being_edited_has_the_edit_and_does_not_come_back(self) -> None:
        pulled, left = self.overlap(lambda item, inbox, place, during: wakequeue.edit(item, during))
        self.assertEqual((given(pulled)["front"], left), (1.0, None))

    def test_a_task_pulled_while_it_is_being_moved_stays_only_in_the_new_queue(self) -> None:
        pulled, left = self.overlap(lambda item, inbox, place, during: wakequeue.move(item, inbox, GitDir(place + "-乙"), during))
        self.assertEqual((pulled, given(left)["front"]), (None, 1.0))


@unittest.skipUnless(HAS_HYPOTHESIS, "hypothesis: 操作の列を作る Hypothesis が入っていない（版は tests/py/requirements.txt。CI はどの OS にも入れる）")
class Machines(unittest.TestCase):
    def setUp(self) -> None:
        # Hypothesis は控えを今のフォルダの .hypothesis に書く。作業ツリーに残さないよう、一時のフォルダへ向ける（読み込みより前に要る）
        place = mock.patch.dict(os.environ, {"HYPOTHESIS_STORAGE_DIRECTORY": scratch(prefix="dispatch-hypothesis-")})
        place.start()
        self.addCleanup(place.stop)

    def run_machine(self, machine: type[RuleBasedStateMachine], examples: int, steps: int) -> None:
        """machine を、いつも同じ列（derandomize）で動かす。CI の遅い回で赤くしないよう、時間の線（deadline・too_slow）は見ない。"""
        import hypothesis
        from hypothesis import stateful
        stateful.run_state_machine_as_test(machine, settings=hypothesis.settings(
            max_examples=examples, stateful_step_count=steps, derandomize=True, deadline=None, database=None,
            suppress_health_check=[hypothesis.HealthCheck.too_slow]))

    def test_the_queue_keeps_every_task_in_one_place_and_in_order_and_loses_no_change(self) -> None:
        from .queue_machine import QueueMachine
        self.run_machine(QueueMachine, examples=150, steps=40)

    def test_a_task_handed_to_a_new_department_is_worked_on_in_one_place_however_the_start_ends(self) -> None:
        from .start_machine import StartMachine
        self.run_machine(StartMachine, examples=30, steps=12)

    def test_a_task_is_claimed_by_one_taker_at_a_time(self) -> None:
        from .ledger_machine import ClaimMachine
        self.run_machine(ClaimMachine, examples=400, steps=30)

    def test_the_ledger_keeps_every_task_with_one_holder_and_never_reopens_it(self) -> None:
        from .ledger_machine import LedgerMachine
        self.run_machine(LedgerMachine, examples=100, steps=40)
