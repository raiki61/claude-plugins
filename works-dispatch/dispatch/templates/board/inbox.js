// ---- お知らせ（受信箱。docs/specs/2026-12-06-board-look-design.md の 10） ----
// サーバーが送る inbox（回答待ちと完了の出来事。7 日・200 件まで）を、ブラウザーに覚えた印で出し分ける。印はお知らせの表示を見て離れたとき
// （ほかの表示へ移る・タブを隠す・閉じる）に付ける: 未読 → 既読（次に開いたときは点を外して「前に開いたときに見た物」の区切りの下へ寄せる）→ 済み（その次に開いたときは出さない）。
// 開いた瞬間に消さないので、流し読みして離れても、次に開いたときにもう 1 度見える。「全部済みにする」で今の物を全部消す。
// 初めて開いたときに既に在った物は済みにする（since。過去の 7 日分を一度に出さない）
/** @type {InboxMarks} */
const inboxState = (() => {
  const v = parseInbox(saved(INBOX_KEY)) || {since: null, marks: {}};   // どこかが壊れていれば、初めて開いたときと同じに戻す
  return {since: v.since, marks: v.marks};
})();
/** @param {string | null} text */
function parseInbox(text) {   // 覚えた印の字を読む。無いか、どこかが壊れていれば null
  const v = parsed(text);
  return isRecord(v) && typeof v.since === "number" && isRecord(v.marks) ? /** @type {{since: number, marks: InboxMarks["marks"]}} */ (v) : null;
}
/** @type {Set<string> | null} */
let visit = null;   // お知らせの表示を見ている間に出したお知らせの鍵（見ていない間は null）
function saveInbox() {
  const keys = Object.keys(inboxState.marks);
  for (const k of keys.slice(0, Math.max(0, keys.length - INBOX_MARKS_MAX))) delete inboxState.marks[k];
  store(INBOX_KEY, JSON.stringify(inboxState));
}
/** @param {Page} d */
function inboxItems(d) {   // 出すお知らせ（済みでなく、since より後の物）。並びはサーバーの新しい順
  return (d.inbox || []).filter(x => x && x.key && inboxState.marks[x.key] !== CLEARED
    && (inboxState.since === null || (Number(x.at) || 0) > inboxState.since));
}
/** @param {Page} d */
function primeInbox(d) {   // 初めて開いたとき: 今在る物は済みにする
  if (inboxState.since !== null) return;
  inboxState.since = Math.max(Number(d.made) || 0, ...(d.inbox || []).map(x => Number(x && x.at) || 0));
  saveInbox();
}
function inboxVisible() { return ui.view === "inbox" && document.visibilityState !== "hidden"; }
function enterInbox() {
  if (visit !== null) return;
  visit = new Set();
  bannerCount = 0;   // お知らせを開いたら、上の帯の「新しいお知らせ」は消す
  drawBanner();
}
/** @param {string} k @param {number} mark */
function setMark(k, mark) {   // 印を付ける。付け直した鍵は後ろへ回し、捨てるのを遅らせる
  delete inboxState.marks[k];
  inboxState.marks[k] = mark;
}
function leaveInbox() {   // 見たお知らせの印を 1 段進める（未読 → 既読 → 済み）
  if (visit === null) return;
  for (const k of visit) setMark(k, [SEEN, CLEARED].includes(inboxState.marks[k]) ? CLEARED : SEEN);
  visit = null;
  saveInbox();
}
function clearInbox() {   // 「全部済みにする」: 今出ている物を全部済みにする
  for (const x of last ? inboxItems(last) : []) setMark(x.key, CLEARED);
  if (visit) visit.clear();
  saveInbox();
  redraw();
}
/** @param {InboxMarks} v */
function followInbox(v) {   // ほかのタブが替えた印 v にそろえる。ほかのタブが印を進めた鍵は、このタブが離れたときにもう 1 段進めない
  if (visit) for (const k of [...visit]) if (v.marks[k] !== inboxState.marks[k]) visit.delete(k);
  inboxState.since = v.since;
  inboxState.marks = v.marks;
  redraw();
}
/** @param {InboxItem} x */
const isSeen = x => inboxState.marks[x.key] === SEEN;
/** @param {InboxItem[]} xs */
const unreadFirst = xs => xs.filter(x => !isSeen(x)).concat(xs.filter(isSeen));
const INBOX_GROUP_FIRST = 5;   // 完了の束を開いたときに最初に出す件数（35 件の束を開いても画面を埋めない。残りは「さらに表示」）
// 未読の印（左の点）。読み上げには「未読」の字で伝える（WCAG 1.4.1。点の色だけに頼らない）
/** @param {boolean} fresh */
const unreadDot = fresh => (fresh ? `<span class="dot" aria-hidden="true"></span><span class="sr">未読</span>` : "");
// 「前に見た物」の区切り。未読の物の後、既読の物の前に 1 本だけ引く（既読は次に開いたときに消えると、ここで伝える）
/** @param {SeenRow[]} rows */
function withDivider(rows) {   // rows は [{seen, html}]（未読が先）
  const i = rows.findIndex(r => r.seen);
  const line = `<div class="divider">前に開いたときに見た物（次に開くと消える）</div>`;
  return rows.map((r, n) => (n === i ? line : "") + r.html);
}
// お知らせの 1 行: 未読の点 ｜ 題（未読は太く）と添えの 1 行 ｜ 会社・番号・時刻。種類（回答待ち・完了）はカードの見出しで分かるので、行には札を出さない
/** @param {InboxItem} x @param {boolean} inGroup */
function inboxRow(x, inGroup) {
  const main = line1(titleTag(titleOf(x)) + (inGroup ? "" : groupChip(x)))
    + (x.note ? `<div class="update" title="${esc(x.note)}">${esc(x.note)}</div>` : "");
  const meta = companyTag(x) + receipt(x.id) + `<span class="ago" title="${esc(clock(Number(x.at) || 0))}">${esc(ago(x.at))}</span>`;
  return `<div class="leaf${isSeen(x) ? " seen" : ""}">${row(unreadDot(!isSeen(x)), main, meta)}</div>`;
}
/** @param {InboxItem} x */
const groupChip = x => (x.group ? `<span class="chip area-tag" title="目標か領域: ${esc(x.group)}">${esc(x.group)}</span>` : "");
// 完了は、目標（一番上の目標）か領域ごとに 1 行に畳む（「工場: 3 件完了」。作業が多くてもお知らせが伸びない）。押すと中身の行が開く
// （最初は INBOX_GROUP_FIRST 件）。未読の在る束を上に、中は未読を上に新しい順
/** @param {InboxItem[]} xs */
function inboxGroups(xs) {
  /** @type {Map<string, InboxItem[]>} */
  const by = new Map();
  for (const x of xs) { const k = x.group || ""; if (!by.has(k)) by.set(k, []); /** @type {InboxItem[]} */ (by.get(k)).push(x); }
  const groups = [...by.entries()].map(([name, list]) => ({name, list: unreadFirst(list), fresh: list.filter(x => !isSeen(x)).length}));
  return groups.filter(g => g.fresh).concat(groups.filter(g => !g.fresh)).map(inboxGroup);
}
/** @param {InboxGroup} group @returns {SeenRow} */
function inboxGroup({name, list, fresh}) {   // 完了の束 1 つの {seen, html}。name は目標か領域の題（無ければ空）、fresh は未読の数
  const main = line1(`<span class="goal-title">${esc(name || "領域未設定")}: ${esc(list.length)} 件完了</span>`
      + (fresh && fresh < list.length ? `<span class="fresh-n" title="前に開いたときに無かった物">新着 ${esc(fresh)}</span>` : ""))
    + `<div class="update peek">${esc(titleOf(list[0]))}${list.length > 1 ? ` ほか ${esc(list.length - 1)} 件` : ""}</div>`;
  const head = row(unreadDot(fresh > 0), main, agoTag(Math.max(...list.map(x => Number(x.at) || 0))));
  const p = page(`inbox:${name}`, list.map(x => inboxRow(x, true)), INBOX_GROUP_FIRST);
  return {seen: !fresh, html: `<div${fresh ? "" : ` class="seen"`}>`
    + fold("group", `inbox:g:${name}`, head, `<div class="kids">${p.items.join("")}${p.more}</div>`) + `</div>`};
}
// 「お知らせ」の表示。上に手の要る回答待ち（紫のカード・「要対応」へのボタン）、下に読むだけの完了（束ねた 1 行）。
// 空のときは、手の要る物と済んだ物がどこに在るかを示す（turnN は上の帯の「要対応」の数と同じ物）
/** @param {Page} d @param {number} turnN */
function inboxView(d, turnN) {
  const items = inboxItems(d);
  if (visit) for (const x of items) visit.add(x.key);
  const waits = unreadFirst(items.filter(x => x.kind === "input_required"));
  const dones = items.filter(x => x.kind !== "input_required");
  const unread = items.filter(x => !isSeen(x)).length;
  const body = (waits.length ? inboxWaits(waits) : "") + (dones.length ? inboxDones(dones) : "");
  const clear = items.length
    ? `<button id="inbox-clear" title="今出ているお知らせを全部消す（タスクは「要対応」と「完了」の表示に残る）">全部済みにする</button>` : "";
  return `<section id="view-inbox" class="view inbox" aria-label="お知らせ"><div class="view-head"><h2>お知らせ</h2>`
    + `<span class="count" title="未読の数">未読 ${esc(unread)}</span>`
    + `<span class="sec-sub">回答待ちと完了の知らせ（7 日まで）</span>${clear}</div>`
    + (body || inboxEmpty(turnN)) + `</section>`;
}
/** @param {InboxItem[]} waits */
function inboxWaits(waits) {
  return card("sec-turn", "回答待ちになったタスク", waits.length, "あなたの答えが要る",
              list(withDivider(waits.map(x => ({seen: isSeen(x), html: inboxRow(x, false)}))), ""),
              `<button class="go" data-tab="turn">「要対応」で答える</button>`);
}
/** @param {InboxItem[]} dones */
function inboxDones(dones) {
  return card("", "完了したタスク", dones.length, "読むだけ。目標か領域ごとに 1 行で、押すと中身", list(withDivider(inboxGroups(dones)), ""));
}
/** @param {number} turnN */
function inboxEmpty(turnN) {
  return emptyCard("お知らせはありません。" + (turnN ? `手の要る物は<button data-tab="turn">要対応</button>に ${esc(turnN)} 件。` : "")
    + `済んだタスクは<button data-tab="done">完了</button>に残る`);
}
