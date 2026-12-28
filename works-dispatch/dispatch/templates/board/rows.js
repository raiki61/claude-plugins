// ---- 行の部品 ----
// 1 行の形: 左の印（lead）｜ 題と添え（main）｜ 右の会社・番号・時刻（meta）
/** @param {string} lead @param {string} main @param {string} meta */
const row = (lead, main, meta) => `<span class="row"><span class="lead">${lead}</span><span class="main">${main}</span><span class="meta">${meta}</span></span>`;
/** @param {string} inner */
const line1 = inner => `<span class="line1">${inner}</span>`;
/** @param {string} inner */
const leaf = inner => `<div class="leaf">${inner}</div>`;
/** @param {string} text */
const titleTag = text => `<span class="title" title="${esc(text)}">${esc(text)}</span>`;
/** @param {string} text */
const goalTitle = text => `<span class="goal-title">${esc(text)}</span>`;
/** @param {{company: string | null}} x */
const companyTag = x => `<span class="co" title="${esc(x.company || "")}">${esc(x.company || "")}</span>`;
/** @param {Sec} sec */
const agoTag = sec => `<span class="ago">${esc(ago(sec))}</span>`;
/** @param {string} id */
function receipt(id) {
  return `<button class="rid" data-text="${esc(id)}" title="押すとタスクの本文と結果報告を開く（番号 ${esc(id)}）">${esc(short(id))}</button>`
    + `<button class="copy" data-copy="${esc(id)}" title="番号 ${esc(id)} をコピー" aria-label="番号 ${esc(id)} をコピー"></button>`;
}
/** @param {BoardState} state */
function badge(state) {
  const st = state in STATE ? state : "working";
  return `<span class="badge st-${st}">${esc(STATE[state] || state)}</span>`;
}
/** @param {string} name @param {string[]} items */
function page(name, items, first = LIST_FIRST) {   // 長い並びを ui.shown の件数で切り、残りを「さらに表示」で足す（最初は first 件）
  if (ui.shown[name] === undefined) ui.shown[name] = first;
  const n = Math.min(ui.shown[name], items.length);
  const more = n < items.length ? `<button class="more" data-more="${esc(name)}">さらに表示（残り ${items.length - n} 件）</button>` : "";
  return {items: items.slice(0, n), more, n};
}

// ---- タスクの行 ----
// 自分は完了か中止でも、下のサブタスク（孫から先も）が終わっていないタスクの札は、下の状態を繰り上げて出す（taskcore/views.py の rollup）。
// その行には、繰り上げた訳と、終わっていないサブタスクの数を札の横に出す
/** @type {BoardState[]} */
const LIVE = ["input_required", "working", "failed"];
/** @param {AskEntry} a */
function belowChip(a) {
  if (!a.own || a.own === a.state) return "";
  const n = a.below || {};
  const parts = LIVE.filter(s => n[s]).map(s => `${STATE[s]} ${n[s]}`);
  const own = STATE[a.own] || a.own;
  return `<span class="chip below" title="このタスク自体は${esc(own)}。サブタスクがすべて完了か中止になるまで、${esc(own)}にしない">`
    + `サブタスク ${esc(parts.join("・"))}</span>`;
}
/** @param {AskEntry} a @param {string | null} [here] */
function areaTag(a, here) {   // タスクの領域（終わりの無い分類）。同じ領域のまとまりの中（here）では出さない
  return a.area && a.area !== here ? `<span class="chip area-tag" title="領域: ${esc(a.area)}（上の帯の「領域」の表示に一覧が在る）">${esc(a.area)}</span>` : "";
}
/** @param {AskEntry} a */
const subtaskBar = a => progress(tally(a.children, {done: 0, all: 0}), "サブタスク");   // サブタスクの無いタスクは空
/** @param {AskEntry} a @param {string | null} [here] */
function askRow(a, here) {
  return row(badge(a.state), line1(titleTag(titleOf(a)) + belowChip(a) + areaTag(a, here)),
             subtaskBar(a) + companyTag(a) + receipt(a.id) + agoTag(a.updated));
}
/** @param {AskEntry} a */
const whyBox = a => (a.why ? `<div class="q"><b>待っている理由</b>${esc(a.why)}</div>` : "");
/** @param {AskEntry} a @param {OpenQuestion} q */
const questionBox = (a, q) => `<div class="q">${sevChip(q)}<b>${esc(questionWord(q))}</b>${esc(questionText(q))}${answerButton(a, q)}</div>`;
/** @param {AskEntry} a */
function questionCounts(a) {   // 質問の種類ごとの件数と、待っている理由の有る無し（「選択の依頼 2・待っている理由」）
  /** @type {Record<string, number>} */
  const count = {};
  for (const q of a.questions || []) count[questionWord(q)] = (count[questionWord(q)] || 0) + 1;
  return Object.entries(count).map(([w, n]) => `${w} ${n}`).concat(a.why ? ["待っている理由"] : []).join("・");
}
/** @param {AskEntry} a @param {string} sec */
function askExtra(a, sec) {   // あなたへの質問と、待っている理由。長いので畳み、タスクの行の下に件数と最初の質問の頭だけ出す
  const qs = a.questions || [];
  if (!qs.length && !a.why) return "";
  const first = (qs.find(q => q.text) || {}).text || a.why || "";
  return fold("qs", `${sec}:q:${a.id}`, `<span class="qhead">${esc(questionCounts(a))}</span><span class="qpeek peek">${esc(first)}</span>`,
              `<div class="qbox">${qs.map(q => questionBox(a, q)).join("")}${whyBox(a)}</div>`);
}
// 前に答えた問いの後に届いた問いの札
/** @param {OpenQuestion} q */
function afterChip(q) {
  return q.after
    ? `<span class="chip qnew" title="前の問い（${esc(q.after.id)}）は閉じた（答えたか、--settle --before でまとめて閉じた）。その後に同じタスクへ届いた別の問い。前の問い: ${esc(q.after.text || "（字なし）")}">答えた後に届いた新しい問い</span>`
    : "";
}
// 依頼元がタスクを動かしたのに、閉じていない疑いの札
/** @param {OpenQuestion} q */
function forgotChip(q) {
  const f = q.forgot;
  return f
    ? `<span class="chip qforgot" title="依頼元がこの問いの後に${esc(f.what || f.how)}（${esc(f.id)}）のに、問いが閉じていない。答えたなら --settle ${esc(q.id)} で閉じる（自動では閉じない）">閉じ忘れ?</span>`
    : "";
}
// 持ち主の問い 1 件の行（「要対応」の回答待ちのタスク）。頭は問いの字で、タスクの題は下に小さく添える（同じタスクに問いが続けて届いても、
// 題でなく中身で見分ける。タスク 1a8c89）
/** @param {AskEntry} a @param {OpenQuestion} q */
function questionRow(a, q) {
  const title = titleOf(a);
  const main = line1(sevChip(q) + titleTag(questionText(q)) + afterChip(q) + forgotChip(q) + belowChip(a) + areaTag(a))
    + `<span class="sub qtask" title="${esc(title)}"><b>${esc(questionWord(q))}</b>${esc(title)}</span>`;
  const meta = answerButton(a, q) + subtaskBar(a) + companyTag(a) + receipt(a.id)
    + `<span class="ago" title="問いが届いた時刻">${esc(ago(q.at || a.updated))}</span>`;
  return row(badge(a.state), main, meta);
}
/** @param {AskEntry} a */
function turnLeaves(a) {   // 回答待ちのタスク 1 件を、問いごとの行 {rank, html} に分ける（rank は重大度の段で P0 が 0）。問いの無いタスク（待っている理由だけ）は今までどおりタスクの行（rank は P2）
  const qs = a.questions || [];
  if (!qs.length) return [{rank: 2, html: leaf(askRow(a) + askExtra(a, "turn"))}];
  return qs.map((q, i) => ({rank: Number(sevOf(q).slice(1)), html: leaf(questionRow(a, q) + (i === 0 ? whyBox(a) : ""))}));
}
/** @param {AskEntry} a @param {string} sec @param {string | null} [here] @returns {string} */
function askTree(a, sec, here) {
  const kids = a.children || [];
  if (!kids.length) return leaf(askRow(a, here) + askExtra(a, sec));
  return fold("tree", `${sec}:a:${a.id}`, askRow(a, here),
              askExtra(a, sec) + `<div class="kids">${kids.map(k => askTree(k, sec, here)).join("")}</div>`);
}
