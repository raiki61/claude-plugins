"""login_shell の約束: POSIX の所はログインかつ対話のシェルに聞く・Windows は PATH の次に PowerShell に聞く・起動できなければ
見つからないと答える・境目（標準ライブラリだけ・3.8 で読める）。外のシェルは起動せず、口（run と which）を偽物に替える。"""

from __future__ import annotations
import ast
import pathlib
import sys
import typing
import unittest

PART = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PART))
import login_shell  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import NoReturn


class Recorder:
    """起動した argv を控え、決めた終了コードを返す run の偽物。codes は argv[0] の名前 → 終了コード（無い名前は 1）。"""

    def __init__(self, codes: Mapping[str, int] | None = None) -> None:
        self.codes = codes or {}
        self.calls: list[Sequence[str]] = []

    def __call__(self, argv: Sequence[str]) -> int | None:
        self.calls.append(argv)
        return self.codes.get(pathlib.PurePath(argv[0]).name, 1)


def no_run(argv: object) -> NoReturn:
    raise AssertionError(f"起動した: {argv}")


class Posix(unittest.TestCase):
    def test_asks_the_login_interactive_shell(self) -> None:
        run = Recorder({"zsh": 0})
        self.assertTrue(login_shell.shell_has("claude-p1", env={"SHELL": "/bin/zsh"}, platform="linux", run=run, which=no_run))
        self.assertEqual(run.calls, [["/bin/zsh", "-lic", "command -v claude-p1"]])

    def test_not_found_and_not_started_are_both_false(self) -> None:
        self.assertFalse(login_shell.shell_has("x", env={"SHELL": "/bin/zsh"}, platform="darwin", run=Recorder(), which=no_run))
        self.assertFalse(login_shell.shell_has("x", env={"SHELL": "/bin/zsh"}, platform="darwin", run=lambda argv: None,
                                               which=no_run))

    def test_the_name_is_quoted_and_sh_is_the_default(self) -> None:
        run = Recorder()
        login_shell.shell_has("a b;rm", env={}, platform="linux", run=run, which=no_run)
        self.assertEqual(run.calls, [["/bin/sh", "-lic", "command -v 'a b;rm'"]])

    def test_a_shell_that_cannot_start_is_not_found(self) -> None:
        # 既定の run: 起動できないシェル（無いパス）を例外にせず、見つからないと答える
        self.assertFalse(login_shell.shell_has("claude", env={"SHELL": str(PART / "no-such-shell")}, platform="linux"))


class Windows(unittest.TestCase):
    def test_path_first_without_starting_anything(self) -> None:
        self.assertTrue(login_shell.shell_has("claude-p1", env={}, platform="win32", run=no_run,
                                              which=lambda c: "C:/bin/" + c))

    def test_powershell_functions_are_found(self) -> None:
        # $PROFILE に書いた関数は PATH に無いので、在る方の PowerShell に順に聞く
        run = Recorder({"powershell": 0})
        which = {"pwsh": "C:/ps/pwsh", "powershell": "C:/ps/powershell"}.get
        self.assertTrue(login_shell.shell_has("claude-o'p", env={}, platform="win32", run=run, which=which))
        self.assertEqual([pathlib.PurePath(c[0]).name for c in run.calls], ["pwsh", "powershell"])
        self.assertIn("Get-Command -Name 'claude-o''p'", run.calls[-1][-1])

    def test_without_path_or_powershell_it_is_not_found(self) -> None:
        self.assertFalse(login_shell.shell_has("claude-p1", env={}, platform="win32", run=no_run, which=lambda c: None))
        self.assertFalse(login_shell.shell_has("claude-p1", env={}, platform="win32", run=Recorder(),
                                               which={"pwsh": "C:/ps/pwsh"}.get))

    def test_no_posix_shell_on_windows(self) -> None:
        self.assertIsNone(login_shell.posix_shell({"SHELL": "/bin/bash"}, "win32"))
        self.assertEqual(login_shell.posix_shell({"SHELL": "/bin/bash"}, "darwin"), "/bin/bash")


class Boundaries(unittest.TestCase):
    TEXT = (PART / "login_shell.py").read_text(encoding="utf-8")

    def test_readable_by_python_3_8(self) -> None:
        ast.parse(self.TEXT, feature_version=(3, 8))

    def test_stdlib_only(self) -> None:
        mods = set()
        for n in ast.walk(ast.parse(self.TEXT)):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add((n.module or "").split(".")[0])
        self.assertTrue(mods, "import が 1 つも拾えない（検査が空振りしている）")
        if hasattr(sys, "stdlib_module_names"):
            self.assertEqual(mods - set(sys.stdlib_module_names), set())

    def test_public_names_are_listed(self) -> None:
        for name in login_shell.__all__:
            self.assertTrue(hasattr(login_shell, name), name)


if __name__ == "__main__":
    unittest.main()
