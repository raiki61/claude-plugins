"""被覆の包含の測り coverage_proof.py の検査（測りそのものは CI の手で起動する job で撃つので、ここでは回さない）。

- 終了コードの境界・赤の腕の空振り・旧い側の測りの版の照合・セクションの境目の読み取り・検証器の起動に付ける文脈の名前
"""
import os
import pathlib
import subprocess
import sys
import typing

import coverage_proof
import pytest
import pytest_nodes

HERE = coverage_proof.HERE
REPO = coverage_proof.REPO
SECTION = ('echo "x-record.py"', 'echo "y-record.py"')


@pytest.mark.parametrize("raised, code", [
    (SystemExit("台本の不備の文"), 2),
    (ValueError("境目が無い"), 2),
    (SystemExit(1), 1),
], ids=["systemexit-text", "exception", "systemexit-int"])
def test_boundary(monkeypatch: pytest.MonkeyPatch, raised: BaseException, code: int) -> None:
    def main() -> typing.NoReturn:
        raise raised
    monkeypatch.setattr(coverage_proof, "main", main)
    with pytest.raises(SystemExit) as e:
        coverage_proof.guarded_main()
    assert e.value.code == code


def test_deselected_nothing_stops() -> None:
    res = pytest_nodes.Result()
    assert coverage_proof.deselected([], res, "181 passed in 1.8s") == 0
    with pytest.raises(SystemExit) as e:
        coverage_proof.deselected(["--deselect", "tests/py/test_review_record.py::test_validator[hist-carry-age]"],
                                  res, "181 passed in 1.8s")
    assert e.value.code == 2


def test_unread_result_stops() -> None:
    """pytest の結果の JSON が無い（pytest が終わりまで来なかった）回は、選び外した件数を 0 と読まずに止める"""
    with pytest.raises(SystemExit) as e:
        coverage_proof.deselected([], None, "INTERNALERROR")
    assert e.value.code == 2


def test_red_arm_id_deselects_one() -> None:
    """赤の腕と同じ起動方法（cwd はリポジトリのルート）で、tests/py をルートに書いた node id を --deselect に渡すと、ちょうど 1 件外れる"""
    nid = "test_review_record.py::test_validator[hist-two-rounds]"
    got, res = pytest_nodes.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                                                "--deselect", nid, str(HERE)], cwd=REPO)
    assert got.returncode == 0, got
    assert coverage_proof.deselected(["--deselect", nid], res, got.stdout.decode("utf-8", "replace")) == 1, got


@pytest.mark.parametrize("lines", [
    ["head", "body"],
    ["head", SECTION[0], "body"],
    ["head", SECTION[1], "body", SECTION[0]],
    ["head", SECTION[0], "a", SECTION[0], "b", SECTION[1]],
], ids=["none", "no-end", "reversed", "twice"])
def test_bounds_rejects_unclear_section(lines: list[str]) -> None:
    with pytest.raises(SystemExit, match="セクションの境目"):
        coverage_proof.bounds(lines, SECTION)


def test_bounds_finds_section() -> None:
    assert coverage_proof.bounds(["head", SECTION[0], "body", SECTION[1], "tail"], SECTION) == (1, 3)


@pytest.mark.parametrize("change", ["validator", "script-before-end", "plugin-file", "script-after-end", "other-plugin"])
def test_digest_tracks_inputs(tmp_path: pathlib.Path, change: str) -> None:
    cl = tmp_path / "convergence-loops"
    (cl / "scripts").mkdir(parents=True)
    (cl / "templates" / "sub").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    (tmp_path / "tests").mkdir()
    files = {"validator": cl / "scripts" / "x-record.py", "plugin-file": cl / "templates" / "sub" / "r.json",
             "other-plugin": tmp_path / "other" / "o.txt"}
    for f in files.values():
        f.write_text("x\n", encoding="utf-8")
    script = tmp_path / "tests" / "run.sh"
    lines = ["head", SECTION[0], "body", SECTION[1], "tail"]
    script.write_text("\n".join(lines), encoding="utf-8")
    entry = "convergence-loops/scripts/x-record.py"
    before = coverage_proof.inputs_digest(tmp_path, SECTION, entry, ("v",))
    if change == "script-before-end":
        script.write_text("\n".join(["head2", *lines[1:]]), encoding="utf-8")
    elif change == "script-after-end":
        script.write_text("\n".join([*lines[:-1], "tail2"]), encoding="utf-8")
    else:
        files[change].write_text("y\n", encoding="utf-8")
    moved = coverage_proof.inputs_digest(tmp_path, SECTION, entry, ("v",)) != before
    assert moved == (change not in ("script-after-end", "other-plugin"))


FAKE_COVERAGE = '''import os
class Coverage:
    @classmethod
    def current(cls):
        return cls()
    def switch_context(self, name):
        with open(os.environ["FAKE_CTX"], "w", encoding="utf-8") as f:
            f.write(name)
def process_startup():
    return Coverage() if os.environ["FAKE_STARTED_BY"] == "site" else None
'''


@pytest.mark.parametrize("started_by", ["site", "pth"])
def test_site_names_validator_launch(tmp_path: pathlib.Path, started_by: str) -> None:
    """--entry の検証器の起動に引数の文脈を付ける。pip で入れた coverage.py は .pth が先に測りを始め、sitecustomize の process_startup は
    None を返す（pth）。そのときも始まっている測りに付ける"""
    (tmp_path / "fake").mkdir()
    (tmp_path / "fake" / "coverage.py").write_text(FAKE_COVERAGE, encoding="utf-8")
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "sitecustomize.py").write_text(coverage_proof.SITE, encoding="utf-8")
    script = tmp_path / "scripts" / "x-record.py"
    script.parent.mkdir()
    script.write_text("", encoding="utf-8")
    ctx = tmp_path / "ctx"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path / "site"), str(tmp_path / "fake")]),
           "COVERAGE_PROCESS_START": "x", "COVPROOF_ENTRY": "scripts/x-record.py", "COVPROOF_WORK": str(tmp_path / "w"),
           "COVPROOF_ROOT": str(REPO), "FAKE_CTX": str(ctx), "FAKE_STARTED_BY": started_by}
    got = subprocess.run([sys.executable, str(script), str(tmp_path / "w" / "hist"), str(REPO / "t.json")],
                         env=env, capture_output=True)
    assert got.returncode == 0, got
    assert ctx.read_text(encoding="utf-8") == "argv:hist repo:t.json"
