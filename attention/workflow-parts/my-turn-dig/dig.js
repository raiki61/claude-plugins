// ---- run ----
// stage 1: the purpose with the means taken out. The kind sentence and the purpose go to the blind reader of stage 3,
// so code looks for the words of the means in them and asks once more if any leaked (decision 3 of the redesign).
// A word of the means (meansWords in attention/prompts/helpers.js): one with a hyphen, an underscore, a digit, a slash, a dot or an inner capital (a name of this
// PR's choice), or a run of four or more kanji or katakana
phase('Purpose')
const leaksOf = r => {
  if (!r) return []
  const text = `${r.purpose ?? ''}\n${r.kind ?? ''}`.toLowerCase()
  return meansWords(r.means ?? []).filter(w => text.includes(w.toLowerCase()))
}
const askPurpose = (leaked, label) => ask('Purpose', label, PURPOSE_PROMPT({ prFiles: PR_FILES_TEXT, lenses: LENS.Purpose, leaked }),
  { schema: PURPOSE, phase: 'Purpose', ...M('Purpose') })
let purpose = await askPurpose([], 'Purpose')
let leaked = leaksOf(purpose)
if (leaked.length) {
  const again = await askPurpose(leaked, 'Purpose again')
  if (again) { purpose = again; leaked = leaksOf(again) }
}
const KIND = purpose?.kind ?? ''
const PURPOSE_TEXT = purpose?.purpose || '(not available: the purpose stage returned nothing)'

phase('Structure')
const structure = await ask('W1', 'W1 structure', W1_PROMPT({ prFiles: PR_FILES_TEXT, extraSmells: LIMITS.extraSmells,
  smellQuestions: SMELL_QUESTIONS.map((q, i) => `(${i + 1}) ${q}`) }),
  { schema: STRUCTURE, phase: 'Structure', ...M('W1') })
if (!structure) return { stopped: 'W1', counts: countsOf() }   // the only stage that stops the run (section 4)
const STRUCTURE_TEXT = structure.noParts ? `(no parts: ${structure.noPartsReason})` : structure.structure

phase('Compare')
const extra = (structure.extraSmells ?? []).filter(x => !blank(x?.question))
const extraKept = extra.slice(0, Math.max(0, LIMITS.extraSmells))
notSeen.extraSmellsCut.push(...extra.slice(extraKept.length).map(x => x.question))
// stage 5: the lens eyes. Fixed eyes always; privilege only when prep found identity or permission lines, standards
// only when the structure names two standards or more
const standards = (structure.standards ?? []).filter(x => !blank(x))
const EYES = [
  ['rules', () => EYE_RULES({})],
  ['prior', () => EYE_PRIOR({ prior: PRIOR_FOR_EYE })],
  ['minimal', () => EYE_MINIMAL({ purpose: PURPOSE_TEXT, lines: LINES_TEXT })],
  ['hygiene', () => EYE_HYGIENE({})],
  ['ratio', () => EYE_RATIO({ lines: LINES_TEXT })],
  ['tests', () => EYE_TESTS({ deleted: DELETED_TESTS })],
  ...(IDENTITY.length ? [['privilege', () => EYE_PRIVILEGE({ signals: IDENTITY })]] : []),
  ...(standards.length >= 2 ? [['standards', () => EYE_STANDARDS({ standards })]] : []),
].map(([name, text]) => ({ name, text: text() }))
// one list for the fixed smells, W1's extra smells and the eyes: S1, S2 ... in this order. An eye's question is its
// first line (the root question and the refuter see it)
const smellQs = [...SMELL_QUESTIONS, ...extraKept.map(x => x.question), ...EYES.map(e => `Lens eye ${e.name}: ${line1(e.text)}`)]
const smellEye = [...SMELL_QUESTIONS.map(() => null), ...extraKept.map(() => null), ...EYES.map(e => e.name)]

// stage 3: the blind reader gets the kind sentence and the purpose sentence only, never the means, the PR or the rules
const askW2 = (hidden, label) => {
  const judge = A.roles?.W2 ?? A.blindJudge
  // a plugin's blind-judge agent keeps its own model; the headless role and the default agent take the W2fallback model
  const opts = { schema: GENERAL, phase: 'Compare', agentType: judge ?? 'general-purpose',
    ...(A.blindJudge && !A.roles?.W2 ? {} : M('W2fallback')) }
  const body = W2_PROMPT({ kind: KIND, purpose: PURPOSE_TEXT, hidden, noTools: !judge, lenses: LENS.W2 })
  // [s7.5] the blind judge gets no shared rules, diff, PR text or repository name: only the kind and purpose sentences
  return ledger.track('W2', label, () => agent(body, { label, ...opts }), opts.model)
}
let GENERAL_TEXT = ''
const designList = general => (general?.questionStands === false ? [] : (general?.design ?? []))
  .map(d => `${d.id}: ${d.element} (adds: ${d.adds || '-'}; removes: ${d.removes || '-'})`)
const askW3 = (label, general) => ask('W3', label, W3_PROMPT({ prFiles: PR_FILES_TEXT, structure: structure.structure, general: general.general,
  design: designList(general), means: purpose?.means ?? [], lenses: LENS.W3 }), { schema: COMPARE, phase: 'Compare', ...M('W3') })

const [compare, smells] = await parallel([
  async () => {
    if (structure.noParts) { ledger.skipped('W2', 'W2 general', 'noParts'); ledger.skipped('W3', 'W3 compare', 'noParts'); return null }
    if (!purpose) { ledger.skipped('W2', 'W2 general', 'Purpose returned nothing'); ledger.skipped('W3', 'W3 compare', 'Purpose returned nothing'); return null }
    const old = reuseGeneral(KIND, PURPOSE_TEXT)
    // a reused text keeps the questions that produced it (it may be the answer to the second question)
    const questions = old && Array.isArray(old.questions) && old.questions.length ? [...old.questions]
      : [W2_PROMPT({ kind: KIND, purpose: PURPOSE_TEXT, hidden: [], noTools: false, lenses: '' })]
    let general = null
    if (old) {
      ledger.reused('W2', 'W2 general')
      general = { general: old.text, notFound: false, reused: true, design: old.design ?? [], questionStands: old.questionStands ?? true, whyQuestion: old.whyQuestion ?? '' }
    } else general = await askW2([], 'W2 general')
    const hidden = (structure.hiddenChoices ?? []).filter(x => !blank(x))
    let w3 = null
    let asked2 = !!old?.askedAgain
    if (general && !general.notFound) {
      GENERAL_TEXT = general.general
      w3 = await askW3('W3 compare', general)
    }
    // step 8: too generic to compare (or nothing came) -> ask the same judge once more with the hidden-choice questions
    if (general && (general.notFound || w3?.comparable === false) && hidden.length) {
      asked2 = true
      const q2 = W2_PROMPT({ kind: KIND, purpose: PURPOSE_TEXT, hidden, noTools: false, lenses: '' })
      if (!questions.includes(q2)) questions.push(q2)
      const again = await askW2(hidden, 'W2 general again')
      if (again && !again.notFound) {
        general = again
        GENERAL_TEXT = again.general
        w3 = await askW3('W3 compare again', again)
      }   // otherwise keep the first answer as it was: notFound stays notFound, too generic stays notComparable
    }
    const notFound = !general || !!general.notFound || w3?.comparable === false
    const why = !general ? 'noAnswer' : general.notFound ? 'notFound' : w3?.comparable === false ? 'notComparable' : null
    if (notFound && !w3) ledger.skipped('W3', 'W3 compare', general ? 'general structure not found' : 'W2 returned nothing')
    return { general, w3: notFound ? null : w3, w3Raw: w3, notFound, why, asked2, questions }
  },
  () => parallel(smellQs.map((q, i) => () => smellEye[i]
    ? ask('W4', `W4 eye ${smellEye[i]}`, EYE_PROMPT({ prFiles: PR_FILES_TEXT, eye: EYES.find(e => e.name === smellEye[i]).text,
      lenses: LENS.eyes[smellEye[i]] ?? '', notAFinding: NOT_A_FINDING, findingFields: FINDING_FIELDS_TEXT }), { schema: SMELL, phase: 'Compare', ...M('W4') })
    : ask('W4', `W4 smell ${i + 1}`, W4_PROMPT({ prFiles: PR_FILES_TEXT, question: q, notAFinding: NOT_A_FINDING, findingFields: FINDING_FIELDS_TEXT }),
      { schema: SMELL, phase: 'Compare', ...M('W4') }))),
])
if (!GENERAL_TEXT) GENERAL_TEXT = '(not available: the general structure was not found or not asked)'
const quietEyes = EYES.filter(e => smells?.[smellEye.indexOf(e.name)]?.verdict === 'none').map(e => e.name)

phase('Dig')
const rootSpecs = buildRoots(structure, compare, smells ?? [], smellQs, purpose)
const roots = rootSpecs.map((r, i) => newNode({ question: r.question, rootClass: r.rootClass, rootIdx: i, where: r.where, origin: r.origin, weight: 'big' }))

const shared = W6_SHARED({ prFiles: PR_FILES_TEXT, structure: STRUCTURE_TEXT, general: GENERAL_TEXT, notAFinding: NOT_A_FINDING,
  purpose: PURPOSE_TEXT, departure: lensText(LENS_TABLE.W6_SHARED), findingFields: FINDING_FIELDS_TEXT })
let level = roots
let dry = 0
const gapRounds = []
const digLevel = async (lv) => {
  const share = allot(lv, LIMITS.nodes - used)
  for (const n of share.cut) { n.status = 'unverified'; n.note = 'not dug: node cap'; notSeen.cut.push(n.question); markUnverified(...upOf(n)) }
  const answers = await parallel(share.kept.map(n => async () => {
    const old = reuse(n)
    if (old) { ledger.reused('W6', `W6 ${n.id}`); n.reused = true; n.priorVerdict = old.verdict; return old.result }
    used++
    return ask('W6', `W6 ${n.id}`, W6_PROMPT(w6Input(shared, n)), { schema: NODE, phase: 'Dig', ...M('W6') })
  }))
  const children = []
  share.kept.forEach((n, i) => {
    const r = answers[i]
    if (!r) { n.status = 'unverified'; n.note = 'not seen: the agent returned nothing'; notSeen.nullNodes.push(n.question); markUnverified(...upOf(n)); return }
    n.result = r
    n.status = r.status
    if (UNSURE.includes(r.status)) markUnverified(...upOf(n))
    if (r.status !== 'split') return
    for (const c of r.children ?? []) {
      if (blank(c.question)) continue
      if (blank(c.howParentChanges)) { repairs.childrenWithoutHow.push(`${n.id}: ${line1(c.question)}`); continue }
      children.push({ id: `q${++nextChild}`, parent: n.id, question: c.question, weight: c.weight, where: c.where })
    }
  })
  return children
}
dig: while (dry < 2) {                                   // W8 loop-until-dry (section 3)
  while (level.length) {                                 // no depth limit; the node cap stops runaways
    const children = await digLevel(level)
    const splits = level.filter(n => n.status === 'split')
    depth = Math.max(depth, ...level.map(n => n.depth))
    if (!children.length) { settleSplits(splits, children); level = []; break }
    const w7 = await clusterBatch(children, `W7 depth ${level[0].depth + 1}`)
    level = clustersToLevel(w7.checked, level[0].depth + 1)
    if (w7.lost) {                                       // section 4, layer 1: stop digging, go to W9
      for (const c of w7.lost) { notSeen.afterNullMerge.push(c.question); markUnverified(c.parent) }
      break dig
    }
    settleSplits(splits, children)
  }
  round++
  const readFiles = new Set([
    ...nodes.flatMap(n => (n.result?.files ?? []).map(norm)),
    ...nodes.flatMap(n => (n.result?.evidence ?? []).map(pathOf).filter(Boolean)),
    ...(smells ?? []).flatMap(s => (s?.evidence ?? []).map(pathOf).filter(Boolean)),
  ])
  // a file the PR deleted is not at the head: only the diff shows it, so it is not asked to be read
  const deleted = p => ['gone', 'absent'].includes(P.fingerprints?.[p])
  const unreadChanged = (P.changed ?? []).filter(p => !(P.excluded ?? []).includes(p) && !readFiles.has(p) && !deleted(p))
  const gaps = await ask('W8', `W8 round ${round}`, W8_PROMPT({
    prFiles: PR_FILES_TEXT, structure: STRUCTURE_TEXT,
    mechanisms: (structure.mechanisms ?? []).map(m => `${m.mechanism} (premise: ${m.premise})`),
    selfMade: (structure.selfMade ?? []).map(s => `${s.part} [${s.files}]`),
    smells: (smells ?? []).map((s, i) => `(${i + 1}) ${s ? `${s.verdict}: ${line1(s.answer)}` : 'not returned'}`),
    tree: nodes.map(n => `- ${n.id} [${n.status}] ${line1(n.question)} => ${line1(n.result?.answer)}`),
    unreadChanged, unread: A.unread ?? [], round, oddRound: round % 2 === 1, quietEyes,
  }), { schema: GAPS, phase: 'Dig', ...M('W8') })
  if (!gaps) { gapRounds.push({ round, returned: false }); break }   // counted as null by the ledger: the check did not run
  const gapItems = (gaps.gaps ?? []).filter(g => !blank(g.question)).map(g => ({ id: `q${++nextChild}`, parent: null, question: g.question, weight: 'big', where: g.where, why: g.why }))
  const log1 = { round, returned: true, reason: gaps.reason, gaps: gapItems.map(g => ({ question: g.question, why: g.why, outcome: 'pending' })) }
  gapRounds.push(log1)
  if (gapItems.length && LIMITS.nodes - used <= 0) {
    gapItems.forEach((g, i) => {
      if (seen.has(keyOf(g.question))) { log1.gaps[i].outcome = 'seen'; return }
      log1.gaps[i].outcome = 'cut'; notSeen.gapsAfterCap.push(g.question)
    })
    break
  }
  const w7 = gapItems.length ? await clusterBatch(gapItems, `W7 gaps round ${round}`) : null
  level = w7 ? clustersToLevel(w7.checked, 0, 8) : []
  w7?.lost?.forEach(g => { g.outcome = 'unverified'; notSeen.afterNullMerge.push(g.question) })
  gapItems.forEach((g, i) => { log1.gaps[i].outcome = g.outcome ?? 'unknown' })
  if (w7?.lost) break
  level.forEach((n, i) => { n.rootIdx = roots.length + nodes.length + i; n.origin = `gap round ${round}` })
  dry = level.length ? 0 : dry + 1
}

// ---- stage 9: every node W6 answered "unverified" (not the ones the cap or a null left unanswered) is dug once more,
// outside the node cap, with its earlier answer as the lead. It may not split: a split answer is not taken (the
// earlier answer stays). Its ancestors keep dependsOnUnverified: what they rested on was unsure when they answered ----
const redigTargets = nodes.filter(n => n.result?.status === 'unverified' && n.status === 'unverified')
redig.asked = redigTargets.length
const redone = await parallel(redigTargets.map(n => () => ask('Redig', `Redig ${n.id}`,
  W6_PROMPT(w6Input(shared, n, `${n.result.answer ?? ''}\nAssumed without checking: ${(n.result.premises ?? []).join('; ') || 'nothing'}`)),
  { schema: NODE, phase: 'Dig', ...M('Redig') })))
redigTargets.forEach((n, i) => {
  const r = redone[i]
  if (!r) return
  if (r.status === 'split') { repairs.redigSplit.push(n.id); return }
  n.result = r; n.status = r.status; n.redug = true; n.reused = false; n.priorVerdict = null
  if (!UNSURE.includes(r.status)) redig.settled++
})

// ---- quote check (section 3). The script cannot read files, so one agent per batch runs my-turn-prep.py --quotes,
// whose code compares each quote with the line it names. Evidence whose quote is not there is dropped; a leaf or a
// smell answer left with none is unverified and is not refuted. Evidence not checked is kept and counted ----
phase('Quotes')
const QC = P.quoteCheck   // prep: { runPython, prep } (the plugin's scripts, absolute paths)
const checkable = e => e.line > 0 && !blank(e.quote) && !blank(e.path) && !isUrl(e.path)
// the evidence, and (stage 10) the locations of a finding: a location whose quote fails is dropped and counted, and
// does not make its node unverified (the evidence decides that)
const holders = [
  ...nodes.filter(n => n.result).map(n => ({ id: n.id, node: n, owner: n.result })),
  ...(smells ?? []).map((s, i) => ({ id: `S${i + 1}`, smell: s, owner: s })).filter(h => h.owner),
].flatMap(h => ['evidence', 'locations'].map(field => ({ ...h, field }))).filter(h => h.owner[h.field]?.length)
const quoteKey = e => `${e.path}\n${e.line}\n${e.quote}`
const qid = new Map()   // quoteKey -> { id, path, line, quote, sum }
for (const h of holders) for (const e of h.owner[h.field]) {
  if (!checkable(e) || qid.has(quoteKey(e))) continue
  const id = `Q${qid.size + 1}`   // the id is in the sum too: a row copied under another id is garbled, not checked
  qid.set(quoteKey(e), { id, path: e.path, line: e.line, quote: e.quote, sum: fnv(`${id}\n${quoteKey(e)}`) })
}
const qItems = [...qid.values()]
quotes.items = qItems.length
const missing = new Map()   // item id -> why
// one line, each JSON line as one base64 word (the item's id in front, so a word copied wrong is garbled under that id):
// the headless run's rule Bash(bash <run-python.sh> <my-turn-prep.py> --quotes --b64 *) matches it. A here-document did
// not match and was denied (dontAsk), so the headless runs of PR 2574 and 2594 checked no quote
const quoteCommand = batch => [
  `bash ${shq(QC.runPython)} ${shq(QC.prep)} --quotes --b64`,
  b64(asciiJson({ workdir: A.workdir, base: P.base, head: P.head, recordDir: P.recordDir ?? '' })),
  ...batch.map(q => `${q.id}:${b64(asciiJson([q.id, q.path, q.line, q.quote, q.sum]))}`),
].join(' ')
// the Quotes agent only runs the command and relays its output. "Add nothing": the same haiku copy in dig-world's
// re-fetch added the 6 characters " 2>&1 at the end, the headless run's rule refused it, and its excerpts went
// unchecked (a rerun on PR 2560)
const quotesText = (command, again = '') => `Run the command below once, exactly as written, and do nothing else. It is one line: keep it on one line and do not change a character of it. Add nothing before or after it: no quote, no redirection such as 2>&1, no cd. Each word carries a checksum, and a word copied wrong is counted, not checked.

\`\`\`bash
${command}
\`\`\`

The command prints one JSON object. Return its checked, missing (each {id, why}) and garbled as they are, with ran true and error "". If the command fails or prints no JSON, return ran false, checked 0, missing and garbled empty, and the error text in error.${again ? `

## Why you are asked again

The last try did not run the command (${again}). The command is allowed only as the exact line above, with nothing added or changed. Copy it again, character for character.` : ''}`
if (!qItems.length) ledger.skipped('Quotes', 'Quotes', 'no quoted evidence')
else if (!QC?.runPython || !QC?.prep) {
  ledger.skipped('Quotes', 'Quotes', 'prep.quoteCheck missing'); quotes.unchecked.push(...qItems.map(q => q.id))
  quotes.uncheckedWhy.push(`${qItems.length} quotes not checked, prep.quoteCheck missing`)
}
else {
  const size = Math.max(1, LIMITS.quoteBatch)
  const batches = []
  for (let i = 0; i < qItems.length; i += size) batches.push(qItems.slice(i, i + size))
  quotes.agents = batches.length
  const results = await parallel(batches.map((b, i) => async () => {
    const command = quoteCommand(b), opts = { schema: QUOTES, phase: 'Quotes', ...M('Quotes') }
    const r = await ask('Quotes', `Quotes ${i + 1}`, quotesText(command), opts)
    if (r?.ran === true) return r
    // the agent did not run it (a copy with characters added is refused): once more, with the reason
    const why = line1(r?.error).slice(0, 300) || 'nothing came back'
    return (await ask('Quotes', `Quotes ${i + 1} again`, quotesText(command, why), opts)) ?? { ran: false, error: why }
  }))
  batches.forEach((b, i) => {
    const r = results[i], ids = new Set(b.map(q => q.id))
    // a batch the agent did not run, or whose count differs from what was sent (a line lost in the copy), is not trusted;
    // the reason goes to the report (my-turn-deep step 15), not only the count
    if (!r || r.ran !== true || r.checked !== b.length) {
      quotes.unchecked.push(...ids)
      const why = r?.ran === true ? `checked ${r.checked} of ${b.length}` : `not run (${line1(r?.error).slice(0, 300) || 'nothing came back'})`
      quotes.uncheckedWhy.push(`Quotes ${i + 1}: ${b.length} quotes not checked, ${why}`)
      return
    }
    quotes.checked += b.length
    const garbled = new Set((r.garbled ?? []).filter(id => ids.has(id)))
    quotes.garbled.push(...garbled)
    for (const m of r.missing ?? []) if (ids.has(m.id) && !garbled.has(m.id)) missing.set(m.id, line1(m.why) || 'not found on that line')
  })
}
for (const h of holders) {
  const kept = []
  for (const e of h.owner[h.field]) {
    const q = checkable(e) ? qid.get(quoteKey(e)) : null
    if (q && missing.has(q.id)) quotes.dropped.push({ where: h.id, field: h.field, path: e.path, line: e.line, quote: e.quote, why: missing.get(q.id) })
    else kept.push(e)
  }
  if (kept.length === h.owner[h.field].length) continue
  h.owner[h.field] = kept
  if (h.field === 'locations') continue
  // what still supports it: a checked line quote, or a web page quote (not checked, so not dropped)
  if (kept.some(e => checkable(e) || (isUrl(e.path) && !blank(e.quote)))) continue
  if (h.node && h.node.status === 'leaf') {
    // the result too: the record writes resultStatus from it, and the next run reuses that status (not a leaf again)
    h.node.status = 'unverified'; h.owner.status = 'unverified'; h.node.note = 'leaf, but every quote failed the quote check'
    h.node.priorVerdict = null; markUnverified(...upOf(h.node)); quotes.toUnverified.push(h.id)
  } else if (h.smell && h.smell.verdict === 'smell') {
    h.smell.verdict = 'unverified'; quotes.toUnverified.push(h.id)
  }
}

// no line and quote, no finding (design section 3, W10): a smell answer with no quote that is a line or a web page is
// unverified and not refuted, like one whose quotes all failed. A leaf has no field that says it claims a problem, so the
// trace refuter says it (problem), and the votes are combined with the same rule (combineVotes below). Pattern from
// bug-hunt.js "If you cannot point at the line, it is not a finding" (L170, Apache-2.0), enforced in code here
const supported = ev => (ev ?? []).some(e => checkable(e) || (isUrl(e.path) && !blank(e.quote)))
;(smells ?? []).forEach((s, i) => {
  if (s?.verdict !== 'smell' || supported(s.evidence)) return
  s.verdict = 'unverified'; quotes.toUnverified.push(`S${i + 1}`); quotes.noQuote.push(`S${i + 1}`)
})

