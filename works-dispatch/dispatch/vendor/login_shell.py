"""利用者のシェルでコマンドが見つかるかを確かめる。アカウントの起動コマンド（CLAUDE_CONFIG_DIR を決めて claude を起動する関数か別名）は
シェルの設定に書くことが多く、PATH を探すだけ（shutil.which）では見つからないので、利用者のシェルに聞く。

shared-copy: libs/login-shell/login_shell.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/login-shell/login_shell.py`（公開の口は下の `__all__` と同じ
フォルダの README。決まりは docs/standards/shared-libraries.md）。写しは `works-dispatch/dispatch/vendor/` と `tiers/lib/vendor/`。
直すのは正本だけで、配るのは `python3 scripts/shared-copies.py --sync libs/login-shell/login_shell.py`。

決まり:
- 標準ライブラリだけで書く。Python 3.8 で読める文法で書く（tiers の bin/tiers が 3.8 で動く）。
- POSIX の所（Linux・macOS）は、ログインかつ対話のシェル（-lic）で `command -v` を打つ。.zprofile・.bash_profile と .zshrc・.bashrc の
  両方を読ませ、シェルの関数と別名も数える。
- POSIX のシェルの無い所（Windows）は、PATH の上を探し、無ければ PowerShell（pwsh と Windows PowerShell の在る方。どちらも
  $PROFILE を読む）に Get-Command で聞く。$PROFILE に書いた関数は PATH に無いため。
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    Run = Callable[[list[str]], int | None]   # コマンドの並びを起動し、終了コード（起動できなければ None）を返す口
    Which = Callable[[str], str | None]       # コマンドの名前からパスか None を返す口

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["POWERSHELLS", "posix_shell", "ps_quote", "shell_has"]

POWERSHELLS = ("pwsh", "powershell")   # 聞く順。pwsh は PowerShell 7 以降、powershell は Windows に付いてくる 5.1


def posix_shell(env: Mapping[str, str], platform: str | None = None) -> str | None:
    """利用者のログインのシェル（env の SHELL、無ければ /bin/sh）。POSIX のシェルの無い所（platform が win で始まる。省けば
    sys.platform）では None。"""
    if (sys.platform if platform is None else platform).startswith("win"):
        return None
    return env.get("SHELL") or "/bin/sh"


def ps_quote(text: str) -> str:
    """PowerShell の単引用符で囲んだ字（中の ' は '' に重ねる）。"""
    return "'" + text.replace("'", "''") + "'"


def _code(argv: list[str]) -> int | None:
    """argv を起動した終了コード。起動できなければ None。出力は捨てる。"""
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
    except OSError:
        return None


def shell_has(cmd: str, env: Mapping[str, str] | None = None, platform: str | None = None, run: Run | None = None,
              which: Which | None = None) -> bool:
    """利用者のシェルでコマンド cmd が見つかるか。シェルの関数と別名も数える。
    env は SHELL と PATH を読む環境（省けば os.environ）、platform は sys.platform の形の字（省けば今の OS）。
    run(argv) は終了コード（起動できなければ None）を返す口、which(名前) はパスか None を返す口で、試験が差し替える
    （省けば、起動して終了コードを読む物と、env の PATH の上の shutil.which）。"""
    env = os.environ if env is None else env
    run = run or _code
    if which is None:
        def which(name: str) -> str | None:
            return shutil.which(name, path=env.get("PATH"))
    shell = posix_shell(env, platform)
    if shell is not None:
        return run([shell, "-lic", "command -v " + shlex.quote(cmd)]) == 0
    if which(cmd) is not None:
        return True
    probe = "if (Get-Command -Name %s -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" % ps_quote(cmd)
    for name in POWERSHELLS:
        exe = which(name)
        if exe and run([exe, "-NoLogo", "-NonInteractive", "-Command", probe]) == 0:
            return True
    return False
