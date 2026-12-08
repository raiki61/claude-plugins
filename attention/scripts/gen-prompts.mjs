// Generator: attention/prompts/<NAME>.md -> the prompts block of attention/workflows/my-turn-dig.js, and
// attention/prompts/world/<NAME>.md -> the prompts block of attention/workflows/dig-world.js, and
// attention/prompts/lines/<NAME>.md -> the prompts block of attention/workflows/dig-lines.js (TARGETS below), and
// attention/prompts/helpers.js -> the shared helpers block of dig-world.js and dig-lines.js (the names in TARGETS).
// A Workflow script cannot read files at run time (https://code.claude.com/docs/en/workflows "No direct filesystem
// or shell access from the workflow itself"), so the prompt files are compiled into the script here, at build time.
//
//   node attention/scripts/gen-prompts.mjs           rewrite each target's block, between its start and end markers
//   node attention/scripts/gen-prompts.mjs --check   exit 1 when a committed block differs from what the files make
//   node attention/scripts/gen-prompts.mjs --upstream <works-factory clone> [--ref <ref>]
//                                                    read-only: show what changed upstream, since the pinned commit, in the copied perspectives
//
// File format: see attention/prompts/README.md. In short:
//   front matter   vars:  <name>: text | list | flag, with "?" after text or list when null is allowed
//                  form: list   (optional) the body is "- " lines and the constant is an array of strings
//   body           {{x}}  {{x|join:", "|or:"none"}}  {{x|bullets}}  {{#if x}}...{{else}}...{{/if}}  {{#if x != null}}
//                  A line holding only {{#if ...}}, {{else}} or {{/if}} disappears together with its newline.
// <NAME>.ja.md is the Japanese translation for the owner; its source_sha256 is the sha256 of <NAME>.md (LF line ends).
// tests/my-turn-dig-dry.mjs (case prompts) runs check() below, tests/dig-world-dry.mjs (case texts) runs
// check('dig-world') and tests/dig-lines-dry.mjs (case texts) runs check('dig-lines'), so a stale block or translation
// fails the land gate.
import fs from 'node:fs'
import path from 'node:path'
import crypto from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { spawnSync } from 'node:child_process'

const HERE = path.dirname(fileURLToPath(import.meta.url))
export const PROMPTS_DIR = path.resolve(HERE, '../prompts')
export const SCRIPT = path.resolve(HERE, '../workflows/my-turn-dig.js')
export const START = '// ==== prompts (section 3) ===='
export const END = '// ==== end of prompts ===='
export const PERSPECTIVES_DIR = path.resolve(HERE, '../perspectives')
export const WORLD_DIR = path.resolve(HERE, '../prompts/world')
export const WORLD_SCRIPT = path.resolve(HERE, '../workflows/dig-world.js')
export const WORLD_START = '// ==== world prompts ===='
export const WORLD_END = '// ==== end of world prompts ===='
export const LINES_DIR = path.resolve(HERE, '../prompts/lines')
export const LINES_SCRIPT = path.resolve(HERE, '../workflows/dig-lines.js')
export const LINES_START = '// ==== lines prompts ===='
export const LINES_END = '// ==== end of lines prompts ===='
export const HELPERS_FILE = path.resolve(HERE, '../prompts/helpers.js')
// the shared helpers block: the same text is in the other scripts on purpose and its one source is helpers.js, so the
// block's second line and its end line are jscpd's own marks (jscpd matches only a comment that is the bare mark) that
// make the duplicate check (scripts/code-dirt.py) skip it
export const SHARED_START = '// ==== shared helpers: generated from attention/prompts/helpers.js, do not edit by hand ===='
export const SHARED_END = '// jscpd:ignore-end'

const FILTERS = { join: 1, or: 1, bullets: 0 }   // filter name -> number of arguments
const TYPES = ['text', 'list', 'flag']
const lf = s => s.replace(/\r\n/g, '\n')
export const sha256 = s => crypto.createHash('sha256').update(lf(s)).digest('hex')

// ---- front matter: a small YAML subset (top-level "key: value", and "vars:" with indented "name: type") ----
function parseFile(src, file, problems) {
  const m = lf(src).match(/^---\n([\s\S]*?)\n---\n([\s\S]*)$/)
  if (!m) { problems.push(`${file}: no front matter (the file must start with a --- line and close it with another)`); return null }
  const meta = { vars: {} }
  let inVars = false
  for (const raw of m[1].split('\n')) {
    const line = raw.replace(/(^|\s+)#.*$/, '')
    if (!line.trim()) continue
    if (/^vars:\s*$/.test(line)) { inVars = true; continue }
    const top = line.match(/^(\w+):\s*(.*?)\s*$/)
    if (top) { inVars = false; meta[top[1]] = top[2]; continue }
    const v = line.match(/^\s+(\w+):\s*(\w+)(\?)?\s*$/)
    if (inVars && v && TYPES.includes(v[2]) && !(v[3] && v[2] === 'flag')) { meta.vars[v[1]] = { type: v[2], nullable: !!v[3] }; continue }
    problems.push(`${file}: front matter line not understood: ${raw.trim()}`)
  }
  // the body is the text after the closing ---, minus the file's final newline
  return { meta, body: m[2].replace(/\n$/, '') }
}

// a line that is only {{#if ...}}, {{else}} or {{/if}} disappears with its newline
const stripStandalone = body => body.replace(/^[ \t]*(\{\{\s*(?:#if\b[^}]*|else|\/if)\s*\}\})[ \t]*(\n|$)/gm, '$1')

function tokenize(body, file, problems) {
  const out = []
  const re = /\{\{([^{}]*)\}\}/g
  let last = 0, m
  while ((m = re.exec(body))) {
    if (m.index > last) out.push({ t: 'text', v: body.slice(last, m.index) })
    out.push({ t: 'tag', v: m[1].trim() })
    last = re.lastIndex
  }
  if (last < body.length) out.push({ t: 'text', v: body.slice(last) })
  for (const tk of out) if (tk.t === 'text' && /\{\{|\}\}/.test(tk.v)) problems.push(`${file}: stray braces in the text: ${JSON.stringify(tk.v.slice(0, 40))}`)
  return out
}

// text -> the inside of a JS template literal
const lit = s => s.replace(/\\/g, '\\\\').replace(/`/g, '\\`').replace(/\$\{/g, '\\${')

function compileTemplate(name, meta, body, file, problems) {
  const used = new Set()
  const ref = v => {
    if (!(v in meta.vars)) problems.push(`${file}: {{${v}}} is not declared in vars`)
    used.add(v)
    return `c.${v}`
  }
  // a frame is one literal being built; an {{#if}} opens a frame for its then-part and {{else}} one for its else-part
  const stack = [{ parts: [] }]
  for (const tk of tokenize(stripStandalone(body), file, problems)) {
    const cur = stack[stack.length - 1]
    if (tk.t === 'text') { cur.parts.push(lit(tk.v)); continue }
    let m
    if ((m = tk.v.match(/^#if\s+(\w+)(\s*!=\s*null)?$/))) {
      const v = ref(m[1]), spec = meta.vars[m[1]]
      if (m[2] && spec && !spec.nullable) problems.push(`${file}: {{#if ${m[1]} != null}} on a var that cannot be null`)
      const cond = m[2] ? `${v} !== null` : spec?.type === 'list' ? `${v}.length` : v
      stack.push({ parts: [], cond, open: tk.v }); continue
    }
    if (tk.v === 'else') {
      if (stack.length < 2 || cur.elseOf) { problems.push(`${file}: {{else}} without {{#if}}`); continue }
      stack.pop()
      stack.push({ parts: [], cond: cur.cond, then: cur.parts, elseOf: cur.open }); continue
    }
    if (tk.v === '/if') {
      if (stack.length < 2) { problems.push(`${file}: {{/if}} without {{#if}}`); continue }
      stack.pop()
      const then = cur.elseOf ? cur.then : cur.parts, other = cur.elseOf ? cur.parts : []
      const q = parts => (parts.length ? `\`${parts.join('')}\`` : "''")
      stack[stack.length - 1].parts.push(`\${${cur.cond} ? ${q(then)} : ${q(other)}}`)
      continue
    }
    const parts = tk.v.split('|').map(s => s.trim())
    if (!/^\w+$/.test(parts[0])) { problems.push(`${file}: tag not understood: {{${tk.v}}}`); continue }
    let expr = ref(parts[0])
    const spec = meta.vars[parts[0]]
    if (spec?.type === 'flag') problems.push(`${file}: flag {{${parts[0]}}} can only be used in {{#if}}`)
    let isList = spec?.type === 'list'
    for (const f of parts.slice(1)) {
      const fm = f.match(/^(\w+)(?::("(?:[^"\\]|\\.)*"))?$/)
      if (!fm || !(fm[1] in FILTERS) || (FILTERS[fm[1]] === 1) !== (fm[2] !== undefined)) { problems.push(`${file}: unknown or malformed filter "${f}" in {{${tk.v}}}`); continue }
      if (fm[1] === 'join') { if (!isList) problems.push(`${file}: join on a non-list in {{${tk.v}}}`); expr = `${expr}.join(${fm[2]})`; isList = false }
      if (fm[1] === 'bullets') { if (!isList) problems.push(`${file}: bullets on a non-list in {{${tk.v}}}`); expr = `_bullets(${expr})`; isList = false }
      if (fm[1] === 'or') { if (isList) problems.push(`${file}: or on a list in {{${tk.v}}} (join it first)`); expr = `_or(${expr}, ${fm[2]})` }
    }
    if (isList) problems.push(`${file}: list {{${parts[0]}}} printed without join or bullets`)
    stack[stack.length - 1].parts.push(`\${${expr}}`)
  }
  if (stack.length !== 1) problems.push(`${file}: {{#if}} without {{/if}}`)
  for (const v of Object.keys(meta.vars)) if (!used.has(v)) problems.push(`${file}: var ${v} is declared but never used`)
  const vars = Object.entries(meta.vars).map(([k, s]) => `${k}: '${s.type}${s.nullable ? '?' : ''}'`).join(', ')
  return `const ${name} = c => (_need('${name}', c, { ${vars} }), \`${stack[0].parts.join('')}\`)`
}

function compileList(name, meta, body, file, problems) {
  if (Object.keys(meta.vars).length) problems.push(`${file}: a form: list file takes no vars`)
  const items = body.split('\n').filter(l => l.trim())
  for (const l of items) if (!l.startsWith('- ')) problems.push(`${file}: a form: list line must start with "- ": ${l.slice(0, 40)}`)
  if (/\{\{|\}\}/.test(body)) problems.push(`${file}: a form: list file takes no {{tags}}`)
  return `const ${name} = [\n${items.map(l => `  \`${lit(l.slice(2))}\`,`).join('\n')}\n]`
}

// the helpers every block starts with: the functions of the block call them
const HELPERS = [
  "const _bullets = xs => xs.length ? xs.map(x => `- ${x}`).join('\\n') : '- (none)'",
  "const _or = (v, d) => (v === '' || v === null ? d : v)",
  'const _need = (name, c, vars) => {',
  '  for (const [k, t] of Object.entries(vars)) {',
  '    const v = c?.[k], type = t.replace(/\\?$/, \'\')',
  "    if (v === undefined || (v === null && !t.endsWith('?'))) throw new Error(`${name}: missing ${k}`)",
  "    const ok = v === null || (type === 'list' ? Array.isArray(v) : type === 'flag' ? typeof v === 'boolean' : ['string', 'number'].includes(typeof v))",
  '    if (!ok) throw new Error(`${name}: ${k} is not a ${type}`)',
  '  }',
  '}',
]
const HEADER = [
  START,
  '// Generated by attention/scripts/gen-prompts.mjs from attention/prompts/<NAME>.md: do not edit this block by hand.',
  '// To change a prompt, edit its .md, check its Japanese translation <NAME>.ja.md, then run',
  '// `node attention/scripts/gen-prompts.mjs` (how: attention/prompts/README.md). These are the viewpoints: what each stage',
  '// looks at and how it judges. The code after the end marker turns values into the short strings and string lists these',
  '// functions take, and lays out the data parts by itself (the stage frame, the PR file list, the Quotes command text and',
  '// the W10 claims). A function throws when a declared value is missing or of the wrong type.',
  ...HELPERS,
]
const WORLD_HEADER = [
  WORLD_START,
  '// Generated by attention/scripts/gen-prompts.mjs from attention/prompts/world/<NAME>.md: do not edit this block by hand.',
  '// To change a prompt, edit its .md, check its Japanese translation <NAME>.ja.md, then run',
  '// `node attention/scripts/gen-prompts.mjs` (how: attention/prompts/README.md). These are the viewpoints of the leak',
  '// check and the comparer. The code after the end marker lays out the data parts (the items, the request lines and the',
  '// rows) and fills the values. A function throws when a declared value is missing or of the wrong type.',
  ...HELPERS,
]
const LINES_HEADER = [
  LINES_START,
  '// Generated by attention/scripts/gen-prompts.mjs from attention/prompts/lines/<NAME>.md: do not edit this block by hand.',
  '// To change a prompt, edit its .md, check its Japanese translation <NAME>.ja.md, then run',
  '// `node attention/scripts/gen-prompts.mjs` (how: attention/prompts/README.md). These are the viewpoints of the purpose',
  '// stage and the lines stage. The code after the end marker lays out the file list (FILES) and fills the values.',
  '// A function throws when a declared value is missing or of the wrong type.',
  ...HELPERS,
]

// a block and the script it goes in. lenses: whether the block carries the copied perspectives (LENSES).
// helpers: the definitions of attention/prompts/helpers.js the script takes, in its shared helpers block (none: no block)
export const TARGETS = {
  'my-turn-dig': { dir: PROMPTS_DIR, script: SCRIPT, start: START, end: END, header: HEADER, rel: 'attention/prompts', lenses: true, helpers: [] },
  'dig-world': { dir: WORLD_DIR, script: WORLD_SCRIPT, start: WORLD_START, end: WORLD_END, header: WORLD_HEADER, rel: 'attention/prompts/world', lenses: false,
    helpers: ['CTRL', 'clean', 'fnv', 'shq', 'asciiJson', 'B64', 'b64', 'meansWords', 'str'] },
  'dig-lines': { dir: LINES_DIR, script: LINES_SCRIPT, start: LINES_START, end: LINES_END, header: LINES_HEADER, rel: 'attention/prompts/lines', lenses: false,
    helpers: ['CTRL', 'clean', 'fnv', 'meansWords', 'str'] },
}
const SHARED = { start: SHARED_START, end: SHARED_END }

// ---- shared helpers: attention/prompts/helpers.js, by name. A definition starts with "const <NAME> =" at the start of a
// line and goes on over the lines that start with a space, } or ] (comments are not copied) ----
export function helperDefs(file = HELPERS_FILE) {
  const defs = new Map()
  let cur = null
  for (const l of lf(fs.readFileSync(file, 'utf8')).split('\n')) {
    const m = l.match(/^const (\w+) =/)
    if (m) { cur = [l]; defs.set(m[1], cur); continue }
    if (cur && l.trim() && /^(\s|\}|\])/.test(l)) cur.push(l)
    else cur = null
  }
  return defs
}

// the shared helpers block of a target, from its start line to its end line, or the problems that stop it
export function sharedBlock(target, file = HELPERS_FILE) {
  const defs = helperDefs(file), problems = []
  for (const n of target.helpers) if (!defs.has(n)) problems.push(`${path.basename(file)}: no definition of ${n} (${path.basename(target.script)} takes it)`)
  const block = [SHARED_START, '// jscpd:ignore-start', ...target.helpers.flatMap(n => defs.get(n) ?? []), SHARED_END].join('\n')
  return { block, problems }
}

// the script with every generated block of the target rebuilt; null names the markers that are missing
function rebuild(script, t, block) {
  let next = splice(script, block, t)
  if (next === null) return { next: null, missing: [t.start, t.end] }
  if (!t.helpers.length) return { next }
  next = splice(next, sharedBlock(t).block, SHARED)
  return next === null ? { next: null, missing: [SHARED_START, SHARED_END] } : { next }
}

// ---- lenses: perspectives copied verbatim from works-factory (attention/perspectives/COPIED_FROM is the ledger) ----
// the ledger: the pinned commit (first line) and one "perspectives/<name>/<file>  sha256=<hex>" line per copied file
export function readLedger(dir = PERSPECTIVES_DIR) {
  const lines = lf(fs.readFileSync(path.join(dir, 'COPIED_FROM'), 'utf8')).split('\n').filter(l => l.trim())
  const commit = (lines[0] || '').split(/\s+/)[0]
  const files = []
  for (const l of lines.slice(1)) {
    const m = l.match(/^(perspectives\/([^/\s]+)\/(SKILL(?:\.ja)?\.md))\s+sha256=([0-9a-f]{64})\s*$/)
    if (m) files.push({ rel: m[1], name: m[2], file: m[3], sha: m[4] })
  }
  return { commit, files }
}

const demote = line => line.replace(/^(#{1,4}) /, (_, h) => `${h}## `)

// the lens text: the title, the paragraphs before the first "## ", and the sections Pitfalls / Steps / Done when
export function lensText(src) {
  const body = lf(src).replace(/^---\n[\s\S]*?\n---\n/, '')
  const out = []
  let keep = true   // true until the first "## " heading: the title and the core rule
  for (const line of body.split('\n')) {
    const h2 = line.match(/^## (.*)$/)
    if (h2) keep = /^(Pitfalls|Steps|Done when)\b/.test(h2[1])
    if (keep) out.push(demote(line).replace(/\s+$/, ''))
  }
  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim()
}

// the lens texts by name; a problem when a copied file is missing or its sha256 differs from the ledger
export function lenses(perspectivesDir = PERSPECTIVES_DIR, problems = []) {
  const texts = {}
  for (const e of readLedger(perspectivesDir).files) {
    const p = path.join(perspectivesDir, e.name, e.file)
    if (!fs.existsSync(p)) { problems.push(`${e.rel}: listed in COPIED_FROM but the file does not exist`); continue }
    const buf = fs.readFileSync(p)
    if (crypto.createHash('sha256').update(buf).digest('hex') !== e.sha) {
      problems.push(`${e.rel}: the sha256 differs from COPIED_FROM (the copy must stay byte for byte; to take a new version see attention/prompts/README.md)`)
      continue
    }
    if (e.file === 'SKILL.md') texts[e.name] = lensText(buf.toString('utf8'))
  }
  return Object.fromEntries(Object.entries(texts).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
}

function lensesBlock(perspectivesDir, problems) {
  const texts = lenses(perspectivesDir, problems)
  return [
    '',
    '// LENSES: the perspectives copied from works-factory, by name (attention/perspectives/<name>/SKILL.md; the commit and the sha256 are in attention/perspectives/COPIED_FROM).',
    '// Each text keeps the title, the core rule, Pitfalls, Steps and Done when; headings are demoted by two levels.',
    'const LENSES = {',
    ...Object.entries(texts).map(([k, v]) => `  ${JSON.stringify(k)}: ${JSON.stringify(v)},`),
    '}',
  ]
}

// read-only: what changed upstream in the copied files since the pinned commit
export function upstream(clone, ref = 'main', perspectivesDir = PERSPECTIVES_DIR) {
  const { commit, files } = readLedger(perspectivesDir)
  let changed = 0
  for (const e of files) {
    const r = spawnSync('git', ['-C', clone, 'diff', `${commit}..${ref}`, '--', e.rel], { encoding: 'utf8' })
    if (r.status !== 0) { console.error(r.stderr); process.exit(1) }
    console.log(`=== ${e.rel}`)
    if (r.stdout.trim()) { changed++; console.log(r.stdout.trimEnd()) }
  }
  console.log(`${changed} of ${files.length} paths changed between ${commit.slice(0, 8)} and ${ref}`)
}

export function promptNames(dir = PROMPTS_DIR) {
  return fs.readdirSync(dir).filter(f => f !== 'README.md' && /^[A-Z][A-Z0-9_]*\.md$/.test(f)).map(f => f.slice(0, -3)).sort()
}

// the whole block, from the target's start line to its end line, or the problems that stop it
export function generate(dir = PROMPTS_DIR, perspectivesDir = PERSPECTIVES_DIR, target = TARGETS['my-turn-dig']) {
  const problems = []
  const out = [...target.header]
  for (const f of fs.readdirSync(dir).filter(f => f.endsWith('.md') && !f.endsWith('.ja.md') && f !== 'README.md').sort()) {
    if (!/^[A-Z][A-Z0-9_]*\.md$/.test(f)) { problems.push(`${f}: a prompt file name is the constant name in capitals, digits and _`); continue }
    const parsed = parseFile(fs.readFileSync(path.join(dir, f), 'utf8'), f, problems)
    if (!parsed) continue
    const name = f.slice(0, -3)
    const known = new Set(['vars', 'form'])
    for (const k of Object.keys(parsed.meta)) if (!known.has(k)) problems.push(`${f}: unknown front matter key ${k}`)
    if (parsed.meta.form !== undefined && parsed.meta.form !== 'list') problems.push(`${f}: form must be list when given`)
    out.push('', `// ${name}: ${target.rel}/${f}`)
    out.push(parsed.meta.form === 'list' ? compileList(name, parsed.meta, parsed.body, f, problems) : compileTemplate(name, parsed.meta, parsed.body, f, problems))
  }
  if (target.lenses && fs.existsSync(path.join(perspectivesDir, 'COPIED_FROM'))) out.push(...lensesBlock(perspectivesDir, problems))
  out.push(target.end)
  return { block: out.join('\n'), problems }
}

// translations: every prompt has <NAME>.ja.md whose source_sha256 is the sha256 of <NAME>.md
export function translationProblems(dir = PROMPTS_DIR) {
  const problems = []
  const files = new Set(fs.readdirSync(dir))
  for (const name of promptNames(dir)) {
    const ja = `${name}.ja.md`
    if (!files.has(ja)) { problems.push(`${ja}: no Japanese translation for ${name}.md`); continue }
    const src = lf(fs.readFileSync(path.join(dir, ja), 'utf8'))
    const want = sha256(fs.readFileSync(path.join(dir, `${name}.md`), 'utf8'))
    const got = src.match(/^---\n(?:[\s\S]*?\n)?source_sha256:\s*([0-9a-f]+)\s*\n(?:[\s\S]*?\n)?---\n([\s\S]*)$/)
    if (!got) { problems.push(`${ja}: no source_sha256 in the front matter`); continue }
    if (!got[2].trim()) problems.push(`${ja}: the translation is empty`)
    if (got[1] !== want) problems.push(`${ja}: ${name}.md changed after the translation was written. Check the translation, then set source_sha256: ${want}`)
  }
  for (const f of files) if (f.endsWith('.ja.md') && !files.has(f.replace(/\.ja\.md$/, '.md'))) problems.push(`${f}: no English file ${f.replace(/\.ja\.md$/, '.md')}`)
  return problems
}

// replace the block in the script text; null when the markers are missing
export function splice(script, block, target = TARGETS['my-turn-dig']) {
  const s = lf(script)
  const a = s.indexOf(`${target.start}\n`), b = a < 0 ? -1 : s.indexOf(`${target.end}\n`, a)   // the end after the start: the shared block's end is jscpd's general mark
  if (a < 0 || b < a) return null
  return s.slice(0, a) + block + s.slice(b + target.end.length)
}

// what the land gate checks: the target's block is current and every translation matches its English file
export function check(name = 'my-turn-dig') {
  const t = TARGETS[name]
  const { block, problems } = generate(t.dir, PERSPECTIVES_DIR, t)
  if (t.helpers.length) problems.push(...sharedBlock(t).problems)
  const script = fs.readFileSync(t.script, 'utf8')
  const built = problems.length ? null : rebuild(script, t, block)
  if (built && built.next === null) problems.push(`${path.basename(t.script)}: the markers "${built.missing[0]}" and "${built.missing[1]}" are missing`)
  if (built?.next && built.next !== lf(script)) problems.push(`${path.basename(t.script)}: a generated block is not what ${t.rel}/*.md${t.helpers.length ? ' and attention/prompts/helpers.js' : ''} make. Run: node attention/scripts/gen-prompts.mjs`)
  return [...problems, ...translationProblems(t.dir)]
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const argv = process.argv
  if (argv.includes('--upstream')) {
    const clone = argv[argv.indexOf('--upstream') + 1], ri = argv.indexOf('--ref')
    if (!clone || clone.startsWith('--')) { console.error('usage: --upstream <works-factory clone> [--ref <ref>]'); process.exit(1) }
    upstream(clone, ri >= 0 ? argv[ri + 1] : 'main')
  } else if (argv.includes('--check')) {
    const problems = Object.keys(TARGETS).flatMap(name => check(name))
    if (problems.length) { console.error(problems.join('\n')); process.exit(1) }
    console.log('prompts: up to date')
  } else {
    // every target is checked before any script is written: a broken md stops them all
    const built = Object.values(TARGETS).map(t => ({ t, ...generate(t.dir, PERSPECTIVES_DIR, t) }))
    const problems = built.flatMap(b => [...b.problems, ...(b.t.helpers.length ? sharedBlock(b.t).problems : [])])
    if (problems.length) { console.error(problems.join('\n')); process.exit(1) }
    // splice every target before writing any, so a script without markers does not leave the other one written alone
    const spliced = built.map(({ t, block }) => {
      const script = fs.readFileSync(t.script, 'utf8')
      return { t, script, ...rebuild(script, t, block) }
    })
    const unmarked = spliced.filter(x => x.next === null)
    if (unmarked.length) {
      for (const { t, missing } of unmarked) console.error(`${t.script}: the markers "${missing[0]}" and "${missing[1]}" are missing`)
      process.exit(1)
    }
    for (const { t, script, next } of spliced) {
      if (next !== lf(script)) fs.writeFileSync(t.script, next)
      const rel = path.relative(process.cwd(), t.script)
      console.log(next === lf(script) ? `prompts: ${rel} already up to date` : `prompts: wrote ${rel}`)
      // a stale translation does not stop the build, but the dry test fails on it
      for (const p of translationProblems(t.dir)) console.error(`warning: ${p}`)
    }
  }
}
