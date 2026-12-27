"""外のツールへの口。コマンドを起動する・PATH とシェルでコマンドを探す（シェルの探し方は vendor/login_shell.py）・auth status を読む Probe と、OS の見分け。
何を点検するか（段ごとの項目）と、案内の文は持たない（tiers_check.py と tiers_guide.py）。
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import typing

import tiers_statusline as statusline
from vendor import login_shell

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    ArgvTo = Callable[[str], list[str]]   # 出力を書くファイル → 打つコマンドの並び


def os_key(platform: str) -> str:
    if platform.startswith("darwin"):
        return "darwin"
    if platform.startswith("win"):
        return "win32"
    return "linux"


def _run_apart(argv: list[str], env: Mapping[str, str] | None = None) -> tuple[int | None, str, str]:
    """(終了コード, 標準出力, 標準エラー)。起動できなければ (None, "", 訳)。"""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    except OSError as e:
        return None, "", str(e)
    return p.returncode, p.stdout or "", p.stderr or ""


def _run(argv: list[str]) -> tuple[int | None, str]:
    """(終了コード, 標準出力と標準エラーを合わせた文)。起動できなければ (None, 訳)。"""
    code, out, err = _run_apart(argv)
    return code, out + err


def _run_to_file(argv_to: ArgvTo) -> tuple[int | None, str]:
    """argv_to(一時のファイル) のコマンドを打ち、(終了コード, そのファイルに書かれた字) を返す。シェルの設定ファイルが標準出力に出す字を、
    読みたい出力に混ぜないための形。何も書かれなければ、シェルの出した訳（コマンドが無いなど）を返す。起動できなければ (None, 訳)。"""
    fd, out = tempfile.mkstemp(prefix="tiers-auth-", suffix=".json")
    os.close(fd)
    try:
        code, text = _run(argv_to(out))
        if code is None:
            return code, text
        with open(out, encoding="utf-8-sig") as f:   # Windows PowerShell 5 の utf8 は BOM を付ける
            got = f.read()
        return code, got if got.strip() else text
    except OSError as e:
        return None, str(e)
    finally:
        try:
            os.unlink(out)
        except OSError:  # noqa: S110 一時ファイルを消せなくても結果に関わらない
            pass


class Probe:
    """外への口。試験は同じ名前の口を持つ偽物を渡す。"""

    def __init__(self, env: Mapping[str, str] | None = None, platform: str | None = None) -> None:
        self.env = os.environ if env is None else env
        self.platform = platform or sys.platform

    def which(self, cmd: str) -> str | None:
        return shutil.which(cmd, path=self.env.get("PATH"))

    def run(self, argv: list[str]) -> tuple[int | None, str]:
        return _run(argv)

    def run_apart(self, argv: list[str]) -> tuple[int | None, str, str]:
        """機械向けの出力（JSON）を読む口。標準エラーを混ぜない。"""
        return _run_apart(argv)

    def run_in(self, argv: list[str], config_dir: str) -> tuple[int | None, str, str]:
        """CLAUDE_CONFIG_DIR を config_dir にして打つ (終了コード, 標準出力, 標準エラー)。"""
        return _run_apart(argv, env={**self.env, "CLAUDE_CONFIG_DIR": config_dir})

    def read(self, path: str) -> str | None:
        """ファイルの中身。無ければ None。読めなければ OSError。"""
        return statusline.read_file(path)

    def isdir(self, path: str) -> bool:
        return os.path.isdir(path)

    def auth_status(self, cmd: str) -> tuple[int | None, str]:
        """cmd auth status --json の (終了コード, 出力の JSON の字)。起動コマンドはシェルの関数のことが多く、ログインの鍵もシェルの
        設定が渡すことがある（CLAUDE_CODE_OAUTH_TOKEN）ので、shell_has と同じシェルで打つ（_auth_argv）。シェルが無い機械では、PATH の
        コマンドを直に打つ。起動できなければ (None, 訳)。"""
        argv_to = self._auth_argv(cmd)
        if argv_to is not None:
            return _run_to_file(argv_to)
        path = self.which(cmd)
        if not path:
            return None, f"{cmd} を起動できる PowerShell が無い"
        code, out, err = _run_apart([path, "auth", "status", "--json"])
        return code, out if out.strip() else err

    def _auth_argv(self, cmd: str) -> ArgvTo | None:
        """cmd auth status --json を利用者のシェルで打つコマンドを作る関数（出力を書くファイル → コマンドの並び）。打てるシェルが無ければ None。"""
        shell = login_shell.posix_shell(self.env, self.platform)
        if shell is not None:
            return lambda out: [shell, "-lic", f"{shlex.quote(cmd)} auth status --json > {shlex.quote(out)}"]
        exe = next(filter(None, map(self.which, login_shell.POWERSHELLS)), None)
        if exe is None:
            return None
        return lambda out: [exe, "-NoLogo", "-NonInteractive", "-Command",
                            f"& {login_shell.ps_quote(cmd)} auth status --json | Out-File -FilePath {login_shell.ps_quote(out)} -Encoding utf8; "
                            "exit $LASTEXITCODE"]

    def shell_has(self, cmd: str) -> bool:
        """利用者のシェルでそのコマンドが見つかるか（シェルの関数と別名も数える）。アカウントの起動コマンドは、シェルの設定に書いた
        関数であることが多く、PATH を探すだけでは見つからないため。探し方は libs/login-shell の写し（vendor/login_shell.py）。"""
        return login_shell.shell_has(cmd, self.env, self.platform, run=lambda argv: _run(argv)[0], which=self.which)
