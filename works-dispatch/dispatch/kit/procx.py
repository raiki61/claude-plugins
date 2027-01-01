"""ほかの処理（プロセス）を見分ける部品と、コマンドの並びを人やシェルに渡す字にする部品。外のコマンドは起動しない（起動は cmdrun）。"""

from __future__ import annotations

import os
import pathlib
import shlex
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from _typeshed import StrPath

__all__ = ["alive", "command_text"]


def alive(pid: int) -> bool:
    """番号 pid の処理が居るか。Windows の os.kill は 0 を渡しても処理を止めるので、そこでは winproc で見る。pid が処理の番号で
    ない（数でない・大きすぎる）なら居ない。"""
    if os.name == "nt":
        from vendor import winproc   # Windows でだけ読む
        return isinstance(pid, int) and winproc.alive(pid)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True   # 居るが、ほかの利用者の処理
    except (OSError, OverflowError, TypeError):
        return False
    return True


def command_text(argv: Iterable[StrPath]) -> str:
    """起動するコマンドの並び argv（中身はパス）を、シェルに打てる 1 行の字にする。Windows でも bash が読めるよう / で区切る。"""
    return " ".join(shlex.quote(pathlib.Path(x).as_posix()) for x in argv)
