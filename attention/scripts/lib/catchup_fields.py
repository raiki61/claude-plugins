"""/catchup のページで AI が書くフィールド（headline・where・turn・next・unseen・explain・figure など）の形を検める部品。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。呼び手は catchup_html の
validate_fields の名前で読む。図（figure）の形の検査と、文字・コードの指し先の検査は catchup_figure に在る。
上限の数の正本は仕様書のセクション 7。
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from catchup_code import DiffFiles, Json, ReadLines, diff_files  # 同じ lib/ にある
import catchup_figure

if TYPE_CHECKING:
    from catchup_pagetypes import Page

NEXT_CAP = 6        # 次の一手の数の上限
FACT_CAP = 4        # 前回から（where）・止めているもの（turn）の項の数の上限
FACT_TEXT_CAP = 60  # その 1 項の文字数（1 文 1 事実）
HEADLINE_CAP = 60   # いまのターンの一言の文字数（番号と件名はページの頭に出るので書かない）
NEXT_TEXT_CAP = 60  # 次にやることの 1 項の文字数
EXPLAIN_CAP = 6     # 説明の段落の上限（前提・背景・変更 1〜2・一般の構造との違い・使う側。初見向けに詳しく書くので 5〜6 つ）


FIELD_KEYS = ("headline", "where", "turn", "next", "unseen", "lead", "terms", "explain", "figure", "points", "title")
FIGURE_CAP = 3      # 1 件に描く図の数の上限（形の違う図を並べるため）
LEAD_CAP = 120      # ひとことの文字数の上限（1 文で読める長さ）
TERMS_CAP = 16      # 語の一覧の上限（このリポジトリ・この件の中でしか通じない語。文の中に括弧で定義を足すと 1 文が長くなる）
POINT_CAP = 10      # 変更点の数の上限（1 点は題・前・後の短い文。作者の本文の表を丸ごと写さない）
POINT_TITLE_CAP = 30  # 変更点の題の文字数（何がどう変わるかの一言）
POINT_TEXT_CAP = 80   # 変更点の前・後の文字数（1 文。長いと横に並べた 2 枚を見比べられない。2026-10-16 は後の中央が 90 文字で「頭に入らない」と言われた）


@dataclasses.dataclass(frozen=True)
class Fields:
    """AI が書いたフィールドのうち、ページの置き場・index の行・1 行の要約が読む物（書いていなければ空）。next_step は次の一手の先頭。"""
    title: str
    next_step: str


def parse_fields(raw: Json) -> Fields:
    """validate_fields を通ったフィールドを読む。"""
    title, steps = raw.get("title"), raw.get("next")
    first = steps[0] if isinstance(steps, list) and steps else None
    return Fields(title=title if isinstance(title, str) else "", next_step=first if isinstance(first, str) else "")


def validate_fields(obj: object, need_title: bool = False, data: Page | None = None, read: ReadLines | None = None) -> list[str]:
    """AI が書いたフィールドを確かめる。直す所を日本語で 1 件 1 行に並べて返す（空なら通った）。
    data（描く入力データ）を渡すと、変更点（points）と図の箱が指すコードが差分の中にあるかも確かめる。"""
    if not isinstance(obj, dict):
        return ["フィールドの JSON は {…}（オブジェクト）にする"]
    files = diff_files(data, read) if data is not None else None
    points = obj.get("points")
    return [
        *(f"知らないフィールド {k}（使えるフィールドは {'・'.join(FIELD_KEYS)}）" for k in obj if k not in FIELD_KEYS),
        *_text(obj, "headline"),
        *_too_long(obj.get("headline"), "headline", HEADLINE_CAP, "。番号と件名はページの頭に出るので書かない"),
        *_facts(obj, "where"),
        *_facts(obj, "turn"),
        *_text(obj, "title", required=need_title),
        *_text(obj, "lead", required=False),
        *_too_long(obj.get("lead"), "lead", LEAD_CAP),
        *_str_list(obj, "next", 1, NEXT_CAP, required=True),
        *_next_lengths(obj.get("next")),
        *_str_list(obj, "unseen", 0, 20),
        *_str_list(obj, "explain", 0, EXPLAIN_CAP),
        *_terms_errors(obj.get("terms")),
        *(_points_errors(points, files) if points is not None else []),
        *_figures_errors(obj.get("figure"), files, _point_count(points)),
    ]


def _is_text(v: object) -> bool:
    """空でない文字列か。"""
    return isinstance(v, str) and bool(v.strip())


def _too_long(v: object, at: str, cap: int, hint: str = "", unit: str = "文") -> list[str]:
    """文字列が cap 文字を超えたときの誤り。文字列でない物は、形の検査が指すので見ない。"""
    if not isinstance(v, str) or len(v) <= cap:
        return []
    return [f"{at} は {cap} 文字までの 1 {unit}にする（今 {len(v)} 文字{hint}）"]


def _text(obj: Json, k: str, required: bool = True) -> list[str]:
    v = obj.get(k)
    if v is None:
        return [f"{k} がない（文字列で書く）"] if required else []
    return [] if _is_text(v) else [f"{k} は空でない文字列にする"]


def _facts(obj: Json, k: str) -> list[str]:
    # 前回から・止めているものは、1 項 1 事実の短い文の並び（段落に時刻と件数を詰めると頭に入らないと言われた）。
    # 1 つの文字列も受ける（会話の話題など、事実が 1 つのとき）
    v = obj.get(k)
    if isinstance(v, str) or v is None:
        return _text(obj, k)
    if not isinstance(v, list) or not 1 <= len(v) <= FACT_CAP or not all(map(_is_text, v)):
        return [f"{k} は 1〜{FACT_CAP} 個の短い文の並び（[\"…\", …]）にする"]
    return [e for i, x in enumerate(v) for e in _too_long(x, f"{k}[{i}]", FACT_TEXT_CAP, "。1 項に 1 つの事実")]


def _str_list(obj: Json, k: str, lo: int, hi: int, required: bool = False) -> list[str]:
    v = obj.get(k)
    if v is None:
        return [f"{k} がない（[\"…\", …] の形で書く）"] if required else []
    if not isinstance(v, list) or not all(map(_is_text, v)):
        return [f"{k} は空でない文字列の並び（[\"…\", …]）にする"]
    return [] if lo <= len(v) <= hi else [f"{k} は {lo}〜{hi} 個にする（今 {len(v)} 個）"]


def _next_lengths(steps: object) -> list[str]:
    """次の一手の 1 項ずつの長さ。並びの形は _str_list が見る。"""
    return [e for i, x in enumerate(steps if isinstance(steps, list) else [])
            for e in _too_long(x, f"next[{i}]", NEXT_TEXT_CAP, "。理由は止めているものへ", unit="手")]


def _figures_errors(fig: object, files: DiffFiles | None, n_points: int) -> list[str]:
    """figure は図 1 つか、1〜FIGURE_CAP 個の図の並び。並びのときは誤りの頭を figure[i] にする。"""
    if fig is None:
        return []
    if not isinstance(fig, list):
        return catchup_figure.figure_errors(fig, files, n_points)
    errs: list[str] = []
    if not 1 <= len(fig) <= FIGURE_CAP:
        errs.append(f"figure を並びにするなら 1〜{FIGURE_CAP} 個にする（今 {len(fig)} 個）")
    for i, f1 in enumerate(fig[:FIGURE_CAP]):
        errs.extend(e.replace("figure", f"figure[{i}]", 1) for e in catchup_figure.figure_errors(f1, files, n_points))
    return errs


def _terms_errors(terms: object) -> list[str]:
    if terms is None:
        return []
    if not isinstance(terms, list) or not 1 <= len(terms) <= TERMS_CAP or not all(isinstance(t, dict) for t in terms):
        return [f"terms は 1〜{TERMS_CAP} 個の {{\"term\", \"means\"}} の並びにする"]
    errs: list[str] = []
    seen: set[str] = set()
    for i, t in enumerate(terms):
        at, term = f"terms[{i}]", t.get("term")
        errs += catchup_figure.keys(t, at, ("term", "means")) + catchup_figure.label(term, f"{at}.term", cap=30)
        errs += catchup_figure.label(t.get("means"), f"{at}.means", cap=160)
        if isinstance(term, str):  # 文字列でない term は catchup_figure.label が既に指す（並びや辞書は set に入れられず TypeError になる）
            if term in seen:
                errs.append(f"{at}.term {term} が重なっている")
            seen.add(term)
    return errs


def _point_items(points: object) -> list[object] | None:
    """変更点の並び（形が違えば None）。"""
    items = points.get("items") if isinstance(points, dict) else None
    return items if isinstance(items, list) else None


def _point_count(points: object) -> int:
    """図の箱が番号で指せる変更点の数。"""
    return len(_point_items(points) or [])


def _points_errors(points: object, files: DiffFiles | None) -> list[str]:
    if not isinstance(points, dict):
        return ["points は {\"caption\", \"items\"}（オブジェクト）にする"]
    errs = catchup_figure.keys(points, "points", ("caption", "items"))
    errs += catchup_figure.label(points.get("caption"), "points.caption", cap=80, required=False)
    items = _point_items(points)
    if items is None or not 1 <= len(items) <= POINT_CAP:
        return errs + [f"points.items は 1〜{POINT_CAP} 個の変更点（{{\"title\", \"before\", \"after\", \"code\"}}）の並びにする"]
    return errs + [e for i, it in enumerate(items) for e in _point_errors(it, f"points.items[{i}]", files)]


def _point_errors(it: object, at: str, files: DiffFiles | None) -> list[str]:
    """変更点 1 つ。"""
    if not isinstance(it, dict):
        return [f"{at} は {{\"title\", \"before\", \"after\", \"code\"}}（オブジェクト）にする"]
    return [
        *catchup_figure.keys(it, at, ("title", "before", "after", "code", "group")),
        *catchup_figure.label(it.get("group"), f"{at}.group", cap=20, required=False),
        *_point_text(it.get("title"), f"{at}.title", POINT_TITLE_CAP),
        *_point_text(it.get("after"), f"{at}.after", POINT_TEXT_CAP),
        *(_point_text(it.get("before"), f"{at}.before", POINT_TEXT_CAP) if it.get("before") is not None else []),
        *catchup_figure.code_errors(it.get("code", []), at, files),
    ]


def _point_text(v: object, at: str, cap: int) -> list[str]:
    if not _is_text(v):
        return [f"{at} は空でない文字列にする"]
    return _too_long(v, at, cap, "。理由・経緯・前の番号は説明へ、細部はコードへ")
