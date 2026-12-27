"""タスクの木の読み方: 回した先・待っている先をたどる問い（forwarded_open・awaited）と、--todo の絞り込み・数え・文字と HTML の表示。
ログから木を組み立てる所（ledger.build）と、状態・種類の表は持たず、ledger の物を読むだけ。I/O は持たない。"""

from __future__ import annotations

import dataclasses
import html
import typing
from collections.abc import Callable, Container, Iterable, Mapping, Sequence

from taskcore import ledger, states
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
    """数えの 1 行（--todo の頭と、--html のページの頭）。"""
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


# 1 枚の HTML のページ（--todo --html）。読む側は VS Code の Remote-SSH の HTML の表示で、ページの遷移と外のファイルのスクリプトが効かない
# ので、CSS とスクリプトをページの中に書き、畳みは details にする
MARKS = {"queued": "◌", "working": "○", "waiting": "?", "done": "✓", "dropped": "✕", "failed": "!"}
PAGE = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><title>やること</title>
<style>
body{font:14px/1.6 -apple-system,"Hiragino Sans",sans-serif;margin:1.5em;color:#222;background:#fff}
h1{font-size:1.2em;margin:0 0 .3em}
.bar{color:#666;margin-bottom:1em}
ul{list-style:none;margin:0;padding-left:1.4em}
body>ul{padding-left:0}
li{margin:.15em 0}
summary{cursor:pointer}
.mark{display:inline-block;width:1.3em;text-align:center;color:#888}
.s-working .mark,.s-waiting .mark{color:#0a6}
.s-queued .mark{color:#c80}
.s-failed .mark{color:#c33}
.closed>.row .title,.closed>details>summary .title{color:#999;text-decoration:line-through}
.meta{color:#999;font-size:.85em;margin-left:.6em}
.why,.follow{color:#666;font-size:.9em;margin-left:1.3em}
.follow a{color:#36c}
body.hide .closed{display:none}
:target>.row,:target>details>summary{background:#ffd}
</style></head>
<body class="%(hide)s">
<h1>やること</h1>
<div class="bar">開いている %(open)d 件 ・ 全部 %(all)d 件 ・ %(when)s にログから作った
<label><input type="checkbox" id="all"%(checked)s> 完了した物も出す</label></div>
%(tally)s<ul>
%(body)s
</ul>
<script>
document.getElementById("all").addEventListener("change", function (e) {
  document.body.classList.toggle("hide", !e.target.checked);
});
function reveal() {
  var t = location.hash && document.getElementById(location.hash.slice(1));
  if (!t) return;
  if (t.classList.contains("closed")) { document.body.classList.remove("hide"); document.getElementById("all").checked = true; }
  for (var p = t.parentElement; p; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true;
}
window.addEventListener("hashchange", reveal);
reveal();
</script>
</body></html>
"""


def _title(t: TaskView) -> str:
    """タスクの題（無ければ「（題なし）」）を HTML に escape した字。"""
    return html.escape(t["title"] or "（題なし）")


def _extra(n: Node, tasks: Mapping[AskId, TaskView]) -> str:
    """木の 1 つのタスク n の下に足す行（回答待ちの訳・続きのタスク・続きのリマインダー）の HTML。"""
    t = n["task"]
    extra = ""
    if t["state"] == "waiting" and t["why"]:
        extra += f'<div class="why">回答待ちの訳: {html.escape(t["why"])}</div>'
    for f in n["follows"]:
        extra += f'<div class="follow">→ 続き: <a href="#t-{f}">{_title(tasks[f])}</a></div>'
    for r in n["reminders"]:
        extra += (f'<div class="follow">→ 続き（リマインダー{"、閉じた" if r["closed"] else ""}）: {html.escape(r["text"][:60])}'
                  f' ・ {r["id"][-6:]}</div>')
    return extra


@dataclasses.dataclass(frozen=True)
class PageLook:
    """1 枚の HTML のページの見せ方。made は作った時刻の字、when(時刻) は日時の字を返す（省けば更新の時刻を出さない）、everything は始めから
    完了した物も出すか、flat は絞り込みの見せ方（flat の forest）か。flat なら、完了の印を下のタスクでなく自分の状態で付け、数えの行が絞る前の
    範囲の物と添える。"""

    made: str
    when: When | None = None
    everything: bool = False
    flat: bool = False


def page(forest: Sequence[Node], view: LedgerView, look: PageLook, counted: Tally | None = None) -> str:
    """タスクの木の 1 枚の HTML。forest は select(view, everything=True) の物を渡し、完了したブランチは class closed で畳む（look.everything で
    なければ始めは隠す）。counted は tally の物で、渡せばページの頭に数えの 1 行を出す。"""
    tasks, when, flat = view["tasks"], look.when, look.flat

    def row(t: TaskView) -> str:
        stamp = f"{when(t['updated'])} ・ " if when else ""
        return (f'<span class="mark" title="{html.escape(t["label"])}">{MARKS[t["state"]]}</span>'
                f'<span class="title">{_title(t)}</span><span class="meta">{t["label"]} ・ {stamp}{t["id"][-6:]}</span>')

    def item(n: Node) -> str:
        t = n["task"]
        extra = _extra(n, tasks)
        live = states.is_open(t["state"]) if flat else t["open"]
        cls = f'task s-{t["state"]} {"open" if live else "closed"}'
        if n["kids"]:
            kids = "\n".join(item(k) for k in n["kids"])
            return (f'<li class="{cls}" id="t-{t["id"]}"><details{" open" if t["open"] else ""}><summary>{row(t)}</summary>'
                    f'{extra}<ul>\n{kids}\n</ul></details></li>')
        return f'<li class="{cls}" id="t-{t["id"]}"><div class="row">{row(t)}</div>{extra}</li>'
    shown: list[TaskView] = []

    def walk(n: Node) -> None:
        shown.append(n["task"])
        for k in n["kids"]:
            walk(k)
    for n in forest:
        walk(n)
    return PAGE % {"hide": "" if look.everything else "hide", "checked": " checked" if look.everything else "",
                   "open": sum(1 for t in shown if states.is_open(t["state"]) or ledger.held(view, t)), "all": len(shown),
                   "when": html.escape(look.made),
                   "tally": f'<div class="bar">{"絞り込む前の範囲の" if flat else ""}{html.escape(tally_line(counted))}</div>\n' if counted else "", "body": "\n".join(item(n) for n in forest)}
