"""/catchup のページに埋める JSON の形（TypedDict だけ。処理は持たない）。

入力データ（Page）は catchup_page が組み、catchup_html の save_data が書き、`catchup.py --render` が読み直して雛形に流し込む。
読むのは雛形の JS（attention/templates/catchup/*.js）なので、鍵の名前はここと JS で揃える。無いことの有る鍵は、total=False の
元の型に分けて書く（動かす下限の Python 3.9 に NotRequired が無い）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from catchup_events import Cat

LocalKind = Literal["commit", "range", "local"]             # ローカルの git だけの件
PageKind = Literal["pr", "issue", "commit", "range", "local"]
TurnKind = Literal["mine", "wait", "done", "none"]
Tone = Literal["ok", "warn", "bad", "mine", "neutral"]      # 札の色
StatusKey = Literal["labels", "assignees", "threads", "ci", "approval", "merge", "base", "suggested"]
ViewId = Literal["since", "all", "local", "ahead"]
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
