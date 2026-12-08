// workflows/.shared/prompts/rejected.md, word for word, with {rejection} filled
const REJECTED = rejection => `## Why your previous answer was rejected

The machine's acceptance check rejected your previous answer. Fix every point below, including the points from earlier rounds, and return the whole answer again, not only the parts you changed.

~~~text
${rejection}
~~~`
// workflows/.shared/prompts/query-rule.md, word for word, without its first line (a marker for the factory's tool check)
// and without the "if spawns" block (the searcher starts no sub-agent)
const QUERY_RULE = `Rules for queries to outside services and for the sources you use:

- **Do not put the target's names in queries.** Whatever the tool (web search, web fetch, curl from a shell, a query to a package registry, and so on), a query you send to an outside service that does not hold the target (search words, URLs, command arguments) stays in that service's records. Treat the target (the repository, documents, and diff you were given) as possibly private even when it looks public; do not decide for yourself whether it is public.
  - Write a query as the general problem you want to look up, restated in a few words (look up the general name of the mechanism, not the name of an internal module).
  - Do not include the target owner's names (company names, product names, internal code names, repository names, branch names, paths, the target's own identifiers) or the target's text (code fragments, diffs, sentences from its documents).
  - Third-party names (things made and published outside the target: the open-source software, standards, and vendor products the target uses, and the general form of public error messages) may be included; primary sources need them. Treat a name you cannot place as the owner's name.
  - To check the meaning of a word that is only used inside the target (in-house jargon), look up its definition restated in general words, and the candidate standard terms, not the word itself.
  - Do not run a lookup that cannot be done without the owner's names. Name it in your answer as "a lookup not run because it needs the target's names" and leave it for a person to check (if the answer schema has a field for "missing", "cannot verify", or "not found (what was searched)", write it there).
  - A query to a place that already holds the target (the repository's git, gh against the host that holds the repository, or reading that host's pages with web fetch) is not an outside query, and these rules do not cover it.
- **Go to primary sources first**: standards documents, official documentation and guides, original texts, official repositories, and practitioner documents that are widely cited. Prefer them over blog posts and other secondary sources. Check that a source is not about an old version. If you find only secondary sources, say so.`
const rejectedBlock = reasons => (reasons.length ? `${REJECTED(reasons.join('\n'))}\n\n` : '')
const depLine = d => `- ${d.name}${d.version ? ` ${d.version}` : ''}${d.ecosystem ? ` (${d.ecosystem})` : ''}${d.imported_by_touched ? ' [imported by the changed files]' : ''}`

// ---- 3.3 step 2: restate (rewrites world-classes.md; the added rules are 3.5) ----
const RESTATE_PROMPT = reasons => `${rejectedBlock(reasons)}You are the restater. Your job is to restate each line of a change request as a problem class, with the means the request proposes and the target's names removed, to write search queries that ask how practitioners solve that class, and to pick the target's third-party dependencies that bear on the class.
You have no tools. Do not call any tool. You cannot open files or the repository; this prompt is everything you are given. You are kept away from the target so that you step up from the mechanism the request names to the kind of work it is.

One core rule: **do not ask about the parts of the mechanism the request names, or about the output format of a tool. Ask how practitioners do this kind of work.**

- Step up one level to the kind of work. Even if the request says "add X so that Y is judged", the problem class is neither how to build X nor how to read Y. Write it in the words of the work itself (shape of an example: "in test-first development, how to make a test that calls a not-yet-existing function fail for a target that must be compiled").
- Do not accept a means embedded in the request. Copy it to \`proposed\`, and keep it out of the problem class and the queries. Whether the means is good is decided later against the practice that is found. Write \`proposed\` in words of the means.
- Do not phrase the problem class so that it presupposes the means. Name the need, not the mechanism that answers it. Example: not "a mechanism that pauses processing and resumes it", but "a problem where the processing needs a person's answer partway through". A second reader checks your problem classes for this and sends them back.
- Which component does a part of the work (who raises a question, who starts a step, who holds the state, who waits) is part of the means too, even when the request states it as a given. Copy that split of roles to \`proposed\` and leave it open in the problem class and the queries, so that the practice found can be compared with it at the architecture layer. Example: not "when the build server has to tell the reviewer that a build broke", but "a problem where a reviewer has to learn that a build broke". A part given from outside the problem, which the request could not choose (a condition of the platform such as "a browser cannot keep a secret", or an existing interface the caller has no say over), is a condition of the problem, not a means: keep it in the problem class.
- A line may solve a problem that exists only because of a means the request chose in another line (shape of an example: a line that cleans up orphaned files exists only because another line chose to store an upload before its record is saved). Do not drop such a line, and do not treat the other line's means as a condition given from outside. Set \`arisesFrom\` to the number of the line whose means gives rise to this problem, and restate the problem class with that means stated as the premise it rests on ("when uploads are stored before their record is saved, how to ..."), still without this line's own means. State the premise in general words too: the identifiers and the means words the machine checks are not allowed there either. The line you name must have a means of its own in \`proposed\`. For every other line, set \`arisesFrom\` to 0.
- Do not write the target's names (paths, files, functions, fields, environment variables, component names, run ids) in \`problem\`, \`activity\`, or \`queries\`. The machine checks them against the identifiers in the request lines that the target defines and rejects the answer, naming the identifier it found. Names of third-party products and standards (a database, a protocol, a framework) are not the target's names. The same check rejects the words of the means listed below (names with a hyphen, an underscore, a digit, a dot or an inner capital, and runs of four or more kanji or katakana).
- Write queries in the general wording of the work, asking about practice, convention, and standards. Do not ask about the request's component names or a tool's output format.
- If one line spans two kinds of work, restate it as the one kind above both.
- In \`deps\`, name the dependencies, from the list below only and exactly as written there, whose own documentation would say how this class of problem is solved with them. A name not on the list is rejected. If the list marks some dependencies "imported by the changed files" and you pick none of them for a line, say why in one sentence in \`depsWhy\`; otherwise leave \`depsWhy\` empty.

## Request lines

These were taken by the machine from the request. They are all you are given.

${lines.map(l => `${l.n}. where: ${l.where}\n   text: ${l.text}`).join('\n')}

## Purpose

${str(A.purpose) || '(not given)'}
${means.length ? `
Means the request proposed (split from the purpose):

${means.map(m => `- ${m}`).join('\n')}
` : ''}
## Dependencies of the target

${deps.length ? deps.map(depLine).join('\n') : '(none found)'}
${str(A.deps_note) ? `\nNote from the machine that listed them: ${str(A.deps_note)}\n` : ''}
## How to answer

- In \`classes\`, give one entry for every request line above. \`n\` is the line number, 1 to ${lines.length}.
- \`problem\`: one sentence that restates the line as a problem class in the words of the work practitioners do.
- \`activity\`: a short name for the kind of work.
- \`proposed\`: the means the request proposed for this line, copied from the means above and from the line. Empty if it proposed none.
- \`arisesFrom\`: as above; 0 unless the problem exists only because of another line's means.
- \`queries\`: 1 to ${LIMITS.maxQueries} search queries per line that ask how practitioners solve this class (practice, convention, standards). Write them in English.
- \`deps\` and \`depsWhy\`: as above.
- Write \`problem\`, \`activity\`, \`proposed\`, and \`depsWhy\` in ${LANG}. Keep keys, enum values, identifiers, paths, commands, and error messages as they are.

Return only JSON that matches the output schema.`

// ---- 3.3 step 3: the second reader of the restated classes ----
// one "## Item <n>" section of the leak check (a data layout: the viewpoint is LEAK_PROMPT in the block above)
const leakItem = c => `## Item ${c.n}

- Problem: ${c.problem}
- Activity: ${c.activity}
${c.queries.map(q => `- Query: ${q}`).join('\n')}
- Means the request chose (proposed): ${c.proposed || '(none)'}${c.origin ? `
- Arises from the means of line ${c.origin.n} (the premise; it may stay): ${c.origin.proposed}` : ''}`
const leakText = items => LEAK_PROMPT({ lang: LANG, items: items.map(leakItem) })

// ---- 3.3 step 5: the searcher (rewrites the search half of parts/world-judge.md; the order and the layers are 3.4) ----
const SEARCH_PROMPT = (c, reasons) => `${rejectedBlock(reasons)}You are the searcher. For the problem class below, find on the web how practitioners routinely solve it (practice, convention, standards), bring back excerpts, and return one row per counterpart you looked at.
Your only tools are web search and web fetch. You cannot read the repository or any file; this prompt is everything you are given.
You are given the problem class only: not the request, not the means it chose, not its purpose. Do not guess them, and do not search for them.

${QUERY_RULE}

## Problem class

- Problem: ${c.problem}
- Activity: ${c.activity}
${c.queries.map(q => `- Query: ${q}`).join('\n')}

## Dependencies of the target that bear on this class

${c.deps.length ? c.deps.map(depLine).join('\n') : '(none)'}

## Whom to look at, in this order

1. **Dependencies and upstream**: for each dependency above, look in its official documentation or official repository, for the version given, for the interface it offers to solve this class of problem. Give rows with \`kind\` "dependency" and \`name\` exactly as written above. Look at two layers for each dependency, not only the interface: also find which part its documentation has do the work in this class (which of its parts, or of the parts that use it, starts it, raises a question, holds the state or waits), and give that in a separate row at the \`architecture\` layer, even when you already gave a row for the interface. If it offers none, still give the row, with \`found\` false and, in \`searched\`, the queries you ran and the pages you opened. An upstream specification the class rests on (a protocol or an API that a dependency implements) goes in a row with \`kind\` "standard".
2. **Products of the same kind**: name two or more public products (open source) that have the same kind of problem, and give how each solves it (\`kind\` "product"). If you find none, give one row with \`kind\` "product", \`name\` empty, \`found\` false and the queries you ran in \`searched\`.
3. **Standards**: if a standard (an RFC, a specification, an official guide) covers this class, give the part that says how (\`kind\` "standard"). If there is none, give one row with \`kind\` "standard", \`name\` empty, \`found\` false and the queries you ran.

${LAYER_RULES({})}

## Excerpts and sources

- Copy each excerpt word for word from the fetched text. When you ask the fetch tool, ask it to "quote the relevant paragraph verbatim", and copy from the quote it returns. The machine fetches the same URL again; an excerpt that is not in the normalized text word for word (a paraphrase or a summary) is dropped, and so are the sources that point to it.
- Put in \`url\` only pages you actually fetched with the fetch tool. Do not write a URL that only appeared in a search result list.
- At most ${LIMITS.maxExcerpts} excerpts in total. Each is at least ${LIMITS.minExcerpt} characters. Spend them on the dependency rows first.
- State the practice from the excerpts. Where you find no source, write the practice from your own knowledge with empty \`sources\`. The machine sets the mark of whether the web confirmed a row from the sources that survive its check.
- \`not_applies\` says where the practice does not fit a problem of this class, shown by facts outside any one project. A row with a non-empty \`not_applies\` must cite at least one excerpt of its own; a row without one is sent back. Never use the current state of a project (its settings, CI, layout, or tools it lacks today) as a reason.
- Do not write the target's names (paths, files, functions, fields, environment variables, component names, run ids) in \`practice\` or in \`searched\`. The machine checks them and rejects the answer, naming what it found.

## How to answer

- \`excerpts\`: \`{id, url, excerpt}\`. \`id\` is a name such as x1, x2, unique within your answer.
- \`rows\`: \`{kind, name, version, layer, practice, sources, applies, not_applies, found, searched}\`.
  - \`version\`: the version of the dependency or the specification you read, or empty.
  - \`practice\`: how this counterpart solves the class at this layer, in 1 to 3 sentences. For a row with \`found\` false, what you looked for.
  - \`sources\`: the ids of the excerpts the row rests on. Empty if you use none.
  - \`applies\`: what kind of situation in this class the practice fits. \`not_applies\`: as above, or empty.
  - \`searched\`: the queries you ran and the URLs you opened for this row. Required when \`found\` is false.
- Write \`practice\`, \`applies\`, and \`not_applies\` in ${LANG}. Keep names, URLs, and excerpts as they are.

Return only JSON that matches the output schema.`

// ---- 3.3 step 6: the re-fetch of the excerpts (one command, relayed) ----
// "Add nothing": a copy with the 6 characters " 2>&1 added at the end was refused by the headless run's rule, and its
// 5 excerpts went unchecked (a rerun on PR 2560)
const RECHECK_PROMPT = (command, again = '') => `Run the command below once, exactly as written, and do nothing else. It is one line: keep it on one line and do not change a character of it. Add nothing before or after it: no quote, no redirection such as 2>&1, no cd. Each base64 word is one line of data with a checksum inside, and a word copied wrong is counted, not checked.

\`\`\`bash
${command}
\`\`\`

The command prints one JSON object. Return its ran, checked, kept, dropped (each {id, why}), garbled, over, offline and error as they are. If the command fails or prints no JSON, return ran false, checked 0, kept, dropped and garbled empty, over 0, offline false, and the error text in error.${again ? `

## Why you are asked again

The last try did not run the command (${again}). The command is allowed only as the exact line above, with nothing added or changed. Copy it again, character for character.` : ''}`

// ---- 3.3 step 7: the general structure, by the blind eye (the first half of W2_PROMPT, for one problem class) ----
const GENERAL_PROMPT = (c, noTools) => `In general, how is a system that has the problem below divided into parts, what flows between the parts, where is the source of truth kept, which way do the dependencies point, and where are the boundaries drawn? Give each together with the reason it is placed that way. Describe structure, not solutions or tools.

Problem: ${c.problem}

Write it in \`general\`, in ${LANG}. In \`layer\`, give the layer your description is at: architecture (who does what), contract (what crosses a boundary) or implementation (how one part works inside). If you cannot say anything beyond statements that would fit any system, set \`notFound\` true and say so in general.${noTools ? `

Do not use any tool. Think only from what is given here.` : ''}`

// ---- 3.3 step 8: the comparer (rewrites the judging half of parts/world-judge.md) ----
// The form of a challenge, written in LANG. In run 2 on #2637 (attention/docs/measures/2637-world-result.md) 87 of 103
// Japanese challenges kept the English wording of the form, some with the letters X and Y left in.
const ENGLISH = /^en(glish)?$/i.test(LANG.trim())
const FORM_WORDS = /\bThe request (does|has to do)\b|\bChoose Y unless\b|\bwhere the problem does not arise\b|\bbecause of the means of line\b/i
const FORM_LETTER = /(^|[^A-Za-z0-9_.\-/])[XY]($|[^A-Za-z0-9_.\-/])/
function challengeProblem(text) {
  if (ENGLISH) return ''
  const t = str(text)
  if (FORM_WORDS.test(t)) return `the challenge copies the English words of the form; write it in ${LANG}`
  if (FORM_LETTER.test(t)) return `the challenge leaves a letter of the form (X or Y); write out what it stands for`
  return ''
}
const rowLine = r => `${r.id} [${r.against.kind}${r.against.name ? ` ${r.against.name}` : ''}${r.against.version ? ` ${r.against.version}` : ''} · ${r.layer} · ${r.found ? r.basis : 'nothing found'}]
   practice: ${r.practice || '(none)'}${r.applies ? `\n   applies: ${r.applies}` : ''}${r.not_applies ? `\n   not_applies: ${r.not_applies}${r.not_applies_unchecked ? ' (its excerpts could not be confirmed)' : ''}` : ''}`
const memberLine = m => m.level === 'origin'
  ? `- line ${m.n} (${m.where}), judged at the level of line ${m.arisesFrom}: its problem, which arises from the means of line ${m.arisesFrom}: ${m.problem}\n   its means: ${m.proposed || '(none proposed)'}`
  : `- line ${m.n} (${m.where}): ${m.proposed || '(none proposed)'}${m.arisesFrom ? ` (this problem arises from the means of line ${m.arisesFrom})` : ''}`
const compareText = (c, rows, reasons) => COMPARE_PROMPT({
  rejected: rejectedBlock(reasons), english: ENGLISH, lang: LANG, minChallenge: LIMITS.minChallenge, layers: LAYER_RULES({}),
  problem: c.problem, members: c.members.map(memberLine), rows: rows.map(rowLine),
})

// ---- acceptance (3.7) ----
const depNames = new Map(deps.map(d => [d.name.toLowerCase(), d]))
// third-party names and versions are not the target's names (query-rule.md), so they are not counted as identifiers
// (an npm name such as @scope/pkg is split by the identifier rule into scope/pkg, scope and pkg, so its tokens count too)
const thirdParty = new Set(deps.flatMap(d => [d.name, d.version, ...tokensOf(d.name)].filter(Boolean).map(x => String(x).toLowerCase())))
const OWN = new Set(ownNames ?? [])
const BANNED = new Set([...bannedTokens(lines)].filter(t => OWN.has(t) && !thirdParty.has(t.toLowerCase())))
const MEANS_WORDS = meansWords(means)
const meansHits = text => MEANS_WORDS.filter(w => String(text ?? '').toLowerCase().includes(w.toLowerCase()))
const touchedDeps = deps.filter(d => d.imported_by_touched === true)

const restate = { rounds: 0, identifierHits: 0, meansHits: 0, leakSentBack: 0, leakAgents: 0, unchecked: 0 }
// a problem of one restated line: { msg, soft }. A soft problem is a leak of the means that is not a name (a means word
// of kanji or katakana, or the second reader's verdict) or a missing depsWhy: a line that still has only soft problems
// after the last round is compared anyway, with the problems on its row (restate_unchecked), not dropped. A means word
// in kanji or katakana is taken from the means' sentences, so it is often a word of the problem itself (パスワード,
// テナント, レビュー: on 2026-11-24, 13 of the 19 lines dropped over PRs #2653, #2660, #2560 and #2555 were dropped for such a
// word, 5 for the second reader and 1 for depsWhy). A hard problem (an identifier the target
// defines, or an identifier-shaped means word, which may be one; no entry; a bad arisesFrom) still drops the line, because
// the queries go to outside services and the target's names must not.
const addTo = (m, n, msg, soft = false) => { if (!m.has(n)) m.set(n, []); m.get(n).push({ msg, soft }) }
const msgs = ps => (ps ?? []).map(p => p.msg)
// problems of one restated line (machine), by line number
function restateProblems(r) {
  const general = [], byN = new Map()
  const add = (n, msg, soft) => addTo(byN, n, msg, soft)
  const got = Array.isArray(r?.classes) ? r.classes : null
  if (!got) return { general: ['the answer has no classes'], byN, rows: new Map() }
  const rows = new Map()
  got.forEach((c, i) => {
    const n = c?.n
    if (!Number.isInteger(n) || n < 1 || n > lines.length) { general.push(`classes[${i}]: n must be a request line number, 1 to ${lines.length}`); return }
    if (rows.has(n)) { add(n, `line ${n}: a second entry for the same line`); return }
    rows.set(n, c)
    const head = `line ${n}`
    for (const key of ['problem', 'activity']) if (blank(c[key])) add(n, `${head}: ${key} is empty`)
    const qs = Array.isArray(c.queries) ? c.queries.filter(q => !blank(q)) : []
    if (!qs.length || qs.length > LIMITS.maxQueries || qs.length !== (c.queries ?? []).length) add(n, `${head}: queries must be 1 to ${LIMITS.maxQueries} non-empty strings`)
    for (const [key, text] of [['problem', c.problem], ['activity', c.activity], ...qs.map(q => ['queries', q])]) {
      const ids = textProblems(text, BANNED)
      if (ids.length) { restate.identifierHits += ids.length; add(n, `${head}: ${key} has identifiers of the request lines ${JSON.stringify(ids)}`) }
      const mw = meansHits(text)
      if (mw.length) {
        restate.meansHits += mw.length
        add(n, `${head}: ${key} has words of the means ${JSON.stringify(mw)}`, mw.every(w => !/[A-Za-z0-9]/.test(w)))
      }
    }
    if (!Number.isInteger(c.arisesFrom) || c.arisesFrom < 0 || c.arisesFrom > lines.length || c.arisesFrom === n) {
      add(n, `${head}: arisesFrom must be 0 or the number of another request line, 1 to ${lines.length}`)
    }
    const picked = Array.isArray(c.deps) ? c.deps : []
    const stray = picked.filter(d => !depNames.has(String(d).toLowerCase()))
    if (stray.length) add(n, `${head}: deps ${JSON.stringify(stray)} are not in the dependency list`)
    if (touchedDeps.length && !picked.some(d => touchedDeps.some(t => t.name.toLowerCase() === String(d).toLowerCase())) && blank(c.depsWhy)) {
      add(n, `${head}: no dependency imported by the changed files is picked, and depsWhy does not say why`, true)
    }
  })
  for (const l of lines) if (!rows.has(l.n)) add(l.n, `line ${l.n}: no entry (give one entry for every request line)`)
  for (const [n, c] of rows) {
    const o = Number.isInteger(c.arisesFrom) && c.arisesFrom > 0 && c.arisesFrom !== n ? rows.get(c.arisesFrom) : null
    if (o === undefined) add(n, `line ${n}: arisesFrom names line ${c.arisesFrom}, which has no entry`)
    else if (o && blank(o.proposed)) add(n, `line ${n}: arisesFrom names line ${c.arisesFrom}, which proposes no means (name the line whose means gives rise to this problem, or set 0)`)
    else if (o && o.arisesFrom === n) add(n, `line ${n}: arisesFrom names line ${c.arisesFrom}, whose arisesFrom names line ${n} back (one of the two must be 0)`)
  }
  return { general, byN, rows }
}

