"""持ち主の TODO のダッシュボード（docs/board.md）: カードと列の読み方・持ち主の問いと閉じた印・--settle・待ち受けの Host の照合。台帳は一時のフォルダの本物。"""

import argparse
import contextlib
import http.client
import http.server
import io
import json
import pathlib
import tempfile
import threading
import types
import unittest
from unittest import mock

from . import schemacheck
import board
from nodes import deliver, ledger

A, B = "20261201-000001-aaaaaa", "20261201-000002-bbbbbb"
D1, D2 = "20261202-000001-111111", "20261202-000002-222222"

KANBAN = """# TODO

## 今日

### 書類を出す
  - due: 2026-12-05
  - tags: [事務, 税]
  - priority: high
  - steps:
      - [x] 用紙を取る
      - [ ] 書いて出す
    ```md
    ## 見出しに見えるメモ
    ### これも札ではない
    ```

### 人と話す
  - tags: []

## 済

### 終わった札
  - due: 2026-12-01
"""


def ask(i, at, company="co"):
    return {"id": i, "kind": "ask", "at": at, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
            "to": {"company": company, "name": "担当", "path": "/co/dept"}, "file": None}


def delivered(i, ask_id, at, holders, file=None):
    return {"id": i, "kind": "deliver", "ask": ask_id, "at": at, "from": {"name": "担当"}, "file": file,
            "holders": [{"holder": h, "ask": None} for h in holders]}


CHOOSE, CONFIRM = deliver.OWNER_KEYS["owner:choose"], deliver.OWNER_KEYS["owner:confirm"]


class Kanban(unittest.TestCase):
    def test_columns_cards_fields_steps_and_memo(self):
        cards = board.kanban(KANBAN, "/t.md")
        self.assertEqual([c["title"] for c in cards], ["書類を出す", "人と話す", "終わった札"])   # コードブロックの中の見出しは札にしない
        first = cards[0]
        self.assertEqual((first["due"], first["tags"], first["priority"], first["column"]), ("2026-12-05", ["事務", "税"], "high", "今日"))
        self.assertEqual(first["steps"], [1, 2])
        self.assertEqual(first["checklist"], [[True, "用紙を取る"], [False, "書いて出す"]])   # カードを開くと全部のチェックを出す
        self.assertEqual(first["text"], "書いて出す")   # 残った最初の手
        self.assertIn("見出しに見えるメモ", first["note"])
        self.assertEqual((cards[1]["tags"], cards[1]["steps"], cards[1]["due"]), ([], None, None))
        self.assertEqual([c["done"] for c in cards], [False, False, True])   # 済の列の札は done
        self.assertEqual({c["kind"] for c in cards}, {"card"})
        self.assertEqual(len({c["id"] for c in cards}), 3)

    def test_columns_follow_the_md_order_and_keep_empty_ones(self):
        # コードブロックの中の ## は列にしない・カードの無い列も出す
        self.assertEqual(board.columns(KANBAN + "\n## 後で\n", "/t.md"),
                         [{"name": "今日", "file": "/t.md", "done": False, "no": 1}, {"name": "済", "file": "/t.md", "done": True, "no": 2},
                          {"name": "後で", "file": "/t.md", "done": False, "no": 3}])
        self.assertEqual([c["colno"] for c in board.kanban(KANBAN)], [1, 1, 2])   # カードは何番目の列に居るかを持つ

    def test_a_due_that_is_not_a_date_is_dropped(self):
        self.assertIsNone(board.kanban("## a\n### b\n  - due: 来週\n")[0]["due"])


class Questions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = pathlib.Path(self.tmp.name, "co", ".git", "company", "inbox")
        self.inbox.mkdir(parents=True)

    def summary(self, name, questions):
        """受付箱に置く形の要約（頭書きの [[open]] を本文の「残った疑問」に直した物）。"""
        p = self.inbox / name
        p.write_text(f"## 結論\n済んだ\n\n## {deliver.OPEN}\n{deliver.render_open(questions)}\n", encoding="utf-8")
        return str(p)

    def test_owner_questions_are_read_from_the_stored_summary(self):
        f = self.summary("d1.md", [{"question": "A と B のどちらを採るか", "holder": "owner:choose"},
                                   {"question": "部署で追う", "holder": B},
                                   {"question": "出す前に確かめる 担当者: の字を含む問い", "holder": "owner:confirm"}])
        text = pathlib.Path(f).read_text(encoding="utf-8")
        self.assertEqual(board.owner_questions_of(text), [("choose", "A と B のどちらを採るか"),
                                                          ("confirm", "出す前に確かめる 担当者: の字を含む問い")])

    def test_owner_questions_are_read_from_front_matter_too(self):
        text = '+++\n[[open]]\nquestion = "選ぶ"\nholder = "owner:choose"\n\n[[open]]\nquestion = "x"\nholder = "my_notes"\n+++\n## 結論\nx\n'
        self.assertEqual(board.owner_questions_of(text), [("choose", "選ぶ")])

    def test_only_owner_holders_count_and_settled_closes_them(self):
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}, {"question": "二", "holder": "owner:confirm"}])
        rows = ledger.merge([ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM], f1), delivered(D2, B, 3, ["割り振り"]),
                             delivered(D1, A, 2, [CHOOSE, CONFIRM], f1) | {"copy": True}])   # 2 つの台帳に在る同じ納品は 1 度だけ
        view = ledger.build(rows)
        qs = board.questions(rows, view)
        self.assertEqual([(q["id"], q["kind"], q["text"], q["company"]) for q in qs],
                         [(f"{D1}#1", "choose", "一", "co"), (f"{D1}#2", "confirm", "二", "co")])
        rows2 = rows + [{"id": "x1", "kind": board.SETTLED, "at": 5, "deliver": D1, "ask": A, "n": [2]}]
        self.assertEqual([q["settled"] for q in board.questions(rows2, view)], [None, 5])
        rows3 = rows2 + [{"id": "x2", "kind": board.SETTLED, "at": 6, "deliver": D1, "ask": A, "n": None}]
        self.assertEqual([q["settled"] for q in board.questions(rows3, view)], [6, 5])

    def test_a_count_that_does_not_match_the_ledger_keeps_the_items_without_text(self):
        f1 = self.summary("d1.md", [{"question": "一", "holder": "owner:choose"}])
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CHOOSE], f1)]
        self.assertEqual([q["text"] for q in board.questions(rows, ledger.build(rows))], [None, None])

    def test_failed_deliveries_and_notices_are_skipped(self):
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE]) | {"status": "failed"}, delivered(D2, A, 3, [CHOOSE]) | {"to": "担当"}]
        self.assertEqual(board.questions(rows, ledger.build(rows), read=lambda _: None), [])

    def test_pick_by_delivery_or_ask_and_number(self):
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE, CONFIRM]), ask(B, 3), delivered(D2, B, 4, [CHOOSE])]
        qs = board.questions(rows, ledger.build(rows), read=lambda _: None)
        self.assertEqual([q["id"] for q in board.pick(qs, "111111")], [f"{D1}#1", f"{D1}#2"])
        self.assertEqual([q["id"] for q in board.pick(qs, "111111#2")], [f"{D1}#2"])
        self.assertEqual([q["id"] for q in board.pick(qs, B)], [f"{D2}#1"])   # 頼みの受付なら、その納品の問い
        self.assertEqual(board.pick(qs, "ffffff"), [])
        self.assertEqual(board.pick(qs, "#1"), [])


class Model(unittest.TestCase):
    def test_items_waits_and_done_events(self):
        rows = [ask(A, 1), delivered(D1, A, 2, [CHOOSE]), {"id": D1 + "s", "kind": board.SETTLED, "at": 9, "deliver": D1, "ask": A},
                ask(B, 3, company="other"), {"id": B, "kind": "waiting", "at": 4, "why": "持ち主の答え", "parked": True},
                ask("20261201-000003-cccccc", 5), {"id": "20261201-000003-cccccc", "kind": "deliver", "ask": "20261201-000003-cccccc",
                                                   "at": 7, "from": {"name": "担当"}, "file": None}]
        view = ledger.build(rows)
        got = board.model(rows, view, board.kanban(KANBAN, "/t.md"), now=10, inboxes=["/x/co/.git/company/inbox"], read=lambda _: None,
                          cols=board.columns(KANBAN, "/t.md"))
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        kinds = [i["kind"] for i in got["items"]]
        self.assertEqual(kinds.count("choose"), 0)   # 閉じた問いは出さない
        wait = next(i for i in got["items"] if i["kind"] == "waiting")
        self.assertEqual((wait["ask"], wait["company"], wait["parked"], wait["since"], wait["text"]), (B, "other", True, 4, "持ち主の答え"))
        self.assertEqual(kinds.count("card"), 3)
        self.assertEqual(sorted(e["what"] for e in got["done"]), ["ask", "ask", "settled"])   # A と C の納品と、D1 の問いを閉じた行
        self.assertEqual(got["inboxes"], [{"path": "/x/co/.git/company/inbox", "company": "co"}])
        self.assertEqual([c["name"] for c in got["columns"]], ["今日", "済"])   # ページのカンバンはこの順に列を並べる
        json.dumps(got, ensure_ascii=False)   # そのままページへ流せる


class CardAsks(unittest.TestCase):
    """カード（親）の字に書いた受付番号から、頼み（子）と、そこから派生した頼みを結ぶ。"""

    def test_cards_own_the_asks_they_name_and_their_children(self):
        C, E = "20261201-000003-cccccc", "20261201-000004-eeeeee"
        rows = [ask(A, 1), ask(B, 2) | {"cause": A}, ask(C, 3), ask(E, 4),
                delivered("20261201-000009-dddddd", C, 5, [])]
        view = ledger.build(rows)
        md = f"## 今日\n### 調べる\n  - steps:\n      - [ ] 調べ（受付 {A[-6:]}）を読む\n### 書く\n    ```md\n    - 依頼 {C}\n    ```\n"
        cards = board.kanban(md, "/t.md")
        refs, asks = board.card_asks(cards, view)
        self.assertEqual(refs, {cards[0]["id"]: [A], cards[1]["id"]: [C]})   # 末尾 6 文字でも、全部でも当てる
        self.assertEqual((asks[A]["card"], asks[B]["card"], asks[C]["card"]), (cards[0]["id"], cards[0]["id"], cards[1]["id"]))   # 子の頼みも親のカードへ
        self.assertEqual(asks[A]["children"], [B])
        self.assertIsNone(asks[E]["card"])   # どのカードにも属さない動いている頼みも出す
        self.assertEqual(asks[C]["state"], "done")   # カードに結んだ頼みは済んでいても出す

    def test_an_ask_named_on_two_cards_goes_to_the_first_only(self):
        view = ledger.build([ask(A, 1), ask(B, 2) | {"cause": A}])
        cards = board.kanban(f"## a\n### 先 {A[-6:]}\n### 後 {A[-6:]} と {B[-6:]}\n", "/t.md")
        refs, asks = board.card_asks(cards, view)
        self.assertEqual(refs, {cards[0]["id"]: [A]})   # 後のカードには、先のカードの木に入った頼みを出さない（同じ依頼を 2 度描かない）
        self.assertEqual(asks[B]["card"], cards[0]["id"])

    def test_unknown_or_ambiguous_numbers_are_ignored(self):
        X1, X2 = "20261201-000005-abcdef", "20261202-000006-abcdef"
        view = ledger.build([ask(X1, 1), ask(X2, 2)])
        refs, asks = board.card_asks(board.kanban("## a\n### b abcdef と 123456\n", "/t.md"), view)
        self.assertEqual(refs, {})   # 末尾で 2 件に当たる番号・台帳に無い番号は結ばない
        self.assertEqual({a["card"] for a in asks.values()}, {None})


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
        patch = mock.patch.object(board.chat, "session_of", lambda env: "s1")
        patch.start()
        self.addCleanup(patch.stop)
        f = str(self.inbox / "d1.md")
        for r in (ask(A, 1), delivered(D1, A, 100, [CHOOSE, CONFIRM], f), ask(B, 3), delivered(D2, B, 900, [CHOOSE], f)):
            deliver.log(str(self.inbox), r)

    def call(self, **kw):
        a = argparse.Namespace(**{"settle": None, "before": None, "text": None, "dry_run": False, **kw})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = board.settle(a, self.ports, str(self.root))
        return rc, buf.getvalue()

    def settled(self):
        return [r for r in deliver.records(str(self.inbox)) if r.get("kind") == board.SETTLED]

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
        with mock.patch.object(board.remind, "parse_on", lambda text: 500.0):
            rc, out = self.call(settle=[], before="2026-12-01", dry_run=True)
            self.assertEqual(rc, 0, out)
            self.assertIn("全 2 件", out)
            self.assertEqual(self.settled(), [])
            self.call(settle=[], before="2026-12-01")
        got = self.settled()
        self.assertEqual([(r["deliver"], r["n"]) for r in got], [(D1, None)])   # 納品の問いを全部閉じるなら n は無し
        self.assertNotIn("why", got[0])

    def test_it_refuses_unknown_targets_and_missing_arguments(self):
        self.assertEqual(self.call(settle=["ffffff"])[0], 2)
        self.assertEqual(self.call(settle=[])[0], 2)
        self.assertEqual(self.call(settle=[], before="来週")[0], 2)
        self.assertEqual(self.settled(), [])


class Server(unittest.TestCase):
    """待ち受けは手元の名前（Host が localhost・127.0.0.1・::1）の要求だけに答える（DNS rebinding を断る）。"""

    def setUp(self):
        snap = types.SimpleNamespace(md=[], fresh=lambda: (b'{"schema": 1}', 1))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), board.handler(snap, b"<html></html>"))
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
        self.assertEqual((status, json.loads(body)["app"]), (200, board.APP))
        self.assertEqual(self.get("/nothing", "localhost")[0], 404)


if __name__ == "__main__":
    unittest.main()
