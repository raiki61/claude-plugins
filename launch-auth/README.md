# launch-auth

A hook-only Claude Code plugin that adds Claude's authentication to a tool's launcher when a skill starts it from a conversation through the Bash tool.

Claude Code does not pass `CLAUDE_CODE_OAUTH_TOKEN` to the commands Claude runs. A tool that starts Claude itself, such as [arsenal](https://github.com/raiki61/arsenal) (it runs AI workflows on Archon), then stops for lack of authentication when its skill runs its launcher from a conversation, unless your login is saved where the child can read it. This plugin puts a small stand-in (a shim, as mise and pyenv use) for the launcher's program at the head of the conversation's `PATH`, so the launcher starts as a child that has the authentication, however the command is written. (A plugin's own `bin/` folder cannot do this: Claude Code puts it after your own `PATH` entries, so it cannot stand in front of a program you already have: https://code.claude.com/docs/en/plugins/components#executables .)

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

- A `SessionStart` hook reads the plugins you installed (`installed_plugins.json` in your Claude Code configuration folder), collects the programs their `metadata.launchers` declare (`bun` for arsenal), and writes a shim with that name into `bin/` under the plugin's data folder (`CLAUDE_PLUGIN_DATA` (Claude Code's persistent data folder for a plugin: https://code.claude.com/docs/en/plugins-reference#environment-variables )). It then appends one line to `CLAUDE_ENV_FILE` (the file Claude Code runs before each Bash command of the session: https://code.claude.com/docs/en/hooks#persist-environment-variables ) that puts that `bin/` at the head of `PATH`. The line holds only the folder, never the token.
- When a Bash command runs the program, the shell has already expanded variables, followed `cd` and joined relative paths, so the shim sees the real arguments in the real working folder. If the first argument is not a file (`bun install`, `bun test`), the shim runs the real program at once. If it is a file, the shim walks up from it to the nearest `.claude-plugin/plugin.json`; when its `metadata.launchers` declares the pair, it adds authentication to the environment of the child only, prints the step that supplied it to stderr (`launch-auth: 認証の段 helper`, for example; never the token), and runs the real program. Otherwise it runs the real program unchanged.
- The shim takes its own `bin/` out of `PATH` before it runs the real program, so the tool's own calls to the same program do not go through it. It finds its own folder from the path it was run by, not from a path written into it, and drops every `PATH` entry that is the same folder on disk (bash's `-ef` test: same device and inode), however the entry is spelled (through a symlink, relatively, with a trailing `/`). When it hands a file to `launch_auth.py run`, it passes its own path (`--shim`), and `run` drops the same folder from `PATH` again before it looks up the real program, so it never finds the shim itself. On 2026-12-15, shims that compared `PATH` entries with the folder's spelled path (until 2026-12-14) called themselves without end: a conversation with a fake `HOME` had written the shims folder through a symlink, and the real path of the same folder stayed in `PATH`.
- A `PreToolUse` hook on Bash warns a conversation that has no shim. A conversation started before you installed or updated this plugin or the tool has none: Claude Code runs `SessionStart` hooks only when a session starts, resumes, is cleared or compacted, or is forked (the `source` values in https://code.claude.com/docs/en/hooks#sessionstart ), and the description of `/reload-plugins` (https://code.claude.com/docs/en/plugins/cli-reference#reload-plugins ) does not say it runs them. On 2026-12-13, a conversation that ran `/reload-plugins` after an update of this plugin got no shim. When such a conversation is about to run a command that names a declared program and its launcher's file name, the hook shows, once per conversation, that the launcher may get no authentication and how to get it. To get it without leaving the conversation, run the same command with the program replaced by the shim's own entry, which the warning prints with full paths: `bash <plugin root>/hooks/run-python.sh <plugin root>/hooks/launch_auth.py run bun <launcher> …`. Like the shim, it follows variables, `cd` and relative paths in the command, and the launcher must still be the first argument after the program (see Limits). To have the shims for the rest of the conversation, start a new conversation, or quit and run `claude --resume <session id>` (resuming runs `SessionStart`). The hook only warns; it never changes or blocks the command (a hook that changes a command is not reliable: auto mode drops or denies the changed command, https://code.claude.com/docs/en/hooks#pretooluse-updatedinput-in-auto-mode ). It reads the command as written, so a launcher whose file name is hidden in a variable gets no warning, and `bun run <launcher>` gets one although no shim covers that form (see Limits). A conversation that started between 2026-12-13 and 2026-12-14 has a shim but no mark, so it gets the warning once; if the `launch-auth: 認証の段` line appears when the launcher runs, the shim works and the warning can be ignored. The hook starts Python for every Bash command, which adds a short delay to each.
- The shims folder is shared by all conversations of an account, and each shim names the copy of this plugin that wrote it. Before every Bash command, the same `PreToolUse` hook rewrites, with its own copy, any shim whose copy is gone (an update removed it) and adds a shim for a program a tool newly declares. So a conversation whose `PATH` already has the shims folder (it started or resumed with this plugin) keeps working after `/reload-plugins` brings an update of this plugin or a new tool. It leaves alone a shim whose copy still exists, so conversations on different versions do not keep rewriting each other's shims. A shim written before shims named their copy, or one that holds the spelled path of its folder (until 2026-12-14), can no longer be used: it is rewritten once, or removed if no tool declares its program anymore. A shim of a program no longer declared is removed when a conversation starts, or before the next Bash command once it can no longer be used (the copy it names is gone, or it has one of the old forms above).
- The hook marks a conversation it no longer needs to watch (the shim is in place, or it has already warned) with an empty file named by the session id in `sessions/` under the data folder, and drops marks untouched for 30 days. When a conversation starts, the hook also removes anything else in the data folder: those are leftovers of an earlier design (`tickets/` from the hook that rewrote the command line, until 2026-12-13).

The authentication steps are those of this repository's [libs/claude-auth](../libs/claude-auth/README.md) (an environment that already has authentication, then the helper command named by `CLAUDE_TOKEN_HELPER`, then the macOS Keychain, then nothing). If the `launch-auth: 認証の段 <step>` line on stderr says `none`, set up one of those steps.

## Limits

- A conversation gets the shims on its `PATH` only when it starts, or at the next `claude --resume`. A conversation that started before you installed this plugin (or a version of it that puts shims in place, from 2026-12-13) has none, and `/reload-plugins` does not add them; run the launcher through the shim's entry as the warning shows, or resume the conversation. A conversation that already has them keeps them through updates (see above).
- Only programs declared by an installed plugin get a shim. A clone of a tool whose program no installed plugin declares gets no authentication.
- Only the form `<program> <launcher file> …` is covered: the launcher must be the first argument (`bun run <launcher>` gets no authentication).
- Running a file through the program needs Python: when the first argument is a file and no Python 3.9+ is found, the shim stops with the message instead of running the program.
- The program must be found through `PATH`. `/usr/local/bin/bun …` written with its full path does not go through the shim.
- Commands run by the PowerShell tool do not get the shim, so they get no authentication. For Bash, Claude Code runs `CLAUDE_ENV_FILE` (the shell script described under What it does) before each command, and the line this plugin appends there is what puts the shim folder on `PATH`. Claude Code never runs that file for PowerShell; it only copies the lines that are plain assignments (no `$` references). The line this plugin appends to `CLAUDE_ENV_FILE` refers to `$PATH`, so it is not plain and is not copied. PowerShell's `PATH` therefore never gets the shim folder.
- A launcher declared in any folder's `.claude-plugin/plugin.json` receives your Claude token (the authentication added above), including a folder a conversation wrote. This is a convenience for running your tools from conversations, not a wall: code running as you can also run the `CLAUDE_TOKEN_HELPER` command itself. Do not install it where conversations run code you would not run with your login.

## Tests

`tests/test_launch_auth.py`, and `tests/test_stateful.py` (conversations sharing the shims folder, in random order; needs Hypothesis), run in CI by `tests/run/70-attention-plugins.sh` at the repository root.
