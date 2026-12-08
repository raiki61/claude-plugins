#!/usr/bin/env python3
"""attention/scripts/lib/catchup_html.py（/catchup の報告を 1 枚の HTML に描く部品）と、catchup.py の
--render・HTML の材料の規則を固定する。GitHub にも git にも VS Code にも触らない。

固定するのは: AI のフィールドの検査（直す所を日本語で 1 件 1 行）、雛形への差し込み（`</script>` で閉じない）、
置き場と index の組み直し（頭の行だけを読む・消えたページは落とす・新しい順）、差分の抜粋、
VS Code の socket の選び方（新しい順・生きているものだけ・全部で開く・0 で開かない・紐付けが無ければ添える）、Machine の設定の
足し方（他の key を消さない・控えを置く・注記の有る file は注記を残して差し込み、別の値の有る key は書かない）、PR の材料のターンと止めているもの、
雛形の作り（発言の Markdown を固定した版で描き生の HTML を描かない・ターンの動きは会話の流れの形・持ち主の値が無い）。
"""

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "attention" / "scripts"
sys.path.insert(0, str(SCRIPTS / "lib"))
sys.path.append(str(ROOT / "tests"))
import page_js  # noqa: E402  雛形の DOM に触らない計算（<script id="calc">）を node で呼ぶ
import gitdiff  # noqa: E402  diff の本文の読み（ページの差分の解析と path の読み方が同じかを比べる）
import vscode_opener  # noqa: E402  フォーカスを取らずに開く拡張との受け渡し（偽の返事を置く）


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ch = load("catchup_html", SCRIPTS / "lib" / "catchup_html.py")
cu = load("catchup", SCRIPTS / "catchup.py")

DIFF = """diff --git a/app/retry.py b/app/retry.py
--- a/app/retry.py
+++ b/app/retry.py
@@ -10,3 +10,4 @@ def exit_code(err):
     doc
-    old = 1
+    new = 1
+    more = 2
     tail
diff --git a/docs/x.md b/docs/x.md
--- a/docs/x.md
+++ b/docs/x.md
@@ -1,1 +1,1 @@
-a
+b
"""


def fields(**over):
    base = {"headline": "#1 は私の番。", "where": "昨日指摘した。", "turn": "止めているのは私の返事。",
            "next": ["差分を読む", "返信する"], "unseen": [], "explain": ["背景", "変更", "使う側"]}
    base.update(over)
    return base


class FieldsTest(unittest.TestCase):
    def test_sample_passes(self):
        self.assertEqual(ch.validate_fields(ch.SAMPLE_FIELDS), [])
        self.assertEqual(ch.validate_fields(fields(figure=None)), [])

    def test_missing_and_unknown_keys_are_named_in_japanese(self):
        f = fields()
        del f["where"]
        f["headlin"] = "typo"
        errs = ch.validate_fields(f)
        self.assertTrue(any("where がない" in e for e in errs), errs)
        self.assertTrue(any("知らないフィールド headlin" in e for e in errs), errs)

    def test_lists_have_bounds(self):
        self.assertTrue(any("next は 1〜6 個" in e for e in ch.validate_fields(fields(next=[]))))
        self.assertTrue(any("explain は 0〜6 個" in e for e in ch.validate_fields(fields(explain=["a"] * 7))))
        self.assertTrue(any("空でない文字列の並び" in e for e in ch.validate_fields(fields(next=["", "x"]))))
        self.assertTrue(any("空でない文字列の並び" in e for e in ch.validate_fields(fields(next="差分を読む"))))

    def test_figure_kind_is_chosen_by_the_writer_and_named(self):
        self.assertTrue(any("figure.kind は graph・sequence・compare" in e
                            for e in ch.validate_fields(fields(figure={"rows": []}))))
        self.assertTrue(any("figure.kind は" in e for e in ch.validate_fields(fields(figure={"kind": "flow", "rows": []}))))

    def test_figure_kind_message_names_a_doc_that_exists(self):
        # 言い分が指す決まりの文書が在る（スキルの別ファイルを分け直したとき、古い名前が残ると AI が開けない）
        errs = ch.validate_fields(fields(figure={"kind": "flow"}))
        docs = [d for e in errs for d in re.findall(r"skills/catchup/references/[\w-]+\.md", e)]
        self.assertTrue(docs, errs)
        for d in docs:
            self.assertTrue((ROOT / "attention" / d).is_file(), d)

    def test_graph_declares_boxes_and_relations_without_coordinates(self):
        ok = {"kind": "graph", "dir": "TB", "groups": [{"id": "job", "text": "毎晩のジョブ"}], "nodes": [
            {"id": "a", "text": "入口", "group": "job"},
            {"id": "b", "text": "原因の連鎖をたどる", "was": "1 段だけ見る", "sub": "包まれた例外"},
            {"id": "c", "text": "4 で終わる", "in": "after"}],
            "edges": [{"from": "a", "to": "b", "text": "渡す"}, {"from": "b", "to": "c", "in": "after", "dashed": True}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        bad = {"kind": "graph", "dir": "RL", "nodes": [
            {"id": "a", "text": "x", "x": 10, "group": "nope", "tone": "red"},
            {"id": "a", "text": "y" * 41, "was": "z", "in": "after", "points": [1]}],
            "edges": [{"from": "a", "to": "q", "in": "later"}]}
        errs = ch.validate_fields(fields(figure=bad))
        for want in ("figure.dir は LR", "nodes[0] に知らないフィールド x", "nodes[0].group は figure.groups", "nodes[0].tone は good か bad",
                     "nodes[1].id a が重なっている", "nodes[1].text は 40 文字まで", "nodes[1].was（変更前の文字）",
                     "nodes[1].points は points.items を書いたときだけ", "edges[0].to は figure.nodes の id", "edges[0].in は before"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        too_many = {"kind": "graph", "nodes": [{"id": str(i), "text": "n"} for i in range(21)]}
        self.assertTrue(any("nodes は 1〜20 個" in e for e in ch.validate_fields(fields(figure=too_many))))

    def test_graph_boxes_point_at_numbered_changes_and_code(self):
        data = {"views": [{"id": "all", "text": DIFF}]}
        pts = {"items": [{"title": "終了コード", "after": "連鎖をたどる"}]}
        fig = {"kind": "graph", "nodes": [{"id": "a", "text": "入口", "points": [1], "code": [{"path": "app/retry.py"}]},
                                          {"id": "b", "text": "出口", "points": [2], "code": [{"path": "nope.py"}]}]}
        errs = ch.validate_fields(fields(points=pts, figure=fig), data=data)
        self.assertTrue(any("nodes[1].points は変更点の番号（1〜1）" in e for e in errs), errs)
        self.assertTrue(any("nodes[1].code[0].path nope.py は差分にない" in e for e in errs), errs)
        self.assertFalse(any("nodes[0]" in e for e in errs), errs)
        code = ch.point_code(data, fields(points=pts, figure=fig))
        self.assertEqual(list(code["nodes"]), ["0.a"])  # 図の番号.箱の id
        self.assertIn("+    new = 1", code["nodes"]["0.a"][0]["text"])
        # 増える・変わる箱に番号を付け忘れると、押してもコードが開かない。差分の外の物は [] で無いと示す
        fig2 = {"kind": "graph", "nodes": [{"id": "a", "text": "受け口の制限", "in": "after"},
                                           {"id": "b", "text": "手で作る値", "in": "after", "points": []},
                                           {"id": "c", "text": "入口", "was": "旧い入口", "points": [1]}]}
        errs = ch.validate_fields(fields(points=pts, figure=fig2))
        self.assertTrue(any("nodes[0] はこの PR で増える・消える・変わる箱" in e for e in errs), errs)
        self.assertFalse(any("nodes[1]" in e or "nodes[2]" in e for e in errs), errs)

    def test_edges_carry_points_and_code_including_files_outside_the_diff(self):
        # 線は流れるデータ。受け先の型はこの PR で変えていなくても、PR の先頭の版から引いて見せる
        data = {"views": [{"id": "all", "text": DIFF}]}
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
        errs = ch.validate_fields(f, data=data, read=read)
        self.assertFalse(any("edges[0]" in e for e in errs), errs)
        self.assertTrue(any("edges[1] はこの PR で増える・消える線" in e for e in errs), errs)
        self.assertTrue(any("edges[2].code[0].path app/none.py は差分になく、PR の先頭の版でも読めない" in e for e in errs), errs)
        self.assertTrue(any("edges[3].code[0].find 'class Nope'" in e for e in errs), errs)
        # 読めないとき（材料に head.oid が無い）は、差分の外は今まで通り止める
        self.assertTrue(any("edges[0].code[0].path app/schema.py は差分にない" in e for e in ch.validate_fields(f, data=data)))
        code = ch.point_code(data, f, read)["edges"]["0.0"][0]
        self.assertTrue(code["outside"])
        self.assertIn("@@ -1,5 +1,5 @@", code["text"])
        self.assertIn(" class Order:", code["text"])

    def test_parallel_edges_between_the_same_boxes_keep_their_own_code_and_highlight(self):
        # 同じ箱の間に線が 2 本在っても、コードと光り方は線ごと（"from>to" の鍵だと 2 本が 1 つに混ざる）
        data = {"views": [{"id": "all", "text": DIFF}]}
        nodes = [{"id": "a", "text": "入口"}, {"id": "b", "text": "出口"}]
        g1 = {"kind": "graph", "nodes": nodes, "edges": [
            {"from": "a", "to": "b", "text": "一本目", "code": [{"path": "app/retry.py", "find": "new = 1"}]},
            {"from": "a", "to": "b", "text": "二本目", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        g2 = {"kind": "graph", "nodes": nodes, "edges": [{"from": "a", "to": "b", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        code = ch.point_code(data, fields(figure=[g1, {"kind": "compare", "rows": []}, g2]))["edges"]
        self.assertEqual(sorted(code), ["0.0", "0.1", "2.0"])  # 図の番号.線の番号。図の並びのまま（compare も数える）
        self.assertIn("new = 1", code["0.0"][0]["text"])
        self.assertIn("+b", code["0.1"][0]["text"])
        # コマ送りは AI の書く "from>to" のまま（2 本とも光る）。ページの側は線の番号で光らせる
        play = dict(g1, play=[{"text": "x", "edges": ["a>b"]}, {"text": "y", "nodes": ["a"]}])
        self.assertEqual(ch.validate_fields(fields(figure=play)), [])
        page = ch.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('"data-ek": ekey(e)', page)
        self.assertIn('.g-edge[data-ek=', page)

    def test_boxes_with_the_same_id_in_two_figures_keep_their_own_code_and_highlight(self):
        # 箱の id は図ごとにしか一意でない（変更前と変更後の図に同じ "api" を置く）。id だけの鍵だと、後の図のコードが
        # 前の図の箱を上書きし、コードの無い箱が押せる箱になって別の図のコードを開き、変更点の光らせが別の図の箱にも出た
        data = {"views": [{"id": "all", "text": DIFF}]}
        pts = {"items": [{"title": "終了コード", "after": "連鎖をたどる"}, {"title": "文書", "after": "直す"}]}
        g1 = {"kind": "graph", "nodes": [{"id": "api", "text": "前の受け口", "points": [1],
                                          "code": [{"path": "app/retry.py", "find": "new = 1"}]}]}
        g2 = {"kind": "graph", "nodes": [{"id": "api", "text": "後の受け口", "points": [2],
                                          "code": [{"path": "docs/x.md", "find": "b"}]}, {"id": "db", "text": "表"}]}
        code = ch.point_code(data, fields(points=pts, figure=[g1, {"kind": "compare", "rows": []}, g2]))["nodes"]
        self.assertEqual(sorted(code), ["0.api", "2.api"])  # 図の番号.箱の id。図の並びのまま（compare も数える）
        self.assertIn("new = 1", code["0.api"][0]["text"])
        self.assertIn("+b", code["2.api"][0]["text"])
        # ページの側も、コード・押せるか・変更点の光らせを図の番号.id で引き、光らせる箱を図の中の物に絞る
        page = ch.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('"data-nk": nkey(n)', page)
        self.assertIn(".g-node[data-nk=", page)
        self.assertNotIn(".g-node[data-id=", page)
        self.assertNotIn("(CODE.nodes || {})[n.id]", page)
        self.assertIn("`${fi}.${n.id}`", page.split("function pointsKey(", 1)[1].split("\nfunction ", 1)[0])
        page = ch.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("この PR では変えていない", page)
        self.assertIn("POINT_EDGES", page)
        long = {"kind": "graph", "nodes": [{"id": "a", "text": "入口"}, {"id": "b", "text": "出口"}],
                "edges": [{"from": "a", "to": "b", "text": "あ" * (ch.EDGE_TEXT_CAP + 1)}]}
        self.assertTrue(any(f"edges[0].text は {ch.EDGE_TEXT_CAP} 文字まで" in e for e in ch.validate_fields(fields(figure=long))))

    def test_id_fields_given_a_list_or_object_are_reported_not_crashed(self):
        # id を書く所に並びや辞書を書いても、TypeError（unhashable）で落とさず、直す所として返す
        for v in ([], {}, ["a"], {"id": "a"}):
            graph = {"kind": "graph", "groups": [{"id": "g", "text": "囲み"}],
                     "nodes": [{"id": "a", "text": "あ", "group": v}, {"id": "b", "text": "い"}],
                     "edges": [{"from": v, "to": "b"}, {"from": "a", "to": v}],
                     "play": [{"text": "x", "nodes": [v], "edges": [v]}, {"text": "y", "nodes": ["a"]}]}
            errs = ch.validate_fields(fields(figure=graph))
            for want in ("nodes[0].group は figure.groups の id", "edges[0].from は figure.nodes の id", "edges[1].to は figure.nodes の id",
                         "play[0].nodes は figure.nodes の id", "play[0].edges は figure.edges の線"):
                self.assertTrue(any(want in e for e in errs), (v, want, errs))
            seq = {"kind": "sequence", "actors": [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}],
                   "steps": [{"from": v, "to": "b", "text": "t"}]}
            self.assertTrue(any("steps[0].from は figure.actors の id" in e for e in ch.validate_fields(fields(figure=seq))))
            steps = {"kind": "steps", "lanes": [{"id": "l", "text": "担い手"}], "steps": [{"text": "t", "lane": v}]}
            self.assertTrue(any("steps[0].lane は figure.lanes の id" in e for e in ch.validate_fields(fields(figure=steps))))
            errs = ch.validate_fields(fields(terms=[{"term": v, "means": "m"}, {"term": v, "means": "m"}]))
            self.assertTrue(any("terms[0].term は空でない文字列" in e for e in errs), errs)

    def test_sequence_lists_exchanges_between_actors(self):
        ok = {"kind": "sequence", "actors": [{"id": "ui", "text": "画面"}, {"id": "be", "text": "backend"}],
              "steps": [{"from": "ui", "to": "be", "text": "保存する", "in": "after"}, {"from": "be", "to": "be", "text": "検査する"},
                        {"from": "be", "to": "ui", "text": "古い返事", "in": "before", "tone": "bad"}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        errs = ch.validate_fields(fields(figure={"kind": "sequence", "actors": [{"id": "ui", "text": "画面"}],
                                                 "steps": [{"from": "ui", "to": "db", "text": ""}]}))
        self.assertTrue(any("actors は 2〜6 個" in e for e in errs), errs)
        self.assertTrue(any("steps[0].text は空でない文字列" in e for e in errs), errs)

    def test_compare_figure(self):
        ok = {"kind": "compare", "rows": [{"name": "既定の待ち", "before": "30 秒", "after": "10 秒", "tone": "good"},
                                          {"name": "新しい設定", "after": "有効"}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        errs = ch.validate_fields(fields(figure={"kind": "compare", "rows": [{"name": "x"}, {"before": "a"}]}))
        self.assertTrue(any("before か after の少なくとも一方" in e for e in errs), errs)
        self.assertTrue(any("rows[1].name" in e for e in errs), errs)

    def test_lead_is_one_short_sentence(self):
        self.assertEqual(ch.validate_fields(fields(lead="包まれた切断も終了コード 4 にする。")), [])
        self.assertTrue(any("lead は 120 文字まで" in e for e in ch.validate_fields(fields(lead="あ" * 121))))

    def test_where_and_turn_are_lists_of_short_facts(self):
        self.assertEqual(ch.validate_fields(fields(where=["昨日指摘した", "作者が返信した"], turn=["止めているのは私の返事"])), [])
        errs = ch.validate_fields(fields(where=["あ" * 61], turn=["a"] * 5))
        self.assertTrue(any("where[0] は 60 文字まで" in e for e in errs), errs)
        self.assertTrue(any("turn は 1〜4 個" in e for e in errs), errs)
        # 一言と次の一手も短く（番号と件名はページの頭に出る）
        errs = ch.validate_fields(fields(headline="あ" * 61, next=["い" * 61]))
        self.assertTrue(any("headline は 60 文字まで" in e for e in errs), errs)
        self.assertTrue(any("next[0] は 60 文字まで" in e for e in errs), errs)
        self.assertIn('facts(A.where, "nb-where")', ch.TEMPLATE.read_text(encoding="utf-8"))  # 箇条で描く

    def test_points_are_short_enough_to_compare_side_by_side(self):
        ok = {"items": [{"title": "上限を足す", "before": "いくらでも保存できた", "after": "1000 字までにする"}]}
        self.assertEqual(ch.validate_fields(fields(points=ok)), [])
        long = {"items": [{"title": "あ" * 31, "before": "い" * 81, "after": "う" * 81}]}
        errs = ch.validate_fields(fields(points=long))
        for want in ("title は 30 文字まで", "before は 80 文字まで", "after は 80 文字まで"):
            self.assertTrue(any(want in e for e in errs), (want, errs))

    def test_terms_define_local_words_outside_the_sentences(self):
        ok = [{"term": "ターン", "means": "利用者の 1 回の質問と回答の 1 往復"}]
        self.assertEqual(ch.validate_fields(fields(terms=ok)), [])
        errs = ch.validate_fields(fields(terms=ok + [{"term": "ターン", "means": "x", "see": "y"}]))
        self.assertTrue(any("重なっている" in e for e in errs) and any("知らないフィールド see" in e for e in errs))
        self.assertTrue(any("terms は 1〜16 個" in e for e in ch.validate_fields(fields(terms=ok * 17))))
        self.assertTrue(any("means は 160 文字まで" in e for e in ch.validate_fields(fields(terms=[{"term": "a", "means": "あ" * 161}]))))
        page = ch.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("このセクションに出てくる語", page)  # 説明の前に一覧で出す
        self.assertIn("termify(", page)          # 文の中の同じ語に意味を付ける
        # rich() は要素の並びを返す。el() は並びを平らにするが、replaceChildren / append に直に渡すと
        # 並びが文字にされ「[object HTMLSpanElement]」と出る（コマ送りの字幕で起きた）
        for line in page.splitlines():
            if "replaceChildren(" in line:
                for i in [k for k in range(len(line)) if line.startswith("rich(", k)]:
                    self.assertTrue(line[:i].endswith("..."), line.strip())

    def test_points_code_refs_are_checked_against_the_diff(self):
        data = {"views": [{"id": "all", "text": DIFF}]}
        pts = {"items": [
            {"title": "終了コード", "before": "1 段だけ見る", "after": "連鎖をたどる",
             "code": [{"path": "app/retry.py", "find": "new = 1"}]},
            {"title": "説明", "after": "書き直す", "code": [{"path": "docs/x.md", "find": "b"}]}]}
        self.assertEqual(ch.validate_fields(fields(points=pts), data=data), [])
        code = ch.point_code(data, fields(points=pts))["points"]
        self.assertEqual([c["path"] for c in code[0]], ["app/retry.py"])
        self.assertIn("+    new = 1", code[0][0]["text"])
        self.assertTrue(code[0][0]["text"].startswith("diff --git a/app/retry.py"))
        bad = {"items": [
            {"lane": "他", "title": "t", "after": "a", "code": [{"path": "nope.py"}]},
            {"title": "t", "after": "a", "code": [{"path": "app/retry.py", "lines": [10, 12]}]},
            {"title": "t", "after": "a", "code": [{"path": "app/retry.py", "find": "無い語"}]}]}
        errs = ch.validate_fields(fields(points=bad), data=data)
        self.assertTrue(any("items[0] に知らないフィールド lane" in e for e in errs), errs)
        self.assertTrue(any("nope.py は差分にない" in e for e in errs), errs)
        # 行番号では指さない（行を知るには差分の枠まで読むことになり、読む量が大きく増える）
        self.assertTrue(any("items[1].code[0] に知らないフィールド lines（使えるフィールドは path・find）" in e for e in errs), errs)
        self.assertTrue(any("items[2].code[0] に当たる変更の塊がない" in e for e in errs), errs)
        # 材料が無い（会話の話題）なら、指す先の在る無しは見ない
        self.assertEqual(ch.validate_fields(fields(points={"items": [{"title": "t", "after": "a",
                                                                       "code": [{"path": "x"}]}]})), [])
        self.assertTrue(any("points.items は 1〜10 個" in e
                            for e in ch.validate_fields(fields(points={"items": []}))))

    def test_page_carries_the_code_of_points_and_boxes_and_the_layout_library(self):
        data = dict(ch.SAMPLE_DATA)
        f = dict(ch.SAMPLE_FIELDS)
        page = ch.build_html(ch.TEMPLATE.read_text(encoding="utf-8"), data, f, ch.index_entry(data, f, "x.html", ch.dt.datetime(2026, 1, 1)))
        self.assertIn('"code": {"points": [[{"path": "app/retry.py"', page)
        self.assertIn('"nodes": {"0.walk": [{"path": "app/retry.py"', page)
        self.assertIn("埋め込み: @dagrejs/dagre 3.1.1", page)
        self.assertIn("Copyright (c) 2012-2014 Chris Pettitt", page)

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_graph_layout_keeps_text_at_full_size_before_height(self):
        # 高さだけで形を選ぶと、縮めた形ほど低くて勝ち、横に長い図の字が 9px まで小さくなった。
        # 等倍以上で入る形を先に絞り、その中で低いもの。窓に入らない形（cost が 1e6 を超える）は読める形に数えない
        pick = lambda cands: page_js.calc(ch.TEMPLATE, f"CALC.pickLayout({json.dumps(cands)}).id")  # noqa: E731
        self.assertEqual(pick([{"id": "縮めて低い", "zoom": 0.8, "cost": 100}, {"id": "等倍で高い", "zoom": 1, "cost": 300},
                               {"id": "等倍でもっと高い", "zoom": 1.2, "cost": 400}, {"id": "入らない", "zoom": 1, "cost": 2e6}]), "等倍で高い")
        # どれも縮めないと入らなければ、縮め方が一番小さいもの（同じなら低いもの）
        self.assertEqual(pick([{"id": "a", "zoom": 0.7, "cost": 100}, {"id": "b", "zoom": 0.9, "cost": 500},
                               {"id": "c", "zoom": 0.9, "cost": 400}]), "c")
        # 図を描く関数がこの選び方を使う（配線）
        self.assertIn("CALC.pickLayout(cands)", page_js.body(ch.TEMPLATE, "graphFigure"))

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_clicking_a_box_or_line_opens_a_card_beside_it_without_moving_the_page(self):
        # 凡例の項へ飛ばしたりコードの窓をいきなり開いたりすると、読んでいた所を見失う。押した所の横に札を出す。
        # 札は今の画面（1000×800）の中に置くので、ページを動かさずに読める
        place = lambda left, top: page_js.calc(  # noqa: E731
            ch.TEMPLATE, f"CALC.popPlace({{left: {left}, right: {left + 100}, top: {top}, bottom: {top + 30}}}, 300, 200, 1000, 800)")
        self.assertEqual(place(100, 50), {"x": 210, "y": 50})    # 右に入れば右の横
        self.assertEqual(place(800, 50), {"x": 490, "y": 50})    # 右に入らなければ左の横
        self.assertEqual(place(150, 50), {"x": 260, "y": 50})
        below = page_js.calc(ch.TEMPLATE, "CALC.popPlace({left: 0, right: 900, top: 50, bottom: 80}, 300, 200, 1000, 800)")
        self.assertEqual(below, {"x": 8, "y": 90})               # 左右とも入らなければ下
        for x, y in ((100, 700), (800, -40)):
            got = place(x, y)
            self.assertTrue(8 <= got["x"] <= 1000 - 300 - 8 and 8 <= got["y"] <= 800 - 200 - 8, got)
        # もう一度押したかは押した所で比べる。題で比べると、同じ言葉の別の線（「呼ぶ」が 2 本）で開かずに閉じた
        self.assertEqual(page_js.calc(ch.TEMPLATE, """(() => {
          const a = { title: "呼ぶ" }, b = { title: "呼ぶ" }, pop = { anchor: a, title: "呼ぶ" };
          return [CALC.isAgain(pop, a), CALC.isAgain(pop, b), CALC.isAgain(null, a)];
        })()"""), [True, False, False])
        # 札を出す関数がこの 2 つを使い、ページを動かさない。凡例へ飛ばす関数は無い（配線）
        pop = page_js.body(ch.TEMPLATE, "showPop")
        for want in ("CALC.isAgain(pop, anchorEl)", "CALC.popPlace("):
            self.assertIn(want, pop)
        self.assertNotIn("scrollIntoView", pop)
        self.assertNotIn("function openPoints(", ch.TEMPLATE.read_text(encoding="utf-8"))

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_file_boxes_pair_with_their_own_counts_by_order(self):
        # 名前の後ろ一致で組むと、package.json が packages/web/package.json の箱を取り（±・GitHub の link・飛び先の
        # id が別の file の物）、同じ階層の改名（src/{a.py → b.py}）はどれにも当たらなかった。数が合えば順で組む
        pair = lambda names, paths: page_js.calc(  # noqa: E731
            ch.TEMPLATE, f"CALC.pairFiles({json.dumps(names)}, {json.dumps([{'path': p} for p in paths])}).map(f => f && f.path)")
        paths = ["package.json", "packages/web/package.json", "src/b.py"]
        self.assertEqual(pair(["packages/web/package.json", "package.json", "src/{a.py → b.py}"],
                              ["packages/web/package.json", "package.json", "src/b.py"]),
                         ["packages/web/package.json", "package.json", "src/b.py"])
        self.assertEqual(pair(["package.json", "packages/web/package.json", "src/{a.py → b.py}"], paths), paths)
        # 数が合わないときだけ名前で組み、後ろ一致の一番長いものを取る。当たらなければ空（呼ぶ側が path で引き直す）
        self.assertEqual(pair(["packages/web/package.json", "src/{a.py → b.py}"], paths), ["packages/web/package.json", None])
        # 差分を描く所がこの組み方を使う（配線）
        self.assertIn("CALC.pairFiles(wrappers.map(fileName), v.files)", ch.TEMPLATE.read_text(encoding="utf-8"))

    def test_several_figures_of_different_kinds_are_numbered_in_errors(self):
        figs = [{"kind": "compare", "rows": [{"name": "待ち", "before": "30 秒", "after": "10 秒"}]},
                {"kind": "table", "columns": ["読む", "書く"], "rows": [{"label": "admin", "cells": ["✓", {"text": "✓", "was": "–"}]}]}]
        self.assertEqual(ch.validate_fields(fields(figure=figs)), [])
        errs = ch.validate_fields(fields(figure=figs + [{"kind": "table", "columns": ["a"], "rows": [{"label": "x", "cells": []}]}]))
        self.assertTrue(any(e.startswith("figure[2].rows[0].cells は列と同じ 1 個") for e in errs), errs)
        self.assertTrue(any("figure を並びにするなら 1〜3 個" in e for e in ch.validate_fields(fields(figure=figs * 2))))

    def test_screen_is_made_of_fixed_parts(self):
        ok = {"kind": "screen", "title": "設定", "items": [
            {"type": "tabs", "options": ["通知", "アカウント"], "value": "通知"},
            {"type": "textarea", "label": "通知の宛先", "hint": "カンマで区切る", "in": "after"},
            {"type": "select", "label": "頻度", "value": "毎日", "was": "毎週"},
            {"type": "button", "label": "保存", "primary": True, "disabled": True}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        errs = ch.validate_fields(fields(figure={"kind": "screen", "items": [{"type": "canvas"}, {"type": "button"},
                                                                              {"type": "field", "label": "x", "primary": "yes"}]}))
        for want in ("items[0].type は heading", "items[1].label は空でない", "items[2].primary は true か false"):
            self.assertTrue(any(want in e for e in errs), (want, errs))

    def test_steps_place_each_step_in_a_lane(self):
        ok = {"kind": "steps", "lanes": [{"id": "dev", "text": "リポジトリ"}, {"id": "ops", "text": "運用"}],
              "steps": [{"lane": "dev", "text": "マージする", "tag": "この PR"}, {"lane": "ops", "text": "手で流す", "when": "マージの後"}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        errs = ch.validate_fields(fields(figure={"kind": "steps", "lanes": [{"id": "dev", "text": "x"}], "steps": [{"lane": "qa", "text": "t"}]}))
        self.assertTrue(any("steps[0].lane は figure.lanes の id" in e for e in errs), errs)

    def test_graph_box_can_list_columns(self):
        ok = {"kind": "graph", "nodes": [{"id": "t", "text": "users", "fields": [{"name": "id", "type": "uuid"},
                                                                                {"name": "notify_email", "type": "bool", "in": "after"}]}]}
        self.assertEqual(ch.validate_fields(fields(figure=ok)), [])
        self.assertTrue(any("fields[0].name" in e for e in ch.validate_fields(
            fields(figure={"kind": "graph", "nodes": [{"id": "t", "text": "users", "fields": [{"type": "uuid"}]}]}))))

    def test_free_html_figure_allows_rich_svg_but_nothing_that_leaves_the_page_or_runs(self):
        ok = ('<svg viewBox="0 0 100 40"><style>.a{fill:var(--fgColor-success)}</style><rect class="a" width="10" height="10">'
              '<animate attributeName="width" values="10;90;10" dur="4s" repeatCount="indefinite"/></rect>'
              '<text x="4" y="30" text-anchor="start">容量</text></svg><div style="display:grid">表</div>')
        self.assertEqual(ch.validate_fields(fields(figure={"kind": "html", "html": ok})), [])
        bad = ('<script>alert(1)</script><svg onload="x()"><image href="https://e.example/x.png"/></svg>'
               '<div style="background:url(https://e.example)">a</div><style>@import "x.css";</style><a href="https://e.example">x</a>'
               '<svg><set attributeName="href" to="javascript:alert(1)"/></svg>')
        errs = ch.validate_fields(fields(figure={"kind": "html", "html": bad}))
        for want in ("<script> は使えない", "onload（イベント）", "<image> は使えない", "url( / @import", "<a> は使えない",
                     "<style> に url( / @import", "javascript:"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        self.assertTrue(any("20000 文字まで" in e for e in ch.validate_fields(fields(figure={"kind": "html", "html": "<p>a</p>" * 3000}))))

    def test_play_frames_light_declared_boxes_and_lines(self):
        g = {"kind": "graph", "nodes": [{"id": "a", "text": "壊す"}, {"id": "b", "text": "回す"}], "edges": [{"from": "a", "to": "b"}],
             "play": [{"text": "壊す", "nodes": ["a"]}, {"text": "回す", "nodes": ["b"], "edges": ["a>b"]}]}
        self.assertEqual(ch.validate_fields(fields(figure=g)), [])
        bad = dict(g, play=[{"text": "x", "nodes": ["q"], "edges": ["b>a"]}, {"text": "y"}])
        errs = ch.validate_fields(fields(figure=bad))
        for want in ("play[0].nodes は figure.nodes の id", "play[0].edges は figure.edges の線を \"from>to\"", "play[1] は光らせる箱か線を 1 つ以上"):
            self.assertTrue(any(want in e for e in errs), (want, errs))
        self.assertTrue(any("play は 2〜10 個" in e for e in ch.validate_fields(fields(figure=dict(g, play=g["play"][:1])))))
        seq = {"kind": "sequence", "play": "yes", "actors": [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}],
               "steps": [{"from": "a", "to": "b", "text": "t"}]}
        self.assertTrue(any("figure.play は true か false" in e for e in ch.validate_fields(fields(figure=seq))))
        self.assertIn("function player(frames, apply)", ch.TEMPLATE.read_text(encoding="utf-8"))

    def test_title_is_required_only_without_material(self):
        self.assertEqual(ch.validate_fields(fields()), [])
        self.assertTrue(any("title がない" in e for e in ch.validate_fields(fields(), need_title=True)))
        self.assertEqual(ch.validate_fields(fields(title="今の修正"), need_title=True), [])

    def test_not_an_object(self):
        self.assertEqual(ch.validate_fields([]), ["フィールドの JSON は {…}（オブジェクト）にする"])


class DiffTest(unittest.TestCase):
    def test_parse_and_summary(self):
        files = ch.parse_diff(DIFF)
        self.assertEqual([(f["path"], f["add"], f["del"]) for f in files], [("app/retry.py", 2, 1), ("docs/x.md", 1, 1)])
        s = ch.summary(files, {"docs/x.md"})
        self.assertEqual([x["since"] for x in s], [False, True])
        self.assertTrue(s[0]["anchor"].startswith("diff-") and len(s[0]["anchor"]) == 5 + 64)

    def test_quoted_path(self):
        d = ('diff --git "a/docs/\\346\\227\\245.md" "b/docs/\\346\\227\\245.md"\n'
             '--- "a/docs/\\346\\227\\245.md"\n+++ "b/docs/\\346\\227\\245.md"\n@@ -1 +1 @@\n-a\n+b\n')
        self.assertEqual(ch.parse_diff(d)[0]["path"], "docs/日.md")

    def test_paths_read_the_same_as_gitdiff(self):
        """path の読み方は gitdiff.split_diff と同じ。見出しの ' b/' を含む path や引用の中の \" で食い違わない。"""
        d = ('diff --git a/x b/y.md b/x b/y.md\n--- a/x b/y.md\n+++ b/x b/y.md\n@@ -1 +1 @@\n-a\n+b\n'
             'diff --git "a/q\\"t.md" "b/q\\"t.md"\n--- "a/q\\"t.md"\n+++ "b/q\\"t.md"\n@@ -1 +1 @@\n-a\n+b\n')
        got = [f["path"] for f in ch.parse_diff(d)]
        self.assertEqual(got, ["x b/y.md", 'q"t.md'])
        self.assertEqual(got, list(gitdiff.split_diff(d)[0]))

    def test_lines_split_only_at_newlines(self):
        """改ページ（^L）や U+2028 を含む行で 1 行を 2 行に分けない。分けると後ろの行番号が 1 つずれ、指摘の行の
        抜き出しが 1 行上を指した。"""
        body = "".join(f" line{i}\n" if i not in (4, 6) else (" \x0c\n" if i == 4 else " a\u2028b\n")
                       for i in range(1, 9))
        d = ("diff --git a/x.el b/x.el\n--- a/x.el\n+++ b/x.el\n@@ -1,10 +1,10 @@\n" + body
             + "-old9\n+new9\n line10\n")
        ex = ch.excerpt(ch.parse_diff(d)[0], 9)
        self.assertIn("+new9", ex)
        self.assertIn("@@ -5,6 +5,6 @@ \n line5\n a\u2028b\n line7", ex)

    def test_excerpt_around_the_commented_line(self):
        f = ch.parse_diff(DIFF)[0]
        ex = ch.excerpt(f, 12)
        self.assertIn("@@ -10,3 +10,4 @@ def exit_code(err):", ex)
        self.assertIn("+    more = 2", ex)
        self.assertIsNone(ch.excerpt(f, 99))

    def test_context_excerpt_for_lines_outside_the_diff(self):
        ex = ch.context_excerpt("a.py", [f"line{i}" for i in range(1, 21)], 10)
        self.assertIn("@@ -5,10 +5,10 @@", ex)
        self.assertIn(" line10", ex)
        self.assertIsNone(ch.context_excerpt("a.py", ["x"], 5))

    def test_filter_diff_keeps_only_named_files(self):
        out = ch.filter_diff(DIFF, ["docs/x.md"])
        self.assertEqual([f["path"] for f in ch.parse_diff(out)], ["docs/x.md"])


class PageTest(unittest.TestCase):
    def data(self, page="o-r/1", title="件名", turn=None):
        d = json.loads(json.dumps(ch.SAMPLE_DATA))
        d["page"], d["head"]["title"] = page, title
        if turn:
            d["head"]["turn"] = turn
        return d

    def test_script_close_in_data_does_not_end_the_slot(self):
        d = self.data(title="</script><script>alert(1)</script>")
        html = ch.build_html(ch.TEMPLATE.read_text(encoding="utf-8"), d, fields(),
                             ch.index_entry(d, fields(), "o-r/1.html", ch.dt.datetime(2026, 10, 15)))
        self.assertNotIn("</script><script>alert", html)
        self.assertIn("\\u003c/script>", html)
        self.assertIn("<title>#1 &lt;/script&gt;", html)
        self.assertNotIn(ch.DATA_SLOT, html)

    def test_slot_strings_in_untrusted_text_do_not_steal_the_slots(self):
        title = f"x {ch.DATA_SLOT} {ch.INDEX_SLOT} y"
        d = self.data(title=title)
        entry = ch.index_entry(d, fields(), "o-r/1.html", ch.dt.datetime(2026, 10, 15))
        page = ch.build_html(ch.TEMPLATE.read_text(encoding="utf-8"), d, fields(), entry)
        self.assertNotIn(f'id="data">{ch.DATA_SLOT}', page)
        self.assertIn('"title": "x /*__DATA__*/null', page.replace("\\u003c", "<"))
        self.assertNotIn(f">{ch.INDEX_SLOT}<", page)

    def test_write_page_overwrites_and_rebuilds_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            tpl = ch.TEMPLATE.read_text(encoding="utf-8")
            t1, t2 = ch.dt.datetime(2026, 10, 15, 9), ch.dt.datetime(2026, 10, 15, 10)
            p1, line = ch.write_page(self.data("o-r/1", "一つ目"), fields(), root, tpl, t1)
            self.assertEqual(p1, root / "o-r" / "1.html")
            self.assertEqual(line, "#1 一つ目 — 自分の番。次: 差分を読む")
            wait = {"kind": "wait", "label": "待ち", "reasons": [], "detail": "作者 hanako 待ち"}
            ch.write_page(self.data("o-r/2", "二つ目", wait), fields(next=["待つ"]), root, tpl, t2)
            ch.write_page(self.data("o-r/1", "一つ目の直し"), fields(), root, tpl, t1)  # 同じ件は上書き
            (root / "o-r" / "stray.html").write_text("<html>行の無いページ</html>", encoding="utf-8")
            entries = ch.collect_entries(root)
            self.assertEqual([(e["page"], e["title"]) for e in entries], [("o-r/2.html", "二つ目"), ("o-r/1.html", "一つ目の直し")])
            self.assertEqual(entries[0]["turn"], "作者 hanako 待ち")  # 待ちは誰を待つかまで
            index = (root / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="o-r/2.html"', index)
            self.assertIn("次: 待つ", index)
            (root / "o-r" / "2.html").unlink()
            ch.rebuild_index(root)
            self.assertNotIn("o-r/2.html", (root / "index.html").read_text(encoding="utf-8"))

    def test_topic_page_without_material(self):
        self.assertEqual(ch.page_rel(None, {"title": "今の修正"}), ch.page_rel(None, {"title": "今の修正"}))
        self.assertTrue(ch.page_rel(None, {"title": "今の修正"}).startswith("topics/"))
        self.assertEqual(ch.page_rel({"page": "o-r/commit-abc1234"}, {}), "o-r/commit-abc1234.html")


class TemplateTest(unittest.TestCase):
    """雛形の作りの決まり。ブラウザで描く所は試験で動かせないので、作りの印で固定する。"""
    TPL = (ROOT / "attention" / "templates" / "catchup.html").read_text(encoding="utf-8")

    def test_comment_markdown_is_drawn_by_the_pinned_parser_with_raw_html_escaped(self):
        # 発言の本文は GitHub と同じく Markdown で描く。生の HTML・javascript: のリンク・外の画像は描かせない
        self.assertIn("marked 15.0.12 marked.min.js（MIT", self.TPL)
        self.assertIn("marked v15.0.12", self.TPL)
        self.assertRegex(self.TPL, r"html\(tok\) \{ return esc\(")
        self.assertIn("safeHref", self.TPL)
        self.assertRegex(self.TPL, r"image\(tok\) \{[^\n]*<a href")
        self.assertNotIn("</script", self.TPL.split("marked 15.0.12 marked.min.js", 1)[1].split("埋め込みここまで", 1)[0])

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_turn_history_is_a_folded_log_inside_the_turn_section(self):
        # ターンの動きは、いまのターンのセクションの中に畳んだ記録として、時刻・誰・何の 1 行ずつで置く（別のセクションの
        # 縦の流れは、同じことを文と 2 回言って読みにくかった）。続けて動いた同じ人（20 分以内）は 1 行にまとめ、
        # 担当の付け替えはターンを動かさないので入れない。私の行には印（me）を付ける
        evs = [{"who": "私", "when": "11-02 10:00", "min": 0, "kind": "コメント"},
               {"who": "私", "when": "11-02 10:15", "min": 15, "kind": "スレッドに返信"},
               {"who": "hanako", "when": "11-02 10:20", "min": 20, "kind": "担当を付けた"},
               {"who": "hanako", "when": "11-02 11:00", "min": 60, "cat": "push", "kind": "push", "sha": "abc1234"},
               {"who": "hanako", "when": "11-02 11:15", "min": 75, "cat": "push", "kind": "push", "sha": "def5678"},
               # 同じ人でも 20 分より空けば別の行
               {"who": "hanako", "when": "11-02 12:00", "min": 120, "kind": "スレッドに指摘"}]
        rows = lambda cap: page_js.calc(  # noqa: E731
            ch.TEMPLATE, f"CALC.eventRows(CALC.groupEvents({json.dumps(evs, ensure_ascii=False)}, '私'), {cap})")
        got = rows(12)
        self.assertEqual(got["cut"], 0)
        self.assertEqual([(r["when"], r["who"], r["label"], r["me"]) for r in got["rows"]],
                         [("11/02 10:00–10:15", "私", "1 件に返信 · コメント", True),
                          ("11/02 11:00–11:15", "hanako", "push def5678 ほか 1", False),
                          ("11/02 12:00", "hanako", "1 件に指摘", False)])
        # 並べるのは新しい方の cap 個まで。古い方は省いて数を返す
        short = rows(1)
        self.assertEqual(([r["when"] for r in short["rows"]], short["cut"]), (["11/02 12:00"], 2))
        # 記録を描く関数がこの数え方を使い、畳んだ記録（evlog）にする。別のセクションの縦の流れ（timeline）は無い（配線）
        tpl = ch.TEMPLATE.read_text(encoding="utf-8")
        log = page_js.body(ch.TEMPLATE, "eventLog")
        for want in ("CALC.eventRows(", 'class: "evlog"'):
            self.assertIn(want, log)
        self.assertIn("CALC.groupEvents(", tpl)
        for gone in ('class: "timeline"', "laneFigure"):
            self.assertNotIn(gone, tpl)

    def test_blocker_chips_keep_their_spacing_and_only_figure_chips_are_tight(self):
        # 図の点の印を詰める規則を .chips だけで書いたら、上部の「マージを止めているもの」の印の間隔も 8px から 4px に
        # 詰まった（タスク c348d0）。セレクタが .chips だけの規則は 1 つにし、詰めるのは図の中の印だけにする
        bare = re.findall(r"^\.chips \{([^}]*)\}", self.TPL, re.M)
        self.assertEqual(len(bare), 1)
        self.assertRegex(bare[0], r"\bgap: 8px;")
        node = re.findall(r"^\.g-node \.chips \{([^}]*)\}", self.TPL, re.M)
        self.assertEqual(len(node), 1)
        self.assertRegex(node[0], r"\bgap: 4px;")

    def test_toc_folds_and_the_choice_survives_reopening(self):
        # 左の目次は折りたたんで本文を広く使える（持ち主 2026-12-01「catchupで出るhtmlの左アウトラインはたためるようにできますか。」）。
        # 閉じても左の端のボタンで開き直せ、開閉は localStorage に残す。ページは VS Code の HTML ビューアで開くので、
        # 別のファイルを読まずにページの中だけで済ませる
        tpl = self.TPL
        # ボタンの文言は定着語。開閉の状態を支援技術にも伝え、目次の並び（id="toc-list"）を指す
        for want in ('"折りたたむ"', '"目次を開く"', '"aria-expanded"', '"aria-controls": "toc-list"', 'el("ol", { id: "toc-list" }'):
            self.assertIn(want, tpl)
        # 残した形は図を描く前に読む（図は本文の幅で組むので、後から閉じると図が狭いまま残る）
        self.assertLess(tpl.index('tocSaved() === "shut"'), tpl.index("const figEls = drawFigs();"))
        # localStorage を使えない窓でもページが止まらないよう、読み書きは try の中だけ
        lines = re.findall(r"^.*localStorage\.(?:get|set)Item.*$", tpl, re.M)
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertRegex(line, r"try \{[^}]*localStorage\.(?:get|set)Item")
        # 閉じた形は本文の左の空きを目次の幅（236px）より狭くし、目次の見出しと並びを隠す（ボタンは残す）
        shut = re.search(r"^body\.toc-on\.toc-shut \.wrap \{ padding-left: (\d+)px; \}", tpl, re.M)
        self.assertIsNotNone(shut)
        self.assertLess(int(shut.group(1)), 236)
        self.assertRegex(tpl, r"(?m)^body\.toc-shut \.toc-h, body\.toc-shut \.toc ol \{ display: none; \}")
        self.assertNotRegex(tpl, r"(?m)^body\.toc-shut[^{]*\.toc-btn[^{]*\{[^}]*display: none")

    def test_toc_button_shows_on_narrow_windows_and_follows_resize(self):
        # 窓が 1200px 未満だと目次も開閉のボタンも出なかった（持ち主 2026-12-01「あれ。折りたたむかどうかの選択もでないことある？」。
        # VS Code でエディタを分割すると窓が狭くなる）。狭い時も閉じた形でボタンを出し、開くと本文に重ねる。窓の幅を変えても追従する
        tpl = self.TPL
        # 目次は窓の幅で作るかを分けない（作った後の形は fitToc が決める）
        self.assertNotRegex(tpl, r"if \(WIDE\) \{\n  const secs")
        self.assertNotIn('if (WIDE) document.body.classList.add("toc-on")', tpl)
        fit = re.search(r"^const fitToc = \(\) => \{\n(.*?)^\};", tpl, re.M | re.S)
        self.assertIsNotNone(fit)
        body = fit.group(1)
        self.assertIn('classList.toggle("toc-on", wide)', body)
        self.assertIn('classList.toggle("toc-narrow", !wide)', body)
        # 狭ければ必ず閉じた形で始め、広ければ残した開閉で始める
        self.assertIn('classList.toggle("toc-shut", !wide || tocSaved() === "shut")', body)
        # 形を決めるのは図を描く前（図は本文の幅で組む）
        self.assertLess(tpl.index("\nfitToc();\n"), tpl.index("const figEls = drawFigs();"))
        # 開いた後の resize にも追従する
        self.assertIn('window.addEventListener("resize", () => { if (fitToc()) paintBtn(); });', tpl)
        # 開閉を残すのは広い時だけ（狭い時に開いても、広い時の形を書き換えない）
        self.assertIn('if (tocWide) tocSave(shut() ? "shut" : "open");', tpl)
        self.assertEqual(tpl.count("tocSave("), 1)
        # 狭い時の目次は表に出し、閉じた形は左の端のボタンだけにする。本文はボタンの分だけ空け、開いても本文を寄せず重ねる
        self.assertRegex(tpl, r"(?m)^body\.toc-on \.toc, body\.toc-narrow \.toc \{ display: block; position: fixed;")
        self.assertRegex(tpl, r"(?m)^body\.toc-on\.toc-shut \.toc, body\.toc-narrow\.toc-shut \.toc \{ width: 28px;")
        pad = re.search(r"^body\.toc-narrow \.wrap \{ padding-left: (\d+)px; \}", tpl, re.M)
        self.assertIsNotNone(pad)
        self.assertGreaterEqual(int(pad.group(1)), 16 + 28)
        self.assertNotRegex(tpl, r"(?m)^body\.toc-narrow:not\(\.toc-shut\) \.wrap")
        over = re.search(r"^body\.toc-narrow:not\(\.toc-shut\) \.toc \{([^}]*)\}", tpl, re.M)
        self.assertIsNotNone(over)
        for want in ("z-index:", "background: var(--bgColor-default)"):
            self.assertIn(want, over.group(1))

    def test_no_owner_specific_values(self):
        for s in ("my_notes", "/Users/", "raiki61", "190578"):
            self.assertNotIn(s, self.TPL)

    def test_pages_load_nothing_from_outside(self):
        # CSP で外のサイトからの読み込みを塞ぐ（タスク e07d56）。meta の CSP はそれより後の読み込みにだけ効くので、
        # head の中で最初のスクリプトと style より前に置く。ページの中のスクリプトと style だけを許す
        index = ch.index_html([])
        for name, page, allowed in (("雛形", self.TPL, {"script-src", "style-src"}), ("一覧", index, {"script-src", "style-src"})):
            with self.subTest(name):
                m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
                self.assertIsNotNone(m)
                first = min(i for i in (page.find("<script"), page.find("<style")) if i >= 0)
                self.assertLess(m.start(), first)
                rules = dict(r.strip().split(" ", 1) for r in m.group(1).split(";") if r.strip())
                self.assertEqual(rules["default-src"], "'none'")
                self.assertEqual({k for k, v in rules.items() if v != "'none'"}, allowed)
                self.assertTrue(all(v == "'unsafe-inline'" for k, v in rules.items() if k in allowed))
                self.assertIsNone(re.search(r'<(?:script|link|img|iframe)\b[^>]*\b(?:src|href)="(?:https?:)?//', page))


class VscodeTest(unittest.TestCase):
    """描いたページは、フォーカスを取らずに開く拡張（attention/vscode-opener/）にファイルで頼んで開かせる。code の CLI では開かない
    （開くと打っていた端末からフォーカスを取る。タスク 415e63・e126e7）。拡張の側は偽物の返事で置き換える。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.socks = []
        for i, name in enumerate(["old", "mid", "new"]):
            p = self.dir / f"vscode-ipc-{name}.sock"
            p.write_text("")
            os.utime(p, (1000 + i, 1000 + i))
            self.socks.append(str(p))
        self.env = {"TMPDIR": str(self.dir) + os.sep}
        self.opener = vscode_opener.root(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def alive(self, *pids, age=0):
        for pid in pids:
            p = self.opener / "alive" / f"{pid}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}", encoding="utf-8")
            t = time.time() - age
            os.utime(p, (t, t))

    def answering(self, acks):
        """sleep の代わり。呼ばれたら、書かれた頼みに acks（pid → 返事）で答える偽の拡張。"""
        def sleep(_sec):
            for req in (self.opener / "requests").glob("*.json"):
                rid = json.loads(req.read_text(encoding="utf-8"))["id"]
                for pid, ack in acks.items():
                    (self.opener / "acks").mkdir(parents=True, exist_ok=True)
                    (self.opener / "acks" / f"{rid}.{pid}.json").write_text(json.dumps(ack), encoding="utf-8")
        return sleep

    def open(self, sleep=lambda _s: None, env=None):
        with mock.patch("time.sleep", sleep), mock.patch.object(vscode_opener, "ACK_WAIT_SEC", 0.3):
            return ch.open_in_vscode("/p/1.html", env=self.env if env is None else env, home=self.dir)

    def test_sockets_newest_first_with_stale_hook(self):
        env = dict(self.env, VSCODE_IPC_HOOK_CLI=self.socks[0])
        self.assertEqual(ch.ipc_sockets(env), list(reversed(self.socks)))

    def test_opens_through_every_live_extension_without_focus(self):
        self.alive("111", "222")
        self.alive("333", age=vscode_opener.BEAT_STALE_SEC + 5)  # 書き直されていない印は死んだ窓
        msg = self.open(self.answering({"111": {"ok": True}, "222": {"ok": True}}))
        self.assertEqual(msg, "VS Code のウィンドウ 2 個で、フォーカスを取らずに開いた")
        reqs = [json.loads(p.read_text(encoding="utf-8")) for p in (self.opener / "requests").glob("*.json")]
        self.assertEqual([(r["path"], r["view_type"]) for r in reqs], [("/p/1.html", ch.VIEW_TYPE)])

    def test_no_extension_or_no_window_does_not_open_and_writes_nothing(self):
        msg = self.open()
        self.assertIn("フォーカスを取らずに開く拡張が入っていない", msg)
        self.assertIn("/catchup setup", msg)
        self.assertIn("path をクリック", msg)
        ext = self.dir / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
        ext.mkdir(parents=True)
        self.alive("111", age=vscode_opener.BEAT_STALE_SEC + 5)
        msg = self.open()
        self.assertIn("動いている窓が無い", msg)
        self.assertFalse((self.opener / "requests").exists())

    def test_disabled_writes_nothing(self):
        self.alive("111")
        self.assertEqual(self.open(env=dict(self.env, ATTENTION_CATCHUP_OPEN="0")), "開いていない（ATTENTION_CATCHUP_OPEN=0）")
        self.assertFalse((self.opener / "requests").exists())
        # 前の「開く」旗の 1 も、ほかの値も、0 でなければ開く
        self.assertIn("フォーカスを取らずに開いた", self.open(self.answering({"111": {"ok": True}}),
                                                             env=dict(self.env, ATTENTION_CATCHUP_OPEN="1")))

    def test_silent_or_failed_extension_says_so(self):
        self.alive("111")
        msg = self.open()
        self.assertIn("応えなかった", msg)
        self.assertIn("path をクリック", msg)
        msg = self.open(self.answering({"111": {"ok": False, "error": "壊れた"}}))
        self.assertIn("開けなかった（拡張の答え: 壊れた", msg)

    def test_old_requests_and_answers_are_swept(self):
        self.alive("111")
        old = self.opener / "requests" / "old.json"
        old.parent.mkdir(parents=True)
        old.write_text("{}", encoding="utf-8")
        t = time.time() - vscode_opener.KEEP_SEC - 5
        os.utime(old, (t, t))
        self.open(self.answering({"111": {"ok": True}}))
        self.assertFalse(old.exists())

    def test_open_says_when_the_preview_association_is_missing(self):
        # 紐付けが無いと HTML はソースのまま出て、開いたこと自体は成功に見える。黙らずに添える
        settings = ch.settings_path(self.dir)
        settings.parent.mkdir(parents=True)
        settings.write_text('// 注記\n{"git.repositoryScanMaxDepth": 3}\n', encoding="utf-8")
        self.alive("111")
        msg = self.open(self.answering({"111": {"ok": True}}))
        self.assertIn("紐付けがない", msg)
        self.assertIn("/catchup setup", msg)
        self.assertTrue(ch.merge_settings(settings)[1])
        self.assertEqual(self.open(self.answering({"111": {"ok": True}})), "VS Code のウィンドウ 1 個で、フォーカスを取らずに開いた")
        # 開かないときも、持ち主がクリックして開くページがソースのまま出るなら添える
        settings.write_text('{"git.repositoryScanMaxDepth": 3}\n', encoding="utf-8")
        shutil.rmtree(self.opener)
        self.assertIn("紐付けがない", self.open())

    def test_failure_inside_is_swallowed(self):
        with mock.patch.object(vscode_opener, "request_open", side_effect=RuntimeError("x")):
            self.assertIn("開けなかった", ch.open_in_vscode("/p", env=self.env, home=self.dir))

    def test_remote_cli_fallback_picks_newest_server(self):
        for i, sid in enumerate(["Stable-a", "Stable-b"]):
            p = self.dir / ".vscode-server" / "cli" / "servers" / sid / "server" / "bin" / "remote-cli" / "code"
            p.parent.mkdir(parents=True)
            p.write_text("")
            os.utime(p, (2000 - i * 500, 2000 - i * 500))
        self.assertIn("Stable-a", ch.code_cli(self.dir, which=lambda n: None))


class OpenerExtensionTest(unittest.TestCase):
    """フォーカスを取らずに開く拡張の元（attention/vscode-opener/）と、受け渡しの相手の vscode_opener が同じ約束を持つか。"""

    def setUp(self):
        self.js = (vscode_opener.SOURCE / "extension.js").read_text(encoding="utf-8")
        self.manifest = vscode_opener.manifest()

    def test_runs_on_the_remote_and_starts_with_the_window(self):
        self.assertEqual(self.manifest["extensionKind"], ["workspace"])
        self.assertEqual(self.manifest["activationEvents"], ["onStartupFinished"])
        self.assertEqual(self.manifest["main"], "./extension.js")

    def test_opens_without_focus_through_the_shared_files(self):
        self.assertIn("preserveFocus: true", self.js)
        self.assertIn("'vscode.openWith'", self.js)
        self.assertIn("path.join(os.homedir(), '.cache', 'attention', 'opener')", self.js)
        self.assertEqual(vscode_opener.root(pathlib.Path("/h")), pathlib.Path("/h/.cache/attention/opener"))
        for name in ("'alive'", "'requests'", "'acks'", "`${req.id}.${host}.json`", "req.view_type"):
            self.assertIn(name, self.js)
        # 印を書き直す間（ミリ秒）の 3 回ぶんが、描く側が生きていると見る秒に収まり、頼みを見る間が返事を待つ秒より短い
        beat = int(re.search(r"const BEAT_MS = (\d+);", self.js).group(1))
        poll = int(re.search(r"const POLL_MS = (\d+);", self.js).group(1))
        self.assertLessEqual(beat * 3, vscode_opener.BEAT_STALE_SEC * 1000)
        self.assertLess(poll * 2, vscode_opener.ACK_WAIT_SEC * 1000)

    def test_vsix_holds_the_source_and_matches_what_is_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            vsix = vscode_opener.build_vsix(home / "o.vsix")
            with zipfile.ZipFile(vsix) as z:
                self.assertEqual(sorted(z.namelist()), sorted(["[Content_Types].xml", "extension.vsixmanifest",
                                                               "extension/package.json", "extension/extension.js"]))
                self.assertEqual(z.read("extension/extension.js"), self.js.encode("utf-8"))
                self.assertIn('Publisher="raiki61"', z.read("extension.vsixmanifest").decode("utf-8"))
            self.assertFalse(vscode_opener.up_to_date(home))
            ext = home / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
            ext.mkdir(parents=True)
            for n in vscode_opener.SOURCE_FILES:
                shutil.copy(vscode_opener.SOURCE / n, ext / n)
            self.assertTrue(vscode_opener.up_to_date(home))
            (ext / "extension.js").write_text("// 古い中身\n", encoding="utf-8")
            self.assertFalse(vscode_opener.up_to_date(home))


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / "settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_adds_both_keeps_others_and_backs_up(self):
        self.path.write_text(json.dumps({"a.b": 1, ch.ASSOC_KEY: {"*.x": "v"}}), encoding="utf-8")
        lines, ok = ch.merge_settings(self.path, now=ch.dt.datetime(2026, 10, 15, 9, 0, 0))
        self.assertTrue(ok, lines)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(got["a.b"], 1)
        self.assertEqual(got[ch.ASSOC_KEY], {"*.x": "v", ch.ASSOC_GLOB: ch.VIEW_TYPE})
        self.assertEqual(got[ch.AUTO_REFRESH[0]], ch.AUTO_REFRESH[1])
        backup = self.path.with_name("settings.json.bak-20261015-090000")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), {"a.b": 1, ch.ASSOC_KEY: {"*.x": "v"}})
        self.assertEqual(ch.merge_settings(self.path)[0], [f"設定は揃っている（{self.path}）"])

    def test_symlinked_settings_stay_a_link_and_keep_their_mode(self):
        # dotfiles 管理の symlink を普通の file に置き換えない。権限（0600 の既定ではなく元の値）も保つ
        real = self.path.with_name("real.json")
        real.write_text(json.dumps({"a.b": 1}), encoding="utf-8")
        os.chmod(real, 0o644)
        self.path.symlink_to(real)
        lines, ok = ch.merge_settings(self.path)
        self.assertTrue(ok, lines)
        self.assertTrue(self.path.is_symlink())
        if os.name != "nt":
            self.assertEqual(os.stat(real).st_mode & 0o777, 0o644)
        else:   # Windows の chmod は読み取り専用の印だけを変え、0o644 を渡しても 0o666 のまま。書ける印が残ることだけを見る
            self.assertTrue(os.stat(real).st_mode & 0o200)
        self.assertEqual(ch.settings_gaps(json.loads(real.read_text(encoding="utf-8"))), [])

    def test_commas_and_brackets_inside_strings_survive_the_rewrite(self):
        self.path.write_text(json.dumps({"editor.wordSeparators": "a,]b", "x": "[1,}"}), encoding="utf-8")
        lines, ok = ch.merge_settings(self.path)
        self.assertTrue(ok, lines)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((got["editor.wordSeparators"], got["x"]), ("a,]b", "[1,}"))

    def test_missing_file_is_created_without_backup(self):
        lines, ok = ch.merge_settings(self.path)
        self.assertTrue(ok)
        self.assertEqual(ch.settings_gaps(json.loads(self.path.read_text(encoding="utf-8"))), [])
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["settings.json"])

    def test_file_with_comments_gets_keys_and_keeps_comments(self):
        # dotfiles の chezmoi が作る形（頭に注記の 1 行）。前は注記が有ると書かずに止まり、紐付けが入らないまま
        # ページがソースで開いていた（2026-11-30）
        raw = '// 元は dotfiles の vscode.toml\n{\n  "git.repositoryScanMaxDepth": 3\n}\n'
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = ch.merge_settings(self.path, now=ch.dt.datetime(2026, 11, 30, 9, 0, 0))
        self.assertTrue(ok, lines)
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], raw.splitlines()[0])  # 頭の注記の行が残る
        obj = ch.read_settings(self.path)[0]
        self.assertEqual(ch.settings_gaps(obj), [])
        self.assertEqual(obj["git.repositoryScanMaxDepth"], 3)
        self.assertEqual(self.path.with_name("settings.json.bak-20261130-090000").read_text(encoding="utf-8"), raw)
        self.assertEqual(ch.merge_settings(self.path)[0], [f"設定は揃っている（{self.path}）"])

    def test_comments_trailing_comma_and_existing_associations(self):
        raw = ('{\n    // 私の注記\n    "workbench.editorAssociations": {\n        "*.md": "md.preview", // md\n    },\n'
               '    "x": "a // 注記でない",\n}\n')
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = ch.merge_settings(self.path)
        self.assertTrue(ok, lines)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("// 私の注記", text)
        self.assertIn("// md", text)
        obj = ch.read_settings(self.path)[0]
        self.assertEqual(obj[ch.ASSOC_KEY], {"*.md": "md.preview", ch.ASSOC_GLOB: ch.VIEW_TYPE})
        self.assertEqual(obj["x"], "a // 注記でない")
        self.assertEqual(ch.settings_gaps(obj), [])

    def test_comments_with_a_different_value_are_not_rewritten(self):
        raw = '{\n  // 私の注記\n  "simpleHtmlViewer.autoRefresh": "off",\n}\n'
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = ch.merge_settings(self.path)
        self.assertFalse(ok)
        self.assertIn("別の値", lines[0])
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)
        self.assertEqual(ch.read_settings(self.path)[0], {"simpleHtmlViewer.autoRefresh": "off"})  # 注記と末尾の , を落として読める

    def test_comment_shapes_one_line_block_crlf_and_nested_key(self):
        # 1 行の {…}・/* */・CRLF・入れ子の同じ名前の key でも、注記を残して足し、中身を変えない
        cases = [
            '/* c */ {"a": {"workbench.editorAssociations": {"x": "y"}}, "b": "}{,\\""}',
            '{ // c\r\n  "a": 1\r\n}\r\n',
            '{ // c\n}\n',
            '// c\n{"workbench.editorAssociations": {}}',
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8", newline="")
                before = ch.read_settings(self.path)[0]
                lines, ok = ch.merge_settings(self.path)
                self.assertTrue(ok, lines)
                text = self.path.read_bytes().decode("utf-8")
                self.assertTrue("/* c */" in text or "// c" in text, text)
                if "\r\n" in raw:
                    self.assertNotIn("\n", text.replace("\r\n", ""))  # 改行が混ざらない
                obj = ch.read_settings(self.path)[0]
                self.assertEqual(ch.settings_gaps(obj), [])
                for k, v in before.items():
                    if k != ch.ASSOC_KEY:
                        self.assertEqual(obj[k], v)

    def test_comments_with_unreadable_shapes_are_not_written(self):
        # null の紐付け（足すと key が 2 つになる）・閉じの無い注記は、書かずに止まる
        for raw in ('// c\n{"workbench.editorAssociations": null}\n', '// c\n{"a": 1 /* 閉じない\n'):
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8")
                lines, ok = ch.merge_settings(self.path)
                self.assertFalse(ok, lines)
                self.assertEqual(self.path.read_text(encoding="utf-8"), raw)

    def test_comments_duplicate_key_and_other_association_value(self):
        # 同じ key が 2 つなら、json.loads と同じく後の方に足す。紐付けの glob に別の値が有れば書かない
        raw = '// c\n{"workbench.editorAssociations": {"q": "1"}, "workbench.editorAssociations": {"z": "2"}}\n'
        self.path.write_text(raw, encoding="utf-8")
        self.assertTrue(ch.merge_settings(self.path)[1])
        self.assertEqual(ch.read_settings(self.path)[0][ch.ASSOC_KEY], {"z": "2", ch.ASSOC_GLOB: ch.VIEW_TYPE})
        raw = '// c\n{"workbench.editorAssociations": {"%s": "default"}}\n' % ch.ASSOC_GLOB
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = ch.merge_settings(self.path)
        self.assertFalse(ok, lines)
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)

    def test_check_mode_changes_nothing(self):
        home = pathlib.Path(self.tmp.name)
        (home / ".vscode-server").mkdir()
        code, lines = ch.setup(check=True, home=home, env={"TMPDIR": str(home)}, run=lambda a, e: 1,
                               which=lambda n: "/bin/code")
        self.assertEqual(code, 1)
        text = "\n".join(lines)
        self.assertIn("生きている VS Code のウィンドウがない", text)
        self.assertIn("拡張 Simple HTML Viewer が入っていない", text)
        self.assertIn(f"フォーカスを取らずに開く拡張（{vscode_opener.extension_id()}）が入っていない", text)
        self.assertIn(ch.ASSOC_GLOB, text)
        self.assertEqual(list((home / ".vscode-server").iterdir()), [])
        self.assertFalse((home / ".cache").exists())

    def test_setup_installs_the_opener_from_a_vsix_and_opens_the_sample_without_focus(self):
        home = pathlib.Path(self.tmp.name)
        (home / ".vscode-server").mkdir()
        (home / "vscode-ipc-1.sock").write_text("")
        calls = []
        code, lines = ch.setup(home=home, env={"TMPDIR": str(home)}, run=lambda a, e: calls.append(a) or 0,
                               which=lambda n: "/bin/code", sleep=lambda _s: None)
        text = "\n".join(lines)
        vsix = vscode_opener.root(home) / "attention-page-opener.vsix"
        self.assertIn(["/bin/code", "--install-extension", str(vsix), "--force"], calls)
        self.assertTrue(zipfile.is_zipfile(vsix))
        self.assertIn("フォーカスを取らずに開く拡張を入れた", text)
        # 入れたばかりの拡張が動き出さなければ、窓の読み直しを足りないものに出す（code の CLI で見本を開かない）
        self.assertEqual(code, 1)
        self.assertIn("Developer: Reload Window", text)
        self.assertEqual([a for a in calls if "--reuse-window" in a], [])
        # 入っていて動いていれば、入れ直さず、見本をフォーカスを取らずに開く
        ext = home / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
        ext.mkdir(parents=True)
        for n in vscode_opener.SOURCE_FILES:
            shutil.copy(vscode_opener.SOURCE / n, ext / n)
        alive = vscode_opener.root(home) / "alive" / "111.json"
        alive.parent.mkdir(parents=True)
        alive.write_text("{}", encoding="utf-8")
        calls.clear()

        def answer(_sec):
            for req in (vscode_opener.root(home) / "requests").glob("*.json"):
                rid = json.loads(req.read_text(encoding="utf-8"))["id"]
                (vscode_opener.root(home) / "acks").mkdir(exist_ok=True)
                (vscode_opener.root(home) / "acks" / f"{rid}.111.json").write_text('{"ok": true}', encoding="utf-8")
        with mock.patch("time.sleep", answer):
            code, lines = ch.setup(home=home, env={"TMPDIR": str(home)}, run=lambda a, e: calls.append(a) or 0,
                                   which=lambda n: "/bin/code", sleep=lambda _s: None)
        text = "\n".join(lines)
        self.assertEqual([a for a in calls if a[1:2] == ["--install-extension"] and str(vsix) in a], [])
        self.assertIn("フォーカスを取らずに開く拡張は入っている", text)
        self.assertIn("見本: VS Code のウィンドウ 1 個で、フォーカスを取らずに開いた", text)

    def test_machine_without_remote_server_gets_reason_and_nothing_written(self):
        # 手元の VS Code の端末から打たれた形: code も生きた窓も有るが、Remote-SSH の置き場が無い
        home = pathlib.Path(self.tmp.name)
        (home / "vscode-ipc-1.sock").write_text("")
        calls = []
        code, lines = ch.setup(home=home, env={"TMPDIR": str(home)}, run=lambda a, e: calls.append(a) or 0,
                               which=lambda n: "/bin/code")
        self.assertEqual(code, 1)
        self.assertIn("Remote-SSH の置き場", "\n".join(lines))
        self.assertEqual([a for a in calls if a[1:2] != ["--status"]], [])  # 拡張を入れず、見本も開かない
        self.assertFalse((home / ".vscode-server").exists())
        self.assertFalse((home / ".cache").exists())


# ---- catchup.py の HTML の材料 ----

ME = "me"


def user(login):
    return {"__typename": "User", "login": login}


def conn(nodes):
    return {"totalCount": len(nodes), "nodes": nodes}


def pr_node(**over):
    node = {
        "__typename": "PullRequest", "number": 7, "title": "直し", "url": "https://github.com/o/r/pull/7",
        "state": "OPEN", "isDraft": False, "createdAt": "2026-09-01T00:00:00Z", "body": "",
        "additions": 3, "deletions": 1, "changedFiles": 1, "mergeable": "CONFLICTING",
        "reviewDecision": "REVIEW_REQUIRED", "author": user("hanako"),
        "baseRepository": {"defaultBranchRef": {"name": "main"}}, "baseRefName": "main", "baseRef": None,
        "isCrossRepository": False, "suggestedReviewers": [], "assignees": conn([]),
        "reviewRequests": conn([{"requestedReviewer": user(ME)}]), "closingIssuesReferences": conn([]),
        "comments": conn([]), "reviews": conn([]), "latestReviews": conn([]), "latestOpinionatedReviews": conn([]), "requestEvents": conn([]),
        "reviewThreads": conn([{"isResolved": False, "isOutdated": False, "path": "app/retry.py", "line": 12,
                                "comments": conn([
                                    {"createdAt": "2026-09-01T01:00:00Z", "body": "包まれた例外も見て", "url": "u1",
                                     "author": user(ME), "originalCommit": {"oid": "a" * 40}},
                                    {"createdAt": "2026-09-01T02:00:00Z", "body": "> 引用\n直しました", "url": "u2",
                                     "author": user("hanako"), "originalCommit": None}])}]),
        "allCommits": conn([]),
        "head": {"nodes": [{"commit": {"oid": "b" * 40, "statusCheckRollup": {"contexts": conn([
            {"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/1/job/2"}])}}}]},
        "timelineItems": conn([]),
    }
    node.update(over)
    return node


class PageItemTest(unittest.TestCase):
    def build(self, node, with_threads=True, ci=None):
        ev, refs, unlinked = cu.catchup_events.collect_events(node, ME)
        anchor, kind = cu.catchup_events.find_anchor(ev, node, ME)
        return cu.catchup_page.page_item(node, "o", "r", ME, ev, refs, unlinked, anchor, kind, cu.collect_caps(node), full=False,
                            stacked=(), since=None, with_map=False, with_threads=with_threads, ci=ci,
                            read_lines=lambda p: [f"l{i}" for i in range(1, 30)], local_text="ブランチ: 移った")

    def test_turn_status_threads_and_unseen(self):
        page = self.build(pr_node(), ci=([{"name": "test", "url": "x", "log": ["##[error]boom"], "note": ""}], 0))
        self.assertEqual(page["page"], "o-r/7")
        self.assertEqual(page["head"]["turn"]["kind"], "mine")
        self.assertEqual(page["head"]["role"], "レビュアー")
        self.assertEqual(page["anchor_label"], "前回から")
        tones = {s["key"]: s["tone"] for s in page["status"]}
        self.assertEqual(tones, {"threads": "mine", "ci": "bad", "approval": "warn", "merge": "bad"})
        th = page["threads"][0]
        self.assertEqual((th["who"], th["quote"], th["href"], th["mine"]["quote"]), ("hanako", "直しました", "u2", "包まれた例外も見て"))
        self.assertIn("@@ -7,10 +7,10 @@", th["excerpt"])  # 差分が無いので head の前後の行
        self.assertIsNone(th["changed"])  # 私の痕跡の基準が無ければ「変わったか」は分からない
        self.assertEqual(page["ci"][0]["name"], "test")
        self.assertEqual(page["local"], "ブランチ: 移った")
        self.assertIn("GitHub の外（チャット・口頭・メール）でのやり取り", page["unseen"])
        self.assertEqual([e["who"] for e in page["events"]], ["hanako"])
        json.dumps(page)  # JSON に書ける（datetime を持ち込まない）

    def test_thread_on_a_deleted_line_is_marked_by_the_base_line_number(self):
        # 削除された行への指摘（diffSide が LEFT）は、line が base の版の番号。ページが head の番号（.line-num2）で
        # 指摘の行を探すと、別の（+ の）行に印が付くか、どこにも付かない。見出しも head の行のように見えた
        th = pr_node()["reviewThreads"]["nodes"][0]
        page = self.build(pr_node(reviewThreads=conn([dict(th, diffSide="LEFT"), th])))
        self.assertEqual([t["left"] for t in page["threads"]], [True, False])
        tpl = (ROOT / "attention" / "templates" / "catchup.html").read_text(encoding="utf-8")
        body = tpl.split("\nfunction thread(", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn('th.left ? ".line-num1" : ".line-num2"', body)
        self.assertIn("（削除された側。base の版の行）", body)  # 端末の thread_where と同じ言葉

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_thread_where_a_teammate_replied_last_keeps_my_comment_first(self):
        # 持ち主の側の人（担当）が最後に返したスレッドは私のターンでないが、私が最後に発言したのでもない。
        # 発言を「相手が先・私が後」に並べると、担当の返事が私より前に見えた。端末と同じ言い方も出す
        tpl = ROOT / "attention" / "templates" / "catchup.html"
        threads = [{"side_last": "taro", "mine": {"quote": "q"}},
                   # 私でない人が返すターン（人の最後の発言が私でない）も私が先。端末と同じ言い方を出す（タスク e07d56）
                   {"owes": ["hanako", "jiro"], "mine": {"quote": "q"}},
                   # 端末と同じく、私が最後に発言したのか、私が入っていないのかを分ける（どちらも「相手のターン」だけだった）
                   {"mine": {"quote": "q"}}, {},
                   {"my_turn": True, "mine": {"quote": "q"}}]
        got = page_js.calc(tpl, f"{json.dumps(threads)}.map(t => [CALC.threadOrder(t), CALC.threadTurnLabel(t)])")
        self.assertEqual([(order, label["text"], label["severe"]) for order, label in got], [
            ("mine-first", "持ち主の側の taro が最後に返している（相手のターン）", False),
            ("mine-first", "hanako, jiro が返すターン（相手のターン）", False),
            ("theirs-first", "私が最後に発言している（相手のターン）", False),
            ("theirs-first", "私は入っていない（他の人同士の会話）", False),
            ("mine-first", "私が返すターン", True)])
        # スレッドを描く関数がこの 2 つを使う（配線）
        th = page_js.body(tpl, "thread")
        for want in ("CALC.threadOrder(th)", "CALC.threadTurnLabel(th)"):
            self.assertIn(want, th)

    def test_own_pr_reviewed_after_request_hides_candidates(self):
        # GitHub はレビューを送った人を依頼の一覧から外す（#1901）。依頼の記録とレビューがあれば候補の札は出さない
        rev = conn([{"author": user("rev")}])
        asked = conn([{"__typename": "ReviewRequestedEvent", "createdAt": "2026-09-01T01:00:00Z", "actor": user(ME),
                       "requestedReviewer": user("rev")}])
        mine = dict(author=user(ME), reviewRequests=conn([]), reviewThreads=conn([]), head={"nodes": []}, mergeable="MERGEABLE")
        keys = lambda page: [s["key"] for s in page["status"]]  # noqa: E731
        reviewed = self.build(pr_node(latestReviews=rev, requestEvents=asked, **mine))
        self.assertEqual(reviewed["head"]["turn"]["kind"], "mine")
        self.assertIn("作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は私）", reviewed["head"]["turn"]["reasons"])
        self.assertNotIn("suggested", keys(reviewed))
        self.assertIn("suggested", keys(self.build(pr_node(**mine))))
        handed = self.build(pr_node(assignees=conn([user("rev")]), **mine))
        self.assertEqual((handed["head"]["turn"]["detail"], "suggested" in keys(handed)), ("担当 rev 待ち", False))
        # 依頼の出来事の窓が埋まり前が有りうれば、端末の報告と同じく「見ていないもの」に出す
        cut = self.build(pr_node(requestEvents=dict(asked, nodes=asked["nodes"] * cu.catchup_judge.REQUEST_WINDOW,
                                                    pageInfo={"hasPreviousPage": True}), **mine))
        self.assertTrue(any(u.startswith("レビュー依頼の出来事の古い方") for u in cut["unseen"]))

    def test_closed_item_is_done_and_wait_names_whom(self):
        self.assertEqual(self.build(pr_node(state="MERGED"))["head"]["turn"]["label"], "済み")
        quiet = pr_node(reviewRequests=conn([]), reviewThreads=conn([]))
        turn = self.build(quiet)["head"]["turn"]
        self.assertEqual((turn["kind"], turn["detail"]), ("wait", "作者 hanako 待ち"))


class OutWiringTest(unittest.TestCase):
    """--out は文字の材料と一緒に描く材料を書く。描く材料を組めなくても、文字の材料は落とさない。"""

    def run_main(self, page_commit):
        buf = io.StringIO()
        # 差し替える 3 つは、入口から分けた置き場のモジュール（lib/catchup_*.py）の物。入口はそこの名前で呼ぶ
        with mock.patch.object(cu.catchup_fetch, "resolve_target", lambda token, repo: (None, None, "oid", "commit")), \
                mock.patch.object(cu.catchup_local, "render_commit",
                                  lambda oid, cwd=None, frame=None, full=False: "COMMIT"), \
                mock.patch.object(cu.catchup_page, "page_commit", page_commit), contextlib.redirect_stdout(buf):
            rc = cu.main(["HEAD", "--out"])
        return rc, buf.getvalue()

    def paths(self, out):
        return [m for m in re.findall(r"(\S+\.(?:txt|json)) に書いた", out)]

    def test_material_json_is_written_next_to_the_report(self):
        rc, out = self.run_main(lambda oid, cwd=None: {"schema": ch.SCHEMA, "page": "x/commit-1"})
        files = self.paths(out)
        try:
            self.assertEqual(rc, 0)
            self.assertEqual(len(files), 2, out)
            self.assertEqual(json.loads(pathlib.Path(files[1]).read_text(encoding="utf-8"))["page"], "x/commit-1")
            self.assertEqual(pathlib.Path(files[0]).parent, pathlib.Path(files[1]).parent)
            self.assertIn("--render", out)
        finally:
            for f in files:
                os.unlink(f)

    def test_failure_to_build_keeps_the_report(self):
        def boom(oid, cwd=None):
            raise RuntimeError("壊れた")
        rc, out = self.run_main(boom)
        files = self.paths(out)
        try:
            self.assertEqual(rc, 0)
            self.assertEqual(len(files), 1, out)
            self.assertIn("COMMIT", pathlib.Path(files[0]).read_text(encoding="utf-8"))
            self.assertIn("描く入力データを組めなかった（RuntimeError: 壊れた）", out)
        finally:
            for f in files:
                os.unlink(f)


class RenderCliTest(unittest.TestCase):
    def run_cli(self, *args, home):
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), ATTENTION_CATCHUP_OPEN="0",
                   PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(SCRIPTS / "catchup.py"), *args], env=env,
                              capture_output=True, encoding="utf-8", errors="replace")

    def test_render_prints_path_and_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            data, flds = home / "d.json", home / "f.json"
            d = json.loads(json.dumps(ch.SAMPLE_DATA))
            d["page"] = "o-r/1"
            data.write_text(json.dumps(d), encoding="utf-8")
            flds.write_text(json.dumps(fields()), encoding="utf-8")
            r = self.run_cli("--render", str(data), str(flds), home=home)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = r.stdout.splitlines()
            page = home / ".cache" / "attention" / "catchup" / "o-r" / "1.html"
            self.assertEqual(out, [str(page), "#1 見本: 包まれた切断も終了コード 4 にする — 自分の番。次: 差分を読む"])
            self.assertTrue((page.parent.parent / "index.html").exists())
            self.assertIn("ATTENTION_CATCHUP_OPEN=0", r.stderr)

    def test_bad_fields_exit_2_with_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            flds = home / "f.json"
            flds.write_text(json.dumps({"headline": "x"}), encoding="utf-8")
            r = self.run_cli("--render", "-", str(flds), home=home)
            self.assertEqual(r.returncode, 2)
            self.assertIn("直す所が", r.stderr)
            self.assertIn("title がない", r.stderr)
            self.assertFalse((home / ".cache").exists())

    def test_wrong_material_version_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            data, flds = home / "d.json", home / "f.json"
            data.write_text(json.dumps({"schema": 0}), encoding="utf-8")
            flds.write_text(json.dumps(fields()), encoding="utf-8")
            r = self.run_cli("--render", str(data), str(flds), home=home)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("形が違う", r.stderr)



def event(who, cat, key=None, to=None, text="", t="2026-08-01T00:00:00Z"):
    return {"who": who, "cat": cat, "key": key, "to": to, "text": text, "t": t,
            "resolved": False}


class HandoverTest(unittest.TestCase):
    """自分に渡された件は、宛先の login と種類のキーで決める（表示の文字の末尾一致で決めない）"""

    def test_review_request_to_a_longer_login_is_not_mine(self):
        ev = [event("alice", cu.catchup_events.EVENT, key="review_request", to="jimbob")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob"), (None, "created"))
        self.assertIsNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))

    def test_review_request_to_me_is_a_handover(self):
        ev = [event("alice", cu.catchup_events.EVENT, key="review_request", to="bob")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob")[1], "handover")
        self.assertIsNotNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))

    def test_mention_of_a_hyphenated_login_is_not_mine(self):
        ev = [event("alice", cu.catchup_events.SPOKEN, text="@bob-smith 見てください")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob"), (None, "created"))
        self.assertIsNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))


class TreeBlockerTest(unittest.TestCase):
    """git status --porcelain -z の 1 件を数える。名前の変更は元の名前のフィールドを 1 件に数えない"""

    def test_rename_record_counts_as_one_tracked_change(self):
        text = "R  new name.txt\0old name.txt\0?? a b.txt\0"
        why, untracked = cu.catchup_switch.tree_blocker(text, "git switch x")
        self.assertIn("未コミットの変更 1 件", why)
        self.assertEqual(untracked, 1)

    def test_only_untracked_does_not_block(self):
        self.assertEqual(cu.catchup_switch.tree_blocker("?? a.txt\0", "x"), (None, 1))

    def test_unreadable_status_blocks(self):
        self.assertEqual(cu.catchup_switch.tree_blocker(None, "x")[1], 0)
        self.assertIsNotNone(cu.catchup_switch.tree_blocker(None, "x")[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
