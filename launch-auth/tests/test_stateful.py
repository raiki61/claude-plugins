"""中継（shim）の置き場を、でたらめな順の操作で動かし、いつも成り立つはずの条件（中継は自分を呼び続けない・ほかの中継を壊さない）を確かめる試験の
入口。操作と条件は shim_machine.py。

操作の列は Hypothesis（https://hypothesis.readthedocs.io/en/latest/stateful.html ）が作り、条件が崩れたら短く縮めた列を出す。Hypothesis は試験だけの
依存で、版は tests/py/requirements.txt。入っていないローカルでは見送り、CI は .github/workflows/test.yml が入れる（works-dispatch の同じ形の試験と
同じ解釈系で回るので、入れ忘れは tests/run/70-attention-plugins.sh の「# SKIP hypothesis」の行が赤にする）。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import tempfile
import unittest
from unittest import mock

HAS_HYPOTHESIS = importlib.util.find_spec("hypothesis") is not None


@unittest.skipUnless(HAS_HYPOTHESIS, "hypothesis: 操作の列を作る Hypothesis が入っていない（版は tests/py/requirements.txt。CI はどの OS にも入れる）")
@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "偽の bun をシェルの台本で置き、途中で止まるフックを fork で作るので POSIX だけ")
class Shims(unittest.TestCase):
    def test_shims_shared_by_conversations_never_call_themselves_and_never_break_each_other(self) -> None:
        # Hypothesis は控えを今のフォルダの .hypothesis に書く。作業ツリーに残さないよう、一時のフォルダへ向ける（読み込みより前に要る）
        place = tempfile.mkdtemp(prefix="launch-auth-hypothesis-")
        self.addCleanup(shutil.rmtree, place, ignore_errors=True)
        with mock.patch.dict(os.environ, {"HYPOTHESIS_STORAGE_DIRECTORY": place}):
            import hypothesis
            from hypothesis import stateful
            from shim_machine import ShimMachine, quiet
            with quiet():
                # いつも同じ列（derandomize）で動かす。CI の遅い回で赤くしないよう、時間の線（deadline・too_slow）は見ない
                stateful.run_state_machine_as_test(ShimMachine, settings=hypothesis.settings(
                    max_examples=40, stateful_step_count=15, derandomize=True, deadline=None, database=None,
                    suppress_health_check=[hypothesis.HealthCheck.too_slow]))


if __name__ == "__main__":
    unittest.main()
