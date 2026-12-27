"""/whose-turn の信号。PR 1 件から、誰のターンの行がいつから立つかを、形式上の状態（draft・CI 赤・指摘対応・
レビュー依頼・マージなど）と会話の状態（未解決スレッド・呼び戻し・未送信のレビュー・担当）に分けて出す。

信号の一覧と立つ条件は、入口 whose-turn.py の冒頭の docstring の〈PR のターン〉。行を人ごとにまとめて段に分けるのは
whose_turn_tiers。純粋関数だけを置き、gh は呼ばない（tests/whose-turn-suite.py が規則を確かめる）。
"""

# shared-copy: attention/scripts/lib/whose_turn_signals.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_signals.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_signals.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_signals.py。

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Sequence
from typing import Literal, Optional

import ghnode
import ghtext
import people
import turn
import whose_turn_posts
from whose_turn_open import OpenPr, Pending

# 立つ信号の種別。意味と並びは入口 whose-turn.py の冒頭の docstring の〈PR のターン〉
Signal = Literal["draft", "ci_red", "changes_requested", "review", "awaiting_review", "merge", "rerequest", "review_requested",
                 "unrequested", "unclassified", "pending_review", "awaiting_reply", "thread_reply", "recheck", "recall", "assigned"]
Row = tuple[Optional[str], Signal, str]  # (誰のターンか, 種別, いつから)
Answered = tuple[Optional[str], str, bool]  # (そのターンの人, 読む発言の日時, 差分が動いたか)
Merged = dict[Optional[str], tuple[list[Signal], str]]  # 誰 → (種別の並び, 最も古い日時)

# 赤でないもの。終わって赤でないもの（lib/ghtext.py）に、実行中（PENDING と空文字）を足す——ここは
# 「作者が今直すものがあるか」を見るので、まだ終わっていない実行は赤に数えない
GREEN = ghtext.DONE_NOT_RED | {"PENDING", ""}


def drop_pending(pr: OpenPr) -> OpenPr:
    """未送信のレビュー（PENDING）を判定から外し、pending に畳んだ PR を返す。

    下書きのレビューは API では書いた本人にだけ見える。相手には届いていないので、判定に混ぜると
    自分の下書きが「相手が返すターン」に化け、実際のボール——送ること——が待ちの側へ沈む。
    GraphQL は PENDING の submittedAt を null で返すため、落とさないと発言を時刻で並べる所で
    落ちる（実測 2026-08-23・example-org/example-app #1450: 下書き 16 件で全体が TypeError）。"""
    mine = [r for r in pr.reviews.nodes if r.state == "PENDING"]
    sent = [dataclasses.replace(t, comments=t.comments.keep(lambda c: not c.pending)) for t in pr.threads.nodes]
    unsent = sum(len(t.comments.nodes) for t in pr.threads.nodes) - sum(len(t.comments.nodes) for t in sent)
    return dataclasses.replace(
        pr,
        reviews=pr.reviews.keep(lambda r: r.state != "PENDING"),
        threads=ghnode.Conn(tuple(sent), pr.threads.total).keep(lambda t: t.comments.nodes),
        pending=Pending(by=people.login(mine[0].author), comments=unsent,
                        since=min(r.created_at for r in mine if r.created_at)) if mine else None,
    )


def to_owners(pr: OpenPr, rows: Iterable[Row]) -> list[Row]:
    """作者の名義で積んだ行を持ち主へ写す（持ち主が 2 人なら 2 人とも）"""
    holders = turn.owners(pr)
    author = people.login(pr.author)
    return [(o, kind, since) for who, kind, since in rows for o in (holders if who == author else [who])]


def received_at(pr: OpenPr, who: Optional[str]) -> Optional[str]:
    """その人がこの PR を受けた日。作者は作成日、ほかは assign された日（履歴になければ None）。
    作者が自分を assign した日へ寄せない——自分で書いた PR の待ちは assign で始まらない。"""
    return pr.created_at if who == people.login(pr.author) else whose_turn_posts.assigned_at(pr, who)


def not_before_received(pr: OpenPr, rows: list[Row]) -> list[Row]:
    """渡した PR で、持ち主の行（写した形式上の行も、スレッドの行も）の待ちを受けた日より前に戻さない——
    渡される前の日数まで背負わせると、受けたばかりの PR が放置に見える。merge_rows が同じ人の行の
    最も古い日を取るので、1 行でも残すと表示の日数がそこへ戻る。"""
    holders = turn.owners(pr)
    if holders == [people.login(pr.author)]:
        return rows
    received = {o: received_at(pr, o) for o in holders}
    return [(who, kind, whose_turn_posts.latest((since, received.get(who))) or since) for who, kind, since in rows]


def formal_rows(pr: OpenPr) -> list[Row]:
    """形式上の状態の行。持ち主の分は作者の名義で積み、pr_balls が持ち主へ写す。"""
    f = _Formal(pr)
    # draft は形式上の状態だけを止める。会話と assignee の行は pr_balls が別に積む——作者が下書きに
    # 戻しても、人が付けた未解決の指摘は生きたままで、返すターンは消えない（実測 2026-08-23・
    # example-org/example-app #1308: draft のため、作者が返すターンの 21 スレッドが誰の一覧にも出ていなかった）。
    # draft の間に出たレビュー依頼（counted_requests）は依頼先の review の行にする。作者の行は draft のまま——
    # ready for review にするのは作者にしかできず、作者も手を止めていない（#2233 は「コードは後から足す」）
    if pr.draft:
        draft: list[Row] = [(f.author, "draft", f.last_event("ConvertToDraftEvent") or f.created)]
        return draft + [(who, "review", requested_at(pr, who) or f.created) for who in counted_requests(pr)]

    rows = f.blocking_rows()
    pending, review_rows = f.request_rows()
    rows += review_rows

    # 形式上の状態（依頼が残っていなければ持ち主のターン）。CI 赤・指摘対応があればそちらが持ち主の行
    if not pending and not rows:
        rows.append(f.owner_row())

    # 依頼が生きている間、上の分岐は持ち主に 1 行も積まない。そのままだと open な PR が持ち主の
    # どの段にも出ず、一覧から丸ごと消える（実測 2026-08-26・example-org/example-app
    # #1413 #1492 #1494: 依頼を出した瞬間に作者の一覧から落ち、出したこと自体が見えなくなった）。
    # 他の行があれば pr_balls が外す
    if pending:
        rows.append((f.author, "awaiting_review", whose_turn_posts.latest(pending) or f.created))
    return rows


class _Formal:
    """formal_rows の 1 件の PR。作者・作成日時・出来事と、持ち主の側を除いたレビューを持ち、行の種類ごとの段を出す。"""

    def __init__(self, pr: OpenPr) -> None:
        self.pr = pr
        self.author = people.login(pr.author)
        self.created = pr.created_at
        # 持ち主の側がレビューコメントに返信すると、その人の名義の COMMENTED レビューができる。それを
        # 「人のレビュー」に数えると、誰にも頼んでいない PR が rerequest に化ける
        side = turn.owner_side(pr)
        self.reviews = [r for r in pr.reviews.nodes if people.login(r.author) not in side]

    def last_event(self, kind: str) -> Optional[str]:
        return whose_turn_posts.latest(e.at for e in self.pr.events if e.kind == kind)

    def last_review(self, pred: Callable[[ghnode.Review], bool]) -> Optional[str]:
        return whose_turn_posts.latest(r.submitted_at for r in self.reviews if pred(r))

    def blocking_rows(self) -> list[Row]:
        """作者が止めている行: CI の赤か、要修正のレビューへの対応（CI の赤が先）。無ければ []。"""
        pr = self.pr
        red = red_checks(pr)
        if red:
            since = whose_turn_posts.latest(c.at for c in red)
            return [(self.author, "ci_red", since or pr.committed_at)]
        if turn.owes_change_requests(pr):
            since = self.last_review(lambda r: r.state == "CHANGES_REQUESTED")
            return [(self.author, "changes_requested", since or self.created)]
        return []

    def request_rows(self) -> tuple[list[str], list[Row]]:
        """残っているレビュー依頼の、依頼先の review の行。戻り値は (依頼の日時の列, 行)。"""
        pending: list[str] = []
        rows: list[Row] = []
        for who in map(people.reviewer, self.pr.requests.nodes):
            if who is None:
                continue
            asked = requested_at(self.pr, who)
            pending.append(asked or self.created)
            rows.append((who, "review", asked or self.created))
        return pending, rows

    def owner_row(self) -> Row:
        """依頼も止めている物も無いときの、持ち主（作者の名義）の 1 行: merge・rerequest・review_requested・unrequested・unclassified。"""
        pr, author, created = self.pr, self.author, self.created
        if pr.decision == "APPROVED":
            return author, "merge", self.last_review(lambda r: r.state == "APPROVED") or created
        # reviewDecision はレビューが 1 件もない間 null で、Bot の COMMENTED が 1 件付いた
        # 瞬間に REVIEW_REQUIRED になる（実測 2026-08-23・example-org/example-app: レビュー 0 件の
        # #1478 は null、Copilot の COMMENTED だけ付いた #1476 は REVIEW_REQUIRED）。null を
        # unclassified に落とすと、立てたばかりの PR が unrequested ではなく最上段に出る
        # 種別と、どのレビューを数えるかは /catchup と同じ turn.request_kind で決める
        if pr.decision not in ("REVIEW_REQUIRED", None, ""):
            return author, "unclassified", created
        asked = whose_turn_posts.latest(
            e.at for e in pr.events if e.kind == "ReviewRequestedEvent" and people.reviewer(e.target))
        kind = turn.request_kind(pr, [r.author for r in pr.reviews.nodes], asked)
        if kind == "rerequest":
            return author, kind, self.last_review(lambda r: turn.by_others(pr, r.author)) or created
        if kind == "review_requested":
            return author, kind, asked or created
        return author, kind, self._last_moved()

    def _last_moved(self) -> str:
        """誰にも頼んでいない PR の待ちの始まり。"""
        # 誰にも頼んでいない PR には待たせている相手がいない。作成日から数えると、書きかけを
        # 寝かせた期間まで「待ち」に入る（実測: #1276 は作成 21 日前・最後の push は 3 日前で、
        # 21 日と出ると放置に見える）。最後に動かした日から数えて、本当に止まった分だけ伸ばす
        return whose_turn_posts.latest((self.last_event("ReadyForReviewEvent"), self.pr.committed_at, self.created)) or self.created


def requested_at(pr: OpenPr, who: Optional[str]) -> Optional[str]:
    """その依頼先に最後にレビューを依頼した日時。履歴になければ None"""
    return whose_turn_posts.latest(
        e.at for e in pr.events if e.kind == "ReviewRequestedEvent" and people.reviewer(e.target) == who)


def counted_requests(pr: OpenPr) -> list[str]:
    """ターンに数えるレビュー依頼の依頼先（reviewer() の値。Bot 宛は除く）。draft へ戻した記録のある PR では、最後に戻した
    時より後に出た依頼だけ——依頼の日時が履歴にないものは戻す前のものと区別できないので数えない（作者の draft のまま残す）。
    戻した記録がなければ全部数える。履歴が切れて戻した記録を取りこぼすと戻す前の依頼まで数えるので、その PR は
    limits と limited に出る"""
    asked = [w for w in map(people.reviewer, pr.requests.nodes) if w]
    back = whose_turn_posts.back_to_draft_at(pr)
    if back is None:
        return asked
    return [w for w in asked if (requested_at(pr, w) or "") > back]


def review_since(pr: OpenPr, who: Optional[str]) -> Optional[str]:
    """レビューを依頼されている人（formal_rows の review の行と同じ条件）のターンが始まった日時。ほかは None"""
    if who not in counted_requests(pr):
        return None
    return requested_at(pr, who)


def turn_posts(pr: OpenPr, who: Optional[str]) -> list[whose_turn_posts.Post]:
    """その人のターンを決める発言。依頼された人のターンは依頼した時点で始まるので、依頼より前の発言と、依頼の後に
    本人が解決済みスレッドに書いた発言は数えない。依頼より前の本人の発言（変更要求の本文など）や、解決済みの
    スレッドの「確認しました」で相手待ちに下げると、再依頼した PR が依頼した側にもされた側にも相手のターンに
    なり、誰の自分の番にも出ない（実測 #1843）。依頼の日時が履歴になければ全部の発言で見る"""
    posts = whose_turn_posts.posts_of_pr(pr)
    since = review_since(pr, who)
    if since is None:
        return posts
    settled = {c.id for t in pr.threads.nodes if t.resolved for c in t.comments.nodes}
    return [p for p in posts if p.at >= since and not (p.id in settled and people.login(p.author) == who)]


def recall_since(pr: OpenPr, who: Optional[str]) -> Optional[str]:
    """その人の呼び戻し（recall）のターンが始まった日時。立たなければ None。

    レビューを出した人（持ち主でなく、数えるレビュー依頼もない人）の最後の発言（本文のないレビューも含む）の後に、
    head commit が新しくなり、持ち主がコメント・レビュー・スレッドでその人を @ で呼んだら、そのターン。始まりは push と、
    その後の最初のメンションの遅い方。依頼のボタンを使わずに承認を頼まれた PR が、誰の自分の番にも出なかった
    （実測 2026-10-30・example-org/example-app #2131）。push を条件に入れるのは、直す前の「先にお知らせ」
    （#2181）を見直しの頼みに数えないため。push の時刻は GitHub の記録にないので、head commit の時刻で見る——
    前に作った commit を後で push すると時刻が古く、呼び戻しを取りこぼす向きにずれる。最後のレビューが承認の人にも立てる
    （承認の後の push で承認し直しを頼む形。Gerrit の attention set も、作者の返事でレビュアー全員をターンに戻す）。draft の PR
    でも立てる（draft の間に出した依頼を「今見てほしい」と数えるのと同じ）"""
    holders = turn.owners(pr)
    if not who or who in holders or who in counted_requests(pr):
        return None
    reviewed = [r.submitted_at for r in pr.reviews.nodes if people.login(r.author) == who and r.submitted_at]
    if not reviewed:
        return None
    posts = [p for p in whose_turn_posts.posts_of_pr(pr) if not ghtext.is_bot(p.author)]
    last = max(reviewed + [p.at for p in posts if people.login(p.author) == who])
    pushed = pr.committed_at
    if not pushed or pushed <= last:
        return None
    called = [p.at for p in posts if people.login(p.author) in holders and p.at > last and ghtext.mentioned(p.body, who)]
    return max(pushed, min(called)) if called else None


def recalled(pr: OpenPr) -> dict[str, str]:
    """呼び戻しのターンの人 → 始まった日時。候補はレビューを出した返答できる人"""
    reviewers = {w for w in (people.answerable(r.author) for r in pr.reviews.nodes) if w}
    return {w: at for w in sorted(reviewers) for at in [recall_since(pr, w)] if at}


def before_turn(pr: OpenPr, who: Optional[str], t: ghnode.Thread) -> bool:
    """返事を待っているスレッド t で、その人の発言が全部、その人のターンの始まり（数えるレビュー依頼か呼び戻し）より前か。
    依頼の後も古い待ちのスレッドで相手のターンに下げると、作者が依頼を出し直した PR がレビュアーの自分の番に出ない
    （実測 2026-10-30・example-org/example-app #1962: 10-30 の依頼より前の待ちのスレッド 6 本で相手の番になっていた）"""
    start = whose_turn_posts.latest((review_since(pr, who), recall_since(pr, who)))
    if not start:
        return False
    said = [c.at for c in t.comments.nodes if people.login(c.author) == who]
    return bool(said) and max(said) < start


def conversation_balls(pr: OpenPr) -> list[Row]:
    """未解決スレッド・未送信のレビュー・assignee から立つ行。形式上の状態と違い、draft でも消えない。

    1 つのスレッドは 2 人に載る——返す側と、返事を待っている側。待っている側の行を立てないと、
    自分の指摘が何日返ってこなくても、その PR は自分の一覧のどこにも出ない。

    持ち主には担当の行を立てない。持ち主には写された形式上の行があり、そこへ担当を足すと draft・
    未依頼が「まだ誰にも渡していない」段から外れる。"""
    holders = turn.owners(pr)
    rows: list[Row] = []
    # 下書きのレビューは相手を待たせないが、送れるのは書いた本人だけ。行を立てないと、
    # 依頼が既に消えている PR では 16 件書いたまま誰の一覧にも出ない。持ち主が書いた下書きは
    # pr_balls の「まだ行がない」判定で持ち主の行に数える——awaiting_review を足すと merge_rows が
    # since を依頼日へ倒し、書きかけを送るだけの PR が放置に見える。段は届いていない下書きの段 2
    if pr.pending:
        rows.append((pr.pending.by, "pending_review", pr.pending.since))
    turns = turn.thread_turns(pr)
    rows += _thread_rows("recheck", [(b.who, b.said.at) for b in turns if not b.waiting])
    rows += _thread_rows("thread_reply", [(b.who, b.said.at) for b in turns if b.waiting])
    rows += _waiting_rows(pr, turns, holders)
    rows += [(a, "assigned", received_at(pr, a) or pr.created_at) for a in people.assigned_people(pr) if a not in holders]
    rows += [(w, "recall", at) for w, at in recalled(pr).items()]
    return rows


def _thread_rows(kind: Signal, spoken: Sequence[tuple[Optional[str], str]]) -> list[Row]:
    """(ターンの人, 読む発言の日時) を人ごとにまとめた行。いつからは、その人の最も古い発言"""
    return [(who, kind, min(at for w, at in spoken if w == who)) for who in sorted({w for w, _ in spoken}, key=str)]


def _waiting_rows(pr: OpenPr, turns: Iterable[turn.ThreadTurn], holders: Iterable[Optional[str]]) -> list[Row]:
    """自分の問いに返事を待っている人の awaiting_reply の行"""
    # 持ち主が 2 人いて両方に返すターンが立っても、待っている側から見れば 1 スレッド。持ち主が自分で
    # 立てた問いには立てない——持ち主の形式上の行（draft・マージなど）は持ち主にしか動かせず、問いを
    # 1 本投げただけで相手の番へ沈めたり、日数を問いの日へ戻したりすると誰も動かさない
    # 依頼か呼び戻しより前に返事を待ち始めたスレッド（before_turn）は、その人の待ちに数えない。数えると merge_rows が since を
    # そのスレッドの日へ倒し、依頼し直された人の日数が古い問いの日まで引き戻される（#1962）
    owed = list({id(b.thread): b for b in turns if b.waiting}.values())
    rows: list[Row] = []
    for p in sorted({p for b in owed for p in b.waiting} - set(holders), key=str):
        since = [b.said.at for b in owed if p in b.waiting and not before_turn(pr, p, b.thread)]
        if since:
            rows.append((p, "awaiting_reply", min(since)))
    return rows


def owes_thread(kinds: Iterable[Signal]) -> bool:
    """未解決スレッドに返すターンが残っているか。形式上の状態（rerequest・review）と違い実際に何かを負う"""
    return any(k in ("thread_reply", "recheck") for k in kinds)


def merge_rows(rows: Iterable[Row]) -> Merged:
    """同じ人の行をまとめる。{誰: ([種別...], 最も古い日時)}"""
    out: Merged = {}
    for who, kind, since in rows:
        kinds, old = out.get(who) or ([], since)
        out[who] = ([*kinds, kind], min(since, old))
    return out


def check_time(c: ghnode.Check) -> str:
    # 実行中の再実行には時刻（completedAt）がない。時刻のないものを最新に倒さないと古い失敗が残る
    return c.at or "\uffff"


def red_checks(pr: OpenPr) -> list[ghnode.Check]:
    """緑でないチェック。同じ名前が複数あるときは最後の実行だけを見る。

    rollup は名前ごとに 1 件ではなく check suite ごとに 1 件返す。ラベル付与や再実行で
    workflow がもう一度走ると、同じ名前の古い失敗と新しい成功が並んで入る（実測: #1468 の
    head a17e8a25 で render-check が failure 2026-08-21T08:52:08Z と
    success 08:55:11Z の 2 件。08:54:43 の cloud-render-change ラベル付与による再実行で
    通っている）。全件を走査すると古い方を拾い、その PR は永久に赤のままになる。

    別々の workflow が同名の job を持つと畳んでしまうが、必須チェックは名前で指定するもので、
    その状態は元から区別がつかない。
    """
    newest: dict[str, ghnode.Check] = {}
    for c in pr.checks.nodes if pr.checks else ():
        if c.name not in newest or check_time(c) > check_time(newest[c.name]):
            newest[c.name] = c
    return [c for c in newest.values() if c.result not in GREEN]


def answered_threads(pr: OpenPr) -> tuple[list[Answered], list[Answered]]:
    """未解決スレッドのターンを、(答える側が返してレビュアーが再確認するターン, 答える側が返すターン) に分ける。

    どちらも [(そのターンの人, 読む発言の日時, 差分が動いたか)]。3 つ目は outdated（isOutdated）——「指摘の後にその行を
    触った」印で、対応済みとは限らない（相手が別の理由で動かした行にも付く）。誰のターンかは変えず、
    内訳に数だけ添える。判定に使うのは読む側。"""
    rechecks: list[Answered] = []
    owed: list[Answered] = []
    for t, who, c, waiting in turn.thread_turns(pr):
        (owed if waiting else rechecks).append((who, c.at, t.outdated))
    return rechecks, owed


def owed_count(pr: OpenPr, who: Optional[str]) -> int:
    """その人に返すターンがある（返事を待っている人がいる）未解決スレッドの数。再確認だけのスレッドは数えない"""
    return len({id(t) for t, w, _, waiting in turn.thread_turns(pr) if w == who and waiting})


def turn_threads(pr: OpenPr, who: Optional[str]) -> list[tuple[ghnode.Thread, ghnode.Comment]]:
    """その人に返すターンがある未解決スレッド。[(スレッド, 読む発言)]。

    数だけでは「相手が直した報告（見て resolve するだけ）」と「相手が問いを返した（答えないと
    止まる）」が区別できない。分けるのに要るのは発言の本文なので、材料として渡す。"""
    return [(t, c) for t, w, c, _ in turn.thread_turns(pr) if w == who]
