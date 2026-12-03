// attention/workflows/dig-lines.js（依頼の行の DW）を、agent() などを偽物に替えて node で空回しする（設計 attention/docs/small-workflows-design.md の 2.3）。
// 使い方: node tests/dig-lines-dry.mjs <case>   case は stops・flow・texts・prep。通れば <CASE>_OK を出す。
// Python を使うケース（flow の sum・texts・prep）は、環境変数 PY_BIN の Python（無ければ python3）で打つ。
import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import { execFileSync } from 'node:child_process'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const SCRIPT = path.join(ROOT, 'attention/workflows/dig-lines.js')
const PREP = path.join(ROOT, 'attention/scripts/steps-prep.py')
const PY = process.env.PY_BIN || 'python3'
// Windows の clone（core.autocrlf=true）でも行で読む検査が合うよう、LF へそろえる
const read = p => fs.readFileSync(p, 'utf8').replace(/\r\n/g, '\n')
const SRC = read(SCRIPT)
const BODY = SRC.replace(/^export const meta\s*=/m, 'const meta =')
const AsyncFunction = (async () => {}).constructor
const fails = []
const check = (ok, what) => { if (!ok) fails.push(what) }

// ---- 偽物（tests/dig-world-dry.mjs と同じ作り）----
function schemaProblems(schema, where = 'schema') {
  const out = []
  if (!schema || typeof schema !== 'object') return out
  if (schema.type === 'object') {
    const props = schema.properties ?? {}
    for (const r of schema.required ?? []) if (!(r in props)) out.push(`${where}: required の ${r} が properties に無い`)
    for (const k of Object.keys(props)) if (!(schema.required ?? []).includes(k)) out.push(`${where}: ${k} が required に無い`)
    for (const [k, v] of Object.entries(props)) out.push(...schemaProblems(v, `${where}.${k}`))
  }
  if (schema.type === 'array') out.push(...schemaProblems(schema.items, `${where}[]`))
  return out
}
async function run(args, respond) {
  const calls = [], logs = []
  const agent = async (prompt, opts = {}) => {
    const call = { prompt, opts, label: opts.label ?? '', stage: opts.phase ?? '' }
    calls.push(call)
    const bad = schemaProblems(opts.schema)
    if (bad.length) throw new Error(bad.join('; '))
    return respond(call, calls)
  }
  const fn = new AsyncFunction('agent', 'parallel', 'pipeline', 'phase', 'log', 'args', 'budget', 'workflow', BODY)
  const out = await fn(agent, async () => { throw new Error('parallel() is not used') }, async () => { throw new Error('pipeline() is not used') },
    () => {}, m => logs.push(String(m)), args, { total: null, spent: () => 0, remaining: () => Infinity },
    async () => { throw new Error('workflow() is not used') })
  return { out, calls, logs }
}

// script の中の定義を、定義の文を切り出して評価する（中の関数は外から呼べないため）
const defText = (src, name) => {
  const ls = src.split('\n')
  const i = ls.findIndex(l => l.startsWith(`const ${name} =`))
  if (i < 0) return null
  const out = [ls[i]]
  for (let j = i + 1; j < ls.length && /^(\s|\}|\])/.test(ls[j]); j++) out.push(ls[j])
  return out.join('\n')
}
const between = (src, from, to) => {
  const a = src.indexOf(from), b = src.indexOf(to, a + 1)
  return a < 0 || b < 0 ? null : src.slice(a, b)
}
const evalDefs = (text, names) => new Function(`${text}\nreturn { ${names.join(', ')} }`)()
const { sumOf } = evalDefs(['fnv', 'canon', 'SUM_KEYS', 'sumOf'].map(n => defText(SRC, n)).join('\n'), ['sumOf'])

const py = (code, input) => execFileSync(PY, ['-c', code], { input, encoding: 'utf8' })
const loadPrep = `import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("sp", ${JSON.stringify(PREP)})
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
`
// 標準入力は UTF-8 のバイトで読む（Windows の Python は管の標準入力を ANSI のコードページで読む。main の CI の run 44695969416）
const pySum = a => py(`${loadPrep}print(m.args_sum(json.loads(sys.stdin.buffer.read().decode("utf-8")), m.LINES_SUM_KEYS))`, JSON.stringify(a)).trim()

// ---- 材料 ----
const baseArgs = (extra = {}) => {
  const a = { caller: 'attention:check-world', pr: 7, head: 'h'.repeat(40), base: 'b'.repeat(40),
    diff: '/c/attention/my-turn/bbbbbbb..hhhhhhh.diff', thread: '/c/attention/my-turn/7-steps/lines-thread.md', ...extra }
  if (!('sum' in extra)) a.sum = sumOf(a)
  return a
}
const MECH = [
  { mechanism: 'Builds a pause adapter around the tool call.', premise: 'The runtime does not stop for a human answer.' },
  { mechanism: 'Builds a resume check.', premise: '' },
]
const MEANS = ['resume_token の照合', '自前の止め']
const happy = (opts = {}) => (call, calls) => {
  if (call.stage === 'Purpose') {
    const n = calls.filter(c => c.stage === 'Purpose').length
    if (opts.purpose === null) return null
    // leakTimes 回までは、手段の語（resume_token）を目的に残して返す
    return { purpose: n <= (opts.leakTimes ?? 0) ? 'resume_token で人の答えを待てるようにする' : '人の答えを待てるようにする', means: MEANS }
  }
  if (call.stage === 'Lines') return opts.lines === undefined ? { mechanisms: MECH, noParts: false, noPartsReason: '' } : opts.lines
  throw new Error(`知らない段 ${call.label}`)
}

const cases = {
  async stops() {
    for (const [what, a, want] of [
      ['caller が無い', baseArgs({ caller: undefined }), 'caller'],
      ['caller が違う', baseArgs({ caller: 'attention:my-turn-deep' }), 'caller'],
      ['sum が違う', baseArgs({ sum: '00000000' }), 'sum'],
      ['値を変えた（sum は前の値）', { ...baseArgs(), head: 'x'.repeat(40) }, 'sum'],
      ['pr が数でない', baseArgs({ pr: '7' }), 'args'],
      ['diff が無い', baseArgs({ diff: '' }), 'args'],
      ['thread が無い', baseArgs({ thread: undefined }), 'args'],
    ]) {
      const { out, calls } = await run(a, () => { throw new Error('agent を立てた') })
      check(out?.stopped === want, `${what}: stopped が ${want} でない（${JSON.stringify(out).slice(0, 200)}）`)
      check(calls.length === 0, `${what}: agent を立てた`)
    }
    // 文字列で渡された args も読む
    const { out } = await run(JSON.stringify(baseArgs()), happy())
    check(out?.status === 'ok', `文字列の args: status が ok でない（${out?.status} ${out?.stopped}）`)
  },

  async flow() {
    const args = baseArgs({ head: '頭'.repeat(3) })
    check(pySum(args) === args.sum, `Python の args_sum（${pySum(args)}）と JS の sumOf（${args.sum}）が違う（日本語を含む args）`)
    const roles = { Purpose: 'r-purpose', Lines: 'r-lines' }
    const { out, calls } = await run({ ...baseArgs(), roles }, happy())
    check(out.status === 'ok' && out.ok === true && out.reason === '', `status が ok でない: ${out.status} ${out.reason}`)
    check(out.mechanisms.length === 2 && out.mechanisms[1].premise === '' && out.noParts === false, `仕組みの一覧が違う: ${JSON.stringify(out.mechanisms)}`)
    check(out.purpose.purpose === '人の答えを待てるようにする' && out.purpose.means.length === 2 && out.purpose.leaked.length === 0, `目的と手段が違う: ${JSON.stringify(out.purpose)}`)
    check(out.pr === 7 && out.head === 'h'.repeat(40) && out.base === 'b'.repeat(40), 'pr・head・base が返りに乗らない')
    const st = s => calls.filter(c => c.stage === s)
    check(st('Purpose').length === 1 && st('Lines').length === 1, `段の数が違う: ${calls.map(c => c.label).join(', ')}`)
    const { MODELS } = evalDefs(defText(SRC, 'MODELS'), ['MODELS'])
    for (const s of ['Purpose', 'Lines']) {
      check(MODELS[s]?.model && st(s)[0]?.opts.model === MODELS[s].model, `${s} に MODELS のモデルが渡らない: ${st(s)[0]?.opts.model}`)
      check(st(s)[0]?.opts.agentType === roles[s], `${s} に役 ${roles[s]} が渡らない`)
      check(st(s)[0].prompt.includes(args.diff) && st(s)[0].prompt.includes(args.thread), `${s} に差分と会話のファイルが渡らない`)
    }
    check(out.counts.agents === 2 && out.counts.stages.Purpose.returned === 1, `数えが違う: ${JSON.stringify(out.counts)}`)
    // 手段の語が目的に残ると、その語を名指して 1 回だけ問い直す
    const once = await run(baseArgs(), happy({ leakTimes: 1 }))
    const p2 = once.calls.filter(c => c.stage === 'Purpose')
    check(p2.length === 2 && p2[1].prompt.includes('resume_token') && !p2[0].prompt.includes('On the first ask'), '漏れた語を名指して問い直さない')
    check(once.out.status === 'ok' && once.out.purpose.leaked.length === 0 && once.out.purpose.purpose === '人の答えを待てるようにする', '問い直した答えを使わない')
    const twice = await run(baseArgs(), happy({ leakTimes: 2 }))
    check(twice.calls.filter(c => c.stage === 'Purpose').length === 2, '問い直しが 1 回でない')
    check(twice.out.status === 'ok' && JSON.stringify(twice.out.purpose.leaked) === '["resume_token"]' && /resume_token/.test(twice.out.reason), `残った漏れが leaked と reason に載らない: ${JSON.stringify(twice.out)}`)
    // 目的の段が返らなければ partial、行の段が返らないか仕組みを言わなければ failed、部品が無いと言えば noParts
    const partial = await run(baseArgs(), happy({ purpose: null }))
    check(partial.out.status === 'partial' && partial.out.ok === false && partial.out.mechanisms.length === 2, `目的の無い回が partial でない: ${partial.out.status}`)
    const failed = await run(baseArgs(), happy({ lines: null }))
    check(failed.out.status === 'failed' && failed.out.mechanisms.length === 0, `行の段が返らない回が failed でない: ${failed.out.status}`)
    const silent = await run(baseArgs(), happy({ lines: { mechanisms: [{ mechanism: ' ', premise: 'x' }], noParts: false, noPartsReason: '' } }))
    check(silent.out.status === 'failed' && silent.out.mechanisms.length === 0, `空の仕組みだけの回が failed でない: ${silent.out.status}`)
    const none = await run(baseArgs(), happy({ lines: { mechanisms: [], noParts: true, noPartsReason: '版の番号だけ' } }))
    check(none.out.noParts === true && none.out.noPartsReason === '版の番号だけ' && /版の番号だけ/.test(none.out.reason), `部品の無い回の訳が返らない: ${JSON.stringify(none.out)}`)
  },

  async texts() {
    // 観点の区画が attention/prompts/lines/*.md の生成と同じで、和訳が揃う
    // Windows では import() に絶対パスを渡すと落ちる（tests/my-turn-dig-dry.mjs と同じく file:// の URL にする）
    const gen = await import(pathToFileURL(path.join(ROOT, 'attention/scripts/gen-prompts.mjs')).href)
    for (const p of gen.check('dig-lines')) fails.push(`prompts: ${p}`)
    // 小さな関数は dig-world.js と同じ文（dig-world.js は重い版と同じ文かを tests/dig-world-dry.mjs の texts で見る）
    const world = read(path.join(ROOT, 'attention/workflows/dig-world.js'))
    for (const n of ['CTRL', 'clean', 'fnv', 'meansWords', 'canon']) {
      const a = defText(SRC, n), b = defText(world, n)
      check(a && a === b, `${n} が dig-world.js の文と違う`)
    }
    // 観点の文は重い版の目的の段（PURPOSE_PROMPT.md）と構造の段（W1_PROMPT.md）の文を写した物。写した文が残っている
    const heavy = n => read(path.join(ROOT, 'attention/prompts', n))
    const mine = n => read(path.join(ROOT, 'attention/prompts/lines', n))
    for (const [file, from, lines] of [
      ['PURPOSE_PROMPT.md', 'PURPOSE_PROMPT.md', ['In one sentence, what this PR is for, with every means taken out', 'Each means this PR chose, one item each, copied as the PR words it']],
      ['LINES_PROMPT.md', 'W1_PROMPT.md', ['Each mechanism this PR builds in one sentence, and the premise it compensates for', 'Include every check and test mechanism the PR adds.']],
    ]) for (const l of lines) check(mine(file).includes(l) && heavy(from).includes(l), `${file} の「${l.slice(0, 30)}」が重い版の ${from} と揃わない`)
    // AI に渡す文は英語
    const prompts = between(SRC, '// ---- prompts (AI-only text)', '// ---- run:')
    check(prompts && !/[぀-ヿ一-鿿]/.test(prompts), '指示文に日本語の字が在る')
    // 起動の合図と sum を掛けるキーは台本と DW で同じ（両方の定義を読んで互いに比べ、試験に値を写さない）
    const fromPy = JSON.parse(py(`${loadPrep}print(json.dumps({"CALLERS": m.CALLERS, "SUM_KEYS": m.LINES_SUM_KEYS}))`, ''))
    const fromJs = evalDefs(`${defText(SRC, 'CALLERS')}\n${defText(SRC, 'SUM_KEYS')}`, ['CALLERS', 'SUM_KEYS'])
    for (const k of ['CALLERS', 'SUM_KEYS'])
      check(fromJs[k].length > 0 && JSON.stringify(fromPy[k]) === JSON.stringify(fromJs[k]), `${k} が台本と DW で違う: 台本 ${JSON.stringify(fromPy[k])} / DW ${JSON.stringify(fromJs[k])}`)
    // 台本が書き戻す返りのキーは、DW が返すキーと揃う（lines_shape_problems が見るキー）
    const keys = JSON.parse(py(`${loadPrep}print(json.dumps(sorted(m.LINES_DW_KEYS)))`, ''))
    const { out } = await run(baseArgs(), happy())
    check(keys.length > 0 && keys.every(k => k in out), `台本が見るキーが DW の返りに無い: ${keys.filter(k => !(k in out)).join(', ')}`)
    // meta は純粋な字の並び
    const meta = between(SRC, 'export const meta = {', '\n}\n')
    check(meta && !/\$\{|\.\.\.|\(\)/.test(meta), 'meta が純粋な字の並びでない')
  },

  async prep() {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dig-lines-p-'))
    const g = (...a) => execFileSync('git', a, { cwd: tmp, encoding: 'utf8' }).trim()
    g('init', '-q'); g('config', 'user.email', 't@e'); g('config', 'user.name', 't'); g('config', 'commit.gpgsign', 'false')
    fs.writeFileSync(path.join(tmp, 'app.py'), 'x = 1\n')
    g('add', '-A'); g('commit', '-qm', 'base')
    const base = g('rev-parse', 'HEAD')
    fs.writeFileSync(path.join(tmp, 'app.py'), 'x = 2\n')
    g('commit', '-qam', 'change')
    const head = g('rev-parse', 'HEAD')
    const steps = path.join(tmp, '.git/attention/my-turn/7-steps')
    const prepRun = (...a) => {
      try { return JSON.parse(execFileSync(PY, [PREP, ...a], { cwd: tmp, encoding: 'utf8' })) } catch (e) { return JSON.parse(e.stdout) }
    }
    const outFile = path.join(tmp, 'out.json')
    const save = val => { fs.writeFileSync(outFile, JSON.stringify(val)); return prepRun('--save', 'lines', '7', outFile) }
    const args = baseArgs({ head, base })
    // 記録が無ければ止める（スキルはここから依頼の行の DW を回す）
    check(prepRun('--next', 'world', '7').code === 'no-record', '記録の無い --next world が no-record で止まらない')
    // 使えない返りは書かない
    check(save({ stopped: 'caller' }).code === 'shape', '止まった回の返りを書いた')
    check(save((await run(args, happy({ lines: null }))).out).code === 'failed', '行の段が返らなかった回を書いた')
    check(save((await run(args, happy({ lines: { mechanisms: [], noParts: true, noPartsReason: '版の番号だけ' } }))).out).code === 'no-parts', '部品の無い回を書いた')
    check(save({ ...(await run(args, happy())).out, pr: 8 }).code === 'shape', '別の PR の返りを書いた')
    check(!fs.existsSync(path.join(steps, 'lines.json')), '使えない返りで lines.json ができた')
    // 使える返りは、Workflow の包み（result の文字列）を外し、重い版の記録の形で書く
    const good = (await run(args, happy())).out
    const sv = save({ result: JSON.stringify(good) })
    check(sv.ok === true && sv.lines === 2 && sv.means === 2 && sv.status === 'ok', `形の合う返りを書かない: ${JSON.stringify(sv)}`)
    const rec = JSON.parse(fs.readFileSync(path.join(steps, 'lines.json'), 'utf8'))
    check(rec.head === head && rec.purpose.purpose === good.purpose.purpose && rec.structure.mechanisms.length === 2, `lines.json の形が違う: ${JSON.stringify(rec).slice(0, 300)}`)
    // --record の無い --next world は、今の HEAD の lines.json から依頼の行・目的・手段を写す
    const w = prepRun('--next', 'world', '7')
    check(w.ok === true && w.source === 'lines' && w.lines === 2 && w.means === 2, `lines.json から --next world が通らない: ${JSON.stringify(w)}`)
    const a = JSON.parse(fs.readFileSync(w.argsFile, 'utf8'))
    check(a.lines[0].text === `${MECH[0].mechanism} Premise: ${MECH[0].premise}` && a.lines[1].text === MECH[1].mechanism && a.purpose === good.purpose.purpose, `依頼の行の写し方が違う: ${JSON.stringify(a.lines)}`)
    // 今の HEAD に仕組みの一覧を持つ重い版の記録が在れば、そちらを先に使う。仕組みの一覧の無い重い版の記録は飛ばす
    const deep = path.join(tmp, '.git/attention/my-turn/7.json')
    fs.writeFileSync(deep, JSON.stringify({ pr: 7, head, base, purpose: { purpose: '重い版の目的', means: [] }, structure: { mechanisms: [] } }))
    check(prepRun('--next', 'world', '7').source === 'lines', '仕組みの一覧の無い重い版の記録を選んだ')
    fs.writeFileSync(deep, JSON.stringify({ pr: 7, head, base, purpose: { purpose: '重い版の目的', means: [] }, structure: { mechanisms: [MECH[0]] } }))
    const wd = prepRun('--next', 'world', '7')
    check(wd.ok === true && wd.source === 'deep' && wd.lines === 1, `今の HEAD の重い版の記録を先に使わない: ${JSON.stringify(wd)}`)
    // head が進んだら、古い記録は使わずに no-record で止める
    fs.writeFileSync(path.join(tmp, 'app.py'), 'x = 3\n')
    g('commit', '-qam', 'more')
    const stale = prepRun('--next', 'world', '7')
    check(stale.code === 'no-record' && stale.message.includes(head.slice(0, 7)), `head の違う記録で止まらない: ${JSON.stringify(stale)}`)
    fs.rmSync(tmp, { recursive: true, force: true })
  },
}

const name = process.argv[2]
if (!cases[name]) {
  console.log(`使い方: node tests/dig-lines-dry.mjs <${Object.keys(cases).join('|')}>`)
  process.exit(1)
}
try {
  await cases[name]()
} catch (e) {
  fails.push(`投げた: ${e.stack}`)
}
if (fails.length) {
  for (const f of fails) console.log(`FAIL ${f}`)
  process.exit(1)
}
console.log(`${name.toUpperCase()}_OK`)
