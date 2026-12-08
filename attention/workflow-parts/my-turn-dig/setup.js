
let A = args ?? {}
if (typeof A === 'string') { try { A = JSON.parse(A) ?? {} } catch { A = {} } }
// Only /attention:my-turn-deep (its step 8, and my-turn-headless.py for --headless) puts this value in args.caller.
// meta has no field that keeps the model from starting a workflow on its own, so a start without it stops here,
// before any agent and before any other check, and says why in one line (ask 839571). This stops a model that starts
// the workflow on its own by mistake; it is not a lock, and a start that copies the value on purpose passes.
const CALLER = 'attention:my-turn-deep'
if (A.caller !== CALLER) {
  return { stopped: 'caller', message: 'Not started by /attention:my-turn-deep, so no agent was started. Type /attention:my-turn-deep to run it.' }
}
const P = A.prep ?? {}
const F = A.files ?? {}
const LIMITS = { nodes: 80, fixes: 15, extraSmells: 3, quoteBatch: 120, ...(A.limits ?? {}) }
const RECORD_VERSION = 3   // 3: the purpose block, the ledger with routes, worth and findingKind on nodes (stage 16)

const missingArgs = ['pr', 'workdir', 'stance'].filter(k => A[k] === undefined || A[k] === null || A[k] === '')
  .concat(['diff', 'base', 'head'].filter(k => !P[k]).map(k => `prep.${k}`))
  .concat(['thread', 'justifications'].filter(k => !F[k]).map(k => `files.${k}`))
if (missingArgs.length) return { stopped: 'args', missing: missingArgs }

// ---- section 9: models and effort per stage; args.models overrides per stage ----
const MODELS = {
  Purpose: { model: 'opus', effort: 'medium' }, Lines: { model: 'opus', effort: 'medium' },
  Redig: { model: 'sonnet', effort: 'high' },
  W1: { model: 'opus', effort: 'medium' }, W3: { model: 'opus', effort: 'medium' },
  W8: { model: 'opus', effort: 'medium' },
  W4: { model: 'sonnet', effort: 'high' }, W6: { model: 'sonnet', effort: 'high' },
  W7: { model: 'sonnet', effort: 'high' }, W9: { model: 'opus', effort: 'medium' },
  W10answers: { model: 'opus', effort: 'medium' }, W10fixes: { model: 'sonnet', effort: 'high' },
  Remove: { model: 'opus', effort: 'medium' },       // the last look over the whole PR; nothing after it refutes it (section 9)
  Quotes: { model: 'haiku', effort: 'high' },         // copies one command exactly and its output (section 3)
  W2fallback: { model: 'opus', effort: 'medium' },   // no blind-judge role, or the headless roles.W2 (section 2)
}
const M = stage => ({ ...MODELS[stage], ...(A.models?.[stage] ?? {}),
  ...(A.roles?.[stage] ? { agentType: A.roles[stage] } : {}) })   // headless: session-only --agents roles (section 2)
if (['W6', 'W4', 'Redig'].some(s => M('W10answers').model === M(s).model) || M('W10fixes').model === M('W9').model) {
  return { stopped: 'refuter model equals writer model', models: { W4: M('W4').model, W6: M('W6').model, Redig: M('Redig').model,
    W9: M('W9').model, W10answers: M('W10answers').model, W10fixes: M('W10fixes').model } }
}

// ---- small pure helpers ----
// clean (attention/prompts/helpers.js) strips control characters and the invisible characters that reorder text from
// every string an agent returns, before it is pasted into another prompt or returned to the conversation (section 3).
const blank = v => v === undefined || v === null || (typeof v === 'string' && !v.trim()) ||
  (Array.isArray(v) && v.length === 0)
const keyOf = q => String(q ?? '').toLowerCase().replace(/\s+/g, ' ').replace(/[\s.?!。？]+$/u, '').trim()
const WEIGHT = { big: 3, medium: 2, small: 1 }
const foldDots = p => {   // posixpath.normpath: fold '.', '..' and '//', keeping exactly two leading slashes (abs_path in scripts/lib/my_turn_git.py)
  const abs = p.startsWith('/'), out = []
  const lead = abs ? (/^\/\/(?!\/)/.test(p) ? '//' : '/') : ''
  for (const seg of p.split('/')) {
    if (!seg || seg === '.') continue
    if (seg === '..' && out.length && out[out.length - 1] !== '..') out.pop()
    else if (!(seg === '..' && abs)) out.push(seg)
  }
  return lead + out.join('/')
}
const WORKDIR = foldDots(String(A.workdir).replace(/\\/g, '/')).replace(/\/+$/, '')
const RECORD_DIR = P.recordDir ? foldDots(String(P.recordDir).replace(/\\/g, '/')).replace(/\/+$/, '') : ''
// slashes, joined to the working tree when relative, '.'/'..' folded (abs_path in scripts/lib/my_turn_git.py)
const absOf = p => {
  const s = String(p ?? '').trim().replace(/\\/g, '/')
  return foldDots(/^(\/|[A-Za-z]:\/)/.test(s) ? s : `${WORKDIR}/${s}`)
}
const norm = p => {
  const s = absOf(p)
  return WORKDIR && s.startsWith(WORKDIR + '/') ? s.slice(WORKDIR.length + 1) : s
}
const BASE7 = String(P.base7 ?? String(P.base).slice(0, 7))
const isUrl = s => /^https?:\/\//.test(String(s ?? '').trim())
// a GitHub issue, PR or search URL: the answer rests on what gh read (is_live_github in scripts/lib/my_turn_prior.py is the same)
const liveGitHub = s => /^https?:\/\/(api\.)?github\.com\/(search|repos\/[^/]+\/[^/]+\/(issues|pulls)|[^/]+\/[^/]+\/(issues|pulls?))([/?#]|$)/i.test(String(s ?? '').trim())
// the file an evidence entry names. <base7>: and a reused node's <old base7>: (any commit prefix, as prep --quotes
// reads it) name the version, not the path; a URL names no file
const pathOf = e => {
  const s = String(e?.path ?? '').trim()
  if (!s || isUrl(s)) return null
  return norm(s.replace(/^[0-9a-f]{7,64}:(?=.)/, ''))
}
const locOf = e => (e.line > 0 ? `${e.path}:${e.line}` : e.path)   // how prompts show one evidence location
// evidence as the schema asks: a path, a 1-based line (0: a web page, or a W4 "none" place with no line) and one line
// of quote, at most 200 characters (a longer quote is cut, so it stays a part of its line)
const fixEvidence = list => (Array.isArray(list) ? list : []).filter(e => e && typeof e === 'object').map(e => ({
  path: String(e.path ?? '').trim(),
  line: Number.isInteger(e.line) && e.line > 0 ? e.line : 0,
  quote: line1(e.quote).slice(0, 200).replace(/[\uD800-\uDBFF]$/, ''),   // never cut a surrogate pair in half
}))
const splitIds = s => String(s ?? '').split(/[\s,]+/).map(x => x.trim()).filter(Boolean)
// ---- schemas (section 3; every field required, nesting one level, required inside properties) ----
const EVIDENCE = arr(obj({ path: S, line: I, quote: S }))
const FINDING_KINDS = ['breakage', 'upkeep', 'self-made', 'removable', 'rule', 'prior-decision', 'privilege', 'test', 'none']
// what every finder adds so the ledger can carry a finding to the report (FINDING_FIELDS, stages 5 and 7)
const FINDING = { findingKind: oneOf(FINDING_KINDS), locations: EVIDENCE, cost: S }
const PURPOSE = obj({ purpose: S, means: arr(S), kind: S, claims: arr(obj({ claim: S, at: S })) })
const STRUCTURE = obj({
  structure: S, standards: arr(S),
  mechanisms: arr(obj({ mechanism: S, premise: S })),
  selfMade: arr(obj({ part: S, files: S, why: S })),
  extraSmells: arr(obj({ question: S, whyNotCovered: S })),
  hiddenChoices: arr(S),
  noParts: B, noPartsReason: S,
})
const GENERAL = obj({ general: S, notFound: B, questionStands: B, whyQuestion: S,
  design: arr(obj({ id: S, element: S, adds: S, removes: S })) })
const COMPARE = obj({
  comparable: B, whyNotComparable: S,
  diffs: arr(obj({ diff: S, decision: oneOf(['align', 'may-differ']), basis: S, ifThreeMore: S, from: oneOf(['structure', 'design', 'means']) })),
})
const SMELL = obj({ verdict: oneOf(['smell', 'none', 'unverified']), answer: S, evidence: EVIDENCE, ...FINDING })
const NODE = obj({
  answer: S,
  files: arr(S),
  urls: arr(S),
  evidence: EVIDENCE,
  parts: arr(S),
  premises: arr(S),
  status: oneOf(['leaf', 'split', 'unverified', 'undecided']),
  children: arr(obj({ question: S, howParentChanges: S, weight: oneOf(['big', 'medium', 'small']), where: S })),
  worth: oneOf(['fix', 'fine', 'undecided']), ...FINDING, finePremise: S,   // stage 7
})
const CLUSTERS = obj({
  clusters: arr(obj({ key: S, question: S, members: S })),
  dropped: arr(obj({ id: S, why: S })),
})
const GAPS = obj({ gaps: arr(obj({ question: S, why: S, where: S })), reason: S })
const QUOTES = obj({ ran: B, checked: I, missing: arr(obj({ id: S, why: S })), garbled: arr(S), error: S })
const FIXES = obj({
  fixes: arr(obj({ fix: S, rung: oneOf(['remove', 'type', 'tool', 'self-made']), worldSolution: S, items: S })),
  groups: arr(obj({ kind: oneOf(['one-fix', 'conflict']), members: S, why: S })),
  searched: S,
  outside: arr(obj({ item: S, canRide: S })),
})
const VERDICT = obj({ verdict: oneOf(['stands', 'falls', 'unverifiable']), reason: S, evidence: EVIDENCE })
// the second refuter of a finding or a smell answer also returns the concrete scenario it traced, or for a finding of a
// kind other than breakage the cost it counted (stage 12)
const TRACE = obj({ verdict: oneOf(['stands', 'falls', 'unverifiable']), problem: B, scenario: S, cost: S, reason: S, evidence: EVIDENCE })
// stage 15: a group's refuter judges every member
const GROUP_VERDICT = obj({ verdict: oneOf(['stands', 'falls', 'unverifiable']), reason: S, evidence: EVIDENCE,
  members: arr(obj({ id: S, verdict: oneOf(['accept', 'falls', 'partly']), reason: S })) })
// stage 13: one entry per ledger id
const LINES = obj({ items: arr(obj({ id: S, label: S, level: oneOf(['design', 'detail', 'taste']),
  route: oneOf(['draft', 'report', 'fold', 'drop']), into: S, why: S, rule: S })) })
// the last stage: what could go as a whole, the findings that patch a symptom, and the growth if every finding is fixed
const REMOVAL = obj({
  removable: arr(obj({ what: S, kind: oneOf(['file', 'mechanism', 'flag', 'test', 'comment', 'document', 'other']), at: S, why: S, lines: I, moots: S })),
  patches: arr(obj({ id: S, why: S, cause: S })),
  growthDirection: oneOf(['grows', 'shrinks', 'flat']), growthLines: I, growthMechanisms: I, growthWhy: S,
})

