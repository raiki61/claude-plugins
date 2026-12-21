# works-dispatch

A Claude Code plugin that starts a separate Claude Code session for each task, hands it the work, and has it return a summary to the session that asked when it is done. It can also open the PRs where it is your turn, each in its own workspace, and have a session read them.

It is for people who run several Claude Code sessions in parallel on one repository. The main prerequisites are herdr (runs one terminal workspace per task), Python 3.11 or later and git, and, only for opening PRs, a gh login and the attention plugin; several Claude Code accounts are optional (see "Pick an account" below).

The skill's and command's instructions and descriptions are written in Japanese.

This README uses the following terms (the Japanese word used in the skill and in the program's output is in parentheses).

- **Front desk** (窓口): the Claude Code session that talks with the person and hands out work. It is used for a long time.
- **Department** (部署): the side that does the requested work. A pair of a workspace for one git branch (a worktree) and one Claude Code session working in it. One is set up per task and cleaned up when it is done.
- **Company** (会社): the repository that departments are set up from.
- **Delivery** (結果報告): a department returning a summary with fixed headings to the front desk.

## What it does

- **Ask and have it deliver**: from the front desk, set up a department and give it a request (`--ask`). When it is done, the department returns a summary to the front desk (`--deliver`). If a department's session tries to stop without delivering, it is sent back up to 3 times.
- **Wait for a person and hand duties over**: a department that waits for a person's answer can park that request and take the next one, then answer the parked request later under its original request number (`--wait <reason> --park`, then `--deliver <summary> --for <request>`). A department or the front desk can hand its duties over to another department of the same company and be folded (`--handover <old name>`, run from the receiving department; `--dry-run` shows what moves). The old name, queued requests, unread notices, and parked requests move; request numbers and the sender of each request stay, and deliveries addressed to the old department reach the new one.
- **Open the PRs where it is your turn**: opens each PR where it is your turn (your own PRs where it is your turn to fix, and PRs where it is your turn to review) in its own workspace and has the session read what has happened since last time. The list of these PRs comes from `/whose-turn`, and the catch-up comes from `/catchup`; both are commands of the attention plugin, another plugin in this repository. When someone else on the PR posts a new reply, that PR's workspace is opened again, and the workspaces of closed PRs are cleaned up. Each PR (or issue) is opened as its own department, the built-in "PR" role, with its own background conversation, so it can be messaged and moved like any department. When the PR leaves your turn only its window is closed, and when it is closed or merged the department is folded. It can also open work that starts from an issue (`--issue`).
- **Check whether the rent-or-buy judgments paid off**: replays the conversation logs of a period and compares the cost against a world without the decisions of rent-or-buy (another plugin in this repository that decides, by cost, whether to keep sending short keepalive pings so the prompt cache does not expire while a department's session waits for background work, and whether to compact the conversation): no keepalive pings, no question before a compact about what the summary should keep, and compacts only at the breaks a department marks with `--compact` while the context is already 100,000 tokens or more, and at Claude Code's automatic compact; the result is shown as a low and a high estimate (`--rent-effect [--since T] [--until T] [--json]`). Each keepalive or compact judgment is now given a key (`<session id>/<8 hex digits>`) when it is made; for each judgment that has a key, `--rent-effect` adds a result row to the rent-or-buy decision log (what was actually paid and an estimate for the other choice). Older judgments without a key are only counted. The definitions are in [docs/rent-effect.md](docs/rent-effect.md). The rent-or-buy judgments are on by default for every department; `rent_or_buy = false` on a role (`[[roles]]`) or a skill (`[[skills]]`) in the company shape file (`.claude/company.toml`, see Setup below) switches them off for that role or skill.
- **Pick an account**: if you use several Claude Code accounts, it starts the session on an account with spare usage.
- **Overview and cleanup**: lists the departments for each company (`--tree`). Lists the open requests as a tree, like a personal to-do list, rebuilt each time from the request ledger (the log of requests and deliveries) of the company you run it in and of every other company (repository) that a row names, for example as the sender or the receiver of a request (`--todo`; see [docs/ledger.md](docs/ledger.md)). `--todo --state <state>` (`queued`, `working`, `waiting`, `done`, `dropped`, or `failed`; several separated by commas) and `--todo --to <department>` list the matching requests flat, oldest update first, and every `--todo` prints, before the list (after any warnings and due reminders), the counts per state, the share done (done requests ÷ all requests except the failed ones), and the open request (queued, working, or waiting) whose last ledger row is oldest. Keeps reminders in the same ledger: a department or the front desk records something to look at later, on a date or when a given request closes, whichever comes first (`--remind`). The background `--due` run that follows each request and delivery tells the holder once when one comes due, and `--todo` lists the due ones. Removes finished departments (`--clean`). Merges a department's branch into the mainline following the rules (`--land`; see [docs/land.md](docs/land.md)). Before merging, it checks whether the branch deletes lines that another department merged first, and stops if it does. In a company that merges through human review (`mode = "pr"`), `--land` opens or updates the pull request only when the [arsenal](https://github.com/raiki61/arsenal) deep-review workflow has a finished run on the branch head or an ancestor of it, read from arsenal's own run records; a hook applies the same rule to `gh pr ready` and review requests, and the delivery shows the run found. Another hook stops a department from starting deep-review or review-docs while an owner question from its deliveries is still open, while its branch does not contain the tip of the main branch, or while a finished run of the same workflow already covers the change, and says why and what to do; a run that must happen anyway goes through when the command that starts it begins with `WORKS_DISPATCH_REVIEW_REASON='<one-line reason>'`, which leaves the reason in the conversation. A company that sets `batch` in `[land]` can merge several waiting department branches through a single gate run (a batch); a department whose branch rode in a batch picks up the merged copy on its own `--land`.
- **Owner's to-do dashboard**: shows what waits on the owner on one page with count cards (overdue, due today, due this week, waiting on the owner), charts per company and per tag, how long each item has waited, and weekly done counts, plus filters (`--board [--port N] [--detach] [--restart]`). It reads only the request ledgers of every company it can reach. The cards are the owner's tasks kept in the ledger: a top-line task is one card, and the tasks under it are its checklist (`--goal <title> [--under <goal>] [--on <date>]`, `--goal-set <goal> ...`, `--goal-update <goal> --text <note>`, `--goals`; `--ask ... --under <goal>` or `--goal-link <request> --under <goal>` links a request to a goal and puts it on that goal's card, together with the requests asked from inside it (its children and follow-ups)). A goal is either an owner goal (made with `--goal ... --by-owner`) or an AI goal (made by an AI department, without `--by-owner`). An AI may create a goal only when it can say in one line when it is done, so only an AI goal needs `--done-when <one line>` (`--goal` refuses an AI goal without it); an endless topic becomes an area instead. Areas are open-ended categories kept apart from goals (`--area-add <title>`, `--area-set <area> ...`, `--area-link <request> --area <area>`, `--areas`; `--goal-move <goal> --area <area>` turns an old endless goal into an area and moves its linked requests there, and needs `--by-owner` for an owner goal). Once a company's own ledger has areas, every request in it belongs to exactly one area: a root `--ask` must name it with `--area <area>` (or is refused), and children and follow-ups inherit it. On the board, requests outside goals are grouped by area. The board places each card in a column by its due date and state (today, this week, waiting on the owner, requests in progress, later, done). Clicking a request number opens the request body and its delivery summaries in a side panel, rendered from Markdown (with a switch to the raw text). The board also lists the open questions whose holder is the owner (`owner:choose` and `owner:confirm`) and the requests waiting for an answer; the owner can answer such a question from the board, which adds the answer to the request as a note and closes the question (through the `/api/v1/` note and settle routes, with a one-time key the board embeds in its own page). A small HTTP server listens only on 127.0.0.1 (default port 8790) and pushes each rebuild to the page with Server-Sent Events, so the page updates without reopening when a ledger changes; open `http://localhost:8790/` through VS Code Remote-SSH port forwarding. `--settle <request>[#n]` or `--settle --before <date>` records that the owner closed such questions. A question that a department passes up from a lower request's delivery names the original with `of` in its `[[open]]` entry, so the original and every copy count as one question: closing any of them closes all, and the board shows it once. `--deliver` refuses to send while a lower request's open owner question is neither named with `of` nor closed. `--settle --copies` closes originals left open by copies made before `of` existed. See [docs/board.md](docs/board.md).

dispatch itself does not use AI. It is a script that uses only the Python standard library; only the sessions it starts use AI.

## Requirements

- **Required tier (要る段): 2** (the tiers of [tiers](../tiers/README.md)). Tier 2 includes `"feedbackDrafts": "off"` in the `settings.json` of each Claude Code account that dispatch starts sessions with: a session in which Claude has queued a feedback draft (with Claude Code's built-in SendFeedback tool; `"off"` removes that tool, while `/feedback` typed by people still works) asks whether to send or discard it before `/exit`, so dispatch cannot close it. tiers' `tiers-settings setup --config-dir <folder>` writes it, where `<folder>` is that account's Claude Code settings folder (the value of `CLAUDE_CONFIG_DIR`, such as `~/.claude`); repeat `--config-dir` for each account (the reason is item 12 of [docs/prerequisites.md](docs/prerequisites.md)). Tier 2 also includes `"AskUserQuestion"` in `permissions.deny` of the same `settings.json`: when Claude asks with that tool's multiple-choice screen, the session waits until someone opens its window and presses a key, and the session that hands out work cannot answer it. The same `tiers-settings setup` writes it (item 13). Apart from this prerequisite, dispatch starts each PR and issue session with `--settings` pointing to a file that has the same deny rule, so those sessions do not stop at that screen even where the prerequisite is missing. herdr (a tool that splits the terminal into one workspace per task and lets you operate the Claude Code sessions inside from outside; [herdr.dev](https://herdr.dev)) is running. A gh (the GitHub CLI) login is needed only for opening PRs, and for companies that use a PR or CI to merge into the mainline. Without it, the rest still works: setting up a department (see the terms at the top), giving a department a request, and having the department deliver its summary all happen on your machine and never contact GitHub. `[[repos]]` in the dispatch settings file lists the repositories whose PRs dispatch opens; when the file has no `[[repos]]` entries, a missing gh is not an error and `--check` only adds a note about it.
- Python 3.11 or later, and git. The hooks pick the first of `python3`, `python`, the versioned names `python3.20` down to `python3.11`, and `py -3` (in that order) that actually starts and is 3.11 or later (they do not pick the 3.9 that ships with macOS, and they find a Python that is on PATH only under a versioned name, as uv installs it). On Windows, if typing `python3` or `python` opens the Microsoft Store (the stand-in that appears when Python is not installed), install Python, then go to Settings → Apps → App execution aliases and turn off the "App Installer" entries for `python.exe` and `python3.exe`.
- One clone of the repository you want to try it on, with the default branch (main or similar) checked out. Department workspaces are created from this clone. origin does not have to be GitHub (a local bare repository works too). The name of the mainline branch is taken from the clone's local `origin/HEAD`, and if that is missing, origin is asked (if neither decides it, for example right after cloning an empty bare repository, push the mainline branch and then run `git remote set-head origin --auto`).
- Only for companies that merge through human review (`[land]` `mode = "pr"`) and for handing a PR to reviewers from a department: the arsenal plugin, installed in the same Claude Code account as this plugin. dispatch reads arsenal's run records through the launcher arsenal declares in its `plugin.json`, and stops the hand-over when it cannot read them.
- Only for opening PRs: the attention plugin (which has the `/catchup` command) and a dispatch settings file (`--init` writes a draft; the steps are in the 「初めて」 ("first time") section of [references/setup.md](skills/dispatch/references/setup.md)).

The reason for each requirement, and what `--check` verifies, are in [docs/prerequisites.md](docs/prerequisites.md).

## Try it in 5 minutes

From setting up one department and asking it something, until the summary comes back to the front desk.

1. Install the plugin. The tiers dependency is installed with it.

   ```bash
   claude plugin marketplace add raiki61/claude-plugins
   claude plugin install works-dispatch@raiki61
   ```

2. Start herdr (the tool that splits the terminal into one workspace per task, listed under "Required tier" above). Inside it, open the folder of the clone you are trying it on, and start the front desk session with a name (`窓口` means "front desk"). If the folder is new to Claude Code, answer the trust prompt.

   ```bash
   claude --name 窓口
   ```

3. Have the front desk check that the tools are in place. If something is missing, install it with the printed steps and run it again. If you only use departments, a gh login is not needed, so `--check` does not stop on missing gh and only adds a note (`/tiers:check 段 2`, which checks tier 2, counts a missing gh login as missing, as the tier rules say).

   ```
   /works-dispatch:dispatch --check
   ```

4. (Optional) Have it write a draft of the company shape. The company shape is a file (`.claude/company.toml` in the company's repository) that holds the company's name, its roles (the rules for a department's work), and how to merge into the mainline. You can try it without one (the role becomes the default `作業` ("work"), and the delivery headings become the defaults in step 6 below). With `--local`, it writes to `~/.config/works-dispatch/companies/` instead of inside the repository, so the repository you are trying it on does not change. If you only use departments, the dispatch settings file (`~/.config/works-dispatch/dispatch.toml`) is not needed.

   ```
   /works-dispatch:dispatch --init-company --local
   ```

5. Ask from the front desk. Pass the department's name (`--task`) and a new branch for the department to use (`--branch`). (The request text below means "Read README.md and list 3 places where a first-time reader is likely to get stuck"; `試し` means "trial".)

   ```
   /works-dispatch:dispatch --ask 作業 --text "README.md を読んで、初めての人が詰まりそうな所を 3 つ挙げて" --task 試し --branch try/first
   ```

   In herdr, the workspace and the screen (a pane showing the department's session) for the department 「試し」 open, and the department's session receives the request and starts working. The front desk does not have to wait and can go on to other work.

6. When it is done, the department writes its summary and returns it. The remaining questions go in a TOML front matter at the top (between two `+++` lines, as in Hugo): one `[[open]]` table per question with `question` and `holder` (the number of a request sent with `--ask` or of a reminder set with `--remind` that is not closed yet, `owner:choose`, `owner:confirm`, or the asker's name), or `open = []` when there are none. The rest goes under the headings 「結論・決め手・ブランチ」 ("conclusion, deciding reason, branch"; `## Conclusion`, `## Evidence`, and `## Branch` are read as the same items). A summary that writes the remaining questions as prose, or has an unknown front-matter field, is not sent; the command prints why and an example. A request body longer than one line likewise needs a front matter with `title` (the one line `--todo` shows). A request may also set `type` to `task` (the default) or `question`; the receiving role's `ask_check` command gets the same value under the top-level key `type` of the JSON on its stdin, so a role that only takes questions can tell them apart without reading the prose. One line, `結果報告です（タスク番号 …、試し・ブランチ try/first から）: 【結論】…` ("Delivery (request …, from 試し, branch try/first): [conclusion] …"; `試し` is the department name given with `--task` in step 5, and `try/first` is the git branch given with `--branch`), reaches the front desk. Normally the listener (a hook of this plugin that waits in the background after each turn, using Claude Code's `asyncRewake`) resumes the front desk's session with that line. Typing the line into the front desk's screen is only the fallback for a session that has no listener, and typed text can run into what a person is typing there. Only the session that holds the front desk seat gets a listener. If you continue the front desk in a new session (for example, after the old one was lost), run `/works-dispatch:dispatch --desk` in the new session first. In a company whose shape sets `desk_role`, you can skip this: the first `--ask` from a session at the main clone names it as the front desk, unless the session is not interactive, the old front desk session is still running, or another interactive session is also open at the main clone (then it prints why and leaves the seat alone). If it refuses because the old session is still running, end that session first. When the old session is suspended (stopped with Ctrl+Z), the refusal names its terminal; run `fg` there, then `/exit`. The full text of the summary (the line shows only its conclusion and deciding reason) is kept in `.git/company/inbox/` of the main clone, that is, the clone where the front desk runs.

7. Clean up the department. `--clean` lists the departments that can be removed, and `--clean --apply` removes them. Departments whose session is still running are listed as 「残す」 ("keep") with the reason (the conditions for removal are in the `--clean` item of [references/clean.md](skills/dispatch/references/clean.md)).

   A one-off department is a department set up for a single request. After it has delivered and finished merging into the mainline, the department's session itself can run `--done` (the command that sets the "finished" mark). Then the session stops at the end of that turn (one response of the session), and the department's room (the workspace, worktree, session, and local branch) is cleaned up under the same rules as `--clean`. To stop and fold up a department's room that has no "finished" mark, use `--retire <部署>`, where `<部署>` is the department.

   The dispatch settings file is not needed for this (pass the path of the main clone to `--repo`, or run it from inside that clone).

   ```
   /works-dispatch:dispatch --clean
   ```

Other uses (opening the PRs where it is your turn [your own PRs where it is your turn to fix, and PRs where it is your turn to review], how to write accounts, per-role settings, the look of herdr [the tool above that runs one terminal workspace per task]) are in [SKILL.md](skills/dispatch/SKILL.md) and the separate files it points to by topic (`skills/dispatch/references/`).

## Keep the board running and get phone notifications

`--board` can push a short notice to your phone through [ntfy](https://docs.ntfy.sh/) when an owner question opens (an open question in a delivery whose holder is the owner, `owner:choose` or `owner:confirm`; its `severity` in `[[open]]` is P0 when a department is blocked on it, P1 when it is needed today, P2 otherwise) (ntfy priority 5, 4, or 3 for severity P0, P1, or P2), a request fails (4), a request under an owner goal (a goal made with `--goal ... --by-owner`, or a goal under one) delivers (2), or a request that came in through the API delivers (3). Other deliveries are not sent. Notices go out only while `--board` runs, so run it as a systemd user service:

```ini
# ~/.config/systemd/user/works-dispatch-board.service
[Unit]
Description=works-dispatch board

[Service]
WorkingDirectory=/path/to/the/company/main/clone
ExecStart=/usr/bin/python3 /path/to/works-dispatch/dispatch/dispatch.py --board
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now works-dispatch-board
loginctl enable-linger "$USER"   # keep user services running after you log out
```

`WorkingDirectory` is the company's main clone (where the front desk runs). `ExecStart` points to the installed plugin's `dispatch/dispatch.py`; after the plugin updates, change the path and run `systemctl --user restart works-dispatch-board`.

Notifications are off until `~/.config/works-dispatch/notify.toml` (under `XDG_CONFIG_HOME` if set) exists with `base` and `topic`:

```toml
base = "https://ntfy.example.ts.net"   # the ntfy server; the NTFY_BASE environment variable overrides it
topic = "works-k3v9q2xr7m"
token = "tk_..."                        # optional: access token of a ntfy user that may only write to this topic
# click_base = "https://machine.tailnet.ts.net"   # optional: adds a Click link to the board page; leave unset for now
```

- Privacy: a notice carries only the event kind and the last 6 characters of the request number (for example 「問い 1 件（P0）: 2284f6」, "1 question (P0)"). Request titles, question text, and summaries are never sent, and the token is never printed.
- Recommended server: your own ntfy behind Tailscale Serve, with `auth-default-access = deny-all`, one ntfy user that can only write the topic (for `token`), and another that can only read it (for the phone).
- The public ntfy.sh works too, but anyone who knows the topic name can read it: use a long random topic and leave `click_base` unset (it would reveal your tailnet name; the board drops it for ntfy.sh). `click_base` is meant only for a self-hosted ntfy behind Tailscale Serve, and the Serve-facing board port it would open is not built yet.
- What was sent is kept in `~/.local/state/works-dispatch/notify-sent.jsonl` (under `XDG_STATE_HOME` if set), shared by every `--board`, so a restart or a second board does not send the same event twice. The first time, everything already open is recorded without sending. After 3 failed sends in a row the board stops sending and tries one notice every 10 minutes; when more than 5 notices wait, it sends one summary instead. `http://localhost:8790/health` shows the state under `notify` (`enabled`, `stopped`, `failures`, `pending`, `last_error`, `next_try`).

## Use the request ledger from Claude Code or Codex (MCP)

`dispatch.py --mcp` runs a stdio MCP server, so a local AI agent can list requests, read one, list open owner questions, add a request or a note, and claim a request with a lease, without `--board` or a token. It works on the company of the project it starts in (`CLAUDE_PROJECT_DIR`, else its working directory). `WORKS_DISPATCH_SCOPE=read` exposes only the read tools; `ask` (the default) adds the write tools; there is no tool to settle owner questions.

```bash
claude mcp add --env WORKS_DISPATCH_SCOPE=ask --transport stdio --scope user works-dispatch \
  -- python3 /path/to/works-dispatch/dispatch/dispatch.py --mcp
```

```toml
# ~/.codex/config.toml
[mcp_servers.works-dispatch]
command = "python3"
args = ["/path/to/works-dispatch/dispatch/dispatch.py", "--mcp"]
cwd = "/path/to/company/clone"
env = { WORKS_DISPATCH_SCOPE = "ask" }
```

The tools and their answers are in [docs/api.md](docs/api.md) under 「MCP の stdio」.

## Use the request ledger from an agent without a Claude Code conversation

An agent that can run local commands but has no Claude Code conversation (Muse, for example) adds a request and reads the delivery with the CLI, without `--board`, a token, or MCP:

```
python3 /path/to/works-dispatch/dispatch/dispatch.py --ask <destination> --brief <file> --via cli --from-name muse
python3 /path/to/works-dispatch/dispatch/dispatch.py --todo <request id> --json
```

The requester becomes `cli:muse`, a name no department can take, so the delivery wakes no conversation: it comes back only as a row in the ledger, and `reports` in the `--todo --json` output points at the summary file. Details are in [docs/api.md](docs/api.md) under 「Claude Code の外のエージェントから CLI で」, and the design in [docs/specs/2026-12-16-outside-requester-design.md](docs/specs/2026-12-16-outside-requester-design.md).

## More detail

- [docs/prerequisites.md](docs/prerequisites.md): the requirements and why each is needed.
- [docs/land.md](docs/land.md): the rules for merging a department's work into the mainline (`--land` and the company shape's `[land]`).
- [docs/rent-effect.md](docs/rent-effect.md): how `--rent-effect` measures what the rent-or-buy judgments saved, and what it cannot measure.
- [docs/api.md](docs/api.md): the HTTP API under `/api/v1/` on the `--board` port (tokens, adding requests and notes, settling owner questions, claiming a request with a lease), the same operations as stdio MCP tools (`--mcp`), and how to check Tailscale Serve before the Serve port is built.
- [docs/glossary.md](docs/glossary.md): the Japanese terms that the board, the command output, and the docs share (タスク for a request, 結果報告 for a delivery, ログ for the ledger, and so on), the old terms they replaced, and why the flag names and the ledger keys stay as they are.
- [docs/internals.md](docs/internals.md): the internal structure (nodes, interfaces to the outside, guards D1–D8, tests). For people who modify it.
- [docs/observed.md](docs/observed.md): a record of how herdr, Claude Code, and others behave, tested and confirmed by hand.
- Change log: the commit messages (https://github.com/raiki61/claude-plugins/commits/main). There is no CHANGELOG.
