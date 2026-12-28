// ---- 目標と領域の行 ----
/** @param {GoalEntry["status"]} status */
const statusChip = status => `<span class="chip gs gs-${esc(status)}">${esc(GOAL_STATUS[status] || status)}</span>`;
/** @param {GoalEntry} g */
function goalChips(g) {   // 目標の題の横の札: AI の目標・状態（進行中は出さない）・勢いとその添え書き
  return (g.source === "ai" ? `<span class="chip who-ai" title="AI が立てて進めている目標">AI</span>` : "")
    + (g.status && g.status !== "active" ? statusChip(g.status) : "")
    + (g.momentum ? `<span class="chip mom-${esc(g.momentum)}">${esc(MOMENTUM[g.momentum] || g.momentum)}</span>` : "")
    + (g.momentum_note ? `<span class="sub">${esc(g.momentum_note)}</span>` : "");
}
/** @param {GoalEntry} g */
function goalRow(g) {
  const u = g.latest_update;
  const tip = [g.summary, g.done_when ? `終わりの条件: ${g.done_when}` : ""].filter(Boolean).join("\n");
  const title = `<span class="goal-title"${tip ? ` title="${esc(tip)}"` : ""}>${esc(titleOf(g))}</span>`;
  return row(`<span class="goal-mark${g.source === "ai" ? " ai" : ""}" aria-hidden="true"></span>`,
             line1(title + goalChips(g)) + (u ? `<div class="update">${esc(u.summary)}<span class="ago">（${esc(ago(u.at))}）</span></div>` : ""),
             dueHtml(g.due) + progress(goalTally(g, {done: 0, all: 0}), "この目標のタスク"));
}
// 目標の木。一番上の目標は畳みの種類 group（畳んで出す）、その中の子の目標は tree（開いて出す）で描く（FOLDS）
/** @param {GoalEntry} g @param {string} sec @param {FoldKind} [kind] @returns {string} */
function goalTree(g, sec, kind = "tree") {
  const inner = (g.children || []).map(c => goalTree(c, sec)).join("") + (g.asks || []).map(a => askTree(a, sec)).join("");
  if (!inner) return leaf(goalRow(g));
  return fold(kind, `${sec}:g:${g.id}`, goalRow(g), `<div class="kids">${inner}</div>`);
}
/** @param {DoneAsk | DoneGoal} x */
function doneRow(x) {
  if (x.type !== "goal") return leaf(askRow({...x, updated: x.at}));
  return leaf(row(`<span class="badge kind-goal">目標</span>`, line1(goalTitle(titleOf(x)) + statusChip(x.status)), agoTag(x.at)));
}
/** @param {PromoteEntry} g */
function promoteRow(g) {
  return leaf(row(`<span class="badge kind-promote">目標候補</span>`,
                  line1(goalTitle(titleOf(g)) + `<span class="chip who-ai">AI</span>`)
                    + `<div class="update">AI が進めているタスクが ${esc(g.count)} 件。あなたの目標にするかを決める</div>`, ""));
}
/** @param {GoalEntry} g @param {Owner} who */
function group(g, who) {   // 目標ごとのまとまり: 畳んだ目標の行が見出しで、開くとその下に子の目標とタスクの木
  return groupCard(who, goalTree(g, "all", "group"));
}
// 領域ごとのまとまり（領域〔終わりの無い、続けてやる仕事〕と、その下の、目標に入っていない終わっていないタスク）: 目標と同じに、畳んだ
// 領域の行（題・終わっていないタスクの木の数・最後に済んだのは何日前）が見出しで、開くとその下にタスクの木（タスク 76933f）。動いている
// タスクの無い領域も出し、開くと最後に済んだタスクを添える（毎日のレビューのような仕事が、その日の分が済んでも見え、畳んだままでも
// 止まっていないかが分かる）。x が NO_AREA なら「領域未設定」（領域を付けていないタスク）
/** @type {AreaHead} */
const NO_AREA = {id: "none", title: "領域未設定", summary: "領域を付けていないタスク。--area-link <タスク番号> --area <領域> で付ける"};
/** @param {AreaHead} x @param {AskEntry[]} asks */
function areaGroup(x, asks) {
  const key = `area:${x.id}`;
  const p = page(key, asks.map(a => askTree(a, "all", x === NO_AREA ? null : x.title)));
  const inner = p.items.join("") + p.more + (asks.length ? "" : areaIdle(x.last_done));
  return groupCard("area", fold("group", `areas:${key}`, areaRow(x, asks.length), `<div class="kids">${inner}</div>`));
}
/** @param {AreaHead} x @param {number} n */
function areaRow(x, n) {   // 領域のまとまりの見出しの行。n は終わっていないタスクの木の数
  const main = line1(goalTitle(titleOf(x))
      + `<span class="count" title="終わっていないタスクの木の数">${esc(n)}</span>`
      + (x.status === "archived" ? `<span class="chip gs" title="もう使わない領域（新しいタスクを結べない）">使っていない</span>` : ""))
    + (x.summary ? `<div class="update">${esc(x.summary)}</div>` : "");
  return row(`<span class="area-mark${x === NO_AREA ? " none" : ""}" aria-hidden="true"></span>`, main, areaLastTag(x.last_done));
}
/** @param {ClosedAsk | null} [last] */
function areaLastTag(last) {   // 領域で最後に済んだタスク last が何日前か。時刻の無い物は空
  if (!last || !last.at) return "";
  return `<span class="ago" title="最後に済んだタスク: ${esc(titleOf(last))}（${esc(clock(Number(last.at) || 0))}）">済み ${esc(ago(last.at))}</span>`;
}
/** @param {ClosedAsk | null} [last] */
function areaIdle(last) {   // 動いているタスクの無い領域の中身
  return `<div class="empty">動いているタスクは無い${last ? "。最後に済んだ物:" : ""}</div>`
    + (last ? doneRow({...last, type: "ask", area: null}) : "");
}
