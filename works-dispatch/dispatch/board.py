"""持ち主の TODO のダッシュボード（--board）と、持ち主の問いを閉じる印（--settle）。入口の dispatch.py から呼ぶ。決めた事と採らなかった案は docs/board.md。

中身（射影。保存せず毎回作り直す）: 持ち主のターンの物を 3 つの出どころから集める。
1. 納品の残った疑問のうち、担当者が持ち主（owner:choose・owner:confirm）の物（台帳の deliver の行の holders と、要約のファイルの
   「残った疑問」）。閉じる出来事は種類 settled の行（--settle）で、閉じていない物だけ出す。
2. 答え待ち（--wait。保留の --park も含む）の頼み（台帳の射影の state が waiting の物）。答え・納品で台帳の状態が変われば消える。
3. 頼みにならない持ち主の手（Markdown Kanban の形の md のカード）。正本はその md で、ここでは読むだけ。
集計（件数のカード・内訳・日数の分布・週ごとの推移）は、絞り込みと一緒に変えるため、ページのスクリプトが items から数える。

--board: 手元の機械の中だけで待ち受ける小さな HTTP サーバー（127.0.0.1）でページを出す。打った場所の会社の受付箱から --todo と
同じく台帳をたどる（todo.inboxes_from）。台帳か md の更新を 1 秒ごとに見て、変われば作り直し、開いているページへ Server-Sent Events で
流す（ページは開き直さずに描き直す）。外へは何も送らない。同じポートで動いていれば URL を出して終わる。--detach は裏で起動して終わる。
--restart は動いている --board（ps でコマンドを確かめた物だけ）を止めてから起動し直す。

--settle <受付>[#番号] … / --settle --before <日付>: 持ち主が担当者の残った疑問を閉じた印（種類 settled の行）を、その納品の要約の
置き場の受付箱の台帳に書く。--text に訳。台帳は書き換えず、行を足すだけ。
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
import urllib.request

import todo
from ports import chat
from nodes import deliver, ledger, remind

SCHEMA = 1
SETTLED = "settled"   # 台帳の行の種類: 持ち主の残った疑問を閉じた（--settle）
OWNER = {v: k.split(":", 1)[1] for k, v in deliver.OWNER_KEYS.items()}   # 見せる字（台帳の holders）→ choose・confirm
OWNER.update({k: k.split(":", 1)[1] for k in deliver.OWNER_KEYS})       # 頭書きの値（owner:choose）もそのまま引く
DONE_COLUMNS = ("済", "完了", "done", "Done", "DONE")
DONE_WEEKS = 26   # 済んだ数の推移に送る週の数（ページはこのうち直近の 12 週を描く）

H2 = re.compile(r"^##\s+(.+?)\s*$")
H3 = re.compile(r"^###\s+(.+?)\s*$")
FIELD = re.compile(r"^\s{1,4}-\s+(due|tags|priority|workload|steps)\s*:\s*(.*?)\s*$")
STEP = re.compile(r"^\s+-\s+\[([ xX])\]\s+(.*?)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REF = re.compile(r"(?<![0-9A-Za-z-])((?:\d{8}-\d{6}-)?[0-9a-f]{6})(?![0-9A-Za-z])")   # カードの字に書いた受付番号（全部か末尾の 6 文字）
OPEN = ("queued", "working", "waiting")   # どのカードにも属さない頼みのうち、ページに出す状態（動いている物だけ）


def company_of_inbox(inbox):
    """受付箱のパス（<clone>/.git/company/inbox）から会社の名前（clone のフォルダの名前）。"""
    return os.path.basename(os.path.dirname(deliver.common_of_inbox(inbox))) if inbox else None


def _company_of_file(path):
    """本文・要約のファイルのパスから会社の名前（受付箱のフォルダの上の clone の名前）。受付箱の中でなければ None。"""
    if not path:
        return None
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 3):
        if parts[i + 1:i + 4] == [".git", "company", "inbox"]:
            return parts[i] or None
    return None


def _last_holder(item):
    """箇条の 1 件の、最後に始まる「担当者:」の当たり。finditer は重ならない当たりしか返さず、問いが「担当者:」の字を含むと最初の当たりが
    行末まで食って持ち主の字を取り違えるので、始まりを 1 字ずつ送って探し直す。"""
    last, pos = None, 0
    while (m := deliver.HOLDER_RE.search(item, pos)):
        last, pos = m, m.start() + 1
    return last


def owner_questions_of(text):
    """納品の要約のファイルから、担当者が持ち主の残った疑問の並び [(choose か confirm, 問い)]。受付箱に置いた要約は、頭書きの [[open]] を
    本文の「## 残った疑問」の箇条（`- 問い 担当者: 持ち主（価値で選ぶ）`）に直してあるので、そこを台帳の holders と同じ割り方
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


def settled_of(rows):
    """種類 settled の行から {納品の受付: {"all": 時刻か None, "n": {番号: 時刻}}}。n の無い行は、その納品の持ち主の問いを全部閉じる。"""
    out = {}
    for r in rows:
        if r.get("kind") != SETTLED or not r.get("deliver"):
            continue
        got = out.setdefault(r["deliver"], {"all": None, "n": {}})
        if r.get("n"):
            for n in r["n"]:
                got["n"].setdefault(n, r.get("at"))
        elif got["all"] is None:
            got["all"] = r.get("at")
    return out


def questions(rows, view, read=_read):
    """納品の残った疑問のうち、担当者が持ち主の物の並び（閉じた物も含む。各々に settled〔閉じた時刻か None〕）。1 つの納品の行が
    2 つの台帳に在っても 1 度だけ数える。問いの字は要約のファイルから読み（owner_questions_of）、読めないか数が台帳の holders と合わなければ None。"""
    settled, seen, out = settled_of(rows), set(), []
    for r in rows:
        if r.get("kind") != "deliver" or isinstance(r.get("to"), str) or r.get("status") == "failed" \
                or not isinstance(r.get("holders"), list) or not r.get("id") or r["id"] in seen:
            continue
        kinds = [OWNER[h.get("holder")] for h in r["holders"] if isinstance(h, dict) and OWNER.get(h.get("holder"))]
        if not kinds:
            continue
        seen.add(r["id"])
        text = read(r.get("file"))
        qs = owner_questions_of(text) if text is not None else None
        if qs is None or len(qs) != len(kinds):
            qs = [(k, None) for k in kinds]
        task = view["tasks"].get(r.get("ask")) or {}
        company = (task.get("to") or {}).get("company") or _company_of_file(r.get("file"))
        mark = settled.get(r["id"], {"all": None, "n": {}})
        for n, (kind, question) in enumerate(qs, 1):
            out.append({"id": f"{r['id']}#{n}", "deliver": r["id"], "n": n, "kind": kind, "ask": r.get("ask"),
                        "company": company, "who": (r.get("from") or {}).get("name") if isinstance(r.get("from"), dict) else None,
                        "title": task.get("title"), "text": question, "since": r.get("at"), "file": r.get("file"),
                        "settled": min((t for t in (mark["all"], mark["n"].get(n)) if t is not None), default=None)})
    return out


def waits(rows, view):
    """答え待ち（保留も含む）の頼みの並び。since は最後に答え待ちにした時刻。"""
    since, parked = {}, set()
    for r in rows:
        if r.get("kind") == "waiting" and r.get("id") and not isinstance(r.get("to"), str):
            since[r["id"]] = r.get("at")
            if r.get("parked"):
                parked.add(r["id"])
            else:
                parked.discard(r["id"])
    out = []
    for i, t in view["tasks"].items():
        if t["state"] != "waiting":
            continue
        out.append({"id": f"w:{i}", "kind": "waiting", "ask": i, "company": (t.get("to") or {}).get("company"),
                    "who": (t.get("to") or {}).get("name"), "title": t.get("title"), "text": t.get("why"),
                    "since": since.get(i, t.get("updated")), "parked": i in parked, "file": t.get("file")})
    return out


def kanban(text, path=None):
    """Markdown Kanban（VS Code の拡張 holooooo.markdown-kanban）の形の md からカードの並び。## が列、### がカード、カードの下の「- due:」
    「- tags: [a, b]」「- priority:」「- steps:」と「- [ ]」「- [x]」の行、``` で囲んだメモを読む。済の列（DONE_COLUMNS）のカードは done。"""
    cards, column, colno, card, fence = [], None, None, None, False
    for line in (text or "").splitlines():
        if FENCE.match(line):
            fence = not fence
            if card is not None:
                card["note"].append(line.strip())
            continue
        if fence:
            if card is not None:
                card["note"].append(line.strip())
            continue
        m = H2.match(line)
        if m:
            column, colno, card = m.group(1), (colno or 0) + 1, None
            continue
        m = H3.match(line)
        if m:
            card = {"title": m.group(1), "column": column, "colno": colno, "done": (column or "").strip() in DONE_COLUMNS, "due": None, "tags": [],
                    "priority": None, "steps": [], "note": []}
            cards.append(card)
            continue
        if card is None:
            continue
        m = STEP.match(line)
        if m:
            card["steps"].append([m.group(1) != " ", m.group(2)])
            continue
        m = FIELD.match(line)
        if m:
            key, value = m.group(1), m.group(2)
            if key == "due" and DATE.match(value):
                card["due"] = value
            elif key == "tags":
                card["tags"] = [x.strip() for x in value.strip("[]").split(",") if x.strip()]
            elif key == "priority" and value:
                card["priority"] = value
    out, seen = [], {}
    for c in cards:
        # id は列と題から作る（md の上の方にカードを足しても、ページで開いたカードがずれない）。同じ列に同じ題が在れば何枚目かを足す
        base = f"t:{path or '-'}#{c['column'] or ''}#{c['title']}"
        seen[base] = seen.get(base, 0) + 1
        done = sum(1 for s in c["steps"] if s[0])
        rest = next((s[1] for s in c["steps"] if not s[0]), None)
        out.append({"id": base if seen[base] == 1 else f"{base}#{seen[base]}", "kind": "card", "ask": None, "company": None, "who": None, "title": c["title"],
                    "text": rest, "since": None, "due": c["due"], "tags": c["tags"], "priority": c["priority"], "done": c["done"],
                    "steps": [done, len(c["steps"])] if c["steps"] else None, "checklist": c["steps"], "column": c["column"], "colno": c["colno"],
                    "file": path,
                    "note": "\n".join(x for x in c["note"] if not FENCE.match(x)).strip() or None})
    return out


def columns(text, path=None):
    """md の列（## の見出し。コードブロックの中は数えない）の並び [{"name", "file", "done", "no"}]。カードの無い列も出す（カンバンの見え方で
    空の列も md のとおりに並べるため）。no は md の中の何番目の列か（1 から）で、カードの colno と同じ数え方（同じ名前の列が 2 つ在っても分ける）。"""
    out, fence = [], False
    for line in (text or "").splitlines():
        if FENCE.match(line):
            fence = not fence
            continue
        m = None if fence else H2.match(line)
        if m:
            out.append({"name": m.group(1), "file": path, "done": m.group(1).strip() in DONE_COLUMNS, "no": len(out) + 1})
    return out


def card_asks(cards, view):
    """カード（親）と頼み（子）を結ぶ。カードの題・チェックリスト・メモに書かれた受付番号（全部か末尾の 6 文字。末尾で 2 件以上に当たる物は
    捨てる）を台帳の頼みに当て、その頼みから派生した頼み（--todo の木の子と続き）も同じカードに入れる。返すのは
    ({カードの id: [書かれた頼みの受付]}, {頼みの受付: ページに渡す形})。頼みは、カードに結んだ木の全部と、どのカードにも属さない
    動いている頼み（OPEN）。1 つの頼みが 2 枚のカードに書かれていれば、先に読んだカードに入れ、後のカードの書かれた頼みからは外す（木の親子は 1 つの親に揃える）。"""
    tasks = view["tasks"]
    below = lambda t: list(dict.fromkeys(t["children"] + t.get("follows", [])))   # --todo の木と同じく、子と続き（担当者にした頼み）
    by_tail = {}
    for i in tasks:
        by_tail.setdefault(i.rsplit("-", 1)[-1], []).append(i)
    refs, owner = {}, {}
    for c in cards:
        text = "\n".join([c.get("title") or "", *(s[1] for s in c.get("checklist") or []), c.get("note") or ""])
        got = []
        for m in REF.finditer(text):
            key = m.group(1)
            hit = [key] if key in tasks else by_tail.get(key, []) if len(key) == 6 else []
            if len(hit) == 1 and hit[0] not in got:
                got.append(hit[0])
        if got:
            refs[c["id"]] = got
        for root in got:
            stack = [root]
            while stack:
                i = stack.pop()
                if i in owner:
                    continue
                owner[i] = c["id"]
                stack += below(tasks[i])
    refs = {c: [i for i in got if owner[i] == c] for c, got in refs.items()}   # 先のカードに入った頼みは、後のカードに出さない
    refs = {c: got for c, got in refs.items() if got}
    out = {}
    for i, t in tasks.items():
        if i not in owner and t["state"] not in OPEN:
            continue
        out[i] = {"id": i, "title": t.get("title"), "state": t["state"], "company": (t.get("to") or {}).get("company"),
                  "who": (t.get("to") or {}).get("name"), "created": t.get("created"), "updated": t.get("updated"),
                  "closed": t.get("closed"), "children": below(t), "parent": t.get("parent"), "card": owner.get(i)}
    return refs, out


def done_events(rows, view, qs, now):
    """済んだ数の推移の材料: 直近 DONE_WEEKS 週に済んだ頼み（取り下げ・届かずは数えない）と、閉じた持ち主の問いの [{"at", "what"〔ask か settled〕, "company"}]。"""
    since = now - DONE_WEEKS * 7 * 86400
    out = [{"at": t["closed"], "what": "ask", "company": (t.get("to") or {}).get("company")}
           for t in view["tasks"].values() if t["state"] == "done" and t.get("closed") and t["closed"] >= since]
    out += [{"at": q["settled"], "what": "settled", "company": q["company"]} for q in qs if q["settled"] and q["settled"] >= since]
    return sorted(out, key=lambda x: x["at"])


def model(rows, view, cards, now, inboxes=(), notes=(), read=_read, cols=()):
    """ページに渡す JSON。items は開いている持ち主のターンの物（閉じていない問い・答え待ちの頼み）と、md のカードの全部（済の列も done で）。
    columns は md の列の並び（columns）で、ページのカンバンはこの順に列を並べる。asks はカードに結んだ頼みの木と、どのカードにも属さない
    動いている頼み（card_asks）で、カードの items の asks に、そのカードに書かれた頼みの受付を入れる。"""
    qs = questions(rows, view, read)
    items = [{**q, "tags": [], "due": None, "done": False} for q in qs if not q["settled"]]
    items += [{**w, "tags": [], "due": None, "done": False} for w in waits(rows, view)]
    refs, asks = card_asks(cards, view)
    items += [{**c, "asks": refs.get(c["id"], [])} for c in cards]
    return {"schema": SCHEMA, "made": now, "items": items, "columns": list(cols), "asks": asks, "done": done_events(rows, view, qs, now),
            "inboxes": [{"path": x, "company": company_of_inbox(x)} for x in inboxes], "notes": list(notes)}


def pick(qs, target):
    """--settle <受付>[#番号] の受付に当たる持ち主の問いの並び。受付は納品の受付か頼みの受付（どちらも末尾の 6 文字でもよい）。頼みの受付
    なら、その頼みの納品の全部の持ち主の問い。#番号は、その納品の持ち主の問いの何番目か（1 から）。"""
    key, _, n = target.partition("#")
    key = key.strip()
    if not key:
        return []

    def hit(i):
        return bool(i) and (i == key or i.endswith("-" + key))
    got = [q for q in qs if hit(q["deliver"])] or [q for q in qs if hit(q["ask"])]
    if n:
        got = [q for q in got if str(q["n"]) == n.strip()]
    return got


# ---- --board の待ち受けと --settle ----

PORT = 8790
APP = "works-dispatch-board"
POLL = 1.0       # 台帳と md の更新を見る間隔（秒）
MIN_GAP = 2.0    # 作り直しの最短の間隔（秒）。台帳の行が続けて書かれても、作り直しは 2 秒に 1 度まで
PING = 15        # ページへの空の知らせの間隔（秒）。つながりが切れたのを両側が知るため
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "templates", "board.html")
LOG = "~/.cache/works-dispatch/board.log"


def version():
    try:
        with open(os.path.join(HERE, "..", ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            return json.load(f).get("version")
    except (OSError, ValueError):
        return None


class Snapshot:
    """作った中身と版の数。作り直すのは見張りの糸だけで、ページの要求は出来た物を読むだけ（見る人の居ない間は作り直さず、印だけ付ける）。"""

    def __init__(self, starts, md, common_dir, now=time.time):
        self.starts, self.md, self.common_dir, self.now = starts, md, common_dir, now
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.body, self.version, self.sig, self.dirty, self.watching, self.clients, self.last = b"", 0, None, True, [], 0, 0.0

    def signature(self):
        out = []
        for p in self.watching or [os.path.join(x, deliver.LOG) for x in self.starts] + self.md:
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
            cards, cols, notes = [], [], []
            for p in self.md:
                try:
                    with open(p, encoding="utf-8") as f:
                        text = f.read()
                    cards += kanban(text, p)
                    cols += columns(text, p)
                except (OSError, UnicodeDecodeError) as e:
                    notes.append(f"板の md を読めない: {p}（{e}）")
            body = json.dumps(model(rows, view, cards, self.now(), inboxes, notes, cols=cols), ensure_ascii=False).encode("utf-8")
            with self.cond:
                self.watching = [os.path.join(x, deliver.LOG) for x in inboxes] + self.md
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

    def watch(self, stop):
        while not stop.wait(POLL):
            try:
                if self.signature() == self.sig:
                    continue
                if self.clients and time.monotonic() - self.last >= MIN_GAP:
                    self.build()
                elif not self.clients:
                    self.dirty = True
            except Exception as e:   # 見張りの糸は落とさない（台帳の読み方の誤りで止まると、ページが黙って古いままになる）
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
                                  json.dumps({"app": APP, "version": version(), "pid": os.getpid(), "cwd": os.getcwd(),
                                              "md": snap.md}, ensure_ascii=False).encode("utf-8"))
            if path == "/events":
                return self._events()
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


def _spawn(cwd, port, md):
    log = os.path.expanduser(LOG)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "dispatch.py"), "--board", "--port", str(port)] + [x for p in md for x in ("--md", p)]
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
        print(f"止めた: {cwd} が git でないので、台帳をたどる元の受付箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    port = a.port or PORT
    md = [os.path.abspath(os.path.expanduser(p)) for p in a.md or []]
    missing = [p for p in md if not os.path.isfile(p)]
    if missing:
        print(f"止めた: --md のファイルが無い: {'・'.join(missing)}")
        return 2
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
        if not _spawn(cwd, port, md):
            return 1
        print(f"裏で起動した: {url}（VS Code の Remote-SSH なら「ポート」のパネルで {port} を開く。入れ替えは --restart、止めるには "
              f"{url}health の pid を確かめて kill）")
        return 0
    snap = Snapshot([deliver.inbox_of(common)], md, ports.git.common_dir)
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


def settle(a, ports, cwd):
    """--settle。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受付箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    if not a.settle and not a.before:
        print("止めた: 閉じる問いの受付（納品か頼みの受付。何番目かは #番号）か、--before <日付> を付ける")
        return 2
    _, rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)
    view = ledger.build(rows)
    qs = questions(rows, view, read=lambda _: None)   # 閉じるのに問いの字は要らない（数だけ holders から）
    chosen = {}
    for target in a.settle or []:
        got = pick(qs, target)
        ids = {q["deliver"] for q in got}
        if len(ids) > 1:
            print(f"止めた: {target} に当たる納品が {len(ids)} 件ある（長い受付番号で渡す）: {'・'.join(sorted(ids))}")
            return 2
        if not got:
            print(f"止めた: {target} に当たる、持ち主が担当者の残った疑問が台帳に無い（納品か頼みの受付。何番目かは #番号）")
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
        chosen.update({q["id"]: q for q in qs if not q["settled"] and (q["since"] or 0) < cut})
    if not chosen:
        print("閉じる問いは無い")
        return 0
    groups = {}
    for q in chosen.values():
        groups.setdefault(q["deliver"], []).append(q)
    whole = {d: len(v) == sum(1 for q in qs if q["deliver"] == d) for d, v in groups.items()}
    if a.dry_run:
        for d, v in groups.items():
            print(f"閉じる: 納品 {d}（頼み {v[0]['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{q['n']}" for q in v)))
        print(f"全 {len(chosen)} 件")
        return 0
    here = deliver.inbox_of(common)
    sid = chat.session_of(ports.env)
    why = " ".join((a.text or "").split())
    for d, v in groups.items():
        place = os.path.dirname(v[0]["file"] or "")
        inbox = place if place and os.path.isfile(os.path.join(place, deliver.LOG)) else here
        row = {"id": deliver.new_id(ports.now()), "kind": SETTLED, "at": ports.now(), "deliver": d, "ask": v[0]["ask"],
               "n": None if whole[d] else sorted(q["n"] for q in v), "from": {"session": sid, "place": cwd}}
        if why:
            row["why"] = why
        deliver.log(inbox, row)
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（納品 {len(groups)} 件）。--board のページから消える")
    return 0
