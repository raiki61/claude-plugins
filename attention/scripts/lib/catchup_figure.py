"""/catchup のページで AI が書く図（figure）と、変更点・図の箱が指すコード（code）の形を検める部品。

catchup_fields.py から分けた（分け方は attention/docs/code-layout.md）。図の形（graph・sequence・compare・screen・table・
steps・html）ごとの検査と、フィールドの検査（catchup_fields）も使う文字・知らないフィールド・色・前後の印・コードの指し先の
検査（label・keys・tone・phase・code_errors）を持つ。上限の数の正本は仕様書のセクション 7。
"""

from __future__ import annotations

import html
import html.parser
import re
from collections.abc import Callable, Iterable, Sequence, Set
from typing import TypeVar

from catchup_code import CodeRef, DiffFiles, Json, code_ref, pick_hunks  # 同じ lib/ にある

T = TypeVar("T")

TONES = ("good", "bad")
FIGURE_KINDS = ("graph", "sequence", "compare", "screen", "table", "steps", "html")
LABEL_CAP = 40      # 図の箱・線・役者の文字数の上限（箱の幅 200px で 3 行まで）
SUB_CAP = 60        # 箱の下の補足の文字数の上限
EDGE_TEXT_CAP = 18  # 線の文字数の上限（流れるものの名前だけ。細かい形は線を押すと出る札とコードへ。長い文字は図を横に広げて縮めた）
GRAPH_CAPS = {"nodes": 20, "edges": 30, "groups": 6}  # 1 枚で読み切れる数（全部を 1 画面に入れるため）
SEQ_CAPS = {"actors": 6, "steps": 20}
SCREEN_CAP = 24     # 画面の部品の数の上限
SCREEN_TYPES = ("heading", "text", "field", "textarea", "select", "radio", "checkbox", "toggle", "button",
                "tabs", "list", "alert")
TABLE_CAPS = {"columns": 8, "rows": 16}
STEPS_CAPS = {"lanes": 5, "steps": 16}
HTML_CAP = 20000    # 自由に書く図（html）の文字数の上限
PLAY_CAP = 10       # コマ送り（play）のコマの数の上限
PHASES = ("before", "after")  # in: その箱・線が変更前だけ・変更後だけにある
CODE_REF_CAP = 4    # 1 つの変更点・箱に結ぶコードの数の上限


def label(v: object, at: str, cap: int = LABEL_CAP, required: bool = True) -> list[str]:
    if v is None and not required:
        return []
    if not isinstance(v, str) or not v.strip():
        return [f"{at} は空でない文字列にする"]
    if len(v) > cap:
        return [f"{at} は {cap} 文字までにする（今 {len(v)} 文字。長い説明は説明の段落か変更点へ）"]
    return []


def keys(obj: Json, at: str, allowed: Sequence[str]) -> list[str]:
    return [f"{at} に知らないフィールド {k}（使えるフィールドは {'・'.join(allowed)}）" for k in obj if k not in allowed]


def tone(obj: Json, at: str) -> list[str]:
    if "tone" in obj and obj["tone"] not in TONES:
        return [f"{at}.tone は good か bad（色を付けないなら書かない）"]
    return []


def phase(obj: Json, at: str) -> list[str]:
    if "in" in obj and obj["in"] not in PHASES:
        return [f"{at}.in は before（変更前だけにある）か after（変更後だけにある）。両方にあるなら書かない"]
    return []


def _each(items: Iterable[T] | None, at: str, check: Callable[[T, str], list[str]]) -> list[str]:
    """並びの 1 つずつを check(要素, 場所) で見た誤り。items が None（形が違って _list が落とした）なら空。"""
    return [e for i, x in enumerate(items or []) for e in check(x, f"{at}[{i}]")]


def _flags(obj: Json, at: str, names: Sequence[str]) -> list[str]:
    return [f"{at}.{k} は true か false" for k in names if k in obj and not isinstance(obj[k], bool)]


def _ids(items: Sequence[Json], at: str, what: str) -> tuple[list[str], set[str]]:
    errs: list[str] = []
    seen: set[str] = set()
    for i, x in enumerate(items):
        v = x.get("id")
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{at}[{i}].id は空でない文字列にする（{what}を指す名前）")
        elif v in seen:
            errs.append(f"{at}[{i}].id {v} が重なっている")
        else:
            seen.add(v)
    return errs, seen


def _has(ids: Set[str], v: object) -> bool:
    """id の集合に入っているか。文字列でない値（並び・辞書）は set に入れられず TypeError になるので、入っていない扱いにする。"""
    return isinstance(v, str) and v in ids


def _named(items: Sequence[Json] | None, k: str, what: str) -> tuple[list[str], set[str]]:
    """id と text だけを持つもの（囲み・役者・担い手）の並びの誤りと、id の集合。items が None（_list が落とした）なら空。"""
    errs, ids = _ids(items or [], f"figure.{k}", what)
    return errs + _each(items, f"figure.{k}", lambda x, at: keys(x, at, ("id", "text")) + label(x.get("text"), f"{at}.text")), ids


def _list(fig: Json, k: str, at: str, lo: int, hi: int, what: str) -> tuple[list[Json] | None, list[str]]:
    v = fig.get(k, [] if lo == 0 else None)
    if not isinstance(v, list) or not lo <= len(v) <= hi or not all(isinstance(x, dict) for x in v):
        return None, [f"{at}.{k} は {lo}〜{hi} 個の{what}（{{…}}）の並びにする"]
    return v, []


def figure_errors(fig: object, files: DiffFiles | None = None, n_points: int = 0) -> list[str]:
    if not isinstance(fig, dict):
        return ["figure は {\"kind\": …, …}（オブジェクト）か null にする"]
    kind = fig.get("kind")
    if not isinstance(kind, str) or kind not in FIGURE_KINDS:
        return [f"figure.kind は {'・'.join(FIGURE_KINDS)} のどれかにする（形は中身で選ぶ。決まりは skills/catchup/references/explain.md）"]
    errs = label(fig.get("caption"), "figure.caption", cap=200, required=False)
    if kind == "graph":
        return errs + _graph_errors(fig, files, n_points)
    return errs + _KIND_CHECKS[kind](fig)


def _graph_errors(fig: Json, files: DiffFiles | None, n_points: int) -> list[str]:
    errs = keys(fig, "figure", ("kind", "caption", "dir", "groups", "nodes", "edges", "play"))
    if fig.get("dir", "LR") not in ("LR", "TB"):
        errs.append("figure.dir は LR（左から右）か TB（上から下）")
    groups, groups_errs = _list(fig, "groups", "figure", 0, GRAPH_CAPS["groups"], "囲み")
    nodes, nodes_errs = _list(fig, "nodes", "figure", 1, GRAPH_CAPS["nodes"], "箱")
    edges, edges_errs = _list(fig, "edges", "figure", 0, GRAPH_CAPS["edges"], "線")
    group_id_errs, group_ids = _named(groups, "groups", "囲み")
    node_id_errs, node_ids = _ids(nodes or [], "figure.nodes", "箱")
    edge_ids = {f"{e.get('from')}>{e.get('to')}" for e in edges or []}
    return [
        *errs, *groups_errs, *nodes_errs, *edges_errs, *group_id_errs, *node_id_errs,
        *_each(nodes, "figure.nodes", lambda n, at: _graph_node_errors(n, at, group_ids, files, n_points)),
        *_each(edges, "figure.edges", lambda e, at: _graph_edge_errors(e, at, node_ids, files, n_points)),
        *_graph_play_errors(fig.get("play"), node_ids, edge_ids),
    ]


def _graph_node_errors(n: Json, at: str, gids: Set[str], files: DiffFiles | None, n_points: int) -> list[str]:
    errs = keys(n, at, ("id", "text", "was", "sub", "group", "tone", "in", "points", "code", "fields"))
    errs += _node_columns_errors(n.get("fields", []), f"{at}.fields")
    errs += label(n.get("text"), f"{at}.text") + label(n.get("was"), f"{at}.was", required=False)
    errs += label(n.get("sub"), f"{at}.sub", cap=SUB_CAP, required=False) + tone(n, at) + phase(n, at)
    if "was" in n and "in" in n:
        errs.append(f"{at}.was（変更前の文字）は前後の両方にある箱にだけ書く（in と一緒に書かない）")
    if "group" in n and not _has(gids, n["group"]):
        errs.append(f"{at}.group は figure.groups の id のどれか（{'・'.join(sorted(gids)) or 'なし'}）にする")
    errs += _point_refs(n.get("points", []), at, n_points)
    # 増える・消える・変わる箱に番号がないと、押してもコードが開かず、凡例の項も「図の外」になる（付け忘れが起きた）
    if n_points and ("in" in n or "was" in n) and "points" not in n and "code" not in n:
        errs.append(f"{at} はこの PR で増える・消える・変わる箱なので、その変更点の番号を points に書く"
                    "（差分の外で作るものなら \"points\": [] と書いて、コードがないことを示す）")
    return errs + code_errors(n.get("code", []), at, files)


def _node_columns_errors(columns: object, at: str) -> list[str]:
    """箱の中に並べる列（表の項目など）。"""
    if not isinstance(columns, list) or len(columns) > 12 or not all(isinstance(x, dict) for x in columns):
        return [f"{at} は 0〜12 個の列（{{\"name\", \"type\"}}）の並びにする"]
    return _each(columns, at, lambda x, col: [
        *keys(x, col, ("name", "type", "tone", "in", "was")), *label(x.get("name"), f"{col}.name"),
        *label(x.get("type"), f"{col}.type", required=False), *tone(x, col), *phase(x, col),
        *label(x.get("was"), f"{col}.was", required=False)])


def _ends(line: Json, at: str, ids: Set[str], what: str) -> list[str]:
    """線・やり取りの両端（from・to）が、what の id のどれかを指すか。"""
    return [f"{at}.{k} は {what} の id のどれかにする（今 {line.get(k)!r}）" for k in ("from", "to") if not _has(ids, line.get(k))]


def _graph_edge_errors(ed: Json, at: str, nids: Set[str], files: DiffFiles | None, n_points: int) -> list[str]:
    errs = keys(ed, at, ("from", "to", "text", "tone", "in", "dashed", "points", "code")) + _ends(ed, at, nids, "figure.nodes")
    errs += label(ed.get("text"), f"{at}.text", cap=EDGE_TEXT_CAP, required=False) + tone(ed, at) + phase(ed, at)
    errs += _flags(ed, at, ("dashed",))
    # 線も箱と同じく番号とコードを持てる（何を渡すのか・どう通すのかを押して読めるように。2026-10-16）
    errs += _point_refs(ed.get("points", []), at, n_points)
    if n_points and "in" in ed and "points" not in ed and "code" not in ed:
        errs.append(f"{at} はこの PR で増える・消える線なので、その変更点の番号を points に書く"
                    "（差分の外でつなぐものなら \"points\": [] と書いて、コードがないことを示す）")
    return errs + code_errors(ed.get("code", []), at, files)


def _point_refs(pts: object, at: str, n_points: int) -> list[str]:
    if not isinstance(pts, list) or not all(isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= n_points for p in pts):
        return [f"{at}.points は変更点の番号（1〜{n_points}）の並びにする" if n_points
                else f"{at}.points は points.items を書いたときだけ使う"]
    return []


def _graph_play_errors(play: object, nids: Set[str], eids: Set[str]) -> list[str]:
    """コマ送り: コマごとに光らせる箱（id）と線（"from>to"）と一言。動きは機械が付ける（線の上を点が流れる）。"""
    if play is None:
        return []
    if not isinstance(play, list) or not 2 <= len(play) <= PLAY_CAP or not all(isinstance(f, dict) for f in play):
        return [f"figure.play は 2〜{PLAY_CAP} 個のコマ（{{\"text\", \"nodes\", \"edges\"}}）の並びにする"]
    return _each(play, "figure.play", lambda f, at: _frame_errors(f, at, nids, eids))


def _frame_errors(f: Json, at: str, nids: Set[str], eids: Set[str]) -> list[str]:
    """コマ 1 つ。"""
    errs = keys(f, at, ("text", "nodes", "edges")) + label(f.get("text"), f"{at}.text", cap=60)
    ns, es = f.get("nodes", []), f.get("edges", [])
    if not isinstance(ns, list) or not all(_has(nids, n) for n in ns):
        errs.append(f"{at}.nodes は figure.nodes の id の並びにする")
    if not isinstance(es, list) or not all(_has(eids, e) for e in es):
        errs.append(f"{at}.edges は figure.edges の線を \"from>to\" で書いた並びにする（ある線: {'・'.join(sorted(eids)) or 'なし'}）")
    if not ns and not es:
        errs.append(f"{at} は光らせる箱か線を 1 つ以上書く")
    return errs


def _play_flag(fig: Json) -> list[str]:
    if "play" in fig and not isinstance(fig["play"], bool):
        return ["figure.play は true か false（true なら、段を 1 つずつ順に光らせる）"]
    return []


def _sequence_errors(fig: Json) -> list[str]:
    errs = keys(fig, "figure", ("kind", "caption", "actors", "steps", "play")) + _play_flag(fig)
    actors, actors_errs = _list(fig, "actors", "figure", 2, SEQ_CAPS["actors"], "役者")
    steps, steps_errs = _list(fig, "steps", "figure", 1, SEQ_CAPS["steps"], "やり取り")
    id_errs, ids = _named(actors, "actors", "役者")
    return [*errs, *actors_errs, *steps_errs, *id_errs, *_each(steps, "figure.steps", lambda s, at: [
        *keys(s, at, ("from", "to", "text", "tone", "in")), *_ends(s, at, ids, "figure.actors"),
        *label(s.get("text"), f"{at}.text"), *tone(s, at), *phase(s, at)])]


def _screen_errors(fig: Json) -> list[str]:
    items, items_errs = _list(fig, "items", "figure", 1, SCREEN_CAP, "画面の部品")
    return [*keys(fig, "figure", ("kind", "caption", "title", "items")), *label(fig.get("title"), "figure.title", required=False),
            *items_errs, *_each(items, "figure.items", _screen_item_errors)]


def _screen_item_errors(it: Json, at: str) -> list[str]:
    """画面の部品 1 つ。"""
    errs = keys(it, at, ("type", "label", "value", "hint", "options", "was", "in", "tone", "disabled", "primary", "inline"))
    kind = it.get("type")
    if kind not in SCREEN_TYPES:
        errs.append(f"{at}.type は {'・'.join(SCREEN_TYPES)} のどれか")
    errs += label(it.get("label"), f"{at}.label", cap=60, required=kind in ("heading", "field", "textarea", "select", "toggle", "button"))
    for k, cap in (("value", 80), ("hint", 160), ("was", 80)):
        errs += label(it.get(k), f"{at}.{k}", cap=cap, required=False)
    if kind in ("text", "alert") and not (it.get("label") or it.get("value")):
        errs.append(f"{at} は label か value に文を書く")
    errs += _options_errors(it.get("options", []), at) + _flags(it, at, ("disabled", "primary", "inline"))
    if "was" in it and "in" in it:
        errs.append(f"{at}.was（変更前の文字）は前後の両方にある部品にだけ書く")
    return errs + tone(it, at) + phase(it, at)


def _options_errors(opts: object, at: str) -> list[str]:
    if isinstance(opts, list) and len(opts) <= 8 and all(isinstance(o, str) and o.strip() and len(o) <= 30 for o in opts):
        return []
    return [f"{at}.options は 0〜8 個の 30 文字までの文字列にする（選択肢・タブ・一覧の行）"]


def _table_errors(fig: Json) -> list[str]:
    errs = keys(fig, "figure", ("kind", "caption", "columns", "rows"))
    cols = fig.get("columns")
    if not isinstance(cols, list) or not 1 <= len(cols) <= TABLE_CAPS["columns"] or not all(isinstance(c, str) and c.strip() and len(c) <= LABEL_CAP for c in cols):
        return errs + [f"figure.columns は 1〜{TABLE_CAPS['columns']} 個の列の名前（{LABEL_CAP} 文字まで）にする"]
    rows, rows_errs = _list(fig, "rows", "figure", 1, TABLE_CAPS["rows"], "行")
    return errs + rows_errs + _each(rows, "figure.rows", lambda r, at: _table_row_errors(r, at, len(cols)))


def _table_row_errors(r: Json, at: str, n_cols: int) -> list[str]:
    errs = keys(r, at, ("label", "cells", "in", "tone")) + label(r.get("label"), f"{at}.label") + phase(r, at) + tone(r, at)
    cells = r.get("cells")
    if not isinstance(cells, list) or len(cells) != n_cols:
        return errs + [f"{at}.cells は列と同じ {n_cols} 個にする（今 {len(cells) if isinstance(cells, list) else '並びでない'}）"]
    return errs + _each(cells, f"{at}.cells", _table_cell_errors)


def _table_cell_errors(c: object, at: str) -> list[str]:
    if isinstance(c, str):
        return label(c, at, required=False) if c else []  # 空の字は、何も書かないセル
    if not isinstance(c, dict):
        return [f"{at} は文字列か {{\"text\", \"was\", \"tone\"}} にする"]
    return [*keys(c, at, ("text", "was", "tone")), *label(c.get("text"), f"{at}.text", required=False),
            *label(c.get("was"), f"{at}.was", required=False), *tone(c, at)]


def _steps_errors(fig: Json) -> list[str]:
    errs = keys(fig, "figure", ("kind", "caption", "lanes", "steps", "play")) + _play_flag(fig)
    lanes, lanes_errs = _list(fig, "lanes", "figure", 0, STEPS_CAPS["lanes"], "担い手の列")
    id_errs, lane_ids = _named(lanes, "lanes", "担い手")
    steps, steps_errs = _list(fig, "steps", "figure", 1, STEPS_CAPS["steps"], "段")
    return [*errs, *lanes_errs, *id_errs, *steps_errs, *_each(steps, "figure.steps", lambda st, at: _step_errors(st, at, lane_ids))]


def _step_errors(st: Json, at: str, lane_ids: Set[str]) -> list[str]:
    """段 1 つ。"""
    errs = [*keys(st, at, ("text", "lane", "when", "tag", "note", "tone", "in")), *label(st.get("text"), f"{at}.text", cap=60)]
    for k, cap in (("when", 24), ("tag", 12), ("note", 120)):
        errs += label(st.get(k), f"{at}.{k}", cap=cap, required=False)
    errs += tone(st, at) + phase(st, at)
    if lane_ids and not _has(lane_ids, st.get("lane")):
        errs.append(f"{at}.lane は figure.lanes の id のどれか（{'・'.join(sorted(lane_ids))}）にする")
    elif not lane_ids and "lane" in st:
        errs.append(f"{at}.lane は figure.lanes を書いたときだけ使う")
    return errs


# 自由に書く図（figure.kind = html）の、使ってよいタグと属性。スクリプト・外の読み込み・イベント・フォームの送信は止める。
# 止めたいのは「ページの外へ出る・何かを動かす」ことで、見た目（style・SVG・CSS の動き）は自由にさせる
HTML_TAGS = frozenset("""div span p b strong i em small sub sup code pre kbd mark s u br hr wbr h3 h4 h5 h6 ul ol li dl dt dd
table thead tbody tfoot tr th td caption colgroup col section header footer aside figure figcaption details summary
label button input textarea select option fieldset legend progress meter blockquote q abbr time style
svg g path rect circle ellipse line polyline polygon text tspan textPath defs marker lineargradient radialgradient stop
clippath mask pattern symbol title desc animate animatetransform animatemotion mpath set foreignobject""".split())
HTML_ATTRS = frozenset("""class id style title role lang dir hidden tabindex colspan rowspan scope headers type value placeholder
disabled checked selected readonly multiple rows cols size maxlength min max low high optimum open name for
viewbox preserveaspectratio width height x y x1 x2 y1 y2 cx cy r rx ry dx dy d points pathlength transform
fill fill-opacity fill-rule stroke stroke-width stroke-opacity stroke-dasharray stroke-dashoffset stroke-linecap
stroke-linejoin stroke-miterlimit opacity color font-size font-weight font-family font-style text-anchor
dominant-baseline alignment-baseline letter-spacing text-decoration visibility display overflow vector-effect
marker-start marker-mid marker-end markerwidth markerheight markerunits refx refy orient offset stop-color stop-opacity
gradientunits gradienttransform fx fy spreadmethod clip-path clip-rule mask patternunits patterncontentunits
attributename attributetype from to by values keytimes keysplines calcmode dur begin end repeatcount repeatdur fill
additive accumulate rotate keypoints path startoffset method spacing lengthadjust textlength xmlns""".split())
# url(#id) はページの中（SVG の矢印の印・塗りの参照）なので許す。外を指す url( だけを止める
_URL_IN_CSS = re.compile(r"url\s*\(\s*(?!['\"]?\s*#)|@import|expression\s*\(|javascript:", re.I)


class _HtmlCheck(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.errs: list[str] = []
        self.in_style = False

    def _attr(self, tag: str, k: str, v: str | None) -> str | None:
        if k.startswith("on"):
            return f"<{tag}> の {k}（イベント）は使えない。動きは CSS か SVG の animate で書く"
        if k.startswith("aria-") or k.startswith("data-"):
            return None
        if k in ("href", "xlink:href"):
            return None if (v or "").startswith("#") else f"<{tag}> の {k} はページの中（#…）だけ指せる"
        if k not in HTML_ATTRS:
            return f"<{tag}> の属性 {k} は使えない"
        if v and _URL_IN_CSS.search(v):
            return f"<{tag}> の {k} に url( / @import / javascript: は書けない（外を読まない）"
        return None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in HTML_TAGS:
            self.errs.append(f"<{tag}> は使えない（スクリプト・外の読み込み・フォームの送信を止めるため）")
        for k, v in attrs:
            e = self._attr(tag, k, v)
            if e:
                self.errs.append(e)
        self.in_style = tag == "style"

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag: str) -> None:
        self.in_style = False

    def handle_data(self, data: str) -> None:
        if self.in_style and _URL_IN_CSS.search(data):
            self.errs.append("<style> に url( / @import / expression( / javascript: は書けない（外を読まない）")


def html_errors(text: object) -> list[str]:
    """自由に書く図の HTML を確かめる。直す所を返す（空なら通った）。直さずに消すことはしない——黙って削ると
    描いた本人が気づかず、図が欠ける。"""
    if not isinstance(text, str) or not text.strip():
        return ["figure.html は空でない文字列にする（HTML か <svg>…</svg>）"]
    if len(text) > HTML_CAP:
        return [f"figure.html は {HTML_CAP} 文字までにする（今 {len(text)} 文字）"]
    chk = _HtmlCheck()
    try:
        chk.feed(text)
        chk.close()
    except Exception as e:  # noqa: BLE001 — 読めない HTML は直させる
        return [f"figure.html を HTML として読めない（{e}）"]
    return ["figure.html: " + e for e in dict.fromkeys(chk.errs)][:12]


def _html_figure_errors(fig: Json) -> list[str]:
    return keys(fig, "figure", ("kind", "caption", "html")) + html_errors(fig.get("html"))


def _compare_errors(fig: Json) -> list[str]:
    errs = keys(fig, "figure", ("kind", "caption", "rows"))
    rows = fig.get("rows")
    if not isinstance(rows, list) or not rows:
        return errs + ["figure.rows（kind が compare）は 1 つ以上の行（{\"name\", \"before\", \"after\"}）の並びにする"]
    return errs + _each(rows, "figure.rows", _compare_row_errors)


def _compare_row_errors(r: object, at: str) -> list[str]:
    if not isinstance(r, dict):
        return [f"{at} は {{\"name\", \"before\", \"after\"}}（オブジェクト）にする"]
    errs = keys(r, at, ("name", "before", "after", "tone")) + tone(r, at)
    name = r.get("name")
    if not isinstance(name, str) or not name.strip():
        errs.append(f"{at}.name は空でない文字列にする（比べるものの名前）")
    sides = [r[k] for k in ("before", "after") if k in r]
    errs += [f"{at}.{k} は文字列にする（なかった・なくなったなら書かない）" for k in ("before", "after")
             if k in r and not isinstance(r[k], str)]
    if not any(isinstance(v, str) and v.strip() for v in sides):
        errs.append(f"{at} は before か after の少なくとも一方を書く")
    return errs


# 図の形ごとの検査。graph だけは、差分のファイルと変更点の数も見るので figure_errors が直に呼ぶ
_KIND_CHECKS: dict[str, Callable[[Json], list[str]]] = {"sequence": _sequence_errors, "compare": _compare_errors, "screen": _screen_errors, "table": _table_errors,
                "steps": _steps_errors, "html": _html_figure_errors}


def code_errors(code: object, at: str, files: DiffFiles | None) -> list[str]:
    if not isinstance(code, list) or len(code) > CODE_REF_CAP:
        return [f"{at}.code は 0〜{CODE_REF_CAP} 個の {{\"path\", \"find\"}} の並びにする"]
    return _each(code, f"{at}.code", lambda ref, where: _ref_errors(ref, where, files))


def _ref_errors(raw: object, at: str, files: DiffFiles | None) -> list[str]:
    """コードの指し先 1 つ。files がなければ（描く入力データなしの検査）形だけを見る。"""
    ref = code_ref(raw)
    if not isinstance(raw, dict) or ref is None:
        return [f"{at} は {{\"path\": \"…\"}} の形にする（path は差分の file の path）"]
    errs = _ref_shape_errors(raw, at)
    if errs or files is None:
        return errs
    f = files.by_path.get(ref.path)
    if f is None:
        return _outside_ref_errors(ref, at, files)
    if not pick_hunks(f, ref.find):
        return [f"{at} に当たる変更の塊がない（find の {ref.find!r} が {ref.path} の差分にない）"]
    return []


def _ref_shape_errors(raw: Json, at: str) -> list[str]:
    # 行番号では指さない。行を知るには差分のコードブロックまで読むことになり、読む量が 1 件 4 万〜6 万文字増える（2026-10-16 実測）。
    # 関数・テスト・設定の名前は、もともと読む骨組みに出ているので、それで指す
    errs = keys(raw, at, ("path", "find"))
    find = raw.get("find")
    if "find" in raw and (not isinstance(find, str) or not find.strip()):
        errs.append(f"{at}.find は差分の中にある空でない文字列にする")
    return errs


def _outside_ref_errors(ref: CodeRef, at: str, files: DiffFiles) -> list[str]:
    """差分の外のファイル（この PR で変えていない受け先の API の形など）は、PR の先頭の版で find を探す。"""
    path, find = ref.path, ref.find
    if not files.read or find is None:
        return [f"{at}.path {path} は差分にない（差分の file: {'・'.join(sorted(files.by_path)) or 'なし'}。"
                "変えていない file を指すなら find も書く。PR の先頭の版から読む）"]
    got = files.read(path)
    if got is None:
        return [f"{at}.path {path} は差分になく、PR の先頭の版でも読めない"]
    if not any(find in x for x in got):
        return [f"{at}.find {find!r} は {path}（差分の外。PR の先頭の版）にない"]
    return []
