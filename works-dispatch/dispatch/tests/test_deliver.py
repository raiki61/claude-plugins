"""依頼と結果報告（会社の形の設計 4.5・4.10 の 3）: deliver ノード、askflow の --ask・--deliver の流れ、Stop フック。
git は一時のフォルダの本物、herdr・claude は偽物で回す。"""

from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, PaneId, SessionId
from gitcore import GitDir
from deptattrs import Attrs
from . import DISPATCH
import claudex
import claudex_proc
import roleload
import stops
import posts
import wakequeue
import convos
import installed
import unstick
import deliver_front
import deliver_target
import deliver_legacy
import wakemark
from nodes import deliver, wake
from . import rmtree, scratch
from .deliver_cases import GOOD, dept_row
from .portstubs import BarePorts, GitStub
from .typed import company, department, dept_pane, given, pane as pane_of, role, scratch_inbox

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Container, Mapping, Sequence
    from companytypes import Company, Department
    from delivertypes import OpenQuestion
    from porttypes import Pane, Session
    from talktypes import StoppedShells


class Target(unittest.TestCase):
    def setUp(self) -> None:
        self.a = company("a", "/r/a", dept_row(name="調べ", role="調べ役", path="/r/a-w1"),
                         dept_row(name="出荷", role="出荷役", lifecycle="persistent", path="/r/a-w2"))
        self.b = company("b", "/r/b", dept_row(name="出荷b", role="出荷役", path="/r/b-w1"))

    def test_parse_target(self) -> None:
        self.assertEqual(deliver_target.parse_target("a/出荷役"), ("a", "出荷役"))
        self.assertEqual(deliver_target.parse_target("出荷役"), (None, "出荷役"))
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.parse_target("a/")

    def test_department_name_wins_anywhere_and_role_goes_to_the_resident(self) -> None:
        got = deliver_target.find_target(deliver_target.Book([self.a, self.b], "/r/a"), "出荷b")
        self.assertEqual((got["company"]["name"], given(got["department"])["path"]), ("b", "/r/b-w1"))
        got = deliver_target.find_target(deliver_target.Book([self.a, self.b], "/r/b"), "a/出荷役")
        self.assertEqual(given(got["department"])["path"], "/r/a-w2")

    def test_role_without_a_resident_department_means_a_new_one(self) -> None:
        got = deliver_target.find_target(deliver_target.Book([self.a, self.b], "/r/b"), "出荷役")   # b の出荷役は畳む部署
        self.assertEqual((got["company"]["name"], got["department"], got["role"]), ("b", None, "出荷役"))

    def test_unknown_company_and_twin_names_stop(self) -> None:
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target(deliver_target.Book([self.a], "/r/a"), "zz/出荷役")
        self.assertIn("herdr に開いていない", str(e.exception))
        twin = company("c", "/r/c", dept_row(name="調べ", path="/r/c-w"))
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.find_target(deliver_target.Book([self.a, twin], "/r/a"), "調べ")
        self.assertEqual(given(given(deliver_target.find_target(deliver_target.Book([self.a, twin], "/r/a"), "c/調べ"))["department"])["path"], "/r/c-w")
        same = company("c", "/r/c", dept_row(name="調べ", path="/r/c-w"), dept_row(name="調べ", branch=None, path="/t/tree"))
        with self.assertRaises(deliver_target.DeliverError) as e:
            deliver_target.find_target(deliver_target.Book([same], "/r/c"), "c/調べ")   # 同じ会社の中の重なりは、会社を添えても分けられない
        self.assertIn("c/（ブランチ無し） /t/tree", str(e.exception))
        self.assertIn("宛て方では分けられない", str(e.exception))

    def test_a_department_name_with_a_slash_is_found_before_the_company_split(self) -> None:
        # 部署の名前に「/」が入ると、会社「ルートの scripts」と読んで --retire が断った（タスク 6b548f）
        slash = dept_row(name="ルートの scripts/ のリファクタリング", path="/r/a-w3")
        a: Company = {**self.a, "departments": self.a["departments"] + [slash]}
        for target in ("ルートの scripts/ のリファクタリング", "a/ルートの scripts/ のリファクタリング"):
            got = deliver_target.find_target(deliver_target.Book([a, self.b], "/r/b"), target)
            self.assertEqual((got["company"]["name"], given(got["department"])["path"]), ("a", "/r/a-w3"), target)
        self.assertEqual(deliver_target.slashed([a, self.b], "a/出荷役"), None)   # 部署で当たらなければ「会社/役」で読む
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book([a, self.b], "/r/b"), "a/出荷役")["department"])["path"], "/r/a-w2")
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.find_target(deliver_target.Book([a, self.b], "/r/b"), "b/ルートの scripts/ のリファクタリング")   # ほかの会社の中には無い


    def test_a_company_name_alone_goes_to_its_desk(self) -> None:
        # 部署でない会話は、宛先の会社の窓口の役の名前を知らなくても、会社の名前で頼める
        desk: Department = {**dept_row(name="段取り", role="段取り", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes: Company = {**company("my_notes", "/r/n", desk, dept_row(name="調べもの", role="担当", path="/r/n-w")), "info_source": "origin"}
        a: Company = {**self.a, "info_source": "repo"}
        got = deliver_target.find_target(deliver_target.Book([a, notes], "/r/a"), "my_notes")
        self.assertEqual((got["company"]["name"], given(got["department"])["path"], got["role"]), ("my_notes", "/r/n", "段取り"))
        with self.assertRaises(deliver_target.DeliverError) as e:   # 窓口を名付けていない会社
            deliver_target.find_target(deliver_target.Book([a, notes], "/r/n"), "a")
        self.assertIn("窓口が名付けられていない", str(e.exception))
        # 会社の形の無いリポジトリの名前は会社に当たらず、今までどおり頼む側の会社の役で宛てる
        plain = company("出荷役", "/r/出荷役")
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book([a, plain], "/r/a"), "出荷役")["department"])["path"], "/r/a-w2")
        # 部署の名前は会社の名前より先に当たる
        named = company("c", "/r/c", dept_row(name="my_notes", role="担当", path="/r/c-w"))
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book([a, notes, named], "/r/a"), "my_notes")["department"])["path"], "/r/c-w")

    def test_a_company_name_alone_goes_to_the_desk_written_in_its_shape_and_skips_a_bare_clone(self) -> None:
        # claude-plugins の窓口は my_notes の段取りが兼ねる（会社の形の desk）。部署を立てていない別の clone（claude-plugins-work1）は
        # 同じ名前でも会社に数えない
        desk: Department = {**dept_row(name="段取り", role="段取り", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes: Company = {**company("my_notes", "/r/n", desk), "info_source": "origin"}
        plugins: Company = {**company("claude-plugins", "/r/cp", {**dept_row(path="/r/cp"), "head_office": True},
                             dept_row(name="割り振り", role="担当", path="/r/cp-w")), "info_source": "origin", "desk_of": "my_notes/段取り"}
        bare: Company = {**company("claude-plugins", "/r/cp-work1", {**dept_row(path="/r/cp-work1"), "head_office": True}),
                "info_source": "origin", "desk_of": "my_notes/段取り"}
        got = deliver_target.find_target(deliver_target.Book([notes, plugins, bare], "/r/n"), "claude-plugins")
        self.assertEqual((got["company"]["name"], given(got["department"])["path"], got["role"]), ("my_notes", "/r/n", "段取り"))
        self.assertIn("会社の形の desk", got["via"])
        for far in ("claude-plugins", "my_notes/無い窓口"):   # 書いた先が部署の名前で当たらなければ、役の道に落とさずに止める
            with self.assertRaises(deliver_target.DeliverError) as e:
                deliver_target.find_target(deliver_target.Book([notes, {**plugins, "desk_of": far}], "/r/n"), "claude-plugins")
            self.assertIn("その窓口が見つからない", str(e.exception))

    def test_a_name_written_in_the_shape_finds_a_standing_talk_or_stops(self) -> None:
        # 会社の形の report_to・by・desk の引き方: --ask の宛先と同じ引き方で、書いた会社の会話を先に見て、部署を新しく立てる答えは使わない
        desk: Department = {**dept_row(name="相談", role="相談", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes: Company = {**company("my_notes", "/r/n", desk, dept_row(name="調べ", role="担当", path="/r/n-w")), "info_source": "origin"}

        def current(c: Company, name: str) -> str:
            return {"段取り": "相談"}.get(name, name) if c["name"] == "my_notes" else name
        book = deliver_target.Book([notes, self.a, self.b], "/r/a", current)
        for written, path in (("調べ", "/r/a-w1"), ("my_notes/調べ", "/r/n-w"), ("相談", "/r/n"), ("my_notes/段取り", "/r/n"), ("my_notes", "/r/n"),
                              ("出荷役", "/r/a-w2")):
            with self.subTest(written=written):
                self.assertEqual(deliver_target.find_standing(book, written)[1]["path"], path)
        for written in ("司令塔", "my_notes/司令塔", "my_notes/担当", "zz/相談"):
            with self.subTest(written=written), self.assertRaises(deliver_target.DeliverError):
                deliver_target.find_standing(book, written)
        # 書いた会社の役は、ほかの会社の同じ名前の部署より先に当たる
        namesake = company("d", "/r/d", dept_row(name="出荷役", path="/r/d-w"))
        self.assertEqual(deliver_target.find_standing(deliver_target.Book([namesake, self.a], "/r/a"), "出荷役")[1]["path"], "/r/a-w2")
        # 会社の形の desk も同じ引き方なので、会社の名前だけの宛先は、替わる前の名前の desk でも今の窓口に届く
        plugins: Company = {**company("claude-plugins", "/r/cp"), "info_source": "origin", "desk_of": "my_notes/段取り"}
        got = deliver_target.find_target(deliver_target.Book([notes, plugins], "/r/n", current), "claude-plugins")
        self.assertEqual((got["company"]["name"], given(got["department"])["path"]), ("my_notes", "/r/n"))

    def test_company_and_role_with_two_clones_uses_the_one_with_departments_or_stops(self) -> None:
        # 同じ会社の clone が複数在るとき、部署を立てていない clone は会社に数えず（herdr の開いた順で、そこに新しい部署が立たない）、
        # 部署を持つ clone が 2 つ以上なら、どちらかを選ばずに止める。宛て方（会社の名前だけ・会社/役）も順番も結果を変えない
        desk: Department = {**dept_row(name="段取り", role="段取り", lifecycle="persistent", path="/r/n"), "head_office": True}
        notes: Company = {**company("my_notes", "/r/n", desk, dept_row(name="調べもの", role="担当", path="/r/n-w")), "info_source": "origin"}
        twin: Company = {**company("my_notes", "/s/my_notes", desk), "info_source": "origin"}   # 同じ会社を別の所にも clone した
        a: Company = {**self.a, "info_source": "repo"}
        plugins = company("claude-plugins", "/r/cp", dept_row(name="割り振り", role="担当", path="/r/cp-w"))
        bare = company("claude-plugins", "/r/cp-work1")
        other = company("claude-plugins", "/r/cp2", dept_row(name="調べ", role="作業", path="/r/cp2-w"))
        cases: list[tuple[list[Company], str, str, str | None]] = [([bare, plugins], "/r/n", "claude-plugins/作業", "/r/cp"),
                                                                   ([plugins, bare], "/r/n", "claude-plugins/作業", "/r/cp"),
                                                                   ([plugins, other], "/r/n", "claude-plugins/作業", None), ([a, notes, twin], "/r/a", "my_notes", None)]
        for clones, here, address, root in cases:
            with self.subTest(address=address, roots=[c["root"] for c in clones]):
                if root is None:
                    with self.assertRaises(deliver_target.DeliverError) as e:
                        deliver_target.find_target(deliver_target.Book(clones, here), address)
                    self.assertIn("2 つ以上ある", str(e.exception))
                else:
                    self.assertEqual(deliver_target.find_target(deliver_target.Book(clones, here), address)["company"]["root"], root)


class Holders(unittest.TestCase):
    """未解決の質問の担当者の検査（役の holders・ask_holders。my_notes の tools/deliver_check.py から移した。24e521）。未解決の質問は頭書きの
    open に構造で書く（タスク番号 b0df65）。担当者はタスク番号・持ち主の 2 つの値・依頼元の名前だけ（部署の名前は --todo が追えない。タスク番号 b6778d）。"""

    def test_each_question_needs_a_holder_that_the_ledger_can_follow(self) -> None:
        ok: list[OpenQuestion] = [{"question": "測り直す", "holder": "20261018-120448-b6778d"}, {"question": "どれを採るか", "holder": "owner:choose"},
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

    def test_an_ask_id_holder_must_be_in_a_ledger(self) -> None:
        # --ask の出力を待たずに書いた番号は、どのログにも無く --todo が追えない（my_notes のタスク 20261019-022419-b50f85）
        qs: list[OpenQuestion] = [{"question": "回した", "holder": "20261018-224301-4e6a26"}, {"question": "待たずに書いた", "holder": "20261018-224226-c5ec66"},
              {"question": "選ぶ", "holder": "owner:choose"}]
        # 外れたのはログに無い番号の 1 件だけ（ログに在る番号と、タスク番号の形でない担当者〔owner:choose〕は見ない）。違反の文は、外れた
        # 番号と疑問の文を載せる
        (bad,) = deliver_front.unknown_asks(qs, {"20261018-224301-4e6a26"})
        self.assertIn("20261018-224226-c5ec66", bad)
        self.assertIn("待たずに書いた", bad)
        self.assertNotIn("20261018-224301-4e6a26", bad)
        self.assertEqual(deliver_front.unknown_asks(qs, {"20261018-224301-4e6a26", "20261018-224226-c5ec66"}), [])

    def test_the_front_matter_is_toml_between_plus_lines_and_unknown_fields_stop(self) -> None:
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

    def test_questions_are_rendered_for_the_summary_and_the_ledger(self) -> None:
        qs: list[OpenQuestion] = [{"question": "どれを採るか", "holder": "owner:choose"}, {"question": "測る", "holder": "20261018-120448-b6778d"}]
        self.assertEqual(deliver_front.render_open(qs), "- どれを採るか [severity: P2] 担当者: 持ち主（価値で選ぶ）\n- 測る 担当者: 20261018-120448-b6778d")
        self.assertEqual(deliver_front.render_open([]), "なし")
        self.assertEqual(deliver_front.holders_of(qs), [{"holder": "持ち主（価値で選ぶ）", "ask": None, "severity": "P2"},
                                                  {"holder": "20261018-120448-b6778d", "ask": "20261018-120448-b6778d"}])
        # 描いた字は、頭書きの無い古い要約の読み手（--todo の古い行と my_notes の結果報告のゲート）でも同じ担当者に読める
        self.assertEqual(deliver_legacy.open_holders(deliver_front.render_open(qs)), deliver_front.holders_of(qs))
        self.assertEqual(deliver_legacy.open_holders(deliver_front.render_open([])), [])

    def test_severity_is_carried_into_holders_and_the_summary_for_owner_questions_only(self) -> None:
        qs: list[OpenQuestion] = [{"question": "止まる", "holder": "owner:choose", "severity": "P0"},
              {"question": "確かめる", "holder": "owner:confirm", "severity": "P1", "of": "738b1a#1"},
              {"question": "部署で追う", "holder": "20261018-120448-b6778d", "severity": "P0"}]
        self.assertEqual([h.get("severity") for h in deliver_front.holders_of(qs)], ["P0", "P1", None])
        self.assertEqual(deliver_front.holders_of(qs[:1] + [{"question": "x", "holder": "owner:choose", "severity": "P9"}])[1]["severity"], "P2")
        text = deliver_front.render_open(qs)
        self.assertEqual(text.splitlines()[0], "- 止まる [severity: P0] 担当者: 持ち主（価値で選ぶ）")
        self.assertEqual(text.splitlines()[1], "- 確かめる（元の問い: 738b1a#1） [severity: P1] 担当者: 持ち主（確認してからやる）")
        self.assertEqual(text.splitlines()[2], "- 部署で追う 担当者: 20261018-120448-b6778d")   # 持ち主の問いでなければ書かない
        self.assertEqual(deliver_legacy.open_holders(text), deliver_front.holders_of(qs[:2] + [typing.cast("OpenQuestion", {**qs[2], "severity": None})]))

    def test_the_delivery_check_refuses_a_severity_outside_p0_to_p2(self) -> None:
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

    def test_of_is_only_for_owner_questions_in_a_delivery(self) -> None:
        q = {"question": "選ぶ", "holder": "owner:choose", "of": "738b1a#1"}
        self.assertEqual(deliver_front.front_problems({"open": [q]}, deliver_front.DELIVER_FIELDS), [])
        self.assertIn("of があるが、holder が", deliver_front.front_problems({"open": [{**q, "holder": "20261018-120448-b6778d"}]},
                                                                      deliver_front.DELIVER_FIELDS)[0])
        self.assertIn("of は、元の問い", deliver_front.front_problems({"open": [{**q, "of": "あの問い"}]}, deliver_front.DELIVER_FIELDS)[0])
        self.assertIn("知らないフィールド「of」", deliver_front.front_problems({"title": "t", "open": [q]}, deliver_front.ASK_FIELDS)[0])
        self.assertEqual(deliver_front.front_problems({"open": [{**q, "holder": 5}]}, deliver_front.DELIVER_FIELDS),
                         ["頭書きの open の 1 件目の holder は文字列にする"])   # 文字列でない holder で落ちない

    def test_an_ask_title_comes_from_the_front_matter_or_a_one_line_body(self) -> None:
        self.assertEqual(deliver_front.ask_title_of('+++\ntitle = "題"\n+++\n## 困りごと\n本文'), "題")
        self.assertEqual(deliver_front.ask_title_of("直して"), "直して")
        self.assertIsNone(deliver_front.ask_title_of("## 困りごと\n本文"))
        # 回す側の添え書きは頭書きの後ろに置く（頭書きは本文の頭に残る）
        wrapped = deliver_front.wrap("段取りが回した", '+++\ntitle = "題"\n+++\n## 困りごと\n本文')
        self.assertEqual(deliver_front.ask_title_of(wrapped), "題")
        self.assertIn("段取りが回した\n\n---\n\n## 困りごと", wrapped)
        self.assertEqual(deliver_front.wrap("添え書き", "本文"), "添え書き\n\n---\n\n本文")

    def test_old_summaries_are_still_read_for_the_ledger(self) -> None:
        # 頭書きの無い古い要約（ログに今ある物）は、--todo が holders の無い古い行のために文から読む。前の名前「持ち手」も読む
        # （前の名前は、語の置き換え〔terms.py --fix〕に書き換えられないように字の番号で書く）
        old = "\u6301\u3061\u624b"
        text = f"- 測る。{old}: 割り振り\n- 回した。担当者: 20261018-031120-52e05e"
        self.assertEqual([x["ask"] for x in deliver_legacy.open_holders(text)], [None, "20261018-031120-52e05e"])
        for none in ("なし", "- なし", "ありません", "無し。https://x.example/?a=1"):
            self.assertEqual(deliver_legacy.open_holders(none), [], none)
        self.assertEqual(deliver.unsure_problems({"結論": "直した（要確認）", deliver.OPEN: "要確認。担当者: 割り振り"}),
                         ["「結論」に「要確認」がある。頭書きの [[open]] に移して holder（担当者）を付ける"])

    def test_the_role_reads_holders_as_off_true_or_relay_names(self) -> None:
        path = pathlib.Path(scratch(), "c.toml")
        path.write_text('[[roles]]\nname = "担当"\nholders = ["社長室"]\n[[roles]]\nname = "相談"\nask_holders = true\n'
                        '[[roles]]\nname = "作業"\n', encoding="utf-8")
        got = roleload.load(str(path), path.read_text(encoding="utf-8"))["roles"]
        self.assertEqual((got["担当"]["holders"], got["相談"]["ask_holders"], got["作業"]["holders"]), (["社長室"], [], None))


class Summary(unittest.TestCase):
    def test_headings_and_labels_are_read(self) -> None:
        got = deliver.parse("結論: 直した\n**決め手**：原文 https://x.example\n## 未解決の質問\nなし\n## 補足\n関係ない",
                            deliver.DEFAULT_ITEMS)
        # 決まった項目の外の見出し（補足）も落とさない（タスク番号 6a65a9）
        self.assertEqual(got, {"結論": "直した", "決め手": "原文 https://x.example", "未解決の質問": "なし", "補足": "関係ない"})

    def test_deeper_headings_and_code_blocks_stay_in_the_item_and_english_names_are_read(self) -> None:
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

    def test_check_names_what_is_missing(self) -> None:
        items = {**deliver.parse(deliver_front.front(GOOD)[1], deliver.DEFAULT_ITEMS), deliver.OPEN: deliver_front.render_open([])}
        self.assertEqual(deliver.check(items, ["結論", "決め手", "未解決の質問"]), [])
        self.assertIn("頭書きの open が無い", deliver.check({}, [deliver.OPEN])[0])
        self.assertEqual(deliver.check({**items, "結論": "1\n2\n3\n4"}, ["結論"]), ["結論（3 行を超える）"])
        self.assertEqual(deliver.check({**items, "決め手": "原文だけ"}, ["決め手"]), ["決め手（原典の URL が無い）"])
        self.assertEqual(deliver.check(items, ["ブランチ", "試験"]), ["ブランチ（無いか空）", "試験（無いか空）"])

    def test_the_review_field_is_checked_and_rendered(self) -> None:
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

    def test_the_review_item_is_required_only_when_the_role_lists_it(self) -> None:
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

    def test_required_items_come_from_the_role_or_default(self) -> None:
        self.assertEqual(deliver.required_items(None), list(deliver.DEFAULT_ITEMS))
        self.assertEqual(deliver.required_items(role("サブエージェント")), list(deliver.DEFAULT_ITEMS))
        self.assertEqual(deliver.required_items(role("サブエージェント", deliver=["結論", "差分", "試験"])), ["結論", "差分", "試験"])

    def test_the_former_branch_item_name_is_read_as_the_current_one(self) -> None:
        # 前の名前「枝」の見出しと、会社の形の deliver に残った「枝」は、今の名前「ブランチ」に読む（前の名前は字の番号で書く）
        old = "\u679d"
        got = deliver.parse(f"## 結論\n直した\n## {old}\nfix/a", deliver.DEFAULT_ITEMS)
        self.assertEqual(got, {"結論": "直した", deliver.BRANCH_ITEM: "fix/a"})
        self.assertEqual(deliver.required_items(role("担当", deliver=["結論", old])), ["結論", deliver.BRANCH_ITEM])

    def test_short_text_is_typed_and_long_text_points_at_the_file(self) -> None:
        line = deliver.ask_head(AskId("id1"), "desk", "直して", "/i/id1-ask.md") + deliver.tail(["結論"], "py /p/dispatch.py")
        self.assertTrue(line.startswith("タスクです（タスク番号 id1、desk から）: 直して 終わったら"))
        self.assertIn("py /p/dispatch.py --deliver <要約のファイル>", line)
        line = deliver.ask_head(AskId("id1"), "desk", "一\n二", "/i/id1-ask.md") + deliver.tail(["結論"], "py /p/dispatch.py")
        self.assertIn("/i/id1-ask.md を読んで", line)
        self.assertNotIn("\n", line)


class TypedBox(unittest.TestCase):
    """入力フィールドの、人が打った字（claudex.typed）。薄字（SGR 2）は Claude Code の次の文の候補と空の入力フィールドの例の字で、数えない。"""

    def box(self, inner: str) -> str | None:
        rule = "\x1b[38;2;136;136;136m" + "─" * 20 + "\x1b[0m"
        return claudex.typed(f"上の字\n{rule}\n❯\xa0{inner}\n{rule}\n  足元")

    def test_faint_text_is_not_typed_but_colored_text_is(self) -> None:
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
    def test_department_window_then_matching_mark_then_the_pane_at_ask_time(self) -> None:
        boss_dept = dept_row(session="s-boss", panes=[dept_pane("P9", agent="claude")])
        self.assertEqual(deliver_target.boss_window(Attrs.of({}), SessionId("s-boss"), None, [], [company("a", "/r", boss_dept)]), ("P9", "部署の窓"))
        panes: list[Pane] = [pane_of("P1", agent="claude", cwd="/r/w", agent_session="s-boss"),
                             pane_of("P2", agent="claude", cwd="/r/home", agent_session="s-boss")]
        # herdr は attach の窓に別の会話の印を付けることがある。場所が会話と合うペインだけを使う
        self.assertEqual(deliver_target.boss_window(Attrs.of({}), SessionId("s-boss"), {"cwd": "/r/home"}, panes, []), ("P2", "会話の印"))
        self.assertEqual(deliver_target.boss_window(Attrs.of({"boss-pane": "P1"}), SessionId("s-x"), None, panes, [])[0], "P1")
        pane, why = deliver_target.boss_window(Attrs.of({}), None, None, panes, [])
        self.assertIsNone(pane)
        self.assertIn("分からない", why)

    def test_boss_session_by_name_only_when_it_is_one(self) -> None:
        sessions: dict[str, list[Session]] = {"m": [{"sessionId": SessionId("s1"), "name": "desk", "state": "working"},
                                              {"sessionId": SessionId("s0"), "name": "desk", "state": "done"}]}
        self.assertEqual(deliver_target.boss_session(Attrs.of({"boss": "desk", "boss-account": "m"}), sessions)[0], "s1")
        sessions["m"].append({"sessionId": SessionId("s2"), "name": "desk"})
        self.assertEqual(deliver_target.boss_session(Attrs.of({"boss": "desk", "boss-account": "m"}), sessions), (None, None))
        self.assertEqual(deliver_target.boss_session(Attrs.of({"boss-session": "s2", "boss-account": "m"}), sessions)[0], "s2")

    def test_boss_session_takes_the_current_process_of_a_resumed_session(self) -> None:
        old: Session = {"pid": 1, "startedAt": 100, "sessionId": SessionId("s1"), "name": "desk", "cwd": "/old"}
        new: Session = {"pid": 2, "startedAt": 200, "sessionId": SessionId("s1"), "name": "desk", "cwd": "/new"}
        sessions: dict[str, list[Session]] = {"m": [old, new]}
        self.assertEqual(deliver_target.boss_session(Attrs.of({"boss-session": "s1", "boss-account": "m"}), sessions), ("s1", new))
        # 名前で引くときも、同じ id の 2 件は 1 つの会話に数える
        self.assertEqual(deliver_target.boss_session(Attrs.of({"boss": "desk", "boss-account": "m"}), sessions), ("s1", new))


class StopVerdict(unittest.TestCase):
    ATTRS = {"role": "サブエージェント", "ask": "id1", "session": "s1", "boss": "desk"}

    def test_blocks_only_an_undelivered_ask_in_its_own_conversation_up_to_the_limit(self) -> None:
        self.assertIn("ask id1", given(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of(self.ATTRS), 0, "/d.py")))
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of({}), 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of({"ask": "id1"}), 0, "/d.py"))   # 部署でない
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of({**self.ATTRS, "delivered": "id1"}), 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("other")}, Attrs.of(self.ATTRS), 0, "/d.py"))
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of(self.ATTRS), deliver.STOP_LIMIT, "/d.py"))
        # --wait で人の回答待ちにしたタスクは促さない。前のタスクの印が残っていても、今のタスクは促す
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of({**self.ATTRS, "waiting": "id1"}), 0, "/d.py"))
        self.assertIn("ask id1", given(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of({**self.ATTRS, "waiting": "id0"}), 0, "/d.py")))

    def test_names_the_ask_file_so_a_talk_that_missed_the_ask_can_read_it(self) -> None:
        # 渡した字が会話に届かなくても、差し戻しから本文へたどれる（my_notes のタスク 4bae53）
        inbox = scratch_inbox()
        attrs = {**self.ATTRS, "boss-inbox": inbox}
        self.assertNotIn("The ask's text is at", given(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of(attrs), 0, "/d.py")))   # 本文の無い場所は書かない
        file = os.path.join(inbox, "id1-ask.md")
        pathlib.Path(file).write_text("タスク", encoding="utf-8")
        self.assertIn(f"The ask's text is at {file}", given(deliver.stop_verdict({"session_id": SessionId("s1")}, Attrs.of(attrs), 0, "/d.py")))

    def test_hook_blocks_with_json_then_gives_up_after_the_limit(self) -> None:
        tmp = scratch()
        payload = json.dumps({"session_id": "s1", "cwd": "/w"})
        outs = []
        for _ in range(deliver.STOP_LIMIT + 1):
            out = io.StringIO()
            self.assertEqual(stops.stop_hook(io.StringIO(payload), out, stops.Reads(lambda cwd: Attrs.of(dict(self.ATTRS)), lambda: None), tmp), 0)
            outs.append(out.getvalue())
        self.assertEqual([json.loads(o)["decision"] for o in outs[:-1]], ["block"] * deliver.STOP_LIMIT)
        self.assertEqual(outs[-1], "")

    def test_hook_tells_the_boss_once_when_the_limit_is_used_up(self) -> None:
        # 差し戻しを使い切った部署は、会話を再開させる物が無く知られずに止まった（2026-10-26 の見渡し。タスク番号 3ddd8e）。止まるのは通し、
        # 依頼元の待ち受けへログの知らせを 1 度だけ置く
        tmp, inbox = scratch(), scratch_inbox()
        attrs = {**self.ATTRS, "name": "見渡し", "boss-inbox": inbox}
        payload = json.dumps({"session_id": "s1", "cwd": "/w"})
        outs = []
        for _ in range(deliver.STOP_LIMIT + 2):
            out = io.StringIO()
            stops.stop_hook(io.StringIO(payload), out, stops.Reads(lambda cwd: Attrs.of(dict(attrs)), lambda: 0, company_of=lambda x: "co"), tmp)
            outs.append(out.getvalue())
        self.assertEqual(outs[deliver.STOP_LIMIT:], ["", ""])
        (row,) = deliver.records(inbox)
        self.assertEqual((row["to"], row["kind"]), ("co/desk", wake.NOTE))
        self.assertNotEqual(row["id"], "id1")   # タスク番号で書くと、--todo がそのタスクに足しが来たと数える
        self.assertIn("見渡し はタスク番号 id1 のタスクを結果報告しないまま", given(row["text"]))
        self.assertIn("--note id1 --text", given(row["text"]))   # --note は足しの文（--text か --brief）が無いと止まる
        # 依頼元の受信箱が分からない・会社が分からないときは知らせず、止まるのは通す
        for bad, company in (({**attrs, "boss-inbox": None}, "co"), (attrs, None)):
            tmp = scratch()
            for _ in range(deliver.STOP_LIMIT + 1):
                stops.stop_hook(io.StringIO(payload), io.StringIO(),
                                stops.Reads(lambda cwd: Attrs.of(dict(bad)), lambda: 0, company_of=lambda x: company), tmp)
        self.assertEqual(len(deliver.records(inbox)), 1)

    def test_plugin_hook_runs_orders_stop_and_is_quiet_outside_a_department(self) -> None:
        hooks = json.loads((DISPATCH.parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        (command,) = [h["command"] for g in hooks["Stop"] for h in g["hooks"] if not h.get("asyncRewake") and not h.get("async")]
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/dispatch/orders.py" stop', command)
        plain = scratch()
        p = subprocess.run([sys.executable, str(DISPATCH / "orders.py"), "stop"], input=json.dumps({"cwd": plain}),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_hook_works_only_for_the_talk_the_place_records(self) -> None:
        # 同じ作業場で動くほかの会話（部署の会話が起動した入れ子の claude -p・takt の子など）は、受けたタスクの結果報告を差し戻されない
        # （2026-12-17 の example-app の PR の部署で、takt の子が止まれず約 2 時間進まなかった。タスク 94f04f）
        def stop(sid: str, attrs: Mapping[str, str | None]) -> str:
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps({"session_id": sid, "cwd": "/w"})), out,
                            stops.Reads(lambda cwd: Attrs.of(dict(attrs)), lambda: 0), scratch())
            return out.getvalue()
        self.assertEqual(stop("s-child", self.ATTRS), "")
        self.assertEqual(json.loads(stop("s1", self.ATTRS))["decision"], "block")
        self.assertEqual(json.loads(stop("s-any", {**self.ATTRS, "session": None}))["decision"], "block",
                         "属性に会話の id を書く前は、どの会話も部署の会話と見る")

    def test_hook_does_nothing_outside_a_department(self) -> None:
        out = io.StringIO()
        self.assertEqual(stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"})), out,
                                         stops.Reads(lambda cwd: Attrs.of({}), lambda: None), scratch()), 0)
        self.assertEqual(out.getvalue(), "")

    def test_waiting_for_background_work_is_not_sent_back(self) -> None:
        # ターンを終えて裏の処理（run_in_background の Bash。--land など）を待つ部署は、結果報告を差し戻さない（終われば会話が起きる）。
        # 待っている印を herdr に出すのは tiers の statusline の受け持ちで、このフックは herdr に書かない（herdr を渡す口も無い）
        attrs = {**self.ATTRS, "lifecycle": "persistent", "fresh": "true", "name": "割り振り"}

        def stop(n: int) -> str:
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"})), out,
                            stops.Reads(lambda cwd: Attrs.of(dict(attrs)), lambda: n), scratch())
            return out.getvalue()
        self.assertEqual(stop(1), "")
        self.assertEqual(json.loads(stop(0))["decision"], "block")   # 待ち終えた: 結果報告していなければ差し戻す

    def test_a_running_background_agent_lets_the_turn_end_and_a_finished_one_does_not(self) -> None:
        # 裏で立てたサブエージェント（Agent）は会話のプロセスの子に Bash を残さないので、ps では待っているのが見えず、差し戻された
        # （2026-10-17 の割り振り）。Stop フックの入力の background_tasks が在れば、その running の物で見る
        def stop(payload: Mapping[str, object], shells: Callable[[], int | None] = lambda: 0) -> str:
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w", **payload})), out,
                            stops.Reads(lambda cwd: Attrs.of(dict(self.ATTRS)), shells), scratch())
            return out.getvalue()
        agent = {"id": "a1", "type": "subagent", "status": "running", "agent_type": "convergence-loops:inspector"}
        self.assertEqual(stop({"background_tasks": [agent]}), "")
        self.assertEqual(json.loads(stop({"background_tasks": []}, shells=lambda: 1))["decision"], "block",
                         "一覧が在れば一覧で見る（空なら裏で動く物は無い）")
        self.assertEqual(json.loads(stop({"background_tasks": [{**agent, "status": "completed"}]}))["decision"], "block")
        self.assertEqual(stop({}, shells=lambda: 1), "", "一覧の無い版では裏の Bash を ps で数える")
        self.assertEqual(json.loads(stop({}, shells=lambda: None))["decision"], "block", "動いているのを確かめられなければ差し戻す")
        self.assertIn("you may end the turn", json.loads(stop({"background_tasks": []}))["reason"])

    def test_a_queued_notice_lets_the_turn_end_until_it_is_taken(self) -> None:
        # 裏の処理が最後の答えの最中に終わると、background_tasks からは消え、終わりの知らせは入力の待ち行列に残る（2.1.311 で再現。
        # タスク番号 f1d5c5 の部署はこの間に差し戻しを使い切り、止まった知らせを出された）。知らせが会話を再開させるので差し戻さない
        # （再開しなければ待ち受けが遅れて差し戻す。test_wake_keepalive の Late）

        def rows(*ops: str) -> str:
            return "".join(json.dumps({"type": "queue-operation", "operation": op}) + "\n" for op in ops)

        def stop(*ops: str, head: str = '{"type": "user"}\n', running: Sequence[object] | None = (), shells: Callable[[], int | None] = lambda: 0,
                 attrs: Mapping[str, str | None] | None = None) -> str:
            path = os.path.join(scratch(), "t.jsonl")
            pathlib.Path(path).write_text(head + rows(*ops), encoding="utf-8")
            payload: dict[str, object] = {"session_id": "s1", "cwd": "/w", "transcript_path": path}
            if running is not None:
                payload["background_tasks"] = list(running)
            out = io.StringIO()
            stops.stop_hook(io.StringIO(json.dumps(payload)), out, stops.Reads(lambda cwd: Attrs.of(dict(attrs or self.ATTRS)), shells), scratch())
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
    def test_background_shells_are_the_claude_childs_bash_tool_shells(self) -> None:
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

    def test_stop_shells_ends_only_the_stopped_talks_bash_groups_and_reads_back(self) -> None:
        # 会話を止めても裏の Bash は残る（親は init に替わる）。その会話の TMPDIR を持つシェルの組と、子孫が作った別の組（timeout など）に
        # 合図を送り、全部が止まったかを読み戻す。触らない物: ほかの会話のシェル（コマンドにこの会話の置き場を書いていても）・字だけを
        # 持つシェルでない処理・この処理を起動したシェル（同じ会話の中から打ったとき）
        term, kill9 = [sig for sig, _ in claudex_proc.STOP_SIGNALS]
        got, sent = LeftShells({20: {term}, 22: {term}}).stop()
        self.assertEqual((got, sorted(sent)), ({"stopped": 1, "left": []}, [(20, term), (22, term)]))
        if kill9 != term:   # SIGTERM で終わらない組にだけ SIGKILL を送る
            got, sent = LeftShells({20: {term}, 22: {kill9}}).stop()
            self.assertEqual((got, sent[2:]), ({"stopped": 1, "left": []}, [(22, kill9)]))
        self.assertEqual(LeftShells({20: {term}}).stop()[0], {"stopped": 0, "left": [22]}, "別の組の子が残れば、止めたと数えない")
        self.assertEqual(LeftShells({}).stop()[0], {"stopped": 0, "left": [20, 22]}, "止まらなければ、止めたと言わない")
        self.assertIsNone(LeftShells({20: {term}}, readable=False).stop()[0], "処理の一覧を読めなければ分からない")
        self.assertEqual(LeftShells({20: {term}}).stop(posix=False), (None, []))


class LeftShells:
    """会話を止めた後に残った処理の、ps と kill の偽物。ends_on は {処理の組: 終わる合図の並び}、readable が偽なら ps が落ちる。"""
    MARK = "/jobs/aaaa1111/tmp/tmpdir"
    BASH = "/bin/bash -c source /h/.claude/shell-snapshots/snapshot-bash-1.sh && export TMPDIR=/h/.claude/jobs/{}/tmp/tmpdir && x"
    # 処理の番号: (親, 組, 状態, コマンド)
    PROCS = {20: (1, 20, "S", BASH.format("aaaa1111")), 21: (20, 20, "R", "timeout 60 x"), 22: (21, 22, "R", "python3 long.py"),
             30: (1, 30, "S", BASH.format("bbbb2222") + f" && export TMPDIR=/h/.claude{MARK} && tail -f /h/.claude{MARK}/x"),
             40: (1, 40, "S", f"tail -f /h/.claude{MARK}/x"), 50: (1, 50, "S", BASH.format("aaaa1111")), 51: (50, 50, "S", "python3 dispatch.py")}

    def __init__(self, ends_on: Mapping[int, Container[int]], readable: bool = True) -> None:
        self.ends_on, self.readable, self.procs = ends_on, readable, dict(self.PROCS)
        self.sent: list[tuple[int, int]] = []

    def ps(self, argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        if not self.readable:
            return subprocess.CompletedProcess(argv, 1, "", "")
        full = "pgid=" in argv[-1]   # 無ければ ancestors の問い
        return subprocess.CompletedProcess(argv, 0, "\n".join(
            f"{pid} {parent} {group} {stat} {command}" if full else f"{pid} {parent}"
            for pid, (parent, group, stat, command) in self.procs.items()), "")

    def kill(self, group: int, sig: int) -> None:
        self.sent.append((group, sig))
        if sig in self.ends_on.get(group, ()):
            for pid in [p for p, row in self.procs.items() if row[1] == group]:
                self.procs[pid] = (1, group, "Z", "<defunct>")   # 終わって、まだ拾われていない

    def stop(self, posix: bool = True) -> tuple[StoppedShells | None, list[tuple[int, int]]]:
        """処理 51（この処理）から止める。(結果, 送った合図)。"""
        return claudex_proc.stop_shells(self.MARK, claudex_proc.Hands(self.ps, self.kill, lambda s: None), me=51, posix=posix), self.sent


class AskerRoute(unittest.TestCase):
    """待ち受けの居ない依頼元へ結果報告の知らせを置く先（posts.asker_route）。部署（PR の部署も）は「会社/名前」。役の無い場所・本社の役の
    無い会話・名前の無い部署には待ち受けが張られないので None（タスク番号 7714db。役の無い作業場の場所の鍵は 2026-12-10 に消した）。"""

    def setUp(self) -> None:
        git = GitStub()
        git.common_dir = lambda cwd: "/r/.git"
        git.git_dir = lambda cwd: GitDir(f"/r/.git/worktrees/{os.path.basename(cwd)}")
        self.ports = BarePorts(git=git)

    def company(self, *depts: Department) -> list[Company]:
        return [company("co", "/r", *depts)]

    def test_routes(self) -> None:
        dept = department("/w/dept", attrs={"role": "調べ役", "name": "調べ", "session": "s1"})
        pr_dept = department("/w/pr", attrs={"role": "PR", "name": "#7", "opened": "pr", "session": "s7"})
        plain = department("/w/old", attrs={"opened": "pr"})
        head = department("/r", attrs={"session": "s0"}, head_office=True)
        nameless = department("/w/x", attrs={"role": "調べ役", "session": "s2"})
        companies = self.company(dept, pr_dept, plain, head, nameless)
        got = posts.asker_route(SessionId("s1"), None, companies, self.ports)
        self.assertEqual((given(got).to, given(got).spot.inbox), ("co/調べ", deliver.inbox_of("/r/.git")))
        self.assertEqual(given(posts.asker_route(SessionId("s7"), None, companies, self.ports)).to, "co/#7")
        got = posts.asker_route(SessionId("s9"), {"cwd": "/w/pr"}, companies, self.ports)   # 会話の id で引けなければ、場所で引く
        self.assertEqual(given(got).to, "co/#7")
        self.assertIsNone(posts.asker_route(SessionId("s9"), {"cwd": "/w/old"}, companies, self.ports))   # 役の無い場所
        self.assertIsNone(posts.asker_route(SessionId("s0"), None, companies, self.ports))   # 本社の役の無い会話
        self.assertIsNone(posts.asker_route(SessionId("s9"), {"cwd": "/r"}, companies, self.ports))
        self.assertIsNone(posts.asker_route(SessionId("s2"), None, companies, self.ports))   # 名前の無い部署
        self.assertIsNone(posts.asker_route(SessionId("s9"), None, companies, self.ports))   # 見つからない
        got = posts.asker_route(SessionId("s9"), {"cwd": "/w/pr/src"}, companies, self.ports)   # 作業場の中のフォルダで動く会話も引く
        self.assertEqual(given(got).to, "co/#7")
        self.assertIsNone(posts.asker_route(SessionId("s9"), {"cwd": "/w/prx"}, companies, self.ports))   # 名前の頭が同じだけの別のフォルダ

    def test_post_with_a_listener_on_the_route_does_not_restart(self) -> None:
        # 依頼元の名前（company.boss）と違う宛先に待ち受けが居れば、その待ち受けが渡し、会話を起動し直さない
        inbox = scratch_inbox()
        self.addCleanup(rmtree, inbox)
        dept = department("/w/dept", attrs={"role": "調べ役", "name": "調べ", "session": "s1"})
        route = posts.Route(company("co", "/r"), dept, "co/調べ", wakequeue.Spot(inbox, GitDir("/r/.git/worktrees/dept")))
        with mock.patch.object(wakemark, "listening", return_value={"names": ["co/調べ"]}), \
                mock.patch.object(unstick, "restart_quiet") as restart, mock.patch.object(convos, "revive") as revive, \
                mock.patch.object(convos, "start_reading"):
            self.ports.now = lambda: 100.0
            said = posts.post_to_asker(route, wake.Letter(AskId("a1"), "/x.md", "結果報告です"), PaneId("P1"), convos.Talks((), self.ports, {}), [])
        self.assertEqual(said, "待ち受けが渡す")
        restart.assert_not_called()
        revive.assert_not_called()
        (got,) = [r for r in deliver.records(inbox) if r.get("kind") == "deliver"]
        self.assertEqual(got["to"], "co/調べ")




class OwnVersion(unittest.TestCase):
    """版の番号の無い works-dispatch の版は、置き場（cache/<マーケット>/<プラグイン>/<版>）のフォルダの名前（docs/adr/0078）。"""

    def put(self, *parts: str, version: str | None = None) -> pathlib.Path:
        root = pathlib.Path(scratch(prefix="dispatch-version-")).joinpath(*parts)
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "works-dispatch", "version": version}), encoding="utf-8")
        return root

    def test_in_the_cache_the_version_is_the_folder_name(self) -> None:
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab")), "0123456789ab")

    def test_outside_the_cache_there_is_no_version(self) -> None:
        self.assertIsNone(installed.plugin_version(self.put("src", "claude-plugins", "works-dispatch")))
        self.assertIsNone(installed.plugin_version(self.put("cache", "works-dispatch", "0123456789ab")))   # 1 段浅い所は置き場でない

    def test_a_written_version_wins(self) -> None:
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab", version="1.2.3")), "1.2.3")


if __name__ == "__main__":
    # 試験の偽物が日本語を print するので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
