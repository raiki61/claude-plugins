"""依頼元（boss）と親のタスク（cause）を決める部品。部署の属性と、ログの行の依頼元の鍵（`BOSS_KEYS`・`BOSS_FIELDS`）・渡された依頼元を借りる
（`lent_boss`・`desk_boss`）・打った場所が受けているタスクとその依頼元（`cause_of`・`cause_boss_of`）。--ask の段の並び（askflow.py）は持たない。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。
"""

from __future__ import annotations

import typing

import deptattrs
import gitx
import deliver_target
from nodes import deliver

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    import argparse
    from collections.abc import Callable, Mapping, Sequence
    from companytypes import Company
    from gittypes import Git
    from taskcore.viewtypes import RowParty
    from wiring import Ports
    from asktypes import Marks


# 依頼元の属性の鍵と、ログの行の依頼元（forwarded の行の boss・cause_boss）の鍵
BOSS_KEYS = deliver.BOSS_KEYS
BOSS_FIELDS = dict(zip(BOSS_KEYS, ("name", "session", "account", "pane", "inbox")))


def party_of(attrs: deptattrs.Attrs) -> RowParty:
    """部署の属性の依頼元を、ログの行の依頼元の形（BOSS_FIELDS の名前）にする。"""
    return {"name": attrs.boss, "session": attrs.boss_session, "account": attrs.boss_account, "pane": attrs.boss_pane, "inbox": attrs.boss_inbox}


def _named(marks: Mapping[str, str | None]) -> bool:
    """依頼元の属性に、名前か会話の id が在るか。"""
    attrs = deptattrs.Attrs.of(marks)
    return bool(attrs.boss or attrs.boss_session)


def lent_boss(given: Mapping[str, str | None], cause_boss: RowParty | None, desk: Callable[[], Marks | None], fallback_name: str | None = None, base: Mapping[str, str | None] | None = None) -> Marks:
    """依頼元の返り先を決める順番を 1 か所に持つ。渡された依頼元 given（部署の属性の形。ask の鍵は除く）→ 親のタスク（cause）の依頼元
    cause_boss → 頼む側の会社の窓口（desk が返す）→ ツールの役の名前 fallback_name（会話の外から --call したツールのタスク。
    窓口も決まらないとき、役の名前を依頼元に残す）。前の物が決まれば後ろは見ない。base は呼ぶ側が今持つ依頼元の属性で、決めた物を
    base に重ねても依頼元が空のときだけ fallback_name を使う（受信箱は、重ねた物が空なら base の物）。
    どれも決まらなければ given のまま。依頼元の無いまま回すと、立った部署の結果報告が受信箱を引けずに止まり、--done も断られる。"""
    lent = {k: v for k, v in given.items() if k != "ask"}
    if not _named(lent):
        if cause_boss:
            lent = {"boss": cause_boss.get("name"), "boss-session": cause_boss.get("session"), "boss-account": cause_boss.get("account"),
                    "boss-pane": cause_boss.get("pane"), "boss-inbox": cause_boss.get("inbox")}
        else:
            lent = desk() or lent
    merged = {**(base or {}), **lent}
    if fallback_name and not _named(merged):
        return {**lent, "boss": fallback_name, "boss-inbox": deptattrs.Attrs.of(merged).boss_inbox or deptattrs.Attrs.of(base or {}).boss_inbox}
    return lent


def desk_boss(company: str, companies: Sequence[Company], here_root: str | None, current: Callable[[Company, str], str], git: Git) -> Marks | None:
    """会社 company（名前）の窓口を依頼元にする属性か None（窓口が決まらない）。依頼元の名前の待ち受けが結果報告を受ける（starts._boss と
    同じく、会話の id は持たない）。リマインダーのタスクと、依頼元の無い合図のタスク（lent_boss）が使う。"""
    try:
        got = deliver_target.find_target(deliver_target.Book(companies, here_root, current), company)
    except deliver_target.DeliverError:
        return None
    common, desk = git.common_dir(got["company"]["root"]), got["department"]["attrs"].name if got["department"] else None
    if not common or not desk:
        return None
    return {"boss": desk, "boss-account": None, "boss-session": None, "boss-pane": None, "boss-inbox": deliver.inbox_of(common)}


def cause_of(a: argparse.Namespace, here: str, ports: Ports) -> AskId | None:
    """タスクの行の cause（このタスクを打った場所が、そのとき受けていて、まだ結果報告していないタスク番号。ログのタスクの木の親。
    docs/ledger.md）。合図で回したタスクは、メインブランチに入れた部署のタスク。受けているタスクが無い場所（窓口・持ち主の会話）は None。"""
    given = deptattrs.Attrs.of(getattr(a, "from_boss", None) or {}).ask
    if given:
        return given
    try:
        attrs = ports.attrs(here)
    except (gitx.GitError, OSError):
        return None
    held = attrs.ask
    return held if held and attrs.delivered != held else None


def cause_boss_of(a: argparse.Namespace, here: str, ports: Ports, cause: AskId | None) -> RowParty | None:
    """タスクの行の cause_boss（cause のタスクの依頼元。forwarded の行の boss と同じ形）か None。子のタスクの答えを --deliver --for で
    元の依頼元へ返すときに引く（元のタスクの依頼元は、部署の属性が次のタスクで書き替わると、ほかに残らない）。"""
    if not cause:
        return None
    boss = deptattrs.Attrs.of(getattr(a, "from_boss", None) or {})
    if boss.ask != cause:
        try:
            boss = ports.attrs(here)
        except (gitx.GitError, OSError):
            return None
        if boss.ask != cause:
            return None
    if not (boss.boss or boss.boss_session):
        return None   # 依頼元の分からないタスク: 中身の無い写しを書かない（--for は元のタスクの行から引き直す）
    return party_of(boss)
