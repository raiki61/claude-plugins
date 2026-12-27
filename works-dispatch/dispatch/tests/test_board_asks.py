"""持ち主の TODO のダッシュボード（docs/board.md）のうち、問い・結果報告の写し・タスクの状態・追っている物・1 件の行・閉じた部署の射影（board.model の問いまわり）の試験。ログは一時のフォルダの本物。"""

from __future__ import annotations

import pathlib
import tempfile
import typing
import unittest
from taskcore.ids import AskId, SessionId
from . import schemacheck
import boardview
import todo
import deliver_front
from nodes import deliver
from taskcore import ledger
from taskcore.questions import Unmatched, asking as questions_asking, resolve as questions_resolve, unlinked as questions_unlinked
from taskcore.questions import ACTED, SETTLED, forgotten as questions_forgotten, pick
from taskcore.views import TITLE_MAX
from .board_cases import A, B, D1, D2, rid, ask, delivered, copied, retired, CHOOSE, CONFIRM, run, ids, asks_of, summary_text
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from delivertypes import OpenQuestion
    from taskcore.viewtypes import LogRow, Question, RowParty
    from taskcore import pagetypes


def unmatched(got: object) -> str:
    """引けないはずの訳の字。引けたら試験を赤にする。"""
    assert isinstance(got, Unmatched), got
    return got.why


class Questions(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = pathlib.Path(self.tmp.name, "co", ".git", "company", "inbox")
        self.inbox.mkdir(parents=True)

    def summary(self, name: str, questions: list[OpenQuestion]) -> str:
        """受信箱に置く形の要約（頭書きの [[open]] を本文の「未解決の質問」に直した物）。"""
        p = self.inbox / name
        p.write_text(f"## 結論\n完了した\n\n## {deliver.OPEN}\n{deliver_front.render_open(questions)}\n", encoding="utf-8")
        return str(p)

    def test_owner_questions_are_read_from_the_stored_summary(self) -> None:
        f = self.summary("d1.md", [{"question": "A と B のどちらを採るか", "holder": "owner:choose"},
                                   {"question": "部署で追う", "holder": B},
                                   {"question": "出す前に確かめる 担当者: の字を含む問い", "holder": "owner:confirm"}])
        text = pathlib.Path(f).read_text(encoding="utf-8")
        self.assertEqual(boardview.owner_questions_of(text), [("choose", "A と B のどちらを採るか", "P2"),
                                                          ("confirm", "出す前に確かめる 担当者: の字を含む問い", "P2")])

    def test_owner_questions_are_read_from_front_matter_too(self) -> None:
        text = '+++\n[[open]]\nquestion = "選ぶ"\nholder = "owner:choose"\n\n[[open]]\nquestion = "x"\nholder = "my_notes"\n+++\n## 結論\nx\n'
        self.assertEqual(boardview.owner_questions_of(text), [("choose", "選ぶ", "P2")])
        text = '+++\n[[open]]\nquestion = "急ぐ"\nholder = "owner:confirm"\nseverity = "P0"\n+++\n## 結論\nx\n'
        self.assertEqual(boardview.owner_questions_of(text), [("confirm", "急ぐ", "P0")])

    def test_the_severity_written_in_the_summary_is_read_back_and_kept_out_of_the_question(self) -> None:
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

    def test_only_owner_holders_count_and_settled_closes_them(self) -> None:
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}, {"question": "二", "holder": "owner:confirm"}])
        rows = ledger.merge([ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM], f1), delivered(D2, B, 3, ["割り振り"]),
                             typing.cast("LogRow", {**delivered(D1, A, 2, [CHOOSE, CONFIRM], f1), "copy": True})])   # 2 つのログに在る同じ結果報告は 1 度だけ
        view = ledger.build(rows)
        qs = boardview.questions(rows, view)
        self.assertEqual([(q["id"], q["kind"], q["text"], q["company"]) for q in qs],
                         [(f"{D1}#1", "choose", "一", "co"), (f"{D1}#2", "confirm", "二", "co")])
        rows2 = rows + [{"id": AskId("x1"), "kind": SETTLED, "at": 5, "deliver": D1, "ask": A, "n": [2]}]
        self.assertEqual([q["settled"] for q in boardview.questions(rows2, view)], [None, 5])
        rows3 = rows2 + [{"id": AskId("x2"), "kind": SETTLED, "at": 6, "deliver": D1, "ask": A, "n": None}]
        self.assertEqual([q["settled"] for q in boardview.questions(rows3, view)], [6, 5])

    def test_a_count_that_does_not_match_the_ledger_keeps_the_items_without_text(self) -> None:
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}])
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CHOOSE], f1)]
        self.assertEqual([q["text"] for q in boardview.questions(rows, ledger.build(rows))], [None, None])

    def test_failed_deliveries_and_notices_are_skipped(self) -> None:
        rows: list[LogRow] = [ask(A, 1), {**delivered(D1, A, 2, [CHOOSE]), "status": "failed"}, {**delivered(D2, A, 3, [CHOOSE]), "to": "担当"}]
        self.assertEqual(boardview.questions(rows, ledger.build(rows), read=lambda _: None), [])

    def test_pick_by_delivery_or_ask_and_number(self) -> None:
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM]), ask(B, 3), delivered(D2, B, 4, [CHOOSE])]
        qs = boardview.questions(rows, ledger.build(rows), read=lambda _: None)
        self.assertEqual([q["id"] for q in pick(qs, "111111")], [f"{D1}#1", f"{D1}#2"])
        self.assertEqual([q["id"] for q in pick(qs, "111111#2")], [f"{D1}#2"])
        self.assertEqual([q["id"] for q in pick(qs, B)], [f"{D2}#1"])   # タスク番号なら、その結果報告の問い
        self.assertEqual(pick(qs, "ffffff"), [])
        self.assertEqual(pick(qs, "#1"), [])


class Copies(unittest.TestCase):
    """上へ写して返した問いと元は 1 つの問い（taskcore.questions.groups）。どこで閉じても全部の画面から消え、回答待ちには 1 か所だけ出る
    （example-app の窓口の結果報告 93beed が、子の結果報告 738b1a・b40d72 の問いを写して返し、写しを閉じても元が残った。タスク 327e3d）。"""

    C1, C2, C3 = rid(201), rid(202), rid(203)        # 子・窓口・相談のタスク（C1 の親が C2、C2 の親が C3）
    E1, E2, E3 = rid(301), rid(302), rid(303)        # それぞれの結果報告

    def rows(self, *more: LogRow) -> list[LogRow]:
        return ledger.merge([ask(self.C3, 1), ask(self.C2, 2, cause=self.C3), ask(self.C1, 3, cause=self.C2),
                             delivered(self.E1, self.C1, 4, [CHOOSE], "/co/.git/company/inbox/e1.md"),
                             copied(self.E2, self.C2, 5, f"{self.E1}#1", "/co/.git/company/inbox/e2.md"), *more])

    def qs(self, rows: Sequence[LogRow]) -> list[Question]:
        return boardview.questions(rows, ledger.build(rows), read=lambda _: None)

    def test_a_copy_and_its_original_are_one_question_held_by_the_top_copy(self) -> None:
        rows = self.rows()
        (q,) = self.qs(rows)
        self.assertEqual((q["id"], q["ask"], q["deliver"], q["since"]), (f"{self.E1}#1", self.C2, self.E2, 4))
        self.assertEqual([m["deliver"] for m in q["members"]], [self.E1, self.E2])
        got = asks_of(run(rows))
        self.assertEqual(ids(run(rows)["turn"]["asks"]), [self.C2])   # 回答待ちには写しの側の 1 か所だけ
        self.assertEqual(got[self.C1]["own"], "completed")
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])

    def test_settling_the_copy_closes_the_original_and_the_other_way(self) -> None:
        for closed in ((self.E2, self.C2), (self.E1, self.C1)):
            rows = self.rows({"id": AskId(rid(401)), "kind": SETTLED, "at": 9, "deliver": closed[0], "ask": AskId(closed[1]), "n": None})
            (q,) = self.qs(rows)
            self.assertEqual(q["settled"], 9, closed)
            self.assertEqual(run(rows)["turn"]["asks"], [], closed)
            self.assertNotIn(self.C1, questions_asking(rows), closed)

    def test_a_bundle_takes_the_heaviest_severity_and_old_rows_read_as_p2(self) -> None:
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

    def test_three_levels_of_copies_point_at_the_bottom_and_close_together(self) -> None:
        rows = self.rows(copied(self.E3, self.C3, 6, f"{self.E1}#1"))
        (q,) = self.qs(rows)
        self.assertEqual((q["ask"], [m["deliver"] for m in q["members"]]), (self.C3, [self.E1, self.E2, self.E3]))
        self.assertEqual(ids(run(rows)["turn"]["asks"]), [self.C3])
        for target in (self.E1, self.E2[-6:], self.C3):   # どの段の番号でも同じ束に当たる
            self.assertEqual([x["id"] for x in pick(self.qs(rows), target)], [f"{self.E1}#1"], target)
        rows = rows + [{"id": AskId(rid(402)), "kind": SETTLED, "at": 9, "deliver": self.E2, "ask": self.C2, "n": None}]
        self.assertEqual([x["settled"] for x in self.qs(rows)], [9])
        self.assertEqual(run(rows)["turn"]["asks"], [])

    def test_a_copy_whose_original_is_in_an_unread_ledger_still_groups_with_its_siblings(self) -> None:
        far = AskId("20261101-000000-ffffff#1")
        rows = ledger.merge([ask(self.C2, 2), ask(self.C3, 1), copied(self.E2, self.C2, 5, far), copied(self.E3, self.C3, 6, far)])
        (q,) = self.qs(rows)
        self.assertEqual((q["id"], q["ask"]), (far, self.C3))

    def test_resolve_follows_a_copy_down_to_its_original(self) -> None:
        rows = self.rows()
        self.assertEqual(questions_resolve(rows, f"{self.E2[-6:]}"), f"{self.E1}#1")
        self.assertEqual(questions_resolve(rows, self.C1), f"{self.E1}#1")
        self.assertIn("無い", unmatched(questions_resolve(rows, "ffffff")))
        two = ledger.merge(rows + [delivered(rid(305), rid(205), 7, [CHOOSE, CONFIRM]), ask(rid(205), 6)])
        self.assertIn("#番号で何番目か", unmatched(questions_resolve(two, rid(305))))
        self.assertEqual(questions_resolve(two, rid(305) + "#2"), rid(305) + "#2")

    def test_unlinked_finds_a_childs_open_question_not_pointed_at(self) -> None:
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

    def setUp(self) -> None:
        self.ids = {k: rid(n) for n, k in enumerate("abcefhijk", 1)}
        x = self.ids
        f = "/s/d.md"
        self.rows: list[LogRow] = [
            ask(x["a"], 1), {"id": AskId(x["a"]), "kind": "withdrawn", "at": 2}, delivered(rid(101), x["a"], 3, [CHOOSE], f),
            ask(x["b"], 1), {**delivered(rid(102), x["b"], 3, [CHOOSE], f), "to": {"name": "窓口", "wake": "co/窓口"}},
            ask(x["c"], 1), delivered(rid(103), x["c"], 3, [CHOOSE], f),
            {"id": AskId(rid(104)), "kind": SETTLED, "at": 4, "deliver": rid(103), "ask": AskId(x["c"]), "n": None},
            ask(x["e"], 1), {"id": AskId(x["e"]), "kind": "waiting", "at": 2, "why": "持ち主の答え"},
            ask(x["f"], 1, status="failed"),
            ask(x["h"], 1, status="queued"),
            ask(x["i"], 1),
            ask(x["j"], 1), ask(x["k"], 2), {"id": AskId(x["j"]), "kind": "forwarded", "at": 3, "child": AskId(x["k"])},
        ]
        texts: dict[str | None, str] = {f: summary_text([{"question": "一", "holder": "owner:choose"}])}
        self.got = run(self.rows, read=texts.get)
        self.asks = asks_of(self.got)

    def test_each_ask_gets_one_state_by_the_precedence(self) -> None:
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
    def q(n: int, reply: str | None = None) -> pagetypes.OpenQuestion:
        """結果報告 rid(n) の 1 番目の問い「一」（時刻 3 に届いた物。前に答えた問いも閉じ忘れの疑いも無い）の項目。reply は答えを届ける先
        （その結果報告を受けた会話の「会社/名前」。結果報告の行に to.wake が無ければ None）。"""
        return {"id": f"{rid(n)}#1", "deliver": rid(n), "n": 1, "kind": "choose", "severity": "P2", "text": "一", "since": 3, "at": 3,
                "after": None, "forgot": None, "reply": reply}

    def test_entries_carry_the_key_and_owner_questions_only_when_input_required(self) -> None:
        x = self.asks
        b, c, e = (x[self.ids[k]] for k in "bce")
        self.assertEqual(b["questions"], [self.q(102, reply="co/窓口")])   # 答えは結果報告を受けた会話へ届く
        self.assertEqual(b["key"], f"{self.ids['b']}:input_required")   # 知らせの鍵はタスク番号と状態（設計 5「知らせ」）
        self.assertEqual(c["questions"], [])   # 閉じた問いは出さない
        self.assertEqual(c["key"], f"{self.ids['c']}:completed")
        self.assertEqual((e["questions"], e["why"]), ([], "持ち主の答え"))
        self.assertEqual(x[self.ids["a"]]["questions"], [self.q(101)])   # 中止しても、閉じていない問いは持ち主に出す

    def test_input_required_asks_are_the_owners_turn(self) -> None:
        self.assertEqual(sorted(ids(self.got["turn"]["asks"])), sorted([self.ids["a"], self.ids["b"], self.ids["e"]]))
        for e in self.got["turn"]["asks"]:
            self.assertEqual(e["state"], "input_required")


class Followups(unittest.TestCase):
    """答えた後に同じタスクへ届いた新しい問いと、閉じ忘れの疑い（タスク 1a8c89）。持ち主が SHA の問いに答えた後、同じタスクの別の問いが
    同じ題のカードで出て、答えた問いがまだ待っているように見えた。問いごとに、前に答えた問い（after）と、依頼元が結果報告の後に同じタスクを
    動かしたのに閉じていない疑い（forgot）を付ける。疑いは知らせるだけで閉じない。"""

    T, U = rid(1), rid(2)
    DESK: RowParty = {"name": "窓口", "session": SessionId("s-desk")}

    def deliver_to_desk(self, n: int, ask_id: AskId, at: float, kind: str, file: str | None) -> LogRow:
        """窓口（ask の依頼元）へ返した、持ち主の問い 1 件の結果報告。"""
        return {**delivered(rid(n), ask_id, at, [kind], file), "to": {**self.DESK}}

    def questions_of(self, rows: list[LogRow], texts: dict[str, str]) -> dict[str, list[pagetypes.OpenQuestion]]:
        read: dict[str | None, str] = {f: summary_text([{"question": t, "holder": "owner:choose"}]) for f, t in texts.items()}
        got = run(rows, read=read.get)
        return {i: e["questions"] for i, e in asks_of(got).items()}

    def test_a_new_question_after_an_answer_points_at_the_answered_one(self) -> None:
        rows: list[LogRow] = [ask(self.T, 1), self.deliver_to_desk(201, self.T, 3, CHOOSE, "/s/1.md"),
                {"id": AskId(rid(202)), "kind": SETTLED, "at": 4, "deliver": rid(201), "ask": self.T, "n": None},
                self.deliver_to_desk(203, self.T, 5, CHOOSE, "/s/2.md")]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        (q,) = self.questions_of(rows, {"/s/1.md": "SHA で固めるか", "/s/2.md": "次の版をどう出すか"})[self.T]
        self.assertEqual((q["id"], q["text"], q["at"]), (f"{rid(203)}#1", "次の版をどう出すか", 5))
        self.assertEqual(q["after"], {"id": f"{rid(201)}#1", "text": "SHA で固めるか", "settled": 4})
        self.assertIsNone(q["forgot"])   # 前の問いを閉じたのは --settle で、閉じ忘れではない

    def test_two_open_questions_on_one_ask_are_separate_entries_in_arrival_order(self) -> None:
        rows = [ask(self.T, 1), self.deliver_to_desk(211, self.T, 5, CHOOSE, "/s/b.md"),
                self.deliver_to_desk(212, self.T, 3, CHOOSE, "/s/a.md")]
        qs = self.questions_of(rows, {"/s/a.md": "先", "/s/b.md": "後"})[self.T]
        self.assertEqual([(q["text"], q["after"]) for q in qs], [("先", None), ("後", None)])   # 前の問いが閉じていなければ after は無い

    def test_the_asker_moving_the_ask_after_the_question_flags_a_forgotten_settle(self) -> None:
        base: list[LogRow] = [ask(self.T, 1), self.deliver_to_desk(221, self.T, 3, CHOOSE, None)]
        follow = ask(self.U, 6, cause=self.T)   # ask の依頼元は窓口（ask の from）
        cases: dict[str, LogRow] = {"ask": follow,
                 "for": {"id": AskId(rid(222)), "kind": "deliver", "ask": AskId(rid(9)), "for": self.T, "at": 6, "from": {**self.DESK},
                         "to": {"name": "相談"}, "file": None},
                 "note": {"id": AskId(rid(223)), "kind": "note", "ask": AskId(self.T[-6:]), "at": 6, "from": {**self.DESK}, "text": "足し"}}
        for how, row in cases.items():
            rows = base + [row]
            self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [], how)
            (q,) = self.questions_of(rows, {})[self.T]
            self.assertEqual(q["forgot"], {"how": how, "what": ACTED[how], "id": row["id"], "at": 6}, how)
            self.assertIn(how, ACTED)   # 画面と --todo が出す訳が在る

    def test_moves_that_do_not_count_leave_no_flag(self) -> None:
        base = [ask(self.T, 1), self.deliver_to_desk(231, self.T, 3, CHOOSE, None)]
        others: dict[str, LogRow] = {"before": ask(self.U, 2, cause=self.T),                                       # 結果報告より前
                  "failed": ask(self.U, 6, cause=self.T, status="failed"),                      # 断られた
                  "someone else": {**ask(self.U, 6, cause=self.T), "from": {"name": "相談"}},   # 結果報告を受けていない会話
                  "other ask": ask(self.U, 6, cause=AskId(rid(9)))}                                    # 別のタスク
        for why, row in others.items():
            (q,) = self.questions_of(base + [row], {})[self.T]
            self.assertIsNone(q["forgot"], why)
        settled = base + [ask(self.U, 6, cause=self.T),
                          {"id": AskId(rid(232)), "kind": SETTLED, "at": 7, "deliver": rid(231), "ask": self.T, "n": None}]
        self.assertEqual(questions_forgotten(settled), {})   # 閉じた問いは疑わない
        self.assertEqual(len(questions_forgotten(base + [ask(self.U, 6, cause=self.T)])), 1)   # 疑いは知らせるだけで、閉じない
        self.assertIn(self.T, questions_asking(base + [ask(self.U, 6, cause=self.T)]))

    def test_a_same_named_desk_of_another_company_is_not_the_asker(self) -> None:
        here: LogRow = {**self.deliver_to_desk(251, self.T, 3, CHOOSE, None), "to": {**self.DESK, "company": "a"}}
        other: LogRow = {**ask(self.U, 6, cause=self.T), "from": {"name": "窓口", "company": "b"}}
        self.assertEqual(questions_forgotten([ask(self.T, 1), here, other]), {})
        same: LogRow = {**other, "from": {"name": "窓口", "company": "a"}}
        self.assertEqual(len(questions_forgotten([ask(self.T, 1), here, same])), 1)

    def test_a_new_question_points_at_the_last_answer_before_it(self) -> None:
        rows: list[LogRow] = [ask(self.T, 1), self.deliver_to_desk(261, self.T, 2, CHOOSE, "/s/1.md"),
                self.deliver_to_desk(262, self.T, 3, CHOOSE, "/s/2.md"),
                {"id": AskId(rid(263)), "kind": SETTLED, "at": 5, "deliver": rid(262), "ask": self.T, "n": None},
                {"id": AskId(rid(264)), "kind": SETTLED, "at": 4, "deliver": rid(261), "ask": self.T, "n": None},
                self.deliver_to_desk(265, self.T, 6, CHOOSE, "/s/3.md")]
        (q,) = self.questions_of(rows, {"/s/1.md": "一", "/s/2.md": "二", "/s/3.md": "三"})[self.T]
        self.assertEqual((q["text"], given(q["after"])["id"]), ("三", f"{rid(262)}#1"))   # 一番遅く閉じた問い

    def test_todo_notes_a_forgotten_settle_with_the_command_to_close_it(self) -> None:
        rows = [ask(self.T, 1), self.deliver_to_desk(241, self.T, 3, CHOOSE, None), ask(self.U, 6, cause=self.T)]
        q = f"{rid(241)}#1"
        self.assertEqual(todo.forgotten(rows), [f"持ち主の問い {q}（タスク番号 {self.T}）は、依頼元が結果報告の後に{ACTED['ask']}"
                                                f"（{self.U}）のに閉じていない（答えたなら --settle {q} で閉じる）"])
        self.assertEqual(todo.forgotten(rows[:2]), [])


class Entry(unittest.TestCase):
    def test_an_ask_entry_has_the_fields_the_page_needs(self) -> None:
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
        self.assertTrue(long.startswith(given(short)) and 0 < len(given(short)) <= TITLE_MAX, short)   # 短い題
        self.assertEqual(asks_of(got)[B]["files"], [])


class Retired(unittest.TestCase):
    """タスクを受けた部署が結果報告せずに畳まれたタスクは失敗（設計 5「タスクの状態」の 4）。受けた作業場（ask の to.path・handed の place・
    その場で受けた taken の by.place の最後の物）と retired の行の path を照合する。"""

    def state(self, rows: list[LogRow]) -> str:
        return asks_of(run(rows))[A]["state"]

    def test_retired_after_receiving_without_delivery_fails(self) -> None:
        self.assertEqual(self.state([ask(A, 1), retired(5)]), "failed")
        self.assertEqual(self.state([ask(A, 1), retired(5, path="/co/dept/")]), "failed")   # パスの書き方の差（末尾の /）は同じ場所

    def test_other_retired_rows_do_not_fail_the_ask(self) -> None:
        self.assertEqual(self.state([retired(0.5), ask(A, 1)]), "working")                   # 受ける前に畳んだ部署
        self.assertEqual(self.state([ask(A, 1), retired(5, status="kept")]), "working")      # 畳まずに残した
        self.assertEqual(self.state([ask(A, 1), retired(5, path="/co/other")]), "working")   # 別の部署
        self.assertEqual(self.state([ask(A, 1), delivered(D1, A, 3, []), retired(5)]), "completed")   # 結果報告の後に畳んだ

    def test_the_place_handed_or_taken_later_is_matched(self) -> None:
        handed: LogRow = {"id": A, "kind": "handed", "at": 2, "place": "/co/dept2"}
        self.assertEqual(self.state([ask(A, 1, status="queued"), handed, retired(3, path="/co/dept2")]), "failed")
        self.assertEqual(self.state([ask(A, 1, status="queued"), handed, retired(3)]), "working")   # 渡した先は dept2
        taken: LogRow = {"id": A, "kind": "taken", "at": 2, "to": {"name": "担当"}, "by": {"place": "/co/dept3"}}
        self.assertEqual(self.state([ask(A, 1, status="queued"), taken, retired(3, path="/co/dept3")]), "failed")

    def test_an_ask_moved_to_a_successor_follows_the_successor(self) -> None:
        moved: LogRow = {"id": A, "kind": "inherited", "at": 2, "to": {"company": "co", "name": "後継", "path": "/co/heir"}}
        self.assertEqual(self.state([ask(A, 1, status="queued"), moved, retired(3)]), "working")   # 前の部署は、移した後に畳んでよい
        self.assertEqual(self.state([ask(A, 1, status="queued"), moved, retired(3, path="/co/heir")]), "failed")


if __name__ == "__main__":
    unittest.main()
