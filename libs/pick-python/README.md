# pick-python

The shell part that picks a Python interpreter for a plugin and runs a Python script with it. The callers (each plugin's `run-python.sh`, and the `bin/` commands of tiers and rent-or-buy) set these variables and then source this file:

- `plugin`: the plugin name, used in the message and in the once-per-conversation marker file.
- `min`: the default minimum version when the caller does not pass `--min` (for example `3.9` or `3.11`).
- `stopped`: a short phrase added to the message when no interpreter is found.
- `missing_message` (optional): the whole line printed when no interpreter is found, in place of the default Japanese line. rent-or-buy sets it so that the line is in English like the rest of its output.
- `missing_status` (optional): the exit status when no interpreter is found. Defaults to `1`. Set it when the script's own exit statuses already give `1` or `2` a meaning; for example, convergence-loops uses `127`.

Arguments (as received by `run-python.sh`): `[--once] [--min <version>] <script> [args...]`. It tries `python3`, `python`, the versioned names from `python3.20` down to `--min`, and `py -3`, and `exec`s the first one that actually runs and meets `--min`. If none does, it prints one line with the reason and the fix to stderr and exits with `missing_status` (default `1`); with `--once` it does so only once per conversation (the session id is read from the hook input on stdin). It returns no variables or functions to the caller. It uses only shell built-ins.

Without `--once` the file is plain POSIX sh, so `#!/bin/sh` scripts (dash on Debian and Ubuntu) can source it too; only the part that runs with `--once` needs bash. The `bin/` commands of tiers and rent-or-buy are such scripts: each file is read by both sh and Python (the sh part sits inside a Python string that starts with `''':'`). The sh part sets the variables, puts its own path in front of the arguments with `set -- "$0" "$@"`, and sources `bin/vendor/pick-python.sh`, so the chosen Python runs the same file again. The copy is found next to the command (`$0`), so such a command must stay beside its `vendor/` folder; a symlink to it from elsewhere fails to source the copy.

This folder holds the source of truth. Each plugin keeps a byte-identical copy (today `works-dispatch/hooks/vendor/pick-python.sh`, `gates/hooks/vendor/pick-python.sh`, `attention/scripts/vendor/pick-python.sh`, `convergence-loops/scripts/vendor/pick-python.sh`, `tiers/bin/vendor/pick-python.sh` and `rent-or-buy/bin/vendor/pick-python.sh`), because an installed plugin can read only its own folder. Edit only `pick-python.sh` here, then copy it out with `python3 scripts/shared-copies.py --sync libs/pick-python/pick-python.sh`. The rules are in [docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md).

## Tests

The behaviour is tested through the plugins' `run-python.sh` in CI (`tests/run/` at the repository root), and under sh through the `bin/` commands (`tiers/tests/test_launcher.py` and `rent-or-buy/tests/test_launcher.py`).
