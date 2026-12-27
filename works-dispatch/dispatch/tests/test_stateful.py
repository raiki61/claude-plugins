"""順番待ち（wakequeue）とログの射影（taskcore）を、でたらめな順の操作で動かし、いつも成り立つはずの条件を確かめる試験の入口。操作と条件は
queue_machine.py と ledger_machine.py。

操作の列は Hypothesis（https://hypothesis.readthedocs.io/en/latest/stateful.html ）が作り、条件が崩れたら短く縮めた列を出す。Hypothesis は試験だけの
依存で、版は scripts/lint-requirements.txt。入っていないローカルでは見送り、CI は .github/workflows/test.yml が入れる（入れ忘れは
tests/run/70-attention-plugins.sh の「# SKIP hypothesis」の行が赤にする）。
"""

import importlib.util
import os
import unittest
from unittest import mock

from . import scratch

HAS_HYPOTHESIS = importlib.util.find_spec("hypothesis") is not None


@unittest.skipUnless(HAS_HYPOTHESIS, "hypothesis: 操作の列を作る Hypothesis が入っていない（版は scripts/lint-requirements.txt。CI はどの OS にも入れる）")
class Machines(unittest.TestCase):
    def setUp(self):
        # Hypothesis は控えを今のフォルダの .hypothesis に書く。作業ツリーに残さないよう、一時のフォルダへ向ける（読み込みより前に要る）
        place = mock.patch.dict(os.environ, {"HYPOTHESIS_STORAGE_DIRECTORY": scratch(prefix="dispatch-hypothesis-")})
        place.start()
        self.addCleanup(place.stop)

    def run_machine(self, machine, examples, steps):
        """machine を、いつも同じ列（derandomize）で動かす。CI の遅い回で赤くしないよう、時間の線（deadline・too_slow）は見ない。"""
        import hypothesis
        from hypothesis import stateful
        stateful.run_state_machine_as_test(machine, settings=hypothesis.settings(
            max_examples=examples, stateful_step_count=steps, derandomize=True, deadline=None, database=None,
            suppress_health_check=[hypothesis.HealthCheck.too_slow]))

    def test_the_queue_keeps_every_task_in_one_place_and_in_order(self):
        from .queue_machine import QueueMachine
        self.run_machine(QueueMachine, examples=60, steps=30)

    def test_a_task_is_claimed_by_one_taker_at_a_time(self):
        from .ledger_machine import ClaimMachine
        self.run_machine(ClaimMachine, examples=400, steps=30)

    def test_the_ledger_keeps_every_task_with_one_holder_and_never_reopens_it(self):
        from .ledger_machine import LedgerMachine
        self.run_machine(LedgerMachine, examples=100, steps=40)
