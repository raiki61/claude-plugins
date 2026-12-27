"""立っている部署への --ask を順番待ちに積む段（`queue_ask`）。同じ中身が積まれていれば使い回し、積んだら宛先の会社のログに知らせを足して、
部署を動かす（渡すのは待ち受け。窓には打たない）。新しく部署を立てる段（asknew.py）と、--ask の段の並び（askflow.py）は持たない。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。
"""

from __future__ import annotations

import dataclasses
import os
import typing

import convos
import deptattrs
import queues
import unstick
import wakemark
import wakequeue
from nodes import deliver, role, wake

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from collections.abc import Sequence
    from asktypes import GoalRule, Marks
    from companytypes import Department
    from taskcore.viewtypes import LogRow, RowParty
    from waketypes import WakeMark

    _Done = tuple[int, AskId | None]   # 終わった段の答え: 終了の値と、宛先に届いたタスクの id（届いていなければ None）


def moved_away(seen: deptattrs.Attrs, now: deptattrs.Attrs) -> bool:
    """宛先の部署の属性を読んだ後に、その場所が部署でなくなったか、名前が替わったか（--handover で畳んだ・--reorg --name で替えた）。"""
    return not now.role or now.name != seen.name


def moved_text(where: str) -> str:
    return (f"止めた: 宛先 {where} は、読んでから頼むまでの間に畳まれたか名前が替わった（--handover か --reorg）。同じ --ask を打ち直すと、"
            "今の宛先を引き直す（前の名前は、継いだ部署に当たる）")


@dataclasses.dataclass(frozen=True)
class Ask:
    """頼むタスク 1 件（頼む側が決めた物）。id はタスク番号、sender は渡す 1 行に書く頼み手の名前、inbox は頼む側の受信箱、required は
    結果報告の項目、boss は渡すときに部署に書く依頼元の属性、origin と links はログの行の from と結び付き（cause など）、goal は結ぶ
    目標（goals.for_ask の辞書）、fresh はタスクごとに空の会話で受けるか、
    hand はほかの順番待ちから手元に取った件を頼み直すとき（--take --ask）のその件。"""
    id: AskId
    sender: str
    body: str
    title: str | None
    inbox: InboxDir
    required: list[str]
    boss: Marks
    origin: RowParty
    links: LogRow
    goal: GoalRule | None
    fresh: bool
    hand: wakequeue.Held | None = None

    @property
    def digest(self) -> str:
        return deliver.digest(self.body)


@dataclasses.dataclass(frozen=True)
class Dest:
    """タスクを受ける、立っている部署。company は会社の名前、role は役の名前、dept は部署の 1 行（tree.build の物）、spot は順番待ちの置き場、
    to と heard は待ち受けの宛先とその印（convos.listener）、own は頼んだこの会話自身か。"""
    company: str
    role: str | None
    dept: Department
    spot: wakequeue.Spot
    to: str
    heard: WakeMark | None
    own: bool

    @property
    def name(self) -> str | None:
        return self.dept["attrs"].name

    @property
    def where(self) -> str:
        """見せる名前（会社/部署）。"""
        return f"{self.company}/{self.name or self.role}"


def queue_ask(ask: Ask, dest: Dest, talks: convos.Talks, notes: list[str], dry_run: bool) -> _Done:
    """立っている部署への --ask: 順番待ちに積み（同じ中身が積まれていればそのタスク番号を返す）、宛先の会社のログに知らせを
    足す。渡すのは部署の待ち受け（wake_hook.py）で、部署の窓には打たない（タスク番号 9dccfe・d70b23）。待ち受けが居なければ:
    - 窓に会話が居なければ attach で戻す（revive。戻った会話の始まりの待ち受けが渡す）。結果報告していないタスクを持つ部署（回答待ちを除く）には、
      戻す前に結果報告を促す 1 行（nudge_line）をログの知らせ（kind say）で置き、戻った会話の始まりの待ち受けが渡す。
    - 窓に会話が居れば、順番待ちが渡らずに止まった部署と同じに動かす（unstick.wake_stuck。ターンの途中ならターンの終わりの待ち受けが渡し、
      手が空いていれば裏の会話を止めて attach で起動し直す）。
    (終了の値, 積んだ〔か同じ中身が積まれていた〕タスクの id。宛先に届いていなければ None)。"""
    q = _QueueAsk(ask, dest, talks, notes)
    waiting = dest.spot.queued()
    same = q.same_in(waiting)
    if same:
        if not dry_run:
            q.notes += unstick.wake_stuck(dest.dept, dest.where, dest.spot, talks)
            q.link_goal(same.get("id"))
        return q.report_same(same)
    file = os.path.join(ask.inbox, f"{ask.id}-ask.md")
    if dry_run:
        return q.preview(waiting, file)
    path = deliver.put(ask.inbox, os.path.basename(file), ask.body)
    queued = q.enqueue(path)
    if not isinstance(queued, str):
        return queued
    convos.start_reading(dest.spot, q.notes)
    deliver.log(dest.spot.inbox, wake.notice(dest.to, wake.QUEUED, wake.Letter(ask.id, path, None), talks.ports.now()))
    failed = q.wake_dept()
    q.say(f"タスク {ask.id} → {dest.where}  {queued}" + (f"。{failed}" if failed else ""), f"- 本文: {path}")
    return 0, ask.id


class _QueueAsk:
    """queue_ask の 1 回分（積むタスク・受ける部署・会話を戻す材料・注記）と段（同じ中身の確かめ・dry-run の表示・錠の中のログと積み・部署を動かす）。
    終わる段は queue_ask と同じ組（終了の値, 届いたタスクの id）を返す。"""

    def __init__(self, ask: Ask, dest: Dest, talks: convos.Talks, notes: list[str]) -> None:
        self.ask, self.dest, self.talks, self.notes = ask, dest, talks, notes
        self.ports = talks.ports

    def say(self, *lines: str) -> None:
        """注記と行を出す。"""
        print("\n".join([*self.notes, *lines]))

    def same_in(self, waiting: Sequence[wakequeue.Found]) -> wakequeue.Found | None:
        """順番待ちの中の、同じ中身（digest）の 1 件か None。"""
        return next((q for q in waiting if q.get("digest") == self.ask.digest), None)

    def link_goal(self, task_id: AskId) -> None:
        """目標のログに、このタスクを結ぶ。"""
        queues.log_goal_link(self.ask.goal, task_id, self.ask.origin.get("name"), self.ports)

    def report_same(self, same: wakequeue.Found) -> _Done:
        """同じ中身が積まれていたので出力する（新しくは積まない）。"""
        self.say(f"タスク {same.get('id')} → {self.dest.where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）")
        return 0, same.get("id")

    def preview(self, waiting: Sequence[wakequeue.Found], file: str) -> _Done:
        """--dry-run: 積む先と、会話に渡す 1 行を出す。"""
        ask, dest = self.ask, self.dest
        line = deliver.ask_head(ask.id, ask.sender, ask.body, file) + deliver.tail(ask.required, "<dispatch.py>")   # 渡す側が自分の置き場で組む
        self.say(f"頼む先: {dest.where}  順番待ちに積む（{len(waiting) + 1} 件目。窓には打たない。"
                 + ("待ち受けが渡す）" if dest.heard else "待ち受けが居ないので、窓に会話が居なければ attach で戻し、"
                    "居れば手が空いてから裏で起動し直して、会話の始まりの待ち受けが渡す）"),
                 f"順番待ち: {wakequeue.queue_dir(dest.spot.inbox, dest.spot.place)}", f"会話に渡す 1 行: {line}",
                 "渡すときに書く属性: " + "、".join(f"company.{k}={v}" for k, v in ask.boss.items() if v))
        return 0, None

    def enqueue(self, path: str) -> _Done | str:
        """錠の中で、ログに積んだ行を足してから順番待ちに積む。積んだら、積んだ行の detail。積まずに終わるなら、終わりの組
        （宛先が畳まれた 1・同じ中身が先に積まれた 0）。"""
        ask, dest = self.ask, self.dest
        line = deliver.ask_head(ask.id, ask.sender, ask.body, path)   # 返し方のコマンドの字は渡す側が組む（deliver.queued_text）
        marks = {**ask.boss, "fresh": role.FRESH if ask.fresh else None, "ask-digest": ask.digest}
        with wakemark.ask_lock(dest.spot.inbox, dest.spot.place):
            # 錠の中で宛先の属性を読み直す（読んでから今までの間に --handover が宛先を畳んでいれば、誰も渡さない順番待ちに積まない）
            if moved_away(dest.dept["attrs"], self.ports.attrs(dest.dept["path"])):
                self.say(moved_text(dest.where))
                return 1, None
            # 同じ中身の確かめを錠の中でし直す（錠の外で見てから今までの間に、同じタスクを打ったほかの --ask が積んでいれば 2 度渡る）
            same = self.same_in(dest.spot.queued())
            if same:
                self.link_goal(same.get("id"))   # dry-run は錠の前で返っている
                return self.report_same(same)
            # 件が見えた時から、待ち受け・--take・--withdraw・--handover が取ったか移した行を書けるので、頼んだ行はその前に書く（射影は行を時刻の
            # 順に当てる）。書いた後に落ちて件が無ければ、--todo が注記に出し、--withdraw で閉じられる（逆の順だと、頼んだ行の無いタスクが渡る）
            detail = self.record(path)
            wakequeue.enqueue(dest.spot.inbox, dest.spot.place,
                              {"id": ask.id, "to": dest.to, "file": path, "line": line, "required": list(ask.required), "digest": ask.digest,
                               "marks": marks, "at": self.ports.now(), "from": ask.sender, "title": ask.title})
            if ask.hand:
                ask.hand.requeued()
        return detail

    def wake_dept(self) -> str | None:
        """積んだ後に部署を動かす。戻せなかったときだけ、その訳をログの nudged の行に残し、出す文を返す。"""
        dest, dept = self.dest, self.dest.dept
        failed = None
        if dest.own:
            pass   # 宛先は頼んだこの会話（calls.hand_over）で、動いている。戻しも 1 行も要らない（ターンの終わりの待ち受けが渡す）
        elif not dest.heard and convos.live_window(dept, self.ports) is None:
            if not dept.get("head_office"):
                self.notes += convos.nudge_notice(dept, dest.to, dest.spot.inbox, self.ports)
            pane, said = convos.revive(dept, self.talks)
            self.notes.append(said)
            if pane is None:
                # タスクは積んだので届いている（--forward は閉じてよい）。戻せなかったことはログと出力に残す
                failed = f"部署の会話を戻せなかった（{said}）。会話が戻れば、その始まりの待ち受けが渡す"
                deliver.log(dest.spot.inbox, {"id": self.ask.id, "kind": "nudged", "at": self.ports.now(), "place": dept["path"], "pane": None,
                                              "why": "順番待ちに積んだとき、部署の窓に会話が居なかった", "status": "failed", "detail": said})
        else:   # 待ち受けが居ても渡らずに止まっていれば動かす。居なければ、ターンの途中ならターンの終わりに張られ、手が空いていれば起動し直す
            self.notes += unstick.wake_stuck(dept, dest.where, dest.spot, self.talks)
        return failed

    def record(self, path: str) -> str:
        """ログに積んだ行を足し、目標に結ぶ。行の detail を返す。"""
        ask, dest, dept = self.ask, self.dest, self.dest.dept
        n = len(dest.spot.queued()) + 1
        detail = f"順番待ちに積んだ（{n} 件目。{'待ち受けが渡す' if dest.heard else '部署の待ち受けが張られたら渡す'}）"
        queues.log_ask(ask.inbox, deptattrs.Attrs.of(ask.boss).boss_inbox,
                       {"id": ask.id, "kind": "ask", "at": self.ports.now(), "status": "queued", "detail": detail, **ask.links, "from": ask.origin,
                        "to": {"company": dest.company, "name": dest.name, "role": dest.role, "branch": dept["branch"], "path": dept["path"],
                               "pane": None, "wake": dest.to}, "file": path, "title": ask.title})
        self.link_goal(ask.id)
        return detail
