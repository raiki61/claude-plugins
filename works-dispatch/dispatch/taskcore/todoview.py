"""タスクの木の読み方: 回した先・待っている先をたどる問い（forwarded_open・awaited）と、--todo の絞り込み・数え・文字の表示。
ログから木を組み立てる所（ledger.build）と、状態・種類の表は持たず、ledger の物を読むだけ。I/O は持たない。"""

from __future__ import annotations

import typing
from collections.abc import Callable, Container, Iterable, Mapping, Sequence

from taskcore import states
from taskcore.ledger import OLD_STATE_WORDS, STATES

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.viewtypes import LedgerView, Node, Tally, TaskView
    from taskcore.wordtypes import TaskState

When = typing.Callable[[typing.Optional[float]], str]   # 時刻 → 日時の字（呼ぶ側が渡す）


def _forwarded_kids(tasks: Mapping[AskId, TaskView], t: TaskView) -> list[AskId]:
    """t の子のうち、回した先（forwarded の線）の番号の並び（逆順。stack に積んで元の順に取り出す）。"""
    return [c for c in reversed(t["children"]) if tasks[c]["parent_by"] == "forwarded"]


def _walk_open(tasks: Mapping[AskId, TaskView], stack: list[AskId], ahead: Callable[[TaskView], list[AskId]],
               collect: Callable[[TaskView, list[AskId]], None] | None = None) -> list[AskId]:
    """stack の番号から ahead(t) の先へたどり、自分がまだ終わっていないタスクの番号の並びを返す（開いた物の先へは進まない）。
    終わった物ごとに collect(t, out) を呼ぶ（out に足せる）。"""
    out: list[AskId] = []
    seen: set[AskId] = set()
    while stack:
        j = stack.pop()
        if j in seen:
            continue
        seen.add(j)
        t = tasks[j]
        if states.is_open(t["state"]):
            out.append(j)
            continue
        if collect:
            collect(t, out)
        stack += ahead(t)
    return out


def forwarded_open(view: LedgerView, i: AskId) -> list[AskId]:
    """回した先（forwarded の線）だけをたどって、i から続くタスクのうち、自分がまだ終わっていない物の番号の並び（i 自身が終わって
    いなければ [i]）。足し（--note）を、回して閉じたタスクから今動いている先へ回すのに使う。"""
    tasks = view["tasks"]
    if i not in tasks:
        return []

    def ahead(t: TaskView) -> list[AskId]:
        return _forwarded_kids(tasks, t)
    return _walk_open(tasks, [i], ahead)


def awaited(view: LedgerView, i: AskId) -> list[AskId]:
    """i の答えがまだ出ていないか。i から、回した先（forwarded の線）と、結果報告の未解決の質問の担当者のタスク（続き）だけを先へたどり、
    自分がまだ終わっていないタスクと、担当者に書かれた閉じていないリマインダーの番号の並びを返す（無ければ空。i を知らなければ空）。子のタスク（cause）はたどらない。受けた部署が
    タスクの途中で出した別の仕事で、i の答えを待つ物ではない（開いているか〔open〕は子もたどるので、持ち主への中継のようにタスクを受けたまま
    別のタスクを出し続ける部署の先では、いつまでも閉じない。2026-10-19 の my_notes のタスク 22e6bf）。"""
    tasks = view["tasks"]

    def open_reminders(t: TaskView, out: list[AskId]) -> None:
        out += [r for r in t["reminders"] if not view["reminders"][r]["closed"] and r not in out]

    def ahead(t: TaskView) -> list[AskId]:
        return _forwarded_kids(tasks, t) + list(reversed(t["follows"]))
    return _walk_open(tasks, [i] if i in tasks else [], ahead, open_reminders)


def select(view: LedgerView, top: AskId | None = None, everything: bool = False) -> list[Node]:
    """見せるタスクの木 [{"task", "kids", "follows", "reminders"}]。top を渡せばそのタスクから下だけ。everything でなければ、開いているブランチと
    閉じていないリマインダーの続きだけ。reminders は続きのリマインダー（remind.project の物）の並び。"""
    tasks, rems = view["tasks"], view["reminders"]

    def keep(i: AskId) -> bool:
        return everything or tasks[i]["open"]

    def node(i: AskId, seen: set[AskId]) -> Node:
        seen = seen | {i}
        t = tasks[i]
        kids = [node(c, seen) for c in sorted(t["children"], key=lambda c: tasks[c]["created"] or 0) if keep(c) and c not in seen]
        follows = [f for f in t["follows"] if keep(f) and f not in seen]
        return {"task": t, "kids": kids, "follows": follows,
                "reminders": [rems[r] for r in t["reminders"] if everything or not rems[r]["closed"]]}
    if top is not None:
        return [node(top, set())] if top in tasks else []
    roots = [i for i in view["roots"] if keep(i)]
    return [node(i, set()) for i in sorted(roots, key=lambda i: tasks[i]["updated"] or 0, reverse=True)]


def state_of(word: str) -> TaskState | None:
    """--state に渡した 1 語（STATES の名前か、画面の字か、前の画面の字）を状態の名前にする（知らなければ None）。"""
    return next((k for k, v in STATES.items() if word in (k, v[0])), OLD_STATE_WORDS.get(word))


def scope(view: LedgerView, top: AskId | None = None, to: str | None = None) -> list[AskId]:
    """数えるタスク番号の並び。top を渡せばそのタスクと、子をたどった下のタスクだけ。to を渡せば宛先の部署の名前・会社の名前・
    「会社/名前」のどれかが to と同じ物だけ。"""
    tasks = view["tasks"]
    if top is None:
        ids = list(tasks)
    else:
        ids = []
        stack = [top] if top in tasks else []
        while stack:
            i = stack.pop()
            if i not in ids:
                ids.append(i)
                stack += tasks[i]["children"]
    if to:
        def hit(t: TaskView) -> bool:
            d = t["to"]
            return to in (d["name"], d["company"], f"{d['company']}/{d['name']}")
        ids = [i for i in ids if hit(tasks[i])]
    return ids


def flat(view: LedgerView, ids: Iterable[AskId], states: Container[str]) -> list[Node]:
    """絞り込みの見せ方: ids のうち状態が states に入るタスクを、木にせず、更新の古い順（動きの無い間の長い順）に並べた forest。"""
    tasks = view["tasks"]
    keep = [i for i in ids if tasks[i]["state"] in states]
    return [{"task": tasks[i], "kids": [], "follows": [], "reminders": []} for i in sorted(keep, key=lambda i: tasks[i]["updated"] or 0)]


def tally(view: LedgerView, ids: Sequence[AskId], now: float) -> Tally:
    """ids のタスクの数え: 状態ごとの件数・完了の割合（完了 ÷ 失敗を除いた全件。分母が 0 なら None）・開いているタスク（自分が順番待ち・
    動いている・回答待ち）のうち更新のいちばん古い物と、その更新から now までの秒。"""
    tasks = view["tasks"]
    counts = {k: 0 for k in STATES}
    for i in ids:
        counts[tasks[i]["state"]] += 1
    base = len(ids) - counts["failed"]
    # 時刻の無いタスク（ログの行に at が無い）は古さを決められないので選ばない
    live = [i for i in ids if states.is_open(tasks[i]["state"]) and tasks[i]["updated"]]
    old = min(live, key=lambda i: tasks[i]["updated"] or 0) if live else None
    return {"counts": counts, "total": len(ids), "done_ratio": round(counts["done"] / base, 3) if base else None,
            "oldest_open": None if old is None else {"id": old, "updated": tasks[old]["updated"],
                                                     "age": max(0, now - (tasks[old]["updated"] or 0))}}


def age(sec: float | None) -> str:
    """経った秒を「N 日」「N 時間」「N 分」の字に。"""
    sec = max(0, int(sec or 0))
    return f"{sec // 86400} 日" if sec >= 86400 else f"{sec // 3600} 時間" if sec >= 3600 else f"{sec // 60} 分"


def tally_line(t: Tally) -> str:
    """数えの 1 行（--todo の頭）。"""
    parts = "・".join(f"{STATES[k][0]} {n}" for k, n in t["counts"].items())
    ratio = "-" if t["done_ratio"] is None else f"{round(t['done_ratio'] * 100)}%"
    old = t["oldest_open"]
    tail = f"。開いているタスクでいちばん動きの無い物: {old['id']}（{age(old['age'])}前に更新）" if old else ""
    return f"件数: {parts}（全 {t['total']} 件、完了の割合 {ratio}）{tail}"


def _task_line(t: TaskView, depth: int, when: When | None, now: float | None) -> str:
    """タスク t の 1 行（字下げは depth 段）。"""
    stamp = f"  {when(t['updated'])}" if when else ""
    if now is not None:
        d = t["to"]
        stamp += f"  宛先 {d['company'] or '-'}/{d['name'] or '-'}  " + (f"{age(now - t['updated'])}前" if t["updated"] else "更新の時刻なし")
    return f"{'  ' * depth}- [{t['label']}] {t['title'] or '（題なし）'}  {t['id']}{stamp}"


def _under_lines(n: Node, depth: int) -> list[str]:
    """木の項目 n のタスクの行の下に添える行（回答待ちの訳・続き・リマインダー）。"""
    t, pad = n["task"], "  " * (depth + 1)
    out = [f"{pad}回答待ちの訳: {t['why']}"] if t["state"] == "waiting" and t["why"] else []
    out += [f"{pad}→ 続き: {f}" for f in n["follows"]]
    return out + [f"{pad}→ 続き（リマインダー{'、閉じた' if r['closed'] else ''}）: {r['id']}  {r['text'][:60]}" for r in n["reminders"]]


def _walk(n: Node, depth: int, when: When | None, now: float | None, out: list[str]) -> None:
    """木の項目 n とその下の行を out に足す。"""
    out.append(_task_line(n["task"], depth, when, now))
    out.extend(_under_lines(n, depth))
    for k in n["kids"]:
        _walk(k, depth + 1, when, now, out)


def lines(forest: Iterable[Node], when: When | None = None, now: float | None = None) -> list[str]:
    """人の読む形（字下げの木）。when(時刻) は日時の字を返す（省けば出さない）。now を渡せば、宛先と、更新から now までの古さも添える
    （絞り込みの見せ方）。"""
    out: list[str] = []
    for n in forest:
        _walk(n, 0, when, now, out)
    return out
