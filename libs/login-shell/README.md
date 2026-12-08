# login-shell

Tells whether a command can be found in the user's shell. Account launcher commands (a shell function or alias that sets `CLAUDE_CONFIG_DIR` and starts `claude`) usually live in the shell's startup files, so searching `PATH` alone (`shutil.which`) does not find them.

- On POSIX systems (Linux, macOS) it runs `command -v <cmd>` in the user's login and interactive shell (`$SHELL -lic`, or `/bin/sh` when `SHELL` (the POSIX environment variable naming the user's shell, https://pubs.opengroup.org/onlinepubs/9799919799/basedefs/V1_chap08.html ) is unset), so functions and aliases from `.zprofile`/`.bash_profile` and `.zshrc`/`.bashrc` count.
- Where there is no POSIX shell (Windows) it searches `PATH`, and then asks PowerShell (`pwsh`, then Windows PowerShell; both read `$PROFILE`) with `Get-Command`.
- A shell that cannot be started counts as "not found"; it never raises.

This folder holds the source of truth. Each plugin that uses it keeps a byte-identical copy (`works-dispatch/dispatch/vendor/` and `tiers/lib/vendor/`), because an installed plugin can read only its own folder. Edit only `login_shell.py` here, then copy it out with `python3 scripts/shared-copies.py --sync libs/login-shell/login_shell.py`. The rules are in [docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md).

## Public interface

Callers use only the names in `__all__` of `login_shell.py`:

- `shell_has(cmd, env=None, platform=None, run=None, which=None)` returns `True` when `cmd` is found. `env` supplies `SHELL` and `PATH` (default `os.environ`); `platform` is a `sys.platform`-style string (default: the running system). `run(argv)` returns the exit status or `None` when the program cannot start, and `which(name)` returns a path or `None`; tests replace them.
- `posix_shell(env, platform=None)` returns the user's login shell, or `None` on Windows.
- `ps_quote(text)` returns `text` as a single-quoted PowerShell string.
- `POWERSHELLS`: the PowerShell program names, in the order they are asked.

It uses only the Python standard library and stays readable by Python 3.8 (`tiers/bin/tiers` runs on 3.8).

## Tests

`tests/test_login_shell.py`, run by CI through `tests/run/70-attention-plugins.sh` at the repository root.
