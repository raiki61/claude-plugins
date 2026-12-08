
// ---- run: the two stages do not need each other, so they run side by side ----
const leaksOf = r => {
  if (!r) return []
  const text = String(r.purpose ?? '').toLowerCase()
  return meansWords(r.means ?? []).filter(w => text.includes(w.toLowerCase()))
}
const askPurpose = async () => {
  let got = await run('Purpose', 'Purpose', PURPOSE_PROMPT({ files: FILES, leaked: [] }))
  let leaked = leaksOf(got)
  if (leaked.length) {
    const again = await run('Purpose', 'Purpose again', PURPOSE_PROMPT({ files: FILES, leaked }))
    if (again) { got = again; leaked = leaksOf(again) }
  }
  return { got, leaked }
}
const [p, l] = await Promise.all([askPurpose(), run('Lines', 'Lines', LINES_PROMPT({ files: FILES }))])

const mechanisms = (l?.mechanisms ?? [])
  .map(m => ({ mechanism: str(m?.mechanism), premise: str(m?.premise) }))
  .filter(m => m.mechanism)
const noParts = l?.noParts === true && !mechanisms.length
const purposeText = str(p.got?.purpose)
const means = (p.got?.means ?? []).map(str).filter(Boolean)
const status = !l || (!mechanisms.length && !noParts) ? 'failed' : !purposeText ? 'partial' : 'ok'
const reason = [
  ...(!l ? ['the lines stage returned nothing'] : !mechanisms.length && !noParts ? ['the lines stage named no mechanism and did not say why'] : []),
  ...(noParts ? [`no mechanism to name: ${str(l.noPartsReason) || '(no reason given)'}`] : []),
  ...(!purposeText ? ['the purpose stage returned nothing; the world dig runs without a purpose'] : []),
  ...(p.leaked.length ? [`words of the means left in the purpose after asking twice: ${p.leaked.join(', ')}`] : []),
].join(' / ')
if (reason) log(reason)
return {
  ok: status === 'ok', status, reason, pr: A.pr, head: str(A.head), base: str(A.base),
  purpose: { purpose: purposeText, means, leaked: p.leaked },
  mechanisms, noParts, noPartsReason: noParts ? str(l.noPartsReason) : '',
  counts,
}
