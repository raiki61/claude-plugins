// 変更（Files changed 相当。前回から / 全体 などの見え方を切り替える）と、ローカルの状態・見ていないもの。

const changesNote = el("p", { class: "note" }), changesFiles = el("div", { class: "files" });
const viewButtons = views.map(v => el("button", { type: "button", "aria-pressed": "false", onclick: () => selectView(v) }, v.name));
/** @type {View | null} */
let shownView = null;
// 見え方 v の差分を描く。もう出ていれば何もしない（畳んだ file をそのまま残す）
/** @param {View} v */
function selectView(v) {
  if (v === shownView) return;
  shownView = v;
  viewButtons.forEach((b, i) => b.setAttribute("aria-pressed", String(views[i] === v)));
  drawView(v);
}
/** @param {View} v */
function drawView(v) {
  changesFiles.replaceChildren();
  changesNote.replaceChildren(.../** @type {(string | Node)[]} */ ([v.note, v.note && v.url ? " " : null, v.url ? el("a", { href: v.url }, "GitHub で開く") : null].filter(Boolean)));
  if (!v.text) return;
  drawDiff(changesFiles, v.text);
  // file の箱と v.files は、数が合えば順で組む（組み方は CALC.pairFiles）
  const boxes = [...changesFiles.querySelectorAll(".d2h-file-wrapper")], names = boxes.map(fileName), paired = CALC.pairFiles(names, v.files);
  boxes.forEach((box, i) => fileBox(box, paired[i] || byPath.get(names[i]), v));
}
// file の箱の見出しを、押すと畳む・開く形にする。畳む手を返す
/** @param {Element} box @param {Element} head */
function foldable(box, head) {
  const toggle = () => { box.classList.toggle("collapsed"); head.setAttribute("aria-expanded", String(!box.classList.contains("collapsed"))); };
  const attrs = { ...pressable(true, null, toggle), "aria-expanded": "true", onclick: /** @type {(e: PressEvent) => void} */ (e => { if (!e.target.closest("a")) toggle(); }) };  // 見出しの中のリンクは飛ぶだけ
  for (const [k, v] of Object.entries(attrs)) setAttr(head, k, v);
  head.prepend(el("span", { class: "chev", "aria-hidden": "true" }, "▾"));
  return toggle;
}
// file 1 つの箱: 見出しの右に行の数と GitHub へのリンクを出す。f は材料の file（当たらなければ無い）
/** @param {Element} box @param {FileRow | undefined} f @param {View} v */
function fileBox(box, f, v) {
  const head = /** @type {Element} */ (box.querySelector(".d2h-file-header")), toggle = foldable(box, head);
  if (!f) return;
  box.id = "file-" + f.anchor;
  head.append(el("span", { class: "fh-extra" }, plusMinus(f.add, f.del),
    M.kind === "pr" && H.url ? el("a", { href: `${H.url}/files#${f.anchor}`, title: "GitHub の Files changed でこの file を開く" }, "GitHub") : null));
  // 全体では、前回から変わっていない file を畳んで見出しだけにする
  if (v.id === "all" && sinceView && !sinceView.files.some(x => x.path === f.path)) toggle();
}
function changesSection() {
  if (!views.length) return null;
  const sec = section("changes", "変更", M.scale || null, changesNote, changesFiles);
  if (views.length > 1) /** @type {Element} */ (sec.querySelector(".sec-head")).append(el("div", { class: "seg tools", role: "group", "aria-label": "差分の範囲" }, viewButtons));
  return sec;
}

// ローカルの状態（機械の行のまま）
const localSection = () => M.local ? section("local", "ローカル", null, el("pre", { class: "log plain" }, M.local)) : null;
// 末尾: 見ていないもの。AI の分と機械の分を合わせる
function unseenFoot() {
  const unseen = [...new Set([...(A.unseen || []), ...(M.unseen || [])])];
  return unseen.length ? el("details", { class: "foot" }, el("summary", {}, `この報告が見ていないもの（${unseen.length} 件）`),
    el("ul", {}, unseen.map(s => el("li", {}, rich(s))))) : null;
}
