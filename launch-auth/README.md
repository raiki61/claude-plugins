# launch-auth

A hook-only Claude Code plugin that adds Claude's authentication to a tool's launcher when a skill starts it from a conversation through the Bash tool.

Claude Code does not pass `CLAUDE_CODE_OAUTH_TOKEN` to the commands Claude runs. A tool that starts Claude itself, such as [arsenal](https://github.com/raiki61/arsenal) (it runs AI workflows on Archon), then stops for lack of authentication when its skill runs its launcher from a conversation, unless your login is saved where the child can read it. This plugin rewrites the launcher's command line before it runs, so the launcher starts as a child that has the authentication.

The plugin knows no tool by name. **The tool declares its launchers** in its own `.claude-plugin/plugin.json`, under `metadata.launchers` (`metadata` is a free-form field Claude Code does not read): the program and the launcher's path from the plugin root. When the tool moves its launcher, it updates its own declaration in the same change; this plugin does not change.

The plugin adds the authentication to a declared launcher wherever it lives: the installed plugin, a clone, or a worktree of a branch. It does not keep a list of trusted folders.

Who needs this: people who run such a tool's skills from a conversation and whose login does not reach the launcher on its own. If the tool already works from your conversations, you do not need it.

## Install

```
/plugin marketplace add raiki61/claude-plugins
/plugin install launch-auth@raiki61
```

Python 3.9+ (standard library only) and bash are required (on Windows, Git Bash). There is nothing to configure.

## Declare a launcher (for tool authors)

Add the launchers to your plugin's `.claude-plugin/plugin.json`:

```json
{
  "name": "arsenal",
  "metadata": {
    "launchers": [
      { "program": "bun", "script": "engine/launch/arsenal.ts" }
    ]
  }
}
```

`program` is the bare name the skill writes before the launcher. `script` is the launcher's path from the plugin root, with `/`. The key is `launchers`, not this plugin's name, so that a tool states its own fact and a reader's rename does not make it stale (the same idea as `bin` in `package.json`). Then tell your users to install this plugin.

## What it does

- A `PreToolUse` hook runs on every Bash command. For each `<program> <path>` where `<path>` is a file, it walks up from the file to the nearest `.claude-plugin/plugin.json` and checks that its `metadata.launchers` declares the pair. A declared launcher that starts a command (at the start, after `;`, `&`, `|`, `(`, a backtick or a newline, and after leading `VAR=value` assignments, outside quotes) is rewritten into `bash <this plugin>/hooks/run-python.sh <this plugin>/hooks/launch_auth.py launch <ticket> <launcher>`. The rest of the command stays as written. The hook does not approve the call: the rewritten command goes through your permission rules as usual.
- The ticket is a one-use file the hook writes under the plugin's data folder (`CLAUDE_PLUGIN_DATA` (Claude Code's persistent data folder for a plugin: https://code.claude.com/docs/en/plugins-reference#environment-variables )). It holds the launcher and the program's full path, looked up on Claude Code's `PATH`. `launch` reads and deletes the ticket, refuses to run without one or with a launcher that differs from it, adds authentication to the environment of the child only, prints the step that supplied it to stderr (`launch-auth: 認証の段 helper`, for example; never the token), and runs `<program> <launcher> <arguments>`. The token never appears in the command text. Without the ticket, `launch` would add the token to any program it is given; the ticket keeps it to what the hook matched. It does not stop code running as you from writing a ticket-shaped file itself (see Limits).
- A declared launcher that is not at the start of a command, or whose program is not on Claude Code's `PATH`, is left unchanged and runs as written, without authentication, and the hook tells the conversation which launcher got no authentication and why. Commands with no declared launcher get no answer.

The authentication steps are those of this repository's [libs/claude-auth](../libs/claude-auth/README.md) (an environment that already has authentication, then the helper command named by `CLAUDE_TOKEN_HELPER`, then the macOS Keychain, then nothing). If the line says `none`, set up one of those steps.

## Limits

- Only the Bash tool is covered. A launcher started through the Monitor tool or the PowerShell tool is not rewritten (Claude Code ignores a hook's `updatedInput` for Monitor).
- The program must be written by its bare name and the launcher as a literal path. `/usr/local/bin/bun …`, `env bun …`, and a path written with a variable (`$HOME/…`) are not rewritten.
- On Windows, a Git Bash path such as `/c/Users/…` is read as `c:/Users/…`.
- A program right after a shell keyword (`then bun …`, `do bun …`, `{ bun …`, `! bun …`) is not taken as the start of a command; it is left unchanged and the hook says so.
- Any folder with a declaration receives the token, including one a conversation wrote. This is a convenience for running your tools from conversations, not a wall: code running as you can also run the `CLAUDE_TOKEN_HELPER` command or write a ticket-shaped file itself. Do not install it where conversations run code you would not run with your login.

## Tests

`tests/test_launch_auth.py`, run in CI by `tests/run/70-attention-plugins.sh` at the repository root.
