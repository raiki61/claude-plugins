// ボードのページの部品（同じフォルダの *.js）が共有する型。型の検査（scripts/js-types.sh）だけが読み、ページには入らない。
// サーバーから来る JSON の形は page-data.d.ts・text-data.d.ts・api-answer.d.ts（Python の型から作る）で、ここに置くのは部品の中だけで使う形。

type Page = import("./page-data").Page;
type Turn = import("./page-data").Turn;
type Done = import("./page-data").Done;
type AskEntry = import("./page-data").AskEntry;
type ClosedAsk = import("./page-data").ClosedAsk;
type DoneAsk = import("./page-data").DoneAsk;
type DoneGoal = import("./page-data").DoneGoal;
type OpenQuestion = import("./page-data").OpenQuestion;
type GoalEntry = import("./page-data").GoalEntry;
type PromoteEntry = import("./page-data").PromoteEntry;
type AreaEntry = import("./page-data").AreaEntry;
type InboxItem = import("./page-data").InboxItem;
type InboxRef = import("./page-data").InboxRef;
type TextAnswer = import("./text-data").TextAnswer;
type TextFile = import("./text-data").TextFile;
type Outline = import("./text-data").Outline;
type Section = import("./text-data").Section;
type HolderItem = import("./text-data").HolderItem;
type ApiAnswer = import("./api-answer").ApiAnswer;

type BoardState = AskEntry["state"];
type Severity = OpenQuestion["severity"];
type TextKind = TextFile["kind"];

// ── 雛形（templates/board.html）に在る要素。id → 要素の型。$ はここに在る id だけを受ける ──
interface PageElements {
  nav: HTMLElement;
  "ask-permission": HTMLButtonElement;
  live: HTMLElement;
  "live-alert": HTMLElement;
  banner: HTMLElement;
  main: HTMLElement;
  foot: HTMLElement;
  scrim: HTMLElement;
  panel: HTMLElement;
  "panel-state": HTMLElement;
  "panel-title": HTMLElement;
  "panel-close": HTMLButtonElement;
  "panel-id": HTMLElement;
  "panel-meta": HTMLElement;
  "panel-qs": HTMLElement;
  "panel-tabs": HTMLElement;
  "panel-body": HTMLElement;
  toast: HTMLElement;
  answer: HTMLDialogElement;
  "answer-task": HTMLElement;
  "answer-q": HTMLElement;
  "answer-help": HTMLElement;
  "answer-text": HTMLTextAreaElement;
  "answer-status": HTMLElement;
  // 本文が届いてから描くタブと中身。届く前は無い
  "ptab-ask": HTMLButtonElement | null;
  "ptab-deliver": HTMLButtonElement | null;
  "pane-ask": HTMLElement | null;
  "pane-deliver": HTMLElement | null;
}

// ── 画面の状態（settings.js の ui） ──
type ViewId = "inbox" | "turn" | "goals" | "areas" | "done";
type Owner = "all" | GoalEntry["source"];
type NoticeMode = "on" | "off";
type TextView = "md" | "raw";
interface Ui {
  open: Map<string, boolean>;
  /** 並びの名前 → 出す件数 */
  shown: Record<string, number>;
  /** 最初に描くまでは null */
  view: ViewId | null;
  owner: Owner;
  notice: NoticeMode;
  textView: TextView;
}
type FoldKind = "group" | "tree" | "qs" | "older" | "part";
/** 描き直しの前にフォーカスの在った所。summary は、畳みの見出しに在った印 */
interface FocusMark { attr: string; value: string | null; summary?: boolean }

// ── 部品どうしで渡す値 ──
/** 時刻（秒）。無ければ null */
type Sec = number | null | undefined;
/** 木の下のタスクの数え（fold.js の tally） */
interface Tally { done: number; all: number }
/** 領域のまとまりの見出しに要る物。「領域未設定」は題だけを持つ */
type AreaHead = Pick<AreaEntry, "id" | "title" | "summary"> & Partial<Pick<AreaEntry, "status" | "last_done">>;
/** 「要対応」の中身（views.js の turnItems） */
interface TurnItems { goals: string[]; promote: string[]; leaves: string[]; count: number }
/** お知らせの行。seen は前に開いたときに見た物 */
interface SeenRow { seen: boolean; html: string }
/** お知らせの完了の束 */
interface InboxGroup { name: string; list: InboxItem[]; fresh: number }
/** 覚えたお知らせの印。marks は鍵 → SEEN か CLEARED */
interface InboxMarks { since: number | null; marks: Record<string, number> }
/** 開いている答えの小窓 */
interface Answering { ask: string; qid: string; sending?: boolean }
/** 送れなかった訳。status は断られたときの HTTP の番号で、つながらなかったときは無い */
interface SendError extends Error { status?: number }
