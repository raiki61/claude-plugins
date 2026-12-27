"""PR のターンの持ち主と、持ち主に指摘対応が残るかの判定。/whose-turn と /catchup で共用。

同じ規則を 2 本のスクリプトに別々に書くと、片方だけ直って食い違う（実測 2026-10-02: 変更要求の後にその
レビュアーへ再依頼しても、両方が同じ近道で作者に指摘対応を立て続けた。持ち主の判定も /whose-turn にしかなく、
/catchup は作者を持ち主と決め打ちしていて、担当に渡した PR の CI 赤を渡した作者のターンと出していた）。
ghnode の型の値だけで決める純関数にしてあるので、gh に触らず全分岐を試験できる。
誰が担当者か・返答できる人か、などの人の事実は people.py に置き、ここはその上にターンの規則だけを組む。
"""

# shared-copy: attention/scripts/lib/turn.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/turn.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/turn.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/turn.py。

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Literal, NamedTuple, Optional

from ghnode import Actor, Comment, PullRequest, Thread
from ghtext import is_bot
# 人の事実は people.py が正本。turn.login などの名前で呼ぶ側（/whose-turn・/catchup）のために、ここからも引けるようにする
from people import ASSIGNEES, KINDS_FIELD, LEGACY_ASSIGNEES, answerable, assigned_people, login

__all__ = [
    "ASSIGNEES", "KINDS_FIELD", "LEGACY_ASSIGNEES", "OPINIONS", "RequestKind", "ThreadTurn", "answerable", "assigned_people", "author_holds_handed",
    "by_others", "handed_to_others", "login", "owes_change_requests", "owner_side", "owners", "request_kind", "thread_turns",
]

# 人ごとの最新の意見（APPROVED・CHANGES_REQUESTED・DISMISSED）。reviews の窓から人ごとに出すと、作者が
# スレッドに返すたびにできる COMMENTED で窓が埋まり、窓の外の変更要求を見落としてターンを誤って外す
OPINIONS = "latestOpinionatedReviews(first: 30) { totalCount nodes { state author { __typename login } } }"


# 依頼が残っていない PR で、持ち主に立つ依頼先を決めるターンの種別（意味は request_kind）
RequestKind = Literal["rerequest", "review_requested", "unrequested"]


def handed_to_others(pr: PullRequest) -> bool:
    """作者が自分を assignee に入れずに人へ渡したか。作者も assignee に入っていれば作者が持っていて、渡していない"""
    assigned = assigned_people(pr)
    return bool(assigned) and login(pr.author) not in assigned


def owners(pr: PullRequest) -> list[Optional[str]]:
    """PR のターンの持ち主。返答できる assignee がいて作者がその中にいなければその全員、それ以外は [作者]。

    assignee は GitHub の定義で「その PR で作業している人」。作者が自分を入れずに人を assignee に
    付けた PR は渡し終えていて、作者の一覧に出し続けると、受けた側の一覧には担当しか出ない
    （実測 2026-10-02・example-org/example-app #1928: draft のまま、本文で assignee に実装と
    Ready for review を頼んでいた）。作者も assignee に入っていれば作者が持つ。Copilot 等の Bot と
    退会済みのアカウントには渡せない——一覧を読まないので、移すとその PR は誰の一覧にも出ない。
    同じ理由で、assignee の種別が取れない PR（kinds_unknown）も作者が持つ。"""
    if pr.kinds_unknown or not handed_to_others(pr):
        return [login(pr.author)]
    return list(assigned_people(pr))


def owner_side(pr: PullRequest) -> set[Optional[str]]:
    """持ち主の側（作者と持ち主）"""
    return {login(pr.author), *owners(pr)}


def author_holds_handed(pr: PullRequest) -> bool:
    """作者が持ち主のまま人へ渡した PR か。種別が取れる GitHub では owners() がその形を assignee へ付け替えるので、
    当たるのは種別が取れない GitHub だけ。未依頼でもレビュー依頼のボタンを押さずに人へ渡してあり、作者の
    「まだ誰にも渡していない」に置くと、相手が閉じるか進めるかを決めるターンの PR が作者の一覧に出続ける（実測
    2026-08-23・example-org/example-app #1403: 起票者を入れずに assignee を付けて「扱いはお任せします、不要
    だったら閉じてください」と書いた PR が 6 日「まだ誰にも渡していない」に居座っていた）"""
    return login(pr.author) in owners(pr) and handed_to_others(pr)


def owes_change_requests(pr: PullRequest) -> bool:
    """持ち主に指摘対応が残るか。reviewDecision は PR 全体の集約値で、変更要求を出した人が承認するまで
    残り、その人への再依頼を映さない。変更要求の人ごとに見て、全員に人として依頼が出ていればターンはレビュアーにある
    （実測 #1843: 変更要求 → 直して再依頼 → レビュアーの返事待ちのまま、作者の一覧に指摘対応が出続けた）。

    依頼が残っているかだけを見て時刻は比べない——レビューを送った人を GitHub は依頼の一覧から外すので、
    残っている依頼はその人の変更要求より後に出たもの。Team 宛の依頼は所属の人への再依頼に数えない（所属を
    展開していない）。後で承認に変えた人は変更要求に数えない（人ごとの最新の意見で見る）。人ごとの意見が
    切れている・変更要求が 1 件も見えないときは、集約値どおり指摘対応を残す側に倒す。"""
    if pr.decision != "CHANGES_REQUESTED":
        return False
    if pr.opinions.missing:
        return True
    changes = {login(r.author) for r in pr.opinions.nodes if r.state == "CHANGES_REQUESTED"}
    asked = {a for a in map(answerable, pr.requests.nodes) if a}
    return not changes or bool(changes - asked)


def by_others(pr: PullRequest, author: Optional[Actor]) -> bool:
    """レビューの作者が、持ち主の側（作者と持ち主）でも Bot でもない人か。持ち主の側がスレッドに返すと、その人の名義の
    COMMENTED レビューができる。数えると、誰にも頼んでいない PR が再依頼に化ける。担当に渡した PR では、受けた
    担当のレビューも数えない。退会済み（login が None）は、作者も退会済みなら同じ人と見る（見分けられない）"""
    return login(author) not in owner_side(pr) and not is_bot(author)


def request_kind(pr: PullRequest, reviewers: Iterable[Optional[Actor]], asked: object) -> RequestKind:
    """依頼が残っていない（要修正・承認済みでもない）PR で、持ち主（owners）に立つ依頼先を決めるターンの種別:
    rerequest（持ち主の側でない人のレビューが付き、依頼が消えたまま）・review_requested（人宛に依頼したが、
    レビューが付かないまま依頼も消えた）・unrequested（人宛に依頼したことがない）。reviewers はレビューの作者、asked は
    人宛の依頼の記録の有無。

    ターンは種別に依らず持ち主に立てる。作者が自分を入れずに人を assignee に付けた PR は、渡す前に人のレビューや
    依頼の記録があっても、受けた担当が決め直す。作者に残すと、/catchup が作者、/whose-turn が担当と、持ち主が
    割れていた（タスク e199f8）"""
    if any(by_others(pr, author) for author in reviewers):
        return "rerequest"
    return "review_requested" if asked else "unrequested"


class _Sides(NamedTuple):
    """PR 1 件の、持ち主・持ち主の側・返答できない作者の名義。"""

    holders: list[Optional[str]]
    side: set[Optional[str]]
    mute: set[Optional[str]]


def _answer_and_owe(humans: Sequence[Comment], sides: _Sides) -> tuple[set[Optional[str]], set[Optional[str]]]:
    """スレッド 1 本で、発言を答えに数える人（answer）と、返すターンを負う人（owe）。決め方は thread_turns の docstring。"""
    holders, side, mute = sides
    opener = login(humans[0].author)
    # 側の人が立てたスレッドでも、側の外の人（返答できる人）が返したら、その人への返事のスレッドになる
    outsiders = {answerable(c.author) for c in humans} - side - {None}
    # 返答できない作者の自注は、外の人が返しても返す人がいない（ターンを立てると誰も読まない）
    if opener in side and (not outsiders or opener in mute):
        answer = owe = side - {opener} - mute
        return answer, owe
    if opener in side:
        # 返すのは持ち主。立てた人の発言を答えに数えるのは、立てた人が持ち主のときだけ——渡した作者が担当に聞いた
        # 問いは、外の人が重ねて聞いても、作者の問いのまま担当の答えを待つ
        return (side - {opener} - mute) | set(holders), set(holders)
    return side, set(holders)


class ThreadTurn(NamedTuple):
    """未解決のスレッド 1 本の、1 人のターン。"""

    thread: Thread
    who: Optional[str]
    said: Comment                 # その人が読むべき発言
    waiting: set[Optional[str]]   # その人の返事を待っている人。返すターンの行だけ非空で、再確認の行は空


def thread_turns(pr: PullRequest) -> list[ThreadTurn]:
    """未解決スレッドで返すターンがある人と、その人が読むべき発言。

    ターンは人数で決まらない。1 つのスレッドが同時に複数人に載る——答える側は自分たちの最後の発言より
    後に来た指摘に答えるターン、レビュアーは自分の指摘の後に答える側が返した内容を再確認するターンで、
    レビュアーが 2 人以上入ると両方が同時に立つ。作者が bob に答えた後 carol が別の問いを足したら、
    bob は再確認するターンで、作者は carol に答えるターンである。

    ここを「スレッドごとに 1 人」に潰すと、潰した側が黙って落ちる。最後の発言者で決めると
    carol の相槌ひとつで bob の再確認が消え（材料も bob の指摘から carol の相槌に化ける）、
    立てた人と作者の往復だけで決めると carol の問いが誰の一覧にも出ない。

    答える側は持ち主の側（作者と持ち主）で、側の誰が返しても返したことになる——受けた assignee の
    返信で、渡す前に作者が返した分も含めて済む。返すターンは持ち主に立つ。側の人が立てて側の外の人が
    返していないスレッドは側の残りの人への問いで、答えるのも返すターンを負うのも残りの人（作者も含む）。
    側の外の人（返答できる人）が返したら、立てたのが側の誰でも、その人への返事のスレッドで、返すターンは
    持ち主に立つ——担当に渡した PR で担当が残したメモにレビュアーが返したら、渡し終えた作者でなく担当の
    ターン（持ち主 2026-10-31。タスク e07d56）。立てた人が持ち主でなければ（渡した作者が担当に聞いた問い）、
    立てた人の発言は答えに数えず、立てた人も担当の答えを待つ。残りに返答できる人（answerable）がいないスレッドは自注で、
    返す義務の起点にならないので見ない——持ち主が作者で作者が立てて側の外の人が返していないものと、
    返答できない作者（退会済み・Bot・Mannequin）の PR で受けた人が立てたもの。返答できない名義にターンを
    立てても誰も読まず、立てた人には来ない返事の返答待ちが残る。

    /whose-turn の一覧と /catchup の「私が返すターン」は、どちらもこの式で決める（別々に書いていた間は、
    渡した PR のスレッドと、ほかの人の PR で作者でないレビュアーが重ねて返したスレッドで割れていた）。"""
    author = login(pr.author)
    sides = _Sides(owners(pr), owner_side(pr), set() if answerable(pr.author) else {author})
    out: list[ThreadTurn] = []
    for t in pr.threads.nodes:
        humans = [c for c in t.comments.nodes if not is_bot(c.author)]
        if not t.resolved and humans:
            out += _turns_of(t, humans, *_answer_and_owe(humans, sides))
    return out


def _turns_of(t: Thread, humans: Sequence[Comment], answer: set[Optional[str]], owe: set[Optional[str]]) -> list[ThreadTurn]:
    """スレッド 1 本のターン。先に返すターン、後に再確認のターンを、人の名の順で。"""
    if not answer:
        return []
    mine = [i for i, c in enumerate(humans) if login(c.author) in answer]
    after = humans[mine[-1] + 1:] if mine else humans
    waiting = {login(c.author) for c in after}
    out = [ThreadTurn(t, who, after[-1], waiting) for who in sorted(owe, key=str)] if after else []
    others = {login(c.author) for c in humans} - answer - waiting
    return out + [ThreadTurn(t, who, humans[mine[-1]], set()) for who in sorted(others, key=str)]
