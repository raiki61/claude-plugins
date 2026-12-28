"""/catchup のページに埋める JSON の形（TypedDict だけ。処理は持たない）。

入力データ（Page）は catchup_page が組み、catchup_html の save_data が書き、`catchup.py --render` が読み直して雛形に流し込む。
全体は PageData（入力データ・AI が書いたフィールド・指したコード）。読むのは雛形の JS（attention/templates/catchup/*.js）で、JS の側の型
attention/templates/catchup/page-data.d.ts は、ここから scripts/js-types.sh が作る。形を変えたら
`bash scripts/js-types.sh --write` で作り直し、同じ commit に入れる（作り直し忘れと、JS の側の読み違いは scripts/js-types.sh が赤にする）。
無いことの有る鍵は、total=False の元の型に分けて書く（動かす下限の Python 3.9 に NotRequired が無い）。
"""

from __future__ import annotations

from typing import Literal, Optional, TypedDict, Union

LocalKind = Literal["commit", "range", "local"]             # ローカルの git だけの件
PageKind = Literal["pr", "issue", "commit", "range", "local"]
TurnKind = Literal["mine", "wait", "done", "none"]
Tone = Literal["ok", "warn", "bad", "mine", "neutral"]      # 札の色
StatusKey = Literal["labels", "assignees", "threads", "ci", "approval", "merge", "base", "suggested"]
ViewId = Literal["since", "all", "local", "ahead"]
Cat = Literal["spoken", "push", "event"]                    # 出来事の種別（意味は catchup_events の SPOKEN・PUSH・EVENT）
AnchorKind = Literal["mine", "handover", "created", ""]     # 時系列の起点。ローカルの件は起点が無く ""


class Turn(TypedDict):
    """ターンの札。"""
    kind: TurnKind
    label: str
    reasons: list[str]
    detail: str


class _HeadExtra(TypedDict, total=False):
    oid: str  # PR の先頭の版。差分の外のファイルを描くときに読む


class Head(_HeadExtra):
    """件の見出し。files・additions・deletions は、GitHub の PR でなければ None。"""
    kind: PageKind
    ref: str
    title: str
    url: str
    state: str
    draft: bool
    author: str
    role: str
    turn: Turn
    files: int | None
    additions: int | None
    deletions: int | None
    notes: list[str]


class PageEvent(TypedDict):
    """時系列の出来事 1 つ。sha は push だけが持ち、ほかは空。"""
    when: str
    min: int
    who: str
    kind: str
    cat: Cat
    sha: str
    text: str


class Status(TypedDict):
    """止めているものの 1 行。"""
    key: StatusKey
    label: str
    value: str
    tone: Tone


class Closes(TypedDict):
    """この PR が閉じる issue。"""
    number: int
    state: str
    title: str


class Stacked(TypedDict):
    """この PR の上に積む PR。"""
    number: int
    title: str


class RefLine(TypedDict):
    """ほかの件からの参照 1 行。"""
    when: str
    text: str


class Links(TypedDict):
    """つながる件。"""
    closes: list[Closes]
    stacked: list[Stacked]
    refs: list[RefLine]


class Said(TypedDict):
    """スレッドでの自分の最後の発言。"""
    when: str
    quote: str


class PageThread(TypedDict):
    """指摘のスレッド 1 つ。line は GitHub が行を持たなければ None、excerpt は抜粋を作れなければ None、
    changed は前回の基準を置けなければ None。"""
    path: str
    line: int | None
    left: bool
    my_turn: bool
    side_last: str | None
    owes: list[str]
    outdated: bool
    who: str
    when: str
    quote: str
    mine: Said | None
    href: str
    excerpt: str | None
    changed: bool | None


class CiFailure(TypedDict):
    """赤いチェック 1 つ。log は落ちた step のログの末尾の行（取れなければ None で、訳は note）。"""
    name: str
    url: str
    log: list[str] | None
    note: str


# del は予約語なので、class の形では書けない
FileRow = TypedDict("FileRow", {"path": str, "add": int, "del": int, "anchor": str, "since": bool})


class _ViewExtra(TypedDict, total=False):
    sha: str    # 前回からの見え方だけが持つ
    label: str


class View(_ViewExtra):
    """差分の 1 つの見え方（前回から・PR 全体・未コミットなど）。"""
    id: ViewId
    name: str
    text: str
    url: str
    note: str
    files: list[FileRow]


class Page(TypedDict):
    """ページの入力データ。"""
    schema: int
    kind: PageKind
    page: str
    repo: str
    generated: str
    head: Head
    anchor: AnchorKind
    anchor_label: str
    mine: PageEvent | None
    events: list[PageEvent]
    status: list[Status]
    links: Links
    unseen: list[str]
    threads: list[PageThread]
    ci: list[CiFailure]
    views: list[View]
    scale: str
    local: str


class IndexEntry(TypedDict):
    """index の 1 行。ページの頭にも同じ形で埋める。"""
    page: str
    repo: str
    ref: str
    title: str
    turn: str
    turn_kind: str
    next: str
    updated: str


class _CodeBlockExtra(TypedDict, total=False):
    anchor: str    # 差分の中の file だけが持つ
    outside: bool  # 差分の外の file だけが持つ


class CodeBlock(_CodeBlockExtra):
    """指したコードの差分 1 つ。"""
    path: str
    text: str


class PageCode(TypedDict):
    """変更点と図が指すコード。nodes は「図の番号.箱の id」、edges は「図の番号.線の番号」が鍵。"""
    points: list[list[CodeBlock]]
    nodes: dict[str, list[CodeBlock]]
    edges: dict[str, list[CodeBlock]]


# ---- AI が書くフィールド。検査（catchup_fields・catchup_figure）を通った後の形で、検査の決まりを替えたらここも替える ----
Phase = Literal["before", "after"]  # 変更前だけ・変更後だけに在る物の印
Mark = Literal["good", "bad"]       # AI が付ける色
MaybeText = Optional[str]           # 書かなくてもよい字。null と書いても検査を通る


class _CodeRefExtra(TypedDict, total=False):
    find: str


class PageCodeRef(_CodeRefExtra):
    """変更点・箱・線が指すコード 1 つ。"""
    path: str


class Term(TypedDict):
    """このセクションの語。"""
    term: str
    means: str


class _PointExtra(TypedDict, total=False):
    before: MaybeText
    code: list[PageCodeRef]
    group: MaybeText


class Point(_PointExtra):
    """変更点 1 つ。"""
    title: str
    after: str


class _PointsExtra(TypedDict, total=False):
    caption: MaybeText


class Points(_PointsExtra):
    """変えたこと。"""
    items: list[Point]


# in は予約語なので、class の形では書けない
_Marked = TypedDict("_Marked", {"in": Phase, "tone": Mark}, total=False)


class _Caption(TypedDict, total=False):
    caption: MaybeText


class Named(TypedDict):
    """囲み・役者・担い手。"""
    id: str
    text: str


class _GraphFieldExtra(_Marked, total=False):
    type: MaybeText
    was: MaybeText


class GraphField(_GraphFieldExtra):
    """箱の中に並べる列 1 つ。"""
    name: str


class _GraphNodeExtra(_Marked, total=False):
    was: MaybeText
    sub: MaybeText
    group: str
    points: list[int]
    code: list[PageCodeRef]
    fields: list[GraphField]


class GraphNode(_GraphNodeExtra):
    """箱。"""
    id: str
    text: str


# from は予約語なので、class の形では書けない
_Ends = TypedDict("_Ends", {"from": str, "to": str})


class GraphEdge(_Marked, _Ends, total=False):
    """線。"""
    text: MaybeText
    dashed: bool
    points: list[int]
    code: list[PageCodeRef]


class _GraphFrameExtra(TypedDict, total=False):
    nodes: list[str]
    edges: list[str]


class GraphFrame(_GraphFrameExtra):
    """コマ送りのコマ 1 つ。edges は "from>to"。"""
    text: str


class _GraphFigureExtra(_Caption, total=False):
    dir: Literal["LR", "TB"]
    groups: list[Named]
    edges: list[GraphEdge]
    play: Optional[list[GraphFrame]]


class GraphFigure(_GraphFigureExtra):
    """箱と線の図。"""
    kind: Literal["graph"]
    nodes: list[GraphNode]


class SequenceStep(_Marked, _Ends):
    """やり取り 1 つ。"""
    text: str


class _PlayFlag(_Caption, total=False):
    play: bool


class SequenceFigure(_PlayFlag):
    """役者の間のやり取りの図。"""
    kind: Literal["sequence"]
    actors: list[Named]
    steps: list[SequenceStep]


class _CompareRowExtra(TypedDict, total=False):
    before: str
    after: str
    tone: Mark


class CompareRow(_CompareRowExtra):
    """値の前後 1 行。before か after の少なくとも一方が在る。"""
    name: str


class CompareFigure(_Caption):
    """値の前後の図。"""
    kind: Literal["compare"]
    rows: list[CompareRow]


ScreenType = Literal["heading", "text", "field", "textarea", "select", "radio", "checkbox", "toggle", "button", "tabs", "list", "alert"]


class _ScreenItemExtra(_Marked, total=False):
    label: MaybeText
    value: MaybeText
    hint: MaybeText
    was: MaybeText
    options: list[str]
    disabled: bool
    primary: bool
    inline: bool


class ScreenItem(_ScreenItemExtra):
    """画面の部品 1 つ。"""
    type: ScreenType


class _ScreenFigureExtra(_Caption, total=False):
    title: MaybeText


class ScreenFigure(_ScreenFigureExtra):
    """画面の見取り図。"""
    kind: Literal["screen"]
    items: list[ScreenItem]


class TableCell(TypedDict, total=False):
    """変わった升。"""
    text: MaybeText
    was: MaybeText
    tone: Mark


class TableRow(_Marked):
    """表の 1 行。"""
    label: str
    cells: list[Union[str, TableCell]]


class TableFigure(_Caption):
    """表。"""
    kind: Literal["table"]
    columns: list[str]
    rows: list[TableRow]


class _StepExtra(_Marked, total=False):
    lane: str
    when: MaybeText
    tag: MaybeText
    note: MaybeText


class Step(_StepExtra):
    """手順の段 1 つ。"""
    text: str


class _StepsFigureExtra(_PlayFlag, total=False):
    lanes: list[Named]


class StepsFigure(_StepsFigureExtra):
    """手順の図。"""
    kind: Literal["steps"]
    steps: list[Step]


class HtmlFigure(_Caption):
    """自由に書く図。"""
    kind: Literal["html"]
    html: str


Figure = Union[GraphFigure, SequenceFigure, CompareFigure, ScreenFigure, TableFigure, StepsFigure, HtmlFigure]


class _PageFieldsExtra(TypedDict, total=False):
    title: MaybeText  # 会話の話題のページだけは、検査が必ず書かせる
    lead: MaybeText
    terms: Optional[list[Term]]
    explain: Optional[list[str]]
    unseen: Optional[list[str]]
    points: Optional[Points]
    figure: Union[Figure, list[Figure], None]


class PageFields(_PageFieldsExtra):
    """AI が書いたフィールド。"""
    headline: str
    where: Union[str, list[str]]
    turn: Union[str, list[str]]
    next: list[str]


class PageData(TypedDict):
    """ページの材料の全部。data は、会話の話題のページなら None。"""
    data: Optional[Page]
    fields: PageFields
    code: PageCode
