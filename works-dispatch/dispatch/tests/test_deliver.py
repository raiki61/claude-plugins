"""依頼と結果報告（会社の形の設計 4.5・4.10 の 3）: deliver ノード、orders の --ask・--deliver の流れ、Stop フック。
git は一時のフォルダの本物、herdr・claude は偽物で回す。"""

import contextlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import unittest
from unittest import mock

from . import DISPATCH, fakegit
from . import test_role
from .worlds import FlowWorld
import gitx
import claudex
import claudex_proc
import claudex_talk
import orders
import asknew
import queuecmds
import rolelaunch
import roleload
import stops
import delivers
import says
import endings
import convos
import roster
import retire
import wake_hook
import wake_compact
import installed
import unstick
import deliver_front
import deliver_target
import deliver_legacy
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision, wake
from taskcore import ledger
from nodes import tree as nodes_tree
from . import rmtree, scratch


def dept_row(name=None, role=None, lifecycle=None, session=None, panes=(), branch="b", path="/x"):
    attrs = {k: v for k, v in (("name", name), ("role", role), ("lifecycle", lifecycle), ("session", session)) if v}
    return {"path": path, "branch": branch, "attrs": attrs, "panes": list(panes)}


def company(name, root, *depts):
    return {"name": name, "root": root, "departments": list(depts)}


GOOD = """+++
open = []
+++
## 結論
直した。
試験は緑。

## 決め手
「要約なしで終われない」 https://example.com/spec
"""
ONE_OPEN = '+++\n[[open]]\nquestion = "測り直す"\n+++'   # GOOD の頭書きを替える未解決の質問 1 件（担当者無し）


class Target(unittest.TestCase):
    def setUp(self):
        self.a = company("a", "/r/a", dept_row(name="調べ", role="調べ役", path="/r/a-w1"),
                         dept_row(name="出荷", role="出荷役", lifecycle="persistent", path="/r/a-w2"))
        self.b = company("b", "/r/b", dept_row(name="出荷b", role="出荷役", path="/r/b-w1"))

    def test_parse_target(self):
        self.assertEqual(deliver_target.parse_target("a/出荷役"), ("a", "出荷役"))
        self.assertEqual(deliver_target.parse_target("出荷役"), (None, "出荷役"))
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.parse_target("a/")

    def test_department_name_wins_anywhere_and_role_goes_to_the_resident(self):
        got = deliver_target.find_target([self.a, self.b], "/r/a", "出荷b")
        self.assertEqual((got["company"]["name"], got["department"]["path"]), ("b", "/r/b-w1"))
        got = deliver_target.find_target([self.a, self.b], "/r/b", "a/出荷役")
        self.assertEqual(got["department"]["path"], "/r/a-w2")

    def test_role_without_a_resident_department_means_a_new_one(self):
        got = deliver_target.find_target([self.a, self.b], "/r/b", "出荷役")   # b の出荷役は畳む部署
        self.assertEqual((got["company"]["name"], got["department"], got["role"]), ("b", None, "出荷役"))

    def test_unknown_company_and_twin_names_stop(self):
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target([self.a], "/r/a", "zz/出荷役")
        self.assertIn("herdr に開いていない", str(e.exception))
        twin = company("c", "/r/c", dept_row(name="調べ", path="/r/c-w"))
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.find_target([self.a, twin], "/r/a", "調べ")
        self.assertEqual(deliver_target.find_target([self.a, twin], "/r/a", "c/調べ")["department"]["path"], "/r/c-w")
        same = company("c", "/r/c", dept_row(name="調べ", path="/r/c-w"), dept_row(name="調べ", branch=None, path="/t/tree"))
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target([same], "/r/c", "c/調べ")   # 同じ会社の中の重なりは、会社を添えても分けられない
        self.assertIn("c/（ブランチ無し） /t/tree", str(e.exception))
        self.assertIn("宛て方では分けられない", str(e.exception))

    def test_a_department_name_with_a_slash_is_found_before_the_company_split(self):
        # 部署の名前に「/」が入ると、会社「ルートの scripts」と読んで --retire が断った（タスク 6b548f）
        slash = dept_row(name="ルートの scripts/ のリファクタリング", path="/r/a-w3")
        a = {**self.a, "departments": self.a["departments"] + [slash]}
        for target in ("ルートの scripts/ のリファクタリング", "a/ルートの scripts/ のリファクタリング"):
            got = deliver_target.find_target([a, self.b], "/r/b", target)
            self.assertEqual((got["company"]["name"], got["department"]["path"]), ("a", "/r/a-w3"), target)
        self.assertEqual(deliver_target.slashed([a, self.b], "a/出荷役"), None)   # 部署で当たらなければ「会社/役」で読む
        self.assertEqual(deliver_target.find_target([a, self.b], "/r/b", "a/出荷役")["department"]["path"], "/r/a-w2")
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.find_target([a, self.b], "/r/b", "b/ルートの scripts/ のリファクタリング")   # ほかの会社の中には無い


    def test_a_company_name_alone_goes_to_its_desk(self):
        # 部署でない会話は、宛先の会社の窓口の役の名前を知らなくても、会社の名前で頼める
        desk = {**dept_row(name="段取り", role="段取り", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes = {**company("my_notes", "/r/n", desk, dept_row(name="調べもの", role="担当", path="/r/n-w")), "info_source": "origin"}
        a = {**self.a, "info_source": "repo"}
        got = deliver_target.find_target([a, notes], "/r/a", "my_notes")
        self.assertEqual((got["company"]["name"], got["department"]["path"], got["role"]), ("my_notes", "/r/n", "段取り"))
        with self.assertRaises(deliver_target.DeliverError) as e:   # 窓口を名付けていない会社
            deliver_target.find_target([a, notes], "/r/n", "a")
        self.assertIn("窓口が名付けられていない", str(e.exception))
        # 会社の形の無いリポジトリの名前は会社に当たらず、今までどおり頼む側の会社の役で宛てる
        plain = company("出荷役", "/r/出荷役")
        self.assertEqual(deliver_target.find_target([a, plain], "/r/a", "出荷役")["department"]["path"], "/r/a-w2")
        # 部署の名前は会社の名前より先に当たる
        named = company("c", "/r/c", dept_row(name="my_notes", role="担当", path="/r/c-w"))
        self.assertEqual(deliver_target.find_target([a, notes, named], "/r/a", "my_notes")["department"]["path"], "/r/c-w")
        twin = {**company("my_notes", "/s/my_notes", desk), "info_source": "origin"}   # 同じ会社を別の所にも clone した
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target([a, notes, twin], "/r/a", "my_notes")
        self.assertIn("2 つ以上ある", str(e.exception))

    def test_a_company_name_alone_goes_to_the_desk_written_in_its_shape_and_skips_a_bare_clone(self):
        # claude-plugins の窓口は my_notes の段取りが兼ねる（会社の形の desk）。部署を立てていない別の clone（claude-plugins-work1）は
        # 同じ名前でも会社に数えない（2026-10-17、--ask claude-plugins が「2 つ以上ある」で止まった。415c94）
        desk = {**dept_row(name="段取り", role="段取り", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes = {**company("my_notes", "/r/n", desk), "info_source": "origin"}
        plugins = {**company("claude-plugins", "/r/cp", {**dept_row(path="/r/cp"), "head_office": True},
                             dept_row(name="割り振り", role="担当", path="/r/cp-w")), "info_source": "origin", "desk_of": "my_notes/段取り"}
        bare = {**company("claude-plugins", "/r/cp-work1", {**dept_row(path="/r/cp-work1"), "head_office": True}),
                "info_source": "origin", "desk_of": "my_notes/段取り"}
        got = deliver_target.find_target([notes, plugins, bare], "/r/n", "claude-plugins")
        self.assertEqual((got["company"]["name"], got["department"]["path"], got["role"]), ("my_notes", "/r/n", "段取り"))
        self.assertIn("会社の形の desk", got["via"])
        for far in ("claude-plugins", "my_notes/無い窓口"):   # 書いた先が部署の名前で当たらなければ、役の道に落とさずに止める
            with self.assertRaises(deliver_target.DeliverError) as e:
                deliver_target.find_target([notes, {**plugins, "desk_of": far}], "/r/n", "claude-plugins")
            self.assertIn("その窓口が見つからない", str(e.exception))

    def test_company_and_role_with_two_clones_uses_the_one_with_departments_or_stops(self):
        # 「会社/役」は先頭の clone に頼んでいた。herdr の開いた順で、部署を立てていない clone に新しい部署が立ちえた
        plugins = company("claude-plugins", "/r/cp", dept_row(name="割り振り", role="担当", path="/r/cp-w"))
        bare = company("claude-plugins", "/r/cp-work1")
        for order in ([bare, plugins], [plugins, bare]):
            self.assertEqual(deliver_target.find_target(order, "/r/n", "claude-plugins/作業")["company"]["root"], "/r/cp")
        other = company("claude-plugins", "/r/cp2", dept_row(name="調べ", role="作業", path="/r/cp2-w"))
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target([plugins, other], "/r/n", "claude-plugins/作業")
        self.assertIn("2 つ以上ある", str(e.exception))


class Holders(unittest.TestCase):
    """未解決の質問の担当者の検査（役の holders・ask_holders。my_notes の tools/deliver_check.py から移した。24e521）。未解決の質問は頭書きの
    open に構造で書く（タスク番号 b0df65）。担当者はタスク番号・持ち主の 2 つの値・依頼元の名前だけ（部署の名前は --todo が追えない。タスク番号 b6778d）。"""

    def test_each_question_needs_a_holder_that_the_ledger_can_follow(self):
        ok = [{"question": "測り直す", "holder": "20261018-120448-b6778d"}, {"question": "どれを採るか", "holder": "owner:choose"},
              {"question": "消してよいか", "holder": "owner:confirm"}, {"question": "次を回す", "holder": "段取り"}]
        self.assertEqual(deliver_front.holder_problems(ok, ["社長室"], "段取り"), [])
        self.assertEqual(deliver_front.holder_problems([], ["社長室"], "段取り"), [])
        bad = deliver_front.holder_problems([{"question": "担当者の無い疑問"}, {"question": "部署へ", "holder": "割り振り"},
                                       {"question": "中継", "holder": "社長室"}, {"question": "持ち主", "holder": "持ち主"},
                                       {"question": "番号の混ざった字", "holder": "割り振り（タスク番号 20261018-120448-b6778d）"}],
                                      ["社長室"], "段取り")
        self.assertEqual(len(bad), 5, bad)
        self.assertIn("担当者（holder）が無い: 担当者の無い疑問", bad[0])
        self.assertIn("タスク番号・owner:choose・owner:confirm・段取り のどれでもない", bad[1])
        # 依頼元が持ち主への中継なら、依頼元の名前も担当者に書けない
        self.assertEqual(len(deliver_front.holder_problems([{"question": "q", "holder": "社長室"}], ["社長室"], "社長室")), 1)

    def test_an_ask_id_holder_must_be_in_a_ledger(self):
        # --ask の出力を待たずに書いた番号は、どのログにも無く --todo が追えない（my_notes のタスク 20261019-022419-b50f85）
        qs = [{"question": "回した", "holder": "20261018-224301-4e6a26"}, {"question": "待たずに書いた", "holder": "20261018-224226-c5ec66"},
              {"question": "選ぶ", "holder": "owner:choose"}]
        # 外れたのはログに無い番号の 1 件だけ（ログに在る番号と、タスク番号の形でない担当者〔owner:choose〕は見ない）。違反の文は、外れた
        # 番号と疑問の文を載せる
        (bad,) = deliver_front.unknown_asks(qs, {"20261018-224301-4e6a26"})
        self.assertIn("20261018-224226-c5ec66", bad)
        self.assertIn("待たずに書いた", bad)
        self.assertNotIn("20261018-224301-4e6a26", bad)
        self.assertEqual(deliver_front.unknown_asks(qs, {"20261018-224301-4e6a26", "20261018-224226-c5ec66"}), [])

    def test_the_front_matter_is_toml_between_plus_lines_and_unknown_fields_stop(self):
        data, body, bad = deliver_front.front('+++\ntitle = "題"\n[[open]]\nquestion = "q"\nholder = "owner:choose"\n+++\n\n## 結論\nx\n')
        self.assertEqual((data, body, bad), ({"title": "題", "open": [{"question": "q", "holder": "owner:choose"}]}, "## 結論\nx\n", []))
        self.assertEqual(deliver_front.front("## 結論\nx"), ({}, "## 結論\nx", []))
        self.assertIn("閉じの +++", deliver_front.front("+++\nopen = []\n## 結論")[2][0])
        self.assertIn("TOML として読めない", deliver_front.front("+++\nopen = [\n+++\n")[2][0])
        self.assertEqual(deliver_front.front_problems({"open": [], "title": "t"}, deliver_front.ASK_FIELDS), [])
        # タスクの種類（type）は task か question だけ。省けば task（タスク番号 5e6029）
        self.assertEqual(deliver_front.front_problems({"title": "t", "type": "question"}, deliver_front.ASK_FIELDS), [])
        self.assertIn("type は task・question", deliver_front.front_problems({"title": "t", "type": "notice"}, deliver_front.ASK_FIELDS)[0])
        self.assertIn("type は task・question", deliver_front.front_problems({"title": "t", "type": ["question"]}, deliver_front.ASK_FIELDS)[0])
        self.assertEqual((deliver_front.ask_type_of({}), deliver_front.ask_type_of({"type": "question"})), ("task", "question"))
        bad = deliver_front.front_problems({"title": "t", "holders": 1, "open": [{"question": "", "who": "x", "holder": 3}]},
                                     deliver_front.DELIVER_FIELDS)
        self.assertEqual(len(bad), 5, bad)   # 結果報告に title は無い・知らないフィールド holders・件の知らないフィールド who・空の question・文字列でない holder
        self.assertIn("表の並び", deliver_front.front_problems({"open": "なし"}, deliver_front.DELIVER_FIELDS)[0])

    def test_questions_are_rendered_for_the_summary_and_the_ledger(self):
        qs = [{"question": "どれを採るか", "holder": "owner:choose"}, {"question": "測る", "holder": "20261018-120448-b6778d"}]
        self.assertEqual(deliver_front.render_open(qs), "- どれを採るか [severity: P2] 担当者: 持ち主（価値で選ぶ）\n- 測る 担当者: 20261018-120448-b6778d")
        self.assertEqual(deliver_front.render_open([]), "なし")
        self.assertEqual(deliver_front.holders_of(qs), [{"holder": "持ち主（価値で選ぶ）", "ask": None, "severity": "P2"},
                                                  {"holder": "20261018-120448-b6778d", "ask": "20261018-120448-b6778d"}])
        # 描いた字は、頭書きの無い古い要約の読み手（--todo の古い行と my_notes の結果報告のゲート）でも同じ担当者に読める
        self.assertEqual(deliver_legacy.open_holders(deliver_front.render_open(qs)), deliver_front.holders_of(qs))
        self.assertEqual(deliver_legacy.open_holders(deliver_front.render_open([])), [])

    def test_severity_is_carried_into_holders_and_the_summary_for_owner_questions_only(self):
        qs = [{"question": "止まる", "holder": "owner:choose", "severity": "P0"},
              {"question": "確かめる", "holder": "owner:confirm", "severity": "P1", "of": "738b1a#1"},
              {"question": "部署で追う", "holder": "20261018-120448-b6778d", "severity": "P0"}]
        self.assertEqual([h.get("severity") for h in deliver_front.holders_of(qs)], ["P0", "P1", None])
        self.assertEqual(deliver_front.holders_of(qs[:1] + [{"question": "x", "holder": "owner:choose", "severity": "P9"}])[1]["severity"], "P2")
        text = deliver_front.render_open(qs)
        self.assertEqual(text.splitlines()[0], "- 止まる [severity: P0] 担当者: 持ち主（価値で選ぶ）")
        self.assertEqual(text.splitlines()[1], "- 確かめる（元の問い: 738b1a#1） [severity: P1] 担当者: 持ち主（確認してからやる）")
        self.assertEqual(text.splitlines()[2], "- 部署で追う 担当者: 20261018-120448-b6778d")   # 持ち主の問いでなければ書かない
        self.assertEqual(deliver_legacy.open_holders(text), deliver_front.holders_of(qs[:2] + [{**qs[2], "severity": None}]))

    def test_the_delivery_check_refuses_a_severity_outside_p0_to_p2(self):
        for good in ("P0", "P1", "P2"):
            q = {"question": "選ぶ", "holder": "owner:choose", "severity": good}
            self.assertEqual(deliver_front.front_problems({"open": [q]}, deliver_front.DELIVER_FIELDS), [], good)
        self.assertEqual(deliver_front.front_problems({"open": [{"question": "選ぶ", "holder": "owner:choose"}]}, deliver_front.DELIVER_FIELDS), [])
        for bad in ("P3", "p0", "", 0, ["P0"]):
            got = deliver_front.front_problems({"open": [{"question": "選ぶ", "holder": "owner:choose", "severity": bad}]}, deliver_front.DELIVER_FIELDS)
            self.assertEqual(len(got), 1, bad)
            self.assertIn("severity は P0・P1・P2", got[0])
        # タスクの頭書き（ASK_FIELDS）では severity は使えない（of と同じく結果報告だけ）
        got = deliver_front.front_problems({"open": [{"question": "選ぶ", "holder": "owner:choose", "severity": "P0"}]}, deliver_front.ASK_FIELDS)
        self.assertIn("知らないフィールド「severity」", got[0])

    def test_of_is_only_for_owner_questions_in_a_delivery(self):
        q = {"question": "選ぶ", "holder": "owner:choose", "of": "738b1a#1"}
        self.assertEqual(deliver_front.front_problems({"open": [q]}, deliver_front.DELIVER_FIELDS), [])
        self.assertIn("of があるが、holder が", deliver_front.front_problems({"open": [{**q, "holder": "20261018-120448-b6778d"}]},
                                                                      deliver_front.DELIVER_FIELDS)[0])
        self.assertIn("of は、元の問い", deliver_front.front_problems({"open": [{**q, "of": "あの問い"}]}, deliver_front.DELIVER_FIELDS)[0])
        self.assertIn("知らないフィールド「of」", deliver_front.front_problems({"title": "t", "open": [q]}, deliver_front.ASK_FIELDS)[0])
        self.assertEqual(deliver_front.front_problems({"open": [{**q, "holder": 5}]}, deliver_front.DELIVER_FIELDS),
                         ["頭書きの open の 1 件目の holder は文字列にする"])   # 文字列でない holder で落ちない

    def test_an_ask_title_comes_from_the_front_matter_or_a_one_line_body(self):
        self.assertEqual(deliver_front.ask_title_of('+++\ntitle = "題"\n+++\n## 困りごと\n本文'), "題")
        self.assertEqual(deliver_front.ask_title_of("直して"), "直して")
        self.assertIsNone(deliver_front.ask_title_of("## 困りごと\n本文"))
        # 回す側の添え書きは頭書きの後ろに置く（頭書きは本文の頭に残る）
        wrapped = deliver_front.wrap("段取りが回した", '+++\ntitle = "題"\n+++\n## 困りごと\n本文')
        self.assertEqual(deliver_front.ask_title_of(wrapped), "題")
        self.assertIn("段取りが回した\n\n---\n\n## 困りごと", wrapped)
        self.assertEqual(deliver_front.wrap("添え書き", "本文"), "添え書き\n\n---\n\n本文")

    def test_old_summaries_are_still_read_for_the_ledger(self):
        # 頭書きの無い古い要約（ログに今ある物）は、--todo が holders の無い古い行のために文から読む。前の名前「持ち手」も読む
        # （前の名前は、語の置き換え〔terms.py --fix〕に書き換えられないように字の番号で書く）
        old = "\u6301\u3061\u624b"
        text = f"- 測る。{old}: 割り振り\n- 回した。担当者: 20261018-031120-52e05e"
        self.assertEqual([x["ask"] for x in deliver_legacy.open_holders(text)], [None, "20261018-031120-52e05e"])
        for none in ("なし", "- なし", "ありません", "無し。https://x.example/?a=1"):
            self.assertEqual(deliver_legacy.open_holders(none), [], none)
        self.assertEqual(deliver.unsure_problems({"結論": "直した（要確認）", deliver.OPEN: "要確認。担当者: 割り振り"}),
                         ["「結論」に「要確認」がある。頭書きの [[open]] に移して holder（担当者）を付ける"])

    def test_the_role_reads_holders_as_off_true_or_relay_names(self):
        path = pathlib.Path(scratch(), "c.toml")
        path.write_text('[[roles]]\nname = "担当"\nholders = ["社長室"]\n[[roles]]\nname = "相談"\nask_holders = true\n'
                        '[[roles]]\nname = "作業"\n', encoding="utf-8")
        got = roleload.load(str(path), path.read_text(encoding="utf-8"))["roles"]
        self.assertEqual((got["担当"]["holders"], got["相談"]["ask_holders"], got["作業"]["holders"]), (["社長室"], [], None))


class Summary(unittest.TestCase):
    def test_headings_and_labels_are_read(self):
        got = deliver.parse("結論: 直した\n**決め手**：原文 https://x.example\n## 未解決の質問\nなし\n## 補足\n関係ない",
                            deliver.DEFAULT_ITEMS)
        # 決まった項目の外の見出し（補足）も落とさない（タスク番号 6a65a9）
        self.assertEqual(got, {"結論": "直した", "決め手": "原文 https://x.example", "未解決の質問": "なし", "補足": "関係ない"})

    def test_deeper_headings_and_code_blocks_stay_in_the_item_and_english_names_are_read(self):
        text = "## Conclusion\na\n### 小見出し\nb\n```\n## コードの中\n```\n## 参考になりうる点\nc\n## evidence\nhttps://x.example"
        self.assertEqual(deliver.parse(text, deliver.DEFAULT_ITEMS),
                         {"結論": "a\n### 小見出し\nb\n```\n## コードの中\n```", "参考になりうる点": "c", "決め手": "https://x.example"})
        self.assertEqual(deliver.parse("前置き\n## 結論\nx", deliver.DEFAULT_ITEMS), {deliver.PREAMBLE: "前置き", "結論": "x"})
        # 題の見出しの下の項目も、深い見出しで書いた未解決の質問も、空白の無い「##結論」も項目に読む（黙って前の項目に入れない）
        self.assertEqual(deliver.parse("# 結果報告\n## 結論\na\n### 未解決の質問\nb\n##決め手\nc", deliver.DEFAULT_ITEMS),
                         {"結果報告": "", "結論": "a", deliver.OPEN: "b", "決め手": "c"})
        # 英語の名前は見出しだけ（本文の「Branch: …」の行で項目を切り替えない）
        self.assertEqual(deliver.parse("## 結論\nBranch: main に入れた", deliver.DEFAULT_ITEMS), {"結論": "Branch: main に入れた"})
        self.assertEqual(deliver_front.front("\ufeff+++\nopen = []\n+++\n## 結論\nx")[0], {"open": []})
        self.assertIsNone(deliver_front.ask_title_of("## 直して"))
        self.assertEqual(deliver_front.ask_title_of("あ" * 70), "あ" * 60 + "…")

    def test_check_names_what_is_missing(self):
        items = {**deliver.parse(deliver_front.front(GOOD)[1], deliver.DEFAULT_ITEMS), deliver.OPEN: deliver_front.render_open([])}
        self.assertEqual(deliver.check(items, ["結論", "決め手", "未解決の質問"]), [])
        self.assertIn("頭書きの open が無い", deliver.check({}, [deliver.OPEN])[0])
        self.assertEqual(deliver.check({**items, "結論": "1\n2\n3\n4"}, ["結論"]), ["結論（3 行を超える）"])
        self.assertEqual(deliver.check({**items, "決め手": "原文だけ"}, ["決め手"]), ["決め手（原典の URL が無い）"])
        self.assertEqual(deliver.check(items, ["ブランチ", "試験"]), ["ブランチ（無いか空）", "試験（無いか空）"])

    def test_the_review_field_is_checked_and_rendered(self):
        # main に入れる前の見直し（タスク 5c841f。元は Anthropic の evaluator が 1 行目に返す PASS・NEEDS_WORK）。by と verdict はキーで比べる
        for ok in ({"by": "inspector", "verdict": "pass"}, {"by": "cold-reader", "verdict": "needs_work", "why": "指摘の 2 件を直した"},
                   {"by": "none", "why": "commit の無いタスク"}):
            self.assertEqual(deliver_front.front_problems({"open": [], "review": ok}, deliver_front.DELIVER_FIELDS), [], ok)
        cases = [("表（[review]", "見た"), ("by は inspector・cold-reader・none", {"by": "self", "verdict": "pass"}),
                 ("by は inspector・cold-reader・none", {"verdict": "pass"}),
                 ("verdict は pass・needs_work", {"by": "inspector"}), ("verdict は pass・needs_work", {"by": "inspector", "verdict": "PASS!"}),
                 ("verdict を書かない", {"by": "none", "verdict": "pass", "why": "x"}),
                 ("why が無いか空", {"by": "none"}), ("why が無いか空", {"by": "inspector", "verdict": "needs_work", "why": " "}),
                 ("why は文字列", {"by": "none", "why": 1}), ("知らないフィールド「who」", {"by": "inspector", "verdict": "pass", "who": "x"})]
        for want, review in cases:
            bad = deliver_front.front_problems({"review": review}, deliver_front.DELIVER_FIELDS)
            self.assertEqual(len(bad), 1, (review, bad))
            self.assertIn(want, bad[0], review)
        # タスクの頭書きには書けない（結果報告だけのフィールド）
        self.assertIn("知らないフィールド「review」", deliver_front.front_problems({"review": {"by": "none"}}, deliver_front.ASK_FIELDS)[0])
        self.assertEqual(deliver_front.render_review({"by": "inspector", "verdict": "pass"}), "convergence-loops の inspector: 通った（pass）")
        self.assertEqual(deliver_front.render_review({"by": "none", "why": "commit\nが無い"}), "見直し無し。commit が無い")
        # 頭書きの例は TOML として読め、例の review は検査を通る
        example = deliver_front.DELIVER_FORMAT.split(":\n", 1)[1].split("## 結論")[0]
        data = deliver_front.front(example)[0]
        self.assertEqual(deliver_front.front_problems(data, deliver_front.DELIVER_FIELDS), [])
        self.assertEqual(data["review"], {"by": "inspector", "verdict": "pass"})

    def test_the_review_item_is_required_only_when_the_role_lists_it(self):
        items = {**deliver.parse(deliver_front.front(GOOD)[1], deliver.DEFAULT_ITEMS), deliver.OPEN: deliver_front.render_open([])}
        self.assertNotIn(deliver.REVIEW, deliver.DEFAULT_ITEMS)
        self.assertEqual(deliver.check(items, list(deliver.DEFAULT_ITEMS)[:3]), [])
        (missing,) = deliver.check(items, ["結論", deliver.REVIEW])
        self.assertIn("頭書きの [review] が無い", missing)
        self.assertIn('by = "none"', missing)
        self.assertEqual(deliver.check({**items, deliver.REVIEW: "x"}, [deliver.REVIEW]), [])
        # タスクの後ろに付ける返し方の文に、見直しの書き方が載るのは、役が求めるときだけ
        self.assertIn("[review]", deliver.tail(["結論", deliver.REVIEW], "py /d.py"))
        self.assertNotIn("[review]", deliver.tail(list(deliver.DEFAULT_ITEMS), "py /d.py"))

    def test_required_items_come_from_the_role_or_default(self):
        self.assertEqual(deliver.required_items(None), list(deliver.DEFAULT_ITEMS))
        self.assertEqual(deliver.required_items({"name": "サブエージェント", "deliver": None}), list(deliver.DEFAULT_ITEMS))
        self.assertEqual(deliver.required_items({"name": "サブエージェント", "deliver": ["結論", "差分", "試験"]}), ["結論", "差分", "試験"])

    def test_the_former_branch_item_name_is_read_as_the_current_one(self):
        # 前の名前「枝」の見出しと、会社の形の deliver に残った「枝」は、今の名前「ブランチ」に読む（前の名前は字の番号で書く）
        old = "\u679d"
        got = deliver.parse(f"## 結論\n直した\n## {old}\nfix/a", deliver.DEFAULT_ITEMS)
        self.assertEqual(got, {"結論": "直した", deliver.BRANCH_ITEM: "fix/a"})
        self.assertEqual(deliver.required_items({"name": "担当", "deliver": ["結論", old]}), ["結論", deliver.BRANCH_ITEM])

    def test_short_text_is_typed_and_long_text_points_at_the_file(self):
        line = deliver.ask_line("id1", "desk", "直して", "/i/id1-ask.md", ["結論"], "py /p/dispatch.py")
        self.assertTrue(line.startswith("タスクです（タスク番号 id1、desk から）: 直して 終わったら"))
        self.assertIn("py /p/dispatch.py --deliver <要約のファイル>", line)
        line = deliver.ask_line("id1", "desk", "一\n二", "/i/id1-ask.md", ["結論"], "py /p/dispatch.py")
        self.assertIn("/i/id1-ask.md を読んで", line)
        self.assertNotIn("\n", line)


class TypedBox(unittest.TestCase):
    """入力フィールドの、人が打った字（claudex.typed）。薄字（SGR 2）は Claude Code の次の文の候補と空の入力フィールドの例の字で、数えない。"""

    def box(self, inner):
        rule = "\x1b[38;2;136;136;136m" + "─" * 20 + "\x1b[0m"
        return claudex.typed(f"上の字\n{rule}\n❯\xa0{inner}\n{rule}\n  足元")

    def test_faint_text_is_not_typed_but_colored_text_is(self):
        self.assertEqual(self.box("\x1b[0m\x1b[2m消していいよ\x1b[0m"), "")
        self.assertEqual(self.box("\x1b[2mTry \"edit <filepath> to...\"\x1b[0m"), "")
        self.assertEqual(self.box("打ちかけ"), "打ちかけ")
        self.assertEqual(self.box("[Pasted text #1 +30 lines]"), "[Pasted text #1 +30 lines]")
        # 色の指定の中の 2（38;2;r;g;b・38;5;n）は薄字でない（色の付いた打ちかけを消さない）
        self.assertEqual(self.box("\x1b[38;2;253;93;177m! ls\x1b[39m"), "! ls")
        self.assertEqual(self.box("\x1b[38;5;2m緑\x1b[0m"), "緑")
        self.assertEqual(self.box("\x1b[0;2m候補\x1b[22m打った"), "打った")
        self.assertEqual(self.box(""), "")
        self.assertEqual(self.box("\x1b[4:3m波線\x1b[0m\x1b[0 q"), "波線")   # コロン区切りと中間の字の付いた制御も字に数えない
        self.assertIsNone(claudex.typed("罫線の無い画面"))
        self.assertEqual(claudex.typed("─" * 20 + "\n❯ 字だけの画面\n" + "─" * 20), "字だけの画面")   # 色の無い画面は全部を数える


class BossWindow(unittest.TestCase):
    def test_department_window_then_matching_mark_then_the_pane_at_ask_time(self):
        boss_dept = dept_row(session="s-boss", panes=[{"pane_id": "P9", "agent": "claude"}])
        self.assertEqual(deliver_target.boss_window({}, "s-boss", None, [], [company("a", "/r", boss_dept)]), ("P9", "部署の窓"))
        panes = [{"pane_id": "P1", "agent": "claude", "cwd": "/r/w", "agent_session": "s-boss"},
                 {"pane_id": "P2", "agent": "claude", "cwd": "/r/home", "agent_session": "s-boss"}]
        # herdr は attach の窓に別の会話の印を付けることがある。場所が会話と合うペインだけを使う
        self.assertEqual(deliver_target.boss_window({}, "s-boss", {"cwd": "/r/home"}, panes, []), ("P2", "会話の印"))
        self.assertEqual(deliver_target.boss_window({"boss-pane": "P1"}, "s-x", None, panes, [])[0], "P1")
        pane, why = deliver_target.boss_window({}, None, None, panes, [])
        self.assertIsNone(pane)
        self.assertIn("分からない", why)

    def test_boss_session_by_name_only_when_it_is_one(self):
        sessions = {"m": [{"sessionId": "s1", "name": "desk", "state": "working"},
                          {"sessionId": "s0", "name": "desk", "state": "done"}]}
        self.assertEqual(deliver_target.boss_session({"boss": "desk", "boss-account": "m"}, sessions)[0], "s1")
        sessions["m"].append({"sessionId": "s2", "name": "desk"})
        self.assertEqual(deliver_target.boss_session({"boss": "desk", "boss-account": "m"}, sessions), (None, None))
        self.assertEqual(deliver_target.boss_session({"boss-session": "s2", "boss-account": "m"}, sessions)[0], "s2")

    def test_boss_session_takes_the_current_process_of_a_resumed_session(self):
        old = {"pid": 1, "startedAt": 100, "sessionId": "s1", "name": "desk", "cwd": "/old"}
        new = {"pid": 2, "startedAt": 200, "sessionId": "s1", "name": "desk", "cwd": "/new"}
        sessions = {"m": [old, new]}
        self.assertEqual(deliver_target.boss_session({"boss-session": "s1", "boss-account": "m"}, sessions), ("s1", new))
        # 名前で引くときも、同じ id の 2 件は 1 つの会話に数える
        self.assertEqual(deliver_target.boss_session({"boss": "desk", "boss-account": "m"}, sessions), ("s1", new))


class StopVerdict(unittest.TestCase):
    ATTRS = {"role": "サブエージェント", "ask": "id1", "session": "s1", "boss": "desk"}

    def test_blocks_only_an_undelivered_ask_in_its_own_conversation_up_to_the_limit(self):
        self.assertIn("ask id1", deliver.stop_verdict({"session_id": "s1"}, self.ATTRS, 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": "s1"}, {}, 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": "s1"}, {"ask": "id1"}, 0, "/d.py"))   # 部署でない
        self.assertIsNone(deliver.stop_verdict({"session_id": "s1"}, {**self.ATTRS, "delivered": "id1"}, 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": "other"}, self.ATTRS, 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": "s1"}, self.ATTRS, deliver.STOP_LIMIT, "/d.py"))
        # --wait で人の回答待ちにしたタスクは促さない。前のタスクの印が残っていても、今のタスクは促す
        self.assertIsNone(deliver.stop_verdict({"session_id": "s1"}, {**self.ATTRS, "waiting": "id1"}, 0, "/d.py"))
        self.assertIn("ask id1", deliver.stop_verdict({"session_id": "s1"}, {**self.ATTRS, "waiting": "id0"}, 0, "/d.py"))

    def test_names_the_ask_file_so_a_talk_that_missed_the_ask_can_read_it(self):
        # 渡した字が会話に届かなくても、差し戻しから本文へたどれる（my_notes のタスク 4bae53）
        inbox = scratch()
        attrs = {**self.ATTRS, "boss-inbox": inbox}
        self.assertNotIn("The ask's text is at", deliver.stop_verdict({"session_id": "s1"}, attrs, 0, "/d.py"))   # 本文の無い場所は書かない
        file = os.path.join(inbox, "id1-ask.md")
        pathlib.Path(file).write_text("タスク", encoding="utf-8")
        self.assertIn(f"The ask's text is at {file}", deliver.stop_verdict({"session_id": "s1"}, attrs, 0, "/d.py"))

    def test_hook_blocks_with_json_then_gives_up_after_the_limit(self):
        tmp = scratch()
        payload = json.dumps({"session_id": "s1", "cwd": "/w"})
        outs = []
        for _ in range(deliver.STOP_LIMIT + 1):
            out = io.StringIO()
            self.assertEqual(stops.stop_hook(io.StringIO(payload), out, lambda cwd: dict(self.ATTRS), tmp, lambda: None), 0)
            outs.append(out.getvalue())
        self.assertEqual([json.loads(o)["decision"] for o in outs[:-1]], ["block"] * deliver.STOP_LIMIT)
        self.assertEqual(outs[-1], "")

    def test_hook_tells_the_boss_once_when_the_limit_is_used_up(self):
        # 差し戻しを使い切った部署は、会話を再開させる物が無く知られずに止まった（2026-10-26 の見渡し。タスク番号 3ddd8e）。止まるのは通し、
        # 依頼元の待ち受けへログの知らせを 1 度だけ置く
        tmp, inbox = scratch(), scratch()
        attrs = {**self.ATTRS, "name": "見渡し", "boss-inbox": inbox}
        payload = json.dumps({"session_id": "s1", "cwd": "/w"})
        outs = []
        for _ in range(deliver.STOP_LIMIT + 2):
            out = io.StringIO()
            stops.stop_hook(io.StringIO(payload), out, lambda cwd: dict(attrs), tmp, lambda: 0, company_of=lambda x: "co")
            outs.append(out.getvalue())
        self.assertEqual(outs[deliver.STOP_LIMIT:], ["", ""])
        (row,) = deliver.records(inbox)
        self.assertEqual((row["to"], row["kind"]), ("co/desk", wake.NOTE))
        self.assertNotEqual(row["id"], "id1")   # タスク番号で書くと、--todo がそのタスクに足しが来たと数える
        self.assertIn("見渡し はタスク番号 id1 のタスクを結果報告しないまま", row["text"])
        self.assertIn("--note id1 --text", row["text"])   # --note は足しの文（--text か --brief）が無いと止まる
        # 依頼元の受信箱が分からない・会社が分からないときは知らせず、止まるのは通す
        for bad, company in (({**attrs, "boss-inbox": None}, "co"), (attrs, None)):
            tmp = scratch()
            for _ in range(deliver.STOP_LIMIT + 1):
                stops.stop_hook(io.StringIO(payload), io.StringIO(), lambda cwd: dict(bad), tmp, lambda: 0,
                                 company_of=lambda x: company)
        self.assertEqual(len(deliver.records(inbox)), 1)

    def test_plugin_hook_runs_orders_stop_and_is_quiet_outside_a_department(self):
        hooks = json.loads((DISPATCH.parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        (command,) = [h["command"] for g in hooks["Stop"] for h in g["hooks"] if not h.get("asyncRewake") and not h.get("async")]
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/dispatch/orders.py" stop', command)
        plain = scratch()
        p = subprocess.run([sys.executable, str(DISPATCH / "orders.py"), "stop"], input=json.dumps({"cwd": plain}),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_hook_does_nothing_outside_a_department(self):
        out = io.StringIO()
        self.assertEqual(stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"})), out,
                                          lambda cwd: {}, scratch(), lambda: None), 0)
        self.assertEqual(out.getvalue(), "")

    def test_waiting_for_background_work_is_not_sent_back(self):
        # ターンを終えて裏の処理（run_in_background の Bash。--land など）を待つ部署は、結果報告を差し戻さない（終われば会話が起きる）。
        # 待っている印を herdr に出すのは tiers の statusline の受け持ちで、このフックは herdr に書かない（herdr を渡す口も無い）
        attrs = {**self.ATTRS, "lifecycle": "persistent", "fresh": "true", "name": "割り振り"}

        def stop(n):
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"})), out, lambda cwd: dict(attrs), scratch(),
                             lambda: n)
            return out.getvalue()
        self.assertEqual(stop(1), "")
        self.assertEqual(json.loads(stop(0))["decision"], "block")   # 待ち終えた: 結果報告していなければ差し戻す

    def test_a_running_background_agent_lets_the_turn_end_and_a_finished_one_does_not(self):
        # 裏で立てたサブエージェント（Agent）は会話のプロセスの子に Bash を残さないので、ps では待っているのが見えず、差し戻された
        # （2026-10-17 の割り振り）。Stop フックの入力の background_tasks が在れば、その running の物で見る
        def stop(payload, shells=lambda: 0):
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w", **payload})), out,
                             lambda cwd: dict(self.ATTRS), scratch(), shells)
            return out.getvalue()
        agent = {"id": "a1", "type": "subagent", "status": "running", "agent_type": "convergence-loops:inspector"}
        self.assertEqual(stop({"background_tasks": [agent]}), "")
        self.assertEqual(json.loads(stop({"background_tasks": []}, shells=lambda: 1))["decision"], "block",
                         "一覧が在れば一覧で見る（空なら裏で動く物は無い）")
        self.assertEqual(json.loads(stop({"background_tasks": [{**agent, "status": "completed"}]}))["decision"], "block")
        self.assertEqual(stop({}, shells=lambda: 1), "", "一覧の無い版では裏の Bash を ps で数える")
        self.assertEqual(json.loads(stop({}, shells=lambda: None))["decision"], "block", "動いているのを確かめられなければ差し戻す")
        self.assertIn("you may end the turn", json.loads(stop({"background_tasks": []}))["reason"])

    def test_a_queued_notice_lets_the_turn_end_until_it_is_taken(self):
        # 裏の処理が最後の答えの最中に終わると、background_tasks からは消え、終わりの知らせは入力の待ち行列に残る（2.1.311 で再現。
        # タスク番号 f1d5c5 の部署はこの間に差し戻しを使い切り、止まった知らせを出された）。知らせが会話を再開させるので差し戻さない
        # （再開しなければ待ち受けが遅れて差し戻す。test_wake の Late）
        rows = lambda *ops: "".join(json.dumps({"type": "queue-operation", "operation": op}) + "\n" for op in ops)
        def stop(*ops, head='{"type": "user"}\n', running=(), shells=lambda: 0, attrs=None):
            path = os.path.join(scratch(), "t.jsonl")
            pathlib.Path(path).write_text(head + rows(*ops), encoding="utf-8")
            payload = {"session_id": "s1", "cwd": "/w", "transcript_path": path}
            if running is not None:
                payload["background_tasks"] = list(running)
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps(payload)), out, lambda cwd: dict(attrs or self.ATTRS), scratch(), shells)
            return out.getvalue()
        self.assertEqual(stop("enqueue"), "")
        self.assertEqual(stop("enqueue", "dequeue", "enqueue"), "")
        self.assertEqual(json.loads(stop("enqueue", "dequeue"))["decision"], "block", "渡った後は差し戻す")
        self.assertEqual(json.loads(stop("enqueue", "remove"))["decision"], "block", "ターンの途中に添えて渡った物も渡った")
        self.assertEqual(json.loads(stop("dequeue", "enqueue", "remove"))["decision"], "block", "読み始めより前の取り出しは数えない")
        self.assertEqual(json.loads(stop())["decision"], "block")
        self.assertEqual(stop("enqueue", running=[{"id": "b1", "status": "running"}]), "")
        self.assertEqual(stop("enqueue", running=None, shells=lambda: None), "", "裏の処理の数が分からなくても、待ち行列で見る")
        self.assertEqual(json.loads(stop(running=None, shells=lambda: None))["decision"], "block")
        self.assertEqual(stop("enqueue", attrs={**self.ATTRS, "delivered": self.ATTRS["ask"]}), "",
                         "結果報告の後に残る差し戻しも、知らせが渡るまで出さない")
        # 待ち行列の行でない行は、字に queue-operation を含んでも数えない（部署がこのコードを読むと、ツールの結果に出る）
        quoted = json.dumps({"type": "user", "operation": "enqueue", "text": "queue-operation"}) + "\n" + '{"type": "queue-ope'
        self.assertEqual(json.loads(stop(head=quoted + "\n"))["decision"], "block", "ほかの行と切れた行は数えない")

    @unittest.skipIf(os.name == "nt", "ps の無い Windows では数えない（None を返し、Stop フックは裏の処理の一覧で見る）")
    def test_background_shells_are_the_claude_childs_bash_tool_shells(self):
        # 会話のプロセス（claude）の子のうち、Bash のツールのシェル（シェルの写しを読み込む物）を数える。フック自身の祖先は数えない
        ps = "\n".join([
            "  1     0 /sbin/launchd",
            " 10  1 claude bg-spare --bg-spare /tmp/x.sock",
            " 11 10 caffeinate -i -t 300",
            " 12 10 /bin/bash -c source /h/.claude/shell-snapshots/snapshot-bash-1.sh && sleep 60",
            " 13 10 /bin/bash -c source /h/.claude/shell-snapshots/snapshot-bash-1.sh && bash run-python.sh orders.py stop",
            " 14 13 python3 orders.py stop",
            " 15 10 node mcp-server.js"])
        run = lambda argv, env=None: subprocess.CompletedProcess(argv, 0, ps, "")   # noqa: E731
        self.assertEqual(claudex_proc.background_shells(14, run), 1)
        self.assertIsNone(claudex_proc.background_shells(11 + 100, run), "claude の下でないなら分からない")


class AskerRoute(unittest.TestCase):
    """待ち受けの居ない依頼元へ結果報告の知らせを置く先（says.asker_route）。部署は「会社/名前」、役の無い作業場は場所の鍵、本社の役の
    無い会話と名前の無い部署には待ち受けが張られないので None（タスク番号 7714db）。"""

    def setUp(self):
        import types
        self.ports = types.SimpleNamespace(git=types.SimpleNamespace(common_dir=lambda p: "/r/.git",
                                                                     git_dir=lambda p: f"/r/.git/worktrees/{os.path.basename(p)}"))

    def company(self, *depts):
        return [{"name": "co", "root": "/r", "departments": list(depts)}]

    def test_routes(self):
        dept = {"path": "/w/dept", "attrs": {"role": "調べ役", "name": "調べ", "session": "s1"}}
        plain = {"path": "/w/pr", "attrs": {"opened": "pr"}}
        head = {"path": "/r", "attrs": {"session": "s0"}, "head_office": True}
        nameless = {"path": "/w/x", "attrs": {"role": "調べ役", "session": "s2"}}
        companies = self.company(dept, plain, head, nameless)
        got = says.asker_route("s1", None, companies, self.ports)
        self.assertEqual((got["to"], got["plain"], got["inbox"]), ("co/調べ", False, deliver.inbox_of("/r/.git")))
        got = says.asker_route("s9", {"cwd": "/w/pr"}, companies, self.ports)   # 会話の id で引けなければ、場所で引く
        self.assertEqual((got["to"], got["plain"]), (wakenames.place_address("/r/.git/worktrees/pr"), True))
        self.assertIsNone(says.asker_route("s0", None, companies, self.ports))   # 本社の役の無い会話
        self.assertIsNone(says.asker_route("s9", {"cwd": "/r"}, companies, self.ports))
        self.assertIsNone(says.asker_route("s2", None, companies, self.ports))   # 名前の無い部署
        self.assertIsNone(says.asker_route("s9", None, companies, self.ports))   # 見つからない
        got = says.asker_route("s9", {"cwd": "/w/pr/src"}, companies, self.ports)   # 作業場の中のフォルダで動く会話も引く
        self.assertEqual(got["to"], wakenames.place_address("/r/.git/worktrees/pr"))
        self.assertIsNone(says.asker_route("s9", {"cwd": "/w/prx"}, companies, self.ports))   # 名前の頭が同じだけの別のフォルダ

    def test_post_with_a_listener_on_the_route_does_not_restart(self):
        # 依頼元の名前（company.boss）と違う宛先に待ち受けが居れば、その待ち受けが渡し、会話を起動し直さない
        inbox = scratch()
        self.addCleanup(rmtree, inbox)
        dept = {"path": "/w/dept", "attrs": {"role": "調べ役", "name": "調べ", "session": "s1"}}
        route = {"company": {"name": "co", "root": "/r"}, "dept": dept, "to": "co/調べ", "inbox": inbox,
                 "place": "/r/.git/worktrees/dept", "plain": False}
        with mock.patch.object(wakemark, "listening", return_value={"names": ["co/調べ"]}), \
                mock.patch.object(unstick, "restart_quiet") as restart, mock.patch.object(convos, "revive") as revive, \
                mock.patch.object(convos, "start_reading"):
            self.ports.now = lambda: 100.0
            said = says.post_to_asker(route, "a1", "/x.md", "結果報告です", "P1", (), self.ports, {}, [])
        self.assertEqual(said, "待ち受けが渡す")
        restart.assert_not_called()
        revive.assert_not_called()
        (got,) = [r for r in deliver.records(inbox) if r.get("kind") == "deliver"]
        self.assertEqual(got["to"], "co/調べ")


class Flow(FlowWorld, unittest.TestCase):
    """--ask と --deliver を入口から。場の作り（setUp・main・shape など）は tests/worlds.py の FlowWorld に置き、ほかの試験のファイルも同じ所から継ぐ。"""

    def test_fallen_department_is_attached_again_and_the_ask_goes_through(self):
        self.fall()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        runs = [w for w in self.ports.term.writes if w[0] == "run"]
        self.assertEqual(runs, [("run", self.window, "claude-a1 attach d")])   # 会話の一覧の短い id で打つ（長い id は断られる）
        self.assertIn("部署の窓に会話が居なかったので", out)
        self.assertEqual(self.prompts(), [])   # タスクは窓に打たず順番待ちに積む。戻った会話の始まりの待ち受けが渡す（タスク番号 d70b23）
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.git_dir(self.place))), 1)

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見る口が当てにならないので見ず、画面の exited の行で見分ける"
                                      "（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_fallen_department_missing_from_the_list_is_attached_by_its_job_id(self):
        # /clear で会話の id が変わっても、裏の会話の短い id（company.job）は変わらない。一覧に見えないときは job で打つ
        # （会話の id の頭の字は /clear の後の id では短い id と合わない）
        provision.mark(self.place, self.src, {"session": "a5b0bc07-new", "job": "8c4a1102"}, self.g)
        self.ports.list_sessions = lambda cdir, include_done=False: []
        self.fall()
        self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertIn(("run", self.window, "claude-a1 attach 8c4a1102"), self.ports.term.writes)

    def test_fallen_department_without_its_talk_id_is_attached_by_the_talk_at_its_place(self):
        # 属性の会話の id が消えていても（前の版の --move が id を消した直後に止められた。2026-10-17 の割り振り・説明書）、会話の
        # 一覧の、部署の場所の裏の会話で戻し、属性を書き戻す
        self.g.unset_worktree_attr(self.place, "session")
        self.fall()
        self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs["job"]), ("s-dept", "d"))
        old = {"kind": "background", "sessionId": "s-old", "id": "o", "cwd": self.place, "name": "調べ", "state": "done", "startedAt": 9}
        talk = {"kind": "background", "sessionId": "s-now", "id": "n", "cwd": self.place, "name": "調べ", "state": "working", "startedAt": 1}
        here = {"attrs": {"name": "調べ"}, "path": self.place}
        self.assertEqual(convos.place_talk(here, {"a1": [old, talk]})[1]["id"], "n")   # 動いている物を先に
        self.assertEqual(convos.place_talk({**here, "attrs": {"name": "調べ", "account": "a2"}}, {"a1": [talk]}), None)
        self.assertIsNone(convos.place_talk({**here, "head_office": True}, {"a1": [talk]}))   # 本社は選ばない
        self.ports.list_sessions = lambda cdir, include_done=False: []   # 一覧にも無ければ、今までどおり立て直しを頼む
        pane, said = convos.revive({"attrs": {}, "path": self.place, "panes": []}, [], self.ports, {})
        self.assertIsNone(pane)
        self.assertIn("company.session", said)   # 戻せない訳は、無い属性の名前で言う

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見る口が当てにならないので見ず、画面の exited の行で見分ける"
                                      "（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_window_back_at_the_shell_counts_as_fallen_even_if_herdr_keeps_the_mark(self):
        # attach の画面が終わってシェルに戻っても、herdr はペインの会話の印を残す。前に居るのがシェルなら落ちたと見て戻す
        self.fall(keep_mark=True)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)

    def test_stopped_session_behind_a_stuck_attach_is_ended_and_attached_again(self):
        # Linux: 裏の処理が止まると、窓の attach は「Waking session …」のまま前に残る。会話の一覧が stopped と言えば落ちたと見て、
        # 残った attach を Ctrl-C で終わらせ、シェルに戻ってから短い id で打ち直す
        real_list = self.ports.list_sessions
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {**x, "state": "stopped"} if x.get("sessionId") == "s-dept" else x for x in real_list(cdir, include_done)]
        self.ports.term.front[self.window] = ["claude attach d"]
        self.fall(keep_mark=True)
        self.ports.term.talking.add(self.window)   # 止まった attach が前に居る（シェルでない）
        real_keys = self.ports.term.send_keys

        def keys(pane, *k):
            real_keys(pane, *k)
            if "ctrl+z" in k:
                self.ports.term.talking.discard(pane)
                self.ports.term.front.pop(pane, None)
                self.ports.list_sessions = real_list   # 打ち直すと会話が起きる
        self.ports.term.send_keys = keys
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        writes = [w for w in self.ports.term.writes if w[0] in ("send_keys", "run")]
        self.assertEqual(writes[:2], [("send_keys", self.window, "ctrl+z"), ("run", self.window, "claude-a1 attach d")])

    def test_department_whose_pane_was_closed_is_reopened_and_attached(self):
        # ペインを閉じると部署の作業場も閉じる（skills/dispatch/references/clean.md の「部署の会話を止める」の止め方）。作業場を開き直し、その新しいペインで
        # 短い id の attach を打って戻す（まっさらな環境での 8 回目の試しの 2）
        h = self.ports.term
        ws = next(p["workspace_id"] for p in h._panes if p["pane_id"] == self.window)
        h.close_workspace(ws)
        real_run = h.run

        def run(pane, command):
            real_run(pane, command)
            if " attach " in command:
                h.talking.add(pane)
                for p in h._panes:
                    if p["pane_id"] == pane:
                        p["agent"] = "claude"
        h.run = run
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        opened = [w for w in h.writes if w[0] == "open_worktree"]
        self.assertEqual(len(opened), 1)
        [attach] = [w for w in h.writes if w[0] == "run"]
        self.assertEqual(attach[2], "claude-a1 attach d")
        self.assertNotEqual(attach[1], self.window, "閉じたペインでなく、開き直した作業場の新しいペインに打つ")
        self.assertIn(("rename_pane", attach[1], "調べ"), h.writes)   # 開き直したペインにも --sync と同じ名前を付ける
        # 開き直した作業場は新しいので、寿命の印（company.lifecycle）も付け直す
        self.assertTrue([w for w in h.writes if w[0] == "report_workspace_metadata" and w[2].get("kind")], h.writes)

    def test_talks_are_the_records_of_the_folder(self):
        home = scratch()
        cwd = "/w/a.b"
        # Windows では abspath がドライブを付ける（D:\w\a.b → D--w-a-b）
        d = pathlib.Path(home, "projects", "-w-a-b" if os.name != "nt" else re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))
        d.mkdir(parents=True)
        self.assertEqual(claudex_talk.talks(home, cwd), [])
        for name, t in (("x.jsonl", 10), ("y.jsonl", 20), ("z.txt", 30)):
            (d / name).write_text("{}", encoding="utf-8")
            os.utime(d / name, (t, t))
        self.assertEqual(sorted(claudex_talk.talks(home, cwd)), [(10, "x.jsonl"), (20, "y.jsonl")])
        self.assertIsNone(claudex_talk.talks(home, "/w/none"), "置き場が無ければ None")

    def test_nudge_lines_differ_by_time(self):
        # 促しの 1 行は時刻で前の促しと字を分ける
        import convos
        self.assertNotEqual(convos.nudge_line("X", "desk", 1_000_000)[:20], convos.nudge_line("X", "desk", 1_000_007)[:20])

    def test_exited_line_on_the_screen_counts_as_fallen(self):
        # Windows では前のプロセスを見る口が当てにならないので、画面の「Session … has exited.」でも見分ける
        orders = __import__("orders")
        self.ports.term.screen = "Session d has exited.\nPS C:\\w> "
        dept = {"panes": [{"pane_id": self.window, "agent": "claude"}]}
        self.assertIsNone(convos.live_window(dept, self.ports))
        self.ports.term.screen = "> 作業中"
        self.assertEqual(convos.live_window(dept, self.ports), self.window)

    def test_tree_says_a_fallen_department_has_no_talk_in_its_window(self):
        # PC の再起動で窓がシェルだけになった結果報告済みの部署が「終わった … 窓 あり」と出続けた（2026-11-01、guided-resolver。タスク番号 29b389）
        # 「窓 あり」に添える字は tree.away_note が --nudge と同じ見分けで組む。ここでは --tree --json の talk_away と、その字が
        # --tree に出ることと、結果報告済みなら --nudge を勧めず、結果報告していなければタスク番号と --nudge <部署> を出すことを見る
        def tree():
            rc, out = self.main(self.src, "--tree", "--json")
            self.assertEqual(rc, 0, out)
            dept = next(d for d in json.loads(out)["companies"][0]["departments"] if not d["head_office"])
            rc, out = self.main(self.src, "--tree")
            self.assertEqual(rc, 0, out)
            return dept, out
        dept, out = tree()
        self.assertFalse(dept["talk_away"])
        self.assertNotIn(nodes_tree.away_note(dept), out)
        self.fall()
        dept, out = tree()
        self.assertTrue(dept["talk_away"])
        self.assertIn("窓 あり" + nodes_tree.away_note(dept), out)
        self.assertNotIn("--nudge", nodes_tree.away_note(dept))   # 受けたタスクは結果報告済みなので戻さなくてよい
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        dept, out = tree()
        self.assertIn("窓 あり" + nodes_tree.away_note(dept), out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", nodes_tree.away_note(dept))
        self.assertIn("--nudge 調べ", nodes_tree.away_note(dept))
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [], "--tree が窓に打った")
        dept = {**dept, "panes": []}
        self.assertFalse(convos.talk_away(dept, self.ports))                          # 窓の無い部署は「窓 なし」のまま
        self.assertFalse(convos.talk_away({**dept, "head_office": True, "panes": [{"pane_id": self.window}]}, self.ports))  # 本社

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見ない（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_tree_says_no_talk_even_if_herdr_keeps_the_mark(self):
        # 再起動の後の実際の形: herdr がペインの会話の印を残し、前に居るのはシェル
        self.fall(keep_mark=True)
        rc, out = self.main(self.src, "--tree")
        self.assertIn("窓 あり・会話が居ない", out)

    def test_nudge_with_an_empty_queue_revives_a_fallen_department_holding_an_ask(self):
        # 順番待ちが空でも、結果報告していないタスクを持つ部署の会話が落ちていれば戻して結果報告を促す（タスク番号 29b389）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])   # 試しは何も置かない
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "run"], [("run", self.window, "claude-a1 attach d")])
        self.assertEqual(self.prompts(), [])   # 戻した窓には打たない（タスク番号 9dccfe・d70b23）
        [said] = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertEqual((said["id"], said["to"]), ("20261016-000000-aaaaaa", wakenames.address("src", "調べ")))
        self.assertIn("タスク番号 20261016-000000-aaaaaa", said["text"])
        self.assertIn("--deliver", said["text"])
        # 初めての待ち受けも取りこぼさないように、知らせを置く前に読んだ所をログの終わりに書く
        self.assertTrue(os.path.exists(wakestate.pos_path(self.inbox, self.g.git_dir(self.place))))
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("20261016-000000-aaaaaa", "revived")])

    def test_nudge_that_cannot_revive_says_so_and_fails(self):
        # 戻せない（属性にも一覧にも会話の id が無い）なら、ログに failed を書いて終了の値 1
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        self.g.unset_worktree_attr(self.place, "session")
        self.ports.list_sessions = lambda cdir, include_done=False: []
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("窓に会話が居ないが、戻せなかった", out)
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("20261016-000000-aaaaaa", "failed")])
        # 促す 1 行はログに残る（会話が戻れば、その始まりの待ち受けが渡す）
        self.assertIn("促す 1 行はログに残り", out)
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY], ["20261016-000000-aaaaaa"])

    def test_nudge_does_not_revive_a_fallen_department_that_delivered(self):
        # 結果報告し終えた部署は戻さない（する事が無く、次の --ask が戻してから頼む）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "delivered": "20261016-000000-aaaaaa"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("src/調べ", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])   # 促す 1 行も置かない

    def test_tree_and_nudge_agree_on_a_fallen_department_whose_ask_waits_for_an_answer(self):
        # 回答待ち（--wait）のタスクを持つ部署の窓に会話が居ない。--tree は「--nudge で戻して結果報告を促す」と出し、--nudge は順番待ちが
        # 在ると「止まっていない」で何もしなかった（2026-11-03、my_notes の業務改革。タスク番号 481ed4）。どちらも同じ見分けで言い、する
        held = "20261016-000000-aaaaaa"
        provision.mark(self.place, self.src, {"ask": held, "boss": "desk", "waiting": held, "waiting-why": "11-07 まで測らない"}, self.g)
        self.fall()
        def tree():
            rc, out = self.main(self.src, "--tree", "--json")
            self.assertEqual(rc, 0, out)
            dept = next(d for d in json.loads(out)["companies"][0]["departments"] if not d["head_office"])
            rc, out = self.main(self.src, "--tree")
            self.assertEqual(rc, 0, out)
            self.assertTrue(dept["talk_away"])
            self.assertIn(nodes_tree.away_note(dept), out)   # 「窓 あり」に添える字は --nudge と同じ見分け（tree.away_note）
            return dept, out
        # 順番待ちが空: 回答待ちのタスクは急かさない。--tree は --nudge を勧めず、--nudge は戻さずログに何も置かない
        dept, out = tree()
        self.assertFalse(dept.get("wait_blocks"))
        self.assertIn(f"タスク番号 {held}", nodes_tree.away_note(dept))
        self.assertNotIn("--nudge", nodes_tree.away_note(dept))
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("11-07 まで測らない", out)   # 回答待ちの訳（--wait に渡した文）が届く
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])
        # 順番待ちが在る: --tree は止まっていると出して --nudge を勧め、--nudge は戻す（戻った会話の待ち受けが保留にして渡す）。結果報告は促さない
        place_dir = self.g.git_dir(self.place)
        wakequeue.enqueue(self.inbox, place_dir, {"id": "q1", "line": "タスクです（タスク番号 q1）", "marks": {"ask": "q1", "boss": "desk"}})
        dept, out = tree()
        self.assertTrue(dept["wait_blocks"])
        self.assertIn(nodes_tree.WAIT_BLOCKS.format(*dept["wait_blocks"]), out)
        self.assertIn(held, nodes_tree.WAIT_BLOCKS.format(*dept["wait_blocks"]))
        self.assertIn("--nudge 調べ", nodes_tree.away_note(dept))
        rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn(held, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "run"], [("run", self.window, "claude-a1 attach d")])
        self.assertEqual(self.prompts(), [])   # 結果報告を促す 1 行は打たない
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("q1", "revived")])

    def test_a_fallen_department_with_a_queue_and_an_ask_not_waiting_is_nudged_to_deliver(self):
        # 回答待ちでないタスクを持つ部署は、順番待ちが在っても、--tree の言うとおり戻して結果報告を促す
        held = "20261016-000000-aaaaaa"
        provision.mark(self.place, self.src, {"ask": held, "boss": "desk"}, self.g)
        wakequeue.enqueue(self.inbox, self.g.git_dir(self.place), {"id": "q1", "line": "タスクです（タスク番号 q1）", "marks": {"ask": "q1"}})
        self.fall()
        rc, out = self.main(self.src, "--tree")
        self.assertIn("--nudge 調べ で戻して結果報告を促す", out)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"タスク番号 {held} の結果報告を促す 1 行をログに置いた", out)
        self.assertEqual(self.prompts(), [])

    def test_fallen_department_with_a_pending_ask_is_nudged_to_deliver(self):
        # 落ちる前のタスクを結果報告していない部署: 新しいタスクは順番待ちに積み、結果報告を促す 1 行をログに置いてから戻す（待っても来ない、で
        # 止めない）。どちらも窓には打たず、戻った会話の始まりの待ち受けが渡す（タスク番号 9dccfe・d70b23）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa の結果報告を促す 1 行をログに置いた", out)
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)
        self.assertEqual(self.prompts(), [])
        [said] = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertIn("タスク番号 20261016-000000-aaaaaa", said["text"])
        self.assertIn("--deliver", said["text"])
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.git_dir(self.place))), 1)

    def test_ask_to_a_fallen_department_that_cannot_be_revived_queues_and_records_why(self):
        # 戻せない（属性にも一覧にも会話の id が無い）部署へもタスクは積む（届いている）。戻せなかった訳はログのタスクの行と出力に残す
        self.fall()
        self.g.unset_worktree_attr(self.place, "session")
        self.ports.list_sessions = lambda cdir, include_done=False: []
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.git_dir(self.place))), 1)
        [row] = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        self.assertEqual(row["status"], "queued")
        self.assertIn("部署の会話を戻せなかった", row["detail"])
        self.assertIn("部署の会話を戻せなかった", out)

    def test_nudge_notice_without_a_department_name_is_not_logged(self):
        # 部署の名前（company.name）が無ければ待ち受けの宛先が作れないので、促しの 1 行を「会社/None」宛てに置かない
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        dept = {"path": self.place, "attrs": self.g.worktree_attrs(self.place)}
        said = convos.nudge_notice(dept, None, self.inbox, self.ports)
        self.assertIn("部署の名前（company.name）が無い", said[0])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY], [])

    def test_ask_queues_the_ask_without_typing_into_the_department_window(self):
        # 立っている部署の窓（herdr のペイン）には、部署がどの状態でも打たず、順番待ちに積む。部署の待ち受けが裏で渡し、渡すときに
        # 依頼元の属性を書く（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・d70b23）。
        # 状態の表: 待っている部署（idle）・タスクごとに空にする役（fresh）のターンの途中（busy。待ち受けが止まっている。ターンの
        # 終わりの待ち受けが空にしてから渡す）・確かめの画面（許可など）で人の答えを待つ部署（waiting。打った字と Enter を確かめの
        # 画面が受ける。fresh でない役）。待ち受けの跡の有無は効かない。状態ごとに場を作り直す（前の状態の属性を持ち越さない）
        def rows(**dept):
            return lambda cdir, include_done=False: [
                {"sessionId": "s-desk", "name": "desk", "cwd": self.src, "kind": "interactive", "status": "idle"},
                {"id": "s", "sessionId": "s-dept", "name": "調べ", "cwd": self.place, "kind": "background", **dept}]

        def fresh_mid_turn():
            self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\n')
            provision.mark(self.place, self.src, {"lifecycle": "persistent", "name": "調べ", "ask": "20261016-000000-aaaaaa",
                                                  "delivered": "20261016-000000-aaaaaa"}, self.g)
            self.ports.list_sessions = rows(state="working", status="busy")

        def waiting_on_permission():
            self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n')
            self.ports.list_sessions = rows(state="blocked", status="waiting", waitingFor="permission prompt")

        for state, arrange, text in (("idle", None, "これを調べて"), ("fresh_busy", fresh_mid_turn, "次"),
                                     ("waiting_permission", waiting_on_permission, "調べて")):
            with self.subTest(state=state):
                if arrange:
                    self.setUp()
                    arrange()
                rc, out = self.main(self.src, "--ask", "調べ", "--text", text)
                self.assertEqual(rc, 0, out)
                if state == "idle":
                    self.assertEqual(self.prompts(), [])
                else:   # 窓口（desk）のペインへの書き込みは見ない（元の 2 本と同じ）
                    self.assertEqual([w for w in self.prompts() if w[1] != self.desk], [])
                self.assertEqual(len(wakequeue.queued(self.inbox, self.g.git_dir(self.place))), 1)
                (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
                self.assertEqual((rec["status"], rec["to"]["name"]), ("queued", "調べ"))
                if state != "idle":
                    continue
                self.assertNotIn("ask", self.g.worktree_attrs(self.place))   # 受けるのは渡したとき
                item = self.take_queued()
                self.assertIn("タスクです（タスク番号 ", item["line"])
                self.assertIn("desk から）: これを調べて 終わったら、要約を 結論・決め手・未解決の質問・ブランチ の項目で", item["line"])
                attrs = self.g.worktree_attrs(self.place)
                self.assertEqual({k: attrs.get(k) for k in ("boss", "boss-account", "boss-session", "boss-pane")},
                                 {"boss": "desk", "boss-account": "a1", "boss-session": "s-desk", "boss-pane": self.desk})
                self.assertEqual(os.path.realpath(attrs["boss-inbox"]), os.path.realpath(self.inbox))
                self.assertEqual(rec["id"], attrs["ask"])
                self.assertEqual(pathlib.Path(rec["file"]).read_text(encoding="utf-8"), "これを調べて\n")
                # 受信箱は commit されない（共通の .git の中。作業ツリーには何も書かない）
                self.assertTrue(os.path.realpath(self.inbox).startswith(
                    os.path.realpath(self.g.common_dir(self.src)) + os.sep))
                self.assertEqual(sorted(p.name for p in pathlib.Path(self.src).iterdir()), [".git", ".gitignore", "frontend"])

    def test_ask_names_the_asker_from_the_current_process_of_a_resumed_session(self):
        # 窓口を一時停止したまま --resume で開き直し、/rename した。一覧には古い処理（desk）と今の処理（窓口）が並ぶ
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"pid": 10**9, "startedAt": 100, **listed(cdir)[0]},   # 試験を走らせる処理の親に当たらない pid
            {"pid": 10**9 + 1, "startedAt": 200, **listed(cdir)[0], "name": "窓口"}, *listed(cdir)[1:]]
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x")
        self.assertEqual(rc, 0, out)
        item = self.take_queued()
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "窓口")
        self.assertIn("窓口 から）", item["line"])

    def test_ask_takes_the_askers_name_and_account_from_the_flags(self):
        self.ask_taken("調べ", "--text", "x", "--from-name", "窓口", "--from-account", "a2")
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs.get("boss"), attrs.get("boss-account")), ("窓口", "a2"))

    def test_ask_from_a_named_place_names_the_asker_by_the_place_not_the_talk(self):
        # 窓口の待ち受けは場所の名前（company.name）で受ける。会話の一覧の名前（desk）は替わりうるので、依頼元には場所の名前を書く
        # （段取りが会話の名前 my-notes-d7 で依頼し、結果報告が待ち受けに届かなかった。my_notes のタスク 20261017-032608-18b5f5）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-desk"}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x")
        self.assertEqual(rc, 0, out)
        item = self.take_queued()
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "段取り")
        self.assertIn("段取り から）", item["line"])

    def test_ask_from_the_desk_right_after_clear_names_the_asker_by_the_place(self):
        # 窓口が /clear で会話を空にした直後は、会話の id が company.session と合わない。--desk が書いた処理（company.pid）の中から
        # 頼んだなら、場所の名前を書く（会話の一覧の名前 my-notes-d7 で依頼元を書き続けた。my_notes のタスク 20261017-054115-5bc0b0）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-before-clear", "pid": "4242"}, self.g)
        self.ports.same_process = lambda pid: pid == "4242"
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "段取り")

    def test_ask_typed_in_another_clone_returns_to_the_askers_own_inbox(self):
        # 窓口が別の会社の clone でコマンドを打っても、結果報告の受信箱は窓口の居る場所の会社の物（段取りが claude-plugins の clone で打ち、
        # 返り先が claude-plugins の受信箱になった。my_notes のタスク 20261017-054115-5bc0b0）
        other = str(pathlib.Path(self.root) / "other")
        self.other_clone(other)
        self.ask_taken("調べ", "--text", "x", cwd=other)
        self.assertEqual(os.path.realpath(self.g.worktree_attrs(self.place).get("boss-inbox")), os.path.realpath(self.inbox))
        # タスクの行も依頼元の受信箱に書く（--done・Stop フック・待ち受けは自分の受信箱だけを読み、回答待ちのタスクを見落とした）
        ask_id = self.g.worktree_attrs(self.place).get("ask")
        self.assertIn(ask_id, [r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "ask"])

    def test_ask_from_another_talk_in_the_head_office_keeps_the_talks_name(self):
        # 本社にはほかの会話も居る。--desk が書いた会話（company.session）でなければ、窓口の名前を名乗らない
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-other"}, self.g)
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "desk")

    def test_the_command_handed_to_the_department_is_quoted_with_forward_slashes(self):
        self.assertNotIn("\\", roster.RUN)
        self.assertTrue(roster.RUN.endswith("/dispatch.py") or roster.RUN.endswith("/dispatch.py'"))

    def test_a_second_ask_waits_in_the_queue_until_the_first_is_delivered(self):
        self.ask_taken("調べ", "--text", "一つ目")
        held = self.g.worktree_attrs(self.place)["ask"]
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "二つ目")
        self.assertEqual(rc, 0, out)
        self.assertIn("順番待ちに積んだ（1 件目", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["ask"], held)   # 前の依頼元の属性を上書きしない
        self.assertEqual(self.prompts(), [])

    def test_the_askers_window_is_where_the_asking_talk_is_not_the_inherited_env(self):
        # 裏の会話（claude --bg）は控えの処理の HERDR_PANE_ID を継ぎ、別のペインを指すことがある（2026-10-17 に見た）
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk", "HERDR_PANE_ID": self.window}
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss-pane"), self.desk)

    def test_a_new_ask_does_not_keep_the_previous_askers_values(self):
        provision.mark(self.place, self.src, {"boss": "前の窓口", "boss-account": "zz", "boss-session": "s-old",
                                              "boss-pane": "P-old"}, self.g)
        self.ports.env = {}   # Claude Code の外から頼んだ（頼む会話が分からない）
        self.ask_taken("調べ", "--text", "x")
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual({k: attrs.get(k) for k in ("boss", "boss-account", "boss-session", "boss-pane")},
                         {"boss": None, "boss-account": None, "boss-session": None, "boss-pane": None})

    def test_ask_dry_run_writes_nothing(self):
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("窓には打たない", out)
        self.assertIn("会話に渡す 1 行: タスクです", out)
        self.assertEqual(self.prompts(), [])
        self.assertNotIn("ask", self.g.worktree_attrs(self.place))
        self.assertFalse(os.path.exists(self.inbox))

    def test_ask_to_a_duty_raised_only_when_asked_starts_its_department_with_a_branch_of_its_own(self):
        # until-idle の受け持ち（lifetime = "until-idle"）: --task・--branch を渡さなくても、受け持ちの名前の部署を立てる（813bb8）
        self.shape('[[roles]]\nname = "担当"\nlifetime = "always"\n[[skills]]\nname = "見渡し"\nrole = "担当"\nlifetime = "until-idle"\n')
        seen = {}

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.update(name=ns.task, branch=ns.branch, role=ns.role)
            return 1
        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a = self.ask_args(ask="見渡し", text="見て")
                orders.ask(a, self.ports, self.src, task)
        self.assertEqual((seen["name"], seen["role"]), ("見渡し", "担当"), buf.getvalue())
        self.assertRegex(seen["branch"], r"^work/ask-[0-9a-f]{6}$")
        self.assertIn("until-idle の受け持ち", buf.getvalue())
        companies = [{"name": "co", "root": self.src, "departments": [],
                      "skills": [{"name": "見渡し", "role": "担当", "lifetime": "until-idle"}]}]
        self.assertEqual(deliver_target.find_target(companies, self.src, "co/見渡し")["asked"], "見渡し")
        companies[0]["departments"] = [dept_row(name="見渡し", role="担当", path="/r/w")]   # 立っている間は、その部署に届ける
        self.assertEqual(deliver_target.find_target(companies, self.src, "co/見渡し")["department"]["path"], "/r/w")

    def test_ask_to_a_duty_raised_only_when_asked_moves_off_a_branch_name_that_clashes_with_one_in_the_repo(self):
        # ブランチ work が在ると work/ask-… を作れない（git が ref の名前のぶつかりで断る）ので、既定の名前を次の候補にする（my_notes のタスク e77306）
        self.shape('[[roles]]\nname = "担当"\nlifetime = "always"\n[[skills]]\nname = "見渡し"\nrole = "担当"\nlifetime = "until-idle"\n')
        self.g.local["work"] = self.g.local["main"]
        seen = {}

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.update(branch=ns.branch)
            return 1
        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a = self.ask_args(ask="見渡し", text="見て")
                orders.ask(a, self.ports, self.src, task)
        self.assertRegex(seen["branch"], r"^work-ask-[0-9a-f]{6}$", buf.getvalue())
        self.assertIn("在るブランチ work とぶつかる", buf.getvalue())

    def test_ask_to_a_duty_taken_per_ask_starts_a_department_of_its_own_for_each_ask(self):
        # lifetime = "per-ask"（タスクごとの部署）: 受け持ちの名前の部署が立っていても積まず、タスクごとに「<受け持ち>：<タスク番号の終わり 6 字>」を立てる
        self.shape('[[roles]]\nname = "担当"\nlifetime = "always"\n'
                   '[[skills]]\nname = "見渡し"\nrole = "担当"\nlifetime = "per-ask"\n')
        seen = []

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.append((ns.task, ns.branch, ns.role))
            return 1
        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                for _ in range(2):
                    a = self.ask_args(ask="見渡し", text="見て")
                    orders.ask(a, self.ports, self.src, task)
        self.assertEqual(len(seen), 2, buf.getvalue())
        for name, branch, role_name in seen:
            self.assertRegex(name, r"^見渡し：[0-9a-f]{6}$")
            self.assertEqual((branch, role_name), (f"work/ask-{name[-6:]}", "担当"))
        self.assertNotEqual(seen[0][0], seen[1][0])
        self.assertIn("タスクごとに別の部署で受ける", buf.getvalue())
        duty = {"name": "見渡し", "role": "担当", "lifetime": "per-ask"}
        companies = [{"name": "co", "root": self.src, "skills": [duty],
                      "departments": [dept_row(name="見渡し：abc123", role="担当", path="/r/a")]}]
        got = deliver_target.find_target(companies, self.src, "co/見渡し")   # タスクごとの部署が立っていても、次のタスクは別の部署
        self.assertEqual((got["department"], got["asked"], got["per_ask"]), (None, "見渡し", True))
        self.assertEqual(asknew.asked_name(got, "20261026-092520-d14822"), "見渡し：d14822")
        companies[0]["departments"].append(dept_row(name="見渡し", role="担当", path="/r/w"))   # 受け持ちの名前の部署（移す前の always）へは届く
        self.assertEqual(deliver_target.find_target(companies, self.src, "co/見渡し")["department"]["path"], "/r/w")
        # タスク（ask）は、受け持ちと同じ素の名前で立った always でない部署（前の周期の起動の誤り。タスク番号 36ea2a）に積まず、タスクごとの部署を立てる。
        # always の部署へは今までどおり届き、名前で畳む（ask でない）ときはその部署に当たる
        got = deliver_target.find_target(companies, self.src, "co/見渡し", ask=True)
        self.assertEqual((got["department"], got["asked"], got["per_ask"], got["role"]), (None, "見渡し", True, "担当"))
        got = deliver_target.find_target(companies, self.src, "見渡し", "見渡し：24ace8", ask=True)   # --take … --task 見渡し：24ace8 の形
        self.assertEqual((got["department"], got["role"]), (None, "担当"))
        companies[0]["departments"][-1]["attrs"].update(name="見渡しの残り", **{"former-names": '["見渡し"]'})   # --reorg で替えても前の名前で当たらない
        self.assertEqual(deliver_target.find_target(companies, self.src, "co/見渡し")["department"]["path"], "/r/w")
        self.assertIsNone(deliver_target.find_target(companies, self.src, "co/見渡し", ask=True)["department"])
        companies[0]["departments"][-1]["attrs"].update(name="見渡し", lifecycle=gitx.PERSISTENT)
        self.assertEqual(deliver_target.find_target(companies, self.src, "co/見渡し", ask=True)["department"]["path"], "/r/w")

    def test_an_ask_to_a_per_ask_duty_skips_a_stray_department_of_the_bare_name(self):
        # 前の版の周期の起動は、per-ask の受け持ち「調べ」の部署を素の名前「調べ」（always でない）で立て、後のタスクがみなその順番待ちに
        # 積まれた（タスク番号 36ea2a）。今はタスクごとの部署を立て、積まれていたタスクも --take … --ask でタスクごとの部署へ回せる
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\nlifetime = "until-idle"\n')
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "前に積まれたタスク")   # until-idle の間は、立っている部署に積む
        self.assertEqual(rc, 0, out)
        [held] = wakequeue.queued(self.inbox, self.g.git_dir(self.place))
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\nlifetime = "per-ask"\n')
        seen = []

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.append((ns.task, ns.branch, ns.role))
            return 1
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()) as buf:
            orders.ask(self.ask_args(ask="調べ", text="新しいタスク"), self.ports, self.src, task)
            queuecmds.take(self.ask_args(task=f"調べ：{held['id'][-6:]}", branch=f"work/ask-{held['id'][-6:]}", ask="src/調べ",
                                      take=held["id"]),
                        self.ports, self.src, task)
        self.assertEqual(len(seen), 2, buf.getvalue())
        self.assertRegex(seen[0][0], r"^調べ：[0-9a-f]{6}$")
        self.assertEqual(seen[1], (f"調べ：{held['id'][-6:]}", f"work/ask-{held['id'][-6:]}", "調べ役"))
        # 素の名前の部署には積まず、どちらも新しく立てる部署へ頼む（偽の立て方が 1 を返すので、回し直したタスクは元の順番待ちに戻る）
        self.assertIn(f"タスク {held['id']} → src/調べ：{held['id'][-6:]}（新しく立てた部署）", buf.getvalue())
        self.assertNotIn("順番待ちに積", buf.getvalue())

    def test_retire_spreads_the_queue_of_a_stray_department_into_departments_of_their_own(self):
        # 素の名前の部署「調べ」に積まれたタスクは、--retire が 1 件ずつ受け持ちへ頼み直し、タスクごとの部署に分かれる（タスク番号 36ea2a の
        # 足し。my_notes の『調べもの』に 7 件が積まれ、1 本ずつしか流れず、--retire も順番待ちを理由に断った）
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\nlifetime = "until-idle"\n')
        for text in ("一つ目", "二つ目"):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", text)
            self.assertEqual(rc, 0, out)
        held = wakequeue.queued(self.inbox, self.g.git_dir(self.place))
        self.assertEqual(len(held), 2)
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\nlifetime = "per-ask"\n')
        seen = []

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.append((ns.task, ns.branch, ns.role))
            path = str(pathlib.Path(self.root) / ns.branch.replace("/", "-"))
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**extra_attrs, "role": ns.role, "session": f"s-{len(seen)}"}, self.g)
            return 0
        companies = roster.survey(self.cfg, self.ports)[4]
        company = next(c for c in companies if c["name"] == "src")
        dept = next(d for d in company["departments"] if os.path.realpath(d["path"]) == os.path.realpath(self.place))
        self.assertEqual(deliver_target.stray_duty(company, dept), "調べ")
        a = self.ask_args(retire="調べ")
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()) as buf:
            moved = retire.spread(a, self.ports, company, "調べ", held, task)
        self.assertEqual(moved, 2, buf.getvalue())
        self.assertEqual(seen, [(f"調べ：{h['id'][-6:]}", f"work/ask-{h['id'][-6:]}", "調べ役") for h in held])
        self.assertEqual(wakequeue.queued(self.inbox, self.g.git_dir(self.place)), [])   # 順番待ちは空になり、--retire が畳める
        self.assertIn("順番待ちの 2 件をタスクごとの部署へ回す", buf.getvalue())
        # always の部署・タスクごとの名前の部署は、素の名前の部署と見ない
        self.assertIsNone(deliver_target.stray_duty(company, {"attrs": {"name": "調べ", "lifecycle": gitx.PERSISTENT}}))
        self.assertIsNone(deliver_target.stray_duty(company, {"attrs": {"name": f"調べ：{held[0]['id'][-6:]}"}}))
        self.assertEqual(deliver_target.stray_duty(company, {"attrs": {"name": "改名", "former-names": '["調べ"]'}}), "調べ")

    def test_ask_to_a_role_without_a_resident_department_starts_one_through_the_task_path(self):
        seen = {}

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.update(name=ns.task, branch=ns.branch, role=ns.role, brief=ns.brief, attrs=extra_attrs, tail=tail,
                        source=repo.source, refreshed=refreshed)
            path = str(pathlib.Path(self.root) / "new")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**extra_attrs, "role": ns.role, "session": "s-new"}, self.g)
            return 0

        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a = self.ask_args(ask="出荷役", task="出荷", branch="ship/1")
                brief = pathlib.Path(self.root).parent / "b.md"
                brief.write_text('+++\ntitle = "出荷する"\n+++\n長いタスク\n二行目', encoding="utf-8")
                a.brief = str(brief)
                rc = orders.ask(a, self.ports, self.src, task)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual((seen["name"], seen["branch"], seen["role"]), ("出荷", "ship/1", "出荷役"))
        self.assertEqual(os.path.realpath(seen["source"]), os.path.realpath(self.src))
        self.assertEqual(pathlib.Path(seen["brief"]).read_text(encoding="utf-8"), '+++\ntitle = "出荷する"\n+++\n長いタスク\n二行目\n')
        self.assertIn("--deliver <要約のファイル>", seen["tail"])
        self.assertTrue(seen["refreshed"])
        self.assertEqual(seen["attrs"]["boss"], "desk")
        self.assertEqual(deliver.records(self.inbox)[0]["status"], "sent")
        self.assertIsNone(deliver.records(self.inbox)[0]["detail"])   # 会話の id を書けた
        self.assertEqual(deliver.records(self.inbox)[0]["title"], "出荷する")   # 題はログの行のフィールドに残す（--todo は文から拾わない）

    def test_ask_that_started_a_department_without_its_talk_id_is_still_delivered(self):
        # 会話を起動して窓につないだが、会話の id を書く git が設定の鍵の取り合いで断られた（my_notes のタスク 8fc454）。タスクは届いているので
        # sent と書き、--forward で受けたタスクを閉じる。書けなかった訳は detail に残す
        said = "会話の id を属性に書けなかった（could not lock config file）。--clean がこの部署を片付けない"

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            path = str(pathlib.Path(self.root) / "new")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**extra_attrs, "role": ns.role}, self.g)
            print(said)
            return 0

        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "ask": "a-held"}, self.g)
        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a = self.ask_args(ask="出荷役", text="x", task="出荷", branch="ship/1", forward=True)
                rc = orders.ask(a, self.ports, self.src, task)
        self.assertEqual(rc, 0, buf.getvalue())
        sent = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual(sent[-1]["status"], "sent")
        self.assertIn(said, sent[-1]["detail"])
        self.assertIn("a-held", [r["id"] for r in deliver.records(self.inbox) if r["kind"] == "forwarded"])

    def test_ask_whose_department_did_not_start_is_not_delivered_even_with_its_ask_attr(self):
        # 部署の属性にタスクを書いたが、会話を起動できなかった（立てる道が 0 以外を返した）。会話の id も無いので届いていない
        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            path = str(pathlib.Path(self.root) / "new")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**extra_attrs, "role": ns.role}, self.g)
            print("部署 出荷  ship/1  p1  launch_failed")
            return 1

        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()):
            a = self.ask_args(ask="出荷役", text="x", task="出荷", branch="ship/1")
            rc = orders.ask(a, self.ports, self.src, task)
        self.assertEqual(rc, 1)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r["kind"] == "ask"], ["failed"])

    def test_ask_that_starts_a_department_reads_the_items_from_the_fetched_shape(self):
        seen = {}

        def task(cfg, repo, ns, ports, extra_attrs=None, tail=None, refreshed=False):
            seen.update(tail=tail)
            return 1

        sha = self.g.push_origin("main", {".claude/company.toml": '[[roles]]\nname = "出荷役"\ndeliver = ["結論", "差分"]\n'}, "shape")
        a = self.ask_args(ask="出荷役", text="x", task="出荷", branch="ship/1")
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()):
            orders.ask(a, self.ports, self.src, task)
        self.assertEqual(self.g.rev(self.src, "origin/main"), sha)
        self.assertIn("結論・差分", seen["tail"])

    def test_ask_to_a_missing_role_needs_a_name_and_a_branch(self):
        rc, out = self.main(self.src, "--ask", "出荷役", "--text", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("--task <名前>、ブランチを --branch <ブランチ>", out)

    def test_text_needs_ask_and_ask_needs_one_body(self):
        self.assertEqual(self.main(self.src, "--text", "x")[0], 2)
        self.assertEqual(self.main(self.src, "--ask", "調べ")[0], 2)

    def test_deliver_sends_the_summary_to_the_asker_and_marks_it_delivered(self):
        # 依頼元（窓口の席の会話）に待ち受けが居なくても窓には打たず、依頼元の宛先へログの知らせを置く。窓口は手前の会話なので、
        # 次のターンの終わりに張られる待ち受けが渡す（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 7714db）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "session": "s-desk"}, self.g)
        summary = self.ask_then_summary(GOOD)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}   # 打つのは部署の会話
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "desk"))
        self.assertIn("結果報告です（タスク番号 ", n["text"])
        self.assertIn("調べ・ブランチ dept/a から）: 【結論】直した。 / 試験は緑。 【決め手】", n["text"])
        self.assertIn("【ブランチ】dept/a", n["text"])   # ブランチは機械が足す
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])
        recs = [r for r in deliver.records(self.inbox) if r["kind"] in ("ask", "deliver") and "status" in r]
        self.assertEqual([r["kind"] for r in recs], ["ask", "deliver"])
        self.assertEqual(recs[1]["status"], "sent")
        self.assertIn("次のターンの終わり", recs[1]["detail"])
        self.assertIn("## 結論\n直した。", pathlib.Path(recs[1]["file"]).read_text(encoding="utf-8"))
        # 結果報告の後は Stop フックが差し戻さない
        self.assertIsNone(deliver.stop_verdict({"session_id": "s-dept"}, attrs, 0, "/d.py"))

    def test_a_brief_or_summary_not_in_utf8_stops_with_a_reason(self):
        # Shift_JIS などで書いたファイルは、traceback でなく訳を出して止める
        sjis = pathlib.Path(self.root).parent / "sjis.md"
        sjis.write_bytes("タスク".encode("shift_jis"))
        rc, out = self.main(self.src, "--ask", "調べ", "--brief", str(sjis))
        self.assertEqual(rc, 2, out)
        self.assertIn("止めた: タスクのファイルを読めない", out)
        self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", str(sjis))
        self.assertEqual(rc, 2, out)
        self.assertIn("止めた: 要約のファイルを読めない", out)

    def test_a_second_deliver_to_the_delivered_ask_stops_until_again(self):
        # 結果報告したタスクへ、--again も --for も無い 2 通目は送らない。前は、ほかのタスクの要約が完了したタスクの結果報告として届いた（タスク番号 b54685）
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        ask = self.g.worktree_attrs(self.place)["ask"]
        (first,) = [r["file"] for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.ports.term.writes.clear()
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"今のタスク（タスク番号 {ask}）はもう結果報告した", out)
        self.assertIn(f"- 送った要約: {first}", out)
        self.assertIn(f"- タスクの本文: {os.path.join(self.inbox, ask + '-ask.md')}", out)
        self.assertEqual(len(self.deliver_notices()), 1)
        rc, out = self.main(self.place, "--deliver", summary, "--again")   # 同じタスクの続き
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.deliver_notices()), 2)
        rc, out = self.main(self.place, "--again")
        self.assertEqual(rc, 2, out)
        self.assertIn("--again は --deliver と一緒にだけ使う", out)
        rc, out = self.main(self.place, "--deliver", summary, "--again", "--for", ask)
        self.assertEqual(rc, 2, out)
        self.assertIn("--again と --for は一緒に使わない", out)

    def test_place_bound_commands_read_the_callers_own_department_from_another_place(self):
        # 部署の会話がシェルで本社へ移って打っても、本社の部署（段取り）の属性でなく、打った会話の部署のタスクを読む。前は本社の
        # 段取りが回して閉じたタスクを読んで止まり、渡された問いを返せなかった（2026-10-20、my_notes の社長室。タスク番号 7d7f41）
        summary = self.ask_then_summary(GOOD)
        ask = self.g.worktree_attrs(self.place)["ask"]
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "ask": "x-1", "delivered": "x-1"},
                       self.g)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        rc, out = self.main(self.src, "--wait", "持ち主の答え")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"この会話の部署（調べ）の場所 {self.place} で読む", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["waiting"], ask)
        self.assertNotIn("waiting", self.g.worktree_attrs(self.src))
        rc, out = self.main(self.src, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], ask)
        self.assertEqual(self.g.worktree_attrs(self.src)["delivered"], "x-1")
        self.assertEqual([r["ask"] for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r], [ask])
        self.assertEqual(self.main(self.src, "--rest")[0], 0)
        self.assertEqual((self.g.worktree_attrs(self.place)[wakenames.REST], self.g.worktree_attrs(self.src).get(wakenames.REST)), ("s-dept", None))
        # 打った会話の部署の候補が 2 つ在れば決めず、打った場所のまま読む
        twin = str(pathlib.Path(self.root) / "twin")
        self.g.add_worktree(twin, "dept/b", "origin/main")
        provision.mark(twin, self.src, {"role": "調べ役", "name": "調べ2", "session": "s-dept"}, self.g)
        rc, out = self.main(self.src, "--wait", "持ち主の答え")
        self.assertEqual(rc, 2, out)
        self.assertNotIn("注記: 打った場所", out)
        # どの部署の会話でもない会話は、打った場所のまま読む
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-none"}
        rc, out = self.main(self.src, "--wait", "持ち主の答え")
        self.assertEqual(rc, 2, out)
        self.assertNotIn("注記: 打った場所", out)

    def test_deliver_brings_the_main_clone_up_to_a_push_that_skipped_land(self):
        # 部署が --land を通さずに手で push した成果も、結果報告の後に代表の clone のメインブランチへ届く（2026-10-17 の my_notes。部署が
        # git push origin HEAD:master で入れ、代表の clone の master が黙って遅れた。タスク番号 d3f166）
        summary = self.ask_then_summary(GOOD)
        before = self.g.rev(self.src, "refs/heads/main")
        head = self.push_from_the_department({".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n'})
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), before)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), head)
        self.assertIn(f"代表の clone の main をメインブランチ {head[:7]} へ進めた", out)

    def test_deliver_leaves_the_main_clone_of_a_company_without_land_alone(self):
        summary = self.ask_then_summary(GOOD)
        before = self.g.rev(self.src, "refs/heads/main")
        self.push_from_the_department({"a.txt": "a\n"})
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), before)   # --land を使わない会社の代表の clone は動かさない
        self.assertNotIn("代表の clone", out)

    def test_wait_marks_the_ask_until_a_prompt_or_the_delivery(self):
        # 人の答えを待つ部署（持ち主が答えるのは数時間後もありうる）が、ターンの終わりごとに結果報告を促されない
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--wait", "")[0], 2)   # 何を待つかが要る
        rc, out = self.main(self.place, "--wait", "持ち主の答え（どちらの案にするか）")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["waiting"], attrs["waiting-why"]), (attrs["ask"], "持ち主の答え（どちらの案にするか）"))
        self.assertIsNone(deliver.stop_verdict({"session_id": "s-dept"}, attrs, 0, "/d.py"))
        # 人が打つと外れ、また促す（ほかの会話の文では外さない）
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s-other"})
        self.assertIn("waiting", self.g.worktree_attrs(self.place))
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s-dept"})
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn("waiting", attrs)
        # 回答待ちと外れたことはログにも残り、ログの射影がそのタスクを回答待ち→動いているに読む（同じ受信箱には 1 行ずつ）
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") in ("waiting", "resumed")]
        self.assertEqual([(r["kind"], r["id"]) for r in rows], [("waiting", attrs["ask"]), ("resumed", attrs["ask"])])
        self.assertEqual(rows[0]["why"], "持ち主の答え（どちらの案にするか）")
        self.assertEqual(ledger.build(ledger.merge(deliver.records(self.inbox)))["tasks"][attrs["ask"]]["state"], "working")
        self.assertIn("ask ", deliver.stop_verdict({"session_id": "s-dept"}, attrs, 0, "/d.py"))
        # 結果報告でも外れる
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 0)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        self.assertNotIn("waiting", self.g.worktree_attrs(self.place))
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 2)   # 結果報告した後は待つタスクが無い
        self.assertEqual(self.main(self.src, "--wait", "持ち主の答え")[0], 2)     # 部署でない所

    def test_a_keepalive_turn_keeps_the_wait_mark(self):
        # 待ちの間の keepalive（Stop フックの asyncRewake）で始まるターンも UserPromptSubmit を通る。その文は人の答えでないので、
        # 回答待ちの印を外さず、ログに resumed も足さない（my_notes の ABCD で、keepalive に waiting と返すたびに印が外れ、
        # 止まる前のフックが結果報告を促した。タスク 5e3da4）
        self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 0)
        wrapped = ("<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\n"
                   "Stop hook blocking error from command \"Stop\": ")
        for text in (rolelaunch.KEEPALIVE_TEXT, wake_compact.CONSULT_TEXT):
            for prompt in (text, wrapped + text + "\n</system-reminder>"):
                wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s-dept", "prompt": prompt})
                self.assertIn("waiting", self.g.worktree_attrs(self.place), prompt)
        self.assertNotIn("resumed", [r.get("kind") for r in deliver.records(self.inbox)])
        # 人の文では今までどおり外れる
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s-dept", "prompt": "A にします"})
        self.assertNotIn("waiting", self.g.worktree_attrs(self.place))

    def test_rest_marks_a_break_only_after_the_ask_is_delivered(self):
        # 会話を引き継ぐ部署と窓口が、空にしてよい区切りを自分で印す（空にするのはターンの終わりの待ち受け）
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 2, out)   # 結果報告していないタスクが在る
        self.assertIn("結果報告していないタスク", out)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s-dept")
        self.assertEqual(self.main(self.src, "--rest")[0], 2)   # 部署でも窓口でもない所

    def test_rest_marks_a_break_before_delivery_when_a_move_waits_for_one(self):
        # --move がほかのアカウントへ移す印（company.move-to）を付けた会話は、結果報告の前でも区切りを印せる（タスク番号 f39d00）
        self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"account": "a1", wakenames.MOVE_TO: "a1"}, self.g)
        self.assertEqual(self.main(self.place, "--rest")[0], 2)   # 今のアカウントを名指した印は移さない
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: "a2"}, self.g)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 0, out)
        self.assertIn("アカウント a2 へ移して起動し直し", out)
        self.assertIn(os.path.join(self.g.git_dir(self.place), wakenames.HANDOFF), out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s-dept")

    def test_compact_marks_a_break_even_before_delivery_and_the_stop_hook_lets_the_turn_end(self):
        # タスクの途中でも、同じ仕事の前の部分が完了した区切りで compact を印せる（compact するのはターンの終わりの待ち受け）
        self.ask_then_summary(GOOD)
        inbox, place = deliver.inbox_of(self.g.common_dir(self.src)), self.g.git_dir(self.place)
        wakestate.compact_note(inbox, place, "s-dept", deferred=1, judged=True)   # 待ち受けが費用の判断で付けた印の控え
        self.ports.env = {**self.ports.env, "HOME": scratch()}   # 会話の記録は見つからない（決められないので印を書く）
        rc, out = self.main(self.place, "--compact", "次は  直しを書く")
        self.assertEqual(rc, 0, out)
        self.assertIn("決められなかった（会話の記録が見つからない）", out)
        row = deliver.records(inbox)[-1]
        self.assertEqual((row["kind"], row["status"], row["worth"], row["session"]), ("compact", "marked", None, "s-dept"))
        self.assertFalse(os.path.exists(wakestate.compact_path(inbox, place)))   # 会話が付けた印として扱わせる
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs[wakenames.COMPACT], attrs[wakenames.COMPACT_FOCUS]), ("s-dept", "次は 直しを書く"))
        self.assertIn("/compact 次は 直しを書く", out)
        self.assertEqual(self.main(self.src, "--compact")[0], 2)   # 部署でも窓口でもない所
        # 印したターンの終わりは、結果報告していなくても差し戻さない
        out = io.StringIO()
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place})
        self.assertEqual(stops.stop_hook(io.StringIO(payload), out, lambda cwd: dict(attrs), scratch(), lambda: None), 0)
        self.assertEqual(out.getvalue(), "")
        for other in (None, "s-other", "1"):   # 印が無いか、ほかの会話の物なら差し戻す
            out = io.StringIO()
            stops.stop_hook(io.StringIO(payload), out, lambda cwd: {**attrs, wakenames.COMPACT: other}, scratch(), lambda: None)
            self.assertEqual(json.loads(out.getvalue())["decision"], "block")

    def test_compact_does_not_mark_when_it_does_not_pay_yet(self):
        # 印のコマンドが打った時に費用を判断し、元が取れないなら印を書かずに続けさせる（計画の 4.2。ターンを 1 本足さない）
        self.ask_then_summary(GOOD)
        inbox = deliver.inbox_of(self.g.common_dir(self.src))
        seen = []

        def judge(cwd, attrs, transcript):
            seen.append(transcript)
            return {"worth": False, "why": "まだ安い", "context": 5000, "reason": "within_buy_cost", "spent": 0.01, "compact_cost": 0.4}
        with mock.patch.object(wake_compact, "mark_judge", judge), \
                mock.patch.object(claudex_talk, "talk_of", lambda session, home=None: f"{home}/{session}.jsonl"):
            self.ports.env = {**self.ports.env, "HOME": "/h"}
            rc, out = self.main(self.place, "--compact", "次")
        self.assertEqual((rc, seen), (0, ["/h/s-dept.jsonl"]))
        self.assertIn("まだ安い", out)   # 判断の訳が届く
        self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        row = deliver.records(inbox)[-1]
        self.assertEqual({k: row.get(k) for k in ("kind", "status", "worth", "context", "spent", "compact_cost", "reason")},
                         {"kind": "compact", "status": "declined", "worth": False, "context": 5000, "spent": 0.01,
                          "compact_cost": 0.4, "reason": "within_buy_cost"})
        with mock.patch.object(wake_compact, "mark_judge", lambda *a: {"worth": True, "why": "w"}):
            rc, out = self.main(self.place, "--compact", "次")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.COMPACT], "s-dept")
        self.assertEqual(deliver.records(inbox)[-1]["status"], "marked")
        # 判断が落ちても（会社の形が壊れているなど）、決められないときと同じく印を書く
        provision.mark(self.place, self.src, {wakenames.COMPACT: None}, self.g)

        def broken(*a):
            raise ValueError("company.toml が壊れている")
        with mock.patch.object(wake_compact, "mark_judge", broken):
            rc, out = self.main(self.place, "--compact")
        self.assertEqual(rc, 0)
        self.assertIn("company.toml が壊れている", out)   # 落ちた訳が届く
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.COMPACT], "s-dept")
        self.assertEqual(deliver.records(inbox)[-1]["status"], "marked")

    def test_deliver_with_a_wrong_front_matter_sends_nothing_and_ends_with_the_redo_line(self):
        summary = self.ask_then_summary("+++\nopen = []\nnope = 1\n+++\n## 結論\n直した\n## 決め手\nhttps://example.com\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("送らなかった: 要約の頭書き（機械が読むフィールド）か見出しの形が違う", out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])

    def test_deliver_with_missing_items_sends_nothing_and_names_them(self):
        summary = self.ask_then_summary("結論: 直した\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        for missing in ("決め手", "未解決の質問", "open = []"):   # 足りない項目の名前と、頭書きに書く鍵
            self.assertIn(missing, out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)   # 直しと打ち直しを分けさせる（初見の読み手のゲートが止めない形。タスク番号 8cac6e）
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.deliver_notices(), [])
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn("delivered", attrs)
        self.assertIn("ask ", deliver.stop_verdict({"session_id": "s-dept"}, attrs, 0, "/d.py"))

    def test_a_new_department_on_the_askers_own_branch_stops_and_says_to_go_on_here(self):
        # 部署はブランチの作業場で起動するので、頼んだ会話の居るブランチには立たない。前はログに訳の無い failed を残した（3d3ccc）
        self.shape('[[roles]]\nname = "作業"\n')
        rc, out = self.main(self.place, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "dept/a")
        self.assertEqual(rc, 2, out)
        self.assertIn("部署を立てずにこの会話で進める", out)
        self.assertEqual(deliver.records(self.inbox), [])

    def test_a_new_department_that_does_not_start_leaves_why_in_the_ledger(self):
        self.shape('[[roles]]\nname = "作業"\n')

        def not_started(cfg, repo, a, ports, **kw):
            print(f"部署 {a.task}  {a.branch}  -  no_account（使用率が上限に届かないアカウントが無い）")
            return 0
        with mock.patch.object(sys.modules["deptstart"], "_task", not_started):
            rc, out = self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        self.assertEqual(rc, 1, out)
        (rec,) = deliver.records(self.inbox)
        self.assertEqual((rec["status"], rec["detail"]), ("failed", "部署 直し  b/x  -  no_account（使用率が上限に届かないアカウントが無い）"))

    def test_an_ask_typed_from_the_head_office_by_a_department_records_the_departments_place(self):
        # 部署の会話がシェルで本社へ移って頼んでも、依頼元の場所は部署の場所。前は打った場所を書き、--done がこのタスクを見なかった
        self.shape('[[roles]]\nname = "作業"\n')
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        with mock.patch.object(sys.modules["deptstart"], "_task", lambda *a, **kw: 0):
            self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        (rec,) = deliver.records(self.inbox)
        self.assertEqual(rec["from"]["place"], self.place)
        self.assertTrue(endings.asked_here(rec, self.g.worktree_attrs(self.place), self.place))

    def test_model_and_effort_go_to_a_new_department_and_stop_an_ask_to_a_standing_one(self):
        # 部署だけのモデルと effort（my_notes のタスク bd043e）。新しく立てる部署へは --task の道に渡す。立っている部署へのタスクに付けても
        # 効かないので、黙って捨てずに止め、--move で替える道を言う（順番待ちにもログにも積まない）
        self.shape('[[roles]]\nname = "作業"\n')
        seen = []

        def started(cfg, repo, a, ports, **kw):
            seen.append((a.task, a.model, a.effort))
            return 0
        with mock.patch.object(sys.modules["deptstart"], "_task", started):
            self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x", "--model", "opus",
                      "--effort", "medium")
        self.assertEqual(seen, [("直し", "opus", "medium")])
        before = deliver.records(self.inbox)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--model", "opus")
        self.assertEqual(rc, 2, out)
        self.assertIn("--move 調べ --model opus", out)
        self.assertEqual(deliver.records(self.inbox), before)
        self.assertEqual(wakequeue.queued(self.inbox, self.g.git_dir(self.place)), [])

    def test_a_department_that_failed_to_launch_keeps_the_reason_from_before_the_summary(self):
        # launch_failed の訳は要約の行より前の行に在る。要約の行だけを残すと、状態の語しか残らない
        self.shape('[[roles]]\nname = "作業"\n')

        def failed(cfg, repo, a, ports, **kw):
            print(f"claude が起動しなかった（exit 1）\n部署 {a.task}  {a.branch}  p1  launch_failed\n- ペイン 1（x）")
            return 1
        with mock.patch.object(sys.modules["deptstart"], "_task", failed):
            rc, out = self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        self.assertEqual(rc, 1, out)
        (rec,) = deliver.records(self.inbox)
        self.assertEqual(rec["detail"], "claude が起動しなかった（exit 1）；部署 直し  b/x  p1  launch_failed")

    def fresh_world(self, busy_before=False):
        """タスクごとに空にする役（fresh）の部署。/clear を打つと会話の id が変わり、タスクを打つと動き出す。"""
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\n')
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        sent = lambda: [w[2] for w in self.prompts() if w[1] != self.desk]   # noqa: E731
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"sessionId": "s-desk", "name": "desk", "cwd": self.src, "kind": "interactive", "status": "idle"},
            {"id": "s", "sessionId": "s-new" if "/clear" in sent() else "s-dept", "name": "調べ", "cwd": self.place,
             "kind": "background", "state": "working",
             "status": "busy" if busy_before or any(x != "/clear" for x in sent()) else "idle"}]
        return sent

    def test_fresh_role_leaves_the_clear_to_the_listener_and_queues_the_ask(self):
        # タスクごとに空の会話で受ける役（fresh）でも、--ask は窓に /clear もタスクも打たずに順番待ちに積む。空にするのは、渡す前の
        # 部署の待ち受け（wake_handoff.must_clear。順番待ちの件の印 fresh を渡すときに属性へ書く）（タスク番号 9dccfe・d70b23）
        sent = self.fresh_world()
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "delivered": "20261016-000000-aaaaaa"}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sent(), [])
        item = self.take_queued()
        self.assertEqual(item["marks"]["fresh"], "true")
        self.assertEqual(self.g.worktree_attrs(self.place)["fresh"], "true")

    def test_deliver_items_follow_the_role_in_the_company_shape(self):
        # 役の起動方法のフィールド（instructions・model・settings）と結果報告の項目（deliver）を同じ [[roles]] の項目に書く
        self.shape(test_role.SHAPE)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn("結論・差分・試験 の項目で", self.take_queued()["line"])
        self.ports.term.writes.clear()
        summary = pathlib.Path(self.root).parent / "summary.md"
        summary.write_text("結論: 直した\n差分: 1 行\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))
        self.assertEqual(rc, 2, out)
        self.assertIn("送らなかった: 要約に足りない項目がある: 試験（無いか空）", out)
        self.assertNotIn("決め手", out.splitlines()[0])
        summary.write_text("結論: 直した\n差分: 1 行\n試験: 緑\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))
        self.assertEqual(rc, 0, out)
        self.assertIn("【試験】緑", self.deliver_notices()[0]["text"])

    def test_deliver_check_of_the_role_stops_the_delivery_until_it_passes(self):
        # 何を確かめるかは会社の側のスクリプト（ここでは「要約が reference/ を挙げていなければ 1」）。dispatch は走らせて終わりの値を見るだけ
        script = pathlib.Path(self.root).parent / "gate.py"
        got = pathlib.Path(self.root).parent / "gate.json"
        script.write_text("import json, os, sys\n"
                          "p = json.load(sys.stdin)\n"
                          f"open({str(got)!r}, 'w', encoding='utf-8').write(json.dumps({{**p, 'cwd': os.getcwd()}}))\n"
                          "if 'reference/' not in p['summary']:\n"
                          "    print('reference/ に無い URL: https://example.com/spec')\n"
                          "    sys.exit(1)\n", encoding="utf-8")
        command = " ".join(f'"{pathlib.Path(x).as_posix()}"' for x in (sys.executable, script))
        self.shape(f'[[roles]]\nname = "調べ役"\ndeliver_check = {json.dumps(command)}\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary, "--dry-run")
        self.assertEqual(rc, 2, out)   # --dry-run でも検査する（送る前に通るかを見られる）
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("送らなかった: 結果報告の検査が通らなかった（終了の値 1）", out)
        self.assertIn("  reference/ に無い URL: https://example.com/spec", out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))
        payload = json.loads(got.read_text(encoding="utf-8"))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((payload["role"], payload["ask"], payload["branch"]), ("調べ役", attrs["ask"], "dept/a"))
        self.assertEqual(os.path.realpath(payload["cwd"]), os.path.realpath(self.place))   # 部署の作業場のルートで走る
        self.assertEqual(payload["place"], payload["cwd"])
        self.assertIn("決め手", payload["items"])
        self.assertTrue(payload["summary"].startswith("## 結論\n直した。"))
        # 会社の側の台本は版を表示に使う（3c9a61）。版の番号は無く、置き場の外（この試験）では None（docs/adr/0078）
        self.assertEqual(payload["version"], installed.plugin_version())
        pathlib.Path(summary).write_text(GOOD.replace("open = []", '[[open]]\nquestion = "写しは reference/spec.md"'), encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertIn("結果報告の検査が通った", out)
        self.assertEqual(len(self.deliver_notices()), 1)

    def test_a_role_that_lists_the_review_item_needs_the_review_in_the_front_matter(self):
        # 役の deliver に「見直し」を書いた会社だけ、main に入れる前の見直しを結果報告で確かめる（タスク 5c841f）
        self.shape('[[roles]]\nname = "調べ役"\ndeliver = ["結論", "決め手", "見直し", "未解決の質問", "ブランチ"]\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("見直し（頭書きの [review] が無い", out)
        self.assertIn("[review]", out)   # 書き方の例
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.deliver_notices(), [])
        # 本文の見出しで書いた物は送らない（頭書きに移させる）
        pathlib.Path(summary).write_text(GOOD + "\n## 見直し\ninspector が見た\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn(deliver_front.REVIEW_IN_BODY, out)
        self.assertEqual(self.deliver_notices(), [])
        pathlib.Path(summary).write_text(GOOD.replace("open = []", 'open = []\n[review]\nby = "none"'), encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("why が無いか空", out)
        pathlib.Path(summary).write_text(GOOD.replace("open = []", 'open = []\n[review]\nby = "inspector"\nverdict = "pass"'),
                                         encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.assertEqual(row["review"], {"by": "inspector", "verdict": "pass"})   # ログの行にも構造で残す（後で数えられる）
        text = pathlib.Path(row["file"]).read_text(encoding="utf-8")
        self.assertIn("## 見直し\nconvergence-loops の inspector: 通った（pass）", text)

    def test_a_role_without_the_review_item_keeps_a_review_heading_as_a_free_section(self):
        # 「見直し」を求めない役（既定の項目）は、見出しの「見直し」を決まった項目の外のセクションとしてそのまま送る
        self.shape('[[roles]]\nname = "調べ役"\n')
        summary = self.ask_then_summary(GOOD + "\n## 見直し\n読み返した\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.assertIsNone(row["review"])
        self.assertIn("## 見直し\n読み返した", pathlib.Path(row["file"]).read_text(encoding="utf-8"))

    def test_an_unknown_key_of_the_role_stops_deliver_and_ask(self):
        # 見本は my_notes の今の会社の形の骨組み。役「担当」の deliver_check を書き間違えると、ゲートが黙って外れる代わりに止まる（de978e）
        good = (pathlib.Path(__file__).parent / "samples" / "company-my_notes.toml").read_text(encoding="utf-8")
        self.shape(good)
        provision.mark(self.place, self.src, {"role": "担当"}, self.g)
        summary = self.ask_then_summary(GOOD)
        self.shape(good.replace("deliver_check =", "deliver_chek =", 1))
        # 見本の会社の形には desk_role が在るので、上の --ask で本社の会話が窓口に名付く（reorg.auto_desk）。結果報告は部署の会話から打つ
        # （窓口の会話が打つと、own_place が窓口の場所で読む）
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("roles[0]（担当）", out)   # どの役の項目か
        self.assertIn("deliver_chek", out)       # 読まない鍵の名前
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.deliver_notices(), [])
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "もう 1 つ", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("deliver_chek", out)
        self.shape(good)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("deliver_chek", out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])

    def test_a_check_script_missing_in_the_workplace_says_to_rebase(self):
        # 会社の形はメインブランチから読むが、検査は作業場で走る。台本の入る前のメインブランチから切ったブランチでは台本が無いので、リベースするよう言う
        self.shape(f'[[roles]]\nname = "調べ役"\ndeliver_check = {json.dumps(f'"{pathlib.Path(sys.executable).as_posix()}" tools/check.py')}\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("検査の台本 tools/check.py がこの作業場に無い", out)
        self.assertIn("git rebase origin/main", out)
        self.assertEqual(self.prompts(), [])

    def test_roles_written_by_name_are_not_read_and_say_to_move_them(self):
        self.shape('[roles."調べ役"]\ndeliver = ["結論", "差分", "試験"]\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)   # 既定の項目で確かめる（黙って無視せず、注記を出す）
        self.assertIn('[roles."役"] の形で書いている（調べ役）', out)
        self.assertIn("[[roles]] の項目", out)

    def test_deliver_with_holders_stops_an_open_item_without_a_holder(self):
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        summary = self.ask_then_summary(GOOD.replace("+++\nopen = []\n+++", ONE_OPEN))
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("担当者（holder）が無い: 測り直す", out)
        self.assertIn("[[open]]", out)   # 書き方の例を返す
        self.assertEqual(self.prompts(), [])
        with_holder = GOOD.replace("open = []", '[[open]]\nquestion = "測り直す"\nholder = "割り振り"')
        pathlib.Path(summary).write_text(with_holder, encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # 部署の名前は --todo が追えない（タスク番号 b6778d）
        self.assertIn("「割り振り」は タスク番号・owner:choose・owner:confirm", out)
        pathlib.Path(summary).write_text(with_holder.replace("割り振り", "20261018-120448-b6778d"), encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # タスク番号の形でも、ログに無いタスクは --todo が追えない
        self.assertIn("担当者の番号 20261018-120448-b6778d は、たどった受信箱のログのどれにも無いか", out)
        self.assertEqual(self.prompts(), [])
        (asked,) = [r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        pathlib.Path(summary).write_text(with_holder.replace("割り振り", asked), encoding="utf-8")
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)

    def test_deliver_with_holders_finds_an_ask_in_another_companys_ledger(self):
        # ログの行が指すほかの会社の受信箱も --todo と同じくたどる（ほかの会社の中で回されたタスクも担当者に書ける）
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        other = pathlib.Path(self.root) / "other"
        self.other_clone(str(other))
        theirs = os.path.join(str(other), ".git", "company", "inbox")
        os.makedirs(theirs)
        deliver.log(theirs, {"id": "20261018-224301-4e6a26", "kind": "ask", "at": 2, "status": "sent", "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": "20261018-224300-aaaaaa", "kind": "ask", "at": 1, "status": "sent",
                                 "to": {"name": "x", "path": str(other)}})
        summary = self.ask_then_summary(GOOD.replace("open = []", '[[open]]\nquestion = "測り直す"\nholder = "20261018-224301-4e6a26"'))
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)

    def test_deliver_with_holders_stops_an_ask_in_an_unreached_ledger_or_that_failed(self):
        # 行が指さない会社のログはたどらない。届かなかったタスク（failed）は --todo が閉じた物と見て追わない
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        other = pathlib.Path(self.root) / "other"
        self.other_clone(str(other))
        theirs = os.path.join(str(other), ".git", "company", "inbox")
        os.makedirs(theirs)
        deliver.log(theirs, {"id": "20261018-224301-4e6a26", "kind": "ask", "at": 2, "status": "sent", "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": "20261018-224300-bbbbbb", "kind": "ask", "at": 1, "status": "failed", "to": {"name": "x"}})
        for holder in ("20261018-224301-4e6a26", "20261018-224300-bbbbbb"):
            summary = self.ask_then_summary(GOOD.replace("open = []", f'[[open]]\nquestion = "測り直す"\nholder = "{holder}"'))
            rc, out = self.main(self.place, "--deliver", summary)
            self.assertEqual(rc, 2, out)
            self.assertIn(f"担当者の番号 {holder} は", out)
            self.assertEqual(self.prompts(), [])

    def test_a_childs_open_owner_question_must_be_pointed_at_or_settled_before_delivering(self):
        # 下のタスクの持ち主の問いを指さずに写して上へ返すと、写しを閉じても元が回答待ちに残った（guided-resolver の窓口の結果報告 93beed。タスク 327e3d）
        summary = self.ask_then_summary(GOOD)
        mine = self.g.worktree_attrs(self.place)["ask"]
        child, theirs = "20261205-221356-039cdf", "20261205-221630-738b1a"
        deliver.log(self.inbox, {"id": child, "kind": "ask", "at": 1, "status": "sent", "cause": mine, "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": theirs, "kind": "deliver", "ask": child, "at": 2, "from": {"name": "x"}, "file": None,
                                 "holders": [{"holder": deliver.OWNER_KEYS["owner:choose"], "ask": None}]})
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"結果報告 {theirs} の持ち主の問い #1 が閉じていない", out)
        self.assertIn(f'of = "{theirs}#1"', out)
        self.assertEqual(self.prompts(), [])
        pathlib.Path(summary).write_text(GOOD.replace("open = []", '[[open]]\nquestion = "A か B か"\nholder = "owner:choose"\nof = "738b1a#2"'),
                                         encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # 元に無い番号は引けない
        self.assertIn("#2 が無い", out)
        pathlib.Path(summary).write_text(GOOD.replace("open = []", '[[open]]\nquestion = "A か B か"\nholder = "owner:choose"\nof = "738b1a"'),
                                         encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and r.get("ask") == mine]
        self.assertEqual(row["holders"], [{"holder": deliver.OWNER_KEYS["owner:choose"], "ask": None, "of": f"{theirs}#1", "severity": "P2"}])
        self.assertIn(f"（元の問い: {theirs}#1）", pathlib.Path(row["file"]).read_text(encoding="utf-8"))

    def test_deliver_stops_free_text_open_questions_and_text_before_the_first_heading(self):
        for text, said in ((GOOD + "\n## 未解決の質問\nなし\n", "頭書きの [[open]] に 1 件ずつ書く"),
                           (GOOD.replace("+++\n## 結論", "+++\n前置き\n## 結論"), "最初の見出しの前に字がある"),
                           (GOOD.replace("open = []", "open = []\nnote = 1"), "知らないフィールド「note」"),
                           (GOOD.replace("+++\nopen = []\n+++\n", ""), "未解決の質問（頭書きの open が無い")):
            summary = self.ask_then_summary(text)
            rc, out = self.main(self.place, "--deliver", summary)
            self.assertEqual(rc, 2, out)
            self.assertIn(said, out)
            self.assertEqual(self.prompts(), [])

    def test_sections_outside_the_required_items_are_delivered(self):
        # 決まった項目の外の見出しを、知らせずに落として送っていた（タスク番号 6a65a9）
        summary = self.ask_then_summary(GOOD + "\n## 参考になりうる点\n- 1 つ目\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        got = pathlib.Path(out.split("- 要約: ")[1].strip()).read_text(encoding="utf-8")
        self.assertIn("## 参考になりうる点\n- 1 つ目", got)
        self.assertIn("## 未解決の質問\nなし", got)

    def test_an_ask_to_a_role_with_ask_holders_is_checked_when_it_has_open_items(self):
        self.shape('[[roles]]\nname = "調べ役"\nask_holders = true\n')
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n[[open]]\nquestion = "担当者の無い疑問"\n+++\n問いです',
                            "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の ask_holders の検査", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n+++\n## 未解決の質問\n- 文で書いた疑問', "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("頭書きの [[open]] に 1 件ずつ書く", out)
        # 題の無い 2 行以上のタスクは止まり、書き方が返る（題を本文の行から拾わない。タスク番号 c705d1）
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "## 困りごと\n本文", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("title = ", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "未解決の質問のセクションの無いタスク", "--dry-run")
        self.assertEqual(rc, 0, out)

    def test_a_refused_ask_repeats_the_reason_after_the_format(self):
        # 断りの理由が書き方の例の前にしか無く、出力を tail で切ると理由が落ち、本文を「x」に縮めて送られた（タスク番号 20261126-083236-dbc8b7）
        self.shape('[[roles]]\nname = "調べ役"\nask_holders = true\n')
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "## 困りごと\n本文", "--dry-run")
        self.assertEqual(rc, 2, out)
        last = out.strip().splitlines()[-1]
        self.assertIn("止めた理由（上の再掲）: タスクの本文の頭書き", last)
        self.assertIn("題が無い", last)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n[[open]]\nquestion = "担当者の無い疑問"\n+++\n問いです',
                            "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の ask_holders の検査", out.strip().splitlines()[-1])

    def test_an_ask_runs_the_check_of_the_receiving_role_at_the_receiving_company(self):
        # 受ける会社の決まりで、ほかの会社から届くタスクも止める（242baa）。ゲートは受ける会社の代表の clone で走り、本文を JSON で受ける
        script = pathlib.Path(self.src, "gate.py")
        # 問いだけを受ける役のゲートは、文の語でなく頭書きの type（JSON の type。省けば task）で見分けられる（タスク番号 5e6029）
        script.write_text("import json,sys,os\nd=json.load(sys.stdin)\nopen('seen.txt','w').write(os.getcwd())\n"
                          "sys.exit(1 if d['type'] != 'question' or 'version' not in d else 0)\n", encoding="utf-8")
        self.shape(f'[[roles]]\nname = "調べ役"\nask_check = {json.dumps(pathlib.Path(sys.executable).as_posix() + " gate.py")}\n')
        self.g.push(self.src, self.g.commit(self.src, {"gate.py": script.read_text(encoding="utf-8")}, "gate"), "main")
        self.g.fetch(self.src, "main")
        script.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")   # 作業ツリーの物でなく、origin の既定のブランチの物が走る
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "Question: which one?", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("のゲート（役「調べ役」の ask_check", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "Which one?"\ntype = "question"\n+++\nA or B', "--dry-run")
        self.assertEqual(rc, 0, out)

    def test_deliver_outside_a_department_stops(self):
        summary = pathlib.Path(self.root).parent / "s.md"
        summary.write_text(GOOD, encoding="utf-8")
        rc, out = self.main(self.src, "--deliver", str(summary))
        self.assertEqual(rc, 2, out)
        self.assertIn("部署でない", out)

    def test_deliver_without_the_asker_window_posts_a_notice_and_closes_the_ask(self):
        # 依頼元の会話が終わって窓が無い: 待っても窓は開かず、部署の順番待ちが止まる（2026-10-17 の点検）。依頼元の名前に宛てた
        # 知らせをログに置いて結果報告済みにする（依頼元の名前の待ち受けが後で張られれば、その知らせで起きる）
        summary = self.ask_then_summary(GOOD)
        self.ports.term._panes = [p for p in self.ports.term._panes if p["pane_id"] != self.desk]
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda cdir, include_done=False: [s for s in listed(cdir, include_done) if s.get("sessionId") != "s-desk"]
        before = len(self.prompts())
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertIn("見つからない", out)
        notice, record = deliver.records(self.inbox)[-2:]   # 打ち直しの分
        self.assertEqual((record["status"], record["kind"]), (delivers.POSTED, "deliver"))
        self.assertTrue(pathlib.Path(record["file"]).is_file())
        self.assertEqual((notice["kind"], notice["to"], notice["file"]), ("deliver", wakenames.address("src", "desk"), record["file"]))
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])
        self.assertEqual(len(self.prompts()), before)   # 窓には打たない

    def test_deliver_to_a_living_asker_with_no_listener_ever_posts_and_never_types(self):
        # 依頼元が生きていて窓も在るが、待ち受けの張られない会話（役の無い本社の会話）: 前は予備の道として窓に打った。今は窓に打たず、
        # 依頼元の名前に宛てた知らせをログに置いて結果報告済みにする（タスク番号 7714db）
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.assertIn("待ち受けが張られない", out)
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "desk"))
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], delivers.POSTED)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])

    def test_deliver_with_no_asker_name_fails_and_does_not_close_the_ask(self):
        # 待ち受けが居らず、依頼元の名前（company.boss）も無い: 知らせの宛先を作れないので、結果報告済みにしない（窓にも打たない）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"boss": None}, self.g)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], "failed")
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))

    def test_deliver_to_a_tool_boss_with_no_talk_posts_and_closes_the_ask(self):
        # 機械のツールが回したタスク（依頼元はツールの役の名前だけで、会話の id が無い）: 依頼元の名前に宛てた知らせをログに置き、
        # 結果報告済みにする（タスク番号 20261105-043534-61c373。タスク 70d941）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"boss": "工場の版の見張り", "boss-session": None, "boss-account": None, "boss-pane": None},
                       self.g)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.assertIn("依頼元は会話でなく名前だけ", out)
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "工場の版の見張り"))
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], delivers.POSTED)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])

    def test_each_delivery_gets_its_own_file(self):
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        self.ports.now = lambda: 1
        self.assertEqual(self.main(self.place, "--deliver", summary, "--again")[0], 0)   # 同じタスクの続き
        files = [r["file"] for r in deliver.records(self.inbox) if r["kind"] == "deliver"]
        self.assertEqual(len(set(files)), 2)
        self.assertTrue(all(pathlib.Path(f).is_file() for f in files))


class OwnVersion(unittest.TestCase):
    """版の番号の無い works-dispatch の版は、置き場（cache/<マーケット>/<プラグイン>/<版>）のフォルダの名前（docs/adr/0078）。"""

    def put(self, *parts, version=None):
        root = pathlib.Path(scratch(prefix="dispatch-version-")).joinpath(*parts)
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "works-dispatch", "version": version}), encoding="utf-8")
        return root

    def test_in_the_cache_the_version_is_the_folder_name(self):
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab")), "0123456789ab")

    def test_outside_the_cache_there_is_no_version(self):
        self.assertIsNone(installed.plugin_version(self.put("src", "claude-plugins", "works-dispatch")))
        self.assertIsNone(installed.plugin_version(self.put("cache", "works-dispatch", "0123456789ab")))   # 1 段浅い所は置き場でない

    def test_a_written_version_wins(self):
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab", version="1.2.3")), "1.2.3")


if __name__ == "__main__":
    # 試験の偽物が日本語を print するので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
