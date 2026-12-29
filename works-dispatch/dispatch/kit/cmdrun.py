"""外のコマンドを起動して、終わりの値と出力を字で受ける既定の起動の口（下回り）。

外への口（herdr.py・gitx.py・claudex.py・ghx.py）と自分の番の PR を集めるノード（nodes/prs.py）は、どれも同じ 1 行の起動を
`_default_runner` として持っていた（タスク a1e13d で 1 か所に寄せた）。出力の字の読み方（UTF-8 で読み、読めない字は置き換えて止めない）を
1 か所で決める。各モジュールは `_default_runner = cmdrun.run` の名前で持ち（git の口だけは gitcore.py が公開の名前 `default_runner` で持つ）、関数の既定の引数（runner=_default_runner）と試験の差し替えの
形は前のまま。試験は、本物の git の起動を止める偽物をここの subprocess に差す（tests/fakegit.forbid_real_git）。
"""

from __future__ import annotations

import subprocess
import typing
from collections.abc import Mapping, Sequence

__all__ = ["Runner", "run", "run_apart"]


class Runner(typing.Protocol):
    """run と同じ形の起動の口（関数の引数 runner）。試験は偽物を渡す。"""

    def __call__(self, argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]: ...


def run(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """argv を起動して待ち、subprocess.CompletedProcess（stdout・stderr は字）を返す。env が None ならこのプロセスの環境のまま。
    コマンドが無ければ outcome.CommandMissing。"""
    return _run(argv, env=env)


def run_apart(argv: Sequence[str], cwd: str, env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    """run と同じに、フォルダ cwd で、打った端末から切り離して（標準入力は空・新しいセッション）起動して待つ。対話のシェル（-i）を起動しても
    打った端末の前を取らず、確かめの画面を端末に出さない。"""
    return _run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, start_new_session=True)


def _run(argv: Sequence[str], **how: typing.Any) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", **how)
    except FileNotFoundError as e:
        from kit.outcome import CommandMissing   # 毎回走るフックが読むモジュールを増やさないよう、要るときだけ読む
        raise CommandMissing(f"コマンド {argv[0]} が PATH に見つからない。入れていなければ入れ、入れてあれば在るフォルダを PATH に足して打ち直す") from e
