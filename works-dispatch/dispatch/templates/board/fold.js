// ---- 開け閉じ ----
// 畳みは全部 fold() で描き、種類ごとの最初の開け閉じをこの表の 1 か所で決める（タスク 76933f。前は呼ぶ所ごとに true・false を渡していた）。
// 押して替えた開け閉じは、描き直しの間は ui.open がキー（data-key）で覚え、ページを読み込み直すとこの表の形に戻す（読み込み直しても
// 開いたまま残すと、「最初は畳む」の形が一度開いた物で崩れていく。docs/specs/2026-12-06-board-look-design.md の 9.4）
/** @type {Record<FoldKind, {cls: string, open: boolean}>} */
const FOLDS = {
  group: {cls: "tree", open: false},   // 表示の 1 段目のまとまり（目標・領域・お知らせの完了の束）: 畳んだ 1 行で並べ、押した物だけ開く
  tree: {cls: "tree", open: true},     // 開いたまとまりの中の木（子の目標・子の在るタスク）: 開いて出し、完了したタスクの行まで見せる
  qs: {cls: "qs", open: false},        // タスクの行の下の、持ち主への問い: 畳んで件数と最初の問いの頭（.peek）を出す
  older: {cls: "older", open: false},  // 本文のパネルの「前の結果報告 N 件」
  part: {cls: "part", open: true},     // 結果報告のセクション。長いセクションは呼ぶ側が open に false を渡し、字数（.peek）を出す
};
/** @param {string} key @param {boolean} byDefault */
function isOpen(key, byDefault) { return ui.open.has(key) ? ui.open.get(key) : byDefault; }
/** @param {FoldKind} kind @param {string} key @param {string} head @param {string} body @param {boolean} [open] */
function fold(kind, key, head, body, open = FOLDS[kind].open) {
  return `<details class="fold ${FOLDS[kind].cls}" data-key="${esc(key)}"${isOpen(key, open) ? " open" : ""}><summary>${head}</summary>${body}</details>`;
}
/** @param {Owner | "area"} who @param {string} inner */
function groupCard(who, inner) {   // 1 段目のまとまり 1 つを 1 枚のカードにする（目標・領域。who は「持ち主」の絞り込みの印）
  return `<div class="sec grp" data-owner="${who}"><div class="list">${inner}</div></div>`;
}

// ---- 進み（木の下のタスクのうち、完了・中止の数） ----
/** @param {AskEntry[]} asks @param {Tally} acc */
function tally(asks, acc) {
  for (const a of asks || []) {
    acc.all++;
    if (CLOSED.has(a.state)) acc.done++;
    tally(a.children, acc);
  }
  return acc;
}
/** @param {GoalEntry} g @param {Tally} acc */
function goalTally(g, acc) {
  tally(g.asks, acc);
  for (const c of g.children || []) goalTally(c, acc);
  return acc;
}
/** @param {Tally} t @param {string} what */
function progress(t, what) {
  if (!t.all) return "";
  const pct = Math.round((100 * t.done) / t.all);
  return `<span class="prog" title="${what} ${t.all} 件のうち、完了か中止 ${t.done} 件"><span class="bar"><i style="width:${pct}%"></i></span>${t.done}/${t.all}</span>`;
}
