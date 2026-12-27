"""持ち主の TODO のダッシュボード（docs/board.md）のうち、--settle（問いを閉じる）と待ち受けのサーバー（/text・Host の照合）の試験。ログは一時のフォルダの本物。"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import http.server
import io
import json
import pathlib
import tempfile
import threading
import typing
import unittest
from unittest import mock
from taskcore.ids import AskId, SessionId
from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import schemacheck
import boardhttp
import boardsettle
import boardsnap
import posts
import roster
import wakemark
from nodes import deliver, wake
from ports import chat, term
from taskcore import ledger, remind
from taskcore.questions import SETTLED
from .board_cases import A, B, D1, D2, rid, ask, delivered, copied, CHOOSE, CONFIRM
from .portstubs import BarePorts, GitStub, swap
from .typed import given, noted

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow
    from waketypes import WakeMark
    from wiring import Ports


class _Git(GitStub):
    """root の下の作業フォルダにだけ、git の置き場 common を答える。"""

    def __init__(self, root: str = "", common: str | None = None) -> None:
        self.root, self.common = root, common

    def common_dir(self, cwd: str) -> str | None:
        return self.common if str(cwd).startswith(self.root) else None


class Settle(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name, "co")
        self.inbox = self.root / ".git" / "company" / "inbox"
        self.box = InboxDir(str(self.inbox))
        self.inbox.mkdir(parents=True)
        self.now = 1000.0
        common = str(self.root / ".git")
        self.ports = BarePorts(git=_Git(str(self.root), common))
        self.ports.attrs = lambda path: Attrs.of({})
        self.ports.now = lambda: self.now
        patch = swap(chat, "session_of", chat.session_of)(lambda env: SessionId("s1"))
        patch.start()
        self.addCleanup(patch.stop)
        f = str(self.inbox / "d1.md")
        for r in (ask(A, 1), delivered(D1, A, 100, [CHOOSE, CONFIRM], f), ask(B, 3), delivered(D2, B, 900, [CHOOSE], f)):
            deliver.log(self.box, r)

    def call(self, **kw: object) -> tuple[int, str]:
        a = argparse.Namespace(**{"settle": None, "before": None, "text": None, "dry_run": False, "copies": False, "answer": False, "config": None,
                                  **kw})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = boardsettle.settle(a, self.ports, str(self.root))
        return rc, buf.getvalue()

    def settled(self) -> list[LogRow]:
        return [r for r in deliver.records(self.box) if r.get("kind") == SETTLED]

    def test_one_question_then_the_rest(self) -> None:
        rc, out = self.call(settle=["111111#2"], text="決めた")
        self.assertEqual(rc, 0, out)
        got = self.settled()
        self.assertEqual([(r["deliver"], r["ask"], r["n"], r["why"]) for r in got], [(D1, A, [2], "決めた")])
        rows = deliver.records(self.box)
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.assertIn("もう閉じている", self.call(settle=["111111#2"])[1])
        self.call(settle=[A])
        self.assertEqual([r["n"] for r in self.settled()], [[2], [1]])

    def test_before_closes_the_old_backlog_and_dry_run_writes_nothing(self) -> None:
        self.now = 2000.0
        with swap(remind, "parse_on", remind.parse_on)(lambda text: 500.0):
            rc, out = self.call(settle=[], before="2026-12-01", dry_run=True)
            self.assertEqual(rc, 0, out)
            self.assertIn("全 2 件", out)
            self.assertEqual(self.settled(), [])
            self.call(settle=[], before="2026-12-01")
        got = self.settled()
        self.assertEqual([(r["deliver"], r["n"]) for r in got], [(D1, None)])   # 結果報告の問いを全部閉じるなら n は無し
        self.assertNotIn("why", got[0])

    def copies(self) -> tuple[pathlib.Path, tuple[str, str, str], tuple[str, str, str]]:
        """子 C1 の結果報告 E1 の問いを、窓口 C2（E2）と相談 C3（E3）が of で写して上へ返した 3 段。E1 は別の会社の受信箱に在る。"""
        other = pathlib.Path(self.tmp.name, "other", ".git", "company", "inbox")
        box = InboxDir(str(other))
        other.mkdir(parents=True)
        C1, C2, C3, E1, E2, E3 = rid(201), rid(202), rid(203), rid(301), rid(302), rid(303)
        deliver.log(box, ask(C1, 10, company="other"))   # 向こうのログ（--settle は元の結果報告の在る受信箱に書く）
        for r in (ask(C3, 10), ask(C2, 11, cause=C3), ask(C1, 12, cause=C2, company="other"),
                  delivered(E1, C1, 200, [CHOOSE], str(other / "e1.md")),
                  copied(E2, C2, 300, f"{E1}#1", str(self.inbox / "e2.md")), copied(E3, C3, 400, f"{E1}#1", str(self.inbox / "e3.md"))):
            deliver.log(self.box, r)
        return other, (E1, E2, E3), (C1, C2, C3)

    def test_settling_any_copy_closes_the_original_and_every_copy(self) -> None:
        other, (E1, E2, E3), _ = self.copies()
        rc, out = self.call(settle=[E2[-6:]], text="写しで答えた")
        self.assertEqual(rc, 0, out)
        self.assertIn("写しと元を一緒に閉じた", out)
        self.assertEqual(sorted((r["deliver"], r["n"], r["why"]) for r in self.settled()), [(E2, None, "写しで答えた"), (E3, None, "写しで答えた")])
        there = [r for r in deliver.records(InboxDir(str(other))) if r.get("kind") == SETTLED]
        self.assertEqual([(r["deliver"], r["n"]) for r in there], [(E1, None)])
        self.assertIn("もう閉じている", self.call(settle=[E1])[1])
        self.assertIn("もう閉じている", self.call(settle=[E3])[1])

    def test_settling_the_original_closes_the_copies(self) -> None:
        other, (E1, E2, E3), (C1, _, _) = self.copies()
        rc, out = self.call(settle=[C1])
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(r["deliver"] for r in self.settled()), [E2, E3])
        self.assertEqual([r["deliver"] for r in deliver.records(InboxDir(str(other))) if r.get("kind") == SETTLED], [E1])

    def test_copies_closes_the_open_original_of_an_answered_copy(self) -> None:
        """of の無かった頃の写し: 窓口 C2 が子 C1 の問いを指さずに写して返し（E2）、持ち主が E2 を閉じた。元の E1 が開いたまま残る。"""
        C1, C2, E1, E2, E4 = rid(211), rid(212), rid(311), rid(312), rid(314)
        seed: tuple[LogRow, ...] = (ask(C2, 10), ask(C1, 11, cause=C2), delivered(E1, C1, 200, [CHOOSE]), delivered(E2, C2, 300, [CONFIRM]),
                                    {"id": AskId(rid(401)), "kind": SETTLED, "at": 350, "deliver": E2, "ask": C2, "n": None},
                                    delivered(E4, C1, 500, [CHOOSE]))   # 写しの後に届いた子の問いは写しでない（拾わない）
        for r in seed:
            deliver.log(self.box, r)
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

    def test_copies_leaves_an_open_copy_made_with_of_after_the_answered_delivery(self) -> None:
        """C2 の E2 を閉じた後に、C2 が子 C1 の問いを of で写して E5 で返した（まだ開いている）。--copies は拾わない。"""
        C1, C2, E1, E2, E5 = rid(221), rid(222), rid(321), rid(322), rid(325)
        seed: tuple[LogRow, ...] = (ask(C2, 10), ask(C1, 11, cause=C2), delivered(E1, C1, 200, [CHOOSE]), delivered(E2, C2, 300, [CONFIRM]),
                                    {"id": AskId(rid(402)), "kind": SETTLED, "at": 350, "deliver": E2, "ask": C2, "n": None},
                                    copied(E5, C2, 500, f"{E1}#1"))
        for r in seed:
            deliver.log(self.box, r)
        self.assertIn("閉じる問いは無い", self.call(settle=[], copies=True)[1])

    def test_it_refuses_unknown_targets_and_missing_arguments(self) -> None:
        self.assertEqual(self.call(settle=["ffffff"])[0], 2)
        self.assertEqual(self.call(settle=[])[0], 2)
        self.assertEqual(self.call(settle=[], before="来週")[0], 2)
        self.assertEqual(self.settled(), [])


class Answer(Settle):
    """--settle --answer: 持ち主の答えは、タスクの状態（部署が次の仕事に移った・畳まれた）によらず、問いを載せた結果報告を受けた会話へ届き、
    問いが閉じる（タスク c76400。部署の誰も受けていないタスクの問いに、ボードから答えると止まった）。"""

    def setUp(self) -> None:
        super().setUp()
        self.told: list[tuple[str, str, wake.Letter, posts.Caller, list[str]] | str] = []

        def told(to: str, inbox: InboxDir, letter: wake.Letter, caller: posts.Caller, notes: list[str]) -> tuple[str, str]:
            return noted(self.told, (to, inbox, letter, caller, notes), ("noticed", "待ち受けが渡す"))
        tell = swap(posts, "tell", posts.tell)(told)
        tell.start()
        self.addCleanup(tell.stop)
        self.D3, self.C = rid(501), rid(502)
        (self.inbox / "d3.md").write_text("+++\nopen = [{question = \"A か B か\", holder = \"owner:choose\"}]\n+++\n", encoding="utf-8")
        seed: tuple[LogRow, ...] = (ask(self.C, 5), {**delivered(self.D3, self.C, 600, [CHOOSE], str(self.inbox / "d3.md")),
                                                    "to": {"name": "窓口", "wake": "co/窓口"}})
        for r in seed:
            deliver.log(self.box, r)

    def test_the_answer_reaches_who_received_the_delivery_and_closes_the_question(self) -> None:
        rc, out = self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする", from_name="board")
        self.assertEqual(rc, 0, out)
        (got,) = self.told
        assert not isinstance(got, str)
        to, inbox, letter, *_ = got
        path, line = letter.path, letter.line
        self.assertEqual((to, inbox), ("co/窓口", self.box))   # 結果報告の行の to.wake と、その結果報告の置き場の受信箱
        self.assertIn("A にする", given(line))
        self.assertIn("board から", given(line))
        self.assertEqual((pathlib.Path(given(path)).parent, pathlib.Path(given(path)).read_text(encoding="utf-8")), (self.inbox, "A にする\n"))
        (row,) = [r for r in self.settled() if r["deliver"] == self.D3]
        answer = dict(row["answer"])
        self.assertEqual((row["why"], answer["to"], answer["status"]), ("A にする", "co/窓口", "noticed"))
        rows = deliver.records(self.box)
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])

    def test_an_answer_to_an_outside_requester_is_refused_and_leaves_no_notice(self) -> None:
        # 外の依頼元（「<口>:<名前>」。会話を持たない）が受けた結果報告の持ち主の問い: 答えを渡す先が無いので --answer は断り、知らせを置かない。
        # 答えずに閉じる --settle はできる（設計 docs/specs/2026-12-16-outside-requester-design.md の 4）
        d4 = rid(503)
        (self.inbox / "d4.md").write_text("+++\nopen = [{question = \"C か D か\", holder = \"owner:choose\"}]\n+++\n", encoding="utf-8")
        deliver.log(self.box, {**delivered(d4, self.C, 700, [CHOOSE], str(self.inbox / "d4.md")), "status": "outside",
                                      "to": {"name": "cli:muse", "wake": None}})
        rc, out = self.call(settle=[f"{d4}#1"], answer=True, text="C にする")
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.told, [])
        self.assertEqual([r for r in self.settled() if r["deliver"] == d4], [])
        rc, out = self.call(settle=[f"{d4}#1"], text="答えずに閉じる")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len([r for r in self.settled() if r["deliver"] == d4]), 1)

    def test_an_answer_to_a_delivery_without_a_file_is_refused_and_can_be_closed_without_it(self) -> None:
        # 要約のファイルの無い結果報告（file が null）は、宛先が在っても、答えを置く受信箱が決まらない
        d4 = rid(504)
        deliver.log(self.box, {**delivered(d4, self.C, 700, [CHOOSE], None), "to": {"name": "窓口", "wake": "co/窓口"}})
        for dry_run in (True, False):
            rc, out = self.call(settle=[f"{d4}#1"], answer=True, text="C にする", dry_run=dry_run)
            self.assertEqual(rc, 2, out)
            self.assertIn("要約のファイル（file）が無く", out)
        self.assertEqual((self.told, [r for r in self.settled() if r["deliver"] == d4]), ([], []))
        rc, out = self.call(settle=[f"{d4}#1"], text="答えずに閉じる")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len([r for r in self.settled() if r["deliver"] == d4]), 1)

    def test_a_closed_question_gets_no_second_answer(self) -> None:
        self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする")
        rc, out = self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.told), 1)
        self.assertIn("もう閉じている", out)

    def test_a_retry_after_a_failed_close_closes_without_a_second_answer(self) -> None:
        # 届けた後に閉じ損ねた（閉じた印を書く前に落ちた）: 打ち直すと、同じ答えの番号の知らせがログに在るので届け直さず閉じる
        real = boardsettle._write_marks

        def tell(to: str, inbox: InboxDir, letter: wake.Letter, caller: posts.Caller, notes: list[str]) -> tuple[str, str]:
            self.told.append(to)
            deliver.log(inbox, {"to": to, "id": letter.id, "kind": "note", "text": letter.line, "at": 1})
            return "noticed", ""
        with mock.patch.object(boardsettle, "_write_marks", side_effect=OSError("落ちた")):
            with swap(posts, "tell", posts.tell)(tell):
                with self.assertRaises(OSError):
                    self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする")
        self.assertEqual(self.told, ["co/窓口"])
        with swap(boardsettle, "_write_marks", boardsettle._write_marks)(real):
            rc, out = self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.told, ["co/窓口"])   # 2 本目は届けていない（ここの tell の偽は self.told に足すので、呼ばれれば増える）
        (row,) = [r for r in self.settled() if r["deliver"] == self.D3]
        self.assertEqual(dict(row["answer"])["status"], "posted")

    def test_dry_run_names_where_the_answer_goes_and_sends_nothing(self) -> None:
        rc, out = self.call(settle=[f"{self.D3}#1"], answer=True, text="A にする", dry_run=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("答えを届ける先: co/窓口", out)
        self.assertEqual((self.told, [r for r in self.settled() if r["deliver"] == self.D3]), ([], []))

    def test_without_a_receiver_one_question_or_an_answer_it_refuses_and_closes_nothing(self) -> None:
        self.assertEqual(self.call(settle=[f"{self.D3}#1"], answer=True)[0], 2)                      # 答えの字が無い
        self.assertEqual(self.call(settle=[A], answer=True, text="A")[0], 2)                         # 問いが 2 つに当たる
        self.assertEqual(self.call(settle=["111111#1"], answer=True, text="A")[0], 2)                # 受けた会話の宛先の無い結果報告
        self.assertEqual(self.call(settle=[], before="2026-12-01", answer=True, text="A")[0], 2)
        self.assertEqual((self.told, self.settled()), ([], []))

    def test_an_answer_to_a_copied_question_goes_to_who_received_the_top_copy(self) -> None:
        other, (E1, E2, E3), _ = self.copies()
        rows = [r for r in deliver.records(self.box) if r.get("id") == E3]
        self.assertEqual(len(rows), 1)
        deliver.log(self.box, {**rows[0], "id": AskId(rid(304)), "at": 450, "holders": rows[0]["holders"], "to": {"name": "司令塔", "wake": "co/司令塔"}})
        rc, out = self.call(settle=[E1], answer=True, text="B にする")
        self.assertEqual(rc, 0, out)
        self.assertEqual([x[0] for x in self.told], ["co/司令塔"])   # 束の代表（一番上へ返した写し）を受けた会話


class Tell(unittest.TestCase):
    """posts.tell: 宛先のログに知らせ（kind note）を置く。待ち受けが居れば待ち受けが渡し、宛先の会話を引けなくても知らせは残す。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = InboxDir(str(pathlib.Path(self.tmp.name, "inbox")))
        pathlib.Path(self.inbox).mkdir()
        self.ports = BarePorts(git=_Git(), now=1000.0)

    def notices(self) -> list[LogRow]:
        return [r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str)]

    def test_a_listener_hands_it_over(self) -> None:
        there: WakeMark = {"names": ["co/窓口"]}
        with swap(wakemark, "listening", wakemark.listening)(lambda inbox, to, *rest: there if to in there["names"] else None):
            got = posts.tell("co/窓口", self.inbox, wake.Letter(AskId("aid"), "/p", "1 行"), posts.Caller(self.ports, "/x"), [])
        self.assertEqual(got[0], "noticed")
        self.assertEqual([(r["to"], r["kind"], r["text"]) for r in self.notices()], [("co/窓口", "note", "1 行")])

    def test_an_unknown_receiver_still_gets_the_notice_in_the_log(self) -> None:
        def gone(config_path: str | None, ports: Ports) -> roster.Survey:
            raise term.Error(["herdr"], "herdr が無い")
        with swap(wakemark, "listening", wakemark.listening)(lambda inbox, to, *rest: None), swap(roster, "survey", roster.survey)(gone):
            status, detail = posts.tell("co/窓口", self.inbox, wake.Letter(AskId("aid"), "/p", "1 行"), posts.Caller(self.ports, "/x"), [])
        self.assertEqual(status, "posted")
        self.assertIn("待ち受けが張られたら届く", detail)
        self.assertEqual([r["to"] for r in self.notices()], ["co/窓口"])


class Server(unittest.TestCase):
    """待ち受けはローカルの名前（Host が localhost・127.0.0.1・::1）の要求だけに答える（DNS rebinding を断る）。/text も同じ守りの下。"""

    def setUp(self) -> None:
        self.asked: list[str] = []
        asked = self.asked

        class Snap(boardsnap.Snapshot):
            def fresh(self) -> tuple[bytes, int]:
                return b'{"schema": 1}', 1

            def text(self, receipt: str) -> bytes | None:
                asked.append(receipt)
                return b'{"id": "x"}' if receipt == A else None
        snap = Snap([], lambda cwd: None)   # 通知の無いボード（/health が読む。notifier は None）
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), boardhttp.handler(snap, b"<html></html>"))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path: str, host: str) -> tuple[int, bytes]:
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host)
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_local_hosts_are_served_and_others_refused(self) -> None:
        port = self.server.server_address[1]
        for host in (f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}", "localhost"):
            self.assertEqual(self.get("/data", host), (200, b'{"schema": 1}'), host)
        self.assertEqual(self.get("/data", f"evil.example:{port}")[0], 403)
        self.assertEqual(self.get("/data", "")[0], 403)
        status, body = self.get("/health", "localhost")
        self.assertEqual((status, json.loads(body)["app"]), (200, boardhttp.APP))
        self.assertEqual(self.get("/nothing", "localhost")[0], 404)

    def test_text_answers_only_receipts_the_snapshot_knows(self) -> None:
        self.assertEqual(self.get(f"/text?id={A}", "localhost"), (200, b'{"id": "x"}'))
        self.assertIn(A, self.asked)   # タスク番号をそのまま引く（パスには直さない）
        self.assertEqual(self.get("/text?id=../../etc/passwd", "localhost")[0], 404)
        self.assertEqual(self.get("/text?id=%2Fetc%2Fpasswd", "localhost")[0], 404)
        self.assertEqual(self.get("/text", "localhost")[0], 404)
        before = list(self.asked)
        self.assertEqual(self.get(f"/text?id={A}", "evil.example")[0], 403)
        self.assertEqual(self.asked, before)   # 断った要求では読まない


if __name__ == "__main__":
    unittest.main()
