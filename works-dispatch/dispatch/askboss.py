"""依頼元（boss）と親のタスク（cause）を決める部品。部署の属性と、ログの行の依頼元の鍵（`BOSS_KEYS`・`BOSS_FIELDS`）・渡された依頼元を借りる
（`lent_boss`・`desk_boss`）・打った場所が受けているタスクとその依頼元（`cause_of`・`cause_boss_of`）。--ask の段の並び（orders.py）は持たない。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。
"""

import gitx
import deliver_target
from nodes import deliver


# 依頼元の属性の鍵と、ログの行の依頼元（forwarded の行の boss・cause_boss）の鍵
BOSS_KEYS = deliver.BOSS_KEYS
BOSS_FIELDS = dict(zip(BOSS_KEYS, ("name", "session", "account", "pane", "inbox")))


def lent_boss(given, cause_boss, desk):
    """渡された依頼元 given（部署の属性の形。ask の鍵は除く）。given に依頼元が無いとき（合図で回したタスクで、メインブランチに入れた部署が
    機械の上げ〔works-factory-pin〕の作業場だった --land など。--take で回し直す件に依頼元が空で残っていたときも）は、このタスクの親
    （cause）の依頼元、それも無ければ頼む側の会社（--land を打った部署のいる会社）の窓口（desk が
    返す。決まらなければ given のまま）。依頼元の無いまま回すと、立った部署の結果報告が受信箱を引けずに止まる（2026-10-29 のタスク cee7e1。
    寿命の語を英単語にそろえる部署の --land の機械の上げが打った --land の CI の見張りのタスク。タスク 2c4310）。"""
    lent = {k: v for k, v in given.items() if k != "ask"}
    if lent.get("boss") or lent.get("boss-session"):
        return lent
    if cause_boss:
        return {k: cause_boss.get(f) for k, f in BOSS_FIELDS.items()}
    return desk() or lent


def desk_boss(company, companies, here_root, current, git):
    """会社 company（名前）の窓口を依頼元にする属性か None（窓口が決まらない）。依頼元の名前の待ち受けが結果報告を受ける（starts._boss と
    同じく、会話の id は持たない）。リマインダーのタスクと、依頼元の無い合図のタスク（lent_boss）が使う。"""
    try:
        got = deliver_target.find_target(companies, here_root, company, None, current)
    except deliver_target.DeliverError:
        return None
    common, desk = git.common_dir(got["company"]["root"]), ((got.get("department") or {}).get("attrs") or {}).get("name")
    if not common or not desk:
        return None
    return {"boss": desk, "boss-account": None, "boss-session": None, "boss-pane": None, "boss-inbox": deliver.inbox_of(common)}


def cause_of(a, here, ports):
    """タスクの行の cause（このタスクを打った場所が、そのとき受けていて、まだ結果報告していないタスク番号。ログのタスクの木の親。
    docs/ledger.md）。合図で回したタスクは、メインブランチに入れた部署のタスク。受けているタスクが無い場所（窓口・持ち主の会話）は None。"""
    boss = getattr(a, "from_boss", None) or {}
    if boss.get("ask"):
        return boss["ask"]
    try:
        attrs = ports.attrs(here) or {}
    except (gitx.GitError, OSError):
        return None
    held = attrs.get("ask")
    return held if held and attrs.get("delivered") != held else None


def cause_boss_of(a, here, ports, cause):
    """タスクの行の cause_boss（cause のタスクの依頼元。forwarded の行の boss と同じ形）か None。子のタスクの答えを --deliver --for で
    元の依頼元へ返すときに引く（元のタスクの依頼元は、部署の属性が次のタスクで書き替わると、ほかに残らない）。"""
    if not cause:
        return None
    boss = getattr(a, "from_boss", None) or {}
    if boss.get("ask") != cause:
        try:
            boss = ports.attrs(here) or {}
        except (gitx.GitError, OSError):
            return None
        if boss.get("ask") != cause:
            return None
    if not (boss.get("boss") or boss.get("boss-session")):
        return None   # 依頼元の分からないタスク: 中身の無い写しを書かない（--for は元のタスクの行から引き直す）
    return {f: boss.get(k) for k, f in BOSS_FIELDS.items()}
