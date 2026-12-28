// ページの JS の部品（同じフォルダの *.js）が共有する型。型の検査（scripts/js-types.sh）だけが読み、ページには入らない。
// Python から来る材料の形は page-data.d.ts（catchup_pagetypes から作る）で、ここに置くのは部品の中だけで使う形と、雛形に埋め込んだライブラリ。

type Page = import("./page-data").Page;
type Head = import("./page-data").Head;
type Turn = import("./page-data").Turn;
type PageData = import("./page-data").PageData;
type PageFields = import("./page-data").PageFields;
type PageCode = import("./page-data").PageCode;
type PageEvent = import("./page-data").PageEvent;
type PageThread = import("./page-data").PageThread;
type CiFailure = import("./page-data").CiFailure;
type CodeBlock = import("./page-data").CodeBlock;
type View = import("./page-data").View;
type FileRow = import("./page-data").FileRow;
type Point = import("./page-data").Point;
type Points = import("./page-data").Points;
type Named = import("./page-data").Named;
type GraphField = import("./page-data").GraphField;
type GraphFigure = import("./page-data").GraphFigure;
type GraphNode = import("./page-data").GraphNode;
type GraphEdge = import("./page-data").GraphEdge;
type GraphFrame = import("./page-data").GraphFrame;
type SequenceFigure = import("./page-data").SequenceFigure;
type SequenceStep = import("./page-data").SequenceStep;
type CompareFigure = import("./page-data").CompareFigure;
type ScreenFigure = import("./page-data").ScreenFigure;
type ScreenItem = import("./page-data").ScreenItem;
type TableFigure = import("./page-data").TableFigure;
type TableRow = import("./page-data").TableRow;
type TableCell = import("./page-data").TableCell;
type StepsFigure = import("./page-data").StepsFigure;
type Step = import("./page-data").Step;
type HtmlFigure = import("./page-data").HtmlFigure;
type Figure = GraphFigure | SequenceFigure | CompareFigure | ScreenFigure | TableFigure | StepsFigure | HtmlFigure;

// ── 要素を組む（dom.js） ──
/** el に渡せる子。入れ子の並びでもよく、null と false は飛ばす */
type Kid = Node | string | number | false | null | undefined | readonly Kid[];
type PressEvent = MouseEvent & { target: Element; currentTarget: HTMLElement };
interface Attrs {
  onclick?: (e: PressEvent) => void;
  onkeydown?: (e: KeyboardEvent) => void;
  [name: string]: string | number | boolean | null | undefined | ((e: any) => void);
}
/** el の tag の字から決まる要素の型 */
type ElementOf<T extends string> = T extends keyof HTMLElementTagNameMap ? HTMLElementTagNameMap[T]
  : T extends `svg:${infer S extends keyof SVGElementTagNameMap}` ? SVGElementTagNameMap[S] : HTMLElement;
interface Size { w: number; h: number }
/** 矩形。x・y が真ん中か左上かは、返す関数の説明に書く */
interface Rect extends Size { x: number; y: number }
interface Spot { x: number; y: number }

// ── 図 ──
/** 前後に分けた図の、どちらの枚か。分けない図は null */
type Panel = "before" | "after" | null;
/** 前後の印を持つ物（箱・線・画面の部品・表の行など） */
interface Phased { in?: "before" | "after"; tone?: "good" | "bad"; was?: string | null }
interface PhaseNames { after: string; before: string; was?: readonly [string, string] }
/** 図の箱と線に、鍵（data-nk・data-ek）・指したコード・押せるかを足した物 */
interface Linked { key: string; code: CodeBlock[]; hit: boolean }
type Box = GraphNode & Linked;
type Line = GraphEdge & Linked;
interface Graph { nodes: Box[]; edges: Line[]; groups: Named[]; phased: boolean; panels: Panel[] }
interface GraphSizes { node: Map<string, Size>; label: Size[]; groupName: Map<string, number> }
type LineAt = Rect & { points: Spot[] };
interface GraphLayout {
  box(n: Box): Rect;
  line(e: Line, i: number): LineAt;
  group(gr: Named, ph: Panel): Rect | null;
  height: number;
  span: [number, number];
}
interface PanelParts { nodes: { n: Box; at: Rect }[]; groups: { gr: Named; at: Rect }[]; edges: { e: Line; at: LineAt }[] }
/** 図の形の候補 1 つ（CALC.graphCands） */
interface LayoutCand { k: number; side: boolean; zoom: number; over: number; cost: number }
/** 図の形の名前から、その形の図だけを受け取って描く関数への表 */
type FigureDrawers = { [K in Figure["kind"]]: (F: Extract<Figure, { kind: K }>, room: number) => HTMLElement };
/** 画面の部品の種類ごとの描き方が受け取る物 */
interface ScreenAt { val: string | null | undefined; opts: string[]; lab: HTMLElement | null; hint: HTMLElement | null }

// ── セクション ──
/** 続けて動いた同じ人の出来事の塊（CALC.groupEvents） */
interface EventGroup { who: string; first: string; last: string; lastMin: number; items: PageEvent[]; label: string }
/** 押した所の横の札。anchor は押した所の要素 */
type Pop = HTMLElement & { anchor: Element };

// ── 雛形に埋め込んだライブラリ（使う口だけ） ──
declare const hljs: { highlightElement(e: Element): void };
declare const Diff2HtmlUI: new (target: HTMLElement, diff: string, config: object, highlighter: typeof hljs) => { draw(): void; highlightCode(): void };
interface DagreGraph {
  setGraph(options: object): void;
  setNode(name: string, size: object): void;
  setParent(name: string, group: string): void;
  setEdge(from: string, to: string, label: object, name: string): void;
  node(name: string): Rect;
  edge(from: string, to: string, name: string): { x: number; y: number; points: Spot[] };
  graph(): { width: number; height: number };
}
declare const dagre: { graphlib: { Graph: new (options: object) => DagreGraph }; layout(g: DagreGraph): void };
interface MarkedToken { text: string; raw: string; href: string; tokens: MarkedToken[] }
interface MarkedRenderer { parser: { parseInline(tokens: MarkedToken[]): string } }
interface Marked { use(extension: { renderer: Record<string, (this: MarkedRenderer, tok: MarkedToken) => string> }): Marked; parse(text: string): string }
declare const marked: { Marked: new (options: object) => Marked };
interface Window { hljs?: typeof hljs; dagre?: typeof dagre; marked?: typeof marked }
