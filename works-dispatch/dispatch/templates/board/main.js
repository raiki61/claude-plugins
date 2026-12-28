// ---- 受け取り ----
/** @type {boolean | null} */
let linked = null;   // 自動更新（SSE）のつながり: null はまだ、true はつながっている、false は切れた
/** @type {boolean | null} */
let told = null;      // 読み上げで最後に知らせたつながり（毎分の時刻の描き直しでは知らせない）
function drawLive() {   // 右上の印: 最後に受けた時刻と、切れていればその旨（緑の点は接続中、だいだいは切れて再接続中）
  $("live").textContent = liveText();
  $("live").className = linked === false ? "bad" : linked ? "ok" : "";
  if (linked !== null && linked !== told) tellLink();
}
const liveText = () => [last ? lastUpdate(last.made) : "", linked === false ? "接続が切れています（再接続中）" : ""].filter(Boolean).join("・") || "接続中…";
/** @param {number} made */
const lastUpdate = made => `最終更新 ${clock(made || 0)}（${ago(made)}）`;
function tellLink() {   // つながりが替わったことを読み上げで知らせる。最初につながったときは何も言わない
  $("live-alert").textContent = linked ? (told === false ? "自動更新の接続が戻りました" : "") : "自動更新の接続が切れました";
  told = linked;
}
/** @param {Page} d */
function receive(d) {
  last = d;
  primeInbox(d);
  render(d);
  if (panelId !== null) drawPanelQs();   // 答えて閉じた質問をパネルからも消す
  notify(d);
  openWanted();
}
// ?id=<タスク番号>（全部か末尾の 6 字）で開いたら、最初のデータを受けた後に、そのタスクの本文のパネルを押したときと同じに開く（スマホの通知の Click が指す）
/** @type {string | null} */
let wanted = (/[?&]id=([^&#]*)/.exec(location.search || "") || [])[1] || null;
if (wanted) { try { wanted = decodeURIComponent(wanted); } catch (e) { /* そのまま使う */ } }
function openWanted() {
  if (!wanted || !last) return;
  const key = wanted;
  wanted = null;   // 1 度だけ（更新のたびに開き直さない）
  const hit = allAsks(last).find(x => x.id === key || String(x.id || "").endsWith("-" + key));
  openText(hit ? hit.id : key);
}
drawNotice();
drawFilters();
setTextView(ui.textView);
fetch("data").then(r => r.json()).then(receive).catch(e => { $("live").textContent = `読み込めませんでした: ${e}`; $("live").className = "bad"; });
const es = new EventSource("events");
es.addEventListener("update", e => { linked = true; receive(JSON.parse(e.data)); });
es.onopen = () => { linked = true; drawLive(); };
es.onerror = () => { linked = false; drawLive(); };
setInterval(redraw, 60000);   // 「何分前」と期限の色を 1 分ごとに描き直す
