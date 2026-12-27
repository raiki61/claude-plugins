"""/whose-turn の段。whose_turn_signals の行を人ごとにまとめ、「その人が動けば進むか」の 4 段に分ける。

段の決まりは、入口 whose-turn.py の冒頭の docstring の〈PR のターン〉の「並び」。純粋関数だけを置き、gh は呼ばない。
"""

# shared-copy: attention/scripts/lib/whose_turn_tiers.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_tiers.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_tiers.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_tiers.py。

from __future__ import annotations

from collections.abc import Collection
from typing import Literal, Optional

import people
import turn
import whose_turn_posts
import whose_turn_signals
from whose_turn_open import OpenPr
from whose_turn_signals import Merged, Row, Signal


# 持ち主しか外せないマージの障害。BEHIND は取り込み、DIRTY は衝突解消で、どちらもブランチを持つ側の仕事
OWNER_ONLY_MERGE = {"BEHIND", "DIRTY"}


# 信号（pr_balls が立てる行の種類）は ASCII のキーで持つ。一覧は入口 whose-turn.py の冒頭の docstring。日本語の表示の語
# （「再確認 N 件」）で持って startswith で比べていた頃は、語を言い換えると判定が黙って変わった
# （docs/standards/machine-readable-values.md の決まり 3）
# まだ誰にも渡していない状態。待っている人はいないが、動かせるのは本人だけ
HANDOFF: frozenset[Signal] = frozenset({"draft", "unrequested", "pending_review"})
Tier = Literal[0, 1, 2, 3]  # 段（意味は tier）


def pr_balls(pr: OpenPr) -> list[Row]:
    """[(誰のターンか, 種別, いつから)]。形式上の状態と会話の状態を別々に出し、同じ人は呼び出し側でまとめる。"""
    rows = whose_turn_signals.to_owners(pr, whose_turn_signals.formal_rows(pr))
    conv = whose_turn_signals.conversation_balls(pr)
    # awaiting_review は、持ち主に他の行が 1 本もないときだけ残す——既にある行に足すと merge_rows が since を
    # min() で倒し、直近に動かした PR の日数が依頼日まで引き戻されて放置に見える（実測 2026-08-26・
    # example-org/example-app: 無条件に積むと #1207 が 4 日 → 29 日、#1450 が 2 日 → 4 日になった）。
    # 持ち主へ写した後で見る——写す前の名義（作者）で見ると、受けた人の行が有ってもないことになる
    busy = {who for who, kind, _ in rows + conv if kind != "awaiting_review"}
    rows = [r for r in rows if r[1] != "awaiting_review" or r[0] not in busy]
    return whose_turn_signals.not_before_received(pr, rows + conv)


def shared_balls(rows: Merged) -> set[Optional[str]]:
    """merge_rows の結果から、相手にも返すターンが残っている人を返す。

    会話のボールが 2 人以上に立っている PR は、その 1 人が全部片づけても終わらない。答える側は
    thread_reply、スレッドを立てた人は recheck を負うので、両方が立てば両者が該当する。"""
    owing = {who for who, (kinds, _) in rows.items() if whose_turn_signals.owes_thread(kinds)}
    return owing if len(owing) > 1 else set()


def waiting_on_others(pr: OpenPr, who: Optional[str], kinds: Collection[Signal]) -> bool:
    """その人が最後に発言していて、未解決スレッドに返すターンも残っていない＝相手の返事待ち。

    rerequest・reviewは形式上の状態（依頼が残っているか）だけで立つので、指摘に全部返した後も、
    レビュアーが質問を投げて答えを待っている間も消えない。日数だけが伸びて上を占めるため段を分ける。
    """
    if whose_turn_signals.owes_thread(kinds):
        return False
    # 未解決スレッドで自分が答える側の返事を待っているなら、最後に喋ったのが誰でも答える側のターン。
    # 最後の発言者だけで見ると、答える側が別件のコメントを 1 つ挟むだけでボールが自分に戻る。
    # 待っている人からはそのスレッドで答える側が除かれているので、返すターンの人の行では立たない
    asked = [b.thread for b in turn.thread_turns(pr) if who in b.waiting and not whose_turn_signals.before_turn(pr, who, b.thread)]
    if asked and who not in turn.owners(pr):
        return True
    # 持ち主の問いは、awaiting_reply を立てない（conversation_balls）のと同じ理由で段を決めない。本人の発言だけを
    # 最後の発言者に数えない——スレッドごと外すと、相手がそこに書いた答えまで消える
    skip = {c.id for t in asked for c in t.comments.nodes if people.login(c.author) == who}
    last = whose_turn_posts.latest_human_post([p for p in whose_turn_signals.turn_posts(pr, who) if p.id not in skip])
    return last is not None and people.login(last.author) == who


def blocked_by_others(pr: OpenPr, who: Optional[str], kinds: Collection[Signal]) -> bool:
    """持ち主しか外せない障害が残っていて、その人の残りが再確認だけか。

    持ち主でない人（渡し終えた作者も含む）にとって main 未追従・衝突・CI 赤はどれも手が出せない。
    それでも recheck は立ち続けるので、上段に置くと本当に動かせる行を押し下げる。
    残りが再確認だけのときに限る——同じ PR に未消化のレビュー依頼があるなら、
    持ち主が詰まっていてもその人にしかできない仕事が残っている。

    相手にも返すターンが残っているだけなら降ろさない（それは shared の 1 段目）。答えの
    返ってきたスレッドを閉じるのは、相手を待たずに今できる仕事だから。"""
    if who in turn.owners(pr) or not kinds:
        return False
    if not all(k in ("recheck", "awaiting_reply") for k in kinds):
        return False
    return bool(pr.merge_state in OWNER_ONLY_MERGE or whose_turn_signals.red_checks(pr))


def tier(pr: OpenPr, who: Optional[str], kinds: list[Signal], reviewers: int, waiting: bool, shared: bool = False) -> Tier:
    """0 = あなたを待っている人がいて、動かせるのはその人だけ / 1 = 同じだが動ける人がほかにもいる /
    2 = まだ誰にも渡していない（draft・未依頼・未送信） / 3 = 相手が動くまで進まない。

    1 になるのは review だけの行で同じ PR に Bot 以外（人か Team）のレビュー依頼先が
    2 つ以上あるとき、持ち主が 2 人以上いる PR で持ち主の全員へ写した形式上の行（draft・未依頼・
    awaiting_review を除く）を持つとき、または同じ PR の相手にも返すターンが残っているとき（shared）。
    これらを 0 に置くと「その人しか動かせない」が偽になる。相手が自分のスレッドに答えるまで、
    その人が全部再確認しても PR は終わらない。

    2 を 3 から分けるのは、渡していない PR は誰も待っていないが動かせるのは本人だけで、
    相手待ちと同じ段に置くと本当のボールが沈むため。"""
    # 作者が自分を入れずに assignee を付けた未依頼の PR は、レビュー依頼のボタンを押さずに人へ渡してある
    # （turn.author_holds_handed。作者が持ち主のまま残るのは assignee の種別が取れない GitHub だけ）。誰も発言して
    # いなくても相手が閉じるか進めるかを決めるターンで、作者には相手の番。作者も assignee に入っていれば作者が
    # 持っていて、まだ誰にも渡していない（段 2）。受けた側の draft・未依頼は、最後に誰が喋っても段 2——外すと
    # 誰の「自分の番」にも出ない。draft は例外にしない——作者が自分で「まだ出さない」と印を付けた状態だから
    if kinds == ["unrequested"] and turn.author_holds_handed(pr):
        return 3
    # 渡していない判定が先。draft・未依頼は誰も待っていないので waiting も立つが、
    # 動かせるのは本人だけで、相手待ちと同じ段に入れると本当のボールが沈む
    if set(kinds) <= HANDOFF:
        return 2
    # 依頼中の持ち主は相手が返すまで手がない。waiting は「最後に発言したのが本人」で判定するので、
    # 依頼を出しただけでまだ誰も発言していない PR では立たず、既定の 0（自分の番）に落ちる
    if kinds == ["awaiting_review"]:
        return 3
    if waiting or blocked_by_others(pr, who, kinds):
        return 3
    if shared or (kinds == ["review"] and reviewers > 1) or shared_by_owners(pr, kinds):
        return 1
    return 0


def shared_by_owners(pr: OpenPr, kinds: Collection[Signal]) -> bool:
    """持ち主が 2 人以上いる PR で、持ち主の全員へ写した形式上の行（draft・未依頼・awaiting_review を除く）を持つか。
    共有する行は持ち主にしか立たないので、持ち主かは見なくてよい。本人だけの行（自分の問いの再確認など）は数えない"""
    if len(turn.owners(pr)) < 2:
        return False
    author = people.login(pr.author)
    rows = {k for w, k, _ in whose_turn_signals.formal_rows(pr) if w == author} - HANDOFF - {"awaiting_review"}
    return bool(rows & set(kinds))


def pr_tiers(pr: OpenPr) -> dict[Optional[str], tuple[Tier, str]]:
    """{誰: (段, いつから)}。PR 1 件の行を人ごとにまとめて段を決める"""
    rows = whose_turn_signals.merge_rows(pr_balls(pr))
    owing = shared_balls(rows)
    reviewers = sum("review" in kinds for kinds, _ in rows.values())
    return {
        who: (tier(pr, who, kinds, reviewers, waiting_on_others(pr, who, kinds), who in owing), since)
        for who, (kinds, since) in rows.items()
    }
