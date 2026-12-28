// scripts/js-types.sh が attention/scripts/lib/catchup_pagetypes.py の PageData から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * ページの材料の全部。data は、会話の話題のページなら None。
 */
export interface PageData {
  data: Page | null;
  fields: PageFields;
  code: PageCode;
}
/**
 * ページの入力データ。
 */
export interface Page {
  schema: number;
  kind: "pr" | "issue" | "commit" | "range" | "local";
  page: string;
  repo: string;
  generated: string;
  head: Head;
  anchor: "mine" | "handover" | "created" | "";
  anchor_label: string;
  mine: PageEvent | null;
  events: PageEvent[];
  status: Status[];
  links: Links;
  unseen: string[];
  threads: PageThread[];
  ci: CiFailure[];
  views: View[];
  scale: string;
  local: string;
}
/**
 * 件の見出し。files・additions・deletions は、GitHub の PR でなければ None。
 */
export interface Head {
  oid?: string;
  kind: "pr" | "issue" | "commit" | "range" | "local";
  ref: string;
  title: string;
  url: string;
  state: string;
  draft: boolean;
  author: string;
  role: string;
  turn: Turn;
  files: number | null;
  additions: number | null;
  deletions: number | null;
  notes: string[];
}
/**
 * ターンの札。
 */
export interface Turn {
  kind: "mine" | "wait" | "done" | "none";
  label: string;
  reasons: string[];
  detail: string;
}
/**
 * 時系列の出来事 1 つ。sha は push だけが持ち、ほかは空。
 */
export interface PageEvent {
  when: string;
  min: number;
  who: string;
  kind: string;
  cat: "spoken" | "push" | "event";
  sha: string;
  text: string;
}
/**
 * 止めているものの 1 行。
 */
export interface Status {
  key: "labels" | "assignees" | "threads" | "ci" | "approval" | "merge" | "base" | "suggested";
  label: string;
  value: string;
  tone: "ok" | "warn" | "bad" | "mine" | "neutral";
}
/**
 * つながる件。
 */
export interface Links {
  closes: Closes[];
  stacked: Stacked[];
  refs: RefLine[];
}
/**
 * この PR が閉じる issue。
 */
export interface Closes {
  number: number;
  state: string;
  title: string;
}
/**
 * この PR の上に積む PR。
 */
export interface Stacked {
  number: number;
  title: string;
}
/**
 * ほかの件からの参照 1 行。
 */
export interface RefLine {
  when: string;
  text: string;
}
/**
 * 指摘のスレッド 1 つ。line は GitHub が行を持たなければ None、excerpt は抜粋を作れなければ None、
 * changed は前回の基準を置けなければ None。
 */
export interface PageThread {
  path: string;
  line: number | null;
  left: boolean;
  my_turn: boolean;
  side_last: string | null;
  owes: string[];
  outdated: boolean;
  who: string;
  when: string;
  quote: string;
  mine: Said | null;
  href: string;
  excerpt: string | null;
  changed: boolean | null;
}
/**
 * スレッドでの自分の最後の発言。
 */
export interface Said {
  when: string;
  quote: string;
}
/**
 * 赤いチェック 1 つ。log は落ちた step のログの末尾の行（取れなければ None で、訳は note）。
 */
export interface CiFailure {
  name: string;
  url: string;
  log: string[] | null;
  note: string;
}
/**
 * 差分の 1 つの見え方（前回から・PR 全体・未コミットなど）。
 */
export interface View {
  sha?: string;
  label?: string;
  id: "since" | "all" | "local" | "ahead";
  name: string;
  text: string;
  url: string;
  note: string;
  files: FileRow[];
}
export interface FileRow {
  path: string;
  add: number;
  del: number;
  anchor: string;
  since: boolean;
}
/**
 * AI が書いたフィールド。
 */
export interface PageFields {
  title?: string | null;
  lead?: string | null;
  terms?: Term[] | null;
  explain?: string[] | null;
  unseen?: string[] | null;
  points?: Points | null;
  figure?:
    | GraphFigure
    | SequenceFigure
    | CompareFigure
    | ScreenFigure
    | TableFigure
    | StepsFigure
    | HtmlFigure
    | (GraphFigure | SequenceFigure | CompareFigure | ScreenFigure | TableFigure | StepsFigure | HtmlFigure)[]
    | null;
  headline: string;
  where: string | string[];
  turn: string | string[];
  next: string[];
}
/**
 * このセクションの語。
 */
export interface Term {
  term: string;
  means: string;
}
/**
 * 変えたこと。
 */
export interface Points {
  caption?: string | null;
  items: Point[];
}
/**
 * 変更点 1 つ。
 */
export interface Point {
  before?: string | null;
  code?: PageCodeRef[];
  group?: string | null;
  title: string;
  after: string;
}
/**
 * 変更点・箱・線が指すコード 1 つ。
 */
export interface PageCodeRef {
  find?: string;
  path: string;
}
/**
 * 箱と線の図。
 */
export interface GraphFigure {
  caption?: string | null;
  dir?: "LR" | "TB";
  groups?: Named[];
  edges?: GraphEdge[];
  play?: GraphFrame[] | null;
  kind: "graph";
  nodes: GraphNode[];
}
/**
 * 囲み・役者・担い手。
 */
export interface Named {
  id: string;
  text: string;
}
/**
 * 線。
 */
export interface GraphEdge {
  in?: "before" | "after";
  tone?: "good" | "bad";
  from: string;
  to: string;
  text?: string | null;
  dashed?: boolean;
  points?: number[];
  code?: PageCodeRef[];
}
/**
 * コマ送りのコマ 1 つ。edges は "from>to"。
 */
export interface GraphFrame {
  nodes?: string[];
  edges?: string[];
  text: string;
}
/**
 * 箱。
 */
export interface GraphNode {
  in?: "before" | "after";
  tone?: "good" | "bad";
  was?: string | null;
  sub?: string | null;
  group?: string;
  points?: number[];
  code?: PageCodeRef[];
  fields?: GraphField[];
  id: string;
  text: string;
}
/**
 * 箱の中に並べる列 1 つ。
 */
export interface GraphField {
  in?: "before" | "after";
  tone?: "good" | "bad";
  type?: string | null;
  was?: string | null;
  name: string;
}
/**
 * 役者の間のやり取りの図。
 */
export interface SequenceFigure {
  caption?: string | null;
  play?: boolean;
  kind: "sequence";
  actors: Named[];
  steps: SequenceStep[];
}
/**
 * やり取り 1 つ。
 */
export interface SequenceStep {
  in?: "before" | "after";
  tone?: "good" | "bad";
  from: string;
  to: string;
  text: string;
}
/**
 * 値の前後の図。
 */
export interface CompareFigure {
  caption?: string | null;
  kind: "compare";
  rows: CompareRow[];
}
/**
 * 値の前後 1 行。before か after の少なくとも一方が在る。
 */
export interface CompareRow {
  before?: string;
  after?: string;
  tone?: "good" | "bad";
  name: string;
}
/**
 * 画面の見取り図。
 */
export interface ScreenFigure {
  caption?: string | null;
  title?: string | null;
  kind: "screen";
  items: ScreenItem[];
}
/**
 * 画面の部品 1 つ。
 */
export interface ScreenItem {
  in?: "before" | "after";
  tone?: "good" | "bad";
  label?: string | null;
  value?: string | null;
  hint?: string | null;
  was?: string | null;
  options?: string[];
  disabled?: boolean;
  primary?: boolean;
  inline?: boolean;
  type:
    | "heading"
    | "text"
    | "field"
    | "textarea"
    | "select"
    | "radio"
    | "checkbox"
    | "toggle"
    | "button"
    | "tabs"
    | "list"
    | "alert";
}
/**
 * 表。
 */
export interface TableFigure {
  caption?: string | null;
  kind: "table";
  columns: string[];
  rows: TableRow[];
}
/**
 * 表の 1 行。
 */
export interface TableRow {
  in?: "before" | "after";
  tone?: "good" | "bad";
  label: string;
  cells: (string | TableCell)[];
}
/**
 * 変わった升。
 */
export interface TableCell {
  text?: string | null;
  was?: string | null;
  tone?: "good" | "bad";
}
/**
 * 手順の図。
 */
export interface StepsFigure {
  caption?: string | null;
  play?: boolean;
  lanes?: Named[];
  kind: "steps";
  steps: Step[];
}
/**
 * 手順の段 1 つ。
 */
export interface Step {
  in?: "before" | "after";
  tone?: "good" | "bad";
  lane?: string;
  when?: string | null;
  tag?: string | null;
  note?: string | null;
  text: string;
}
/**
 * 自由に書く図。
 */
export interface HtmlFigure {
  caption?: string | null;
  kind: "html";
  html: string;
}
/**
 * 変更点と図が指すコード。nodes は「図の番号.箱の id」、edges は「図の番号.線の番号」が鍵。
 */
export interface PageCode {
  points: CodeBlock[][];
  nodes: {
    [k: string]: CodeBlock[];
  };
  edges: {
    [k: string]: CodeBlock[];
  };
}
/**
 * 指したコードの差分 1 つ。
 */
export interface CodeBlock {
  anchor?: string;
  outside?: boolean;
  path: string;
  text: string;
}
