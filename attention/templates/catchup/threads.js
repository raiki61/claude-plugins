// 指摘（GitHub のレビューのスレッドの形）と CI（落ちたチェックごとに、失敗した step のログの末尾）。

/** @param {PageThread} th */
function threadStatus(th) {
  if (th.changed === false) return el("span", { class: "label" }, "前回から変わっていない");
  return th.changed ? el("span", { class: "label severe-outline" }, "前回から変更あり") : null;
}
/** @param {PageThread} th */
function threadHead(th) {
  // 削除された行への指摘（diffSide が LEFT）は、行番号が base の版のもの。端末の thread_where と同じ言葉を添える
  const where = [pathEl(th.path, th.line), th.left && th.line ? "（削除された側。base の版の行）" : null];
  const turn = CALC.threadTurnLabel(th);
  return el("div", { class: "thread-head" }, th.href ? el("a", { href: th.href, class: "path-link" }, where) : el("span", { class: "path-link" }, where),
    el("span", { class: "right" }, th.outdated ? el("span", { class: "label" }, "行がずれている") : null, threadStatus(th),
      el("span", { class: turn.severe ? "label severe" : "label" }, turn.text)));
}
// 指摘の行の前後のコード。指摘の行の印は、削除された側への指摘なら base の版の番号（.line-num1）で、ほかは head の版の番号（.line-num2）で探す
/** @param {PageThread} th */
function threadExcerpt(th) {
  if (!th.excerpt) return null;
  const box = drawDiff(el("div", { class: "excerpt" }), th.excerpt), numCls = th.left ? ".line-num1" : ".line-num2";
  box.querySelectorAll("tr").forEach(tr => { const n = tr.querySelector(numCls); if (n && +n.textContent.trim() === th.line) tr.classList.add("is-commented"); });
  return box;
}
/** @param {string} face @param {string} who @param {string} when @param {Kid} text */
const comment = (face, who, when, text) => el("div", { class: "comment" }, avatar(face),
  el("div", {}, el("div", { class: "c-head" }, el("b", {}, who), ` · ${when}`), text));
// 発言は GitHub と同じく古い順。私が先か後かは CALC.threadOrder
/** @param {PageThread} th */
function threadComments(th) {
  const mine = th.mine && th.mine.quote ? comment("自分", "自分", `${th.mine.when}（冒頭だけ）`, body(th.mine.quote, "c-body clamp")) : null;
  const theirs = th.quote ? comment(th.who || "?", th.who, th.when, body(th.quote)) : null;
  return CALC.threadOrder(th) === "mine-first" ? [mine, theirs] : [theirs, mine];
}
// 指摘の後にその file が変わっていれば、その差分へのリンク
/** @param {PageThread} th */
function changeAfter(th) {
  const f = th.changed && sinceView ? sinceView.files.find(x => x.path === th.path) : null;
  return sinceView && f ? el("div", { class: "after" }, el("div", { class: "after-head" }, icon("dot"),
    el("span", {}, "このあと ", el("b", {}, rich(sinceView.label)), " でこの file が変わった"), plusMinus(f.add, f.del), jump(f, "差分を読む ↓"))) : null;
}
/** @param {PageThread} th @param {number} i */
const thread = (th, i) => el("article", { class: "thread", id: "thread-" + (i + 1) }, threadHead(th), threadExcerpt(th), threadComments(th), changeAfter(th),
  th.href ? el("div", { class: "thread-foot" }, el("a", { class: "btn", href: th.href }, "GitHub で開いて返信")) : null);
function threadsSection() {
  if (!threads.length) return null;
  const mine = threads.filter(t => t.my_turn).length;
  return section("threads", "指摘", `${threads.length} 件${mine ? ` · うち ${mine} 件が自分の返すターン` : ""}`, threads.map(thread));
}

/** @param {string} line */
const isError = line => line.includes("##[error]");
/** @param {CiFailure} c */
function ciBox(c) {
  const lines = c.log || [], err = lines.findLast(isError);
  return el("article", { class: "thread" },
    el("div", { class: "thread-head" }, el("b", {}, c.name),
      el("span", { class: "right" }, c.url ? el("a", { class: "btn", href: c.url }, "ログを開く") : null)),
    err ? el("div", { class: "ci-err" }, err.replace(/^.*##\[error\]/, "")) : null,
    lines.length ? el("pre", { class: "log" }, lines.map(l => [el("span", { class: isError(l) ? "err" : null }, l), "\n"]))
      : el("div", { class: "ci-err muted" }, c.note || "ログを取れなかった。"));
}
const ciSection = () => ci.length ? section("ci", "CI", `${ci.length} 件が赤`, ci.map(ciBox)) : null;
