// my-turn-dig-dry.mjs の部品: 後ろの段の検査（quotes・prompts・refute・purpose・eyes・redig・ledger・lines・fixes）。
// 入口は tests/my-turn-dig-dry.mjs、共有の道具は tests/my_turn_dig_dry_fixtures.mjs。
import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import crypto from 'node:crypto'
import { pathToFileURL } from 'node:url'
import {
  ROOT,
  SRC,
  fails,
  check,
  run,
  baseArgs,
  nodeId,
  nodeQ,
  leaf,
  split,
  MODELS,
  LENSES,
  LENS_TABLE,
  hasLenses,
  mdLines,
  mdBranch,
  mdPieces,
  hasPieces,
  quoteLine,
  quoteItems,
  quotesOk,
  responder,
  of,
  itemOf,
  refuted,
  isRootQ,
} from './my_turn_dig_dry_fixtures.mjs'

const isRoot = isRootQ

// 写しの照合の段の既定の答えから、条件に合う根拠だけ「その行に無い」と返す答えを作る
  const missingWhere = pred => call => {
    const items = quoteItems(call.prompt)
    return { ran: true, checked: items.length, missing: items.filter(pred).map(x => ({ id: x[0], why: 'not on that line' })), garbled: [], error: '' }
  }

  // 1. 末端の写しが全部合わない: 末端は確かめていない物になり、反証も直しの案にも乗らない。ほかの根拠は残る
async function quotesAllMismatch() {
  const fnvT = s => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 } return h.toString(16).padStart(8, '0') }
  const W6 = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return leaf(id, { evidence: [{ path: 'bad.py', line: 3, quote: 'nope' }], locations: [] })
    return leaf(id, { evidence: [{ path: 'bad.py', line: 3, quote: 'nope' }, { path: 'a.py', line: 1, quote: 'x' }], locations: [] })
  }
  const { out, calls } = await run(baseArgs(), responder({ W6, Quotes: missingWhere(x => x[1] === 'bad.py') }))
  const roots = out.nodes.filter(n => out.roots.includes(n.id))
  const r1 = roots.find(n => isRoot(n.question)), other = roots.find(n => !isRoot(n.question))
  check(r1?.status === 'unverified' && r1.resultStatus === 'unverified' && r1.evidence.length === 0 && r1.note.includes('quote check') && !refuted(calls, out, r1.id)
    && itemOf(out, r1.id)?.state === 'unverified' && !of(calls, 'W9')[0].prompt.includes(`ANSWER-${r1.id}`), `quotes: 写しが全部合わない末端が、確かめていない物にならないか反証された ${r1?.status}`)
  check(other?.status === 'leaf' && other.evidence.length === 1 && other.evidence[0].path === 'a.py' && refuted(calls, out, other.id),
    `quotes: 合う写しの残る末端を落とした ${other?.status} ${JSON.stringify(other?.evidence)}`)
  const q = out.counts.quotes
  check(q.dropped.length === roots.length && q.dropped.every(d => d.path === 'bad.py' && d.line === 3 && d.why) && q.toUnverified.filter(id => id.startsWith('N')).length === 2,
    `quotes: 落とした根拠が件数に出ない ${JSON.stringify(q)}`)
  // 「このままでよい」の末端の写しが全部合わない: 数え直しに回らないので、台帳に確かめていない物で載る
  {
    const W6f = call => { const id = nodeId(call.prompt), q = nodeQ(call.prompt)
      return leaf(id, { worth: isRoot(q) ? 'fine' : 'fix', evidence: [{ path: isRoot(q) ? 'bad.py' : 'a.py', line: 3, quote: 'nope' }], locations: [] }) }
    const { out: of2 } = await run(baseArgs(), responder({ W6: W6f, Quotes: missingWhere(x => x[1] === 'bad.py') }))
    const rf = of2.nodes.find(n => of2.roots.includes(n.id) && isRoot(n.question))
    check(rf?.status === 'unverified' && itemOf(of2, rf.id)?.state === 'unverified', `quotes: 写しの合わない「このままでよい」の末端が台帳から落ちた ${rf?.status}`)
  }
  // 記録の resultStatus も確かめていない物にする（次の回が末端として使い回さない）
  // 同じ根拠は 1 件にまとめて送り、印は id・path・行・写しから作る
  const items = of(calls, 'Quotes').flatMap(c => quoteItems(c.prompt))
  check(items.length === 3 && items.every(([id, pth, line, quote, sum]) => sum === fnvT(`${id}\n${pth}\n${line}\n${quote}`)), `quotes: 送る行がまとまらないか印が違う ${JSON.stringify(items)}`)
}

  // 2. 臭いの答えの写しが合わない: 臭いの答えは確かめていない物になり、反証しない
async function quotesSmellMismatch() {
  const { out, calls } = await run(baseArgs(), responder({ Quotes: missingWhere(x => x[3] === 'y') }))
  check(out.smells[0].answer.verdict === 'unverified' && !calls.some(c => c.label === 'W10 S1') && calls.some(c => c.label === 'W10 S2')
    && out.counts.quotes.toUnverified.includes('S1') && out.smells[0].answer.evidence.length === 0, 'quotes: 写しの合わない臭いの答えが反証された')
}

  // 3. 照合の段が返らない・数が合わない・印の合わない行: 根拠は落とさず、確かめていない件数に出す
async function quotesStageFails() {
  for (const [name, Quotes, field] of [['null', () => null, 'unchecked'], ['count', call => ({ ...quotesOk(call), checked: 0 }), 'unchecked'],
    ['garbled', call => ({ ...quotesOk(call), missing: quoteItems(call.prompt).map(x => ({ id: x[0], why: 'w' })), garbled: quoteItems(call.prompt).map(x => x[0]) }), 'garbled']]) {
    const { out } = await run(baseArgs(), responder({ Quotes }))
    const q = out.counts.quotes
    check(q[field].length === q.items && q.items > 0 && !q.dropped.length && out.nodes.some(n => n.status === 'leaf'), `quotes(${name}): 確かめていない写しの数え方が違う ${JSON.stringify(q)}`)
  }
}

  // 3b. 照合の役がコマンドを打てなかった（字を足した写しが許しの規則に拒まれた。check-world の取り直しで PR 2560 の回し直し）なら、
  // 訳を添えて 1 回だけ頼み直す。2 回とも打てなければ、確かめていない件数と訳（uncheckedWhy）に出す
async function quotesAgain() {
  const DENIED = { ran: false, checked: 0, missing: [], garbled: [], error: 'Permission to use Bash was denied' }
  let d = 0
  const { out, calls } = await run(baseArgs(), responder({ Quotes: call => (++d === 1 ? DENIED : quotesOk(call)) }))
  const qs = of(calls, 'Quotes')
  // 頼み直しの文は、1 回目の文の後ろに訳を足した物（言い回しは写さず、1 回目の文との差で見る）
  check(qs.length === 2 && qs[1].label === 'Quotes 1 again' && qs[1].prompt.startsWith(qs[0].prompt) && qs[1].prompt.length > qs[0].prompt.length
    && qs[1].prompt.includes('Permission to use Bash was denied') && !qs[0].prompt.includes('Permission to use Bash was denied') && quoteLine(qs[0].prompt) === quoteLine(qs[1].prompt),
    `quotes(again): 打てなかった照合を、訳を添えて同じコマンドで 1 回だけ頼み直さない ${qs.length} 回`)
  check(out.counts.quotes.checked === out.counts.quotes.items && !out.counts.quotes.unchecked.length && !out.counts.quotes.uncheckedWhy.length,
    `quotes(again): 頼み直した照合の結果が使われない ${JSON.stringify(out.counts.quotes)}`)
  const twice = await run(baseArgs(), responder({ Quotes: () => DENIED }))
  const q2 = twice.out.counts.quotes
  check(of(twice.calls, 'Quotes').length === 2 && q2.unchecked.length === q2.items && q2.items > 0
    && q2.uncheckedWhy.length === 1 && /^Quotes 1: \d+ quotes not checked, not run \(Permission to use Bash was denied\)$/.test(q2.uncheckedWhy[0]),
    `quotes(again): 2 回とも打てなかった照合が、確かめていない件数と訳に出ない ${JSON.stringify(q2)}`)
  // 打てたが数が合わない束は頼み直さない（写しで行が落ちた。訳は数の違い）
  const short = await run(baseArgs(), responder({ Quotes: call => ({ ...quotesOk(call), checked: 0 }) }))
  check(of(short.calls, 'Quotes').length === 1 && /checked 0 of \d+$/.test(short.out.counts.quotes.uncheckedWhy[0] ?? ''),
    `quotes(again): 数の合わない束を頼み直したか、訳が出ない ${JSON.stringify(short.out.counts.quotes)}`)
}

  // 4. prep.quoteCheck が無い: 段を飛ばし、全部を確かめていない件数に出す
async function quotesNoPrep() {
  const a = baseArgs(); delete a.prep.quoteCheck
  const { out, calls } = await run(a, responder())
  check(!of(calls, 'Quotes').length && out.counts.quotes.unchecked.length === out.counts.quotes.items && out.counts.stages.Quotes.skipped.length === 1,
    'quotes(noPrep): 照合の道具が無いのに照合したか、件数に出ない')
}

  // 5. 件数が多いときは束に分けて並べる。web のページ（line 0）の写しは送らず、それが残る末端は落とさない。日本語の写しは \uXXXX で送る
async function quotesBatch() {
  const W6 = call => leaf(nodeId(call.prompt), { evidence: [{ path: 'https://example.org/doc', line: 0, quote: 'Exact sentence.' },
    { path: 'b.py', line: 9, quote: `日本語 ${nodeId(call.prompt)}` }] })
  const { out, calls } = await run(baseArgs({ limits: { quoteBatch: 2 } }), responder({ W6, Quotes: missingWhere(x => x[1] === 'b.py') }))
  const qs = of(calls, 'Quotes'), items = qs.flatMap(c => quoteItems(c.prompt))
  check(qs.length === Math.ceil(items.length / 2) && qs.length > 1 && items.every(x => x[1] !== 'https://example.org/doc') && items.some(x => x[3].startsWith('日本語'))
    && qs.every(c => /^[\x00-\x7f]*$/.test(c.prompt.split('```bash')[1])), `quotes(batch): 束の分け方か送る行が違う ${qs.length} ${items.length}`)
  check(out.nodes.filter(n => n.result !== null).every(n => n.status === 'leaf' || n.depth > 0) && out.nodes.filter(n => out.roots.includes(n.id)).every(n => n.status === 'leaf' && n.evidence.length === 1),
    'quotes(batch): web の写しが残る末端を確かめていない物にした')
}

// ---- 写しの照合（設計 3）: 合わない写しの根拠を落とし、根拠が尽きた末端と臭いの答えは確かめていない物にして反証しない ----
export async function caseQuotes() {
  await quotesAllMismatch()
  await quotesSmellMismatch()
  await quotesStageFails()
  await quotesAgain()
  await quotesNoPrep()
  await quotesBatch()
}

// script の段の文の区画（gen.START から gen.END の行まで）の行と、その始まりと終わりの位置
const promptRange = gen => {
  const lines = SRC.split('\n')
  return { lines, a: lines.indexOf(gen.START), b: lines.indexOf(gen.END) }
}

async function promptsRegion(gen) {
  for (const p of gen.check()) fails.push(`prompts: ${p}`)
  const names = gen.promptNames()
  for (const n of ['RULES', 'SMELL_QUESTIONS', 'W1_PROMPT', 'W2_PROMPT', 'W3_PROMPT', 'W4_PROMPT', 'W5_REMOVE_PREMISE',
    'W6_SHARED', 'W6_PROMPT', 'W7_PROMPT', 'W8_PROMPT', 'W9_PROMPT', 'W10_PROMPT'])
    check(names.includes(n), `prompts: attention/prompts/${n}.md が無い`)
  const lines = SRC.split('\n')
  const a = lines.indexOf(gen.START), b = lines.indexOf(gen.END)
  check(a >= 0 && b > a, 'prompts: 段の文の区画の印が無い')
  const outside = [...lines.slice(0, Math.max(a, 0)), ...lines.slice(b + 1)].join('\n')
  const stray = [...outside.matchAll(/^const (\w+) =/gm)].map(m => m[1]).filter(n => names.includes(n) || /_PROMPT$|^RULES$/.test(n))
  check(!stray.length, `prompts: 段の文の定数が区画の外に在る ${stray}`)
}

async function promptsGenerator(gen) {
  // 生成器の止め方: 一時の置き場に壊した md を置いて作らせる
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'prompts-'))
  try {
    const bad = {
      undeclared: ['---\nvars:\n  a: text\n---\n{{a}} {{b}}\n', 'is not declared'],
      unused: ['---\nvars:\n  a: text\n  b: list\n---\n{{a}}\n', 'declared but never used'],
      filter: ['---\nvars:\n  a: list\n---\n{{a|upper}}\n', 'unknown or malformed filter'],
      unclosed: ['---\nvars:\n  a: text\n---\n{{#if a}}x {{a}}\n', 'without {{/if}}'],
    }
    for (const [what, [body, want]] of Object.entries(bad)) {
      const dir = path.join(tmp, what)
      fs.mkdirSync(dir)
      fs.writeFileSync(path.join(dir, 'X.md'), body)
      const { problems } = gen.generate(dir)
      check(problems.some(p => p.includes(want)), `prompts: 生成器が ${what} を止めない ${JSON.stringify(problems)}`)
    }
    // 英語だけを直すと和訳の照合が赤になる
    const dir = path.join(tmp, 'stale')
    fs.mkdirSync(dir)
    fs.writeFileSync(path.join(dir, 'X.md'), '---\nvars:\n---\nHello.\n')
    fs.writeFileSync(path.join(dir, 'X.ja.md'), `---\nsource_sha256: ${gen.sha256('---\nvars:\n---\nHello.\n')}\n---\nこんにちは。\n`)
    check(!gen.translationProblems(dir).length, `prompts: 合っている和訳を赤にした ${gen.translationProblems(dir)}`)
    fs.writeFileSync(path.join(dir, 'X.md'), '---\nvars:\n---\nHello again.\n')
    check(gen.translationProblems(dir).some(p => p.includes('changed after the translation')), 'prompts: 英語だけを直したのに和訳の照合が赤にならない')
  } finally { fs.rmSync(tmp, { recursive: true, force: true }) }
}

  // 写した観点（works-factory）: 台帳は観点ごとに 2 ファイル（SKILL.md と SKILL.ja.md）を過不足なく並べ、各ファイルが在って sha256 が合い、
  // script の LENSES は台帳と同じ観点を名前の順に持ち、載せない見出し（How to report・Example・Works well with）を含まない。
  // 観点の名は台帳から引き、試験に写さない（台帳と LENSES を互いに比べる）
async function promptsLenses(gen) {
  const { lines, a, b } = promptRange(gen)
  const ledger = gen.readLedger()
  check(/^[0-9a-f]{40}$/.test(ledger.commit), `prompts: COPIED_FROM の 1 行目が commit でない ${ledger.commit}`)
  const LENS_NAMES = [...new Set(ledger.files.map(e => (e.rel.match(/^perspectives\/([^/]+)\/SKILL(?:\.ja)?\.md$/) ?? [])[1] ?? `?${e.rel}`))].sort()
  const want = LENS_NAMES.flatMap(n => [`perspectives/${n}/SKILL.md`, `perspectives/${n}/SKILL.ja.md`]).sort()
  check(LENS_NAMES.length > 0 && JSON.stringify(ledger.files.map(e => e.rel).sort()) === JSON.stringify(want),
    `prompts: COPIED_FROM の一覧が観点ごとの 2 ファイル（${LENS_NAMES.length} 本）と違う（${ledger.files.length} 行）`)
  for (const e of ledger.files) {
    const p = path.join(ROOT, 'attention', e.rel)
    if (!fs.existsSync(p)) { fails.push(`prompts: ${e.rel} が無い`); continue }
    check(crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex') === e.sha, `prompts: ${e.rel} の sha256 が COPIED_FROM と違う`)
  }
  const lensBlock = lines.slice(a, b + 1).join('\n')
  const lensObj = new Function(`${lensBlock}\nreturn LENSES`)()
  check(JSON.stringify(Object.keys(lensObj)) === JSON.stringify(LENS_NAMES), `prompts: LENSES の名前が COPIED_FROM の観点と違う ${Object.keys(lensObj)}`)
  for (const [n, t] of Object.entries(lensObj))
    check(typeof t === 'string' && t.startsWith('### ') && !/^#{1,6}\s+(How to report|Example|Works well with)/m.test(t) && !/^#{1,2} /m.test(t), `prompts: LENSES の ${n} の見出しが決まりと違う`)
}

  // 生成した関数は、足りない値・型の違う値で投げる（「undefined」を文に混ぜない）
async function promptsThrows(gen) {
  const { lines, a, b } = promptRange(gen)
  const block = lines.slice(a, b + 1).join('\n')
  const fns = new Function(`${block}\nreturn { W4_PROMPT, W10_PROMPT }`)()
  const throws = f => { try { f(); return false } catch { return true } }
  check(throws(() => fns.W4_PROMPT({ prFiles: 'F' })) && throws(() => fns.W10_PROMPT({ prFiles: 'F', quoted: 'yes', text: 't' })),
    'prompts: 生成した関数が足りない値か型の違う値で投げない')
}

// ---- 段の文（設計 2・3）: attention/prompts/<名>.md から生成器（attention/scripts/gen-prompts.mjs）が script の区画を作る ----
// 1) 区画が md から作り直した物と同じ（作り直し忘れを止める）。2) md ごとに和訳（<名>.ja.md）が在り、その source_sha256 が英語の md の
// sha256 と合う（英語だけを直すと赤）。3) 段の文の定数は区画の中にだけ在る。4) 生成器が、宣言の無い変数・使わない変数・知らないフィルタ・
// 閉じない {{#if}} を止め、生成した関数が足りない値で投げる
export async function casePrompts() {
  // Windows では import() に絶対パスを渡すと ERR_UNSUPPORTED_ESM_URL_SCHEME で落ちる（ドライブ名をスキームと読む）。file:// の URL にして渡す（run 44231855113）
  const gen = await import(pathToFileURL(path.join(ROOT, 'attention/scripts/gen-prompts.mjs')).href)
  await promptsRegion(gen)
  await promptsGenerator(gen)
  await promptsLenses(gen)
  await promptsThrows(gen)
}

// 反証の答えの既定の形（extra で足す）
  const ok = (extra = {}) => ({ verdict: 'stands', reason: 'r', evidence: [{ path: 'a.py', line: 1, quote: 'x' }], ...extra })

  // 1. 体の数・目ごとの文・スキーマ
async function refuteEyes() {
  const { out, calls } = await run(baseArgs(), responder())
  const w10 = of(calls, 'W10'), leafT = out.nodes.filter(n => n.verdict).length, smellT = out.smells.filter(x => x.verdict).length
  const fixT = out.fixes.verdicts.length
  check(w10.length === 2 * (leafT + smellT) + fixT && leafT > 0 && smellT > 0 && fixT > 0,
    `refute: W10 の体の数が 2×(末端 ${leafT}+臭い ${smellT})+案 ${fixT} でない ${w10.length}`)
  const tr = w10.filter(c => c.label.endsWith(' trace'))
  const traceText = mdPieces(mdBranch(mdBranch(mdLines('W10_PROMPT'), 'trace'), 'cost', 'else'))   // 筋書きを組む目の文（md から引く）
  check(tr.length === leafT + smellT && tr.every(c => c.opts.schema.required.includes('scenario') && hasPieces(c.prompt, traceText))
    && w10.filter(c => /^W10 [LS]\d+$/.test(c.label)).every(c => !c.opts.schema.required.includes('scenario') && c.prompt.includes('false positive'))
    && w10.filter(c => /^W10 F\d+$/.test(c.label)).every(c => c.prompt.includes('how the world builds the same thing'))
    && !w10.some(c => /^W10 [FG]\d+ /.test(c.label)), 'refute: 目ごとの文かスキーマが違うか、案に 2 つ目の目が立った')
  const doctrine = 'It is already prevented elsewhere'
  check([...w10.filter(c => !/^W10 [FG]\d/.test(c.label)), ...of(calls, 'W4'), ...of(calls, 'W6'), ...of(calls, 'Lines')].every(c => c.prompt.includes(doctrine)) && of(calls, 'W6').every(c => c.prompt.includes('if you cannot point at the line, it is not a finding')),
    'refute: 指摘にならない物の一覧が、見つける段か反証のどれかに載らない')
  check(out.nodes.filter(n => n.verdict).every(n => n.verdict.verdict === 'stands' && n.verdict.lenses.length === 2 && n.verdict.scenario),
    `refute: 2 体とも崩せない末端が stands にならない ${JSON.stringify(out.nodes.find(n => n.verdict)?.verdict)}`)
}

  // 2. 票の組み方。末端 1 つ（ルートの 1 本目）にだけ答えを替え、ほかは stands のまま
async function refuteVotes() {
  const combos = [
    ['split', ok({ verdict: 'falls' }), ok({ problem: true, scenario: 'in a, out b' }), 'suspected'],
    ['bothFall', ok({ verdict: 'falls' }), ok({ verdict: 'falls', problem: true, scenario: '' }), 'falls'],
    ['traceNull', ok(), null, 'unverifiable'],
    ['traceCannot', ok(), ok({ verdict: 'unverifiable', problem: true, scenario: '', evidence: [] }), 'unverifiable'],
    ['noScenario', ok(), ok({ problem: true, scenario: '' }), 'unverifiable'],
    ['bothNull', null, null, null],
  ]
  for (const [name, refuteV, traceV, want] of combos) {
    let target = null
    const W6 = call => {
      const id = nodeId(call.prompt)
      if (!target && isRoot(nodeQ(call.prompt))) target = id
      return leaf(id)
    }
    // the target leaf is the first root; it becomes ledger item L1 (items follow the order of the nodes)
    const W10 = call => {
      const [, id, lens] = call.label.split(' ')
      if (id === 'L1') return lens === 'trace' ? traceV : refuteV
      return ok(lens === 'trace' ? { problem: true, scenario: 'in a, out b' } : {})
    }
    const { out } = await run(baseArgs(), responder({ W6, W10 }))
    const n = out.nodes.find(x => x.id === target), v = n?.verdict
    check(itemOf(out, target)?.id === 'L1', `refute(${name}): 1 本目のルートが台帳の L1 にならない`)
    check((v?.verdict ?? null) === want && (want === null || (v.lenses.length === 2 && v.reason.includes('refute: ') && v.reason.includes('trace: '))),
      `refute(${name}): 票の組み方が ${want} でない ${JSON.stringify(v)}`)
    // a fallen finding is not handed to W9 (stage 14); the item stays in the ledger with its verdict
    const toW9 = of((await run(baseArgs(), responder({ W6, W10 }))).calls, 'W9')[0].prompt.includes('- L1 [')
    check(toW9 === (want !== 'falls') && itemOf(out, target)?.verdict?.verdict === v?.verdict, `refute(${name}): 崩れた項目だけが直しの案に渡らないのでない`)
    const s = out.counts.seenUndecided
    check(s.refuteSuspected.includes('L1') === (want === 'suspected') && s.refuteUnverifiable.includes('L1') === (want === 'unverifiable'),
      `refute(${name}): 件数に出ない ${JSON.stringify(s)}`)
  }
}

  // 3. 行と写しの無い指摘: 写しの無い臭いの答えは確かめていない物にして反証しない。問題だと言う末端に行と写しが無ければ unverifiable
async function refuteNoQuote() {
  let target = null
  const W4 = call => ({ verdict: 'smell', answer: 'A', evidence: call.label === 'W4 smell 1' ? [{ path: 'a.py', line: 0, quote: '' }] : [{ path: 'a.py', line: 2, quote: 'y' }] })
  const W6 = call => {
    const id = nodeId(call.prompt)
    if (!target && isRoot(nodeQ(call.prompt))) { target = id; return leaf(id, { evidence: [{ path: 'a.py', line: 0, quote: '' }] }) }
    return leaf(id)
  }
  const { out, calls } = await run(baseArgs(), responder({ W4, W6 }))
  check(out.smells[0].answer.verdict === 'unverified' && !calls.some(c => /^W10 S1( |$)/.test(c.label)) && calls.some(c => c.label === 'W10 S2')
    && out.counts.quotes.noQuote.includes('S1') && out.counts.quotes.toUnverified.includes('S1'), `refute(noQuote): 写しの無い臭いの答えを反証した ${JSON.stringify(out.counts.quotes)}`)
  const n = out.nodes.find(x => x.id === target)
  check(n?.status === 'leaf' && n.verdict?.verdict === 'unverifiable' && out.counts.seenUndecided.refuteUnverifiable.includes(itemOf(out, target)?.id),
    `refute(noQuote): 行と写しの無い、問題だと言う末端が unverifiable にならない ${JSON.stringify(n?.verdict)}`)
  // 問題だと言わない末端（見つからなかった、など）は、行と写しが無くても 2 体の票で決める
  const W10 = call => ok(call.label.endsWith(' trace') ? { problem: false, scenario: 'searched a, found nothing' } : {})
  const { out: o2 } = await run(baseArgs(), responder({ W4, W6: call => { const id = nodeId(call.prompt); return leaf(id, { evidence: [] }) }, W10 }))
  const judged = o2.nodes.filter(x => x.verdict)
  check(judged.length > 0 && judged.every(x => x.verdict.verdict === 'stands'), `refute(noQuote): 問題だと言わない、写しの無い末端まで unverifiable にした（判定の付いた末端 ${judged.length} 件）`)
  // 問題だと言うのに写しの無い末端でも、2 体とも崩したら「崩れた」（確かめられないに上書きしない）
  const W10f = call => ok(call.label.endsWith(' trace') ? { verdict: 'falls', problem: true, scenario: '' } : { verdict: 'falls' })
  const W6b = call => { const id = nodeId(call.prompt); return id === target ? leaf(id, { evidence: [{ path: 'a.py', line: 0, quote: '' }] }) : leaf(id) }
  const { out: o3 } = await run(baseArgs(), responder({ W4, W6: W6b, W10: W10f }))
  const n3 = o3.nodes.find(x => x.id === target)
  check(n3?.verdict?.verdict === 'falls', `refute(noQuote): 2 体とも崩した、写しの無い末端を崩れたにしない ${JSON.stringify(n3?.verdict)}`)
}

  // 4. 使い回し: 2 つの目の票（lenses）の無い前の回の判定は持ち越さず、もう一度 2 体で反証する
async function refuteReuse() {
  const { out } = await run(baseArgs(), responder())
  const prior = { ...out, nodes: out.nodes.map(n => (n.verdict ? { ...n, verdict: { verdict: n.verdict.verdict, reason: 'r', evidence: n.verdict.evidence } } : n)) }
  const a = baseArgs({ priorRecord: prior })
  a.prep = { ...a.prep, priorHead: 'p'.repeat(40), fingerprints: { 'a.py': 'same' } }
  const { calls } = await run(a, responder())
  check(of(calls, 'W6').length === 0 && of(calls, 'W10').filter(c => /^W10 [LN]\d+ trace$/.test(c.label)).length > 0, 'refute(reuse): 2 つの目の無い前の判定を持ち越した')
  const { out: o2, calls: c2 } = await run({ ...a, priorRecord: out }, responder())
  const carried = o2.nodes.filter(x => x.verdict?.lenses?.length === 2)
  check(of(c2, 'W6').length === 0 && carried.length > 0 && of(c2, 'W10').filter(c => /^W10 [LN]\d/.test(c.label)).length === 0,
    `refute(reuse): 2 つの目の決まった判定を持ち越さない（持ち越した末端 ${carried.length} 件）`)
}

// ---- 反証の 2 つの目（設計 3 の W10）: 末端と臭いの答えに、誤検出を示す目と、具体の筋書きを組む目を 1 体ずつ立て、
// 票の組み方で決める（2 体とも崩せない→stands・2 体とも崩す→falls・割れる→suspected・票が欠ける→unverifiable）。
// 指摘にならない物の一覧（NOT_A_FINDING）が見つける段と反証の両方に載り、行と写しの無い指摘は指摘にしない ----
export async function caseRefute() {
  await refuteEyes()
  await refuteVotes()
  await refuteNoQuote()
  await refuteReuse()
}

// ---- 17 段の流れ（attention/docs/my-turn-dig-redesign.md）で足した段 ----
// 段 1: 目的から手段を抜き、手段の語が目的か種類に漏れたら 1 回だけ問い直す。PR の主張は区分 9 のルートになる
export async function casePurpose() {
  {
    const { out, calls } = await run(baseArgs(), responder())
    const p = of(calls, 'Purpose')
    check(p.length === 1 && hasLenses(p[0].prompt, LENS_TABLE.Purpose) && p[0].opts.model === MODELS.Purpose.model,
      'purpose: 目的の段が 1 体で、観点の文と表のモデルで立たない')
    check(out.purpose?.purpose === 'keep the records consistent' && out.kind === 'a kind of system' && out.counts.meansLeak.length === 0, `purpose: 記録に目的が載らない ${JSON.stringify(out.purpose)}`)
    const w2 = of(calls, 'W2')[0].prompt
    check(w2.includes('keep the records consistent') && w2.includes('a kind of system') && !w2.includes('hand-made checker'), 'purpose: 遮断の目に目的と種類だけが渡らない')
    check(JSON.stringify(out.general.design) === JSON.stringify([{ id: 'D1', element: 'one store', adds: 'a store', removes: 'the checker' }]) && out.general.questionStands === true,
      'purpose: ゼロからの設計が記録に載らない')
    check(of(calls, 'W3')[0].prompt.includes('one store') && of(calls, 'W3')[0].prompt.includes('hand-made checker'), 'purpose: 比べる段にゼロの設計と手段が渡らない')
    // PR の主張（claims）は区分 9 のルートになり、区分 1 の後・区分 2 の前に並ぶ
    const roots = out.nodes.filter(n => out.roots.includes(n.id))
    const claim = roots.find(n => n.rootClass === 9)
    check(claim && claim.question.includes('The PR says: "no tool does this"') && claim.question.includes('a.py:1'), 'purpose: 主張が区分 9 のルートにならない')
    const rank = roots.map(n => n.rootClass)
    const at9 = rank.indexOf(9)
    check(rank.slice(0, at9).every(c => c === 1) && rank.slice(at9).every(c => c !== 1), `purpose: 区分 9 のルートの並びが違う ${rank}`)
  }
  // 手段の語（a.py）が目的に漏れた: 漏れた語を添えて 1 回だけ問い直し、直った答えを使う
  {
    let n = 0
    const Purpose = () => (++n === 1 ? { purpose: 'keep a.py consistent', means: ['a hand-made checker in a.py'], kind: 'K', claims: [] }
      : { purpose: 'keep the records consistent', means: ['a hand-made checker in a.py'], kind: 'K', claims: [] })
    const { out, calls } = await run(baseArgs(), responder({ Purpose }))
    const p = of(calls, 'Purpose')
    check(p.length === 2 && p[1].label === 'Purpose again' && p[1].prompt.includes('a.py') && hasPieces(p[1].prompt, mdPieces(mdBranch(mdLines('PURPOSE_PROMPT'), 'leaked')))
      && out.purpose.purpose === 'keep the records consistent' && out.counts.meansLeak.length === 0, `purpose(leak): 漏れた語で問い直さない ${p.length}`)
    // 2 回目も漏れた: それ以上は問わず、漏れた語を数えに残す
    const { out: o2, calls: c2 } = await run(baseArgs(), responder({ Purpose: () => ({ purpose: 'keep a.py consistent', means: ['a.py'], kind: 'K', claims: [] }) }))
    check(of(c2, 'Purpose').length === 2 && JSON.stringify(o2.counts.meansLeak) === '["a.py"]', `purpose(leak): 2 回目も漏れたのに数えに残らない ${JSON.stringify(o2.counts.meansLeak)}`)
  }
  // 目的の段が返らない: 比べる段（W2・W3）は飛ばし、訳を残す。ほかの段は回る
  {
    const { out, calls } = await run(baseArgs(), responder({ Purpose: () => null }))
    check(!out.stopped && of(calls, 'W2').length === 0 && of(calls, 'W3').length === 0 && out.general.why === 'no purpose'
      && out.counts.stages.W2.skipped.length === 1 && out.purpose === null && of(calls, 'W6').length > 0, `purpose(null): 目的が無いのに比べたか、ほかの段まで止めた ${out.general.why}`)
  }
}
// 段 5: 観点の目。いつも立つ 6 つと、身元の印・標準が 2 つ以上のときだけ立つ 2 つ。段 0 の値が目に渡る
export async function caseEyes() {
  const a = baseArgs()
  a.prep = { ...a.prep, identitySignals: [{ path: 'a.py', line: 3, text: 'if user == "admin":' }],
    lines: { byClass: { impl: { added: 10, deleted: 0, files: 1 }, test: { added: 30, deleted: 2, files: 2 } }, testToImpl: 3.2 },
    deletedTests: { files: ['tests/old.py'], names: [{ path: 'tests/t.py', name: 'test_x' }], uncounted: [] } }
  const W1 = call => ({ ...responder()(call), standards: ['MCP', 'OAuth 2.0'] })
  const W4 = call => (call.label === 'W4 eye hygiene' ? { verdict: 'none', answer: 'nothing', evidence: [{ path: 'a.py', line: 1, quote: '' }], findingKind: 'none', locations: [], cost: '' }
    : { verdict: 'smell', answer: 'A', evidence: [{ path: 'a.py', line: 2, quote: 'y' }], findingKind: 'upkeep', locations: [{ path: 'a.py', line: 2, quote: 'y' }], cost: 'two places to change' })
  const { out, calls } = await run(a, responder({ W1, W4 }))
  const eye = name => calls.find(c => c.label === `W4 eye ${name}`)
  check(['rules', 'prior', 'minimal', 'hygiene', 'ratio', 'tests', 'privilege', 'standards'].every(eye), `eyes: 目が全部立たない ${of(calls, 'W4').map(c => c.label)}`)
  check(eye('privilege').prompt.includes('a.py:3 if user == "admin":') && eye('standards').prompt.includes('MCP, OAuth 2.0'), 'eyes: 身元の印か標準が目に渡らない')
  check(eye('ratio').prompt.includes('impl +10 -0 (1 files); test +30 -2 (2 files)') && eye('ratio').prompt.includes('3.2'), 'eyes: 行数の区分が比の目に渡らない')
  check(eye('minimal').prompt.includes('keep the records consistent') && eye('tests').prompt.includes('tests/t.py: test_x') && eye('tests').prompt.includes('tests/old.py (whole file)'),
    'eyes: 目的か消した試験が目に渡らない')
  // 観点の表（LENS_TABLE.eyes）で観点を持つ目には、その観点の文が全部載る
  const lensEyes = Object.keys(LENS_TABLE.eyes).filter(e => LENS_TABLE.eyes[e].length)
  check(lensEyes.length > 0 && lensEyes.every(e => hasLenses(eye(e).prompt, LENS_TABLE.eyes[e])) && eye('rules').opts.schema.required.includes('findingKind'), 'eyes: 目に観点の文か指摘の項目が無い')
  const s = out.smells.find(x => x.eye === 'hygiene')
  check(s && s.question.startsWith('Lens eye hygiene: ') && of(calls, 'W8')[0].prompt.includes('Lens eyes that found nothing: hygiene'), 'eyes: 何も見つけなかった目が W8 に渡らない')
  // 種類が breakage でない臭いの答えは、2 つ目の反証が筋書きでなく費用を数える
  const upkeep = out.smells.find(x => x.eye === 'rules')
  check(calls.some(c => c.label === `W10 ${upkeep.id} cost`) && !calls.some(c => c.label === `W10 ${upkeep.id} trace`), 'eyes: breakage でない臭いに費用の反証が立たない')
  // 身元の印が無く、標準が 1 つ: 2 つの目は立たない
  const { calls: c2 } = await run(baseArgs(), responder({ W1: call => ({ ...responder()(call), standards: ['MCP'] }) }))
  check(!c2.some(c => c.label === 'W4 eye privilege' || c.label === 'W4 eye standards'), 'eyes: 条件の無い目が立った')
}
// 段 9: 確かめられなかったノードを、前の答えを手がかりに 1 回だけ掘り直す。分かれる答えは取らない
export async function caseRedig() {
  for (const [name, again, want] of [['settle', id => leaf(id), 'leaf'], ['split', id => split(id, ['more']), 'unverified'], ['null', () => null, 'unverified']]) {
    let target = null
    const W6 = call => {
      const id = nodeId(call.prompt)
      if (!target && isRootQ(nodeQ(call.prompt))) { target = id; return leaf(id, { status: 'unverified', answer: 'EARLIER-ANSWER', evidence: [], worth: 'undecided' }) }
      return leaf(id)
    }
    const { out, calls } = await run(baseArgs(), responder({ W6, Redig: call => again(nodeId(call.prompt)) }))
    const r = of(calls, 'Redig'), n = out.nodes.find(x => x.id === target)
    check(r.length === 1 && r[0].label === `Redig ${target}` && r[0].prompt.includes('EARLIER-ANSWER') && r[0].opts.model === MODELS.Redig.model, `redig(${name}): 掘り直しの体か手がかりが違う ${r.length}`)
    check(n?.status === want && n.redug === (name === 'settle') && out.counts.redig.asked === 1 && out.counts.redig.settled === (name === 'settle' ? 1 : 0),
      `redig(${name}): 掘り直しの結果の取り方が違う ${n?.status} ${JSON.stringify(out.counts.redig)}`)
    check(out.counts.repairs.redigSplit.includes(target) === (name === 'split'), `redig(${name}): 分かれた答えが直しの件数に出ない`)
    check(out.nodes.length === new Set(out.nodes.map(x => x.id)).size && !out.nodes.some(x => x.question === 'more'), `redig(${name}): 掘り直しで子を足した`)
    // 掘り直しても決まらないノードは台帳に「確かめていない」で載り、反証しない
    const it = itemOf(out, target)
    check(name === 'settle' ? it?.state === 'finding' : (it?.state === 'unverified' && !calls.some(c => c.label === `W10 ${it.id}`)), `redig(${name}): 台帳の状態が違う ${it?.state}`)
  }
}
// 段 11・12: 台帳。同じ種類で同じ在り処の指摘は畳み、「直さなくてよい」の末端は前提を数え直し、崩れたら開き直す
export async function caseLedger() {
  {
    const W6 = call => leaf(nodeId(call.prompt), { locations: [{ path: './a.py', line: 5, quote: 'x' }] })
    const { out, calls } = await run(baseArgs(), responder({ W6 }))
    const leaves = out.nodes.filter(n => n.status === 'leaf')
    const items = out.ledger.filter(it => it.state === 'finding')
    check(items.length === 1 && items[0].from.length === leaves.length && leaves.length > 1 && items[0].locations.length === 1, `ledger(fold): 同じ在り処の指摘が 1 件に畳まれない ${items.length}`)
    check(of(calls, 'W10').filter(c => /^W10 L\d+$/.test(c.label)).length === 1 && calls.find(c => c.label === 'W10 L1').prompt.includes(`The same finding also came from ${items[0].from.slice(1).join(', ')}`),
      'ledger(fold): 畳んだ項目の反証が 1 体で、畳んだ元を示さない')
    check(leaves.every(n => n.verdict?.verdict === items[0].verdict?.verdict), 'ledger(fold): 畳んだ末端に項目の判定が載らない')
  }
  {
    // 在り処が同じでも種類が違えば畳まない。breakage でない種類は費用の反証で、費用の無い「成り立つ」は票にならない
    let k = 0
    const W6 = call => leaf(nodeId(call.prompt), { findingKind: ++k % 2 ? 'breakage' : 'upkeep', cost: 'two places', locations: [{ path: 'a.py', line: 5, quote: 'x' }] })
    const W10 = call => ({ verdict: 'stands', reason: 'r', evidence: [{ path: 'a.py', line: 1, quote: 'x' }],
      ...(call.label.endsWith(' trace') ? { problem: true, scenario: 's', cost: '' } : {}), ...(call.label.endsWith(' cost') ? { problem: true, scenario: '', cost: '' } : {}) })
    const { out, calls } = await run(baseArgs(), responder({ W6, W10 }))
    const items = out.ledger.filter(it => it.state === 'finding')
    const up = items.find(it => it.findingKind === 'upkeep'), br = items.find(it => it.findingKind === 'breakage')
    check(items.length === 2 && up && br, `ledger(kind): 種類の違う指摘を畳んだ ${items.map(it => it.findingKind)}`)
    check(calls.some(c => c.label === `W10 ${up.id} cost`) && !calls.some(c => c.label === `W10 ${up.id} trace`) && calls.some(c => c.label === `W10 ${br.id} trace`),
      'ledger(kind): 種類ごとの 2 つ目の反証が違う')
    check(up.verdict?.verdict === 'unverifiable' && br.verdict?.verdict === 'stands' && out.counts.stages.W10.empty.some(e => e.label === `W10 ${up.id} cost` && e.field === 'cost'),
      `ledger(kind): 費用の無い費用の反証を票に数えた ${up.verdict?.verdict}`)
  }
  {
    // 「直さなくてよい」の末端: 台帳に載せず、誤検出の目と前提の数え直しの目で反証する。2 体とも崩したら開き直す
    let target = null
    const W6 = call => {
      const id = nodeId(call.prompt)
      if (!target && isRootQ(nodeQ(call.prompt))) { target = id; return leaf(id, { worth: 'fine', finePremise: 'PREMISE-FINE', findingKind: 'none' }) }
      return leaf(id)
    }
    for (const [name, v, reopened] of [['stands', 'stands', false], ['falls', 'falls', true]]) {
      const W10 = call => (call.label.startsWith(`W10 ${target}`) ? { verdict: v, reason: 'r', evidence: [{ path: 'a.py', line: 1, quote: 'x' }] }
        : responder()(call))
      target = null
      const { out, calls } = await run(baseArgs(), responder({ W6, W10 }))
      const rc = calls.find(c => c.label === `W10 ${target} recount`)
      check(rc && rc.prompt.includes('PREMISE-FINE') && rc.prompt.includes('Lenses for this stage') && calls.some(c => c.label === `W10 ${target}`), `ledger(fine ${name}): 前提の数え直しが立たない`)
      const it = itemOf(out, target)
      check(reopened ? (it?.state === 'reopened' && it.route !== 'draft' && it.verdict?.verdict === 'falls') : !it, `ledger(fine ${name}): 開き直しが違う ${it?.state}`)
    }
  }
}
// 段 13: 線引き。番号の取り違え・畳む先の無い畳み・決まりを挙げない落とし・下書きにならない物を、コードが直す
export async function caseLines() {
  const base = await run(baseArgs(), responder())
  const ids = base.out.ledger.map(it => it.id)
  check(ids.length >= 4, `lines: 試験に足りる項目が無い ${ids.length}`)
  const [a, b, c, d] = ids
  const entry = (id, route, extra = {}) => ({ id, label: 'l', level: 'design', route, into: '', why: 'w', rule: '', ...extra })
  const Lines = () => ({ items: [entry(a, 'draft'), entry(a, 'report'), entry(b, 'fold', { into: a }), entry(c, 'drop'), entry('L99', 'report'),
    entry(d, 'draft', { level: 'detail' })] })
  const { out, calls } = await run(baseArgs(), responder({ Lines }))
  const it = id => out.ledger.find(x => x.id === id)
  const R = out.counts.repairs.lines
  check(of(calls, 'Lines').length === 1 && of(calls, 'Lines')[0].prompt.includes(`- ${a} [breakage; finding; refute: stands]`), 'lines: 線引きの段に台帳が渡らない')
  check(it(a).route === 'draft' && R.duplicate.includes(a), `lines: 下書きか、2 度目の番号の扱いが違う ${it(a).route}`)
  check(it(b).route === 'fold' && it(b).into === a, 'lines: 畳む先のある畳みを崩した')
  check(it(c).route === 'report' && R.dropNoRule.includes(c), 'lines: 決まりを挙げずに、崩れていない指摘を落とした')
  check(R.unknown.includes('L99'), 'lines: 無い番号が件数に出ない')
  check(it(d).route === 'report' && it(d).level === 'detail' && R.draftToReport.includes(d), 'lines: 細部の breakage を下書きにした（下書きは設計の段だけ）')
  check(ids.slice(4).every(id => it(id).route === 'report' && R.missing.includes(id)), 'lines: 線を引かなかった項目が出さないで残る')
  // 下書きは、設計の段の指摘で、2 体とも崩せず、筋書きか費用のある物だけ。確かめられない判定の項目は出すだけにする
  const W10 = call => (call.label === `W10 ${a} trace` ? { verdict: 'unverifiable', reason: 'r', evidence: [], problem: true, scenario: '', cost: '' } : responder()(call))
  const { out: o2 } = await run(baseArgs(), responder({ Lines, W10 }))
  check(o2.ledger.find(x => x.id === a).route === 'report' && o2.counts.repairs.lines.draftToReport.includes(a), 'lines: 確かめられない項目を下書きにした')
  // 畳む先が無い・自分を指す畳みは出すだけにする。保守・自作・消せるの種類は細部にしない
  const W6 = call => leaf(nodeId(call.prompt), { findingKind: 'upkeep', cost: 'c' })
  const Lines3 = () => ({ items: [entry(a, 'fold', { into: a }), entry(b, 'fold', { into: 'L77' }), entry(c, 'report', { level: 'detail' })] })
  const { out: o3 } = await run(baseArgs(), responder({ W6, Lines: Lines3 }))
  const R3 = o3.counts.repairs.lines
  check(R3.badFold.includes(a) && R3.badFold.includes(b) && o3.ledger.find(x => x.id === a).route === 'report'
    && R3.detailToDesign.includes(c) && o3.ledger.find(x => x.id === c).level === 'design', `lines: 畳みの直しか段の直しが違う ${JSON.stringify(R3)}`)
  // 落とす件へ畳む: 指摘が落とした件に消えないよう、出すだけにする
  const Lines5 = () => ({ items: [entry(a, 'fold', { into: b }), entry(b, 'drop', { rule: 'r' })] })
  const { out: o5 } = await run(baseArgs(), responder({ Lines: Lines5 }))
  check(o5.counts.repairs.lines.badFold.includes(a) && o5.ledger.find(x => x.id === a).route === 'report', 'lines: 落とす件へ畳んだ指摘を出さない')
  // 線引きの段が返らない: 全部を出すだけにする
  const { out: o4 } = await run(baseArgs(), responder({ Lines: () => null }))
  check(o4.counts.repairs.lines.allReport && o4.ledger.every(x => x.route === 'report') && !o4.linesReturned, 'lines(null): 返らないのに全部を出すにしない')
}
// 段 14・15: 直しの案は台帳の番号を指し、崩れた案は外しても指摘は残る。まとまり（group）は 1 件ずつ判定する
export async function caseFixes() {
  const base = await run(baseArgs(), responder())
  const [a, b, c] = base.out.ledger.map(it => it.id)
  const W9 = () => ({ fixes: [{ fix: 'FA', rung: 'remove', worldSolution: 'https://example.org/a', items: `${a}, L99` }, { fix: 'FB', rung: 'tool', worldSolution: 'https://example.org/b', items: b },
      { fix: 'FC', rung: 'tool', worldSolution: 'https://example.org/c', items: 'L98' }],
    groups: [{ kind: 'one-fix', members: `F1, ${b}`, why: 'w' }, { kind: 'one-fix', members: `${a}, ${b}, ${c}`, why: 'w' }], searched: 's', outside: [] })
  const W10 = call => {
    if (call.label === 'W10 F1') return { verdict: 'falls', reason: 'not the practice', evidence: [{ path: 'https://example.org/a', line: 0, quote: 'q' }] }
    if (call.label === 'W10 G2') return { verdict: 'stands', reason: 'r', evidence: [{ path: 'a.py', line: 1, quote: 'x' }],
      members: [{ id: a, verdict: 'accept', reason: 'r' }, { id: b, verdict: 'accept', reason: 'r' }, { id: c, verdict: 'falls', reason: 'not settled by it' }] }
    return responder()(call)
  }
  const { out, calls } = await run(baseArgs(), responder({ W9, W10 }))
  const it = id => out.ledger.find(x => x.id === id)
  check(out.fixes.fixes[0].itemIds.join() === a, `fixes: 案の番号に無い番号が残った ${out.fixes.fixes[0].itemIds}`)
  check(out.fixes.removed.some(f => f.id === 'F1' && f.why === 'refuted') && it(a) && it(a).fixes.length === 0 && JSON.stringify(it(b).fixes) === '["F2"]',
    `fixes: 崩れた案で指摘まで消えたか、指摘の案が違う ${JSON.stringify(out.fixes.removed)}`)
  check(calls.find(c => c.label === 'W10 G1').opts.schema.required.includes('members') && calls.find(c => c.label === 'W10 F2').prompt.includes('how the world builds the same thing'),
    'fixes: まとまりと案の反証の形が違う')
  check(out.fixes.removed.some(f => f.id === 'G1' && f.why.startsWith('fewer than two members')), `fixes: 崩れた案を抜いたら 1 件になったまとまりを残した ${JSON.stringify(out.fixes.removed)}`)
  const g2 = out.fixes.groups.find(g => g.id === 'G2')
  check(g2.members === `${a}, ${b}` && JSON.stringify(g2.dropped) === JSON.stringify([c]) && !out.fixes.removed.some(f => f.id === 'G2'), `fixes: まとまりから崩れた 1 件だけを抜かない ${JSON.stringify(g2)}`)
  check(out.fixes.verdicts.length === 4 && out.fixes.verdicts.every(v => v.verdict), 'fixes: 案とまとまりの判定が記録に載らない')
  check(out.fixes.removed.some(f => f.id === 'F3' && f.why.startsWith('rests on no ledger item')) && !of(calls, 'W10').some(c => c.label === 'W10 F3'),
    `fixes: 台帳の件に乗らない案を外さないか、反証に回した ${JSON.stringify(out.fixes.removed)}`)
  check(out.fixes.removed.find(f => f.id === 'G1')?.fix === `one-fix: F1, ${b}`, `fixes: 外したまとまりの元の組が記録に残らない ${JSON.stringify(out.fixes.removed)}`)
  // 直す件が無い: 直し方の段を立てずに飛ばす
  const W6 = call => leaf(nodeId(call.prompt), { worth: 'fine', finePremise: 'p' })
  const { out: o2, calls: c2 } = await run(baseArgs(), responder({ W6 }))
  check(of(c2, 'W9').length === 0 && o2.counts.stages.W9?.skipped?.length === 1 && o2.fixes.fixes.length === 0, `fixes: 直す件が無いのに直し方の段を立てた ${of(c2, 'W9').length}`)
}
