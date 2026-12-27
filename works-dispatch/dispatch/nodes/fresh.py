#!/usr/bin/env python3
"""fresh ノード: 会話の開いている自分の番の PR を、新しい目で送り直すかを決める純粋な関数（設計書のセクション 2 の 3）。外には書かない。

送り直す（refresh）のは、PR のブランチの場所（元の clone の worktree）の中で開いている会話が、次の全部を満たすときだけ。
- 会話が手すき（Claude Code の status が idle）。作業中・確認待ちの会話は触らない（busy）
- 場所に未コミットの変更も git に足していないファイルも無く（dirty）、ローカルにしか無い commit もそのブランチの stash も無い（unpushed）
- 前に送った時（dispatch の控え）か会話を起動した時の、遅い方より後に、自分以外の動き（コメント・レビュー・commit）が PR に有る。
  無ければ、相手の返事を待っている途中なので送り直さない（no_news）
送り直すときは、入口が会話を終えてペインを畳み、同じ場所に新しい作業場と会話を立てて /catchup から送る（場所は checkout だけを
使い直す。会話を /clear で使い回さないのは、作る道を 1 本にするため）。
--pr で名指した PR（named）は、相手の新しい返事が無くても送り直す（no_news を飛ばす訳にしない）。開いてと頼まれた PR には必ず
/catchup を打つため（持ち主 2026-11-23「開いてっていったときに絶対にcatchupうつの修正させて」。タスク 2d6839）。busy・dirty・unpushed は
名指しでも守る（作業中の会話とローカルの作業を捨てない）。

quiet_since_sent は、会話の開いていない PR を開き直さずに置くか（前に送った後に動きが無ければ no_news）。入口は、--pr で名指した
ときは使わない。

own_unreviewed は、自分の PR（作者か、担当として受けた人が自分。whose-turn の role が implementer）でレビュアーの付いていない物（レビューの依頼も、作者のほかの人のレビューも無い）。持ち主の決め
（2026-10-16「いつも開くようにして、my-turn はいらない」）で、開くが /catchup だけを送り、2 ターン目の文は送らない。
"""

from __future__ import annotations

import dataclasses
import typing

if typing.TYPE_CHECKING:
    from porttypes import PrActivity
    from smalltypes import SentRecord
    from plantypes import FreshWord, OpenItem, SessionRow


def own_unreviewed(pr: OpenItem, activity: PrActivity) -> bool:
    return pr["role"] == "implementer" and not activity.get("reviewers")


def quiet_since_sent(sent: SentRecord | None, activity: PrActivity) -> bool:
    """会話が開いていない PR を、開き直さずに置くか（no_news）。前に送った控え（{at, head}）が有り、送った時刻より後に自分以外の
    動きが無く、PR の今の head も控えの head のままなら真。持ち主の決め（2026-10-15）: 回答待ちの PR は、持ち主が会話を閉じた
    だけでは開き直さない。head が違えば、commit の時刻に依らず動きとする（force-push で古い時刻の commit が来ることがあるため）。
    控えが無い・控えに時刻が無いなら偽（開く）。"""
    at = sent.get("at") if sent else None
    if not isinstance(at, (int, float)):
        return False
    if _head_moved(sent.get("head") if sent else None, activity):
        return False
    last = activity.get("last_other")
    return last is None or last <= at


def _head_moved(sent_head: str | None, activity: PrActivity) -> bool:
    """控えの head と PR の今の head が違うか（作者の push。どちらかが分からなければ偽）。"""
    now = activity.get("head_sha")
    return bool(sent_head and now and sent_head != now)


@dataclasses.dataclass(frozen=True)
class Sent:
    """前に送った控え: 時刻 at と、その時の PR の head（どちらも、分からなければ None）。"""
    at: float | None
    head: str | None = None


@dataclasses.dataclass(frozen=True)
class Local:
    """PR の場所に残るローカルの作業: 作業ツリーがきれいか（clean）と、ローカルにしか無い commit か stash が在るか（unpushed）。"""
    clean: bool
    unpushed: bool


def decide(session: SessionRow, activity: PrActivity | None, sent: Sent, local: Local, named: bool = False) -> FreshWord:
    """refresh・busy・dirty・unpushed・no_news のどれか。session は sessions ノードの 1 行、activity は {last_other, head_sha}。
    sent（Sent）の head が今の PR の head と違えば、時刻に依らず動きとする（quiet_since_sent と同じ見方）。
    named は --pr で名指した PR。手すきでローカルの作業も無ければ、動きを見ずに refresh（activity は読まない）。"""
    if session.get("status") != "idle":
        return "busy"
    if not local.clean:
        return "dirty"
    if local.unpushed:
        return "unpushed"
    if named:
        return "refresh"
    assert activity is not None   # 名指しでない PR は、呼ぶ側が動きを必ず読んで渡す
    if _head_moved(sent.head, activity):
        return "refresh"
    last = activity.get("last_other")
    since = max([t for t in (sent.at, session.get("started")) if isinstance(t, (int, float))], default=None)
    if last is None or (since is not None and last <= since):
        return "no_news"
    return "refresh"
