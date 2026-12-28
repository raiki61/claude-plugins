// 箱と線の図（figure.kind = graph）。前後であるなしが違う（in・was がある）なら、1 つの配置で 2 枚に描き分ける。
// 段は 読む（readGraph）→ 測る（measureGraph）→ 組む（layoutGraph。dagre）→ 形を選ぶ（CALC）→ 描く（graphPanel）

// 箱の id は図ごとにしか一意でない（変更前と変更後の図に同じ id を置ける）ので、コードと変更点の光らせは図の番号.id で引く。
// 線の鍵は図の番号と線の番号（同じ箱の間に平行する線が 2 本あっても、光り方とコードが混ざらない）。コマ送りの "from>to" は data-e に別に持つ
/** @param {number} fi @param {GraphNode} n */
const nodeKey = (fi, n) => `${fi}.${n.id}`;
/** @param {number} fi @param {number} ei */
const edgeKey = (fi, ei) => `${fi}.${ei}`;

/** @type {PhaseNames} */
const FIELD_CLASS = { after: "new", before: "gone", was: ["gone", "new"] };
/** @param {{ points?: number[] }} x */
const pointsOf = x => x.points || [];
/** @param {{ points?: number[] }} x */
const pointChips = x => pointsOf(x).length ? el("span", { class: "chips" }, pointsOf(x).map(p => el("span", { class: "chip" }, String(p)))) : null;

// AI の宣言を、描く所が読む形にする。箱と線は、鍵（key）・指したコード（code）・押せるか（hit）を持つ
/** @param {GraphFigure} F @returns {Graph} */
function readGraph(F) {
  const fi = FIGS.indexOf(F);
  /** @template {{ points?: number[] }} T @param {T} x @param {string} key @param {Record<string, CodeBlock[]>} code */
  const part = (x, key, code) => ({ ...x, key, code: code[key] || [], hit: pointsOf(x).length > 0 || !!code[key] });
  const nodes = (F.nodes || []).map(n => part(n, nodeKey(fi, n), CODE.nodes));
  const edges = (F.edges || []).map((e, i) => part(e, edgeKey(fi, i), CODE.edges));
  const phased = /** @type {Phased[]} */ ([...nodes, ...nodes.flatMap(n => n.fields || []), ...edges]).some(x => x.in || x.was);
  return { nodes, edges, groups: F.groups || [], phased, panels: phased ? ["before", "after"] : [null] };
}

// ── 箱と線の文字 ──
/** @param {Box} n @param {Panel} ph */
function nodeFields(n, ph) {
  const shown = (n.fields || []).filter(f => inPanel(f, ph));
  return shown.length ? el("span", { class: "flds" }, shown.map(f => el("span", { class: phaseClass(f, ph, FIELD_CLASS) || null },
    el("span", {}, textIn(f, ph, f.name)), f.type ? el("span", { class: "ty" }, f.type) : null))) : null;
}
// 押した箱や線のすぐ横に札を出す（ページを動かさず、コードの窓も勝手に開かない。凡例の項へ飛ばしたり、
// 窓をいきなり開いたりすると、読んでいた所を見失って「ストレスが大きい」と言われた。2026-10-16）
/** @param {Box} n @param {Panel} ph */
function nodeEl(n, ph) {
  const cls = phaseClass(n, ph, BOX_CLASS);
  return el("div", { class: classes("g-node", cls, n.hit && "hit"), "data-id": n.id, "data-nk": n.key,
    ...pressable(n.hit, "クリックすると、この箱の変えたことが横に出る", ev => showPop(ev.currentTarget, n.text, pointsOf(n), n.code, "この箱のコードを見る")) },
    phaseTag(cls, "tag"), rich(textIn(n, ph, n.text)), n.sub ? el("span", { class: "s" }, rich(n.sub)) : null, nodeFields(n, ph), pointChips(n));
}
// 線も番号（points）かコードを持てば押せる。文字のない線でも、番号の札だけの文字を置いて押せるようにする
/** @param {Line} e */
const hasLabel = e => !!e.text || e.hit;
/** @param {Line} e @param {string} cls */
function edgeLabel(e, cls) {
  return el("span", { class: classes("g-elabel", cls, e.hit && "hit"), "data-e": `${e.from}>${e.to}`, "data-ek": e.key,
    ...pressable(e.hit, "クリックすると、この線の変えたことが横に出る",
      ev => showPop(ev.currentTarget, e.text || `${e.from} → ${e.to}`, pointsOf(e), e.code, "流れるデータの形を見る")) },
    e.text ? rich(e.text) : null, pointChips(e));
}

// ── 測る・組む ──
// 箱（前後の両方の枚で足りる大きさ）・線の文字・囲みの名前の幅
/** @param {Graph} G @returns {GraphSizes} */
function measureGraph(G) {
  return measuring("g-measure", measure => ({
    node: new Map(G.nodes.map(n => {
      const sizes = G.panels.filter(ph => inPanel(n, ph)).map(ph => measure(nodeEl(n, ph)));
      return [n.id, { w: Math.max(...sizes.map(s => s.w)), h: Math.max(...sizes.map(s => s.h)) }];
    })),
    // コマ送りで光る字は太くなるので、光らせた形で測る（置くときに幅を決めるので、細い字で測ると光った時に折り返す）
    label: G.edges.map(e => hasLabel(e) ? measure(edgeLabel(e, classes(lineClass(e), "on"))) : { w: 0, h: 0 }),
    groupName: new Map(G.groups.map(gr => [gr.id, measure(el("div", { class: "g-glabel" }, gr.text)).w])),
  }));
}
// dagre は箱と囲みを 1 つの名前の並びで持つので、頭の字で分ける（AI は箱と囲みに同じ id を付けられる）
/** @type {(id: string) => string} */
const boxName = id => "box:" + id;
/** @type {(id: string) => string} */
const groupName = id => "grp:" + id;
/** @param {Graph} G @param {GraphSizes} size @param {"LR" | "TB"} dir */
function dagreOf(G, size, dir) {
  const grouped = G.groups.length > 0;
  const g = new dagre.graphlib.Graph({ compound: grouped, multigraph: true });
  g.setGraph({ rankdir: dir, nodesep: grouped ? 34 : 22, ranksep: dir === "LR" ? 54 : 44, edgesep: 12, marginx: 8, marginy: 8 });
  for (const gr of G.groups) g.setNode(groupName(gr.id), {});
  for (const n of G.nodes) {
    const { w, h } = /** @type {Size} */ (size.node.get(n.id));
    g.setNode(boxName(n.id), { width: w, height: h });
    if (n.group) g.setParent(boxName(n.id), groupName(n.group));
  }
  G.edges.forEach((e, i) => g.setEdge(boxName(e.from), boxName(e.to), { width: size.label[i].w, height: size.label[i].h, labelpos: "c" }, "e" + i));
  dagre.layout(g);
  return g;
}
// 向き dir で組んだ配置。箱（box）と線（line）の置き場所は真ん中の座標、囲み（group）は左上の角の座標。
// span は横の範囲: dagre の幅（0〜width）に、そこからはみ出す囲みと線の字を足す（範囲の外は .g-panel が切るので、描くものは全部この中に
// 入れる。dagre は LR の自分への線の字を縦横を入れ替えて幅に数えるので、箱より広い字がはみ出す）。横の位置は前後の 2 枚で同じに
// 保つので、両方の枚の箱と線で取る
/** @param {Graph} G @param {GraphSizes} size @param {"LR" | "TB"} dir @returns {GraphLayout} */
function layoutGraph(G, size, dir) {
  const g = dagreOf(G, size, dir);
  /** @param {Box} n */
  const box = n => { const { x, y } = g.node(boxName(n.id)); return { x, y, .../** @type {Size} */ (size.node.get(n.id)) }; };
  /** @param {Line} e @param {number} i */
  const line = (e, i) => ({ ...g.edge(boxName(e.from), boxName(e.to), "e" + i), ...size.label[i] });
  // 囲みは、その枚にある箱だけを包む（dagre の囲みは前後の両方の箱を包むので、片方の枚では空の所まで伸びる）
  /** @param {Named} gr @param {Panel} ph */
  const group = (gr, ph) => CALC.groupBox(G.nodes.filter(n => n.group === gr.id && inPanel(n, ph)).map(box), /** @type {number} */ (size.groupName.get(gr.id)));
  const groups = /** @type {Rect[]} */ (G.groups.map(gr => group(gr, null)).filter(Boolean));
  const labels = G.edges.map(line).filter(at => at.w);
  const { width, height } = g.graph();
  return { box, line, group, height, span: CALC.extent([0, width, ...groups.flatMap(b => [b.x - 8, b.x + b.w + 8]),
    ...labels.flatMap(at => [at.x - at.w / 2, at.x + at.w / 2])], 0) };
}

// ── 描く ──
// その枚に描く物と置き場所。線は、線と両端の箱がその枚にある物だけ
/** @param {Graph} G @param {GraphLayout} lay @param {Panel} ph @returns {PanelParts} */
function panelParts(G, lay, ph) {
  /** @param {string} id */
  const here = id => inPanel(/** @type {Box} */ (G.nodes.find(n => n.id === id)), ph);
  return {
    nodes: G.nodes.filter(n => inPanel(n, ph)).map(n => ({ n, at: lay.box(n) })),
    groups: /** @type {PanelParts["groups"]} */ (G.groups.map(gr => ({ gr, at: lay.group(gr, ph) })).filter(({ at }) => at)),
    edges: G.edges.map((e, i) => ({ e, at: lay.line(e, i) })).filter(({ e }) => inPanel(e, ph) && here(e.from) && here(e.to)),
  };
}
// 縦の範囲はその枚に描くもの全部（箱・囲み・線・線の文字）から取り、その高さに詰める（ない箱の分の空白を残さない）。
// 範囲の外は切る（.g-panel の overflow: clip）。箱と囲みだけで取ると、範囲の外へ伸びた線と、全体の高さの下の空き（描かない箱の分）が
// 枠を押し広げ、図の下に数 px の縦のスクロールが出て下の端が切れて見えた（2026-12-08、PR3268 の図）
/** @param {PanelParts} parts */
function panelRows({ nodes, groups, edges }) {
  /** @param {Rect} at */
  const around = ({ y, h }) => [y - h / 2, y + h / 2];
  const ys = [...nodes.flatMap(({ at }) => around(at)), ...groups.flatMap(({ at }) => [at.y, at.y + at.h]),
    ...edges.flatMap(({ at }) => [...at.points.map(p => p.y), ...(at.h ? around(at) : [])])];
  return CALC.extent(ys, 8).map(Math.round);
}
const ARROWS = { "": "var(--fgColor-muted)", good: "var(--fgColor-success)", bad: "var(--fgColor-danger)" };
/** @param {string} uid */
const arrowDefs = uid => el("svg:defs", {}, Object.entries(ARROWS).map(([tone, color]) =>
  el("svg:marker", { id: `${uid}-${tone}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
    el("svg:path", { d: "M0,0 L10,5 L0,10 z", style: `fill:${color}` }))));
/** @param {Line} e @param {LineAt} at @param {string} uid */
const edgePath = (e, at, uid) => el("svg:path", { class: classes("g-edge", lineClass(e), e.dashed && "dashed"), d: CALC.curve(at.points),
  "marker-end": `url(#${uid}-${lineClass(e).split(" ")[0]})`, "data-e": `${e.from}>${e.to}`, "data-ek": e.key });
/** @param {HTMLElement} e @param {string} css */
const placed = (e, css) => { e.style.cssText = css; return e; };
// 1 枚。横の位置は 2 枚で同じに保つ。倍率は、等倍で組んだ枚を見た目だけ拡げ縮めする（transform）。外の g-fit が拡げ縮めした後の
// 大きさを場所に取る。CSS の zoom で拡げ縮めすると、字の幅が倍率どおりに伸びず、等倍で測って 1 行に入った箱の字が 2 行に折れて、
// 箱が測った高さより 18px 高くなり、枚の下からはみ出した（2026-12-08、PR3268 の図の「Actions の実行の記録」）
/** @param {Graph} G @param {GraphLayout} lay @param {number} zoom @param {Panel} ph */
function graphPanel(G, lay, zoom, ph) {
  const parts = panelParts(G, lay, ph), [left, right] = lay.span.map(Math.round), [top, bottom] = panelRows(parts);
  const w = right - left, h = bottom - top, H1 = Math.ceil(lay.height);
  const uid = "g" + Math.random().toString(36).slice(2, 8);
  const svg = el("svg:svg", { class: "g-svg", width: right, height: H1, viewBox: `0 0 ${right} ${H1}`, "aria-hidden": "true" }, arrowDefs(uid),
    parts.groups.map(({ at }) => el("svg:rect", { class: "g-group", x: at.x, y: at.y, width: at.w, height: at.h, rx: 8 })),
    parts.edges.map(({ e, at }) => edgePath(e, at, uid)));
  const inner = el("div", { style: `position:absolute;left:${-left}px;top:${-top}px;width:${right}px;height:${H1}px` }, svg,
    parts.groups.map(({ gr, at }) => el("div", { class: "g-glabel", style: `left:${at.x + 8}px;top:${at.y + 4}px` }, gr.text)),
    parts.edges.filter(({ e }) => hasLabel(e)).map(({ e, at }) => placed(edgeLabel(e, lineClass(e)), `left:${at.x}px;top:${at.y}px;width:${at.w}px`)),
    parts.nodes.map(({ n, at }) => placed(nodeEl(n, ph), `left:${at.x - at.w / 2}px;top:${at.y - at.h / 2}px;width:${at.w}px;min-height:${at.h}px`)));
  const scale = zoom !== 1 ? `;transform:scale(${zoom.toFixed(3)})` : "";
  return el("div", { class: "g-fit", style: `width:${Math.ceil(w * zoom)}px;height:${Math.ceil(h * zoom)}px` },
    el("div", { class: "g-panel", style: `width:${w}px;height:${h}px${scale}` }, inner));
}
// 前後の 2 枚を左右（side）か上下に並べる。1 枚だけの図は札を付けない
/** @param {Graph} G @param {boolean} side @param {(ph: Panel) => HTMLElement} panel */
function arrangePanels(G, side, panel) {
  if (!G.phased) return panel(null);
  const named = G.panels.map(ph => el("div", { class: side ? "g-col" : "g-row" }, el("div", { class: "ph" }, phaseName(ph)), panel(ph)));
  return side ? el("div", { class: "g-side" }, named) : named;
}
/** @param {Graph} G */
function graphLegend({ nodes, edges }) {
  const edgeHit = edges.some(e => e.hit);
  return legend(legendItem(nodes.some(n => n.in === "after" || n.was), "lg-new", "この PR で増える・変わった後"),
    legendItem(nodes.some(n => n.in === "before" || n.was), "lg-gone", "この PR でなくなる・変わる前"),
    legendItem(edgeHit || nodes.some(n => n.hit), "lg-hit",
      edgeHit ? "数字の付いた箱と線の文字はクリックできる（変えたことが横に出る）" : "数字の付いた箱はクリックできる（変えたことが横に出る）"));
}

// ── コマ送り ──
// 点はコマごとに 1 回、線の端から端まで、ゆっくり始まってゆっくり止まる速さで運ぶ
/** @param {SVGPathElement} path */
function runDot(path) {
  const move = el("svg:animateMotion", { dur: "1.6s", begin: "indefinite", fill: "freeze", calcMode: "spline", keyPoints: "0;1", keyTimes: "0;1",
    keySplines: "0.45 0 0.25 1", path: path.getAttribute("d") });
  /** @type {Element} */ (path.parentNode).append(el("svg:circle", { class: "g-run", r: 5.5 }, move));
  try { move.beginElement(); } catch (e) { /* SMIL がない窓では点を出さない */ }
}
// 光らせる箱と線は、変更前と変更後の 2 枚で同時に光る（同じ流れを前後で並べて動かす）。frame が null なら全体
/** @param {HTMLElement} root @param {GraphFrame | undefined} frame */
function lightGraph(root, frame) {
  const { nodes = [], edges = [] } = frame || {};
  root.classList.toggle("playing", !!frame);
  root.querySelectorAll(".g-node").forEach(x => x.classList.toggle("on", nodes.includes(/** @type {HTMLElement} */ (x).dataset.id || "")));
  root.querySelectorAll("[data-e]").forEach(x => x.classList.toggle("on", edges.includes(/** @type {HTMLElement} */ (x).dataset.e || "")));
  root.querySelectorAll(".g-run").forEach(x => x.remove());
  if (!REDUCED) /** @type {NodeListOf<SVGPathElement>} */ (root.querySelectorAll("path.g-edge.on")).forEach(runDot);
}

// room は図の枠の中の幅（描く所の実の幅。mountFigures が測って渡し、幅が変わると描き直す）。向き（AI の dir と、もう一方）と、
// 前後の 2 枚の並べ方（上下・左右）を全部組んでみて、候補の倍率と幅から出る量を CALC.graphCands が出し、CALC.pickLayout が選ぶ
// （文字が等倍以上で読める形を先に取り、その中で高さの一番低い形。AI の dir は同じくらいなら優先する）。縦に細長い図を上下に 2 枚
// 積むと、広い窓で左右が空いて縦に長くなった（2026-10-16）
/** @param {GraphFigure} F @param {number} room */
function graphFigure(F, room) {
  if (!window.dagre) return el("p", { class: "note" }, "図を並べる部品（dagre）が読めなかった。");
  const G = readGraph(F), size = measureGraph(G), first = F.dir || "LR", { play } = F;
  const lays = /** @type {("LR" | "TB")[]} */ ([first, first === "LR" ? "TB" : "LR"]).map(dir => layoutGraph(G, size, dir));
  const dims = lays.map(({ span: [left, right], height }) => ({ w: right - left, h: height }));
  const best = CALC.pickLayout(CALC.graphCands(dims, room, G.phased));
  const scroll = el("div", { class: "g-scroll" }, arrangePanels(G, best.side, ph => graphPanel(G, lays[best.k], best.zoom, ph)));
  return figure(F, "図", play ? player(play, k => lightGraph(scroll, play[k])) : null, scroll, graphLegend(G));
}
