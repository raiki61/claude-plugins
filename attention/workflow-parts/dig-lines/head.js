
// Design: attention/docs/small-workflows-design.md, sections 2.3 (lines and purpose) and 3.2. The viewpoints are
// attention/prompts/lines/*.md (compiled into the block below by attention/scripts/gen-prompts.mjs). They ask only for
// what the world dig takes: the purpose sentence, the means, and the mechanisms with their premises.
// steps-prep.py --save lines writes the result as a record (purpose.purpose, purpose.means, structure.mechanisms), and
// steps-prep.py --next world reads it.

let A = args ?? {}
if (typeof A === 'string') { try { A = JSON.parse(A) ?? {} } catch { A = {} } }
// Section 7: only the skills listed here put their name in args.caller (the same guard as dig-world.js)
const CALLERS = ['attention:check-world']
if (!CALLERS.includes(A.caller)) {
  return { stopped: 'caller', message: 'Not started by /attention:check-world, so no agent was started. Type /attention:check-world to run it.' }
}

