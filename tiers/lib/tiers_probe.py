"""外のツールへの口。コマンドを起動する・PATH とシェルでコマンドを探す・auth status を読む Probe と、OS の見分け。
何を点検するか（段ごとの項目）と、案内の文は持たない（tiers_check.py と tiers_guide.py）。
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile

import tiers_statusline as statusline


def os_key(platform):
    if platform.startswith("darwin"):
        return "darwin"
    if platform.startswith("win"):
        return "win32"
    return "linux"


def _run_apart(argv, env=None):
    """(終了コード, 標準出力, 標準エラー)。起動できなければ (None, "", 訳)。"""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    except OSError as e:
        return None, "", str(e)
    return p.returncode, p.stdout or "", p.stderr or ""


def _run(argv):
    """(終了コード, 標準出力と標準エラーを合わせた文)。起動できなければ (None, 訳)。"""
    code, out, err = _run_apart(argv)
    return code, out + err


def _posix_shell(env, platform):
    """利用者のログインのシェル。POSIX のシェルが無い所（Windows）では None。"""
    if os_key(platform) == "win32":
        return None
    return env.get("SHELL") or "/bin/sh"


class Probe:
    """外への口。試験は同じ名前の口を持つ偽物を渡す。"""

    def __init__(self, env=None, platform=None):
        self.env = os.environ if env is None else env
        self.platform = platform or sys.platform

    def which(self, cmd):
        return shutil.which(cmd, path=self.env.get("PATH"))

    def run(self, argv):
        return _run(argv)

    def run_apart(self, argv):
        """機械向けの出力（JSON）を読む口。標準エラーを混ぜない。"""
        return _run_apart(argv)

    def run_in(self, argv, config_dir):
        """CLAUDE_CONFIG_DIR を config_dir にして打つ (終了コード, 標準出力, 標準エラー)。"""
        return _run_apart(argv, env={**self.env, "CLAUDE_CONFIG_DIR": config_dir})

    def read(self, path):
        """ファイルの中身。無ければ None。読めなければ OSError。"""
        return statusline.read_file(path)

    def isdir(self, path):
        return os.path.isdir(path)

    def auth_status(self, cmd):
        """cmd auth status --json の (終了コード, 出力の JSON の字)。起動コマンドはシェルの関数のことが多く、ログインの鍵もシェルの
        設定が渡すことがある（CLAUDE_CODE_OAUTH_TOKEN）ので、shell_has と同じシェルで打つ。出力は一時のファイルに書かせて読む
        （シェルの設定ファイルが標準出力に出す字を JSON に混ぜない）。起動できなければ (None, 訳)。"""
        fd, out = tempfile.mkstemp(prefix="tiers-auth-", suffix=".json")
        os.close(fd)
        try:
            shell = _posix_shell(self.env, self.platform)
            if shell is not None:
                code, text = _run([shell, "-lic", f"{shlex.quote(cmd)} auth status --json > {shlex.quote(out)}"])
            else:
                code, text = None, f"{cmd} を起動できる PowerShell が無い"
                quoted, target = ("'" + x.replace("'", "''") + "'" for x in (cmd, out))
                for ps in ("pwsh", "powershell"):
                    exe = self.which(ps)
                    if exe:
                        code, text = _run([exe, "-NoLogo", "-NonInteractive", "-Command",
                                           f"& {quoted} auth status --json | Out-File -FilePath {target} -Encoding utf8; "
                                           "exit $LASTEXITCODE"])
                        break
                else:
                    path = self.which(cmd)
                    if path:
                        code, out_text, err_text = _run_apart([path, "auth", "status", "--json"])
                        return code, out_text if out_text.strip() else err_text
            if code is None:
                return code, text
            with open(out, encoding="utf-8-sig") as f:   # Windows PowerShell 5 の utf8 は BOM を付ける
                got = f.read()
            return code, got if got.strip() else text   # 何も書かなければ、シェルの出した訳（コマンドが無いなど）を返す
        except OSError as e:
            return None, str(e)
        finally:
            try:
                os.unlink(out)
            except OSError:  # noqa: S110 一時ファイルを消せなくても結果に関わらない
                pass

    def shell_has(self, cmd):
        """ログインかつ対話のシェル（-lic）でそのコマンドが見つかるか。シェルの関数と別名も数える。
        アカウントの起動コマンドは、シェルの設定に書いた関数であることが多く、PATH を探すだけでは見つからないため。
        Windows では PATH の上と、PowerShell（pwsh と Windows PowerShell の在る方。どちらも $PROFILE を読む）の関数を探す。"""
        shell = _posix_shell(self.env, self.platform)
        if shell is None:
            if self.which(cmd) is not None:
                return True
            quoted = "'" + cmd.replace("'", "''") + "'"
            for ps in ("pwsh", "powershell"):
                exe = self.which(ps)
                if exe:
                    code, _ = _run([exe, "-NoLogo", "-NonInteractive", "-Command",
                                    f"if (Get-Command -Name {quoted} -ErrorAction SilentlyContinue) {{ exit 0 }} else {{ exit 1 }}"])
                    if code == 0:
                        return True
            return False
        code, _ = _run([shell, "-lic", f"command -v {shlex.quote(cmd)}"])
        return code == 0
