// 差分とコードの描き方（diff2html + highlight.js）と、コードを開く大きな窓。
const D2H = { outputFormat: "line-by-line", drawFileList: false, matching: "none", diffStyle: "word", matchWordsThreshold: 0.25,
  maxLineSizeInBlockForComparison: 4000, highlight: true, fileContentToggle: false, fileListToggle: false,
  synchronisedScroll: false, stickyFileHeaders: false, smartSelection: false, colorScheme: "light", renderNothingWhenEmpty: false };
/** @param {Element} w */
const fileName = w => (w.querySelector(".d2h-file-name") || {}).textContent || "";
/** @param {Element} e */
const letters = e => e.textContent.replace(/\s+/g, "").length;
// 行の中の差の印は、似た行どうしのときだけ残す。行の半分より多くに印が付くなら、別の行どうしを並べただけなので外す
/** @param {Element} line */
function dropLooseMarks(line) {
  const marks = [...line.querySelectorAll("ins, del")];
  if (!marks.length) return;
  const total = letters(line);
  if (total && marks.reduce((n, m) => n + letters(m), 0) / total > 0.5) marks.forEach(m => m.replaceWith(...m.childNodes));
}
// unified diff の字を target に描き、target を返す
/** @template {HTMLElement} T @param {T} target @param {string} text @returns {T} */
function drawDiff(target, text) {
  const ui = new Diff2HtmlUI(target, text, D2H, hljs);
  ui.draw();
  ui.highlightCode();
  target.querySelectorAll(".d2h-code-line-ctn").forEach(dropLooseMarks);
  target.querySelectorAll(".d2h-file-wrapper").forEach(w => { if (/\.(md|markdown|txt|rst)$/i.test(fileName(w))) w.classList.add("md-wrap"); });
  return target;
}

// 変更のセクションの file へ飛ぶリンク。view の見え方（省けば「前回から」、無ければ先頭）を選び、畳んでいれば開く
/** @param {FileRow} f @param {string} text @param {View} [view] */
function jump(f, text, view = sinceView || views[0]) {
  return el("a", { class: "go", href: "#file-" + f.anchor, onclick: e => {
    e.preventDefault();
    selectView(view);
    const w = document.getElementById("file-" + f.anchor);
    if (!w) return;
    if (w.classList.contains("collapsed")) /** @type {HTMLElement} */ (w.querySelector(".d2h-file-header")).click();
    w.scrollIntoView({ block: "start" });
  } }, text);
}

// 指したコード 1 つ。差分の外の file（受け先の API の形など）は、この PR では変えていない今の姿だと断ってから見せる
/** @param {CodeBlock} c */
function codeBlock(c) {
  const f = byPath.get(c.path);
  return [c.outside ? el("p", { class: "note" }, `${c.path} はこの PR では変えていない。PR の先頭の版の、指した所の前後`) : null,
    drawDiff(el("div", { class: "pt-diff" }), c.text),
    f && allView ? el("p", { class: "note" }, jump(f, `${c.path} の変更をまるごと読む ↓`, allView)) : null];
}
// コードは大きな窓で開く（画面の 9 割。Esc で閉じる）。凡例や箱の中で開くと幅が足りず、行が切れた（2026-10-16）
/** @type {HTMLDialogElement | null} */
let codeDlg = null;
/** @param {string} title @param {CodeBlock[]} code */
function openCode(title, code) {
  const dlg = codeDlg || el("dialog", { class: "code-dlg", onclick: e => { if (e.target === dlg) dlg.close(); } });
  if (!codeDlg) document.body.append(dlg);
  codeDlg = dlg;
  const box = el("div", { class: "code-dlg-body" });
  dlg.replaceChildren(el("div", { class: "code-dlg-head" }, el("b", {}, rich(title)),
    el("span", { class: "muted" }, [...new Set(code.map(c => c.path))].join("・")),
    el("button", { type: "button", onclick: () => dlg.close() }, "閉じる（Esc）")), box);
  dlg.showModal();
  // 1 つずつ足す（途中の 1 つが描けなくても、その前のコードは窓に残る）
  for (const c of code) box.append(.../** @type {HTMLElement[]} */ (codeBlock(c).filter(Boolean)));
  box.querySelectorAll("a.go").forEach(a => a.addEventListener("click", () => dlg.close()));
}
// 指したコードの file の名前（重ねずに「・」でつなぐ）
/** @param {CodeBlock[]} code */
const fileNames = code => [...new Set(code.map(c => c.path.split("/").pop()))].join("・");
// 指したコードを窓で開くボタン。コードが無ければ null。字は「label（file の名前）」
/** @param {string} title @param {CodeBlock[]} code @param {string} label @param {Attrs} [attrs] */
function codeButton(title, code, label, attrs = {}) {
  if (!code.length) return null;
  return el("button", { type: "button", class: "pk-cbtn", ...attrs, onclick: () => openCode(title, code) }, `${label}（${fileNames(code)}）`);
}
