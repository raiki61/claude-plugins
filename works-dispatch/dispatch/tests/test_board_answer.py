"""ダッシュボードの「答える」の口（boardanswer と、boardhttp の POST の道）の試験。決めた事は docs/board.md の「持ち主の問いにボードから答える」。"""

from __future__ import annotations

import http.client
import http.server
import json
import pathlib
import subprocess
import threading
import typing
import unittest

import board
import boardanswer
import boardhttp
import boardsnap
import dispatch

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any
    from apitypes import ApiAnswer
    from boardtypes import SettleOut

QID = "abcdef#1"


class Shell:
    """dispatch.py の --settle を打つ代わり。打った字と環境を控え、--result に out を書き、終了の値 rc で終わる。"""

    def __init__(self, out: SettleOut | None = None, rc: int = 0) -> None:
        self.out, self.rc = out, rc
        self.cmd: list[str] = []
        self.env: Mapping[str, str] = {}

    def __call__(self, cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        self.cmd, self.env = cmd, kw["env"]
        if self.out is not None:
            pathlib.Path(cmd[cmd.index("--result") + 1]).write_text(json.dumps(self.out), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, self.rc, "止めた: 訳" if self.rc else "ok", "")


class Settler(unittest.TestCase):
    """--settle を CLI と同じコマンドで打ち、その結果をページへの答えに直すこと。"""

    def test_an_answer_is_passed_on_and_where_it_went_comes_back(self) -> None:
        shell = Shell({"closed": 1, "already": False, "answer_to": "co/窓口", "answer_status": "noticed"})
        code, got = boardanswer.Settler("/x", {"CLAUDE_CODE_SESSION_ID": "s", "HOME": "/h"}, shell).answer(QID, {"answer": "--A"})
        self.assertEqual((code, got), (200, {"question": QID, "already": False, "closed": 1, "answer_to": "co/窓口", "answer_status": "noticed"}))
        self.assertEqual(shell.env, {"HOME": "/h"})   # --board を立てた会話の答えにしない
        args = dispatch._parser().parse_args(shell.cmd[2:])   # - で始まる答えも、値のまま渡る
        self.assertEqual((args.settle, args.answer, args.text, args.from_name), ([QID], True, "--A", boardanswer.SENDER))

    def test_closing_without_an_answer_keeps_the_reason_only(self) -> None:
        shell = Shell({"closed": 0, "already": True})
        code, got = boardanswer.Settler("/x", {}, shell).answer(QID, {"why": "会話で答えた"})
        self.assertEqual((code, got.get("already"), got.get("answer_to")), (200, True, None))
        args = dispatch._parser().parse_args(shell.cmd[2:])
        self.assertEqual((args.settle, args.answer, args.text), ([QID], False, "会話で答えた"))

    def test_a_refusal_is_422_and_a_crash_is_500_with_what_was_said(self) -> None:
        for rc, want in ((2, 422), (1, 500)):
            code, got = boardanswer.Settler("/x", {}, Shell(rc=rc)).answer(QID, {"answer": "A"})
            self.assertEqual((code, got.get("said")), (want, "止めた: 訳"))

    def test_a_malformed_request_is_400_and_runs_nothing(self) -> None:
        shell = Shell()
        bad: tuple[tuple[str, dict[str, object]], ...] = (("../x", {}), (QID, {"answer": 1}), (QID, {"answer": "  "}), (QID, {"answer": "A", "why": "B"}))
        for qid, body in bad:
            self.assertEqual(boardanswer.Settler("/x", {}, shell).answer(qid, body)[0], 400, (qid, body))
        self.assertEqual(shell.cmd, [])


class FakeSettler(boardanswer.Settler):
    """呼ばれた問いと本文を控え、閉じたと答える。"""

    def __init__(self) -> None:
        super().__init__("/x", {})
        object.__setattr__(self, "seen", [])

    seen: list[tuple[str, Mapping[str, object]]]

    def answer(self, qid: str, body: Mapping[str, object]) -> tuple[int, ApiAnswer]:
        self.seen.append((qid, body))
        return 200, {"question": qid, "already": False, "closed": 1}


class Route(unittest.TestCase):
    """「答える」の道。--board と同じ組み方で待ち受けを立てる（--settle だけ偽物）。"""

    PATH = "/api/v1/questions/abcdef%231/settle"

    def setUp(self) -> None:
        self.settler = FakeSettler()
        api = board.answer_api(self.settler)
        api["fails"] = boardhttp.Fails(pause=lambda s: None)
        self.key = api["key"]
        page = board.page_with_key(b"<html><head>" + board.KEY_SLOT + b"</head></html>", self.key)
        snap = boardsnap.Snapshot([], lambda cwd: None)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), boardhttp.handler(snap, page, api))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method: str, path: str, body: bytes = b"{}", **headers: str) -> tuple[int, bytes, dict[str, str]]:
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        c.request(method, path, body=body if method == "POST" else None, headers={"Host": "localhost"} | {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        got = r.status, r.read(), dict(r.getheaders())
        c.close()
        return got

    def post(self, path: str = PATH, body: bytes = b"{}", key: str | None = None, **headers: str) -> int:
        return self.call("POST", path, body, **{"Authorization": f"Bearer {self.key if key is None else key}", "Content_Type": "application/json", **headers})[0]

    def test_the_page_key_opens_the_route(self) -> None:
        self.assertEqual(self.post(body=json.dumps({"answer": "A にする"}).encode("utf-8")), 200)
        self.assertEqual(self.settler.seen, [(QID, {"answer": "A にする"})])

    def test_no_or_wrong_key_is_401(self) -> None:
        self.assertEqual(self.post(key="nope"), 401)
        self.assertEqual(self.post(key=""), 401)
        self.assertEqual(self.call("POST", self.PATH, Content_Type="application/json")[0], 401)
        self.assertEqual(self.settler.seen, [])

    def test_every_start_makes_another_key(self) -> None:
        self.assertNotEqual(board.answer_api(self.settler)["key"], self.key)

    def test_the_body_must_be_a_small_json_object(self) -> None:
        self.assertEqual(self.post(Content_Type="text/plain"), 415)
        self.assertEqual(self.post(body=b"{x"), 400)
        self.assertEqual(self.post(body=b"[]"), 400)
        self.assertEqual(self.call("POST", self.PATH, b"", Authorization=f"Bearer {self.key}", Content_Type="application/json",
                                   Content_Length=str(boardhttp.BODY_MAX + 1))[0], 413)
        self.assertEqual(self.settler.seen, [])

    def test_only_the_settle_route_takes_a_post(self) -> None:
        self.assertEqual(self.post("/api/v1/tasks"), 404)
        self.assertEqual(self.post("/data"), 404)
        self.assertEqual(self.call("GET", self.PATH)[0], 404)

    def test_the_page_carries_its_key_and_refuses_to_be_framed(self) -> None:
        _, body, headers = self.call("GET", "/")
        self.assertIn(f'content="{self.key}"'.encode("ascii"), body)
        self.assertEqual(headers.get("Content-Security-Policy"), "frame-ancestors 'none'")   # 答える口が在るので、ほかのページの枠に入れない
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_a_post_from_another_host_or_origin_is_refused(self) -> None:
        port = self.server.server_address[1]
        self.assertEqual(self.post(Host="evil.example"), 403)
        for origin in ("http://evil.example", "null", f"http://127.0.0.1:{port}"):
            self.assertEqual(self.post(Host=f"localhost:{port}", Origin=origin), 403, origin)
        self.assertEqual(self.settler.seen, [])
        # ボード自身のページからの要求は通る（Origin を付けない要求も、鍵が合えば通る）
        self.assertEqual(self.post(Host=f"localhost:{port}", Origin=f"http://localhost:{port}"), 200)


if __name__ == "__main__":
    unittest.main()
