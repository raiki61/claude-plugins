"""記録の検証器の、語 → 性質の表の組み立て（convergence-loops/scripts/record_common.py の table_rows）の決まり。

表は検証器の import の時に組むので、壊れた表が普通の例外で落ちると終了の値が 1 になり、「阻害要因あり」と区別が付かない。どの壊れ方でも
2（記録の不正）で終わることを見る。
"""
from __future__ import annotations

import typing

import pytest
from gate_hook import REPO

WORDS = ("pass", "stop")


class Row(typing.NamedTuple):
    blocks: bool
    why: str


def _whole() -> dict[str, Row]:
    return {"pass": Row(False, "済んだ"), "stop": Row(True, "止める")}


def _word_without_row() -> dict[str, Row]:
    return {"pass": Row(False, "済んだ")}


def _row_without_column() -> dict[str, Row]:
    columns: list[typing.Any] = [True]
    return {**_whole(), "stop": Row(*columns)}


@pytest.fixture(autouse=True)
def _scripts_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(REPO / "convergence-loops" / "scripts"))


def test_a_whole_table_is_returned() -> None:
    import record_common
    assert record_common.table_rows("状態", WORDS, _whole) == _whole()


@pytest.mark.parametrize("rows, said", [(_word_without_row, "語が無い: ['stop']"), (_row_without_column, "'why'")],
                         ids=["word-without-row", "row-without-column"])
def test_a_broken_table_ends_as_an_invalid_record(rows: typing.Callable[[], dict[str, Row]], said: str, capsys: pytest.CaptureFixture[str]) -> None:
    import record_common
    with pytest.raises(SystemExit) as ended:
        record_common.table_rows("状態", WORDS, rows)
    err = capsys.readouterr().err
    assert ended.value.code == 2
    assert "記録が不正: 状態 の表に" in err and said in err
