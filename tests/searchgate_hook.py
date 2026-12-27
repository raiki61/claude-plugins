"""searchgate の試験（tests/searchgate-suite.py）の部品: フックを本物と同じく別のプロセスで起動する run と、試験の場所の値。

フックが使った CPU の秒は CPU に足し、時間内に読み切る検査が cpu_used() の差を上限と比べる。"""
import json
import os
import pathlib
import re
import sys
import tempfile
from collections.abc import Iterable
from typing import TypeVar

import child_cpu

HOOK = pathlib.Path(__file__).resolve().parents[1] / "gates" / "hooks" / "search-gate.py"
HOME = "/home/tester"
WORK = HOME + "/src/repo"
CD_WORD = re.compile(r"(?<![\w-])cd(?=[\s;&|)]|$)")


Searched = TypeVar("Searched", str, tuple[str, str])   # コマンドの字か、(コマンド, cwd) の組


def posix_cd(items: Iterable[Searched]) -> list[Searched]:
    """止める側に置いた cd を持つ形を Windows では外す。フックは cd の行き先を cygpath で Windows の形に直す(coldread と同じ読み方)ので、
    Windows では `cd /` が広い場所にならない。項目はコマンドの字か、(コマンド, cwd) の組。"""
    return [i for i in items if os.name != "nt" or not CD_WORD.search(i if isinstance(i, str) else i[0])]


CPU = [0.0]   # 起動したフックが使った CPU の秒の和。時間内に読み切る検査は cpu_used() の差を上限と比べる(壁時計の秒で比べない訳は tests/child_cpu.py)


def cpu_used() -> float:
    return CPU[0]


def run(tool: str, tool_input: object, cwd: str = WORK, raw: str | None = None) -> tuple[str | None, str]:
    """フックを起動する → (deny の理由か None, 標準出力)。"""
    with tempfile.TemporaryDirectory() as cfg:
        env = dict(os.environ, HOME=HOME, CLAUDE_CONFIG_DIR=cfg)
        data = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": cwd})
        p, cpu = child_cpu.run([sys.executable, str(HOOK)], data.encode("utf-8"), env)
        CPU[0] += cpu
        out = p.stdout.decode("utf-8")
        if p.returncode != 0:
            raise AssertionError("フックが落ちた(rc=%d): %s" % (p.returncode, p.stderr.decode("utf-8", "replace")))
        if not out.strip():
            return None, out
        got = json.loads(out)["hookSpecificOutput"]
        assert got["permissionDecision"] == "deny", out
        return got["permissionDecisionReason"], out
