"""MCP の stdio のサーバー（mcp_stdio。dispatch.py --mcp）の試験。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 5 と 13。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import typing
import unittest
import unittest.mock

import api_core
import mcp_stdio
from .portstubs import BarePorts, GitStub
from .typed import given
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from apitypes import ApiAnswer, TaskAnswer
    from taskcore.viewtypes import LedgerView, Question
    from wiring import Ports

TID = AskId("20261207-010203-abcdef")


class FakeCore(api_core.Core):
    """受け口の層の代わり。呼ばれた物を覚え、決めた答えを返す。"""

    def __init__(self) -> None:
        self.seen: list[tuple[object, ...]] = []

    def add_task(self, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        self.seen.append(("add", body, who, via))
        return 202, {"id": TID, "state": "starting"}

    def add_note(self, tid: AskId, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        self.seen.append(("note", tid, body, who, via))
        return 200, {"id": "n", "task": tid}

    def claim(self, op: str, tid: AskId, taker: api_core.Taker, ttl: object = None, fence: object = None) -> tuple[int, ApiAnswer]:
        self.seen.append(("claim", op, tid, taker.prefix, taker.name, ttl, fence, taker.via))
        return 409, {"id": tid, "lease": None, "reason": "held"}

    def task_view(self, view: LedgerView, tid: AskId, now: float | None = None) -> tuple[int, TaskAnswer | ApiAnswer]:
        self.seen.append(("view", tid))
        return 404, {"reason": "not_found"}


def server(scope: str = "ask", core: FakeCore | None = None, view: Mapping[str, object] | None = None,
           qs: Sequence[Mapping[str, object]] = ()) -> mcp_stdio.Server:
    view = view or {"schema": 1, "roots": [], "tasks": {}}
    # 射影と問いは、読むフィールドだけを持つ欠けた形で渡す（足すと、下の「出る形」の期待が変わる）
    read = typing.cast("tuple[LedgerView, list[Question]]", (view, list(qs)))
    return mcp_stdio.Server(core or FakeCore(), lambda: read, scope, now=lambda: 100.0)


def req(i: object, method: str, params: object = None) -> dict[str, object]:
    out: dict[str, object] = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        out["params"] = params
    return out


def answer(s: mcp_stdio.Server, msg: object) -> dict[str, typing.Any]:
    return given(s.handle(msg))


def call(s: mcp_stdio.Server, name: str, args: Mapping[str, object] | None = None) -> tuple[typing.Any, typing.Any]:
    got = answer(s, req(1, "tools/call", {"name": name, "arguments": args or {}}))
    return got.get("result"), got.get("error")


class Protocol(unittest.TestCase):
    def test_initialize_echoes_a_known_version_and_offers_the_latest_otherwise(self) -> None:
        s = server()
        got = answer(s, req(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}))["result"]
        self.assertEqual(got["protocolVersion"], "2025-06-18")
        self.assertEqual(got["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(got["serverInfo"]["name"], "works-dispatch")
        got = answer(s, req(2, "initialize", {"protocolVersion": "1999-01-01"}))["result"]
        self.assertEqual(got["protocolVersion"], mcp_stdio.PROTOCOL)

    def test_notifications_and_client_answers_get_no_reply(self) -> None:
        s = server()
        self.assertIsNone(s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(s.handle({"jsonrpc": "2.0", "id": 9, "result": {}}))

    def test_ping_unknown_method_and_bad_messages(self) -> None:
        s = server()
        self.assertEqual(answer(s, req(1, "ping"))["result"], {})
        self.assertEqual(answer(s, req(2, "resources/list"))["error"]["code"], mcp_stdio.METHOD_NOT_FOUND)
        self.assertEqual(answer(s, [req(3, "ping")])["error"]["code"], mcp_stdio.INVALID_REQUEST)   # 束ねた要求は受けない
        self.assertEqual(answer(s, {"id": 4, "method": "ping"})["error"]["code"], mcp_stdio.INVALID_REQUEST)
        self.assertEqual(answer(s, req(5, "tools/call", ["x"]))["error"]["code"], mcp_stdio.INVALID_PARAMS)


class Tools(unittest.TestCase):
    def names(self, scope: str) -> list[str]:
        return [t["name"] for t in answer(server(scope), req(1, "tools/list"))["result"]["tools"]]

    def test_read_scope_lists_only_reads_and_settle_is_never_listed(self) -> None:
        self.assertEqual(self.names("read"), ["list_tasks", "get_task", "list_questions"])
        self.assertEqual(self.names("ask"), ["list_tasks", "get_task", "list_questions", "ask", "note", "claim", "heartbeat", "release"])
        for tool in answer(server("ask"), req(1, "tools/list"))["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIn("readOnlyHint", tool["annotations"])

    def test_odd_names_params_and_arguments_are_invalid_params_not_a_crash(self) -> None:
        s = server()
        for params in ({"name": ["x"]}, {"name": {"a": 1}}, {"name": None}, {"name": "ask", "arguments": []}):
            self.assertEqual(answer(s, req(1, "tools/call", params))["error"]["code"], mcp_stdio.INVALID_PARAMS, params)
        bad: tuple[object, ...] = ([], 0, "x")
        for listed in bad:
            self.assertEqual(answer(s, req(2, "tools/list", listed))["error"]["code"], mcp_stdio.INVALID_PARAMS, listed)

    def test_a_hidden_tool_is_an_unknown_tool(self) -> None:
        _, err = call(server("read"), "ask", {"to": "x", "title": "t", "text": ""})
        self.assertEqual(err["code"], mcp_stdio.INVALID_PARAMS)
        _, err = call(server("ask"), "settle", {})
        self.assertEqual(err["code"], mcp_stdio.INVALID_PARAMS)

    def test_ask_goes_to_the_core_as_local_via_mcp(self) -> None:
        core = FakeCore()
        result, _ = call(server(core=core), "ask", {"to": "co", "title": "t", "text": "x"})
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], {"status": 202, "id": TID, "state": "starting"})
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        self.assertEqual(core.seen, [("add", {"to": "co", "title": "t", "text": "x"}, api_core.LOCAL, "mcp")])

    def test_claim_tools_map_to_the_ops_and_a_refusal_is_a_tool_error(self) -> None:
        core = FakeCore()
        s = server(core=core)
        result, _ = call(s, "heartbeat", {"task": TID, "claimant": "me", "fence": 2})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["reason"], "held")
        call(s, "claim", {"task": TID, "claimant": "me", "ttl_seconds": 600})
        call(s, "release", {"task": TID, "claimant": "me", "fence": 2})
        self.assertEqual([x[1] for x in core.seen], ["renew", "acquire", "release"])
        self.assertTrue(all(x[3] == api_core.LOCAL and x[7] == "mcp" for x in core.seen))

    def test_task_ids_that_are_not_strings_are_400_without_calling_the_core(self) -> None:
        core = FakeCore()
        s = server(core=core)
        for name, args in (("get_task", {"id": 5}), ("note", {"task": None, "text": "x"}), ("claim", {"claimant": "me"})):
            result, _ = call(s, name, args)
            self.assertEqual(result["structuredContent"]["status"], 400, name)
        self.assertEqual(core.seen, [])

    def test_reads_use_the_public_shapes(self) -> None:
        view = {"schema": 1, "roots": [TID], "tasks": {TID: {"id": TID, "file": "/secret", "lease": {"lease_expires_at": 50.0}}}}
        qs: list[dict[str, object]] = [{"id": "abcdef#1", "file": "/secret", "members": [{"file": "/secret", "id": "x"}]}, {"id": "b#1", "settled": True}]
        s = server(view=view, qs=qs)
        tree, _ = call(s, "list_tasks")
        self.assertEqual(tree["structuredContent"]["tasks"][TID], {"id": TID, "lease": None})   # 切れた lease は null、file は出さない
        got, _ = call(s, "list_questions")
        self.assertEqual(got["structuredContent"]["questions"], [{"id": "abcdef#1", "members": [{"id": "x"}]}])

    def test_a_crash_in_the_core_is_a_tool_error_not_a_dead_server(self) -> None:
        core = FakeCore()
        def crash(*a: object, **k: object) -> typing.NoReturn:
            raise ZeroDivisionError("division by zero")
        core.add_task = crash
        with unittest.mock.patch("sys.stderr", io.StringIO()):
            result, _ = call(server(core=core), "ask", {"to": "co", "title": "t", "text": ""})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["status"], 500)


class Run(unittest.TestCase):
    def test_one_line_per_answer_and_parse_errors_answer_with_null_id(self) -> None:
        lines = [json.dumps(req(1, "ping")).encode(), b"", b"{oops", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode(),
                 json.dumps(req(2, "tools/call", {"name": "list_questions", "arguments": {}})).encode()]
        out = io.BytesIO()
        qs = [{"id": "q#1", "question": "一行目\n二行目"}]
        mcp_stdio.run(server(qs=qs), [x + b"\n" for x in lines], out)
        got = [json.loads(x) for x in out.getvalue().decode("utf-8").splitlines()]
        self.assertEqual([g.get("id") for g in got], [1, None, 2])
        self.assertEqual(got[1]["error"]["code"], mcp_stdio.PARSE_ERROR)
        self.assertIn("二行目", got[2]["result"]["content"][0]["text"])


    def test_a_crash_in_handle_answers_internal_error_and_keeps_reading(self) -> None:
        s = server()
        def handle(msg: object) -> dict[str, object] | None:
            assert isinstance(msg, dict)
            if msg.get("id") == 1:
                raise ZeroDivisionError("division by zero")
            return {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
        s.handle = handle
        out = io.BytesIO()
        with unittest.mock.patch("sys.stderr", io.StringIO()):
            mcp_stdio.run(s, [json.dumps(req(1, "ping")).encode(), json.dumps(req(2, "ping")).encode()], out)
        got = [json.loads(x) for x in out.getvalue().decode("utf-8").split("\n") if x]
        self.assertEqual((got[0]["id"], got[0]["error"]["code"]), (1, mcp_stdio.INTERNAL_ERROR))
        self.assertEqual(got[1], {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_line_separators_inside_strings_are_escaped(self) -> None:
        out = io.BytesIO()
        mcp_stdio.run(server(qs=[{"id": "q#1", "question": "a\u2028b\u2029c"}]),
                      [json.dumps(req(1, "tools/call", {"name": "list_questions", "arguments": {}})).encode()], out)
        raw = out.getvalue().decode("utf-8")
        self.assertNotIn("\u2028", raw)
        self.assertNotIn("\u2029", raw)
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertIn("a\u2028b", json.loads(raw)["result"]["structuredContent"]["questions"][0]["question"])


class Serve(unittest.TestCase):
    def ports(self, scope: str | None = None, common: str | None = "/repo/.git") -> Ports:
        class Common(GitStub):
            def common_dir(self, cwd: str) -> str | None:
                return common
        env = {} if scope is None else {mcp_stdio.SCOPE_ENV: scope}
        return BarePorts(git=Common(), env=env)

    def test_owner_and_unknown_scopes_refuse_to_start(self) -> None:
        for scope in ("owner", "admin"):
            with unittest.mock.patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(mcp_stdio.serve(self.ports(scope), "/repo", lambda f: self.fail("started")), 2)
            self.assertIn("止めた", err.getvalue())

    def test_outside_git_refuses_to_start(self) -> None:
        with unittest.mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(mcp_stdio.serve(self.ports(common=None), "/tmp", lambda f: self.fail("started")), 2)

    def test_default_scope_is_ask_and_stdout_is_restored(self) -> None:
        out = io.BytesIO()
        import sys
        before = sys.stdout
        rc = mcp_stdio.serve(self.ports(), "/repo", lambda inbox_for: FakeCore(), stdin=[json.dumps(req(1, "tools/list")).encode()], stdout=out)
        self.assertEqual(rc, 0)
        self.assertIs(sys.stdout, before)
        self.assertIn("release", [t["name"] for t in json.loads(out.getvalue())["result"]["tools"]])


class Place(unittest.TestCase):
    def test_claude_project_dir_wins_over_the_start_folder(self) -> None:
        self.assertEqual(mcp_stdio.place({"CLAUDE_PROJECT_DIR": "/proj"}, "/elsewhere"), "/proj")
        self.assertEqual(mcp_stdio.place({}, "/here"), "/here")


class Entries(unittest.TestCase):
    """apicmds.api_entries の mcp: 会話の印を残し、依頼元を名指ししない（CLI の --ask を会話から打つのと同じ）。"""

    def test_mcp_keeps_the_session_and_drops_from_name(self) -> None:
        import apicmds
        seen: dict[str, typing.Any] = {}

        def run(cmd: list[str], **kw: typing.Any) -> subprocess.CompletedProcess[str]:
            seen["cmd"], seen["env"] = cmd, kw["env"]
            return subprocess.CompletedProcess(cmd, 0, "", "")
        ask, note, _ = apicmds.api_entries("/x", env={"CLAUDE_CODE_SESSION_ID": "s"}, run=run, mcp=True)
        given(ask)({"to": "co", "title": "t", "text": "", "boss": "local", "via": "mcp", "id": TID, "under": None, "area": None, "single": None, "assignee": None}, True)
        self.assertEqual(seen["env"].get("CLAUDE_CODE_SESSION_ID"), "s")
        self.assertFalse([x for x in seen["cmd"] if x.startswith("--from-name")])
        self.assertIn("--via=mcp", seen["cmd"])
        given(note)({"task": TID, "text": "x", "boss": "local", "via": "mcp", "id": TID})
        self.assertFalse([x for x in seen["cmd"] if x.startswith("--from-name")])


    def test_mcp_outside_a_chat_names_the_requester_by_the_server(self) -> None:
        # 会話の外（Codex など）で動く stdio のサーバー: 依頼元を決める会話が無いので、--from-name に受け口の名前を付け、依頼元を外の依頼元
        # 「mcp:local」にする（設計 docs/specs/2026-12-16-outside-requester-design.md の 3）
        import apicmds
        seen: dict[str, list[str]] = {}

        def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")
        ask, _, _ = apicmds.api_entries("/x", env={}, run=run, mcp=True)
        given(ask)({"to": "co", "title": "t", "text": "", "boss": "local", "via": "mcp", "id": TID, "under": None, "area": None, "single": None, "assignee": None}, True)
        self.assertIn("--from-name=local", seen["cmd"])
        self.assertIn("--via=mcp", seen["cmd"])

if __name__ == "__main__":
    # 試験が sys.stdout を差し替えて確かめるので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
