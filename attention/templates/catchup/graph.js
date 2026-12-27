// 箱と線（figure.kind = graph）。前後であるなしが違う（in・was がある）なら、1 つの配置で 2 枚に描き分ける
function graphFigure(F, room) {
  if (!window.dagre) return el("p", { class: "note" }, "図を並べる部品（dagre）が読めなかった。");
  const nodes = F.nodes || [], edges = F.edges || [], groups = F.groups || [];
  const phased = nodes.some(n => n.in || n.was || (n.fields || []).some(f => f.in || f.was)) || edges.some(e => e.in);
  const panels = phased ? ["before", "after"] : [null];
  const nodeCls = (n, ph) => {
    if (n.tone) return n.tone;
    if (phased && n.in === "after") return "new";
    if (phased && n.in === "before") return "gone";
    if (n.was) return ph === "before" ? "bad" : "good";
    return "";
  };
  const edgeCls = (e, ph) => [e.tone || (phased && e.in === "after" ? "good" : phased && e.in === "before" ? "bad" : ""), phased && e.in === "before" ? "gone" : ""].filter(Boolean).join(" ");
  // 箱の id は図ごとにしか一意でない（変更前と変更後の図に同じ id を置ける）ので、コードと変更点の光らせは図の番号.id で引く
  const nkey = n => `${FIGS.indexOf(F)}.${n.id}`;
  const nodeHit = n => (n.points || []).length || (CODE.nodes || {})[nkey(n)];
  const nodeEl = (n, ph) => {
    const cls = nodeCls(n, ph);
    const hit = nodeHit(n);
    return el("div", { class: ["g-node", cls, hit ? "hit" : ""].filter(Boolean).join(" "), "data-id": n.id, "data-nk": nkey(n),
      role: hit ? "button" : null, tabindex: hit ? "0" : null, title: hit ? "クリックすると、この箱の変えたことが横に出る" : null,
      onclick: hit ? ev => openDetail(n, ev) : null, onkeydown: hit ? e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetail(n, e); } } : null },
      cls === "new" ? el("span", { class: "tag" }, "新") : cls === "gone" ? el("span", { class: "tag" }, "消") : null,
      rich(ph === "before" && n.was ? n.was : n.text),
      n.sub ? el("span", { class: "s" }, rich(n.sub)) : null,
      (n.fields || []).filter(f => inPanel(f, ph)).length ? el("span", { class: "flds" }, n.fields.filter(f => inPanel(f, ph)).map(f => {
        const fc = f.tone || (phased && f.in === "after" ? "new" : phased && f.in === "before" ? "gone" : f.was ? (ph === "before" ? "gone" : "new") : "");
        return el("span", { class: fc || null }, el("span", {}, ph === "before" && f.was ? f.was : f.name), f.type ? el("span", { class: "ty" }, f.type) : null);
      })) : null,
      (n.points || []).length ? el("span", { class: "chips" }, n.points.map(p => el("span", { class: "chip" }, String(p)))) : null);
  };
  // 大きさは実物の箱を見えない所に置いて測る（文字の幅を推し量らない）
  const host = el("div", { class: "g-measure" });
  document.body.append(host);
  const measure = e => { host.append(e); const r = { w: Math.ceil(e.offsetWidth) + 1, h: Math.ceil(e.offsetHeight) }; e.remove(); return r; };
  const size = new Map(nodes.map(n => {
    const rs = panels.filter(ph => inPanel(n, ph)).map(ph => measure(nodeEl(n, ph)));
    return [n.id, { w: Math.max(...rs.map(r => r.w)), h: Math.max(...rs.map(r => r.h)) }];
  }));
  // 線も番号（points）かコードを持てば押せる。文字のない線でも、番号の札だけの文字を置いて押せるようにする
  // 線の鍵は図の番号と線の番号（同じ箱の間に平行する線が 2 本あっても、光り方とコードが混ざらない）。コマ送りの "from>to" は data-e に別に持つ
  const ekey = e => `${FIGS.indexOf(F)}.${edges.indexOf(e)}`;
  const edgeHit = e => (e.points || []).length || (CODE.edges || {})[ekey(e)];
  const edgeLabel = (e, cls) => el("span", { class: ["g-elabel", cls, edgeHit(e) ? "hit" : ""].filter(Boolean).join(" "), "data-e": `${e.from}>${e.to}`, "data-ek": ekey(e),
      role: edgeHit(e) ? "button" : null, tabindex: edgeHit(e) ? "0" : null,
      title: edgeHit(e) ? "クリックすると、この線の変えたことが横に出る" : null,
      onclick: edgeHit(e) ? ev => openEdge(e, ev) : null,
      onkeydown: edgeHit(e) ? ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openEdge(e, ev); } } : null },
    e.text ? rich(e.text) : null,
    (e.points || []).length ? el("span", { class: "chips" }, e.points.map(p => el("span", { class: "chip" }, String(p)))) : null);
  const lsize = edges.map(e => e.text || edgeHit(e) ? measure(edgeLabel(e, "")) : { w: 0, h: 0 });
  const glw = new Map(groups.map(gr => [gr.id, measure(el("div", { class: "g-glabel" }, gr.text)).w]));
  host.remove();
  // 囲みは、その枚にある箱だけを包む（dagre の囲みは前後の両方の箱を包むので、片方の枚では空の所まで伸びる）。
  // 幅は囲みの名前の字も包む（字は折り返さないので、狭い囲みでは字が囲みの外へ出た）。ph が null なら両方の枚の箱
  const groupBox = (lg, gr, ph) => {
    const inside = nodes.filter(n => n.group === gr.id && inPanel(n, ph));
    if (!inside.length) return null;
    const xs = inside.flatMap(n => { const p = lg.node(n.id), sz = size.get(n.id); return [p.x - sz.w / 2, p.x + sz.w / 2]; });
    const ys = inside.flatMap(n => { const p = lg.node(n.id), sz = size.get(n.id); return [p.y - sz.h / 2, p.y + sz.h / 2]; });
    const x = Math.min(...xs) - 14, y = Math.min(...ys) - 28;
    return { x, y, w: Math.max(Math.max(...xs) + 14 - x, glw.get(gr.id) + 16), h: Math.max(...ys) + 12 - y };
  };
  // 組んだ形の横の範囲。dagre の幅（0〜width）に、そこからはみ出す囲みを足す（範囲の外は .g-panel が切るので、
  // 描くものは全部この中に入れる）。横の位置は前後の 2 枚で同じに保つので、両方の枚の箱で取る
  const spanX = lg => CALC.extent([0, lg.graph().width, ...groups.flatMap(gr => { const b = groupBox(lg, gr, null); return b ? [b.x - 8, b.x + b.w + 8] : []; })], 0);
  const layout = dir => {
    const g = new dagre.graphlib.Graph({ compound: groups.length > 0, multigraph: true });
    g.setGraph({ rankdir: dir, nodesep: groups.length ? 34 : 22, ranksep: dir === "LR" ? 54 : 44, edgesep: 12, marginx: 8, marginy: 8 });
    for (const gr of groups) g.setNode("grp:" + gr.id, {});
    for (const n of nodes) {
      const s = size.get(n.id);
      g.setNode(n.id, { width: s.w, height: s.h });
      if (n.group) g.setParent(n.id, "grp:" + n.group);
    }
    edges.forEach((e, i) => g.setEdge(e.from, e.to, { width: lsize[i].w, height: lsize[i].h, labelpos: "c" }, "e" + i));
    dagre.layout(g);
    return g;
  };
  // 向きは AI の dir と、もう一方の両方で組む。幅に入らなければ縮める（0.7 倍まで。それより狭いなら横に送る）。
  // 窓より狭い図は 1.35 倍まで広げて幅を埋める（等倍のままだと、広い窓で図が小さく余白ばかりになる）
  // 向き（横・縦）と、前後の 2 枚の並べ方（上下・左右）を全部組んでみて、窓の幅に収まり、描いたときの高さが一番低い形を
  // 選ぶ（AI の dir は同じくらいなら優先する）。縦に細長い図を上下に 2 枚積むと、広い窓で左右が空いて縦に長くなった（2026-10-16）。
  // room は図の枠の中の幅（描く所の実の幅。mountFigures が測って渡し、幅が変わると描き直す）
  // 候補の倍率と幅から出る量は CALC.graphCands、選び方は CALC.pickLayout（文字が等倍以上で読める形を先に取る）
  const first = F.dir || "LR";
  const lays = [first, first === "LR" ? "TB" : "LR"].map(layout);
  const dims = lays.map(lg => { const [x0, x1] = spanX(lg); return { w: x1 - x0, h: lg.graph().height }; });
  const best = CALC.pickLayout(CALC.graphCands(dims, room, phased));
  const g = lays[best.k], zoom = best.zoom, side = best.side;
  const [gx0, gx1] = spanX(g).map(Math.round), gw = gx1 - gx0, gh = Math.ceil(g.graph().height);
  const curve = pts => pts.map((p, i) => {
    if (!i) return `M${p.x},${p.y}`;
    if (i === pts.length - 1) return `L${p.x},${p.y}`;
    const q = pts[i + 1];
    return `Q${p.x},${p.y} ${(p.x + q.x) / 2},${(p.y + q.y) / 2}`;
  }).join(" ");
  // その枚に線を描くか（線と両端の箱がその枚にある）
  const drawn = (e, ph) => inPanel(e, ph) && inPanel(nodes.find(n => n.id === e.from), ph) && inPanel(nodes.find(n => n.id === e.to), ph);
  const panel = ph => {
    // 横の位置は 2 枚で同じに保ち、縦はその枚にあるものの高さに詰める（ない箱の分の空白を残さない）
    // 縦の範囲はその枚に描くもの全部（箱・囲み・線・線の文字）から取る。範囲の外は切る（.g-panel の overflow: clip）。
    // 箱と囲みだけで取ると、範囲の外へ伸びた線と、全体の高さの下の空き（描かない箱の分）が枠を押し広げ、
    // 図の下に数 px の縦のスクロールが出て下の端が切れて見えた（2026-12-08、PR3268 の図）
    const ys = [];
    for (const n of nodes) if (inPanel(n, ph)) { const p = g.node(n.id), sz = size.get(n.id); ys.push(p.y - sz.h / 2, p.y + sz.h / 2); }
    for (const gr of groups) { const b = groupBox(g, gr, ph); if (b) ys.push(b.y, b.y + b.h); }
    edges.forEach((e, i) => {
      if (!drawn(e, ph)) return;
      const ge = g.edge(e.from, e.to, "e" + i);
      ys.push(...ge.points.map(p => p.y));
      if (lsize[i].h) ys.push(ge.y - lsize[i].h / 2, ge.y + lsize[i].h / 2);
    });
    const [top, bottom] = CALC.extent(ys, 8).map(Math.round);
    // 倍率は、等倍で組んだ枚を見た目だけ拡げ縮めする（transform）。外の g-fit が拡げ縮めした後の大きさを場所に取る。
    // CSS の zoom で拡げ縮めすると、字の幅が倍率どおりに伸びず、等倍で測って 1 行に入った箱の字が 2 行に折れて、箱が
    // 測った高さより 18px 高くなり、枚の下からはみ出した（2026-12-08、PR3268 の図の「Actions の実行の記録」）
    const panelH = bottom - top;
    const box = el("div", { class: "g-panel", style: `width:${gw}px;height:${panelH}px${zoom !== 1 ? `;transform:scale(${zoom.toFixed(3)})` : ""}` });
    const inner = el("div", { style: `position:absolute;left:${-gx0}px;top:${-top}px;width:${gx1}px;height:${gh}px` });
    box.append(inner);
    const svg = el("svg:svg", { class: "g-svg", width: gx1, height: gh, viewBox: `0 0 ${gx1} ${gh}`, "aria-hidden": "true" });
    const mk = (id, color) => el("svg:marker", { id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
      el("svg:path", { d: "M0,0 L10,5 L0,10 z", style: `fill:${color}` }));
    const uid = "g" + Math.random().toString(36).slice(2, 8);
    svg.append(el("svg:defs", {}, mk(uid + "-", "var(--fgColor-muted)"), mk(uid + "-good", "var(--fgColor-success)"), mk(uid + "-bad", "var(--fgColor-danger)")));
    inner.append(svg);
    for (const gr of groups) {
      const b = groupBox(g, gr, ph);
      if (!b) continue;
      svg.append(el("svg:rect", { class: "g-group", x: b.x, y: b.y, width: b.w, height: b.h, rx: 8 }));
      inner.append(el("div", { class: "g-glabel", style: `left:${b.x + 8}px;top:${b.y + 4}px` }, gr.text));
    }
    edges.forEach((e, i) => {
      if (!drawn(e, ph)) return;
      const ge = g.edge(e.from, e.to, "e" + i), cls = edgeCls(e, ph);
      svg.append(el("svg:path", { class: ["g-edge", cls, e.dashed ? "dashed" : ""].filter(Boolean).join(" "), d: curve(ge.points), "marker-end": `url(#${uid}-${cls.split(" ")[0]})`, "data-e": `${e.from}>${e.to}`, "data-ek": ekey(e) }));
      if (e.text || edgeHit(e)) { const lb = edgeLabel(e, cls); lb.style.cssText = `left:${ge.x}px;top:${ge.y}px`; inner.append(lb); }
    });
    for (const n of nodes) {
      if (!inPanel(n, ph)) continue;
      const p = g.node(n.id), s = size.get(n.id), e = nodeEl(n, ph);
      e.style.cssText = `left:${p.x - s.w / 2}px;top:${p.y - s.h / 2}px;width:${s.w}px;min-height:${s.h}px`;
      inner.append(e);
    }
    return el("div", { class: "g-fit", style: `width:${Math.ceil(gw * zoom)}px;height:${Math.ceil(panelH * zoom)}px` }, box);
  };
  const scroll = el("div", { class: "g-scroll" }, side
    ? el("div", { class: "g-side" }, panels.map(ph => el("div", { class: "g-col" }, el("div", { class: "ph" }, ph === "before" ? "変更前" : "変更後"), panel(ph))))
    : panels.map(ph => ph
      ? el("div", { class: "g-row" }, el("div", { class: "ph" }, ph === "before" ? "変更前" : "変更後"), panel(ph))
      : panel(null)));
  const legend = [phased && nodes.some(n => n.in === "after" || n.was) ? [el("span", {}, el("i", { class: "lg-new" }), "この PR で増える・変わった後")] : null,
    phased && nodes.some(n => n.in === "before" || n.was) ? [el("span", {}, el("i", { class: "lg-gone" }), "この PR でなくなる・変わる前")] : null,
    nodes.some(nodeHit) || edges.some(edgeHit)
      ? el("span", {}, el("i", { class: "lg-hit" }), edges.some(edgeHit) ? "数字の付いた箱と線の文字はクリックできる（変えたことが横に出る）" : "数字の付いた箱はクリックできる（変えたことが横に出る）") : null].filter(Boolean);
  // 押した箱や線のすぐ横に札を出す（ページを動かさず、コードの窓も勝手に開かない。凡例の項へ飛ばしたり、
  // 窓をいきなり開いたりすると、読んでいた所を見失って「ストレスが大きい」と言われた。2026-10-16）
  function openEdge(e, ev) {
    showPop(ev.currentTarget, e.text || `${e.from} → ${e.to}`, e.points || [], (CODE.edges || {})[ekey(e)] || [], "流れるデータの形を見る");
  }
  function openDetail(n, ev) {
    showPop(ev.currentTarget, n.text, n.points || [], (CODE.nodes || {})[nkey(n)] || [], "この箱のコードを見る");
  }
  // コマ送り: 光らせる箱と線は、変更前と変更後の 2 枚で同時に光る（同じ流れを前後で並べて動かす）。線の上を点が流れる
  const applyGraph = k => {
    const f = k < 0 ? null : F.play[k];
    scroll.classList.toggle("playing", !!f);
    scroll.querySelectorAll(".g-node").forEach(x => x.classList.toggle("on", !!f && (f.nodes || []).includes(x.dataset.id)));
    scroll.querySelectorAll("[data-e]").forEach(x => x.classList.toggle("on", !!f && (f.edges || []).includes(x.dataset.e)));
    scroll.querySelectorAll(".g-run").forEach(x => x.remove());
    // 点はコマごとに 1 回、線の端から端まで、ゆっくり始まってゆっくり止まる速さで運ぶ
    if (f && !REDUCED) scroll.querySelectorAll("path.g-edge.on").forEach(p => {
      const mv = el("svg:animateMotion", { dur: "1.6s", begin: "indefinite", fill: "freeze", calcMode: "spline", keyPoints: "0;1", keyTimes: "0;1",
        keySplines: "0.45 0 0.25 1", path: p.getAttribute("d") });
      p.parentNode.append(el("svg:circle", { class: "g-run", r: 5.5 }, mv));
      try { mv.beginElement(); } catch (e) { /* SMIL がない窓では点を出さない */ }
    });
  };
  return [el("figure", { class: "fig", "aria-label": F.caption || "図" }, F.play ? player(F.play, applyGraph) : null, scroll,
    legend.length ? el("div", { class: "g-legend" }, legend) : null, F.caption ? el("figcaption", {}, rich(F.caption)) : null)];
}

