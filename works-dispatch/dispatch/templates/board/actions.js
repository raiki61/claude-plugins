// ---- 操作（クリック・キー・開け閉じの受け口）。画面の中だけを変える。ログに書くのは、答えの小窓から呼ぶ sendAnswer（answer）だけ ----
document.addEventListener("toggle", e => {
  const k = e.target && e.target.dataset && e.target.dataset.key;
  if (k) ui.open.set(k, e.target.open);
}, true);
function showMore(name) {
  ui.shown[name] = (ui.shown[name] ?? LIST_FIRST) + (STEP[name] ?? LIST_STEP);
  redraw();
}
function filterOwner(owner) {
  ui.owner = owner;
  store(OWNER_KEY, owner);
  drawFilters();
}
function pickNotice(v) {
  if (!NOTICES.includes(v)) return;
  store(NOTICE_KEY, v);
  setNotice(v);
}
function pickTextView(v) {
  if (!TEXT_VIEWS.includes(v)) return;
  store(TEXT_VIEW_KEY, v);
  setTextView(v);
}
function askPermission() {
  if ("Notification" in window) Notification.requestPermission().then(showPermissionButton);
}
// 押した所 → すること（押した要素と出来事を渡す）。上から見て、最初に当たった 1 つだけを行う。
// 番号とコピーのボタンは summary の中にも在る。押したときに木を開け閉じしないよう preventDefault する
const CLICKS = [
  ["[data-answer]", (b, e) => { e.preventDefault(); openAnswer(b.getAttribute("data-ask"), b.getAttribute("data-answer")); }],
  ["#answer-send", () => sendAnswer(true)],
  ["#answer-settle", () => sendAnswer(false)],
  ["#answer-cancel", () => $("answer").close()],
  ["[data-text]", (b, e) => { e.preventDefault(); openText(b.getAttribute("data-text")); }],
  ["[data-copy]", (b, e) => { e.preventDefault(); copyId(b.getAttribute("data-copy")); }],
  ["[data-more]", b => showMore(b.getAttribute("data-more"))],
  ["[data-tab]", b => choose(b.getAttribute("data-tab"))],
  ["[data-owner-filter]", b => filterOwner(b.getAttribute("data-owner-filter"))],
  ["[data-notice]", b => pickNotice(b.getAttribute("data-notice"))],
  ["#banner-close", () => { bannerCount = 0; drawBanner(); }],
  ["[data-open-inbox]", () => choose("inbox")],
  ["#inbox-clear", () => clearInbox()],
  ["button[data-text-view]", b => pickTextView(b.getAttribute("data-text-view"))],
  ["#panel-close, #scrim", () => closePanel()],
  ["[data-ptab]", b => { if (PTABS.includes(b.getAttribute("data-ptab"))) setPtab(b.getAttribute("data-ptab"), false); }],
  ["#panel-copy", () => { if (panelId) copyId(panelId); }],
  ["#ask-permission", () => askPermission()],
];
document.addEventListener("click", e => {
  const t = e.target;
  if (!t || !t.closest) return;
  for (const [where, act] of CLICKS) {
    const hit = t.closest(where);
    if (hit) { act(hit, e); return; }
  }
});
window.addEventListener("storage", e => {   // ほかのタブで通知のオン・オフかお知らせの印を替えたら、このタブもそろえる
  if (e.key === NOTICE_KEY) setNotice(stored(NOTICE_KEY, NOTICES) || "on");
  const marks = e.key === INBOX_KEY ? parseInbox(e.newValue) : null;
  if (marks) followInbox(marks);
});
// お知らせの表示を見て離れたとき（タブを隠す・閉じる）に印を進め、戻ったら描き直す（既読を区切りの下へ寄せ、済みを消す）
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") leaveInbox();
  else redraw();
});
window.addEventListener("pagehide", leaveInbox);
function answerKey(e) {   // 小窓は showModal で開くので、Esc で閉じるのと Tab を中に留めるのはブラウザーに任せる
  if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey) || !e.target || e.target.id !== "answer-text") return;
  e.preventDefault();
  sendAnswer(true);
}
function panelKey(e) {
  if (e.key === "Tab") trapFocus(e);
  else if (e.target && e.target.closest && e.target.closest("#panel-tabs")) tabKey(e);
}
document.addEventListener("keydown", e => {
  if ($("answer").open) answerKey(e);
  else if (e.key === "Escape") closePanel();
  else if (panelId !== null) panelKey(e);
});
