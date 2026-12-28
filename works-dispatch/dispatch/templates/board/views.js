// ---- 表示とカード ----
/** @param {string[]} items @param {string} empty */
function list(items, empty) { return `<div class="list">${items.length ? items.join("") : `<div class="empty">${empty}</div>`}</div>`; }
/** @param {string} text */
const emptyCard = text => `<section class="sec"><div class="empty">${text}</div></section>`;
/** @param {string} title @param {number | null} n @param {string} sub */
function viewHead(title, n, sub) {
  return `<div class="view-head"><h2>${title}</h2>${n === null ? "" : `<span class="count">${esc(n)}</span>`}`
    + (sub ? `<span class="sec-sub">${sub}</span>` : "") + `</div>`;
}
/** @param {ViewId} name @param {string} label @param {string} inner */
const view = (name, label, inner) => `<section id="view-${name}" class="view" aria-label="${label}">${inner}</section>`;
/** @param {string} cls @param {string} title @param {number} n @param {string} sub @param {string} body */
function card(cls, title, n, sub, body, tail = "") {   // 見出しの在るカード（要対応とお知らせの中のまとまり）。tail は見出しの右端に置く物
  return `<section class="sec ${cls}" aria-label="${esc(title)}"><div class="sec-head"><h3>${title}</h3>`
    + `<span class="count">${esc(n)}</span>${sub ? `<span class="sec-sub">${sub}</span>` : ""}${tail}</div>${body}</section>`;
}

// 「要対応」の中身: 期限の近い目標・目標候補・問いごとの行（重大度の重い順。同じ段の中は届いた並びのまま）と、その件数の和
/** @param {Turn} turn @returns {TurnItems} */
function turnItems(turn) {
  const goals = (turn.goals || []).map(g => leaf(goalRow(g)));
  const promote = (turn.promote || []).map(promoteRow);
  const leaves = (turn.asks || []).flatMap(turnLeaves).sort((p, q) => p.rank - q.rank).map(x => x.html);
  return {goals, promote, leaves, count: goals.length + promote.length + leaves.length};
}
// 件数の少ない物（期限の近い目標・目標候補）を先に、数の多くなりうる回答待ちのタスクを後に置き、タスクは LIST_FIRST 件ずつ出す
/** @param {TurnItems} items */
function turnView({goals, promote, leaves, count}) {
  const asks = page("turn", leaves);
  const body = (goals.length ? card("", "期限が近い目標", goals.length, `今日から ${DUE_DAYS} 日以内か、過ぎた物`, list(goals, "")) : "")
    + (promote.length ? card("", "目標にするか", promote.length, "AI のタスクが溜まっている物", list(promote, "")) : "")
    + (leaves.length ? card("sec-turn", "回答待ちのタスク", leaves.length, "問いごとに 1 行", list(asks.items, "") + asks.more) : "");
  return view("turn", "要対応", viewHead("要対応", count, "あなたの回答・判断・期限の確認が要る物") + (body || emptyCard("要対応のものはありません")));
}
// 「目標」: あなたの目標・AI の目標を、どちらも畳んだ 1 行で同じ並びに置く（全体の進みを 1 画面で見る。タスク efe122）。最後の 1 行で、
// 続けてやる仕事は「領域」の表示に在ると示す
/** @param {Page} d */
function goalsView(d) {
  const goals = d.goals || [], aiGoals = (d.tracking || {}).goals || [];
  const groups = goals.map(g => group(g, "owner")).concat(aiGoals.map(g => group(g, "ai")));
  const pointer = `<p class="hint">終わりの無い、続けてやる仕事（毎日のレビューなど）は、上の帯の<button data-tab="areas">領域</button>に在る`
    + `（${esc((d.areas || []).length)} 件）</p>`;
  return view("goals", "目標",
              viewHead("目標", null, `終わりの有る仕事（あなたの目標 ${esc(goals.length)}・AI の目標 ${esc(aiGoals.length)}）。達成か中止で閉じる`)
                + (groups.length ? groups.join("") : emptyCard("開いている目標はありません")) + pointer);
}
// 「領域」: 領域ごとに、目標に入っていない終わっていないタスクを置く（動いているタスクの無い領域も出す）。領域を付けていないタスク
// が在れば、最後に「領域未設定」
/** @param {Page} d */
function areasView(d) {
  const areas = d.areas || [], unsorted = d.unsorted || [];
  const groups = areas.map(x => areaGroup(x, x.asks || [])).concat(unsorted.length ? [areaGroup(NO_AREA, unsorted)] : []);
  const asks = areas.reduce((n, x) => n + (x.asks || []).length, 0) + unsorted.length;
  return view("areas", "領域",
              viewHead("領域", null, `終わりの無い、続けてやる仕事（${esc(areas.length)} 件・動いているタスク ${esc(asks)} 件）。`
                + `目標に入っていないタスクは、ここの領域ごとに出る`)
                + (groups.length ? groups.join("") : emptyCard("領域はありません（--area-add <題> で立てる）")));
}
/** @param {Done} done */
function doneView(done) {   // 「完了」: items はページに届いた物、total はログに在る全部の件数
  const items = done.items || [], total = done.total;
  const p = page("done", items.map(doneRow));
  const beyond = total > items.length
    ? `<div class="empty more">ほか ${total - items.length} 件（ページに届くのは新しい ${items.length} 件まで）</div>` : "";
  return view("done", "完了",
              viewHead("完了", total, `完了・中止したタスクと、達成・中止した目標。新しい順に直近 ${p.n} 件を表示`)
                + `<section class="sec">${list(p.items, "まだありません")}${p.more || beyond}</section>`);
}
