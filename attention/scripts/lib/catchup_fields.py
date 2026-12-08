"""/catchup のページで AI が書くフィールド（headline・where・turn・next・unseen・explain・figure など）の形を検める部品。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。呼び手は catchup_html の
validate_fields の名前で読む。図（figure）の形の検査と、文字・コードの指し先の検査は catchup_figure に在る。
上限の数の正本は仕様書のセクション 7。
"""

from catchup_code import diff_files  # 同じ lib/ にある
import catchup_figure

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


def validate_fields(obj, need_title=False, data=None, read=None):
    """AI が書いたフィールドを確かめる。直す所を日本語で 1 件 1 行に並べて返す（空なら通った）。
    data（描く入力データ）を渡すと、変更点（points）と図の箱が指すコードが差分の中にあるかも確かめる。"""
    errs = []
    if not isinstance(obj, dict):
        return ["フィールドの JSON は {…}（オブジェクト）にする"]
    for k in obj:
        if k not in FIELD_KEYS:
            errs.append(f"知らないフィールド {k}（使えるフィールドは {'・'.join(FIELD_KEYS)}）")
    _text(obj, "headline", errs)
    if isinstance(obj.get("headline"), str) and len(obj["headline"]) > HEADLINE_CAP:
        errs.append(f"headline は {HEADLINE_CAP} 文字までの 1 文にする（今 {len(obj['headline'])} 文字。番号と件名はページの頭に出るので書かない）")
    _facts(obj, "where", errs)
    _facts(obj, "turn", errs)
    _text(obj, "title", errs, required=need_title)
    _text(obj, "lead", errs, required=False)
    if isinstance(obj.get("lead"), str) and len(obj["lead"]) > LEAD_CAP:
        errs.append(f"lead は {LEAD_CAP} 文字までの 1 文にする（今 {len(obj['lead'])} 文字）")
    _str_list(obj, "next", 1, NEXT_CAP, True, errs)
    for i, x in enumerate(obj["next"] if isinstance(obj.get("next"), list) else []):
        if isinstance(x, str) and len(x) > NEXT_TEXT_CAP:
            errs.append(f"next[{i}] は {NEXT_TEXT_CAP} 文字までの 1 手にする（今 {len(x)} 文字。理由は止めているものへ）")
    _str_list(obj, "unseen", 0, 20, False, errs)
    _str_list(obj, "explain", 0, EXPLAIN_CAP, False, errs)
    errs.extend(_terms_errors(obj.get("terms")))
    files = diff_files(data, read) if data is not None else None
    pts = obj.get("points")
    n_points = 0
    if pts is not None:
        errs.extend(_points_errors(pts, files))
        if isinstance(pts, dict) and isinstance(pts.get("items"), list):
            n_points = len(pts["items"])
    errs.extend(_figures_errors(obj.get("figure"), files, n_points))
    return errs


def _text(obj, k, errs, required=True):
    v = obj.get(k)
    if v is None:
        if required:
            errs.append(f"{k} がない（文字列で書く）")
        return
    if not isinstance(v, str) or not v.strip():
        errs.append(f"{k} は空でない文字列にする")


def _facts(obj, k, errs):
    # 前回から・止めているものは、1 項 1 事実の短い文の並び（段落に時刻と件数を詰めると頭に入らないと言われた）。
    # 1 つの文字列も受ける（会話の話題など、事実が 1 つのとき）
    v = obj.get(k)
    if isinstance(v, str) or v is None:
        _text(obj, k, errs)
        return
    if not isinstance(v, list) or not 1 <= len(v) <= FACT_CAP or not all(isinstance(x, str) and x.strip() for x in v):
        errs.append(f"{k} は 1〜{FACT_CAP} 個の短い文の並び（[\"…\", …]）にする")
        return
    for i, x in enumerate(v):
        if len(x) > FACT_TEXT_CAP:
            errs.append(f"{k}[{i}] は {FACT_TEXT_CAP} 文字までの 1 文にする（今 {len(x)} 文字。1 項に 1 つの事実）")


def _str_list(obj, k, lo, hi, required, errs):
    v = obj.get(k)
    if v is None:
        if required:
            errs.append(f"{k} がない（[\"…\", …] の形で書く）")
        return
    if not isinstance(v, list) or not all(isinstance(s, str) and s.strip() for s in v):
        errs.append(f"{k} は空でない文字列の並び（[\"…\", …]）にする")
        return
    if not lo <= len(v) <= hi:
        errs.append(f"{k} は {lo}〜{hi} 個にする（今 {len(v)} 個）")


def _figures_errors(fig, files, n_points):
    """figure は図 1 つか、1〜FIGURE_CAP 個の図の並び。並びのときは誤りの頭を figure[i] にする。"""
    if isinstance(fig, list):
        errs = []
        if not 1 <= len(fig) <= FIGURE_CAP:
            errs.append(f"figure を並びにするなら 1〜{FIGURE_CAP} 個にする（今 {len(fig)} 個）")
        for i, f1 in enumerate(fig[:FIGURE_CAP]):
            errs.extend(e.replace("figure", f"figure[{i}]", 1) for e in catchup_figure.figure_errors(f1, files, n_points))
        return errs
    if fig is not None:
        return catchup_figure.figure_errors(fig, files, n_points)
    return []


def _terms_errors(terms):
    if terms is None:
        return []
    if not isinstance(terms, list) or not 1 <= len(terms) <= TERMS_CAP or not all(isinstance(t, dict) for t in terms):
        return [f"terms は 1〜{TERMS_CAP} 個の {{\"term\", \"means\"}} の並びにする"]
    errs, seen = [], set()
    for i, t in enumerate(terms):
        at = f"terms[{i}]"
        errs += catchup_figure.keys(t, at, ("term", "means")) + catchup_figure.label(t.get("term"), f"{at}.term", cap=30)
        errs += catchup_figure.label(t.get("means"), f"{at}.means", cap=160)
        if isinstance(t.get("term"), str):  # 文字列でない term は catchup_figure.label が既に指す（並びや辞書は set に入れられず TypeError になる）
            if t["term"] in seen:
                errs.append(f"{at}.term {t['term']} が重なっている")
            seen.add(t["term"])
    return errs


def _points_errors(pts, files):
    if not isinstance(pts, dict):
        return ["points は {\"caption\", \"items\"}（オブジェクト）にする"]
    errs = catchup_figure.keys(pts, "points", ("caption", "items")) + catchup_figure.label(pts.get("caption"), "points.caption", cap=80, required=False)
    items = pts.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= POINT_CAP:
        return errs + [f"points.items は 1〜{POINT_CAP} 個の変更点（{{\"title\", \"before\", \"after\", \"code\"}}）の並びにする"]
    for i, it in enumerate(items):
        at = f"points.items[{i}]"
        if not isinstance(it, dict):
            errs.append(f"{at} は {{\"title\", \"before\", \"after\", \"code\"}}（オブジェクト）にする")
            continue
        errs += catchup_figure.keys(it, at, ("title", "before", "after", "code", "group"))
        errs += catchup_figure.label(it.get("group"), f"{at}.group", cap=20, required=False)
        for k, need, cap in (("title", True, POINT_TITLE_CAP), ("after", True, POINT_TEXT_CAP), ("before", False, POINT_TEXT_CAP)):
            v = it.get(k)
            if v is None and not need:
                continue
            if not isinstance(v, str) or not v.strip():
                errs.append(f"{at}.{k} は空でない文字列にする")
            elif len(v) > cap:
                errs.append(f"{at}.{k} は {cap} 文字までの 1 文にする（今 {len(v)} 文字。理由・経緯・前の番号は説明へ、細部はコードへ）")
        errs += catchup_figure.code_errors(it.get("code", []), at, files)
    return errs
