"""ルートの tests/ の「ケースの台本」（<名前>-case.py など。引数のケースを 1 つ回し、確かめた答えか合図の字を出す）を起動する表の部品。

表の 1 行は (説明, 引数, 出力に要る字[, 終わりの値[, 足す環境変数]])。引数は空白で区切った字か、空白を含む語が在れば並び。
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import typing

import pytest
from gate_hook import OWN, REPO

# 台本が「OS にこの能力が無いので見ていない」と出す行（tests/run.sh と同じ形）
SKIPPED = re.compile(r"# (SKIP [a-z0-9][a-z0-9-]*: .*)")


class Row(typing.NamedTuple):
    was: str
    script: str
    args: tuple[str, ...]
    want: str
    code: int = 0
    env: tuple[tuple[str, str], ...] = ()


def rows(script: str, *cases: tuple[typing.Any, ...]) -> list[typing.Any]:
    """script（リポジトリのルートからのパス）を起動する表の行を、pytest の引数にする"""
    return [pytest.param(Row(was, script, tuple(args.split() if isinstance(args, str) else args), *rest), id=was)
            for was, args, *rest in cases]


def ran(argv: list[str], **env: str) -> tuple[int, str]:
    """argv を、試験を回す側の環境で答えを変えずに起動し、(終わりの値, 標準出力と標準エラーの字) を返す"""
    base = {name: value for name, value in os.environ.items() if not name.startswith((*OWN, "PYTHONOPTIMIZE"))}
    got = subprocess.run(argv, env={**base, **env}, cwd=REPO, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return got.returncode, got.stdout.decode("utf-8", "replace").replace("\r\n", "\n")


def check(row: Row, **env: str) -> None:
    """表の行のとおりに起動し、終わりの値と出力を確かめる。台本が一部を見ていないと言えば、その能力の名前で見送る（許すのは fence.py）"""
    path = REPO / row.script
    runner = [shutil.which("bash") or "bash", path.as_posix()] if path.suffix == ".sh" else [sys.executable, str(path)]
    code, out = ran([*runner, *row.args], **env, **dict(row.env))
    assert (code, row.want in out) == (row.code, True), "%s\n期待: %d・%s\n出力（%d）:\n%s" % (row.was, row.code, row.want, code, out)
    if missing := SKIPPED.search(out):
        pytest.skip(missing.group(1))


PYTHON = pathlib.Path(sys.executable).as_posix()   # 台本に、起動する Python として渡す引数
