"""持ち主の TODO のダッシュボード（docs/board.md・docs/specs/2026-12-05-goals-board-design.md の 5・6・8）: タスクの状態（A2A の 5 値）・
目標の木と結んだタスクの木・「要対応」「AI が追っている物」「領域ごとのタスク」「完了」のセクション（射影の turn・tracking・areas・unsorted・done。
ページでは「要対応」、「目標」の目標ごとのまとまり、「領域」の領域ごとのまとまりと「領域未設定」、「完了」に描く。docs/specs/2026-12-06-board-look-design.md・
設計 10）・持ち主の問いと閉じた印・
--settle・/text・待ち受けの Host の照合。ログは一時のフォルダの本物。"""

import argparse
import contextlib
import datetime
import html
import http.client
import http.server
import io
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from . import schemacheck
import board
import boardhttp
import boardsettle
import boardsnap
import boardview
import mdview
import todo
import installed
import deliver_front
from nodes import deliver
from taskcore import ledger
from taskcore import goal as G
from taskcore import area as AR
from taskcore.questions import asking as questions_asking, resolve as questions_resolve, unlinked as questions_unlinked
from taskcore.questions import ACTED, SETTLED, forgotten as questions_forgotten, pick
from taskcore.views import DONE_LIMIT, SCHEMA, TITLE_MAX, files_of

A, B = "20261201-000001-aaaaaa", "20261201-000002-bbbbbb"
D1, D2 = "20261202-000001-111111", "20261202-000002-222222"

G1, G2, G3, G4, G5 = "g-111111", "g-222222", "g-333333", "g-444444", "g-555555"

NOW = time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, -1))   # 手元の時刻の 2026-12-01 の昼。「要対応」の期限の境目は 12-08（今日から 7 日）


def rid(n):
    """タスク番号の形の id（末尾の 6 文字は n の 16 進）。"""
    return f"20261203-{n:06d}-{n:06x}"


def goal(i, at, **kw):
    return {"id": i, "kind": G.GOAL, "at": at, **kw}


def link(n, at, ask_id, gid):
    """タスクを目標に結ぶ行（goal_link）。"""
    return {"id": f"20261205-00000{n}-00000{n}", "kind": G.LINK, "at": at, "ask": ask_id, "goal": gid, "by": "相談"}


R1, R2 = "a-aaaaaa", "a-bbbbbb"


def area(i, at, **kw):
    return {"id": i, "kind": AR.AREA, "at": at, **kw}


def area_link(n, at, ask_id, aid):
    """タスクを領域に結ぶ行（area_link）。"""
    return AR.link_row(f"20261206-00000{n}-00000{n}", at, ask_id, aid, "相談")


GOALS = [goal(G1, 1, title="書類を出す", status="active", due="2026-12-08", summary="メモ", source="owner", by="owner"),
         goal(G2, 2, title="用紙を取る", parent=G1, status="completed", source="owner"),
         goal(G3, 3, title="書いて出す", parent=G1, status="active", due="2026-12-05", source="owner"),
         goal(G4, 4, title="終わった札", status="completed", source="owner", by="owner")]


def ask(i, at, company="co", **kw):
    return {"id": i, "kind": "ask", "at": at, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
            "to": {"company": company, "name": "担当", "path": "/co/dept"}, "file": None, **kw}


def delivered(i, ask_id, at, holders, file=None):
    return {"id": i, "kind": "deliver", "ask": ask_id, "at": at, "from": {"name": "担当"}, "file": file,
            "holders": [{"holder": h, "ask": None} for h in holders]}


def copied(i, ask_id, at, of, file=None, kind=None):
    """上へ写して返した持ち主の問い 1 件の結果報告（[[open]] の of で元の問いを指した物。holders の of は --deliver が束の id に引いた物）。"""
    return {"id": i, "kind": "deliver", "ask": ask_id, "at": at, "from": {"name": "窓口"}, "file": file,
            "holders": [{"holder": kind or CHOOSE, "ask": None, "of": of}]}


def gone(i, at, company="co", **kw):
    """失敗のタスク: 受けた部署が結果報告せずに畳まれた物（タスク 2816d3 から、出したときに断られたタスク〔ask の status failed〕は失敗でなく
    取り消し）。受けた作業場をタスクごとに分け、その作業場を畳んだ retired の行を後に置く。"""
    place = f"/co/gone-{i[-6:]}"
    return [ask(i, at, company=company, to={"company": company, "name": "担当", "path": place}, **kw), retired(at + 0.5, path=place)]


def retired(at, path="/co/dept", status="done"):
    """部署を畳んだ行（--retire。retire.py が書く形）。status kept は畳まずに残した行。"""
    return {"kind": "retired", "at": at, "name": "担当", "path": path, "status": status}


CHOOSE, CONFIRM = deliver.OWNER_KEYS["owner:choose"], deliver.OWNER_KEYS["owner:confirm"]


def run(rows, now=NOW, read=None, **kw):
    """ログの行から --board の射影（boardview.model）。行は ledger.merge で時刻の順にする。"""
    rows = ledger.merge(rows)
    return boardview.model(rows, ledger.build(rows), now=now, read=read or (lambda _: None), **kw)


def ids(entries):
    return [e["id"] for e in entries]


def _walk_asks(entries, out):
    for e in entries:
        out.setdefault(e["id"], e)
        _walk_asks(e.get("children") or [], out)


def _walk_goals(entries, out):
    for g in entries:
        _walk_asks(g.get("asks") or [], out)
        _walk_goals(g.get("children") or [], out)


def asks_of(got):
    """射影の全部のセクションに出たタスクの項目 {タスク番号: 項目}（木の下のタスクも）。"""
    out = {}
    _walk_asks(got["turn"]["asks"], out)
    _walk_goals(got["goals"], out)
    _walk_goals(got["tracking"]["goals"], out)
    for x in got["areas"]:
        _walk_asks(x["asks"], out)
    _walk_asks(got["unsorted"], out)
    _walk_asks([i for i in got["done"]["items"] if i["type"] == "ask"], out)
    return out


def goal_in(entries, gid):
    """目標の項目の並び（子の目標も）から id の物。"""
    for g in entries:
        if g["id"] == gid:
            return g
        hit = goal_in(g.get("children") or [], gid)
        if hit:
            return hit
    return None


def summary_text(questions):
    """受信箱に置く形の要約（頭書きの [[open]] を本文の「未解決の質問」に直した物）。"""
    return f"## 結論\n完了した\n\n## {deliver.OPEN}\n{deliver_front.render_open(questions)}\n"


class Questions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = pathlib.Path(self.tmp.name, "co", ".git", "company", "inbox")
        self.inbox.mkdir(parents=True)

    def summary(self, name, questions):
        """受信箱に置く形の要約（頭書きの [[open]] を本文の「未解決の質問」に直した物）。"""
        p = self.inbox / name
        p.write_text(f"## 結論\n完了した\n\n## {deliver.OPEN}\n{deliver_front.render_open(questions)}\n", encoding="utf-8")
        return str(p)

    def test_owner_questions_are_read_from_the_stored_summary(self):
        f = self.summary("d1.md", [{"question": "A と B のどちらを採るか", "holder": "owner:choose"},
                                   {"question": "部署で追う", "holder": B},
                                   {"question": "出す前に確かめる 担当者: の字を含む問い", "holder": "owner:confirm"}])
        text = pathlib.Path(f).read_text(encoding="utf-8")
        self.assertEqual(boardview.owner_questions_of(text), [("choose", "A と B のどちらを採るか", "P2"),
                                                          ("confirm", "出す前に確かめる 担当者: の字を含む問い", "P2")])

    def test_owner_questions_are_read_from_front_matter_too(self):
        text = '+++\n[[open]]\nquestion = "選ぶ"\nholder = "owner:choose"\n\n[[open]]\nquestion = "x"\nholder = "my_notes"\n+++\n## 結論\nx\n'
        self.assertEqual(boardview.owner_questions_of(text), [("choose", "選ぶ", "P2")])
        text = '+++\n[[open]]\nquestion = "急ぐ"\nholder = "owner:confirm"\nseverity = "P0"\n+++\n## 結論\nx\n'
        self.assertEqual(boardview.owner_questions_of(text), [("confirm", "急ぐ", "P0")])

    def test_the_severity_written_in_the_summary_is_read_back_and_kept_out_of_the_question(self):
        f = self.summary("d1.md", [{"question": "止まっている", "holder": "owner:choose", "severity": "P0"},
                                   {"question": "今日中に [severity: P2] の字を含む", "holder": "owner:confirm", "severity": "P1"},
                                   {"question": "部署で追う", "holder": B, "severity": "P0"},
                                   {"question": "急がない", "holder": "owner:choose"}])
        text = pathlib.Path(f).read_text(encoding="utf-8")
        self.assertIn("- 止まっている [severity: P0] 担当者: 持ち主（価値で選ぶ）", text)
        self.assertEqual(boardview.owner_questions_of(text), [("choose", "止まっている", "P0"),
                                                          ("confirm", "今日中に [severity: P2] の字を含む", "P1"),
                                                          ("choose", "急がない", "P2")])
        line = "- 止まっている [severity: P0] 担当者: 持ち主（価値で選ぶ）"
        self.assertEqual(boardview.holder_at(line), (line.rindex("担当者"), "持ち主（価値で選ぶ）"))   # 札は書かれた字のまま（重大度の札を名前に入れない）

    def test_only_owner_holders_count_and_settled_closes_them(self):
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}, {"question": "二", "holder": "owner:confirm"}])
        rows = ledger.merge([ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM], f1), delivered(D2, B, 3, ["割り振り"]),
                             delivered(D1, A, 2, [CHOOSE, CONFIRM], f1) | {"copy": True}])   # 2 つのログに在る同じ結果報告は 1 度だけ
        view = ledger.build(rows)
        qs = boardview.questions(rows, view)
        self.assertEqual([(q["id"], q["kind"], q["text"], q["company"]) for q in qs],
                         [(f"{D1}#1", "choose", "一", "co"), (f"{D1}#2", "confirm", "二", "co")])
        rows2 = rows + [{"id": "x1", "kind": SETTLED, "at": 5, "deliver": D1, "ask": A, "n": [2]}]
        self.assertEqual([q["settled"] for q in boardview.questions(rows2, view)], [None, 5])
        rows3 = rows2 + [{"id": "x2", "kind": SETTLED, "at": 6, "deliver": D1, "ask": A, "n": None}]
        self.assertEqual([q["settled"] for q in boardview.questions(rows3, view)], [6, 5])

    def test_a_count_that_does_not_match_the_ledger_keeps_the_items_without_text(self):
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}])
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CHOOSE], f1)]
        self.assertEqual([q["text"] for q in boardview.questions(rows, ledger.build(rows))], [None, None])

    def test_failed_deliveries_and_notices_are_skipped(self):
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE]) | {"status": "failed"}, delivered(D2, A, 3, [CHOOSE]) | {"to": "担当"}]
        self.assertEqual(boardview.questions(rows, ledger.build(rows), read=lambda _: None), [])

    def test_pick_by_delivery_or_ask_and_number(self):
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM]), ask(B, 3), delivered(D2, B, 4, [CHOOSE])]
        qs = boardview.questions(rows, ledger.build(rows), read=lambda _: None)
        self.assertEqual([q["id"] for q in pick(qs, "111111")], [f"{D1}#1", f"{D1}#2"])
        self.assertEqual([q["id"] for q in pick(qs, "111111#2")], [f"{D1}#2"])
        self.assertEqual([q["id"] for q in pick(qs, B)], [f"{D2}#1"])   # タスク番号なら、その結果報告の問い
        self.assertEqual(pick(qs, "ffffff"), [])
        self.assertEqual(pick(qs, "#1"), [])


class Copies(unittest.TestCase):
    """上へ写して返した問いと元は 1 つの問い（taskcore.questions.groups）。どこで閉じても全部の画面から消え、回答待ちには 1 か所だけ出る
    （guided-resolver の窓口の結果報告 93beed が、子の結果報告 738b1a・b40d72 の問いを写して返し、写しを閉じても元が残った。タスク 327e3d）。"""

    C1, C2, C3 = rid(201), rid(202), rid(203)        # 子・窓口・相談のタスク（C1 の親が C2、C2 の親が C3）
    E1, E2, E3 = rid(301), rid(302), rid(303)        # それぞれの結果報告

    def rows(self, *more):
        return ledger.merge([ask(self.C3, 1), ask(self.C2, 2, cause=self.C3), ask(self.C1, 3, cause=self.C2),
                             delivered(self.E1, self.C1, 4, [CHOOSE], "/co/.git/company/inbox/e1.md"),
                             copied(self.E2, self.C2, 5, f"{self.E1}#1", "/co/.git/company/inbox/e2.md"), *more])

    def qs(self, rows):
        return boardview.questions(rows, ledger.build(rows), read=lambda _: None)

    def test_a_copy_and_its_original_are_one_question_held_by_the_top_copy(self):
        rows = self.rows()
        (q,) = self.qs(rows)
        self.assertEqual((q["id"], q["ask"], q["deliver"], q["since"]), (f"{self.E1}#1", self.C2, self.E2, 4))
        self.assertEqual([m["deliver"] for m in q["members"]], [self.E1, self.E2])
        got = asks_of(run(rows))
        self.assertEqual(ids(run(rows)["turn"]["asks"]), [self.C2])   # 回答待ちには写しの側の 1 か所だけ
        self.assertEqual(got[self.C1]["own"], "completed")
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])

    def test_settling_the_copy_closes_the_original_and_the_other_way(self):
        for closed in ((self.E2, self.C2), (self.E1, self.C1)):
            rows = self.rows({"id": rid(401), "kind": SETTLED, "at": 9, "deliver": closed[0], "ask": closed[1], "n": None})
            (q,) = self.qs(rows)
            self.assertEqual(q["settled"], 9, closed)
            self.assertEqual(run(rows)["turn"]["asks"], [], closed)
            self.assertNotIn(self.C1, questions_asking(rows), closed)

    def test_a_bundle_takes_the_heaviest_severity_and_old_rows_read_as_p2(self):
        rows = self.rows()
        (q,) = self.qs(rows)
        self.assertEqual(q["severity"], "P2")   # severity の無い古い行
        for row in rows:
            if row["id"] == self.E1:
                row["holders"][0]["severity"] = "P1"
            elif row["id"] == self.E2:
                row["holders"][0]["severity"] = "P0"
        (q,) = self.qs(rows)
        self.assertEqual((q["severity"], [m["severity"] for m in q["members"]]), ("P0", ["P0", "P0"]))
        self.assertEqual(run(rows)["turn"]["asks"][0]["questions"][0]["severity"], "P0")
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])

    def test_three_levels_of_copies_point_at_the_bottom_and_close_together(self):
        rows = self.rows(copied(self.E3, self.C3, 6, f"{self.E1}#1"))
        (q,) = self.qs(rows)
        self.assertEqual((q["ask"], [m["deliver"] for m in q["members"]]), (self.C3, [self.E1, self.E2, self.E3]))
        self.assertEqual(ids(run(rows)["turn"]["asks"]), [self.C3])
        for target in (self.E1, self.E2[-6:], self.C3):   # どの段の番号でも同じ束に当たる
            self.assertEqual([x["id"] for x in pick(self.qs(rows), target)], [f"{self.E1}#1"], target)
        rows = rows + [{"id": rid(402), "kind": SETTLED, "at": 9, "deliver": self.E2, "ask": self.C2, "n": None}]
        self.assertEqual([x["settled"] for x in self.qs(rows)], [9])
        self.assertEqual(run(rows)["turn"]["asks"], [])

    def test_a_copy_whose_original_is_in_an_unread_ledger_still_groups_with_its_siblings(self):
        far = "20261101-000000-ffffff#1"
        rows = ledger.merge([ask(self.C2, 2), ask(self.C3, 1), copied(self.E2, self.C2, 5, far), copied(self.E3, self.C3, 6, far)])
        (q,) = self.qs(rows)
        self.assertEqual((q["id"], q["ask"]), (far, self.C3))

    def test_resolve_follows_a_copy_down_to_its_original(self):
        rows = self.rows()
        self.assertEqual(questions_resolve(rows, f"{self.E2[-6:]}"), (f"{self.E1}#1", None))
        self.assertEqual(questions_resolve(rows, self.C1), (f"{self.E1}#1", None))
        self.assertIn("無い", questions_resolve(rows, "ffffff")[1])
        two = ledger.merge(rows + [delivered(rid(305), rid(205), 7, [CHOOSE, CONFIRM]), ask(rid(205), 6)])
        self.assertIn("#番号で何番目か", questions_resolve(two, rid(305))[1])
        self.assertEqual(questions_resolve(two, rid(305) + "#2"), (rid(305) + "#2", None))

    def test_unlinked_finds_a_childs_open_question_not_pointed_at(self):
        rows = ledger.merge([ask(self.C2, 2), ask(self.C1, 3, cause=self.C2), delivered(self.E1, self.C1, 4, [CHOOSE])])
        (g,) = questions_unlinked(rows, [self.C1], self.C2, set())
        self.assertEqual(g["id"], f"{self.E1}#1")
        self.assertEqual(questions_unlinked(rows, [self.C1], self.C2, {f"{self.E1}#1"}), [])   # of で指した
        settled = rows + [{"id": rid(403), "kind": SETTLED, "at": 5, "deliver": self.E1, "ask": self.C1, "n": None}]
        self.assertEqual(questions_unlinked(settled, [self.C1], self.C2, set()), [])   # 自分で答えて閉じた
        again = self.rows()   # 同じタスクの前の結果報告が指していれば、打ち直し（--again）では指さなくてよい
        self.assertEqual(questions_unlinked(again, [self.C1], self.C2, set()), [])


class States(unittest.TestCase):
    """タスクの状態（設計 5「タスクの状態」）: 入力待ち → 取り消し → 完了 → 失敗 → 作業中 の順に当てる（入力待ちを先にするのは
    タスク 0dace0。--todo の「開いている」と答えをそろえる。docs/specs/2026-12-05-goals-board-design.md）。"""

    def setUp(self):
        self.ids = {k: rid(n) for n, k in enumerate("abcefhijk", 1)}
        x = self.ids
        f = "/s/d.md"
        self.rows = [
            ask(x["a"], 1), {"id": x["a"], "kind": "withdrawn", "at": 2}, delivered(rid(101), x["a"], 3, [CHOOSE], f),
            ask(x["b"], 1), delivered(rid(102), x["b"], 3, [CHOOSE], f),
            ask(x["c"], 1), delivered(rid(103), x["c"], 3, [CHOOSE], f),
            {"id": rid(104), "kind": SETTLED, "at": 4, "deliver": rid(103), "ask": x["c"], "n": None},
            ask(x["e"], 1), {"id": x["e"], "kind": "waiting", "at": 2, "why": "持ち主の答え"},
            ask(x["f"], 1, status="failed"),
            ask(x["h"], 1, status="queued"),
            ask(x["i"], 1),
            ask(x["j"], 1), ask(x["k"], 2), {"id": x["j"], "kind": "forwarded", "at": 3, "child": x["k"]},
        ]
        self.got = run(self.rows, read={f: summary_text([{"question": "一", "holder": "owner:choose"}])}.get)
        self.asks = asks_of(self.got)

    def test_each_ask_gets_one_state_by_the_precedence(self):
        x = self.ids
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": self.rows}, schemacheck.schema("ledger")), [])
        want = {"a": "input_required",    # 閉じていない持ち主の問いが、中止より先（タスク 0dace0）
                "b": "input_required",    # 結果報告が来ても、閉じていない持ち主の問いが在れば入力待ち
                "c": "completed",         # 問いを settled で閉じたら完了
                "e": "input_required",    # 回答待ち（--wait）
                "f": "canceled",          # 出したときに断られた（打った会話が打ち直す。「失敗」に出さない。タスク 2816d3）
                "h": "working", "i": "working",   # 順番待ち・作業中
                "j": "completed"}         # 回して閉じた
        self.assertEqual({k: self.asks[x[k]]["own"] for k in want}, want)
        # 札（state）は木の状態: 回した先 k が作業中の間は、回して閉じた j も作業中と出す（Rollup）。ほかは木の下が無いので自分の状態のまま
        self.assertEqual({k: self.asks[x[k]]["state"] for k in want}, {**want, "j": "working"})

    @staticmethod
    def q(n):
        """結果報告 rid(n) の 1 番目の問い「一」（時刻 3 に届いた物。前に答えた問いも閉じ忘れの疑いも無い）の項目。"""
        return {"id": f"{rid(n)}#1", "deliver": rid(n), "n": 1, "kind": "choose", "severity": "P2", "text": "一", "since": 3, "at": 3,
                "after": None, "forgot": None}

    def test_entries_carry_the_key_and_owner_questions_only_when_input_required(self):
        x = self.asks
        b, c, e = (x[self.ids[k]] for k in "bce")
        self.assertEqual(b["questions"], [self.q(102)])
        self.assertEqual(b["key"], f"{self.ids['b']}:input_required")   # 知らせの鍵はタスク番号と状態（設計 5「知らせ」）
        self.assertEqual(c["questions"], [])   # 閉じた問いは出さない
        self.assertEqual(c["key"], f"{self.ids['c']}:completed")
        self.assertEqual((e["questions"], e["why"]), ([], "持ち主の答え"))
        self.assertEqual(x[self.ids["a"]]["questions"], [self.q(101)])   # 中止しても、閉じていない問いは持ち主に出す

    def test_input_required_asks_are_the_owners_turn(self):
        self.assertEqual(sorted(ids(self.got["turn"]["asks"])), sorted([self.ids["a"], self.ids["b"], self.ids["e"]]))
        for e in self.got["turn"]["asks"]:
            self.assertEqual(e["state"], "input_required")


class Followups(unittest.TestCase):
    """答えた後に同じタスクへ届いた新しい問いと、閉じ忘れの疑い（タスク 1a8c89）。持ち主が SHA の問いに答えた後、同じタスクの別の問いが
    同じ題のカードで出て、答えた問いがまだ待っているように見えた。問いごとに、前に答えた問い（after）と、依頼元が結果報告の後に同じタスクを
    動かしたのに閉じていない疑い（forgot）を付ける。疑いは知らせるだけで閉じない。"""

    T, U = rid(1), rid(2)
    DESK = {"name": "窓口", "session": "s-desk"}

    def deliver_to_desk(self, n, ask_id, at, kind, file):
        """窓口（ask の依頼元）へ返した、持ち主の問い 1 件の結果報告。"""
        return {**delivered(rid(n), ask_id, at, [kind], file), "to": dict(self.DESK)}

    def questions_of(self, rows, texts):
        got = run(rows, read={f: summary_text([{"question": t, "holder": "owner:choose"}]) for f, t in texts.items()}.get)
        return {i: e["questions"] for i, e in asks_of(got).items()}

    def test_a_new_question_after_an_answer_points_at_the_answered_one(self):
        rows = [ask(self.T, 1), self.deliver_to_desk(201, self.T, 3, CHOOSE, "/s/1.md"),
                {"id": rid(202), "kind": SETTLED, "at": 4, "deliver": rid(201), "ask": self.T, "n": None},
                self.deliver_to_desk(203, self.T, 5, CHOOSE, "/s/2.md")]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        (q,) = self.questions_of(rows, {"/s/1.md": "SHA で固めるか", "/s/2.md": "次の版をどう出すか"})[self.T]
        self.assertEqual((q["id"], q["text"], q["at"]), (f"{rid(203)}#1", "次の版をどう出すか", 5))
        self.assertEqual(q["after"], {"id": f"{rid(201)}#1", "text": "SHA で固めるか", "settled": 4})
        self.assertIsNone(q["forgot"])   # 前の問いを閉じたのは --settle で、閉じ忘れではない

    def test_two_open_questions_on_one_ask_are_separate_entries_in_arrival_order(self):
        rows = [ask(self.T, 1), self.deliver_to_desk(211, self.T, 5, CHOOSE, "/s/b.md"),
                self.deliver_to_desk(212, self.T, 3, CHOOSE, "/s/a.md")]
        qs = self.questions_of(rows, {"/s/a.md": "先", "/s/b.md": "後"})[self.T]
        self.assertEqual([(q["text"], q["after"]) for q in qs], [("先", None), ("後", None)])   # 前の問いが閉じていなければ after は無い

    def test_the_asker_moving_the_ask_after_the_question_flags_a_forgotten_settle(self):
        base = [ask(self.T, 1), self.deliver_to_desk(221, self.T, 3, CHOOSE, None)]
        follow = ask(self.U, 6, cause=self.T)   # ask の依頼元は窓口（ask の from）
        cases = {"ask": follow,
                 "for": {"id": rid(222), "kind": "deliver", "ask": rid(9), "for": self.T, "at": 6, "from": dict(self.DESK),
                         "to": {"name": "相談"}, "file": None},
                 "note": {"id": rid(223), "kind": "note", "ask": self.T[-6:], "at": 6, "from": dict(self.DESK), "text": "足し"}}
        for how, row in cases.items():
            rows = base + [row]
            self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [], how)
            (q,) = self.questions_of(rows, {})[self.T]
            self.assertEqual(q["forgot"], {"how": how, "what": ACTED[how], "id": row["id"], "at": 6}, how)
            self.assertIn(how, ACTED)   # 画面と --todo が出す訳が在る

    def test_moves_that_do_not_count_leave_no_flag(self):
        base = [ask(self.T, 1), self.deliver_to_desk(231, self.T, 3, CHOOSE, None)]
        others = {"before": ask(self.U, 2, cause=self.T),                                       # 結果報告より前
                  "failed": ask(self.U, 6, cause=self.T, status="failed"),                      # 断られた
                  "someone else": {**ask(self.U, 6, cause=self.T), "from": {"name": "相談"}},   # 結果報告を受けていない会話
                  "other ask": ask(self.U, 6, cause=rid(9))}                                    # 別のタスク
        for why, row in others.items():
            (q,) = self.questions_of(base + [row], {})[self.T]
            self.assertIsNone(q["forgot"], why)
        settled = base + [ask(self.U, 6, cause=self.T),
                          {"id": rid(232), "kind": SETTLED, "at": 7, "deliver": rid(231), "ask": self.T, "n": None}]
        self.assertEqual(questions_forgotten(settled), {})   # 閉じた問いは疑わない
        self.assertEqual(len(questions_forgotten(base + [ask(self.U, 6, cause=self.T)])), 1)   # 疑いは知らせるだけで、閉じない
        self.assertIn(self.T, questions_asking(base + [ask(self.U, 6, cause=self.T)]))

    def test_a_same_named_desk_of_another_company_is_not_the_asker(self):
        here = {**self.deliver_to_desk(251, self.T, 3, CHOOSE, None), "to": {**self.DESK, "company": "a"}}
        other = {**ask(self.U, 6, cause=self.T), "from": {"name": "窓口", "company": "b"}}
        self.assertEqual(questions_forgotten([ask(self.T, 1), here, other]), {})
        same = {**other, "from": {"name": "窓口", "company": "a"}}
        self.assertEqual(len(questions_forgotten([ask(self.T, 1), here, same])), 1)

    def test_a_new_question_points_at_the_last_answer_before_it(self):
        rows = [ask(self.T, 1), self.deliver_to_desk(261, self.T, 2, CHOOSE, "/s/1.md"),
                self.deliver_to_desk(262, self.T, 3, CHOOSE, "/s/2.md"),
                {"id": rid(263), "kind": SETTLED, "at": 5, "deliver": rid(262), "ask": self.T, "n": None},
                {"id": rid(264), "kind": SETTLED, "at": 4, "deliver": rid(261), "ask": self.T, "n": None},
                self.deliver_to_desk(265, self.T, 6, CHOOSE, "/s/3.md")]
        (q,) = self.questions_of(rows, {"/s/1.md": "一", "/s/2.md": "二", "/s/3.md": "三"})[self.T]
        self.assertEqual((q["text"], q["after"]["id"]), ("三", f"{rid(262)}#1"))   # 一番遅く閉じた問い

    def test_todo_notes_a_forgotten_settle_with_the_command_to_close_it(self):
        rows = [ask(self.T, 1), self.deliver_to_desk(241, self.T, 3, CHOOSE, None), ask(self.U, 6, cause=self.T)]
        q = f"{rid(241)}#1"
        self.assertEqual(todo.forgotten(rows), [f"持ち主の問い {q}（タスク番号 {self.T}）は、依頼元が結果報告の後に{ACTED['ask']}"
                                                f"（{self.U}）のに閉じていない（答えたなら --settle {q} で閉じる）"])
        self.assertEqual(todo.forgotten(rows[:2]), [])


class Entry(unittest.TestCase):
    def test_an_ask_entry_has_the_fields_the_page_needs(self):
        long = "長い題" * 60
        i = "/c/.git/company/inbox/"   # /text が出すのは受信箱の中のファイルだけ（files_of）
        rows = [ask(A, 1, company="other", title="調べ直し", file=i + "a.md"), delivered(D1, A, 2, [], file=i + "d1.md"),
                ask(B, 3, title=long)]
        got = run(rows)
        e = asks_of(got)[A]
        self.assertEqual((e["id"], e["title"], e["state"], e["company"], e["updated"], e["key"]),
                         (A, "調べ直し", "completed", "other", 2, f"{A}:completed"))
        self.assertEqual([(f["kind"], f["id"], f["path"]) for f in e["files"]], [("ask", A, i + "a.md"), ("deliver", D1, i + "d1.md")])
        short = asks_of(got)[B]["title"]
        self.assertTrue(long.startswith(short) and 0 < len(short) <= TITLE_MAX, short)   # 短い題
        self.assertEqual(asks_of(got)[B]["files"], [])


class Retired(unittest.TestCase):
    """タスクを受けた部署が結果報告せずに畳まれたタスクは失敗（設計 5「タスクの状態」の 4）。受けた作業場（ask の to.path・handed の place・
    その場で受けた taken の by.place の最後の物）と retired の行の path を照合する。"""

    def state(self, rows):
        return asks_of(run(rows))[A]["state"]

    def test_retired_after_receiving_without_delivery_fails(self):
        self.assertEqual(self.state([ask(A, 1), retired(5)]), "failed")
        self.assertEqual(self.state([ask(A, 1), retired(5, path="/co/dept/")]), "failed")   # パスの書き方の差（末尾の /）は同じ場所

    def test_other_retired_rows_do_not_fail_the_ask(self):
        self.assertEqual(self.state([retired(0.5), ask(A, 1)]), "working")                   # 受ける前に畳んだ部署
        self.assertEqual(self.state([ask(A, 1), retired(5, status="kept")]), "working")      # 畳まずに残した
        self.assertEqual(self.state([ask(A, 1), retired(5, path="/co/other")]), "working")   # 別の部署
        self.assertEqual(self.state([ask(A, 1), delivered(D1, A, 3, []), retired(5)]), "completed")   # 結果報告の後に畳んだ

    def test_the_place_handed_or_taken_later_is_matched(self):
        handed = {"id": A, "kind": "handed", "at": 2, "place": "/co/dept2"}
        self.assertEqual(self.state([ask(A, 1, status="queued"), handed, retired(3, path="/co/dept2")]), "failed")
        self.assertEqual(self.state([ask(A, 1, status="queued"), handed, retired(3)]), "working")   # 渡した先は dept2
        taken = {"id": A, "kind": "taken", "at": 2, "to": {"name": "担当"}, "by": {"place": "/co/dept3"}}
        self.assertEqual(self.state([ask(A, 1, status="queued"), taken, retired(3, path="/co/dept3")]), "failed")


class Trees(unittest.TestCase):
    """目標に結んだタスク（goal_link の行）は、その目標の項目の下に、タスクの木（子と続き）付きで出る（設計 1 goal_link・5 の 2）。"""

    def test_linked_asks_hang_under_their_goal_with_their_tree(self):
        C, E = rid(3), rid(4)
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G3), ask(B, 6) | {"cause": A}, ask(C, 7), ask(E, 8),
                        link(2, 9, C, G4), delivered(rid(9), C, 10, [])]
        got = run(rows)
        self.assertEqual(ids(got["goals"]), [G1])   # 閉じた目標（G4）は「目標」のセクションに出さない
        g1 = got["goals"][0]
        self.assertEqual(g1["asks"], [])
        self.assertEqual(ids(g1["children"]), [G3, G2])   # 子の目標は全部の状態。並びは期限の在る物が先（G.sort_key）
        g3 = g1["children"][0]
        self.assertEqual(ids(g3["asks"]), [A])   # 子の目標に結んだタスクは、親でなくその子の目標の下
        self.assertEqual(ids(g3["asks"][0]["children"]), [B])
        self.assertEqual(g3["children"], [])   # 目標は 2 段まで
        self.assertEqual(ids(got["unsorted"]), [E])   # 結んでいないルートのタスクだけ
        done = {(i["type"], i["id"]) for i in got["done"]["items"]}
        self.assertTrue({("goal", G4), ("goal", G2), ("ask", C)} <= done, done)

    def test_a_child_linked_to_another_goal_goes_there(self):
        rows = GOALS + [goal(G5, 4.5, title="別の目標", source="owner", by="owner"), ask(A, 5), link(1, 5.5, A, G1),
                        ask(B, 6) | {"cause": A}, link(2, 6.5, B, G5)]
        got = run(rows)
        g1, g5 = goal_in(got["goals"], G1), goal_in(got["goals"], G5)
        self.assertEqual(ids(g1["asks"]), [A])
        self.assertEqual(g1["asks"][0]["children"], [])   # 子の自分の結びが、親のタスクからの木より先（2 度出さない）
        self.assertEqual(ids(g5["asks"]), [B])

    def test_a_linked_child_on_the_same_goal_stays_under_its_parent(self):
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G1), ask(B, 6) | {"cause": A}, link(2, 6.5, B, G1)]
        g1 = goal_in(run(rows)["goals"], G1)
        self.assertEqual(ids(g1["asks"]), [A])
        self.assertEqual(ids(g1["asks"][0]["children"]), [B])

    def test_a_loop_through_follows_stops(self):
        # B は A の子で、B の結果報告の未解決の質問の担当者が A（B の続きが A）: 木が輪になっても、たどったタスクで止める
        back = {"id": D1, "kind": "deliver", "ask": B, "at": 7, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": A, "ask": A}]}
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G1), ask(B, 6) | {"cause": A}, back]
        got = run(rows)
        a = goal_in(got["goals"], G1)["asks"][0]
        self.assertEqual(ids(a["children"]), [B])
        self.assertEqual(a["children"][0]["children"], [])
        json.dumps(got, ensure_ascii=False)


class Goals(unittest.TestCase):
    def test_owner_goals_are_ordered_and_carry_the_latest_update(self):
        X, Y, Z, W, P, Q, R = (f"g-{n:06x}" for n in range(0xa00001, 0xa00008))
        rows = [goal(W, 0.5, title="w", source="owner"),
                goal(X, 1, title="x", source="owner", order=2, momentum="at_risk", momentum_note="案が未決のまま 3 日"),
                goal(Y, 2, title="y", source="owner", order=1),
                goal(Z, 3, title="z", source="owner", due="2026-12-03"),
                goal(P, 4, title="p", source="owner", status="paused"),
                goal(Q, 5, title="q", source="owner", status="completed"),
                goal(R, 6, title="r", source="ai"),
                {"id": rid(201), "kind": G.UPDATE, "goal": X, "at": 7, "summary": "一つ目", "by": "相談"},
                {"id": rid(202), "kind": G.UPDATE, "goal": X, "at": 8, "summary": "二つ目", "by": "相談"}]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        got = run(rows)
        self.assertEqual(ids(got["goals"]), [Y, X, Z, W, P])   # order → due → 立てた順。閉じた物と AI の物は出さない
        x = goal_in(got["goals"], X)
        self.assertEqual((x["title"], x["status"], x["momentum"], x["momentum_note"], x["source"]),
                         ("x", "active", "at_risk", "案が未決のまま 3 日", "owner"))
        self.assertEqual(x["latest_update"]["summary"], "二つ目")
        self.assertIsNone(goal_in(got["goals"], Y)["latest_update"])
        self.assertEqual((got["tracking"]["count"], ids(got["tracking"]["goals"])), (1, [R]))


class Turn(unittest.TestCase):
    """「要対応」（設計 5 の「欄」の 1）: 入力待ちのタスク・期限が 7 日以内か過ぎた開いている持ち主の目標・目標に上げる候補。"""

    def test_owner_goals_due_within_seven_days_or_overdue(self):
        T = [f"g-{n:06x}" for n in range(0xb00001, 0xb00008)]
        rows = [goal(T[0], 1, source="owner", due="2026-12-08"),                    # ちょうど 7 日後
                goal(T[1], 2, source="owner", due="2026-12-09"),                    # 8 日後
                goal(T[2], 3, source="owner", due="2026-11-20"),                    # 過ぎた
                goal(T[3], 4, source="owner", due="2026-12-02", status="completed"),
                goal(T[4], 5, source="owner"),                                      # 期限なし
                goal(T[5], 6, source="owner", parent=T[4], due="2026-12-04"),       # 子の目標も入る
                goal(T[6], 7, source="ai", due="2026-12-02")]                       # AI の物は入らない
        got = run(rows)
        self.assertEqual(sorted(ids(got["turn"]["goals"])), sorted([T[0], T[2], T[5]]))

    def test_input_required_asks_from_a_goal_or_none(self):
        C = rid(3)
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G1), {"id": A, "kind": "waiting", "at": 6, "why": "答え"},
                        ask(B, 7), {"id": B, "kind": "waiting", "at": 8, "why": "答え", "parked": True},
                        ask(C, 9), link(2, 9.5, C, G1), delivered(D1, C, 10, [])]
        got = run(rows)
        self.assertEqual(sorted(ids(got["turn"]["asks"])), sorted([A, B]))
        self.assertEqual(ids(goal_in(got["goals"], G1)["asks"]), [A, C])   # 目標の木にも出る
        self.assertEqual(ids(got["unsorted"]), [B])

    def test_promotion_candidates_are_ai_goals_with_three_asks_or_more(self):
        P1, P2, P3, O1 = "g-c00001", "g-c00002", "g-c00003", "g-c00004"
        rows = [goal(P1, 1, title="三件", source="ai"), goal(P2, 2, title="二件", source="ai"),
                goal(P3, 3, title="閉じた", source="ai", status="completed"), goal(O1, 4, title="持ち主", source="owner")]
        n = 10
        for gid, count in ((P1, 3), (P2, 2), (P3, 3), (O1, 3)):
            root = rid(n)
            rows += [ask(root, n), link(n // 10, n + 0.5, root, gid)]
            for k in range(1, count):
                rows.append(ask(rid(n + k), n + k) | {"cause": root})
            n += 10
        got = run(rows)
        self.assertEqual([(p["id"], p["count"]) for p in got["turn"]["promote"]], [(P1, 3)])
        self.assertEqual((got["tracking"]["count"], sorted(ids(got["tracking"]["goals"]))), (2, sorted([P1, P2])))


class Heads(unittest.TestCase):
    """目標の木に出ないタスクの木の頭（領域の無いログでは、みな unsorted に出る。領域で束ねるのは Areas）。"""

    def test_unlinked_roots_that_are_not_completed_or_canceled_newest_first(self):
        E, F, H, I, K, L = (rid(n) for n in range(1, 7))
        R = rid(7)
        rows = GOALS + [ask(E, 8), *gone(F, 9), ask(H, 3), {"id": H, "kind": "withdrawn", "at": 4},
                        ask(I, 5), delivered(D1, I, 6, []), ask(K, 10) | {"cause": E}, ask(L, 11), link(1, 11.5, L, G1),
                        ask(R, 12, status="failed")]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [F, E])   # 失敗は残す。子（K）と結んだタスク（L）と、出したときに断られたタスク（R）は出さない
        self.assertEqual(ids(got["unsorted"][1]["children"]), [K])
        self.assertEqual(asks_of(got)[R]["state"], "canceled")   # 断られたタスクは取り消しで「完了」の側に出る（タスク 2816d3）
        self.assertIn(R, ids(got["done"]["items"]))

    def test_open_asks_under_a_closed_top_goal_move_to_the_heads(self):
        E, F, H = (rid(n) for n in range(1, 4))
        rows = GOALS + [ask(E, 8), link(1, 8.5, E, G4), ask(F, 9), link(2, 9.5, F, G2), ask(H, 10), link(3, 10.5, H, G4),
                        delivered(D1, H, 11, [])]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [E])   # 閉じた一番上（G4）のタスクは単発に出る。完了（H）は出さない
        self.assertNotIn(E, {a["id"] for g in got["goals"] for a in g["asks"]})
        self.assertIn(F, asks_of(got))   # 閉じた子の目標（G2）でも、一番上（G1）が開いていれば木に出る
        self.assertNotIn(F, ids(got["unsorted"]))

    def test_the_tree_of_an_ask_moved_to_the_heads_keeps_its_children(self):
        E, K, M, N = (rid(n) for n in range(1, 5))
        rows = GOALS + [ask(E, 8), link(1, 8.5, E, G4), ask(K, 9) | {"cause": E},
                        ask(M, 10), link(2, 10.5, M, G3), ask(N, 11) | {"cause": M}, link(3, 11.5, N, G4)]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [N, E])   # 開いた目標（G3）のタスクの子でも、閉じた目標（G4）に結んだ N は単発の頭に出る
        self.assertEqual(ids(got["unsorted"][1]["children"]), [K])   # 閉じた目標から移したタスクの子は、その木に付いて出る

    def test_a_finished_ask_with_a_moving_child_stays_the_head(self):
        E, K = rid(1), rid(2)
        got = run(GOALS + [ask(E, 8), delivered(D1, E, 9, []), ask(K, 10) | {"cause": E}])
        self.assertEqual(ids(got["unsorted"]), [E])   # 結果報告の来た E も、下の K が動いている間は木の頭に出し、K を木に付ける
        self.assertEqual(ids(got["unsorted"][0]["children"]), [K])
        self.assertEqual(got["unsorted"][0]["state"], "working")

    def test_a_moving_ask_under_a_finished_one_in_a_closed_goal_becomes_a_head(self):
        E, K = rid(1), rid(2)
        got = run(GOALS + [ask(E, 8), link(1, 8.5, E, G1), delivered(D1, E, 9, []), ask(K, 10) | {"cause": E}, link(2, 10.5, K, G4)])
        self.assertEqual(ids(got["unsorted"]), [K])   # 親が開いた目標の木に出て、K だけが閉じた目標に結ばれていれば、K を頭に出す
        self.assertEqual(goal_in(got["goals"], G1)["asks"][0]["state"], "working")   # 親の札は、目標をまたいでも下から繰り上げる

    def test_a_moving_ask_below_a_finished_one_under_a_moving_root_is_drawn_once(self):
        A_, B_, C_ = rid(1), rid(2), rid(3)
        got = run(GOALS + [ask(A_, 8), ask(B_, 9) | {"cause": A_}, delivered(D1, B_, 10, []), ask(C_, 11) | {"cause": B_}])
        self.assertEqual(ids(got["unsorted"]), [A_])   # C は A の木の中（完了した B の下）に 1 度だけ出て、頭には出ない
        self.assertEqual(ids(got["unsorted"][0]["children"][0]["children"]), [C_])


class Areas(unittest.TestCase):
    """目標の木に出ないタスクの木の頭を、領域（設計 10）ごとに束ねる。領域はタスクの木で子へ広がり、領域へ移した目標に結んだタスクは移した先に入る。"""

    def test_heads_are_grouped_by_area_in_order_and_the_rest_stay_unsorted(self):
        E, F, H, K = (rid(n) for n in range(1, 5))
        rows = GOALS + [area(R1, 1, title="仕組み", summary="ツール", status="active"), area(R2, 2, title="ノート", order=1, status="active"),
                        ask(E, 8), area_link(1, 8.5, E, R1), ask(K, 9) | {"cause": E},
                        ask(F, 10), area_link(2, 10.5, F, R2), ask(H, 11)]
        got = run(rows)
        self.assertEqual([x["id"] for x in got["areas"]], [R2, R1])   # order の有る方が上
        self.assertEqual((got["areas"][1]["title"], got["areas"][1]["summary"], got["areas"][1]["status"]), ("仕組み", "ツール", "active"))
        self.assertEqual([ids(x["asks"]) for x in got["areas"]], [[F], [E]])
        self.assertEqual(ids(got["areas"][1]["asks"][0]["children"]), [K])
        self.assertEqual(ids(got["unsorted"]), [H])
        found = asks_of(got)
        self.assertEqual((found[E]["area"], found[K]["area"], found[F]["area"], found[H]["area"]), ("仕組み", "仕組み", "ノート", None))

    def test_asks_of_a_goal_moved_to_an_area_go_to_that_area(self):
        E, F = rid(1), rid(2)
        rows = GOALS + [area(R1, 1, title="仕組み", status="active"), goal(G5, 2, title="仕組みの直し", source="ai", status="active"),
                        ask(E, 8), link(1, 8.5, E, G5), ask(F, 9), link(2, 9.5, F, G1), area_link(3, 9.6, F, R1),
                        goal(G5, 10, moved_to=R1)]
        got = run(rows)
        self.assertIsNone(goal_in(got["tracking"]["goals"], G5))   # 移した目標は目標の一覧から消える
        self.assertEqual(ids(got["areas"][0]["asks"]), [E])
        self.assertIn(F, ids(goal_in(got["goals"], G1)["asks"]))   # 目標に結んだタスクは目標の木に出る（領域の札だけ付く）
        self.assertEqual(asks_of(got)[F]["area"], "仕組み")
        self.assertEqual(got["unsorted"], [])

    def test_active_areas_stay_listed_without_moving_asks_and_carry_the_last_finished_one(self):
        E, F = rid(1), rid(2)   # 毎日のレビューのような続けてやる仕事: その日のタスクが済んでも、領域は一覧から消えない（タスク fc2a90）
        rows = GOALS + [area(R1, 1, title="毎日のレビュー", status="active"), area(R2, 2, title="畳んだ領域", status="archived"),
                        ask(E, 8, title="昨日のレビュー"), area_link(1, 8.5, E, R1), delivered(rid(5), E, 9, []),
                        ask(F, 10, title="今日のレビュー"), area_link(2, 10.5, F, R1), delivered(rid(6), F, 11, [])]
        got = run(rows)
        self.assertEqual([x["id"] for x in got["areas"]], [R1])   # 動いているタスクの無い archived の領域は出さない
        self.assertEqual(got["areas"][0]["asks"], [])
        self.assertEqual((got["areas"][0]["last_done"]["id"], got["areas"][0]["last_done"]["title"]), (F, "今日のレビュー"))   # 一番遅く閉じた物
        self.assertIsNone(run(GOALS + [area(R1, 1, title="空の領域", status="active")])["areas"][0]["last_done"])

    def test_ai_goals_carry_their_done_when(self):
        got = run(GOALS + [goal(G5, 2, title="領域を入れる", source="ai", status="active", done_when="main に入る")])
        self.assertEqual(goal_in(got["tracking"]["goals"], G5)["done_when"], "main に入る")


class Rollup(unittest.TestCase):
    """木の状態（設計 5「木の状態」。タスク c4776f）: 自分は完了・取り消しでも、木の下（子と続き。孫から先も）に完了・取り消しでないタスクが
    在れば、札（項目の state）は下の状態を入力待ち → 作業中 → 失敗 の順で繰り上げ、「完了」に入れない。自分の状態は own に残す。"""

    def setUp(self):
        self.P, self.C, self.K, self.F = rid(1), rid(2), rid(3), rid(4)

    def entry(self, got, i):
        return asks_of(got)[i]

    def test_a_delivered_parent_with_a_working_child_is_working_and_not_done(self):
        P, C = self.P, self.C
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, delivered(D1, P, 3, [])])
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"], e["key"]), ("working", "completed", {"working": 1}, f"{P}:working"))
        self.assertNotIn(P, {i["id"] for i in got["done"]["items"]})
        self.assertEqual(ids(got["unsorted"]), [P])
        self.assertEqual(self.entry(got, C)["below"], {})   # 自分が完了でないタスクは繰り上げない

    def test_a_parent_whose_children_are_all_finished_is_done_at_the_last_close(self):
        P, C, K = self.P, self.C, self.K
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, ask(K, 3) | {"cause": P}, delivered(D1, P, 4, []),
                   delivered(D2, C, 5, []), {"id": K, "kind": "withdrawn", "at": 6}])
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"], e["key"]), ("completed", "completed", {}, f"{P}:completed"))
        self.assertEqual(got["unsorted"], [])
        at = {i["id"]: i["at"] for i in got["done"]["items"]}
        self.assertEqual((at[P], at[C]), (6, 5))   # 「完了」の並びの時刻は、木の中で一番遅く閉じた時刻（P は取り消しの K の 6）

    def test_a_child_waiting_for_the_owner_lifts_the_parent_but_only_the_child_is_the_owners_turn(self):
        P, C, K = self.P, self.C, self.K
        f = "/s/d.md"
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, ask(K, 3) | {"cause": P}, delivered(D1, P, 4, []),
                   delivered(D2, C, 5, [CHOOSE], f)], read={f: summary_text([{"question": "どちら", "holder": "owner:choose"}])}.get)
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"]), ("input_required", "completed", {"input_required": 1, "working": 1}))
        self.assertEqual(e["questions"], [])   # 問いは子の項目に付ける
        self.assertEqual(ids(got["turn"]["asks"]), [C])   # 「要対応」は自分が入力待ちの子だけ
        self.assertEqual([(q["kind"], q["text"]) for q in self.entry(got, C)["questions"]], [("choose", "どちら")])

    def test_two_levels_and_follows_lift_every_finished_ask_above_the_moving_one(self):
        P, C, K, F = self.P, self.C, self.K, self.F
        # P の子 C、C の子 K（作業中）。P の結果報告の未解決の質問の担当者にしたタスク F（続き）は失敗
        back = {"id": D1, "kind": "deliver", "ask": P, "at": 6, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": F, "ask": F}]}
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, ask(K, 3) | {"cause": C}, *gone(F, 4),
                   delivered(D2, C, 5, []), back])
        p, c = self.entry(got, P), self.entry(got, C)
        self.assertEqual((p["state"], p["below"]), ("working", {"working": 1, "failed": 1}))   # 作業中が失敗より先
        self.assertEqual((c["state"], c["own"], c["below"]), ("working", "completed", {"working": 1}))
        self.assertEqual(ids(got["unsorted"]), [P])
        self.assertEqual(ids(got["unsorted"][0]["children"]), [C, F])
        self.assertEqual(ids(got["unsorted"][0]["children"][0]["children"]), [K])
        self.assertEqual(got["done"]["items"], [])

    def test_a_canceled_parent_or_only_failed_children_are_lifted_too(self):
        P, C, K, F = self.P, self.C, self.K, self.F
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, {"id": P, "kind": "withdrawn", "at": 3},
                   ask(K, 4), *gone(F, 5, cause=K), delivered(D1, K, 6, [])])
        self.assertEqual((self.entry(got, P)["state"], self.entry(got, P)["own"]), ("working", "canceled"))
        self.assertEqual((self.entry(got, K)["state"], self.entry(got, K)["below"]), ("failed", {"failed": 1}))
        self.assertEqual(got["done"]["items"], [])

    def test_a_loop_through_follows_ends(self):
        P, C = self.P, self.C
        back = {"id": D2, "kind": "deliver", "ask": C, "at": 4, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": P, "ask": P}]}
        got = run([ask(P, 1), ask(C, 2) | {"cause": P}, delivered(D1, P, 3, []), back])
        self.assertEqual((self.entry(got, P)["state"], self.entry(got, C)["state"]), ("completed", "completed"))


class Done(unittest.TestCase):
    def test_done_is_newest_first_capped_and_counts_all(self):
        n = DONE_LIMIT + 1
        rows = []
        for k in range(n):
            i = rid(k + 1)
            rows += [ask(i, 100 + 2 * k), delivered(rid(1000 + k), i, 101 + 2 * k, [])]
        Q, R = "g-d00001", "g-d00002"
        drop = rid(999)
        rows += [goal(Q, 1, title="q", source="owner"), goal(Q, 1000, status="completed"),
                 goal(R, 1, title="r", source="ai"), goal(R, 50, status="retired"),
                 ask(drop, 1500), {"id": drop, "kind": "withdrawn", "at": 2000}]
        got = run(rows)
        items = got["done"]["items"]
        self.assertEqual(got["done"]["total"], n + 3)   # 切る前の全件
        self.assertEqual(len(items), DONE_LIMIT)
        self.assertEqual([(i["type"], i["id"]) for i in items[:3]], [("ask", drop), ("goal", Q), ("ask", rid(n))])
        self.assertEqual(items[0]["key"], f"{drop}:canceled")
        self.assertEqual(items[2]["key"], f"{rid(n)}:completed")
        self.assertNotIn(("goal", R), {(i["type"], i["id"]) for i in items})   # 一番古い物（retired の R）から切る


class Model(unittest.TestCase):
    def test_the_sections_are_json_and_todo_md_is_not_read(self):
        rows = GOALS + [ask(A, 1), delivered(D1, A, 2, [CHOOSE])]
        got = run(rows, inboxes=["/x/co/.git/company/inbox"], notes=["注記"])
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.assertTrue({"schema", "made", "turn", "goals", "tracking", "areas", "unsorted", "done", "inbox", "inboxes", "notes"} <= set(got), set(got))
        self.assertNotIn("single", got)   # 「目標なし」の箱はやめた（設計 10）
        self.assertEqual(got["schema"], SCHEMA)
        self.assertEqual(got["made"], NOW)
        self.assertEqual(set(got["turn"]), {"asks", "goals", "promote"})
        self.assertEqual(got["inboxes"], [{"path": "/x/co/.git/company/inbox", "company": "co"}])
        self.assertEqual(got["notes"], ["注記"])
        self.assertNotIn("items", got)   # 古いカードと列の形は返さない
        json.dumps(got, ensure_ascii=False)   # そのままページへ流せる

    def test_the_old_card_projection_is_gone(self):
        for name in ("cards_of", "card_asks", "waits", "done_events"):
            self.assertFalse(hasattr(boardview, name), name)   # 置き換えた古い射影は残さない


class Inbox(unittest.TestCase):
    """お知らせ（射影の inbox。docs/specs/2026-12-06-board-look-design.md の 10。タスク 390056）: 回答待ち（自分の状態）と完了（木の全部）の
    出来事を、7 日より新しい物だけ新しい順に。束ねは目標の一番上の題か領域の題。完了には結果報告の結論の 1 行、回答待ちには問いの字。"""

    F = "/c/.git/company/inbox/"   # 本文と要約は受信箱の中のファイル（files_of が出す物だけ）

    def test_waits_and_completions_of_the_last_week_come_newest_first_with_group_and_note(self):
        H, day, f = 3600, 86400, self.F
        x = {k: rid(n) for n, k in enumerate(["old", "done", "wait", "work", "drop", "goal"], 900)}
        rows = [area(R1, NOW - 9 * day, title="工場", status="active"),
                goal(G1, NOW - 9 * day, title="書類を出す", status="active", source="owner", by="owner"),
                goal(G2, NOW - 9 * day, title="用紙を取る", parent=G1, status="active", source="owner"),
                ask(x["old"], NOW - 9 * day, title="古い完了"), delivered(rid(990), x["old"], NOW - 8 * day, []),
                ask(x["done"], NOW - 5 * H, title="新しい完了", file=f + "a.md"), area_link(1, NOW - 5 * H, x["done"], R1),
                delivered(rid(991), x["done"], NOW - 4 * H, [], file=f + "d.md"),
                ask(x["wait"], NOW - 3 * H, title="待ち"), delivered(rid(992), x["wait"], NOW - 2 * H, [CHOOSE], file=f + "q.md"),
                ask(x["work"], NOW - 3 * H, title="作業中"),
                ask(x["drop"], NOW - 3 * H, title="取り消し"), {"id": x["drop"], "kind": "withdrawn", "at": NOW - 2 * H},
                ask(x["goal"], NOW - 3 * H, title="目標の下"), link(1, NOW - 3 * H, x["goal"], G2),
                delivered(rid(993), x["goal"], NOW - H, [])]
        texts = {f + "d.md": '+++\ntitle = "x"\n+++\n## 結論\n\n- お知らせの受信箱を作った。\n- 2 行目\n\n## 決め手\nhttps://example.com/\n',
                 f + "q.md": summary_text([{"question": "A と B のどちらを採るか", "holder": "owner:choose"}])}
        got = run(rows, read=texts.get)["inbox"]
        # 8 日前の完了・作業中・取り消しは入らない。新しい順
        self.assertEqual([(i["id"], i["kind"]) for i in got],
                         [(x["goal"], "completed"), (x["wait"], "input_required"), (x["done"], "completed")])
        by = {i["id"]: i for i in got}
        self.assertEqual((by[x["done"]]["note"], by[x["done"]]["group"]), ("お知らせの受信箱を作った。", "工場"))   # 結論の頭の 1 行と領域
        self.assertEqual((by[x["goal"]]["note"], by[x["goal"]]["group"]), (None, "書類を出す"))   # 子の目標のタスクは一番上の目標で束ねる
        self.assertEqual(by[x["wait"]]["note"], "A と B のどちらを採るか")
        self.assertEqual(by[x["done"]]["key"], f"{x['done']}:completed")
        self.assertTrue(by[x["wait"]]["key"].startswith(f"{x['wait']}:input_required:"), by[x["wait"]]["key"])
        self.assertEqual((by[x["wait"]]["title"], by[x["wait"]]["at"]), ("待ち", NOW - 2 * H))

    def test_a_new_question_on_the_same_ask_is_a_new_notice(self):
        f = self.F
        rows = [ask(A, NOW - 300, title="問いの在るタスク"), delivered(D1, A, NOW - 200, [CHOOSE], file=f + "1.md")]
        texts = {f + "1.md": summary_text([{"question": "前の問い", "holder": "owner:choose"}]),
                 f + "2.md": summary_text([{"question": "後の問い", "holder": "owner:choose"}])}
        first = run(rows, read=texts.get)["inbox"]
        later = run(rows + [delivered(D2, A, NOW - 100, [CHOOSE], file=f + "2.md")], read=texts.get)["inbox"]
        self.assertEqual((len(first), len(later)), (1, 1))
        self.assertNotEqual(first[0]["key"], later[0]["key"])   # ページは別のお知らせとして未読に出す
        self.assertEqual(later[0]["note"], "後の問い")

    def test_a_long_question_is_cut_to_one_line(self):
        # 問いは千字を超える物も在る。お知らせの行に添えるのは、空白を詰めて 120 字まで（タスク 6fb9fb。前は全文を出し、1 件で画面が埋まった）
        long = "長い問い。" * 60 + "\n\n次の段落"
        rows = [ask(A, NOW - 300, title="長い問いのタスク"), delivered(D1, A, NOW - 200, [CHOOSE], file=self.F + "1.md")]
        texts = {self.F + "1.md": summary_text([{"question": long, "holder": "owner:choose"}])}
        note = run(rows, read=texts.get)["inbox"][0]["note"]
        self.assertEqual(len(note), 120)
        self.assertRegex(note, r"^長い問い。長い問い。.*…$")
        self.assertNotIn("\n", note)

    def test_the_gist_is_the_first_line_of_the_conclusion(self):
        self.assertEqual(boardview.gist_of("## 結論\n\n1. 直した。\n2. 次\n## 決め手\nx\n"), "直した。")
        self.assertEqual(boardview.gist_of("結論: 行の頭の札で書いた\n\n## 決め手\nx\n"), "行の頭の札で書いた")
        self.assertIsNone(boardview.gist_of("## 決め手\nx\n"))   # 結論が無い
        self.assertIsNone(boardview.gist_of('+++\ntitle = \n+++\n## 結論\nx\n'))   # 頭書きが読めない


class Version(unittest.TestCase):
    """版の番号の無いボードの版は、置き場（cache/<マーケット>/<プラグイン>/<版>）のフォルダの名前（installed.plugin_version の読み方）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def put(self, *parts):
        root = pathlib.Path(self.tmp.name).joinpath(*parts)
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text('{"name": "works-dispatch"}', encoding="utf-8")
        return str(root)

    def test_in_the_cache_the_version_is_the_folder_name(self):
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab")), "0123456789ab")

    def test_outside_the_cache_there_is_no_version(self):
        self.assertIsNone(installed.plugin_version(self.put("src", "claude-plugins", "works-dispatch")))
        self.assertIsNone(installed.plugin_version(self.put("cache", "works-dispatch", "0123456789ab")))   # 1 段浅い所は置き場でない


class Files(unittest.TestCase):
    """/text が出してよいファイル（ログの行の file だけ。設計 6・8）。"""

    def test_files_of_takes_the_brief_and_the_summaries_from_ledger_rows(self):
        i = "/c/.git/company/inbox/"
        rows = ledger.merge([ask(A, 1, file=i + "a.md"), delivered(D1, A, 2, [], file=i + "d1.md"),
                             delivered(D2, A, 3, [], file=i + "d2.md") | {"status": "failed"},
                             {"id": A, "kind": "deliver", "ask": A, "to": "窓口", "at": 4, "file": i + "notice.md"},
                             ask(A, 1, file=i + "a.md") | {"copy": True}, ask(B, 5)])
        got = files_of(rows)
        self.assertEqual([(f["kind"], f["id"], f["path"]) for f in got[A]], [("ask", A, i + "a.md"), ("deliver", D1, i + "d1.md")])
        self.assertFalse(got.get(B))
        # パネルの頭に出す「依頼元 → 宛先」。名前の無い形（宛先の無い結果報告）は None
        self.assertEqual([(f["from"], f["to"]) for f in got[A]], [("窓口", "担当"), ("担当", None)])

    def test_files_outside_a_company_inbox_are_not_served(self):
        rows = ledger.merge([ask(A, 1, file="/home/me/.ssh/id_ed25519"), delivered(D1, A, 2, [], file="/c/.git/company/inbox/d1.md")])
        self.assertEqual([f["id"] for f in files_of(rows)[A]], [D1])   # 崩れた行の file でも受信箱の外は出さない
        rows = ledger.merge([ask(A, 1, file="/x/company/inbox/../../etc/passwd")])
        self.assertFalse(files_of(rows).get(A))   # .. で受信箱の外へ抜ける物も出さない


class HolderAt(unittest.TestCase):
    """boardview.holder_at: 結果報告の未解決の質問の箇条の末尾の「担当者: 名前」を、deliver_legacy.HOLDER_RE で読む（本文のパネルの担当者の札）。"""

    def test_reads_the_last_holder_at_the_end_of_the_line(self):
        line = "- 担当者: の字を含む問い 担当者: owner:choose"
        self.assertEqual(boardview.holder_at(line), (line.rindex("担当者"), "owner:choose"))
        self.assertEqual(boardview.holder_at("- 問い 担当者：相談 "), (5, "相談"))

    def test_text_after_the_name_or_no_holder_is_none(self):
        for line in ("- 担当者: 相談。続きの文", "- 担当者の無い項目", "- 問い 担当者: "):
            self.assertIsNone(boardview.holder_at(line), line)


class SnapshotText(unittest.TestCase):
    """Snapshot.text: タスク番号の本文と結果報告を、ログの行の file から読む。ログが変われば同じ Snapshot が新しい中身を返す。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = pathlib.Path(self.tmp.name, "co", ".git", "company", "inbox")
        self.inbox.mkdir(parents=True)
        self.secret = pathlib.Path(self.tmp.name, "secret.md")
        self.secret.write_text("ログに無いファイル", encoding="utf-8")
        a, d1 = self.inbox / "a.md", self.inbox / "d1.md"
        a.write_text("タスクの本文", encoding="utf-8")
        d1.write_text("結果報告", encoding="utf-8")
        for r in (ask(A, 1, file=str(a)), delivered(D1, A, 2, [], file=str(d1)), ask(B, 3, file=str(self.inbox / "missing.md"))):
            deliver.log(str(self.inbox), r)
        self.snap = boardsnap.Snapshot([str(self.inbox)], lambda cwd: None, now=lambda: NOW)
        self.snap.build()

    def test_text_returns_the_ledger_files_of_the_receipt(self):
        got = json.loads(self.snap.text(A))
        self.assertEqual(got["id"], A)
        self.assertEqual([(t["kind"], t["id"], t["text"]) for t in got["texts"]], [("ask", A, "タスクの本文"), ("deliver", D1, "結果報告")])
        # プレビューの HTML（mdview.render）も一緒に返す。字はそのままの text に残す
        self.assertEqual([t["html"] for t in got["texts"]], ['<div class="md"><p>タスクの本文</p></div>', '<div class="md"><p>結果報告</p></div>'])
        # セクションに分けた形（mdview.outline）も返す。パネルの頭の結論・未解決の質問の札はこれで描く
        self.assertEqual([t["outline"]["sections"][0]["html"] for t in got["texts"]], ["<p>タスクの本文</p>", "<p>結果報告</p>"])

    def test_unknown_receipts_paths_and_unreadable_files_are_none(self):
        for key in (B, "ffffff", "", "../secret.md", str(self.secret), "a.md"):
            self.assertIsNone(self.snap.text(key), key)

    def test_a_new_delivery_is_served_by_the_same_snapshot(self):
        d2 = self.inbox / "d2.md"
        d2.write_text("二つ目の要約", encoding="utf-8")
        deliver.log(str(self.inbox), delivered(D2, A, 4, [], file=str(d2)))
        got = json.loads(self.snap.text(A))
        self.assertEqual([t["id"] for t in got["texts"]], [A, D1, D2])


class Settle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name, "co")
        self.inbox = self.root / ".git" / "company" / "inbox"
        self.inbox.mkdir(parents=True)
        self.now = 1000.0
        common = str(self.root / ".git")
        self.ports = types.SimpleNamespace(git=types.SimpleNamespace(common_dir=lambda cwd: common if str(cwd).startswith(str(self.root)) else None),
                                           env={}, now=lambda: self.now)
        patch = mock.patch.object(boardsettle.chat, "session_of", lambda env: "s1")
        patch.start()
        self.addCleanup(patch.stop)
        f = str(self.inbox / "d1.md")
        for r in (ask(A, 1), delivered(D1, A, 100, [CHOOSE, CONFIRM], f), ask(B, 3), delivered(D2, B, 900, [CHOOSE], f)):
            deliver.log(str(self.inbox), r)

    def call(self, **kw):
        a = argparse.Namespace(**{"settle": None, "before": None, "text": None, "dry_run": False, "copies": False, **kw})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = boardsettle.settle(a, self.ports, str(self.root))
        return rc, buf.getvalue()

    def settled(self):
        return [r for r in deliver.records(str(self.inbox)) if r.get("kind") == SETTLED]

    def test_one_question_then_the_rest(self):
        rc, out = self.call(settle=["111111#2"], text="決めた")
        self.assertEqual(rc, 0, out)
        got = self.settled()
        self.assertEqual([(r["deliver"], r["ask"], r["n"], r["why"]) for r in got], [(D1, A, [2], "決めた")])
        rows = deliver.records(str(self.inbox))
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.assertIn("もう閉じている", self.call(settle=["111111#2"])[1])
        self.call(settle=[A])
        self.assertEqual([r["n"] for r in self.settled()], [[2], [1]])

    def test_before_closes_the_old_backlog_and_dry_run_writes_nothing(self):
        self.now = 2000.0
        with mock.patch.object(boardsettle.remind, "parse_on", lambda text: 500.0):
            rc, out = self.call(settle=[], before="2026-12-01", dry_run=True)
            self.assertEqual(rc, 0, out)
            self.assertIn("全 2 件", out)
            self.assertEqual(self.settled(), [])
            self.call(settle=[], before="2026-12-01")
        got = self.settled()
        self.assertEqual([(r["deliver"], r["n"]) for r in got], [(D1, None)])   # 結果報告の問いを全部閉じるなら n は無し
        self.assertNotIn("why", got[0])

    def copies(self):
        """子 C1 の結果報告 E1 の問いを、窓口 C2（E2）と相談 C3（E3）が of で写して上へ返した 3 段。E1 は別の会社の受信箱に在る。"""
        other = pathlib.Path(self.tmp.name, "other", ".git", "company", "inbox")
        other.mkdir(parents=True)
        C1, C2, C3, E1, E2, E3 = rid(201), rid(202), rid(203), rid(301), rid(302), rid(303)
        deliver.log(str(other), ask(C1, 10, company="other"))   # 向こうのログ（--settle は元の結果報告の在る受信箱に書く）
        for r in (ask(C3, 10), ask(C2, 11, cause=C3), ask(C1, 12, cause=C2, company="other"),
                  delivered(E1, C1, 200, [CHOOSE], str(other / "e1.md")),
                  copied(E2, C2, 300, f"{E1}#1", str(self.inbox / "e2.md")), copied(E3, C3, 400, f"{E1}#1", str(self.inbox / "e3.md"))):
            deliver.log(str(self.inbox), r)
        return other, (E1, E2, E3), (C1, C2, C3)

    def test_settling_any_copy_closes_the_original_and_every_copy(self):
        other, (E1, E2, E3), _ = self.copies()
        rc, out = self.call(settle=[E2[-6:]], text="写しで答えた")
        self.assertEqual(rc, 0, out)
        self.assertIn("写しと元を一緒に閉じた", out)
        self.assertEqual(sorted((r["deliver"], r["n"], r["why"]) for r in self.settled()), [(E2, None, "写しで答えた"), (E3, None, "写しで答えた")])
        there = [r for r in deliver.records(str(other)) if r.get("kind") == SETTLED]
        self.assertEqual([(r["deliver"], r["n"]) for r in there], [(E1, None)])
        self.assertIn("もう閉じている", self.call(settle=[E1])[1])
        self.assertIn("もう閉じている", self.call(settle=[E3])[1])

    def test_settling_the_original_closes_the_copies(self):
        other, (E1, E2, E3), (C1, _, _) = self.copies()
        rc, out = self.call(settle=[C1])
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(r["deliver"] for r in self.settled()), [E2, E3])
        self.assertEqual([r["deliver"] for r in deliver.records(str(other)) if r.get("kind") == SETTLED], [E1])

    def test_copies_closes_the_open_original_of_an_answered_copy(self):
        """of の無かった頃の写し: 窓口 C2 が子 C1 の問いを指さずに写して返し（E2）、持ち主が E2 を閉じた。元の E1 が開いたまま残る。"""
        C1, C2, E1, E2, E4 = rid(211), rid(212), rid(311), rid(312), rid(314)
        for r in (ask(C2, 10), ask(C1, 11, cause=C2), delivered(E1, C1, 200, [CHOOSE]), delivered(E2, C2, 300, [CONFIRM]),
                  {"id": rid(401), "kind": SETTLED, "at": 350, "deliver": E2, "ask": C2, "n": None},
                  delivered(E4, C1, 500, [CHOOSE])):   # 写しの後に届いた子の問いは写しでない（拾わない）
            deliver.log(str(self.inbox), r)
        rc, out = self.call(settle=[], copies=True, dry_run=True)
        self.assertEqual(rc, 0, out)
        self.assertIn(E1, out)
        self.assertNotIn(E4, out)
        self.assertIn("全 1 件", out)
        self.assertEqual([r["deliver"] for r in self.settled()], [E2])
        self.call(settle=[], copies=True)
        got = [r for r in self.settled() if r["deliver"] != E2]
        self.assertEqual([(r["deliver"], r["n"], r["why"]) for r in got], [(E1, None, boardsettle.COPIES_WHY.format(E2))])
        self.assertIn("閉じる問いは無い", self.call(settle=[], copies=True)[1])

    def test_copies_leaves_an_open_copy_made_with_of_after_the_answered_delivery(self):
        """C2 の E2 を閉じた後に、C2 が子 C1 の問いを of で写して E5 で返した（まだ開いている）。--copies は拾わない。"""
        C1, C2, E1, E2, E5 = rid(221), rid(222), rid(321), rid(322), rid(325)
        for r in (ask(C2, 10), ask(C1, 11, cause=C2), delivered(E1, C1, 200, [CHOOSE]), delivered(E2, C2, 300, [CONFIRM]),
                  {"id": rid(402), "kind": SETTLED, "at": 350, "deliver": E2, "ask": C2, "n": None},
                  copied(E5, C2, 500, f"{E1}#1")):
            deliver.log(str(self.inbox), r)
        self.assertIn("閉じる問いは無い", self.call(settle=[], copies=True)[1])

    def test_it_refuses_unknown_targets_and_missing_arguments(self):
        self.assertEqual(self.call(settle=["ffffff"])[0], 2)
        self.assertEqual(self.call(settle=[])[0], 2)
        self.assertEqual(self.call(settle=[], before="来週")[0], 2)
        self.assertEqual(self.settled(), [])


class Server(unittest.TestCase):
    """待ち受けは手元の名前（Host が localhost・127.0.0.1・::1）の要求だけに答える（DNS rebinding を断る）。/text も同じ守りの下。"""

    def setUp(self):
        self.asked = []

        def text(i):
            self.asked.append(i)
            return b'{"id": "x"}' if i == A else None
        snap = types.SimpleNamespace(fresh=lambda: (b'{"schema": 1}', 1), text=text, notifier=None)   # 通知の無いボード（/health が読む）
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), boardhttp.handler(snap, b"<html></html>"))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, host):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host)
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_local_hosts_are_served_and_others_refused(self):
        port = self.server.server_address[1]
        for host in (f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}", "localhost"):
            self.assertEqual(self.get("/data", host), (200, b'{"schema": 1}'), host)
        self.assertEqual(self.get("/data", f"evil.example:{port}")[0], 403)
        self.assertEqual(self.get("/data", "")[0], 403)
        status, body = self.get("/health", "localhost")
        self.assertEqual((status, json.loads(body)["app"]), (200, boardhttp.APP))
        self.assertEqual(self.get("/nothing", "localhost")[0], 404)

    def test_text_answers_only_receipts_the_snapshot_knows(self):
        self.assertEqual(self.get(f"/text?id={A}", "localhost"), (200, b'{"id": "x"}'))
        self.assertIn(A, self.asked)   # タスク番号をそのまま引く（パスには直さない）
        self.assertEqual(self.get("/text?id=../../etc/passwd", "localhost")[0], 404)
        self.assertEqual(self.get("/text?id=%2Fetc%2Fpasswd", "localhost")[0], 404)
        self.assertEqual(self.get("/text", "localhost")[0], 404)
        before = list(self.asked)
        self.assertEqual(self.get(f"/text?id={A}", "evil.example")[0], 403)
        self.assertEqual(self.asked, before)   # 断った要求では読まない


NODE = shutil.which("node")
HARNESS = pathlib.Path(__file__).with_name("board_page.js")
# ページの画面の言葉（docs/board.md の「画面の言葉」）。射影の turn は「要対応」、unsorted は「領域」の最後の「領域未設定」、done は「完了」の
# 表示に描く
TURN_HEAD, UNSORTED_HEAD, DONE_HEAD, MORE = "要対応", "領域未設定", "完了", "さらに表示"
BANNER, INBOX_EMPTY = "新しいお知らせ", "お知らせはありません"
INBOX_STATE, VIEW_STATE = "works-dispatch-board:inbox", "works-dispatch-board:view"
STATE_LABELS = {"working": "進行中", "input_required": "回答待ち", "completed": "完了", "canceled": "中止", "failed": "失敗"}


def browse(data, updates=(), permission="granted", storage=None, texts=None, click=None):
    """templates/board.html のスクリプトを偽のブラウザー（tests/board_page.js）で動かす。data は /data と、つないだ直後の SSE の
    update で届く JSON、updates はその後に届く update の並び。返す物は board_page.js の頭のコメントのとおり。"""
    with tempfile.TemporaryDirectory() as tmp:
        sc = pathlib.Path(tmp, "scenario.json")
        sc.write_text(json.dumps({"data": data, "updates": list(updates), "permission": permission, "storage": storage or {},
                                  "texts": texts or {}, "click": click}, ensure_ascii=False), encoding="utf-8")
        p = subprocess.run([NODE, str(HARNESS), board.PAGE, str(sc)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"node が止まった: {p.stderr}")
    return json.loads(p.stdout)


def html_writes(got, step=None):
    return "\n".join(w["value"] for w in got["writes"] if w["kind"] == "html" and (step is None or w["step"] == step))


def shown(got, step=None):
    """ページが書いた字（HTML はタグを除いて実体参照を戻す）を書いた順につないだ物。step を渡せばその回に書いた物だけ。"""
    parts = []
    for w in got["writes"]:
        if step is not None and w["step"] != step:
            continue
        parts.append(html.unescape(re.sub(r"<[^>]*>", " ", w["value"])) if w["kind"] == "html" else w["value"])
    return "\n".join(parts)


def last_render(got):
    """一番新しく描き直した回の字（「要対応」の見出しを含む最後の回）。"""
    steps = sorted({w["step"] for w in got["writes"]}, reverse=True)
    for s in steps:
        text = shown(got, s)
        if TURN_HEAD in text:   # 見出しの字は変数で比べる（tests/value-rules.py の rule3 は定数だけを数える）
            return s, text
    raise AssertionError("「要対応」の見出しを描いていない")


def projected(rows, now=None, read=None):
    """ログの行 → ページに届く JSON（boardview.model をそのまま JSON に通した物）。"""
    return json.loads(json.dumps(run(rows, now=now or NOW, read=read), ensure_ascii=False))


class PageFile(unittest.TestCase):
    """ページは 1 枚で完結し（外のファイル・CDN を読まない）、読むだけ（書き込む要求を出さない）。設計 6 と依頼の 5・6。"""

    def setUp(self):
        self.text = pathlib.Path(board.PAGE).read_text(encoding="utf-8")

    def test_the_page_loads_nothing_from_outside(self):
        refs = re.findall(r"""\b(?:src|href)\s*=\s*["']?([^"'\s>]+)""", self.text, re.I)
        self.assertEqual([r for r in refs if not r.startswith(("#", "data:image/"))], [])   # script・link・img で外を読まない（絵の data URI はページの中）
        self.assertEqual(re.findall(r"@import|\burl\(\s*['\"]?(?!data:)[^)]", self.text), [])   # CSS でも読まない
        self.assertEqual(re.findall(r"\bimport\s*\(|\bimportScripts\s*\(", self.text), [])

    def test_the_page_sends_no_writing_requests(self):
        self.assertEqual(re.findall(r"""method\s*:\s*["'`]\s*(?!get\b)\w+""", self.text, re.I), [])   # fetch は GET だけ
        self.assertEqual(re.findall(r"<form\b|\bsendBeacon\s*\(|\bXMLHttpRequest\b|\bWebSocket\b", self.text, re.I), [])

    def test_the_chip_base_rule_is_written_once(self):
        # 札（.chip）の土台の決まりは 1 つだけ。本文のパネルの担当者の札は .items の中に絞る。前は後に書いた .chip の決まりが
        # 行の札（領域・重大度・サブタスクの数）まで「回答待ち」と同じ紫にした（タスク a74425）
        self.assertEqual(len(re.findall(r"^\s*\.chip\s*\{", self.text, re.M)), 1)


@unittest.skipUnless(NODE, "node が無い")
class Page(unittest.TestCase):
    """ページのスクリプトを、boardview.model の JSON で偽のブラウザーの中で動かす（設計 5「欄」「知らせ」・6 の見本・依頼の 1〜5）。
    描き方は HTML の文字列でも createElement でもよいが、畳んだセクションの中身も描いておく（details などで畳む）前提で見る。"""

    def setUp(self):
        today = datetime.date.today()
        self.due = {k: (today + datetime.timedelta(days=d)).isoformat() for k, d in (("far", 30), ("soon", 3), ("over", -3))}
        self.ids = {k: rid(n) for n, k in enumerate(["work", "wait", "done", "drop", "fail", "kid", "solo", "aiask"], 300)}
        x, f = self.ids, "/s/d.md"
        self.G = {k: f"g-{n:06x}" for n, k in enumerate(["far", "soon", "over", "child", "ai"], 0xd00001)}
        g = self.G
        self.rows = [
            goal(g["far"], 1, title="遠い期限の目標", source="owner", order=1, due=self.due["far"], momentum="at_risk",
                 momentum_note="案が未決のまま 3 日"),
            goal(g["soon"], 2, title="近い期限の目標", source="owner", order=2, due=self.due["soon"]),
            goal(g["over"], 3, title="過ぎた期限の目標", source="owner", order=3, due=self.due["over"]),
            goal(g["child"], 4, title="子の目標の題", source="owner", parent=g["far"]),
            goal(g["ai"], 5, title="AI の目標の題", source="ai"),
            {"id": rid(390), "kind": G.UPDATE, "goal": g["far"], "at": 6, "summary": "手土産の案を 2 つに絞った", "by": "相談"},
            ask(x["work"], 10, company="co-work", title="作業中のタスク"), link(1, 10.5, x["work"], g["far"]),
            ask(x["kid"], 11, company="co-kid", title="子のタスク") | {"cause": x["work"]},
            ask(x["wait"], 12, company="co-wait", title="入力待ちのタスク"), delivered(rid(391), x["wait"], 13, [CHOOSE], f),
            link(2, 12.5, x["wait"], g["far"]),
            ask(x["done"], 14, company="co-done", title="完了のタスク"), delivered(rid(392), x["done"], 15, []),
            ask(x["drop"], 16, company="co-drop", title="取り消しのタスク"), {"id": x["drop"], "kind": "withdrawn", "at": 17},
            *gone(x["fail"], 18, company="co-fail", title="失敗のタスク"),
            ask(x["solo"], 19, company="co-solo", title="単発の作業中"),
            ask(x["aiask"], 20, company="co-ai", title="AI の目標のタスク"), link(3, 20.5, x["aiask"], g["ai"]),
        ]
        self.read = {f: summary_text([{"question": "A と B のどちらを採るか", "holder": "owner:choose"}])}.get
        self.data = projected(self.rows, now=time.time(), read=self.read)

    def test_the_page_runs_on_the_projection_without_errors_and_listens_to_events(self):
        got = browse(self.data)
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["navigations"], [])   # 別のページへ移らない
        self.assertGreaterEqual(got["eventSources"], 1)   # 自動の描き直しは EventSource で受ける
        self.assertEqual({r["method"] for r in got["requests"]} - {"GET"}, set())

    def test_sections_come_in_the_design_order_with_counts(self):
        _, text = last_render(browse(self.data))
        tn = len(self.data["turn"]["asks"]) + len(self.data["turn"]["goals"]) + len(self.data["turn"]["promote"])
        self.assertEqual((tn, self.data["tracking"]["count"], len(self.data["unsorted"]), self.data["areas"]), (3, 1, 2, []))   # 下の件数の前提
        pos = {}
        for head in (TURN_HEAD, UNSORTED_HEAD, DONE_HEAD):
            m = re.search(re.escape(head) + r"\D{0,20}?(\d+)", text[pos.get(UNSORTED_HEAD, 0):] if head == DONE_HEAD else text)
            self.assertIsNotNone(m, head)
            pos[head] = m.start() + (pos[UNSORTED_HEAD] if head == DONE_HEAD else 0)
            want = {TURN_HEAD: tn, UNSORTED_HEAD: 2, DONE_HEAD: self.data["done"]["total"]}[head]
            self.assertEqual(int(m.group(1)), want, head)   # 見出しに件数（「完了」は「領域未設定」より後の、完了の表示の見出し）
        # 「目標」の表示: あなたの目標・AI の目標を同じ並びに置き、その後の「領域」の表示の最後に「領域未設定」（目標は「要対応」にも出るので最後の所）
        goals_at = text.rfind(self.data["goals"][0]["title"])
        ai_at = text.rfind(self.data["tracking"]["goals"][0]["title"])
        self.assertLess(pos[TURN_HEAD], goals_at)
        self.assertLess(goals_at, ai_at)
        self.assertLess(ai_at, pos[UNSORTED_HEAD])
        self.assertLess(pos[UNSORTED_HEAD], pos[DONE_HEAD])

    def test_area_groups_come_in_the_areas_view_after_the_ai_goals_and_before_unsorted(self):
        rows = self.rows + [area(R1, 30, title="領域の題", summary="領域の要約", status="active"),
                            area_link(4, 30.5, self.ids["solo"], R1)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual((len(data["areas"]), len(data["unsorted"])), (1, 1))   # 下の並びの前提
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        area_at = text.rfind("領域の題")
        self.assertLess(text.rfind(data["tracking"]["goals"][0]["title"]), area_at)
        self.assertLess(area_at, text.rfind(UNSORTED_HEAD))
        self.assertIn("領域の要約", text)
        self.assertEqual(re.findall(r'data-tab="(\w+)"', html_writes(got, last_render(got)[0]))[-4:], ["turn", "goals", "areas", "done"])   # 上の帯に「領域」の表示
        self.assertLess(text.rfind("領域の題"), text.rfind(data["done"]["items"][0]["title"]))   # 「領域」の表示は「完了」の表示の前

    def test_an_area_without_moving_asks_shows_that_and_the_last_finished_ask(self):
        rows = self.rows + [area(R1, 30, title="毎日のレビュー", status="active"), area_link(4, 30.5, self.ids["done"], R1)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual((data["areas"][0]["asks"], data["areas"][0]["last_done"]["id"]), ([], self.ids["done"]))   # 下の前提
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        at = text.find("毎日のレビュー")   # 「領域」の表示の見出し（「完了」の表示の行にも領域の札で出るので、最初の所）
        self.assertLess(at, text.find("動いているタスクは無い", at))
        self.assertLess(text.find("動いているタスクは無い", at), text.find("完了のタスク", at))   # 最後に済んだタスクを領域の下に添える

    def test_ask_lines_show_state_title_company_and_the_short_receipt(self):
        got = browse(self.data)
        _, text = last_render(got)
        for key, state in (("work", "working"), ("wait", "input_required"), ("done", "completed"), ("drop", "canceled"),
                           ("fail", "failed")):
            e = asks_of(self.data)[self.ids[key]]
            self.assertEqual(e["state"], state)   # ログの前提
            self.assertIn(e["title"], text)
            self.assertIn(e["company"], text)
            self.assertIn(self.ids[key][-6:], text)
            self.assertIn(STATE_LABELS[state], text)
        self.assertIn("A と B のどちらを採るか", text)   # 入力待ちの問い
        tags = {}
        for state, label in STATE_LABELS.items():
            found = re.findall(r"(<[^/>]*class=\"[^\"]*badge[^\"]*\"[^>]*>)\s*" + re.escape(label) + r"\s*<", html_writes(got))
            self.assertTrue(found, label)
            tags[state] = found[-1]
        self.assertEqual(len(set(tags.values())), len(STATE_LABELS), tags)   # 状態ごとに別の札（色を分ける class などが違う）

    def test_a_finished_task_with_moving_subtasks_shows_the_lifted_state_and_why(self):
        P, C = rid(350), rid(351)
        data = projected([ask(P, 1, title="親のタスク"), ask(C, 2, title="子のタスク") | {"cause": P}, delivered(rid(352), P, 3, [])],
                         now=time.time())
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        self.assertIn("サブタスク 進行中 1", text)   # 親の札は進行中に繰り上げ、終わっていないサブタスクの数を札の横に出す
        self.assertIn("このタスク自体は完了", html_writes(got))   # 繰り上げた訳は、乗せると出る字
        self.assertEqual(data["done"]["total"], 0)   # 「完了」の表示には入れない

    def test_the_first_view_is_the_inbox_when_something_waits_and_the_chosen_view_is_kept(self):
        self.assertEqual(browse(self.data)["body"]["view"], "turn")   # 要対応に物が在れば「要対応」から
        quiet = dict(self.data, turn={"asks": [], "goals": [], "promote": []})
        self.assertEqual(browse(quiet)["body"]["view"], "goals")   # 無ければ「目標」から
        got = browse(self.data, storage={"works-dispatch-board:view": "done", "works-dispatch-board:owner": "ai"})
        self.assertEqual((got["body"]["view"], got["body"]["owner"]), ("done", "ai"))   # 覚えた表示と絞り込みで開く
        got = browse(self.data, storage={"works-dispatch-board:view": "nope"})
        self.assertEqual((got["body"]["view"], got["body"]["owner"]), ("turn", "all"))   # 知らない値は捨てる

    def test_goal_rows_show_status_momentum_due_and_the_latest_update_and_the_tree(self):
        _, text = last_render(browse(self.data))
        for word in ("遠い期限の目標", "要注意", "案が未決のまま 3 日", "手土産の案を 2 つに絞った",
                     "子の目標の題", "作業中のタスク", "子のタスク", "入力待ちのタスク"):
            self.assertIn(word, text)
        self.assertLess(text.rfind("遠い期限の目標"), text.rfind("子の目標の題"))   # 木: 目標の下に子の目標
        self.assertLess(text.rfind("作業中のタスク"), text.rfind("子のタスク"))         # タスクの木: タスクの下に子のタスク

    def test_goals_start_folded_and_the_tree_inside_starts_open(self):
        # 「目標」の表示は目標を畳んだ 1 行で並べ、押した目標だけ開く。開いた中の子の目標とタスクの木は開いて出す（設計 2026-12-06 の 9.4。
        # タスク efe122）。子の目標を畳みの在る形（details）で描かせるため、子の目標にもタスクを 1 件結ぶ
        rows = self.rows + [ask(rid(398), 21, company="co-child", title="子の目標のタスク"), link(4, 21.5, rid(398), self.G["child"])]
        got = browse(projected(rows, now=time.time(), read=self.read))
        step, _ = last_render(got)
        h = html_writes(got, step)
        def tag(key):
            m = re.search(r"<details\b[^>]*data-key=\"" + re.escape(key) + r"\"[^>]*>", h)
            self.assertIsNotNone(m, key)
            return m.group(0)
        for k in ("far", "ai"):
            self.assertNotRegex(tag(f"all:g:{self.G[k]}"), r"\sopen\b")
        for key in (f"all:g:{self.G['child']}", f"all:a:{self.ids['work']}"):
            self.assertRegex(tag(key), r"\sopen\b")

    def test_areas_start_folded_like_goals_and_the_tree_inside_starts_open(self):
        # 「領域」の表示も、目標と同じ畳みの種類（FOLDS の group）で領域を畳んだ 1 行で並べ、押した領域だけ開く。開いた中のタスクの木は
        # 開いて出す。「領域未設定」も同じ。畳んだ行に、最後に済んだのは何日前かを出す（タスク 76933f）
        top, sub = rid(396), rid(397)
        rows = self.rows + [area(R1, 30, title="動いている領域", status="active"), area(R2, 31, title="毎日のレビュー", status="active"),
                            ask(top, 32, title="領域の親のタスク"), ask(sub, 33, title="領域の子のタスク") | {"cause": top},
                            area_link(4, 34, top, R1), area_link(5, 35, self.ids["done"], R2)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual([len(x["asks"]) for x in data["areas"]], [1, 0])   # 下の前提: R1 に木が 1 本、R2 は動いているタスクが無い
        self.assertTrue(data["unsorted"])
        got = browse(data)
        self.assertEqual(got["errors"], [])
        step, text = last_render(got)
        h = html_writes(got, step)
        def tag(key):
            m = re.search(r"<details\b[^>]*data-key=\"" + re.escape(key) + r"\"[^>]*>", h)
            self.assertIsNotNone(m, key)
            return m.group(0)
        for key in (f"areas:area:{R1}", f"areas:area:{R2}", "areas:area:none"):
            self.assertNotRegex(tag(key), r"\sopen\b")
        self.assertRegex(tag(f"all:a:{top}"), r"\sopen\b")
        self.assertIn("領域の子のタスク", text)   # 畳んでも中身は描いておく
        self.assertRegex(text, r"毎日のレビュー\s+0\s+済み \d+ 日前")   # 畳んだ行（題・木の数）に最後に済んだ時期

    def test_due_dates_are_coloured_when_overdue_or_within_seven_days(self):
        got = browse(self.data)
        step, _ = last_render(got)
        h = html_writes(got, step)
        titles = ["遠い期限の目標", "近い期限の目標", "過ぎた期限の目標"]   # order の順に「目標」の表示に並ぶ（その後に AI の目標）
        starts = [h.rfind(t) for t in titles]
        self.assertTrue(all(s >= 0 for s in starts), starts)
        ends = starts[1:] + [h.find("AI の目標の題", starts[-1])]
        classes = [set(re.findall(r"""class\s*=\s*["']([^"']*)""", h[s:e])) for s, e in zip(starts, ends)]
        tokens = [{c for v in cs for c in v.split()} for cs in classes]
        soon, over = tokens[1] - tokens[0], tokens[2] - tokens[0]
        self.assertTrue(soon, tokens)   # 7 日以内の期限には、遠い期限に無い印（amber）
        self.assertTrue(over, tokens)   # 過ぎた期限には、遠い期限に無い印（赤）
        self.assertNotEqual(soon, over)

    def test_tracking_and_done_sections_render_their_contents_and_more_when_the_projection_has_more(self):
        rows = list(self.rows)
        for k in range(DONE_LIMIT + 5):
            i = rid(500 + k)
            rows += [ask(i, 100 + 2 * k, title=f"完了したタスク{k:02d}"), delivered(rid(700 + k), i, 101 + 2 * k, [])]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertGreater(data["done"]["total"], len(data["done"]["items"]))
        _, text = last_render(browse(data))
        self.assertIn("AI の目標の題", text)   # 畳んでも中身は 2 と同じ形で描く
        self.assertIn("AI の目標のタスク", text)
        self.assertIn(MORE, text)
        newest, older = f"完了したタスク{DONE_LIMIT + 4:02d}", f"完了したタスク{DONE_LIMIT + 3:02d}"
        self.assertLess(text.find(newest), text.find(older))   # 新しい順
        _, few = last_render(browse(self.data))
        self.assertNotIn(MORE, few)   # 全部出せていれば出さない

    def test_projected_text_is_escaped(self):
        bad = "<img src=x onerror=alert(1)>"
        rows = self.rows + [ask(rid(600), 30, company="<b>co</b>", title=bad),
                            {"id": rid(600), "kind": "waiting", "at": 31, "why": "<i>why</i>"},
                            {"id": rid(601), "kind": G.UPDATE, "goal": self.G["far"], "at": 32, "summary": "<u>sum</u>", "by": "相談"}]
        data = projected(rows, now=time.time(), read=self.read)
        got = browse(data)
        h = html_writes(got)
        for raw in (bad, "<b>co</b>", "<i>why</i>", "<u>sum</u>"):
            self.assertNotIn(raw, h)        # HTML として入れない
            self.assertIn(raw, shown(got))  # 字としては出す
        self.assertEqual(got["errors"], [])

    def test_an_update_event_redraws_with_the_new_projection(self):
        new = rid(610)
        later = projected(self.rows + [ask(new, 40, title="あとから来たタスク")], now=time.time(), read=self.read)
        got = browse(self.data, [later])
        self.assertNotIn("あとから来たタスク", shown(got, 0))
        self.assertIn("あとから来たタスク", shown(got, 1))

    def test_clicking_a_receipt_opens_its_texts_in_the_page(self):
        r = self.ids["done"]
        texts = {r: {"id": r, "texts": [{"kind": "ask", "id": r, "at": 14, "path": "/i/a.md", "text": "タスクの本文 <script>x()</script>"},
                                        {"kind": "deliver", "id": rid(392), "at": 15, "path": "/i/d.md", "text": "結果報告の全文"}]}}
        got = browse(self.data, texts=texts, click=r)
        step = len([self.data])   # クリックは update の後の回
        self.assertIn(("GET", f"text?id={r}"), {(q["method"], q["url"].split("/")[-1]) for q in got["requests"]})
        after = shown(got, step)
        self.assertIn("タスクの本文 <script>x()</script>", after)   # 字のまま出す
        self.assertIn("結果報告の全文", after)
        self.assertNotIn("<script>x()</script>", html_writes(got, step))
        self.assertEqual(got["navigations"], [])   # ページを移らない
        self.assertEqual(got["errors"], [])

    def test_the_panel_shows_the_preview_and_keeps_the_source(self):
        r = self.ids["done"]
        source = "## 結論\n- 箇条 <b>x</b>"
        preview = mdview.render(source)
        texts = {r: {"id": r, "texts": [{"kind": "ask", "id": r, "at": 14, "path": "/i/a.md", "text": source, "html": preview}]}}
        got = browse(self.data, texts=texts, click=r)
        h = html_writes(got, len([self.data]))
        self.assertIn(preview, h)   # board.py が作ったプレビューをそのまま入れる
        self.assertIn('<pre class="raw">## 結論\n- 箇条 &lt;b&gt;x&lt;/b&gt;</pre>', h)   # ソースは切り替え用に字のまま持つ
        self.assertEqual(got["errors"], [])
        self.assertIn('data-text-view="md"', pathlib.Path(board.PAGE).read_text(encoding="utf-8"))   # 「プレビュー｜ソース」の切り替え


@unittest.skipUnless(NODE, "node が無い")
class PageNotices(unittest.TestCase):
    """知らせ（設計 5「知らせ」）: タスクが新しく入力待ちか完了になった時に 1 度だけ。最初に開いた時に既にその状態の物は知らせない。
    知らせた鍵は localStorage に覚え、開き直しても 2 度知らせない。通知が許されていなければ Notification を作らない。"""

    def setUp(self):
        self.x = {k: rid(n) for n, k in enumerate(["wait0", "done0", "work", "later", "wait1", "new", "fail"], 800)}
        x = self.x
        self.before = [ask(x["wait0"], 1, title="前から入力待ち"), {"id": x["wait0"], "kind": "waiting", "at": 2, "why": "答え"},
                       ask(x["done0"], 3, title="前から完了"), delivered(rid(890), x["done0"], 4, []),
                       ask(x["work"], 5, title="ずっと作業中"), ask(x["later"], 6, title="あとで完了になるタスク"),
                       ask(x["wait1"], 7, title="あとで入力待ちになるタスク")]
        self.after = self.before + [delivered(rid(891), x["later"], 8, []),
                                    {"id": x["wait1"], "kind": "waiting", "at": 9, "why": "答え"},
                                    ask(x["new"], 10, title="新しい作業中"), *gone(x["fail"], 11, title="新しい失敗")]
        self.d0, self.d1 = projected(self.before), projected(self.after)

    def notified_titles(self, got):
        texts = [n["title"] + "\n" + n["body"] for n in got["notifications"]]
        return sorted(t for t in ("前から入力待ち", "前から完了", "ずっと作業中", "あとで完了になるタスク", "あとで入力待ちになるタスク",
                                  "新しい作業中", "新しい失敗") if any(t in s for s in texts))

    def test_the_first_load_notifies_nothing_and_later_changes_once(self):
        got = browse(self.d0, [self.d1, self.d1, self.d0, self.d1])
        self.assertEqual(got["errors"], [])
        after = got["notificationsAfter"]   # [読み込んだ後, つないだ直後の update, d1, d1, d0, d1]
        self.assertEqual(after[:2], [0, 0])   # 最初に開いた時に既に入力待ち・完了の物は知らせない
        self.assertEqual(after[2], 2)         # 新しく完了・入力待ちになった 2 件だけ（作業中・失敗は知らせない）
        self.assertEqual(after[3:], [2, 2, 2])   # 描き直し・戻って再び同じ状態でも 2 度知らせない
        self.assertEqual(self.notified_titles(got), sorted(["あとで完了になるタスク", "あとで入力待ちになるタスク"]))

    def test_notified_keys_survive_reopening_the_page(self):
        first = browse(self.d0, [self.d1])
        self.assertEqual(first["notificationsAfter"][-1], 2)
        stored = "\n".join(first["storage"].values())
        for key in (f"{self.x['later']}:completed", f"{self.x['wait1']}:input_required"):
            self.assertIn(key, stored)   # 知らせた鍵（タスク番号と状態）を localStorage に覚える
        again = browse(self.d0, [self.d1], storage=first["storage"])   # 別のタブ・開き直しで、古い JSON から始まっても
        self.assertEqual(again["notificationsAfter"][-1], 0)

    def test_a_lifted_state_is_told_by_the_subtask_and_completion_waits_for_the_whole_tree(self):
        P, C = rid(880), rid(881)
        rows = [ask(P, 1, title="親のタスク"), ask(C, 2, title="子のタスク") | {"cause": P}, delivered(rid(882), P, 3, [])]
        wait = rows + [{"id": C, "kind": "waiting", "at": 4, "why": "答え"}]
        end = wait + [delivered(rid(883), C, 5, [])]
        got = browse(projected(rows), [projected(wait), projected(end)])
        self.assertEqual(got["errors"], [])
        # [読み込んだ後, つないだ直後の update, 子が回答待ち, 子が完了]。親の報告が届いても知らせず、子が回答待ちになったら子だけを
        # 知らせ（親の札も回答待ちに繰り上がるが、親では知らせない）、子が完了して木の全部が終わったら親と子の完了を知らせる
        self.assertEqual(got["notificationsAfter"], [0, 0, 1, 3])
        self.assertIn("子のタスク", got["notifications"][0]["body"])

    def test_without_permission_no_browser_notification_is_made(self):
        for permission in ("denied", "default"):
            got = browse(self.d0, [self.d1], permission=permission)
            self.assertEqual(got["errors"], [], permission)
            self.assertEqual(got["notifications"], [], permission)   # 許されていなければページの中の帯で知らせる
            self.assertIn(BANNER + " 2 件", shown(got), permission)   # 帯は件数の 1 行（並べると作業の多い日に伸びる。タスク 390056）

    def test_turned_off_it_tells_nothing_and_does_not_burst_when_turned_on(self):
        # 通知をオフにしたページ（localStorage の works-dispatch-board:notice が off）は、ブラウザーの通知も帯も出さない
        off = {"works-dispatch-board:notice": "off"}
        for permission in ("granted", "denied", "default"):
            got = browse(self.d0, [self.d1], permission=permission, storage=off)
            self.assertEqual(got["errors"], [], permission)
            self.assertEqual(got["notifications"], [], permission)
            self.assertNotIn(BANNER, shown(got), permission)
        # オフの間に変わった物も知らせた物として覚え、オンに戻して開き直しても、まとめて知らせない
        stored = "\n".join(got["storage"].values())
        for key in (f"{self.x['later']}:completed", f"{self.x['wait1']}:input_required"):
            self.assertIn(key, stored)
        again = browse(self.d0, [self.d1], storage=got["storage"] | {"works-dispatch-board:notice": "on"})
        self.assertEqual(again["notificationsAfter"][-1], 0)
        # オンに戻した後に変わった物は知らせる。覚えた値が壊れていればオン（前の振る舞い）
        later = projected(self.after + [delivered(rid(892), self.x["work"], 12, [])])
        for value in ("on", "nope"):
            got = browse(self.d1, [later], storage={"works-dispatch-board:notice": value})
            self.assertEqual(got["notificationsAfter"][-1], 1, value)


def inbox_part(got, step=None):
    """「お知らせ」の表示の HTML（main に描いた字の、view-inbox の section から後）。step を渡せばその回の物、無ければ最後に描いた物。"""
    parts = [w["value"] for w in got["writes"] if w["kind"] == "html" and 'id="view-inbox"' in w["value"] and (step is None or w["step"] == step)]
    if not parts:
        raise AssertionError("「お知らせ」の表示を描いていない")
    return parts[-1][parts[-1].index('id="view-inbox"'):]


def plain(part):
    return html.unescape(re.sub(r"<[^>]*>", " ", part))


@unittest.skipUnless(NODE, "node が無い")
class PageInbox(unittest.TestCase):
    """お知らせ（受信箱。docs/specs/2026-12-06-board-look-design.md の 10。タスク 390056）: 初めて開いたときに在った物は出さず、後に届いた物を
    貯める。完了は目標か領域ごとに 1 行に束ねる。既読（前に開いたときに見た物）は点を外して区切りの下へ寄せ、済みは出さない。上の帯の数は未読の数。
    印を進める（離れたとき）・「全部済みにする」は、偽のブラウザーがタブを隠せず、そのボタンも押せないので、実物のブラウザーで確かめた。"""

    def setUp(self):
        now = time.time()
        self.x = x = {k: rid(n) for n, k in enumerate(["a", "b", "c", "w"], 700)}
        self.base = [area(R1, now - 900, title="工場", status="active"),
                     ask(x["a"], now - 800, title="一つ目の完了"), area_link(1, now - 800, x["a"], R1),
                     ask(x["b"], now - 700, title="二つ目の完了"), area_link(2, now - 700, x["b"], R1),
                     ask(x["c"], now - 600, title="別の完了"), ask(x["w"], now - 500, title="答えを待つタスク")]
        self.after = self.base + [delivered(rid(791), x["a"], now - 400, []), delivered(rid(792), x["b"], now - 300, []),
                                  delivered(rid(793), x["c"], now - 200, []), {"id": x["w"], "kind": "waiting", "at": now - 100, "why": "どちらにするか"}]
        # 前の JSON は出来事より前に作った物（ページは、初めて開いたときに受けた JSON の時刻より後の出来事を貯める）
        self.d0, self.d1 = projected(self.base, now=now - 450), projected(self.after, now=now)
        self.assertEqual(len(self.d1["inbox"]), 4)   # 下の前提

    def test_what_was_there_at_the_first_open_is_not_shown(self):
        got = browse(self.d1)
        self.assertEqual(got["errors"], [])
        self.assertIn(INBOX_EMPTY, plain(inbox_part(got)))
        self.assertIsInstance(json.loads(got["storage"][INBOX_STATE])["since"], (int, float))   # 初めて開いた時刻を覚える

    def test_later_notices_pile_up_and_completions_are_grouped(self):
        got = browse(self.d0, [self.d1], storage={VIEW_STATE: "inbox"})
        self.assertEqual(got["errors"], [])
        text = plain(inbox_part(got))
        self.assertIn("工場: 2 件完了", text)   # 同じ領域の完了は 1 行に束ねる
        self.assertIn("領域未設定: 1 件完了", text)
        self.assertIn("答えを待つタスク", text)   # 回答待ちは 1 件ずつ、待っている理由を添えて
        self.assertIn("どちらにするか", text)
        self.assertNotIn(INBOX_EMPTY, text)
        nav = re.findall(r'<button data-tab="inbox"[^>]*>[^<]*<span class="n">(\d+)</span>', html_writes(got))
        self.assertEqual(nav[-1], "4")   # 上の帯の「お知らせ」は未読の数
        self.assertIn('data-tab="inbox" aria-pressed="true" class="hot"', html_writes(got))

    def test_seen_notices_sit_below_and_cleared_ones_are_gone(self):
        x = self.x
        marks = {f"{x['a']}:completed": 1, f"{x['c']}:completed": 2}   # 1 は既読、2 は済み
        got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        text = plain(part)
        self.assertNotIn("別の完了", text)   # 済みは出さない（「完了」の表示には残る）
        self.assertNotIn("領域未設定", text)
        self.assertIn("工場: 2 件完了", text)
        self.assertIn("新着 1", text)   # 束の中の、前に見ていない物の数
        self.assertLess(text.index("二つ目の完了"), text.rindex("一つ目の完了"))   # 束の中も未読が上
        self.assertRegex(part, r'<div class="leaf seen">(?:(?!<div class="leaf).)*一つ目の完了')   # 既読の行は点の無い seen の行
        nav = re.findall(r'<button data-tab="inbox"[^>]*>[^<]*<span class="n">(\d+)</span>', html_writes(got))
        self.assertEqual(nav[-1], "2")   # 未読は二つ目の完了と回答待ち

    def test_unread_has_a_dot_and_seen_ones_sit_under_a_divider(self):
        # 未読は左の点（読み上げには「未読」の字）、既読は点が無く「前に開いたときに見た物」の区切りの下（タスク 6fb9fb。前は透かして薄くした
        # だけで、未読の印が無かった）。行に状態の札は出さない（種類はカードの見出しで分かる）
        x = self.x
        marks = {f"{x['a']}:completed": 1, f"{x['c']}:completed": 1}
        got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        self.assertRegex(part, r'<div class="leaf"><span class="row"><span class="lead"><span class="dot"[^>]*></span><span class="sr">未読</span>'
                               r'(?:(?!<div class="leaf).)*二つ目の完了')
        self.assertRegex(part, r'<div class="leaf seen"><span class="row"><span class="lead"></span>(?:(?!<div class="leaf).)*一つ目の完了')
        self.assertNotIn('class="badge', part)
        done = part[part.index("完了したタスク"):]
        self.assertLess(done.index("工場"), done.index("前に開いたときに見た物"))   # 未読の在る束が上、全部既読の束は区切りの下
        self.assertLess(done.index("前に開いたときに見た物"), done.index("領域未設定"))

    def test_the_inbox_tab_is_purple_only_when_an_unread_wait_is_in_it(self):
        x = self.x
        cases = {"hot": {}, "fresh": {f"{x['w']}:input_required:wait": 1}}   # 未読に回答待ちが在れば紫、完了だけなら色の無い地
        for cls, marks in cases.items():
            got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
            self.assertEqual(got["errors"], [], cls)
            last = re.findall(r'<button data-tab="inbox"[^>]*>', html_writes(got))[-1]
            self.assertIn(f'class="{cls}"', last)

    def test_an_open_group_shows_five_first_and_the_rest_by_more(self):
        now = time.time()
        many = [rid(n) for n in range(720, 727)]
        rows = [area(R1, now - 900, title="工場", status="active")]
        for n, i in enumerate(many):
            rows += [ask(i, now - 800 + n, title=f"完了 {n}"), area_link(10 + n, now - 800 + n, i, R1)]
        after = rows + [delivered(rid(800 + n), i, now - 400 + n, []) for n, i in enumerate(many)]
        got = browse(projected(rows, now=now - 450), [projected(after, now=now)], storage={VIEW_STATE: "inbox"})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        self.assertIn("工場: 7 件完了", plain(part))
        self.assertEqual(part.count("さらに表示（残り 2 件）"), 1)
        self.assertEqual(part.count('<span class="title" title="完了 '), 5)   # 開いた中の行は 5 行

    def test_the_empty_inbox_points_to_where_the_tasks_are(self):
        got = browse(self.d1)
        part = inbox_part(got)
        self.assertIn('<button data-tab="turn">要対応</button>に 1 件', part)   # 回答待ちのタスクが 1 件（上の帯の「要対応」と同じ数）
        self.assertIn('<button data-tab="done">完了</button>に残る', part)

    def test_broken_stored_marks_start_over(self):
        for value in ("{", "[]", '{"since": "x", "marks": []}'):
            got = browse(self.d1, storage={INBOX_STATE: value})
            self.assertEqual(got["errors"], [], value)
            self.assertIn(INBOX_EMPTY, plain(inbox_part(got)), value)   # 初めて開いたときと同じ


if __name__ == "__main__":
    unittest.main()
