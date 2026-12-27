"""MCP の stdio のサーバー（dispatch.py --mcp）。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 5 の「Claude Code と
Codex: stdio」と、作ったときの決めの 13。

標準入力と標準出力で、1 行に 1 つの JSON-RPC 2.0 のメッセージをやり取りする（MCP 2025-11-25 の stdio。
https://modelcontextprotocol.io/specification/2025-11-25/basic/transports ）。SDK は使わない（設計の 2。使うメソッドは initialize・
tools/list・tools/call と ping だけ）。ツールは --board の /api/v1/ の道と 1 対 1（SSE の /api/v1/events と、持ち主の問いを閉じる settle は
出さない）で、受け口の層（api_core.Core）を同じプロセスの中で直に呼ぶ。HTTP を経ないので、トークンも Host の検査も無い。

- 会社: 打った場所の git から決める。場所は、会話のツールが起動したサーバーに渡すプロジェクトのルート（chat.PROJECT_ENV。
  https://code.claude.com/docs/en/mcp ）が在ればそれ、無ければ起動された場所（Codex は設定の cwd で渡す）。読みは --board と同じに、その会社の受信箱からログを
  たどる（boardview.read_view を呼ぶたびに読み直す）。書きは CLI の --ask・--note を同じ場所から打つ。
- 範囲: 環境変数 WORKS_DISPATCH_SCOPE（read か ask。既定 ask）。owner と知らない値は起動を断る。read なら書くツールを出さない。
  同じ OS ユーザーの AI への防壁ではなく、取り違えを防ぐ物（設計の 3 の「認証」）。
- 依頼元: CLI の --ask を打ったときと同じに、打った会話から決める（apicmds.api_entries の mcp）。取り手の名前は local/<claimant>。
- 標準出力は JSON-RPC だけに使う。起動したら sys.stdout を標準エラーに向け直し、ほかの部品の print が混ざらないようにする。
"""

from __future__ import annotations

import json
import sys
import threading
import time
import traceback
import typing

import api_core
import api_tokens
import boardview
import installed
from ports import chat
from taskcore import claim as C
from taskcore import ledger
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from mcptypes import RpcParams, ToolArgs, ToolSpec
    from taskcore.viewtypes import LedgerView, Question
    from wiring import Ports
    from taskcore.wordtypes import ClaimOp
    RpcReply = dict[str, object]
    CoreFactory = Callable[[Callable[[AskId], tuple[InboxDir, InboxDir] | None]], api_core.Core]

PROTOCOL = "2025-11-25"   # 答える版の既定（クライアントの版を知らなければこれを返す）
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # 受ける版（クライアントが言った版がここに在れば、その版で答える）
SCOPE_ENV = "WORKS_DISPATCH_SCOPE"
SCOPE_DEFAULT = "ask"
STDIO_SCOPES = ("read", "ask")
VIA = "mcp"
NAME = "works-dispatch"

# JSON-RPC 2.0 の誤りの番号（https://www.jsonrpc.org/specification#error_object ）
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

_ID = {"type": "string", "pattern": r"^\d{8}-\d{6}-[0-9a-f]{6}$"}
_CLAIMANT = {"type": "string", "pattern": "^[a-z0-9._-]{1,64}$"}
_TTL = {"type": "integer", "minimum": C.TTL_MIN, "maximum": C.TTL_MAX}
_FENCE = {"type": "integer", "minimum": 1}


def _obj(props: Mapping[str, object], required: Sequence[str] = ()) -> dict[str, object]:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


# ツールの名前・要る範囲・説明・入力の形・読むだけか。説明と入力の形の説明は、MCP のクライアントの AI だけが読む（ルートの CLAUDE.md の「会話」）
# terms: english-begin
INSTRUCTIONS = ("Tools for the works-dispatch task ledger of the company (git repository) this server was started in. A task here is a "
                f"piece of work handed to a department (a {chat.NAME} conversation that works for hours); ask returns the task id at once "
                "and does not wait for the work. Read with list_tasks, get_task and list_questions. Results come back as JSON with an "
                "HTTP-like status (2xx ok; 4xx refused, with reason and said).")
TOOLS: tuple[ToolSpec, ...] = (
    {"name": "list_tasks", "need": "read", "read_only": True,
     "description": "List every task of the company as a tree (same as GET /api/v1/tasks of the board): roots and tasks by id, "
                    "each with state (queued, working, waiting, done, dropped, failed), title, children, and lease (who holds it, or null).",
     "inputSchema": _obj({})},
    {"name": "get_task", "need": "read", "read_only": True,
     "description": "Read one task and its children by task id (same as GET /api/v1/tasks/<id>). Also answers for a task that ask "
                    "accepted but has not started yet (state starting, failed, or held with the id of the running task it was merged into).",
     "inputSchema": _obj({"id": {**_ID, "description": "Task id (YYYYMMDD-HHMMSS-<6 hex>)."}}, ["id"])},
    {"name": "list_questions", "need": "read", "read_only": True,
     "description": "List the open questions waiting on the owner (same as GET /api/v1/questions). Only the owner closes them; "
                    "this server has no tool to settle them.",
     "inputSchema": _obj({})},
    {"name": "ask", "need": "ask", "read_only": False,
     "description": "Hand a new task to a company or department, the same as `dispatch.py --ask` typed from this conversation (the "
                    "asker is this conversation). Checks run first and a refusal comes back as 422 with the reason; on 202 the "
                    "department is started or queued in the background. Follow it with get_task.",
     "inputSchema": _obj({
         "to": {"type": "string", "description": "Company, or company/department."},
         "title": {"type": "string", "description": "One line, up to 200 characters."},
         "text": {"type": "string", "description": "Body of the task (Markdown)."},
         "under": {"type": "string", "description": "Goal id to put the task under (--under)."},
         "area": {"type": "string", "description": "Area id or title (--area). Required for a root task in a company that has areas."},
         "single": {"type": "boolean", "description": "Say that the task belongs to no goal (--single)."},
         "assignee": {"type": "string", "description": "Only this claimant may claim the task: <token name or local>/<name>."},
         "id": {**_ID, "description": "Task id made by the caller, so that a resend creates one task. Omit to let the server make one."},
     }, ["to", "title", "text"])},
    {"name": "note", "need": "ask", "read_only": False,
     "description": "Add a note to a task (same as `dispatch.py --note`). 503 means the task is still starting; retry later.",
     "inputSchema": _obj({"task": {**_ID, "description": "Task id."}, "text": {"type": "string"},
                          "id": {**_ID, "description": "Note id made by the caller, so that a resend adds one note."}}, ["task", "text"])},
    {"name": "claim", "need": "ask", "read_only": False,
     "description": "Take a task with a lease so that only one claimant works on it. The full claimant name becomes local/<claimant>. "
                    "Keep the fence from the answer for heartbeat and release. 409 held means someone else holds a live lease.",
     "inputSchema": _obj({"task": {**_ID, "description": "Task id."}, "claimant": _CLAIMANT,
                          "ttl_seconds": {**_TTL, "description": f"Lease length (default {C.TTL_DEFAULT})."}}, ["task", "claimant"])},
    {"name": "heartbeat", "need": "ask", "read_only": False,
     "description": "Extend the lease you hold. 409 stale or not_holder means the task is no longer yours.",
     "inputSchema": _obj({"task": {**_ID, "description": "Task id."}, "claimant": _CLAIMANT, "fence": _FENCE,
                          "ttl_seconds": {**_TTL, "description": "Lease length (default: the current one)."}}, ["task", "claimant", "fence"])},
    {"name": "release", "need": "ask", "read_only": False,
     "description": "Give up the lease you hold.",
     "inputSchema": _obj({"task": {**_ID, "description": "Task id."}, "claimant": _CLAIMANT, "fence": _FENCE},
                         ["task", "claimant", "fence"])},
)
# terms: english-end
CLAIM_OPS: dict[str, ClaimOp] = {"claim": "acquire", "heartbeat": "renew", "release": "release"}


def _listed(tool: ToolSpec) -> dict[str, object]:
    """tools/list の 1 件（内向きの要る範囲と読むだけの印を、MCP のツールの形に直す）。"""
    return {"name": tool["name"], "description": tool["description"], "inputSchema": tool["inputSchema"],
            "annotations": {"readOnlyHint": tool["read_only"], "destructiveHint": False, "openWorldHint": False}}


def _error(i: object, code: int, message: str) -> RpcReply:
    return {"jsonrpc": "2.0", "id": i, "error": {"code": code, "message": message}}


def _str_or_none(value: object) -> str | None:
    return value if value is None or isinstance(value, str) else ""


class Server:
    """1 つの stdio の接続。core は api_core.Core、read() は (射影, 持ち主の問いの並び) を今のログから返す。"""

    def __init__(self, core: api_core.Core, read: Callable[[], tuple[LedgerView, list[Question]]], scope: str, now: Callable[[], float] = time.time) -> None:
        self.core, self.read, self.scope, self.now = core, read, scope, now
        self.tools = {t["name"]: t for t in TOOLS if api_tokens.allowed(scope, t["need"])}

    def handle(self, msg: object) -> RpcReply | None:
        """1 つのメッセージへの答え（送らない物は None）。"""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            i = msg.get("id") if isinstance(msg, dict) else None
            return _error(i, INVALID_REQUEST, "not a JSON-RPC 2.0 message (batches are not supported)")
        method = msg.get("method")
        if not isinstance(method, str):
            return None   # クライアントからの答え（こちらは要求を送らないので、読まずに捨てる）
        if "id" not in msg:
            return None   # 知らせ（notifications/initialized・notifications/cancelled など）。答えない
        i, params = msg["id"], msg.get("params")
        params = {} if params is None else params
        if not isinstance(params, dict):
            return _error(i, INVALID_PARAMS, "params must be an object")
        return self._by_method(method, i, typing.cast("RpcParams", params))   # クライアントの JSON。値の形は使う所が見る

    def _by_method(self, method: str, i: object, params: RpcParams) -> RpcReply:
        """要求の method ごとの答え。"""
        if method == "initialize":
            return self._initialize(i, params)
        if method == "ping":
            return {"jsonrpc": "2.0", "id": i, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": i, "result": {"tools": [_listed(t) for t in self.tools.values()]}}
        if method == "tools/call":
            return self._tools_call(i, params)
        return _error(i, METHOD_NOT_FOUND, f"method not found: {method}")

    def _initialize(self, i: object, params: RpcParams) -> RpcReply:
        """initialize への答え（相手の protocolVersion が対応する物ならそれ、でなければこちらの PROTOCOL）。"""
        asked = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": i, "result": {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": NAME, "version": installed.plugin_version() or "dev"},
            "instructions": INSTRUCTIONS}}

    def _tools_call(self, i: object, params: RpcParams) -> RpcReply:
        """tools/call への答え。部品の誤りも、会話を切らずにツールの誤りとして返す。"""
        name, args = params.get("name"), params.get("arguments")
        args = {} if args is None else args
        if not isinstance(name, str) or name not in self.tools:
            return _error(i, INVALID_PARAMS, f"unknown tool: {name}")
        if not isinstance(args, dict):
            return _error(i, INVALID_PARAMS, "arguments must be an object")
        try:
            code, got = self.call(name, typing.cast("ToolArgs", args))   # クライアントの JSON。値の形は使う所が見る
        except Exception as e:   # 部品の誤りも、会話を切らずにツールの誤りとして返す（中身は標準エラーにも残す）
            traceback.print_exc(file=sys.stderr)
            code, got = 500, {"reason": "internal", "said": f"{type(e).__name__}: {e}"}
        value = {"status": code, **got}
        text = json.dumps(value, ensure_ascii=False, default=str)
        return {"jsonrpc": "2.0", "id": i, "result": {"content": [{"type": "text", "text": text}],
                                                      "structuredContent": json.loads(text), "isError": code >= 400}}

    def _read_call(self, name: str, args: ToolArgs, now: float) -> tuple[int, Mapping[str, object]]:
        """読むだけのツール 1 回の (状態の番号, 答えの辞書)。"""
        view, qs = self.read()
        if name == "list_tasks":
            return 200, api_core.public_tree(view, now)
        if name == "list_questions":
            return 200, api_core.public_questions(qs)
        tid = _str_or_none(args.get("id"))
        if not tid:
            return 400, {"reason": "bad_request", "said": "id（タスク番号の字）が要る"}
        return self.core.task_view(view, AskId(tid), now)

    def call(self, name: str, args: ToolArgs) -> tuple[int, Mapping[str, object]]:
        """ツール 1 回の (状態の番号, 答えの辞書)。番号の意味は --board の /api/v1/ の同じ道と同じ（docs/api.md）。"""
        now = self.now()
        if name in ("list_tasks", "get_task", "list_questions"):
            return self._read_call(name, args, now)
        if name == "ask":
            return self.core.add_task(args, api_core.LOCAL, via=VIA)
        tid = _str_or_none(args.get("task"))
        if not tid:
            return 400, {"reason": "bad_request", "said": "task（タスク番号の字）が要る"}
        if name == "note":
            return self.core.add_note(AskId(tid), {"text": args.get("text"), "id": args.get("id")}, api_core.LOCAL, via=VIA)
        # claimant の形は core.claim（claim.check）が見て、字でなければ 400 を返す
        return self.core.claim(CLAIM_OPS[name], AskId(tid), api_core.Taker(api_core.LOCAL, typing.cast("str", args.get("claimant")), VIA),
                               args.get("ttl_seconds"), args.get("fence"))


def run(server: Server, stdin: Iterable[bytes], stdout: typing.IO[bytes]) -> None:
    """stdin（バイトの行）を読み切るまで、1 行ずつ答えて stdout（バイト）に書く。"""
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        out: RpcReply | None
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            out = _error(None, PARSE_ERROR, "parse error")
        else:
            try:
                out = server.handle(msg)
            except Exception:   # 1 つの要求の誤りでサーバーを落とさない（落ちると、裏で回している起動も道連れになる）
                traceback.print_exc(file=sys.stderr)
                out = _error(msg.get("id") if isinstance(msg, dict) else None, INTERNAL_ERROR, "internal error")
        if out is not None:
            # 字の中の改行は \n に直るので、1 つのメッセージは 1 行に収まる（stdio の決まり: メッセージに改行を入れない）。
            # U+2028・U+2029 は JSON ではそのまま書けるが、行の区切りと読む読み手（splitlines など）が在るので、これも \u で書く
            text = json.dumps(out, ensure_ascii=False, default=str).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
            stdout.write(text.encode("utf-8") + b"\n")
            stdout.flush()


def spawn(f: Callable[[], object]) -> None:
    """起動（タスクを足した後の部署の起動）を回す糸。daemon にしないので、標準入力が閉じても、回している起動を終えてからプロセスが終わる。"""
    threading.Thread(target=f).start()


def place(env: Mapping[str, str], cwd: str) -> str:
    """会社を決める場所（読む受信箱と、--ask・--note を打つ場所）。CLAUDE_PROJECT_DIR が在ればそれ、無ければ起動された場所。"""
    return env.get(chat.PROJECT_ENV) or cwd


def serve(ports: Ports, cwd: str, make_core: CoreFactory, stdin: Iterable[bytes] | None = None, stdout: typing.IO[bytes] | None = None) -> int:
    """--mcp。cwd は place で決めた場所。make_core は inbox_for を受けて受け口の層（api_core.Core）を返す関数（流れの入口を知るのは
    呼び手の dispatch.py。設計の 8）。終了の値を返す（標準入力が閉じるまで返らない）。"""
    scope = (ports.env.get(SCOPE_ENV) or SCOPE_DEFAULT).strip()
    if scope not in STDIO_SCOPES:
        print(f"止めた: {SCOPE_ENV}={scope} では起動しない（stdio は read か ask だけ。持ち主の問いを閉じる owner は、AI のツールに持たせない）",
              file=sys.stderr)
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、どの会社の受信箱を読むかが決まらない（会社の本社か部署の場所で起動する）", file=sys.stderr)
        return 2
    starts = [ledger.inbox_of(common)]
    core = make_core(boardview.inbox_for(starts, ports.git.common_dir))

    def read() -> tuple[LedgerView, list[Question]]:
        _, rows, view = boardview.read_view(starts, ports.git.common_dir)
        return view, boardview.questions(rows, view)
    out, before = stdout or sys.stdout.buffer, sys.stdout
    sys.stdout = sys.stderr   # ほかの部品の print を JSON-RPC の道に混ぜない
    try:
        run(Server(core, read, scope), stdin or sys.stdin.buffer, out)
    finally:
        sys.stdout = before
    return 0
