"""部署か窓口の会話の始まりに、役の文の後ろに足す、保留にしたタスク（--wait --park）の一覧の文（parked_text）。role_hook.py の compose が、
保留の在る場所でだけ呼ぶ。何件在っても PARKED_LIMIT 字に収める: 保留の件数は会社の形から決まらないので、件数だけ伸びる文だと、会社の形を
main へ入れる前に字数を測っても（rolesize.py）、会話の始まりにフックの上限（chat.CONTEXT_LIMIT 字）を超えて後ろの手順が落ちうる（タスク 27ccfa）。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    import deptattrs
    from delivertypes import Parked

# 保留にしたタスクの行の頭（役の本文の控え〔role_hook._digest〕は、ここから後ろを見ない）
PARKED_HEAD = "\n\n回答待ちのまま保留にしたタスク（今のタスクとは別で、まだ閉じていない）:\n"
# 返し方。dispatch.py のパスは長いので書かず、前の文（role_hook.OTHER_REPO。どの部署と窓口にも足す）に出た物を指す
PARKED_TAIL = ("\n答えが出たら、上のコマンドと同じ dispatch.py に --deliver <要約のファイル> --for <タスク番号> を付けて依頼元へ返す"
               "（本文は依頼元の受信箱の <タスク番号>-ask.md）")
PARKED_MORE = "- ほかに古い {n} 件（同じ dispatch.py の --todo --state waiting に、宛先がこの部署か窓口の物で出る）"
# 保留のタスクの文（頭と返し方も入れた全部）の字数の上限。保留の件数は会社の形から決まらないので、文の側を抑える。rolesize.py は、この字数を
# 空けた線で会社の形を止めるので、増やすと線が下がる
PARKED_LIMIT = 400
PARKED_WHY = 40   # 1 件の訳の頭から出す字数（全文は --todo に出る）


def _parked_row(p: Parked) -> str:
    """保留のタスク 1 件の行。訳は人の打った字なので、改行をつぶして頭だけにする。"""
    import deliver_front
    why = deliver_front.cut(" ".join((p.get("why") or "-").split()), PARKED_WHY)
    return f"- タスク番号 {p['id']}（依頼元 {p.get('boss') or '-'}。{why}）"


def _parked_block(rows: list[str], shown: int) -> str:
    """保留のタスクの行 rows のうち頭の shown 件を並べ、残りを数にした文。"""
    more = [PARKED_MORE.format(n=len(rows) - shown)] if shown < len(rows) else []
    return PARKED_HEAD + "\n".join(rows[:shown] + more) + PARKED_TAIL


def parked_text(attrs: deptattrs.Attrs) -> str:
    """保留にしたタスク（--wait --park）が在れば、会話の始まりに足す行。/clear の後の会話も、回答待ちのタスクと返し方を知る。
    新しい順に並べ（開いた問い〔roleopen〕と同じ）、何件在っても PARKED_LIMIT 字に収め、入らない件は数と見方だけにする。"""
    from nodes import deliver   # 頭（PARKED_HEAD）だけを読む role_hook._digest が、発言のたびに結果報告の部品まで読まないように、ここで読む
    rows = [_parked_row(p) for p in reversed(deliver.parked_of(attrs))]
    if not rows:
        return ""
    texts = (_parked_block(rows, shown) for shown in range(len(rows), -1, -1))
    return next(x for x in texts if len(x) <= PARKED_LIMIT)   # 1 件も並べない文は必ず収まる（頭・数・返し方だけ）
