"""結果報告（--deliver）を送った後の閉じ方（結果報告済みの印・依頼元が自分自身のときの閉じ方・代表の clone のメインブランチのそろえ）と、
ログの status の値。段の並びは delivers.py、返すタスクの引き当ては deliver_find.py、依頼元への届け方は deliver_reach.py が
持つ。流れから呼ばれる部品。
"""

from __future__ import annotations

import dataclasses
import json
import os
import typing

from kit import filex
import config
import deliver_front
import deptattrs
import endings
import gitx
import landafter
from nodes import deliver, land, provision, tree

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from collections.abc import Mapping
    from delivertypes import Parked
    from gittypes import Git
    from taskcore.viewtypes import LogRow
    from wiring import Ports


POSTED: typing.Final = "posted"   # 結果報告のログの status: 依頼元の窓が無いので、依頼元の名前に宛てた知らせをログに置いた（結果報告済みにする）
OUTSIDE: typing.Final = "outside"   # 結果報告のログの status: 依頼元が外の依頼元（inboxio.is_outside。会話を持たない）なので、知らせを置かず、結果報告の行だけで返した
                      # （結果報告済みにする。依頼元は --todo <タスク番号> --json か API で、行と要約のファイルを読む）
SELF: typing.Final = "self"   # 結果報告のログの status: 依頼元がこの部署自身（引き継ぎで依頼元の受け持ちを継いだ）なので、知らせずに閉じた


@dataclasses.dataclass(frozen=True)
class Dept:
    """結果報告を出す部署: 外への口 ports で触る作業場 cwd と、その共通の .git common（git の場所でなければ None）と、作業場の属性 mine
    （返すタスクに読み替える前の物）。"""
    ports: Ports
    cwd: str
    common: str | None
    mine: deptattrs.Attrs

    def mark(self, marks: Mapping[str, str | None]) -> None:
        """作業場の属性を書き換える（値が None の鍵は消す）。書けなければ gitx.GitError か OSError。"""
        assert self.common is not None   # 部署の属性が在る場所は git の作業場
        provision.mark(self.cwd, gitx.root_of(self.common), marks, self.ports.git)


@dataclasses.dataclass(frozen=True)
class Returned:
    """返すタスク: attrs は、ask と依頼元（boss 一式）を返すタスクの物に読み替えた部署の属性。for_ask は --for で回したタスクへ返すときの
    番号、shelved は保留のタスクへ返すときの保留の件（どちらも無ければ、今受けているタスクか、前に結果報告したタスクの続き）。"""
    attrs: deptattrs.Attrs
    for_ask: AskId | None = None
    shelved: Parked | None = None

    @property
    def ask_id(self) -> AskId | None:
        return self.attrs.ask

    def row_fields(self) -> LogRow:
        """結果報告の行に足す鍵。保留のタスクへの返しは、そのタスクを閉じる結果報告なので for を書かない（parked を書く）。"""
        if self.shelved:
            return {"parked": True}
        return {"for": self.for_ask} if self.for_ask else {}


def to_self(mine: deptattrs.Attrs, attrs: deptattrs.Attrs, own_inbox: InboxDir) -> bool:
    """依頼元（attrs の boss 一式。引き継ぎで読み替えた後の物）がこの部署自身か: 依頼元の受信箱がこの部署の会社の物で、依頼元の名前が
    この部署の今の名前か --handover で継いだ名前か、依頼元の会話の id がこの部署の会話の id。--reorg --name で替える前の名前は見ない
    （替えた後にその名前を名乗ったほかの部署への結果報告を、自分宛てと見て閉じない）。"""
    inbox = attrs.boss_inbox
    if not inbox or not filex.same(inbox, own_inbox):
        return False
    names = [mine.name, *gitx.inherited_names(mine)]
    return bool(attrs.boss and attrs.boss in names
                or attrs.boss_session and attrs.boss_session == mine.session)


def sent_to(dept: Dept, inbox: InboxDir) -> list[str]:
    """結果報告の行を書いた受信箱 inbox を、作業場の属性 company.delivered-to（deliver.DELIVERED_TO）に足す。タスクの有無・届き方に
    よらず、行を書いたら控える（その作業場の結果報告を、どの会社の受信箱からも引けるように。deliver.place_inboxes が読む）。
    部署でない場所（common が無い・役が無い）には書かない。出す行の並び。"""
    if not dept.common or not dept.mine.role:
        return []
    try:
        had = deliver.delivered_to(dept.mine, strict=True)
        if inbox in had:
            return []
        dept.mark({deliver.DELIVERED_TO: json.dumps(had + [inbox], ensure_ascii=False)})
    except (gitx.GitError, OSError) as e:
        return [f"結果報告を書いた受信箱を company.{deliver.DELIVERED_TO} に控えられなかった（{e}）。この部署の会話に開いた持ち主の問いが添えられないことがある"]
    return []


def closed_marks(dept: Dept, returned: Returned) -> list[str]:
    """結果報告が届いた（か、知らせを置いた・自分宛てで閉じた）後の印: 今のタスク（部署の属性の ask）なら結果報告済み、保留のタスクなら保留から外す。
    --for で回して閉じたタスクや、前に結果報告したタスクの続き（今のタスクでない番号）へ返したなら印は変えない。出す行の並び。"""
    ask_id, shelved = returned.ask_id, returned.shelved
    if shelved:
        rest = [p for p in endings.parked_of(dept.mine) if p["id"] != shelved["id"]]
        marks: dict[str, str | None] = {endings.PARKED: json.dumps(rest, ensure_ascii=False) if rest else None}
    elif ask_id and not returned.for_ask and ask_id == dept.mine.ask:
        marks = {"delivered": ask_id, endings.WAITING: None, endings.WAITING_WHY: None}
    else:
        return []
    try:
        dept.mark(marks)
    except (gitx.GitError, OSError) as e:
        what = f"保留のタスク {ask_id} を company.{endings.PARKED} から外せなかった" if shelved else "結果報告済みの印（company.delivered）を書けなかった"
        return [f"{what}（{e}）。Stop フックが差し戻し続ける（上限まで）"]
    return []


def deliver_self(a: argparse.Namespace, dept: Dept, returned: Returned, report: deliver.Report, notes: list[str]) -> int:
    """依頼元がこの部署自身の結果報告: 知らせずに、要約を受信箱に置き、ログに status self で書いて閉じる。終了の値。引き継ぎ（--handover）で
    依頼元の受け持ちを継いだとき、継ぐ前に依頼元の部署から受けたタスク（と、その部署が回したタスクの --for の返し）がこれになる。
    自分の窓に打ち込むと、自分の入力に割り込む。"""
    ports, mine, attrs = dept.ports, dept.mine, returned.attrs
    inbox = attrs.boss_inbox
    assert inbox is not None   # 呼ぶ側（_deliver_to_self）が、依頼元の受信箱がこの会社の物と見てから呼ぶ
    file_id = deliver.new_id(ports.now())
    target = os.path.join(inbox, f"{file_id}-deliver.md")
    how = f"依頼元 {attrs.boss or '-'} はこの部署自身（引き継ぎで継いだ受け持ち）。知らせずに閉じる"
    if a.dry_run:
        print("\n".join(notes + [f"送り先: {attrs.boss or '-'}  {how}", f"受信箱: {target}"]))
        return 0
    path = deliver.put(inbox, os.path.basename(target), report.text())
    deliver.log(inbox, {"id": file_id, "kind": "deliver", "ask": returned.ask_id, "at": ports.now(), "status": SELF, "detail": how,
                        "from": {"name": mine.name, "account": mine.account, "session": mine.session,
                                 "branch": report.branch, "place": dept.cwd},
                        "to": {"name": attrs.boss, "account": attrs.boss_account, "session": attrs.boss_session,
                               "pane": None, "wake": None},
                        "file": path, "holders": deliver_front.holders_of(report.questions), "review": report.review,
                        **returned.row_fields()})
    notes += sent_to(dept, inbox)
    notes += closed_marks(dept, returned)
    if dept.common:
        notes += follow_main(gitx.root_of(dept.common), config.folder_of(a.config, os.environ), attrs.role, ports.git)
    print("\n".join(notes + [f"結果報告 {file_id} → {attrs.boss or '依頼元'}  {SELF}（{how}）", f"- 要約: {path}"]))
    return 0


def follow_main(source: str, settings: str, role_name: str | None, g: Git) -> list[str]:
    """結果報告の後に、部署の会社の代表の clone のメインブランチを origin のメインブランチにそろえる（そろえられなければ窓口に知らせる。landafter.catch_up）。
    --land（取り込み方 ff-after-ci）を使う会社だけ。部署が --land を通さずに手で push しても、成果が代表の clone に届く。出す行の並び。"""
    info = tree.read_info(source, settings, g)
    rules = land.read_rules(info.get("path"), role_name, info.get("text"))
    if rules["mode"] != "ff-after-ci":
        return []
    try:
        main = rules["main"] or g.default_branch(source)
    except gitx.GitError as e:
        return [f"注記: メインブランチの名前を読めないので、代表の clone をそろえていない（{e}）"]
    return landafter.catch_up(source, info, main, g) if main else []
