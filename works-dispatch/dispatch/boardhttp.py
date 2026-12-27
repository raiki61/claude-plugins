"""--board の HTTP の受け手（ページ・/data・/text・/health・/events と /api/v1/ の道）と、API の認証の外れを遅らせる Fails。
ログの写し（boardsnap）・読み手（boardview）・起動と止める手順（board）は持たない。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3。"""

from __future__ import annotations

import http.server
import json
import os
import re
import sys
import threading
import time
import typing
import urllib.parse

import api_core
import api_tokens
import installed
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from boardtypes import TokenOwner
    from boardtypes import ApiBody, BoardApi
    from collections.abc import Callable, Iterable
    import boardsnap
    from taskcore.wordtypes import ClaimOp

APP = "works-dispatch-board"
PING = 15        # ページへの空の知らせの間隔（秒）。つながりが切れたのを両側が知るため
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PAGE_HEADERS = (   # ページに答える口（書き込むボタン）が在るので、ほかのサイトの枠に入れさせない（クリックジャッキングを断る）
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
)

# ---- API（/api/v1/。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3） ----

API = "/api/v1/"
BODY_MAX = 64 * 1024   # POST の本文の上限（超えれば 413）
SLOW_AFTER = 5         # 同じ相手からの認証の外れがこの数を超えたら、応答を遅らせる
SLOW_MAX = 30          # 遅らせる秒の上限
API_ROUTES = (         # (メソッド, 道の形, 要る範囲, 名前)
    ("GET", re.compile(r"tasks"), "read", "tree"),
    ("GET", re.compile(r"tasks/([^/]+)"), "read", "task"),
    ("GET", re.compile(r"questions"), "read", "questions"),
    ("GET", re.compile(r"events"), "read", "events"),
    ("POST", re.compile(r"tasks"), "ask", "add"),
    ("POST", re.compile(r"tasks/([^/]+)/notes"), "ask", "note"),
    ("POST", re.compile(r"questions/([^/]+)/settle"), "owner", "settle"),
    ("POST", re.compile(r"tasks/([^/]+)/(claim|heartbeat|release)"), "ask", "claim"),
)
CLAIM_OPS: dict[str, ClaimOp] = {"claim": "acquire", "heartbeat": "renew", "release": "release"}


class Fails:
    """認証の外れを相手ごとに数え、続いたら応答を遅らせる（総当たりを遅くする）。通れば数を消す。"""

    def __init__(self, pause: Callable[[float], object] = time.sleep) -> None:
        self.count: dict[str, int] = {}
        self.lock, self.pause = threading.Lock(), pause

    def failed(self, key: str) -> None:
        with self.lock:
            n = self.count[key] = self.count.get(key, 0) + 1
        print(f"注記: API の認証の外れ（相手 {key}・続けて {n} 回）", file=sys.stderr, flush=True)
        if n > SLOW_AFTER:
            self.pause(min(2 ** (n - SLOW_AFTER - 1), SLOW_MAX))

    def passed(self, key: str) -> None:
        with self.lock:
            self.count.pop(key, None)


class _BoardHandler(http.server.BaseHTTPRequestHandler):
    """--board の HTTP の受け手。snap（Snapshot）・page（ページの字）・api（/api/v1/ の部品か None）は、handler が作る子のクラスに持たせる。"""

    snap: boardsnap.Snapshot
    page: bytes
    api: BoardApi | None = None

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

    def _api(self, method: str) -> None:
        """/api/v1/ の道。Host の検査（POST は Origin の検査も）の後に呼ぶ。認証は Authorization の Bearer トークンだけ（cookie を使わない
        ので CSRF を受けない。CORS を許すヘッダーは返さない）。--board のページの答える口も、ページに埋めた鍵でこの道を通る。"""
        if self.api is None:
            return self._json(404, {"reason": "not_found"})
        hit = self._api_route(method)
        if hit is None:
            return self._json(404, {"reason": "not_found"})
        need, name, args = hit
        who = self._api_caller(need)
        if who is None:   # 認証か範囲で断った（応答は送った）
            return None
        body = self._api_body() if method == "POST" else {}
        if body is None:   # 本文を断った（応答は送った）
            return None
        core, now = self.api["core"], time.time()
        if name == "events":
            return self._events(api_only=True)
        if name in ("tree", "task", "questions"):
            return self._api_read(name, args, core, now)
        return self._api_write(name, args, body, who, core)

    def _api_route(self, method: str) -> tuple[str, str, tuple[str, ...]] | None:
        """要求の道に当たる API_ROUTES の (要る範囲, 名前, 道から取った値)。当たらなければ None。"""
        rest = urllib.parse.unquote(self.path.split("?", 1)[0][len(API):])
        return next(((need, name, m.groups()) for verb, pattern, need, name in API_ROUTES
                     if verb == method and (m := pattern.fullmatch(rest))), None)

    def _api_caller(self, need: str) -> TokenOwner | None:
        """Bearer トークンの持ち主（api_tokens.Tokens.who）。トークンが外れるか範囲 need が足りなければ、401 か 403 を返して None。"""
        assert self.api is not None   # 呼ぶ _api が、部品の無いときは先に 404 を返す
        auth = self.headers.get("Authorization") or ""
        key = self.client_address[0] if self.client_address else "-"
        who: TokenOwner | None = self.api["tokens"].who(auth[7:].strip()) if auth[:7].lower() == "bearer " else None
        if who is None:
            self.api["fails"].failed(key)
            self._json(401, {"reason": "unauthorized"}, [("WWW-Authenticate", "Bearer")])
            return None
        self.api["fails"].passed(key)
        if not api_tokens.allowed(who["scope"], need):
            self._json(403, {"reason": "scope", "said": f"範囲 {who['scope']} では {need} の操作はできない"})
            return None
        return who

    def _api_body(self) -> ApiBody | None:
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
        return typing.cast("ApiBody", body)   # 上で JSON のオブジェクトと確かめた本文

    def _api_read(self, name: str, args: tuple[str, ...], core: api_core.Core, now: float) -> None:
        """GET の tree・task・questions。今の射影と持ち主の問いを読んで返す。"""
        self.snap.fresh()
        with self.snap.cond:
            view, qs = self.snap.view, self.snap.qs
        if name == "tree":
            return self._json(200, api_core.public_tree(view, now))
        if name == "questions":
            # 問いの並びは集まり（set）などを含みうるので、字にできない値は字に直して返す（_json の default=str）
            return self._json(200, api_core.public_questions(qs))
        code, got = core.task_view(view, AskId(args[0]), now)
        return self._json(code, got)

    def _api_write(self, name: str, args: tuple[str, ...], body: ApiBody, who: TokenOwner, core: api_core.Core) -> None:
        """POST の add・note・settle・claim。core に渡し、503 なら Retry-After を添えて返す。"""
        if name == "add":
            code, got = core.add_task(body, who["name"])
        elif name == "note":
            code, got = core.add_note(AskId(args[0]), body, who["name"])
        elif name == "settle":
            code, got = core.settle(args[0], body, who["name"])
        else:
            if body.get("claimant") is None:
                return self._json(400, {"reason": "bad_request", "said": "claimant が要る"})
            code, got = core.claim(CLAIM_OPS[args[1]], AskId(args[0]), api_core.Taker(who["name"], str(body.get("claimant"))),
                                   body.get("ttl_seconds"), body.get("fence"))
        headers = [("Retry-After", str(got.get("retry_after")))] if code == 503 and got.get("retry_after") else []
        return self._json(code, got, headers)

    def do_POST(self) -> None:
        if not self._local():
            return self._json(403, {"reason": "host"})
        if not self._same_origin():
            return self._json(403, {"reason": "origin"})
        if not self.path.startswith(API):
            return self._json(405, {"reason": "method_not_allowed"})
        return self._api("POST")

    def do_GET(self) -> None:
        api = self.path.startswith(API)
        if not self._local():
            if api:
                return self._json(403, {"reason": "host"})
            return self._send(403, "text/plain; charset=utf-8", "ローカルの名前（localhost）で開く\n".encode("utf-8"))
        if api:
            return self._api("GET")
        return self._page_get()

    def _page_get(self) -> None:
        """API でない GET（ページ・/data・/health・/events・/text）に答える。ほかの道は 404。"""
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
        """/health の中身（APP の名前・版・pid・cwd・通知の状態）の JSON の字。running がこれを読んで、動いている --board を見分ける。"""
        snap = self.snap
        return json.dumps({"app": APP, "version": installed.plugin_version(), "pid": os.getpid(), "cwd": os.getcwd(),
                           "notify": snap.notifier.state() if snap.notifier is not None else {"enabled": False}},
                          ensure_ascii=False).encode("utf-8")

    def _events(self, api_only: bool = False) -> None:
        """/events はページへ中身ごと流す。/api/v1/events（api_only）は、射影が変わったことと版の数だけを流す（中身は GET で読む）。"""
        snap = self.snap
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with snap.cond:
            snap.clients += 1
        def say(body: bytes, ver: int) -> bytes:
            if api_only:
                return b"event: changed\ndata: " + json.dumps({"version": ver}).encode("utf-8") + b"\n\n"
            return b"event: update\ndata: " + body + b"\n\n"
        try:
            body, seen = snap.fresh()
            self.wfile.write(say(body, seen))
            self.wfile.flush()
            while True:
                body, ver = snap.wait(seen, PING)
                self.wfile.write(say(body, ver) if ver != seen else b": ping\n\n")
                self.wfile.flush()
                seen = ver
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):  # noqa: S110
            pass   # ページを閉じた（切れたら流すのをやめるだけ）
        finally:
            with snap.cond:
                snap.clients -= 1


def handler(snap: boardsnap.Snapshot, page: bytes, api: BoardApi | None = None) -> type[_BoardHandler]:
    """api は {"core": api_core.Core, "tokens": api_tokens.Tokens, "fails": Fails} か None（/api/v1/ を出さない）。
    返すのは、この 3 つを持たせた _BoardHandler の子のクラス（http.server の受け手。呼ぶたびに別のクラス）。"""
    return type("H", (_BoardHandler,), {"snap": snap, "page": page, "api": api})
