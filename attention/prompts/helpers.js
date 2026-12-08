// Shared helpers of the Workflow scripts: the source of the "shared helpers" block that attention/scripts/gen-prompts.mjs
// writes into attention/workflows/my-turn-dig.js, dig-world.js and dig-lines.js (each target takes the names it lists in
// TARGETS of the generator). A Workflow script cannot import a file (https://code.claude.com/docs/en/workflows "No module loading"),
// so the same text is compiled into each script at build time. Edit here, then run `node attention/scripts/gen-prompts.mjs`.
// Each definition starts with "const <NAME> =" at the start of a line and goes on over the lines that start with a space,
// } or ]. Comments here are not copied, so what each helper does is written here:
// - CTRL and clean: strip control characters (ESC and friends) and the invisible characters that reorder text from every
//   string an agent returns, before it is pasted into another prompt or returned to the conversation
// - fnv: FNV-1a 32-bit over UTF-16 code units (scripts/lib/fnv.py computes the same; my-turn-prep.py --quotes uses it
//   to find a line copied wrong)
// - shq: a shell word, left bare when it holds only safe characters, else in single quotes
// - asciiJson: JSON with every non-ASCII character as \uXXXX, so the copying agent sees ASCII only
// - B64 and b64: base64 of the UTF-8 bytes of a string, by hand (no btoa or TextEncoder is promised in the Workflow runtime)
// - meansWords: the words of the means, a word with a hyphen, an underscore, a digit, a slash, a dot or an inner capital
//   (a name of the request's choice), or a run of four or more kanji or katakana
// - str: a string trimmed, anything else as ''
// - canon: the sorted-key JSON with every character above U+007F as \uXXXX (Python's json.dumps(sort_keys=True,
//   ensure_ascii=True, separators=(',', ':'))); the sum steps-prep.py puts in args is fnv over it
// - S, B, I, arr, obj and oneOf: the pieces of the JSON Schemas the stages answer in (obj makes every field required)
// - argsStop: what a script returns, before any agent, when args lack a value (missing: the names) or args.sum does not
//   match the args (sum: a function that computes it from the args, called only when nothing is missing); null when
//   both are fine

const CTRL = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F؜‎‏‪-‮⁦-⁩]/g
const clean = v => typeof v === 'string' ? v.replace(CTRL, '')
  : Array.isArray(v) ? v.map(clean)
  : (v && typeof v === 'object') ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, clean(x)])) : v
const fnv = s => {
  let h = 0x811c9dc5
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 }
  return h.toString(16).padStart(8, '0')
}
const shq = s => (/^[A-Za-z0-9_@%+=:,./-]+$/.test(String(s)) ? String(s) : `'${String(s).replace(/'/g, `'\\''`)}'`)
const asciiJson = v => JSON.stringify(v).replace(/[\u007f-\uffff]/g, ch => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`)
const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
const b64 = s => {
  const bytes = []
  for (const ch of String(s)) {
    const c = ch.codePointAt(0)
    if (c < 0x80) bytes.push(c)
    else if (c < 0x800) bytes.push(0xc0 | c >> 6, 0x80 | c & 63)
    else if (c < 0x10000) bytes.push(0xe0 | c >> 12, 0x80 | c >> 6 & 63, 0x80 | c & 63)
    else bytes.push(0xf0 | c >> 18, 0x80 | c >> 12 & 63, 0x80 | c >> 6 & 63, 0x80 | c & 63)
  }
  let out = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const [a, b = 0, c = 0] = bytes.slice(i, i + 3), n = a << 16 | b << 8 | c
    out += B64[n >> 18 & 63] + B64[n >> 12 & 63] + (i + 1 < bytes.length ? B64[n >> 6 & 63] : '=') + (i + 2 < bytes.length ? B64[n & 63] : '=')
  }
  return out
}
const meansWords = means => [...new Set(means.flatMap(m => [
  ...(String(m ?? '').match(/[A-Za-z0-9][\w./-]*/g) ?? []).map(w => w.replace(/[./-]+$/, ''))
    .filter(w => w.length >= 3 && (/[-_\d/.]/.test(w) || /[a-z][A-Z]/.test(w))),
  ...(String(m ?? '').match(/[\p{Script=Han}\p{Script=Katakana}ー]{4,}/gu) ?? []),
]))]
const str = v => (typeof v === 'string' ? v.trim() : '')
const canon = v => Array.isArray(v) ? `[${v.map(canon).join(',')}]`
  : (v && typeof v === 'object') ? `{${Object.keys(v).sort().map(k => `${canon(k)}:${canon(v[k])}`).join(',')}}`
  : JSON.stringify(v ?? null).replace(/[\u0080-\uffff]/g, ch => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`)
const S = { type: 'string' }
const B = { type: 'boolean' }
const I = { type: 'integer' }
const arr = items => ({ type: 'array', items })
const obj = props => ({ type: 'object', properties: props, required: Object.keys(props) })
const oneOf = values => ({ type: 'string', enum: values })
const argsStop = (A, missing, sum) => missing.length ? { stopped: 'args', missing }
  : A.sum !== sum() ? { stopped: 'sum', message: 'args.sum does not match the args (a value was changed or copied wrong). Pass the JSON steps-prep.py printed, unchanged.', want: sum(), got: A.sum ?? null }
  : null
