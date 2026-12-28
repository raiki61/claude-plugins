"""/catchup の出来事の並び（collect_events）と、私の最後の発言（find_anchor）。発言・push・レビュー依頼・受け渡しを
時刻の順に並べ、報告の行に使う整形の補助（時刻・名前・抜粋・スレッドの場所）も持つ。取得も出力もしない。

catchup_judge.py から分けた（分け方は attention/docs/code-layout.md）。判定（CI と承認の状態・誰のターンか・
私への依頼）は catchup_judge に在り、ここを読む。ほかの catchup_* の部品は `catchup_events.ts` のように
モジュール名を付けて呼ぶ。"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, Literal, NamedTuple, Optional, Union

from ghtext import is_bot, mentioned
import ghnode
import people
from kit.localgit import Oid
from catchup_node import Commit, Email, Node, PullRequest

if TYPE_CHECKING:
    from catchup_pagetypes import Cat

# 出来事の種別（Cat。形は catchup_pagetypes）。spoken だけが「発言」で、依頼を探す範囲の切れ目になる。push は痕跡だが返事ではない
SPOKEN: Final = "spoken"
PUSH: Final = "push"
EVENT: Final = "event"
# 出来事の、言語に依らない種類（判定が比べる）
EventKey = Literal["comment", "review", "thread", "push", "review_request", "assign", "ready", "draft"]


@dataclasses.dataclass(frozen=True)
class Moment:
    """この件に起きた出来事 1 つ。

    kind は表示の語で、判定には使わない。判定は key（言語に依らない種類）・to（受け渡しの宛先の login）・
    resolved（スレッドが解決済みか）で見る。表示の語を比べると、文言を直すと黙って判定が変わる。
    oid は出来事が指す commit（レビューは提出時の head、スレッドの最初の発言は付けた時点の commit、
    push はその commit）。「私の痕跡以降に変わった file」の基準になる。本文コメントとスレッドへの
    返信にはない——返信の originalCommit は元の発言の commit を継ぐので、返信の時点を指さない。"""

    t: dt.datetime
    who: str
    kind: str
    text: str
    cat: Cat
    key: EventKey
    bot: bool = False
    oid: Optional[Oid] = None
    to: Optional[str] = None
    resolved: bool = False


class Reference(NamedTuple):
    """ほかの PR・issue がこの番号を書いたこと。"""

    t: dt.datetime
    text: str


# ---- 整形の補助関数 ------------------------------------------------------------


def ts(raw: str) -> dt.datetime:
    return dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()


def hhmm(t: dt.datetime) -> str:
    return t.strftime("%m-%d %H:%M")


def excerpt(body: str, limit: int, keep_quotes: bool = False) -> str:
    """本文を 1 行に畳む。引用（>）は落とす——引用だけの返信が自分の発言に化けるため。--full で出すときは
    keep_quotes で残す（GitHub の alert 記法 `> [!CAUTION]` のように引用行だけの発言は、落とすと --full でも
    「本文なし」になり、機械が約束した「発言の全文。--full で出る」が嘘になる。実走で実測）。"""
    lines = body.splitlines() if keep_quotes else unquoted_lines(body)
    s = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if limit and len(s) > limit:
        return s[:limit] + "…"
    return s or "（本文なし）"


UNKNOWN = "（不明）"


def name_of(actor: Optional[ghnode.Actor]) -> str:
    """名前を出すときの文字。比べるのは people.login（退会済みは None。turn.py のターンの判定と同じ値）で、名前を出す所で
    だけ「（不明）」にする。比べる値を「（不明）」にすると、退会済みの作者が、持ち主の側（turn.owner_side。退会済みの
    作者は None で入る）の外の人に数えられる（タスク 48676c）"""
    return people.login(actor) or UNKNOWN


def thread_where(th: ghnode.Thread) -> str:
    """スレッドの場所（path:行。行がなければ path だけ）。削除された行への指摘（diffSide が LEFT）は、行番号が base の版の
    ものなので、そう添える（head の同じ番号の行を開くと別のコードを読む）"""
    if not th.line:
        return th.path
    return f"{th.path}:{th.line}" + ("（削除された側。base の版の行）" if th.left else "")


def unquoted_lines(body: str) -> list[str]:
    """発言の行から引用（>）を落とした列。"""
    return [ln for ln in body.splitlines() if not ln.lstrip().startswith(">")]


def their_lines(body: str) -> list[str]:
    """指摘の相手の発言の全文の行。引用は落とすが、引用行だけの発言（GitHub の alert 記法 `> [!NOTE]`）は落とさずに
    そのまま（落とすと本文が空のまま出る。excerpt の keep_quotes と同じ理由）。空行しか残らないときも同じ。"""
    kept = unquoted_lines(body)
    return kept if any(ln.strip() for ln in kept) else body.splitlines()


# ---- 出来事の並び ------------------------------------------------------------


def collect_events(node: Node, me: str, my_email: Email = Email("")) -> tuple[list[Moment], list[Reference], list[str]]:
    """全部の発言・push・受け渡しを 1 本の時系列にする。基準探しも表示もこれを使う。

    戻り値は (出来事, 参照, 結び付きなし)。参照（他の PR / issue がこの番号を書いた）は出来事に
    混ぜない——この件の状態を変えないのに表示枠を食う。my_email はローカルの git config の
    user.email（小文字）で、login に結び付いていない commit をこれで自分のものと見分ける。
    結び付きなしは、それでも誰のものか決められなかった commit の author 名（申告用）。"""
    ev = [_comment_moment(c) for c in node.comments.nodes]
    unlinked: set[str] = set()
    if isinstance(node, PullRequest):
        ev += _review_moments(node) + _thread_moments(node)
        for c in node.commits.nodes:
            who = _pusher(c, me, my_email)
            # login に結びつかない作者の commit でも、私の push に数えたものは「私の commit かもしれない」に挙げない
            if c.author is None and who == _author_name(c):
                unlinked.add(who)
            ev.append(_push_moment(c, who))
        ev += [_request_moment(e) for e in node.review_requests]
    ev += [m for m in map(_handover_moment, node.events) if m]
    refs = [Reference(ts(e.at), f"#{e.source.number} {e.source.title}") for e in node.events if e.source]
    return sorted(ev, key=_when), sorted(refs, key=_when), sorted(unlinked)


def _when(found: Union[Moment, Reference]) -> dt.datetime:
    return found.t


def _comment_moment(c: ghnode.Comment) -> Moment:
    return Moment(ts(c.at), name_of(c.author), "コメント", c.body, SPOKEN, "comment", bot=is_bot(c.author))


def _review_moments(node: PullRequest) -> list[Moment]:
    """送信済みのレビュー。未送信（PENDING）は submittedAt が null で、相手にも届いていない。時系列には入れず
    「止めているもの」側で自分の宿題として扱う。"""
    label = {"APPROVED": "レビュー（承認）", "CHANGES_REQUESTED": "レビュー（要修正）"}
    return [Moment(ts(r.submitted_at), name_of(r.author), label.get(r.state, "レビュー"), r.body, SPOKEN, "review",
                   bot=is_bot(r.author), oid=_oid(r.commit))
            for r in node.reviews.nodes if r.state != "PENDING" and r.submitted_at]


def _thread_moments(node: PullRequest) -> list[Moment]:
    """スレッドの発言。"""
    return [Moment(ts(c.at), name_of(c.author), f"スレッド {thread_where(th)}（{'解決済' if th.resolved else '未解決'}）", c.body,
                   SPOKEN, "thread", bot=is_bot(c.author), oid=_oid(c.commit) if k == 0 else None, resolved=th.resolved)
            for th in node.threads.nodes for k, c in enumerate(th.comments.nodes)]


def _oid(commit: Optional[str]) -> Optional[Oid]:
    """発言が指す commit。ghnode は works-dispatch に写しが在り、kit の型を読めないので、ここで付ける。"""
    return Oid(commit) if commit else None


def _push_moment(c: Commit, who: str) -> Moment:
    return Moment(ts(c.at), who, "push", f"{c.oid[:9]} {c.title} (+{c.additions}/-{c.deletions})", PUSH, "push", oid=c.oid)


def _author_name(c: Commit) -> str:
    """login に結び付いていない commit の作者の名前。"""
    return c.author_name or UNKNOWN


def _pusher(c: Commit, me: str, my_email: Email) -> str:
    """commit を誰の push に数えるか。"""
    who = c.author or (me if my_email and c.author_email.lower() == my_email else _author_name(c))
    # 私の commit を他の人が rebase して push すると、作者は私のまま committedDate だけ新しくなる。それを私の push
    # に数えると「私が最後にしたこと」が rebase の時刻へ進み、その間の相手の発言が「その後」から消える。committer
    # が私でない人なら、その人の push にする（web-flow は GitHub の画面で私が出した commit。提案の取り込みなど）。
    # 逆に、他の人の commit を私が rebase して push したら私の push にする——相手の push に数えると、私の push の
    # 後に「相手が push」が並ぶ
    if who == me and c.committer and c.committer not in (me, "web-flow"):
        return c.committer
    return me if c.committer == me else who


def _request_moment(e: ghnode.Event) -> Moment:
    """レビュー依頼。依頼の出来事は他の出来事と窓を取り合わないよう別に取る（QUERY の requestEvents）。"""
    to = people.reviewer(e.target)
    shown = to if to and people.requested_person(e.target) else f"{(e.target and e.target.kind) or UNKNOWN}（依頼に数えない）"
    return Moment(ts(e.at), name_of(e.actor), "レビュー依頼", "→ " + shown, EVENT, "review_request", to=to)


def _handover_moment(e: ghnode.Event) -> Optional[Moment]:
    """受け渡し（担当・下書きの出し入れ）。ほかの出来事（参照）は None。"""
    if e.kind == "AssignedEvent":
        return Moment(ts(e.at), name_of(e.actor), "担当", "→ " + name_of(e.target), EVENT, "assign", to=people.login(e.target))
    if e.kind == "ReadyForReviewEvent":
        return Moment(ts(e.at), name_of(e.actor), "下書き解除", "", EVENT, "ready")
    if e.kind == "ConvertToDraftEvent":
        return Moment(ts(e.at), name_of(e.actor), "下書きへ戻す", "", EVENT, "draft")
    return None


class Anchor(NamedTuple):
    """「私が最後にしたこと」の起点の出来事。kind は mine（私の痕跡）か handover（私に渡された時点）。"""

    moment: Moment
    kind: Literal["mine", "handover"]


def find_anchor(ev: Sequence[Moment], me: str) -> Optional[Anchor]:
    """「私が最後にしたこと」を決める。どちらの出来事もなければ None（起点は作成時）。

    自分の痕跡 → 自分に渡された時点 → 作成時、の順に落とす。渡された時点まで落とすのは、
    まだ一度も触っていない件（依頼が来たきり）でも「何がいつ自分に来たか」は思い出す助けに
    なるため。ここを作成時に直行させると、依頼の存在が出力から消える。"""
    mine = [e for e in ev if e.who == me and e.cat in (SPOKEN, PUSH)]
    if mine:
        return Anchor(mine[-1], "mine")

    handover = [e for e in ev
                if (e.key in ("review_request", "assign") and e.to == me)
                or (e.cat == SPOKEN and mentioned(e.text, me))]
    if handover:
        return Anchor(handover[-1], "handover")
    return None


def last_spoken(ev: Sequence[Moment], me: str) -> Optional[Moment]:
    """私の最後の発言（push は含まない）。私宛の依頼を探す範囲はここで切る。"""
    mine = [e for e in ev if e.who == me and e.cat == SPOKEN]
    return mine[-1] if mine else None
