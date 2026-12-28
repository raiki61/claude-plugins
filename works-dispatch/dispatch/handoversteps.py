"""引き継ぎ（--handover）の、書く手順。前の部署か窓口の受け持ちを、後継へどの順に移すかと、途中で落ちた後の打ち直しで同じ手順を続けられる
（どの手順も 2 度打って同じ）ための決まりを持つ。移せるかの確かめと、移す物の一覧は handover.py、ログの行の形は nodes/handover.py が持つ。
"""

from __future__ import annotations

import dataclasses
import json
import os
import typing

from kit import filex
import deptattrs
import gitx
import askflow
import delivers
import queues
import wakequeue
import wakestate
from taskcore import logrow
from nodes import deliver, handover as ho, provision, wake

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Sequence
    from companytypes import Role
    from delivertypes import Parked
    from taskcore.viewtypes import LogRow, RowParty
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Company:
    """前の部署と後継が共に居る会社: 会社の名前・代表の clone（root）・受信箱（inbox）。引き継ぎは同じ会社の中だけなので 1 つで足りる。"""
    name: str
    root: str
    inbox: InboxDir

    @property
    def log(self) -> str:
        """受信箱のログ（log.jsonl）のパス。"""
        return os.path.join(self.inbox, deliver.LOG)


@dataclasses.dataclass(frozen=True)
class Prev:
    """前の部署か窓口: 移す元の名前・場所（path は worktree、place はその git ディレクトリ。初めての引き継ぎではどちらも在り〔handover.py が確かめる〕、続きでは無いことがある）・属性・本社の窓口か（head）。
    続きでは、始めた時にログの行に書いた値。"""
    name: str
    path: str | None
    place: GitDir | None
    attrs: deptattrs.Attrs
    head: bool | None

    def queued(self, inbox: InboxDir) -> list[wakequeue.Found]:
        """受信箱 inbox の、前の部署の順番待ちの並び。場所が無ければ空（順番待ちの置き場は場所で決まる）。"""
        spot = wakequeue.Spot.of(inbox, self.place)
        return spot.queued() if spot else []

    def read_pos(self, inbox: InboxDir) -> int | None:
        """前の部署の待ち受けが、受信箱 inbox のログを読んだ所。場所が無いか、読んだ所が無ければ None。"""
        return wakestate.read_pos(inbox, self.place) if self.place else None


@dataclasses.dataclass(frozen=True)
class Heir:
    """後継の部署: 名前・場所（path は worktree、place はその git ディレクトリ）・宛先（address。「会社/名前」）・会社の形の役の項目（role）。"""
    name: str
    path: str
    place: GitDir
    address: str
    role: Role | None


@dataclasses.dataclass(frozen=True)
class Begun:
    """始めた引き継ぎ: 番号（id）と、始めた時に決めてログの started の行に書いた物 — 前の宛先の並び（names）・前の部署が読んだ所（pos。
    分からなければ None）・その時のログの終わり（end）・順番待ちに在ったタスク番号（queue）。打ち直した続きも、同じ値で手順を回す。"""
    id: AskId
    names: list[str]
    pos: int | None
    end: int
    queue: list[AskId]

    @classmethod
    def of(cls, row: LogRow) -> Begun:
        """ログの started の行 row から。"""
        src, hid = logrow.party_of(row.get("from")), row["id"]
        assert hid is not None   # 始めの行は、引き継ぎの番号を付けて書く（handover.py）
        return cls(hid, src.get("names") or [], src.get("pos"), src.get("end") or 0, row.get("queue") or [])


def unread(path: str, start: int | None, end: int | None, names: Sequence[str]) -> list[LogRow]:
    """ログの start〜end バイトの、names（宛先の並び）宛ての知らせの行の並び（待ち受けと同じ見分け。wake.mine）。"""
    if start is None or end is None or start >= end:
        return []
    rows = typing.cast("list[LogRow]", filex.read_jsonl(path, start, end).rows)   # JSON の物なのは filex が確かめた。中身は読む側が確かめる
    return [r for r in rows if wake.mine(r, names)]


@dataclasses.dataclass(frozen=True)
class Steps:
    """引き継ぎ 1 件を、どこ（company）で、始めた時の値（begun）のまま、誰（prev）から誰（heir）へ移すか。carry_out が手順を順に回す。"""
    ports: Ports
    company: Company
    begun: Begun
    prev: Prev
    heir: Heir

    def carry_out(self, parked: Sequence[Parked]) -> tuple[list[str], bool]:
        """引き継ぎの手順（どれも 2 度打って同じ）。parked は前の部署の保留のタスク。(出す行の並び, 済ませたか)。止める訳は、前の場所の
        属性を消す前に全部見る。"""
        ports, prev = self.ports, self.prev
        refused = self._gate_left_queue()
        if refused:
            return refused, False
        records = deliver.records(self.company.inbox)
        out = self._inherit_attrs(parked, records)
        # 2. 未読の知らせを写し直す（後継の待ち受けは動いていないので、写した行は後継が次に読む）
        out += self._copy_unread(records)
        # 4. 前の場所の属性を全部消す（本社なら窓口を解く）。この後は、前の場所を宛てた --ask が錠の中で読み直して止まる（askqueue.moved_away）
        left = ports.git.worktree_attrs(prev.path) if prev.path else {}   # 知らない名前の物も消すので、型に直す前の dict で読む
        if prev.path and left:
            provision.mark(prev.path, self.company.root, {**{k: None for k in left}, gitx.OWN_ID: None}, ports.git)
            out.append(f"- {prev.path} の company.* を消した")
        return out + self._move_queue(records), True

    def _gate_left_queue(self) -> list[str] | None:
        """手順 0。後継の役が受けない順番待ちが積まれていれば、止める行の並び。無ければ None。"""
        # 0. 引き継ぎを始めた後に前の部署の順番待ちに積まれた件は、ここで後継の役の ask_check を通す（通らなければ何も替えずに止める）
        left_queue = self.prev.queued(self.company.inbox)
        bad = delivers.gate_queued([q for q in left_queue if q["id"] not in set(self.begun.queue)], self.heir.role,
                                   f"{self.company.name}/{self.heir.name}", self.company.root, self.ports)
        if bad:
            return [f"止めた: 引き継ぎ {self.begun.id} を始めた後に前の部署の順番待ちに積まれたタスクを、後継の役が受けない（移さない）"] \
                + [f"  {x}" for x in bad] + ["- その件を依頼元が中止するか、後継の役の ask_check が受ける形にしてから打ち直す（残りの手順を続ける）"]
        return None

    def _log_inherited(self, task: AskId, boss_inbox: InboxDir | None, records: Sequence[LogRow]) -> None:
        """タスク task の宛先が後継に替わった行を、依頼元の会社（boss_inbox）と後継の会社の受信箱のログに足す（--take と同じ 2 か所。依頼元の
        会社の待ち受けは自分の受信箱だけで回答待ちの輪を見る）。もう書いたかは後継の会社のログ records で見るので、そちらを後に書く。"""
        hid, heir = self.begun.id, self.heir
        if task not in ho.logged(records, ho.INHERITED, hid):
            to: RowParty = {"company": self.company.name, "name": heir.name, "path": heir.path}
            deliver.log_each([boss_inbox, self.company.inbox], ho.inherited(task, to, hid, self.ports.now()))

    def _inherit_attrs(self, parked: Sequence[Parked], records: Sequence[LogRow]) -> list[str]:
        """手順 1。後継の属性に、前の名前と継いだ物と（まだ継いでいなければ）保留のタスクを書く。出す行の並び。"""
        # 1. 後継の属性: 前の名前と継いだ物。保留のタスクは、まだ継いでいない（この引き継ぎの印が無い）ときだけ移す（打ち直しで、後継が
        #    もう --for で返して外した物を戻さない）
        begun, prev, heir = self.begun, self.prev, self.heir
        succ = self.ports.attrs(heir.path)
        entries = gitx.inherited(succ)
        first = not any(x.get("id") == begun.id for x in entries)
        if first:
            entries.append({"id": begun.id, "from": prev.name, "names": begun.names, "place": prev.path, "session": prev.attrs.session,
                            "since": begun.end, "desk": bool(prev.head)})
        former = [n for n in gitx.former_names(succ) + [prev.name] + list(gitx.former_names(prev.attrs)) if n != succ.name]
        held = deliver.parked_of(succ)
        moved = [p for p in parked if p["id"] not in {x["id"] for x in held}] if first else []
        # 行は印より先に書く（印の後で落ちると、打ち直しが first=False で、移した保留を知らない）
        for p in moved:
            self._log_inherited(p["id"], p.get("boss-inbox"), records)
        # 引き継ぎの印は最後に書く（mark は 1 つずつ書くので、印を先に書いて保留を書けずに落ちると、打ち直しが first=False で保留を移さない）
        provision.mark(heir.path, self.company.root,
                       {"former-names": json.dumps(list(dict.fromkeys(former)), ensure_ascii=False),
                        deliver.PARKED: json.dumps(held + moved, ensure_ascii=False) if held or moved else None,
                        gitx.INHERITED: json.dumps(entries, ensure_ascii=False)},
                       self.ports.git)
        out = [f"- company.former-names に {prev.name} を足し、company.{gitx.INHERITED} に引き継ぎ {begun.id} を書いた"]
        if moved:
            out.append(f"- 保留のタスク {'、'.join(p['id'] for p in moved)} を移した（答えは --deliver --for <タスク番号> で返す）")
        return out

    def _copy_unread(self, records: Sequence[LogRow]) -> list[str]:
        """手順 2・3。未読の知らせを後継宛てに写し直し、後継に読んだ所が無ければ移した時のログの終わりを書く。出す行の並び。"""
        begun, inbox, to = self.begun, self.company.inbox, self.heir.address
        done = ho.copies(records, begun.id)
        copies = [r for r in unread(self.company.log, begun.end if begun.pos is None else begun.pos, begun.end, begun.names)
                  if tuple(ho.copy_key(r)) not in done]
        for r in copies:
            deliver.log(inbox, ho.copied(r, to, begun.id))
        # 3. 後継に読んだ所が無ければ、移した時のログの終わりを書く（初めての待ち受けがログの終わりから読み始めて、写した行を取りこぼさない）
        wakestate.start_pos(inbox, self.heir.place, begun.end)
        return [f"- 未読の知らせ {len(copies)} 件を {to} 宛てに写し直した"]

    def _move_queue(self, records: Sequence[LogRow]) -> list[str]:
        """手順 5。前の部署の順番待ちを後継へ移す。出す行の並び。"""
        out = []
        hid, inbox, heir = self.begun.id, self.company.inbox, self.heir
        # 5. 順番待ちを移す。1 件ずつ、宛先を書き直してから rename で後継の順番待ちへ移す（件はいつもどちらか 1 か所にだけ在るので、
        #    途中で落ちても 2 度渡らず、中止などが片方にだけ効くこともない）。ログの行は、順番待ちの錠の中で件がまだ在ると分かってから、
        #    移す前に書く（ほかが取った件を後継の物と書かず、書いた後に落ちても打ち直しが移す）。引き継ぎの id で 2 度書かない
        fresh = askflow.FRESH if heir.role and heir.role.get("context") == askflow.NEW else None
        logged = ho.logged(records, wake.QUEUED, hid)

        def to_heir(now: wakequeue.Item) -> wakequeue.Item:
            marks = now.get("marks") or {}
            if now["id"] not in logged:
                deliver.log(inbox, {**wake.notice(heir.address, wake.QUEUED, wake.Letter(now["id"], now.get("file"), None), self.ports.now()), ho.KIND: hid})
            self._log_inherited(now["id"], deptattrs.Attrs.of(marks).boss_inbox, records)
            return {**now, "to": heir.address, "marks": {**marks, "fresh": fresh}}
        for q in self.prev.queued(inbox):
            moved = wakequeue.move(q, inbox, heir.place, to_heir)
            out.append(f"- 順番待ちの {q['id']} を移した" if moved else f"- 順番待ちの {q['id']} は、移す前にほかが取ったか中止したので移さない")
        return out
