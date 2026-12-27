"""受信箱のログ（タスク・足し・知らせの 1 行ずつの記録）を書き、順番待ちのタスクを探す部品。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import os
import typing

import roster
import deptattrs
from taskcore import goal as G
from taskcore import area as A
import todo
import wakequeue
from nodes import deliver
from ports import term
from taskcore import ledger, todoview

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from asktypes import GoalRule
    from collections.abc import Iterable
    from companytypes import Company
    from taskcore.viewtypes import LogRow
    from wiring import Ports


def forwarded_to(ask_id: AskId, ports: Ports, cwd: str, companies: Iterable[Company]) -> list[str] | None:
    """タスク番号 ask_id が回して閉じたタスク（ログに kind forwarded の行が在る）なら、回した先をたどった、まだ終わっていないタスク番号の
    並び（ログの射影の taskcore/ledger。docs/ledger.md）。回していなければ None。ログは打った場所の会社と herdr に開いている会社の物から、
    --todo と同じく行が指すほかの会社の受信箱へたどる（開いていない会社にだけ在る回した先も見つける）。"""
    rows = read_ledger(ports, cwd, companies)[1]
    if not any(r.get("kind") == "forwarded" and r.get("id") == ask_id for r in rows):
        return None
    return [i for i in todoview.forwarded_open(ledger.build(rows), ask_id) if i != ask_id]


def read_ledger(ports: Ports, cwd: str, companies: Iterable[Company]) -> todo.Logs:
    """打った場所の会社と herdr に開いている会社の受信箱から、--todo と同じく行が指すほかの会社の受信箱へたどって読んだ todo.Logs。"""
    return todo.inboxes_from(inboxes_of(ports, cwd, companies), ports.git.common_dir)


def inboxes_of(ports: Ports, cwd: str, companies: Iterable[Company]) -> list[InboxDir]:
    """打った場所の会社と、companies（会社の並び）の受信箱の並び。"""
    return [deliver.inbox_of(got) for got in [ports.git.common_dir(cwd)] + [ports.git.common_dir(c["root"]) for c in companies] if got]


def find_queued(ask_id: AskId, config_path: str | None, ports: Ports, cwd: str, companies: Iterable[Company] | None = None) -> tuple[wakequeue.Found | None, list[str]]:
    """タスク番号 ask_id の順番待ちの件を、打った場所の会社と herdr に開いている会社の受信箱から探す。(件か None, 注記)。
    companies（survey の会社の並び）を渡せば herdr を読み直さない。"""
    notes = []
    if companies is None:
        try:
            companies = roster.survey(config_path, ports).companies
        except term.Error as e:
            companies = []
            notes.append(f"{term.NAME} を読めないので、打った場所の会社の順番待ちだけを探した（{e}）")
    for inbox in dict.fromkeys(inboxes_of(ports, cwd, companies)):
        item = wakequeue.find(inbox, ask_id)
        if item:
            return item, notes
    return None, notes


def log_taken(item: wakequeue.Found, record: LogRow, also: Iterable[InboxDir | None] = ()) -> None:
    """順番待ちから取った知らせを、順番待ちの在る受信箱と依頼元の受信箱（と also の受信箱）のログに足す（中止と回した先を
    両方に残す）。記録の行なので、to は辞書にする（to が字の行は待ち受けが知らせと読み、宛先の会話を再開させる。設計の 3.1）。"""
    marks = deptattrs.Attrs.of(item.get("marks") or {})
    log_each([wakequeue.inbox_of(item), marks.boss_inbox, *also], record)


def log_goal_link(goal: GoalRule | None, ask_id: AskId, by: str | None, ports: Ports) -> None:
    """--ask … --under <目標>・--area <領域>: タスクの行を書いた時（同じ中身のタスクを使い回した時はそのタスク番号で）に、タスクを目標に
    結ぶ goal_link の行を目標の最初の行が在る受信箱（goal の inbox。goals.for_ask）に、領域に結ぶ area_link の行を領域の最初の行が在る
    受信箱（goal の area_inbox）に書く。目標も領域も無いタスク（--single・内部の呼び元）は何も書かない。"""
    if goal and goal.get("goal") and goal["inbox"]:   # 目標が在れば受信箱も在る（goals._goal_rule・_area_rule）
        deliver.log(goal["inbox"], G.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, goal["goal"], by))
    if goal and goal.get("area") and goal["area_inbox"]:
        deliver.log(goal["area_inbox"], A.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, goal["area"], by))


def log_ask(inbox: InboxDir, boss_inbox: InboxDir | None, record: LogRow) -> None:
    """タスクの行を、打った場所の受信箱と、依頼元の受信箱（boss-inbox）の両方に書く。ほかの会社の clone で打ったタスクを、打った場所の
    受信箱にだけ書くと、依頼元の部署の --done・Stop フック・待ち受け（asked_open・open_children）が自分の受信箱だけを読むので、
    回答待ちのタスクを見落とし、部署を畳めた。"""
    deliver.log(inbox, record)
    if boss_inbox and boss_inbox != inbox:
        log_each([boss_inbox], record)


def log_each(inboxes: Iterable[InboxDir | None], record: LogRow) -> None:
    """在る受信箱のそれぞれのログに 1 行ずつ足す（同じ受信箱には 1 行だけ）。"""
    for inbox in dict.fromkeys(x for x in inboxes if x and os.path.isdir(x)):
        deliver.log(inbox, record)
