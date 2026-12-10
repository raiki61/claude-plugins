# arsenal-auth

A hook-only Claude Code plugin that adds Claude's authentication to [arsenal](https://github.com/raiki61/arsenal) when you use arsenal's skills from a conversation.

arsenal runs AI workflows on Archon. Its skills (`arsenal:run-workflow`, and one skill per workflow such as `arsenal:design-review`) start the launcher with `bun <arsenal>/engine/launch/arsenal.ts …` through the Bash tool. Claude Code does not pass `CLAUDE_CODE_OAUTH_TOKEN` to the commands Claude runs, and arsenal does not add authentication itself (the caller does; see arsenal's `docs/specs/launch.md`, chapter 5), so without this plugin the launcher stops at `Credential preflight failed` unless your login is saved where the child can read it.

Who needs this: people who run arsenal's skills from a conversation and whose login does not reach the launcher on its own. If arsenal already works from your conversations, you do not need it.

## Install

Install it next to the arsenal plugin and keep both enabled:

```
/plugin marketplace add raiki61/claude-plugins
/plugin install arsenal-auth@raiki61
/plugin marketplace add raiki61/arsenal
/plugin install arsenal@arsenal
```

Python 3.9+ (standard library only) and bash are required (on Windows, Git Bash).

Then call arsenal by its own skills, for example `/arsenal:run-workflow` or "arsenal で、この変更をレビューして" for `review-change`, and `/arsenal:design-review` for a workflow that has its own skill. The steps (choosing, waiting, reading the result) are arsenal's; this plugin adds nothing to them.

## What it does

- A `PreToolUse` hook runs on Bash commands that have a `bun` subcommand (its `if` filter `Bash(bun *)`; Claude Code checks each subcommand of `a && b`, after leading `VAR=value` assignments). It rewrites each `bun <launcher>` that starts a command (at the start, after `;`, `&`, `|`, `(`, a backtick or a newline, and after leading `VAR=value` assignments, outside quotes), where `<launcher>` is `engine/launch/arsenal.ts` of a trusted arsenal, into `bash <this plugin>/hooks/run-python.sh <this plugin>/hooks/arsenal_auth.py launch <launcher>`. The rest of the command stays as written. The hook does not approve the call: the rewritten command goes through your permission rules as usual.
- `launch` adds authentication to the environment of the child only, prints the step that supplied it to stderr (`arsenal-auth: 認証の段 helper`, for example; never the token), and runs `bun <launcher> <arguments>`. The token never appears in the command text.
- Trusted arsenal: the arsenal plugin recorded in `<config dir>/plugins/installed_plugins.json` (any version folder under that plugin's folder in the plugin cache that holds the launcher, because a conversation that read a skill before an update still writes the old path), and the clone named by the optional environment variable `ARSENAL_ROOT` (for working on arsenal itself; `~` is expanded). A launcher anywhere else, or one inside quotes (`echo 'bun …'`, `bash -c '…'`), is left unchanged, and the hook tells the conversation why it added no authentication to it, so a script written in the conversation cannot receive your token by copying arsenal's file name.

The authentication steps are those of this repository's [libs/claude-auth](../libs/claude-auth/README.md) (an environment that already has authentication, then the helper command named by `CLAUDE_TOKEN_HELPER`, then the macOS Keychain, then nothing). If the line says `none`, set up one of those steps.

## Limits

- Only the Bash tool is covered. A launcher started through the Monitor tool or the PowerShell tool is not rewritten (Claude Code ignores a hook's `updatedInput` for Monitor).
- The hook matches the launcher by its path `engine/launch/arsenal.ts` run with `bun` by its bare name. `/usr/local/bin/bun …`, `env bun …`, and a path written with a variable (`$HOME/…`) are not rewritten. If arsenal moves or renames its launcher, this plugin has to follow.
- On Windows, a Git Bash path such as `/c/Users/…` is read as `c:/Users/…`.
- A `bun` right after a shell keyword (`then bun …`, `do bun …`, `{ bun …`, `! bun …`) is not taken as the start of a command; it is left unchanged and the hook says so.
- The trust check limits the token to launchers under the plugin cache and `ARSENAL_ROOT`. It does not stop a launcher that someone wrote into those folders.

## Tests

`tests/test_arsenal_auth.py`, run in CI by `tests/run/70-attention-plugins.sh` at the repository root.
