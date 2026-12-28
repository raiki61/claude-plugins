// 箱と線（graph.js）のほかの図の形。図の形は AI が中身から選ぶ。置き場所は、自由に書く図（html）のほかは機械が決める

// ── やり取り（figure.kind = sequence）: 役者を等分の列に、やり取りを上から順に。増えたものは緑、なくなるものは赤の点線 ──
/** @type {Record<string, string>} */
const STEP_NOTE = { after: "（新）", before: "（消）" };
// n 等分した列の、i 番目の列の真ん中（%）
/** @param {number} i @param {number} n */
const columnCenter = (i, n) => (i + 0.5) / n * 100;
// k 番目のやり取り。from・to は役者の列の番号、n は列の数
/** @param {SequenceStep} s @param {number} k @param {number} from @param {number} to @param {number} n */
function sequenceRow(s, k, from, to, n) {
  const cls = lineClass(s);
  const label = [el("span", { class: "no" }, `${k + 1}`), s.in && STEP_NOTE[s.in], el("span", {}, rich(s.text))];
  if (from === to) {
    return el("div", { class: "seq-row " + cls }, el("div", { class: "seq-self " + cls, style: `margin-left:calc(${columnCenter(from, n)}% + 4px)` }, label));
  }
  const left = columnCenter(Math.min(from, to), n), w = Math.abs(from - to) / n * 100;
  return el("div", { class: "seq-row " + cls },
    el("div", { class: "seq-lb", style: `--w:max(${w}%, min(240px, 100%));width:var(--w);margin-left:clamp(0px, calc(${left + w / 2}% - var(--w) / 2), calc(100% - var(--w)))` }, label),
    el("div", { class: "seq-msg " + (to > from ? "r " : "l ") + cls, style: `margin-left:${left}%;width:${w}%` }));
}
/** @param {SequenceFigure} F */
function sequenceFigure(F) {
  const actors = F.actors || [], steps = F.steps || [], n = actors.length, column = new Map(actors.map((a, i) => [a.id, i]));
  const rows = steps.map((s, k) => sequenceRow(s, k, /** @type {number} */ (column.get(s.from)), /** @type {number} */ (column.get(s.to)), n));
  const seq = el("div", { class: "seq", style: `--n:${n}` },
    el("div", { class: "seq-head" }, actors.map(a => el("div", { class: "seq-actor" }, rich(a.text)))),
    el("div", { class: "seq-body" }, actors.map((a, i) => el("div", { class: "seq-life", style: `left:${columnCenter(i, n)}%` })), rows));
  return figure(F, "やり取り", F.play ? stepPlayer(steps, seq, rows) : null, el("div", { class: "g-scroll" }, seq),
    legend(legendItem(steps.some(s => s.in === "after"), "lg-new", "この PR で増えるやり取り"),
      legendItem(steps.some(s => s.in === "before"), "lg-gone", "この PR でなくなるやり取り")));
}
// 段を上から 1 つずつ光らせるコマ送り（sequence と steps）。marks は段と同じ順の要素の並び
/** @param {{ text: string }[]} steps @param {HTMLElement} root @param {HTMLElement[]} marks */
const stepPlayer = (steps, root, marks) => player(steps.map(s => ({ text: s.text })), k => {
  root.classList.toggle("playing", k >= 0);
  marks.forEach((m, j) => m.classList.toggle("on", j === k));
});

// ── 値の前後（figure.kind = compare）: 名前・変更前・変更後を 1 行に。図の名前（aria-label）を付けないので、figure() を使わずに枠を組む ──
/** @param {CompareFigure} F */
function compareFigure(F) {
  /** @param {string | undefined} v @param {string} none */
  const orNone = (v, none) => v ? rich(v) : el("span", { class: "none" }, none);
  const rows = (F.rows || []).map(r => [el("div", { class: "nm" }, rich(r.name)),
    el("div", { class: "bf " + (r.tone || "") }, orNone(r.before, "（なし）")),
    el("div", { class: "ar" }, "→"),
    el("div", { class: "af " + (r.tone || "") }, orNone(r.after, "（なくなる）"))]);
  const head = ["", phaseName("before"), "", phaseName("after")].map(t => el("div", { class: "h" }, t || null));
  return el("figure", { class: "fig" }, el("div", { class: "cmp" }, head, rows), figcaption(F));
}

// ── 画面（figure.kind = screen）: 決まった部品を上から並べた見取り図。前後で違えば「変更前」「変更後」を横に並べる ──
/** @param {ScreenItem} x @param {string} cls @param {...Kid} kids */
const inputBox = (x, cls, ...kids) => el("div", { class: "sc-input" + cls + (x.disabled ? " dis" : "") }, ...kids);
/** @param {string | null | undefined} val */
const filled = val => val ? rich(val) : el("span", { class: "ph" }, "　");
/** @param {ScreenItem} x @param {ScreenAt} at */
const choices = (x, { val, opts }) => el("div", { class: "sc-opts" }, opts.map(o => el("span", { class: "sc-opt" + (o === val ? " on" : "") }, el("i", { class: x.type }), o)));
// 部品の種類 → 中身。渡すのは部品 x と、その枚での値 val・名前 lab・添え書き hint・選択肢 opts
/** @type {Record<ScreenItem["type"], (x: ScreenItem, at: ScreenAt) => Kid>} */
const SCREEN_PARTS = {
  heading: x => el("div", { class: "sc-h" }, rich(x.label)),
  text: (x, { lab, val }) => [lab, el("div", { class: "sc-text" }, rich(val || ""))],
  alert: (x, { lab, val }) => el("div", { class: "sc-alert" }, lab, val ? rich(val) : null),
  field: (x, { lab, val, hint }) => [lab, inputBox(x, "", filled(val)), hint],
  textarea: (x, { lab, val, hint }) => [lab, inputBox(x, " sc-area", filled(val)), hint],
  select: (x, { lab, val, opts, hint }) => [lab, inputBox(x, " sc-select", rich(val || opts[0] || ""), el("span", { class: "car" }, "▾")), hint],
  radio: (x, at) => [at.lab, choices(x, at), at.hint],
  checkbox: (x, at) => [at.lab, choices(x, at), at.hint],
  toggle: (x, { lab, val, hint }) => el("div", { class: "sc-toggle" }, el("i", { class: val === "on" || val === "有効" ? "on" : "" }), lab, hint),
  button: x => el("span", { class: "sc-btn" + (x.primary ? " pri" : "") + (x.disabled ? " dis" : "") }, rich(x.label)),
  tabs: (x, { val, opts }) => el("div", { class: "sc-tabs" }, opts.map(o => el("span", { class: o === (val || opts[0]) ? "on" : "" }, o))),
  list: (x, { lab, opts }) => [lab, el("ul", { class: "sc-list" }, opts.map(o => el("li", {}, o)))],
};
/** @param {ScreenItem} x @param {Panel} ph */
function screenPart(x, ph) {
  const cls = phaseClass(x, ph, BOX_CLASS);
  return el("div", { class: classes("sc-item", cls, x.inline && "inline") }, phaseTag(cls, "sc-tag"), SCREEN_PARTS[x.type](x, {
    val: textIn(x, ph, x.value), opts: x.options || [],
    lab: x.label ? el("span", { class: "sc-label" }, rich(x.label)) : null, hint: x.hint ? el("span", { class: "sc-hint" }, rich(x.hint)) : null }));
}
// inline の部品は、前の部品と同じ行に並べる
/** @param {ScreenItem[]} items @param {Panel} ph */
function screenRows(items, ph) {
  const rows = [];
  for (const x of items.filter(item => inPanel(item, ph))) {
    if (x.inline && rows.length) rows[rows.length - 1].append(screenPart(x, ph));
    else rows.push(el("div", { class: "sc-row" + (x.type === "button" ? " end" : "") }, screenPart(x, ph)));
  }
  return rows;
}
/** @param {ScreenFigure} F */
function screenFigure(F) {
  const items = F.items || [], phased = items.some(x => x.in || x.was);
  /** @param {Panel} ph */
  const screen = ph => el("div", { class: "sc-win" }, el("div", { class: "sc-bar" }, el("i"), el("i"), el("i"), F.title ? el("span", {}, rich(F.title)) : null),
    el("div", { class: "sc-body" }, screenRows(items, ph)));
  /** @param {Panel} ph */
  const pane = ph => el("div", { class: "sc-pane" }, el("div", { class: "ph" }, phaseName(ph)), screen(ph));
  return figure(F, "画面", el("div", { class: "sc-panes" + (phased ? " two" : "") }, phased ? [pane("before"), pane("after")] : screen(null)),
    legend(legendItem(phased, "lg-new", "この PR で増える・変わった後"), legendItem(phased, "lg-gone", "この PR でなくなる・変わる前")));
}

// ── 表（figure.kind = table）: 行と列と升。変わった升は「前 → 後」で色を付ける ──
/** @param {string | null | undefined} v */
const orDash = v => rich(v || "–");
/** @param {string | TableCell} c */
function tableCell(c) {
  if (!c) return el("td", { class: "empty" }, "–");
  if (typeof c === "string") return el("td", {}, rich(c));
  const was = c.was == null ? null : [el("s", {}, orDash(c.was)), " → "];
  return el("td", { class: c.tone || (was ? "chg" : "") }, was, orDash(c.text));
}
/** @param {TableRow} r */
function tableRow(r) {
  const cls = phaseClass({ in: r.in }, null, BOX_CLASS);
  return el("tr", { class: classes(r.tone, cls) || null }, el("th", {}, phaseTag(cls, "sc-tag"), rich(r.label)), r.cells.map(tableCell));
}
/** @param {TableFigure} F */
const tableFigure = F => figure(F, "表", el("div", { class: "g-scroll" },
  el("table", { class: "tb" }, el("thead", {}, el("tr", {}, el("th"), F.columns.map(c => el("th", {}, rich(c))))), el("tbody", {}, F.rows.map(tableRow)))));

// ── 手順・時間の流れ（figure.kind = steps）: 上から順に。担い手（lanes）があれば列に分けて、段をその人の列に置く ──
/** @type {PhaseNames} */
const CARD_CLASS = { after: "good", before: "bad gone" };
/** @param {Step} s @param {number} k */
const stepCard = (s, k) => el("div", { class: classes("st-card", phaseClass(s, null, CARD_CLASS)), "data-k": k },
  el("div", { class: "st-top" }, s.when ? el("span", { class: "st-when" }, rich(s.when)) : null, s.tag ? el("span", { class: "st-tag" }, rich(s.tag)) : null),
  el("div", { class: "st-text" }, rich(s.text)), s.note ? el("div", { class: "st-note" }, rich(s.note)) : null);
/** @param {StepsFigure} F */
function stepsFigure(F) {
  const lanes = F.lanes || [], steps = F.steps || [], n = Math.max(1, lanes.length);
  /** @param {Step} s */
  const column = s => lanes.length ? lanes.findIndex(l => l.id === s.lane) : 0;
  const cards = steps.map(stepCard);
  const grid = el("div", { class: "st-grid", style: `grid-template-columns: 2.4em repeat(${n}, minmax(0, 1fr))` },
    lanes.length ? [el("div"), lanes.map(l => el("div", { class: "st-lane" }, rich(l.text)))] : null,
    steps.map((s, k) => [el("div", { class: "st-no" }, String(k + 1)),
      Array.from({ length: n }, (_, c) => c === column(s) ? cards[k] : el("div", { class: "st-empty" }))]));
  return figure(F, "手順", F.play ? stepPlayer(steps, grid, cards) : null, el("div", { class: "g-scroll" }, grid));
}

// ── 自由に書く図（figure.kind = html）: 機械が使ってよいタグと属性を確かめ済み。ページの見た目を壊さないよう、
// 影の DOM（shadow root）に閉じ込めて描く。色の token（--fgColor-default など）は影の中にも届く ──
const FREE_CSS = `:host { display: block; color: var(--fgColor-default); font: 13px/1.5 var(--fontStack-system); }
svg { max-width: 100%; height: auto; overflow: visible; } svg text { fill: currentColor; } .muted { color: var(--fgColor-muted); }`;
// 動く物・外を読む物・外へ飛ぶ物を外した中身
/** @param {string} html */
function harmless(html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  tpl.content.querySelectorAll("script, iframe, object, embed, link, meta, base, image, img, a, form").forEach(x => x.remove());
  /** @param {Attr} a */
  const unsafe = a => /^on/i.test(a.name) || (/href$/i.test(a.name) && !a.value.startsWith("#"));
  tpl.content.querySelectorAll("*").forEach(x => [...x.attributes].filter(unsafe).forEach(a => x.removeAttribute(a.name)));
  return tpl.content;
}
// SVG の文字のうち、枠（viewBox）から 2 より多くはみ出している物の数
/** @param {SVGSVGElement} svg */
function textsOutside(svg) {
  const vb = svg.viewBox && svg.viewBox.baseVal;
  if (!vb || !vb.width) return 0;
  /** @param {DOMRect} b */
  const outside = b => b.x < vb.x - 2 || b.y < vb.y - 2 || b.x + b.width > vb.x + vb.width + 2 || b.y + b.height > vb.y + vb.height + 2;
  return [...svg.querySelectorAll("text")].filter(t => { try { return outside(t.getBBox()); } catch (e) { return false; /* 描かれていない */ } }).length;
}
/** @param {HtmlFigure} F */
function htmlFigure(F) {
  const host = el("div", { class: "hf-host" }), root = host.attachShadow({ mode: "open" });
  root.append(el("style", {}, FREE_CSS), harmless(F.html));
  const fig = figure(F, "図", host);
  // 描いた後に、SVG の文字が枠からはみ出していないかだけを見る（AI が座標を書いた図の崩れを、読む人に知らせる）
  requestAnimationFrame(() => {
    const bad = [...root.querySelectorAll("svg")].reduce((n, svg) => n + textsOutside(svg), 0);
    if (bad) fig.append(el("p", { class: "note" }, `この図は AI が座標を書いた図で、文字が ${bad} か所で枠からはみ出している。`));
  });
  return fig;
}

/** @type {FigureDrawers} */
const FIGURES = { graph: graphFigure, sequence: sequenceFigure, compare: compareFigure, screen: screenFigure, table: tableFigure, steps: stepsFigure, html: htmlFigure };
