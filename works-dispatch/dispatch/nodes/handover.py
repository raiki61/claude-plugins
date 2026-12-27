#!/usr/bin/env python3
"""handover ノード: 部署か窓口の受け持ちを、同じ会社のほかの部署（後継）へ移す（dispatch.py --handover）の中身。流れ（どの順に呼ぶか）は
handover.py が持つ。

移すのは宛先（名前）で、タスク番号は替えない。ログ（log.jsonl）は追記だけなので、前の行は書き換えず、移したことを kind handover の行で
足す（started と done の 2 行。途中で落ちたら、started で done の無い行から同じ手順を続ける）。後で読む側は、この行で読み替える:

- 宛先: 後継の属性 company.former-names に前の名前を足す（--ask・--land・会社の形の desk は前の名前でも後継を引く。gitx.former_names）。
- 待ち受け: 後継の属性 company.inherited（JSON の並び。読み方は gitx.inherited）の since（ログのバイトの位置）より後の、前の名前宛ての知らせだけを後継の物と
  見る（since より前は前の部署が読んだか、移すときに後継の宛先へ写し直した物。wake.watch の since）。
- 結果報告の返し先: 依頼元が前の部署で、移すより前に頼んだ物なら、依頼元の受信箱のログの handover の行で後継に読み替える（successor）。後継が後で名前を替えていれば、後継の場所の
  company.former-names で今の名前に読み替える（renamed）。前の会話のペインに打ち込まない。
- 順番待ちと保留のタスクの宛先: 移したタスク 1 件ごとに kind inherited の行（to が後継）を足す。タスクの一覧・--tree・回答待ちの輪は、この行で
  後継の物と読む（taskcore/ledger・logrow.placed）。
"""

from __future__ import annotations

import typing

from kit import filex
import deptattrs
import gitx
from taskcore import logrow

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from collections.abc import Iterable, Sequence
    from delivertypes import Heir
    from depttypes import BossRef
    from taskcore.viewtypes import LogRow, RowParty

KIND: typing.Final = "handover"
STARTED: typing.Final = "started"
DONE: typing.Final = "done"
INHERITED: typing.Final = "inherited"   # 順番待ちか保留のまま後継へ移ったタスク 1 件の行


def rows_of(records: Iterable[LogRow], hid: str | None = None) -> list[LogRow]:
    """ログの行のうち handover の行（hid を渡せばその id の物）。"""
    return [r for r in records if r.get("kind") == KIND and (hid is None or r.get("id") == hid)]


def unfinished(records: Sequence[LogRow], from_name: str, to_place: str) -> LogRow | None:
    """前の名前と後継の場所（worktree の git_dir）が同じで、started のまま done の無い handover の行（最後の 1 件）。無ければ None。"""
    done = {r.get("id") for r in rows_of(records) if r.get("status") == DONE}
    hits = [r for r in rows_of(records) if r.get("status") == STARTED and r.get("id") not in done
            and logrow.party_of(r.get("from")).get("name") == from_name
            and filex.same(logrow.party_of(r.get("to")).get("place") or "", to_place)]
    return hits[-1] if hits else None


STAMP = 15   # タスク番号の頭の時刻（UTC の YYYYMMDD-HHMMSS。deliver.new_id）の字数


def _matches(row: LogRow, boss: BossRef) -> bool:
    """依頼元が、その handover の行の前の部署か。名前（前の名前を含む）で見る（会話の id だけでは見ない。前の会話が引き継ぎの後に
    --desk でほかの名前を名乗っても、その名前のタスクを後継へ横取りしない）。"""
    src = logrow.party_of(row.get("from"))
    return bool(boss.get("name")) and boss["name"] in [src.get("name"), *(src.get("former") or [])]


def _before(ask: AskId | None, row: LogRow) -> bool:
    """タスク番号 ask が、その handover より前に頼まれたか（どちらもタスク番号の頭の時刻で比べる。比べられなければ偽）。"""
    a, h = (ask or "")[:STAMP], (row.get("id") or "")[:STAMP]
    return len(a) == STAMP == len(h) and a[8:9] == "-" == h[8:9] and a.replace("-", "").isdigit() and h.replace("-", "").isdigit() \
        and a <= h


def successor(records: Sequence[LogRow], boss: BossRef, ask: AskId | None) -> Heir | None:
    """タスク番号 ask の依頼元（{name, session, account, pane, inbox}）が、移した前の部署なら、後継に読み替えた依頼元。読み替える物が無ければ
    None。records は依頼元の受信箱のログの行。移すより前に頼んだ物だけ読み替える（移した後に同じ名前で頼んだ物は、その依頼元へ返す）。
    後継がさらに移していれば先までたどる（同じ行を 2 度は使わない）。"""
    used: set[str | None] = set()
    out: Heir | None = None
    current: BossRef = boss
    started: list[LogRow] = [r for r in rows_of(records) if r.get("status") == STARTED]
    while True:
        hit: LogRow | None = next((r for r in reversed(started) if r.get("id") not in used and _matches(r, current) and _before(ask, r)), None)
        if hit is None:
            return out
        via = hit["id"]
        assert via is not None   # 始めの行は、引き継ぎの番号を付けて書く（handover.py）
        used.add(via)
        to = logrow.party_of(hit.get("to"))
        current = {"name": to.get("name"), "session": to.get("session"), "account": to.get("account"), "pane": to.get("pane")}
        out = {"name": to.get("name"), "session": to.get("session"), "account": to.get("account"), "pane": to.get("pane"),
               "via": via, "path": to.get("path")}


def renamed(heir: Heir | None, attrs: deptattrs.Attrs) -> Heir | None:
    """後継（successor の返り値）が引き継ぎの後に --desk か --reorg で名前を替えていれば、今の名前に読み替えた後継。替えていなければ
    heir のまま。attrs は後継の場所（handover の行の to.path）の今の属性で、その前の名前（company.former-names）に引き継ぎの行の名前が
    在るときだけ読み替える（handover の行は移した時の名前のままで、後で名乗り替えた名前を結果報告の担当者に書くと止まった。タスク番号 6d331c）。"""
    name = attrs.name
    if not heir or not name or name == heir.get("name") or heir.get("name") not in gitx.former_names(attrs):
        return heir
    return {**heir, "name": name}


def inherited(task: AskId, to: RowParty, hid: str, now: float) -> LogRow:
    """タスク task が、引き継ぎ hid で後継 to（{company, name, path}。ask の行の to と同じ形）へ移ったことを残すログの行。"""
    return {"id": task, "kind": INHERITED, "at": now, "to": to, KIND: hid}


def logged(records: Iterable[LogRow], kind: str, hid: str) -> set[str | None]:
    """引き継ぎ hid で、種類 kind の行をもう書いたタスク番号の集まり（打ち直しで 2 度書かない）。"""
    return {r.get("id") for r in records if r.get("kind") == kind and r.get(KIND) == hid}


def copy_key(r: LogRow) -> tuple[object, ...]:
    """写し直した知らせと元の知らせを結ぶ鍵（打ち直しで同じ知らせを 2 度写さない）。"""
    return (r.get("id"), r.get("kind"), r.get("file"), r.get("at"), r.get("to"))


def copies(records: Iterable[LogRow], hid: str) -> set[tuple[object, ...]]:
    """その handover で写し直した知らせの元の鍵の集まり。"""
    return {tuple(r["copied"]) for r in records if r.get(KIND) == hid and isinstance(r.get("copied"), list)}


def copied(r: LogRow, to: str, hid: str) -> LogRow:
    """前の宛先宛ての知らせ r を、後継の宛先 to 宛てに写し直した行。"""
    return {**r, "to": to, KIND: hid, "copied": list(copy_key(r))}
