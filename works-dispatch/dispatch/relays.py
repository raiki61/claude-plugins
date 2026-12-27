"""--forward で回したタスクの結果を依頼元へ返す務め（回した側が --deliver --for で返すまで残る物）の部品。務めを数える relays_owed、
差し戻しの返し方の行 relay_lines、回した先の結果報告の 1 行に添える返し方 relay_hint を持つ。Stop フック（stops.relay_reason）・
--done（endings）・--deliver（delivers）が読む。

回した先の結果報告は回した側に届く（回した側が見直してから返せるように、宛先は回した側のまま）。前は、回した時に元のタスクが閉じ、
返す務めを誰も持たなかったので、結果報告が回した側で止まった（2026-12-12 のタスク 421719・2026-12-14 のタスク a840d0。タスク 0e4a5d）。
"""

import os

import deptattrs
from kit import filex
from nodes import deliver
from taskcore import states

RELAY = "relay"   # forwarded の行の印: 回した側が、回した先の結果を --deliver --for で依頼元へ返す務めを負う（印の無い前の版の行は数えない）


def relays_owed(inbox, attrs: deptattrs.Attrs, top):
    """この部署（名前と作業場 top）が --forward で回し、回した先の結果報告が届いたのに、まだ依頼元へ返していない forwarded の行の並び。
    回した先の結果報告は回した側のローカルの受信箱 inbox に届く。返したかは、for が回した元（id）か回した先（child）の結果報告の行が、
    ローカルの受信箱か依頼元の受信箱（行の boss.inbox）に在るかで見る。"""
    if not inbox or not os.path.isdir(inbox):
        return []
    rows = deliver.records(inbox)
    mine = [r for r in rows if r.get("kind") == "forwarded" and r.get(RELAY) and r.get("id") and r.get("child") and _sent_by(r, attrs, top)]
    reported = {r["ask"] for r in rows if states.is_report(r)}
    mine = [r for r in mine if r["child"] in reported]
    if not mine:
        return []
    boxes = dict.fromkeys([inbox] + [(r.get("boss") or {}).get("inbox") for r in mine])
    back = {r["for"] for x in boxes if x and os.path.isdir(x) for r in deliver.records(x)
            if r.get("kind") == "deliver" and r.get("for") and r.get("status") != "failed"}
    return [r for r in mine if r["id"] not in back and r["child"] not in back]


def _sent_by(row, attrs: deptattrs.Attrs, top):
    """行 row を、この部署（名前と作業場 top。行の場所は作業場の下のフォルダのことも在る）が書いたか（askedwork.asked_here と同じ見分け）。"""
    sender = row.get("from") or {}
    return sender.get("name") == attrs.name and bool(sender.get("place")) and filex.inside(sender["place"], top)


def relay_lines(owed, run):
    """返す務めの残る forwarded の行ごとの、返し方の 1 行の並び（部署だけが読む文なので英語）。"""
    # terms: english-begin
    return [f"- ask {r['id']} (asker 「{(r.get('boss') or {}).get('name') or '-'}」): the result of ask {r['child']} has arrived; "
            f"relay it with {run} --deliver <summary-file> --for {r['id']}" for r in owed]
    # terms: english-end


def relay_hint(inbox, ask_id):
    """結果報告するタスクが、受け手が --forward で回した先なら、受け手に渡す 1 行に足す、返す相手と返し方（無ければ空）。受け手は
    回した側で、依頼元へは受け手が返す。コマンドの置き場は書かない（受け手の会話は自分の置き場で打つ）。"""
    rows = [r for r in deliver.records(inbox) if r.get("kind") == "forwarded" and r.get("child") == ask_id and r.get("id")] if ask_id else []
    if not rows:
        return ""
    held, boss = rows[-1]["id"], (rows[-1].get("boss") or {}).get("name") or "-"
    return f" ※タスク {held} を {(rows[-1].get('from') or {}).get('name') or '-'} が回した先の結果報告。依頼元 {boss} へは --deliver <要約> --for {held} で返す"
