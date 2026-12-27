"""受け口の層: API（--board の /api/v1/）と MCP の stdio（mcp_stdio。--mcp）が共通に呼ぶ関数の集まり。設計は
docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3・7・8。

持つのは次の 2 つだけで、タスクの決まり（止める条件など）は持たない。止める条件は、渡された入口の関数（CLI と同じ入口）が決める。
- 起動を裏の糸で回すこと: タスクを足す POST は、検査（すぐ終わる）までを待って 202 を返し、起動（順番待ちに積むか部署を立てる）は
  裏の糸で回して、結果を予約（api_reserve.py）に書く。同じ番号の 2 度目には、成否に依らず 1 度目の答えを返す。
- タスクを取る操作（claim・heartbeat・release）の錠と書き: 錠（claims/<タスク番号>.lock）の中でログを読み直し、答えを芯の
  taskcore/claim.py に聞いて、claim の行を足す。

トークンは api_tokens.py が持つ（ここは、値から引いた名前だけを受け取る）。流れの入口（askflow など）は import しない。ask・note・settle の 3 つの関数と、タスク番号から受けた会社と頼んだ会社の受信箱を引く
inbox_for を受け取って呼ぶ（設計の 8。分けたときは、この 4 つを差し替えれば会社の形の無い使い方ができる）。
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import threading
import time
import typing

from kit import filex
import api_reserve
import inboxio
from taskcore import claim as C
from taskcore import ledger, states
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from taskcore.wordtypes import ClaimOp
    from apitypes import (
        ApiAnswer, AskFields, AskRequest, EntryOut, NoteBody, NoteRequest, Reserved, SettleBody, SettleRequest, TaskAnswer, TaskBody,
        TaskTree)
    from collections.abc import Callable, Iterable, Mapping
    from taskcore.viewtypes import Answer, LedgerView, LogRow, PublicTask, Question, TaskView

LOCAL = "local"                     # CLI と stdio の取り手の名前の前に付ける字。トークンの名前には使えない
VIA = inboxio.VIA                   # 行の直下の via の値（外の口。API・stdio の MCP・会話の外から打つ CLI）
ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\Z")          # inboxio.new_id の形
QUESTION_RE = re.compile(r"(?:\d{8}-\d{6}-)?[0-9a-f]{6}(?:#\d+)?\Z")   # 問いの番号（--board と同じ <結果報告の番号>#<n>）
FULL_NAME_RE = re.compile(r"[a-z0-9._-]{1,64}/[a-z0-9._-]{1,64}\Z")   # 取り手の名前の全体（<トークンの名前か local>/<claimant>）
TITLE_MAX = 200
RETRY_AFTER = 5   # 起動の途中のタスクへの足しに返す Retry-After（秒）


def state_dir(env: Mapping[str, str] = os.environ) -> str:
    """会社の外の状態の置き場（XDG_STATE_HOME〔既定 ~/.local/state〕の下の works-dispatch）。予約・錠・通知の控えを置く。"""
    return os.path.join(env.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "works-dispatch")


# ---- トークン ----


# ---- 予約 ----


# ---- 受け口 ----

def _digest(fields: Mapping[str, object], who: str) -> str:
    return inboxio.digest(json.dumps({"who": who, **fields}, ensure_ascii=False, sort_keys=True))


def _text(value: object, empty: bool = False) -> typing.TypeGuard[str]:
    return isinstance(value, str) and (empty or bool(value.strip()))


def _str_or_none(value: object) -> typing.TypeGuard[str | None]:
    return value is None or isinstance(value, str)


def _opt_str(value: object) -> bool:
    return value is None or _text(value)


def _note_bad_request(tid: AskId | None, body: NoteBody) -> tuple[int, ApiAnswer] | None:
    """足しの入力の形が違うときの 400 の答え。形が合えば None。"""
    if not ID_RE.match(tid or ""):
        return 400, {"reason": "bad_request", "said": "タスク番号の形が違う"}
    if not _text(body.get("text")):
        return 400, {"reason": "bad_request", "said": "text（字）が要る"}
    nid = body.get("id")
    if nid is not None and not ID_RE.match(str(nid)):
        return 400, {"reason": "bad_request", "said": "id は YYYYMMDD-HHMMSS-<16 進の 6 字> の形"}
    return None


def _bad_task(body: TaskBody) -> str | None:
    """足すタスクの本文 body の、形の合わない訳。合っていれば None。"""
    if not (_text(body.get("to")) and _text(body.get("title")) and _text(body.get("text"), empty=True)):
        return "to・title・text（字）が要る"
    title = str(body.get("title"))
    if "\n" in title or len(title) > TITLE_MAX:
        return f"title は 1 行で {TITLE_MAX} 字まで"
    if not (_opt_str(body.get("under")) and _opt_str(body.get("area"))) or not isinstance(body.get("single", False), bool):
        return "under・area は字、single は真偽"
    if body.get("assignee") is not None and not FULL_NAME_RE.match(str(body.get("assignee"))):
        return "assignee は <トークンの名前か local>/<取り手> の形（[a-z0-9._-] の 1〜64 字）"
    if body.get("id") is not None and not ID_RE.match(str(body.get("id"))):
        return "id は YYYYMMDD-HHMMSS-<16 進の 6 字> の形"
    return None


def _claim_answer(tid: AskId, ans: Answer, task: TaskView) -> tuple[int, ApiAnswer]:
    """claim の判断 ans から (状態の番号, 答えの辞書)。閉じたタスクには task の状態を添える。"""
    out: ApiAnswer = {"id": tid, "lease": ans["lease"]}
    reason = ans["reason"]
    if reason:
        out["reason"] = reason
    if reason == "closed":
        out["state"] = task["state"]
    return ans["code"], out


class Entries(typing.NamedTuple):
    """値を返す入口の組（apicmds.api_entries が作る。どれも CLI のコマンド 1 つに当たる）。ask(req, check) は check が真なら検査だけで、
    {"rc", "said", "id"〔届いた先のタスク番号〕, "status"} を返す。note(req)・settle(req) は {"rc", "said", ...}。"""
    ask: Callable[[AskRequest, bool], EntryOut] | None = None
    note: Callable[[NoteRequest], EntryOut] | None = None
    settle: Callable[[SettleRequest], EntryOut] | None = None


@dataclasses.dataclass(frozen=True)
class Taker:
    """タスクの取り手。prefix はトークンの名前か local、name は取り手が名乗る名前、via は来た口（ログの行に書く。None なら書かない）。
    prefix は受け口が決め、name だけを相手が決めるので、名前の全体 <prefix>/<name> はほかのトークンの取り手とぶつからない。"""
    prefix: str
    name: str
    via: str | None = "api"

    @property
    def full(self) -> str:
        return f"{self.prefix}/{self.name}"


class Core:
    """受け口の層の本体。entries（Entries）は値を返す入口（取り手の口だけを使うなら None）。inbox_for(タスク番号) は
    (受けた会社の受信箱, 頼んだ会社の受信箱) か None（ログに無い）。"""

    def __init__(self, entries: Entries | None, inbox_for: Callable[[AskId], tuple[InboxDir | None, InboxDir | None] | None], now: Callable[[], float] = time.time, env: Mapping[str, str] = os.environ, spawn: Callable[[Callable[[], None]], object] | None = None) -> None:
        self.entries, self.inbox_for = entries, inbox_for
        self.now, self.env = now, env
        self.res = api_reserve.Reservations(os.path.join(state_dir(env), "api-requests"))
        self.spawn = spawn or (lambda f: threading.Thread(target=f, daemon=True).start())

    # ---- タスクを足す ----

    def add_task(self, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        """POST /api/v1/tasks。(状態の番号, 答えの辞書)。"""
        assert self.entries is not None and self.entries.ask is not None   # 足す口を使う呼び手は入口を渡す（class の docstring）
        given = typing.cast("TaskBody", body)
        bad = _bad_task(given)
        if bad:
            return 400, {"reason": "bad_request", "said": bad}
        # 値の形は _bad_task が見た
        fields: AskFields = typing.cast("AskFields", {k: body.get(k) for k in ("to", "title", "text", "under", "area", "single", "assignee")})
        tid = AskId(str(given.get("id") or "")) or inboxio.new_id(self.now())
        dig = _digest(fields, who)
        rec = self.res.live(tid)
        if rec is not None:
            return self._again(rec, dig)
        req: AskRequest = {**fields, "id": tid, "boss": who, "via": via}
        got = self.entries.ask(req, True)
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        rec = {"kind": "ask", "id": tid, "digest": dig, "token": who, "state": api_reserve.STARTING, "pid": os.getpid(), "at": self.now()}
        if not self.res.create(tid, rec):
            return self._again(self.res.live(tid) or {}, dig)
        self.spawn(lambda: self._launch(tid, req, rec))
        return 202, {"id": tid, "state": api_reserve.STARTING}

    def _launch(self, tid: AskId, req: AskRequest, rec: Reserved) -> None:
        got: EntryOut
        try:
            assert self.entries is not None and self.entries.ask is not None   # add_task が見た
            got = self.entries.ask(req, False)
        except Exception as e:   # 裏の糸の誤りも予約に残す（starting のまま残すと、足しが 503 を返し続ける）
            got = {"rc": 1, "said": f"{type(e).__name__}: {e}"}
        sent = got.get("id")
        held: AskId | None
        if got.get("rc") or not sent:
            state, held = api_reserve.FAILED, None
        elif sent != tid:
            state, held = "held", sent
        else:
            state, held = got.get("status") or "sent", None
        self.res.update(tid, {**rec, "state": state, "held": held, "said": got.get("said"), "done_at": self.now()})

    def _again(self, rec: Reserved, dig: str) -> tuple[int, ApiAnswer]:
        """同じ番号の 2 度目: 中身が同じなら 1 度目の答え、違えば 409。"""
        if rec.get("digest") != dig or rec.get("kind", "ask") != "ask":
            return 409, {"reason": "conflict", "said": "同じ番号で別の中身の要求が先に来た（やり直しは新しい番号で送る）"}
        return self._answer(rec)

    def _answer(self, rec: Reserved) -> tuple[int, ApiAnswer]:
        out: ApiAnswer = {"id": rec["id"], "state": rec.get("state")}
        held, said = rec.get("held"), rec.get("said")
        if held:
            out["held"] = held
        if said and rec.get("state") in (api_reserve.FAILED,):
            out["said"] = said
        return (202 if rec.get("state") == api_reserve.STARTING else 200), out

    # ---- 読み ----

    def task_view(self, view: LedgerView, tid: AskId, now: float | None = None) -> tuple[int, TaskAnswer | ApiAnswer]:
        """GET /api/v1/tasks/<番号> の答え。ログに在ればその射影（1 件と子）、無ければ予約（寄せた先が在ればその射影）。"""
        now = self.now() if now is None else now
        tasks = view.get("tasks") or {}
        if tid in tasks:
            return 200, {"task": public_task(tasks[tid], now), "children": [public_task(tasks[c], now) for c in tasks[tid].get("children") or []
                                                                            if c in tasks]}
        rec = self.res.live(tid) if ID_RE.match(tid or "") else None
        if not rec or rec.get("kind", "ask") != "ask":
            return 404, {"reason": "not_found"}
        got = tasks.get(held) if (held := rec.get("held")) else None
        if got is not None:
            return 200, {"requested": tid, "task": public_task(got, now),
                         "children": [public_task(tasks[c], now) for c in got.get("children") or [] if c in tasks]}
        return self._answer(rec)

    # ---- 足し ----

    def add_note(self, tid: AskId, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        """POST /api/v1/tasks/<番号>/notes。"""
        given = typing.cast("NoteBody", body)
        refused = _note_bad_request(tid, given)
        if refused:
            return refused
        nid, text = given.get("id"), str(given.get("text"))   # どちらも形は _note_bad_request が見た
        tid, refused = self._note_home(tid)
        if refused:
            return refused
        if nid is None:
            return self._note_now(tid, text, who, via, inboxio.new_id(self.now()))
        return self._note_once(tid, text, who, via, AskId(str(nid)))

    def _note_home(self, tid: AskId) -> tuple[AskId, tuple[int, ApiAnswer] | None]:
        """足し先のタスク番号と、足せない答え（起動の途中の 503。足せるなら None）の組。同じ中身の動いているタスクへ寄せた物は、寄せた先に足す。"""
        target = self.res.live(tid)
        if target and target.get("kind", "ask") == "ask":
            if target.get("state") == api_reserve.STARTING:
                return tid, (503, {"reason": "starting", "retry_after": RETRY_AFTER, "said": "タスクを起動している途中。少し置いて同じ番号で送り直す"})
            held = target.get("held")
            if held:
                tid = held   # 同じ中身の動いているタスクへ寄せた: 寄せた先に足す（GET と同じ読み方）
        return tid, None

    def _note_once(self, tid: AskId, text: str, who: str, via: str, nid: AskId) -> tuple[int, ApiAnswer]:
        """番号 nid を指した足しを、同じ番号の送り直しなら 1 回だけ足すように回す。"""
        dig = _digest({"task": tid, "text": text}, who)
        with filex.lock(self.res.path(nid)[:-len(".json")] + filex.LOCK_SUFFIX):
            rec = self.res.read(nid)
            if rec is not None:
                if rec.get("digest") != dig or rec.get("kind") != "note":
                    return 409, {"reason": "conflict", "said": "同じ足しの番号で別の中身の要求が先に来た"}
                code = rec.get("code")
                if code:
                    return code, rec.get("answer") or {}
                if self._note_logged(tid, nid):   # 予約を作ってから行を足すまでの間に落ちた: 載っていれば結果を書くだけ
                    answer: ApiAnswer = {"id": nid, "task": tid}
                    self.res.update(nid, {**rec, "code": 200, "answer": answer})
                    return 200, answer
            else:
                rec = {"kind": "note", "id": nid, "task": tid, "digest": dig, "token": who, "at": self.now()}
                self.res.create(nid, rec)
            code, answer = self._note_now(tid, text, who, via, nid)
            if code < 500:
                self.res.update(nid, {**rec, "code": code, "answer": answer})
            return code, answer

    def _note_now(self, tid: AskId, text: str, who: str, via: str, nid: AskId) -> tuple[int, ApiAnswer]:
        assert self.entries is not None and self.entries.note is not None   # 足す口を使う呼び手は入口を渡す（class の docstring）
        got = self.entries.note({"task": tid, "text": text, "boss": who, "via": via, "id": nid})
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        return 200, {"id": nid, "task": tid}

    def _note_logged(self, tid: AskId, nid: AskId) -> bool:
        boxes = self.inbox_for(tid) or ()
        return any(r.get("kind") == "note" and r.get("id") == nid for b in dict.fromkeys(x for x in boxes if x)
                   for r in inboxio.records(b))

    # ---- 問いを閉じる ----

    def settle(self, qid: str, body: Mapping[str, object], who: str, via: str = "api") -> tuple[int, ApiAnswer]:
        """POST /api/v1/questions/<問いの番号>/settle。閉じ直しは 200 に already: true。本文の answer（持ち主の答え）は、問いを載せた結果報告を
        受けた会話へ届けてから閉じ（CLI の --settle --answer）、届けた先を answer_to に、届け方（noticed は宛先の待ち受けか会話へ渡した、
        posted は知らせをログに置いただけ）を answer_status に返す。もう閉じた問いには届けない（already: true）。"""
        if not QUESTION_RE.match(qid or ""):
            return 400, {"reason": "bad_request", "said": "問いの番号は <結果報告かタスクの番号>#<n> の形"}
        given: SettleBody = typing.cast("SettleBody", body)
        why, answer = given.get("why"), given.get("answer")
        if not _str_or_none(why) or not _str_or_none(answer):
            return 400, {"reason": "bad_request", "said": "why と answer は字"}
        if why is not None and answer is not None:
            return 400, {"reason": "bad_request", "said": "why と answer はどちらか 1 つ（答えは閉じた訳にも書く）"}
        if answer is not None and not answer.strip():
            return 400, {"reason": "bad_request", "said": "answer が空"}
        assert self.entries is not None and self.entries.settle is not None   # 閉じる口を使う呼び手は入口を渡す（class の docstring）
        got = self.entries.settle({"question": qid, "why": why, "answer": answer, "boss": who, "via": via})
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        return 200, {"question": qid, "already": bool(got.get("already")), "closed": got.get("closed") or 0,
                     "answer_to": got.get("answer_to"), "answer_status": got.get("answer_status")}

    # ---- タスクを取る ----

    def claim(self, op: ClaimOp, tid: AskId, taker: Taker, ttl: object = None, fence: object = None) -> tuple[int, ApiAnswer]:
        """POST /api/v1/tasks/<番号>/claim・heartbeat・release と CLI の --claim・--heartbeat・--release。taker は取り手
        （Taker）。(状態の番号, 答えの辞書)。"""
        bad = C.check(op, taker.name, ttl, fence)
        if bad or not ID_RE.match(tid or ""):
            return 400, {"reason": "bad_request", "said": bad or "タスク番号の形が違う"}
        boxes = self.inbox_for(tid)
        if not boxes or not boxes[0]:
            return 404, {"reason": "not_found"}
        dest = boxes[0]
        request = C.Request(op, taker.full, typing.cast("int | None", ttl), typing.cast("int | None", fence))   # 値の形は C.check が見た
        with filex.lock(os.path.join(state_dir(self.env), "claims", f"{tid}{filex.LOCK_SUFFIX}")):
            rows = ledger.merge(*[inboxio.records(b) for b in dict.fromkeys(x for x in boxes if x)])
            task = (ledger.build(rows).get("tasks") or {}).get(tid)
            if task is None:
                return 404, {"reason": "not_found"}
            mine = [r for r in rows if r.get("kind") == C.KIND and r.get("id") == tid]
            ans = C.decide(request, C.Target(states.is_open(task["state"]), task.get("assignee"), mine), self.now())
            if ans["row"]:
                row: LogRow = {**ans["row"], "id": tid, "from": {"name": taker.prefix}}
                if taker.via:
                    row["via"] = taker.via
                inboxio.log(dest, row)
        return _claim_answer(tid, ans, task)


def public_task(t: TaskView, now: float) -> PublicTask:
    """射影のタスク 1 件を API の答えの形にする。lease は切れていれば null（射影は切れた物も残す。設計 3 の「射影」）。"""
    out = typing.cast("PublicTask", {k: v for k, v in t.items() if not k.startswith("_") and k != "file"})   # 受信箱のファイルのパスは端末に見せない
    lease = t.get("lease")
    out["lease"] = lease if C.alive(lease, now) else None
    return out


def public_tree(view: LedgerView, now: float) -> TaskTree:
    """GET /api/v1/tasks の答え（タスクの木）。"""
    return {"schema": view.get("schema"), "roots": list(view.get("roots") or []),
            "tasks": {i: public_task(t, now) for i, t in (view.get("tasks") or {}).items()}}


def public_questions(qs: Iterable[Question]) -> dict[str, list[dict[str, object]]]:
    """GET /api/v1/questions の答え（閉じていない持ち主の問い）。受信箱のファイルのパス（file）は端末に見せない。"""
    return {"questions": [{**{k: v for k, v in q.items() if k not in ("file", "members")},
                           "members": [{k: v for k, v in m.items() if k != "file"} for m in q.get("members") or []]}
                          for q in qs if not q.get("settled")]}
