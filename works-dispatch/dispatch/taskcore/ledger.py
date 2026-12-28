#!/usr/bin/env python3
"""ledger ノード: 受信箱のログ（log.jsonl の行。会社をまたいで足し合わせた物）から、タスクの木と、タスクごとの今の状態を組み立てる射影。
外には書かない。

正本はログの行で、ここが作る物（タスクの木と状態）は保存しない。開くたびにログを頭から読み直して作る（Fowler の Complete Rebuild、
Marten の Live の射影）。行の形・種類・つなぎ方の決まりは docs/ledger.md。

- タスク: kind ask の行の id（タスク番号）。同じタスク番号の行が 2 つの会社のログに在ることがある（頼んだ会社と受けた会社）ので、id で 1 つにまとめる。
- 状態: タスクごとに、状態を変える行を時刻の順に当て、最後に当たった物（Linear の "based on the last emitted activity" と同じ考え）。
  完了・中止・回した（forwarded）は終わりで、後の行で戻さない。状態の名前と、JSCalendar の Task の progress への対応は STATES。
- 親: タスクの行の cause（そのタスクを打った場所が、そのとき受けていたタスク。Marten・KurrentDB の causation id）、--forward で回した
  forwarded の行（回した元が親）。cause のフィールドの無い古い行は、打った場所と名前が同じ部署が、その時より前に最後に受けたタスクを親と見る
  （wake_knot.open_children と同じ見分け。parent_by は inferred）。タスクの行の causes（束の合図で回したタスク）のタスクにも子として並べる
  （木の親は cause の 1 つのまま）。
- 続き: 結果報告の未解決の質問の担当者がタスク番号なら、そのタスクを続き（follows）に結ぶ。リマインダーの番号なら、リマインダーの続き
  （reminders。タスクの木には入れない）に結ぶ。担当者が部署や持ち主の物は questions に残すだけで、開いている物には数えない（閉じる行が
  ログに無いため）。
- 開いているか（open）: 自分が終わっていないか、子か続きのどれかが開いているか、続きのリマインダーが閉じていない。届かなかったタスク（failed）は、打った会話がその場で
  知るので、開いている物に数えない。
- 取り（lease）: claim の行から、タスクを期限つきで受け持つ取り手（taskcore/claim.lease_of）。期限の切れた物も残し、生きているかは読む側が
  今の時刻と比べる。閉じたタスク（states.is_open が偽）は持たない。横取りを防ぐ assignee は、そのタスク番号の最初の ask の行の物だけ。
- 段: ログの行は logrow.parse で型の決まった値（Row）に 1 度だけ読み、組み立ての間はタスクを Task で持ち、読む側に渡す辞書の形には出口の
  _view でだけ直す。
"""

from __future__ import annotations

import dataclasses
import os
import re
import typing
from collections.abc import Callable, Container, Iterable, Mapping, Sequence

from taskcore import claim, logrow, questions, states
from taskcore.logrow import KINDS, subject  # noqa: F401  行の語彙から分けた名前を、呼ぶ側のため読み直して出す
from taskcore.logs import (  # noqa: F401  ログの置き場から分けた名前を、呼ぶ側のため読み直して出す
    INBOX, LOG, WATCH_KINDS, WATCH_LOG, common_of_inbox, company_of_inbox, inbox_of, inboxes_in, merge, places_in)

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.viewtypes import ForwardedMark, Lease, LedgerView, LogRow, Reminder, TaskView
    from taskcore.wordtypes import AskStatus, ParentBy, TaskState

SCHEMA = 1

# タスクの状態。値は (画面の字, JSCalendar〔RFC 8984〕の Task の progress)
STATES: dict[TaskState, tuple[str, str]] = {
    "queued": ("順番待ち", "needs-action"),
    "working": ("進行中", "in-process"),
    "waiting": ("回答待ち", "in-process"),
    "done": ("完了", "completed"),
    "dropped": ("中止", "cancelled"),
    "failed": ("失敗", "failed"),
}
FINAL = states.FINAL   # 閉じた自分の状態（taskcore/states）
# 前の画面の字（2026-12-06 に用語集 docs/glossary.md の語へ替えた。前の字で打った --state も通す）
OLD_STATE_WORDS: dict[str, TaskState] = {"動いている": "working", "答え待ち": "waiting", "済": "done", "取り下げ": "dropped", "届かず": "failed"}

SHORT_ID = re.compile(r"(?<![0-9a-f-])[0-9a-f]{6}(?![0-9a-f])")


def closed_ids(records: Iterable[LogRow]) -> set[AskId]:
    """ログの行から、閉じたタスク番号の集まり（states.closing が閉じると答える行の在る物。本物の結果報告・依頼元の待ち受けへの結果報告の知らせ・
    回して閉じた〔forwarded〕・中止した〔withdrawn〕。引き継ぎで写し直した行は数えない）。"""
    return {shut[0] for r in records if (shut := states.closing(r)) is not None}


def open_asks(records: Sequence[LogRow], held: Container[AskId] = ()) -> list[LogRow]:
    """ログの行（会社をまたいで足し合わせた物）から、まだ閉じていないタスクの並び（積んだ順）。タスクは kind ask の行（status が sent か
    queued。同じタスク番号が頼み直されたら後の行）。閉じたと見るのは closed_ids と同じ行（states.closing）。
    held は部署が今受けていて結果報告していないタスク番号の並び（部署の属性 company.ask）で、status が failed の行の
    タスクも、ここに在れば数える（部署が持つかは属性が正。最初の頼みだけ。頼み直しが断られた failed の行は、元の頼みの行を替えない）。後継へ移ったタスク（inherited の
    行）は、返す行の宛先 to を後継に読み替える。"""
    asks: dict[AskId, LogRow] = {}
    for r in records:
        i = r.get("id")
        if r.get("kind") == "ask" and i and (r.get("status") in ("sent", "queued") or (i in held and i not in asks)):
            asks.pop(i, None)
            asks[i] = r
        elif r.get("kind") == "inherited" and i in asks:
            asks[i] = {**asks[i], "to": r.get("to")}
    closed = closed_ids(records)
    return [r for i, r in asks.items() if i not in closed]


def received_at(rows: Iterable[LogRow], i: AskId) -> str | None:
    """タスク i を最後に受けた（か、受ける）作業場のパス（無ければ None）。どの行が場所を決めるかは logrow.placed で、時刻の順で最後の物。"""
    place: str | None = None
    for r in rows:
        if r.get("id") == i:
            place = logrow.placed(r) or place
    return place


class Standing(typing.NamedTuple):
    """1 つのタスクの、ログの上の今。state は状態を決める行がまだ無ければ None。why・parked・at は、最後に回答待ちにした行の訳・保留にしたか・時刻。"""

    state: TaskState | None
    why: str | None
    parked: bool
    at: float | None


def standing(rows: Iterable[LogRow], i: AskId) -> Standing | None:
    """ログの行（時刻の順）から、タスク i の今だけを組む。タスク i の行が 1 つも無ければ None。状態の決め方は build と同じ（_play）。頼んだ行の無い
    並び（受けた会社のログだけを読んだときなど）でも、在る行から決める。"""
    mine = [p for p in map(logrow.parse, rows) if p and p.task == i]
    if not mine:
        return None
    t = _gather(mine).get(i) or _task(mine[0], logrow.Ask())
    _play(mine, {i: t})
    waits = [(p.body, p.at) for p in mine if isinstance(p.body, logrow.Waiting)]
    last, at = waits[-1] if waits else (logrow.Waiting(None), None)
    return Standing(t.state, last.why, last.parked, at)


@dataclasses.dataclass
class Task:
    """組み立ての途中のタスク 1 件。origin はそのタスク番号の最初の ask の行（回した行からしか知らないタスクでは、その行から組んだ物）で、
    親を見分けるのに使う。forwarded は、回して閉じたか。"""

    id: AskId
    origin: logrow.Ask
    created: float | None
    updated: float | None
    to: logrow.Party
    title: str | None
    file: str | None
    state: TaskState | None = None
    forwarded: bool = False
    closed: float | None = None
    why: str | None = None
    notes: int = 0
    parent: AskId | None = None
    parent_by: ParentBy | None = None
    children: list[AskId] = dataclasses.field(default_factory=list)
    follows: list[AskId] = dataclasses.field(default_factory=list)
    reminders: list[AskId] = dataclasses.field(default_factory=list)
    questions: list[logrow.Holder] = dataclasses.field(default_factory=list)


class Receipt(typing.NamedTuple):
    """部署がタスクを受けた 1 回: 時刻・作業場のパス・部署の名前・タスク番号。"""

    at: float | None
    place: str
    name: str | None
    task: AskId


def _inside(at: str | None, root: str) -> bool:
    at, root = os.path.normpath(at or ""), os.path.normpath(root or "")
    return bool(at and root) and (at == root or at.startswith(root + os.sep))


def _short(asks: Iterable[AskId], h: str) -> AskId | None:
    """担当者の字の 6 桁の短いタスク番号を、タスク番号に引く（ちょうど 1 つに当たるときだけ）。holders のフィールドの無い古い結果報告の行にだけ使う。"""
    for m in SHORT_ID.findall(h):
        hits = [i for i in asks if i.endswith("-" + m)]
        if len(hits) == 1:
            return hits[0]
    return None


def build(rows: Sequence[LogRow], title_of: Callable[[str], str | None] | None = None,
          questions_of: Callable[[LogRow], object] | None = None, reminders: dict[AskId, Reminder] | None = None) -> LedgerView:
    """行の並び（merge した物）から射影 {"schema", "tasks": {タスク番号: タスク}, "roots": [タスク番号], "reminders": {タスク番号: リマインダー}} を作る。
    reminders は同じ行の remind.project の物（{タスク番号: リマインダー}。流れの側が渡す。省けば結ばない）で、タスクの木には入れず、結果報告の
    未解決の質問の担当者に書かれた物をタスクの reminders に結ぶ。題はタスクの行の title。title_of(本文のファイル) は
    題を返し、title の無い古い行にだけ使う。
    questions_of(結果報告の行) は未解決の質問の担当者の並び [{"holder", "ask"}]（行の holders のフィールドと同じ形）を返す。holders のフィールドの無い古い行に
    だけ使う（どちらも省けば使わない）。"""
    parsed = [p for p in map(logrow.parse, rows) if p]
    tasks = _gather(parsed)
    received = _play(parsed, tasks)
    _link_parents(parsed, tasks, received)
    _link_causes(tasks)
    rems = reminders or {}
    _link_follows(parsed, tasks, rems, questions_of)
    if title_of:
        _read_titles(tasks, title_of)
    # 取り（lease）と持ち主の問いは、別の射影が行から直に組み立てる（claim の行は、logrow ではどのタスクも指さない）
    leases = claim.leases(rows, {i: t.origin.assignee for i, t in tasks.items()})
    live = _open(tasks, rems, questions.asking(rows))
    return {"schema": SCHEMA, "tasks": {i: _view(t, leases.get(i), live[i]) for i, t in tasks.items()},
            "roots": [i for i, t in tasks.items() if not t.parent], "reminders": rems}


def _gather(rows: Sequence[logrow.Row]) -> dict[AskId, Task]:
    """タスクの行（知らせでない ask）から {タスク番号: タスク} を作る。同じタスク番号の後の行は、空の本文のファイル・題だけを埋める
    （宛先は、頼み直しが断られたかで決まるので、状態と一緒に _step_ask が進める）。"""
    tasks: dict[AskId, Task] = {}
    for r in rows:
        if not isinstance(r.body, logrow.Ask):
            continue
        ask, t = r.body, tasks.get(r.task)
        if t is None:
            tasks[r.task] = _task(r, ask)
            continue
        t.file, t.title = t.file or ask.file, t.title or ask.title
    for r in rows:
        # 回した元のタスクの行が、読んだログに無い（ほかの会社のログにだけ在る）: 回した行からタスクの行を組み立てる（回した先をたどれるように）
        if isinstance(r.body, logrow.Forwarded) and r.task not in tasks:
            tasks[r.task] = _task(r, logrow.Ask(sender=logrow.Party(name=r.body.boss.name), to=logrow.Party(name=r.body.by.name)))
    return tasks


def _task(row: logrow.Row, ask: logrow.Ask) -> Task:
    return Task(row.task, ask, row.at, row.at, ask.to, ask.title, ask.file)


def _play(rows: Sequence[logrow.Row], tasks: dict[AskId, Task]) -> list[Receipt]:
    """状態を変える行を時刻の順にタスクへ当てる（更新の時刻・状態・宛先・足しの数・閉じた時刻）。返すのは、タスクを受けた場所の並び
    （古い行の親を見分けるのに使う）。"""
    received: list[Receipt] = []
    asked: set[AskId] = set()
    for r in rows:
        t = tasks.get(r.task)
        if t is None or r.copied:   # 引き継ぎで写し直した知らせは、元の行で数えた
            continue
        t.updated = max(t.updated or 0, r.at or 0)
        if r.kind == "note":   # 終わったタスクへの足しも数える
            t.notes += 1
        elif t.state not in FINAL:
            _step(t, r, asked, received)
            if t.state in FINAL:
                t.closed = r.at
    return received


def _step(t: Task, r: logrow.Row, asked: set[AskId], received: list[Receipt]) -> None:
    """開いているタスク t に行 r を 1 つ当てる。asked は ask の行を見たタスク番号の集まり、received は受けた場所の並び（どちらも足していく）。"""
    body = r.body
    if isinstance(body, logrow.Ask):
        _step_ask(t, r, body, asked, received)
    elif isinstance(body, logrow.Received):
        _step_received(t, r, body, received)
    elif isinstance(body, logrow.Inherited):   # 順番待ち・回答待ちのまま、受ける部署だけが替わる
        t.to = body.to
    elif isinstance(body, logrow.Waiting):
        t.state, t.why = "waiting", body.why
    elif r.kind == "resumed" and t.state == "waiting":
        t.state = "working"
    elif r.end is not None:   # 結果報告・その知らせ・回した・中止した（taskcore/states）
        t.forwarded = r.end == "forwarded"
        t.state = "done" if r.end == "forwarded" else r.end   # 回して閉じた物は完了で、回した印を付ける


_ASKED_STATE: dict[AskStatus, TaskState] = {"sent": "working", "queued": "queued", "failed": "failed"}   # 頼みが届いたか → タスクの状態


def _step_ask(t: Task, r: logrow.Row, ask: logrow.Ask, asked: set[AskId], received: list[Receipt]) -> None:
    """ask の行（知らせでない物）を、開いているタスク t に当てる。"""
    # failed は、そのタスク番号の最初の ask の行でだけ当てる。2 つ目からの failed は、順番待ちのタスクを --take で
    # 頼み直して断られた行で、タスクは元の部署の順番待ちに戻っているので、状態も宛先も変えない（open_asks も前の行で開いたと見る。
    # 設計 docs/specs/2026-12-06-task-core-design.md の 5）
    first = r.task not in asked
    asked.add(r.task)
    if ask.status == "failed" and not first:
        return
    t.state = _ASKED_STATE.get(ask.status, t.state) if ask.status else t.state
    if ask.to.name:
        t.to = ask.to
    if ask.status == "sent" and ask.to.place:
        received.append(Receipt(r.at, ask.to.place, ask.to.name, r.task))


def _step_received(t: Task, r: logrow.Row, got: logrow.Received, received: list[Receipt]) -> None:
    """待ち受けが渡した handed の行か、部署の場所から --take で取りその場で受けた taken の行をタスク t に当てる。
    taken は順番待ちのタスクだけ（--ask で頼み直したときは、頼み直しの ask の行が状態を決める）。"""
    if got.taken and t.state != "queued":
        return
    t.state = "working"
    if got.place:
        received.append(Receipt(r.at, got.place, got.name if got.taken else t.to.name, r.task))


def _guess_parent(t: Task, tasks: dict[AskId, Task], received: list[Receipt]) -> AskId | None:
    """親を書いていない古い行のタスク t の親の番号（打った場所と名前から推す）。無ければ None。その場所がその時受けていて、まだ閉じて
    いないタスク（窓口のようにタスクを受けては返す always の部署の会話が、閉じた前のタスクの子としてタスクを出したと読まない）。"""
    sender, made = t.origin.sender, t.created or 0
    if not sender.place:
        return None
    got = [r.task for r in received if (r.at or 0) <= made and r.task != t.id
           and _inside(sender.place, r.place) and (not r.name or r.name == sender.name)
           and _open_at(tasks[r.task], made)]
    return got[-1] if got else None


def _open_at(t: Task, at: float) -> bool:
    """タスク t が、時刻 at にまだ閉じていなかったか。"""
    return t.closed is None or t.closed > at


def _link_parents(rows: Sequence[logrow.Row], tasks: dict[AskId, Task], received: list[Receipt]) -> None:
    """親を結ぶ。回した行が先、次にタスクの行の cause、どちらも無い古い行は推す（_guess_parent）。received は _play の物で、時刻の順に並べ替える。"""
    for r in rows:
        if isinstance(r.body, logrow.Forwarded) and r.body.child in tasks:
            _link(tasks, r.task, r.body.child, "forwarded")
    received.sort(key=lambda x: x.at or 0)
    for t in sorted(tasks.values(), key=lambda t: t.created or 0):
        if t.parent:
            continue
        parent = t.origin.cause if t.origin.named else _guess_parent(t, tasks, received)
        if parent in tasks:
            _link(tasks, parent, t.id, "cause" if t.origin.named else "inferred")


def _link_causes(tasks: dict[AskId, Task]) -> None:
    """並べた親: タスクの行の causes（束の合図で回したタスク。どの部署の変更が原因か分からないので、乗った部署のタスクにも子として並べる）。
    木の親（parent）は cause の 1 つのまま。"""
    for t in tasks.values():
        for extra in t.origin.causes:
            if extra in tasks and extra not in (t.id, t.parent) and not _below(tasks, t.id, extra) \
                    and t.id not in tasks[extra].children:
                tasks[extra].children.append(t.id)


def _link_follows(rows: Sequence[logrow.Row], tasks: dict[AskId, Task], rems: Mapping[AskId, Reminder],
                  questions_of: Callable[[LogRow], object] | None) -> None:
    """続き: 結果報告の未解決の質問の担当者の番号（タスクか、リマインダー）を、タスクの questions・follows・reminders に結ぶ。"""
    for r in rows:
        t = tasks.get(r.task)
        if t is None or not isinstance(r.body, logrow.Report):
            continue
        holders = r.body.holders
        if holders is not None:
            for h in holders:
                _follow(t, h, tasks, rems)
        elif questions_of:
            # 6 桁の短いタスク番号を担当者の字から拾うのは、holders のフィールドの無い古い行（要約の文から読んだ担当者）だけ。フィールドの
            # 担当者は頭書きの holder（タスク番号は ask に入る）で、名前の中の 16 進の 6 字をタスク番号と取り違えない（2026-10-19 の 4 つの受信箱で、
            # 拾えたのは古い行の 21 件だけで、フィールドの行は 0 件。タスク番号 0715c5）
            for h in logrow.holders_of(questions_of(r.body.raw)):
                _follow(t, logrow.Holder(h.holder, h.ask or _short(tasks, h.holder or "")), tasks, rems)


def _follow(t: Task, h: logrow.Holder, tasks: Mapping[AskId, Task], rems: Mapping[AskId, Reminder]) -> None:
    """未解決の質問 1 件の担当者 h を、タスク t に結ぶ（番号が読んだログのタスクでもリマインダーでもなければ、担当者の字だけを残す）。"""
    got = h.ask if h.ask in tasks or h.ask in rems else None
    t.questions.append(logrow.Holder(h.holder, got))
    ties = t.reminders if got in rems else t.follows
    if got and got != t.id and got not in ties:
        ties.append(got)


def _read_titles(tasks: dict[AskId, Task], title_of: Callable[[str], str | None]) -> None:
    """題のフィールドの無い古いタスクの行の題を、本文のファイルから読む。"""
    for t in tasks.values():
        if t.file and not t.title:
            t.title = title_of(t.file)


def _view(t: Task, lease: Lease | None, live: bool) -> TaskView:
    """読む側に渡す辞書の形（docs/ledger.md の「--todo --json」。フィールドの順も出力の形のうち）。状態の付かなかったタスクは動いていると見る。
    閉じたタスクは lease を持たない。"""
    state: TaskState = t.state or "working"
    label, progress = STATES[state]
    mark: ForwardedMark = {"forwarded": True} if t.forwarded else {}
    return {
        "id": t.id, "title": t.title, "state": state, "created": t.created, "updated": t.updated, "parent": t.parent, "parent_by": t.parent_by,
        "children": t.children, "follows": t.follows, "reminders": t.reminders, "questions": [{"holder": q.holder, "ask": q.ask} for q in t.questions],
        "notes": t.notes, "from": t.origin.sender.name, "to": {"company": t.to.company, "name": t.to.name}, "file": t.file, "why": t.why,
        "closed": t.closed, "assignee": t.origin.assignee, "lease": lease if states.is_open(state) else None,
        **mark, "open": live, "label": label, "progress": progress}


def _link(tasks: dict[AskId, Task], parent: AskId, child: AskId, by: ParentBy) -> None:
    if parent == child or tasks[child].parent or _below(tasks, child, parent):
        return
    tasks[child].parent, tasks[child].parent_by = parent, by
    tasks[parent].children.append(child)


def _below(tasks: dict[AskId, Task], top: AskId, i: AskId | None) -> bool:
    """i が top の子孫か（親をつなぐと輪になるかの確かめ）。"""
    seen: set[AskId] = set()
    while i and i not in seen:
        if i == top:
            return True
        seen.add(i)
        i = tasks[i].parent
    return False


def _open(tasks: dict[AskId, Task], rems: Mapping[AskId, Reminder], asked: Container[AskId | None]) -> dict[AskId, bool]:
    """{タスク番号: 木の下に開いている物が在るか}。自分が開いているのは、終わっていないか、閉じていないリマインダーを持つか（held）、閉じていない
    持ち主の問いを持つ（asked。questions.asking）とき。木の下は子と続きで、輪が在っても届くタスクを全部たどる（--board の木の状態〔views.rollup〕
    と同じたどり方。前は輪の途中で自分の状態だけを見て覚えたので、たどり始めの順で答えが変わった）。--board の木の状態が完了・取り消しでない
    ことと同じ答え（設計 6 の 5）。答えの出たタスクは覚え、開いている物が無いと分かったタスクの下はたどり直さない。"""
    own = {i: states.is_open(t.state) or _waits(rems, t.reminders) or i in asked for i, t in tasks.items()}
    out: dict[AskId, bool] = {}
    for i, t in tasks.items():
        hit, seen, stack = own[i], {i}, t.children + t.follows
        while stack and not hit:
            j = stack.pop()
            if j in seen or j not in tasks:
                continue
            seen.add(j)
            if j in out:
                hit = out[j]   # 開いている物が在れば当たり。無ければ、その下は全部閉じているのでたどらない
                continue
            hit = own[j]
            stack.extend(tasks[j].children + tasks[j].follows)
        out[i] = hit
    return out


def _waits(rems: Mapping[AskId, Reminder], ids: Iterable[AskId]) -> bool:
    """リマインダーの番号の並び ids に、閉じていない物が在るか。"""
    return any(not rems[r]["closed"] for r in ids)


def held(view: LedgerView, t: TaskView) -> bool:
    """タスク t の結果報告の未解決の質問の担当者に、閉じていないリマインダーが在るか（在れば、t は完了していても開いている物と見る）。"""
    return _waits(view["reminders"], t["reminders"])
