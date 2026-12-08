# multi-account

A small Python part for people who use several Claude Code accounts and several GitHub accounts on one machine. It does three things:

- **Pick an account.** It reads your account list and each account's usage snapshot, then ranks the accounts: accounts at the usage limit or outside their allowed hours are skipped, and among the rest the one whose weekly window resets first comes first.
- **Launch Claude Code as that account.** It starts a command with `CLAUDE_CONFIG_DIR` set to the account's config folder, in the child process only. Claude Code keeps each account's login in its own config folder ([environment variables](https://code.claude.com/docs/en/env-vars)).
- **Run gh as the right GitHub account.** It takes the token of one gh account with `gh auth token --user` and passes it as `GH_TOKEN` to the child process only. It never runs `gh auth switch`, so other terminals keep their account ([gh environment](https://cli.github.com/manual/gh_help_environment)).

It is not a Claude Code plugin and has nothing to install. It has two parts: the command `multi_account.py`, and the library folder `multi_account_lib/` next to it (`settings` reads the account list, `usage` reads usage snapshots, `ranking` orders the accounts, `gh` passes a gh token to a child process). Use it as a command, or copy the folder into your project and import the module you need, for example `from multi_account_lib import ranking`. It needs only the Python standard library. The library reads on Python 3.9 or later; the command needs 3.11 or later because it reads TOML.

The public interface of the library is the names in `__all__` of each module (`settings`, `usage`, `ranking`, `gh`). This folder `libs/multi-account/` is the source of truth; inside this repository works-dispatch and gates keep byte-identical copies in `works-dispatch/dispatch/vendor/multi_account_lib/` and `gates/hooks/vendor/multi_account_lib/`, synced with `python3 scripts/shared-copies.py --sync libs/multi-account/multi_account_lib/<file>` (rules: [docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md)).

The design (what belongs in this part and what does not, how copies are kept in sync, how another repository pins a version) is in [docs/design.md](docs/design.md), in Japanese. The skill-level text of this repository is in Japanese; this README is English only.

## Commands

```
python3 multi_account.py [--config FILE] rank            # all accounts in order, as JSON
python3 multi_account.py [--config FILE] pick [--json]   # the account to use and why
python3 multi_account.py [--config FILE] exec [--account NAME] -- COMMAND ...
python3 multi_account.py gh-exec (--user U | --owner O | --repo O/N) [--owners FILE] -- COMMAND ...
```

- `exec` runs `COMMAND` with the picked account's `CLAUDE_CONFIG_DIR`. `--account` names the account instead of picking one. An account without `config_dir` inherits the parent's `CLAUDE_CONFIG_DIR` (or Claude Code's default folder).
- `gh-exec` runs `COMMAND` with `GH_TOKEN` set and `GITHUB_TOKEN` removed. `--owner` and `--repo` look the account up in the owners file. If the owners file does not exist, it stops with exit code 2. If the owner is not in the file, the command runs with your current gh setup and a note goes to standard error.
- Exit codes: `pick` returns 1 when no account can be used and 2 when the settings are wrong. `exec` and `gh-exec` return the child's exit code, or 2 when their own arguments or files are wrong. `exec --account` returns 1 when the named account cannot be used now.

The token is never written to standard output, standard error or any file.

## Settings

The settings file is TOML, given with `--config` or the environment variable `MULTI_ACCOUNT_CONFIG`. Other keys in the same file are ignored, so one file can serve several tools.

```toml
limit_percent = 95                 # skip an account once a window reaches this usage (default 95)
limits_dir = "~/.cache/claude-limits"   # where <name>.json usage snapshots live
hours_margin_minutes = 30          # stop picking an account this long before its hours end

[[accounts]]
name = "main"                      # also the snapshot file name: <limits_dir>/main.json
command = "claude"                 # shell command that starts Claude Code for this account
config_dir = "~/.claude-main"      # Claude Code config folder for this account

[[accounts]]
name = "night"
command = "claude"
config_dir = "~/.claude-night"
hours = "22:00-06:00 UTC"          # usable hours; the time zone is required
named_only = true                  # never picked automatically, only with --account
```

A usage snapshot is JSON of the form `{"five_hour": {"used_percentage", "resets_at", "updated_at"}, "seven_day": {...}}` (Unix times). This part only reads snapshots. Writing them, for example from Claude Code's status line `rate_limits`, is up to you. An account without a snapshot is still usable and goes last.

The owners file for `gh-exec` (given with `--owners` or `MULTI_ACCOUNT_GH_OWNERS`) has one `OWNER ACCOUNT` pair per line. Owners are case-insensitive and `#` starts a comment:

```
# owner      gh account
my-org       work-login
my-name      personal-login
```

## Using it from another repository

Copy `multi_account_lib/` (and `multi_account.py` if you use the command, into the folder that holds `multi_account_lib/`) from one fixed commit of this repository, and record that commit SHA next to the copy. To update, copy them again from a newer commit and change the recorded SHA. Do not import it from a moving branch. See section 4 of [docs/design.md](docs/design.md).

## Tests

`tests/test_multi_account.py` (standard `unittest`). CI runs it.
