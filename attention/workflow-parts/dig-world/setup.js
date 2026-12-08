const blank = v => v === undefined || v === null || (typeof v === 'string' && !v.trim())
// the sum steps-prep.py puts in args: FNV over the sorted-key JSON with every character above U+007F as \uXXXX
// (Python's json.dumps(sort_keys=True, ensure_ascii=True, separators=(',', ':')))
const canon = v => Array.isArray(v) ? `[${v.map(canon).join(',')}]`
  : (v && typeof v === 'object') ? `{${Object.keys(v).sort().map(k => `${canon(k)}:${canon(v[k])}`).join(',')}}`
  : JSON.stringify(v ?? null).replace(/[\u0080-\uffff]/g, ch => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`)
const SUM_KEYS = ['lines', 'purpose', 'means', 'deps', 'deps_note', 'lang', 'own_names']
const sumOf = a => fnv(canon(Object.fromEntries(SUM_KEYS.map(k => [k, a[k] ?? null]))))

// identifiers of the request lines (a port of works-factory's excerpts.banned_tokens and text_problems; the dry test
// runs the Python copy on the same input): a word with _ . / - or a digit, or a lower letter followed by an upper one,
// 3 characters or more with a letter; for a word with /, its shaped parts and its last part; and `ticked` text
const WORD = /[A-Za-z0-9_.][A-Za-z0-9_./-]*/g
const TICKED = /`([^`\n]{2,})`/g
const shaped = t => t.length >= 3 && /[A-Za-z]/.test(t) && (/[_./\-0-9]/.test(t) || /[a-z][A-Z]/.test(t))
const tokensOf = text => {
  const out = new Set()
  for (const raw of String(text).match(WORD) ?? []) {
    const tok = raw.replace(/[.\-/]+$/, '').split(':')[0]
    if (shaped(tok)) out.add(tok)
    if (tok.includes('/')) {
      const parts = tok.split('/').filter(Boolean)
      for (const p of parts) if (shaped(p)) out.add(p)
      if (parts.length && parts[parts.length - 1].length >= 3) out.add(parts[parts.length - 1])
    }
  }
  return out
}
const bannedTokens = lines => {
  const out = new Set()
  for (const f of Array.isArray(lines) ? lines : []) {
    if (!f || typeof f !== 'object') continue
    for (const v of Object.values(f)) {
      if (typeof v !== 'string') continue
      for (const t of tokensOf(v)) out.add(t)
      for (const m of v.matchAll(TICKED)) if (m[1].trim()) out.add(m[1].trim())
    }
  }
  return out
}
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const textProblems = (text, banned) => [...banned].filter(b =>
  new RegExp(`(?<![A-Za-z0-9_])${esc(b)}(?![A-Za-z0-9_])`, 'i').test(typeof text === 'string' ? text : '')).sort()

// ---- args (3.2) ----
const lines = Array.isArray(A.lines) ? A.lines : []
const deps = Array.isArray(A.deps) ? A.deps : []
const means = (Array.isArray(A.means) ? A.means : []).filter(m => typeof m === 'string' && m.trim())
const LANG = str(A.lang) || 'English'
// identifiers of the request lines that the PR's diff or the repository defines (steps-prep.py's own_names). Only these
// count as the target's names: a product or standard named in a request line (PostgreSQL) is not one (3.2, 3.7)
const ownNames = Array.isArray(A.own_names) ? A.own_names : null
const missingArgs = [
  ...(lines.length ? [] : ['lines']),
  ...(lines.every((l, i) => l && l.n === i + 1 && typeof l.text === 'string' && typeof l.where === 'string') ? [] : ['lines[].n is 1..N in order, with text and where']),
  ...(deps.every(d => d && typeof d.name === 'string' && d.name) ? [] : ['deps[].name']),
  ...(ownNames && ownNames.every(t => typeof t === 'string') ? [] : ['own_names (strings)']),
  ...(A.excerptCheck?.runPython && A.excerptCheck?.script ? [] : ['excerptCheck.runPython and excerptCheck.script']),
]
const argsStopped = argsStop(A, missingArgs, () => sumOf(A))
if (argsStopped) return argsStopped

// ---- models (3.9); args.models overrides per stage, args.roles (headless) names a role per stage ----
const MODELS = {
  Restate: { model: 'opus', effort: 'high' },
  Leak: { model: 'sonnet', effort: 'medium' },     // a model other than the restater's (3.3 step 3)
  Search: { model: 'sonnet', effort: 'medium' },
  Recheck: { model: 'haiku', effort: 'medium' },   // copies one command exactly and relays its output (3.6)
  Compare: { model: 'opus', effort: 'high' },
  Generalfallback: { model: 'opus', effort: 'medium' },   // no blind-judge role (the W2fallback of my-turn-dig.js)
}
const M = stage => ({ ...MODELS[stage], ...(A.models?.[stage] ?? {}), ...(A.roles?.[stage] ? { agentType: A.roles[stage] } : {}) })
if (M('Leak').model === M('Restate').model) {
  return { stopped: 'leak model equals restate model', models: { Restate: M('Restate').model, Leak: M('Leak').model } }
}

const LIMITS = { tries: 3, maxQueries: 3, maxExcerpts: 6, minExcerpt: 20, minChallenge: 20 }
const LAYERS = ['architecture', 'contract', 'implementation']
const KINDS = ['dependency', 'product', 'standard']
const VERDICTS = ['same', 'differs', 'none']

// ---- schemas (every field required; required inside properties) ----
const RESTATE = obj({ classes: arr(obj({ n: I, problem: S, activity: S, proposed: S, arisesFrom: I, queries: arr(S), deps: arr(S), depsWhy: S })) })
const LEAK = obj({ items: arr(obj({ n: I, presupposes: B, why: S })) })
const SEARCH = obj({
  excerpts: arr(obj({ id: S, url: S, excerpt: S })),
  rows: arr(obj({ kind: oneOf(KINDS), name: S, version: S, layer: oneOf(LAYERS), practice: S, sources: arr(S),
    applies: S, not_applies: S, found: B, searched: arr(S) })),
})
const RECHECK = obj({ ran: B, checked: I, kept: arr(S), dropped: arr(obj({ id: S, why: S })), garbled: arr(S), over: I, offline: B, error: S })
const GENERAL = obj({ general: S, layer: oneOf(LAYERS), notFound: B })
const COMPARE = obj({ items: arr(obj({ row: S, n: I, verdict: oneOf(VERDICTS), challenge: S, why: S })) })

// ---- counts ----
const counts = { classes: 0, agents: 0, stages: {} }
const stageCount = s => (counts.stages[s] ??= { started: 0, returned: 0, null: 0, models: [] })
const run = async (stage, label, prompt, opts) => {
  const sc = stageCount(stage)
  sc.started++
  if (opts.model && !sc.models.includes(opts.model)) sc.models.push(opts.model)
  counts.agents++
  const r = await agent(prompt, { label, ...opts })
  if (r) sc.returned++
  else sc.null++
  return r ? clean(r) : null
}

// ---- shared prompt parts ----
