"""受け口の層: API（--board の /api/v1/）と MCP の stdio（mcp_stdio。--mcp）が共通に呼ぶ関数の集まり。設計は
docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3・7・8。

持つのは次の 4 つだけで、タスクの決まり（止める条件など）は持たない。止める条件は、渡された入口の関数（CLI と同じ入口）が決める。
- トークン: 会社の外の設定ファイル（tokens.toml、権限 600）に、値でなく SHA-256 の値で置き、名前と範囲（read・ask・owner）を結ぶ。
- 予約: 同じ番号の 2 度目の POST を 1 つにするファイル（api-requests/<番号>.json）。中身を書いた一時のファイルを os.link で予約の名前に
  結ぶので、名前が在れば失敗し、プロセスが 2 つでも割り込まれない。同じ番号の 2 度目には、成否に依らず 1 度目の答えを返す。
- 起動を裏の糸で回すこと: タスクを足す POST は、検査（すぐ終わる）までを待って 202 を返し、起動（順番待ちに積むか部署を立てる）は
  裏の糸で回して、結果を予約に書く。
- タスクを取る操作（claim・heartbeat・release）の錠と書き: 錠（claims/<タスク番号>.lock）の中でログを読み直し、答えを芯の
  taskcore/claim.py に聞いて、claim の行を足す。

流れの入口（orders など）は import しない。ask・note・settle の 3 つの関数と、タスク番号から受けた会社と頼んだ会社の受信箱を引く
inbox_for を受け取って呼ぶ（設計の 8。分けたときは、この 4 つを差し替えれば会社の形の無い使い方ができる）。
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import tomllib

import filex
import inboxio
from taskcore import claim as C
from taskcore import ledger, states

SCOPES = ("read", "ask", "owner")   # 範囲。後ろほど広い（owner は ask に加えて持ち主の問いを閉じられる）
LOCAL = "local"                     # CLI と stdio の取り手の名前の前に付ける字。トークンの名前には使えない
PAGE = "board"                      # --board のページの使い捨ての鍵（page_token）の名前。トークンの名前には使えない
VIA = inboxio.VIA                   # 行の直下の via の値（外の口。API・stdio の MCP・会話の外から打つ CLI）
ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\Z")          # inboxio.new_id の形
QUESTION_RE = re.compile(r"(?:\d{8}-\d{6}-)?[0-9a-f]{6}(?:#\d+)?\Z")   # 問いの番号（--board と同じ <結果報告の番号>#<n>）
FULL_NAME_RE = re.compile(r"[a-z0-9._-]{1,64}/[a-z0-9._-]{1,64}\Z")   # 取り手の名前の全体（<トークンの名前か local>/<claimant>）
TITLE_MAX = 200
STARTING, FAILED = "starting", "failed"
RETRY_AFTER = 5   # 起動の途中のタスクへの足しに返す Retry-After（秒）


def state_dir(env=os.environ):
    """会社の外の状態の置き場（XDG_STATE_HOME〔既定 ~/.local/state〕の下の works-dispatch）。予約・錠・通知の控えを置く。"""
    return os.path.join(env.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "works-dispatch")


def config_dir(env=os.environ):
    """会社の外の設定の置き場（XDG_CONFIG_HOME〔既定 ~/.config〕の下の works-dispatch）。トークンと通知の設定を置く。"""
    return os.path.join(env.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "works-dispatch")


def tokens_path(env=os.environ):
    return os.path.join(config_dir(env), "tokens.toml")


# ---- トークン ----

def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_tokens(path):
    """tokens.toml の [[token]] の並び [{"name", "scope", "sha256"}]。無ければ []。形の外れた項目は飛ばす（範囲を広げない）。"""
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        return []
    out = []
    for t in raw.get("token") or []:
        if isinstance(t, dict) and C.NAME.fullmatch(str(t.get("name") or "")) and t.get("scope") in SCOPES \
                and re.fullmatch(r"[0-9a-f]{64}", str(t.get("sha256") or "")):
            out.append({"name": t["name"], "scope": t["scope"], "sha256": t["sha256"], "created": t.get("created")})
    return out


def _dump(entries):
    """トークンの並びを tokens.toml の字にする。値は名前（C.NAME の字だけ）・範囲・16 進の字・日時なので、引用符の中で逃がす字は無い。"""
    lines = ["# works-dispatch の API のトークン（値でなく SHA-256 の値。--token new・--token revoke で書く）", ""]
    for t in entries:
        lines += ["[[token]]", f'name = "{t["name"]}"', f'scope = "{t["scope"]}"', f'sha256 = "{t["sha256"]}"']
        if t.get("created"):
            lines.append(f'created = "{t["created"]}"')
        lines.append("")
    return "\n".join(lines)


def _change_tokens(path, change):
    """錠の中で tokens.toml を読み直し、change(並び) の返した並びで書き替える。初めて作るときは先に中身の無いファイルを 600 で作り、
    filex.replace がその権限を引き継ぐ（umask のままの権限で置かれる間を作らない）。change の返す None は書かない。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with filex.lock(path + filex.LOCK_SUFFIX):
        entries = load_tokens(path)
        got = change(entries)
        if got is None:
            return False
        if not os.path.exists(path):
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        filex.replace(path, _dump(got))
        os.chmod(path, 0o600)
        return True


def new_token(path, name, scope, now=time.time):
    """名前 name・範囲 scope のトークンを作って書き、値を返す（値は 1 度だけ呼び手が画面に出す）。止める訳は ValueError。"""
    if not C.NAME.fullmatch(name or "") or name in (LOCAL, PAGE):
        raise ValueError(f"トークンの名前は [a-z0-9._-] の 1〜64 字で、{LOCAL}・{PAGE} 以外にする")
    if scope not in SCOPES:
        raise ValueError(f"範囲は {'・'.join(SCOPES)} のどれか")
    value = secrets.token_urlsafe(32)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now()))
    if not _change_tokens(path, lambda entries: None if any(t["name"] == name for t in entries)
                          else entries + [{"name": name, "scope": scope, "sha256": _hash(value), "created": stamp}]):
        raise ValueError(f"名前 {name} のトークンはもう在る（--token revoke {name} で消してから作り直す）")
    return value


def revoke_token(path, name):
    """名前 name のトークンを消す。在れば True。"""
    if not os.path.exists(path):
        return False
    return _change_tokens(path, lambda entries: None if all(t["name"] != name for t in entries)
                          else [t for t in entries if t["name"] != name])


def page_token():
    """--board のページに埋める使い捨ての鍵: (値, Tokens の extra に渡す項目)。範囲は owner で、名前は PAGE（足しと閉じの記録の
    from に残る）。ファイルには書かず、--board を止めれば効かなくなる。"""
    value = secrets.token_urlsafe(32)
    return value, {"name": PAGE, "scope": "owner", "sha256": _hash(value)}


class Tokens:
    """要求ごとに設定ファイルの更新時刻を見て、変わっていれば読み直す（取り消しは --board を立て直さずに効く）。
    extra はファイルの外の項目（page_token の物）で、ファイルの項目と同じく比べる。"""

    def __init__(self, path, extra=()):
        self.path, self.key, self.entries, self.lock = path, None, [], threading.Lock()
        self.extra = list(extra)

    def _fresh(self):
        try:
            st = os.stat(self.path)
            key = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            key = None
        with self.lock:
            if key != self.key:
                self.entries, self.key = (load_tokens(self.path) if key else []), key
            return self.entries

    def who(self, value):
        """トークンの値 → {"name", "scope"} か None。全部の項目と compare_digest で比べる（途中で抜けない）。"""
        if not value:
            return None
        got, h = None, _hash(value)
        for t in self._fresh() + self.extra:
            if hmac.compare_digest(t["sha256"], h):
                got = {"name": t["name"], "scope": t["scope"]}
        return got


def allowed(scope, need):
    """範囲 scope で、need（read・ask・owner）の操作ができるか。"""
    return scope in SCOPES and SCOPES.index(scope) >= SCOPES.index(need)


# ---- 予約 ----

def pid_alive(pid, posix=os.name != "nt"):
    """その処理が居るか。Windows では確かめない（os.kill は 0 を渡しても処理を止める。nodes/tools._alive と同じ）ので、居るとみなす
    （starting の予約を failed に倒さない側）。"""
    if not posix:
        return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError, OverflowError):
        return isinstance(pid, int)   # 居るが権限が無い（ほかの利用者の処理）
    return True


class Reservations:
    """api-requests/<番号>.json。作るのは os.link（名前が在れば失敗）、書き足しは一時のファイルから os.replace。"""

    def __init__(self, folder):
        self.folder = folder

    def path(self, i):
        return os.path.join(self.folder, f"{i}.json")

    def read(self, i):
        try:
            with open(self.path(i), encoding="utf-8") as f:
                got = json.load(f)
            return got if isinstance(got, dict) else None
        except (OSError, ValueError):
            return None

    def create(self, i, data):
        """予約を作る。もう在れば False。"""
        os.makedirs(self.folder, exist_ok=True)
        tmp = os.path.join(self.folder, f".{i}.{os.getpid()}-{secrets.token_hex(4)}.tmp")
        with open(tmp, "x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True)
        try:
            os.link(tmp, self.path(i))
            return True
        except FileExistsError:
            return False
        finally:
            os.unlink(tmp)

    def update(self, i, data):
        filex.replace(self.path(i), json.dumps(data, ensure_ascii=False, sort_keys=True))

    def live(self, i):
        """予約を読む。起動の途中（starting）で、起動を回すプロセスが居なければ failed に書き直す（列の先頭で 503 が続かない）。"""
        rec = self.read(i)
        if rec and rec.get("state") == STARTING and not pid_alive(rec.get("pid")):
            rec = {**rec, "state": FAILED, "said": "起動を回していたプロセスが途中で終わった（同じ中身は新しい番号で送り直す）"}
            self.update(i, rec)
        return rec


# ---- 受け口 ----

def _digest(fields, who):
    return inboxio.digest(json.dumps({"who": who, **fields}, ensure_ascii=False, sort_keys=True))


def _text(value, empty=False):
    return isinstance(value, str) and (empty or bool(value.strip()))


def _opt_str(body, key):
    return body.get(key) is None or (isinstance(body.get(key), str) and body[key].strip() != "")


def _note_bad_request(tid, body):
    """足しの入力の形が違うときの 400 の答え。形が合えば None。"""
    if not ID_RE.match(tid or ""):
        return 400, {"reason": "bad_request", "said": "タスク番号の形が違う"}
    if not _text(body.get("text")):
        return 400, {"reason": "bad_request", "said": "text（字）が要る"}
    nid = body.get("id")
    if nid is not None and not ID_RE.match(str(nid)):
        return 400, {"reason": "bad_request", "said": "id は YYYYMMDD-HHMMSS-<16 進の 6 字> の形"}
    return None


class Core:
    """受け口の層の本体。ask(req, check) は値を返す入口（check が真なら検査だけ）で、{"rc", "said", "id"〔届いた先のタスク番号〕,
    "status"} を返す。note(req)・settle(req) は {"rc", "said", ...}。inbox_for(タスク番号) は (受けた会社の受信箱, 頼んだ会社の受信箱)
    か None（ログに無い）。"""

    def __init__(self, ask, note, settle, inbox_for, now=time.time, env=os.environ, spawn=None):
        self.ask_entry, self.note_entry, self.settle_entry, self.inbox_for = ask, note, settle, inbox_for
        self.now, self.env = now, env
        self.res = Reservations(os.path.join(state_dir(env), "api-requests"))
        self.spawn = spawn or (lambda f: threading.Thread(target=f, daemon=True).start())

    # ---- タスクを足す ----

    def add_task(self, body, who, via="api"):
        """POST /api/v1/tasks。(状態の番号, 答えの辞書)。"""
        if not (_text(body.get("to")) and _text(body.get("title")) and _text(body.get("text"), empty=True)):
            return 400, {"reason": "bad_request", "said": "to・title・text（字）が要る"}
        if "\n" in body["title"] or len(body["title"]) > TITLE_MAX:
            return 400, {"reason": "bad_request", "said": f"title は 1 行で {TITLE_MAX} 字まで"}
        if not (_opt_str(body, "under") and _opt_str(body, "area")) or not isinstance(body.get("single", False), bool):
            return 400, {"reason": "bad_request", "said": "under・area は字、single は真偽"}
        if body.get("assignee") is not None and not FULL_NAME_RE.match(str(body["assignee"])):
            return 400, {"reason": "bad_request", "said": "assignee は <トークンの名前か local>/<取り手> の形（[a-z0-9._-] の 1〜64 字）"}
        if body.get("id") is not None and not ID_RE.match(str(body["id"])):
            return 400, {"reason": "bad_request", "said": "id は YYYYMMDD-HHMMSS-<16 進の 6 字> の形"}
        fields = {k: body.get(k) for k in ("to", "title", "text", "under", "area", "single", "assignee")}
        tid = body.get("id") or inboxio.new_id(self.now())
        dig = _digest(fields, who)
        rec = self.res.live(tid)
        if rec is not None:
            return self._again(rec, dig)
        req = {**fields, "id": tid, "boss": who, "via": via}
        got = self.ask_entry(req, True)
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        rec = {"kind": "ask", "id": tid, "digest": dig, "token": who, "state": STARTING, "pid": os.getpid(), "at": self.now()}
        if not self.res.create(tid, rec):
            return self._again(self.res.live(tid) or {}, dig)
        self.spawn(lambda: self._launch(tid, req, rec))
        return 202, {"id": tid, "state": STARTING}

    def _launch(self, tid, req, rec):
        try:
            got = self.ask_entry(req, False)
        except Exception as e:   # 裏の糸の誤りも予約に残す（starting のまま残すと、足しが 503 を返し続ける）
            got = {"rc": 1, "said": f"{type(e).__name__}: {e}"}
        sent = got.get("id")
        if got.get("rc") or not sent:
            state, held = FAILED, None
        elif sent != tid:
            state, held = "held", sent
        else:
            state, held = got.get("status") or "sent", None
        self.res.update(tid, {**rec, "state": state, "held": held, "said": got.get("said"), "done_at": self.now()})

    def _again(self, rec, dig):
        """同じ番号の 2 度目: 中身が同じなら 1 度目の答え、違えば 409。"""
        if rec.get("digest") != dig or rec.get("kind", "ask") != "ask":
            return 409, {"reason": "conflict", "said": "同じ番号で別の中身の要求が先に来た（やり直しは新しい番号で送る）"}
        return self._answer(rec)

    def _answer(self, rec):
        out = {"id": rec.get("id"), "state": rec.get("state")}
        if rec.get("held"):
            out["held"] = rec["held"]
        if rec.get("said") and rec.get("state") in (FAILED,):
            out["said"] = rec["said"]
        return (202 if rec.get("state") == STARTING else 200), out

    # ---- 読み ----

    def task_view(self, view, tid, now=None):
        """GET /api/v1/tasks/<番号> の答え。ログに在ればその射影（1 件と子）、無ければ予約（寄せた先が在ればその射影）。"""
        now = self.now() if now is None else now
        tasks = view.get("tasks") or {}
        if tid in tasks:
            return 200, {"task": public_task(tasks[tid], now), "children": [public_task(tasks[c], now) for c in tasks[tid].get("children") or []
                                                                            if c in tasks]}
        rec = self.res.live(tid) if ID_RE.match(tid or "") else None
        if not rec or rec.get("kind", "ask") != "ask":
            return 404, {"reason": "not_found"}
        if rec.get("held") in tasks:
            got = tasks[rec["held"]]
            return 200, {"requested": tid, "task": public_task(got, now),
                         "children": [public_task(tasks[c], now) for c in got.get("children") or [] if c in tasks]}
        return self._answer(rec)

    # ---- 足し ----

    def add_note(self, tid, body, who, via="api"):
        """POST /api/v1/tasks/<番号>/notes。"""
        refused = _note_bad_request(tid, body)
        if refused:
            return refused
        nid = body.get("id")
        tid, refused = self._note_home(tid)
        if refused:
            return refused
        if nid is None:
            return self._note_now(tid, body["text"], who, via, inboxio.new_id(self.now()))
        return self._note_once(tid, body, who, via, nid)

    def _note_home(self, tid):
        """足し先のタスク番号と、足せない答え（起動の途中の 503。足せるなら None）の組。同じ中身の動いているタスクへ寄せた物は、寄せた先に足す。"""
        target = self.res.live(tid)
        if target and target.get("kind", "ask") == "ask":
            if target.get("state") == STARTING:
                return tid, (503, {"reason": "starting", "retry_after": RETRY_AFTER, "said": "タスクを起動している途中。少し置いて同じ番号で送り直す"})
            if target.get("held"):
                tid = target["held"]   # 同じ中身の動いているタスクへ寄せた: 寄せた先に足す（GET と同じ読み方）
        return tid, None

    def _note_once(self, tid, body, who, via, nid):
        """番号 nid を指した足しを、同じ番号の送り直しなら 1 回だけ足すように回す。"""
        dig = _digest({"task": tid, "text": body["text"]}, who)
        with filex.lock(self.res.path(nid)[:-len(".json")] + filex.LOCK_SUFFIX):
            rec = self.res.read(nid)
            if rec is not None:
                if rec.get("digest") != dig or rec.get("kind") != "note":
                    return 409, {"reason": "conflict", "said": "同じ足しの番号で別の中身の要求が先に来た"}
                if rec.get("code"):
                    return rec["code"], rec.get("answer") or {}
                if self._note_logged(tid, nid):   # 予約を作ってから行を足すまでの間に落ちた: 載っていれば結果を書くだけ
                    answer = {"id": nid, "task": tid}
                    self.res.update(nid, {**rec, "code": 200, "answer": answer})
                    return 200, answer
            else:
                rec = {"kind": "note", "id": nid, "task": tid, "digest": dig, "token": who, "at": self.now()}
                self.res.create(nid, rec)
            code, answer = self._note_now(tid, body["text"], who, via, nid)
            if code < 500:
                self.res.update(nid, {**rec, "code": code, "answer": answer})
            return code, answer

    def _note_now(self, tid, text, who, via, nid):
        got = self.note_entry({"task": tid, "text": text, "boss": who, "via": via, "id": nid})
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        return 200, {"id": nid, "task": tid}

    def _note_logged(self, tid, nid):
        boxes = self.inbox_for(tid) or ()
        return any(r.get("kind") == "note" and r.get("id") == nid for b in dict.fromkeys(x for x in boxes if x)
                   for r in inboxio.records(b))

    # ---- 問いを閉じる ----

    def settle(self, qid, body, who, via="api"):
        """POST /api/v1/questions/<問いの番号>/settle。閉じ直しは 200 に already: true。本文の answer（持ち主の答え）は、問いを載せた結果報告を
        受けた会話へ届けてから閉じ（CLI の --settle --answer）、届けた先を answer_to に、届け方（noticed は宛先の待ち受けか会話へ渡した、
        posted は知らせをログに置いただけ）を answer_status に返す。もう閉じた問いには届けない（already: true）。"""
        if not QUESTION_RE.match(qid or ""):
            return 400, {"reason": "bad_request", "said": "問いの番号は <結果報告かタスクの番号>#<n> の形"}
        why, answer = body.get("why"), body.get("answer")
        if any(x is not None and not isinstance(x, str) for x in (why, answer)):
            return 400, {"reason": "bad_request", "said": "why と answer は字"}
        if why is not None and answer is not None:
            return 400, {"reason": "bad_request", "said": "why と answer はどちらか 1 つ（答えは閉じた訳にも書く）"}
        if answer is not None and not answer.strip():
            return 400, {"reason": "bad_request", "said": "answer が空"}
        got = self.settle_entry({"question": qid, "why": why, "answer": answer, "boss": who, "via": via})
        if got.get("rc"):
            return (422 if got["rc"] == 2 else 500), {"reason": "refused", "said": got.get("said")}
        return 200, {"question": qid, "already": bool(got.get("already")), "closed": got.get("closed") or 0,
                     "answer_to": got.get("answer_to"), "answer_status": got.get("answer_status")}

    # ---- タスクを取る ----

    def claim(self, op, tid, prefix, claimant, ttl=None, fence=None, via="api"):
        """POST /api/v1/tasks/<番号>/claim・heartbeat・release と CLI の --claim・--heartbeat・--release。prefix はトークンの名前か
        local（取り手の名前の全体は <prefix>/<claimant>）。(状態の番号, 答えの辞書)。"""
        bad = C.check(op, claimant, ttl, fence)
        if bad or not ID_RE.match(tid or ""):
            return 400, {"reason": "bad_request", "said": bad or "タスク番号の形が違う"}
        boxes = self.inbox_for(tid)
        if not boxes or not boxes[0]:
            return 404, {"reason": "not_found"}
        dest = boxes[0]
        full = f"{prefix}/{claimant}"
        with filex.lock(os.path.join(state_dir(self.env), "claims", f"{tid}{filex.LOCK_SUFFIX}")):
            rows = ledger.merge(*[inboxio.records(b) for b in dict.fromkeys(x for x in boxes if x)])
            task = (ledger.build(rows).get("tasks") or {}).get(tid)
            if task is None:
                return 404, {"reason": "not_found"}
            mine = [r for r in rows if r.get("kind") == C.KIND and r.get("id") == tid]
            ans = C.decide(op, is_open=states.is_open(task["state"]), assignee=task.get("assignee"), claim_rows=mine,
                           claimant=full, now=self.now(), ttl=ttl, fence=fence)
            if ans.get("row"):
                row = {**ans["row"], "id": tid, "from": {"name": prefix}}
                if via:
                    row["via"] = via
                inboxio.log(dest, row)
        out = {"id": tid, "lease": ans.get("lease")}
        if ans.get("reason"):
            out["reason"] = ans["reason"]
        if ans.get("reason") == "closed":
            out["state"] = task["state"]
        return ans["code"], out


def public_task(t, now):
    """射影のタスク 1 件を API の答えの形にする。lease は切れていれば null（射影は切れた物も残す。設計 3 の「射影」）。"""
    out = {k: v for k, v in t.items() if not k.startswith("_") and k != "file"}   # 受信箱のファイルのパスは端末に見せない
    lease = t.get("lease")
    out["lease"] = lease if C.alive(lease, now) else None
    return out


def public_tree(view, now):
    """GET /api/v1/tasks の答え（タスクの木）。"""
    return {"schema": view.get("schema"), "roots": list(view.get("roots") or []),
            "tasks": {i: public_task(t, now) for i, t in (view.get("tasks") or {}).items()}}


def public_questions(qs):
    """GET /api/v1/questions の答え（閉じていない持ち主の問い）。受信箱のファイルのパス（file）は端末に見せない。"""
    return {"questions": [{**{k: v for k, v in q.items() if k not in ("file", "members")},
                           "members": [{k: v for k, v in m.items() if k != "file"} for m in q.get("members") or []]}
                          for q in qs if not q.get("settled")]}
