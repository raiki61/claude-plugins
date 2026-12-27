"""catchup の HTML のページの試験の部品: ページのフィールド（FieldsTest）・差分の読み（DiffTest）・ページの組み立て（PageTest）。"""
from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib
import re
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from typing import Optional, TypedDict

from catchup_case_fixtures import blank_page, ROOT
from catchup_html_fixtures import DIFF, fields, page_of
import catchup_html
import catchup_pagetypes
from kit import gitdiff
import page_js
from typed_values import given


class Cand(TypedDict):
    """図の形の候補（calc.js の graphCands）。k は幅を決める枚、side は前後を左右に並べる形か、over は窓から出る px"""

    k: int
    zoom: float
    side: bool
    over: float


def _drawn_width(cand: Cand, dims: Sequence[Mapping[str, int]], phased: bool) -> float:
    """候補を描いた実の幅。上下に積む形は「図の幅 × 倍率 + 左の札の列 64px」、左右に並べる形は「2 枚 × 図の幅 × 倍率 + 間 48px」"""
    sheet = dims[cand["k"]]["w"] * cand["zoom"]
    return 2 * sheet + 48 if cand["side"] else sheet + (64 if phased else 0)


class FieldsTest(unittest.TestCase):
    def test_sample_passes(self) -> None:
        self.assertEqual(catchup_html.validate_fields(catchup_html.SAMPLE_FIELDS), [])
        self.assertEqual(catchup_html.validate_fields(fields(figure=None)), [])

    def test_missing_and_unknown_keys_are_named_in_japanese(self) -> None:
        f = fields()
        del f["where"]
        f["headlin"] = "typo"
        errs = catchup_html.validate_fields(f)
        self.assertTrue(any("where がない" in e for e in errs), errs)
        self.assertTrue(any("知らないフィールド headlin" in e for e in errs), errs)

    def test_lists_have_bounds(self) -> None:
        self.assertTrue(any("next は 1〜6 個" in e for e in catchup_html.validate_fields(fields(next=[]))))
        self.assertTrue(any("explain は 0〜6 個" in e for e in catchup_html.validate_fields(fields(explain=["a"] * 7))))
        self.assertTrue(any("空でない文字列の並び" in e for e in catchup_html.validate_fields(fields(next=["", "x"]))))
        self.assertTrue(any("空でない文字列の並び" in e for e in catchup_html.validate_fields(fields(next="差分を読む"))))

    def test_figure_kind_is_chosen_by_the_writer_and_named(self) -> None:
        self.assertTrue(any("figure.kind は graph・sequence・compare" in e
                            for e in catchup_html.validate_fields(fields(figure={"rows": []}))))
        self.assertTrue(any("figure.kind は" in e for e in catchup_html.validate_fields(fields(figure={"kind": "flow", "rows": []}))))

    def test_figure_kind_message_names_a_doc_that_exists(self) -> None:
        # 言い分が指す決まりの文書が在る（スキルの別ファイルを分け直したとき、古い名前が残ると AI が開けない）
        errs = catchup_html.validate_fields(fields(figure={"kind": "flow"}))
        docs = [d for e in errs for d in re.findall(r"skills/catchup/references/[\w-]+\.md", e)]
        self.assertTrue(docs, errs)
        for d in docs:
            self.assertTrue((ROOT / "attention" / d).is_file(), d)

    def test_graph_declares_boxes_and_relations_without_coordinates(self) -> None:
        ok = {"kind": "graph", "dir": "TB", "groups": [{"id": "job", "text": "毎晩のジョブ"}], "nodes": [
            {"id": "a", "text": "入口", "group": "job"},
            {"id": "b", "text": "原因の連鎖をたどる", "was": "1 段だけ見る", "sub": "包まれた例外"},
            {"id": "c", "text": "4 で終わる", "in": "after"}],
            "edges": [{"from": "a", "to": "b", "text": "渡す"}, {"from": "b", "to": "c", "in": "after", "dashed": True}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        bad = {"kind": "graph", "dir": "RL", "nodes": [
            {"id": "a", "text": "x", "x": 10, "group": "nope", "tone": "red"},
            {"id": "a", "text": "y" * 41, "was": "z", "in": "after", "points": [1]}],
            "edges": [{"from": "a", "to": "q", "in": "later"}]}
        errs = catchup_html.validate_fields(fields(figure=bad))
        for want in ("figure.dir は LR", "nodes[0] に知らないフィールド x", "nodes[0].group は figure.groups", "nodes[0].tone は good か bad",
                     "nodes[1].id a が重なっている", "nodes[1].text は 40 文字まで", "nodes[1].was（変更前の文字）",
                     "nodes[1].points は points.items を書いたときだけ", "edges[0].to は figure.nodes の id", "edges[0].in は before"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        too_many = {"kind": "graph", "nodes": [{"id": str(i), "text": "n"} for i in range(21)]}
        self.assertTrue(any("nodes は 1〜20 個" in e for e in catchup_html.validate_fields(fields(figure=too_many))))

    def test_graph_boxes_point_at_numbered_changes_and_code(self) -> None:
        data = page_of(DIFF)
        pts = {"items": [{"title": "終了コード", "after": "連鎖をたどる"}]}
        fig = {"kind": "graph", "nodes": [{"id": "a", "text": "入口", "points": [1], "code": [{"path": "app/retry.py"}]},
                                          {"id": "b", "text": "出口", "points": [2], "code": [{"path": "nope.py"}]}]}
        errs = catchup_html.validate_fields(fields(points=pts, figure=fig), data=data)
        self.assertTrue(any("nodes[1].points は変更点の番号（1〜1）" in e for e in errs), errs)
        self.assertTrue(any("nodes[1].code[0].path nope.py は差分にない" in e for e in errs), errs)
        self.assertFalse(any("nodes[0]" in e for e in errs), errs)
        code = catchup_html.point_code(data, fields(points=pts, figure=fig))
        self.assertEqual(list(code["nodes"]), ["0.a"])  # 図の番号.箱の id
        self.assertIn("+    new = 1", code["nodes"]["0.a"][0]["text"])
        # 増える・変わる箱に番号を付け忘れると、押してもコードが開かない。差分の外の物は [] で無いと示す
        fig2 = {"kind": "graph", "nodes": [{"id": "a", "text": "受け口の制限", "in": "after"},
                                           {"id": "b", "text": "手で作る値", "in": "after", "points": []},
                                           {"id": "c", "text": "入口", "was": "旧い入口", "points": [1]}]}
        errs = catchup_html.validate_fields(fields(points=pts, figure=fig2))
        self.assertTrue(any("nodes[0] はこの PR で増える・消える・変わる箱" in e for e in errs), errs)
        self.assertFalse(any("nodes[1]" in e or "nodes[2]" in e for e in errs), errs)

    def test_edges_carry_points_and_code_including_files_outside_the_diff(self) -> None:
        # 線は流れるデータ。受け先の型はこの PR で変えていなくても、PR の先頭の版から引いて見せる
        data = page_of(DIFF)
        head = {"app/schema.py": ["import x", "", "class Order:", "    id: int", "    note: str"]}
        read = head.get
        pts = {"items": [{"title": "終了コード", "after": "連鎖をたどる"}]}
        fig = {"kind": "graph", "nodes": [{"id": "a", "text": "入口"}, {"id": "b", "text": "出口"}],
               "edges": [{"from": "a", "to": "b", "text": "注文を渡す", "in": "after", "points": [1],
                          "code": [{"path": "app/schema.py", "find": "class Order"}]},
                         {"from": "b", "to": "a", "text": "返す", "in": "after"},
                         {"from": "a", "to": "a", "code": [{"path": "app/none.py", "find": "x"}]},
                         {"from": "b", "to": "b", "code": [{"path": "app/schema.py", "find": "class Nope"}]}]}
        f = fields(points=pts, figure=fig)
        errs = catchup_html.validate_fields(f, data=data, read=read)
        self.assertFalse(any("edges[0]" in e for e in errs), errs)
        self.assertTrue(any("edges[1] はこの PR で増える・消える線" in e for e in errs), errs)
        self.assertTrue(any("edges[2].code[0].path app/none.py は差分になく、PR の先頭の版でも読めない" in e for e in errs), errs)
        self.assertTrue(any("edges[3].code[0].find 'class Nope'" in e for e in errs), errs)
        # 読めないとき（材料に head.oid が無い）は、差分の外は今まで通り止める
        self.assertTrue(any("edges[0].code[0].path app/schema.py は差分にない" in e for e in catchup_html.validate_fields(f, data=data)))
        code = catchup_html.point_code(data, f, read)["edges"]["0.0"][0]
        self.assertTrue(code["outside"])
        self.assertIn("@@ -1,5 +1,5 @@", code["text"])
        self.assertIn(" class Order:", code["text"])

    def test_parallel_edges_between_the_same_boxes_keep_their_own_code_and_highlight(self) -> None:
        # 同じ箱の間に線が 2 本在っても、コードと光り方は線ごと（"from>to" の鍵だと 2 本が 1 つに混ざる）
        data = page_of(DIFF)
        nodes = [{"id": "a", "text": "入口"}, {"id": "b", "text": "出口"}]
        g1 = {"kind": "graph", "nodes": nodes, "edges": [
            {"from": "a", "to": "b", "text": "一本目", "code": [{"path": "app/retry.py", "find": "new = 1"}]},
            {"from": "a", "to": "b", "text": "二本目", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        g2 = {"kind": "graph", "nodes": nodes, "edges": [{"from": "a", "to": "b", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        code = catchup_html.point_code(data, fields(figure=[g1, {"kind": "compare", "rows": []}, g2]))["edges"]
        self.assertEqual(sorted(code), ["0.0", "0.1", "2.0"])  # 図の番号.線の番号。図の並びのまま（compare も数える）
        self.assertIn("new = 1", code["0.0"][0]["text"])
        self.assertIn("+b", code["0.1"][0]["text"])
        # コマ送りは AI の書く "from>to" のまま（2 本とも光る）。ページの側は線の番号で光らせる
        play = dict(g1, play=[{"text": "x", "edges": ["a>b"]}, {"text": "y", "nodes": ["a"]}])
        self.assertEqual(catchup_html.validate_fields(fields(figure=play)), [])

    def test_boxes_with_the_same_id_in_two_figures_keep_their_own_code_and_highlight(self) -> None:
        # 箱の id は図ごとにしか一意でない（変更前と変更後の図に同じ "api" を置く）。id だけの鍵だと、後の図のコードが
        # 前の図の箱を上書きし、コードの無い箱が押せる箱になって別の図のコードを開き、変更点の光らせが別の図の箱にも出た
        data = page_of(DIFF)
        pts = {"items": [{"title": "終了コード", "after": "連鎖をたどる"}, {"title": "文書", "after": "直す"}]}
        g1 = {"kind": "graph", "nodes": [{"id": "api", "text": "前の受け口", "points": [1],
                                          "code": [{"path": "app/retry.py", "find": "new = 1"}]}]}
        g2 = {"kind": "graph", "nodes": [{"id": "api", "text": "後の受け口", "points": [2],
                                          "code": [{"path": "docs/x.md", "find": "b"}]}, {"id": "db", "text": "表"}]}
        code = catchup_html.point_code(data, fields(points=pts, figure=[g1, {"kind": "compare", "rows": []}, g2]))["nodes"]
        self.assertEqual(sorted(code), ["0.api", "2.api"])  # 図の番号.箱の id。図の並びのまま（compare も数える）
        self.assertIn("new = 1", code["0.api"][0]["text"])
        self.assertIn("+b", code["2.api"][0]["text"])
        # ページの側が自分の物を引くかは catchup-dom-suite.py が描いて見る
        page = catchup_html.page_template()
        self.assertIn("この PR では変えていない", page)
        long = {"kind": "graph", "nodes": [{"id": "a", "text": "入口"}, {"id": "b", "text": "出口"}],
                "edges": [{"from": "a", "to": "b", "text": "あ" * (catchup_html.EDGE_TEXT_CAP + 1)}]}
        self.assertTrue(any(f"edges[0].text は {catchup_html.EDGE_TEXT_CAP} 文字まで" in e for e in catchup_html.validate_fields(fields(figure=long))))

    def test_id_fields_given_a_list_or_object_are_reported_not_crashed(self) -> None:
        # id を書く所に並びや辞書を書いても、TypeError（unhashable）で落とさず、直す所として返す
        for v in ([], {}, ["a"], {"id": "a"}):
            graph = {"kind": "graph", "groups": [{"id": "g", "text": "囲み"}],
                     "nodes": [{"id": "a", "text": "あ", "group": v}, {"id": "b", "text": "い"}],
                     "edges": [{"from": v, "to": "b"}, {"from": "a", "to": v}],
                     "play": [{"text": "x", "nodes": [v], "edges": [v]}, {"text": "y", "nodes": ["a"]}]}
            errs = catchup_html.validate_fields(fields(figure=graph))
            for want in ("nodes[0].group は figure.groups の id", "edges[0].from は figure.nodes の id", "edges[1].to は figure.nodes の id",
                         "play[0].nodes は figure.nodes の id", "play[0].edges は figure.edges の線"):
                self.assertTrue(any(want in e for e in errs), (v, want, errs))
            seq = {"kind": "sequence", "actors": [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}],
                   "steps": [{"from": v, "to": "b", "text": "t"}]}
            self.assertTrue(any("steps[0].from は figure.actors の id" in e for e in catchup_html.validate_fields(fields(figure=seq))))
            steps = {"kind": "steps", "lanes": [{"id": "l", "text": "担い手"}], "steps": [{"text": "t", "lane": v}]}
            self.assertTrue(any("steps[0].lane は figure.lanes の id" in e for e in catchup_html.validate_fields(fields(figure=steps))))
            errs = catchup_html.validate_fields(fields(terms=[{"term": v, "means": "m"}, {"term": v, "means": "m"}]))
            self.assertTrue(any("terms[0].term は空でない文字列" in e for e in errs), errs)

    def test_sequence_lists_exchanges_between_actors(self) -> None:
        ok = {"kind": "sequence", "actors": [{"id": "ui", "text": "画面"}, {"id": "be", "text": "backend"}],
              "steps": [{"from": "ui", "to": "be", "text": "保存する", "in": "after"}, {"from": "be", "to": "be", "text": "検査する"},
                        {"from": "be", "to": "ui", "text": "古い返事", "in": "before", "tone": "bad"}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        errs = catchup_html.validate_fields(fields(figure={"kind": "sequence", "actors": [{"id": "ui", "text": "画面"}],
                                                 "steps": [{"from": "ui", "to": "db", "text": ""}]}))
        self.assertTrue(any("actors は 2〜6 個" in e for e in errs), errs)
        self.assertTrue(any("steps[0].text は空でない文字列" in e for e in errs), errs)

    def test_compare_figure(self) -> None:
        ok = {"kind": "compare", "rows": [{"name": "既定の待ち", "before": "30 秒", "after": "10 秒", "tone": "good"},
                                          {"name": "新しい設定", "after": "有効"}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        errs = catchup_html.validate_fields(fields(figure={"kind": "compare", "rows": [{"name": "x"}, {"before": "a"}]}))
        self.assertTrue(any("before か after の少なくとも一方" in e for e in errs), errs)
        self.assertTrue(any("rows[1].name" in e for e in errs), errs)

    def test_lead_is_one_short_sentence(self) -> None:
        self.assertEqual(catchup_html.validate_fields(fields(lead="包まれた切断も終了コード 4 にする。")), [])
        self.assertTrue(any("lead は 120 文字まで" in e for e in catchup_html.validate_fields(fields(lead="あ" * 121))))

    def test_where_and_turn_are_lists_of_short_facts(self) -> None:
        self.assertEqual(catchup_html.validate_fields(fields(where=["昨日指摘した", "作者が返信した"], turn=["止めているのは自分の返事"])), [])
        errs = catchup_html.validate_fields(fields(where=["あ" * 61], turn=["a"] * 5))
        self.assertTrue(any("where[0] は 60 文字まで" in e for e in errs), errs)
        self.assertTrue(any("turn は 1〜4 個" in e for e in errs), errs)
        # 一言と次の一手も短く（番号と件名はページの頭に出る）
        errs = catchup_html.validate_fields(fields(headline="あ" * 61, next=["い" * 61]))
        self.assertTrue(any("headline は 60 文字まで" in e for e in errs), errs)
        self.assertTrue(any("next[0] は 60 文字まで" in e for e in errs), errs)
        self.assertIn('facts(A.where, "nb-where")', catchup_html.page_template())  # 箇条で描く

    def test_points_are_short_enough_to_compare_side_by_side(self) -> None:
        ok = {"items": [{"title": "上限を足す", "before": "いくらでも保存できた", "after": "1000 文字までにする"}]}
        self.assertEqual(catchup_html.validate_fields(fields(points=ok)), [])
        long = {"items": [{"title": "あ" * 31, "before": "い" * 81, "after": "う" * 81}]}
        errs = catchup_html.validate_fields(fields(points=long))
        for want in ("title は 30 文字まで", "before は 80 文字まで", "after は 80 文字まで"):
            self.assertTrue(any(want in e for e in errs), (want, errs))

    def test_terms_define_local_words_outside_the_sentences(self) -> None:
        ok = [{"term": "ターン", "means": "利用者の 1 回の質問と回答の 1 往復"}]
        self.assertEqual(catchup_html.validate_fields(fields(terms=ok)), [])
        errs = catchup_html.validate_fields(fields(terms=ok + [{"term": "ターン", "means": "x", "see": "y"}]))
        self.assertTrue(any("重なっている" in e for e in errs) and any("知らないフィールド see" in e for e in errs))
        self.assertTrue(any("terms は 1〜16 個" in e for e in catchup_html.validate_fields(fields(terms=ok * 17))))
        self.assertTrue(any("means は 160 文字まで" in e for e in catchup_html.validate_fields(fields(terms=[{"term": "a", "means": "あ" * 161}]))))
        page = catchup_html.page_template()
        self.assertIn("このセクションに出てくる語", page)  # 説明の前に一覧で出す
        self.assertIn("termify(", page)          # 文の中の同じ語に意味を付ける

    def test_points_code_refs_are_checked_against_the_diff(self) -> None:
        data = page_of(DIFF)
        pts = {"items": [
            {"title": "終了コード", "before": "1 段だけ見る", "after": "連鎖をたどる",
             "code": [{"path": "app/retry.py", "find": "new = 1"}]},
            {"title": "説明", "after": "書き直す", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        self.assertEqual(catchup_html.validate_fields(fields(points=pts), data=data), [])
        code = catchup_html.point_code(data, fields(points=pts))["points"]
        self.assertEqual([c["path"] for c in code[0]], ["app/retry.py"])
        self.assertIn("+    new = 1", code[0][0]["text"])
        self.assertTrue(code[0][0]["text"].startswith("diff --git a/app/retry.py"))
        bad = {"items": [
            {"lane": "他", "title": "t", "after": "a", "code": [{"path": "nope.py"}]},
            {"title": "t", "after": "a", "code": [{"path": "app/retry.py", "lines": [10, 12]}]},
            {"title": "t", "after": "a", "code": [{"path": "app/retry.py", "find": "無い語"}]}]}
        errs = catchup_html.validate_fields(fields(points=bad), data=data)
        self.assertTrue(any("items[0] に知らないフィールド lane" in e for e in errs), errs)
        self.assertTrue(any("nope.py は差分にない" in e for e in errs), errs)
        # 行番号では指さない（行を知るには差分の枠まで読むことになり、読む量が大きく増える）
        self.assertTrue(any("items[1].code[0] に知らないフィールド lines（使えるフィールドは path・find）" in e for e in errs), errs)
        self.assertTrue(any("items[2].code[0] に当たる変更の塊がない" in e for e in errs), errs)
        # 材料が無い（会話の話題）なら、指す先の在る無しは見ない
        self.assertEqual(catchup_html.validate_fields(fields(points={"items": [{"title": "t", "after": "a",
                                                                       "code": [{"path": "x"}]}]})), [])
        self.assertTrue(any("points.items は 1〜10 個" in e
                            for e in catchup_html.validate_fields(fields(points={"items": []}))))

    def test_page_carries_the_code_of_points_and_boxes_and_the_layout_library(self) -> None:
        data, f = catchup_html.SAMPLE_DATA, catchup_html.SAMPLE_FIELDS
        entry = catchup_html.index_entry(data, catchup_html.parse_fields(f), "x.html", dt.datetime(2026, 1, 1))
        page = catchup_html.build_html(catchup_html.page_template(), data, f, entry)
        self.assertIn('"code": {"points": [[{"path": "app/retry.py"', page)
        self.assertIn('"nodes": {"0.walk": [{"path": "app/retry.py"', page)
        self.assertIn("埋め込み: @dagrejs/dagre 3.1.5", page)
        self.assertIn("Copyright (c) 2012-2014 Chris Pettitt", page)

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_graph_layout_keeps_text_at_full_size_before_height(self) -> None:
        # 候補は zoom（倍率）・cost（描いた高さ）・over（その倍率で窓から出る px。0 以下なら入る）を持つ。
        # 高さだけで形を選ぶと、縮めた形ほど低くて勝ち、横に長い図の字が 9px まで小さくなった。
        # 窓に入り等倍以上で読める形を先に絞り、その中で低いもの。窓に入らない形は読める形に数えない
        def pick(cands: Sequence[Mapping[str, object]]) -> str:
            chosen: str = page_js.calc(catchup_html.page_template(), f"CALC.pickLayout({json.dumps(cands)}).id")
            return chosen

        self.assertEqual(pick([{"id": "縮めて低い", "zoom": 0.8, "cost": 100, "over": 0}, {"id": "等倍で高い", "zoom": 1, "cost": 300, "over": -5},
                               {"id": "等倍でもっと高い", "zoom": 1.2, "cost": 400, "over": 0},
                               {"id": "入らない", "zoom": 1, "cost": 50, "over": 200}]), "等倍で高い")
        # 入る形がどれも縮めてあれば、縮め方が一番小さいもの（同じなら低いもの）
        self.assertEqual(pick([{"id": "a", "zoom": 0.7, "cost": 100, "over": 0}, {"id": "b", "zoom": 0.9, "cost": 500, "over": 0},
                               {"id": "c", "zoom": 0.9, "cost": 400, "over": 0}, {"id": "入らない", "zoom": 1, "cost": 10, "over": 50}]), "c")
        # どれも入らなければ、窓から出る幅が一番小さいもの（横に送る量が一番少ない）。倍率や低さで比べると、どれも下限の倍率で
        # 並び、前後の 2 枚を横に並べた形（幅が 2 倍）が低さで勝って、窓の 2 倍の幅を横に送らせた（PR3268 の図）
        self.assertEqual(pick([{"id": "上下に積む", "zoom": 0.7, "cost": 514, "over": 72},
                               {"id": "左右に並べる", "zoom": 0.7, "cost": 257, "over": 678}]), "上下に積む")
        self.assertEqual(pick([{"id": "高い", "zoom": 0.7, "cost": 500, "over": 30}, {"id": "低い", "zoom": 0.7, "cost": 300, "over": 30}]), "低い")
        # 図を描く関数がこの選び方を使うかは、下の test_graph_fits_the_frame_or_scrolls_the_least_at_any_width が見る（配線）

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_graph_fits_the_frame_or_scrolls_the_least_at_any_width(self) -> None:
        # 図（graph）は、描く幅に入る形があれば入る形を選び、無ければ横に送る幅が一番小さい形を選ぶ。
        # 実の幅は、上下に積む形が「図の幅 × 倍率 + 左の札の列 64px」、左右に並べる形が「2 枚 × 図の幅 × 倍率 + 間 48px」
        # （間は拡げ縮めしない）。ここではページの計算と別に実の幅を出して確かめる
        dims_set = [[{"w": 889, "h": 367}, {"w": 847, "h": 404}], [{"w": 300, "h": 900}, {"w": 1200, "h": 200}],
                    [{"w": 5000, "h": 300}, {"w": 700, "h": 3000}], [{"w": 120, "h": 80}, {"w": 90, "h": 150}]]
        for dims in dims_set:
            for phased in (True, False):
                for room in (206, 374, 614, 800, 994, 1314):
                    expr = (f"(() => {{ const c = CALC.graphCands({json.dumps(dims)}, {room}, {json.dumps(phased)});"
                            " return [c, CALC.pickLayout(c)]; })()")
                    cands, best = page_js.calc(catchup_html.page_template(), expr)
                    wide = [_drawn_width(c, dims, phased) for c in cands]
                    at = (dims, phased, room)
                    self.assertTrue(all(0.7 <= c["zoom"] <= 1.35 for c in cands), at)
                    self.assertTrue(all(abs(w - room - c["over"]) < 1e-6 for c, w in zip(cands, wide)), at)
                    if any(w <= room + 1 for w in wide):
                        self.assertLessEqual(_drawn_width(best, dims, phased), room + 1, at)
                    else:
                        self.assertEqual(_drawn_width(best, dims, phased), min(wide), at)
                    self.assertEqual(any(c["side"] for c in cands), phased, at)
        # 描くものの範囲: 前後の片方の枚に箱が 1 つも無くても、枚の高さは 0（-Infinity にならない）
        self.assertEqual(page_js.calc(catchup_html.page_template(), "[CALC.extent([], 8), CALC.extent([10, -4, 30], 8)]"), [[0, 0], [-12, 38]])

    def test_figures_fit_their_frame_or_scroll_sideways_at_any_width(self) -> None:
        # 図は、枠に収めるか、収まらない分を横に送れる（見切れ = スクロールでも届かない・黙って切れる、を作らない）
        tpl = catchup_html.page_template()
        css = re.findall(r"<style>(.*?)</style>", tpl[:tpl.index("</head>")], re.S)[-1]  # ページの CSS（前の塊は埋め込んだ部品の CSS）
        # 1. 真ん中・右に寄せる並べ方は safe にする。ただの center・flex-end は、枠より広い中身を左へはみ出させ、
        #    左へ出た分は横のスクロールでも届かない
        self.assertEqual(re.findall(r"justify-content:\s*(?:center|flex-end|end)\b", css), [])
        # 2. 幅で形を決める図が、描く所の幅に合わせて描き直すかは catchup-dom-suite.py が描いて見る
        # 3. 倍率は、等倍で組んで測った大きさのまま見た目だけ拡げ縮めする（組み直すと字の折れ方が変わり、測った箱に入らない）
        self.assertIn("transform:scale(", tpl)

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_clicking_a_box_or_line_opens_a_card_beside_it_without_moving_the_page(self) -> None:
        # 凡例の項へ飛ばしたりコードの窓をいきなり開いたりすると、読んでいた所を見失う。押した所の横に札を出す。
        # 札は今の画面（1000×800）の中に置くので、ページを動かさずに読める
        def place(left: int, top: int) -> dict[str, int]:
            box = f"{{left: {left}, right: {left + 100}, top: {top}, bottom: {top + 30}}}"
            at: dict[str, int] = page_js.calc(catchup_html.page_template(), f"CALC.popPlace({box}, 300, 200, 1000, 800)")
            return at

        self.assertEqual(place(100, 50), {"x": 210, "y": 50})    # 右に入れば右の横
        self.assertEqual(place(800, 50), {"x": 490, "y": 50})    # 右に入らなければ左の横
        self.assertEqual(place(150, 50), {"x": 260, "y": 50})
        below = page_js.calc(catchup_html.page_template(), "CALC.popPlace({left: 0, right: 900, top: 50, bottom: 80}, 300, 200, 1000, 800)")
        self.assertEqual(below, {"x": 8, "y": 90})               # 左右とも入らなければ下
        for x, y in ((100, 700), (800, -40)):
            got = place(x, y)
            self.assertTrue(8 <= got["x"] <= 1000 - 300 - 8 and 8 <= got["y"] <= 800 - 200 - 8, got)
        # もう一度押したかは押した所で比べる。題で比べると、同じ言葉の別の線（「呼ぶ」が 2 本）で開かずに閉じた
        self.assertEqual(page_js.calc(catchup_html.page_template(), """(() => {
          const a = { title: "呼ぶ" }, b = { title: "呼ぶ" }, pop = { anchor: a, title: "呼ぶ" };
          return [CALC.isAgain(pop, a), CALC.isAgain(pop, b), CALC.isAgain(null, a)];
        })()"""), [True, False, False])
        # 札を出す関数がこの 2 つを使い、ページを動かさない（配線）
        pop = page_js.body(catchup_html.page_template(), "showPop")
        for want in ("CALC.isAgain(pop, anchorEl)", "CALC.popPlace("):
            self.assertIn(want, pop)
        self.assertNotIn("scrollIntoView", pop)

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_file_boxes_pair_with_their_own_counts_by_order(self) -> None:
        # 名前の後ろ一致で組むと、package.json が packages/web/package.json の箱を取り（±・GitHub の link・飛び先の
        # id が別の file の物）、同じ階層の改名（src/{a.py → b.py}）はどれにも当たらなかった。数が合えば順で組む
        def pair(names: Sequence[str], paths: Sequence[str]) -> object:
            files = json.dumps([{"path": p} for p in paths])
            return page_js.calc(catchup_html.page_template(), f"CALC.pairFiles({json.dumps(names)}, {files}).map(f => f && f.path)")

        paths = ["package.json", "packages/web/package.json", "src/b.py"]
        self.assertEqual(pair(["packages/web/package.json", "package.json", "src/{a.py → b.py}"],
                              ["packages/web/package.json", "package.json", "src/b.py"]),
                         ["packages/web/package.json", "package.json", "src/b.py"])
        self.assertEqual(pair(["package.json", "packages/web/package.json", "src/{a.py → b.py}"], paths), paths)
        # 数が合わないときだけ名前で組み、後ろ一致の一番長いものを取る。当たらなければ空（呼ぶ側が path で引き直す）
        self.assertEqual(pair(["packages/web/package.json", "src/{a.py → b.py}"], paths), ["packages/web/package.json", None])

    def test_several_figures_of_different_kinds_are_numbered_in_errors(self) -> None:
        figs = [{"kind": "compare", "rows": [{"name": "待ち", "before": "30 秒", "after": "10 秒"}]},
                {"kind": "table", "columns": ["読む", "書く"], "rows": [{"label": "admin", "cells": ["✓", {"text": "✓", "was": "–"}]}]}]
        self.assertEqual(catchup_html.validate_fields(fields(figure=figs)), [])
        errs = catchup_html.validate_fields(fields(figure=figs + [{"kind": "table", "columns": ["a"], "rows": [{"label": "x", "cells": []}]}]))
        self.assertTrue(any(e.startswith("figure[2].rows[0].cells は列と同じ 1 個") for e in errs), errs)
        self.assertTrue(any("figure を並びにするなら 1〜3 個" in e for e in catchup_html.validate_fields(fields(figure=figs * 2))))

    def test_screen_is_made_of_fixed_parts(self) -> None:
        ok = {"kind": "screen", "title": "設定", "items": [
            {"type": "tabs", "options": ["通知", "アカウント"], "value": "通知"},
            {"type": "textarea", "label": "通知の宛先", "hint": "カンマで区切る", "in": "after"},
            {"type": "select", "label": "頻度", "value": "毎日", "was": "毎週"},
            {"type": "button", "label": "保存", "primary": True, "disabled": True}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        errs = catchup_html.validate_fields(fields(figure={"kind": "screen", "items": [{"type": "canvas"}, {"type": "button"},
                                                                              {"type": "field", "label": "x", "primary": "yes"}]}))
        for want in ("items[0].type は heading", "items[1].label は空でない", "items[2].primary は true か false"):
            self.assertTrue(any(want in e for e in errs), (want, errs))

    def test_steps_place_each_step_in_a_lane(self) -> None:
        ok = {"kind": "steps", "lanes": [{"id": "dev", "text": "リポジトリ"}, {"id": "ops", "text": "運用"}],
              "steps": [{"lane": "dev", "text": "マージする", "tag": "この PR"}, {"lane": "ops", "text": "手で流す", "when": "マージの後"}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        errs = catchup_html.validate_fields(fields(figure={"kind": "steps", "lanes": [{"id": "dev", "text": "x"}], "steps": [{"lane": "qa", "text": "t"}]}))
        self.assertTrue(any("steps[0].lane は figure.lanes の id" in e for e in errs), errs)

    def test_graph_box_can_list_columns(self) -> None:
        ok = {"kind": "graph", "nodes": [{"id": "t", "text": "users", "fields": [{"name": "id", "type": "uuid"},
                                                                                {"name": "notify_email", "type": "bool", "in": "after"}]}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=ok)), [])
        self.assertTrue(any("fields[0].name" in e for e in catchup_html.validate_fields(
            fields(figure={"kind": "graph", "nodes": [{"id": "t", "text": "users", "fields": [{"type": "uuid"}]}]}))))

    def test_free_html_figure_allows_rich_svg_but_nothing_that_leaves_the_page_or_runs(self) -> None:
        ok = ('<svg viewBox="0 0 100 40"><style>.a{fill:var(--fgColor-success)}</style><rect class="a" width="10" height="10">'
              '<animate attributeName="width" values="10;90;10" dur="4s" repeatCount="indefinite"/></rect>'
              '<text x="4" y="30" text-anchor="start">容量</text></svg><div style="display:grid">表</div>')
        self.assertEqual(catchup_html.validate_fields(fields(figure={"kind": "html", "html": ok})), [])
        bad = ('<script>alert(1)</script><svg onload="x()"><image href="https://e.example/x.png"/></svg>'
               '<div style="background:url(https://e.example)">a</div><style>@import "x.css";</style><a href="https://e.example">x</a>'
               '<svg><set attributeName="href" to="javascript:alert(1)"/></svg>')
        errs = catchup_html.validate_fields(fields(figure={"kind": "html", "html": bad}))
        for want in ("<script> は使えない", "onload（イベント）", "<image> は使えない", "url( / @import", "<a> は使えない",
                     "<style> に url( / @import", "javascript:"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        self.assertTrue(any("20000 文字まで" in e for e in catchup_html.validate_fields(fields(figure={"kind": "html", "html": "<p>a</p>" * 3000}))))

    def test_play_frames_light_declared_boxes_and_lines(self) -> None:
        g = {"kind": "graph", "nodes": [{"id": "a", "text": "壊す"}, {"id": "b", "text": "回す"}], "edges": [{"from": "a", "to": "b"}],
             "play": [{"text": "壊す", "nodes": ["a"]}, {"text": "回す", "nodes": ["b"], "edges": ["a>b"]}]}
        self.assertEqual(catchup_html.validate_fields(fields(figure=g)), [])
        bad = dict(g, play=[{"text": "x", "nodes": ["q"], "edges": ["b>a"]}, {"text": "y"}])
        errs = catchup_html.validate_fields(fields(figure=bad))
        for want in ("play[0].nodes は figure.nodes の id", "play[0].edges は figure.edges の線を \"from>to\"", "play[1] は光らせる箱か線を 1 つ以上"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        self.assertTrue(any("play は 2〜10 個" in e for e in catchup_html.validate_fields(fields(figure=dict(g, play=g["play"][:1])))))
        seq = {"kind": "sequence", "play": "yes", "actors": [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}],
               "steps": [{"from": "a", "to": "b", "text": "t"}]}
        self.assertTrue(any("figure.play は true か false" in e for e in catchup_html.validate_fields(fields(figure=seq))))
        self.assertIn("function player(frames, apply)", catchup_html.page_template())

    def test_title_is_required_only_without_material(self) -> None:
        self.assertEqual(catchup_html.validate_fields(fields()), [])
        self.assertTrue(any("title がない" in e for e in catchup_html.validate_fields(fields(), need_title=True)))
        self.assertEqual(catchup_html.validate_fields(fields(title="今の修正"), need_title=True), [])

    def test_not_an_object(self) -> None:
        self.assertEqual(catchup_html.validate_fields([]), ["フィールドの JSON は {…}（オブジェクト）にする"])


class DiffTest(unittest.TestCase):
    def test_parse_and_summary(self) -> None:
        files = catchup_html.parse_diff(DIFF)
        self.assertEqual([(f.path, f.add, f.dels) for f in files], [("app/retry.py", 2, 1), ("docs/x.md", 1, 1)])
        s = catchup_html.summary(files, {"docs/x.md"})
        self.assertEqual([x["since"] for x in s], [False, True])
        self.assertTrue(s[0]["anchor"].startswith("diff-") and len(s[0]["anchor"]) == 5 + 64)

    def test_quoted_path(self) -> None:
        d = ('diff --git "a/docs/\\346\\227\\245.md" "b/docs/\\346\\227\\245.md"\n'
             '--- "a/docs/\\346\\227\\245.md"\n+++ "b/docs/\\346\\227\\245.md"\n@@ -1 +1 @@\n-a\n+b\n')
        self.assertEqual(catchup_html.parse_diff(d)[0].path, "docs/日.md")

    def test_paths_read_the_same_as_gitdiff(self) -> None:
        """path の読み方は gitdiff.split_diff と同じ。見出しの ' b/' を含む path や引用の中の \" で食い違わない。"""
        d = ('diff --git a/x b/y.md b/x b/y.md\n--- a/x b/y.md\n+++ b/x b/y.md\n@@ -1 +1 @@\n-a\n+b\n'
             'diff --git "a/q\\"t.md" "b/q\\"t.md"\n--- "a/q\\"t.md"\n+++ "b/q\\"t.md"\n@@ -1 +1 @@\n-a\n+b\n')
        got = [f.path for f in catchup_html.parse_diff(d)]
        self.assertEqual(got, ["x b/y.md", 'q"t.md'])
        self.assertEqual(got, list(gitdiff.split_diff(d)[0]))

    def test_lines_split_only_at_newlines(self) -> None:
        """改ページ（^L）や U+2028 を含む行で 1 行を 2 行に分けない。分けると後ろの行番号が 1 つずれ、指摘の行の
        抜き出しが 1 行上を指した。"""
        body = "".join(f" line{i}\n" if i not in (4, 6) else (" \x0c\n" if i == 4 else " a\u2028b\n")
                       for i in range(1, 9))
        d = ("diff --git a/x.el b/x.el\n--- a/x.el\n+++ b/x.el\n@@ -1,10 +1,10 @@\n" + body
             + "-old9\n+new9\n line10\n")
        ex = given(catchup_html.excerpt(catchup_html.parse_diff(d)[0], 9))
        self.assertIn("+new9", ex)
        self.assertIn("@@ -5,6 +5,6 @@ \n line5\n a\u2028b\n line7", ex)

    def test_excerpt_around_the_commented_line(self) -> None:
        f = catchup_html.parse_diff(DIFF)[0]
        ex = given(catchup_html.excerpt(f, 12))
        self.assertIn("@@ -10,3 +10,4 @@ def exit_code(err):", ex)
        self.assertIn("+    more = 2", ex)
        self.assertIsNone(catchup_html.excerpt(f, 99))

    def test_context_excerpt_for_lines_outside_the_diff(self) -> None:
        ex = given(catchup_html.context_excerpt("a.py", [f"line{i}" for i in range(1, 21)], 10))
        self.assertIn("@@ -5,10 +5,10 @@", ex)
        self.assertIn(" line10", ex)
        self.assertIsNone(catchup_html.context_excerpt("a.py", ["x"], 5))

    def test_filter_diff_keeps_only_named_files(self) -> None:
        out = catchup_html.filter_diff(DIFF, ["docs/x.md"])
        self.assertEqual([f.path for f in catchup_html.parse_diff(out)], ["docs/x.md"])


class PageTest(unittest.TestCase):
    def data(self, page: str = "o-r/1", title: str = "件名", turn: Optional[catchup_pagetypes.Turn] = None) -> catchup_pagetypes.Page:
        d = copy.deepcopy(catchup_html.SAMPLE_DATA)
        d["page"], d["head"]["title"] = page, title
        if turn:
            d["head"]["turn"] = turn
        return d

    def test_script_close_in_data_does_not_end_the_slot(self) -> None:
        d = self.data(title="</script><script>alert(1)</script>")
        html = catchup_html.build_html(catchup_html.page_template(), d, fields(),
                             catchup_html.index_entry(d, catchup_html.parse_fields(fields()), "o-r/1.html", dt.datetime(2026, 10, 15)))
        self.assertNotIn("</script><script>alert", html)
        self.assertIn("\\u003c/script>", html)
        self.assertIn("<title>#1 &lt;/script&gt;", html)
        self.assertNotIn(catchup_html.DATA_SLOT, html)

    def test_slot_strings_in_untrusted_text_do_not_steal_the_slots(self) -> None:
        title = f"x {catchup_html.DATA_SLOT} {catchup_html.INDEX_SLOT} y"
        d = self.data(title=title)
        entry = catchup_html.index_entry(d, catchup_html.parse_fields(fields()), "o-r/1.html", dt.datetime(2026, 10, 15))
        page = catchup_html.build_html(catchup_html.page_template(), d, fields(), entry)
        self.assertNotIn(f'id="data">{catchup_html.DATA_SLOT}', page)
        self.assertIn('"title": "x /*__DATA__*/null', page.replace("\\u003c", "<"))
        self.assertNotIn(f">{catchup_html.INDEX_SLOT}<", page)

    def test_write_page_overwrites_and_rebuilds_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            tpl = catchup_html.page_template()
            t1, t2 = dt.datetime(2026, 10, 15, 9), dt.datetime(2026, 10, 15, 10)
            p1, line = catchup_html.write_page(self.data("o-r/1", "一つ目"), fields(), root, tpl, t1)
            self.assertEqual(p1, root / "o-r" / "1.html")
            self.assertEqual(line, "#1 一つ目 — 自分の番。次: 差分を読む")
            wait: catchup_pagetypes.Turn = {"kind": "wait", "label": "待ち", "reasons": [], "detail": "作者 hanako 待ち"}
            catchup_html.write_page(self.data("o-r/2", "二つ目", wait), fields(next=["待つ"]), root, tpl, t2)
            catchup_html.write_page(self.data("o-r/1", "一つ目の直し"), fields(), root, tpl, t1)  # 同じ件は上書き
            (root / "o-r" / "stray.html").write_text("<html>行の無いページ</html>", encoding="utf-8")
            entries = catchup_html.collect_entries(root)
            self.assertEqual([(e["page"], e["title"]) for e in entries], [("o-r/2.html", "二つ目"), ("o-r/1.html", "一つ目の直し")])
            self.assertEqual(entries[0]["turn"], "作者 hanako 待ち")  # 待ちは誰を待つかまで
            index = (root / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="o-r/2.html"', index)
            self.assertIn("次: 待つ", index)
            (root / "o-r" / "2.html").unlink()
            catchup_html.rebuild_index(root)
            self.assertNotIn("o-r/2.html", (root / "index.html").read_text(encoding="utf-8"))

    def test_topic_page_without_material(self) -> None:
        self.assertEqual(catchup_html.page_rel(None, catchup_html.parse_fields({"title": "今の修正"})), catchup_html.page_rel(None, catchup_html.parse_fields({"title": "今の修正"})))
        self.assertTrue(catchup_html.page_rel(None, catchup_html.parse_fields({"title": "今の修正"})).startswith("topics/"))
        self.assertEqual(catchup_html.page_rel({**blank_page(), "page": "o-r/commit-abc1234"}, catchup_html.parse_fields({})), "o-r/commit-abc1234.html")
