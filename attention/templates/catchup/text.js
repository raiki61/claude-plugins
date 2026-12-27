const D = JSON.parse(document.getElementById("data").textContent) || {};
const M = D.data || {}, A = D.fields || {}, H = M.head || {};
const app = document.getElementById("app");
const repo = (H.url || "").replace(/\/(pull|issues)\/\d+.*$/, "");
// このセクションの語（terms）: 文の中に出てきたら点線を引き、乗せると意味が出る。長い語から当てる（短い語が長い語の一部を食わない）
const TERMS = (Array.isArray(A.terms) ? A.terms : []).filter(t => t && t.term && t.means);
const TERM_MEANS = new Map(TERMS.map(t => [t.term, t.means]));
const TERM_RE = TERMS.length ? new RegExp([...TERM_MEANS.keys()].sort((a, b) => b.length - a.length)
  .map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g") : null;
function termify(str) {
  if (!TERM_RE || !str) return [str];
  const out = [];
  let last = 0;
  for (const m of str.matchAll(TERM_RE)) {
    if (m.index > last) out.push(str.slice(last, m.index));
    out.push(el("span", { class: "term", title: TERM_MEANS.get(m[0]), tabindex: "0" }, m[0]));
    last = m.index + m[0].length;
  }
  if (last < str.length) out.push(str.slice(last));
  return out;
}
const svgNS = "http://www.w3.org/2000/svg";

// ── 部品 ──
const el = (tag, attrs = {}, ...kids) => {
  const e = tag.startsWith("svg:") ? document.createElementNS(svgNS, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class" && !tag.startsWith("svg:")) e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
};
// 自作の小さな印（16 の格子）
const ICON = {
  dot: "M8 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z",
  pr: "M4 2.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM4 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM12 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM3.4 5.5h1.2v5H3.4zM11.4 5h1.2v5.5h-1.2zM8 3.5h3.5a1 1 0 0 1 1 1V5h-1.2v-.3H8V6L6 4.1 8 2.2z",
};
const icon = name => el("svg:svg", { class: "icon", viewBox: "0 0 16 16", "aria-hidden": "true" }, el("svg:path", { d: ICON[name] }));

// 文中の `code`・#番号・commit・@名前をリンクや札にする
function rich(text) {
  const out = [];
  const re = /`([^`]+)`|(#\d{1,6})\b|\b([0-9a-f]{7,40})\b|(@[\w-]+)/g;
  let last = 0, m;
  text = String(text || "");
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(...termify(text.slice(last, m.index)));
    if (m[1]) out.push(el("code", {}, m[1]));
    else if (m[2]) out.push(repo ? el("a", { href: `${repo}/issues/${m[2].slice(1)}` }, m[2]) : m[2]);
    else if (m[3]) out.push(/\d/.test(m[3]) && /[a-f]/.test(m[3]) && repo ? el("a", { href: `${repo}/commit/${m[3]}`, class: "mono" }, m[3]) : m[3]);
    else out.push(el("span", { class: "mention" }, m[4]));
    last = re.lastIndex;
  }
  if (last < text.length) out.push(...termify(text.slice(last)));
  return out;
}
// 発言の本文は GitHub と同じく Markdown で描く（marked。下に埋め込み）。生の HTML は文字に戻し、
// リンクは http(s)・mailto・ページ内・相対だけ、画像は読み込まずにリンクにする
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeHref = h => /^(https?:|mailto:|#|\.{0,2}\/)/i.test(String(h || "").trim()) ? String(h).trim() : null;
const MD = window.marked ? new marked.Marked({ gfm: true, breaks: true, async: false }).use({ renderer: {
  html(tok) { return esc(tok.text || tok.raw || ""); },
  link(tok) { const h = safeHref(tok.href), inner = this.parser.parseInline(tok.tokens); return h ? `<a href="${esc(h)}">${inner}</a>` : inner; },
  image(tok) { const h = safeHref(tok.href); return h ? `<a href="${esc(h)}">${esc(tok.text || h)}</a>` : esc(tok.text || ""); },
} }) : null;
// 描いた後、地の文の #番号・commit・@名前を rich と同じリンクや札にする（コードとリンクの中は触らない）
function linkify(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    n.parentElement.closest("a, code, pre") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const n of nodes) {
    const parts = rich(n.nodeValue);
    if (parts.length > 1 || typeof parts[0] !== "string") n.replaceWith(...parts.map(x => typeof x === "string" ? document.createTextNode(x) : x));
  }
  return root;
}
function body(text, cls = "c-body") {
  const box = el("div", { class: cls });
  if (!MD) {  // 部品が読めないときは段落だけ
    box.append(...String(text || "").split(/\n\s*\n/).map(b => el("p", {}, b.split("\n").map((l, i) => [i ? el("br") : null, rich(l)]))));
    return box;
  }
  box.innerHTML = MD.parse(String(text || ""));
  box.querySelectorAll("pre code").forEach(c => { if (window.hljs) hljs.highlightElement(c); });
  return linkify(box);
}
const pathEl = (path, line) => {
  const i = path.lastIndexOf("/");
  return el("span", { class: "path", title: path }, el("span", { class: "dir" }, path.slice(0, i + 1)), el("b", {}, path.slice(i + 1)), line ? `:${line}` : "");
};
const avatarColor = name => { let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360; return `hsl(${h} 45% 45%)`; };
const avatar = name => el("span", { class: "avatar", style: `background:${name === "自分" ? "var(--bgColor-severe-emphasis)" : avatarColor(name)}`, "aria-hidden": "true" },
  name === "自分" ? "自分" : name.replace(/[^0-9A-Za-z]/g, "").slice(0, 2).toUpperCase() || "?");
const section = (id, title, sub, ...kids) => el("section", { class: "sec", id },
  el("div", { class: "sec-head" }, el("h2", {}, title), sub ? el("span", { class: "sub" }, sub) : null), ...kids);
// 前回から・止めているもの: 1 項 1 事実の並びは箇条で、1 つの文字列は段落で描く
const facts = (v, cls) => Array.isArray(v) ? (v.length ? el("ul", { class: cls + " facts" }, v.map(x => el("li", {}, rich(x)))) : null)
  : v ? el("p", { class: cls }, rich(v)) : null;
const prose = (...paras) => el("div", { class: "prose" }, paras.filter(Boolean).map(p => el("p", {}, rich(p))));

