// my-turn-dig-dry.mjs の部品: 確かめていない子に乗るノードと、W7 の前のコードの重複落とし（rests・dedup）。
// 入口は tests/my-turn-dig-dry.mjs、共有の道具は tests/my_turn_dig_dry_fixtures.mjs。
import os from 'node:os'
import {
  check,
  run,
  baseArgs,
  nodeId,
  nodeQ,
  leaf,
  child,
  split,
  byText,
  w7Items,
  idOf,
  responder,
  of,
  isRootQ,
} from './my_turn_dig_dry_fixtures.mjs'

const isRoot = isRootQ

// W7 の 1 回の答えを組む（同じ問いを束ねた物と落とした物が並ぶ・束の key が短い正規の語・key が祖先で問いの文が別のノード）。sameBatch と canon が使う
const foldW7 = shape => call => {
  const items = w7Items(call.prompt)
  if (items.some(([, q]) => q === 'P1 q')) {   // depth 1
    const r = byText(items.filter(([, q]) => q !== 'Is X safe'))
    r.clusters.push({ key: 'canon k', question: 'Is X safe', members: items.filter(([, q]) => q === 'Is X safe').map(([id]) => id).join(', ') })
    return r
  }
  // 完全に同じ文はコードが先に束ねて W7 に届かないので、W7 が束の key（'SAME q'）と同じ文の問いを落とす形で見る
  if (shape === 'sameBatch') return { clusters: [{ key: 'SAME q', question: 'SAME q', members: idOf(items, 'SAME q (P1)') }], dropped: [{ id: idOf(items, 'SAME q'), why: 'already asked' }] }
  return byText(items)
}

// W7 の文に載る、木に在る問いの key の行（"- <key>"）の並び。canon と knownOrder が使う
const knownOf = prompt => (prompt.split('Questions already in the tree (keys):\n')[1] ?? '').split('\n\n')[0].split('\n')

// A q・B q・M x を根の子に持つ木（answerOrder と laterMerge が使う）
const W6ord = call => {
  const id = nodeId(call.prompt), q = nodeQ(call.prompt)
  if (isRoot(q)) return split(id, ['A q', 'B q', 'M x'])
  if (q === 'A q') return split(id, ['P'])
  if (q === 'M x') return split(id, ['Mm'])
  if (q === 'P') return split(id, ['px'])
  if (q === 'Mm') return split(id, ['mx'])
  return leaf(id)
}

// 束ねで既に在るノードに畳まれた問い K の親が、確かめていない物に乗る（U の下が直接か、V を挟むか）
async function restsFoldedChild() {
  const tree = uDirect => call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['D1 shared'])
    if (q === 'D1 shared') return split(id, ['U mid', 'K mid'])
    if (q === 'U mid') return uDirect ? leaf(id, { status: 'unverified', evidence: [] }) : split(id, ['V deep'])
    if (q === 'K mid') return split(id, ['U mid'])
    if (q === 'V deep') return leaf(id, { status: 'unverified', evidence: [] })
    return leaf(id)
  }
  for (const uDirect of [false, true]) {
    const { out } = await run(baseArgs(), responder({ W6: tree(uDirect) }))
    const k = out.nodes.find(n => n.question === 'K mid'), u = out.nodes.find(n => n.question === 'U mid')
    check(k && u && u.alsoFrom.includes(k.id), `rests(${uDirect}): K の問いが U に畳まれない`)
    check(k?.dependsOnUnverified && out.restsOnUnverified.includes(k.id), `rests(${uDirect}): 畳んだ問いの親が確かめていない物に乗らない`)
    check(k?.status === 'split', `rests(${uDirect}): 既に在るノードに畳まれた子しか持たない split を、掘られていない物にした ${k?.status}`)
  }
}

async function restsSplitWithoutChildren() {
  // 分けたのに使える子の問いが 1 つも無い（howParentChanges が空）: 末端でないので反証も通らない。確かめていない物にする
  const W6 = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['D1 shared'])
    if (q === 'D1 shared') return leaf(id, { status: 'split', evidence: [], children: [{ question: 'Q', howParentChanges: '', weight: 'big', where: '' }] })
    return leaf(id)
  }
  const { out } = await run(baseArgs(), responder({ W6 }))
  const d1 = out.nodes.find(n => n.question === 'D1 shared')
  check(d1?.status === 'unverified' && out.counts.seenUndecided.unverifiedNodes.includes('D1 shared'), `rests: 子の無い split が確かめていない物にならない ${d1?.status}`)
  check(d1 && d1.parents.length > 0 && d1.parents.every(id => out.restsOnUnverified.includes(id)), 'rests: 子の無い split の親が確かめていない物に乗らない')
}

async function restsChildDropped() {
  // 子が W7 で全部落ちた・自分の問いを繰り返した: どちらも子の問いが掘られず、問いが開いたまま
  // droppedBefore: W7 drops 'X drop' at depth 1 only; at depth 2 W7 clusters it, so it is dug (a past drop does not block)
  const dropW7 = once => {
    let n = 0
    return call => {
      const items = w7Items(call.prompt), drop = !once || n++ === 0
      const r = byText(items.filter(([, q]) => !(drop && q === 'X drop')))
      r.dropped = items.filter(([, q]) => drop && q === 'X drop').map(([id]) => ({ id, why: 'needs no digging' }))
      return r
    }
  }
  const shapes = { dropped: ['D1 shared'], droppedBefore: ['D1 shared', 'X drop'], self: ['D1 shared'] }
  for (const [name, roots] of Object.entries(shapes)) {
    const W6s = call => {
      const id = nodeId(call.prompt), q = nodeQ(call.prompt)
      if (isRoot(q)) return split(id, roots)
      if (q === 'D1 shared') return split(id, [name === 'self' ? 'D1 shared' : 'X drop'])
      return leaf(id)
    }
    const { out: o } = await run(baseArgs(), responder({ W6: W6s, W7: dropW7(name === 'droppedBefore') }))
    const n = o.nodes.find(x => x.question === 'D1 shared')
    if (name === 'droppedBefore') {
      const x = o.nodes.find(y => y.question === 'X drop')
      check(n?.status === 'split' && x?.parents.includes(n.id), `rests(droppedBefore): 前に落とした問いを W7 が束ねても掘らない ${n?.status}`)
      continue
    }
    check(n?.status === 'unverified' && o.counts.seenUndecided.unverifiedNodes.includes('D1 shared'), `rests(${name}): 子の問いが掘られない split が確かめていない物にならない ${n?.status}`)
    check(n && n.parents.every(id => o.restsOnUnverified.includes(id)), `rests(${name}): その親が確かめていない物に乗らない`)
    check(n && !n.alsoFrom.includes(n.id), `rests(${name}): 自分の問いに自分を畳んだ`)
  }
}

async function restsAncestorRepeat() {
  // 子が祖先（親の親）の問いを繰り返す: 輪を作らずに件数に出す。親の答えは上でまだ開いている問いに乗るので、ほかに
  // 掘った子が在っても（split のまま）確かめていない物に乗る
  for (const other of [false, true]) {
    const W6a = call => {
      const id = nodeId(call.prompt), q = nodeQ(call.prompt)
      if (isRoot(q)) return split(id, ['D1 shared'])
      if (q === 'D1 shared') return split(id, ['E mid'])
      if (q === 'E mid') return split(id, other ? ['D1 shared', 'F new'] : ['D1 shared'])
      return leaf(id)
    }
    const { out: o } = await run(baseArgs(), responder({ W6: W6a }))
    const d1 = o.nodes.find(x => x.question === 'D1 shared'), e = o.nodes.find(x => x.question === 'E mid')
    check(d1 && e && !d1.alsoFrom.includes(e.id), `rests(ancestor ${other}): 祖先の問いに畳んで親子の輪を作った`)
    check(e?.status === (other ? 'split' : 'unverified') && e?.dependsOnUnverified && d1?.dependsOnUnverified && o.counts.repairs.foldIntoOwnLine.length === 1,
      `rests(ancestor ${other}): 祖先の問いを繰り返した子が件数と印に出ない ${e?.status} ${JSON.stringify(o.counts.repairs.foldIntoOwnLine)}`)
  }
}

async function restsKnownDropped() {
  // 木に在る問いの完全な繰り返しは W7 の前にコードが畳む（dropKnown: W7 は 1 回だけ）。言い替えを W7 が束ね、束の key が
  // 落とした問いで問いの文がノードの在る問い（keyDropped: W7 は 2 回）も、そのノードに畳む
  for (const shape of ['dropKnown', 'keyDropped']) {
    let w7 = 0
    const W7k = call => {
      const items = w7Items(call.prompt)
      if (w7++ === 0) {
        const r = byText(items.filter(([, q]) => q !== 'X drop'))
        r.dropped = items.filter(([, q]) => q === 'X drop').map(([id]) => ({ id, why: 'needs no digging' }))
        return r
      }
      if (shape === 'dropKnown') return { clusters: [], dropped: items.map(([id]) => ({ id, why: 'already asked' })) }
      return { clusters: [{ key: 'X drop', question: 'A known', members: items.map(([id]) => id).join(', ') }], dropped: [] }
    }
    const W6k = call => {
      const id = nodeId(call.prompt), q = nodeQ(call.prompt)
      if (isRoot(q)) return split(id, ['D1 shared', 'A known', 'X drop'])
      if (q === 'D1 shared') return split(id, [shape === 'dropKnown' ? 'A known' : 'A known again'])
      return leaf(id)
    }
    const { out: o, logs } = await run(baseArgs(), responder({ W6: W6k, W7: W7k }))
    const d1 = o.nodes.find(x => x.question === 'D1 shared'), a = o.nodes.find(x => x.question === 'A known')
    check(logs.some(l => l.startsWith(`W7 depth 2: ${shape === 'dropKnown' ? 1 : 0} of 1 `)), `rests(${shape}): 畳んだ数（0 の回も）を log() に出さない ${JSON.stringify(logs)}`)
    check(d1?.status === 'split' && a?.alsoFrom.includes(d1.id) && w7 === (shape === 'dropKnown' ? 1 : 2),
      `rests(${shape}): ノードの在る問いに畳まず、split を掘られていない物にした（W7 ${w7} 回） ${d1?.status}`)
  }
}

async function restsSameBatch() {
  // W7 の 1 回の答えの中で、同じ問いを束ねた物と落とした物が並ぶ・束の key が短い正規の語・key が祖先で問いの文が別のノード
  const W6f = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['P1 q', 'P2 q', 'Is X safe', 'Y other'])
    if (q === 'P1 q') return split(id, ['SAME q (P1)'], 'small')
    if (q === 'P2 q') return split(id, ['SAME q'])
    return leaf(id)
  }
  const { out: of1 } = await run(baseArgs(), responder({ W6: W6f, W7: foldW7('sameBatch') }))
  const sq = of1.nodes.find(x => x.question === 'SAME q'), p1 = of1.nodes.find(x => x.question === 'P1 q'), p2 = of1.nodes.find(x => x.question === 'P2 q')
  // 落とした方も束の一員にする: 親は parents に入り、重さも束に数える（W6 の道と割り当てに効く）
  check(sq && p1?.status === 'split' && p2?.status === 'split' && sq.parents.includes(p2.id) && sq.weight === 'big' && of1.counts.repairs.droppedKnown.length === 1,
    `rests(sameBatch): 同じ答えの中で落とした同じ問いが、束ねた問いを止めた ${p1?.status} ${p2?.status} ${JSON.stringify(of1.counts.repairs.droppedKnown)}`)
}

async function restsCanonKey() {
  // 短い key で作ったノードも、問いの文で当たる（次の段の子が同じ文で問う）
  const W6c = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['P1 q', 'Is X safe'])
    if (q === 'P1 q') return split(id, ['Is X safe', 'Z other'])   // 'Is X safe' はコードが畳み、W7 は 'Z other' で呼ばれる
    return leaf(id)
  }
  const { out: of2, calls: calls2 } = await run(baseArgs(), responder({ W6: W6c, W7: foldW7('canon') }))
  const xs = of2.nodes.filter(x => x.question === 'Is X safe'), p1c = of2.nodes.find(x => x.question === 'P1 q')
  // W7 には短い key の問いの文も、別の key として見せる（新しい問いを文で既に在るノードに当てられるように）
  const shown = calls2.some(c => c.label.startsWith('W7') && ['- canon k', '- is x safe'].every(k => knownOf(c.prompt).includes(k)))
  check(shown && xs.length === 1 && xs[0].key === 'canon k' && xs[0].alsoFrom.includes(p1c?.id) && p1c?.status === 'split',
    `rests(canon): 短い key のノードに問いの文で当たらない ${JSON.stringify(xs.map(x => [x.key, x.alsoFrom]))} ${p1c?.status}`)
}

async function restsKeyAncestor() {
  // key が祖先の問い、問いの文が別のノード: W7 は 2 つを同じ問いと言ったので、自分の筋の繰り返しに数え、輪にしない
  const W6y = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['D1 shared', 'Y other'])
    if (q === 'D1 shared') return split(id, ['Z'])
    return leaf(id)
  }
  const W7y = call => {
    const items = w7Items(call.prompt)
    if (items.some(([, q]) => q === 'Z')) return { clusters: [{ key: 'D1 shared', question: 'Y other', members: items.map(([id]) => id).join(', ') }], dropped: [] }
    return byText(items)
  }
  const { out: of3 } = await run(baseArgs(), responder({ W6: W6y, W7: W7y }))
  const y = of3.nodes.find(x => x.question === 'Y other'), d1y = of3.nodes.find(x => x.question === 'D1 shared')
  check(y && d1y && !y.alsoFrom.includes(d1y.id) && d1y.dependsOnUnverified && of3.counts.repairs.foldIntoOwnLine.length === 1,
    `rests(keyAncestor): 祖先と同じと言われた問いを、別のノードに乗せた ${d1y?.status} ${JSON.stringify(of3.counts.repairs.foldIntoOwnLine)}`)
}

async function restsPerParent() {
  // key と問いの文が別々のノードに当たる束: 親ごとに決める（P1 x は A q の下なので自分の筋の繰り返し、
  // P2 x は Z q の下なので両方へ）
  const W6p = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['A q', 'B q', 'Z q'])
    if (q === 'A q') return split(id, ['P1 x'])
    if (q === 'Z q') return split(id, ['P2 x'])
    if (q === 'P1 x') return split(id, ['C1'])
    if (q === 'P2 x') return split(id, ['C2'])
    return leaf(id)
  }
  const W7p = call => {
    const items = w7Items(call.prompt)
    if (items.some(([, q]) => q === 'C1')) return { clusters: [{ key: 'A q', question: 'B q', members: items.map(([id]) => id).join(', ') }], dropped: [] }
    return byText(items)
  }
  const { out: of4 } = await run(baseArgs(), responder({ W6: W6p, W7: W7p }))
  const pn = q => of4.nodes.find(x => x.question === q)
  const own4 = of4.counts.repairs.foldIntoOwnLine
  check(pn('P1 x') && pn('P1 x').dependsOnUnverified && pn('P2 x')?.status === 'split' && ['A q', 'B q'].every(q => !pn(q)?.alsoFrom.includes(pn('P1 x').id))
    && ['A q', 'B q'].every(q => pn(q)?.alsoFrom.includes(pn('P2 x')?.id)) && own4.length === 1 && own4[0].startsWith(`${pn('P1 x').id}:`) && own4[0].endsWith(`(${pn('A q')?.id})`),
    `rests(perParent): 親ごとに畳める方を選ばない ${JSON.stringify(of4.counts.repairs.foldIntoOwnLine)}`)
}

async function restsTwice() {
  // 同じ親の 2 つの束が同じ問いに当たっても、親を alsoFrom に二重に足さない
  const W7d = call => {
    const items = w7Items(call.prompt), twice = items.filter(([, q]) => q.startsWith('TWICE'))
    const r = byText(items.filter(([, q]) => !q.startsWith('TWICE')))
    r.clusters.push(...twice.map(([id]) => ({ key: 'TWICE', question: 'TWICE', members: id })))
    return r
  }
  const W6d = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['D1 shared'])
    if (q === 'D1 shared') return split(id, ['TWICE a', 'TWICE b'])
    return leaf(id)
  }
  const { out: od } = await run(baseArgs(), responder({ W6: W6d, W7: W7d }))
  const tw = od.nodes.find(x => x.question === 'TWICE')
  check(tw && !tw.alsoFrom.some(id => tw.parents.includes(id)) && new Set(tw.alsoFrom).size === tw.alsoFrom.length, `rests: 親を alsoFrom に二重に足した ${JSON.stringify(tw && [tw.parents, tw.alsoFrom])}`)
}

async function restsSameKey() {
  // 1 回の答えの中で同じ key の束が 2 つ: 1 つのノードにし、どちらの親と重さも数える
  const W6s = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['P1 q', 'P2 q'])
    if (q === 'P1 q') return split(id, ['K one'], 'small')
    if (q === 'P2 q') return split(id, ['K two'])
    return leaf(id)
  }
  const W7s = call => {
    const items = w7Items(call.prompt)
    if (!items.some(([, q]) => q.startsWith('K '))) return byText(items)
    return { clusters: items.map(([id]) => ({ key: 'K q', question: 'K q', members: id })), dropped: [] }
  }
  const { out: os } = await run(baseArgs(), responder({ W6: W6s, W7: W7s }))
  const ks = os.nodes.filter(x => x.question === 'K q'), sp = ['P1 q', 'P2 q'].map(q => os.nodes.find(x => x.question === q)?.id)
  check(ks.length === 1 && sp.every(id => ks[0].parents.includes(id)) && ks[0].weight === 'big' && !ks[0].alsoFrom.length,
    `rests(sameKey): 同じ key の 2 つの束の親と重さを 1 つのノードに数えない ${JSON.stringify(ks.map(x => [x.parents, x.alsoFrom, x.weight]))}`)
}

async function restsBridge() {
  // 2 つの束を橋渡しする束（key が片方、問いの文がもう片方）: 3 つを 1 つのノードにし（W7 が先に挙げた束の問いを掘る）、
  // どの束の key でも後で当たる
  const W6b = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['P1 q', 'P2 q', 'P3 q'])
    if (/^P\d q$/.test(q)) return split(id, [`x${q[1]}`])
    if (q === 'a q') return split(id, ['b2 q'])   // the wording of the group the bridge merged in
    return leaf(id)
  }
  const W7b = call => {
    const items = w7Items(call.prompt), q = x => idOf(items, x)
    if (!q('x1')) return byText(items)
    return { clusters: [{ key: 'a q', question: 'a q', members: q('x1') }, { key: 'b q', question: 'b2 q', members: q('x2') },
      { key: 'b q', question: 'a q', members: q('x3') }], dropped: [] }
  }
  const { out: ob } = await run(baseArgs(), responder({ W6: W6b, W7: W7b }))
  const ab = ob.nodes.filter(x => ['a q', 'b q', 'b2 q'].includes(x.question))
  check(ab.length === 1 && ab[0].parents.length === 3 && ob.counts.repairs.foldIntoOwnLine.length === 1,
    `rests(bridge): 橋渡しの束で 1 つのノードにならない ${JSON.stringify(ab.map(x => [x.question, x.parents]))} ${JSON.stringify(ob.counts.repairs.foldIntoOwnLine)}`)
}

async function restsExistingPlusNew() {
  // 組の 1 つの束が木に在るノードに当たり、もう 1 つは新しい key: 両方そのノードに畳み、新しい key も後の深さで当たる
  const W6e = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['Q known', 'P1 x', 'P2 x', 'P3 x'])
    if (q === 'P1 x' || q === 'P2 x') return split(id, [`c${q[1]}`])
    if (q === 'P3 x') return split(id, ['P3 y'])
    if (q === 'P3 y') return split(id, ['c3'])
    return leaf(id)
  }
  const W7e = call => {
    const items = w7Items(call.prompt), q = x => idOf(items, x)
    if (q('c1')) return { clusters: [{ key: 'Q known', question: 'Q known', members: q('c1') }, { key: 'new k', question: 'Q known', members: q('c2') }, { key: 'P3 y', question: 'P3 y', members: q('P3 y') }], dropped: [] }
    if (q('c3')) return { clusters: [{ key: 'new k', question: 'Third wording', members: q('c3') }], dropped: [] }
    return byText(items)
  }
  const { out: oe } = await run(baseArgs(), responder({ W6: W6e, W7: W7e }))
  const qk = oe.nodes.filter(x => x.question === 'Q known'), pe = q => oe.nodes.find(x => x.question === q)?.id
  check(qk.length === 1 && ['P1 x', 'P2 x', 'P3 y'].every(q => qk[0].alsoFrom.includes(pe(q))) && !pe('Third wording'),
    `rests(existingPlusNew): 木に在るノードに畳んだ組の key が後の深さで当たらない ${JSON.stringify(oe.nodes.map(x => [x.question, x.alsoFrom]))}`)
}

async function restsTwoNodes() {
  // 組が木の 2 つのノードに当たり、親が畳めない方が確かめていない物: 親はそちらにも乗る
  const W6u = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['L known', 'U known', 'P x'])
    if (q === 'U known') return leaf(id, { status: 'unverified' })
    if (q === 'P x') return split(id, ['c'])
    return leaf(id)
  }
  const W7u = call => {
    const items = w7Items(call.prompt), c = idOf(items, 'c')
    return c ? { clusters: [{ key: 'L known', question: 'U known', members: c }], dropped: [] } : byText(items)
  }
  const { out: ou } = await run(baseArgs(), responder({ W6: W6u, W7: W7u }))
  const px = ou.nodes.find(x => x.question === 'P x')
  check(px?.dependsOnUnverified && ou.restsOnUnverified.includes(px.id), `rests(twoNodes): 組が当たった確かめていないノードに、親が乗らない ${px?.status} ${px?.dependsOnUnverified}`)
}

async function restsJoinedAlias() {
  // 組が当たった 2 つのノードと組の key は 1 つの類になる: 外の筋の親（R x）は両方に乗り、A q の下の親（P x）と、
  // 後で組の新しい key（'c k'）を問う A q の子孫（Q y）は、どちらも自分の筋の繰り返しに数える
  const W6j = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['A q', 'B q', 'M x'])
    if (q === 'A q') return split(id, ['P x', 'Q x'])
    if (q === 'M x') return split(id, ['R x'])
    if (q === 'R x') return split(id, ['r1'])
    if (q === 'P x') return split(id, ['c1'])
    if (q === 'Q x') return split(id, ['Q y'])
    if (q === 'Q y') return split(id, ['d'])
    return leaf(id)
  }
  const W7j = call => {
    const items = w7Items(call.prompt), q = x => idOf(items, x)
    if (q('c1')) return { clusters: [{ key: 'A q', question: 'B q', members: q('r1') }, { key: 'c k', question: 'B q', members: q('c1') },
      { key: 'Q y', question: 'Q y', members: q('Q y') }], dropped: [] }
    if (q('d')) return { clusters: [{ key: 'c k', question: 'D other', members: q('d') }], dropped: [] }
    return byText(items)
  }
  const { out: oj, calls: callsJ } = await run(baseArgs(), responder({ W6: W6j, W7: W7j }))
  const jn = q => oj.nodes.find(x => x.question === q)
  const ownJ = oj.counts.repairs.foldIntoOwnLine.map(x => x.split(':')[0])
  // W7 に見せる key の一覧は、新しい問いの筋の key（Q y）を、ほかの枝の古い key（P x）より先に置く
  const knownD = knownOf(callsJ.find(c => c.label.startsWith('W7') && idOf(w7Items(c.prompt), 'd'))?.prompt ?? '')
  check(knownD.includes('- q y') && knownD.includes('- p x') && knownD.indexOf('- q y') < knownD.indexOf('- p x'),
    `rests(knownOrder): W7 の key の一覧で、自分の筋の key が後ろにある ${JSON.stringify(knownD.slice(0, 12))}`)
  check(jn('R x') && ['A q', 'B q'].every(q => jn(q)?.alsoFrom.includes(jn('R x').id)) && !jn('D other')
    && ownJ.length === 2 && ['P x', 'Q y'].every(q => ownJ.includes(jn(q)?.id) && jn(q).dependsOnUnverified),
    `rests(joinedAlias): 組の類の key で自分の筋を見逃した ${JSON.stringify(jn('B q')?.alsoFrom)} ${JSON.stringify(oj.counts.repairs.foldIntoOwnLine)}`)
}

async function restsSameClass() {
  // 組で A q と B q が同じ類になった後、B q の子孫が B q を問い直しても A q を問うても、A q に乗せず、
  // 自分の筋の繰り返しに数える（W7 がどちらの key を書いても同じ答え）。B q の短い key（'b k'）も類に入るので、
  // A q の子孫（U y）がそれを問うても自分の筋の繰り返し
  const W6v = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['A q', 'B q', 'M x'])
    if (q === 'M x') return split(id, ['R x'])
    if (q === 'R x') return split(id, ['r1'])
    if (q === 'B q') return split(id, ['S x'])
    if (q === 'S x') return split(id, ['T x'])
    if (q === 'T x') return split(id, ['B q', 'A q'])
    if (q === 'A q') return split(id, ['U x'])
    if (q === 'U x') return split(id, ['U y'])
    if (q === 'U y') return split(id, ['U z'])
    return leaf(id)
  }
  const W7v = call => {
    const items = w7Items(call.prompt), r1 = idOf(items, 'r1'), uz = idOf(items, 'U z'), r = byText(items)
    if (r1) return { clusters: [{ key: 'A q', question: 'B q', members: r1 }, ...r.clusters.filter(c => c.key !== 'r1')], dropped: [] }
    r.clusters.forEach(c => { if (c.key === 'B q' && !uz) c.key = 'b k'; if (c.key === 'U z') c.key = 'b k' })
    return r
  }
  const { out: ov } = await run(baseArgs(), responder({ W6: W6v, W7: W7v }))
  const vn = q => ov.nodes.find(x => x.question === q), ownV = ov.counts.repairs.foldIntoOwnLine
  check(vn('R x') && vn('T x') && vn('U y') && vn('B q')?.key === 'b k' && ['A q', 'B q'].every(q => vn(q)?.alsoFrom.includes(vn('R x').id))
    && ownV.length === 3 && ownV.filter(x => x.startsWith(`${vn('T x').id}:`)).length === 2 && ownV.some(x => x.startsWith(`${vn('U y').id}:`))
    && !vn('A q').alsoFrom.includes(vn('T x').id) && !vn('B q').alsoFrom.includes(vn('U y').id) && vn('T x').dependsOnUnverified && vn('U y').dependsOnUnverified,
    `rests(sameClass): 同じ類の問いを問い直した子孫を、別のノードに乗せた ${JSON.stringify(ownV)} ${JSON.stringify(vn('A q')?.alsoFrom)}`)
}

  // 1 回の W7 の答えが A q と B q を同じ類にするとき、答えの束の並びに関わらず、A q の下の親（P）が B q の短い key
  // （'b k'）を問うのは自分の筋の繰り返し（並びが先の束を、類を合わせる前に B q に乗せない）
async function restsAnswerOrder() {
  for (const flip of [false, true]) {
    const W7ord = call => {
      const items = w7Items(call.prompt), q = x => idOf(items, x), r = byText(items)
      const two = [{ key: 'b k', question: 'X', members: q('px') }, { key: 'a q', question: 'B q', members: q('mx') }]
      if (q('px')) return { clusters: flip ? two.reverse() : two, dropped: [] }
      r.clusters.forEach(c => { if (c.key === 'B q') c.key = 'b k' })
      return r
    }
    const { out: oOrd } = await run(baseArgs(), responder({ W6: W6ord, W7: W7ord }))
    const ordN = q => oOrd.nodes.find(x => x.question === q), ownOrd = oOrd.counts.repairs.foldIntoOwnLine
    check(ordN('P') && ordN('Mm') && ordN('B q')?.key === 'b k' && !ordN('B q').alsoFrom.includes(ordN('P').id) && ownOrd.length === 1 && ownOrd[0].startsWith(`${ordN('P').id}:`)
      && ordN('P').dependsOnUnverified && ['A q', 'B q'].every(q => ordN(q)?.alsoFrom.includes(ordN('Mm').id)) && ordN('Mm').dependsOnUnverified,
      `rests(answerOrder ${flip}): 束の並びで、自分の筋の繰り返しをほかのノードに乗せた ${JSON.stringify(ordN('B q')?.alsoFrom)} ${JSON.stringify(ownOrd)}`)
  }
}

async function restsLaterMerge() {
  // 前の深さで B q に乗った親は、後の深さで A q と B q が同じ類になると、類のほかのノード（A q）にも乗る。A q が筋に在る親（P）は
  // 自分の筋の繰り返しに数えて確かめていない印を付け、筋に無い親（Nn）は A q にも乗り、A q が確かめていない物に乗れば印を継ぐ。
  // A q に乗った親（Kk）は B q にも乗る。さらに後で C q も同じ類になっても、P の繰り返しを数え直さず、P を C q に乗せない
  const W6late = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['A q', 'B q', 'M x', 'N x', 'K x', 'C q', 'L x'])
    if (q === 'N x') return split(id, ['Nn'])
    if (q === 'Nn') return split(id, ['nx'])
    if (q === 'K x') return split(id, ['Kk'])
    if (q === 'Kk') return split(id, ['kx'])
    if (q === 'L x') return split(id, ['Ll'])
    if (q === 'Ll') return split(id, ['Lm'])
    if (q === 'Lm') return split(id, ['Ln'])
    if (q === 'Ln') return split(id, ['lz'])
    if (q === 'Mm') return split(id, ['Mn'])
    if (q === 'Mn') return split(id, ['mz'])
    return W6ord(call)
  }
  const W7late = call => {
    const items = w7Items(call.prompt), q = x => idOf(items, x), r = byText(items)
    const others = (...ks) => r.clusters.filter(c => !ks.includes(c.key))
    if (q('px')) return { clusters: [{ key: 'b k', question: 'X', members: `${q('px')}, ${q('nx')}` }, { key: 'a q', question: 'A q', members: q('kx') }, ...others('px', 'nx', 'kx')], dropped: [] }
    if (q('mz')) return { clusters: [{ key: 'a q', question: 'B q', members: q('mz') }, ...others('mz')], dropped: [] }
    if (q('lz')) return { clusters: [{ key: 'c q', question: 'B q', members: q('lz') }], dropped: [] }
    r.clusters.forEach(c => { if (c.key === 'B q') c.key = 'b k' })
    return r
  }
  const { out: oLate } = await run(baseArgs(), responder({ W6: W6late, W7: W7late }))
  const lateN = q => oLate.nodes.find(x => x.question === q), ownLate = oLate.counts.repairs.foldIntoOwnLine
  check(lateN('P') && lateN('Mn') && lateN('Nn') && ['P', 'Nn'].every(q => lateN('B q')?.alsoFrom.includes(lateN(q).id)) && !lateN('A q').alsoFrom.includes(lateN('P').id)
    && ownLate.length === 1 && ownLate[0].startsWith(`${lateN('P').id}:`) && ownLate[0].endsWith(`(${lateN('A q').id})`) && lateN('P').dependsOnUnverified
    && lateN('A q').alsoFrom.includes(lateN('Nn').id) && lateN('Nn').dependsOnUnverified && ['A q', 'B q'].every(q => lateN(q)?.alsoFrom.includes(lateN('Mn').id))
    && lateN('Kk') && lateN('B q').alsoFrom.includes(lateN('Kk').id) && lateN('Ln') && lateN('C q')?.alsoFrom.includes(lateN('Ln').id) && !lateN('C q').alsoFrom.includes(lateN('P').id),
    `rests(laterMerge): 後で類が合わさったとき、前に乗った親を類のほかのノードに当て直さない ${JSON.stringify(ownLate)} ${JSON.stringify(lateN('A q')?.alsoFrom)} ${lateN('Nn')?.dependsOnUnverified}`)
}

async function restsEmptyKey() {
  // 句読点だけの key（'?'）は key に使わず、問いの文で見分ける: 違う問いが 1 つのノードにまとまらない
  const W6q = call => isRoot(nodeQ(call.prompt)) ? split(nodeId(call.prompt), ['first different', 'second different']) : leaf(nodeId(call.prompt))
  const W7q = call => {
    const items = w7Items(call.prompt), all = t => items.filter(([, x]) => x === t).map(([id]) => id).join(', ')
    if (!all('first different')) return byText(items)
    return { clusters: [{ key: '?', question: 'first different', members: all('first different') }, { key: '?', question: 'second different', members: all('second different') }], dropped: [] }
  }
  const { out: oq } = await run(baseArgs(), responder({ W6: W6q, W7: W7q }))
  check(['first different', 'second different'].every(q => oq.nodes.some(x => x.question === q)) && oq.nodes.every(x => x.key !== ''),
    `rests(emptyKey): 句読点だけの key で違う問いがまとまった ${JSON.stringify(oq.nodes.map(x => [x.key, x.question]))}`)
}

async function restsLaterUnsure() {
  // 組が当たったノードの片方が、同じ段の後で確かめていない物になる（子を全部落とされた split）: 親にも届く
  const W6m = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['L known', 'S later', 'P x'])
    if (q === 'S later') return split(id, ['S child'])
    if (q === 'P x') return split(id, ['c'])
    return leaf(id)
  }
  const W7m = call => {
    const items = w7Items(call.prompt), c = idOf(items, 'c')
    if (!c) return byText(items)
    return { clusters: [{ key: 'L known', question: 'S later', members: c }], dropped: [{ id: idOf(items, 'S child'), why: 'needs no digging' }] }
  }
  const { out: ol } = await run(baseArgs(), responder({ W6: W6m, W7: W7m }))
  const pl = ol.nodes.find(x => x.question === 'P x'), sl = ol.nodes.find(x => x.question === 'S later')
  check(sl?.status === 'unverified' && pl?.dependsOnUnverified, `rests(laterUnsure): 後で確かめていない物になったノードが、組で乗った親に届かない ${sl?.status} ${pl?.dependsOnUnverified}`)
}

async function restsGapGroup() {
  // W8 の抜けも組にまとめる: 同じ key の 2 つと、落とした同じ問いを、区分 8 の 1 つのルートにする
  let w8g = 0
  // 落とす 3 つ目は束の key と同じ文（'G a' の繰り返しはコードが束ねて W7 に届かない）
  const W8g = () => (w8g++ ? { gaps: [], reason: 'checked' } : { gaps: ['G a', 'G b', 'g'].map(q => ({ question: q, why: 'w', where: '' })), reason: '' })
  const W7g = call => {
    if (!call.label.startsWith('W7 gaps')) return byText(w7Items(call.prompt))
    const [a, b, c] = w7Items(call.prompt).map(([id]) => id)
    return { clusters: [{ key: 'g', question: 'G a', members: a }, { key: 'g', question: 'G b', members: b }], dropped: [{ id: c, why: 'already asked' }] }
  }
  const { out: og } = await run(baseArgs(), responder({ W8: W8g, W7: W7g }))
  const gs = og.nodes.filter(x => ['G a', 'G b', 'g'].includes(x.question))
  check(gs.length === 1 && gs[0].rootClass === 8 && og.gapRounds[0].gaps.every(g => g.outcome === 'dug') && og.counts.repairs.droppedKnown.length === 1,
    `rests(gapGroup): W8 の抜けの組が 1 つのルートにならない ${JSON.stringify(gs.map(x => x.question))} ${JSON.stringify(og.gapRounds[0].gaps)}`)
}

async function restsDropOwnLine() {
  // 落とした問いが束に入り、その束が自分の祖先の問い: どちらの件数にも出し、親を確かめていない物にする
  const W6o = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (isRoot(q)) return split(id, ['D1 shared'])
    if (q === 'D1 shared') return split(id, ['E mid'])
    if (q === 'E mid') return split(id, ['D1 shared again', 'D1 restated'])
    return leaf(id)
  }
  // 完全に同じ文（'D1 shared'）はコードが畳む（dedup のケース）。ここは W7 が言い替えを祖先の key に束ね、束の問いの文と同じ問いを落とす
  const W7o = call => {
    const items = w7Items(call.prompt), drop = idOf(items, 'D1 restated')
    if (!drop) return byText(items)   // the roots' children are dug as usual
    return { clusters: [{ key: 'D1 shared', question: 'D1 restated', members: idOf(items, 'D1 shared again') }], dropped: [{ id: drop, why: 'already asked' }] }
  }
  const { out: oo } = await run(baseArgs(), responder({ W6: W6o, W7: W7o }))
  const eo = oo.nodes.find(x => x.question === 'E mid')
  check(eo?.status === 'unverified' && oo.counts.repairs.foldIntoOwnLine.length === 1 && oo.counts.repairs.droppedKnown.length === 1,
    `rests(dropOwnLine): 落として祖先の束に入った問いが件数と印に出ない ${eo?.status} ${JSON.stringify(oo.counts.repairs)}`)
}

// ---- 確かめていない子に乗るノード ----
// 束ねで既に在るノードに畳まれた問いの親（alsoFrom）も、そのノードの下が確かめられなければ確かめていない物に乗る
export async function caseRests() {
  await restsFoldedChild()
  await restsSplitWithoutChildren()
  await restsChildDropped()
  await restsAncestorRepeat()
  await restsKnownDropped()
  await restsSameBatch()
  await restsCanonKey()
  await restsKeyAncestor()
  await restsPerParent()
  await restsTwice()
  await restsSameKey()
  await restsBridge()
  await restsExistingPlusNew()
  await restsTwoNodes()
  await restsJoinedAlias()
  await restsSameClass()
  await restsAnswerOrder()
  await restsLaterMerge()
  await restsEmptyKey()
  await restsLaterUnsure()
  await restsGapGroup()
  await restsDropOwnLine()
}

async function dedupFolded() {
  const W6 = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (q.startsWith('[s11.2]')) return split(id, ['DUP q', 'Fresh a'])
    if (q.startsWith("The PR's structure differs")) return split(id, ['dup   Q?', 'Fresh b'])
    if (q === 'DUP q') return split(id, ['Fresh a.'])   // 木に在るノード（兄弟の枝）の繰り返し
    if (q === 'Fresh b') return split(id, ['E mid'])
    if (q === 'E mid') return split(id, ['Fresh B', 'fresh b!'])   // 自分の祖先の問いの繰り返しだけ: 深さ 3 は W7 を呼ばない
    return leaf(id)
  }
  let w8 = 0
  const W8 = () => (w8++ ? { gaps: [], reason: 'checked' } : { gaps: ['fresh A', 'Gap new', 'gap   NEW.'].map(q => ({ question: q, why: 'w', where: '' })), reason: '' })
  const { out, calls, logs } = await run(baseArgs(), responder({ W6, W8 }))
  const w7 = of(calls, 'W7')
  const shown = w7.flatMap(c => w7Items(c.prompt).map(([, q]) => q))
  // 1) 完全な繰り返しは W7 に 1 つも届かず、W7 の 1 回に同じ鍵が 2 つ並ばない
  const held = ['dup   Q?', 'Fresh a.', 'Fresh B', 'fresh b!', 'fresh A', 'gap   NEW.']
  check(held.every(q => !shown.includes(q)), `dedup: 完全な繰り返しが W7 に届いた ${JSON.stringify(shown.filter(q => held.includes(q)))}`)
  check(w7.every(c => { const ks = w7Items(c.prompt).map(([, q]) => q.toLowerCase()); return new Set(ks).size === ks.length }), 'dedup: W7 の 1 回に同じ問いが 2 つ並んだ')
  // 2) 残りが無い回は W7 を呼ばない（深さ 3 は祖先の問いの繰り返しだけ）
  check(!w7.some(c => c.label === 'W7 depth 3'), `dedup: 残りが無いのに W7 を呼んだ ${w7.map(c => c.label)}`)
  // 3) 畳んだ元が記録に残る: 同じ回の繰り返しは束のノードの parents に、木のノードの繰り返しは alsoFrom に入る
  const n = q => out.nodes.find(x => x.question === q)
  const ra = out.nodes.find(x => x.question.startsWith('[s11.2]')), rb = out.nodes.find(x => x.question.startsWith("The PR's structure differs"))
  check(out.nodes.filter(x => x.key === 'dup q').length === 1 && [ra?.id, rb?.id].every(id => n('DUP q')?.parents.includes(id)),
    `dedup: 同じ回の繰り返しの親が束のノードの parents に無い ${JSON.stringify(n('DUP q')?.parents)}`)
  check(n('Fresh a')?.alsoFrom.includes(n('DUP q')?.id) && !out.nodes.some(x => x.question === 'Fresh a.'),
    `dedup: 木のノードの繰り返しの親が alsoFrom に無い ${JSON.stringify(n('Fresh a')?.alsoFrom)}`)
  // 4) 自分の祖先の繰り返しは、W7 を通ったときと同じく件数に出し、親を確かめていない物にする
  check(n('E mid')?.status === 'unverified' && out.counts.repairs.foldIntoOwnLine.some(x => x.startsWith(`${n('E mid')?.id}:`)),
    `dedup: 祖先の繰り返しが件数と印に出ない ${n('E mid')?.status} ${JSON.stringify(out.counts.repairs.foldIntoOwnLine)}`)
  // 5) W8 の抜け: 木に在る問いは seen、同じ回の繰り返しは前の問いと 1 つのルートになる
  const g = out.gapRounds[0]?.gaps ?? []
  check(JSON.stringify(g.map(x => x.outcome)) === '["seen","dug","dug"]' && out.nodes.filter(x => x.key === 'gap new').length === 1 && n('Gap new')?.rootClass === 8,
    `dedup: W8 の抜けの繰り返しが畳まれない ${JSON.stringify(g)}`)
  // 6) コードで落とした数を回ごとに log() に出す
  const want = ['W7 depth 1: 1 of 4 ', 'W7 depth 2: 1 of 2 ', 'W7 depth 3: 2 of 2 ', 'W7 gaps round 1: 2 of 3 ']
  check(want.every(w => logs.some(l => l.startsWith(w))), `dedup: log() に落とした数が出ない ${JSON.stringify(logs)}`)
  check(w7.every(c => logs.some(l => l.startsWith(`${c.label}: `))),
    `dedup: W7 を呼んだ回に log() が無い ${JSON.stringify(logs)}`)
}

async function dedupNull() {
  // 7) W7 が返らない回: コードで畳んだ物は置き、W7 に渡した物（とその繰り返し）だけを見られなかった物にする
  const W6n = call => {
    const id = nodeId(call.prompt), q = nodeQ(call.prompt)
    if (q.startsWith('[s11.2]')) return split(id, ['Fresh a'])
    if (q === 'Fresh a') return split(id, ['New z', 'new z?', 'Fresh a'])   // 2 つ目は 1 つ目の繰り返し、3 つ目は自分の繰り返し
    return leaf(id)
  }
  const W7n = call => (call.label === 'W7 depth 2' ? null : byText(w7Items(call.prompt)))
  const { out: o2, calls: c2 } = await run(baseArgs(), responder({ W6: W6n, W7: W7n }))
  const fa = o2.nodes.find(x => x.question === 'Fresh a'), sent = of(c2, 'W7').find(c => c.label === 'W7 depth 2')
  check(sent && JSON.stringify(w7Items(sent.prompt).map(([, q]) => q)) === '["New z"]', `dedup(null): W7 に渡した物が違う ${sent && JSON.stringify(w7Items(sent.prompt))}`)
  check(JSON.stringify(o2.counts.notSeen.afterNullMerge) === '["New z","new z?"]', `dedup(null): 見られなかった物が違う ${JSON.stringify(o2.counts.notSeen.afterNullMerge)}`)
  check(fa?.dependsOnUnverified && o2.counts.repairs.foldIntoOwnLine.some(x => x.startsWith(`${fa?.id}:`)),
    `dedup(null): コードで畳んだ自分の繰り返しが W7 の失敗で消えた ${JSON.stringify(o2.counts.repairs.foldIntoOwnLine)}`)
}

// ---- W7 の前のコードの重複落とし（設計のセクション 3 の W7） ----
// 鍵（keyOf: 小文字・空白の並びを 1 つの空白・末尾の空白と . ? ! 。 ？ を落とす）が木の key か、同じ回の前の問いの鍵と
// 同じ問いは W7 に届かず、W7 が完全な繰り返しを置く所（ノードの alsoFrom か、前の問いの束の parents）にコードが置く
export async function caseDedup() {
  await dedupFolded()
  await dedupNull()
}
