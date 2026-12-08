"""持ち主の TODO のダッシュボード（--board）と、持ち主の問いを閉じる印（--settle）。入口の dispatch.py から呼ぶ。決めた事と採らなかった案は docs/board.md。

中身（射影。保存せず毎回作り直す。model）は、I/O の無い部分をタスク管理の芯 taskcore/views・taskcore/questions に置き、ここは要約のファイルを
読む手（owner_questions_of・_read）を付けて呼ぶ。射影の中身: ログの行（目標の行 goal・goal_update・goal_link を含む。taskcore/goal）と、持ち主の問いを読む
結果報告のファイルから、設計 docs/specs/2026-12-05-goals-board-design.md の 5 のセクション（「要対応」「目標」「AI が追っている物」「領域」「完了」）を
作る。タスクの状態は A2A の語（working・input_required・completed・canceled・failed。a2a）で、ログの射影（taskcore/ledger）の状態と、
閉じていない持ち主の問い（結果報告の未解決の質問のうち担当者が owner:choose・owner:confirm で、種類 settled の行〔--settle〕で閉じていない物）と、
受けた部署を畳んだ retired の行から決める。自分が完了・取り消しでも、木の下（子と続き）に完了・取り消しでないタスクが在れば、
その状態を親に繰り上げた木の状態（rollup）を札とセクションに使う。正本はログだけで、md は読まない（持ち主 2026-12-05「todo.mdを使ってBIしてるの？」「使わないでほしい」）。

--board: 手元の機械の中だけで待ち受ける小さな HTTP サーバー（127.0.0.1）でページを出す。打った場所の会社の受信箱から --todo と
同じくログをたどる（todo.inboxes_from）。ログの更新を 1 秒ごとに見て、変われば作り直し、開いているページへ Server-Sent Events で
流す（ページは開き直さずに描き直す）。/text?id=<タスク番号> は、その番号のログの行の file に書かれたタスクの本文と結果報告だけを読んで返す
（files_of）。外へは何も送らない。同じポートで動いていれば URL を出して終わる。--detach は裏で起動して終わる。
--restart は動いている --board（ps でコマンドを確かめた物だけ）を止めてから起動し直す。

--settle <タスク番号>[#番号] … / --settle --before <日付> / --settle --copies: 持ち主が担当者の未解決の質問を閉じた印（種類 settled の行）を、
その結果報告の置き場の受信箱のログに書く。--text に訳。ログは書き換えず、行を足すだけ。上へ返した写し（結果報告の [[open]] の of で元の問いを
指した物）と元は 1 つの問いとして束ね（taskcore.questions.groups）、どれを閉じても束の全部の結果報告に印を書く。--copies は、of の無かった頃に
写して返した問いのうち、写しの側だけ閉じて元の側が開いたまま残った物を拾って閉じる（taskcore.questions.stale_copies）。
"""

import http.server
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import api_core
import installed
import mdview
import notify
import todo
from ports import chat
import deliver_front
import deliver_legacy
from nodes import deliver
from taskcore import ledger, remind
from taskcore import goal as G
from taskcore import questions as Q
from taskcore import views as V
# 芯（taskcore）へ移した名前のうち、この下のコードと試験が board. から読む物を読み直して出す
from taskcore.questions import OWNER, SETTLED, pick  # noqa: F401
from taskcore.views import DONE_LIMIT, SCHEMA, TITLE_MAX, files_of  # noqa: F401


def _last_holder(item):
    """箇条の 1 件の、最後に始まる「担当者:」の当たり。finditer は重ならない当たりしか返さず、問いが「担当者:」の字を含むと最初の当たりが
    行末まで食って持ち主の字を取り違えるので、始まりを 1 字ずつ送って探し直す。"""
    last, pos = None, 0
    while (m := deliver_legacy.HOLDER_RE.search(item, pos)):
        last, pos = m, m.start() + 1
    return last


def holder_at(line):
    """箇条の 1 行の末尾の「担当者: <名前>」→ (「担当者」の字の始まりの位置, 名前)。末尾に無ければ None。本文のパネルの未解決の質問の札
    （mdview.outline の holder）に渡す。読み方は結果報告の書き方（deliver_front.render_open）を知る deliver_legacy.HOLDER_RE の 1 か所に寄せる。"""
    last = _last_holder(line)
    if last and not line[last.end():].strip() and (name := last.group(1).strip()):   # 名前の後ろに句点などの字が続く物は、文の中の語と見る
        return last.start(), name
    return None


def owner_questions_of(text):
    """結果報告のファイルから、担当者が持ち主の未解決の質問の並び [(choose か confirm, 問い, 重大度〔P0〜P2。書かなければ P2〕)]。受信箱に置いた要約は、頭書きの [[open]] を
    本文の「## 未解決の質問」の箇条（`- 問い 担当者: 持ち主（価値で選ぶ）`）に直してあるので、そこをログの holders と同じ割り方
    （deliver_legacy.open_items）で読む。頭書きの [[open]] が残っている物はそちらを読む。読めなければ None。"""
    data, body, problems = deliver_front.front(text)
    if problems:
        return None
    if isinstance(data.get("open"), list):
        return [(OWNER[q["holder"].strip()], " ".join(str(q.get("question") or "").split()), Q.severity_value(q.get("severity"))) for q in data["open"]
                if isinstance(q, dict) and OWNER.get(str(q.get("holder") or "").strip())]
    out = []
    for item in deliver_legacy.open_items(deliver.parse(body, {deliver.OPEN}).get(deliver.OPEN) or ""):
        last = _last_holder(item)   # 担当者は行の末尾に付く（deliver_front.render_open）ので、最後の「担当者:」から読む
        kind = OWNER.get(last.group(1).strip()) if last else None
        if kind:
            head = item[:last.start()]
            level = deliver_front.SEVERITY_TAIL_RE.search(head)   # 担当者の前の重大度の札（deliver_front.render_open）。問いの字には入れない
            if level:
                head = head[:level.start()]
            out.append((kind, " ".join(deliver_legacy.ITEM_RE.sub("", head, count=1).split()) or None, level.group(1) if level else Q.SEVERITY_DEFAULT))
    return out


_READ = {}   # 要約のファイルの字を、パスと更新時刻と大きさで覚える（見ている人が居る間、作り直しのたびに千件余りを読み直さない）


def _read(path):
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        hit = _READ.get(path)
        if hit and hit[0] == key:
            return hit[1]
        with open(path, encoding="utf-8") as f:
            text = f.read()
        _READ[path] = (key, text)
        return text
    except (OSError, UnicodeDecodeError, TypeError):
        return None


# ---- --board の射影（設計 docs/specs/2026-12-05-goals-board-design.md の 5） ----

def _owner_qs(read):
    """要約のファイルのパス → 持ち主の未解決の質問の並び（owner_questions_of）か、読めなければ None。芯（taskcore）に渡す読み手。"""
    def get(path):
        text = read(path)
        return owner_questions_of(text) if text is not None else None
    return get


def gist_of(text):
    """結果報告の要約の字から、結論の頭の 1 行（お知らせの完了の行に添える。箇条の印と引用の印は外す）。結論が無いか空なら None。読み方は
    --deliver が要約を読む deliver_front.front・deliver.parse と同じ（頭書きを外し、「## 結論」か行の頭の「結論:」で始まる項目）。"""
    _, body, problems = deliver_front.front(text)
    if problems:
        return None
    for line in (deliver.parse(body, {deliver.CONCLUSION_ITEM}).get(deliver.CONCLUSION_ITEM) or "").splitlines():
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)]|>)\s+", "", line).strip()
        if line:
            return line
    return None


def _gist(read):
    """要約のファイルのパス → 結論の 1 行（gist_of）か None。芯（taskcore.views.model）に渡す読み手。"""
    def get(path):
        text = read(path)
        return gist_of(text) if text is not None else None
    return get


def questions(rows, view, read=_read):
    """taskcore.questions.questions に、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return Q.questions(rows, view, _owner_qs(read))


def model(rows, view, now, inboxes=(), notes=(), read=_read):
    """taskcore.views.model に、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return V.model(rows, view, now, _owner_qs(read), inboxes, notes, gist=_gist(read))


# ---- --board の待ち受けと --settle ----

PORT = 8790
APP = "works-dispatch-board"
POLL = 1.0       # ログの更新を見る間隔（秒）
MIN_GAP = 2.0    # 作り直しの最短の間隔（秒）。ログの行が続けて書かれても、作り直しは 2 秒に 1 度まで
PING = 15        # ページへの空の知らせの間隔（秒）。つながりが切れたのを両側が知るため
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "templates", "board.html")
LOG = "~/.cache/works-dispatch/board.log"


def read_view(starts, common_dir):
    """打った場所の会社の受信箱から --todo と同じくログをたどり、(受信箱の並び, ログの行, 射影) を返す。--board の Snapshot と、
    MCP の stdio（mcp_stdio。毎回読み直す）が使う。"""
    inboxes, rows = todo.inboxes_from(starts, common_dir)
    view = ledger.build(rows, title_of=lambda f: deliver_legacy.task_title(f, 80), questions_of=todo.questions, reminders=remind.project(rows))
    return inboxes, rows, view


class Snapshot:
    """作った中身と版の数。作り直すのは見張りの糸だけで、ページの要求は出来た物を読むだけ（見る人の居ない間は作り直さず、印だけ付ける。
    通知〔notifier〕が有効なら、見る人が居なくても作り直し、作り直すたびに知らせる出来事を渡す。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 4）。"""

    def __init__(self, starts, common_dir, now=time.time):
        self.starts, self.common_dir, self.now = starts, common_dir, now
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.body, self.version, self.sig, self.dirty, self.watching, self.clients, self.last = b"", 0, None, True, [], 0, 0.0
        self.files = {}   # タスク番号 → /text が出してよいファイル（files_of。作り直すたびに入れ替える）
        self.view, self.qs = {"tasks": {}, "roots": []}, []   # API の読み（/api/v1/）が返す射影と持ち主の問い（作り直すたびに入れ替える）
        self.notifier = None   # 通知（notify.Notifier。有効な物だけ。serve が付ける）
        self.events = None     # 通知に渡す、今知らせる出来事の並び（notify.events。一度も作れていなければ None で、通知に渡さない）

    def signature(self):
        out = []
        for p in self.watching or [os.path.join(x, deliver.LOG) for x in self.starts]:
            try:
                st = os.stat(p)
                out.append((p, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((p, None, None))
        return tuple(out)

    def build(self):
        with self.build_lock:
            sig = self.signature()
            inboxes, rows, view = read_view(self.starts, self.common_dir)
            body = json.dumps(model(rows, view, self.now(), inboxes), ensure_ascii=False).encode("utf-8")
            files = files_of(rows)
            qs = questions(rows, view)
            events = self._notice_events(rows, view, qs) if self.notifier is not None else None
            with self.cond:
                self.files, self.view, self.qs = files, view, qs
                if events is not None:
                    self.events = events
                self.watching = [os.path.join(x, deliver.LOG) for x in inboxes]
                self.sig = sig if self.watching == [s[0] for s in sig] else self.signature()
                self.body, self.dirty, self.last = body, False, time.monotonic()
                self.version += 1
                self.cond.notify_all()

    @staticmethod
    def _notice_events(rows, view, qs):
        """知らせる出来事（notify.events）。作れなければ None（前の物を残し、ページの作り直しは止めない）。"""
        try:
            return notify.events(rows, view, qs)
        except Exception as e:   # 出来事の読み方の誤りで、ページの作り直しまで止めない
            print(f"注記: 通知の出来事を作れなかった（{type(e).__name__}: {e}）。次の作り直しで作り直す", file=sys.stderr, flush=True)
            return None

    def fresh(self):
        """ページの要求の前に: 作り直しの印が有れば作り直す。"""
        if self.dirty or not self.body or self.signature() != self.sig:   # 見張りの 1 秒の間に変わった物も古いまま返さない
            self.build()
        with self.cond:
            return self.body, self.version

    def text(self, receipt):
        """/text: タスク番号のタスクの本文と結果報告の字の JSON（{"id", "texts": [{"kind", "id", "at", "path", "from", "to", "text", "html", "outline"}]}。html は
        text を Markdown として描いた物〔mdview.render〕、outline は見出しで分けたセクションの並び〔mdview.outline。分けられなければ null〕）。読むのは、今のログの
        行の file に書かれたファイル（files_of）だけで、要求からパスは受け取らない。タスク番号がログに無いか、どのファイルも読めなければ None。"""
        self.fresh()
        with self.cond:
            files = list(self.files.get(receipt) or [])
        texts = [{**f, "text": t, "html": mdview.render(t), "outline": mdview.outline(t, holder_at)} for f in files if (t := _read(f["path"])) is not None]
        if not texts:
            return None
        return json.dumps({"id": receipt, "texts": texts}, ensure_ascii=False).encode("utf-8")

    def watch(self, stop):
        told = None   # 通知に渡した版の数
        while not stop.wait(POLL):
            live = self.clients or self.notifier is not None   # 通知が有効なら、見る人が居なくても作り直す（重さは POLL と MIN_GAP で同じ）
            try:
                if self.signature() != self.sig:
                    if live and time.monotonic() - self.last >= MIN_GAP:
                        self.build()
                    elif not live:
                        self.dirty = True
            except Exception as e:   # 見張りの糸は落とさない（ログの読み方の誤りで止まると、ページが黙って古いままになる）
                print(f"注記: 作り直しに失敗した（{type(e).__name__}: {e}）。次の更新で作り直す", file=sys.stderr, flush=True)
            if self.notifier is not None:
                told = self.tell(told)

    def tell(self, told):
        """通知に、作り直した版の出来事を渡す（版が進んだか、送れなかった物を送り直す時〔notifier.due〕だけ）。送り〔ネットワーク〕は
        build_lock と cond の外で行い、ページの要求を止めない。ページの要求（fresh）が作り直した版も、ここで拾う。渡した版の数を返す。"""
        with self.cond:
            ver, events = self.version, self.events
        if events is None or (ver == told and not self.notifier.due()):
            return told
        try:
            self.notifier.observe(events)
        except Exception as e:   # 控えのファイルの誤りなどで、見張りの糸を落とさない
            print(f"注記: 通知に失敗した（{type(e).__name__}: {e}）。次の作り直しで送り直す", file=sys.stderr, flush=True)
        return ver

    def wait(self, seen, every):
        with self.cond:
            self.cond.wait_for(lambda: self.version != seen, every)   # every 秒ごとに起きて空の知らせを送る（期限ではない）
            return self.body, self.version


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
CLAIM_OPS = {"claim": "acquire", "heartbeat": "renew", "release": "release"}


class Fails:
    """認証の外れを相手ごとに数え、続いたら応答を遅らせる（総当たりを遅くする）。通れば数を消す。"""

    def __init__(self, pause=time.sleep):
        self.count, self.lock, self.pause = {}, threading.Lock(), pause

    def failed(self, key):
        with self.lock:
            n = self.count[key] = self.count.get(key, 0) + 1
        print(f"注記: API の認証の外れ（相手 {key}・続けて {n} 回）", file=sys.stderr, flush=True)
        if n > SLOW_AFTER:
            self.pause(min(2 ** (n - SLOW_AFTER - 1), SLOW_MAX))

    def passed(self, key):
        with self.lock:
            self.count.pop(key, None)


def inbox_for(starts, common_dir):
    """タスク番号 → (受けた会社の受信箱, 頼んだ会社の受信箱) か None を返す関数（受け口の層の inbox_for。設計の 3 の「書く先と読む先」）。
    受けた会社は、そのタスクの ask の行の宛先（to.company）の名前の受信箱。読んだ受信箱に無ければ、ask の行の在る受信箱。頼んだ会社は、
    ask の行の在る受信箱のうち受けた会社でない物（無ければ受けた会社と同じ）。"""
    def find(tid):
        inboxes, _ = todo.inboxes_from(starts, common_dir)
        holding, company = [], None
        for inbox in inboxes:
            for r in deliver.records(inbox):
                if r.get("kind") == "ask" and r.get("id") == tid and isinstance(r.get("to"), dict):
                    holding.append(inbox)
                    company = company or r["to"].get("company")
                    break
        if not holding:
            return None
        dest = next((x for x in inboxes if company and ledger.company_of_inbox(x) == company), holding[0])
        return dest, next((x for x in holding if x != dest), dest)
    return find


class _BoardHandler(http.server.BaseHTTPRequestHandler):
    """--board の HTTP の受け手。snap（Snapshot）・page（ページの字）・api（/api/v1/ の部品か None）は、handler が作る子のクラスに持たせる。"""

    snap = page = api = None

    def log_message(self, *args):
        pass

    def _local(self):
        # DNS rebinding（外のページが自分の名前を 127.0.0.1 に向けて読みに来る）を断る: Host が手元の名前の要求だけ受ける
        host = (self.headers.get("Host") or "").strip()
        name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
        return name in LOCAL_HOSTS

    def _send(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, value, headers=()):
        body = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")   # 射影の値に集まり（set）などが混ざっても落ちない
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _api(self, method):
        """/api/v1/ の道。Host の検査の後に呼ぶ。認証は Authorization の Bearer トークンだけ（cookie を使わないので CSRF を受けない。
        CORS を許すヘッダーは返さない）。"""
        if self.api is None:
            return self._json(404, {"reason": "not_found"})
        hit = self._api_route(method)
        if hit is None:
            return self._json(404, {"reason": "not_found"})
        need, name, args = hit
        who = self._api_caller(need)
        if who is None:   # 認証か範囲で断った（応答は送った）
            return None
        body = {}
        if method == "POST":
            body = self._api_body()
            if body is None:   # 本文を断った（応答は送った）
                return None
        core, now = self.api["core"], time.time()
        if name == "events":
            return self._events(api_only=True)
        if name in ("tree", "task", "questions"):
            return self._api_read(name, args, core, now)
        return self._api_write(name, args, body, who, core)

    def _api_route(self, method):
        """要求の道に当たる API_ROUTES の (要る範囲, 名前, 道から取った値)。当たらなければ None。"""
        rest = urllib.parse.unquote(self.path.split("?", 1)[0][len(API):])
        return next(((need, name, m.groups()) for verb, pattern, need, name in API_ROUTES
                     if verb == method and (m := pattern.fullmatch(rest))), None)

    def _api_caller(self, need):
        """Bearer トークンの持ち主（api_core.Tokens.who）。トークンが外れるか範囲 need が足りなければ、401 か 403 を返して None。"""
        auth = self.headers.get("Authorization") or ""
        key = self.client_address[0] if self.client_address else "-"
        who = self.api["tokens"].who(auth[7:].strip()) if auth[:7].lower() == "bearer " else None
        if who is None:
            self.api["fails"].failed(key)
            self._json(401, {"reason": "unauthorized"}, [("WWW-Authenticate", "Bearer")])
            return None
        self.api["fails"].passed(key)
        if not api_core.allowed(who["scope"], need):
            self._json(403, {"reason": "scope", "said": f"範囲 {who['scope']} では {need} の操作はできない"})
            return None
        return who

    def _api_body(self):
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

    def _api_read(self, name, args, core, now):
        """GET の tree・task・questions。今の射影と持ち主の問いを読んで返す。"""
        self.snap.fresh()
        with self.snap.cond:
            view, qs = self.snap.view, self.snap.qs
        if name == "tree":
            return self._json(200, api_core.public_tree(view, now))
        if name == "questions":
            # 問いの並びは集まり（set）などを含みうるので、字にできない値は字に直して返す（_json の default=str）
            return self._json(200, api_core.public_questions(qs))
        code, got = core.task_view(view, args[0], now)
        return self._json(code, got)

    def _api_write(self, name, args, body, who, core):
        """POST の add・note・settle・claim。core に渡し、503 なら Retry-After を添えて返す。"""
        if name == "add":
            code, got = core.add_task(body, who["name"])
        elif name == "note":
            code, got = core.add_note(args[0], body, who["name"])
        elif name == "settle":
            code, got = core.settle(args[0], body, who["name"])
        else:
            if body.get("claimant") is None:
                return self._json(400, {"reason": "bad_request", "said": "claimant が要る"})
            code, got = core.claim(CLAIM_OPS[args[1]], args[0], who["name"], str(body.get("claimant")), body.get("ttl_seconds"),
                                   body.get("fence"))
        headers = [("Retry-After", str(got.get("retry_after")))] if code == 503 and got.get("retry_after") else []
        return self._json(code, got, headers)

    def do_POST(self):
        if not self._local():
            return self._json(403, {"reason": "host"})
        if not self.path.startswith(API):
            return self._json(405, {"reason": "method_not_allowed"})
        return self._api("POST")

    def do_GET(self):
        if not self._local() and self.path.startswith(API):
            return self._json(403, {"reason": "host"})
        if not self._local():
            return self._send(403, "text/plain; charset=utf-8", "手元の名前（localhost）で開く\n".encode("utf-8"))
        if self.path.startswith(API):
            return self._api("GET")
        path = self.path.split("?", 1)[0]
        if path == "/":
            return self._send(200, "text/html; charset=utf-8", self.page)
        if path == "/data":
            return self._send(200, "application/json; charset=utf-8", self.snap.fresh()[0])
        if path == "/health":
            return self._send(200, "application/json; charset=utf-8", self._health())
        if path == "/events":
            return self._events()
        if path == "/text":
            query = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            body = self.snap.text((query.get("id") or [""])[0])
            if body is None:
                return self._send(404, "text/plain; charset=utf-8", b"not found\n")
            return self._send(200, "application/json; charset=utf-8", body)
        return self._send(404, "text/plain; charset=utf-8", b"not found\n")

    def _health(self):
        """/health の中身（APP の名前・版・pid・cwd・通知の状態）の JSON の字。running がこれを読んで、動いている --board を見分ける。"""
        snap = self.snap
        return json.dumps({"app": APP, "version": installed.plugin_version(), "pid": os.getpid(), "cwd": os.getcwd(),
                           "notify": snap.notifier.state() if snap.notifier is not None else {"enabled": False}},
                          ensure_ascii=False).encode("utf-8")

    def _events(self, api_only=False):
        """/events はページへ中身ごと流す。/api/v1/events（api_only）は、射影が変わったことと版の数だけを流す（中身は GET で読む）。"""
        snap = self.snap
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with snap.cond:
            snap.clients += 1
        def say(body, ver):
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
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass   # ページを閉じた（切れたら流すのをやめるだけ）
        finally:
            with snap.cond:
                snap.clients -= 1


def handler(snap, page, api=None):
    """api は {"core": api_core.Core, "tokens": api_core.Tokens, "fails": Fails} か None（/api/v1/ を出さない）。
    返すのは、この 3 つを持たせた _BoardHandler の子のクラス（http.server の受け手。呼ぶたびに別のクラス）。"""
    return type("H", (_BoardHandler,), {"snap": snap, "page": page, "api": api})


def running(port):
    """そのポートで動いているダッシュボードの /health の中身。ほかの物が居れば {}、何も居なければ None。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # http_proxy が有っても 127.0.0.1 へ直に聞く
        with opener.open(f"http://127.0.0.1:{port}/health") as r:
            got = json.loads(r.read().decode("utf-8"))
            return got if isinstance(got, dict) and got.get("app") == APP else {}
    except urllib.error.HTTPError:
        return {}
    except (OSError, ValueError):
        return None


def _stop(info, port):
    """--restart: 動いている --board を止める。ps で読んだコマンドが dispatch.py の --board の物だけ止める（ほかの処理を止めない）。"""
    pid = info.get("pid")
    try:
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        cmd = ""
    if "dispatch.py" not in cmd or "--board" not in cmd:
        print(f"止めた: ポート {port} の pid {pid} のコマンドが --board に見えない（{cmd.strip() or '読めない'}）。手で確かめて止める")
        return False
    os.kill(int(pid), signal.SIGTERM)
    for _ in range(50):
        if running(port) is None:
            return True
        time.sleep(0.1)
    print(f"止めた: pid {pid} がポート {port} を放さない")
    return False


def _spawn(cwd, port):
    log = os.path.expanduser(LOG)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "dispatch.py"), "--board", "--port", str(port)]
    with open(log, "a", encoding="utf-8") as out:
        subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    for _ in range(100):
        if running(port):
            return True
        time.sleep(0.1)
    print(f"止めた: 裏で起動したが 10 秒で答えない（記録は {log}）")
    return False


def _check_running(a, port, url):
    """もう動いている物・ポートを使う物を確かめる。そこで終わるなら終了の値を、前へ進むなら None を返す（--restart なら止める）。"""
    info = running(port)
    if info and a.restart:
        if not _stop(info, port):
            return 1
        info = None
    if info:
        mine = installed.plugin_version()
        print(f"もう動いている: {url}（pid {info.get('pid')}・版 {info.get('version')}・場所 {info.get('cwd')}）"
              + (f"。この版は {mine} なので、--restart を付けて打てば入れ替える" if info.get("version") != mine else ""))
        return 0
    if info == {}:
        print(f"止めた: ポート {port} はほかの物が使っている（--port で替える）")
        return 2
    return None


def _detach(cwd, port, url):
    """--detach。裏で起動して終了の値を返す。"""
    if not _spawn(cwd, port):
        return 1
    print(f"裏で起動した: {url}（VS Code の Remote-SSH なら「ポート」のパネルで {port} を開く。入れ替えは --restart、止めるには "
          f"{url}health の pid を確かめて kill）")
    return 0


def _build_snapshot(ports, common):
    """ログの写し（Snapshot）を作って 1 回組む。通知（設計の 4）が使えれば付ける。"""
    snap = Snapshot([deliver.inbox_of(common)], ports.git.common_dir)
    notifier, note = notify.from_env(ports.env)   # 通知（設計の 4）。設定が無ければ出さない
    if note:
        print(note, flush=True)
    snap.notifier = notifier if notifier.enabled else None
    snap.build()
    return snap


def _api_wiring(snap, ports, api):
    """/api/v1/ の受け口の組（core・tokens・fails）。api が無ければ None。"""
    if api is None:
        return None
    return {"core": api(inbox_for(snap.starts, snap.common_dir)), "tokens": api_core.Tokens(api_core.tokens_path(ports.env)),
            "fails": Fails()}


def _serve_foreground(snap, ports, api, port, url):
    """前景で HTTP を出す。止める合図（Ctrl+C・SIGTERM）が来るまで返らない。"""
    with open(PAGE, "rb") as f:
        page = f.read()
    wired = _api_wiring(snap, ports, api)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler(snap, page, wired))
    server.daemon_threads = True
    stop = threading.Event()
    threading.Thread(target=snap.watch, args=(stop,), daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: (stop.set(), threading.Thread(target=server.shutdown).start()))
    print(f"ダッシュボードを出している: {url}（127.0.0.1 だけで待ち受ける。Ctrl+C で止める）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass   # Ctrl+C は止める合図
    finally:
        stop.set()
        server.server_close()


def serve(a, ports, cwd, api=None):
    """--board。終了の値を返す（前景で動く間は返らない）。api は inbox_for を受けて受け口の層（api_core.Core）を返す関数で、
    渡せば /api/v1/ を出す（流れの入口を知るのは呼び手の dispatch.py。設計の 8）。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、ログをたどる元の受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    port = a.port or PORT
    url = f"http://localhost:{port}/"
    done = _check_running(a, port, url)
    if done is not None:
        return done
    if a.detach:
        return _detach(cwd, port, url)
    _serve_foreground(_build_snapshot(ports, common), ports, api, port, url)
    return 0


def below_of(view):
    """タスク番号 → そのタスクの木の下（子と続き）の番号の並び。写しの検査（taskcore.questions.unlinked・stale_copies）に渡す。"""
    return lambda i: list(dict.fromkeys(((view["tasks"].get(i) or {}).get("children") or [])
                                        + ((view["tasks"].get(i) or {}).get("follows") or [])))


COPIES_WHY = "写しの結果報告 {} の問いを閉じた後に、元の側が開いたまま残っていた（--settle --copies）"


def settle(a, ports, cwd, out=None):
    """--settle。終了の値を返す。out を渡せば、閉じた数を closed、指した問いがみなもう閉じていたかを already に書く（API の値を返す入口が
    読む。閉じ直しは誤りに見せない。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）。写しで束ねた問い（taskcore.questions.groups。元と、of で元を指した写し）は、どれを指しても束の全部
    （元と写しの各々の結果報告）に閉じた印を書く。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    copies = getattr(a, "copies", False)
    if not a.settle and not a.before and not copies:
        print("止めた: 閉じる問いの番号（結果報告かタスク番号。何番目かは #番号）か、--before <日付> か、--copies を付ける")
        return 2
    _, rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)
    view = ledger.build(rows)
    qs = questions(rows, view, read=lambda _: None)   # 閉じるのに問いの字は要らない（数だけ holders から）
    chosen, whys = {}, {}
    out = {} if out is None else out
    already = _pick_targets(a.settle or [], qs, chosen)
    if already is None:
        return 2
    if a.before and not _pick_before(a.before, qs, chosen):
        return 2
    if copies:
        _pick_copies(rows, view, qs, chosen, whys)
    out.update(closed=0, already=bool(already) and not chosen)
    if not chosen:
        print("閉じる問いは無い")
        return 0
    marks, whole = _marks(chosen, whys, qs)
    linked = sum(1 for q in chosen.values() if len(q["members"]) > 1)
    if a.dry_run:
        _show_marks(marks, whole, chosen, linked)
        return 0
    _write_marks(a, ports, cwd, common, marks, whole)
    out["closed"] = len(chosen)
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（結果報告 {len(marks)} 件"
          + (f"。うち {linked} 件は写しと元を一緒に閉じた" if linked else "") + "）。--board のページから消える")
    return 0


def _pick_targets(targets, qs, chosen):
    """--settle に渡した番号の問いのうち、閉じていない物を chosen（問いの id → 問い）に足す。返すのは、指した問いがみなもう閉じていた番号の数。
    番号が当たらないか、2 つ以上の結果報告に当たれば訳を出して None（止める）。"""
    already = 0
    for target in targets:
        got = pick(qs, target)
        hit = Q.hit(target.partition("#")[0].strip())
        ids = {m["deliver"] for q in got for m in q["members"] if hit(m["deliver"]) or hit(m["ask"])}   # 番号が当たった結果報告（束の代表でなく）
        if len(ids) > 1:
            print(f"止めた: {target} に当たる結果報告が {len(ids)} 件ある（長いタスク番号で渡す）: {'・'.join(sorted(ids))}")
            return None
        if not got:
            print(f"止めた: {target} に当たる、持ち主が担当者の未解決の質問がログに無い（結果報告かタスク番号。何番目かは #番号）")
            return None
        left = [q for q in got if not q["settled"]]
        if not left:
            already += 1
            print(f"{target} の問いはもう閉じている")
        chosen.update({q["id"]: q for q in left})
    return already


def _pick_before(before, qs, chosen):
    """--before の日時より前に届いた、閉じていない問いを chosen に足す。日時に読めなければ訳を出して偽（止める）。"""
    cut = remind.parse_on(before)
    if cut is None:
        print(f"止めた: --before {before} を日時に読めない（手元の時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）")
        return False
    chosen.update({q["id"]: q for q in qs if not q["settled"] and G.stamp(q["since"]) < cut})
    return True


def _pick_copies(rows, view, qs, chosen, whys):
    """--copies: 写しの側だけ閉じて元の側が開いたまま残った問いを chosen に足し、whys（問いの id → 訳）に訳を書く。"""
    found = Q.stale_copies(rows, below_of(view))
    for q in qs:
        if q["id"] in found and q["id"] not in chosen:
            chosen[q["id"]] = q
            whys[q["id"]] = COPIES_WHY.format(found[q["id"]])


def _marks(chosen, whys, qs):
    """(結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）, 結果報告の番号 → その持ち主の問いを全部閉じるか)。"""
    marks = {}   # 結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）
    for q in chosen.values():
        for m in q["members"]:
            got = marks.setdefault(m["deliver"], {"ask": m["ask"], "file": m["file"], "n": set(), "why": whys.get(q["id"])})
            got["n"].add(m["n"])
    count = {}
    for q in qs:
        for m in q["members"]:
            count[m["deliver"]] = count.get(m["deliver"], 0) + 1
    whole = {d: len(v["n"]) == count.get(d, 0) for d, v in marks.items()}
    return marks, whole


def _show_marks(marks, whole, chosen, linked):
    """--dry-run: 閉じる問いを結果報告ごとに出す（書かない）。"""
    for d, v in marks.items():
        print(f"閉じる: 結果報告 {d}（タスク {v['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{n}" for n in sorted(v["n"])))
              + (f"（{v['why']}）" if v["why"] else ""))
    print(f"全 {len(chosen)} 件" + (f"（うち {linked} 件は写しと元を一緒に閉じる）" if linked else ""))


def _write_marks(a, ports, cwd, common, marks, whole):
    """結果報告ごとに、閉じた印（種類 settled の行）を、その結果報告の置き場の受信箱のログ（無ければ打った場所の受信箱）に書く。"""
    here = deliver.inbox_of(common)
    sid = chat.session_of(ports.env)
    why = " ".join((a.text or "").split())
    for d, v in marks.items():
        place = os.path.dirname(v["file"] or "")
        inbox = place if place and os.path.isfile(os.path.join(place, deliver.LOG)) else here
        row = {"id": deliver.new_id(ports.now()), "kind": SETTLED, "at": ports.now(), "deliver": d, "ask": v["ask"],
               "n": None if whole[d] else sorted(v["n"]), "from": {"session": sid, "place": cwd}}
        if getattr(a, "from_name", None):
            row["from"]["name"] = a.from_name   # API から閉じた物はトークンの名前（設計の 3）
        if getattr(a, "via", None):
            row["via"] = a.via
        if why or v["why"]:
            row["why"] = why or v["why"]
        deliver.log(inbox, row)
