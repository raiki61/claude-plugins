
// Design: attention/docs/my-turn-workflow-design.md (sections are cited as "section N") and the 17 stages of
// attention/docs/my-turn-dig-redesign.md (cited as "stage N").
// Tags like [s11.6] name the sentence of steps 6-15 of commands/my-turn.md at the map's source commit that the text next to them carries
// over; tests/my-turn-dig-map.json lists every sentence and where it went.
// The script cannot read files or modules (Workflow "Behavior and limits"), so every prompt, schema and default
// limit is in the one script attention/workflows/my-turn-dig.js, which attention/scripts/gen-prompts.mjs puts together
// from the parts in attention/workflow-parts/my-turn-dig/ (meta, head, setup, checks, tree, dig, refute, in that order:
// a part uses the names of the parts before it) and the prompt block (the viewpoints) it generates from
// attention/prompts/*.md. The data layouts (stage frame, PR file list, Quotes command text, W10 claims) are written
// next to the code that fills them.
// Date.now() and Math.random() are not available; the record time comes in args.now.
// The script returns the record and writes no file: the conversation, or my-turn-headless.py, writes it (section 3).

// ---- text helper: the first non-blank line, for the one-line items the prompt functions take ----
const line1 = s => String(s ?? '').split('\n').map(x => x.trim()).find(Boolean) ?? ''

// Third-party text: W10_PROMPT and W6_SHARED below, and combineVotes in the Refute part, carry text and code copied
// and changed from itervox bug-hunt.js (Apache-2.0):
// https://github.com/vnovick/itervox/blob/d4f5e2e2daa6abb230fd5646e642151847b19f45/.claude/workflows/bug-hunt.js
// The license text is in attention/licenses/itervox-LICENSE; what was copied and what changed is in the front matter
// of attention/prompts/W10_PROMPT.md and W6_SHARED.md, and in the comment above combineVotes.
