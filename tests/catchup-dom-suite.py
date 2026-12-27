#!/usr/bin/env python3
"""/catchup のページ（attention/templates/catchup.html）を、DOM の実装 jsdom の中で本当に描き、読む人から見た振る舞いを固定する。

固定するのは: 材料が揃ったときに出るセクションと並び、図の 7 つの形、図の箱・線を押したときの札とコードの窓、差分の範囲の切り替えと
file の畳み、指摘と CI の中身、発言の Markdown の無害化、目次の開閉、材料が少ないときに空のセクションを出さないこと。
どの描き方でもページのスクリプトが例外を投げないこと（図 1 枚の枠で受け止めた例外も入れる）は、page_js.render がいつも見る。

ページの置き場・index・フィールドの検査は catchup-html-suite.py、DOM に触らない計算（CALC）はその部品の catchup_html_page.py などが見る。
jsdom は npm の global に入れて使う（CI は .github/workflows/test.yml の段が入れる。ローカルに無ければ tests/run.sh が見送る）。

使い方:
    python3 tests/catchup-dom-suite.py               # 試験を回す
    python3 tests/catchup-dom-suite.py --has-jsdom   # jsdom を読めれば 0、読めなければ 1 で終わる
"""

from __future__ import annotations

import datetime as dt
import itertools
import random
import sys
import unittest
from collections.abc import Mapping
from typing import Any, cast, Optional

from catchup_html_fixtures import DIFF, fields
import catchup_html
from catchup_pagetypes import Page, PageThread, View
import page_js

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# 前回から変わったのは app/retry.py だけで、全体では docs/x.md も変わっている
SINCE = DIFF[:DIFF.index("diff --git a/docs/x.md")]
RETRY, DOCS = [ref["anchor"] for ref in catchup_html.summary(catchup_html.parse_diff(DIFF))]

GRAPH = {"kind": "graph", "caption": "流れ", "groups": [{"id": "g", "text": "中"}], "nodes": [
    {"id": "a", "text": "入口"},
    {"id": "b", "text": "判定", "was": "前の判定", "group": "g", "points": [1], "code": [{"path": "app/retry.py"}],
     "fields": [{"name": "code", "type": "int", "in": "after"}]},
    {"id": "c", "text": "出口", "in": "after", "points": []}, {"id": "d", "text": "古い出口", "in": "before", "points": []}],
    "edges": [{"from": "a", "to": "b", "text": "呼ぶ", "points": [2]}, {"from": "b", "to": "c", "in": "after", "points": []},
              {"from": "b", "to": "d", "in": "before", "dashed": True, "points": []}],
    "play": [{"text": "入る", "nodes": ["a"], "edges": ["a>b"]}, {"text": "`exit` へ出る", "nodes": ["c"]}]}
SEQUENCE = {"kind": "sequence", "caption": "やり取り", "play": True, "actors": [{"id": "u", "text": "利用者"}, {"id": "s", "text": "server"}],
            "steps": [{"from": "u", "to": "s", "text": "頼む"}, {"from": "s", "to": "s", "text": "数える", "in": "after"},
                      {"from": "s", "to": "u", "text": "返す", "in": "before"}]}
COMPARE = {"kind": "compare", "caption": "値", "rows": [{"name": "待ち", "before": "30 秒", "after": "10 秒"}, {"name": "上限", "after": "3 回"}]}
SCREEN = {"kind": "screen", "caption": "画面", "title": "設定", "items": [
    {"type": "heading", "label": "見出し"}, {"type": "text", "label": "文", "value": "本文"}, {"type": "alert", "label": "注意", "value": "消える"},
    {"type": "field", "label": "名前", "value": "後の値", "was": "前の値", "hint": "必須"}, {"type": "textarea", "label": "説明", "disabled": True},
    {"type": "select", "label": "種類", "options": ["甲", "乙"]}, {"type": "radio", "label": "並び", "options": ["昇順", "降順"], "value": "降順"},
    {"type": "checkbox", "label": "対象", "options": ["丙"], "value": "丙"}, {"type": "toggle", "label": "通知", "value": "on", "in": "after"},
    {"type": "tabs", "options": ["一", "二"], "value": "二"}, {"type": "list", "label": "一覧", "options": ["丁"], "in": "before"},
    {"type": "button", "label": "保存", "primary": True}, {"type": "button", "label": "やめる", "inline": True}]}
TABLE = {"kind": "table", "caption": "表", "columns": ["読む", "書く"], "rows": [
    {"label": "admin", "cells": ["✓", {"text": "✓", "was": "–"}]}, {"label": "guest", "cells": ["", "–"], "in": "after"}]}
STEPS = {"kind": "steps", "caption": "手順", "play": True, "lanes": [{"id": "p", "text": "人"}, {"id": "m", "text": "機械"}],
         "steps": [{"text": "打つ", "lane": "p", "when": "朝", "tag": "手"}, {"text": "描く", "lane": "m", "note": "0.5 秒", "in": "after"}]}
HTML_FIGURE = {"kind": "html", "caption": "自由な図",
               "html": '<div onclick="alert(1)">自由</div><script>window.hacked = 1</script><img src="https://example.invalid/x.png">'}

POINTS = {"caption": "変えたこと", "items": [
    {"title": "連鎖をたどる", "before": "外側だけを見た", "after": "中も見る", "code": [{"path": "app/retry.py"}], "group": "判定"},
    {"title": "文書を直す", "after": "b にする", "code": [{"path": "docs/x.md"}]},
    {"title": "名前を替える", "before": "x", "after": "y", "group": "判定"}]}

THREADS: list[PageThread] = [
    {"path": "app/retry.py", "line": 12, "left": False, "my_turn": True, "side_last": None, "owes": [], "who": "hanako", "when": "10-15 15:44", "changed": True, "outdated": True,
     "quote": "**直した** `new` を見て #12\n\n<img src=x onerror=alert(1)> [危ない](javascript:alert(1)) [安全](https://example.invalid/)",
     "mine": {"when": "10-15 09:41", "quote": "中も見てほしい"}, "href": "https://example.invalid/t/1", "excerpt": SINCE},
    {"path": "app/retry.py", "line": 11, "left": True, "my_turn": False, "side_last": None, "owes": [], "who": "jiro", "when": "10-15 16:00", "changed": False,
     "quote": "前の行", "mine": {"when": "10-15 10:00", "quote": "了解"}, "href": "", "outdated": False, "excerpt": SINCE}]


SINCE_VIEW: View = {
    "id": "since", "name": "前回から", "label": "abc1234..def5678", "sha": "abc1234567", "text": SINCE,
    "url": "https://example.invalid/compare", "note": "2 commit", "files": catchup_html.summary(catchup_html.parse_diff(SINCE))}
ALL_VIEW: View = {"id": "all", "name": "PR 全体", "text": DIFF, "url": "", "note": "",
                  "files": catchup_html.summary(catchup_html.parse_diff(DIFF))}


def full_data() -> Page:
    """全部のセクションの材料が揃った PR。"""
    return {
        **catchup_html.SAMPLE_DATA, "anchor": "mine", "threads": THREADS, "local": "$ git status\n変更なし", "scale": "2 ファイル",
        "ci": [{"name": "test", "url": "https://example.invalid/run", "log": ["準備", "x ##[error]落ちた"], "note": ""},
               {"name": "lint", "url": "", "log": [], "note": "ログの期限切れ"}],
        "views": [SINCE_VIEW, ALL_VIEW],
        "head": {**catchup_html.SAMPLE_DATA["head"], "url": "https://github.com/o/r/pull/7", "ref": "#7"},
        "links": {"closes": [{"number": 5, "state": "open", "title": "困りごと"}], "stacked": [], "refs": []},
    }


def full_fields(**over: object) -> dict[str, object]:
    """AI が書くフィールドを全部使う。"""
    base = fields(headline="一言", lead="ひとこと", next=["差分を読む", "指摘に返信する", "CI の赤を見る", "残りの指摘も見る"], unseen=["口頭の話"],
                  terms=[{"term": "連鎖", "means": "例外の親子"}, {"term": "連鎖の端", "means": "一番内側の例外"}],
                  explain=["連鎖の端まで見る。", "`code` と #3 と @hanako"], points=POINTS, figure=[GRAPH, SEQUENCE, COMPARE])
    return {**base, **over}


def draw(data: Optional[Page], f: Mapping[str, object], probe: str, width: int = 1400) -> Any:
    """材料 data とフィールド f のページを描き、probe（JS。$・$$・text・press・key が使える）の値を返す。"""
    page = catchup_html.build_html(catchup_html.page_template(), data, f, catchup_html.index_entry(data, catchup_html.parse_fields(f), "o-r/7.html", dt.datetime(2026, 10, 15)))
    return page_js.render(page, HELPERS + probe, width)


HELPERS = """
const $ = (q, root = document) => root.querySelector(q), $$ = (q, root = document) => [...root.querySelectorAll(q)];
const text = q => $$(q).map(x => x.textContent.trim());
const press = x => x.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
const key = (x, k) => x.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
"""

# 図ごとに、自分への線の 1 本ずつを [箱のどちらの側に収まるか, 両端が箱の縁に付くか] にする（0.5px までのずれは許す）
LOOPS = """
return $$(".fig").map(fig => $$("path.g-edge", fig).filter(p => p.dataset.e.split(">")[0] === p.dataset.e.split(">")[1]).map(p => {
  const { left, top, width, minHeight } = $(`.g-node[data-id="${p.dataset.e.split(">")[0]}"]`, p.closest(".g-panel")).style;
  const [L, T, W, H] = [left, top, width, minHeight].map(parseFloat), R = L + W, B = T + H;
  const at = p.getAttribute("d").match(/[^MLQ, ]+/g).map(Number), pts = at.flatMap((x, i) => i % 2 ? [] : [[x, at[i + 1]]]);
  const right = pts.every(([x]) => x >= R - .5), below = pts.every(([, y]) => y >= B - .5);
  const touches = ([x, y]) => x >= L - .5 && x <= R + .5 && y >= T - .5 && y <= B + .5;
  return [right ? "右" : below ? "下" : "重なる", touches(pts[0]) && touches(pts[pts.length - 1])];
}));
"""

# 図ごとに、線の字の 1 つずつが、字の要る幅を持ち、範囲の外を切る枠（.g-panel）の横の幅に入るか（1px までのずれは許す）。
# 幅を決めずに置くと、ブラウザは右の端に近い字を残りの幅に押し縮めて折り返す。字の left は字の真ん中
LABELS = """
return $$(".fig").map(fig => $$(".g-elabel", fig).map(x => {
  const mid = parseFloat(x.style.left) + parseFloat(x.parentNode.style.left), w = parseFloat(x.style.width);
  return w >= x.offsetWidth && mid - w / 2 >= -1 && mid + w / 2 <= parseFloat(x.closest(".g-panel").style.width) + 1;
}));
"""


class SectionsTest(unittest.TestCase):
    """どのセクションが、どの順で、何を持って出るか。"""

    def test_every_material_gets_its_section_in_reading_order(self) -> None:
        got = draw(full_data(), full_fields(), """
            return { ids: $$("#app > section.sec").map(x => x.id), pill: text(".pr-head .state"), meta: $(".pr-meta").textContent,
              strip: $(".strip .nx").textContent, foot: $(".foot summary").textContent, next: [".next:not(.rest)", ".next.rest"].map(q => $$(q + " > li > span").map(x => x.firstChild.textContent)),
              more: text(".next-more summary"), go: $$(".next .go").map(a => a.getAttribute("href")), toc: $$("#toc-list li").map(x => x.dataset.for),
              objects: $$("#app *").filter(x => x.textContent.includes("[object ")).length, since: text("#since .evlog summary"), ci: text("#ci .ci-err"), local: $("#local pre").textContent };""")
        self.assertEqual(got["ids"], ["about", "now", "threads", "ci", "changes", "local"])
        self.assertEqual(got["pill"], ["Open"])
        for want in ("hanako", "1 個のファイルを変更", "+3", "−1", "#5"):
            self.assertIn(want, got["meta"])
        self.assertEqual(got["strip"], "次: 差分を読む")
        # 次の一手はカードに 3 つまで出し、残りは畳む。指摘と CI に触れる最初の手だけが、そのセクションへ飛べる
        self.assertEqual(got["next"], [["差分を読む", "指摘に返信する", "CI の赤を見る"], ["残りの指摘も見る"]])
        self.assertEqual(got["more"], ["ほかに 1 手"])
        self.assertEqual(got["go"], ["#threads", "#ci"])
        self.assertEqual(got["toc"], ["about", "points", "explain", "now", "since", "threads", "ci", "changes", "local"])
        self.assertEqual(len(got["since"]), 1)
        self.assertEqual(got["objects"], 0)  # 要素の並びを字にした「[object HTMLSpanElement]」が出ない（コマ送りの字幕で起きた）
        self.assertEqual(got["ci"], ["落ちた", "ログの期限切れ"])
        self.assertIn("変更なし", got["local"])
        self.assertIn("2 件", got["foot"])  # AI の分と機械の分を合わせる

    def test_a_topic_without_material_shows_only_what_it_has(self) -> None:
        # 会話の話題には、PR の入力データが無い。空のセクションを出さず、描く間に落ちない
        got = draw(None, {"title": "話題", "headline": "一言", "where": "昨日話した", "turn": "止めている物は無い", "next": ["読む"], "unseen": []}, """
            return { ids: $$("#app > section.sec").map(x => x.id), h1: $("h1").textContent.trim(), pill: text(".pr-head .state"), foot: $$(".foot").length };""")
        self.assertEqual(got, {"ids": ["now"], "h1": "話題", "pill": ["会話の話題"], "foot": 0})

    def test_missing_material_never_turns_into_words(self) -> None:
        # 値の無い所（null・undefined）を DOM にそのまま渡すと、その名前の字が読む人に見える。前回からの出来事が無いときに出た
        quiet: Page = {**full_data(), "events": [], "mine": None}
        # 見出しとつながる件の鍵まで無い物は、本体の組む関数は作らない。ページの JS が無い鍵で落ちないことを見るため、型を外して渡す
        bare = cast(Page, {**full_data(), "anchor": "", "mine": None, "events": [], "status": [], "threads": [], "ci": [], "views": [],
                           "local": "", "head": {}, "links": {}})
        least = {"title": "話題", "headline": "一言", "where": "昨日話した", "turn": "無い", "next": ["読む"], "unseen": []}
        for data, f in ((quiet, full_fields()), (bare, full_fields(points=None, figure=None)), (bare, least), (None, least)):
            with self.subTest(events=data and data["events"], fields=sorted(f)):
                got = draw(data, f, """
                    const words = $$("body *:not(script):not(style)").flatMap(x => [...x.childNodes]).filter(n => n.nodeType === 3).map(n => n.data);
                    return { bad: words.filter(w => /null|undefined|NaN/.test(w)), since: $$("#since > :not(.nb-h)").map(x => x.textContent) };""")
                self.assertEqual(got, {"bad": [], "since": [f["where"]]})

    def test_words_of_this_page_are_marked_with_the_longest_match(self) -> None:
        got = draw(full_data(), full_fields(), """
            const p = $("#explain p");
            return { terms: $$(".term", p).map(x => [x.textContent, x.title]), dt: text(".terms dt"), code: $("#explain code").textContent,
              links: $$("#explain a").map(a => a.getAttribute("href")), mention: text("#explain .mention") };""")
        self.assertEqual(got["terms"], [["連鎖の端", "一番内側の例外"]])
        self.assertEqual(got["dt"], ["連鎖", "連鎖の端"])
        self.assertEqual((got["code"], got["links"], got["mention"]), ("code", ["https://github.com/o/r/issues/3"], ["@hanako"]))


class FiguresTest(unittest.TestCase):
    """図の形ごとに、AI が宣言した物が出るか。"""

    def test_graph_draws_before_and_after_with_only_their_own_boxes(self) -> None:
        got = draw(full_data(), full_fields(figure=GRAPH), """
            const panels = $$(".g-panel").map(p => ({ boxes: $$(".g-node", p).map(n => [n.dataset.id, n.classList.contains("new"), n.classList.contains("gone")]),
              b: [$('.g-node[data-id="b"]', p).firstChild.textContent, $$(".flds > span", p).map(x => x.textContent)], lines: $$("path.g-edge", p).map(e => e.dataset.e), groups: $$("rect.g-group", p).length }));
            return { panels, ph: text(".fig .ph"), hit: $$('.g-node[data-id="b"]').every(n => n.getAttribute("role") === "button"),
              plain: $$('.g-node[data-id="a"]').every(n => !n.hasAttribute("role")), nan: $(".fig").outerHTML.includes("NaN") };""")
        before, after = got["panels"]
        self.assertEqual(got["ph"], ["変更前", "変更後"])
        self.assertEqual(before["boxes"], [["a", False, False], ["b", False, False], ["d", False, True]])
        self.assertEqual(after["boxes"], [["a", False, False], ["b", False, False], ["c", True, False]])
        self.assertEqual((before["b"], after["b"]), (["前の判定", []], ["判定", ["codeint"]]))  # 増えたフィールドは変更後だけに出る
        self.assertEqual((before["lines"], after["lines"]), (["a>b", "b>d"], ["a>b", "b>c"]))
        self.assertEqual((before["groups"], after["groups"], got["hit"], got["plain"], got["nan"]), (1, 1, True, True, False))

    def test_any_graph_the_field_check_accepts_is_laid_out_in_full(self) -> None:
        # 箱・線・囲みの組み合わせと id の付け方によって、配置の部品 dagre が例外を投げ、ページがそこで止まった。id には、くっつけると
        # 同じ字になる組（a と bc・ab と c。dagre は両端の id をつないで線の鍵にする）と、囲みと同じ id を入れる
        rng, graphs = random.Random(1), []
        ids = ["g0", "grp:g0", "grp:g1", "length", "constructor", *("".join(x) for n in (1, 2, 3) for x in itertools.product("abc", repeat=n))]
        for _ in range(60):
            groups = [{"id": f"g{i}", "text": f"囲み {i}"} for i in range(rng.randint(0, 6))]
            nodes = [{"id": i, "text": "箱" * rng.randint(1, 20)} for i in rng.sample(ids, rng.randint(1, 20))]
            for n in nodes:
                if groups and rng.random() < 0.8:
                    n["group"] = rng.choice(groups)["id"]
            edges = [{"from": rng.choice(nodes)["id"], "to": rng.choice(nodes)["id"]} for _ in range(rng.randint(0, 30))]
            for e in edges:
                if rng.random() < 0.6:
                    e["text"] = "線" * rng.randint(1, 18)
            graphs.append({"kind": "graph", "dir": rng.choice(["LR", "TB"]), "groups": groups, "nodes": nodes, "edges": edges})
            self.assertEqual(catchup_html.validate_fields(fields(figure=graphs[-1])), [])
        got = draw(full_data(), full_fields(figure=graphs), """
            return { figs: $$(".fig").map(x => [$$(".g-node", x).length, $$("path.g-edge", x).length, x.outerHTML.includes("NaN")]), last: $("#local pre").textContent };""")
        self.assertEqual(got["figs"], [[len(g["nodes"]), len(g["edges"]), False] for g in graphs])
        self.assertIn("変更なし", got["last"])

    def test_a_line_back_to_its_own_box_stays_beside_the_box_and_touches_it(self) -> None:
        # 自分への線は、箱の縁から出て同じ箱の縁へ戻り、箱に重ならない（配置の部品 dagre の 3.1.0〜3.1.5 の配布物では、重なるか離れた）。
        # 線の付く側は図の向きで決まる: つながらない箱は横 1 列（TB）で右、つながる箱は左から右（LR）で下。字のある線とない線の両方で見る
        nodes = [{"id": i, "text": "箱" * n} for i, n in (("a", 1), ("b", 6), ("c", 14))]
        loops = [{"from": "a", "to": "a"}, {"from": "b", "to": "b", "text": "もう一度"}, {"from": "c", "to": "c"}, {"from": "c", "to": "c", "text": "回す"}]
        row = {"kind": "graph", "dir": "TB", "nodes": nodes, "edges": loops}
        chain = {"kind": "graph", "dir": "LR", "nodes": nodes, "edges": [*loops, {"from": "a", "to": "b"}, {"from": "b", "to": "c"}]}
        got = draw(full_data(), full_fields(figure=[row, chain]), LOOPS)
        self.assertEqual(got, [[["右", True]] * len(loops), [["下", True]] * len(loops)])

    def test_the_words_of_every_line_fit_in_the_panel_that_cuts_off_the_rest(self) -> None:
        # 図の枠は範囲の外を切るので、線の字はどれも横の範囲に入る。箱より広い字を、端の箱の自分への線に置く。
        # 箱がつながる図は左から右（LR）、つながらない図は横 1 列（TB）で組まれる
        nodes = [{"id": i, "text": "箱"} for i in "abc"]
        loops = [{"from": i, "to": i, "text": "字" * 40} for i in "ac"]
        chain = {"kind": "graph", "dir": "LR", "nodes": nodes, "edges": [*loops, {"from": "a", "to": "b", "text": "次"}, {"from": "b", "to": "c", "text": "次"}]}
        row = {"kind": "graph", "dir": "TB", "nodes": nodes, "edges": loops}
        got = draw(full_data(), full_fields(figure=[chain, row]), LABELS)
        self.assertEqual(got, [[True] * 4, [True] * 2])

    def test_a_figure_that_cannot_be_drawn_leaves_the_rest_of_the_page(self) -> None:
        # 例外を投げた図は、その枠に描けなかったことを書く。ほかの図と下のセクションは全部出る。例外は隠さず外へ知らせる
        page = catchup_html.page_template().replace("function compareFigure(F) {", 'function compareFigure(F) { throw new Error("描けない図");', 1)
        data, f = full_data(), full_fields(figure=[GRAPH, COMPARE, SEQUENCE])
        page = catchup_html.build_html(page, data, f, catchup_html.index_entry(data, catchup_html.parse_fields(f), "o-r/7.html", dt.datetime(2026, 10, 15)))
        with self.assertRaisesRegex(AssertionError, "描けない図"):
            page_js.render(page, "return 1;")
        got = page_js.render(page, HELPERS + """
            return { ids: $$("#app > section.sec").map(x => x.id), notes: $$(".fig").map(x => $$(".note", x).length), captions: text(".fig figcaption"),
              boxes: $$(".g-node").length > 0, actors: text(".seq-actor"), toc: $$("#toc-list li").length > 0 };""", broken=True)
        self.assertEqual(got, {"ids": ["about", "now", "threads", "ci", "changes", "local"], "notes": [0, 1, 0], "captions": ["流れ", "値", "やり取り"],
                               "boxes": True, "actors": ["利用者", "server"], "toc": True})

    def test_boxes_and_lines_of_the_same_name_keep_their_own_code_and_highlight(self) -> None:
        # 箱の id は図ごとにしか一意でない（変更前と変更後の図に同じ "api" を置く）。同じ箱の間に、同じ言葉の線が 2 本在ることもある
        retry, docs = [{"path": "app/retry.py"}], [{"path": "docs/x.md"}]
        first = {"kind": "graph", "nodes": [{"id": "a", "text": "入口"}, {"id": "api", "text": "前の受け口", "points": [1], "code": retry}],
                 "edges": [{"from": "a", "to": "api", "text": "呼ぶ", "code": retry}, {"from": "a", "to": "api", "text": "呼ぶ", "code": docs}]}
        last = {"kind": "graph", "nodes": [{"id": "api", "text": "後の受け口", "points": [2], "code": docs}]}
        got = draw(full_data(), full_fields(figure=[first, COMPARE, last]), """
            const figs = $$(".fig"), api = figs.map(f => $('.g-node[data-id="api"]', f));
            const codeOf = x => { press(x); press($(".pop-own")); const path = $(".code-dlg-head .muted").textContent; key(document, "Escape"); return path; };
            const out = { boxes: [api[0], api[2]].map(codeOf), lines: $$(".g-elabel", figs[0]).map(codeOf) };
            $("#point-2 summary").dispatchEvent(new MouseEvent("mouseenter"));
            out.lit = [api[0], api[2]].map(x => x.classList.contains("pk-hl"));
            return out;""")
        self.assertEqual(got, {"boxes": ["app/retry.py", "docs/x.md"], "lines": ["app/retry.py", "docs/x.md"], "lit": [False, True]})

    def test_graph_is_drawn_again_for_the_room_it_has(self) -> None:
        # 目次の形を決めた後の幅で描き、幅が変わったら描き直す（描いた時の幅のままだと、狭めた窓で図が枠からはみ出した）。
        # 外れた箱に付いた札は閉じる
        got = draw(full_data(), full_fields(figure=GRAPH), """
            const width = () => parseFloat($(".g-fit").style.width), frame = () => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
            const first = $(".g-fit"), wide = width(); window.setRoom(1300); await frame();
            const steady = first === $(".g-fit"); press($('.g-node[data-id="b"]'));
            window.setRoom(420); await frame();
            const narrow = width(), pops = $$(".pop").length, drawn = $(".g-fit");
            window.setRoom(420); await frame();
            return { steady, shrunk: narrow < wide, pops, kept: drawn === $(".g-fit") };""")
        self.assertEqual(got, {"steady": True, "shrunk": True, "pops": 0, "kept": True})

    def test_playing_a_figure_lights_the_boxes_and_lines_of_the_step(self) -> None:
        got = draw(full_data(), full_fields(figure=[GRAPH, SEQUENCE, STEPS]), """
            const out = $$(".fig").map(fig => {
              press($$(".pl-dot", fig)[1]);
              const on = $$(".on", fig).filter(x => !x.classList.contains("pl-dot")).map(x => x.dataset.id || x.dataset.k || x.className);
              const cap = $(".pl-cap", fig).textContent;
              press($(".pl-btn.ghost", fig));
              return { on, cap, rest: $$(".on", fig).length };
            });
            const btn = $(".pl-btn"); press(btn); const started = btn.textContent; press(btn);
            return { out, started, stopped: btn.textContent };""")
        graph, seq, steps = got["out"]
        self.assertEqual(graph["on"], ["c"])
        self.assertEqual(len(seq["on"]), 1)
        self.assertEqual(steps["on"], ["1"])
        self.assertEqual([x["cap"] for x in got["out"]], ["2 / 2　exit へ出る", "2 / 3　数える", "2 / 2　描く"])
        self.assertEqual([x["rest"] for x in got["out"]], [0, 0, 0])
        self.assertEqual((got["started"], got["stopped"]), ("⏸ 止める", "▶ 順に見る"))

    def test_sequence_compare_table_and_steps_show_what_changed(self) -> None:
        got = draw(full_data(), full_fields(figure=[SEQUENCE, COMPARE, TABLE]), """
            return { actors: text(".seq-actor"), rows: text(".seq-row"), gone: $$(".seq-row.gone").length, cmp: text(".cmp > div"),
              cells: text(".tb td"), tags: text(".tb .sc-tag"), chg: $$(".tb td.chg").length, legend: text(".g-legend span") };""")
        self.assertEqual(got["actors"], ["利用者", "server"])
        self.assertEqual(got["rows"], ["1頼む", "2（新）数える", "3（消）返す"])
        self.assertEqual(got["gone"], 1)
        self.assertEqual(got["cmp"], ["", "変更前", "", "変更後", "待ち", "30 秒", "→", "10 秒", "上限", "（なし）", "→", "3 回"])
        self.assertEqual((got["cells"], got["tags"], got["chg"]), (["✓", "– → ✓", "–", "–"], ["新"], 1))
        self.assertEqual(got["legend"], ["この PR で増えるやり取り", "この PR でなくなるやり取り"])

    def test_screen_shows_each_part_before_and_after(self) -> None:
        got = draw(full_data(), full_fields(figure=[SCREEN, STEPS]), """
            const [before, after] = $$(".sc-win");
            return { bar: text(".sc-bar span"), input: [before, after].map(w => $(".sc-input", w).textContent), on: $$(".sc-opt.on", after).map(x => x.textContent),
              select: $(".sc-select", after).firstChild.textContent, tab: $(".sc-tabs .on", after).textContent, toggle: [before, after].map(w => $$(".sc-toggle i.on", w).length),
              list: [before, after].map(w => $$(".sc-list li", w).length), rows: $$(".sc-row.end", after).map(r => $$(".sc-btn", r).map(b => b.className)),
              dis: $$(".sc-input.dis", after).length, lanes: text(".st-lane"), cards: text(".st-card") };""")
        self.assertEqual(got["bar"], ["設定", "設定"])
        self.assertEqual(got["input"], ["前の値", "後の値"])
        self.assertEqual((got["on"], got["select"], got["tab"]), (["降順", "丙"], "甲", "二"))
        self.assertEqual((got["toggle"], got["list"]), ([0, 1], [1, 0]))
        self.assertEqual(got["rows"], [["sc-btn pri", "sc-btn"]])  # inline の部品は前の部品と同じ行に並ぶ
        self.assertEqual((got["dis"], got["lanes"], got["cards"]), (1, ["人", "機械"], ["朝手打つ", "描く0.5 秒"]))

    def test_free_html_is_drawn_inside_a_shadow_without_scripts_images_or_handlers(self) -> None:
        got = draw(full_data(), full_fields(figure=HTML_FIGURE), """
            const root = $(".hf-host").shadowRoot;
            return { text: $("div", root).textContent, attrs: $("div", root).attributes.length, bad: $$("script, img", root).length, hacked: window.hacked === undefined };""")
        self.assertEqual(got, {"text": "自由", "attrs": 0, "bad": 0, "hacked": True})


class PressTest(unittest.TestCase):
    """押したときに起きること。"""

    def test_pressing_a_box_opens_its_changes_and_code_and_pressing_again_closes(self) -> None:
        got = draw(full_data(), full_fields(figure=GRAPH), """
            const box = $('.g-node[data-id="b"]'), out = {};
            press(box);
            out.title = $(".pop-head b").textContent; out.items = text(".pop-t"); out.marked = box.classList.contains("pop-on");
            press(box); out.again = $$(".pop").length;
            press(box); press($(".pop-own")); out.code = $("dialog.code-dlg").hasAttribute("open") && $(".code-dlg-body").textContent.includes("more = 2");
            press($(".code-dlg-head button")); out.closed = !$("dialog.code-dlg").hasAttribute("open");
            press($(".g-elabel.hit")); out.line = text(".pop-t"); key(document, "Escape"); out.escape = $$(".pop").length;
            key(box, "Enter"); out.enter = $$(".pop").length; press(document.body); out.outside = $$(".pop").length;
            out.scrolled = window.scrolled.length;
            return out;""")
        self.assertEqual(got, {"title": "判定", "items": ["1連鎖をたどる"], "marked": True, "code": True, "closed": True, "again": 0,
                               "line": ["2文書を直す"], "escape": 0, "enter": 1, "outside": 0, "scrolled": 0})

    def test_changes_list_opens_in_place_and_lights_the_boxes(self) -> None:
        got = draw(full_data(), full_fields(figure=GRAPH), """
            const sum = $("#point-1 summary"), lit = () => $$(".g-node.pk-hl").map(x => x.dataset.id), out = { titles: text(".pk-t"), off: text(".pk-off"), groups: text(".pk-grp") };
            sum.dispatchEvent(new MouseEvent("mouseenter")); out.lit = lit();
            sum.dispatchEvent(new MouseEvent("mouseleave")); out.after = lit();
            const all = $(".pk-all"); press(all); out.open = $$("details.pk[open]").length; out.label = all.textContent;
            press(all); out.shut = $$("details.pk[open]").length;
            press($("#point-2 .pk-cbtn")); out.code = $(".code-dlg-head b").textContent;
            return out;""")
        # 同じ束ねの項は、その束ねが最初に出た所へ寄せる。図の箱にも線にも結んでいない項には印を付ける
        self.assertEqual(got, {"titles": ["連鎖をたどる", "名前を替える", "文書を直す"], "off": ["図の外"], "groups": ["判定"],
                               "lit": ["b", "b"], "after": [], "open": 3, "label": "すべて閉じる", "shut": 0, "code": "2. 文書を直す"})

    def test_changes_switch_ranges_and_fold_files_untouched_since(self) -> None:
        got = draw(full_data(), full_fields(), """
            const files = () => $$("#changes .d2h-file-wrapper").map(w => [w.id, w.classList.contains("collapsed"), $(".d2h-file-header", w).getAttribute("aria-expanded")]);
            const out = { first: files(), note: $("#changes .note").textContent };
            const [since, all] = $$("#changes .seg button");
            press(all); out.all = files(); out.pressed = [since, all].map(b => b.getAttribute("aria-pressed"));
            const head = $("#changes .d2h-file-header"); press(head); out.folded = files()[0][1]; key(head, "Enter"); out.unfolded = files()[0][1];
            out.counts = text("#changes .fh-extra"); out.link = $("#changes .fh-extra a").getAttribute("href");
            press($("#threads .after .go")); out.back = files().length; out.scrolled = window.scrolled;
            return out;""")
        retry, docs = f"file-{RETRY}", f"file-{DOCS}"
        self.assertEqual(got["first"], [[retry, False, "true"]])
        self.assertEqual(got["note"], "2 commit GitHub で開く")
        self.assertEqual(got["all"], [[retry, False, "true"], [docs, True, "false"]])  # 前回から変わっていない file は畳む
        self.assertEqual(got["pressed"], ["false", "true"])
        self.assertEqual((got["folded"], got["unfolded"]), (True, False))
        self.assertEqual(got["counts"], ["+2−1GitHub", "+1−1GitHub"])
        self.assertEqual(got["link"], f"https://github.com/o/r/pull/7/files#{RETRY}")
        self.assertEqual((got["back"], got["scrolled"]), (1, [retry]))  # 指摘から飛ぶと「前回から」に戻って file を出す

    def test_threads_mark_the_line_and_draw_comments_harmless(self) -> None:
        got = draw(full_data(), full_fields(), """
            const [mine, other] = $$("#threads .thread");
            return { sub: $("#threads .sub").textContent, labels: $$(".thread-head .label", mine).map(x => x.textContent), where: text("#threads .path-link"), who: [mine, other].map(t => $$(".c-head b", t).map(b => b.textContent)),
              lines: [mine, other].map(t => $$("tr.is-commented", t).map(r => [".line-num1", ".line-num2"].map(q => $(q, r).textContent.trim()))), strong: $("strong", mine).textContent, img: $$("img", mine).length,
              hrefs: $$(".c-body a", mine).map(a => a.getAttribute("href")), raw: $(".c-body:not(.clamp)", mine).textContent.includes("<img src=x onerror=alert(1)>"),
              reply: $$(".thread-foot a").map(a => a.getAttribute("href")), after: $$(".after", mine).length };""")
        self.assertEqual(got["sub"], "2 件 · うち 1 件が自分の返すターン")
        self.assertEqual(got["labels"], ["行がずれている", "前回から変更あり", "自分が返すターン"])
        self.assertEqual(got["where"], ["app/retry.py:12", "app/retry.py:11（削除された側。base の版の行）"])  # 端末の thread_where と同じ言葉
        self.assertEqual(got["who"], [["自分", "hanako"], ["jiro", "自分"]])
        # 印は、今の版への指摘なら今の版の 12 行目、削除された側への指摘なら前の版の 11 行目に付く（[前の版の行, 今の版の行]）
        self.assertEqual(got["lines"], [[["", "12"]], [["11", ""]]])
        self.assertEqual((got["strong"], got["img"], got["raw"]), ("直した", 0, True))
        self.assertEqual(got["hrefs"], ["https://github.com/o/r/issues/12", "https://example.invalid/"])
        self.assertEqual((got["reply"], got["after"]), (["https://example.invalid/t/1"], 1))

    def test_toc_folds_on_wide_windows_and_overlays_on_narrow_ones(self) -> None:
        probe = """
            const cls = () => ["toc-on", "toc-narrow", "toc-shut"].filter(c => document.body.classList.contains(c)), btn = $(".toc-btn");
            const out = { start: cls(), label: btn.textContent };
            press(btn); out.pressed = cls(); out.kept = localStorage.getItem("catchup.toc");
            key(document, "Escape"); out.escape = cls();
            window.innerWidth = NEW_WIDTH; window.dispatchEvent(new Event("resize")); out.resized = cls();
            return out;"""
        wide = draw(full_data(), full_fields(), probe.replace("NEW_WIDTH", "900"))
        self.assertEqual(wide, {"start": ["toc-on"], "label": "折りたたむ", "pressed": ["toc-on", "toc-shut"], "kept": "shut",
                                "escape": ["toc-on", "toc-shut"], "resized": ["toc-narrow", "toc-shut"]})
        narrow = draw(full_data(), full_fields(), probe.replace("NEW_WIDTH", "1400"), width=900)
        self.assertEqual(narrow, {"start": ["toc-narrow", "toc-shut"], "label": "目次を開く", "pressed": ["toc-narrow"], "kept": None,
                                  "escape": ["toc-narrow", "toc-shut"], "resized": ["toc-on"]})

    def test_overlaid_toc_closes_when_a_link_or_the_page_is_pressed(self) -> None:
        # 本文に重ねたままだと、飛んだ先の本文を隠す。広い時は本文の左に並ぶので閉じない
        probe = """
            const shut = () => document.body.classList.contains("toc-shut"), btn = $(".toc-btn"), out = [];
            for (const x of [$(".toc a"), document.body]) { if (shut()) press(btn); const before = shut(); press(x); out.push([before, shut()]); }
            return out;"""
        self.assertEqual(draw(full_data(), full_fields(), probe, width=900), [[False, True], [False, True]])
        self.assertEqual(draw(full_data(), full_fields(), probe), [[False, False], [False, False]])

    def test_sections_above_a_broken_one_stay_on_the_page(self) -> None:
        # 差分を描く部品が読めないと指摘のセクションで止まる。その上の「いまのターン」までは読める
        page = catchup_html.page_template().replace("const D2H = ", "window.Diff2HtmlUI = null; const D2H = ", 1)
        data, f = full_data(), full_fields(points=None, figure=None)
        page = catchup_html.build_html(page, data, f, catchup_html.index_entry(data, catchup_html.parse_fields(f), "o-r/7.html", dt.datetime(2026, 10, 15)))
        with self.assertRaisesRegex(AssertionError, "Diff2HtmlUI"):
            page_js.render(page, "return 1;")
        ids = page_js.render(page, HELPERS + 'return $$("#app > section.sec").map(x => x.id);', broken=True)
        self.assertEqual(ids, ["about", "now"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--has-jsdom"]:
        sys.exit(0 if page_js.has_jsdom() else 1)
    unittest.main(verbosity=1)
