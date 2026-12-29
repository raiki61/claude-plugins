"""--board の HTTP の受け手（ページ・/data・/text・/health・/events と、「答える」の道）と、鍵の外れを遅らせる Fails。ログの写し（boardsnap）・
読み手（boardview）・起動と止める手順（board）・問いを閉じること（boardanswer）は持たない。決めた事は docs/board.md。"""

from __future__ import annotations

import hmac
import http.server
import json
import os
import re
import sys
import threading
import time
import typing
import urllib.parse

import installed
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from boardtypes import BoardApi
    from collections.abc import Callable, Iterable, Mapping
    import boardsnap

APP = "works-dispatch-board"
PING = 15        # ページへの空の知らせの間隔（秒）。つながりが切れたのを両側が知るため
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PAGE_HEADERS = (   # ページに答える口（書き込むボタン）が在るので、ほかのサイトの枠に入れさせない（クリックジャッキングを断る）
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
)

SETTLE = re.compile(r"/api/v1/questions/([^/]+)/settle")   # ページの「答える」の道
BODY_MAX = 64 * 1024   # POST の本文の上限（超えれば 413）
SLOW_AFTER = 5         # 同じ相手からの鍵の外れがこの数を超えたら、応答を遅らせる
SLOW_MAX = 30          # 遅らせる秒の上限


class Fails:
    """鍵の外れを相手ごとに数え、続いたら応答を遅らせる（総当たりを遅くする）。通れば数を消す。"""

    def __init__(self, pause: Callable[[float], object] = time.sleep) -> None:
        self.count: dict[str, int] = {}
        self.lock, self.pause = threading.Lock(), pause

    def failed(self, key: str) -> None:
        with self.lock:
            n = self.count[key] = self.count.get(key, 0) + 1
        print(f"注記: 「答える」の鍵の外れ（相手 {key}・続けて {n} 回）", file=sys.stderr, flush=True)
        if n > SLOW_AFTER:
            self.pause(min(2 ** (n - SLOW_AFTER - 1), SLOW_MAX))

    def passed(self, key: str) -> None:
        with self.lock:
            self.count.pop(key, None)


class _BoardHandler(http.server.BaseHTTPRequestHandler):
    """--board の HTTP の受け手。snap（Snapshot）・page（ページの字）・api（「答える」の口の部品）は、handler が作る子のクラスに持たせる。"""

    snap: boardsnap.Snapshot
    page: bytes
    api: BoardApi

    def log_message(self, *args: object) -> None:
        pass

    def _local(self) -> bool:
        # DNS rebinding（外のページが自分の名前を 127.0.0.1 に向けて読みに来る）を断る: Host がローカルの名前の要求だけ受ける
        host = (self.headers.get("Host") or "").strip()
        name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
        return name in LOCAL_HOSTS

    def _same_origin(self) -> bool:
        """POST の Origin が無いか、ボード自身（http://<Host>）か。ブラウザーはほかのサイトのページからの POST に Origin を付けるので、
        Bearer の鍵（CSRF はこれで通らない）に重ねて、出どころがボードでない要求を断る。Origin を付けない curl などはそのまま通す。"""
        origin = self.headers.get("Origin")
        return origin is None or origin == "http://" + (self.headers.get("Host") or "").strip()

    def _send(self, code: int, kind: str, body: bytes, headers: Iterable[tuple[str, str]] = ()) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, value: object, headers: Iterable[tuple[str, str]] = ()) -> None:
        body = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")   # 射影の値に集まり（set）などが混ざっても落ちない
        self._send(code, "application/json; charset=utf-8", body, headers)

    def _settle(self, qid: str) -> None:
        """「答える」の道（SETTLE）。Host と Origin の検査の後に呼ぶ。認証は、ページに埋めた使い捨ての鍵（Authorization の Bearer）だけ（cookie を
        使わないので CSRF を受けない。CORS を許すヘッダーは返さない）。"""
        if not self._allowed():
            return self._json(401, {"reason": "unauthorized"}, [("WWW-Authenticate", "Bearer")])
        body = self._api_body()
        if body is None:   # 本文を断った（応答は送った）
            return None
        code, got = self.api["settler"].answer(qid, body)
        return self._json(code, got)

    def _allowed(self) -> bool:
        """Authorization の Bearer の値が、ページに埋めた鍵か。外れは相手ごとに数える（Fails）。"""
        api = self.api
        auth = self.headers.get("Authorization") or ""
        given = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        key = self.client_address[0] if self.client_address else "-"
        if not hmac.compare_digest(given.encode("utf-8"), api["key"].encode("utf-8")):
            api["fails"].failed(key)
            return False
        api["fails"].passed(key)
        return True

    def _api_body(self) -> Mapping[str, object] | None:
        """POST の本文の JSON のオブジェクト。形・大きさ・字が違えば、400・413・415 を返して None。"""
        if (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != "application/json":
            self._json(415, {"reason": "unsupported_media_type", "said": "Content-Type は application/json"})
            return None
        try:
            size = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._json(400, {"reason": "bad_request", "said": "Content-Length が数でない"})
            return None
        if size < 0:
            self._json(400, {"reason": "bad_request", "said": "Content-Length が負"})
            return None
        if size > BODY_MAX:
            self._json(413, {"reason": "too_large", "said": f"本文は {BODY_MAX} バイトまで"})
            return None
        try:
            body = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"reason": "bad_request", "said": "本文が JSON に読めない"})
            return None
        if not isinstance(body, dict):
            self._json(400, {"reason": "bad_request", "said": "本文は JSON のオブジェクト"})
            return None
        return body

    def do_POST(self) -> None:
        if not self._local():
            return self._json(403, {"reason": "host"})
        if not self._same_origin():
            return self._json(403, {"reason": "origin"})
        hit = SETTLE.fullmatch(urllib.parse.unquote(self.path.partition("?")[0]))
        return self._settle(hit.group(1)) if hit else self._json(404, {"reason": "not_found"})

    def do_GET(self) -> None:
        if not self._local():
            return self._send(403, "text/plain; charset=utf-8", "ローカルの名前（localhost）で開く\n".encode("utf-8"))
        return self._page_get()

    def _page_get(self) -> None:
        """GET（ページ・/data・/health・/events・/text）に答える。ほかの道は 404。"""
        path, _, query = self.path.partition("?")
        if path == "/":
            return self._send(200, "text/html; charset=utf-8", self.page, PAGE_HEADERS)
        if path == "/data":
            return self._send(200, "application/json; charset=utf-8", self.snap.fresh()[0])
        if path == "/health":
            return self._send(200, "application/json; charset=utf-8", self._health())
        if path == "/events":
            return self._events()
        body = self.snap.text(AskId((urllib.parse.parse_qs(query).get("id") or [""])[0])) if path == "/text" else None
        if body is None:
            return self._send(404, "text/plain; charset=utf-8", b"not found\n")
        return self._send(200, "application/json; charset=utf-8", body)

    def _health(self) -> bytes:
        """/health の中身（APP の名前・版・pid・cwd）の JSON の字。running がこれを読んで、動いている --board を見分ける。"""
        return json.dumps({"app": APP, "version": installed.plugin_version(), "pid": os.getpid(), "cwd": os.getcwd()},
                          ensure_ascii=False).encode("utf-8")

    def _events(self) -> None:
        """/events。ログが変わるたびに、ページへ中身ごと流す（Server-Sent Events）。"""
        snap = self.snap
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with snap.cond:
            snap.clients += 1

        def say(body: bytes) -> bytes:
            return b"event: update\ndata: " + body + b"\n\n"
        try:
            body, seen = snap.fresh()
            self.wfile.write(say(body))
            self.wfile.flush()
            while True:
                body, ver = snap.wait(seen, PING)
                self.wfile.write(say(body) if ver != seen else b": ping\n\n")
                self.wfile.flush()
                seen = ver
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):  # noqa: S110
            pass   # ページを閉じた（切れたら流すのをやめるだけ）
        finally:
            with snap.cond:
                snap.clients -= 1


def handler(snap: boardsnap.Snapshot, page: bytes, api: BoardApi) -> type[_BoardHandler]:
    """snap・page・api（「答える」の口の部品の組）を持たせた _BoardHandler の子のクラス（http.server の受け手。呼ぶたびに別のクラス）。"""
    return type("H", (_BoardHandler,), {"snap": snap, "page": page, "api": api})
