"""受信箱のログの行と射影の、決まった字（状態・種類・結末）の一覧。型だけを持ち、使う側は TYPE_CHECKING の中で import する
（実行時に読むのは、ボードのページの JS の型を作る時だけ。pagetypes の頭）。

同じ字でも、指す物が違えば別の型にする（「failed」は、頼みなら届かなかった、タスクの状態なら最初の頼みが断られた、結果報告なら依頼元に
届かなかった）。字を足すときはここに足す。mypy が、書き損じた字との比べと、assert_never で閉じた分岐の書き忘れを止める。
行は外から来る JSON で、先の版が書いた知らない字も混ざりうる。知らない字は、どの比べにも当たらない行として読み飛ばす。
"""

from __future__ import annotations

import typing

# 行の種類（意味と、指すタスク番号のフィールドは logrow.KINDS）
RowKind = typing.Literal[
    "ask", "starting", "queued", "handed", "held", "taken", "reordered", "withdrawn", "forwarded", "deliver", "note", "say", "told", "waiting", "resumed",
    "nudged", "knot", "start", "moved", "followed", "keepalive", "compact", "hopped", "retired", "retiring", "call", "miss", "remind",
    "reminded", "remind-done", "settled", "goal", "goal_update", "goal_link", "area", "area_link", "inherited", "handover", "claim"]

# タスクの状態（射影の TaskView.state）。None は、状態を決める行がまだ無い
TaskState = typing.Literal["queued", "working", "waiting", "done", "dropped", "failed"]
# ボードのページに出すタスクの状態（A2A・MCP の語。views.a2a が TaskState と持ち主の問いから決める）
BoardState = typing.Literal["working", "input_required", "completed", "canceled", "failed"]
EndState = typing.Literal["done", "dropped"]   # 自分の行で閉じた状態
# 1 行が閉じるときの結末（states.closing）。forwarded は回した印で、射影が done に直す
Closing = typing.Literal["done", "dropped", "forwarded"]
# 親をどう決めたか（TaskView.parent_by）: 行の cause・古い行で打った場所から推した・回した行
ParentBy = typing.Literal["cause", "inferred", "forwarded"]

AskStatus = typing.Literal["sent", "queued", "failed"]   # 頼み: 届いた・順番待ちに積んだ・届かなかった
StartStatus = typing.Literal["sent", "failed"]   # 受け持ちの起動
DeliverStatus = typing.Literal["sent", "posted", "outside", "self", "failed"]   # 結果報告（deliver_close の POSTED・OUTSIDE・SELF）
ToldStatus = typing.Literal["noticed", "posted"]   # 知らせ・持ち主の答え: 待ち受けに渡させる・ログに置いただけ
NoteStatus = ToldStatus | typing.Literal["queued"]   # 足し: 知らせと同じ 2 つと、順番待ちの件の 1 行に添えた
NudgeStatus = typing.Literal["noticed", "restarted", "revived", "failed"]   # 止まった部署を動かした手
MoveStatus = typing.Literal["done", "failed", "skipped", "waiting"]   # 会話の移し（moved）
WarmStatus = typing.Literal["stopped", "skipped", "asked", "answered", "compacted", "compact-failed"]   # keepalive の回（送った行には無い）
CompactStatus = typing.Literal["marked", "declined", "compacted"]
RetireStatus = typing.Literal["done", "kept"]    # 部署を畳んだ結末（retired）
RetiringStatus = typing.Literal["waiting", "late"]   # 裏の処理が残る部署を畳むのを待った（retiring）
HandoverStatus = typing.Literal["started", "done"]
CallStatus = typing.Literal["done", "failed"]    # 機械窓口のツールの呼び
HopStatus = typing.Literal["failed"]             # 待ち受けの版の入れ替わり（替われた行には無い）
GoalStatus = typing.Literal["active", "paused", "retired", "completed"]
AreaStatus = typing.Literal["active", "archived"]
RowStatus = (AskStatus | StartStatus | DeliverStatus | NoteStatus | NudgeStatus | MoveStatus | WarmStatus | CompactStatus | RetireStatus
             | RetiringStatus | HandoverStatus | CallStatus | HopStatus | GoalStatus | AreaStatus)
OwnerAct = typing.Literal["choose", "confirm"]    # 持ち主への問い: 価値で選ぶ・確認してからやる
Severity = typing.Literal["P0", "P1", "P2"]        # 問いの重大度（questions.SEVERITIES）
ActedHow = typing.Literal["ask", "for", "note"]    # 問いの届いた後にタスクを動かした行: 頼んだ・返した・足した
GoalSource = typing.Literal["owner", "ai"]
Momentum = typing.Literal["on_track", "at_risk", "behind"]
# 取れない・延ばせない訳（claim.decide）: 閉じた・割り当てがほかの取り手・ほかが持っている・自分の物でない・fence が古い
ClaimRefusal = typing.Literal["closed", "assigned", "held", "not_holder", "stale"]
ClaimOp = typing.Literal["acquire", "renew", "release"]
