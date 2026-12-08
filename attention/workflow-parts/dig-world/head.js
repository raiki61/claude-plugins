
// Design: attention/docs/small-workflows-design.md, section 3 (cited as "3.N"). The prompts below are AI-only text, in
// English. They rewrite works-factory's workflows/world/prompts/world-classes.md and parts/world-judge.md, and embed
// workflows/.shared/prompts/query-rule.md and rejected.md word for word (the copies and their sha256 are in
// attention/steps/world/COPIED_FROM; tests/dig-world-dry.mjs checks the embedded text against the copies). The
// viewpoints of the leak check and the comparer, and the layer rules, are generated from attention/prompts/world/*.md
// into the block between "// ==== world prompts ====" and its end marker (attention/scripts/gen-prompts.mjs).

let A = args ?? {}
if (typeof A === 'string') { try { A = JSON.parse(A) ?? {} } catch { A = {} } }
// Section 7: only the skills listed here put their name in args.caller (meta cannot keep a model from starting it), so a
// start without it stops here, before any agent: a guard against a start by mistake, not a lock against one on purpose.
const CALLERS = ['attention:check-world']
if (!CALLERS.includes(A.caller)) {
  return { stopped: 'caller', message: 'Not started by /attention:check-world, so no agent was started. Type /attention:check-world to run it.' }
}

