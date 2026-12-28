// 目次: 左に置き、セクションと件数を並べる。押すとそのセクションへ飛び、読んでいるセクションが光る（7 万 px を超えるページで迷わない）。
// 窓が広ければ本文の左に並べ、狭ければ左の端に「目次を開く」を出して、開くと本文に重ねる。形の決まりは CALC.tocClasses・tocKeep・tocButton

const WIDE_AT = 1200;
const isWide = () => window.innerWidth >= WIDE_AT;
// 目次を折りたたんだかは localStorage に残す。HTML ビューア（VS Code の custom editor）は拡張と表示の種類ごとに同じ origin で
// ページを開くので、開き直しても、ほかの catchup のページでも同じ形で始まる。残せない所（保存を止めた窓など）では毎回開いた形で始め、開閉はできる
const TOC_KEY = "catchup.toc";
const tocSaved = () => { try { return localStorage.getItem(TOC_KEY); } catch (e) { return null; } };
/** @param {string} v */
const tocSave = v => { try { localStorage.setItem(TOC_KEY, v); } catch (e) { /* 残せなくても開閉はできる */ } };
// 目次の形を窓の幅に合わせ、替えたかを返す。窓の幅が 1200px をまたいだ時だけ替え、またがない resize では開閉を保つ
/** @type {boolean | null} */
let tocWide = null;
function fitToc() {
  const wide = isWide();
  if (wide === tocWide) return false;
  tocWide = wide;
  for (const [name, on] of Object.entries(CALC.tocClasses(wide, tocSaved()))) document.body.classList.toggle(name, on);
  return true;
}
const tocShut = () => document.body.classList.contains("toc-shut");

// 目次の項の並び。セクションの下の小見出しは、ページに在る物だけ
/** @type {Record<string, [string, string][]>} */
const TOC_SUBS = { about: [["points", "変えたこと"], ["explain", "説明"]], now: [["since", "前回から"]] };
/** @param {Element[]} secs */
function tocItems(secs) {
  /** @param {string} id @param {string | null} cls @param {...Kid} kids */
  const item = (id, cls, ...kids) => el("li", { class: cls, "data-for": id }, el("a", { href: `#${id}` }, ...kids));
  return secs.flatMap(sec => {
    const sub = sec.querySelector(".sec-head .sub"), count = sub ? sub.textContent : "";
    return [item(sec.id, null, /** @type {Element} */ (sec.querySelector(".sec-head h2")).textContent, /\d/.test(count) && count.length <= 16 ? el("span", { class: "toc-n" }, count) : null),
      ...(TOC_SUBS[sec.id] || []).filter(([id]) => document.getElementById(id)).map(([id, name]) => item(id, "toc-sub", name))];
  });
}
// 目次の枠と、折りたたむ・開くのボタン。広い時に押した形は残す（tocSave）。開閉で本文の幅が変わると、
// 幅で形を決める図は about.js の mountFigure が描き直す
/** @param {HTMLElement[]} items */
function tocNav(items) {
  const btn = el("button", { type: "button", class: "toc-btn", "aria-controls": "toc-list", onclick: () => {
    setShut(!tocShut());
    const keep = CALC.tocKeep(!!tocWide, tocShut());
    if (keep) tocSave(keep);
  } });
  const paintBtn = () => {
    const b = CALC.tocButton(!!tocWide, tocShut());
    btn.textContent = b.text;
    btn.title = b.title;
    btn.setAttribute("aria-expanded", b.expanded);
  };
  /** @param {boolean} v */
  const setShut = v => { document.body.classList.toggle("toc-shut", v); paintBtn(); };
  // 狭い時に本文に重ねて出した目次は、項目を押した時・目次の外を押した時・Esc で閉じる（重ねたままだと飛んだ先の本文を隠す）
  const closeOverlay = () => { if (!tocWide && !tocShut()) setShut(true); };
  const toc = el("nav", { class: "toc", "aria-label": "目次", onclick: e => { if (e.target.closest("a")) closeOverlay(); } },
    el("div", { class: "toc-top" }, el("div", { class: "toc-h" }, "目次"), btn), el("ol", { id: "toc-list" }, items));
  document.addEventListener("click", e => { if (!toc.contains(/** @type {Node} */ (e.target))) closeOverlay(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeOverlay(); });
  // 開いた後に窓の幅を変えても、目次とボタンの形を追従させる
  window.addEventListener("resize", () => { if (fitToc()) paintBtn(); });
  paintBtn();
  return toc;
}
// 読んでいるセクションの項を光らせる
/** @param {HTMLElement[]} items */
function followReading(items) {
  if (!("IntersectionObserver" in window)) return;
  const io = new IntersectionObserver(es => {
    for (const { isIntersecting, target } of es) if (isIntersecting) items.forEach(li => li.classList.toggle("cur", li.dataset.for === target.id));
  }, { rootMargin: "-10% 0px -80% 0px" });
  items.forEach(li => io.observe(/** @type {HTMLElement} */ (document.getElementById(/** @type {string} */ (li.dataset.for)))));
}
