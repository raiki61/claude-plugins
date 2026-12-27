"""中継から渡された打ち方で、本物のプログラムを起動する。宣言された起動スクリプトなら、認証を足した環境で起動する。"""

from __future__ import annotations

import os
import shutil
import typing

import declares
import kit
import own
from vendor import claude_auth

if typing.TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["run"]


def run(argv: list[str], env: Mapping[str, str], cwd: str | None = None) -> int:
    """中継から: argv = [--shim <中継のパス>] [プログラム, ファイル, 引数…]。本物のプログラムを、宣言された起動スクリプトなら
    認証を足して起動する。起動できなければ、訳を標準エラーに出して終わりの値を返す。"""
    argv, env = _past_shim(argv, env, cwd)
    if len(argv) < 2:
        own.say("プログラムとファイルが無い（使い方は launch_auth.py の頭）")
        return 2
    program, script = argv[0], argv[1]
    real = shutil.which(program, path=env.get("PATH"))
    if real is None:
        own.say("%s が PATH に無い" % program)
        return 127
    if declares.declared(program, os.path.realpath(os.path.join(cwd or os.getcwd(), script))):
        env = _with_auth(env)
    return kit.become([real, *argv[1:]], env)


def _past_shim(argv: list[str], env: Mapping[str, str], cwd: str | None) -> tuple[list[str], Mapping[str, str]]:
    """argv の頭の --shim <中継> を外し、env の PATH から、その中継の置き場と物理の同じ要素を抜く（中継が PATH を抜き損ねても、本物を
    引くときも子の中でも、自分を引かない）。--shim が無ければそのまま返す（中継の外から直に打つ形〔shims.direct〕は付けない）。"""
    if argv[:1] != ["--shim"] or len(argv) < 2:
        return argv, env
    path = env.get("PATH") or ""
    kept = kit.without_place(path, os.path.dirname(argv[1]) or ".", cwd)   # Git Bash から渡ると \ 区切りのことがある
    return argv[2:], env if kept == path else dict(env, PATH=kept)


def _with_auth(env: Mapping[str, str]) -> dict[str, str]:
    """env に認証を足した環境。足した段の名前（トークンの値ではない）か、足せなかったことを標準エラーに出す。"""
    child, note = claude_auth.auth_env(env)
    own.say("認証の段 %s" % note)
    if not claude_auth.added(note):
        own.say("認証を足せなかった。足し方は https://github.com/raiki61/claude-plugins/tree/main/libs/claude-auth")
    return child
