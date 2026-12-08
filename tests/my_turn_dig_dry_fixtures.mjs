// my-turn-dig-dry.mjs と、その部品（tests/my_turn_dig_dry_*.mjs）が共有する部品: 偽物の agent() などで台本を回す run・既定の答えを返す responder・
// 期待を台本と md の 1 か所の定義から引く助け。fails は 1 本の配列で、入口（my-turn-dig-dry.mjs）が読む。
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const SCRIPT = path.join(ROOT, 'attention/workflows/my-turn-dig.js')
// Windows の clone（core.autocrlf=true）では script が CRLF で出る。行で読む検査（allot の取り出し・prompts の区画）が
// LF を前提にするので、読んだ時に LF へそろえる（run 44027416895 の windows の赤: 「allot: script に allot が無い」）
export const SRC = fs.readFileSync(SCRIPT, 'utf8').replace(/\r\n/g, '\n')
export const BODY = SRC.replace(/^export const meta\s*=/m, 'const meta =')
const AsyncFunction = (async () => {}).constructor
export const fails = []
export const check = (ok, what) => { if (!ok) fails.push(what) }

// ---- 偽物 ----
export function schemaProblems(schema, where = 'schema') {
  const out = []
  if (!schema || typeof schema !== 'object') return out
  if (schema.type === 'object') {
    const props = schema.properties ?? {}
    for (const r of schema.required ?? []) if (!(r in props)) out.push(`${where}: required の ${r} が properties に無い`)
    for (const [k, v] of Object.entries(props)) out.push(...schemaProblems(v, `${where}.${k}`))
  }
  if (schema.type === 'array') out.push(...schemaProblems(schema.items, `${where}[]`))
  return out
}
export async function run(args, respond) {
  const calls = [], logs = []
  const agent = async (prompt, opts = {}) => {
    const call = { prompt, opts, label: opts.label ?? '' }
    calls.push(call)
    const bad = schemaProblems(opts.schema)
    if (bad.length) throw new Error(bad.join('; '))
    return respond(call, calls)
  }
  const parallel = thunks => Promise.all(thunks.map(t => Promise.resolve().then(t).catch(() => null)))
  const pipeline = async (items, ...stages) => Promise.all(items.map(async (it, i) => {
    let v = it
    try { for (const s of stages) v = await s(v, it, i) } catch { return null }
    return v
  }))
  const fn = new AsyncFunction('agent', 'parallel', 'pipeline', 'phase', 'log', 'args', 'budget', 'workflow', BODY)
  const out = await fn(agent, parallel, pipeline, () => {}, m => logs.push(String(m)), args, { total: null, spent: () => 0, remaining: () => Infinity },
    async () => { throw new Error('workflow() is not used') })
  return { out, calls, logs }
}

export const HEAD = 'h'.repeat(40)
export const baseArgs = (extra = {}) => ({
  caller: 'attention:my-turn-deep',
  pr: 7, repo: 'o/r', workdir: '/w', stance: 'reviewer', now: '2026-11-17T00:00:00Z',
  prep: { base: 'b'.repeat(40), head: HEAD, base7: 'bbbbbbb', diff: '/rd/bbbbbbb..hhhhhhh.diff', recordDir: '/rd',
    commits: ['c'.repeat(40)], changed: ['a.py', 'CLAUDE.md'], excluded: [], claudeMdChanged: true,
    rules: [{ path: 'CLAUDE.md', show: 'git show bbbbbbb:CLAUDE.md' }], fingerprints: {},
    quoteCheck: { runPython: '/p/run-python.sh', prep: '/p/my-turn-prep.py' } },
  files: { record: '/rd/7.json', thread: '/rd/7-thread.md', justifications: '/rd/7-just.md' },
  blindJudge: 'convergence-loops:blind-judge',
  ...extra,
})
export const ROLE_KEYS = ['Purpose', 'W1', 'W2', 'W3', 'W4', 'W6', 'Redig', 'W7', 'W8', 'Lines', 'W9', 'W10answers', 'W10fixes', 'Remove', 'Quotes']
export const ROLES = Object.fromEntries(ROLE_KEYS.map(k => [k, `my-turn-${k}`]))

export const nodeId = p => (p.match(/## Your node (N\d+)/) ?? [])[1]
export const nodeQ = p => p.split('hand to children only questions whose answer would change yours):\n')[1] ?? ''
// a leaf says "fix" a breakage at its own line (a.py:<node number>), so findings of different leaves do not fold
export const leaf = (id, extra = {}) => ({ answer: `ANSWER-${id}`, files: ['a.py'], urls: [],
  evidence: [{ path: 'a.py', line: 1, quote: 'x' }], parts: [], premises: [`PREMISE-${id}`], status: 'leaf', children: [],
  worth: 'fix', findingKind: 'breakage', locations: [{ path: 'a.py', line: Number(String(id).slice(1)) || 1, quote: 'x' }], cost: '', finePremise: '',
  ...extra })
export const child = (q, weight = 'big') => ({ question: q, howParentChanges: 'flips it', weight, where: 'a.py' })
export const split = (id, qs, weight) => leaf(id, { status: 'split', evidence: [], children: qs.map(q => child(q, weight)) })
export const byText = items => ({ clusters: Object.values(items.reduce((m, [id, q]) => { (m[q] ??= { key: q, question: q, ids: [] }).ids.push(id); return m }, {}))
  .map(c => ({ key: c.key, question: c.question, members: c.ids.join(', ') })), dropped: [] })
export const w7Items = p => [...p.matchAll(/^- (q\d+): (.*?) \| /gm)].map(m => [m[1], m[2]])
export const idOf = (items, text) => items.find(([, t]) => t === text)?.[0]

// ---- 期待する値は script と md の 1 か所の定義から引く（試験に値や言い回しを写さない） ----
// script の `const <名> =` の行と、それに続く字下げの行（と閉じの行）
export const defText = (src, name) => {
  const ls = src.split('\n')
  const i = ls.findIndex(l => l.startsWith(`const ${name} =`))
  if (i < 0) return null
  const out = [ls[i]]
  for (let j = i + 1; j < ls.length && /^(\s|\}|\])/.test(ls[j]); j++) out.push(ls[j])
  return out.join('\n')
}
export const defOf = name => new Function(`${defText(SRC, name)}\nreturn ${name}`)()
export const MODELS = defOf('MODELS')          // 段ごとのモデルの表
export const LENSES = defOf('LENSES')          // 写した観点の文
export const LENS_TABLE = defOf('LENS_TABLE')  // 段ごとに読ませる観点の名
// 段の文に、表の観点の文が全部載る（'#core' の付く名は見ない。空の表は偽にして、何も見ずに通るのを防ぐ）
export const hasLenses = (prompt, names) => names.length > 0 && names.every(n => !n.includes('#') && typeof LENSES[n] === 'string' && prompt.includes(LENSES[n]))
// attention/prompts/<名>.md の行と、その {{#if <条件>}} の区画（then か else）の行
export const mdLines = name => fs.readFileSync(path.join(ROOT, 'attention/prompts', `${name}.md`), 'utf8').replace(/\r\n/g, '\n').split('\n')
export const mdBranch = (lines, cond, part = 'then') => {
  const i = lines.findIndex(l => l.trim() === `{{#if ${cond}}}`)
  if (i < 0) return []
  const out = { then: [], else: [] }
  let side = 'then', depth = 0
  for (const l of lines.slice(i + 1)) {
    const t = l.trim()
    if (t.startsWith('{{#if ')) depth++
    else if (t === '{{/if}}') { if (depth === 0) break; depth-- }
    else if (t === '{{else}}' && depth === 0) { side = 'else'; continue }
    out[side].push(l)
  }
  return out[part]
}
// 区画の行を差し込み（{{…}}）で切った字の並び（10 字以上）。段の文はこれを全部含む
export const mdPieces = lines => lines.flatMap(l => l.split(/\{\{[^}]*\}\}/)).map(s => s.trim()).filter(s => s.length >= 10)
export const hasPieces = (prompt, pieces) => pieces.length > 0 && pieces.every(s => prompt.includes(s))
export const CLAUDE_MD_NOTE = mdPieces(mdBranch(mdLines('RULES'), 'claudeMdChanged != null'))   // PR が CLAUDE.md を変えたときの書き足し
// the command line of a quote-check prompt, and its words: the header, then <id>:<base64 of [id, path, line, quote, sum]>
export const quoteLine = p => p.split('\n').find(l => l.startsWith('bash ') && l.includes(' --quotes --b64 ')) ?? ''
export const unb64 = w => Buffer.from(w, 'base64').toString('utf8')
export const quoteItems = p => quoteLine(p).split(' ').filter(w => /^Q\d+:/.test(w)).map(w => {
  const [id, b] = w.split(':'), item = JSON.parse(unb64(b))
  if (item[0] !== id) throw new Error(`the word's id ${id} is not its line's ${item[0]}`)
  return item
})
export const quotesOk = call => ({ ran: true, checked: quoteItems(call.prompt).length, missing: [], garbled: [], error: '' })

// 既定の答え。over[stage] で替える
export function responder(over = {}) {
  const w8 = { n: 0 }
  return (call, calls) => {
    const { label, prompt } = call
    const stage = label.split(' ')[0]
    if (over[label]) return over[label](call, calls)
    if (over[stage]) return over[stage](call, calls, w8)
    switch (stage) {
      case 'Purpose': return { purpose: 'keep the records consistent', means: ['a hand-made checker in a.py'], kind: 'a kind of system',
        claims: [{ claim: 'no tool does this', at: 'a.py:1' }] }
      case 'W1': return { structure: 'parts A and B', standards: [], mechanisms: [{ mechanism: 'M1', premise: 'P1' }],
        selfMade: [{ part: 'checker', files: 'a.py', why: 'hand list' }], extraSmells: [], hiddenChoices: ['Where is the truth?'],
        noParts: false, noPartsReason: '' }
      case 'W2': return { general: 'GENERAL', notFound: false, questionStands: true, whyQuestion: 'it needs a store',
        design: [{ id: 'D1', element: 'one store', adds: 'a store', removes: 'the checker' }] }
      case 'W3': return { comparable: true, whyNotComparable: '', diffs: [{ diff: 'D', decision: 'align', basis: 'industry', ifThreeMore: '', from: 'structure' }] }
      case 'W4': return { verdict: label === 'W4 smell 1' ? 'smell' : 'none', answer: 'A', evidence: [{ path: 'a.py', line: 2, quote: label === 'W4 smell 1' ? 'y' : '' }],
        findingKind: label === 'W4 smell 1' ? 'breakage' : 'none', locations: [], cost: '' }
      case 'W6': case 'Redig': return leaf(nodeId(prompt))
      case 'W7': return byText(w7Items(prompt))
      case 'W8': return { gaps: [], reason: 'compared against the structure' }
      case 'Lines': return { items: [...prompt.matchAll(/^- (L\d+) \[/gm)].map(m => ({ id: m[1], label: 'one finding', level: 'design', route: 'report', into: '', why: 'w', rule: '' })) }
      case 'W9': {
        const ids = [...prompt.matchAll(/^- (L\d+) \[/gm)].map(m => m[1])
        return { fixes: [{ fix: 'F', rung: 'remove', worldSolution: 'https://example.org', items: ids.join(',') }], groups: [], searched: 'words', outside: [] }
      }
      case 'W10': return { verdict: 'stands', reason: 'r', evidence: [{ path: 'a.py', line: 1, quote: 'x' }],
        ...(label.endsWith(' trace') ? { problem: true, scenario: 'input a, then wrong b', cost: '' } : {}),
        ...(label.endsWith(' cost') ? { problem: true, scenario: '', cost: 'two files to keep in step' } : {}),
        ...(/^W10 G\d+$/.test(label) ? { members: [] } : {}) }
      case 'Remove': return { removable: [{ what: 'the checker', kind: 'file', at: 'a.py:1', why: 'D1 one store makes it unnecessary', lines: 10,
        moots: [...prompt.matchAll(/^- (L\d+) \[/gm)].map(m => m[1]).slice(0, 1).concat('L999').join(',') }],
        patches: [], growthDirection: 'grows', growthLines: 5, growthMechanisms: 1, growthWhy: 'L1 adds a check' }
      case 'Quotes': return quotesOk(call)
    }
    throw new Error(`unknown label ${label}`)
  }
}
export const of = (calls, stage) => calls.filter(c => c.label.split(' ')[0] === stage)
// the ledger item a node went into (stage 11), and whether its first refuter was asked (stage 12)
export const itemOf = (out, id) => out.ledger?.find(it => it.from.includes(id))
export const refuted = (calls, out, id) => { const it = itemOf(out, id); return !!it && calls.some(c => c.label === `W10 ${it.id}`) }

// 段 1 以降で使う、ルートの問いの印（区分 1・2 のルートの問いの頭）
export const isRootQ = q => q.startsWith('[s11.2]') || q.startsWith("The PR's structure differs")
