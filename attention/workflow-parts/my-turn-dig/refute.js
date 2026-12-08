// ---- stage 11: the ledger of findings (code). Every leaf that says "fix", every node that stayed unverified or
// undecided, and every root left without an answer (the cap, a null) is one item. Findings of the same kind that share
// a place (the same path and line) fold into one, with their places joined; findings at different places are left to
// stage 13. A leaf that says "fine" is not an item: stage 12 recounts it, and one that falls is reopened as an item ----
phase('Refute')
const locKey = e => `${norm(e.path)}:${e.line}`
const placesOf = r => (r?.locations?.length ? r.locations : (r?.evidence ?? [])).filter(e => !blank(e?.path))
const uniqPlaces = list => [...new Map(list.map(e => [isUrl(e.path) ? e.path : locKey(e), e])).values()]
const rawItems = []
for (const n of nodes) {
  const r = n.result
  // no answer (the cap, a null, a gap found after the cap): an item, so nothing left undug drops out of the report
  if (!r) { rawItems.push({ state: 'unverified', n }); continue }
  if (n.status === 'split') continue
  if (n.status === 'leaf') { if (r.worth === 'fix') rawItems.push({ state: 'finding', n }); else if (r.worth !== 'fine') rawItems.push({ state: 'unverified', n }); continue }
  if (n.status === 'undecided') { rawItems.push({ state: 'undecided', n }); continue }
  // a "fine" leaf whose quotes all failed is not recounted (stage 12 takes leaves only), so it is an item too
  if (r.worth !== 'fine' || quotes.toUnverified.includes(n.id)) rawItems.push({ state: 'unverified', n })
}
// union-find over the findings: same kind and one shared line place
const up = rawItems.map((_, i) => i)
const findUp = i => (up[i] === i ? i : (up[i] = findUp(up[i])))
const firstAt = new Map()
rawItems.forEach((x, i) => {
  if (x.state !== 'finding') return
  for (const e of placesOf(x.n.result)) {
    if (!(e.line > 0) || isUrl(e.path)) continue
    const k = `${x.n.result.findingKind ?? ''}\n${locKey(e)}`
    if (firstAt.has(k)) up[findUp(i)] = findUp(firstAt.get(k)); else firstAt.set(k, i)
  }
})
const itemById = new Map()
const newItem = fields => { const it = { id: `L${ledgerItems.length + 1}`, ...fields }; ledgerItems.push(it); itemById.set(it.id, it); return it }
const byRoot = new Map()
rawItems.forEach((x, i) => { const k = findUp(i); if (!byRoot.has(k)) byRoot.set(k, []); byRoot.get(k).push(x) })
for (const group of byRoot.values()) {
  const [head] = group, r = head.n.result
  newItem({ state: head.state, findingKind: r?.findingKind ?? null, question: head.n.question,
    claim: r ? String(r.answer ?? '') : `not answered: ${head.n.note || 'no answer'}`,
    locations: uniqPlaces(group.flatMap(x => placesOf(x.n.result))),
    evidence: group.flatMap(x => x.n.result?.evidence ?? []),
    from: group.map(x => x.n.id), cost: [...new Set(group.map(x => x.n.result?.cost).filter(c => !blank(c)))].join('; '),
    worth: r?.worth ?? null })
}

// ---- stage 12: refute. Every finding and every smell answer gets two refuters: one tries to prove a false positive,
// the other builds the concrete failure scenario, or for a kind other than breakage the cost scenario. A "fine" leaf
// gets the false-positive refuter and one that recounts the premise its "fine" rests on ----
const quoted = list => (list ?? []).map(e => `${locOf(e)} :: ${e.quote}`)
// the claim each refuter tries to break ({{text}} of W10_PROMPT)
const bulletLines = xs => (xs.length ? xs.map(x => `- ${x}`).join('\n') : '- (none)')
const leafClaim = (question, answer, files, urls, premises, evidence) => [`Question: ${question}`, `Answer: ${answer}`,
  `Checked: files ${files.join(', ') || '-'}; urls ${urls.join(', ') || '-'}`, `Assumed without checking: ${premises.join('; ') || 'nothing'}`,
  'Evidence:', bulletLines(evidence)].join('\n')
const nodeClaim = n => leafClaim(n.question, n.result.answer ?? '', n.result.files ?? [], n.result.urls ?? [], n.result.premises ?? [], quoted(n.result.evidence))
const itemClaim = it => [nodeClaim(byId.get(it.from[0])), `Kind: ${it.findingKind ?? '-'}`, `Places: ${it.locations.map(locOf).join(', ') || '-'}`,
  `Cost claimed: ${it.cost || '-'}`, ...(it.from.length > 1 ? [`The same finding also came from ${it.from.slice(1).join(', ')}`] : [])].join('\n')
const smellClaim = (question, verdict, answer, evidence, kind) => [`Question: ${question}`, `Answer (${verdict}${kind ? `, ${kind}` : ''}): ${answer}`, 'Evidence:', bulletLines(evidence)].join('\n')
const breakage = kind => !kind || kind === 'breakage' || kind === 'none'
// carry over only a settled verdict of both refuters of a one-node finding: an "unverifiable" or "suspected" one, and
// one from before there were two refuters (no lenses), is asked again
const priorOf = n => (n?.reused && ['stands', 'falls'].includes(n.priorVerdict?.verdict) && n.priorVerdict.lenses?.length === 2 ? n.priorVerdict : null)
for (const it of ledgerItems) {
  if (it.state !== 'finding') continue
  const n = byId.get(it.from[0]), old = it.from.length === 1 ? priorOf(n) : null
  if (old) { ledger.reused('W10', `W10 ${it.id}`); it.verdict = old; continue }
  targets.push({ kind: 'item', id: it.id, second: breakage(it.findingKind) ? 'trace' : 'cost', evidence: it.evidence, text: itemClaim(it) })
}
const fineLeaves = nodes.filter(n => n.status === 'leaf' && n.result?.worth === 'fine')
for (const n of fineLeaves) {
  const old = priorOf(n)
  if (old) { ledger.reused('W10', `W10 ${n.id}`); n.verdict = old; continue }
  targets.push({ kind: 'fine', id: n.id, second: 'recount', evidence: n.result.evidence,
    text: `${nodeClaim(n)}\nPremise behind "fine": ${n.result.finePremise || '(not named)'}` })
}
;(smells ?? []).forEach((s, i) => {
  if (!s || quotes.toUnverified.includes(`S${i + 1}`)) return   // every quote failed: unverified, not refuted
  targets.push({ kind: 'smell', id: `S${i + 1}`, second: s.verdict === 'smell' && !breakage(s.findingKind) ? 'cost' : 'trace', evidence: s.evidence,
    text: smellClaim(smellQs[i], s.verdict, s.answer, quoted(s.evidence), s.verdict === 'smell' ? s.findingKind : '') })
})
const lensOf = (t, lens) => () => ask('W10', `W10 ${t.id}${lens === 'refute' ? '' : ` ${lens}`}`, W10_PROMPT({ prFiles: PR_FILES_TEXT,
  trace: lens === 'trace' || lens === 'cost', cost: lens === 'cost', recount: lens === 'recount',
  lenses: lens === 'refute' ? LENS.W10refute : lens === 'recount' ? LENS.W10recount : '', notAFinding: NOT_A_FINDING, text: t.text }),
  { schema: lens === 'trace' || lens === 'cost' ? TRACE : VERDICT, phase: 'Refute', ...M('W10answers') })
const refute = t => () => parallel([lensOf(t, 'refute'), lensOf(t, t.second)]).then(votes => combineVotes(votes, t.evidence, t.second))
// how the two votes combine, copied from bug-hunt.js
// https://github.com/vnovick/itervox/blob/d4f5e2e2daa6abb230fd5646e642151847b19f45/.claude/workflows/bug-hunt.js#L243-L275
// (Apache-2.0, https://github.com/vnovick/itervox/blob/d4f5e2e2daa6abb230fd5646e642151847b19f45/LICENSE ; no NOTICE file
// at that commit). Changed: a vote is "falls" or "stands" instead of refuted true or false; an "unverifiable" vote, a
// null one, a trace "stands" with no scenario and a cost "stands" with no cost are not votes; too few votes give
// "unverifiable" (our word for unverified) instead of suspected; the leak-lens cap is dropped; a trace or cost vote that
// the answer claims a problem with no quote that is a line or a web page gives "unverifiable" (no line and quote, no
// finding) unless both refuters let it fall (an unsupported claim both refute is gone); the second lens may be the
// trace, the cost or the recount lens (stage 12); one verdict object is returned instead of pushes to three lists. Both
// votes stay in lenses, and their evidence is joined
function combineVotes([refuteVote, secondVote], evidence, second = 'trace') {
  if (!refuteVote && !secondVote) return null   // both null: the ledger counts them, as with one refuter before
  const lenses = [['refute', refuteVote], [second, secondVote]].map(([lens, v]) => ({ lens, verdict: v?.verdict ?? null,
    reason: v?.reason ?? 'returned nothing',
    ...(lens === 'trace' || lens === 'cost' ? { problem: !!v?.problem, scenario: v?.scenario ?? '', cost: v?.cost ?? '' } : {}) }))
  const out = verdict => ({ verdict, reason: lenses.map(l => `${l.lens}: ${l.verdict ?? 'null'} - ${line1(l.reason)}`).join(' | '),
    evidence: [...(refuteVote?.evidence ?? []), ...(secondVote?.evidence ?? [])], scenario: secondVote?.scenario ?? '',
    cost: secondVote?.cost ?? '', lenses })
  const counts = v => v.verdict === 'falls' || (v.verdict === 'stands' && (v !== secondVote || second === 'recount' ||
    (second === 'trace' ? !blank(v.scenario) : !blank(v.cost))))
  const votes = [refuteVote, secondVote].filter(v => v && counts(v))
  const refutations = votes.filter(v => v.verdict === 'falls')
  // Fail closed: "confirmed" requires BOTH verdicts. A lone
  // non-refutation is not survival of the panel.
  if (votes.length < 2) return out('unverifiable')
  if (refutations.length === votes.length) return out('falls')
  if (second !== 'recount' && secondVote?.problem && !supported(evidence)) return out('unverifiable')   // no line and quote, no finding
  if (refutations.length > 0) return out('suspected')   // Split vote -> suspected
  return out('stands')
}
const answerVerdicts = await parallel(targets.map(refute))
targets.forEach((t, i) => { t.verdict = answerVerdicts[i] })
for (const t of targets) {
  if (t.kind === 'item') itemById.get(t.id).verdict = t.verdict
  if (t.kind === 'fine') byId.get(t.id).verdict = t.verdict
}
// a "fine" leaf whose recount fell, or split the refuters, is reopened: it becomes an item, shown but never a draft
for (const n of fineLeaves) {
  if (!['falls', 'suspected'].includes(n.verdict?.verdict)) continue
  newItem({ state: 'reopened', findingKind: n.result.findingKind ?? null, question: n.question, claim: String(n.result.answer ?? ''),
    locations: uniqPlaces(placesOf(n.result)), evidence: n.result.evidence ?? [], from: [n.id], cost: n.result.cost ?? '',
    worth: 'fine', reopenedBecause: n.verdict.reason, verdict: n.verdict })
}
for (const it of ledgerItems) if (it.verdict === undefined) it.verdict = null   // unverified and undecided items are not refuted
// a leaf's verdict, for the record: the verdict of the one item it came from
for (const it of ledgerItems) for (const id of it.state === 'finding' ? it.from : []) byId.get(id).verdict = it.verdict

// ---- stage 13: one agent sees every item and the refuters' verdicts, and draws the lines. Code checks every route:
// each id exactly one entry, folds into an existing item, a drop names its rule or fell, details are only what a
// part's specification settles, and a draft is a design-level finding that stands with a scenario or a cost ----
const itemLine = it => `${it.id} [${it.findingKind ?? '-'}; ${it.state}; refute: ${it.verdict?.verdict ?? 'not refuted'}] ${line1(it.claim)}` +
  ` | at ${it.locations.map(locOf).join(', ') || '-'} | cost: ${it.verdict?.cost || it.cost || '-'} | scenario: ${line1(it.verdict?.scenario) || '-'}`
const lines = ledgerItems.length
  ? await ask('Lines', 'Lines', LINES_PROMPT({ prFiles: PR_FILES_TEXT, lenses: LENS.Lines, items: ledgerItems.map(itemLine), notAFinding: NOT_A_FINDING }),
    { schema: LINES, phase: 'Lines', ...M('Lines') })
  : (ledger.skipped('Lines', 'Lines', 'no items in the ledger'), null)
const RL = repairs.lines
const routeOf = new Map()
if (ledgerItems.length && !lines) RL.allReport = true
for (const x of lines?.items ?? []) {
  const id = String(x?.id ?? '').trim()
  if (!itemById.has(id)) { RL.unknown.push(id); continue }
  if (routeOf.has(id)) { RL.duplicate.push(id); continue }
  routeOf.set(id, { label: x.label ?? '', level: x.level ?? 'design', route: x.route ?? 'report', into: String(x.into ?? '').trim(), why: x.why ?? '', rule: x.rule ?? '' })
}
for (const it of ledgerItems) {
  if (routeOf.has(it.id)) continue
  if (lines) RL.missing.push(it.id)
  routeOf.set(it.id, { label: '', level: 'design', route: 'report', into: '', why: lines ? 'no line drawn: Lines did not return this id' : 'no line drawn: Lines returned nothing', rule: '' })
}
const toReport = (it, list, why) => { const r = routeOf.get(it.id); list.push(it.id); r.route = 'report'; r.why = `${why}${r.why ? ` (was: ${line1(r.why)})` : ''}` }
for (const it of ledgerItems) {
  const r = routeOf.get(it.id)
  if (r.route === 'fold') {   // follow the chain to an item that is not folded; an unknown target, itself or a loop is shown on its own
    const seenIds = new Set([it.id])
    let to = r.into
    while (itemById.has(to) && !seenIds.has(to) && routeOf.get(to).route === 'fold') { seenIds.add(to); to = routeOf.get(to).into }
    if (!itemById.has(to) || seenIds.has(to)) toReport(it, RL.badFold, `fold target ${r.into || '(none)'} is not an item`)
    else if (routeOf.get(to).route === 'drop') toReport(it, RL.badFold, `fold target ${to} is dropped`)
    else r.into = to
  }
  if (r.route === 'drop' && blank(r.rule) && it.verdict?.verdict !== 'falls') toReport(it, RL.dropNoRule, 'dropped without naming a rule while the refuters did not let it fall')
  if (r.level === 'detail' && ['upkeep', 'self-made', 'removable'].includes(it.findingKind)) { RL.detailToDesign.push(it.id); r.level = 'design' }
  if (r.route === 'draft' && !(it.state === 'finding' && r.level === 'design' && it.verdict?.verdict === 'stands' &&
      (!blank(it.verdict?.scenario) || !blank(it.verdict?.cost)))) toReport(it, RL.draftToReport, 'not a draft: a draft is a design finding that stands with a scenario or a cost')
}
for (const it of ledgerItems) Object.assign(it, routeOf.get(it.id))

// ---- stage 14: W9 fix options on the finding ids (steps 12, 13, 14). A fix points at its items by id and does not
// rewrite them, so an item stays when its fix falls ----
phase('Fix options')
const fixItems = ledgerItems.filter(it => ['finding', 'reopened'].includes(it.state) && ['draft', 'report'].includes(it.route) && it.verdict?.verdict !== 'falls')
const fixItemIds = new Set(fixItems.map(it => it.id))
LEAF_COUNT = fixItems.length
const fixesRaw = !fixItems.length ? (ledger.skipped('W9', 'W9 fixes', 'no ledger item to fix'), null) : await ask('W9', 'W9 fixes', W9_PROMPT({
  prFiles: PR_FILES_TEXT, structure: STRUCTURE_TEXT, limit: LIMITS.fixes, lenses: LENS.W9,
  items: fixItems.map(it => `${it.id} [${it.findingKind ?? '-'}]: ${String(it.claim).replace(/\n+/g, ' ')} | ${it.locations.map(locOf).join(', ') || '-'}`),
  diffs: (compare?.w3?.diffs ?? []).map(d => `${d.diff} => ${d.decision}`),
}), { schema: FIXES, phase: 'Fix options', ...M('W9') })
const removedFixes = []
const fixList = (fixesRaw?.fixes ?? []).map((f, i) => ({ id: `F${i + 1}`, ...f, itemIds: splitIds(f.items).filter(id => fixItemIds.has(id)) }))
  .filter(f => f.itemIds.length || (removedFixes.push({ id: f.id, fix: f.fix, why: `rests on no ledger item given (${f.items || 'none'})` }), false))
const groupList = (fixesRaw?.groups ?? []).map((g, i) => ({ id: `G${i + 1}`, ...g }))
let room = LIMITS.fixes
const fixesKept = [], groupsKept = []
for (const f of fixList) { if (room > 0) { fixesKept.push(f); room-- } else notSeen.fixesCut.push(f.fix) }
for (const g of groupList) { if (room > 0) { groupsKept.push(g); room-- } else notSeen.fixesCut.push(`${g.kind}: ${g.members} (${g.why})`) }

// ---- stage 15: one refuter per fix (is it the world's practice) and per group (a verdict for every member) ----
phase('Fix options')
const fixClaim = (rung, fix, worldSolution, ground) => [`Fix option (${rung}): ${fix}`, `World's solution: ${worldSolution}`,
  "It rests on these findings' quotes:", bulletLines(ground)].join('\n')
const groupClaim = (kind, members, why, fixes) => [`Group (${kind}): ${members}`, `Why: ${why}`, `Fixes: ${fixes.join('; ') || '(none)'}`].join('\n')
const fixTargets = [
  ...fixesKept.map(f => ({ kind: 'fix', id: f.id, text: fixClaim(f.rung, f.fix, f.worldSolution,
    f.itemIds.map(id => itemById.get(id)).flatMap(it => quoted(it.evidence).map(x => `${it.id} ${x}`))) })),
  ...groupsKept.map(g => ({ kind: 'group', id: g.id, text: groupClaim(g.kind, g.members, g.why, fixesKept.map(f => `${f.id} ${line1(f.fix)}`)) })),
]
const fixVerdicts = await parallel(fixTargets.map(t => () => ask('W10', `W10 ${t.id}`, W10_FIX_PROMPT({ prFiles: PR_FILES_TEXT,
  group: t.kind === 'group', lenses: LENS.W10fixes, text: t.text }), { schema: t.kind === 'group' ? GROUP_VERDICT : VERDICT, phase: 'Fix options', ...M('W10fixes') })))
fixTargets.forEach((t, i) => { t.verdict = fixVerdicts[i] })
targets.push(...fixTargets)
const fixVerdictOf = id => fixTargets.find(t => t.id === id)?.verdict ?? null
for (const f of fixesKept) if (fixVerdictOf(f.id)?.verdict === 'falls') removedFixes.push({ id: f.id, fix: f.fix, why: 'refuted' })
const removedIds = new Set(removedFixes.map(f => f.id))
for (const g of groupsKept) {
  const v = fixVerdictOf(g.id)
  const fell = new Set((v?.members ?? []).filter(m => m?.verdict === 'falls').map(m => String(m.id).trim()))
  const kept = splitIds(g.members).filter(id => !fell.has(id) && !removedIds.has(id) && (fixItemIds.has(id) || fixesKept.some(f => f.id === id)))
  g.memberVerdicts = v?.members ?? []
  g.dropped = splitIds(g.members).filter(id => !kept.includes(id))
  if (v?.verdict === 'falls' || kept.length < 2) { removedFixes.push({ id: g.id, fix: `${g.kind}: ${g.members}`, why: v?.verdict === 'falls' ? 'refuted' : `fewer than two members left (dropped ${g.dropped.join(', ') || 'none'})` }); continue }
  g.members = kept.join(', ')
}
const goneIds = new Set(removedFixes.map(f => f.id))
for (const it of ledgerItems) it.fixes = fixesKept.filter(f => !goneIds.has(f.id) && f.itemIds.includes(it.id)).map(f => f.id)

// ---- the last stage (task 20ffe7): what could go as a whole. Findings come from reading what the PR has, so they
// lean toward adding to it; this stage puts the PR beside the smallest solution W2 drew from the purpose alone (it saw
// no diff), and counts whether fixing every finding grows the PR. It reads no node, so the node limit never cuts it.
// Nothing refutes it: the report shows its answers as candidates, and a finding a removal makes unnecessary carries
// the removal's id in mootIf ----
phase('Remove')
const smallestOf = g => {
  if (!g) return [`(not drawn: ${structure.noParts ? 'no parts' : !purpose ? 'no purpose' : 'the blind reader returned nothing'})`]
  if (g.questionStands === false) return [`Build nothing: ${line1(g.whyQuestion) || 'nothing needs building for this purpose'}`]
  const d = designList(g)
  return d.length ? d : ['(not drawn: the blind reader named no element)']
}
const SMALLEST = smallestOf(compare?.general)
const liveFixes = fixesKept.filter(f => !goneIds.has(f.id))
const removal = structure.noParts ? (ledger.skipped('Remove', 'Remove', 'noParts'), null) : await ask('Remove', 'Remove', REMOVE_PROMPT({
  prFiles: PR_FILES_TEXT, structure: STRUCTURE_TEXT, purpose: PURPOSE_TEXT, lines: LINES_TEXT, smallest: SMALLEST,
  items: fixItems.map(it => `${it.id} [${it.findingKind ?? '-'}; ${it.route}]: ${String(it.claim).replace(/\n+/g, ' ')} | ${it.locations.map(locOf).join(', ') || '-'}`),
  fixes: liveFixes.map(f => `${f.id}: ${line1(f.fix)} | ${f.itemIds.join(', ')}`),
}), { schema: REMOVAL, phase: 'Remove', ...M('Remove') })
// an id the stage names must be a finding it was shown; others are dropped and counted (counts.repairs.removal)
const shownIds = ids => ids.filter(id => fixItemIds.has(id) || (repairs.removal.unknown.push(id), false))
const removable = (removal?.removable ?? []).filter(x => !blank(x?.what)).map((x, i) => ({ id: `R${i + 1}`, what: x.what, kind: x.kind ?? 'other',
  at: x.at ?? '', why: x.why ?? '', lines: Number.isInteger(x.lines) ? x.lines : 0, moots: shownIds(splitIds(x.moots)) }))
const patches = (removal?.patches ?? []).filter(x => shownIds([String(x?.id ?? '').trim()]).length)
  .map(x => ({ id: String(x.id).trim(), why: x.why ?? '', cause: x.cause ?? '' }))
for (const it of ledgerItems) {
  it.mootIf = removable.filter(r => r.moots.includes(it.id)).map(r => r.id)
  const p = patches.find(x => x.id === it.id)
  if (p) it.patch = { why: p.why, cause: p.cause }
}
const growth = removal ? { direction: removal.growthDirection ?? 'flat', lines: Number.isInteger(removal.growthLines) ? removal.growthLines : 0,
  mechanisms: Number.isInteger(removal.growthMechanisms) ? removal.growthMechanisms : 0, why: removal.growthWhy ?? '' } : null

// ---- counts (section 4) ----
function countsOf() {
  const countBy = (list, key) => list.reduce((acc, x) => { const k = key(x) ?? 'none'; acc[k] = (acc[k] ?? 0) + 1; return acc }, {})
  const stages = ledger.stages
  return {
    stages,
    allNull: Object.entries(stages).filter(([, e]) => e.started > 0 && e.returned === 0).map(([s]) => s),
    notSeen,                                                 // never went through an agent: null, cut, not dug
    seenUndecided: {                                         // an agent looked and it did not settle
      // n.status, not n.result.status: a split none of whose child questions was dug (settleSplits) is unverified too
      unverifiedNodes: nodes.filter(n => n.result && n.status === 'unverified').map(n => n.question),
      undecidedNodes: nodes.filter(n => n.result && n.result.status === 'undecided').map(n => n.question),
      refuteUnverifiable: targets.filter(t => t.verdict?.verdict === 'unverifiable').map(t => t.id),
      refuteSuspected: targets.filter(t => t.verdict?.verdict === 'suspected').map(t => t.id),   // the two refuters split
    },
    meansLeak: leaked,                                       // words of the means still in purpose or kind after the second ask
    redig,                                                   // stage 9: unverified nodes asked once more, and how many settled
    ledgerStates: countBy(ledgerItems, it => it.state),
    routes: countBy(ledgerItems, it => it.route),
    repairs,
    quotes,
    nodesUsed: used, nodeLimit: LIMITS.nodes, depth, w8Rounds: round,
  }
}

// ---- the record: returned, not written (section 3). The conversation (my-turn-prep.py --save-record) or
// my-turn-headless.py writes it to files.record; it is also the report materials ----
const nodeOut = n => ({ id: n.id, key: n.key, question: n.question, rootClass: n.rootClass, origin: n.origin ?? null, depth: n.depth,
  parents: n.parents, alsoFrom: n.alsoFrom, weight: n.weight, where: n.where, status: n.status, note: n.note,
  reused: n.reused, redug: !!n.redug, dependsOnUnverified: n.dependsOnUnverified, resultStatus: n.result?.status ?? null,
  answer: n.result?.answer ?? null, files: n.result?.files ?? [], urls: n.result?.urls ?? [], evidence: n.result?.evidence ?? [],
  parts: n.result?.parts ?? [], premises: n.result?.premises ?? [], children: n.result?.children ?? [],
  worth: n.result?.worth ?? null, findingKind: n.result?.findingKind ?? null, locations: n.result?.locations ?? [],
  cost: n.result?.cost ?? '', finePremise: n.result?.finePremise ?? '',
  verdict: n.verdict ?? null })
const itemOut = it => ({ id: it.id, state: it.state, findingKind: it.findingKind, question: it.question, claim: it.claim,
  locations: it.locations, evidence: it.evidence, from: it.from, cost: it.cost, worth: it.worth,
  ...(it.reopenedBecause ? { reopenedBecause: it.reopenedBecause } : {}),
  verdict: it.verdict ?? null, label: it.label, level: it.level, route: it.route, into: it.into, why: it.why, rule: it.rule, fixes: it.fixes ?? [],
  mootIf: it.mootIf ?? [], ...(it.patch ? { patch: it.patch } : {}) })
return {
  version: RECORD_VERSION, pr: A.pr, repo: A.repo ?? null, now: A.now ?? null, stance: A.stance,
  base: P.base, head: P.head, patchId: P.patchId ?? null, stat: P.stat ?? null, excluded: P.excluded ?? [],
  purpose: purpose ? { purpose: purpose.purpose ?? '', means: purpose.means ?? [], kind: purpose.kind ?? '', claims: purpose.claims ?? [], leaked } : null,
  kind: KIND, structure,
  general: compare ? { text: compare.general?.general ?? null, notFound: compare.notFound, why: compare.why, reused: !!compare.general?.reused,
    askedAgain: compare.asked2, questions: compare.questions, design: compare.general?.design ?? [],
    questionStands: compare.general?.questionStands ?? null, whyQuestion: compare.general?.whyQuestion ?? '' }
    : { text: null, notFound: true, why: structure.noParts ? 'noParts' : purpose ? 'failed' : 'no purpose', reused: false, askedAgain: false, questions: [],
      design: [], questionStands: null, whyQuestion: '' },
  compare: compare?.w3 ?? null, compareRaw: compare?.w3Raw ?? null,
  smells: smellQs.map((q, i) => ({ id: `S${i + 1}`, question: q, fixed: i < SMELL_QUESTIONS.length, eye: smellEye[i], answer: smells?.[i] ?? null,
    verdict: targets.find(t => t.id === `S${i + 1}`)?.verdict ?? null })),
  roots: roots.map(n => n.id),
  nodes: nodes.map(nodeOut),
  gapRounds,
  // the ledger of findings (stage 11) with the lines drawn (stage 13); my-turn-prep.py --check-report reads it
  ledger: ledgerItems.map(itemOut), linesReturned: !!lines,
  fixes: { fixes: fixesKept, groups: groupsKept, searched: fixesRaw?.searched ?? null, outside: fixesRaw?.outside ?? [],
    verdicts: fixTargets.map(t => ({ id: t.id, verdict: t.verdict ?? null })),
    removed: removedFixes, returned: !!fixesRaw },
  // the last stage: the smallest solution it was shown, what could go (R1, R2 ...), the findings that patch a symptom,
  // and the growth if every finding is fixed (null when the stage did not return)
  removal: { returned: !!removal, smallest: SMALLEST, removable, patches, growth },
  undecided: nodes.filter(n => n.status === 'undecided').map(n => ({ id: n.id, question: n.question, answer: n.result?.answer ?? null })),
  restsOnUnverified: nodes.filter(n => n.dependsOnUnverified).map(n => n.id),
  unread: A.unread ?? [],
  priorFindings: A.priorFindings ?? [],
  reusedFromPrior: nodes.filter(n => n.reused).map(n => ({ id: n.id, question: n.question, sameFiles: n.result?.files ?? [] })),
  counts: countsOf(),
}
