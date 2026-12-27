// やり取り（figure.kind = sequence）: 役者を等分の列に、やり取りを上から順に。増えたものは緑、なくなるものは赤の点線
function sequenceFigure(F) {
  const actors = F.actors || [], n = actors.length, idx = new Map(actors.map((a, i) => [a.id, i]));
  const ctr = i => (i + 0.5) / n * 100;
  const phased = (F.steps || []).some(s => s.in);
  const body = el("div", { class: "seq-body" }, actors.map((a, i) => el("div", { class: "seq-life", style: `left:${ctr(i)}%` })));
  (F.steps || []).forEach((s, k) => {
    const cls = [s.tone || (s.in === "after" ? "good" : s.in === "before" ? "bad" : ""), s.in === "before" ? "gone" : ""].filter(Boolean).join(" ");
    const label = [el("span", { class: "no" }, `${k + 1}`), s.in === "after" ? "（新）" : s.in === "before" ? "（消）" : null, el("span", {}, rich(s.text))];
    const a = idx.get(s.from), b = idx.get(s.to);
    if (a === b) {
      body.append(el("div", { class: "seq-row " + cls }, el("div", { class: "seq-self " + cls, style: `margin-left:calc(${ctr(a)}% + 4px)` }, label)));
      return;
    }
    const lo = Math.min(a, b), w = Math.abs(a - b) / n * 100;
    body.append(el("div", { class: "seq-row " + cls },
      el("div", { class: "seq-lb", style: `--w:max(${w}%, min(240px, 100%));width:var(--w);margin-left:clamp(0px, calc(${ctr(lo) + w / 2}% - var(--w) / 2), calc(100% - var(--w)))` }, label),
      el("div", { class: "seq-msg " + (b > a ? "r " : "l ") + cls, style: `margin-left:${ctr(lo)}%;width:${w}%` })));
  });
  const seq = el("div", { class: "seq", style: `--n:${n}` },
    el("div", { class: "seq-head" }, actors.map(a => el("div", { class: "seq-actor" }, rich(a.text)))), body);
  const applySeq = k => {
    seq.classList.toggle("playing", k >= 0);
    body.querySelectorAll(".seq-row").forEach((r, j) => r.classList.toggle("on", j === k));
  };
  return el("figure", { class: "fig", "aria-label": F.caption || "やり取り" },
    F.play ? player(F.steps.map(s => ({ text: s.text })), applySeq) : null,
    el("div", { class: "g-scroll" }, seq),
    phased ? el("div", { class: "g-legend" },
      F.steps.some(s => s.in === "after") ? el("span", {}, el("i", { class: "lg-new" }), "この PR で増えるやり取り") : null,
      F.steps.some(s => s.in === "before") ? el("span", {}, el("i", { class: "lg-gone" }), "この PR でなくなるやり取り") : null) : null,
    F.caption ? el("figcaption", {}, rich(F.caption)) : null);
}
// 値の前後（figure.kind = compare）: 名前・変更前・変更後を 1 行に
function compareFigure(F) {
  const g = el("div", { class: "cmp" }, el("div", { class: "h" }), el("div", { class: "h" }, "変更前"), el("div", { class: "h" }), el("div", { class: "h" }, "変更後"));
  for (const r of F.rows || []) {
    const t = r.tone || "";
    g.append(el("div", { class: "nm" }, rich(r.name)),
      el("div", { class: "bf " + t }, r.before ? rich(r.before) : el("span", { class: "none" }, "（なし）")),
      el("div", { class: "ar" }, "→"),
      el("div", { class: "af " + t }, r.after ? rich(r.after) : el("span", { class: "none" }, "（なくなる）")));
  }
  return el("figure", { class: "fig" }, g, F.caption ? el("figcaption", {}, rich(F.caption)) : null);
}
// 変えたことは図の凡例として図のすぐ下に置く（2026-10-16「変えたことも全部図でやってくれていい」。その前は表・色の札・
// 小さく積んだ前後と替えて、どれも「頭に入らない」と言われた）。番号と題だけを並べ、押すとその場で前と後とコードが開く。
// 項に乗せると図の対応する箱が光り、箱を押すと対応する項が開く。箱に結んでいない変更点（試験・文書など）も同じ並びに置く
function fillCode(box, code) {
  for (const c of code) {
    const f = byPath.get(c.path);
    // 差分の外の file（受け先の API の形など）は、この PR では変えていない今の姿だと断ってから見せる
    if (c.outside) box.append(el("p", { class: "note" }, `${c.path} はこの PR では変えていない。PR の先頭の版の、指した所の前後`));
    box.append(drawDiff(el("div", { class: "pt-diff" }), c.text));
    if (f && allView) box.append(el("p", { class: "note" }, jump(f, `${c.path} の変更をまるごと読む ↓`, "go", allView.id)));
  }
}
const POINT_NODES = new Map();  // 変更点の番号 → 図の箱の鍵（図の番号.箱の id。id は図ごとにしか一意でない）の並び
const POINT_EDGES = new Map();  // 変更点の番号 → 図の線の鍵（図の番号.線の番号）の並び
const keyItems = [];
function lightNodes(p, on) {
  for (const k of POINT_NODES.get(p) || []) document.querySelectorAll(`.g-node[data-nk="${CSS.escape(k)}"]`).forEach(x => x.classList.toggle("pk-hl", on));
  for (const k of POINT_EDGES.get(p) || []) document.querySelectorAll(`.g-edge[data-ek="${CSS.escape(k)}"], .g-elabel[data-ek="${CSS.escape(k)}"]`).forEach(x => x.classList.toggle("pk-hl", on));
}
// 押した所の横の札。変えたことの項（前と後）を並べ、コードはボタンを押したときだけ窓で開く
let pop = null;
function closePop() { if (pop) { pop.remove(); pop = null; document.querySelectorAll(".pop-on").forEach(x => x.classList.remove("pop-on")); } }
document.addEventListener("keydown", e => { if (e.key === "Escape") closePop(); });
document.addEventListener("click", e => { if (pop && !pop.contains(e.target) && !e.target.closest(".hit")) closePop(); });
function showPop(anchorEl, title, pts, own, ownLabel) {
  // 同じ所をもう一度押したら閉じるだけ。題で比べると、同じ言葉の別の線・箱（「呼ぶ」が 2 本など）で開かずに閉じる
  const again = CALC.isAgain(pop, anchorEl);
  closePop();
  if (again) return;
  anchorEl.classList.add("pop-on");
  const items = pts.map(p => {
    const it = POINTS[p - 1];
    if (!it) return null;
    const code = (CODE.points || [])[p - 1] || [];
    return el("div", { class: "pop-pt", onmouseenter: () => lightNodes(p, true), onmouseleave: () => lightNodes(p, false) },
      el("div", { class: "pop-t" }, el("span", { class: "num" }, String(p)), rich(it.title)),
      it.before ? el("div", { class: "pk-ba" }, el("span", { class: "k b" }, "前"), el("span", { class: "v b" }, rich(it.before))) : null,
      el("div", { class: "pk-ba" }, el("span", { class: "k a" }, it.before ? "後" : "新しく"), el("span", { class: "v" }, rich(it.after))),
      code.length ? el("button", { type: "button", class: "pk-cbtn", onclick: () => openCode(`${p}. ${it.title}`, code) },
        `コードを見る（${[...new Set(code.map(c => c.path.split("/").pop()))].join("・")}）`) : null);
  });
  pop = el("div", { class: "pop", role: "dialog", "aria-label": title, "data-for": title },
    el("div", { class: "pop-head" }, el("b", {}, rich(title)), el("button", { type: "button", class: "pop-x", onclick: closePop, "aria-label": "閉じる" }, "×")),
    own.length ? el("button", { type: "button", class: "pk-cbtn pop-own", onclick: () => openCode(title, own) },
      `${ownLabel}（${[...new Set(own.map(c => c.path.split("/").pop()))].join("・")}）`) : null,
    items);
  pop.anchor = anchorEl;
  document.body.append(pop);
  // 押した所の右に置き、入らなければ左、それも無理なら下。画面の外へははみ出さない（CALC.popPlace）。ページは動かさない
  const { x, y } = CALC.popPlace(anchorEl.getBoundingClientRect(), pop.offsetWidth, pop.offsetHeight, innerWidth, innerHeight);
  pop.style.left = `${x + scrollX}px`;
  pop.style.top = `${y + scrollY}px`;
}
function pointsKey(P) {
  FIGS.forEach((f, fi) => { if (f.kind === "graph") for (const n of f.nodes || []) for (const p of n.points || []) POINT_NODES.set(p, [...(POINT_NODES.get(p) || []), `${fi}.${n.id}`]); });
  FIGS.forEach((f, fi) => { if (f.kind === "graph") (f.edges || []).forEach((e, ei) => { for (const p of e.points || []) POINT_EDGES.set(p, [...(POINT_EDGES.get(p) || []), `${fi}.${ei}`]); }); });
  const onFig = POINT_NODES.size + POINT_EDGES.size > 0;
  const rows = [];
  // 同じ束ね（group）の項は、その束ねが最初に出た所へ寄せる。番号は図と合わせるので付け直さない
  const order = [];
  const seen = new Map();
  POINTS.forEach((it, i) => {
    const g = it.group || "";
    if (!seen.has(g)) { seen.set(g, []); order.push(g); }
    seen.get(g).push(i);
  });
  let group = null;
  order.flatMap(g => seen.get(g)).forEach(i => {
    const it = POINTS[i];
    if (it.group && it.group !== group) rows.push(el("li", { class: "pk-grp" }, rich(it.group)));
    group = it.group || group;
    const code = (CODE.points || [])[i] || [];
    const files = [...new Set(code.map(c => c.path.split("/").pop()))].join("・");
    const btn = code.length ? el("button", { type: "button", class: "pk-cbtn", title: files,
      onclick: () => openCode(`${i + 1}. ${it.title}`, code) }, `コードを開く（${files}）`) : null;
    const hl = on => () => lightNodes(i + 1, on);
    const det = el("details", { class: "pk", id: `point-${i + 1}` },
      el("summary", { onmouseenter: hl(true), onmouseleave: hl(false), onfocus: hl(true), onblur: hl(false) },
        el("span", { class: "num" }, String(i + 1)), el("span", { class: "pk-t" }, rich(it.title)),
        onFig && !POINT_NODES.has(i + 1) && !POINT_EDGES.has(i + 1) ? el("span", { class: "pk-off" }, "図の外") : null),
      el("div", { class: "pk-body" },
        it.before ? el("div", { class: "pk-ba" }, el("span", { class: "k b" }, "前"), el("span", { class: "v b" }, rich(it.before))) : null,
        el("div", { class: "pk-ba" }, el("span", { class: "k a" }, it.before ? "後" : "新しく"), el("span", { class: "v" }, rich(it.after))),
        btn));
    keyItems[i] = det;
    rows.push(el("li", {}, det));
  });
  const all = el("button", { type: "button", class: "pk-all", onclick: () => {
    const open = !keyItems.every(d => d.open);
    keyItems.forEach(d => { d.open = open; });
    all.textContent = open ? "すべて閉じる" : "すべて開く";
  } }, "すべて開く");
  return el("div", { class: "pts", id: "points" },
    el("div", { class: "pts-head" }, el("h3", {}, P.caption || "変えたこと"),
      el("span", { class: "sub" }, `${POINTS.length} 点。クリックすると前と後が開く${onFig ? "。ホバーすると図の箱がハイライトされる" : ""}`), all),
    el("ol", { class: "pk-list" }, rows));
}
// 画面（figure.kind = screen）: 決まった部品を上から並べた見取り図。前後で違えば「変更前」「変更後」を横に並べる
function screenFigure(F) {
  const items = F.items || [];
  const phased = items.some(x => x.in || x.was);
  const part = (x, ph) => {
    const cls = ["sc-item", x.tone || (phased && x.in === "after" ? "new" : phased && x.in === "before" ? "gone" : x.was ? (ph === "before" ? "bad" : "good") : ""), x.inline ? "inline" : ""].filter(Boolean).join(" ");
    const val = ph === "before" && x.was ? x.was : x.value;
    const lab = x.label ? el("span", { class: "sc-label" }, rich(x.label)) : null;
    const hint = x.hint ? el("span", { class: "sc-hint" }, rich(x.hint)) : null;
    const opts = x.options || [];
    let body;
    switch (x.type) {
      case "heading": body = el("div", { class: "sc-h" }, rich(x.label)); break;
      case "text": body = [lab, el("div", { class: "sc-text" }, rich(val || ""))]; break;
      case "alert": body = el("div", { class: "sc-alert" }, lab, val ? rich(val) : null); break;
      case "field": body = [lab, el("div", { class: "sc-input" + (x.disabled ? " dis" : "") }, val ? rich(val) : el("span", { class: "ph" }, "　")), hint]; break;
      case "textarea": body = [lab, el("div", { class: "sc-input sc-area" + (x.disabled ? " dis" : "") }, val ? rich(val) : el("span", { class: "ph" }, "　")), hint]; break;
      case "select": body = [lab, el("div", { class: "sc-input sc-select" + (x.disabled ? " dis" : "") }, rich(val || opts[0] || ""), el("span", { class: "car" }, "▾")), hint]; break;
      case "radio": case "checkbox": body = [lab, el("div", { class: "sc-opts" }, opts.map(o => el("span", { class: "sc-opt" + (o === val ? " on" : "") }, el("i", { class: x.type }), o))), hint]; break;
      case "toggle": body = el("div", { class: "sc-toggle" }, el("i", { class: val === "on" || val === "有効" ? "on" : "" }), lab, hint); break;
      case "button": body = el("span", { class: "sc-btn" + (x.primary ? " pri" : "") + (x.disabled ? " dis" : "") }, rich(x.label)); break;
      case "tabs": body = el("div", { class: "sc-tabs" }, opts.map(o => el("span", { class: o === (val || opts[0]) ? "on" : "" }, o))); break;
      case "list": body = [lab, el("ul", { class: "sc-list" }, opts.map(o => el("li", {}, o)))]; break;
    }
    return el("div", { class: cls }, cls.includes("new") ? el("span", { class: "sc-tag" }, "新") : cls.includes("gone") ? el("span", { class: "sc-tag" }, "消") : null, body);
  };
  const screen = ph => {
    const box = el("div", { class: "sc-body" });
    let row = null;
    for (const x of items) {
      if (!inPanel(x, ph)) continue;
      const p = part(x, ph);
      if (x.inline && row) { row.append(p); continue; }
      row = el("div", { class: "sc-row" + (x.type === "button" ? " end" : "") }, p);
      box.append(row);
    }
    return el("div", { class: "sc-win" }, el("div", { class: "sc-bar" }, el("i"), el("i"), el("i"), F.title ? el("span", {}, rich(F.title)) : null), box);
  };
  const panes = phased ? ["before", "after"].map(ph => el("div", { class: "sc-pane" }, el("div", { class: "ph" }, ph === "before" ? "変更前" : "変更後"), screen(ph))) : [screen(null)];
  return el("figure", { class: "fig", "aria-label": F.caption || "画面" }, el("div", { class: "sc-panes" + (phased ? " two" : "") }, panes),
    phased ? el("div", { class: "g-legend" }, el("span", {}, el("i", { class: "lg-new" }), "この PR で増える・変わった後"), el("span", {}, el("i", { class: "lg-gone" }), "この PR でなくなる・変わる前")) : null,
    F.caption ? el("figcaption", {}, rich(F.caption)) : null);
}
// 表（figure.kind = table）: 行と列と升。変わった升は「前 → 後」で色を付ける
function tableFigure(F) {
  const cell = c => {
    if (c == null || c === "") return el("td", { class: "empty" }, "–");
    if (typeof c === "string") return el("td", {}, rich(c));
    return el("td", { class: c.tone || (c.was != null ? "chg" : "") }, c.was != null ? [el("s", {}, rich(c.was || "–")), " → "] : null, rich(c.text || "–"));
  };
  return el("figure", { class: "fig", "aria-label": F.caption || "表" }, el("div", { class: "g-scroll" },
    el("table", { class: "tb" }, el("thead", {}, el("tr", {}, el("th"), F.columns.map(c => el("th", {}, rich(c))))),
      el("tbody", {}, F.rows.map(r => el("tr", { class: [r.tone || "", r.in === "after" ? "new" : r.in === "before" ? "gone" : ""].join(" ").trim() || null },
        el("th", {}, r.in === "after" ? el("span", { class: "sc-tag" }, "新") : r.in === "before" ? el("span", { class: "sc-tag" }, "消") : null, rich(r.label)),
        r.cells.map(cell)))))),
    F.caption ? el("figcaption", {}, rich(F.caption)) : null);
}
// 手順・時間の流れ（figure.kind = steps）: 上から順に。担い手（lanes）があれば列に分けて、段をその人の列に置く
function stepsFigure(F) {
  const lanes = F.lanes || [], li = new Map(lanes.map((l, i) => [l.id, i]));
  const n = Math.max(1, lanes.length);
  const grid = el("div", { class: "st-grid", style: `grid-template-columns: 2.4em repeat(${n}, minmax(0, 1fr))` });
  if (lanes.length) grid.append(el("div"), ...lanes.map(l => el("div", { class: "st-lane" }, rich(l.text))));
  (F.steps || []).forEach((s, k) => {
    const col = lanes.length ? li.get(s.lane) : 0;
    const cls = ["st-card", s.tone || (s.in === "after" ? "good" : s.in === "before" ? "bad gone" : "")].filter(Boolean).join(" ");
    grid.append(el("div", { class: "st-no" }, String(k + 1)));
    for (let c = 0; c < n; c++) grid.append(c === col
      ? el("div", { class: cls, "data-k": k }, el("div", { class: "st-top" }, s.when ? el("span", { class: "st-when" }, rich(s.when)) : null, s.tag ? el("span", { class: "st-tag" }, rich(s.tag)) : null),
          el("div", { class: "st-text" }, rich(s.text)), s.note ? el("div", { class: "st-note" }, rich(s.note)) : null)
      : el("div", { class: "st-empty" }));
  });
  const applySteps = k => {
    grid.classList.toggle("playing", k >= 0);
    grid.querySelectorAll(".st-card").forEach(c => c.classList.toggle("on", +c.dataset.k === k));
  };
  return el("figure", { class: "fig", "aria-label": F.caption || "手順" }, F.play ? player(F.steps.map(s => ({ text: s.text })), applySteps) : null,
    el("div", { class: "g-scroll" }, grid), F.caption ? el("figcaption", {}, rich(F.caption)) : null);
}
// 自由に書く図（figure.kind = html）: 機械が使ってよいタグと属性を確かめ済み。ページの見た目を壊さないよう、
// 影の DOM（shadow root）に閉じ込めて描く。色の token（--fgColor-default など）は影の中にも届く
function htmlFigure(F) {
  const host = el("div", { class: "hf-host" });
  const root = host.attachShadow({ mode: "open" });
  const tpl = document.createElement("template");
  tpl.innerHTML = F.html;
  tpl.content.querySelectorAll("script, iframe, object, embed, link, meta, base, image, img, a, form").forEach(x => x.remove());
  tpl.content.querySelectorAll("*").forEach(x => [...x.attributes].forEach(a => { if (/^on/i.test(a.name) || (/href$/i.test(a.name) && !a.value.startsWith("#"))) x.removeAttribute(a.name); }));
  root.append(el("style", {}, `:host { display: block; color: var(--fgColor-default); font: 13px/1.5 var(--fontStack-system); }
svg { max-width: 100%; height: auto; overflow: visible; } svg text { fill: currentColor; } .muted { color: var(--fgColor-muted); }`), tpl.content);
  const fig = el("figure", { class: "fig", "aria-label": F.caption || "図" }, host, F.caption ? el("figcaption", {}, rich(F.caption)) : null);
  // 描いた後に、SVG の文字が枠からはみ出していないかだけを見る（AI が座標を書いた図の崩れを、読む人に知らせる）
  requestAnimationFrame(() => {
    let bad = 0;
    root.querySelectorAll("svg").forEach(svg => {
      const vb = svg.viewBox && svg.viewBox.baseVal;
      if (!vb || !vb.width) return;
      svg.querySelectorAll("text").forEach(t => { try { const b = t.getBBox(); if (b.x < vb.x - 2 || b.y < vb.y - 2 || b.x + b.width > vb.x + vb.width + 2 || b.y + b.height > vb.y + vb.height + 2) bad++; } catch (e) { /* 描かれていない */ } });
    });
    if (bad) fig.append(el("p", { class: "note" }, `この図は AI が座標を書いた図で、文字が ${bad} か所で枠からはみ出している。`));
  });
  return fig;
}
const FIGURES = { graph: graphFigure, sequence: sequenceFigure, compare: compareFigure, screen: screenFigure, table: tableFigure, steps: stepsFigure, html: htmlFigure };

