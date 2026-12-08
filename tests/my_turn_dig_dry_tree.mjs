// my-turn-dig-dry.mjs の部品: 木を掘る流れと上限・飛ばし・返す形の検査（fixed・grow・same・allot・skips・schema・map）。
// 入口は tests/my-turn-dig-dry.mjs、共有の道具は tests/my_turn_dig_dry_fixtures.mjs。
import fs from 'node:fs'
import path from 'node:path'
import crypto from 'node:crypto'
import { execFileSync } from 'node:child_process'
import {
  ROOT,
  SRC,
  fails,
  check,
  schemaProblems,
  run,
  baseArgs,
  ROLES,
  nodeId,
  nodeQ,
  leaf,
  split,
  w7Items,
  MODELS,
  hasPieces,
  CLAUDE_MD_NOTE,
  quoteLine,
  unb64,
  quoteItems,
  responder,
  of,
} from './my_turn_dig_dry_fixtures.mjs'

// ---- 1. 決まった答え ----
  // 2 本のルート（前提を消す・寄せる違い）が同じ子を返し、その子が深さ 3 まで分かれる。W8 は 1 回目に新しい抜けと既に在る問いを返す
  const tree = (call) => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (q.startsWith('[s11.2]') || q.startsWith("The PR's structure differs")) return split(id, ['D1 shared'])
    if (q === 'D1 shared') return split(id, ['D2 deep'])
    if (q === 'D2 deep') return split(id, ['D3 deep'])
    return leaf(id)
  }
  const W8 = (call, calls, s) => (++s.n === 1 ? { gaps: [{ question: 'GAP new', why: 'w', where: 'b.py' }, { question: 'D2 deep', why: 'w', where: '' }], reason: '' }
    : { gaps: [], reason: 'nothing more' })
  const extraSmells = ['E1', 'E2', 'E3', 'E4'].map(q => ({ question: q, whyNotCovered: 'w' }))
  const W1 = call => ({ ...responder()(call), extraSmells })

// 台本を既定の答えで 1 回回す（fixed の検査の大半は、この 1 回の結果 out・calls を読む）
async function fixedRun() {
  const { out, calls } = await run(baseArgs(), responder({ W6: tree, W8, W1 }))
  return { out, calls }
}

// 止まらない・返りの形・段のモデル・W4 の体数と目
function fixedBasics({ out, calls }) {
  check(!out.stopped, `fixed: 止まった ${JSON.stringify(out.stopped)}`)
  // 台本は記録をそのまま返し、ファイルは書かない（書くのは会話か my-turn-headless.py）
  check(out.version === 3 && !('recordPath' in out) && !('recordWritten' in out) && !('recordModel' in out), 'fixed: 返りが記録の形でない')
  // 段ごとに渡したモデルを数えに残す（ヘッドレスの形の台本が、使われなかったモデルを回った段だけで数える）
  check(['W6', 'W1', 'Quotes'].every(s => JSON.stringify(out.counts.stages[s].models) === JSON.stringify([MODELS[s].model])),
    `fixed: 段のモデルが数えに無い ${JSON.stringify(out.counts.stages.W6)}`)
  // W4: 固定の 5 問と、足した 4 問のうち上限 3 問と、いつも立つ 6 つの目（身元の印が無く、標準が 2 つ未満なので privilege と standards は立たない）
  check(of(calls, 'W4').length === 14, `fixed: W4 の体数 ${of(calls, 'W4').length}（5+3+6 のはず）`)
  check(['rules', 'prior', 'minimal', 'hygiene', 'ratio', 'tests'].every(e => calls.some(c => c.label === `W4 eye ${e}`))
    && !calls.some(c => c.label === 'W4 eye privilege' || c.label === 'W4 eye standards'), 'fixed: 目の立ち方が違う')
  check(out.counts.notSeen.extraSmellsCut.length === 1, 'fixed: 上限を越えた臭いの問いが未確認で返らない')
}

// 深さ 3 のノードの祖先が指示に載る
function fixedAncestors({ out, calls }) {
  // 深さ 3 のノードに、2 本の道の全部の祖先の問い・答え・前提が載る
  const d3 = out.nodes.find(n => n.question === 'D3 deep')
  check(d3 && d3.depth === 3, 'fixed: 深さ 3 のノードが無い')
  const d3call = of(calls, 'W6').find(c => nodeQ(c.prompt) === 'D3 deep')
  const anc = new Set(), stack = [...(d3?.parents ?? [])]
  while (stack.length) { const id = stack.pop(); if (anc.has(id)) continue; anc.add(id); stack.push(...out.nodes.find(n => n.id === id).parents) }
  check(anc.size === 4, `fixed: 深さ 3 の祖先の数 ${anc.size}（2 本のルート + D1 + D2）`)
  for (const id of anc) check(d3call?.prompt.includes(`ANSWER-${id}`) && d3call.prompt.includes(`PREMISE-${id}`), `fixed: 深さ 3 の指示に ${id} の答えか前提が無い`)
  check(d3call?.prompt.includes('Path 2:'), 'fixed: 親を 2 つ持つ道の 2 本目が載らない')
}

// 末端が台帳の項目になり、反証・最後の消す目へ渡る
function fixedLedger({ out, calls }) {
  // 「直す」と言った末端は 1 件ずつ台帳の項目になり（在り処が違うので畳まない）、W9 と W10 に欠けずに渡る
  const leaves = out.nodes.filter(n => n.status === 'leaf')
  const w9 = of(calls, 'W9')[0]
  const itemOfNode = id => out.ledger.find(it => it.from.includes(id))
  check(leaves.length > 0 && leaves.every(n => itemOfNode(n.id)?.from.length === 1), 'fixed: 末端が台帳の項目に 1 件ずつならない')
  for (const n of leaves) { const it = itemOfNode(n.id); check(it && w9.prompt.includes(`- ${it.id} [breakage]: `) && w9.prompt.includes(`ANSWER-${n.id}`), `fixed: W9 に ${n.id} が渡らない`) }
  for (const n of leaves) { const it = itemOfNode(n.id); check(it && calls.some(c => c.label === `W10 ${it.id}`) && calls.some(c => c.label === `W10 ${it.id} trace`), `fixed: ${n.id} の反証が立たない`) }
  check(of(calls, 'W10').filter(c => /^W10 S\d+$/.test(c.label)).length === 14, 'fixed: 臭いの答えの反証が 14 体でない')
  check(of(calls, 'Lines').length === 1 && out.ledger.every(it => it.route === 'report') && out.linesReturned, 'fixed: 線引きの段の返りが台帳に載らない')
  check(calls.some(c => c.label === 'W10 F1'), 'fixed: 直しの案の反証が立たない')
  // 最後の消す目: 1 体が W2 の小さい解き方と台帳の件を受け、候補が要らなくする件に mootIf が付き、見せていない id は数えて外す
  const rm = of(calls, 'Remove')
  check(rm.length === 1 && rm[0].prompt.includes('- D1: one store') && rm[0].prompt.includes('- F1: F |')
    && out.removal.removable[0]?.id === 'R1' && out.removal.growth?.direction === 'grows' && out.counts.repairs.removal.unknown.includes('L999')
    && out.ledger.filter(it => it.mootIf.includes('R1')).length === 1, `fixed: 最後の消す目の入力か記録が違う ${JSON.stringify(out.removal)}`)
  check(out.nodes.every(n => n.status !== 'pending'), 'fixed: 記録に掘り終えていないノードが残る')
}

// 写しの照合の段のコマンドと件数
function fixedQuotes({ out, calls }) {
  // 写しの照合: 1 体が prep の --quotes を打ち、根拠を 1 件ずつ印付きの行の base64 の語で渡す。全部の段が読むだけの決まりを持つ
  const qp = of(calls, 'Quotes')
  const items = qp.flatMap(c => quoteItems(c.prompt))
  // 1 行（here-document はヘッドレスの許しの規則に当たらず拒まれた）。頭の語は base64 の {workdir, base, head, recordDir}
  const qWords = quoteLine(qp[0]?.prompt ?? '').split(' ')
  check(qp.length === 1 && quoteLine(qp[0].prompt).startsWith('bash /p/run-python.sh /p/my-turn-prep.py --quotes --b64 ')
    && !qp[0].prompt.includes('<<') && unb64(qWords[5] ?? '').startsWith('{"workdir":"/w","base":"' + 'b'.repeat(40))
    && qWords.length === 6 + items.length,
    'fixed: 写しの照合のコマンドの形が違う')
  check(items.length > 0 && items.every(x => x.length === 5 && /^[0-9a-f]{8}$/.test(x[4])) && /^[\x00-\x7f]*$/.test(qp[0].prompt.split('```bash')[1]),
    `fixed: 写しの照合の行の形が違う ${JSON.stringify(items.slice(0, 2))}`)
  check(out.counts.quotes.checked === items.length && out.counts.quotes.items === items.length && !out.counts.quotes.dropped.length,
    `fixed: 写しの照合の件数が違う ${JSON.stringify(out.counts.quotes)}`)
  check(calls.filter(c => !c.label.startsWith('W2')).every(c => c.prompt.includes('- Read only.')), 'fixed: 読むだけの決まりの無い段が在る')
}

// W8 の抜けの行き先
function fixedGaps({ out, calls }) {
  // W8: 新しい抜けは区分 8 のルートになり、既に在る問いは seen で落ちる。2 回続けて空で止まる
  const gap = out.nodes.find(n => n.question === 'GAP new')
  check(gap && gap.rootClass === 8 && gap.parents.length === 0, 'fixed: W8 の抜けが区分 8 のルートにならない')
  check(out.gapRounds.length === 3, `fixed: W8 の回数 ${out.gapRounds.length}（抜け 1 回 + 空 2 回）`)
  const outcomes = out.gapRounds[0].gaps.map(g => g.outcome).sort().join(',')
  check(outcomes === 'dug,seen', `fixed: W8 の抜けの行き先 ${outcomes}`)
  check(out.nodes.filter(n => n.question === 'D2 deep').length === 1, 'fixed: seen に在る問いがもう一度掘られた')
}

// 段のモデル・既定の形・件数
function fixedModels({ out, calls }) {
  // 段のモデル・既定の形（roles 無し）・CLAUDE.md の書き足し・W2 に PR を渡さない
  const model = s => of(calls, s)[0]?.opts.model
  check(['W1', 'W6', 'Quotes', 'W4'].every(s => typeof MODELS[s]?.model === 'string' && model(s) === MODELS[s].model), 'fixed: 段のモデルが表と違う')
  check(calls.filter(c => !c.label.startsWith('W2')).every(c => !c.opts.agentType), 'fixed: roles が無いのに agentType が付いた')
  check(of(calls, 'W2')[0].opts.agentType === 'convergence-loops:blind-judge', 'fixed: W2 が blindJudge で立たない')
  check(hasPieces(of(calls, 'W1')[0].prompt, CLAUDE_MD_NOTE), 'fixed: PR が CLAUDE.md を変えたのに書き足しが無い')
  const w2 = of(calls, 'W2')[0].prompt
  check(!w2.includes('Shared rules') && !w2.includes('o/r') && !w2.includes('#7') && !w2.includes('a.py'), 'fixed: W2 に PR か決まりが渡った')
  // 件数
  const st = out.counts.stages
  check(st.W6.started === of(calls, 'W6').length && st.W6.returned === st.W6.started && st.W6.null.length === 0, 'fixed: W6 の件数が合わない')
  check(Object.values(st).every(e => e.empty.length === 0), `fixed: 空のフィールドが数えられた ${JSON.stringify(Object.fromEntries(Object.entries(st).map(([k, e]) => [k, e.empty])))}`)
}

  // roles が在る: 全部の段が agentType 付きで立ち、W2 は roles.W2 が勝ち、CLAUDE.md の書き足しは入らない
async function fixedRoles() {
  const { out: o2, calls: c2 } = await run(baseArgs({ roles: ROLES }), responder({ W6: tree, W8, W1 }))
  check(!o2.stopped, 'fixed/roles: 止まった')
  check(c2.every(c => c.opts.agentType && c.opts.agentType.startsWith('my-turn-')), 'fixed/roles: agentType の無い段が在る')
  check(of(c2, 'W2')[0].opts.agentType === 'my-turn-W2', 'fixed/roles: W2 で roles.W2 が blindJudge に勝たない')
  check(of(c2, 'W10').some(c => c.opts.agentType === 'my-turn-W10fixes') && of(c2, 'W10').some(c => c.opts.agentType === 'my-turn-W10answers'), 'fixed/roles: 反証の役が分かれない')
  check(CLAUDE_MD_NOTE.length > 0 && !of(c2, 'W1')[0].prompt.includes(CLAUDE_MD_NOTE[0]), 'fixed/roles: roles が在るのに書き足しが入った')
}

  // 起動の合図（caller）が無い・違う: /attention:my-turn-deep 以外からの起動なので、1 体も立てずに止まり、訳を 1 行で返す（タスク 839571）
async function fixedCaller() {
  const noCaller = baseArgs(); delete noCaller.caller
  for (const [what, a] of [['合図の無い起動', noCaller], ['合図の値が違う起動', baseArgs({ caller: 'attention:my-turn' })],
    ['args の無い起動', undefined], ['文字列の args で合図の無い起動', JSON.stringify(noCaller)], ['文字列の null の args の起動', 'null']]) {
    const { out: oc, calls: cc } = await run(a, responder())
    check(oc?.stopped === 'caller' && cc.length === 0, `fixed/caller: ${what}で止まらないか、エージェントを立てた ${JSON.stringify(oc?.stopped)} ${cc.length}`)
    check(typeof oc?.message === 'string' && oc.message.length > 0 && !oc.message.includes('\n'), `fixed/caller: ${what}で返す訳が 1 行でない`)
  }
  // ヘッドレスの台本が渡す値と、Workflow が受ける値が同じ
  const py = fs.readFileSync(path.join(ROOT, 'attention/scripts/my-turn-headless.py'), 'utf8')
  const pyCaller = (py.match(/^CALLER = "([^"]*)"/m) ?? [])[1]
  const jsCaller = (SRC.match(/^const CALLER = '([^']*)'/m) ?? [])[1]
  check(jsCaller === 'attention:my-turn-deep' && pyCaller === jsCaller, `fixed/caller: 合図の値が台本と Workflow で違う ${pyCaller} ${jsCaller}`)
}

  // 反証と書いた段が同じモデル: 1 体も立てずに止まる
async function fixedSameModel() {
  const { out: o3, calls: c3 } = await run(baseArgs({ models: { W10answers: { model: 'sonnet' } } }), responder())
  check(o3.stopped && c3.length === 0, 'fixed/same-model: 反証が書いた段と同じモデルでも止まらない')
}

  // W1 が null: その段だけで止まり、件数を返す
async function fixedW1Null() {
  const { out: o5 } = await run(baseArgs(), responder({ W1: () => null }))
  check(o5.stopped === 'W1' && o5.counts.stages.W1.null.length === 1, 'fixed/W1-null: 止まり方が違う')
}

  // 比べる相手にならない: 伏せた問いを足して同じ相手に 1 回だけ問い直す
async function fixedRetryAgain() {
  let n = 0
  const W3 = () => (++n === 1 ? { comparable: false, whyNotComparable: 'generic', diffs: [] } : responder()({ label: 'W3 compare', prompt: '' }))
  const { out: o6, calls: c6 } = await run(baseArgs(), responder({ W3 }))
  check(of(c6, 'W2').length === 2 && of(c6, 'W2')[1].prompt.includes('Where is the truth?'), 'fixed/retry: W2 に伏せた問いで問い直さない')
  check(o6.general.askedAgain && !o6.general.notFound && o6.compare?.diffs?.length === 1, 'fixed/retry: 問い直しの結果が使われない')
}

  // 一般的すぎて比べられず、問い直しは出なかった: 訳は notComparable のまま（notFound にしない）
async function fixedRetryNotComparable() {
  let m = 0
  const W2 = () => (++m === 1 ? responder()({ label: 'W2 general', prompt: '' }) : { general: '', notFound: true })
  const { out: o9 } = await run(baseArgs(), responder({ W2, W3: () => ({ comparable: false, whyNotComparable: 'generic', diffs: [] }) }))
  check(o9.general.askedAgain && o9.general.notFound && o9.general.why === 'notComparable', `fixed/retry: 問い直しが出ない回の訳 ${o9.general.why}`)
}

  // 前の回の base の印（<旧 base7>:path:行）の根拠も、その path を読んだに数える
async function fixedUnread() {
  const W6 = () => leaf('x', { files: ['a.py'], urls: [], evidence: [{ path: 'ddddddd:CLAUDE.md', line: 2, quote: 'q' }] })
  const { calls: cU } = await run(baseArgs(), responder({ W6 }))
  const unreadLine = (of(cU, 'W8')[0]?.prompt ?? '').split('\n').find(l => l.startsWith('Changed files no node')) ?? ''
  check(/\(none\)$/.test(unreadLine), `fixed/unread: 古い base の印の根拠を読んだに数えない ${unreadLine}`)
  // PR が消したファイル（head に無い）は、読めないので読んでいないに数えない。消していないファイルは数える
  const del = baseArgs()
  del.prep = { ...del.prep, changed: [...del.prep.changed, 'gone.py', 'kept.py'], fingerprints: { 'gone.py': 'gone', 'kept.py': 'moved' } }
  const { calls: cD } = await run(del, responder({ W6 }))
  const delLine = (of(cD, 'W8')[0]?.prompt ?? '').split('\n').find(l => l.startsWith('Changed files no node')) ?? ''
  check(!delLine.includes('gone.py') && delLine.includes('kept.py'), `fixed/unread: 消したファイルを読んでいないに数えた ${delLine}`)
}

  // 2 回目の回: 同じ区分の中で、前の回の後に変わったファイルに触れるルートを先にする（path の語の一致で見る）
async function fixedOrder() {
  const W1two = () => ({ ...responder()({ label: 'W1 structure', prompt: '' }),
    selfMade: [{ part: 'P1', files: 'lib/b.py', why: 'w' }, { part: 'P2', files: 'app/[slug]/p.tsx', why: 'w' }, { part: 'P3', files: '[**/w/b.py**](u), x', why: 'w' }, { part: 'P4', files: '__init__.py', why: 'w' }, { part: 'P5', files: 'lib/c.py_', why: 'w' }, { part: 'P6', files: '[id].tsx', why: 'w' }, { part: 'P7', files: 'lib/c.py?、x', why: 'w' }, { part: 'P8', files: '（app/[slug]/p.tsx）を', why: 'w' }, { part: 'P9', files: 'lib/c.pyの', why: 'w' }] })
  const a = baseArgs()
  a.prep = { ...a.prep, priorHead: 'p'.repeat(40), fingerprints: { 'b.py': 'moved', 'a.py': 'moved', 'app/[slug]/p.tsx': 'moved', '__init__.py': 'moved', 'lib/c.py': 'moved', '[id].tsx': 'moved' } }
  const { out: oT } = await run(a, responder({ W1: W1two }))
  const self = oT.nodes.filter(n => n.depth === 0 && /^Self-made part/.test(n.question)).map(n => n.question.slice(16, 18))
  check(self.join(',') === 'P2,P3,P4,P6,P7,P8,P9,P1,P5', `fixed/order: 変わったファイルに触れるルートが先に来ない ${self}`)
}

// 使い回しの検査の元になる引数: 前の回の記録 prior・読んだファイルの指紋が同じ prep の same・差分や根拠のファイルを足した記録を作る手
function reuseFixture(out) {
  const prior = { ...out, nodes: out.nodes }
  const same = baseArgs({ priorRecord: prior })
  same.prep = { ...same.prep, priorHead: 'p'.repeat(40), fingerprints: { 'a.py': 'same' } }
  // 記録のフォルダの差分は数えず、thread（毎回書き直す）を読んだノードは使い回さない
  const withFile = f => ({ ...out, nodes: out.nodes.map(n => ({ ...n, files: [...(n.files ?? []), f] })) })
  // 差分を読んだノードは、差分の本文が前の回と同じとき（prep.diffSame）だけ使い回す
  const allSame = { 'a.py': 'same', 'CLAUDE.md': 'same' }
  const diffArgs = baseArgs({ priorRecord: withFile('/rd/bbbbbbb..ppppppp.diff') })
  diffArgs.prep = { ...same.prep, fingerprints: allSame, diffSame: true, priorRunDiff: 'bbbbbbb..ppppppp.diff' }
  const withEv = (p, line = 0) => ({ ...out, nodes: out.nodes.map(n => ({ ...n, evidence: [...(n.evidence ?? []), { path: p, line, quote: 'q' }] })) })
  const hasEv = (o, p, line) => o.nodes.some(n => (n.evidence ?? []).some(e => e.path === p && e.line === line))
  return { prior, same, withFile, allSame, diffArgs, withEv, hasEv }
}

  // 使い回し: 読んだファイルの指紋が同じなら W6 と W2 を立てない。違えば立てる
async function fixedReuseSame(out) {
  const { same } = reuseFixture(out)
  const { out: o7, calls: c7 } = await run(same, responder({ W6: tree, W8, W1 }))
  check(of(c7, 'W6').length === 0 && of(c7, 'W2').length === 0, `fixed/reuse: 同じ指紋で W6 ${of(c7, 'W6').length} 体・W2 ${of(c7, 'W2').length} 体を立てた`)
  check(o7.nodes.filter(n => n.reused).length === o7.nodes.length, 'fixed/reuse: 使い回しの印が付かない')
  check(of(c7, 'W10').filter(c => /^W10 [LN]\d/.test(c.label)).length === 0, 'fixed/reuse: 使い回した末端の反証をやり直した')
  // 前の回に確かめられなかった判定（unverifiable）は持ち越さず、もう一度反証する
  const shaky = baseArgs({ priorRecord: { ...out, nodes: out.nodes.map(n => (n.verdict ? { ...n, verdict: { ...n.verdict, verdict: 'unverifiable' } } : n)) } })
  shaky.prep = same.prep
  const { calls: c7b } = await run(shaky, responder({ W6: tree, W8, W1 }))
  check(out.nodes.some(n => n.verdict) && of(c7b, 'W10').filter(c => /^W10 [LN]\d/.test(c.label)).length > 0, 'fixed/reuse: 確かめられなかった判定を持ち越した')
}

async function fixedReuseDiff(out) {
  const { diffArgs, withEv, hasEv } = reuseFixture(out)
  // 使い回したノードの差分のファイルは、今の回の 1 本目（本文が同じ）を指し直す。次の回でも使い回せるように
  const { out: o10 } = await run(diffArgs, responder({ W6: tree, W8, W1 }))
  check(o10.nodes.every(n => !(n.files ?? []).includes('/rd/bbbbbbb..ppppppp.diff'))
    && o10.nodes.some(n => (n.files ?? []).includes('/rd/bbbbbbb..hhhhhhh.diff')), 'fixed/reuse: 使い回したノードが前の回の差分のファイルを指したまま')
  // 根拠（evidence の path）に挙げた差分のファイルも、今の回の 1 本目を指し直す
  const evDiff = baseArgs({ priorRecord: withEv('/rd/bbbbbbb..ppppppp.diff', 12) })
  evDiff.prep = diffArgs.prep
  const { out: o10h, calls: c10h } = await run(evDiff, responder({ W6: tree, W8, W1 }))
  check(of(c10h, 'W6').length === 0 && hasEv(o10h, '/rd/bbbbbbb..hhhhhhh.diff', 12) && !hasEv(o10h, '/rd/bbbbbbb..ppppppp.diff', 12), 'fixed/reuse: 根拠の差分の位置を指し直さない')
  // 行の無い在り処（差分のファイルだけ）も、files と同じく今の回の 1 本目を指し直す
  const evBare = baseArgs({ priorRecord: withEv('/rd/bbbbbbb..ppppppp.diff') })
  evBare.prep = diffArgs.prep
  const { out: o10l } = await run(evBare, responder({ W6: tree, W8, W1 }))
  check(hasEv(o10l, '/rd/bbbbbbb..hhhhhhh.diff', 0) && !hasEv(o10l, '/rd/bbbbbbb..ppppppp.diff', 0), 'fixed/reuse: 行の無い根拠の差分を指し直さない')
  // 記録のフォルダの path に $ が在っても（$1・$& は置き換えの印）、そのままの綴りで指し直す
  const dollar = baseArgs({ priorRecord: withEv('/r$1$&d/bbbbbbb..ppppppp.diff', 12) })
  dollar.prep = { ...diffArgs.prep, recordDir: '/r$1$&d', diff: '/r$1$&d/bbbbbbb..hhhhhhh.diff' }
  const { out: o10j } = await run(dollar, responder({ W6: tree, W8, W1 }))
  check(hasEv(o10j, '/r$1$&d/bbbbbbb..hhhhhhh.diff', 12), 'fixed/reuse: $ を含む path を指し直しで崩した')
}

async function fixedReuseVerdict(out) {
  const { same, allSame, diffArgs } = reuseFixture(out)
  // 反証の根拠のファイルが変わった末端は、使い回しても判定を持ち越さず、もう一度反証する
  const vMoved = baseArgs({ priorRecord: { ...out, nodes: out.nodes.map(n => (n.verdict ? { ...n, verdict: { ...n.verdict, evidence: [{ path: 'b.py', line: 3, quote: 'q' }] } } : n)) } })
  vMoved.prep = { ...same.prep, fingerprints: { ...allSame, 'b.py': 'moved' } }
  const { calls: c10k } = await run(vMoved, responder({ W6: tree, W8, W1 }))
  check(of(c10k, 'W6').length === 0 && of(c10k, 'W10').filter(c => /^W10 [LN]\d/.test(c.label)).length > 0, 'fixed/reuse: 反証の根拠が変わったのに判定を持ち越した')
  // 持ち越した判定の根拠が差分のファイルを指すときも、今の回の 1 本目を指し直す（次の回も持ち越せるように）
  const vDiff = baseArgs({ priorRecord: { ...out, nodes: out.nodes.map(n => (n.verdict ? { ...n, verdict: { ...n.verdict, evidence: [{ path: '/rd/bbbbbbb..ppppppp.diff', line: 5, quote: 'q' }] } } : n)) } })
  vDiff.prep = diffArgs.prep
  const { out: o10v, calls: c10v } = await run(vDiff, responder({ W6: tree, W8, W1 }))
  const vAts = o10v.nodes.flatMap(n => (n.verdict?.evidence ?? []).map(e => `${e.path}:${e.line}`))
  check(of(c10v, 'W10').filter(c => /^W10 [LN]\d/.test(c.label)).length === 0 && vAts.includes('/rd/bbbbbbb..hhhhhhh.diff:5')
    && !vAts.includes('/rd/bbbbbbb..ppppppp.diff:5'), `fixed/reuse: 持ち越した判定の根拠の差分を指し直さない ${vAts}`)
}

async function fixedReuseGeneral(out) {
  const { same } = reuseFixture(out)
  // 使い回した一般の構造は、それを出した問い（2 問目の答えなら 2 問とも）と問い直しの印を持ち越す
  const genArgs = baseArgs({ priorRecord: { ...out, general: { ...out.general, questions: ['Q1', 'Q2'], askedAgain: true } } })
  genArgs.prep = same.prep
  const { out: o10q, calls: c10q } = await run(genArgs, responder({ W6: tree, W8, W1 }))
  check(of(c10q, 'W2').length === 0 && JSON.stringify(o10q.general.questions) === '["Q1","Q2"]' && o10q.general.askedAgain === true,
    `fixed/reuse: 使い回した一般の構造の問いが違う ${JSON.stringify(o10q.general)}`)
}

async function fixedReuseTable(out) {
  const { prior, same, withFile, allSame, diffArgs, withEv } = reuseFixture(out)
  // 前の回の記録・prep の組ごとに、W6 を立てて掘り直すか（redig）を表から回す。W2 を見る場面は、立てる体数も見る
  const changed = { ...same.prep, fingerprints: { 'a.py': 'moved' } }
  for (const [what, priorRecord, prep, redig, w2, extra = {}] of [
    ['指紋が変わった', prior, changed, true],
    ['前の回の head が無い', prior, { ...changed, priorHeadMissing: true }, true, 1],
    // 記録のフォルダの差分は、本文が前の回と同じとき（prep.diffSame）だけ使い回す
    ['記録のフォルダの差分を読んだだけ', withFile('/rd/bbbbbbb..ppppppp.diff'), diffArgs.prep, false],
    ['差分の本文が変わり、差分を読んだ', withFile('/rd/bbbbbbb..ppppppp.diff'), { ...same.prep, fingerprints: allSame, diffSame: false }, true],
    // 前の回の 2 本目の差分（その前の回の後に足された物）は、本文が同じでも使い回さない
    ['前の回の 2 本目の差分を読んだ', withFile('/rd/aaaaaaa..ppppppp.diff'), diffArgs.prep, true],
    // main の clone の記録のフォルダ（<top>/.git/…）を相対の path で挙げても、差分のファイルとして扱う
    ['相対の path で差分のファイルを読んだ', withFile('sub/../.git/./attention/my-turn/bbbbbbb..ppppppp.diff'),
      { ...same.prep, recordDir: '/w/.git/attention/my-turn', fingerprints: allSame, diffSame: true, priorRunDiff: 'bbbbbbb..ppppppp.diff' }, false],
    // 根拠に挙げただけのファイル（files に無い）も読んだ物に数える
    ['根拠に挙げたファイルが変わった', withEv('b.py', 10), { ...same.prep, fingerprints: { ...allSame, 'b.py': 'moved' } }, true],
    ['URL を根拠にし、parts の差分が変わった', { ...out, nodes: out.nodes.map(n => ({ ...n, urls: ['https://x'], parts: ['/rd/bbbbbbb..ppppppp.diff'] })) },
      { ...same.prep, fingerprints: allSame, diffSame: false }, true],
    // GitHub の issue・PR・検索に頼った答え（gh で読んだ今の状態）は、ファイルが同じでも使い回さない
    ...['https://github.com/o/r/pull/9', 'https://github.com/search?q=x'].map(u => [`${u} に頼った`,
      { ...out, nodes: out.nodes.map(n => ({ ...n, urls: [u] })) }, { ...same.prep, fingerprints: allSame }, true]),
    // ./ や .. を含む path も、prep と同じく畳んで指紋を引く
    ['lib/../a.py を読んだ', withFile('lib/../a.py'), { ...same.prep, fingerprints: allSame }, false],
    // Windows の共有フォルダ（//srv/share/w）の作業場でも、頭の // を残して指紋を引く
    ['// で始まる作業場の path を読んだ', withFile('//srv/share/w/a.py'), { ...same.prep, fingerprints: allSame }, false, undefined, { workdir: '//srv/share/w' }],
    ['thread（毎回書き直す）を読んだ', withFile('/rd/7-thread.md'), { ...same.prep }, true],
    // 形の違う記録（版 1: checked の中の files・evidence の at）は使い回さず、掘り直す
    ['版 1 の記録', { ...out, version: 1 }, same.prep, true, 1],
  ]) {
    const a = baseArgs({ priorRecord, ...extra })
    a.prep = prep
    const { calls: c } = await run(a, responder({ W6: tree, W8, W1 }))
    const w6 = of(c, 'W6').length
    check((w6 > 0) === redig, `fixed/reuse: ${what}: ${redig ? '掘り直すはずが使い回した' : '使い回すはずが掘り直した'}（W6 ${w6} 体）`)
    if (w2 !== undefined) check(of(c, 'W2').length === w2, `fixed/reuse: ${what}: W2 が ${of(c, 'W2').length} 体（${w2} 体のはず）`)
  }
}

export async function caseFixed() {
  const first = await fixedRun()
  fixedBasics(first)
  fixedAncestors(first)
  fixedLedger(first)
  fixedQuotes(first)
  fixedGaps(first)
  fixedModels(first)
  await fixedRoles()
  await fixedCaller()
  await fixedSameModel()
  await fixedW1Null()
  await fixedRetryAgain()
  await fixedRetryNotComparable()
  await fixedUnread()
  await fixedOrder()
  await fixedReuseSame(first.out)
  await fixedReuseDiff(first.out)
  await fixedReuseVerdict(first.out)
  await fixedReuseGeneral(first.out)
  await fixedReuseTable(first.out)
}

// ---- 2. 子を 2 つずつ返し続け、W8 も抜けを返し続ける ----
export async function caseGrow() {
  let k = 0
  const W6 = call => split(nodeId(call.prompt), [`grow ${++k}`, `grow ${++k}`])
  const W8 = () => ({ gaps: [{ question: `gap ${++k}`, why: 'w', where: '' }, { question: `gap ${++k}`, why: 'w', where: '' }], reason: '' })
  const { out, calls } = await run(baseArgs({ limits: { nodes: 10 } }), responder({ W6, W8 }))
  check(of(calls, 'W6').length <= 10, `grow: W6 の体数 ${of(calls, 'W6').length} が上限 10 を越えた`)
  check(out.counts.nodesUsed === of(calls, 'W6').length, 'grow: nodesUsed が W6 の体数と合わない')
  const cut = out.nodes.filter(n => n.note === 'not dug: node cap')
  check(cut.length > 0 && cut.every(n => n.status === 'unverified'), 'grow: 上限で掘らなかった問いが未確認で返らない')
  check(out.counts.notSeen.cut.length === cut.length, 'grow: 掘らなかった問いの数が件数に出ない')
  check(out.nodes.filter(n => n.parents.length === 0 && n.rootClass < 8).every(n => n.dependsOnUnverified), 'grow: 未確認の上に乗るルートに印が付かない')
  const last = out.gapRounds.at(-1)
  check(last?.gaps.length && last.gaps.every(g => g.outcome === 'cut') && out.counts.notSeen.gapsAfterCap.length === 2, 'grow: 上限の後の W8 の抜けが未確認で返らない')
  check(out.version === 3 && out.nodes.length > 0, 'grow: 記録が返らない')
  check(of(calls, 'Remove').length === 1 && out.removal.returned, 'grow: ノードの上限に当たった回で最後の消す目が回らない')
}

// ---- 3. 違う親が同じ問いを返す ----
export async function caseSame() {
  const W6 = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (q.startsWith('[s11.2]') || q.startsWith("The PR's structure differs")) return split(id, ['SAME'])
    return leaf(id)
  }
  const { out, calls } = await run(baseArgs(), responder({ W6 }))
  const same = out.nodes.filter(n => n.question === 'SAME')
  check(same.length === 1 && same[0].parents.length === 2, 'same: 同じ問いが 1 つの束にならない')
  check(of(calls, 'W6').filter(c => nodeQ(c.prompt) === 'SAME').length === 1, 'same: 同じ問いを 2 回掘った')
  const r = out.counts.repairs
  check(!r.clusterMissing.length && !r.clusterDuplicate.length && !r.clusterUnknown.length, `same: 束の照合が通らない ${JSON.stringify(r)}`)
  // W7 が子を落とす・二重に置く・知らない id を書く: 照合が直して件数に出す
  const W7 = call => {
    const ids = w7Items(call.prompt).map(x => x[0])
    return { clusters: [{ key: 'SAME', question: 'SAME', members: `${ids[0]}, ${ids[0]}, q999` }], dropped: [] }
  }
  // 完全に同じ文の 2 つ目はコードが束ねて W7 に届かないので、2 つ目の親は言い替えた問いを返す
  const W6b = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (q.startsWith('[s11.2]')) return split(id, ['SAME'])
    if (q.startsWith("The PR's structure differs")) return split(id, ['SAME, reworded'])
    return leaf(id)
  }
  const { out: o2 } = await run(baseArgs(), responder({ W6: W6b, W7 }))
  const r2 = o2.counts.repairs
  check(r2.clusterMissing.length === 1 && r2.clusterDuplicate.length === 1 && r2.clusterUnknown.length === 1, `same: 束の崩れが件数に出ない ${JSON.stringify(r2)}`)
}

// ---- 6 の割り当て: script の allot をそのまま取り出して回す ----
export async function caseAllot() {
  const m = SRC.match(/function allot\([\s\S]*?\n}\n/)
  check(!!m, 'allot: script に allot が無い')
  if (!m) return
  const WEIGHT = { big: 3, medium: 2, small: 1 }
  const byId = new Map()
  const mk = (id, rootIdx, order) => { const n = { id, rootIdx, order, parents: [] }; byId.set(id, n); return n }
  mk('p1', 0, 0); mk('p2', 1, 1)
  const rootIdx = n => n.rootIdx ?? 0
  const allot = new Function('byId', 'WEIGHT', 'rootIdx', `${m[0]}; return allot`)(byId, WEIGHT, rootIdx)
  let o = 10
  const kid = (parents, weight) => ({ id: `c${o}`, order: o++, parents, weight })
  const p1 = [...Array(6)].map(() => kid(['p1'], 'big')).concat([...Array(3)].map(() => kid(['p1'], 'small')))
  const p2 = [...Array(6)].map(() => kid(['p2'], 'medium'))
  // 設計 6 の例: 残り 12、p1 に 9、p2 に 6 → 6 ずつ、p1 の small 3 つを切る
  const r = allot([...p2, ...p1], 12)
  check(r.kept.length === 12 && r.cut.length === 3 && r.cut.every(n => n.weight === 'small' && n.parents[0] === 'p1'), `allot: 設計 6 の例と違う（cut ${r.cut.map(n => n.weight)}）`)
  // 余りは次の親へ: p1 に 3、p2 に 9、残り 12 → 全部
  const r2 = allot([...p1.slice(0, 3), ...[...Array(9)].map(() => kid(['p2'], 'small'))], 12)
  check(r2.kept.length === 12 && r2.cut.length === 0, 'allot: 親の余りが次の親へ回らない')
  // 親を 2 つ持つ問いは先のルートの親の分に数え、同じ重さなら先に残る
  const both = kid(['p2', 'p1'], 'small')
  const r3 = allot([both, ...[...Array(3)].map(() => kid(['p1'], 'small')), ...[...Array(2)].map(() => kid(['p2'], 'small'))], 4)
  check(r3.kept.includes(both) && r3.kept.filter(n => n.parents[0] === 'p2' && n !== both).length === 2, 'allot: 親を 2 つ持つ問いが先のルートの親の分に数えられない')
}

// ---- 4. 飛ばしを混ぜる ----
export async function caseSkips() {
  let firstLeaf = true
  const over = {
    W1: () => ({ structure: 'S', kind: 'K', mechanisms: [{ mechanism: 'M', premise: 'P' }], selfMade: [], extraSmells: [], hiddenChoices: [], noParts: false, noPartsReason: '' }),
    'W4 smell 2': () => null,
    'W4 smell 3': () => ({ verdict: 'none', answer: '', evidence: [{ path: 'a.py', line: 1, quote: '' }] }),
    W6: call => {
      const id = nodeId(call.prompt), q = nodeQ(call.prompt)
      if (q.startsWith('World')) return null
      if (firstLeaf) { firstLeaf = false; return leaf(id, { evidence: [], answer: 'bad \u001b[31mred‮ flip' }) }
      return leaf(id)
    },
    W8: () => ({ gaps: [], reason: '' }),
    W9: () => ({ fixes: [], groups: [], searched: '', outside: [] }),
    W10: () => null,
  }
  const { out, calls } = await run(baseArgs({ unread: ['big.bin'] }), responder(over))
  const st = out.counts.stages
  const has = (s, label, field) => st[s]?.empty.some(e => e.label === label && e.field === field)
  check(of(calls, 'W4').filter(c => c.label.startsWith('W4 smell')).length === 5 && of(calls, 'W4').length === 11, 'skips: W1 が臭いを足さないのに W4 の 5 問と 6 つの目が全部立たない')
  check(st.W4.null.includes('W4 smell 2'), 'skips: W4 の null が件数に出ない')
  check(has('W4', 'W4 smell 3', 'answer'), 'skips: W4 の空の answer が件数に出ない')
  check(has('W1', 'W1 structure', 'selfMade'), 'skips: 訳の無い空の selfMade が件数に出ない')
  check(st.W6.empty.some(e => e.field === 'evidence'), 'skips: 根拠の無い末端が件数に出ない')
  check(st.W6.null.length >= 1 && out.counts.notSeen.nullNodes.length === st.W6.null.length, 'skips: 返らなかったノードが見られなかった物に出ない')
  check(out.nodes.filter(n => n.note.startsWith('not seen')).every(n => n.status === 'unverified'), 'skips: 返らなかったノードが未確認にならない')
  check(has('W8', 'W8 round 1', 'gaps') && has('W8', 'W8 round 1', 'reason'), 'skips: 訳の無い「抜けなし」が件数に出ない')
  check(has('W9', 'W9 fixes', 'fixes') && has('W9', 'W9 fixes', 'searched'), 'skips: W9 の空が件数に出ない')
  check(out.counts.allNull.includes('W10'), 'skips: 全部 null の段が分けて返らない')
  check(!out.counts.allNull.includes('W6'), 'skips: 一部だけ null の段を全部 null に数えた')
  check(out.counts.seenUndecided && out.counts.notSeen, 'skips: 見られなかった物と見て決まらない物が分かれない')
  const bad = out.nodes.find(n => String(n.answer).startsWith('bad'))
  check(bad && !/[\u001b‮]/.test(bad.answer), 'skips: 制御の字が消えない')
  check(of(calls, 'W8')[0].prompt.includes('big.bin'), 'skips: 会話が読めなかった物が W8 に渡らない')
}

// ---- 返す形の自己矛盾と、表の旧の文の行き先 ----
export async function caseSchema() {
  const { calls } = await run(baseArgs(), responder())
  const seen = new Set(calls.map(c => c.opts.schema).filter(Boolean))
  check(seen.size >= 9, `schema: 返す形の種類 ${seen.size}`)
  for (const s of seen) for (const p of schemaProblems(s)) fails.push(`schema: ${p}`)
  check(!/Date\.now\(\)|Math\.random\(\)|new Date\(\)/.test(SRC.replace(/\/\/.*$/gm, '')), 'schema: Date.now か Math.random を使っている')
}
export async function caseMap() {
  const map = JSON.parse(fs.readFileSync(path.join(ROOT, 'tests/my-turn-dig-map.json'), 'utf8'))
  const norm = t => t.replace(/\s+/g, '')
  const joined = norm(map.sentences.map(e => e.ja).join(''))
  check(crypto.createHash('sha256').update(joined).digest('hex') === map.sha256, 'map: 文を繋いだ物が旧の手順 6〜15 と違う')
  try {
    const [rev, file] = map.source.split(':')
    const old = execFileSync('git', ['-C', ROOT, 'show', `${rev}:${file}`], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).split('\n')
    const a = old.findIndex(l => l.startsWith('6. ')), b = old.findIndex(l => l.startsWith('16. '))
    const block = old.slice(a, b).filter(l => l.trim() && !l.startsWith('###')).join('')
    check(crypto.createHash('sha256').update(norm(block)).digest('hex') === map.sha256, 'map: source の旧の手順と sha256 が合わない')
  } catch { /* 浅い clone で source の commit が無い: sha256 の照合だけにする */ }
  const ids = new Set()
  for (const e of map.sentences) {
    check(!ids.has(e.id), `map: id ${e.id} が二重`)
    ids.add(e.id)
    if (e.to === 'js') check(SRC.includes(`[${e.id}]`), `map: ${e.id} の印が script に無い`)
    else if (e.to === 'md') check(fs.readFileSync(path.join(ROOT, e.file), 'utf8').includes(e.find), `map: ${e.id} の字「${e.find}」が ${e.file} に無い`)
    else if (e.to === 'dropped') check(!!e.why && !SRC.includes(`[${e.id}]`), `map: 外した ${e.id} に訳が無いか、script に印が残る`)
    else fails.push(`map: ${e.id} の to が知らない値 ${e.to}`)
  }
  for (const t of SRC.matchAll(/\[(s\d+\.\d+)\]/g)) check(map.sentences.some(e => e.id === t[1] && e.to === 'js'), `map: script の印 ${t[1]} が表に無い`)
}
