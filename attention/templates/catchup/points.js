// 変えたこと（points）: 図のすぐ下の凡例の並びと、図の箱・線を押したときに横に出る札。番号は図の箱と線の番号と同じ（1 から数える）

// 変更点の番号 → 図の要素の鍵の並び。partsOf(図) は図 1 枚の箱か線の並び、keyOf(図の番号, 要素, 要素の番号) は data-nk・data-ek の字
/** @template {{ points?: number[] }} T @param {(f: GraphFigure) => T[] | undefined} partsOf @param {(fi: number, x: T, i: number) => string} keyOf */
function pointKeys(partsOf, keyOf) {
  /** @type {Map<number, string[]>} */
  const keys = new Map();
  FIGS.forEach((f, fi) => {
    if (f.kind !== "graph") return;
    (partsOf(f) || []).forEach((x, i) => pointsOf(x).forEach(p => keys.set(p, [...(keys.get(p) || []), keyOf(fi, x, i)])));
  });
  return keys;
}
const POINT_NODES = pointKeys(f => f.nodes, nodeKey);
const POINT_EDGES = pointKeys(f => f.edges, (fi, e, i) => edgeKey(fi, i));
/** @param {number} p */
const onFigure = p => POINT_NODES.has(p) || POINT_EDGES.has(p);
// 変更点 p に結んだ図の箱と線を光らせる（on が偽なら消す）
/** @param {number} p @param {boolean} on */
function lightPoint(p, on) {
  /** @param {string} q */
  const light = q => document.querySelectorAll(q).forEach(x => x.classList.toggle("pk-hl", on));
  for (const k of POINT_NODES.get(p) || []) light(`.g-node[data-nk="${CSS.escape(k)}"]`);
  for (const k of POINT_EDGES.get(p) || []) light(`.g-edge[data-ek="${CSS.escape(k)}"], .g-elabel[data-ek="${CSS.escape(k)}"]`);
}
/** @param {number} p */
const pointCode = p => CODE.points[p - 1] || [];
// 前と後の 2 行。前の無い物は、新しく足した物として後だけを出す
/** @param {Point} it */
const beforeAfter = it => [
  it.before ? el("div", { class: "pk-ba" }, el("span", { class: "k b" }, "前"), el("span", { class: "v b" }, rich(it.before))) : null,
  el("div", { class: "pk-ba" }, el("span", { class: "k a" }, it.before ? "後" : "新しく"), el("span", { class: "v" }, rich(it.after)))];

// ── 押した所の横の札。変えたことの項（前と後）を並べ、コードはボタンを押したときだけ窓で開く ──
/** @type {Pop | null} */
let pop = null;
function closePop() {
  if (!pop) return;
  pop.remove();
  pop = null;
  document.querySelectorAll(".pop-on").forEach(x => x.classList.remove("pop-on"));
}
document.addEventListener("keydown", e => { if (e.key === "Escape") closePop(); });
document.addEventListener("click", e => { const at = /** @type {Element} */ (e.target); if (pop && !pop.contains(at) && !at.closest(".hit")) closePop(); });
/** @param {number} p */
function popPoint(p) {
  const it = POINTS[p - 1];
  return it && el("div", { class: "pop-pt", onmouseenter: () => lightPoint(p, true), onmouseleave: () => lightPoint(p, false) },
    el("div", { class: "pop-t" }, el("span", { class: "num" }, String(p)), rich(it.title)), beforeAfter(it),
    codeButton(`${p}. ${it.title}`, pointCode(p), "コードを見る"));
}
// anchorEl の横に札を出す。pts は変更点の番号の並び、own は押した所が指したコード、ownLabel はそれを開くボタンの字
/** @param {Element} anchorEl @param {string} title @param {number[]} pts @param {CodeBlock[]} own @param {string} ownLabel */
function showPop(anchorEl, title, pts, own, ownLabel) {
  // 同じ所をもう一度押したら閉じるだけ。題で比べると、同じ言葉の別の線・箱（「呼ぶ」が 2 本など）で開かずに閉じる
  const again = CALC.isAgain(pop, anchorEl);
  closePop();
  if (again) return;
  anchorEl.classList.add("pop-on");
  const card = el("div", { class: "pop", role: "dialog", "aria-label": title, "data-for": title },
    el("div", { class: "pop-head" }, el("b", {}, rich(title)), el("button", { type: "button", class: "pop-x", onclick: closePop, "aria-label": "閉じる" }, "×")),
    codeButton(title, own, ownLabel, { class: "pk-cbtn pop-own" }), pts.map(popPoint));
  pop = Object.assign(card, { anchor: anchorEl });
  document.body.append(card);
  // 押した所の右に置き、入らなければ左、それも無理なら下。画面の外へははみ出さない（CALC.popPlace）。ページは動かさない
  const { x, y } = CALC.popPlace(anchorEl.getBoundingClientRect(), card.offsetWidth, card.offsetHeight, innerWidth, innerHeight);
  card.style.left = `${x + scrollX}px`;
  card.style.top = `${y + scrollY}px`;
}

// ── 図の下の並び ──
// 変えたことは図の凡例として図のすぐ下に置く（2026-10-16「変えたことも全部図でやってくれていい」。その前は表・色の札・
// 小さく積んだ前後と替えて、どれも「頭に入らない」と言われた）。番号と題だけを並べ、押すとその場で前と後とコードが開く。
// 項に乗せると図の対応する箱が光る。箱に結んでいない変更点（試験・文書など）も同じ並びに置く
/** @param {number} p @param {boolean} anyOnFigure */
function pointItem(p, anyOnFigure) {
  const it = POINTS[p - 1], code = pointCode(p);
  /** @type {(on: boolean) => () => void} */
  const light = on => () => lightPoint(p, on);
  return el("details", { class: "pk", id: `point-${p}` },
    el("summary", { onmouseenter: light(true), onmouseleave: light(false), onfocus: light(true), onblur: light(false) },
      el("span", { class: "num" }, String(p)), el("span", { class: "pk-t" }, rich(it.title)),
      anyOnFigure && !onFigure(p) ? el("span", { class: "pk-off" }, "図の外") : null),
    el("div", { class: "pk-body" }, beforeAfter(it), codeButton(`${p}. ${it.title}`, code, "コードを開く", { title: fileNames(code) })));
}
/** @param {Points} P */
function pointsKey(P) {
  const anyOnFigure = POINT_NODES.size + POINT_EDGES.size > 0;
  const groups = CALC.groupPoints(POINTS).map(({ name, points }) => ({ name, items: points.map(p => pointItem(p, anyOnFigure)) }));
  const items = groups.flatMap(g => g.items);
  const all = el("button", { type: "button", class: "pk-all", onclick: () => {
    const open = !items.every(d => d.open);
    items.forEach(d => { d.open = open; });
    all.textContent = open ? "すべて閉じる" : "すべて開く";
  } }, "すべて開く");
  return el("div", { class: "pts", id: "points" },
    el("div", { class: "pts-head" }, el("h3", {}, P.caption || "変えたこと"),
      el("span", { class: "sub" }, `${POINTS.length} 点。クリックすると前と後が開く${anyOnFigure ? "。ホバーすると図の箱がハイライトされる" : ""}`), all),
    el("ol", { class: "pk-list" }, groups.map(g => [g.name ? el("li", { class: "pk-grp" }, rich(g.name)) : null, g.items.map(d => el("li", {}, d))])));
}
