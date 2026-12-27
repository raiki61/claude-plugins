"""ルートの pytest の置き場（tests/py/）の共通の支度。

- チェック（飛ばしは失敗・テストが 1 件も無いファイルは失敗）は同じ置き場の fence.py で載せる（2026-12-06 に graphloops/tests/py から移した）。
  チェックの赤は内側に回した pytest で test_fence.py が確かめる（pytester を下の pytest_plugins で載せる）
- 集めたテストの数の定数は置かない（2026-11-18 にやめた。理由は fence.py の頭）
"""
import pathlib
import sys
import types

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]   # この置き場の部品と、ルートの tests/ の共有の部品
import fence  # noqa: E402
import gate_hook  # noqa: E402
import pytest  # noqa: E402

pytest_plugins = ("pytester",)


def pytest_configure(config: pytest.Config) -> None:
    fence.install(config, HERE)


@pytest.fixture
def desk(tmp_path: pathlib.Path) -> gate_hook.Desk:
    """gates のフックを、空の設定の置き場で起動する机（gate_hook.Desk）"""
    return gate_hook.Desk(tmp_path / "desk")


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> types.ModuleType:
    """投稿の初見読みのゲートのモジュール。状態の置き場は試験ごとに空"""
    return gate_hook.load_gate(monkeypatch, tmp_path / "gate-config")
