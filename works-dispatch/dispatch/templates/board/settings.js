// 画面の言葉と、その言葉を引く小さな関数（重大度の札・質問の文・題・タスクの 1 行）、件数・期限などの決まった値、
// 描き直しをまたいで保つ状態（ui・last）と、今の状態で描き直す redraw
const STATE = {working: "進行中", input_required: "回答待ち", completed: "完了", canceled: "中止", failed: "失敗"};
const GOAL_STATUS = {active: "進行中", paused: "一時停止", completed: "達成", retired: "中止"};
const MOMENTUM = {on_track: "順調", at_risk: "要注意", behind: "遅延"};
const QUESTION = {choose: "選択の依頼", confirm: "確認の依頼"};
const SEVERITY = {P0: "部署が止まっていて答えまで進めない", P1: "今日中に答えが要る", P2: "急ぎではない"};
/** @param {OpenQuestion} q @returns {Severity} */
const sevOf = q => (q && SEVERITY[q.severity] ? q.severity : "P2");   // 古い行・知らない値は P2
/** @param {OpenQuestion} q */
const sevChip = q => `<span class="chip sev-${sevOf(q)}" title="重大度 ${sevOf(q)}: ${esc(SEVERITY[sevOf(q)])}">${sevOf(q)}</span>`;
/** @param {OpenQuestion} q */
const questionWord = q => QUESTION[q.kind] || q.kind;
/** @param {OpenQuestion} q */
const questionText = q => q.text || "（質問を読み込めませんでした）";
/** @param {{title: string | null}} x */
const titleOf = x => x.title || "（タイトルなし）";
/** @param {string | null} id */
const short = id => String(id ?? "").slice(-6);
/** @param {AskEntry} a */
const taskLine = a => `${titleOf(a)}（${a.company || ""} ${short(a.id)}）`;   // 通知と答える小窓の、タスク 1 件の呼び方
const TEXT_KIND = {ask: "タスクの本文", deliver: "結果報告"};
const TEXT_VIEW_KEY = "works-dispatch-board:text-view";   // 本文のパネルの表示（md はプレビュー、raw はソース）
/** @type {TextView[]} */
const TEXT_VIEWS = ["md", "raw"];
// 上の帯で切り替える表示（docs/specs/2026-12-06-board-look-design.md の 2）。終わりの有る「目標」と、続けてやる仕事の「領域」を別の表示に
// 分け、領域の置き場所を上の帯の名前で見せる（タスク fc2a90。持ち主「領域って場所がわかりにくいかも」の「場所」は、ページのどこに出るか）
// 「お知らせ」は、回答待ちと完了の知らせを貯める受信箱（タスク 390056。持ち主「お知らせはどこかに貯めておいて、一度見たら消える感じにする？」）
/** @type {[ViewId, string][]} */
const VIEWS = [["inbox", "お知らせ"], ["turn", "要対応"], ["goals", "目標"], ["areas", "領域"], ["done", "完了"]];
/** @type {Partial<Record<ViewId, string>>} */
const VIEW_TIPS = {inbox: "回答待ちと完了の知らせ。見た物は次に開いたときに「前に開いたときに見た物」の下へ移り、その次に開いたときに消える",
                   goals: "終わりの有る仕事（達成か中止で閉じる）", areas: "終わりの無い、続けてやる仕事（毎日のレビューなど）"};
/** @type {Owner[]} */
const OWNERS = ["all", "owner", "ai"];   // 「目標」の表示で、目標のまとまりを持ち主で絞り込む
/** @type {Set<BoardState>} */
const CLOSED = new Set(["completed", "canceled"]);   // 進みの数で「完了」に数えるタスクの状態
const DUE_DAYS = 7;      // 期限が今日からこの日数以内なら amber（taskcore/views.py の DUE_DAYS と同じ）
const DONE_FIRST = 20;   // 「完了」に最初に出す件数（「完了」は 1 つの表示になったので、ほかの並びと同じ件数）
const DONE_STEP = 20;    // 「完了」の「さらに表示」で増やす件数
const LIST_FIRST = 20;   // 回答待ちのタスクと、領域ごとのタスクの最初に出す件数（ログに問いが千件を超えて溜まっても画面を埋めない）
const LIST_STEP = 20;    // その「さらに表示」で増やす件数
const VIEW_KEY = "works-dispatch-board:view";     // 選んだ表示と絞り込みを、開き直しても保つ
const OWNER_KEY = "works-dispatch-board:owner";
const NOTICE_KEY = "works-dispatch-board:notice";   // 通知のオン・オフ（ページの中の切り替え。ブラウザーの許しとは別）
/** @type {NoticeMode[]} */
const NOTICES = ["on", "off"];
const NOTIFIED_KEY = "works-dispatch-board:notified";
const NOTIFIED_MAX = 2000;
const INBOX_KEY = "works-dispatch-board:inbox";   // お知らせの既読と済みの印（{"since": 時刻, "marks": {鍵: 1 は既読・2 は済み}}）
const INBOX_MARKS_MAX = 2000;                      // 覚える印の数の上限（古い物から捨てる。サーバーが送るのは 7 日・200 件まで）
const SEEN = 1, CLEARED = 2;

// 描き直しをまたいで保つ物: 開け閉じ（キーは表示・種類・id）と、各並びに出す件数と、選んだ表示と絞り込みと、通知のオン・オフ。
// 表示は、覚えた物が無ければ最初の描き方で、要対応の物が在れば「要対応」、無ければ「目標」にする
/** @type {Ui} */
const ui = {open: new Map(), shown: {done: DONE_FIRST, turn: LIST_FIRST},   // 領域ごとの並び（area:<id>）は、初めて描くときに LIST_FIRST
            view: stored(VIEW_KEY, VIEWS.map(v => v[0])), owner: stored(OWNER_KEY, OWNERS) || "all",
            notice: stored(NOTICE_KEY, NOTICES) || "on", textView: stored(TEXT_VIEW_KEY, TEXT_VIEWS) || "md"};
/** @type {Record<string, number>} */
const STEP = {done: DONE_STEP, turn: LIST_STEP};   // 書いていない並び（領域ごと）は LIST_STEP
/** @type {Page | null} */
let last = null;
function redraw() { if (last) render(last); }
