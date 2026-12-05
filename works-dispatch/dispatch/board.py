"""持ち主の TODO のダッシュボード（--board）と、持ち主の問いを閉じる印（--settle）。入口の dispatch.py から呼ぶ。決めた事と採らなかった案は docs/board.md。

中身（射影。保存せず毎回作り直す。model）: ログの行（目標の行 goal・goal_update・goal_link を含む。taskcore/goal）と、持ち主の問いを読む
結果報告のファイルから、設計 docs/specs/2026-12-05-goals-board-design.md の 5 のセクション（「要対応」「目標」「AI が追っている物」「目標なしのタスク」「完了」）を
作る。タスクの状態は A2A の語（working・input_required・completed・canceled・failed。a2a）で、ログの射影（taskcore/ledger）の状態と、
閉じていない持ち主の問い（結果報告の未解決の質問のうち担当者が owner:choose・owner:confirm で、種類 settled の行〔--settle〕で閉じていない物）と、
受けた部署を畳んだ retired の行から決める。自分が完了・取り消しでも、木の下（子と続き）に完了・取り消しでないタスクが在れば、
その状態を親に繰り上げた木の状態（rollup）を札とセクションに使う。正本はログだけで、md は読まない（持ち主 2026-12-05「todo.mdを使ってBIしてるの？」「使わないでほしい」）。

--board: 手元の機械の中だけで待ち受ける小さな HTTP サーバー（127.0.0.1）でページを出す。打った場所の会社の受信箱から --todo と
同じくログをたどる（todo.inboxes_from）。ログの更新を 1 秒ごとに見て、変われば作り直し、開いているページへ Server-Sent Events で
流す（ページは開き直さずに描き直す）。/text?id=<タスク番号> は、その番号のログの行の file に書かれたタスクの本文と結果報告だけを読んで返す
（files_of）。外へは何も送らない。同じポートで動いていれば URL を出して終わる。--detach は裏で起動して終わる。
--restart は動いている --board（ps でコマンドを確かめた物だけ）を止めてから起動し直す。

--settle <タスク番号>[#番号] … / --settle --before <日付>: 持ち主が担当者の未解決の質問を閉じた印（種類 settled の行）を、その結果報告の
置き場の受信箱のログに書く。--text に訳。ログは書き換えず、行を足すだけ。
"""

import datetime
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

import todo
from ports import chat
from nodes import deliver
from taskcore import ledger, remind
from taskcore import goal as G

SCHEMA = 2   # ページに渡す JSON の形の版（2: 設計 5 のセクション。1 は持ち主のタスクのカードと列）
SETTLED = "settled"   # ログの行の種類: 持ち主の未解決の質問を閉じた（--settle）
OWNER = {v: k.split(":", 1)[1] for k, v in deliver.OWNER_KEYS.items()}   # 見せる字（ログの holders）→ choose・confirm
OWNER.update({k: k.split(":", 1)[1] for k in deliver.OWNER_KEYS})       # 頭書きの値（owner:choose）もそのまま引く
TITLE_MAX = 80     # タスクの項目の短い題の字数
DONE_LIMIT = 50    # 「完了」のセクションに送る件数（全件数は total で送り、ページが「さらに」を出す）
DUE_DAYS = 7       # 「要対応」に出す持ち主の目標の期限（今日からこの日数以内か、過ぎた物）
PROMOTE_MIN = 3    # 「目標に上げるか」の候補にする、AI が追っている物に割り振ったタスクの数（多く出すと承認が形だけになる）


def company_of_inbox(inbox):
    """受信箱のパス（<clone>/.git/company/inbox）から会社の名前（clone のフォルダの名前）。"""
    return os.path.basename(os.path.dirname(deliver.common_of_inbox(inbox))) if inbox else None


def _company_of_file(path):
    """本文・要約のファイルのパスから会社の名前（受信箱のフォルダの上の clone の名前）。受信箱の中でなければ None。"""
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


def settled_of(rows):
    """種類 settled の行から {結果報告の番号: {"all": 時刻か None, "n": {番号: 時刻}}}。n の無い行は、その結果報告の持ち主の問いを全部閉じる。"""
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
    """結果報告の未解決の質問のうち、担当者が持ち主の物の並び（閉じた物も含む。各々に settled〔閉じた時刻か None〕）。1 つの結果報告の行が
    2 つのログに在っても 1 度だけ数える。問いの字は要約のファイルから読み（owner_questions_of）、読めないか数がログの holders と合わなければ None。"""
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


# ---- --board の射影（設計 docs/specs/2026-12-05-goals-board-design.md の 5） ----

# タスクの状態（A2A・MCP の語）
WORKING = "working"
INPUT_REQUIRED = "input_required"
COMPLETED = "completed"
CANCELED = "canceled"
FAILED = "failed"


INBOX = "/company/inbox/"                                              # /text が出してよいパスの目印


def files_of(rows):
    """タスク番号 → /text が出してよいファイルの並び [{"kind"〔ask か deliver〕, "id", "at", "path"}]（時刻の順、同じパスは 1 度）。出してよいのは
    ログの行の file だけ: タスクの行（知らせでない ask）の本文と、そのタスクへの結果報告の行（知らせでなく、届かなかった物でない deliver。鍵は
    ask の番号）の要約。ログの行が崩れていてもほかのファイルを出さないよう、.. を畳んだパスに /company/inbox/ を含む物だけを出す（--ask と
    --deliver は本文と要約をそこへ写す）。"""
    out, seen = {}, set()
    for r in rows:
        path = r.get("file")
        if isinstance(r.get("to"), str) or not isinstance(path, str) or INBOX not in os.path.normpath(path).replace(os.sep, "/"):
            continue
        if r.get("kind") == "ask" and r.get("id"):
            key, kind = r["id"], "ask"
        elif r.get("kind") == "deliver" and isinstance(r.get("ask"), str) and r["ask"] and r.get("status") != "failed":
            key, kind = r["ask"], "deliver"
        else:
            continue
        if (key, path) in seen:
            continue
        seen.add((key, path))
        out.setdefault(key, []).append({"kind": kind, "id": r.get("id"), "at": r.get("at"), "path": path})
    return out


def _received(rows):
    """タスク → それを最後に受けた作業場 (時刻, パス)。見る行と条件は ledger.received_at と同じ 3 つ: 届いた ask の行（status が failed
    でない）の to.path、待ち受けが部署に渡した handed の行の place、部署の場所から --take でその場で受けた taken の行の by.place
    （to が受けた部署の名前で、by に打った場所が在る行。ledger._took_here と同じ条件）。retired の行の時刻と比べるので、時刻も持つ。"""
    out = {}
    for r in rows:
        i, kind = r.get("id"), r.get("kind")
        if not i or isinstance(r.get("to"), str):   # 知らせの行は数えない
            continue
        place = None
        if kind == "ask" and isinstance(r.get("to"), dict) and r.get("status") != "failed":
            place = r["to"].get("path")
        elif kind == "handed" and isinstance(r.get("place"), str):
            place = r["place"]
        elif kind == "taken":
            to, by = r.get("to"), r.get("by")
            if isinstance(to, dict) and "ask" not in to and isinstance(by, dict) and isinstance(by.get("place"), str):
                place = by["place"]
        if place:
            out[i] = (G.stamp(r.get("at")), os.path.normpath(place))
    return out


def _retired(rows):
    """畳んだ部署の作業場 → 畳んだ時刻の並び。retired の行（--retire。retire.py が書く）の path が畳んだ部署の作業場で、status が kept
    の行は「畳まずに残した」行なので数えない。"""
    out = {}
    for r in rows:
        if r.get("kind") == "retired" and r.get("status") != "kept" and isinstance(r.get("path"), str) and r["path"]:
            out.setdefault(os.path.normpath(r["path"]), []).append(G.stamp(r.get("at")))
    return out


def a2a(t, asking, gone):
    """タスクの状態（設計 5「タスクの状態」）。上から当てる: 中止した → 取り消し。回答待ちか、閉じていない持ち主の問いが在る（asking）→
    入力待ち。結果報告が来たか回して閉じた → 完了。届かなかったか、受けた部署が結果報告せずに畳まれた（gone）→ 失敗。ほか → 作業中。"""
    if t["state"] == "dropped":
        return CANCELED
    if t["state"] == "waiting" or asking:
        return INPUT_REQUIRED
    if t["state"] == "done":
        return COMPLETED
    if t["state"] == "failed" or gone:
        return FAILED
    return WORKING


def states(rows, view, qs):
    """タスクごとの状態 {タスク番号: 状態}。タスクを受けた部署が畳まれたかは、タスクを最後に受けた作業場（_received。ask の to.path・handed の
    place・taken の by.place）を、retired の行の path と正規化したパスで照合し、受けた時刻より後に畳んだ行が在るかで見る。"""
    got, gone = _received(rows), _retired(rows)
    asking = {q["ask"] for q in qs if not q["settled"]}
    out = {}
    for i, t in view["tasks"].items():
        at, place = got.get(i, (None, None))
        dead = place is not None and any(x > at for x in gone.get(place, ()))
        out[i] = a2a(t, i in asking, dead)
    return out


def _below(t):
    """タスクの木の下（--todo の木と同じく、子と続き〔未解決の質問の担当者にしたタスク〕）。"""
    return list(dict.fromkeys(t["children"] + t.get("follows", [])))


CLOSED = (COMPLETED, CANCELED)
ROLLUP = (INPUT_REQUIRED, WORKING, FAILED)   # 木の下から親へ繰り上げる状態の順（先に在る物を出す）


def rollup(tasks, state):
    """木の状態（設計 5「木の状態」）{タスク番号: (状態, 木の下で完了・取り消しでないタスクの数 {状態: 件数}, 終わった時刻)}。自分の状態（state）が
    完了・取り消しでも、木の下（_below。子と続き。孫から先も、どの目標に割り振ったかによらず）に完了・取り消しでないタスクが在れば、その中の
    状態を ROLLUP の順（入力待ち → 作業中 → 失敗）で親の状態に繰り上げる。輪は 1 度たどったタスクで止める。完了・取り消しでないタスクは
    自分の状態のまま。終わった時刻は、木の全部が完了・取り消しのとき、木の中で一番遅く閉じた時刻（「完了」の並びの順に使う）。"""
    out = {}
    for i, t in tasks.items():
        own = state[i]
        if own not in CLOSED:
            out[i] = (own, {}, None)
            continue
        live, seen, stack = {}, {i}, _below(t)
        ended = [t.get("closed") or t.get("updated")]
        while stack:
            j = stack.pop()
            if j in seen or j not in tasks:
                continue
            seen.add(j)
            if state[j] in CLOSED:
                ended.append(tasks[j].get("closed") or tasks[j].get("updated"))
            else:
                live[state[j]] = live.get(state[j], 0) + 1
            stack.extend(_below(tasks[j]))
        if live:
            out[i] = (next(s for s in ROLLUP if s in live), live, None)
        else:
            out[i] = (own, {}, max((x for x in ended if x is not None), default=None))
    return out


def assign(tasks, ties):
    """タスク → 割り振った目標の id。目標に結んだタスク（ties。taskcore/goal.links）が先で、そのタスクの木の下のタスクは、どの目標にも結んでいなければ
    同じ目標に入れる（子に自分の goal_link が在れば、子の方を使う）。結んだタスクは作った順に見る。"""
    owner = {i: gid for i, gid in sorted(ties.items(), key=lambda kv: ((tasks.get(kv[0]) or {}).get("created") or 0, kv[0]))
             if i in tasks}
    for i, gid in list(owner.items()):
        stack = _below(tasks[i])
        while stack:
            j = stack.pop()
            if j in owner or j not in tasks:
                continue
            owner[j] = gid
            stack += _below(tasks[j])
    return owner


class _Asks:
    """タスクの項目を作る（状態・持ち主の問い・ファイル・木の下）。state はタスクの自分の状態、rolled は木の状態（rollup。メソッドの tree と別の名前）。"""

    def __init__(self, view, state, rolled, open_q, files, owner):
        self.tasks, self.state, self.rolled, self.open_q, self.files, self.owner = view["tasks"], state, rolled, open_q, files, owner

    def entry(self, i, children=()):
        """state は木の状態（札に出す）、own はタスクの自分の状態、below は木の下で完了・取り消しでないタスクの数（自分が完了・取り消しで、木の
        状態を繰り上げたときだけ。ほかは空）。問いは自分の状態が入力待ちのときだけ付ける（繰り上げた入力待ちの問いは、子の項目に付く）。"""
        t, own = self.tasks[i], self.state[i]
        state, below, _ = self.rolled[i]
        return {"id": i, "title": (t.get("title") or "")[:TITLE_MAX] or None, "state": state, "own": own, "below": below,
                "company": (t.get("to") or {}).get("company"), "updated": t.get("updated"), "closed": t.get("closed"),
                "questions": self.open_q.get(i, []) if own == INPUT_REQUIRED else [],
                "why": t.get("why") if t["state"] == "waiting" else None, "files": self.files.get(i, []),
                "key": f"{i}:{state}", "children": list(children)}

    def tree(self, i, gid, seen):
        """タスク i とその木の下のタスクのうち、同じ目標（gid。結ばれていない木なら None）に割り振った物。輪は seen で止める。"""
        seen.add(i)
        kids = [j for j in _below(self.tasks[i]) if j in self.tasks and self.owner.get(j) == gid and j not in seen]
        return self.entry(i, [self.tree(j, gid, seen) for j in kids if j not in seen])

    def roots(self, gid):
        """目標 gid のタスクの木の並び（結んだタスクのうち、同じ目標のほかのタスクの下に当たらない物。作った順）。"""
        mine = sorted((i for i, g in self.owner.items() if g == gid), key=lambda i: (self.tasks[i].get("created") or 0, i))
        kids = {k for i in mine for k in _below(self.tasks[i])}
        top = [i for i in mine if i not in kids] or mine   # 全部が互いの下に当たる輪なら、作った順に並べて seen で止める
        seen = set()
        return [self.tree(i, gid, seen) for i in top if i not in seen]


def _goal_entry(goals, gid, asks):
    g = goals[gid]
    kids = [] if g["parent"] else sorted(g["children"], key=lambda c: G.sort_key(goals[c]))
    return {"id": gid, "title": g["title"], "summary": g["summary"], "source": g["source"], "status": g["status"],
            "momentum": g["momentum"], "momentum_note": g["momentum_note"], "due": g["due"], "order": g["order"],
            "created": g["created"], "closed": g["closed"], "latest_update": g["updates"][-1] if g["updates"] else None,
            "asks": asks.roots(gid), "children": [_goal_entry(goals, c, asks) for c in kids]}


def _day(text):
    try:
        return datetime.date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def model(rows, view, now, inboxes=(), notes=(), read=_read):
    """ページに渡す JSON（設計 5 のセクション）。純関数で、時刻は now だけを使う。
    - turn（「要対応」）: asks は入力待ちのタスク（どの目標の物も、結ばれていない物も）、goals は期限が今日から DUE_DAYS 日以内か過ぎた
      開いている持ち主の目標（子の目標も）、promote は目標に上げる候補（source ai の開いている目標で、割り振ったタスクが PROMOTE_MIN 件以上。
      count に件数）。
    - goals（目標）: 開いている持ち主の目標（親の無い物）。子の目標と、結んだタスクの木を付ける。並びは order → due → 立てた順。
    - tracking（AI が追っている物）: 開いている source ai の目標（親の無い物）と件数。
    - single（目標なしのタスク）: どの目標にも割り振られていないか、割り振った目標の一番上が閉じた（completed・retired）タスクの木のうち、
      木の状態（rollup）が完了・取り消しでないタスクを、ほかの完了・取り消しでないタスクの木（完了したタスクを挟んでも辿る）に入らない物を頭に
      して出す（自分は完了しても木の下が動いているタスクは、木の状態が完了でないので頭に出て、動いている下のタスクを木に付ける）。下のタスクは
      木で付け、1 つのタスクは 1 度だけ出す。更新の新しい順。
    - done（完了）: 木の状態が完了・取り消しのタスク（木の全部が完了・取り消しになった物）と、completed・retired の目標。新しい順（タスクは木の中で
      一番遅く閉じた時刻）に DONE_LIMIT 件と、切る前の全件数（total）。
    タスクの項目の state は木の状態で、自分の状態は own（入力待ちのタスクの turn の集めと、問いを付けるのは own で見る）。key（タスク番号と木の
    状態）は、ページが入力待ちと完了を 1 度だけ知らせるための鍵（設計 5「知らせ」）。"""
    qs = questions(rows, view, read)
    tasks = view["tasks"]
    state = states(rows, view, qs)
    tree = rollup(tasks, state)
    open_q = {}
    for q in qs:
        if not q["settled"]:
            open_q.setdefault(q["ask"], []).append({"kind": q["kind"], "text": q["text"]})
    goals = G.project(rows)
    owner = assign(tasks, G.links(rows, goals))
    # 目標の木に出す割り振り: 割り振った目標の一番上が開いている物だけ。一番上が閉じた目標のタスクは木が出ないので、結ばれていない
    # タスクと同じに扱い、動いていれば「目標なしのタスク」に出す（その下のタスクも、同じ木で一緒に出る）
    placed = {i: g for i, g in owner.items() if goals[G.top_of(goals, g)]["status"] in G.OPEN}
    asks = _Asks(view, state, tree, open_q, files_of(rows), placed)
    newest = lambda i: -(tasks[i].get("updated") or 0)
    live = sorted((i for i in tasks if i not in placed and tree[i][0] not in CLOSED), key=newest)
    under, stack = set(), [k for i in live for k in _below(tasks[i])]
    while stack:   # 動いている結ばれていないタスクの木（_Asks.tree が辿るのと同じ、結ばれていない下のタスク）に入る物。完了したタスクを挟んでも辿る
        k = stack.pop()
        if k in tasks and k not in placed and k not in under:
            under.add(k)
            stack.extend(_below(tasks[k]))
    single, seen = [], set()
    for i in [i for i in live if i not in under] + live:   # 後ろの live は、互いの下に当たる輪で頭が無いときの逃げ（seen で 1 度だけ）
        if i not in seen:
            single.append(asks.tree(i, None, seen))
    tops = sorted((g for g in goals.values() if g["status"] in G.OPEN and not g["parent"]), key=G.sort_key)
    today = datetime.date.fromtimestamp(now)
    due = [g for g in goals.values() if g["source"] == G.OWNER and g["status"] in G.OPEN
           and _day(g["due"]) is not None and (_day(g["due"]) - today).days <= DUE_DAYS]
    count = {}
    for gid in owner.values():
        count[gid] = count.get(gid, 0) + 1
    promote = [{**_goal_entry(goals, g["id"], asks), "count": count.get(g["id"], 0)}
               for g in sorted(goals.values(), key=G.sort_key)
               if g["source"] == G.AI and g["status"] in G.OPEN and count.get(g["id"], 0) >= PROMOTE_MIN]
    tracking = [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.AI]
    done = [{"type": "ask", **asks.entry(i), "at": tree[i][2]} for i in tasks if tree[i][0] in CLOSED]
    done += [{"type": "goal", "id": g["id"], "title": g["title"], "source": g["source"], "status": g["status"], "parent": g["parent"],
              "due": g["due"], "closed": g["closed"], "at": g["closed"]} for g in goals.values() if g["status"] in G.CLOSED]
    done.sort(key=lambda x: -G.stamp(x["at"]))
    return {"schema": SCHEMA, "made": now,
            "turn": {"asks": [asks.entry(i) for i in sorted((i for i in tasks if state[i] == INPUT_REQUIRED), key=newest)],
                     "goals": [_goal_entry(goals, g["id"], asks) for g in sorted(due, key=lambda g: (g["due"], G.sort_key(g)))],
                     "promote": promote},
            "goals": [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.OWNER],
            "tracking": {"count": len(tracking), "goals": tracking},
            "single": single,
            "done": {"items": done[:DONE_LIMIT], "total": len(done)},
            "inboxes": [{"path": x, "company": company_of_inbox(x)} for x in inboxes], "notes": list(notes)}


def pick(qs, target):
    """--settle <タスク番号>[#番号] の番号に当たる持ち主の問いの並び。タスク番号は結果報告の番号かタスク番号（どちらも末尾の 6 文字でもよい）。タスク番号
    なら、そのタスクの結果報告の全部の持ち主の問い。#番号は、その結果報告の持ち主の問いの何番目か（1 から）。"""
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
POLL = 1.0       # ログの更新を見る間隔（秒）
MIN_GAP = 2.0    # 作り直しの最短の間隔（秒）。ログの行が続けて書かれても、作り直しは 2 秒に 1 度まで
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
        """/text: タスク番号のタスクの本文と結果報告の字の JSON（{"id", "texts": [{"kind", "id", "at", "path", "text"}]}）。読むのは、今のログの
        行の file に書かれたファイル（files_of）だけで、要求からパスは受け取らない。タスク番号がログに無いか、どのファイルも読めなければ None。"""
        self.fresh()
        with self.cond:
            files = list(self.files.get(receipt) or [])
        texts = [{**f, "text": t} for f in files if (t := _read(f["path"])) is not None]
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


def settle(a, ports, cwd):
    """--settle。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    if not a.settle and not a.before:
        print("止めた: 閉じる問いの番号（結果報告かタスク番号。何番目かは #番号）か、--before <日付> を付ける")
        return 2
    _, rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)
    view = ledger.build(rows)
    qs = questions(rows, view, read=lambda _: None)   # 閉じるのに問いの字は要らない（数だけ holders から）
    chosen = {}
    for target in a.settle or []:
        got = pick(qs, target)
        ids = {q["deliver"] for q in got}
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
    if not chosen:
        print("閉じる問いは無い")
        return 0
    groups = {}
    for q in chosen.values():
        groups.setdefault(q["deliver"], []).append(q)
    whole = {d: len(v) == sum(1 for q in qs if q["deliver"] == d) for d, v in groups.items()}
    if a.dry_run:
        for d, v in groups.items():
            print(f"閉じる: 結果報告 {d}（タスク {v[0]['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{q['n']}" for q in v)))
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
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（結果報告 {len(groups)} 件）。--board のページから消える")
    return 0
