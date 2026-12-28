// 字を描く部品: 文の中の語・コード・番号のリンク、発言の Markdown、path・人の印・セクションの枠。

// 文の中にこのセクションの語が出てきたら点線を引き、乗せると意味が出る。長い語から当てる（短い語が長い語の一部を食わない）
const TERM_MEANS = new Map(TERMS.map(t => [t.term, t.means]));
const TERM_RE = TERMS.length ? new RegExp([...TERM_MEANS.keys()].sort((a, b) => b.length - a.length)
  .map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g") : null;
/** @param {string} str @returns {(string | HTMLElement)[]} */
function termify(str) {
  if (!TERM_RE) return [str];
  return splitBy(str, TERM_RE, /** @returns {string | HTMLElement} */ ([term]) => el("span", { class: "term", title: TERM_MEANS.get(term), tabindex: "0" }, term), s => [s]);
}
// 自作の小さな印（16 の格子）
const ICON = {
  dot: "M8 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z",
  pr: "M4 2.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM4 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM12 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM3.4 5.5h1.2v5H3.4zM11.4 5h1.2v5.5h-1.2zM8 3.5h3.5a1 1 0 0 1 1 1V5h-1.2v-.3H8V6L6 4.1 8 2.2z",
};
/** @param {keyof typeof ICON} name */
const icon = name => el("svg:svg", { class: "icon", viewBox: "0 0 16 16", "aria-hidden": "true" }, el("svg:path", { d: ICON[name] }));

// 文中の `code`・#番号・commit・@名前をリンクや札にする。戻り値は字と要素の並び
const RICH_RE = /`([^`]+)`|(#\d{1,6})\b|\b([0-9a-f]{7,40})\b|(@[\w-]+)/g;
/** @param {string} s */
const isSha = s => /\d/.test(s) && /[a-f]/.test(s);  // 数字だけ・英字だけの並びは、commit でなく数や語と見る
/** @param {RegExpMatchArray} m @returns {string | HTMLElement} */
function richToken([, code, number, sha, mention]) {
  if (code) return el("code", {}, code);
  if (number) return repo ? el("a", { href: `${repo}/issues/${number.slice(1)}` }, number) : number;
  if (sha) return repo && isSha(sha) ? el("a", { href: `${repo}/commit/${sha}`, class: "mono" }, sha) : sha;
  return el("span", { class: "mention" }, mention);
}
/** @param {string | null | undefined} text */
const rich = text => splitBy(String(text || ""), RICH_RE, richToken, termify);

// 発言の本文は GitHub と同じく Markdown で描く（marked。下に埋め込み）。生の HTML は文字に戻し、
// リンクは http(s)・mailto・ページ内・相対だけ、画像は読み込まずにリンクにする
/** @param {string} s */
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] || c));
/** @param {string | undefined} h */
const safeHref = h => /^(https?:|mailto:|#|\.{0,2}\/)/i.test(String(h || "").trim()) ? String(h).trim() : null;
const MD = window.marked ? new marked.Marked({ gfm: true, breaks: true, async: false }).use({ renderer: {
  html(tok) { return esc(tok.text || tok.raw || ""); },
  link(tok) { const h = safeHref(tok.href), inner = this.parser.parseInline(tok.tokens); return h ? `<a href="${esc(h)}">${inner}</a>` : inner; },
  image(tok) { const h = safeHref(tok.href); return h ? `<a href="${esc(h)}">${esc(tok.text || h)}</a>` : esc(tok.text || ""); },
} }) : null;
// 描いた後、地の文の #番号・commit・@名前を rich と同じリンクや札にする（コードとリンクの中は触らない）
/** @param {HTMLElement} root */
function linkify(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    /** @type {Element} */ (n.parentElement).closest("a, code, pre") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  /** @type {Text[]} */
  const nodes = [];
  while (walker.nextNode()) nodes.push(/** @type {Text} */ (walker.currentNode));
  for (const n of nodes) {
    const parts = rich(n.nodeValue);
    if (parts.some(x => typeof x !== "string")) n.replaceWith(...parts);
  }
  return root;
}
// Markdown の部品が読めないときの本文。空行で段落に、改行で行に分けるだけ
/** @param {string} text */
const plainBody = text => text.split(/\n\s*\n/).map(b => el("p", {}, b.split("\n").map((l, i) => [i ? el("br") : null, rich(l)])));
/** @param {string} text @param {string} [cls] */
function body(text, cls = "c-body") {
  const box = el("div", { class: cls }), src = String(text || "");
  if (!MD) {
    box.append(...plainBody(src));
    return box;
  }
  box.innerHTML = MD.parse(src);
  if (window.hljs) box.querySelectorAll("pre code").forEach(c => hljs.highlightElement(c));
  return linkify(box);
}

/** @param {string} path @param {number | null} line */
const pathEl = (path, line) => {
  const i = path.lastIndexOf("/");
  return el("span", { class: "path", title: path }, el("span", { class: "dir" }, path.slice(0, i + 1)), el("b", {}, path.slice(i + 1)), line ? `:${line}` : "");
};
/** @param {string} name */
const avatarColor = name => { let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360; return `hsl(${h} 45% 45%)`; };
/** @param {string} name */
const avatar = name => el("span", { class: "avatar", style: `background:${name === "自分" ? "var(--bgColor-severe-emphasis)" : avatarColor(name)}`, "aria-hidden": "true" },
  name === "自分" ? "自分" : name.replace(/[^0-9A-Za-z]/g, "").slice(0, 2).toUpperCase() || "?");
// 増えた行と減った行の数
/** @param {number} add @param {number} del */
const plusMinus = (add, del) => [el("span", { class: "add" }, `+${add}`), el("span", { class: "del" }, `−${del}`)];
/** @param {string} id @param {string} title @param {string | null} sub @param {...Kid} kids */
const section = (id, title, sub, ...kids) => el("section", { class: "sec", id },
  el("div", { class: "sec-head" }, el("h2", {}, title), sub ? el("span", { class: "sub" }, sub) : null), ...kids);
// 前回から・止めているもの: 1 項 1 事実の並びは箇条で、1 つの文字列は段落で描く。無ければ null
/** @param {string | string[] | undefined} v @param {string} cls */
function facts(v, cls) {
  if (!Array.isArray(v)) return v ? el("p", { class: cls }, rich(v)) : null;
  return v.length ? el("ul", { class: cls + " facts" }, v.map(x => el("li", {}, rich(x)))) : null;
}
