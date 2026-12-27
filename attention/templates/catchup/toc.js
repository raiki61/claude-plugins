// 目次: 左に置き、セクションと件数を並べる。押すとそのセクションへ飛び、読んでいるセクションが光る（7 万 px を超えるページで迷わない）。
// 窓が狭い時も左の端に「目次を開く」を出す（上の fitToc）
{
  const secs = [...app.querySelectorAll("section.sec")];
  const subOf = { about: [["points", "変えたこと"], ["explain", "説明"]], now: [["since", "前回から"]] };
  const items = secs.flatMap(sec => {
    const h = sec.querySelector(".sec-head h2"), sub = sec.querySelector(".sec-head .sub");
    const head = el("li", { "data-for": sec.id }, el("a", { href: `#${sec.id}` }, h ? h.textContent : sec.id,
      sub && /\d/.test(sub.textContent) && sub.textContent.length <= 16 ? el("span", { class: "toc-n" }, sub.textContent) : null));
    const kids = (subOf[sec.id] || []).filter(([id]) => document.getElementById(id))
      .map(([id, t]) => el("li", { class: "toc-sub", "data-for": id }, el("a", { href: `#${id}` }, t)));
    return [head, ...kids];
  });
  // 折りたたむ・開くのボタン。広い時に押した形は localStorage に残す（上の TOC_KEY）。開閉の途中では図を組み直さない
  // （図は描いた時の幅のまま。狭くなった分は図の枠の中で横にスクロールし、ページを開き直すと新しい幅で組む）
  const shut = () => document.body.classList.contains("toc-shut");
  const setShut = v => { document.body.classList.toggle("toc-shut", v); paintBtn(); };
  const tocBtn = el("button", { type: "button", class: "toc-btn", "aria-controls": "toc-list", onclick: () => {
    setShut(!shut());
    const keep = CALC.tocKeep(tocWide, shut());
    if (keep) tocSave(keep);
  } });
  const paintBtn = () => {
    const b = CALC.tocButton(tocWide, shut());
    tocBtn.textContent = b.text;
    tocBtn.title = b.title;
    tocBtn.setAttribute("aria-expanded", b.expanded);
  };
  paintBtn();
  // 狭い時に本文に重ねて出した目次は、項目を押した時・目次の外を押した時・Esc で閉じる（重ねたままだと飛んだ先の本文を隠す）
  const toc = el("nav", { class: "toc", "aria-label": "目次", onclick: e => { if (!tocWide && e.target.closest("a")) setShut(true); } },
    el("div", { class: "toc-top" }, el("div", { class: "toc-h" }, H.number ? `#${H.number}` : "目次"), tocBtn), el("ol", { id: "toc-list" }, items));
  document.body.append(toc);
  document.addEventListener("click", e => { if (!tocWide && !shut() && !toc.contains(e.target)) setShut(true); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !tocWide && !shut()) setShut(true); });
  // 開いた後に窓の幅を変えても、目次とボタンの形を追従させる
  window.addEventListener("resize", () => { if (fitToc()) paintBtn(); });
  if ("IntersectionObserver" in window) {
    const marks = new Map(items.map(li => [li.dataset.for, li]));
    const io = new IntersectionObserver(es => {
      for (const e of es) if (e.isIntersecting) {
        items.forEach(li => li.classList.remove("cur"));
        const li = marks.get(e.target.id);
        if (li) li.classList.add("cur");
      }
    }, { rootMargin: "-10% 0px -80% 0px" });
    for (const id of marks.keys()) { const t = document.getElementById(id); if (t) io.observe(t); }
  }
}
