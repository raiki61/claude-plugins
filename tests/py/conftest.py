"""ルートの pytest の置き場（tests/py/）の共通の支度。

- チェック（飛ばしは失敗・テストが 1 件も無いファイルは失敗）は同じ置き場の fence.py で載せる（2026-12-06 に graphloops/tests/py から移した）。
  チェックの赤は内側に回した pytest で test_fence.py が確かめる（pytester を下の pytest_plugins で載せる）
- 集めたテストの数の定数は置かない（2026-11-18 にやめた。理由は fence.py の頭）
"""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fence  # noqa: E402
import gate_hook  # noqa: E402
import pytest  # noqa: E402

pytest_plugins = ("pytester",)


def pytest_configure(config):
    fence.install(config, HERE)


@pytest.fixture
def desk(tmp_path):
    """gates のフックを、空の設定の置き場で起動する机（gate_hook.Desk）"""
    return gate_hook.Desk(tmp_path / "desk")


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """投稿の初見読みのゲートのモジュール。状態の置き場は試験ごとに空"""
    return gate_hook.load_gate(monkeypatch, tmp_path / "gate-config")
