#!/usr/bin/env python3
"""--todo の流れ（入口の dispatch.py から呼ぶ）。受信箱のログからタスクの木を作って出す。射影は taskcore/ledger、ログの行の形と
決めた事は docs/ledger.md。

--todo [タスク番号]: 打った場所の会社の受信箱（部署の作業場なら、依頼元と結果報告を書いた先の受信箱も。deliver.place_inboxes）から始め、ログの行が指すほかの会社の受信箱（本文のファイルの置き場・依頼元の受信箱・
宛先や打った場所の作業場の会社の物）をたどって全部のログを読み、タスクの木を出す（herdr は読まない。会社が開いていなくても
ログだけで組む）。タスク番号を渡せば、そのタスクから下だけ（短い 6 桁でもよい。リマインダーの番号なら、そのリマインダーと、それを結果報告の
未解決の質問の担当者に書いたタスク）。完了したブランチは出さない（--all で出す）。--json は射影を
JSON で（出したタスクの結果報告の要約のファイルを reports に、閉じていない持ち主の問いを owner_questions に添える）。
--state <状態>（カンマで区切って幾つでも。STATES の名前か画面の字）か --to <宛先>（部署の名前・会社の名前・「会社/名前」）を付けると、
木にせず、当たったタスクを更新の古い順に平らに並べる（--state を省けば開いている状態〔順番待ち・進行中・回答待ち〕、--all なら全部の状態）。
--blocked なら、待ちだけ（返事の期限の切れたタスクと人の回答待ち）を、次に動く部署か人と止まっている時間を添えて、長く止まっている順に
出す（taskcore/blocked）。
ほかの形では、注記とリマインダーの後、一覧の前に数え（状態ごとの件数・完了の割合・開いているタスクでいちばん動きの無い物）を出す。数えるのは、タスク番号を渡せばそのタスクと子をたどった下のタスク、--to を付ければ宛先の当たるタスクの、
全部の状態のタスク（--state では絞らない。完了の割合の分母が要るため）。--json は summary に出す。
頭に、ログをたどった受信箱の壊れの注記（裏の処理の失敗・誰も受けないタスク・ログの大きさ。health.py）と、ログでは開いているのに
順番待ちにも作業場にも無いタスク（strays）と、持ち主の問いの閉じ忘れの疑い（forgotten。依頼元が結果報告の後に同じタスクを動かしたのに
--settle していない問い。知らせるだけで閉じない）を「!」で出す。
ログのリマインダー（--remind）のうち見る時の来た物を、木の前に出す（--all でまだ来ていない物と閉じた物も）。
誰のターンかは出さない（部署の様子は --tree）。作った物は保存せず、開くたびにログから作り直す。
"""

from __future__ import annotations

import dataclasses
import os
import typing

import health
import jsonio
from kit import timex
import deliver_front
import deliver_legacy
import wakequeue
from nodes import deliver
from taskcore import blocked, ledger, logrow, logs, questions as owner_questions, remind, todoview, views

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from collections.abc import Callable, Iterable, Sequence
    from taskcore.viewtypes import Blocked, DueReminder, HolderRow, LedgerView, LogRow, Node, Reminder, Tally
    from todotypes import OpenLine, ReportRef
    from wiring import Ports
    from taskcore.wordtypes import TaskState


class Logs(typing.NamedTuple):
    """会社をまたいでたどって読んだログ。inboxes はたどった受信箱の並び、rows はその全部のログの行（ledger.merge した物）。"""
    inboxes: list[InboxDir]
    rows: list[LogRow]


def inboxes_from(starts: Iterable[InboxDir], common_dir: Callable[[str], str | None], records: Callable[[InboxDir], list[LogRow]] = deliver.records) -> Logs:
    """starts（受信箱の並び）から、ログの行が指す受信箱（ledger.inboxes_in）と、行が指す作業場の会社の受信箱（ledger.places_in を
    common_dir で引く。在る場所だけ）を順にたどって読んだ Logs。--note が回した先を探すのにも使う。"""
    found, i = list(dict.fromkeys(starts)), 0
    groups: list[list[LogRow]] = []
    seen: set[str] = set()
    while i < len(found):
        rows = records(found[i]) if os.path.isdir(found[i]) else []
        groups.append(rows)
        more = logs.inboxes_in(rows)
        for place in logs.places_in(rows):
            if place not in seen and os.path.isdir(place):
                seen.add(place)
                got = common_dir(place)
                if got:
                    more.append(deliver.inbox_of(got))
        found += [x for x in dict.fromkeys(more) if x not in found and os.path.isdir(x)]
        i += 1
    return Logs(found, logs.merge(*groups))


def questions(row: LogRow) -> list[HolderRow]:
    """holders のフィールドの無い古い結果報告の行の未解決の質問の担当者（要約のファイルから読む）。"""
    try:
        with open(row.get("file") or "", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return []
    return deliver_legacy.open_holders(deliver_front.parse(text, {deliver_front.OPEN}).get(deliver_front.OPEN))


def strays(view: LedgerView, rows: Sequence[LogRow], inboxes: Iterable[InboxDir], isdir: Callable[[str], bool] = os.path.isdir) -> list[str]:
    """ログの射影が開いていると出すのに、順番待ちの件も受けた作業場も無いタスクの注記の並び。順番待ちと出るのに、どの受信箱の順番待ちの置き場にも無い物と、
    動いている・回答待ちと出るのに、受けた作業場がもう無い物。どちらもログに閉じる行が無いまま残った物で、--withdraw で閉じる
    （渡す物も結果報告する部署も無いので、ほかの行では閉じない。docs/ledger.md の「ログと、順番待ち・作業場が食い違うとき」）。"""
    out = []
    for i, t in view["tasks"].items():
        if t["state"] == "queued" and not any(wakequeue.find(x, t["id"]) for x in inboxes):
            out.append(f"タスク番号 {i} は順番待ちと出るが、どの順番待ちの置き場にも無い（--withdraw {i} で閉じる）")
        elif t["state"] in ("working", "waiting"):
            place = ledger.received_at(rows, i)
            if place and not isdir(place):
                out.append(f"タスク番号 {i} は{t['label']}と出るが、受けた作業場 {place} がもう無い（--withdraw {i} で閉じる）")
    return out


def forgotten(rows: Sequence[LogRow]) -> list[str]:
    """持ち主の問いの閉じ忘れの疑いの注記の並び（questions.forgotten。ボードの「閉じ忘れ?」の札と同じ物）。依頼元が問いの結果報告の後に
    同じタスクの続きを出した・--for で返した・足しを送ったのに、--settle で閉じていない問い。閉じるかは人が決めるので、知らせるだけにする
    （動かした訳が問いと別のこともある。タスク 1a8c89）。"""
    task = {g["id"]: g["rep"]["ask"] for g in owner_questions.groups(rows)}
    return [f"持ち主の問い {q}（タスク番号 {task.get(q)}）は、依頼元が結果報告の後に{f['what']}"
            f"（{f['id']}）のに閉じていない（答えたなら --settle {q} で閉じる）"
            for q, f in sorted(owner_questions.forgotten(rows).items())]


def _target(a: argparse.Namespace, view: LedgerView, inboxes: list[InboxDir], ports: Ports) -> tuple[AskId | None, int | None]:
    """--todo <タスク番号> の絞り先。(絞り先のタスク番号か None, 終わりの値か None)。終わりの値が None でなければそこで終える。"""
    if not a.todo:
        return None, None
    hits = [i for i in view["tasks"] if i == a.todo or i.endswith("-" + a.todo)]
    got = [r for i, r in view["reminders"].items() if i == a.todo or i.endswith("-" + a.todo)]
    if got and not hits and len(got) == 1:
        if getattr(a, "state", None) or getattr(a, "to", None):
            print(f"止めた: タスク番号 {got[0]['id']} はリマインダーで、--state・--to はタスクにだけ使える（付けずに打ち直す）")
            return None, 2
        return None, reminder(view, got[0], ports.now(), a.json, inboxes)
    hits += [r["id"] for r in got]
    if len(hits) != 1:
        print(f"止めた: タスク番号 {a.todo} がログに" + ("無い" if not hits else f" {len(hits)} 件ある（長いタスク番号で渡す）"))
        return None, 2
    return hits[0], None


def _states_of(a: argparse.Namespace) -> tuple[list[TaskState] | None, bool]:
    """--state の状態の並び。(並びか None, 知らない状態が在るか)。在れば止めた行を出す。"""
    if not getattr(a, "state", None):
        return None, False
    words = [w.strip() for w in a.state.split(",") if w.strip()]
    states = [s for s in map(todoview.state_of, words) if s is not None]
    if not states or len(states) != len(words):
        print(f"止めた: --state {a.state} に知らない状態が在る（使える物: "
              + "・".join(f"{k}（{v[0]}）" for k, v in ledger.STATES.items()) + "）")
        return None, True
    return states, False


@dataclasses.dataclass(frozen=True)
class _Seen:
    """1 回の --todo が見る物。読んだログ logs（Logs）と、その射影 view（ledger.build）と、見た時刻 now。リマインダーの見る時も、動きの無い長さも、
    この時刻で数える。"""
    logs: Logs
    view: LedgerView
    now: float


@dataclasses.dataclass(frozen=True)
class _Narrow:
    """出すタスクの絞り方。top は木のルートにするタスク番号、states は出す状態の並び（None なら平らに並べず木で出す）、to は宛先。"""
    top: AskId | None
    states: list[TaskState] | None
    to: str | None

    @property
    def flat(self) -> bool:
        """木にせず、当たったタスクを平らに並べるか（--state か --to）。"""
        return self.states is not None


def _show(a: argparse.Namespace, seen: _Seen, narrow: _Narrow, forest: list[Node], counted: Tally) -> int:
    """木と注意書きを JSON か文で出す。終了の値を返す。"""
    (inboxes, rows), view, now = seen.logs, seen.view, seen.now
    # 裏の処理の失敗・誰も受けないタスク・ログの大きさ。受信箱が 2 つ以上なら、どの受信箱の話かを頭に付ける
    notes = [(f"{x}: " if len(inboxes) > 1 else "") + n for x in inboxes for n in health.inbox_notes(x, now)] + strays(view, rows, inboxes)
    notes += forgotten(rows)
    rems = [] if narrow.top else reminders(rows, view, now, everything=a.all)
    if a.json:
        jsonio.dump({"schema": ledger.SCHEMA, "inboxes": inboxes, "notes": notes, "forest": forest, "reminders": rems,
                     "reports": reports(forest, rows), "owner_questions": open_questions(rows),
                     "summary": {**counted, "filter": {"states": narrow.states, "to": narrow.to} if narrow.flat else None}}, None)
        return 0
    out = todoview.lines(forest, timex.when, now if narrow.flat else None)
    empty = "当たるタスクは無い" if narrow.flat else "開いているタスクは無い（完了した物は --all で出す）"
    print("\n".join([f"! {n}" for n in notes] + reminder_lines(rems) + [todoview.tally_line(counted), ""] + (out or [empty])))
    return 0


def reports(forest: Iterable[Node], rows: Sequence[LogRow]) -> dict[str, list[ReportRef]]:
    """forest に出したタスク（木の子もたどる）の結果報告の要約のファイル {タスク番号: [{"id", "at", "path", "from"}]}（時刻の順。
    views.files_of の結果報告の物）。結果報告の無いタスクは入れない。--todo <タスク番号> --json で読める。"""
    stack = list(forest)
    shown: set[AskId] = set()
    while stack:
        n = stack.pop()
        shown.add(n["task"]["id"])
        stack += n["kids"]
    files = views.files_of(rows)
    got: dict[AskId, list[ReportRef]] = {
        i: [{"id": f["id"], "at": f["at"], "path": f["path"], "from": f["from"]} for f in files.get(i, []) if f["kind"] == "deliver"] for i in shown}
    return {i: v for i, v in got.items() if v}


def open_questions(rows: Sequence[LogRow]) -> list[OpenLine]:
    """閉じていない持ち主の問いの並び（結果報告の届いた順）。各々 {"id": 「結果報告の番号#番号」（--settle の番号と同じ）, "group": 束の id, "ask", "at",
    "place": 結果報告を打った場所, "path": 要約のファイル}。同じ問いの写し（of）は、元も写しも 1 件ずつ出し、同じ group を持つ（questions.groups）。
    木の絞り込み・--all に依らず全部を出す。works-dispatch の外のツールが、打った作業場の問いが閉じているかを見るのに使う（タスク 64b620。
    roleopen.open_lines と同じ起点のログ・同じ束ね方で読む）。"""
    got = [(g["id"], m) for g in owner_questions.groups(rows) if g["settled"] is None for m in g["members"]]
    return [{"id": m["key"], "group": gid, "ask": m["ask"], "at": m["at"],
             "place": logrow.party_of(m["row"].get("from")).get("place"), "path": m["file"]}
            for gid, m in sorted(got, key=lambda x: (x[1]["at"] or 0, x[1]["key"]))]


def todo(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--todo。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    read = inboxes_from(deliver.place_inboxes(common, ports.attrs(cwd)), ports.git.common_dir)
    view = ledger.build(read.rows, title_of=lambda f: deliver_legacy.task_title(f, 60), questions_of=questions, reminders=remind.project(read.rows))
    if getattr(a, "blocked", False):
        found = blocked.listing(view, read.rows, ports.now())
        if a.json:
            jsonio.dump({"schema": ledger.SCHEMA, "inboxes": read.inboxes, "notes": [], "forest": [], "blocked": found, "owner_questions": open_questions(read.rows)}, None)
        else:
            asked = len({q["group"] for q in open_questions(read.rows)})
            print("\n".join((blocked_lines(found, ports.now()) or ["止まっているタスクは無い"])
                            + ([f"ほかに、閉じていない持ち主の問いが {asked} 件（--board で見る）"] if asked else [])))
        return 0
    top, rc = _target(a, view, read.inboxes, ports)
    if rc is not None:
        return rc
    now = ports.now()
    states, bad = _states_of(a)
    if bad:
        return 2
    to = getattr(a, "to", None)
    ids = todoview.scope(view, top, to)
    counted = todoview.tally(view, ids, now)
    if to and states is None:
        states = list(ledger.STATES) if a.all else ["queued", "working", "waiting"]
    seen, narrow = _Seen(read, view, now), _Narrow(top, states, to)
    forest = todoview.flat(view, ids, states) if states is not None else todoview.select(view, top, everything=a.all or top is not None)
    return _show(a, seen, narrow, forest, counted)


def blocked_lines(found: Iterable[Blocked], now: float) -> list[str]:
    """--todo --blocked の行。"""
    return [f"- [{b['reason']}] {b['title'] or '（題なし）'}  {b['id']}  次に動く: {b['who']}  "
            + ("止まった時刻なし" if b["since"] is None else f"{todoview.age(now - b['since'])}止まっている") + (f"（{b['why']}）" if b["why"] else "")
            for b in found]


def reminder(view: LedgerView, rem: Reminder, now: float, as_json: bool, inboxes: list[InboxDir]) -> int:
    """--todo <リマインダーの番号>。リマインダーの 1 行と、それを未解決の質問の担当者に書いた結果報告のタスク（続きとして追う元）を出す。"""
    rems: list[DueReminder] = [{**rem, "due": remind.came(rem, view["tasks"], now)}]
    by = [t for t in view["tasks"].values() if rem["id"] in t["reminders"]]
    if as_json:
        jsonio.dump({"schema": ledger.SCHEMA, "inboxes": inboxes, "notes": [], "forest": [], "reminders": rems,
                     "held_by": [t["id"] for t in by]}, None)
        return 0
    print("\n".join(reminder_lines(rems) + (["担当者に書いた結果報告のタスク:"] + [f"- [{t['label']}] {t['title'] or '（題なし）'}  {t['id']}"
                                                                     for t in by] if by else [])))
    return 0


def reminders(rows: Sequence[LogRow], view: LedgerView, now: float, everything: bool = False) -> list[DueReminder]:
    """ログのリマインダーの並び（立てた順）。開いていて見る時の来た物だけ。everything なら、まだ来ていない物と閉じた物も。
    各々に、見る時が来た訳 due（来ていなければ None）を添える。"""
    out: list[DueReminder] = []
    for r in remind.project(rows).values():
        why = remind.came(r, view["tasks"], now)
        if everything or why:
            out.append({**r, "due": why})
    return out


def reminder_lines(rems: Iterable[DueReminder]) -> list[str]:
    """--todo の頭に出すリマインダーの行。"""
    if not rems:
        return []
    out = ["リマインダー:"]
    for r in rems:
        mark = "閉じた" if r["closed"] else "見る時" if r["due"] else "待ち"
        text = r["text"] if len(r["text"]) <= 60 else r["text"][:60] + "…"
        out.append(f"- [{mark}] {text}  {r['id']}  担当者 {r['holder'] or '-'}（{r['due'] or remind.waits_for(r)}）")
    return out + [""]
