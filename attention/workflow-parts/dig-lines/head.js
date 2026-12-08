
// Design: attention/docs/small-workflows-design.md, sections 2.3 (lines and purpose) and 3.2. The viewpoints are
// attention/prompts/lines/*.md (compiled into the block below by attention/scripts/gen-prompts.mjs). They are the
// purpose stage and items 2 and 7 (mechanisms, noParts) of the structure stage (W1) of my-turn-dig.js, cut down to what
// the world dig takes: the purpose sentence, the means, and the mechanisms with their
// premises. steps-prep.py --save lines writes the result in the shape of a my-turn-deep record (purpose.purpose,
// purpose.means, structure.mechanisms), so steps-prep.py --next world reads either one the same way.

let A = args ?? {}
if (typeof A === 'string') { try { A = JSON.parse(A) ?? {} } catch { A = {} } }
// Section 7: only the skills listed here put their name in args.caller (the same guard as dig-world.js)
const CALLERS = ['attention:check-world']
if (!CALLERS.includes(A.caller)) {
  return { stopped: 'caller', message: 'Not started by /attention:check-world, so no agent was started. Type /attention:check-world to run it.' }
}

