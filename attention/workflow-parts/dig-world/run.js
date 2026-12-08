phase('Restate')
const restateReasons = []
const restated = new Map()   // n -> accepted restated line
const restateMissing = new Map()   // n -> why
const uncheckedOf = new Map()   // n -> the soft problems a line was accepted with after the last round
const passedClean = new Map(), softBest = new Map()   // n -> the latest entry with no problem / with soft problems only
for (let round = 1; round <= LIMITS.tries; round++) {
  restate.rounds = round
  const r = await run('Restate', `Restate ${round}`, RESTATE_PROMPT(restateReasons), { schema: RESTATE, phase: 'Restate', ...M('Restate') })
  const { general, byN, rows } = r ? restateProblems(r) : { general: ['the restater returned nothing'], byN: new Map(), rows: new Map() }
  // the second reader looks at the lines with no problem the machine counts as hard, except those that already passed
  const passed = lines.map(l => l.n).filter(n => !passedClean.has(n) && rows.has(n) && (byN.get(n) ?? []).every(p => p.soft))
  if (passed.length) {
    restate.leakAgents++
    const items = passed.map(n => {
      const c = rows.get(n), o = c.arisesFrom > 0 ? rows.get(c.arisesFrom) : null
      return { n, ...c, queries: c.queries.map(str), origin: o ? { n: c.arisesFrom, proposed: str(o.proposed) } : null }
    })
    const leak = await run('Leak', `Leak ${round}`, leakText(items), { schema: LEAK, phase: 'Restate', ...M('Leak') })
    const seen = new Set()
    for (const it of Array.isArray(leak?.items) ? leak.items : []) {
      if (!passed.includes(it?.n) || seen.has(it.n)) continue
      seen.add(it.n)
      if (it.presupposes === true) {
        restate.leakSentBack++
        addTo(byN, it.n, `line ${it.n}: the problem class presupposes the means (a second reader): ${str(it.why) || 'no reason given'}`, true)
      }
    }
    // a line the second reader did not answer is not counted as checked: it is sent back like a failed one
    for (const n of passed) if (!seen.has(n)) addTo(byN, n, `line ${n}: the second reader did not answer for this line`, true)
  }
  for (const n of passed) {
    const ps = byN.get(n) ?? []
    if (!ps.length) passedClean.set(n, rows.get(n))
    else softBest.set(n, { c: rows.get(n), soft: msgs(ps) })
  }
  // a line that passed in an earlier round keeps that answer, so the rounds end when every line has passed once
  if (lines.every(l => passedClean.has(l.n)) || round === LIMITS.tries) {
    for (const l of lines) {
      if (passedClean.has(l.n)) restated.set(l.n, passedClean.get(l.n))
      else if (softBest.has(l.n)) { restated.set(l.n, softBest.get(l.n).c); uncheckedOf.set(l.n, softBest.get(l.n).soft) }
      else restateMissing.set(l.n, `restate gave up after ${round} rounds: ${[...general, ...msgs(byN.get(l.n))].join(' / ') || 'no entry'}`)
    }
    break
  }
  const bad = lines.map(l => l.n).filter(n => !passedClean.has(n))
  restateReasons.push(...general.map(g => `round ${round}: ${g}`), ...bad.flatMap(n => (byN.has(n) ? msgs(byN.get(n)) : [`line ${n}: no entry`]).map(m => `round ${round}: ${m}`)))
}
restate.unchecked = uncheckedOf.size
// lines accepted from different rounds may name an origin that no longer fits (the checks above ran within one round)
const restateNotes = []
for (const [n, c] of restated) {
  if (!(c.arisesFrom > 0)) continue
  const o = restated.get(c.arisesFrom)
  if (!o || blank(o.proposed) || o.arisesFrom === n) {
    restateNotes.push(`line ${n}: arisesFrom ${c.arisesFrom} does not fit the accepted answer of that line, so it is compared as a line of its own`)
    restated.set(n, { ...c, arisesFrom: 0 })
  }
}
if (uncheckedOf.size) restateNotes.push(`${uncheckedOf.size} request lines are compared with a restatement that still had problems after ${restate.rounds} rounds (see rows[].restate_unchecked)`)

// ---- 3.3 step 4: classes, in the order they appear, no cap ----
const normProblem = s => String(s).toLowerCase().replace(/\s+/g, ' ').trim()
const classMap = new Map()
const classOf = new Map()   // n -> class id of the line's own class
for (const l of lines) {
  const c = restated.get(l.n)
  if (!c) continue
  const id = `w-${fnv(normProblem(c.problem))}`
  if (!classMap.has(id)) {
    classMap.set(id, { id, problem: str(c.problem), activity: str(c.activity), queries: c.queries.map(str).filter(Boolean),
      deps: [], members: [] })
  }
  const k = classMap.get(id)
  for (const d of Array.isArray(c.deps) ? c.deps : []) {
    const dep = depNames.get(String(d).toLowerCase())
    if (dep && !k.deps.includes(dep)) k.deps.push(dep)
  }
  k.members.push({ n: l.n, where: l.where, proposed: str(c.proposed), depsWhy: str(c.depsWhy), level: 'line', arisesFrom: c.arisesFrom > 0 ? c.arisesFrom : 0 })
  classOf.set(l.n, id)
}
// a line whose problem arises from another line's means is also compared in that line's class, at its level (3.3 step 4)
const originNotes = []
for (const l of lines) {
  const c = restated.get(l.n), m = c?.arisesFrom > 0 ? c.arisesFrom : 0
  if (!m) continue
  if (!classOf.has(m)) { originNotes.push(`line ${l.n}: arises from line ${m}, which has no class, so it is not compared at that level`); continue }
  if (classOf.get(m) === classOf.get(l.n)) continue   // the same class: already compared there
  classMap.get(classOf.get(m)).members.push({ n: l.n, where: l.where, proposed: str(c.proposed), depsWhy: '', level: 'origin', arisesFrom: m, problem: str(c.problem) })
}
const classes = [...classMap.values()]
counts.classes = classes.length
log(`${classes.length} classes from ${restated.size} of ${lines.length} request lines${restateMissing.size ? ` (${restateMissing.size} lines given up in restate)` : ''}${uncheckedOf.size ? ` (${uncheckedOf.size} accepted with problems left)` : ''}`)

// ---- 3.3 steps 5 and 6 ----
function searchProblems(c, r) {
  const out = []
  const xs = Array.isArray(r?.excerpts) ? r.excerpts : []
  const rows = Array.isArray(r?.rows) ? r.rows : null
  if (!rows) return ['the answer has no rows']
  const ids = new Set()
  xs.forEach((x, i) => {
    if (blank(x?.id) || typeof x?.url !== 'string' || typeof x?.excerpt !== 'string') out.push(`excerpts[${i}] is not {id, url, excerpt} with a non-empty id`)
    else if (ids.has(x.id)) out.push(`excerpts[${i}]: id ${x.id} appears twice`)
    else {
      ids.add(x.id)
      if (x.excerpt.trim().length < LIMITS.minExcerpt) out.push(`excerpts[${i}] (${x.id}) is shorter than ${LIMITS.minExcerpt} characters`)
    }
  })
  rows.forEach((w, i) => {
    const head = `rows[${i}] (${w?.kind} ${w?.name || '-'}, ${w?.layer})`
    if (!KINDS.includes(w?.kind)) out.push(`${head}: kind is one of ${KINDS.join(', ')}`)
    if (!LAYERS.includes(w?.layer)) out.push(`${head}: layer is one of ${LAYERS.join(', ')}`)
    const src = Array.isArray(w?.sources) ? w.sources : []
    const stray = src.filter(s => !ids.has(s))
    if (stray.length) out.push(`${head}: sources ${JSON.stringify(stray)} are not ids of your excerpts`)
    if (!blank(w?.not_applies) && !src.some(s => ids.has(s))) out.push(`${head}: not_applies is not empty, so the row must cite at least one excerpt of its own`)
    const searched = Array.isArray(w?.searched) ? w.searched.filter(s => !blank(s)) : []
    if (w?.found === false && !searched.length) out.push(`${head}: found is false, so searched must list the queries you ran and the pages you opened`)
    if (w?.found === true && blank(w?.practice)) out.push(`${head}: practice is empty`)
    for (const [key, text] of [['practice', w?.practice], ...searched.map(s => ['searched', s])]) {
      const hit = textProblems(text, BANNED)
      if (hit.length) out.push(`${head}: ${key} has identifiers of the request lines ${JSON.stringify(hit)}`)
    }
  })
  for (const d of c.deps) {
    if (!rows.some(w => w?.kind === 'dependency' && String(w?.name).toLowerCase() === d.name.toLowerCase())) {
      out.push(`no row with kind dependency and name ${d.name} (give one even if it offers no interface for this class)`)
    }
  }
  if (!rows.some(w => w?.kind === 'product' && (w.found === true || (Array.isArray(w.searched) && w.searched.some(s => !blank(s)))))) {
    out.push('no product row: name a product of the same kind, or give a product row with found false and the queries you ran')
  }
  return out
}

// one line, each JSON line as one base64 word: the headless run's rule Bash(bash <run-python.sh> <script> --b64 *) matches it
// (a here-document did not match and was denied, run 1 of PR 2555), and a word copied wrong spoils only its own line
const EXCERPT_COMMAND = (c, items) => [
  `bash ${shq(A.excerptCheck.runPython)} ${shq(A.excerptCheck.script)} --b64`,
  b64(JSON.stringify({ class: c.id, count: items.length })),
  ...items.map(x => b64(JSON.stringify([x.id, x.url, x.excerpt, fnv(`${x.id}\n${x.url}\n${x.excerpt}`)]))),
].join(' ')

// status of each excerpt id: kept | dropped | unchecked, with why. A plain object, not a Map: a value returned
// through parallel() or a pipeline stage comes back as JSON, and a Map turns into {} (run 1 of PR 2555)
async function recheck(c, r, round) {
  const all = (r.excerpts ?? []).filter(x => !blank(x?.id))
  const sent = all.slice(0, LIMITS.maxExcerpts)
  const status = Object.fromEntries(all.map(x => [x.id, { state: 'unchecked', why: 'over the excerpt cap' }]))
  const tally = { kept: 0, dropped: 0, unchecked: 0, garbled: 0, over: all.length - Math.min(all.length, LIMITS.maxExcerpts) }
  if (!sent.length) { tally.unchecked = all.length - tally.over; return { status, tally, ran: true } }
  const command = EXCERPT_COMMAND(c, sent)
  let got = await run('Recheck', `Recheck ${c.id} ${round}`, RECHECK_PROMPT(command), { schema: RECHECK, phase: 'Search', ...M('Recheck') })
  // the agent did not run it (a copy with characters added is refused): once more, with the reason
  if (got?.ran !== true) {
    const why = str(got?.error).slice(0, 300) || 'nothing came back'
    got = await run('Recheck', `Recheck ${c.id} ${round} again`, RECHECK_PROMPT(command, why), { schema: RECHECK, phase: 'Search', ...M('Recheck') })
  }
  const ids = new Set(sent.map(x => x.id))
  for (const x of sent) status[x.id] = { state: 'unchecked', why: 'the re-fetch did not report it' }
  // a run the agent did not make, or whose count differs from what was sent (a line lost in the copy), is not trusted
  if (!got || got.ran !== true || got.checked !== sent.length) {
    tally.unchecked = all.length - tally.over
    return { status, tally, ran: false, error: str(got?.error) || 'the re-fetch did not run' }
  }
  const garbled = new Set((got.garbled ?? []).filter(id => ids.has(id)))
  for (const id of garbled) status[id] = { state: 'unchecked', why: 'the line was copied wrong' }
  for (const id of got.kept ?? []) if (ids.has(id) && !garbled.has(id)) status[id] = { state: 'kept', why: '' }
  for (const d of got.dropped ?? []) {
    if (!ids.has(d?.id) || garbled.has(d.id)) continue
    // no page reached at all: the network is off for the script, so nothing was checked (3.6)
    status[d.id] = got.offline ? { state: 'unchecked', why: `no page could be fetched: ${str(d.why)}` } : { state: 'dropped', why: str(d.why) }
  }
  for (const x of all) tally[status[x.id].state]++
  tally.unchecked -= tally.over   // the over-cap ones are counted in over, not in unchecked
  tally.garbled = garbled.size   // a part of unchecked, not added to the total (kept + dropped + unchecked + over)
  return { status, tally, ran: true, offline: got.offline === true }
}

// rows whose dependency rows' excerpts were all dropped (not unchecked): sent back to the searcher once (3.3 step 6)
const depsAllDropped = (r, status) => {
  const cited = (r.rows ?? []).filter(w => w.kind === 'dependency').flatMap(w => w.sources ?? [])
  return cited.length > 0 && cited.every(id => status[id]?.state === 'dropped')
}

async function searchClass(c) {
  const reasons = []
  let best = null, resent = false
  for (let round = 1; round <= LIMITS.tries; round++) {
    const r = await run('Search', `Search ${c.id} ${round}`, SEARCH_PROMPT(c, reasons), { schema: SEARCH, phase: 'Search', ...M('Search') })
    if (!r) { reasons.push(`round ${round}: the searcher returned nothing`); continue }
    const bad = searchProblems(c, r)
    if (bad.length) { reasons.push(...bad.map(b => `round ${round}: ${b}`)); continue }
    const checked = await recheck(c, r, round)
    best = { r, checked }
    if (!resent && round < LIMITS.tries && depsAllDropped(r, checked.status)) {
      resent = true
      const why = Object.entries(checked.status).filter(([, s]) => s.state === 'dropped').map(([id, s]) => `${id}: ${s.why}`)
      reasons.push(`round ${round}: every excerpt cited by the dependency rows was dropped when the machine fetched the same URL again (${why.join('; ')}). Fetch the dependency's own pages again and copy the excerpts word for word.`)
      continue
    }
    break
  }
  return best ?? { missing: `search gave up after ${LIMITS.tries} rounds: ${reasons.join(' / ')}` }
}

async function askGeneral(c) {
  const judge = A.roles?.General ?? A.blindJudge
  // a plugin's blind-judge agent keeps its own model; the headless role and the default agent take the fallback model
  const opts = { schema: GENERAL, phase: 'Search', agentType: judge ?? 'general-purpose', ...(A.blindJudge && !A.roles?.General ? {} : M('Generalfallback')) }
  return run('General', `General ${c.id}`, GENERAL_PROMPT(c, !judge), opts)
}

// ---- 3.3 step 8 ----
function compareProblems(c, rows, r) {
  const out = []
  const got = Array.isArray(r?.items) ? r.items : null
  if (!got) return { out: ['the answer has no items'], pairs: new Map() }
  const byRow = new Map(rows.map(w => [w.id, w]))
  const members = new Map(c.members.map(m => [m.n, m]))
  const pairs = new Map()
  got.forEach((it, i) => {
    const w = byRow.get(it?.row), m = members.get(it?.n)
    if (!w || !m) { out.push(`items[${i}]: row must be one of ${[...byRow.keys()].join(', ')} and n one of ${[...members.keys()].join(', ')}`); return }
    const key = `${w.id}/${m.n}`
    if (pairs.has(key)) { out.push(`items[${i}]: a second entry for row ${w.id} and line ${m.n}`); return }
    pairs.set(key, it)
    const head = `row ${w.id}, line ${m.n}`
    const noneDue = !m.proposed || !w.found
    if (!VERDICTS.includes(it.verdict)) out.push(`${head}: verdict is one of ${VERDICTS.join(', ')}`)
    else if (noneDue && it.verdict !== 'none') out.push(`${head}: verdict must be none (${!m.proposed ? 'the line proposes no means' : 'the row found nothing'})`)
    else if (!noneDue && it.verdict === 'none') out.push(`${head}: verdict none is only for a line that proposes no means or a row that found nothing`)
    else if (it.verdict === 'differs' && str(it.challenge).length < LIMITS.minChallenge) out.push(`${head}: differs needs a challenge ${ENGLISH ? '("The request does X; ... does Y. Choose Y unless …") ' : `(in ${LANG}: what the request does, what the counterpart does, and the condition under which the request's way is right) `}of at least ${LIMITS.minChallenge} characters`)
    else if (it.verdict === 'differs' && challengeProblem(it.challenge)) out.push(`${head}: ${challengeProblem(it.challenge)}`)
  })
  for (const w of rows) for (const m of c.members) if (!pairs.has(`${w.id}/${m.n}`)) out.push(`no entry for row ${w.id} and line ${m.n}`)
  return { out, pairs }
}

const excerptTally = { kept: 0, dropped: 0, unchecked: 0, garbled: 0, over: 0 }
const searchNotes = []
async function classRows(c) {
  const [found, general] = await parallel([() => searchClass(c), () => askGeneral(c)])
  if (!found || found.missing) return { c, missing: found?.missing ?? 'the search stage failed' }
  const { r, checked } = found
  for (const k of Object.keys(excerptTally)) excerptTally[k] += checked.tally[k] ?? 0
  if (checked.ran === false) searchNotes.push(`${c.id}: excerpts not checked (${checked.error})`)
  if (checked.offline) searchNotes.push(`${c.id}: the re-fetch reached no page (network off for the script?)`)
  const byId = new Map((r.excerpts ?? []).map(x => [x.id, x]))
  const rows = r.rows.map((w, i) => {
    const cited = [...new Set(w.sources ?? [])]
    const kept = cited.filter(id => checked.status[id]?.state === 'kept').map(id => ({ id, url: byId.get(id).url, excerpt: byId.get(id).excerpt }))
    return {
      id: `R${i + 1}`,
      against: { kind: w.kind, name: str(w.name), version: str(w.version) },
      layer: w.layer, practice: str(w.practice), sources: kept, basis: kept.length ? 'web' : 'knowledge',
      applies: str(w.applies), not_applies: str(w.not_applies),
      // the row had excerpts, but none survived the re-fetch: verify must not use it as "does not apply" (3.4)
      not_applies_unchecked: !blank(w.not_applies) && kept.length === 0,
      found: w.found === true, searched: (w.searched ?? []).map(str).filter(Boolean),
    }
  })
  if (general && !blank(general.general)) {
    rows.push({ id: 'G', against: { kind: 'general', name: 'blind', version: '' }, layer: LAYERS.includes(general.layer) ? general.layer : 'architecture',
      practice: str(general.general), sources: [], basis: 'knowledge', applies: '', not_applies: '', not_applies_unchecked: false,
      found: general.notFound !== true, searched: [] })
  }
  return { c, rows }
}

async function compareClass(prev) {
  if (!prev || prev.missing) return prev
  const { c, rows } = prev
  const reasons = []
  for (let round = 1; round <= LIMITS.tries; round++) {
    const r = await run('Compare', `Compare ${c.id} ${round}`, compareText(c, rows, reasons), { schema: COMPARE, phase: 'Compare', ...M('Compare') })
    const { out, pairs } = r ? compareProblems(c, rows, r) : { out: ['the comparer returned nothing'], pairs: new Map() }
    if (!out.length) return { ...prev, pairs: Object.fromEntries(pairs) }   // out of the pipeline as JSON: no Map
    reasons.push(...out.map(o => `round ${round}: ${o}`))
  }
  return { c, missing: `compare gave up after ${LIMITS.tries} rounds: ${reasons.join(' / ')}` }
}

phase('Search')
const done = await pipeline(classes, c => classRows(c), prev => compareClass(prev))

// ---- 3.3 step 9: finish (3.8) ----
const outRows = [], missing = []
for (const [n, why] of restateMissing) missing.push({ n, why })
const atOrigin = new Map()   // n -> comparisons made in the class of the line it arises from
const ownFailed = new Map()   // n -> why its own class gave up
const cmpOf = (d, w, m, c) => {
  const p = d.pairs[`${w.id}/${m.n}`]
  return { level: m.level, class_id: c.id, against: w.against, layer: w.layer, practice: w.practice, sources: w.sources, basis: w.basis,
    applies: w.applies, not_applies: w.not_applies, not_applies_unchecked: w.not_applies_unchecked,
    found: w.found, searched: w.searched,
    verdict: p.verdict, challenge: p.verdict === 'differs' ? str(p.challenge) : '', why: str(p.why) }
}
done.forEach((d, i) => {
  const c = classes[i]
  const why = !d ? 'the class stage failed' : d.missing
  for (const m of c.members) {
    if (m.level === 'origin') {
      if (why) originNotes.push(`line ${m.n}: not compared at the level of line ${m.arisesFrom} (${why})`)
      else atOrigin.set(m.n, d.rows.map(w => cmpOf(d, w, m, c)))
      continue
    }
    if (why) { ownFailed.set(m.n, why); continue }
    outRows.push({
      n: m.n, where: m.where, class_id: c.id, problem: c.problem, activity: c.activity, queries: c.queries,
      deps: c.deps.map(x => x.name), depsWhy: m.depsWhy, proposed: m.proposed, arises_from: m.arisesFrom || null,
      restate_unchecked: uncheckedOf.get(m.n) ?? [],
      comparisons: d.rows.map(w => cmpOf(d, w, m, c)),
    })
  }
})
// a line whose own class gave up still returns, with only the comparisons at the level of the line it arises from
for (const [n, why] of ownFailed) {
  const at = atOrigin.get(n)
  if (!at) { missing.push({ n, why }); continue }
  const c = classes.find(k => k.id === classOf.get(n)), m = c.members.find(x => x.n === n && x.level === 'line')
  originNotes.push(`line ${n}: its own class gave up (${why}); only the comparisons at the level of line ${m.arisesFrom} are returned`)
  outRows.push({ n, where: m.where, class_id: c.id, problem: c.problem, activity: c.activity, queries: c.queries,
    deps: c.deps.map(x => x.name), depsWhy: m.depsWhy, proposed: m.proposed, arises_from: m.arisesFrom,
    restate_unchecked: uncheckedOf.get(n) ?? [], comparisons: [] })
}
for (const r of outRows) if (atOrigin.has(r.n)) r.comparisons.push(...atOrigin.get(r.n))
outRows.sort((a, b) => a.n - b.n)
missing.sort((a, b) => a.n - b.n)
if (missing.length) log(`${missing.length} of ${lines.length} request lines have no rows: ${missing.map(m => m.n).join(', ')}`)
const status = !outRows.length ? 'failed' : missing.length ? 'partial' : 'ok'
const reason = [
  ...(status === 'failed' ? ['no request line got rows'] : []),
  ...(missing.length ? [`${missing.length} request lines given up (see missing)`] : []),
  ...restateNotes,
  ...searchNotes,
  ...originNotes,
].join(' / ')
return {
  ok: status === 'ok', status, reason, pr: A.pr ?? null, head: A.head ?? null,
  rows: outRows, missing, excerpts: excerptTally, deps_note: str(A.deps_note), restate, counts,
}
