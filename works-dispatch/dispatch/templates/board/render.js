// ---- 描き直し ----
// 描き直すとフォーカスの在ったボタンや畳みの見出しは消えるので、同じ印の、見えている物へ戻す
const FOCUS_ATTRS = ["data-tab", "data-more", "data-text", "data-copy"];
/** @returns {FocusMark | null} */
function focusMark() {
  const a = document.activeElement;
  if (!a || !a.getAttribute) return null;
  if (a.tagName === "SUMMARY" && a.parentElement) {
    const k = a.parentElement.getAttribute("data-key");
    return k === null ? null : {attr: "data-key", value: k, summary: true};
  }
  const attr = FOCUS_ATTRS.find(name => a.getAttribute(name) !== null);
  return attr ? {attr, value: a.getAttribute(attr)} : null;
}
/** @param {FocusMark | null} m */
function focusBack(m) {
  if (!m) return;
  const el = [.../** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(`[${m.attr}]`))].find(b => b.getAttribute(m.attr) === m.value && b.offsetParent !== null);
  const t = el && (m.summary ? el.querySelector("summary") : el);
  if (t && t.focus) t.focus({preventScroll: true});
}

/** @param {Page} d */
function render(d) {
  if (inboxVisible()) enterInbox();   // お知らせの表示を見ている間に出したお知らせを、離れたときに既読・済みにする
  const y = window.scrollY;
  const mark = focusMark();
  const turn = turnItems(d.turn || {});
  const done = d.done || {total: 0};
  if (ui.view === null) ui.view = turn.count > 0 ? "turn" : "goals";
  $("main").innerHTML = mainHtml(d, turn, done);
  drawNav(inboxItems(d).filter(x => !isSeen(x)), turn.count, done.total);   // main の後に描く（同じ字の見出しより前に出さない）
  drawFilters();
  drawFoot(d.inboxes || []);
  drawLive();
  window.scrollTo(0, y);
  focusBack(mark);
}
/** @param {InboxRef[]} inboxes */
function drawFoot(inboxes) {
  $("foot").textContent = inboxes.length ? "読み込んでいる会社: " + inboxes.map(i => i.company || i.path).join("・") : "";
}
/** @param {Page} d @param {TurnItems} turn @param {Done} done */
function mainHtml(d, turn, done) {   // 5 つの表示を全部描き、どれを見せるかは body の属性と CSS が決める（drawFilters）
  return (d.notes || []).map(n => `<p class="note">${esc(n)}</p>`).join("")
    + turnView(turn) + goalsView(d) + areasView(d) + doneView(done) + inboxView(d, turn.count);
}
// 上の帯の切り替え。「お知らせ」の数は未読の数で、未読に回答待ちが在れば「要対応」と同じ紫、完了だけなら色の無い地にする（手の要る物と
// 読むだけの物を、上の帯から見分ける）。数の無い表示（目標・領域）は名前だけを出す
/** @param {InboxItem[]} unread @param {number} turnCount @param {number} doneTotal */
function drawNav(unread, turnCount, doneTotal) {
  /** @type {Record<ViewId, number | null>} */
  const counts = {inbox: unread.length, turn: turnCount, goals: null, areas: null, done: doneTotal};
  /** @type {Partial<Record<ViewId, string>>} */
  const marks = {inbox: unread.some(x => x.kind === "input_required") ? "hot" : unread.length ? "fresh" : "", turn: turnCount > 0 ? "hot" : ""};
  $("nav").innerHTML = VIEWS.map(([v, w]) => `<button data-tab="${v}" aria-pressed="${ui.view === v}"${marks[v] ? ` class="${marks[v]}"` : ""}`
    + `${VIEW_TIPS[v] ? ` title="${esc(VIEW_TIPS[v])}"` : ""}>`
    + `${w}${counts[v] === null ? "" : `<span class="n">${esc(counts[v])}</span>`}</button>`).join("");
}
function drawFilters() {   // 選んだ表示と絞り込みを body の属性に置き、CSS で出し分ける
  document.body.dataset.view = ui.view || "";   // 最初の JSON が来るまでは、どの表示も出さない
  document.body.dataset.owner = ui.owner;
  for (const b of document.querySelectorAll("[data-owner-filter]")) b.setAttribute("aria-pressed", String(b.getAttribute("data-owner-filter") === ui.owner));
}
/** @param {ViewId} view */
function choose(view) {   // 上の帯の切り替え: 表示を替え、覚え、ページの頭へ戻す
  if (ui.view === "inbox" && view !== "inbox") leaveInbox();
  ui.view = view;
  store(VIEW_KEY, view);
  if (last) render(last); else drawFilters();
  window.scrollTo(0, 0);
}
