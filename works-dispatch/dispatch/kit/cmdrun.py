"""外のコマンドを起動して、終わりの値と出力を字で受ける既定の起動の口（下回り）。

外への口（herdr.py・gitx.py・claudex.py・ghx.py）と自分の番の PR を集めるノード（nodes/prs.py）は、どれも同じ 1 行の起動を
`_default_runner` として持っていた（タスク a1e13d で 1 か所に寄せた）。出力の字の読み方（UTF-8 で読み、読めない字は置き換えて止めない）を
1 か所で決める。各モジュールは `_default_runner = cmdrun.run` の名前で持ち（git の口だけは gitcore.py が公開の名前 `default_runner` で持つ）、関数の既定の引数（runner=_default_runner）と試験の差し替えの
形は前のまま。試験は、本物の git の起動を止める偽物をここの subprocess に差す（tests/fakegit.forbid_real_git）。
"""

import subprocess

__all__ = ["run"]


def run(argv, env=None):
    """argv を起動して待ち、subprocess.CompletedProcess（stdout・stderr は字）を返す。env が None ならこのプロセスの環境のまま。"""
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
