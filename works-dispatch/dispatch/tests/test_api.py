"""受け口の層（api_core）と --board の /api/v1/ の道の試験。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3・7。"""

from __future__ import annotations

import http.client
import http.server
import json
import os
import stat
import subprocess
import tempfile
import threading
import typing
import unittest

from taskcore.ids import AskId
from taskcore.logs import InboxDir
from kit import procx
import api_core
import api_reserve
import api_tokens
import board
import boardhttp
import boardsnap
from nodes import deliver
from .portstubs import BarePorts
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any
    from typing_extensions import TypeGuard
    from apitypes import ApiAnswer, TaskAnswer
    from taskcore.viewtypes import Lease, LedgerView, TaskView
    from apitypes import AskRequest, EntryOut, NoteRequest, SettleRequest

TID = AskId("20261207-010203-abcdef")
TID2 = AskId("20261207-010204-123456")
NID = AskId("20261207-010205-fedcba")


def bare_task(tid: AskId, lease: Lease | None) -> TaskView:
    """番号と lease のほかは何も無い射影のタスク 1 件。"""
    return {"id": tid, "title": None, "state": "working", "created": None, "updated": None, "parent": None, "parent_by": None, "children": [],
            "follows": [], "reminders": [], "questions": [], "notes": 0, "to": {"company": None, "name": None}, "why": None, "closed": None,
            "assignee": None, "lease": lease, "open": True, "label": "", "progress": "", "from": None, "file": None}


def is_task(got: TaskAnswer | ApiAnswer) -> TypeGuard[TaskAnswer]:
    return "task" in got


class Seen(typing.TypedDict, total=False):
    """打ったコマンドの控え。"""

    cmd: list[str]
    env: Mapping[str, str]


class FakeCore(api_core.Core):
    """受け口の層の偽物。呼ばれた物を seen に控え、決めた答えを返す。"""

    def __init__(self, seen: list[tuple[object, ...]], env: Mapping[str, str]) -> None:
        super().__init__(None, lambda i: None, env=env)
        self.seen = seen

    def add_task(self, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        self.seen.append(("add", body, who))
        return 202, {"id": TID, "state": "starting"}

    def add_note(self, tid: AskId, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        self.seen.append(("note", tid, body["text"], who))
        return 200, {"id": NID, "task": tid}

    def settle(self, qid: str, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        self.seen.append(("settle", qid, who))
        return 200, {"question": qid, "already": False, "closed": 1}

    def claim(self, op: str, tid: AskId, taker: api_core.Taker, ttl: object = None, fence: object = None) -> tuple[int, ApiAnswer]:
        self.seen.append(("claim", op, taker.prefix, taker.name))
        return 200, {"lease": None}

    def task_view(self, view: LedgerView, tid: AskId, now: float | None = None) -> tuple[int, TaskAnswer | ApiAnswer]:
        return 404, {"reason": "not_found"}


class Snap(boardsnap.Snapshot):
    """ログを読まず、空の中身を返す見張りの偽物。"""

    def __init__(self) -> None:
        super().__init__([], lambda cwd: None)
        self.view = {"schema": 1, "tasks": {}, "roots": [], "reminders": {}}

    def fresh(self) -> tuple[bytes, int]:
        return b"{}", 1


class Env(unittest.TestCase):
    """XDG の置き場を一時のフォルダに向ける。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"XDG_STATE_HOME": os.path.join(self.tmp.name, "state"), "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config")}

    def inbox(self, name: str = "co") -> InboxDir:
        path = InboxDir(os.path.join(self.tmp.name, name, ".git", "company", "inbox"))
        os.makedirs(path, exist_ok=True)
        return path


class Tokens(Env):
    def test_new_writes_only_the_hash_with_mode_600_and_who_finds_it(self) -> None:
        path = api_tokens.tokens_path(self.env)
        value = api_tokens.new_token(path, "memoria", "owner")
        text = open(path, encoding="utf-8").read()
        self.assertNotIn(value, text)
        self.assertIn(api_tokens._hash(value), text)
        if os.name != "nt":   # Windows の chmod は読み取り専用の印しか持たず、0o600 は 0o666 と読める（POSIX の権限が無い）
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(api_tokens.Tokens(path).who(value), {"name": "memoria", "scope": "owner"})
        self.assertIsNone(api_tokens.Tokens(path).who("wrong"))
        self.assertIsNone(api_tokens.Tokens(path).who(""))

    def test_refuses_local_bad_names_bad_scope_and_duplicates(self) -> None:
        path = api_tokens.tokens_path(self.env)
        for name, scope in (("local", "ask"), (api_tokens.PAGE, "read"), ("Bad", "ask"), ("a/b", "ask"), ("x" * 65, "ask"), ("muse", "admin")):
            with self.assertRaises(ValueError):
                api_tokens.new_token(path, name, scope)
        api_tokens.new_token(path, "muse", "ask")
        with self.assertRaises(ValueError):
            api_tokens.new_token(path, "muse", "read")

    def test_the_page_token_is_checked_like_file_entries_but_never_written(self) -> None:
        # --board のページの鍵（範囲 owner・名前 board）は extra で渡し、ファイルの項目と同じく比べる。ファイルには書かない
        path = api_tokens.tokens_path(self.env)
        value, entry = api_tokens.page_token()
        tokens = api_tokens.Tokens(path, extra=[entry])
        self.assertEqual(tokens.who(value), {"name": api_tokens.PAGE, "scope": "owner"})
        self.assertIsNone(tokens.who(value[:-1]))
        self.assertFalse(os.path.exists(path))
        other = api_tokens.new_token(path, "muse", "ask")
        self.assertEqual((given(tokens.who(value))["name"], given(tokens.who(other))["name"]), (api_tokens.PAGE, "muse"))
        self.assertNotIn(value, open(path, encoding="utf-8").read())
        self.assertNotEqual(api_tokens.page_token()[0], value)   # 起動ごとに別の鍵

    def test_revoke_takes_effect_without_restart(self) -> None:
        path = api_tokens.tokens_path(self.env)
        value = api_tokens.new_token(path, "muse", "ask")
        tokens = api_tokens.Tokens(path)
        self.assertIsNotNone(tokens.who(value))
        self.assertTrue(api_tokens.revoke_token(path, "muse"))
        self.assertIsNone(tokens.who(value))
        self.assertFalse(api_tokens.revoke_token(path, "muse"))

    def test_scopes_are_ordered(self) -> None:
        self.assertTrue(api_tokens.allowed("owner", "ask"))
        self.assertTrue(api_tokens.allowed("ask", "read"))
        self.assertFalse(api_tokens.allowed("ask", "owner"))
        self.assertFalse(api_tokens.allowed("read", "ask"))


class Reservations(Env):
    def test_create_is_exclusive_and_update_replaces(self) -> None:
        res = api_reserve.Reservations(os.path.join(self.tmp.name, "r"))
        self.assertTrue(res.create(TID, {"id": TID, "state": "starting"}))
        self.assertFalse(res.create(TID, {"id": TID, "state": "other"}))
        self.assertEqual(given(res.read(TID))["state"], "starting")
        res.update(TID, {"id": TID, "state": "sent"})
        self.assertEqual(given(res.read(TID))["state"], "sent")
        self.assertEqual([n for n in os.listdir(res.folder) if n.endswith(".tmp")], [])

    def test_starting_with_a_dead_pid_turns_failed(self) -> None:
        res = api_reserve.Reservations(os.path.join(self.tmp.name, "r"))
        res.create(TID, {"id": TID, "state": "starting", "pid": 2 ** 22 + 12345})
        # Windows では処理が居るかを確かめない（os.kill は 0 を渡しても処理を止める）ので、居ない pid でも starting のまま
        self.assertEqual(given(res.live(TID))["state"], "failed" if os.name != "nt" else "starting")
        self.assertTrue(procx.alive(2 ** 22 + 12345, posix=False))
        res.create(TID2, {"id": TID2, "state": "starting", "pid": os.getpid()})
        self.assertEqual(given(res.live(TID2))["state"], "starting")


class Fake:
    """値を返す入口の代わり。呼ばれた要求を覚え、決めた答えを返す。"""

    def __init__(self, check: EntryOut | None = None, launch: EntryOut | None = None, note: EntryOut | None = None, settle: EntryOut | None = None) -> None:
        self.calls: list[tuple[str, Mapping[str, object]]] = []
        self.check = check or {"rc": 0, "said": "ok"}
        self.launch = launch
        self.note_answer = note or {"rc": 0, "said": "ok"}
        self.settle_answer = settle or {"rc": 0, "said": "ok", "closed": 1}

    def ask(self, req: AskRequest, check: bool) -> EntryOut:
        self.calls.append(("check" if check else "launch", req))
        if check:
            return self.check
        return self.launch or {"rc": 0, "said": "ok", "id": AskId(req["id"])}

    def note(self, req: NoteRequest) -> EntryOut:
        self.calls.append(("note", req))
        return self.note_answer

    def settle(self, req: SettleRequest) -> EntryOut:
        self.calls.append(("settle", req))
        return self.settle_answer


def core(env: Mapping[str, str], fake: Fake, inbox_for: Callable[[str], tuple[InboxDir | None, InboxDir | None] | None] = lambda i: None, spawn: Callable[[Callable[[], None]], object] | None = None) -> api_core.Core:
    return api_core.Core(api_core.Entries(fake.ask, fake.note, fake.settle), inbox_for, now=lambda: 1800000000.0, env=env,
                         spawn=spawn or (lambda f: f()))


class AddTask(Env):
    BODY = {"to": "claude-plugins", "title": "題", "text": "本文", "single": True, "id": TID}

    def test_check_refusal_is_422_and_leaves_no_reservation(self) -> None:
        fake = Fake(check={"rc": 2, "said": "止めた: 結び忘れ"})
        c = core(self.env, fake)
        code, got = c.add_task(dict(self.BODY), "memoria")
        self.assertEqual((code, got["said"]), (422, "止めた: 結び忘れ"))
        self.assertIsNone(c.res.read(TID))

    def test_accepted_is_202_then_launch_writes_the_result(self) -> None:
        fake = Fake()
        pending: list[Callable[[], None]] = []
        c = core(self.env, fake, spawn=pending.append)
        code, got = c.add_task(dict(self.BODY), "memoria")
        self.assertEqual((code, got), (202, {"id": TID, "state": "starting"}))
        req = fake.calls[0][1]
        self.assertEqual((req["boss"], req["via"], req["id"]), ("memoria", "api", TID))
        self.assertEqual(given(c.res.read(TID))["state"], "starting")
        pending[0]()
        self.assertEqual(given(c.res.read(TID))["state"], "sent")

    def test_same_id_same_body_returns_the_first_answer_even_when_failed(self) -> None:
        fake = Fake(launch={"rc": 1, "said": "起動できない"})
        c = core(self.env, fake)
        c.add_task(dict(self.BODY), "memoria")
        code, got = c.add_task(dict(self.BODY), "memoria")
        self.assertEqual((code, got["state"]), (200, "failed"))
        self.assertEqual([k for k, _ in fake.calls], ["check", "launch"])   # 2 度目は起動し直さない

    def test_same_id_other_body_or_token_is_409(self) -> None:
        c = core(self.env, Fake())
        c.add_task(dict(self.BODY), "memoria")
        self.assertEqual(c.add_task({**self.BODY, "text": "別"}, "memoria")[0], 409)
        self.assertEqual(c.add_task(dict(self.BODY), "muse")[0], 409)

    def test_held_points_get_at_the_running_task(self) -> None:
        c = core(self.env, Fake(launch={"rc": 0, "said": "同じ中身", "id": TID2}))
        c.add_task(dict(self.BODY), "memoria")
        self.assertEqual(given(c.res.read(TID))["held"], TID2)
        view: LedgerView = {"schema": 1, "tasks": {TID2: bare_task(TID2, None)}, "roots": [], "reminders": {}}
        code, got = c.task_view(view, TID, now=0)
        assert is_task(got)
        self.assertEqual((code, got["requested"], got["task"]["id"]), (200, TID, TID2))

    def test_bad_fields_are_400(self) -> None:
        c = core(self.env, Fake())
        for bad in ({"to": "x", "title": "t"}, {**self.BODY, "title": "a\nb"}, {**self.BODY, "id": "x"},
                    {**self.BODY, "assignee": "noslash"}, {**self.BODY, "single": "yes"}):
            self.assertEqual(c.add_task(bad, "memoria")[0], 400, bad)


class AddNote(Env):
    def test_starting_target_is_503_with_retry_after(self) -> None:
        c = core(self.env, Fake())
        c.res.create(TID, {"kind": "ask", "id": TID, "state": "starting", "pid": os.getpid()})
        code, got = c.add_note(TID, {"text": "足し"}, "memoria")
        self.assertEqual((code, got["retry_after"]), (503, api_core.RETRY_AFTER))

    def test_held_target_redirects_the_note(self) -> None:
        fake = Fake()
        c = core(self.env, fake)
        c.res.create(TID, {"kind": "ask", "id": TID, "state": "held", "held": TID2})
        code, got = c.add_note(TID, {"text": "足し"}, "memoria")
        self.assertEqual((code, got["task"], fake.calls[0][1]["task"]), (200, TID2, TID2))

    def test_resend_with_the_same_note_id_returns_the_first_answer(self) -> None:
        fake = Fake()
        c = core(self.env, fake)
        first = c.add_note(TID, {"text": "足し", "id": NID}, "memoria")
        again = c.add_note(TID, {"text": "足し", "id": NID}, "memoria")
        self.assertEqual(first, again)
        self.assertEqual(len([k for k, _ in fake.calls if k == "note"]), 1)
        self.assertEqual(c.add_note(TID, {"text": "違う", "id": NID}, "memoria")[0], 409)

    def test_reserved_but_unanswered_note_found_in_the_log_is_not_added_twice(self) -> None:
        inbox = self.inbox()
        deliver.log(inbox, {"id": NID, "kind": "note", "ask": TID, "at": 1.0})
        fake = Fake()
        c = core(self.env, fake, inbox_for=lambda i: (inbox, inbox))
        dig = api_core._digest({"task": TID, "text": "足し"}, "memoria")
        c.res.create(NID, {"kind": "note", "id": NID, "task": TID, "digest": dig})
        self.assertEqual(c.add_note(TID, {"text": "足し", "id": NID}, "memoria")[0], 200)
        self.assertEqual(fake.calls, [])

    def test_refused_note_is_422(self) -> None:
        c = core(self.env, Fake(note={"rc": 2, "said": "止めた: もう結果報告した"}))
        self.assertEqual(c.add_note(TID, {"text": "足し"}, "memoria")[0], 422)


class Settle(Env):
    def test_already_closed_is_200_with_already(self) -> None:
        c = core(self.env, Fake(settle={"rc": 0, "said": "もう閉じている", "already": True, "closed": 0}))
        code, got = c.settle("abcdef#1", {}, "memoria")
        self.assertEqual((code, got["already"]), (200, True))

    def test_bad_question_id_is_400(self) -> None:
        self.assertEqual(core(self.env, Fake()).settle("../x", {}, "memoria")[0], 400)

    def test_an_answer_is_passed_on_and_where_it_went_comes_back(self) -> None:
        fake = Fake(settle={"rc": 0, "said": "ok", "closed": 1, "answer_to": "co/窓口"})
        code, got = core(self.env, fake).settle("abcdef#1", {"answer": "A にする"}, "memoria")
        self.assertEqual((code, got["answer_to"]), (200, "co/窓口"))
        self.assertEqual(fake.calls[-1][1]["answer"], "A にする")

    def test_answer_must_be_text_alone(self) -> None:
        c = core(self.env, Fake())
        for body in ({"answer": 1}, {"answer": "  "}, {"answer": "A", "why": "B"}):
            self.assertEqual(c.settle("abcdef#1", body, "memoria")[0], 400, body)


class Claim(Env):
    def setUp(self) -> None:
        super().setUp()
        self.box = self.inbox()
        deliver.log(self.box, {"id": TID, "kind": "ask", "at": 1.0, "status": "sent", "title": "t",
                               "to": {"company": "co", "name": "dept"}, "from": {"name": "memoria"}})
        self.now = [1000.0]
        self.c = api_core.Core(None, lambda i: (self.box, self.box) if i == TID else None, now=lambda: self.now[0], env=self.env)

    def test_acquire_heartbeat_release_write_claim_rows(self) -> None:
        code, got = self.c.claim("acquire", TID, api_core.Taker("memoria", "phone"))
        self.assertEqual((code, given(got["lease"])["claimant"], given(got["lease"])["fence"]), (200, "memoria/phone", 1))
        self.assertEqual(self.c.claim("acquire", TID, api_core.Taker("muse", "ai"))[0], 409)
        self.now[0] += 10
        self.assertEqual(self.c.claim("renew", TID, api_core.Taker("memoria", "phone"), fence=1)[0], 200)
        self.assertEqual(self.c.claim("release", TID, api_core.Taker("memoria", "phone"), fence=1)[0], 200)
        rows = [r for r in deliver.records(self.box) if r.get("kind") == "claim"]
        self.assertEqual([r["op"] for r in rows], ["acquire", "renew", "release"])
        self.assertTrue(all(r["id"] == TID and r["from"] == {"name": "memoria"} and r["via"] == "api" for r in rows))

    def test_unknown_task_is_404_and_bad_input_is_400(self) -> None:
        self.assertEqual(self.c.claim("acquire", TID2, api_core.Taker("memoria", "phone"))[0], 404)
        self.assertEqual(self.c.claim("acquire", TID, api_core.Taker("memoria", "Bad/Name"))[0], 400)
        self.assertEqual(self.c.claim("renew", TID, api_core.Taker("memoria", "phone"))[0], 400)   # fence の書き忘れ

    def test_public_task_hides_an_expired_lease(self) -> None:
        t = bare_task(TID, {"claimant": "memoria/phone", "lease_expires_at": 10.0, "ttl_seconds": 300, "fence": 1})
        self.assertIsNotNone(api_core.public_task(t, 9.0)["lease"])
        self.assertIsNone(api_core.public_task(t, 10.0)["lease"])


class Routes(Env):
    """--board の /api/v1/ の道（受け口の層は偽物）。"""

    def setUp(self) -> None:
        super().setUp()
        path = api_tokens.tokens_path(self.env)
        self.owner = api_tokens.new_token(path, "memoria", "owner")
        self.reader = api_tokens.new_token(path, "viewer", "read")
        self.seen: list[tuple[object, ...]] = []
        fake_core = FakeCore(self.seen, self.env)
        snap = Snap()
        # --board と同じ組み方: /api/v1/ の組とページの鍵を board._api_wiring で作り、鍵をページに埋める
        api, self.page_key = board._api_wiring(snap, BarePorts(env=self.env), lambda inbox_for: fake_core)
        given(api)["fails"] = boardhttp.Fails(pause=lambda s: None)
        page = board.page_with_key(b"<html><head>" + board.KEY_SLOT + b"</head></html>", self.page_key)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), boardhttp.handler(snap, page, api))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method: str, path: str, token: str | None = None, body: object = None, kind: str = "application/json", host: str = "localhost", origin: str | None = None) -> tuple[int, Any, dict[str, str]]:
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Host": host} | ({"Origin": origin} if origin is not None else {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if data is not None:
            headers["Content-Type"] = kind
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        got = r.status, json.loads(r.read() or b"null"), dict(r.getheaders())
        c.close()
        return got

    def test_no_or_wrong_token_is_401(self) -> None:
        self.assertEqual(self.call("GET", "/api/v1/tasks")[0], 401)
        self.assertEqual(self.call("GET", "/api/v1/tasks", token="nope")[0], 401)

    def test_read_scope_reads_but_cannot_write(self) -> None:
        self.assertEqual(self.call("GET", "/api/v1/tasks", token=self.reader)[0], 200)
        self.assertEqual(self.call("POST", "/api/v1/tasks", token=self.reader, body={})[0], 403)

    def test_owner_posts_a_task_and_settles(self) -> None:
        code, got, _ = self.call("POST", "/api/v1/tasks", token=self.owner, body={"to": "x", "title": "t", "text": ""})
        self.assertEqual((code, got["id"]), (202, TID))
        self.assertEqual(self.seen[0][2], "memoria")
        self.assertEqual(self.call("POST", "/api/v1/questions/abcdef%231/settle", token=self.owner, body={})[0], 200)
        self.assertIn(("settle", "abcdef#1", "memoria"), self.seen)

    def test_claim_route_maps_the_verb_and_prefixes_the_token_name(self) -> None:
        self.assertEqual(self.call("POST", f"/api/v1/tasks/{TID}/heartbeat", token=self.owner, body={"claimant": "phone", "fence": 1})[0], 200)
        self.assertIn(("claim", "renew", "memoria", "phone"), self.seen)

    def test_post_checks_content_type_and_json(self) -> None:
        self.assertEqual(self.call("POST", "/api/v1/tasks", token=self.owner, body={}, kind="text/plain")[0], 415)
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        c.request("POST", "/api/v1/tasks", body=b"{x", headers={"Host": "localhost", "Content-Type": "application/json",
                                                                 "Authorization": f"Bearer {self.owner}"})
        self.assertEqual(c.getresponse().status, 400)
        c.close()

    def test_foreign_host_is_refused_and_no_cors_header(self) -> None:
        self.assertEqual(self.call("GET", "/api/v1/tasks", token=self.owner, host="evil.example")[0], 403)
        _, _, headers = self.call("GET", "/api/v1/tasks", token=self.owner)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_unknown_api_path_is_404(self) -> None:
        self.assertEqual(self.call("GET", "/api/v1/nope", token=self.owner)[0], 404)

    def test_the_page_carries_its_key_and_refuses_to_be_framed(self) -> None:
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        c.request("GET", "/", headers={"Host": "localhost"})
        r = c.getresponse()
        body, headers = r.read(), dict(r.getheaders())
        c.close()
        self.assertIn(f'content="{self.page_key}"'.encode("ascii"), body)
        self.assertEqual(headers.get("Content-Security-Policy"), "frame-ancestors 'none'")   # 答える口が在るので、ほかのページの枠に入れない
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_the_page_key_answers_through_the_settle_route_as_board(self) -> None:
        # ページの「送る」と同じ要求（答えを届けて閉じる）。書いた人の名前は board（閉じの記録の from と、届けた答えの送り手に残る）
        self.assertEqual(self.call("POST", "/api/v1/questions/abcdef%231/settle", token=self.page_key, body={"answer": "A にする"})[0], 200)
        self.assertEqual(self.seen, [("settle", "abcdef#1", api_tokens.PAGE)])

    def test_a_post_from_another_origin_is_refused_before_the_token_is_read(self) -> None:
        port = self.server.server_address[1]
        for origin in ("http://evil.example", "null", f"http://127.0.0.1:{port}"):
            code, got, _ = self.call("POST", "/api/v1/questions/abcdef%231/settle", token=self.page_key, body={},
                                     host=f"localhost:{port}", origin=origin)
            self.assertEqual((code, got["reason"]), (403, "origin"), origin)
        self.assertEqual(self.seen, [])
        same = self.call("POST", "/api/v1/questions/abcdef%231/settle", token=self.page_key, body={}, host=f"localhost:{port}",
                         origin=f"http://localhost:{port}")
        self.assertEqual(same[0], 200)   # ボード自身のページからの要求と、Origin を付けない要求（curl など）は通る

    def test_without_the_api_there_is_no_page_key(self) -> None:
        snap = boardsnap.Snapshot([], lambda cwd: None)
        self.assertEqual(board._api_wiring(snap, BarePorts(env=self.env), None), (None, ""))
        page = b"<head>" + board.KEY_SLOT + b"</head>"
        self.assertEqual(board.page_with_key(page, ""), page)   # 鍵が空のページは答える口を出さない


class Entries(unittest.TestCase):
    """dispatch.py の値を返す入口が、CLI と同じコマンドを、会話の id を外した環境で打つこと。"""

    def test_ask_runs_the_cli_with_front_matter_and_without_the_session(self) -> None:
        import apicmds
        seen: Seen = {}

        def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            seen["cmd"], seen["env"] = cmd, kw["env"]
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        ask, note, settle = apicmds.api_entries("/x", env={"CLAUDE_CODE_SESSION_ID": "s", "HOME": "/h"}, run=run)
        got = given(ask)({"to": "co", "title": "T \"q\"", "text": "本文", "boss": "memoria", "via": "api", "id": TID, "single": True,
                          "under": None, "area": None, "assignee": None}, True)
        self.assertEqual(got["rc"], 0)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", seen["env"])
        cmd = seen["cmd"]
        self.assertIn("--dry-run", cmd)
        self.assertIn("--single", cmd)
        (text,) = [x for x in cmd if x.startswith("--text=")]
        self.assertTrue(text.startswith('--text=+++\ntitle = "T \\"q\\""\n+++\n'))
        self.assertIn(f"--id={TID}", cmd)

    def test_values_starting_with_a_dash_stay_values(self) -> None:
        import apicmds
        import dispatch
        seen: Seen = {}

        def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")
        _, note, settle = apicmds.api_entries("/x", env={}, run=run)
        given(note)({"task": TID, "text": "--board", "boss": "-x", "via": "api", "id": NID})
        self.assertIn("--text=--board", seen["cmd"])
        self.assertIn("--from-name=-x", seen["cmd"])
        args = dispatch._parser().parse_args(seen["cmd"][2:])
        self.assertEqual((args.text, args.from_name, args.note), ("--board", "-x", TID))
        # 答えを届けて閉じる呼びも、答えの字と書いた人の名前を値のまま渡す
        given(settle)({"question": "abcdef#1", "why": None, "answer": "--A", "boss": "-y", "via": "api"})
        self.assertIn("--text=--A", seen["cmd"])
        self.assertIn("--from-name=-y", seen["cmd"])
        args = dispatch._parser().parse_args(seen["cmd"][2:])
        self.assertEqual((args.settle, args.answer, args.text, args.from_name), (["abcdef#1"], True, "--A", "-y"))


if __name__ == "__main__":
    unittest.main()
