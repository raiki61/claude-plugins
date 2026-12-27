"""記録の検証器 scripts/review-record.py の検査（ルートの台本の review-record.py のセクションを同じプロセスへ移した物。台本の側は
2026-12-09 に消した。タスク bab6a2）。

- test_validator: 表（review_record_cases.CASES）の 1 行 = 台本の検査 1 件。検証器を runpy で __main__ として走らせるので、
  終了コードの契約の境界（__main__ の段の try/except。想定外の例外を exit 2 に倒す）まで同じプロセスで通る
- test_validator_in_child: 表の where が smoke の行（再帰の深さが同じプロセスでは pytest の分だけ浅い）を子プロセスで起動し（cli）、
  test_validator と同じ check() で終了コード・標準出力・標準エラーを検める
- test_cli_smoke_*: 子プロセスでしか見えない物（終了コードそのもの・標準出力のバイト列の文字コード）だけを数件
"""
from __future__ import annotations

import os
import pathlib
import runpy
import subprocess
import sys
import typing

import broken_records
import coverage_proof
import pytest
from review_record_cases import ANY, CASES, Case

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
VALIDATOR = REPO / "convergence-loops" / "scripts" / "review-record.py"
PARTS = [t.stem for t in coverage_proof.targets(VALIDATOR) if t != VALIDATOR]


@pytest.fixture(scope="session")
def work(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """壊した記録の置き場"""
    w: pathlib.Path = tmp_path_factory.mktemp("broken")
    broken_records.write_all(w)
    return w


def resolve(arg: str, work: pathlib.Path) -> str:
    if arg == "--json":
        return arg
    return str(REPO / arg[len("repo:"):]) if arg.startswith("repo:") else str(work / arg)


class Ran(typing.NamedTuple):
    """検証器の 1 回の起動の、終了コードと出力"""
    code: object   # SystemExit.code。検証器が整数でない値で終われば、終了コードの照合で落ちる
    out: str
    err: str


def run_validator(args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Ran:
    """検証器を __main__ として同じプロセスで走らせる

    検証器が import する部品（coverage_proof.targets の入口でない物。record_common と review_*）は sys.modules から外して毎回読み直させる
    （子プロセスで起動する台本と同じく、import の時の行も毎回通る）。
    検証器が sys.path の先頭に足す scripts/ と argv は monkeypatch が戻す。
    """
    monkeypatch.setattr(sys, "argv", [str(VALIDATOR), *args])
    monkeypatch.setattr(sys, "path", list(sys.path))
    for part in PARTS:
        monkeypatch.delitem(sys.modules, part, raising=False)
    try:
        runpy.run_path(str(VALIDATOR), run_name="__main__")
        code: object = 0
    except SystemExit as e:
        code = 0 if e.code is None else e.code
    got = capsys.readouterr()
    return Ran(code, got.out, got.err)


def check(case: Case, ran: Ran) -> None:
    code, out, err = ran
    shown = f"{case.was}\n--- stdout\n{out}\n--- stderr\n{err}"
    assert code == case.exit, f"exit {case.exit} を期待したが {code}: {shown}"
    # 記録の不正（2）は record_common.fail が標準エラーに出す。0 と 1 の判定と履歴は標準出力。流れを分けて見る
    # （台本は 2>&1 で混ぜて見ていた——分けて見る方が狭くない）
    if case.exit == 2:
        assert "記録が不正: " in err, f"標準エラーに記録の不正の診断が無い: {shown}"
    else:
        assert "記録が不正" not in err, f"exit {case.exit} なのに標準エラーに記録の不正の診断が在る: {shown}"
    if case.want != ANY:
        # 空の期待は部分一致が恒真になる（台本の expect_output の頭の番人と同じ）
        assert case.want.strip(), f"期待の文言が空（表の行の want。見ないなら ANY）: {case.id}"
        # --json は終了コードによらず結果の JSON を標準出力に出す（exit 2 の診断は標準エラーにも出る）
        on_err = case.exit == 2 and "--json" not in case.args
        stream = err if on_err else out
        assert case.want in stream, f"{'標準エラー' if on_err else '標準出力'}に '{case.want}' が無い: {shown}"


@pytest.mark.parametrize("case", [c for c in CASES if c.where == "inproc"], ids=lambda c: c.id)
def test_validator(case: Case, work: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    check(case, run_validator([resolve(a, work) for a in case.args], monkeypatch, capsys))


def test_check_rejects_empty_want() -> None:
    with pytest.raises(AssertionError, match="期待の文言が空"):
        check(Case("empty", (), 0, " ", "空の期待"), Ran(0, "何かの出力", ""))


def cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    """子プロセスで検証器を起動する。出力はバイトのまま受ける（文字コードを見る検査があるので、復号はテストの側でする）"""
    return subprocess.run([sys.executable, str(VALIDATOR), *args], capture_output=True,
                          env={**os.environ, **(env or {})})


@pytest.mark.parametrize("name, code, stream, want", [
    ("hist", 0, "stdout", "連続 2 ラウンド"),
    ("tmpl-1", 1, "stdout", "前ラウンドの記録が無い"),
    ("drop-base", 2, "stderr", "記録が不正: "),
    ("unhashable-status", 2, "stderr", "想定外の例外（TypeError）"),
], ids=["exit0", "exit1", "exit2", "exit2-boundary"])
def test_cli_smoke_exit_codes(work: pathlib.Path, name: str, code: int, stream: typing.Literal["stdout", "stderr"], want: str) -> None:
    got = cli(str(work / name))
    assert got.returncode == code, got
    assert want in (got.stdout if stream == "stdout" else got.stderr).decode("utf-8"), got


@pytest.mark.parametrize("args", [(), ("{w}/tmpl-12", "{w}/tmpl-1")], ids=["no-args", "too-many-args"])
def test_cli_smoke_argument_count(work: pathlib.Path, args: tuple[str, ...]) -> None:
    got = cli(*[a.format(w=work) for a in args])
    assert got.returncode == 2, got
    assert "記録が不正: 引数は記録のディレクトリ 1 個" in got.stderr.decode("utf-8"), got


def test_cli_smoke_utf8_output_under_ascii_locale(work: pathlib.Path) -> None:
    """Windows の既定コンソールの類（UTF-8 でない出力の文字コード）でも、落ちずに UTF-8 で書く"""
    got = cli(str(work / "hist"), env={"PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"})
    assert got.returncode == 0, got
    assert "r1:— → r2:suggest/defer" in got.stdout.decode("utf-8"), got


@pytest.mark.parametrize("case", [c for c in CASES if c.where == "smoke"], ids=lambda c: c.id)
def test_validator_in_child(case: Case, work: pathlib.Path) -> None:
    got = cli(*[resolve(a, work) for a in case.args])
    check(case, Ran(got.returncode, got.stdout.decode("utf-8", "replace"), got.stderr.decode("utf-8", "replace")))


def test_optimize_stops_the_suite() -> None:
    got = subprocess.run([sys.executable, "-O", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", str(HERE)],
                         capture_output=True, cwd=HERE)
    assert got.returncode != 0, got
    assert b"PytestConfigWarning" in got.stdout + got.stderr, got
