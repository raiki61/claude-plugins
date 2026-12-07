"""/catchup のページで AI が書くフィールド（headline・where・turn・next・unseen・explain・figure など）の形を検める部品。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。呼び手は catchup_html の
validate_fields の名前で読む。上限の数の正本は仕様書のセクション 7。
"""

import html
import html.parser
import re

from catchup_code import diff_files, pick_hunks  # 同じ lib/ にある

TONES = ("good", "bad")
NEXT_CAP = 6        # 次の一手の数の上限
FACT_CAP = 4        # 前回から（where）・止めているもの（turn）の項の数の上限
FACT_TEXT_CAP = 60  # その 1 項の文字数（1 文 1 事実）
HEADLINE_CAP = 60   # いまのターンの一言の文字数（番号と件名はページの頭に出るので書かない）
NEXT_TEXT_CAP = 60  # 次にやることの 1 項の文字数
EXPLAIN_CAP = 6     # 説明の段落の上限（前提・背景・変更 1〜2・一般の構造との違い・使う側。初見向けに詳しく書くので 5〜6 つ）


FIELD_KEYS = ("headline", "where", "turn", "next", "unseen", "lead", "terms", "explain", "figure", "points", "title")
FIGURE_KINDS = ("graph", "sequence", "compare", "screen", "table", "steps", "html")
FIGURE_CAP = 3      # 1 件に描く図の数の上限（形の違う図を並べるため）
LEAD_CAP = 120      # ひとことの文字数の上限（1 文で読める長さ）
TERMS_CAP = 16      # 語の一覧の上限（このリポジトリ・この件の中でしか通じない語。文の中に括弧で定義を足すと 1 文が長くなる）
POINT_CAP = 10      # 変更点の数の上限（1 点は題・前・後の短い文。作者の本文の表を丸ごと写さない）
POINT_TITLE_CAP = 30  # 変更点の題の文字数（何がどう変わるかの一言）
POINT_TEXT_CAP = 80   # 変更点の前・後の文字数（1 文。長いと横に並べた 2 枚を見比べられない。2026-10-16 は後の中央が 90 文字で「頭に入らない」と言われた）
CODE_REF_CAP = 4    # 1 つの変更点・箱に結ぶコードの数の上限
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


def validate_fields(obj, need_title=False, data=None, read=None):
    """AI が書いたフィールドを確かめる。直す所を日本語で 1 件 1 行に並べて返す（空なら通った）。
    data（描く入力データ）を渡すと、変更点（points）と図の箱が指すコードが差分の中にあるかも確かめる。"""
    errs = []
    if not isinstance(obj, dict):
        return ["フィールドの JSON は {…}（オブジェクト）にする"]
    for k in obj:
        if k not in FIELD_KEYS:
            errs.append(f"知らないフィールド {k}（使えるフィールドは {'・'.join(FIELD_KEYS)}）")

    def text(k, required=True):
        v = obj.get(k)
        if v is None:
            if required:
                errs.append(f"{k} がない（文字列で書く）")
            return
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{k} は空でない文字列にする")

    def facts(k):
        # 前回から・止めているものは、1 項 1 事実の短い文の並び（段落に時刻と件数を詰めると頭に入らないと言われた）。
        # 1 つの文字列も受ける（会話の話題など、事実が 1 つのとき）
        v = obj.get(k)
        if isinstance(v, str) or v is None:
            text(k)
            return
        if not isinstance(v, list) or not 1 <= len(v) <= FACT_CAP or not all(isinstance(x, str) and x.strip() for x in v):
            errs.append(f"{k} は 1〜{FACT_CAP} 個の短い文の並び（[\"…\", …]）にする")
            return
        for i, x in enumerate(v):
            if len(x) > FACT_TEXT_CAP:
                errs.append(f"{k}[{i}] は {FACT_TEXT_CAP} 文字までの 1 文にする（今 {len(x)} 文字。1 項に 1 つの事実）")

    text("headline")
    if isinstance(obj.get("headline"), str) and len(obj["headline"]) > HEADLINE_CAP:
        errs.append(f"headline は {HEADLINE_CAP} 文字までの 1 文にする（今 {len(obj['headline'])} 文字。番号と件名はページの頭に出るので書かない）")
    facts("where")
    facts("turn")
    text("title", required=need_title)
    text("lead", required=False)
    if isinstance(obj.get("lead"), str) and len(obj["lead"]) > LEAD_CAP:
        errs.append(f"lead は {LEAD_CAP} 文字までの 1 文にする（今 {len(obj['lead'])} 文字）")

    def str_list(k, lo, hi, required):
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

    str_list("next", 1, NEXT_CAP, True)
    for i, x in enumerate(obj["next"] if isinstance(obj.get("next"), list) else []):
        if isinstance(x, str) and len(x) > NEXT_TEXT_CAP:
            errs.append(f"next[{i}] は {NEXT_TEXT_CAP} 文字までの 1 手にする（今 {len(x)} 文字。理由は止めているものへ）")
    str_list("unseen", 0, 20, False)
    str_list("explain", 0, EXPLAIN_CAP, False)

    errs.extend(_terms_errors(obj.get("terms")))
    files = diff_files(data, read) if data is not None else None
    pts = obj.get("points")
    n_points = 0
    if pts is not None:
        errs.extend(_points_errors(pts, files))
        if isinstance(pts, dict) and isinstance(pts.get("items"), list):
            n_points = len(pts["items"])
    fig = obj.get("figure")
    if isinstance(fig, list):
        if not 1 <= len(fig) <= FIGURE_CAP:
            errs.append(f"figure を並びにするなら 1〜{FIGURE_CAP} 個にする（今 {len(fig)} 個）")
        for i, f1 in enumerate(fig[:FIGURE_CAP]):
            errs.extend(e.replace("figure", f"figure[{i}]", 1) for e in _figure_errors(f1, files, n_points))
    elif fig is not None:
        errs.extend(_figure_errors(fig, files, n_points))
    return errs


def _terms_errors(terms):
    if terms is None:
        return []
    if not isinstance(terms, list) or not 1 <= len(terms) <= TERMS_CAP or not all(isinstance(t, dict) for t in terms):
        return [f"terms は 1〜{TERMS_CAP} 個の {{\"term\", \"means\"}} の並びにする"]
    errs, seen = [], set()
    for i, t in enumerate(terms):
        at = f"terms[{i}]"
        errs += _keys(t, at, ("term", "means")) + _label(t.get("term"), f"{at}.term", cap=30)
        errs += _label(t.get("means"), f"{at}.means", cap=160)
        if isinstance(t.get("term"), str):  # 文字列でない term は _label が既に指す（並びや辞書は set に入れられず TypeError になる）
            if t["term"] in seen:
                errs.append(f"{at}.term {t['term']} が重なっている")
            seen.add(t["term"])
    return errs


def _label(v, at, cap=LABEL_CAP, required=True):
    if v is None and not required:
        return []
    if not isinstance(v, str) or not v.strip():
        return [f"{at} は空でない文字列にする"]
    if len(v) > cap:
        return [f"{at} は {cap} 文字までにする（今 {len(v)} 文字。長い説明は説明の段落か変更点へ）"]
    return []


def _keys(obj, at, allowed):
    return [f"{at} に知らないフィールド {k}（使えるフィールドは {'・'.join(allowed)}）" for k in obj if k not in allowed]


def _tone(obj, at):
    if "tone" in obj and obj["tone"] not in TONES:
        return [f"{at}.tone は good か bad（色を付けないなら書かない）"]
    return []


def _phase(obj, at):
    if "in" in obj and obj["in"] not in PHASES:
        return [f"{at}.in は before（変更前だけにある）か after（変更後だけにある）。両方にあるなら書かない"]
    return []


def _ids(items, at, what):
    errs, seen = [], set()
    for i, x in enumerate(items):
        v = x.get("id") if isinstance(x, dict) else None
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{at}[{i}].id は空でない文字列にする（{what}を指す名前）")
        elif v in seen:
            errs.append(f"{at}[{i}].id {v} が重なっている")
        else:
            seen.add(v)
    return errs, seen


def _has(ids, v):
    """id の集合に入っているか。文字列でない値（並び・辞書）は set に入れられず TypeError になるので、入っていない扱いにする。"""
    return isinstance(v, str) and v in ids


def _named(items, k, what):
    """id と text だけを持つもの（囲み・役者・担い手）の並びの誤りと、id の集合。items は _list が通した並び"""
    errs, ids = _ids(items, f"figure.{k}", what)
    for i, x in enumerate(items):
        errs += _keys(x, f"figure.{k}[{i}]", ("id", "text")) + _label(x.get("text"), f"figure.{k}[{i}].text")
    return errs, ids


def _list(fig, k, at, lo, hi, what):
    v = fig.get(k, [] if lo == 0 else None)
    if not isinstance(v, list) or not lo <= len(v) <= hi or not all(isinstance(x, dict) for x in v):
        return None, [f"{at}.{k} は {lo}〜{hi} 個の{what}（{{…}}）の並びにする"]
    return v, []


def _figure_errors(fig, files=None, n_points=0):
    if not isinstance(fig, dict):
        return ["figure は {\"kind\": …, …}（オブジェクト）か null にする"]
    kind = fig.get("kind")
    if kind not in FIGURE_KINDS:
        return [f"figure.kind は {'・'.join(FIGURE_KINDS)} のどれかにする（形は中身で選ぶ。決まりは skills/catchup/references/explain.md）"]
    errs = _label(fig.get("caption"), "figure.caption", cap=200, required=False)
    if kind == "graph":
        return errs + _graph_errors(fig, files, n_points)
    if kind == "sequence":
        return errs + _sequence_errors(fig)
    if kind == "screen":
        return errs + _screen_errors(fig)
    if kind == "table":
        return errs + _table_errors(fig)
    if kind == "steps":
        return errs + _steps_errors(fig)
    if kind == "html":
        return errs + _keys(fig, "figure", ("kind", "caption", "html")) + html_errors(fig.get("html"))
    return errs + _keys(fig, "figure", ("kind", "caption", "rows")) + _compare_errors(fig.get("rows"))


def _graph_errors(fig, files, n_points):
    errs = _keys(fig, "figure", ("kind", "caption", "dir", "groups", "nodes", "edges", "play"))
    if fig.get("dir", "LR") not in ("LR", "TB"):
        errs.append("figure.dir は LR（左から右）か TB（上から下）")
    groups, e = _list(fig, "groups", "figure", 0, GRAPH_CAPS["groups"], "囲み")
    errs += e
    nodes, e = _list(fig, "nodes", "figure", 1, GRAPH_CAPS["nodes"], "箱")
    errs += e
    edges, e = _list(fig, "edges", "figure", 0, GRAPH_CAPS["edges"], "線")
    errs += e
    gids = set()
    if groups is not None:
        e, gids = _named(groups, "groups", "囲み")
        errs += e
    nids = set()
    if nodes is not None:
        e, nids = _ids(nodes, "figure.nodes", "箱")
        errs += e
        for i, n in enumerate(nodes):
            at = f"figure.nodes[{i}]"
            errs += _keys(n, at, ("id", "text", "was", "sub", "group", "tone", "in", "points", "code", "fields"))
            fl = n.get("fields", [])
            if not isinstance(fl, list) or len(fl) > 12 or not all(isinstance(x, dict) for x in fl):
                errs.append(f"{at}.fields は 0〜12 個の列（{{\"name\", \"type\"}}）の並びにする")
            else:
                for j, x in enumerate(fl):
                    fat = f"{at}.fields[{j}]"
                    errs += _keys(x, fat, ("name", "type", "tone", "in", "was")) + _label(x.get("name"), f"{fat}.name")
                    errs += _label(x.get("type"), f"{fat}.type", required=False) + _tone(x, fat) + _phase(x, fat)
                    errs += _label(x.get("was"), f"{fat}.was", required=False)
            errs += _label(n.get("text"), f"{at}.text") + _label(n.get("was"), f"{at}.was", required=False)
            errs += _label(n.get("sub"), f"{at}.sub", cap=SUB_CAP, required=False) + _tone(n, at) + _phase(n, at)
            if "was" in n and "in" in n:
                errs.append(f"{at}.was（変更前の文字）は前後の両方にある箱にだけ書く（in と一緒に書かない）")
            if "group" in n and not _has(gids, n["group"]):
                errs.append(f"{at}.group は figure.groups の id のどれか（{'・'.join(sorted(gids)) or 'なし'}）にする")
            errs += _point_refs(n.get("points", []), at, n_points)
            # 増える・消える・変わる箱に番号がないと、押してもコードが開かず、凡例の項も「図の外」になる（付け忘れが起きた）
            if n_points and ("in" in n or "was" in n) and "points" not in n and "code" not in n:
                errs.append(f"{at} はこの PR で増える・消える・変わる箱なので、その変更点の番号を points に書く"
                            "（差分の外で作るものなら \"points\": [] と書いて、コードがないことを示す）")
            errs += _code_errors(n.get("code", []), at, files)
    if edges is not None:
        for i, ed in enumerate(edges):
            at = f"figure.edges[{i}]"
            errs += _keys(ed, at, ("from", "to", "text", "tone", "in", "dashed", "points", "code"))
            for k in ("from", "to"):
                if not _has(nids, ed.get(k)):
                    errs.append(f"{at}.{k} は figure.nodes の id のどれかにする（今 {ed.get(k)!r}）")
            errs += _label(ed.get("text"), f"{at}.text", cap=EDGE_TEXT_CAP, required=False) + _tone(ed, at) + _phase(ed, at)
            if "dashed" in ed and not isinstance(ed["dashed"], bool):
                errs.append(f"{at}.dashed は true か false")
            # 線も箱と同じく番号とコードを持てる（何を渡すのか・どう通すのかを押して読めるように。2026-10-16）
            errs += _point_refs(ed.get("points", []), at, n_points)
            if n_points and "in" in ed and "points" not in ed and "code" not in ed:
                errs.append(f"{at} はこの PR で増える・消える線なので、その変更点の番号を points に書く"
                            "（差分の外でつなぐものなら \"points\": [] と書いて、コードがないことを示す）")
            errs += _code_errors(ed.get("code", []), at, files)
    errs += _graph_play_errors(fig.get("play"), nids, {f"{e.get('from')}>{e.get('to')}" for e in edges or [] if isinstance(e, dict)})
    return errs


def _point_refs(pts, at, n_points):
    if not isinstance(pts, list) or not all(isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= n_points for p in pts):
        return [f"{at}.points は変更点の番号（1〜{n_points}）の並びにする" if n_points
                else f"{at}.points は points.items を書いたときだけ使う"]
    return []


def _graph_play_errors(play, nids, eids):
    """コマ送り: コマごとに光らせる箱（id）と線（"from>to"）と一言。動きは機械が付ける（線の上を点が流れる）。"""
    if play is None:
        return []
    if not isinstance(play, list) or not 2 <= len(play) <= PLAY_CAP or not all(isinstance(f, dict) for f in play):
        return [f"figure.play は 2〜{PLAY_CAP} 個のコマ（{{\"text\", \"nodes\", \"edges\"}}）の並びにする"]
    errs = []
    for i, f in enumerate(play):
        at = f"figure.play[{i}]"
        errs += _keys(f, at, ("text", "nodes", "edges")) + _label(f.get("text"), f"{at}.text", cap=60)
        ns, es = f.get("nodes", []), f.get("edges", [])
        if not isinstance(ns, list) or not all(_has(nids, n) for n in ns):
            errs.append(f"{at}.nodes は figure.nodes の id の並びにする")
        if not isinstance(es, list) or not all(_has(eids, e) for e in es):
            errs.append(f"{at}.edges は figure.edges の線を \"from>to\" で書いた並びにする（ある線: {'・'.join(sorted(eids)) or 'なし'}）")
        if not ns and not es:
            errs.append(f"{at} は光らせる箱か線を 1 つ以上書く")
    return errs


def _play_flag(fig):
    if "play" in fig and not isinstance(fig["play"], bool):
        return ["figure.play は true か false（true なら、段を 1 つずつ順に光らせる）"]
    return []


def _sequence_errors(fig):
    errs = _keys(fig, "figure", ("kind", "caption", "actors", "steps", "play")) + _play_flag(fig)
    actors, e = _list(fig, "actors", "figure", 2, SEQ_CAPS["actors"], "役者")
    errs += e
    steps, e = _list(fig, "steps", "figure", 1, SEQ_CAPS["steps"], "やり取り")
    errs += e
    ids = set()
    if actors is not None:
        e, ids = _named(actors, "actors", "役者")
        errs += e
    if steps is not None:
        for i, s in enumerate(steps):
            at = f"figure.steps[{i}]"
            errs += _keys(s, at, ("from", "to", "text", "tone", "in"))
            for k in ("from", "to"):
                if not _has(ids, s.get(k)):
                    errs.append(f"{at}.{k} は figure.actors の id のどれかにする（今 {s.get(k)!r}）")
            errs += _label(s.get("text"), f"{at}.text") + _tone(s, at) + _phase(s, at)
    return errs


def _screen_errors(fig):
    errs = _keys(fig, "figure", ("kind", "caption", "title", "items"))
    errs += _label(fig.get("title"), "figure.title", required=False)
    items, e = _list(fig, "items", "figure", 1, SCREEN_CAP, "画面の部品")
    errs += e
    for i, it in enumerate(items or []):
        at = f"figure.items[{i}]"
        errs += _keys(it, at, ("type", "label", "value", "hint", "options", "was", "in", "tone", "disabled", "primary", "inline"))
        if it.get("type") not in SCREEN_TYPES:
            errs.append(f"{at}.type は {'・'.join(SCREEN_TYPES)} のどれか")
        errs += _label(it.get("label"), f"{at}.label", cap=60, required=it.get("type") in ("heading", "field", "textarea", "select", "toggle", "button"))
        for k, cap in (("value", 80), ("hint", 160), ("was", 80)):
            errs += _label(it.get(k), f"{at}.{k}", cap=cap, required=False)
        if it.get("type") in ("text", "alert") and not (it.get("label") or it.get("value")):
            errs.append(f"{at} は label か value に文を書く")
        opts = it.get("options", [])
        if not isinstance(opts, list) or len(opts) > 8 or not all(isinstance(o, str) and o.strip() and len(o) <= 30 for o in opts):
            errs.append(f"{at}.options は 0〜8 個の 30 文字までの文字列にする（選択肢・タブ・一覧の行）")
        for k in ("disabled", "primary", "inline"):
            if k in it and not isinstance(it[k], bool):
                errs.append(f"{at}.{k} は true か false")
        if "was" in it and "in" in it:
            errs.append(f"{at}.was（変更前の文字）は前後の両方にある部品にだけ書く")
        errs += _tone(it, at) + _phase(it, at)
    return errs


def _table_errors(fig):
    errs = _keys(fig, "figure", ("kind", "caption", "columns", "rows"))
    cols = fig.get("columns")
    if not isinstance(cols, list) or not 1 <= len(cols) <= TABLE_CAPS["columns"] or not all(isinstance(c, str) and c.strip() and len(c) <= LABEL_CAP for c in cols):
        return errs + [f"figure.columns は 1〜{TABLE_CAPS['columns']} 個の列の名前（{LABEL_CAP} 文字まで）にする"]
    rows, e = _list(fig, "rows", "figure", 1, TABLE_CAPS["rows"], "行")
    errs += e
    for i, r in enumerate(rows or []):
        at = f"figure.rows[{i}]"
        errs += _keys(r, at, ("label", "cells", "in", "tone")) + _label(r.get("label"), f"{at}.label") + _phase(r, at) + _tone(r, at)
        cells = r.get("cells")
        if not isinstance(cells, list) or len(cells) != len(cols):
            errs.append(f"{at}.cells は列と同じ {len(cols)} 個にする（今 {len(cells) if isinstance(cells, list) else '並びでない'}）")
            continue
        for j, c in enumerate(cells):
            cat = f"{at}.cells[{j}]"
            if isinstance(c, str):
                errs += _label(c, cat, required=False) if c else []
            elif isinstance(c, dict):
                errs += _keys(c, cat, ("text", "was", "tone")) + _label(c.get("text"), f"{cat}.text", required=False)
                errs += _label(c.get("was"), f"{cat}.was", required=False) + _tone(c, cat)
            else:
                errs.append(f"{cat} は文字列か {{\"text\", \"was\", \"tone\"}} にする")
    return errs


def _steps_errors(fig):
    errs = _keys(fig, "figure", ("kind", "caption", "lanes", "steps", "play")) + _play_flag(fig)
    lanes, e = _list(fig, "lanes", "figure", 0, STEPS_CAPS["lanes"], "担い手の列")
    errs += e
    lids = set()
    if lanes:
        e, lids = _named(lanes, "lanes", "担い手")
        errs += e
    steps, e = _list(fig, "steps", "figure", 1, STEPS_CAPS["steps"], "段")
    errs += e
    for i, st in enumerate(steps or []):
        at = f"figure.steps[{i}]"
        errs += _keys(st, at, ("text", "lane", "when", "tag", "note", "tone", "in"))
        errs += _label(st.get("text"), f"{at}.text", cap=60) + _label(st.get("when"), f"{at}.when", cap=24, required=False)
        errs += _label(st.get("tag"), f"{at}.tag", cap=12, required=False) + _label(st.get("note"), f"{at}.note", cap=120, required=False)
        errs += _tone(st, at) + _phase(st, at)
        if lids and not _has(lids, st.get("lane")):
            errs.append(f"{at}.lane は figure.lanes の id のどれか（{'・'.join(sorted(lids))}）にする")
        elif not lids and "lane" in st:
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
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.errs, self.in_style = [], False

    def _attr(self, tag, k, v):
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

    def handle_starttag(self, tag, attrs):
        if tag not in HTML_TAGS:
            self.errs.append(f"<{tag}> は使えない（スクリプト・外の読み込み・フォームの送信を止めるため）")
        for k, v in attrs:
            e = self._attr(tag, k, v)
            if e:
                self.errs.append(e)
        self.in_style = tag == "style"

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        self.in_style = False

    def handle_data(self, data):
        if self.in_style and _URL_IN_CSS.search(data):
            self.errs.append("<style> に url( / @import / expression( / javascript: は書けない（外を読まない）")


def html_errors(text):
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


def _compare_errors(rows):
    if not isinstance(rows, list) or not rows:
        return ["figure.rows（kind が compare）は 1 つ以上の行（{\"name\", \"before\", \"after\"}）の並びにする"]
    errs = []
    for i, r in enumerate(rows):
        at = f"figure.rows[{i}]"
        if not isinstance(r, dict):
            errs.append(f"{at} は {{\"name\", \"before\", \"after\"}}（オブジェクト）にする")
            continue
        errs += _keys(r, at, ("name", "before", "after", "tone")) + _tone(r, at)
        if not isinstance(r.get("name"), str) or not r["name"].strip():
            errs.append(f"{at}.name は空でない文字列にする（比べるものの名前）")
        for k in ("before", "after"):
            if k in r and not isinstance(r[k], str):
                errs.append(f"{at}.{k} は文字列にする（なかった・なくなったなら書かない）")
        if not any(isinstance(r.get(k), str) and r[k].strip() for k in ("before", "after")):
            errs.append(f"{at} は before か after の少なくとも一方を書く")
    return errs


def _points_errors(pts, files):
    if not isinstance(pts, dict):
        return ["points は {\"caption\", \"items\"}（オブジェクト）にする"]
    errs = _keys(pts, "points", ("caption", "items")) + _label(pts.get("caption"), "points.caption", cap=80, required=False)
    items = pts.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= POINT_CAP:
        return errs + [f"points.items は 1〜{POINT_CAP} 個の変更点（{{\"title\", \"before\", \"after\", \"code\"}}）の並びにする"]
    for i, it in enumerate(items):
        at = f"points.items[{i}]"
        if not isinstance(it, dict):
            errs.append(f"{at} は {{\"title\", \"before\", \"after\", \"code\"}}（オブジェクト）にする")
            continue
        errs += _keys(it, at, ("title", "before", "after", "code", "group"))
        errs += _label(it.get("group"), f"{at}.group", cap=20, required=False)
        for k, need, cap in (("title", True, POINT_TITLE_CAP), ("after", True, POINT_TEXT_CAP), ("before", False, POINT_TEXT_CAP)):
            v = it.get(k)
            if v is None and not need:
                continue
            if not isinstance(v, str) or not v.strip():
                errs.append(f"{at}.{k} は空でない文字列にする")
            elif len(v) > cap:
                errs.append(f"{at}.{k} は {cap} 文字までの 1 文にする（今 {len(v)} 文字。理由・経緯・前の番号は説明へ、細部はコードへ）")
        errs += _code_errors(it.get("code", []), at, files)
    return errs


def _code_errors(code, at, files):
    if not isinstance(code, list) or len(code) > CODE_REF_CAP:
        return [f"{at}.code は 0〜{CODE_REF_CAP} 個の {{\"path\", \"find\"}} の並びにする"]
    return [e for j, ref in enumerate(code) for e in _ref_errors(ref, f"{at}.code[{j}]", files)]


def _ref_errors(ref, at, files):
    if not isinstance(ref, dict) or not isinstance(ref.get("path"), str) or not ref["path"].strip():
        return [f"{at} は {{\"path\": \"…\"}} の形にする（path は差分の file の path）"]
    # 行番号では指さない。行を知るには差分のコードブロックまで読むことになり、読む量が 1 件 4 万〜6 万文字増える（2026-10-16 実測）。
    # 関数・テスト・設定の名前は、もともと読む骨組みに出ているので、それで指す
    errs = _keys(ref, at, ("path", "find"))
    if "find" in ref and (not isinstance(ref["find"], str) or not ref["find"].strip()):
        errs.append(f"{at}.find は差分の中にある空でない文字列にする")
    if errs or files is None:
        return errs
    f = files.get(ref["path"])
    if f is None and files.read and "find" in ref:
        # 差分の外のファイル（この PR で変えていない受け先の API の形など）は、PR の先頭の版で find を探す
        got = files.read(ref["path"])
        if got is None:
            return [f"{at}.path {ref['path']} は差分になく、PR の先頭の版でも読めない"]
        if not any(ref["find"] in x for x in got):
            return [f"{at}.find {ref['find']!r} は {ref['path']}（差分の外。PR の先頭の版）にない"]
        return errs
    if f is None:
        return [f"{at}.path {ref['path']} は差分にない（差分の file: {'・'.join(sorted(files)) or 'なし'}。"
                "変えていない file を指すなら find も書く。PR の先頭の版から読む）"]
    if not pick_hunks(f, ref.get("find")):
        return [f"{at} に当たる変更の塊がない（find の {ref.get('find')!r} が {ref['path']} の差分にない）"]
    return []

