"""--board のページに渡す射影（設計 docs/specs/2026-12-05-goals-board-design.md の 5 と 10）。タスクの状態（A2A の語）・木の状態の繰り上げ・
目標と領域への割り振り・セクションの組み立て。I/O を持たず、時刻は引数の now だけを使う。HTTP の待ち受けは board.py と boardhttp.py、--settle は boardsettle.py。"""

from __future__ import annotations

import dataclasses
import datetime
import os
import typing
from collections.abc import Callable, Container, Iterable, Mapping, Sequence

from taskcore import goal as G
from taskcore import area as A
from taskcore import ledger, logrow, logs, questions

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Area, FileRef, Goal, LedgerView, LogRow, Question, TaskView

Json = typing.Dict[str, typing.Any]   # ページに渡す JSON の物（形は model の docstring）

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


def files_of(rows: Iterable[LogRow]) -> dict[str, list[FileRef]]:
    """タスク番号 → /text が出してよいファイルの並び [{"kind"〔ask か deliver〕, "id", "at", "path", "from", "to"〔行の from・to の名前〕}]（時刻の順、同じパスは 1 度）。出してよいのは
    ログの行の file だけ: タスクの行（知らせでない ask）の本文と、そのタスクへの結果報告の行（知らせでなく、届かなかった物でない deliver。鍵は
    ask の番号）の要約。ログの行が崩れていてもほかのファイルを出さないよう、.. を畳んだパスに /company/inbox/ を含む物だけを出す（--ask と
    --deliver は本文と要約をそこへ写す）。"""
    out: dict[str, list[FileRef]] = {}
    seen: set[tuple[str, str]] = set()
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


def _party(x: object) -> str | None:
    """ログの行の from・to の名前（本文のパネルの頭に「依頼元 → 宛先」として出す）。名前の無い形は None。"""
    name = x.get("name") if isinstance(x, dict) else None
    return name if isinstance(name, str) and name else None


def _received_place(r: LogRow) -> str | None:
    """行 r でタスクを受けた作業場のパス。受けた行でなければ None。"""
    kind = r.get("kind")
    place = None
    if kind == "ask" and isinstance(r.get("to"), dict) and r.get("status") != "failed":
        place = r["to"].get("path")
    elif kind == "handed":
        place = r.get("place")
    elif kind == "taken" and logrow.took_here(r):
        place = r["by"]["place"]
    return place if isinstance(place, str) else None


def _received(rows: Iterable[LogRow]) -> dict[str, tuple[float, str]]:
    """タスク → それを最後に受けた作業場 (時刻, パス)。見る行と条件は ledger.received_at と同じ 3 つ: 届いた ask の行（status が failed
    でない）の to.path、待ち受けが部署に渡した handed の行の place、部署の場所から --take でその場で受けた taken の行の by.place
    （to が受けた部署の名前で、by に打った場所が在る行。logrow.took_here）。retired の行の時刻と比べるので、時刻も持つ。"""
    out: dict[str, tuple[float, str]] = {}
    for r in rows:
        i = r.get("id")
        if not i or isinstance(r.get("to"), str):   # 知らせの行は数えない
            continue
        place = _received_place(r)
        if place:
            out[i] = (G.stamp(r.get("at")), os.path.normpath(place))
    return out


def _retired(rows: Iterable[LogRow]) -> dict[str, list[float]]:
    """畳んだ部署の作業場 → 畳んだ時刻の並び。retired の行（--retire。retire.py が書く）の path が畳んだ部署の作業場で、status が kept
    の行は「畳まずに残した」行なので数えない。"""
    out: dict[str, list[float]] = {}
    for r in rows:
        if r.get("kind") == "retired" and r.get("status") != "kept" and isinstance(r.get("path"), str) and r["path"]:
            out.setdefault(os.path.normpath(r["path"]), []).append(G.stamp(r.get("at")))
    return out


def a2a(t: TaskView, asking: bool, gone: bool, held: bool = False) -> str:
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


def states(rows: Sequence[LogRow], view: LedgerView) -> dict[str, str]:
    """タスクごとの状態 {タスク番号: 状態}。タスクを受けた部署が畳まれたかは、タスクを最後に受けた作業場（_received。ask の to.path・handed の
    place・taken の by.place）を、retired の行の path と正規化したパスで照合し、受けた時刻より後に畳んだ行が在るかで見る。閉じていない持ち主の
    問いが在るかは questions.asking（--todo と同じ関数）で見る。"""
    got, gone = _received(rows), _retired(rows)
    asking = questions.asking(rows)
    out = {}
    for i, t in view["tasks"].items():
        at, place = got.get(i, (0, ""))
        dead = any(x > at for x in gone.get(place, ()))
        out[i] = a2a(t, i in asking, dead, ledger.held(view, t))
    return out


def _below(t: TaskView) -> list[str]:
    """タスクの木の下（--todo の木と同じく、子と続き〔未解決の質問の担当者にしたタスク〕）。"""
    return list(dict.fromkeys(t["children"] + t["follows"]))


CLOSED = (COMPLETED, CANCELED)
Rolled = typing.Tuple[str, typing.Dict[str, int], typing.Optional[float]]   # 木の状態（rollup）
ROLLUP = (INPUT_REQUIRED, WORKING, FAILED)   # 木の下から親へ繰り上げる状態の順（先に在る物を出す）


def rollup(tasks: Mapping[str, TaskView], state: Mapping[str, str]) -> dict[str, Rolled]:
    """木の状態（設計 5「木の状態」）{タスク番号: (状態, 木の下で完了・取り消しでないタスクの数 {状態: 件数}, 終わった時刻)}。自分の状態（state）が
    完了・取り消しでも、木の下（_below。子と続き。孫から先も、どの目標に割り振ったかによらず）に完了・取り消しでないタスクが在れば、その中の
    状態を ROLLUP の順（入力待ち → 作業中 → 失敗）で親の状態に繰り上げる。輪は 1 度たどったタスクで止める。完了・取り消しでないタスクは
    自分の状態のまま。終わった時刻は、木の全部が完了・取り消しのとき、木の中で一番遅く閉じた時刻（「完了」の並びの順に使う）。"""
    out: dict[str, Rolled] = {}
    for i, t in tasks.items():
        own = state[i]
        if own not in CLOSED:
            out[i] = (own, {}, None)
            continue
        live: dict[str, int] = {}
        seen, stack = {i}, _below(t)
        ended = [t["closed"] or t["updated"]]
        while stack:
            j = stack.pop()
            if j in seen or j not in tasks:
                continue
            seen.add(j)
            if state[j] in CLOSED:
                ended.append(tasks[j]["closed"] or tasks[j]["updated"])
            else:
                live[state[j]] = live.get(state[j], 0) + 1
            stack.extend(_below(tasks[j]))
        if live:
            out[i] = (next(s for s in ROLLUP if s in live), live, None)
        else:
            out[i] = (own, {}, max((x for x in ended if x is not None), default=None))
    return out


def assign(tasks: Mapping[str, TaskView], ties: Mapping[str, str]) -> dict[str, str]:
    """タスク → 割り振った目標の id（領域の割り振りにも使う。ties が taskcore/area.ties）。目標に結んだタスク（ties。taskcore/goal.links）が先で、
    そのタスクの木の下のタスクは、どの目標にも結んでいなければ同じ目標に入れる（子に自分の goal_link が在れば、子の方を使う）。結んだタスクは
    作った順に見る。"""
    owner = {i: ties[i] for i in sorted((i for i in ties if i in tasks), key=lambda i: (tasks[i]["created"] or 0, i))}
    for i, gid in list(owner.items()):
        stack = _below(tasks[i])
        while stack:
            j = stack.pop()
            if j in owner or j not in tasks:
                continue
            owner[j] = gid
            stack += _below(tasks[j])
    return owner


@dataclasses.dataclass(frozen=True)
class _Facts:
    """タスクの項目に載せる、タスク番号ごとの事実: 自分の状態・木の状態（rollup）・閉じていない持ち主の問い・本文と要約のファイル・領域の題。"""

    state: Mapping[str, str]
    tree: Mapping[str, Rolled]
    open_q: Mapping[str, list[Json]]
    files: Mapping[str, list[FileRef]]
    area: Mapping[str, str | None]


class _Asks:
    """タスクの項目を作る（状態・持ち主の問い・ファイル・木の下）。owner はタスクを割り振った目標で、木を同じ目標の中だけでたどるのに使う。"""

    def __init__(self, tasks: Mapping[str, TaskView], owner: Mapping[str, str], facts: _Facts) -> None:
        self.tasks, self.owner, self.facts = tasks, owner, facts

    def entry(self, i: str, children: Iterable[Json] = ()) -> Json:
        """state は木の状態（札に出す）、own はタスクの自分の状態、below は木の下で完了・取り消しでないタスクの数（自分が完了・取り消しで、木の
        状態を繰り上げたときだけ。ほかは空）。area は割り振った領域の題（無ければ None）。問いは自分の状態が入力待ちのときだけ付ける
        （繰り上げた入力待ちの問いは、子の項目に付く）。"""
        t, facts = self.tasks[i], self.facts
        own = facts.state[i]
        state, below, _ = facts.tree[i]
        return {"id": i, "title": (t["title"] or "")[:TITLE_MAX] or None, "state": state, "own": own, "below": below,
                "company": t["to"]["company"], "updated": t["updated"], "closed": t["closed"],
                "questions": facts.open_q.get(i, []) if own == INPUT_REQUIRED else [],
                "why": t["why"] if t["state"] == "waiting" else None, "files": facts.files.get(i, []),
                "area": facts.area.get(i), "key": f"{i}:{state}", "children": list(children)}

    def tree(self, i: str, gid: str | None, seen: set[str]) -> Json:
        """タスク i とその木の下のタスクのうち、同じ目標（gid。結ばれていない木なら None）に割り振った物。輪は seen で止める。"""
        seen.add(i)
        kids = [j for j in _below(self.tasks[i]) if j in self.tasks and self.owner.get(j) == gid and j not in seen]
        return self.entry(i, [self.tree(j, gid, seen) for j in kids if j not in seen])

    def roots(self, gid: str) -> list[Json]:
        """目標 gid のタスクの木の並び（結んだタスクのうち、同じ目標のほかのタスクの下に当たらない物。作った順）。"""
        mine = sorted((i for i, g in self.owner.items() if g == gid), key=lambda i: (self.tasks[i]["created"] or 0, i))
        kids = {k for i in mine for k in _below(self.tasks[i])}
        top = [i for i in mine if i not in kids] or mine   # 全部が互いの下に当たる輪なら、作った順に並べて seen で止める
        seen: set[str] = set()
        return [self.tree(i, gid, seen) for i in top if i not in seen]


def _goal_entry(goals: Mapping[str, Goal], gid: str, asks: _Asks) -> Json:
    g = goals[gid]
    kids = [] if g["parent"] else sorted(g["children"], key=lambda c: G.sort_key(goals[c]))
    return {"id": gid, "title": g["title"], "summary": g["summary"], "done_when": g["done_when"], "source": g["source"], "status": g["status"],
            "momentum": g["momentum"], "momentum_note": g["momentum_note"], "due": g["due"], "order": g["order"],
            "created": g["created"], "closed": g["closed"], "latest_update": g["updates"][-1] if g["updates"] else None,
            "asks": asks.roots(gid), "children": [_goal_entry(goals, c, asks) for c in kids]}


def _day(text: object) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _cut(text: object, size: int) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    text = " ".join(text.split())
    return text if len(text) <= size else text[:size - 1] + "…"


@dataclasses.dataclass(frozen=True)
class Reader:
    """結果報告の要約のファイルを読む手（I/O は呼ぶ側が持つ）。どちらもファイルのパスを受け、owner_qs は持ち主の未解決の質問の並び、gist は結論の 1 行を
    返す（読めなければ None）。"""

    owner_qs: questions.OwnerQuestions
    gist: Callable[[str], str | None]


@dataclasses.dataclass(frozen=True)
class _Event:
    """お知らせに載せる出来事。at は起きた時刻、kind は INPUT_REQUIRED か COMPLETED、key は既読を覚える鍵（_Derived.inbox に書く）、note は添える 1 行。"""

    at: typing.Any
    kind: str
    key: str
    note: str | None = None


@dataclasses.dataclass(frozen=True)
class Origin:
    """射影の出どころとしてページにそのまま出す物: 読んだ受信箱のパスと、読んだときの注記。"""

    inboxes: Iterable[str] = ()
    notes: Iterable[str] = ()


def model(rows: Sequence[LogRow], view: LedgerView, now: float, reader: Reader, origin: Origin = Origin()) -> Json:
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
    - inbox（お知らせ）: 回答待ちと完了の出来事の新しい物（_Derived.inbox）。
    - done（完了）: 木の状態が完了・取り消しのタスク（木の全部が完了・取り消しになった物）と、completed・retired の目標。新しい順（タスクは木の中で
      一番遅く閉じた時刻）に DONE_LIMIT 件と、切る前の全件数（total）。
    入力待ちのタスクの questions は、閉じていない持ち主の問いの並び（届いた順）で、各々 {"id"（束の id。--settle に渡す）, "deliver", "n",
    "kind", "severity"（P0〜P2。束の一番重い段）, "text", "since"（束で一番早く届いた時刻）, "at"（この問いが届いた時刻）, "after", "forgot", "reply"（持ち主の答えを届ける先の「会社/名前」か None。questions._reply）}。after は、同じタスクに前に答えた
    （--settle）問いが在って、この問いがその後に届いた物なら前の問い {"id", "text", "settled"}（questions.answered_before）、forgot は、
    依頼元が結果報告の後に同じタスクを動かしたのに閉じていない疑い {"how", "what"（訳）, "id", "at"}（questions.forgotten。知らせるだけで閉じない）。
    ページは「要対応」のカードを問いごとに出し、頭は問いの字にする（同じタスクに続けて来た問いを、タスクの題で見分けられないため）。
    タスクの項目の state は木の状態で、自分の状態は own（入力待ちのタスクの turn の集めと、問いを付けるのは own で見る）。key（タスク番号と木の
    状態）は、ページが入力待ちと完了を 1 度だけ知らせるための鍵（設計 5「知らせ」）。"""
    d = _Derived(rows, view, reader.owner_qs)
    tasks, goals, asks = d.tasks, d.goals, d.asks
    grouped = d.grouped()
    by_area = _by_area(d.areas, grouped, _last_done(tasks, d.tree, d.area_of), asks, d.tree)
    tops = sorted((g for g in goals.values() if g["status"] in G.OPEN and not g["parent"]), key=G.sort_key)
    tracking = [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.AI]
    done = _done(tasks, d.tree, goals, asks)
    return {"schema": SCHEMA, "made": now, "turn": _turn(d, now),
            "goals": [_goal_entry(goals, g["id"], asks) for g in tops if g["source"] == G.OWNER],
            "tracking": {"count": len(tracking), "goals": tracking},
            "areas": by_area, "unsorted": grouped.get(None, []),
            "done": {"items": done[:DONE_LIMIT], "total": len(done)}, "inbox": d.inbox(now, reader.gist),
            "inboxes": [{"path": x, "company": logs.company_of_inbox(x)} for x in origin.inboxes], "notes": list(origin.notes)}


class _Derived:
    """model が行から導く物の束（タスクの状態・木・目標・領域・割り振り・問いと、それを引く _Asks）。"""

    def __init__(self, rows: Sequence[LogRow], view: LedgerView, owner_qs: questions.OwnerQuestions) -> None:
        qs = questions.questions(rows, view, owner_qs)
        self.tasks = view["tasks"]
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
        facts = _Facts(self.state, self.tree, self.open_q, self.files, {i: self.areas[a]["title"] for i, a in self.area_of.items()})
        self.asks = _Asks(self.tasks, self.placed, facts)

    def newest(self, i: str) -> float:
        """更新の新しい順に並べる鍵。"""
        return -(self.tasks[i]["updated"] or 0)

    def _event(self, i: str) -> _Event | None:
        """タスク i の、お知らせに載せる出来事。回答待ちでも完了でもなければ None。"""
        if self.state[i] == INPUT_REQUIRED:
            qs, t = self.open_q.get(i) or [], self.tasks[i]
            return _Event(qs[-1]["at"] if qs else t["updated"], INPUT_REQUIRED, f"{i}:{INPUT_REQUIRED}:{qs[-1]['id'] if qs else 'wait'}",
                          _cut(qs[-1]["text"] if qs else t["why"], GIST_MAX))
        if self.tree[i][0] == COMPLETED:
            return _Event(self.tree[i][2], COMPLETED, f"{i}:{COMPLETED}")
        return None

    def inbox(self, now: float, gist: Callable[[str], str | None]) -> list[Json]:
        """お知らせ（設計 docs/specs/2026-12-06-board-look-design.md の 10）: ページが 1 度だけ知らせる物と同じ、回答待ち（自分の状態）と完了（木の
        全部が終わった物）の出来事のうち、INBOX_DAYS 日より新しい物を新しい順に INBOX_LIMIT 件。各々 {"key", "kind"（input_required か completed）, "id",
        "title", "company", "at", "group"（目標の一番上の題か領域の題。無ければ None）, "note"（回答待ちは一番新しい開いた問いの字か待っている
        理由、完了は結果報告の結論の 1 行。どちらも空白を詰めて GIST_MAX 字まで。無ければ None）}。key は、同じ出来事なら作り直しても変わらない
        字で、ページが既読と済みを覚える鍵（回答待ちは一番新しい開いた問いの id を足すので、答えた後に届いた新しい問いは別のお知らせになる）。
        gist は結果報告のファイルのパス → 結論の 1 行（I/O は呼ぶ側）。"""
        group = _groups(self.tasks, self.goals, self.owner, self.areas, self.area_of)
        out: list[Json] = []
        for i, t in self.tasks.items():
            e = self._event(i)
            if e is None or G.stamp(e.at) < now - INBOX_DAYS * 86400:
                continue
            out.append({"key": e.key, "kind": e.kind, "id": i, "title": (t["title"] or "")[:TITLE_MAX] or None,
                        "company": t["to"]["company"], "at": e.at, "group": group.get(i), "note": e.note})
        out.sort(key=lambda x: (-G.stamp(x["at"]), x["key"]))
        out = out[:INBOX_LIMIT]
        for x in out:
            if x["kind"] == COMPLETED:
                paths = [f["path"] for f in self.files.get(x["id"], []) if f["kind"] == "deliver"]
                x["note"] = _cut(gist(paths[-1]), GIST_MAX) if paths else None
        return out

    def grouped(self) -> dict[str | None, list[Json]]:
        """領域の id（無ければ None）→ 目標の木に出ない、木の状態が完了・取り消しでないタスクの木の並び（ほかの動いている木の下に入らない物を頭にする）。"""
        tasks, placed = self.tasks, self.placed
        live = sorted((i for i in tasks if i not in placed and self.tree[i][0] not in CLOSED), key=self.newest)
        under = _unplaced_below(tasks, placed, live)
        grouped: dict[str | None, list[Json]] = {}
        seen: set[str] = set()
        for i in [i for i in live if i not in under] + live:   # 後ろの live は、互いの下に当たる輪で頭が無いときの逃げ（seen で 1 度だけ）
            if i not in seen:
                grouped.setdefault(self.area_of.get(i), []).append(self.asks.tree(i, None, seen))
        return grouped


def _unplaced_below(tasks: Mapping[str, TaskView], placed: Container[str], live: Iterable[str]) -> set[str]:
    """動いている結ばれていないタスク live の木（_Asks.tree が辿るのと同じ、結ばれていない下のタスク）に入る物。完了したタスクを挟んでも辿る。"""
    under: set[str] = set()
    stack = [k for i in live for k in _below(tasks[i])]
    while stack:
        k = stack.pop()
        if k in tasks and k not in placed and k not in under:
            under.add(k)
            stack.extend(_below(tasks[k]))
    return under


def _turn(d: _Derived, now: float) -> Json:
    """「要対応」: 入力待ちのタスク・期限の近い目標・目標に上げる候補。"""
    due = _due(d.goals, now)
    promote = _promote(d.goals, d.owner, d.asks)
    return {"asks": [d.asks.entry(i) for i in sorted((i for i in d.tasks if d.state[i] == INPUT_REQUIRED), key=d.newest)],
            "goals": [_goal_entry(d.goals, g["id"], d.asks) for g in sorted(due, key=lambda g: (g["due"] or "", G.sort_key(g)))],
            "promote": promote}


def _open_questions(rows: Sequence[LogRow], qs: Sequence[Question]) -> dict[str, list[Json]]:
    """タスク番号 → 閉じていない持ち主の問いの並び（届いた順。model の docstring の questions の形）。"""
    open_q: dict[str, list[Json]] = {}
    after, forgot = questions.answered_before(qs), questions.forgotten(rows)
    for q in sorted(qs, key=lambda q: G.stamp(q["at"])):
        if not q["settled"]:
            open_q.setdefault(q["ask"] or "", []).append({"id": q["id"], "deliver": q["deliver"], "n": q["n"], "kind": q["kind"],
                                                    "severity": q["severity"], "text": q["text"], "since": q["since"], "at": q["at"],
                                                    "after": after.get(q["id"]), "forgot": forgot.get(q["id"]),
                                                    "reply": q["reply"]["wake"]})
    return open_q


def _last_done(tasks: Iterable[str], tree: Mapping[str, Rolled], area_of: Mapping[str, str]) -> dict[str, str]:
    """領域の id → その領域で一番遅く閉じたタスク（木の状態が完了・取り消しの物）。"""
    last: dict[str, str] = {}
    for i in tasks:
        aid = area_of.get(i)
        if aid and tree[i][0] in CLOSED and (aid not in last or G.stamp(tree[i][2]) > G.stamp(tree[last[aid]][2])):
            last[aid] = i
    return last


def _by_area(areas: Mapping[str, Area], grouped: Mapping[str | None, list[Json]], last: Mapping[str, str], asks: _Asks,
             tree: Mapping[str, Rolled]) -> list[Json]:
    """領域のセクションの並び（使っている領域は全部、もう使わない領域は頭を持つ物だけ。領域の並びの順）。"""
    return [{"id": x["id"], "title": x["title"], "summary": x["summary"], "status": x["status"], "asks": grouped.get(x["id"], []),
             "last_done": {**asks.entry(last[x["id"]]), "at": tree[last[x["id"]]][2]} if x["id"] in last else None}
            for x in sorted(areas.values(), key=A.sort_key) if x["id"] in grouped or x["status"] == A.ACTIVE]


def _due(goals: Mapping[str, Goal], now: float) -> list[Goal]:
    """期限が今日から DUE_DAYS 日以内か過ぎた、開いている持ち主の目標（子の目標も）。"""
    today = datetime.date.fromtimestamp(now)
    return [g for g in goals.values() if g["source"] == G.OWNER and g["status"] in G.OPEN
            and (day := _day(g["due"])) is not None and (day - today).days <= DUE_DAYS]


def _promote(goals: Mapping[str, Goal], owner: Mapping[str, str], asks: _Asks) -> list[Json]:
    """目標に上げる候補（source ai の開いている目標で、割り振ったタスクが PROMOTE_MIN 件以上。count に件数）。"""
    count: dict[str, int] = {}
    for gid in owner.values():
        count[gid] = count.get(gid, 0) + 1
    return [{**_goal_entry(goals, g["id"], asks), "count": count.get(g["id"], 0)}
            for g in sorted(goals.values(), key=G.sort_key)
            if g["source"] == G.AI and g["status"] in G.OPEN and count.get(g["id"], 0) >= PROMOTE_MIN]


def _done(tasks: Iterable[str], tree: Mapping[str, Rolled], goals: Mapping[str, Goal], asks: _Asks) -> list[Json]:
    """「完了」の並び: 木の状態が完了・取り消しのタスクと、閉じた目標。新しい順（切る前の全件）。"""
    done = [{"type": "ask", **asks.entry(i), "at": tree[i][2]} for i in tasks if tree[i][0] in CLOSED]
    done += [{"type": "goal", "id": g["id"], "title": g["title"], "source": g["source"], "status": g["status"], "parent": g["parent"],
              "due": g["due"], "closed": g["closed"], "at": g["closed"]} for g in goals.values() if g["status"] in G.CLOSED]
    done.sort(key=lambda x: -G.stamp(x["at"]))
    return done


def _groups(tasks: Iterable[str], goals: Mapping[str, Goal], owner: Mapping[str, str], areas: Mapping[str, Area],
            area_of: Mapping[str, str]) -> dict[str, str | None]:
    """タスク番号 → お知らせの束ねの題（無ければ None）。"""
    # お知らせの束ね: 目標に結んだタスクはその目標の一番上の題、ほかは領域の題（閉じた目標でも、終わった仕事の束ねには目標の題を使う）
    group = {i: goals[G.top_of(goals, g)]["title"] for i, g in owner.items() if G.top_of(goals, g) in goals}
    return {i: group.get(i) or (areas[a]["title"] if (a := area_of.get(i, "")) in areas else None) for i in tasks}
