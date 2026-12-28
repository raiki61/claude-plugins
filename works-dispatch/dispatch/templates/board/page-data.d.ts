// scripts/js-types.sh が works-dispatch/dispatch/taskcore/pagetypes.py の Page から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * ページに渡す JSON の全体。
 */
export interface Page {
  schema: number;
  made: number;
  turn: Turn;
  goals: GoalEntry[];
  tracking: Tracking;
  areas: AreaEntry[];
  unsorted: AskEntry[];
  done: Done;
  inbox: InboxItem[];
  inboxes: InboxRef[];
  notes: string[];
}
/**
 * 「要対応」のセクション。
 */
export interface Turn {
  asks: AskEntry[];
  goals: GoalEntry[];
  promote: PromoteEntry[];
}
/**
 * タスクの項目。
 */
export interface AskEntry {
  id: string;
  title: string | null;
  state: "working" | "input_required" | "completed" | "canceled" | "failed";
  own: "working" | "input_required" | "completed" | "canceled" | "failed";
  below: {
    [k: string]: number;
  };
  company: string | null;
  updated: number | null;
  closed: number | null;
  questions: OpenQuestion[];
  why: string | null;
  files: FileRef[];
  area: string | null;
  key: string;
  children: AskEntry[];
}
/**
 * 閉じていない持ち主の問い 1 つ。
 */
export interface OpenQuestion {
  id: string;
  deliver: string;
  n: number;
  kind: "choose" | "confirm";
  severity: "P0" | "P1" | "P2";
  text: string | null;
  since: number | null;
  at: number | null;
  after: Answered | null;
  forgot: Acted | null;
  reply: string | null;
}
/**
 * 前に答えた問い（answered_before）。
 */
export interface Answered {
  id: string;
  text: string | null;
  settled: number | null;
}
/**
 * 閉じ忘れの疑いの訳（forgotten）。
 */
export interface Acted {
  how: "ask" | "for" | "note";
  what: string;
  id: string | null;
  at: number | null;
}
/**
 * /text が出してよいファイル 1 つ（files_of）。
 */
export interface FileRef {
  from: string | null;
  kind: "ask" | "deliver";
  id: string | null;
  at: number | null;
  path: string;
  to: string | null;
}
/**
 * 目標の項目。
 */
export interface GoalEntry {
  id: string;
  title: string | null;
  summary: string | null;
  done_when: string | null;
  source: "owner" | "ai";
  status: "active" | "paused" | "retired" | "completed";
  momentum: ("on_track" | "at_risk" | "behind") | null;
  momentum_note: string | null;
  due: string | null;
  order: number | null;
  created: number;
  closed: number | null;
  latest_update: Update | null;
  asks: AskEntry[];
  children: GoalEntry[];
}
/**
 * 目標の進みの一言（goal_update の行）。
 */
export interface Update {
  id: string | null;
  at: number;
  summary: string | null;
  ask: string | null;
  by: RowParty | string | null;
}
/**
 * 行の from・to・by・boss・cause_boss（だれが・どこで）。行の種類で在るフィールドが違う。
 */
export interface RowParty {
  company?: string;
  name?: string | null;
  role?: string | null;
  branch?: string | null;
  session?: string | null;
  account?: string | null;
  pane?: string | null;
  place?: string;
  path?: string | null;
  root?: string;
  wake?: string | null;
  inbox?: string | null;
  ask?: string;
  former?: string[];
  names?: string[];
  head?: boolean | null;
  attrs?: {
    [k: string]: string;
  };
  pos?: number | null;
  end?: number;
}
/**
 * 目標に上げる候補。count は割り振ったタスクの数。
 */
export interface PromoteEntry {
  id: string;
  title: string | null;
  summary: string | null;
  done_when: string | null;
  source: "owner" | "ai";
  status: "active" | "paused" | "retired" | "completed";
  momentum: ("on_track" | "at_risk" | "behind") | null;
  momentum_note: string | null;
  due: string | null;
  order: number | null;
  created: number;
  closed: number | null;
  latest_update: Update | null;
  asks: AskEntry[];
  children: GoalEntry[];
  count: number;
}
/**
 * AI が追っている物。
 */
export interface Tracking {
  count: number;
  goals: GoalEntry[];
}
/**
 * 領域のセクション 1 つ。
 */
export interface AreaEntry {
  id: string;
  title: string | null;
  summary: string | null;
  status: "active" | "archived";
  asks: AskEntry[];
  last_done: ClosedAsk | null;
}
/**
 * 閉じた時刻を足したタスクの項目。
 */
export interface ClosedAsk {
  id: string;
  title: string | null;
  state: "working" | "input_required" | "completed" | "canceled" | "failed";
  own: "working" | "input_required" | "completed" | "canceled" | "failed";
  below: {
    [k: string]: number;
  };
  company: string | null;
  updated: number | null;
  closed: number | null;
  questions: OpenQuestion[];
  why: string | null;
  files: FileRef[];
  area: string | null;
  key: string;
  children: AskEntry[];
  at: number | null;
}
/**
 * 「完了」のセクション。total は切る前の件数。
 */
export interface Done {
  items: (DoneAsk | DoneGoal)[];
  total: number;
}
/**
 * 「完了」のセクションのタスク（type は ask）。
 */
export interface DoneAsk {
  id: string;
  title: string | null;
  state: "working" | "input_required" | "completed" | "canceled" | "failed";
  own: "working" | "input_required" | "completed" | "canceled" | "failed";
  below: {
    [k: string]: number;
  };
  company: string | null;
  updated: number | null;
  closed: number | null;
  questions: OpenQuestion[];
  why: string | null;
  files: FileRef[];
  area: string | null;
  key: string;
  children: AskEntry[];
  at: number | null;
  type: "ask";
}
/**
 * 「完了」のセクションの目標（type は goal）。
 */
export interface DoneGoal {
  type: "goal";
  id: string;
  title: string | null;
  source: "owner" | "ai";
  status: "active" | "paused" | "retired" | "completed";
  parent: string | null;
  due: string | null;
  closed: number | null;
  at: number | null;
}
/**
 * お知らせ 1 件（views._Derived.inbox）。
 */
export interface InboxItem {
  key: string;
  kind: "input_required" | "completed";
  id: string;
  title: string | null;
  company: string | null;
  at: number | null;
  group: string | null;
  note: string | null;
}
/**
 * 読んだ受信箱 1 つ。
 */
export interface InboxRef {
  path: string;
  company: string | null;
}
