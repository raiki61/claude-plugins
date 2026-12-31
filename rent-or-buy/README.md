# rent-or-buy

A small Claude Code plugin that decides, by calculation only, between paying a little each time (rent) and paying once (buy) when you do not know how long the need will last (the ski rental problem).

Who needs this: authors of scripts, hooks or plugins that decide whether to keep a Claude Code prompt cache warm or when to compact. Read Commands to call it. Others install it only because such a caller asks for it; installing it changes nothing until a caller runs it, so nothing here is urgent.

It is used for two decisions in a Claude Code session:

- **keepalive**: while a session waits, keep sending short requests so the prompt cache does not expire, or stop and pay to rewrite the cache later.
- **compact**: keep reading a large context, or pay once to summarize and shrink it.

Terms: `keepalive` is a short request sent only to keep the prompt cache from expiring (the cache lives 5 minutes or 1 hour after the last request; if it expires, the next request pays to rewrite it). `compact` is Claude Code's operation that summarizes the conversation to shrink the context. LiteLLM is an open-source project that publishes a JSON table of model prices.

Inputs, in short (all costs in one unit the caller chooses; the cache layer uses dollars): `rent` is the cost of one more rental (for keepalive, one request); `buy` is the one-time cost (for keepalive, the extra cost of rewriting the expired cache; for compact, the cost of the summary); `spent` is the total already paid in rentals in this round (a round is one wait for keepalive, the span since the previous compact for compact); `certain` says whether the event that ends the renting (the next real request) is sure to come.

The plugin has no skills and does not touch the session. Callers (scripts, hooks, other plugins) run `bin/rent-or-buy` with JSON on standard input and read JSON from standard output. It keeps no decision state: the caller passes the running totals (`spent`) each time. The only files it writes are the optional decision log and the daily price cache (see Environment). When the plugin is missing or fails, the caller should fall back to its own fixed numbers.

The design (why it is built this way: the problem, the formulas and why the bound holds, inputs and outputs, where prices come from) is in [docs/design.md](docs/design.md), with a Japanese translation in [docs/design.ja.md](docs/design.ja.md); both ship inside the plugin folder. The skill-level text of this repository is in Japanese; this README is English only.

## Install

```
/plugin marketplace add raiki61/claude-plugins
/plugin install rent-or-buy@raiki61
```

Claude Code puts the `bin/` of an enabled plugin on the PATH of its Bash tool. Python 3.11+ (standard library only) is required; the launcher picks the first of `python3`, `python`, the versioned names `python3.20` down to `python3.11`, and `py -3` that is 3.11 or later. If Python is installed but not found, add the folder it was installed in to PATH.

## Commands

All commands read a JSON object from standard input (empty input means `{}`) and print one JSON object. Exit code: 0 decided, 2 bad input, 3 unknown model, 4 unreadable transcript (`snapshot` failures and outcomes that cannot be written exit 1). On a non-zero exit the output is `{"error": "<key>", "why": "..."}`.

- `rent-or-buy decide`: the core, with `rent`, `buy`, `spent`, `certain` and the optional keys of section 3.1 of the design. Optional keys: `miss` (share of rentals that fail to avoid the buy), `hazard` (probability the ending event comes in the next interval; renting continues only while it exceeds the cost ratio `rent / ((1 - miss) * buy)`, which is the "ratio" in the `hazard_above_ratio` and `hazard_below_ratio` reasons), `deferred`/`defer_limit` (postponements so far / allowed), `forced` (the caller's hard limit was reached), `ask` (ask the other side, meaning the agent or person the buy would interrupt, before buying), `answer` (its reply: `{"go": true, "prep": {...}}` or `{"go": false, "why": "..."}`), `policy` (name of the stopping rule, default `fixed`). Only `hazard` may be `null`; a malformed `answer` is an input error. `forced` always gives `buy`. Output: `action` (`rent` or `buy`), `reason` (short code for machines: `within_buy_cost`, `reached_buy_cost`, `hazard_above_ratio`, `hazard_below_ratio`, `no_hazard`, `forced`, `defer_limit_reached`, `consult_go`, `consult_deferred`, `consult_unreadable`, `unknown_policy_fallback`), `why` (the reason in English, for people), `consult` (true when the caller should ask the other side and call again with `answer`), `prep` (preparation info from the reply, for example the compact focus), `policy` (rule used).
- `rent-or-buy keepalive [--transcript FILE]`: needs `model`, `lifetime` (cache lifetime in seconds: 300 or 3600), `context_tokens`, `spent`, `certain`. With a transcript, `model`, `context_tokens` and `last_request_at` are filled from it (standard input wins). Optional `turn_end_at` (ISO 8601 with a time zone) is only echoed in the output for the decision log. `last_request_at` must carry a time zone. With `--transcript`, exit 4 when `last_request_at` can be found neither in the transcript nor on standard input. Adds `next_at` (when to send the next request) to the output.
- `rent-or-buy compact [--transcript FILE]`: needs `model`, `lifetime`, `context_tokens`, `spent`. With a transcript, `model`, `context_tokens`, `after_write_tokens` and `after_read_tokens` (the tokens the first request after the previous compact wrote to and read from the cache; their sum is the context after a compact) are filled from it, and `lifetime` must still come from standard input (exit 4 when the transcript and standard input together still lack `model` or `context_tokens`, for example right after a compact before any response; nothing is guessed). If `spent` is not on standard input, it is computed in dollars: for each response since the last compact, the tokens by which its context exceeds the post-compact size, times the cache read price per token, summed over those responses (a `spent` on standard input wins). The consult cost (what asking the session before compacting adds) is `consult_cost` (an amount) plus `consult_output_tokens` (output tokens the question adds) priced at the output rate and divided by `1 - consult_miss` (`consult_miss`, the share of asks that return no focus, defaults to 0; a value of 1 or more, a negative value or a boolean is an input error, exit 2); the output carries the total as `consult_cost`, and also the `spent` and `context_tokens` it used.
- `rent-or-buy prices MODEL`: the normalized model name, the unit prices used and where they came from.
- `rent-or-buy snapshot`: rebuild the bundled price snapshot from LiteLLM's main branch (run by the maintainer; needs the network).
- `rent-or-buy outcome`: link a result to an earlier decision. Pass `key` (a string of 1 to 200 characters, kept only in the decision log) to `keepalive` or `compact`; later send `{"key", "paid", "alternative", "detail"}` (or `{"outcomes": [...]}`): what the chosen action actually cost, the estimate for the action not taken (`null` if unknown), and your own object. A key that already has an outcome is skipped; if any item is malformed, nothing is written. Output `{"recorded", "duplicates"}`.
- `rent-or-buy records [--since T] [--until T]`: print decision-log rows (the rotated file first) with `since <= ts < until` as JSON Lines. `T` is an ISO 8601 date and time (`2026-10-30T09:00:00+09:00`, `2026-10-30T00:00Z`, `2026-10-30`; a value without an offset is read as UTC), compared as an instant, not as text; a value that does not parse exits 2 with `invalid_input`.

The input key `prices` overrides unit prices for one call (`{"claude-opus-5-5": {"input_cost_per_token": 4e-6}}`, LiteLLM field names). It is accepted by `keepalive` and `compact` only. Their outputs also carry `rent`, `buy`, `prices` (`snapshot`, `latest` or `override`, with its origin; `latest_skipped: "stale"` appears when a cached latest table was ignored) and `version`. Error outputs are `{"error", "why"}` with an English `why`; failures of `decide`, `keepalive` and `compact` are also appended to the decision log together with the input, so unknown model names can be collected.

## Layout

- `rent_or_buy/`: the algorithm. Knows nothing about Claude. Public names: `decide`, `InputError`, `register` (add a stopping rule by name), `append_record` (append one line to the decision log), `read_records` (read rows back by time), `check_outcome` (check an outcome row), `check_key` (check the key that links a decision to its outcome).
- `prompt_cache/`: the fit to Claude's prompt cache: prices, model-name normalization, transcript reader, translation from session facts to the core's input.
- `bin/rent-or-buy`: the command. Nothing outside the plugin imports the two modules; `tests/test_boundary.py` checks four rules: the algorithm imports only the standard library and itself; the cache layer uses only the algorithm's public names; nothing outside the plugin imports either module; the algorithm contains no Claude-specific words.

## Environment

- `RENT_OR_BUY_OFFLINE=1`: never fetch the latest prices.
- `RENT_OR_BUY_PRICES`: path of a JSON file of price overrides (same shape as the `prices` key).
- `RENT_OR_BUY_MODEL_ALIASES`: extra model-name table, `name=model,name=model` or a JSON object.
- `RENT_OR_BUY_RECORD`: where to append the decision log (JSON Lines, rotated at 10 MB); `off` disables it. Default `<cache dir>/decisions.jsonl`.
- `RENT_OR_BUY_CACHE_DIR`: cache directory, default `~/.cache/rent-or-buy` (holds `latest.json`, fetched at most once a day, and the decision log).

## Prices

Unit prices come from a bundled copy of LiteLLM's price table (`prompt_cache/snapshot.json`, with the commit and date), refreshed from LiteLLM at most once a day (5 seconds in total for the fetch) into the cache directory (ignored when older than the snapshot or than 7 days), then your override file, then the per-call `prices`. Model names are normalized (cloud prefixes, `[1m]` (the 1M-context suffix), dates and versions removed) and looked up exactly; there is no fuzzy matching, so an unknown name fails with exit code 3 instead of using another model's price.

## Measured results (snapshot of 2026-11-04)

These figures are a snapshot taken on 2026-11-04 from one owner's sessions; they are not updated automatically. works-dispatch (the plugin in this repository that runs one Claude Code session per task) uses this plugin for both decisions. Its `--rent-effect` command (removed on 2026-12-29) counted the same session transcripts twice: as they happened, and as estimated without this plugin (no keepalive, no question before a compact, compacts only where works-dispatch compacted before this plugin). A saving is the second minus the first, so a positive number means the plugin made it cheaper. The "without" side is an estimate, so every figure below is a low-high range: some facts are not in the transcripts (for example the context size at which Claude Code compacts by itself, or how often an expired cache was still readable).

Period: 2026-10-28 12:30 UTC to the run on 2026-11-04, counted with works-dispatch 0.156.0.

- Total: +$68.78 to +$276.82.
- keepalive: +$94.58 to +$98.75.
- compact: -$14.81 to +$189.05.

The total is not keepalive plus compact: it also subtracts what later requests paid to keep reading the tokens that keepalive and question turns added to the context.

The compact low end below zero came only from a question that works-dispatch asked the session at the end of turns (what to keep in a compact summary). works-dispatch 0.148.0 removed that question; it reached the machines at 2026-10-31 19:00 UTC. Counted separately before and after that time (the two do not add up to the whole period, because the low and high ends are recomputed for each period):

- Before: compact -$20.72 to +$133.36; the question cost $31.72 (605 requests in 3.3 days).
- After: compact +$9.39 to +$56.77; the question cost $2.03 (52 requests in 3.2 days). This period is short (115 sessions), so it is not yet a stable figure.

keepalive long waits: on waits over 12 hours, the keepalive requests cost $0.34 and avoided no cache rewrite, a small loss (it was $0.39 in the previous measurement, 2026-10-24 to 10-28). Waits of 1 to 12 hours stay a gain: keepalive requests cost $2.69 and avoided $17.75 to $18.44 of cache rewrites.

All amounts are API list-price equivalents (the unit prices of `rent-or-buy prices`). The owner of these sessions is on a fixed-price plan, so read them as a gauge of how much usage was saved, not as money paid.

The counting command was removed from works-dispatch on 2026-12-29, after it had answered its question. To reproduce the figures, run it from the commit [8dc6adf91](https://github.com/raiki61/claude-plugins/tree/8dc6adf91838/works-dispatch): `python3 dispatch/dispatch.py --rent-effect --since <start> --until <end>` in the works-dispatch folder. It counts the transcripts on your own machine, so your numbers will differ. How it counts is in [works-dispatch/docs/rent-effect.md](https://github.com/raiki61/claude-plugins/blob/8dc6adf91838/works-dispatch/docs/rent-effect.md) (Japanese, same commit). The full figures, including the earlier period, are in the improvement ledger, [docs/reform/ledger.md](https://github.com/raiki61/claude-plugins/blob/main/docs/reform/ledger.md) (Japanese).
