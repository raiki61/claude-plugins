# launch-auth

A hook-only Claude Code plugin that adds Claude's authentication to the launchers you trust, when a skill starts them from a conversation through the Bash tool.

Claude Code does not pass `CLAUDE_CODE_OAUTH_TOKEN` to the commands Claude runs. A tool that starts Claude itself, such as [arsenal](https://github.com/raiki61/arsenal) (it runs AI workflows on Archon), then stops for lack of authentication when its skill runs its launcher from a conversation, unless your login is saved where the child can read it. This plugin rewrites the launcher's command line before it runs, so the launcher starts as a child that has the authentication.

The plugin knows no tool by name. Two pieces of data decide which command line gets the authentication:

- **The tool declares its launchers** in its own `.claude-plugin/plugin.json`, under `metadata` (a free-form field Claude Code does not read): the program and the launcher's path from the plugin root. When the tool moves its launcher, it updates its own declaration in the same change; this plugin does not change.
- **You choose whom to trust** in this plugin's settings: plugins by `<name>@<marketplace>`, and clone folders. A declaration alone passes nothing.

Who needs this: people who run such a tool's skills from a conversation and whose login does not reach the launcher on its own. If the tool already works from your conversations, you do not need it.

## Install

```
/plugin marketplace add raiki61/claude-plugins
/plugin install launch-auth@raiki61
```

Python 3.9+ (standard library only) and bash are required (on Windows, Git Bash).

When you enable the plugin, Claude Code asks for its two settings. You can change them later in `/config`, or from a shell with `claude plugin configure`:

- `trusted_plugins`: installed plugins whose declared launchers may receive your authentication, separated by spaces. Example: `arsenal@arsenal`.
- `trusted_folders`: clone folders (the folder that holds `.claude-plugin/plugin.json`) whose declared launchers may receive it, separated by `:` (`;` on Windows). `~` is expanded, and `*` matches one folder name, for example `~/worktrees/arsenal/*` for every worktree under that folder. Write an absolute path or one that starts with `~` (a relative path matches nothing), and the real path, not one through a symbolic link.

Claude Code keeps these values in your user settings only (`pluginConfigs`). It ignores them in a project's settings, so a cloned repository cannot add itself to the list.

## Declare a launcher (for tool authors)

Add the launchers to your plugin's `.claude-plugin/plugin.json`:

```json
{
  "name": "arsenal",
  "metadata": {
    "launch-auth": [
      { "program": "bun", "script": "engine/launch/arsenal.ts" }
    ]
  }
}
```

`program` is the bare name the skill writes before the launcher. `script` is the launcher's path from the plugin root, with `/`. Then tell your users to install this plugin and add your plugin to `trusted_plugins`.

## What it does

- A `PreToolUse` hook runs on every Bash command. For each `<program> <path>` where `<path>` is a file, it walks up from the file to the nearest `.claude-plugin/plugin.json` and checks that this manifest declares the pair. A declared launcher that starts a command (at the start, after `;`, `&`, `|`, `(`, a backtick or a newline, and after leading `VAR=value` assignments, outside quotes), under a trusted plugin or folder, is rewritten into `bash <this plugin>/hooks/run-python.sh <this plugin>/hooks/launch_auth.py launch <ticket> <launcher>`. The rest of the command stays as written. The hook does not approve the call: the rewritten command goes through your permission rules as usual.
- A trusted plugin covers the folder recorded for it at user scope in `<config dir>/plugins/installed_plugins.json` (a copy installed at project or local scope is not counted, because a cloned repository's settings can install a plugin of the same name from another marketplace), and every version folder under that plugin's folder in the plugin cache that declares the launcher, because a conversation that read a skill before an update still writes the old path.
- The ticket is a one-use file the hook writes under the plugin's data folder (`CLAUDE_PLUGIN_DATA` (Claude Code's persistent data folder for a plugin: https://code.claude.com/docs/en/plugins-reference#environment-variables )). It holds the launcher and the program's full path, looked up on Claude Code's `PATH`. `launch` reads and deletes the ticket, refuses to run without one or with a launcher that differs from it, adds authentication to the environment of the child only, prints the step that supplied it to stderr (`launch-auth: 認証の段 helper`, for example; never the token), and runs `<program> <launcher> <arguments>`. The token never appears in the command text. Without the ticket, copying a rewritten line and swapping the launcher would pass the token without the trust check. The ticket stops that mix-up; it does not stop code running as you from writing a ticket-shaped file itself (see Limits).
- A Bash call that names a declared launcher which is not trusted is stopped as a whole (the hook's `permissionDecision` is `deny`), wherever the launcher is written: at the start of a command, after `VAR=$(…)` or `env`, or inside quotes such as `bash -c '…'`. No ticket is written for it, even for trusted launchers in the same call. The reason Claude reads is a prohibition, not a notice: you have not chosen to pass your authentication to that folder, so Claude must not run the launcher with authentication it fetched itself (the `CLAUDE_TOKEN_HELPER` command, the Keychain, an authentication variable), and must stop and ask you whether to add the folder to `trusted_folders`. The hook can only stop this call; that Claude does not fetch the token by other means rests on this reason being read (see Limits). A notice alone ("no authentication was added") was read as leave to fetch the token and pass it by hand.
- A trusted launcher that is not at the start of a command, or whose program is not on Claude Code's `PATH`, is left unchanged and runs as written, without authentication, and the hook tells the conversation which launcher got no authentication and why. Commands with no declared launcher get no answer.

The authentication steps are those of this repository's [libs/claude-auth](../libs/claude-auth/README.md) (an environment that already has authentication, then the helper command named by `CLAUDE_TOKEN_HELPER`, then the macOS Keychain, then nothing). If the line says `none`, set up one of those steps.

## Limits

- Only the Bash tool is covered. A launcher started through the Monitor tool or the PowerShell tool is not rewritten (Claude Code ignores a hook's `updatedInput` for Monitor).
- The program must be written by its bare name and the launcher as a literal path. `/usr/local/bin/bun …`, `env bun …`, and a path written with a variable (`$HOME/…`) are not rewritten.
- On Windows, a Git Bash path such as `/c/Users/…` is read as `c:/Users/…`.
- A program right after a shell keyword (`then bun …`, `do bun …`, `{ bun …`, `! bun …`) is not taken as the start of a command; it is left unchanged and the hook says so.
- The trust check keeps the token from going to an undeclared or untrusted launcher by mistake. It is not a wall against code that runs as you: a command can still change what the trusted launcher runs with (leading `VAR=value` assignments, the working folder), code running as you can write a ticket-shaped file and call `launch` with it, and anyone who can write into a trusted folder can change the launcher itself. Trust only folders whose contents you would run with your login.

## Tests

`tests/test_launch_auth.py`, run in CI by `tests/run/70-attention-plugins.sh` at the repository root.
