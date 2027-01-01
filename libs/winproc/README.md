# winproc

Reads Windows processes without starting another program: the job `ps` does on macOS and Linux. Git Bash's own `ps` is no substitute, because it shows Git Bash's process ids instead of Windows ones and has no option for a parent, an elapsed time, or a full command line in a chosen format. The library calls Win32 functions through the standard library's `ctypes`. It only reads; it never signals or stops a process.

This folder holds the source of truth. Each plugin that uses it keeps a byte-identical copy (`works-dispatch/dispatch/vendor/` and `tiers/lib/vendor/`), because an installed plugin can read only its own folder. Edit only `winproc.py` here, then copy it out with `python3 scripts/shared-copies.py --sync libs/winproc/winproc.py`. The rules are in [docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md).

## Public interface

Callers use only the names in `__all__` of `winproc.py`. Process ids are Windows ids (what `os.getpid()` returns). On other systems every function answers "nothing can be read" (empty, `None`, or `False`).

- `table()` returns `{pid: Proc(parent, name)}` for every running process; `name` is the executable's file name.
- `ancestors(pid, procs=None)` returns the chain from `pid` up, `pid` included. It stops where the parent has ended or its id was reused by a younger process.
- `claude_chain(pid=None)` returns that chain and the nearest Claude Code process in it (or `None`). Started from this process, it falls back to the id Claude Code passes its children in `CLAUDE_PID` (an environment variable, https://code.claude.com/docs/en/env-vars ) when the chain is cut.
- `is_claude(name)` tells whether an executable's file name is Claude Code's.
- `command(pid)` returns the whole command line, `started(pid)` the start time in Unix seconds; `None` when the process is gone or not readable.
- `alive(pid)` tells whether the process is running.

It uses only the Python standard library and stays readable by Python 3.8.

## Tests

`tests/test_winproc.py`, run by CI through `tests/run/70-attention-plugins.sh` at the repository root.
