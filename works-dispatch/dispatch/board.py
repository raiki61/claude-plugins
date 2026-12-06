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
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import mdview
import todo
from ports import chat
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
    while (m := deliver.HOLDER_RE.search(item, pos)):
        last, pos = m, m.start() + 1
    return last


def holder_at(line):
    """箇条の 1 行の末尾の「担当者: <名前>」→ (「担当者」の字の始まりの位置, 名前)。末尾に無ければ None。本文のパネルの未解決の質問の札
    （mdview.outline の holder）に渡す。読み方は結果報告の書き方（deliver.render_open）を知る deliver.HOLDER_RE の 1 か所に寄せる。"""
    last = _last_holder(line)
    if last and not line[last.end():].strip() and (name := last.group(1).strip()):   # 名前の後ろに句点などの字が続く物は、文の中の語と見る
        return last.start(), name
    return None


def owner_questions_of(text):
    """結果報告のファイルから、担当者が持ち主の未解決の質問の並び [(choose か confirm, 問い)]。受信箱に置いた要約は、頭書きの [[open]] を
    本文の「## 未解決の質問」の箇条（`- 問い 担当者: 持ち主（価値で選ぶ）`）に直してあるので、そこをログの holders と同じ割り方
    （deliver.open_items）で読む。頭書きの [[open]] が残っている物はそちらを読む。読めなければ None。"""
    data, body, problems = deliver.front(text)
    if problems:
        return None
    if isinstance(data.get("open"), list):
        return [(OWNER[q["holder"].strip()], " ".join(str(q.get("question") or "").split())) for q in data["open"]
                if isinstance(q, dict) and OWNER.get(str(q.get("holder") or "").strip())]
    out = []
    for item in deliver.open_items(deliver.parse(body, {deliver.OPEN}).get(deliver.OPEN) or ""):
        last = _last_holder(item)   # 担当者は行の末尾に付く（deliver.render_open）ので、最後の「担当者:」から読む
        kind = OWNER.get(last.group(1).strip()) if last else None
        if kind:
            out.append((kind, " ".join(deliver.ITEM_RE.sub("", item[:last.start()], count=1).split()) or None))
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


def questions(rows, view, read=_read):
    """taskcore.questions.questions に、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return Q.questions(rows, view, _owner_qs(read))


def model(rows, view, now, inboxes=(), notes=(), read=_read):
    """taskcore.views.model に、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return V.model(rows, view, now, _owner_qs(read), inboxes, notes)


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


def version(root=None):
    """動いているボードの版。plugin.json の version、無ければ入った置き場のフォルダの名前（版の付かないプラグインは commit の SHA の
    フォルダに入る。orders.own_version と同じ読み方）。同じ版かを等しさで比べるだけなので、SHA でよい。"""
    root = root or os.path.dirname(HERE)
    try:
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            got = json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        got = None
    if got:
        return got
    return os.path.basename(root) if os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(root)))) == "cache" else None


class Snapshot:
    """作った中身と版の数。作り直すのは見張りの糸だけで、ページの要求は出来た物を読むだけ（見る人の居ない間は作り直さず、印だけ付ける）。"""

    def __init__(self, starts, common_dir, now=time.time):
        self.starts, self.common_dir, self.now = starts, common_dir, now
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.body, self.version, self.sig, self.dirty, self.watching, self.clients, self.last = b"", 0, None, True, [], 0, 0.0
        self.files = {}   # タスク番号 → /text が出してよいファイル（files_of。作り直すたびに入れ替える）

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
            inboxes, rows = todo.inboxes_from(self.starts, self.common_dir)
            view = ledger.build(rows, title_of=lambda f: deliver.task_title(f, 80), questions_of=todo.questions,
                                reminders=remind.project(rows))
            body = json.dumps(model(rows, view, self.now(), inboxes), ensure_ascii=False).encode("utf-8")
            files = files_of(rows)
            with self.cond:
                self.files = files
                self.watching = [os.path.join(x, deliver.LOG) for x in inboxes]
                self.sig = sig if self.watching == [s[0] for s in sig] else self.signature()
                self.body, self.dirty, self.last = body, False, time.monotonic()
                self.version += 1
                self.cond.notify_all()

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
        while not stop.wait(POLL):
            try:
                if self.signature() == self.sig:
                    continue
                if self.clients and time.monotonic() - self.last >= MIN_GAP:
                    self.build()
                elif not self.clients:
                    self.dirty = True
            except Exception as e:   # 見張りの糸は落とさない（ログの読み方の誤りで止まると、ページが黙って古いままになる）
                print(f"注記: 作り直しに失敗した（{type(e).__name__}: {e}）。次の更新で作り直す", file=sys.stderr, flush=True)

    def wait(self, seen, every):
        with self.cond:
            self.cond.wait_for(lambda: self.version != seen, every)   # every 秒ごとに起きて空の知らせを送る（期限ではない）
            return self.body, self.version


def handler(snap, page):
    class H(http.server.BaseHTTPRequestHandler):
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

        def do_GET(self):
            if not self._local():
                return self._send(403, "text/plain; charset=utf-8", "手元の名前（localhost）で開く\n".encode("utf-8"))
            path = self.path.split("?", 1)[0]
            if path == "/":
                return self._send(200, "text/html; charset=utf-8", page)
            if path == "/data":
                return self._send(200, "application/json; charset=utf-8", snap.fresh()[0])
            if path == "/health":
                return self._send(200, "application/json; charset=utf-8",
                                  json.dumps({"app": APP, "version": version(), "pid": os.getpid(), "cwd": os.getcwd()},
                                             ensure_ascii=False).encode("utf-8"))
            if path == "/events":
                return self._events()
            if path == "/text":
                query = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
                body = snap.text((query.get("id") or [""])[0])
                if body is None:
                    return self._send(404, "text/plain; charset=utf-8", b"not found\n")
                return self._send(200, "application/json; charset=utf-8", body)
            return self._send(404, "text/plain; charset=utf-8", b"not found\n")

        def _events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with snap.cond:
                snap.clients += 1
            try:
                body, seen = snap.fresh()
                self.wfile.write(b"event: update\ndata: " + body + b"\n\n")
                self.wfile.flush()
                while True:
                    body, ver = snap.wait(seen, PING)
                    self.wfile.write(b"event: update\ndata: " + body + b"\n\n" if ver != seen else b": ping\n\n")
                    self.wfile.flush()
                    seen = ver
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass   # ページを閉じた（切れたら流すのをやめるだけ）
            finally:
                with snap.cond:
                    snap.clients -= 1
    return H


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


def serve(a, ports, cwd):
    """--board。終了の値を返す（前景で動く間は返らない）。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、ログをたどる元の受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    port = a.port or PORT
    url = f"http://localhost:{port}/"
    info = running(port)
    if info and a.restart:
        if not _stop(info, port):
            return 1
        info = None
    if info:
        mine = version()
        print(f"もう動いている: {url}（pid {info.get('pid')}・版 {info.get('version')}・場所 {info.get('cwd')}）"
              + (f"。この版は {mine} なので、--restart を付けて打てば入れ替える" if info.get("version") != mine else ""))
        return 0
    if info == {}:
        print(f"止めた: ポート {port} はほかの物が使っている（--port で替える）")
        return 2
    if a.detach:
        if not _spawn(cwd, port):
            return 1
        print(f"裏で起動した: {url}（VS Code の Remote-SSH なら「ポート」のパネルで {port} を開く。入れ替えは --restart、止めるには "
              f"{url}health の pid を確かめて kill）")
        return 0
    snap = Snapshot([deliver.inbox_of(common)], ports.git.common_dir)
    snap.build()
    with open(PAGE, "rb") as f:
        page = f.read()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler(snap, page))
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
    return 0


def below_of(view):
    """タスク番号 → そのタスクの木の下（子と続き）の番号の並び。写しの検査（taskcore.questions.unlinked・stale_copies）に渡す。"""
    return lambda i: list(dict.fromkeys(((view["tasks"].get(i) or {}).get("children") or [])
                                        + ((view["tasks"].get(i) or {}).get("follows") or [])))


COPIES_WHY = "写しの結果報告 {} の問いを閉じた後に、元の側が開いたまま残っていた（--settle --copies）"


def settle(a, ports, cwd):
    """--settle。終了の値を返す。写しで束ねた問い（taskcore.questions.groups。元と、of で元を指した写し）は、どれを指しても束の全部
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
    for target in a.settle or []:
        got = pick(qs, target)
        hit = Q.hit(target.partition("#")[0].strip())
        ids = {m["deliver"] for q in got for m in q["members"] if hit(m["deliver"]) or hit(m["ask"])}   # 番号が当たった結果報告（束の代表でなく）
        if len(ids) > 1:
            print(f"止めた: {target} に当たる結果報告が {len(ids)} 件ある（長いタスク番号で渡す）: {'・'.join(sorted(ids))}")
            return 2
        if not got:
            print(f"止めた: {target} に当たる、持ち主が担当者の未解決の質問がログに無い（結果報告かタスク番号。何番目かは #番号）")
            return 2
        left = [q for q in got if not q["settled"]]
        if not left:
            print(f"{target} の問いはもう閉じている")
        chosen.update({q["id"]: q for q in left})
    if a.before:
        cut = remind.parse_on(a.before)
        if cut is None:
            print(f"止めた: --before {a.before} を日時に読めない（手元の時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）")
            return 2
        chosen.update({q["id"]: q for q in qs if not q["settled"] and G.stamp(q["since"]) < cut})
    if copies:
        found = Q.stale_copies(rows, below_of(view))
        for q in qs:
            if q["id"] in found and q["id"] not in chosen:
                chosen[q["id"]] = q
                whys[q["id"]] = COPIES_WHY.format(found[q["id"]])
    if not chosen:
        print("閉じる問いは無い")
        return 0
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
    linked = sum(1 for q in chosen.values() if len(q["members"]) > 1)
    if a.dry_run:
        for d, v in marks.items():
            print(f"閉じる: 結果報告 {d}（タスク {v['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{n}" for n in sorted(v["n"])))
                  + (f"（{v['why']}）" if v["why"] else ""))
        print(f"全 {len(chosen)} 件" + (f"（うち {linked} 件は写しと元を一緒に閉じる）" if linked else ""))
        return 0
    here = deliver.inbox_of(common)
    sid = chat.session_of(ports.env)
    why = " ".join((a.text or "").split())
    for d, v in marks.items():
        place = os.path.dirname(v["file"] or "")
        inbox = place if place and os.path.isfile(os.path.join(place, deliver.LOG)) else here
        row = {"id": deliver.new_id(ports.now()), "kind": SETTLED, "at": ports.now(), "deliver": d, "ask": v["ask"],
               "n": None if whole[d] else sorted(v["n"]), "from": {"session": sid, "place": cwd}}
        if why or v["why"]:
            row["why"] = why or v["why"]
        deliver.log(inbox, row)
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（結果報告 {len(marks)} 件"
          + (f"。うち {linked} 件は写しと元を一緒に閉じた" if linked else "") + "）。--board のページから消える")
    return 0
