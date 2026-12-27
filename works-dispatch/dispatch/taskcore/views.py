"""--board のページに渡す射影（設計 docs/specs/2026-12-05-goals-board-design.md の 5 と 10）。タスクの状態（A2A の語）・木の状態の繰り上げ・
目標と領域への割り振り・セクションの組み立て。I/O を持たず、時刻は引数の now だけを使う。HTTP の待ち受けは board.py と boardhttp.py、--settle は boardsettle.py。"""

import datetime
import os

from taskcore import goal as G
from taskcore import area as A
from taskcore import ledger, questions

SCHEMA = 6   # ページに渡す JSON の形の版（6: お知らせの受信箱の inbox。5: areas に動いているタスクの無い active の領域も出し、各々に last_done。4 は入力待ちのタスクの
             # questions の各々に id・deliver・n・since・at・after・forgot。3 は目標なしのタスク single をやめ、領域ごとの areas と領域の無い
             # unsorted。2 は設計 5 のセクション。1 は持ち主のタスクのカードと列）
TITLE_MAX = 80     # タスクの項目の短い題の字数
DONE_LIMIT = 50    # 「完了」のセクションに送る件数（全件数は total で送り、ページが「さらに」を出す）
DUE_DAYS = 7       # 「要対応」に出す持ち主の目標の期限（今日からこの日数以内か、過ぎた物）
PROMOTE_MIN = 3    # 「目標に上げるか」の候補にする、AI が追っている物に割り振ったタスクの数（多く出すと承認が形だけになる）
INBOX_DAYS = 7     # お知らせ（inbox）に送る出来事の古さの上限（日）。それより古い物は「要対応」と「完了」の表示とログで追う
INBOX_LIMIT = 200  # お知らせに送る件数の上限（新しい順。作業が多い日でもページに届く JSON を膨らませない）
GIST_MAX = 120     # お知らせの行に添える 1 行の字数（完了は結果報告の結論の 1 行、回答待ちは問いの字か待っている理由。問いは千字を超える物も在る）

# タスクの状態（A2A・MCP の語）
WORKING = "working"
INPUT_REQUIRED = "input_required"
COMPLETED = "completed"
CANCELED = "canceled"
FAILED = "failed"


INBOX = "/company/inbox/"                                              # /text が出してよいパスの目印


def files_of(rows):
    """タスク番号 → /text が出してよいファイルの並び [{"kind"〔ask か deliver〕, "id", "at", "path", "from", "to"〔行の from・to の名前〕}]（時刻の順、同じパスは 1 度）。出してよいのは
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
        out.setdefault(key, []).append({"kind": kind, "id": r.get("id"), "at": r.get("at"), "path": path,
                                        "from": _party(r.get("from")), "to": _party(r.get("to"))})
    return out


def _party(x):
    """ログの行の from・to の名前（本文のパネルの頭に「依頼元 → 宛先」として出す）。名前の無い形は None。"""
    name = x.get("name") if isinstance(x, dict) else None
    return name if isinstance(name, str) and name else None


def _received_place(r):
    """行 r でタスクを受けた作業場のパス。受けた行でなければ None。"""
    kind = r.get("kind")
    if kind == "ask" and isinstance(r.get("to"), dict) and r.get("status") != "failed":
        return r["to"].get("path")
    if kind == "handed" and isinstance(r.get("place"), str):
        return r["place"]
    if kind == "taken":
        to, by = r.get("to"), r.get("by")
        if isinstance(to, dict) and "ask" not in to and isinstance(by, dict) and isinstance(by.get("place"), str):
            return by["place"]
    return None


def _received(rows):
    """タスク → それを最後に受けた作業場 (時刻, パス)。見る行と条件は ledger.received_at と同じ 3 つ: 届いた ask の行（status が failed
    でない）の to.path、待ち受けが部署に渡した handed の行の place、部署の場所から --take でその場で受けた taken の行の by.place
    （to が受けた部署の名前で、by に打った場所が在る行。ledger._took_here と同じ条件）。retired の行の時刻と比べるので、時刻も持つ。"""
    out = {}
    for r in rows:
        i = r.get("id")
        if not i or isinstance(r.get("to"), str):   # 知らせの行は数えない
            continue
        place = _received_place(r)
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


def a2a(t, asking, gone, held=False):
    """タスクの状態（設計 5「タスクの状態」）。上から当てる: 回答待ちか、閉じていない持ち主の問いが在る（asking）→ 入力待ち。中止した・
    出したときに断られた（自分の状態 failed。打った会話がその場で知って打ち直す。A2A の REJECTED に当たり、「失敗」に出さない。タスク 2816d3）
    → 取り消し。結果報告が来たか回して閉じた → 完了。ただし、この 2 つでも、閉じていないリマインダーを持つ（held。ledger.held）なら作業中
    （--todo が開いていると見る物と同じ。設計 6 の 5）。受けた部署が結果報告せずに畳まれた（gone）→ 失敗。ほか → 作業中。"""
    if t["state"] == "waiting" or asking:
        return INPUT_REQUIRED
    if t["state"] in ("dropped", "failed"):
        return WORKING if held else CANCELED
    if t["state"] == "done":
        return WORKING if held else COMPLETED
    if gone:
        return FAILED
    return WORKING


def states(rows, view):
    """タスクごとの状態 {タスク番号: 状態}。タスクを受けた部署が畳まれたかは、タスクを最後に受けた作業場（_received。ask の to.path・handed の
    place・taken の by.place）を、retired の行の path と正規化したパスで照合し、受けた時刻より後に畳んだ行が在るかで見る。閉じていない持ち主の
    問いが在るかは questions.asking（--todo と同じ関数）で見る。"""
    got, gone = _received(rows), _retired(rows)
    asking = questions.asking(rows)
    out = {}
    for i, t in view["tasks"].items():
        at, place = got.get(i, (None, None))
        dead = place is not None and any(x > at for x in gone.get(place, ()))
        out[i] = a2a(t, i in asking, dead, ledger.held(view, t))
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
    """タスク → 割り振った目標の id（領域の割り振りにも使う。ties が taskcore/area.ties）。目標に結んだタスク（ties。taskcore/goal.links）が先で、
    そのタスクの木の下のタスクは、どの目標にも結んでいなければ同じ目標に入れる（子に自分の goal_link が在れば、子の方を使う）。結んだタスクは
    作った順に見る。"""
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

    def __init__(self, view, state, rolled, open_q, files, owner, area=None):
        self.tasks, self.state, self.rolled, self.open_q, self.files, self.owner = view["tasks"], state, rolled, open_q, files, owner
        self.area = area or {}   # タスク番号 → 領域の題

    def entry(self, i, children=()):
        """state は木の状態（札に出す）、own はタスクの自分の状態、below は木の下で完了・取り消しでないタスクの数（自分が完了・取り消しで、木の
        状態を繰り上げたときだけ。ほかは空）。area は割り振った領域の題（無ければ None）。問いは自分の状態が入力待ちのときだけ付ける
        （繰り上げた入力待ちの問いは、子の項目に付く）。"""
        t, own = self.tasks[i], self.state[i]
        state, below, _ = self.rolled[i]
        return {"id": i, "title": (t.get("title") or "")[:TITLE_MAX] or None, "state": state, "own": own, "below": below,
                "company": (t.get("to") or {}).get("company"), "updated": t.get("updated"), "closed": t.get("closed"),
                "questions": self.open_q.get(i, []) if own == INPUT_REQUIRED else [],
                "why": t.get("why") if t["state"] == "waiting" else None, "files": self.files.get(i, []),
                "area": self.area.get(i), "key": f"{i}:{state}", "children": list(children)}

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
    return {"id": gid, "title": g["title"], "summary": g["summary"], "done_when": g["done_when"], "source": g["source"], "status": g["status"],
            "momentum": g["momentum"], "momentum_note": g["momentum_note"], "due": g["due"], "order": g["order"],
            "created": g["created"], "closed": g["closed"], "latest_update": g["updates"][-1] if g["updates"] else None,
            "asks": asks.roots(gid), "children": [_goal_entry(goals, c, asks) for c in kids]}


def _day(text):
    try:
        return datetime.date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _inbox(tasks, state, tree, open_q, group, files, now, gist):
    """お知らせ（設計 docs/specs/2026-12-06-board-look-design.md の 10）: ページが 1 度だけ知らせる物と同じ、回答待ち（自分の状態）と完了（木の
    全部が終わった物）の出来事のうち、INBOX_DAYS 日より新しい物を新しい順に INBOX_LIMIT 件。各々 {"key", "kind"（input_required か completed）, "id",
    "title", "company", "at", "group"（目標の一番上の題か領域の題。無ければ None）, "note"（回答待ちは一番新しい開いた問いの字か待っている
    理由、完了は結果報告の結論の 1 行。どちらも空白を詰めて GIST_MAX 字まで。無ければ None）}。key は、同じ出来事なら作り直しても変わらない
    字で、ページが既読と済みを覚える鍵（回答待ちは一番新しい開いた問いの id を足すので、答えた後に届いた新しい問いは別のお知らせになる）。
    gist は結果報告のファイルのパス → 結論の 1 行（I/O は呼ぶ側。None なら添えない）。"""
    out = []
    for i, t in tasks.items():
        if state[i] == INPUT_REQUIRED:
            qs = open_q.get(i) or []
            at = qs[-1]["at"] if qs else t.get("updated")
            key = f"{i}:{INPUT_REQUIRED}:{qs[-1]['id'] if qs else 'wait'}"
            note = _cut(qs[-1]["text"] if qs else t.get("why"), GIST_MAX)
            kind = INPUT_REQUIRED
        elif tree[i][0] == COMPLETED:
            at, key, kind, note = tree[i][2], f"{i}:{COMPLETED}", COMPLETED, None
        else:
            continue
        if G.stamp(at) < now - INBOX_DAYS * 86400:
            continue
        out.append({"key": key, "kind": kind, "id": i, "title": (t.get("title") or "")[:TITLE_MAX] or None,
                    "company": (t.get("to") or {}).get("company"), "at": at, "group": group.get(i), "note": note})
    out.sort(key=lambda x: (-G.stamp(x["at"]), x["key"]))
    out = out[:INBOX_LIMIT]
    for x in out:
        if x["kind"] == COMPLETED and gist is not None:
            paths = [f["path"] for f in files.get(x["id"], []) if f["kind"] == "deliver"]
            x["note"] = _cut(gist(paths[-1]), GIST_MAX) if paths else None
    return out


def _cut(text, size):
    if not isinstance(text, str) or not text.strip():
        return None
    text = " ".join(text.split())
    return text if len(text) <= size else text[:size - 1] + "…"


def model(rows, view, now, owner_qs, inboxes=(), notes=(), gist=None):
    """ページに渡す JSON（設計 5 のセクション）。純関数で、時刻は now だけを使う。
    - turn（「要対応」）: asks は入力待ちのタスク（どの目標の物も、結ばれていない物も）、goals は期限が今日から DUE_DAYS 日以内か過ぎた
      開いている持ち主の目標（子の目標も）、promote は目標に上げる候補（source ai の開いている目標で、割り振ったタスクが PROMOTE_MIN 件以上。
      count に件数）。
    - goals（目標）: 開いている持ち主の目標（親の無い物）。子の目標と、結んだタスクの木を付ける。並びは order → due → 立てた順。
    - tracking（AI が追っている物）: 開いている source ai の目標（親の無い物）と件数。
    - areas（領域ごとのタスク。設計 10）: どの目標にも割り振られていないか、割り振った目標の一番上が閉じた（completed・retired）タスクの木の
      うち、木の状態（rollup）が完了・取り消しでないタスクを、ほかの完了・取り消しでないタスクの木（完了したタスクを挟んでも辿る）に入らない物を
      頭にして出す（自分は完了しても木の下が動いているタスクは、木の状態が完了でないので頭に出て、動いている下のタスクを木に付ける）。下の
      タスクは木で付け、1 つのタスクは 1 度だけ出す。頭のタスクの領域（taskcore/area.ties を木で下へ広げた物）で束ね、使っている（active）
      領域は頭が無くても全部、もう使わない（archived）領域は頭を持つ物だけを、領域の並び（order → 立てた順）で出す（毎日のレビューのような
      続けてやる仕事は、その日のタスクが済んでも領域の一覧から消えない。設計 10）。束の中は更新の新しい順。last_done は、その領域に
      割り振ったタスクのうち木の状態が完了・取り消しの物で一番遅く閉じた物（タスクの項目に閉じた時刻の at を足した物。無ければ None）。
    - unsorted（領域未設定）: 上の頭のうち、どの領域にも割り振られていない物（領域を必須にする前のタスク。直すのは --area-link）。
    - inbox（お知らせ）: 回答待ちと完了の出来事の新しい物（_inbox。gist は結果報告の結論の 1 行を読む手）。
    - done（完了）: 木の状態が完了・取り消しのタスク（木の全部が完了・取り消しになった物）と、completed・retired の目標。新しい順（タスクは木の中で
      一番遅く閉じた時刻）に DONE_LIMIT 件と、切る前の全件数（total）。
    入力待ちのタスクの questions は、閉じていない持ち主の問いの並び（届いた順）で、各々 {"id"（束の id。--settle に渡す）, "deliver", "n",
    "kind", "severity"（P0〜P2。束の一番重い段）, "text", "since"（束で一番早く届いた時刻）, "at"（この問いが届いた時刻）, "after", "forgot", "reply"（持ち主の答えを届ける先の「会社/名前」か None。questions._reply）}。after は、同じタスクに前に答えた
    （--settle）問いが在って、この問いがその後に届いた物なら前の問い {"id", "text", "settled"}（questions.answered_before）、forgot は、
    依頼元が結果報告の後に同じタスクを動かしたのに閉じていない疑い {"how", "what"（訳）, "id", "at"}（questions.forgotten。知らせるだけで閉じない）。
    ページは「要対応」のカードを問いごとに出し、頭は問いの字にする（同じタスクに続けて来た問いを、タスクの題で見分けられないため）。
    タスクの項目の state は木の状態で、自分の状態は own（入力待ちのタスクの turn の集めと、問いを付けるのは own で見る）。key（タスク番号と木の
    状態）は、ページが入力待ちと完了を 1 度だけ知らせるための鍵（設計 5「知らせ」）。"""
    d = _Derived(rows, view, owner_qs)
    tasks, goals, asks = d.tasks, d.goals, d.asks
    grouped = _grouped(tasks, d.tree, d.placed, d.area_of, asks, d.newest)
    by_area = _by_area(d.areas, grouped, _last_done(tasks, d.tree, d.area_of), asks, d.tree)
    tops = sorted((g for g in goals.values() if g["status"] in G.OPEN and not g["parent"]), key=G.sort_key)
    tracking = [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.AI]
    done = _done(tasks, d.tree, goals, asks)
    return {"schema": SCHEMA, "made": now, "turn": _turn(d, now),
            "goals": [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.OWNER],
            "tracking": {"count": len(tracking), "goals": tracking},
            "areas": by_area, "unsorted": grouped.get(None, []),
            "done": {"items": done[:DONE_LIMIT], "total": len(done)}, "inbox": d.inbox(now, gist),
            "inboxes": [{"path": x, "company": ledger.company_of_inbox(x)} for x in inboxes], "notes": list(notes)}


class _Derived:
    """model が行から導く物の束（タスクの状態・木・目標・領域・割り振り・問いと、それを引く _Asks）。"""

    def __init__(self, rows, view, owner_qs):
        qs = questions.questions(rows, view, owner_qs)
        self.rows, self.tasks = rows, view["tasks"]
        self.state = states(rows, view)
        self.tree = rollup(self.tasks, self.state)
        self.open_q = _open_questions(rows, qs)
        self.goals = G.project(rows)
        self.owner = assign(self.tasks, G.links(rows, self.goals))
        # 目標の木に出す割り振り: 割り振った目標の一番上が開いている物だけ。一番上が閉じた目標のタスクは木が出ないので、結ばれていない
        # タスクと同じに扱い、動いていれば領域ごとのタスクに出す（その下のタスクも、同じ木で一緒に出る）
        self.placed = {i: g for i, g in self.owner.items() if self.goals[G.top_of(self.goals, g)]["status"] in G.OPEN}
        self.areas = A.project(rows)
        self.area_of = assign(self.tasks, A.ties(rows, self.areas))
        self.files = files_of(rows)
        self.asks = _Asks(view, self.state, self.tree, self.open_q, self.files, self.placed,
                          {i: self.areas[a]["title"] for i, a in self.area_of.items()})

    def newest(self, i):
        """更新の新しい順に並べる鍵。"""
        return -(self.tasks[i].get("updated") or 0)

    def inbox(self, now, gist):
        """お知らせ（_inbox）。"""
        groups = _groups(self.tasks, self.goals, self.owner, self.areas, self.area_of)
        return _inbox(self.tasks, self.state, self.tree, self.open_q, groups, self.files, now, gist)


def _turn(d, now):
    """「要対応」: 入力待ちのタスク・期限の近い目標・目標に上げる候補。"""
    due = _due(d.goals, now)
    promote = _promote(d.goals, d.owner, d.asks)
    return {"asks": [d.asks.entry(i) for i in sorted((i for i in d.tasks if d.state[i] == INPUT_REQUIRED), key=d.newest)],
            "goals": [_goal_entry(d.goals, g["id"], d.asks) for g in sorted(due, key=lambda g: (g["due"], G.sort_key(g)))],
            "promote": promote}


def _open_questions(rows, qs):
    """タスク番号 → 閉じていない持ち主の問いの並び（届いた順。model の docstring の questions の形）。"""
    open_q, after, forgot = {}, questions.answered_before(qs), questions.forgotten(rows)
    for q in sorted(qs, key=lambda q: G.stamp(q["at"])):
        if not q["settled"]:
            open_q.setdefault(q["ask"], []).append({"id": q["id"], "deliver": q["deliver"], "n": q["n"], "kind": q["kind"],
                                                    "severity": q["severity"], "text": q["text"], "since": q["since"], "at": q["at"],
                                                    "after": after.get(q["id"]), "forgot": forgot.get(q["id"]),
                                                    "reply": (q.get("reply") or {}).get("wake")})
    return open_q


def _grouped(tasks, tree, placed, area_of, asks, newest):
    """領域の id（無ければ None）→ 目標の木に出ない、木の状態が完了・取り消しでないタスクの木の並び（ほかの動いている木の下に入らない物を頭にする）。"""
    live = sorted((i for i in tasks if i not in placed and tree[i][0] not in CLOSED), key=newest)
    under, stack = set(), [k for i in live for k in _below(tasks[i])]
    while stack:   # 動いている結ばれていないタスクの木（_Asks.tree が辿るのと同じ、結ばれていない下のタスク）に入る物。完了したタスクを挟んでも辿る
        k = stack.pop()
        if k in tasks and k not in placed and k not in under:
            under.add(k)
            stack.extend(_below(tasks[k]))
    grouped, seen = {}, set()
    for i in [i for i in live if i not in under] + live:   # 後ろの live は、互いの下に当たる輪で頭が無いときの逃げ（seen で 1 度だけ）
        if i not in seen:
            grouped.setdefault(area_of.get(i), []).append(asks.tree(i, None, seen))
    return grouped


def _last_done(tasks, tree, area_of):
    """領域の id → その領域で一番遅く閉じたタスク（木の状態が完了・取り消しの物）。"""
    last = {}
    for i in tasks:
        aid = area_of.get(i)
        if aid and tree[i][0] in CLOSED and (aid not in last or G.stamp(tree[i][2]) > G.stamp(tree[last[aid]][2])):
            last[aid] = i
    return last


def _by_area(areas, grouped, last, asks, tree):
    """領域のセクションの並び（使っている領域は全部、もう使わない領域は頭を持つ物だけ。領域の並びの順）。"""
    return [{"id": x["id"], "title": x["title"], "summary": x["summary"], "status": x["status"], "asks": grouped.get(x["id"], []),
             "last_done": {**asks.entry(last[x["id"]]), "at": tree[last[x["id"]]][2]} if x["id"] in last else None}
            for x in sorted(areas.values(), key=A.sort_key) if x["id"] in grouped or x["status"] == A.ACTIVE]


def _due(goals, now):
    """期限が今日から DUE_DAYS 日以内か過ぎた、開いている持ち主の目標（子の目標も）。"""
    today = datetime.date.fromtimestamp(now)
    return [g for g in goals.values() if g["source"] == G.OWNER and g["status"] in G.OPEN
            and _day(g["due"]) is not None and (_day(g["due"]) - today).days <= DUE_DAYS]


def _promote(goals, owner, asks):
    """目標に上げる候補（source ai の開いている目標で、割り振ったタスクが PROMOTE_MIN 件以上。count に件数）。"""
    count = {}
    for gid in owner.values():
        count[gid] = count.get(gid, 0) + 1
    return [{**_goal_entry(goals, g["id"], asks), "count": count.get(g["id"], 0)}
            for g in sorted(goals.values(), key=G.sort_key)
            if g["source"] == G.AI and g["status"] in G.OPEN and count.get(g["id"], 0) >= PROMOTE_MIN]


def _done(tasks, tree, goals, asks):
    """「完了」の並び: 木の状態が完了・取り消しのタスクと、閉じた目標。新しい順（切る前の全件）。"""
    done = [{"type": "ask", **asks.entry(i), "at": tree[i][2]} for i in tasks if tree[i][0] in CLOSED]
    done += [{"type": "goal", "id": g["id"], "title": g["title"], "source": g["source"], "status": g["status"], "parent": g["parent"],
              "due": g["due"], "closed": g["closed"], "at": g["closed"]} for g in goals.values() if g["status"] in G.CLOSED]
    done.sort(key=lambda x: -G.stamp(x["at"]))
    return done


def _groups(tasks, goals, owner, areas, area_of):
    """タスク番号 → お知らせの束ねの題（無ければ None）。"""
    # お知らせの束ね: 目標に結んだタスクはその目標の一番上の題、ほかは領域の題（閉じた目標でも、終わった仕事の束ねには目標の題を使う）
    group = {i: goals[G.top_of(goals, g)]["title"] for i, g in owner.items() if G.top_of(goals, g) in goals}
    return {i: group.get(i) or (areas[a]["title"] if (a := area_of.get(i)) in areas else None) for i in tasks}
