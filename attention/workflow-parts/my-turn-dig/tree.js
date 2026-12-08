// ---- stage 6: root classes. 9 (the PR's reasons and claims) comes right after 1 (remove the premise) ----
const CLASS_RANK = { 1: 0, 9: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8 }
const rankOf = c => CLASS_RANK[c] ?? CLASS_RANK[8]
const firstClass = cs => cs.reduce((a, b) => (rankOf(b) < rankOf(a) ? b : a), 8)

// ---- W5 roots (plain code; steps 11, 13, 15) ----
function buildRoots(structure, compare, smells, smellQs, purpose) {
  // [s11.5] the classes are fixed: the author's requested viewpoints and the PR body's own frame are never the only roots
  const roots = []
  const add = (rootClass, question, where, origin) => roots.push({ rootClass, question, where: where ?? '', origin })
  // class 1: always one, always first
  add(1, W5_REMOVE_PREMISE({ mechanisms: (structure.mechanisms ?? []).map(m => `${m.mechanism} (needed because: ${m.premise})`) }), '', 'remove-premise')
  // class 9 (stage 6): every reason and claim the PR gives, from the PR text and the justifications file
  for (const c of purpose?.claims ?? []) if (!blank(c?.claim)) add(9, W5_CLAIM({ claim: line1(c.claim), at: c.at || '-' }), c.at ?? '', 'claim')
  // class 2: differences W3 decided to align [s9.7]
  for (const d of compare?.w3?.diffs ?? []) if (d.decision === 'align') add(2, W5_ALIGN({ diff: d.diff, basis: d.basis }), '', 'align')
  // class 3: smell answers
  smells.forEach((s, i) => {
    if (s?.verdict === 'smell') {
      const where = (s.evidence ?? []).map(locOf).filter(Boolean)
      add(3, W5_SMELL({ question: smellQs[i], answer: s.answer, where }), where.join(', '), `smell ${i + 1}`)
    }
  })
  // class 4: received or earlier findings, and earlier run findings, still open or unverified [s11.4]
  for (const f of A.priorFindings ?? []) {
    if (['remaining', 'unverified'].includes(f?.state)) add(4, W5_PRIOR({ received: f.kind === 'received', state: f.state, finding: String(f.finding ?? ''), at: f.at || '' }), f.at ?? '', `prior ${f.id ?? ''}`.trim())
  }
  if (!structure.noParts) {
    // class 5: the world's solution for the whole part the PR builds [s13.1]
    for (const m of structure.mechanisms ?? []) add(5, W5_WORLD({ mechanism: m.mechanism }), '', 'world')
    // class 6: existing validation that makes a real tool process things
    add(6, W5_REAL_TOOL({}), '', 'real-tool path')
    // class 7: self-made parts: world's solution and doubting the self-made [s15.1][s15.2]
    for (const s of structure.selfMade ?? []) add(7, W5_SELF_MADE({ part: s.part, files: s.files, why: s.why }), s.files, 'self-made')
  }
  // a second run puts, inside each class, the roots touching files changed since the previous head first (section 3)
  // prep's fingerprints: path -> 'same' | 'moved' | 'gone' | 'absent' (file_state in scripts/lib/my_turn_prior.py)
  const moved = new Set(Object.entries(P.fingerprints ?? {}).filter(([, f]) => P.priorHead && !P.priorHeadMissing && (f === 'moved' || f === 'gone')).map(([p]) => p))
  // a whole path word must equal a changed path: a.py does not touch data.py or lib/a.py
  // markdown around a path (**a.py**, [a.py](url), <a.py>, (a.py); not '_', which starts __init__.py) is trimmed from the ends, not split on: app/[slug]/page.tsx stays whole
  // the untrimmed word is tried too ([id].tsx is a real file name)
  const words = text => (String(text ?? '').replace(/\]\(/g, ' ').match(/[^\s,;:'"`、。，「」『』（）【】]+/g) ?? [])
    .flatMap(w => {
      const t = w.replace(/^[*[(<{]+/, '').replace(/[*\])>}.?!]+$/, '')
      // a path written against Japanese text (lib/x.pyの) also drops the non-ASCII run at its ends
      return [w, t, t.replace(/^[^\x00-\x7f]+/, '').replace(/[^\x00-\x7f]+$/, '').replace(/[*\])>}.?!]+$/, '')].map(norm)
    })
  const touches = r => moved.size > 0 && [...words(r.where), ...words(r.question)].some(w => moved.has(w))
  return roots.map((r, i) => ({ ...r, order: i, touched: touches(r) }))
    .sort((a, b) => rankOf(a.rootClass) - rankOf(b.rootClass) || (b.touched - a.touched) || a.order - b.order)
    .map(({ touched, ...r }) => r)
}

// ---- tree state ----
const nodes = []                 // every node, in creation order
const byId = new Map()
const seen = new Map()           // question key (a node's key, its wording, a W7 group's other keys) -> its class { order, keys, ids } (see merge)
let nextChild = 0
// aliases: more keys that name this node (a W7 group's other keys)
function newNode({ aliases = [], ...fields }) {
  const n = { id: `N${nodes.length + 1}`, order: nodes.length, parents: [], alsoFrom: [], depth: 0, weight: 'big', where: '',
    status: 'pending', result: null, reused: false, note: '', dependsOnUnverified: false, ...fields }
  n.key = n.key ?? keyOf(n.question)
  nodes.push(n); byId.set(n.id, n)
  alias([n.key, keyOf(n.question), ...aliases], [n.id])   // W7 may give a short canonical key: the wording finds the node too
  return n
}
// keys W7 called the same share one class in map (key -> class). merge finds the classes the keys hit, folds the
// later ones into the earliest (absorb moves their payload), points every key of the result at it and returns it.
// A key of punctuation only ('?') is empty after keyOf and joins nothing
let classOrder = 0
function merge(map, keys, make, absorb) {
  keys = keys.filter(Boolean)
  const hit = [...new Set(keys.map(k => map.get(k)).filter(Boolean))].sort((a, b) => a.order - b.order)
  const c = hit[0] ?? Object.assign(make(), { order: classOrder++, keys: new Set() })
  for (const o of hit.slice(1)) { absorb(c, o); o.keys.forEach(k => c.keys.add(k)); o.merged = true }
  keys.forEach(k => c.keys.add(k))
  for (const k of c.keys) map.set(k, c)
  return c
}
// a class of seen is the keys W7 said ask the same question (a node's key and wording, a group's keys) and the nodes
// that ask it. A group that hits two classes merges them, so whichever of the keys W7 writes later, it finds the same nodes
function alias(keys, ids) {
  const hit = new Set(keys.map(k => seen.get(k)).filter(Boolean))
  const parts = hit.size > 1 ? [...hit].map(c => [...c.ids]) : []   // the node sets of the classes about to merge
  const c = merge(seen, keys, () => ({ ids: new Set() }), (c, o) => o.ids.forEach(id => c.ids.add(id)))
  ids.forEach(id => c.ids.add(id))
  if (!parts.length) return
  // each parent met only the nodes of the classes it rested on: it now rests on the other classes' nodes too
  const met = new Map()   // parent -> the nodes it met
  for (const part of parts) for (const p of new Set(part.flatMap(id => upOf(byId.get(id))))) {
    if (!met.has(p)) met.set(p, new Set())
    part.forEach(x => met.get(p).add(x))
  }
  if (!met.size) return
  const all = [...c.ids], question = byId.get(all[0]).question
  for (const [p, mine] of met) rest(p, all, question, all.filter(id => !mine.has(id)))
}
const rootIdx = n => n.rootIdx ?? 0
const UNSURE = ['unverified', 'undecided']
// the parents that rest on n: its parents and the parents whose child question W7 folded into it (alsoFrom)
const upOf = n => [...(n.parents ?? []), ...(n.alsoFrom ?? [])]
// these nodes and all their ancestors (through parents and alsoFrom)
function lineage(...ids) {
  const out = new Set(), stack = [...ids]
  while (stack.length) {
    const x = stack.pop()
    if (out.has(x) || !byId.has(x)) continue
    out.add(x); stack.push(...upOf(byId.get(x)))
  }
  return out
}
// parent p rests on the nodes ids of one class. If one of them is in p's own line (p, or its parents and alsoFrom up to
// a root), p repeats a question still open above it: no loop through alsoFrom, and p's answer rests on that open
// question. Otherwise p joins every node, so a later change in any reaches it. Only the repeats of nodes in fresh are
// counted (a class merge rechecks parents whose repeats of the rest were counted before). Returns the child's outcome
function rest(p, ids, question, fresh = ids) {
  const up = lineage(p)
  if (ids.some(id => up.has(id))) {
    const mine = fresh.filter(id => up.has(id))   // the nodes of its line it repeats
    if (mine.length) repairs.foldIntoOwnLine.push(`${p}: ${line1(question)} (${mine.join(', ')})`)
    markUnverified(p)
    return 'seen'
  }
  let unsure = false
  for (const id of ids) {
    const old = byId.get(id)
    if (!old.parents.includes(p) && !old.alsoFrom.includes(p)) old.alsoFrom.push(p)
    unsure ||= UNSURE.includes(old.status) || old.dependsOnUnverified
  }
  // p rests on what the old nodes already rest on (later changes reach it through alsoFrom)
  if (unsure) markUnverified(p)
  return 'joined'
}
// these nodes and all their ancestors rest on something unverified (for a node's ancestors only: ...upOf(n))
function markUnverified(...ids) {
  for (const id of lineage(...ids)) byId.get(id).dependsOnUnverified = true
}
// every path from a root to this node's parents (W7 nodes with several parents get one path per parent)
function pathsTo(n, cap = 12) {
  const out = []
  const walk = (id, tail) => {
    if (out.length >= cap) return
    const p = byId.get(id)
    if (!p) return
    const next = [p, ...tail]
    if (!p.parents.length) { out.push(next); return }
    for (const q of p.parents) walk(q, next)
  }
  for (const id of n.parents) walk(id, [])
  return out
}

// ---- W6 one node: what is handed down (section 6) ----
const w6Input = (shared, n, again = '') => ({
  shared, id: n.id, where: n.where || '', question: n.question, again,
  lenses: LENS.W6[n.rootClass] ?? '',   // stage 7: the lenses of its root's class (children inherit the class)
  // one item per path from a root: its ancestors' question, answer and premises, one line each
  paths: pathsTo(n).map((p, i) => `Path ${i + 1}:\n` + p.map(a => `- Q: ${line1(a.question)} | A: ${line1(a.result?.answer) || '(not answered)'} | assumed: ${(a.result?.premises ?? []).join('; ') || 'nothing'}`).join('\n')),
  parentLocs: [...new Set(n.parents.map(id => byId.get(id)).filter(Boolean).flatMap(p => [
    ...(p.result?.files ?? []).map(f => `file ${f}`),
    ...(p.result?.evidence ?? []).map(locOf),
    ...(p.result?.urls ?? []).map(u => `url ${u}`),
  ]))].slice(0, 40),
})

// ---- W7 merge the same questions (section 3) ----
// items: the questions W7 is shown; all: the whole batch, held-back repeats too (dedupe), so the known keys keep the
// order they had before code held any back
const w7Input = (items, all = items) => {
  // every key that matching uses (a short canonical key, the wording, a group's other keys), up to 400: first the
  // keys of the new questions' own lines (the ones a child repeats), then the rest
  const up = lineage(...all.map(c => c.parent).filter(Boolean)), keys = [...seen.keys()]
  const nearC = new Set([...new Set(seen.values())].filter(c => [...c.ids].some(id => up.has(id))))
  const near = [], far = []
  for (const k of keys) (nearC.has(seen.get(k)) ? near : far).push(k)
  return { items: items.map(x => `${x.id}: ${line1(x.question)} | ${x.where || '-'}`), known: [...near, ...far].slice(0, 400) }
}
function checkClusters(merged, items) {
  // every child exactly once; a missing child becomes its own cluster, a duplicate keeps its first place
  const byChild = new Map(items.map(c => [c.id, c]))
  const placed = new Set()
  const clusters = []
  for (const c of merged.clusters ?? []) {
    const members = []
    for (const id of splitIds(c.members)) {
      if (!byChild.has(id)) { repairs.clusterUnknown.push(id); continue }
      if (placed.has(id)) { repairs.clusterDuplicate.push(id); continue }
      placed.add(id); members.push(byChild.get(id))
    }
    if (members.length) clusters.push({ key: keyOf(c.key || c.question || members[0].question), question: c.question || members[0].question, members })
  }
  const dropped = []
  for (const d of merged.dropped ?? []) {
    const ch = byChild.get(String(d.id).trim())
    if (!ch) { repairs.clusterUnknown.push(String(d.id)); continue }
    if (placed.has(ch.id)) { repairs.clusterDuplicate.push(ch.id); continue }
    placed.add(ch.id); dropped.push({ member: ch, why: d.why })
  }
  for (const ch of items) {
    if (!placed.has(ch.id)) { repairs.clusterMissing.push(ch.id); clusters.push({ key: keyOf(ch.question), question: ch.question, members: [ch] }) }
  }
  return { clusters, dropped }
}
// code dedup before W7 (section 3; the Workflow tool description: dedup in code against everything seen, before the
// agent; the seen/fresh split of bug-hunt.js, structure only). A new question whose key (keyOf) is already a key of seen,
// or the key of an earlier new question in this batch, is held back from W7: known asks a node's question, twins repeat
// an earlier new question. A question with an empty key (punctuation only) is never held back. The key ignores where:
// the same wording asked about another place folds too (the ask's rule; W7 still sees where for everything it gets)
function dedupe(items) {
  const first = new Map(), fresh = [], known = [], twins = []
  for (const x of items) {
    const k = keyOf(x.question)
    if (k && seen.has(k)) known.push({ key: k, member: x })
    else if (k && first.has(k)) twins.push({ first: first.get(k), member: x })
    else { fresh.push(x); if (k) first.set(k, x) }
  }
  return { fresh, known, twins }
}
// put the held-back questions into W7's checked answer where W7 puts an exact repeat: a known question is a cluster
// under the node's key (clustersToLevel folds it into that node through rest: its parent lands in alsoFrom), a twin
// joins the cluster of its first (one more parent of the new node) or, when W7 dropped the first, is dropped with it
function withHeld({ clusters, dropped }, { known, twins }) {
  for (const { first, member } of twins) {
    const c = clusters.find(c => c.members.includes(first))
    if (c) { c.members.push(member); continue }
    dropped.push({ member, why: dropped.find(d => d.member === first)?.why ?? '' })
  }
  for (const { key, member } of known) clusters.push({ key, question: member.question, members: [member] })
  return { clusters, dropped }
}
// one batch of new questions: code holds back the exact repeats, W7 clusters the rest by meaning (no W7 when none is
// left). Returns { checked } for clustersToLevel and, when W7 returned nothing, lost: the questions nobody placed
// (checked then holds only the known ones, which code placed without W7)
async function clusterBatch(items, label) {
  const d = dedupe(items)
  const held = d.known.length + d.twins.length
  log(`${label}: ${held} of ${items.length} new questions merged in code before W7 (${d.known.length} into a node already in the tree, ${d.twins.length} into an earlier question of this batch); ${d.fresh.length} go to W7`)
  const none = { clusters: [], dropped: [] }
  if (!d.fresh.length) return { checked: withHeld(none, d) }
  const merged = await ask('W7', label, W7_PROMPT(w7Input(d.fresh, items)), { schema: CLUSTERS, phase: 'Dig', ...M('W7') })
  if (!merged) return { lost: [...d.fresh, ...d.twins.map(t => t.member)], checked: withHeld(none, { known: d.known, twins: [] }) }
  return { checked: withHeld(checkClusters(merged, d.fresh), d) }
}
// a split whose question no child carries on (none usable, all dropped, or folded into a question that has no node or
// into its own line) left its question open: it is not a leaf (W9/W10 skip it), so mark it unverified
function settleSplits(splits, children) {
  const live = new Set(children.filter(c => ['dug', 'joined'].includes(c.outcome)).map(c => c.parent))
  for (const n of splits) {
    if (live.has(n.id)) continue
    n.status = 'unverified'; n.note = 'split, but no child question was dug'; markUnverified(...upOf(n))
  }
}
// one group per question in this W7 answer: clusters that share a key or wording, and the questions W7 dropped as
// "already asked" that match one, become one group (all their parents and weights count). A dropped question
// that matches only a node already in the tree is its own group and folds into it. Other drops are not dug
function groupClusters(clusters, dropped) {
  const groups = [], groupOf = new Map()
  // the group W7 listed first survives a merge, so its key and wording are the ones dug
  const join = (keys, question, members) => merge(groupOf, keys, () => { const g = { question, members: [] }; groups.push(g); return g },
    (g, o) => g.members.push(...o.members)).members.push(...members)
  for (const c of clusters) join([c.key, keyOf(c.question)], c.question, c.members)
  for (const d of dropped) {
    const k = keyOf(d.member.question)
    if (!groupOf.has(k) && !seen.has(k)) { d.member.outcome = 'dropped'; continue }
    repairs.droppedKnown.push(`${d.member.id}: ${line1(d.member.question)} (${line1(d.why)})`)
    join([k], d.member.question, [d.member])
  }
  return groups.filter(g => !g.merged).map(g => ({ ...g, keys: [...g.keys] }))
}
// a group whose key or wording has a node is folded into that node; others become next-level nodes
function clustersToLevel({ clusters, dropped }, depth, rootClass) {
  const level = []
  const place = ({ keys, question, members }) => {
    const ids = [...(seen.get(keys[0])?.ids ?? [])]   // the answer's classes are merged: every key of the group finds this one
    const parents = [...new Set(members.map(m => m.parent).filter(Boolean))]
    if (ids.length) {
      for (const p of parents) {
        const outcome = rest(p, ids, question)
        members.filter(m => m.parent === p).forEach(m => { m.outcome = outcome })
      }
      members.filter(m => !m.parent).forEach(m => { m.outcome = 'seen' })   // a W8 gap that is already in the tree
      return
    }
    members.forEach(m => { m.outcome = 'dug' })
    const weight = members.map(m => m.weight).sort((a, b) => (WEIGHT[b] ?? 0) - (WEIGHT[a] ?? 0))[0] ?? 'small'
    const ps = parents.map(id => byId.get(id)).filter(Boolean)
    level.push(newNode({ key: keys[0], aliases: keys.slice(1), question, parents, depth, weight, rootClass: rootClass ?? firstClass(ps.map(p => p.rootClass ?? 8)),
      rootIdx: ps.length ? Math.min(...ps.map(rootIdx)) : 0, where: [...new Set(members.map(m => m.where).filter(Boolean))].join('; ') }))
  }
  // merge the classes the whole answer hits before placing any group, so which nodes a group hits does not depend on
  // where W7 listed it (when two groups would make a loop through each other's parents, the later one is the repeat)
  const groups = groupClusters(clusters, dropped)
  groups.forEach(g => alias(g.keys, []))
  groups.forEach(place)
  return level
}

// ---- section 6: node cap per level, even share per parent, heaviest first, earlier root first ----
function allot(level, remaining) {
  if (remaining <= 0) return { kept: [], cut: level.slice() }
  const byWeight = (a, b) => (WEIGHT[b.weight] ?? 0) - (WEIGHT[a.weight] ?? 0) ||
    ((b.parents.length > 1) - (a.parents.length > 1)) || a.order - b.order
  if (level.every(n => !n.parents.length)) {
    const sorted = level.slice().sort((a, b) => rankOf(a.rootClass ?? 1) - rankOf(b.rootClass ?? 1) || a.order - b.order)
    return { kept: sorted.slice(0, remaining), cut: sorted.slice(remaining) }
  }
  const parentOrder = (a, b) => rootIdx(byId.get(a)) - rootIdx(byId.get(b)) || byId.get(a).order - byId.get(b).order
  const groups = new Map()
  for (const n of level) {
    const primary = n.parents.slice().sort(parentOrder)[0]
    if (!groups.has(primary)) groups.set(primary, [])
    groups.get(primary).push(n)
  }
  const order = [...groups.keys()].sort(parentOrder)
  for (const p of order) groups.get(p).sort(byWeight)
  const share = Math.floor(remaining / order.length), extra = remaining % order.length
  const take = []
  let carry = 0
  order.forEach((p, i) => { const cap = share + (i < extra ? 1 : 0) + carry; take[i] = Math.min(cap, groups.get(p).length); carry = cap - take[i] })
  for (let i = 0; i < order.length && carry > 0; i++) { const more = Math.min(carry, groups.get(order[i]).length - take[i]); take[i] += more; carry -= more }
  const kept = [], cut = []
  order.forEach((p, i) => { kept.push(...groups.get(p).slice(0, take[i])); cut.push(...groups.get(p).slice(take[i])) })
  return { kept, cut }
}

// ---- section 7: reuse of the previous run by fingerprints ----
const PRIOR_IN = A.priorRecord ?? P.priorReuse ?? null   // prep.priorReuse; args.priorRecord overrides it
// a record of another shape (version 1: checked and evidence at) is not reused: that PR is dug again once
const PRIOR = PRIOR_IN && PRIOR_IN.version === RECORD_VERSION && !P.priorHeadMissing && P.priorHead ? PRIOR_IN : null
const priorByKey = new Map((PRIOR?.nodes ?? []).map(n => [n.key, n]))
// a path relative to the repository root counts too (in a main clone the record dir is <top>/.git/attention/my-turn)
const inRecordDir = f => !!RECORD_DIR && absOf(f).startsWith(RECORD_DIR + '/')
const isDiff = f => inRecordDir(f) && String(f).trim().endsWith('.diff')
// diff files in the record dir are not counted file by file: a node that read one is reused only when prep.diffSame
// (the diff body, lock files left out, is the same as in the previous run) and the file is prep.priorRunDiff
const considered = fs => (fs ?? []).filter(f => !isDiff(f))
// thread and justifications in the record dir are rewritten every run: never the same
const sameFile = f => !inRecordDir(f) && P.fingerprints?.[norm(f)] === 'same'
function reuse(n) {
  const old = priorByKey.get(n.key)
  const r = old && { status: old.resultStatus, answer: old.answer, files: old.files ?? [], urls: old.urls ?? [],
    evidence: old.evidence ?? [], parts: old.parts ?? [], premises: old.premises ?? [], children: old.children ?? [],
    worth: old.worth ?? null, findingKind: old.findingKind ?? null, locations: old.locations ?? [], cost: old.cost ?? '',
    finePremise: old.finePremise ?? '' }
  if (!r || !['leaf', 'unverified', 'undecided', 'split'].includes(r.status)) return null
  // the files its evidence quotes count as read too (a node may quote a file it did not list in files)
  const read = [...r.files, ...[...r.evidence, ...r.locations].map(pathOf).filter(Boolean)]
  const files = considered(read)
  // the diff file shows hunks of files the node may not list: reuse only when the diff body is the same
  // and only the previous run's first diff: its second diff told what came after the run before it
  const diffs = [...read, ...r.parts].filter(isDiff)
  const sameDiff = f => P.diffSame === true && !!P.priorRunDiff && absOf(f).split('/').pop() === P.priorRunDiff
  if (!(files.length || diffs.length) || !files.every(sameFile) || !diffs.every(sameDiff)) return null
  // an answer that rests on GitHub's live state (open issues and PRs, a search) is not reused: it changes without a commit
  if ([...r.urls, ...r.evidence.map(e => e?.path)].some(liveGitHub)) return null
  // an answer that rests on a web page is reused only when the PR's files it was weighed against are the same
  if (r.urls.length && !considered(r.parts).every(sameFile)) return null
  // the diff it read is now the current run's first diff (same body): point at it, so the next run can reuse it again
  // (its lines are the same: the commit list and stat have the same lines, only the commit ids differ)
  const toNow = f => (isDiff(f) ? P.diff : f)
  const atNow = e => { const p = pathOf(e); return p && isDiff(p) ? { ...e, path: P.diff } : e }
  // the refuter's verdict carries over only when the files its evidence quotes are the same too
  const vread = (old.verdict?.evidence ?? []).map(pathOf).filter(Boolean)
  const keepVerdict = considered(vread).every(sameFile) && vread.filter(isDiff).every(sameDiff)
  return { result: { ...r, files: r.files.map(toNow), parts: r.parts.map(toNow), evidence: r.evidence.map(atNow), locations: r.locations.map(atNow) },
    verdict: keepVerdict && old.verdict ? { ...old.verdict, evidence: (old.verdict.evidence ?? []).map(atNow) } : null }
}
function reuseGeneral(kind, purposeText) {   // [s7.7] only when the same kind sentence and the same purpose were asked
  if (!PRIOR?.general || PRIOR.kind !== kind || PRIOR.purpose?.purpose !== purposeText || PRIOR.general.notFound || blank(PRIOR.general.text)) return null
  return PRIOR.general
}

