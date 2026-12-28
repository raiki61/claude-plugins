// ---- 知らせ（回答待ちと完了に新しく入ったタスクを 1 度だけ） ----
// 通知がオフの間も、知らせる物は知らせた物として覚える。オンに戻したときに、オフの間に変わった物をまとめて出さない
// （変わった物は「要対応」の件数とその表示で見える。docs/board.md の「知らせ」）
/** @type {Set<string>} */
const notified = (() => {
  const keys = parsed(saved(NOTIFIED_KEY));
  return new Set(Array.isArray(keys) ? keys : []);
})();
let primed = false;
let bannerCount = 0;    // 上の帯の「新しいお知らせ」の件数（ブラウザーの通知が許されていないときだけ数える。中身は「お知らせ」の表示に貯まる）
let bannerLast = "";    // その一番新しい物の字

function saveNotified() {
  store(NOTIFIED_KEY, JSON.stringify([...notified].slice(-NOTIFIED_MAX)));
}
/** @param {AskEntry[]} entries @param {AskEntry[]} out */
function walkAsks(entries, out) {
  for (const a of entries || []) { out.push(a); walkAsks(a.children, out); }
}
/** @param {GoalEntry[]} goals @param {AskEntry[]} out */
function walkGoals(goals, out) {
  for (const g of goals || []) { walkAsks(g.asks, out); walkGoals(g.children, out); }
}
/** @param {Page} d */
function allAsks(d) {
  /** @type {AskEntry[]} */
  const out = [];
  walkAsks((d.turn || {}).asks, out);
  walkGoals(d.goals, out);
  walkGoals((d.tracking || {}).goals, out);
  for (const x of d.areas || []) walkAsks(x.asks, out);
  walkAsks(d.unsorted, out);
  walkAsks(((d.done || {}).items || []).filter(x => x.type === "ask"), out);
  return out;
}
/** @param {string | null} id */
const askOf = id => (last ? allAsks(last).find(x => x.id === id) : null);   // 最後に受けたデータの、タスク番号 id のタスク
/** @param {AskEntry} a */
function announce(a) {
  const title = a.state === "input_required" ? "タスクが回答待ちになりました" : "タスクが完了しました";
  const body = taskLine(a);
  if ("Notification" in window && Notification.permission === "granted") {
    new Notification(title, {body, tag: a.key});
    return;
  }
  if (visit !== null) return;   // お知らせの表示を見ている間は、そこに出るので帯は出さない
  bannerCount++;
  bannerLast = `${title}: ${body}`;
  drawBanner();
}
function drawBanner() {   // 1 行だけ（件数と一番新しい物）。並べると作業の多い日に帯が伸びるので、中身は「お知らせ」の表示で見る
  $("banner").innerHTML = bannerCount
    ? `<button id="banner-close">閉じる</button><b>新しいお知らせ ${esc(bannerCount)} 件</b>`
      + `<button data-open-inbox>お知らせを開く</button><div>${esc(bannerLast)}</div>`
    : "";
}
// 知らせるタスクか。回答待ちは、自分が回答待ちのタスクだけ（下から繰り上げた回答待ちは、そのサブタスクの方で知らせる）。完了は木の全部が
// 終わったとき
/** @param {AskEntry} a */
const worthTelling = a => a.key && ((a.state === "input_required" && a.own === "input_required") || a.state === "completed");
/** @param {Page} d */
function notify(d) {
  const hits = allAsks(d).filter(worthTelling);
  if (!primed) {   // 最初に受けた JSON で既にその状態の物は知らせず、知っている物として覚える
    primed = true;
    hits.forEach(a => notified.add(a.key));
    saveNotified();
    return;
  }
  if (hits.every(a => notified.has(a.key))) return;
  for (const a of hits) {
    if (notified.has(a.key)) continue;   // 前に知らせた物。同じタスクが 2 つの表示に出ても 1 度
    notified.add(a.key);
    if (ui.notice === "on") announce(a);
  }
  saveNotified();
}
function showPermissionButton() {   // 通知がオンで、ブラウザーにまだ許しを聞いていないときだけ出す
  $("ask-permission").hidden = !(ui.notice === "on" && "Notification" in window && Notification.permission === "default");
}
function drawNotice() {
  for (const b of document.querySelectorAll("[data-notice]")) b.setAttribute("aria-pressed", String(b.getAttribute("data-notice") === ui.notice));
  showPermissionButton();
}
/** @param {NoticeMode} v */
function setNotice(v) {   // 通知のオン・オフ。オフにしたら、出ているお知らせの帯も消す
  ui.notice = v;
  if (v === "off") { bannerCount = 0; drawBanner(); }
  drawNotice();
}
