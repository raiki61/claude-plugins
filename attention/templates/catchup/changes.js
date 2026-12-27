// ── 差分の描き方（diff2html + highlight.js） ──
const D2H = { outputFormat: "line-by-line", drawFileList: false, matching: "none", diffStyle: "word", matchWordsThreshold: 0.25,
  maxLineSizeInBlockForComparison: 4000, highlight: true, fileContentToggle: false, fileListToggle: false,
  synchronisedScroll: false, stickyFileHeaders: false, smartSelection: false, colorScheme: "light", renderNothingWhenEmpty: false };
function drawDiff(target, text) {
  const ui = new Diff2HtmlUI(target, text, D2H, hljs);
  ui.draw();
  ui.highlightCode();
  // 行の中の差は、似た行どうしのときだけ残す。行の半分より多くに印が付くなら、別の行どうしを並べただけなので外す
  target.querySelectorAll(".d2h-code-line-ctn").forEach(c => {
    const marks = c.querySelectorAll("ins, del");
    if (!marks.length) return;
    const total = c.textContent.replace(/\s+/g, "").length;
    const marked = [...marks].reduce((n, m) => n + m.textContent.replace(/\s+/g, "").length, 0);
    if (total && marked / total > 0.5) marks.forEach(m => m.replaceWith(...m.childNodes));
  });
  target.querySelectorAll(".d2h-file-wrapper").forEach(w => { if (/\.(md|markdown|txt|rst)$/i.test(fileName(w))) w.classList.add("md-wrap"); });
  return target;
}
const fileName = w => (w.querySelector(".d2h-file-name") || {}).textContent || "";
const byPath = new Map(views.flatMap(v => v.files).map(f => [f.path, f]));

// ── 5 分: 指摘（GitHub のレビューのスレッドの形） ──
function thread(th, i) {
  const box = el("article", { class: "thread", id: "thread-" + (i + 1) });
  const status = th.changed === false ? el("span", { class: "label" }, "前回から変わっていない")
    : th.changed ? el("span", { class: "label severe-outline" }, "前回から変更あり") : null;
  // 削除された行への指摘（diffSide が LEFT）は、行番号が base の版のもの。端末の thread_where と同じ言葉を添える
  const where = [pathEl(th.path, th.line), th.left && th.line ? "（削除された側。base の版の行）" : null].filter(Boolean);
  box.append(el("div", { class: "thread-head" }, th.href ? el("a", { href: th.href, class: "path-link" }, where) : el("span", { class: "path-link" }, where),
    el("span", { class: "right" }, th.outdated ? el("span", { class: "label" }, "行がずれている") : null, status,
      (turn => el("span", { class: turn.severe ? "label severe" : "label" }, turn.text))(CALC.threadTurnLabel(th)))));
  if (th.excerpt) {
    const ex = drawDiff(el("div", { class: "excerpt" }), th.excerpt);
    // 指摘の行の印は、削除された側への指摘なら base の版の番号（.line-num1）で、ほかは head の版の番号（.line-num2）で探す
    const numCls = th.left ? ".line-num1" : ".line-num2";
    ex.querySelectorAll("tr").forEach(tr => { const n = tr.querySelector(numCls); if (n && +n.textContent.trim() === th.line) tr.classList.add("is-commented"); });
    box.append(ex);
  }
  // 発言は GitHub と同じく古い順。私が先か後かは CALC.threadOrder
  const mineEl = th.mine && th.mine.quote ? el("div", { class: "comment" }, avatar("自分"),
    el("div", {}, el("div", { class: "c-head" }, el("b", {}, "自分"), ` · ${th.mine.when}（冒頭だけ）`), body(th.mine.quote, "c-body clamp"))) : null;
  const theirEl = th.quote ? el("div", { class: "comment" }, avatar(th.who || "?"),
    el("div", {}, el("div", { class: "c-head" }, el("b", {}, th.who), ` · ${th.when}`), body(th.quote))) : null;
  box.append(...(CALC.threadOrder(th) === "mine-first" ? [mineEl, theirEl] : [theirEl, mineEl]).filter(Boolean));
  const f = th.changed && sinceView ? sinceView.files.find(x => x.path === th.path) : null;
  if (f) box.append(el("div", { class: "after" },
    el("div", { class: "after-head" }, icon("dot"), el("span", {}, "このあと ", el("b", {}, rich(sinceView.label)), " でこの file が変わった"),
      el("span", { class: "add" }, `+${f.add}`), el("span", { class: "del" }, `−${f.del}`), jump(f, "差分を読む ↓"))));
  if (th.href) box.append(el("div", { class: "thread-foot" }, el("a", { class: "btn", href: th.href }, "GitHub で開いて返信")));
  return box;
}
if ((M.threads || []).length) {
  const mineN = M.threads.filter(t => t.my_turn).length;
  app.append(section("threads", "指摘", `${M.threads.length} 件${mineN ? ` · うち ${mineN} 件が自分の返すターン` : ""}`, M.threads.map(thread)));
}

// ── 5 分: CI（落ちたチェックごとに、失敗した step のログの末尾） ──
function ciBox(c) {
  const lines = c.log || [];
  const err = [...lines].reverse().find(l => l.includes("##[error]"));
  return el("article", { class: "thread" },
    el("div", { class: "thread-head" }, el("b", {}, c.name),
      el("span", { class: "right" }, c.url ? el("a", { class: "btn", href: c.url }, "ログを開く") : null)),
    err ? el("div", { class: "ci-err" }, err.replace(/^.*##\[error\]/, "")) : null,
    lines.length ? el("pre", { class: "log" }, lines.map(l => [el("span", { class: l.includes("##[error]") ? "err" : null }, l), "\n"]))
      : el("div", { class: "ci-err muted" }, c.note || "ログを取れなかった。"));
}
if ((M.ci || []).length) app.append(section("ci", "CI", `${M.ci.length} 件が赤`, M.ci.map(ciBox)));

// ── 5 分: 変更（前回から / 全体 などの見え方を切り替える） ──
if (views.length) {
  const holder = el("div", { class: "files" });
  const noteEl = el("p", { class: "note" });
  const draw = v => {
    holder.replaceChildren();
    noteEl.replaceChildren(...[v.note || null, v.url ? [v.note ? " " : null, el("a", { href: v.url }, "GitHub で開く")] : null].flat().filter(Boolean));
    if (!v.text) return;
    drawDiff(holder, v.text);
    // file の箱と v.files は、数が合えば順で組む（組み方は CALC.pairFiles）
    const wrappers = [...holder.querySelectorAll(".d2h-file-wrapper")];
    const paired = CALC.pairFiles(wrappers.map(fileName), v.files);
    wrappers.forEach((w, i) => {
      const f = paired[i] || byPath.get(fileName(w));
      const head = w.querySelector(".d2h-file-header");
      if (f) w.id = "file-" + f.anchor;
      head.prepend(el("span", { class: "chev", "aria-hidden": "true" }, "▾"));
      head.setAttribute("role", "button"); head.setAttribute("tabindex", "0"); head.setAttribute("aria-expanded", "true");
      const toggle = () => { w.classList.toggle("collapsed"); head.setAttribute("aria-expanded", String(!w.classList.contains("collapsed"))); };
      head.addEventListener("click", e => { if (!e.target.closest("a")) toggle(); });
      head.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      if (f) head.append(el("span", { class: "fh-extra" }, el("span", { class: "add" }, `+${f.add}`), el("span", { class: "del" }, `−${f.del}`),
        M.kind === "pr" && H.url ? el("a", { href: `${H.url}/files#${f.anchor}`, title: "GitHub の Files changed でこの file を開く" }, "GitHub") : null));
      // 全体では、前回から変わっていない file を畳んで見出しだけにする
      if (v.id === "all" && sinceView && f && !sinceView.files.some(x => x.path === f.path)) toggle();
    });
  };
  const buttons = views.map(v => el("button", { type: "button", "aria-pressed": "false", onclick: () => select(v) }, v.name));
  let current = null;
  const select = v => { if (v === current) return; current = v; buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(views[i] === v))); draw(v); };
  window.__selectView = id => { const v = views.find(x => x.id === id); if (v) select(v); };
  const sec = section("changes", "変更", M.scale || null, noteEl, holder);
  if (views.length > 1) sec.querySelector(".sec-head").append(el("div", { class: "seg tools", role: "group", "aria-label": "差分の範囲" }, buttons));
  app.append(sec);
  select(views[0]);
}

// ── ローカル（機械の行のまま） ──
if (M.local) app.append(section("local", "ローカル", null, el("pre", { class: "log plain" }, M.local)));

// ── 末尾: 見ていないもの ──
const unseen = [...new Set([...(A.unseen || []), ...(M.unseen || [])])];
if (unseen.length) app.append(el("details", { class: "foot" }, el("summary", {}, `この報告が見ていないもの（${unseen.length} 件）`), el("ul", {}, unseen.map(s => el("li", {}, rich(s))))));
