# claude-auth

Adds only the authentication to the environment of a child `claude` process that a plugin starts (for example `claude -p`). Starting the process stays with the caller.

This folder holds the source of truth. Plugins do not import it from here: each plugin that uses it keeps a byte-identical copy (`gates/hooks/vendor/`, `attention/scripts/lib/vendor/`, `works-dispatch/dispatch/vendor/`, `arsenal-auth/hooks/vendor/`), because an installed plugin can read only its own folder. Edit only `claude_auth.py` here, then copy it out with `python3 scripts/shared-copies.py --sync libs/claude-auth/claude_auth.py`. The rules are in [docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md).

## Public interface

Callers use only the names in `__all__` of `claude_auth.py`:

- `auth_env(env, platform=sys.platform, runner=subprocess.run, service=None)` returns `(child_env, note)`. `note` names the step that supplied the authentication (`inherited(...)`, `helper`, `keychain(...)`, or `none`) and never contains the token. Show it to the user (stderr or a log).
- `added(note)` tells whether a step actually added authentication. When it did not, print `QUIET_FAILURE_NOTE`.
- `account_token(user_config, env, explicit=None, platform=sys.platform, runner=subprocess.run)` returns `(token_or_None, note)` for one configuration folder.
- `config_dir(env)`, `keychain_service(cfg, env, explicit=None)`, `read_keychain(service, runner)`, `claude_code_items(user_config, home=None)`, `login_json_runner(runner)`, `inherited(env)`: the building blocks of the steps above.
- `keychain_age_days(service, runner, now)` and `expiry_note(service, runner, now)`: how close a Keychain token is to its expiry.
- `auth_failed(out)`: whether a child's output is the quiet authentication failure (one short non-JSON line with exit code 0).
- Constants: `INHERITED`, `TOKEN_PREFIX`, `AUTH_FAILURE_MAX_BYTES`, `QUIET_FAILURE_NOTE`.

It uses only the Python standard library and stays readable by Python 3.9.

## Tests

`tests/claude-auth-suite.py` at the repository root (run by CI through `tests/run/90-repo-guards.sh`).
