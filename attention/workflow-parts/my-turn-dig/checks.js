// ---- section 4, layer 2: empty fields. The table of fields that may be empty lives here (and in the dry test) ----
// one checker per stage: (answer, helpers) adds the paths of the fields that are blank but must not be
const EMPTY_CHECKS = new Map([
  ['Purpose', (r, { need, each }) => {
    need('purpose', r.purpose); need('kind', r.kind); need('means', r.means)
    each('claims', r.claims, (x, p) => { need(`${p}.claim`, x.claim); need(`${p}.at`, x.at) })
  }],
  ['W1', (r, { need, each }) => {
    need('structure', r.structure, !r.noParts)
    need('mechanisms', r.mechanisms, !r.noParts); need('selfMade', r.selfMade, !r.noParts)
    need('noPartsReason', r.noPartsReason, !!r.noParts)
    each('mechanisms', r.mechanisms, (x, p) => { need(`${p}.mechanism`, x.mechanism); need(`${p}.premise`, x.premise) })
    each('selfMade', r.selfMade, (x, p) => { need(`${p}.part`, x.part); need(`${p}.why`, x.why) })
    each('extraSmells', r.extraSmells, (x, p) => { need(`${p}.question`, x.question); need(`${p}.whyNotCovered`, x.whyNotCovered) })
  }],
  ['W2', (r, { need, each }) => {
    need('general', r.general, !r.notFound)
    need('whyQuestion', r.whyQuestion)
    need('design', r.design, r.questionStands === true)
    each('design', r.design, (x, p) => { need(`${p}.id`, x.id); need(`${p}.element`, x.element) })
  }],
  ['W3', (r, { need, each }) => {
    need('diffs', r.diffs, r.comparable !== false)
    need('whyNotComparable', r.whyNotComparable, r.comparable === false)
    each('diffs', r.diffs, (x, p) => {
      need(`${p}.diff`, x.diff); need(`${p}.basis`, x.basis)
      need(`${p}.ifThreeMore`, x.ifThreeMore, x.decision === 'may-differ')
    })
  }],
  ['W4', (r, { need, each, finding }) => {
    need('answer', r.answer); need('evidence', r.evidence)
    each('evidence', r.evidence, (x, p) => { need(`${p}.path`, x.path); need(`${p}.quote`, x.quote, r.verdict === 'smell') })
    finding(r.verdict === 'smell')
  }],
  ['W6', (r, { need, each, finding }) => {
    need('answer', r.answer); need('files', r.files)
    need('worth', r.worth, r.status === 'leaf')
    need('finePremise', r.finePremise, r.status === 'leaf' && r.worth === 'fine')
    finding(r.status === 'leaf' && r.worth === 'fix')
    need('evidence', r.evidence, r.status === 'leaf')
    need('children', r.children, r.status === 'split')
    each('evidence', r.evidence, (x, p) => { need(`${p}.path`, x.path); need(`${p}.quote`, x.quote) })
    each('children', r.children, (x, p) => { need(`${p}.question`, x.question); need(`${p}.howParentChanges`, x.howParentChanges) })
  }],
  ['W7', (r, { need, each }) => {
    need('clusters', r.clusters, blank(r.dropped))
    each('clusters', r.clusters, (x, p) => { need(`${p}.key`, x.key); need(`${p}.members`, x.members) })
    each('dropped', r.dropped, (x, p) => { need(`${p}.id`, x.id); need(`${p}.why`, x.why) })
  }],
  ['W8', (r, { need, each }) => {
    need('gaps', r.gaps, blank(r.reason)); need('reason', r.reason, blank(r.gaps))
    each('gaps', r.gaps, (x, p) => { need(`${p}.question`, x.question); need(`${p}.why`, x.why) })
  }],
  ['Quotes', (r, { need }) => {
    need('error', r.error, r.ran !== true)
  }],
  ['W9', (r, { need, each }) => {
    need('searched', r.searched)
    need('fixes', r.fixes, LEAF_COUNT > 0)
    each('fixes', r.fixes, (x, p) => { need(`${p}.fix`, x.fix); need(`${p}.worldSolution`, x.worldSolution); need(`${p}.items`, x.items) })
    each('groups', r.groups, (x, p) => { need(`${p}.members`, x.members); need(`${p}.why`, x.why) })
  }],
  ['W10', (r, { need, each, label }) => {
    need('reason', r.reason); need('evidence', r.evidence, r.verdict !== 'unverifiable')
    // the trace refuter: no scenario, no vote; the cost refuter (label "... cost"): no cost, no vote
    need('scenario', r.scenario, 'scenario' in r && r.verdict === 'stands' && !label.endsWith(' cost'))
    need('cost', r.cost, 'cost' in r && r.verdict === 'stands' && label.endsWith(' cost'))
    each('members', r.members, (x, p) => { need(`${p}.id`, x.id); need(`${p}.reason`, x.reason) })
  }],
  ['Lines', (r, { need, each }) => {
    each('items', r.items, (x, p) => { need(`${p}.id`, x.id); need(`${p}.why`, x.why)
      need(`${p}.into`, x.into, x.route === 'fold'); need(`${p}.rule`, x.rule, x.route === 'drop') })
  }],
  ['Remove', (r, { need, each }) => {
    need('growthWhy', r.growthWhy, r.growthDirection === 'grows')
    each('removable', r.removable, (x, p) => { need(`${p}.what`, x.what); need(`${p}.at`, x.at); need(`${p}.why`, x.why) })
    each('patches', r.patches, (x, p) => { need(`${p}.id`, x.id); need(`${p}.why`, x.why); need(`${p}.cause`, x.cause) })
  }],
])
EMPTY_CHECKS.set('Redig', EMPTY_CHECKS.get('W6'))

function emptyFields(stage, r, label = '') {
  const out = []
  const need = (path, value, when = true) => { if (when && blank(value)) out.push(path) }
  const each = (name, list, fn) => (Array.isArray(list) ? list : []).forEach((x, i) => fn(x ?? {}, `${name}[${i}]`))
  // a finder's answer that says something should change names its kind; one of a kind other than breakage, its cost
  const finding = says => {
    need('findingKind', r.findingKind, says)
    need('cost', r.cost, says && !['breakage', 'none', undefined].includes(r.findingKind))
  }
  EMPTY_CHECKS.get(stage)?.(r, { need, each, finding, label })
  return out
}

// ---- section 4, layer 1: the ledger counts every agent started, returned, null, and every empty field ----
function newLedger() {
  const stages = {}
  const at = s => (stages[s] ??= { started: 0, returned: 0, null: [], empty: [], reused: [], skipped: [] })
  return {
    async track(stage, label, run, model) {
      const e = at(stage)
      e.started++
      // the model this stage ran on (the headless launcher checks it against the models the run used)
      if (model) e.models = [...new Set([...(e.models ?? []), model])].sort()
      let r = null
      try { r = await run() } catch { r = null }
      if (!r || typeof r !== 'object') { e.null.push(label); return null }
      r = clean(r)
      if ('evidence' in r) r.evidence = fixEvidence(r.evidence)
      e.returned++
      if ('locations' in r) r.locations = fixEvidence(r.locations)
      for (const field of emptyFields(stage, r, label)) e.empty.push({ label, field })
      return r
    },
    reused(stage, label) { at(stage).reused.push(label) },
    skipped(stage, label, why) { at(stage).skipped.push({ label, why }) },
    stages,
  }
}
const ledger = newLedger()
let LEAF_COUNT = 0
let used = 0, depth = 0, round = 0
const targets = []
// stage 9 and stage 11 fill these; declared here so the counts of a run that stops early can read them
const redig = { asked: 0, settled: 0 }
const ledgerItems = []
const notSeen = { nullNodes: [], cut: [], extraSmellsCut: [], fixesCut: [], gapsAfterCap: [], afterNullMerge: [] }
const repairs = { childrenWithoutHow: [], clusterMissing: [], clusterDuplicate: [], clusterUnknown: [], foldIntoOwnLine: [], droppedKnown: [],
  redigSplit: [], lines: { unknown: [], duplicate: [], missing: [], badFold: [], dropNoRule: [], detailToDesign: [], draftToReport: [], allReport: false },
  removal: { unknown: [] } }
// the quote check (section 3): items sent, items checked, dropped evidence, items not checked (the stage did not run,
// or its count differs from what was sent), lines copied wrong, and the leaves and smell answers left without evidence
const quotes = { items: 0, agents: 0, checked: 0, dropped: [], unchecked: [], uncheckedWhy: [], garbled: [], toUnverified: [], noQuote: [] }

// ---- prompt inputs that do not change during the run ----
const changedClaudeMd = (P.changed ?? []).filter(p => /(^|\/)CLAUDE\.md$/.test(p))
const RULES_TEXT = RULES({
  pr: A.pr, repo: A.repo ?? 'this repository', workdir: A.workdir, head7: String(P.head).slice(0, 7), base7: BASE7,
  stance: A.stance === 'author' ? 'author' : 'reviewer',
  prCommits: (P.commits ?? []).map(c => String(c).slice(0, 7)),
  justifications: F.justifications,
  rulesDocs: (P.rules ?? []).map(r => `\`${r.show ?? `git show ${BASE7}:${r.path}`}\``),
  // with headless roles the CLAUDE.md files are not loaded (CLAUDE_CODE_DISABLE_CLAUDE_MDS), so there is nothing to warn of
  claudeMdChanged: !A.roles && (P.claudeMdChanged || changedClaudeMd.length) ? changedClaudeMd.join(', ') : null,
})
// Data layouts and transport text are written here, next to the values they lay out, not as attention/prompts/*.md
// files: those files hold only viewpoints (what to look at and how to judge) (attention/prompts/README.md).
// every stage text: the shared rules, a "## Stage <name>" heading, then the stage's own text
const stageText = (stage, body) => `${RULES_TEXT}\n\n## Stage ${stage}\n\n${body}`
const ask = (stage, label, body, opts) => ledger.track(stage, label, () =>
  agent(stageText(stage, body), { label, ...opts }), opts?.model)
// where the diff and the PR conversation are; it heads the stage texts ({{prFiles}} in the md files)
const PR_FILES_TEXT = [
  `- Diff file (commit list, --stat, -U10 diff): ${P.diff}${(P.excluded ?? []).length ? ` (lock files left out of the body, still in --stat: ${P.excluded.join(', ')})` : ''}`,
  ...(P.priorDiff ? [`- Diff since the previous run's head ${String(P.priorHead).slice(0, 7)}: ${P.priorDiff}. What it touches was added after the previous run.`] : []),
  `- PR conversation (body, comments, reviews): ${F.thread}`,
].join('\n')

// ---- the lenses each stage reads (decision 2 of the redesign: perspectives copied from works-factory, embedded as
// LENSES by the generator). "name#core" is the title and the core rule only: the text before its first #### heading.
// A name missing from LENSES throws here, before any agent ----
const LENS_TABLE = {
  Purpose: ['purpose-apart-from-means'],
  W2: ['zero-based-design', 'general-structure-compare#core'],
  W3: ['ground-every-departure', 'check-against-practice'],
  eyes: { rules: ['learn-target-conventions', 'what-counts-as-policy'], prior: ['prior-decisions-check'],
    minimal: ['change-minimality'], hygiene: ['code-hygiene-review'], ratio: [], tests: ['test-double-fidelity'],
    privilege: [], standards: [] },
  W6: { 9: ['citation-provenance', 'remeasure-premises'], 7: ['reinvention-check', 'zero-based-design'] },   // by root class
  W6_SHARED: ['ground-every-departure#core'],
  W10refute: ['review-finding-bar'], W10recount: ['recount-blind-premise'],
  Lines: ['review-finding-bar', 'fix-now-smallest-first', 'when-to-ask-a-person'],
  W9: ['fix-now-smallest-first', 'check-against-practice'],
  W10fixes: ['check-against-practice', 'objection-rejudge'],
}
const lensText = names => names.map(n => {
  const [name, part] = n.split('#')
  if (!(name in LENSES)) throw new Error(`lens ${name} is not in LENSES`)
  return part === 'core' ? LENSES[name].split('\n#### ')[0].trim() : LENSES[name]
}).join('\n\n')
const lensBlock = names => (names?.length ? `Lenses for this stage (perspectives to apply; read them before you start):\n\n${lensText(names)}` : '')
const LENS = Object.fromEntries(Object.entries(LENS_TABLE).map(([k, v]) => [k, Array.isArray(v) ? lensBlock(v)
  : Object.fromEntries(Object.entries(v).map(([k2, v2]) => [k2, lensBlock(v2)]))]))
const FINDING_FIELDS_TEXT = FINDING_FIELDS({})

// ---- stage 0 values the eyes read (scripts/lib/my_turn_stage0.py: lines, deletedTests, identitySignals) ----
const LINES_TEXT = (() => {
  const by = P.lines?.byClass
  if (!by || typeof by !== 'object') return '(not counted)'
  const parts = Object.entries(by).filter(([, v]) => v && (v.added || v.deleted || v.files))
    .map(([k, v]) => `${k} +${v.added ?? 0} -${v.deleted ?? 0} (${v.files ?? 0} files)`)
  const ratio = P.lines?.testToImpl
  return `${parts.join('; ') || 'no lines'}; tests and checks to implementation: ${ratio === null || ratio === undefined ? 'no implementation lines' : ratio}`
})()
const DELETED_TESTS = [
  ...(P.deletedTests?.names ?? []).map(t => `${t.path}: ${t.name}`),
  ...(P.deletedTests?.files ?? []).map(f => `${f} (whole file)`),
  ...(P.deletedTests?.uncounted ?? []).map(f => `${f} (not counted)`),
]
const IDENTITY = (P.identitySignals ?? []).map(x => `${x.path}:${x.line} ${x.text}`)
// the earlier decisions the prior eye checks against: settled and withdrawn findings, and every finding the person
// raised before (kind earlier); the open ones become roots of class 4 instead
const PRIOR_FOR_EYE = (A.priorFindings ?? []).filter(f => ['settled', 'withdrawn'].includes(f?.state) || f?.kind === 'earlier')
  .map(f => `${f.id ?? '-'} [${f.state ?? '-'}, ${f.kind ?? '-'}] ${line1(f.finding)}${f.at ? ` (at ${f.at})` : ''}`)

