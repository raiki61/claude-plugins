"""/whose-turn の信号。PR 1 件から、誰のターンの行がいつから立つかを、形式上の状態（draft・CI 赤・指摘対応・
レビュー依頼・マージなど）と会話の状態（未解決スレッド・呼び戻し・未送信のレビュー・担当）に分けて出す。

信号の一覧と立つ条件は、入口 whose-turn.py の冒頭の docstring の〈PR のターン〉。行を人ごとにまとめて段に分けるのは
whose_turn_tiers。純粋関数だけを置き、gh は呼ばない（tests/whose-turn-suite.py が規則を確かめる）。
"""

# shared-copy: attention/scripts/lib/whose_turn_signals.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_signals.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_signals.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_signals.py。

import ghtext
import people
import turn
import whose_turn_posts


# 赤でないもの。終わって赤でないもの（lib/ghtext.py）に、実行中（PENDING と空文字）を足す——ここは
# 「作者が今直すものがあるか」を見るので、まだ終わっていない実行は赤に数えない
GREEN = ghtext.DONE_NOT_RED | {"PENDING", ""}


def keep(conn, pred):
    """接続から条件に合わない要素を落とし、落とした数を返す。

    totalCount も一緒に減らす。取得上限の検査が totalCount と件数の差で判定しているので、
    減らさないと落とした分がそのまま「上限に当たった」に化ける。"""
    kept = [n for n in conn["nodes"] if pred(n)]
    dropped = len(conn["nodes"]) - len(kept)
    conn["nodes"], conn["totalCount"] = kept, conn["totalCount"] - dropped
    return dropped


def drop_pending(pr):
    """未送信のレビュー（PENDING）を判定から外し、pr["pendingReview"] に畳む。

    下書きのレビューは API では書いた本人にだけ見える。相手には届いていないので、判定に混ぜると
    自分の下書きが「相手が返すターン」に化け、実際のボール——送ること——が待ちの側へ沈む。
    GraphQL は PENDING の submittedAt を null で返すため、落とさないと発言を時刻で並べる所で
    落ちる（実測 2026-08-23・example-org/example-app #1450: 下書き 16 件で全体が TypeError）。"""
    pending = [r for r in pr["reviews"]["nodes"] if r["state"] == "PENDING"]
    keep(pr["reviews"], lambda r: r["state"] != "PENDING")
    n = sum(
        keep(t["comments"], lambda c: c.get("state") != "PENDING")
        for t in pr["reviewThreads"]["nodes"]
    )
    keep(pr["reviewThreads"], lambda t: t["comments"]["nodes"])
    pr["pendingReview"] = (
        {
            "by": people.login(pending[0]["author"]),
            "comments": n,
            "since": min(r["createdAt"] for r in pending),
        }
        if pending
        else None
    )
    return pr["pendingReview"]


def to_owners(pr, rows):
    """作者の名義で積んだ行を持ち主へ写す（持ち主が 2 人なら 2 人とも）"""
    holders = turn.owners(pr)
    author = people.login(pr["author"])
    return [(o, kind, since) for who, kind, since in rows for o in (holders if who == author else [who])]


def received_at(pr, who):
    """その人がこの PR を受けた日。作者は作成日、ほかは assign された日（履歴になければ None）。
    作者が自分を assign した日へ寄せない——自分で書いた PR の待ちは assign で始まらない。"""
    return pr["createdAt"] if who == people.login(pr["author"]) else whose_turn_posts.assigned_at(pr, who)


def not_before_received(pr, rows):
    """渡した PR で、持ち主の行（写した形式上の行も、スレッドの行も）の待ちを受けた日より前に戻さない——
    渡される前の日数まで背負わせると、受けたばかりの PR が放置に見える。merge_rows が同じ人の行の
    最も古い日を取るので、1 行でも残すと表示の日数がそこへ戻る。"""
    holders = turn.owners(pr)
    if holders == [people.login(pr["author"])]:
        return rows
    received = {o: received_at(pr, o) for o in holders}
    return [(who, kind, whose_turn_posts.latest((since, received.get(who)))) for who, kind, since in rows]


def formal_rows(pr):
    """形式上の状態の行。持ち主の分は作者の名義で積み、pr_balls が持ち主へ写す。"""
    f = _Formal(pr)
    # draft は形式上の状態だけを止める。会話と assignee の行は pr_balls が別に積む——作者が下書きに
    # 戻しても、人が付けた未解決の指摘は生きたままで、返すターンは消えない（実測 2026-08-23・
    # example-org/example-app #1308: draft のため、作者が返すターンの 21 スレッドが誰の一覧にも出ていなかった）。
    # draft の間に出たレビュー依頼（counted_requests）は依頼先の review の行にする。作者の行は draft のまま——
    # ready for review にするのは作者にしかできず、作者も手を止めていない（#2233 は「コードは後から足す」）
    if pr["isDraft"]:
        draft = [(f.author, "draft", f.last_event("ConvertToDraftEvent") or f.created)]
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

    def __init__(self, pr):
        self.pr = pr
        self.author = people.login(pr["author"])
        self.created = pr["createdAt"]
        self.events = pr["timelineItems"]["nodes"]
        # 持ち主の側がレビューコメントに返信すると、その人の名義の COMMENTED レビューができる。それを
        # 「人のレビュー」に数えると、誰にも頼んでいない PR が rerequest に化ける
        side = turn.owner_side(pr)
        self.reviews = [r for r in pr["reviews"]["nodes"] if people.login(r["author"]) not in side]

    def last_event(self, kind):
        return whose_turn_posts.latest(e["createdAt"] for e in self.events if e["__typename"] == kind)

    def last_review(self, pred):
        return whose_turn_posts.latest(r["submittedAt"] for r in self.reviews if pred(r))

    def blocking_rows(self):
        """作者が止めている行: CI の赤か、要修正のレビューへの対応（CI の赤が先）。無ければ []。"""
        pr = self.pr
        red = red_checks(pr)
        if red:
            since = whose_turn_posts.latest(c.get("completedAt") or c.get("createdAt") for c in red)
            return [(self.author, "ci_red", since or whose_turn_posts.head_commit(pr)["committedDate"])]
        if turn.owes_change_requests(pr):
            since = self.last_review(lambda r: r["state"] == "CHANGES_REQUESTED")
            return [(self.author, "changes_requested", since or self.created)]
        return []

    def request_rows(self):
        """残っているレビュー依頼の、依頼先の review の行。戻り値は (依頼の日時の列, 行)。"""
        pending, rows = [], []
        for rq in self.pr["reviewRequests"]["nodes"]:
            who = people.reviewer(rq["requestedReviewer"])
            if who is None:
                continue
            asked = requested_at(self.pr, who)
            pending.append(asked or self.created)
            rows.append((who, "review", asked or self.created))
        return pending, rows

    def owner_row(self):
        """依頼も止めている物も無いときの、持ち主（作者の名義）の 1 行: merge・rerequest・review_requested・unrequested・unclassified。"""
        pr, author, created = self.pr, self.author, self.created
        if pr["reviewDecision"] == "APPROVED":
            return author, "merge", self.last_review(lambda r: r["state"] == "APPROVED") or created
        # reviewDecision はレビューが 1 件もない間 null で、Bot の COMMENTED が 1 件付いた
        # 瞬間に REVIEW_REQUIRED になる（実測 2026-08-23・example-org/example-app: レビュー 0 件の
        # #1478 は null、Copilot の COMMENTED だけ付いた #1476 は REVIEW_REQUIRED）。null を
        # unclassified に落とすと、立てたばかりの PR が unrequested ではなく最上段に出る
        # 種別と、どのレビューを数えるかは /catchup と同じ turn.request_kind で決める
        if pr["reviewDecision"] not in ("REVIEW_REQUIRED", None, ""):
            return author, "unclassified", created
        asked = whose_turn_posts.latest(
            e["createdAt"]
            for e in self.events
            if e["__typename"] == "ReviewRequestedEvent"
            and people.reviewer(e.get("requestedReviewer"))
        )
        kind = turn.request_kind(pr, pr["reviews"]["nodes"], asked)
        if kind == "rerequest":
            return author, kind, whose_turn_posts.latest(r["submittedAt"] for r in turn.reviews_by_others(pr, pr["reviews"]["nodes"]))
        if kind == "review_requested":
            return author, kind, asked
        # 誰にも頼んでいない PR には待たせている相手がいない。作成日から数えると、書きかけを
        # 寝かせた期間まで「待ち」に入る（実測: #1276 は作成 21 日前・最後の push は 3 日前で、
        # 21 日と出ると放置に見える）。最後に動かした日から数えて、本当に止まった分だけ伸ばす
        moved = whose_turn_posts.latest((self.last_event("ReadyForReviewEvent"), whose_turn_posts.head_commit(pr)["committedDate"], created))
        return author, "unrequested", moved


def requested_at(pr, who):
    """その依頼先に最後にレビューを依頼した日時。履歴になければ None"""
    return whose_turn_posts.latest(
        e["createdAt"]
        for e in pr["timelineItems"]["nodes"]
        if e["__typename"] == "ReviewRequestedEvent"
        and people.reviewer(e.get("requestedReviewer")) == who
    )


def counted_requests(pr):
    """ターンに数えるレビュー依頼の依頼先（reviewer() の値。Bot 宛は除く）。draft へ戻した記録のある PR では、最後に戻した
    時より後に出た依頼だけ——依頼の日時が履歴にないものは戻す前のものと区別できないので数えない（作者の draft のまま残す）。
    戻した記録がなければ全部数える。履歴が切れて戻した記録を取りこぼすと戻す前の依頼まで数えるので、その PR は
    limits と limited に出る"""
    asked = [w for w in (people.reviewer(rq["requestedReviewer"]) for rq in pr["reviewRequests"]["nodes"]) if w]
    back = whose_turn_posts.back_to_draft_at(pr)
    if back is None:
        return asked
    return [w for w in asked if (requested_at(pr, w) or "") > back]


def review_since(pr, who):
    """レビューを依頼されている人（formal_rows の review の行と同じ条件）のターンが始まった日時。ほかは None"""
    if who not in counted_requests(pr):
        return None
    return requested_at(pr, who)


def turn_posts(pr, who):
    """その人のターンを決める発言。依頼された人のターンは依頼した時点で始まるので、依頼より前の発言と、依頼の後に
    本人が解決済みスレッドに書いた発言は数えない。依頼より前の本人の発言（変更要求の本文など）や、解決済みの
    スレッドの「確認しました」で相手待ちに下げると、再依頼した PR が依頼した側にもされた側にも相手のターンに
    なり、誰の自分の番にも出ない（実測 #1843）。依頼の日時が履歴になければ全部の発言で見る"""
    posts = whose_turn_posts.posts_of_pr(pr)
    since = review_since(pr, who)
    if since is None:
        return posts
    settled = {c["id"] for t in pr["reviewThreads"]["nodes"] if t["isResolved"] for c in t["comments"]["nodes"]}
    return [p for p in posts if p["at"] >= since and not (p["id"] in settled and people.login(p["author"]) == who)]


def recall_since(pr, who):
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
    reviewed = [r["submittedAt"] for r in pr["reviews"]["nodes"] if people.login(r["author"]) == who and r["submittedAt"]]
    if not reviewed:
        return None
    posts = [p for p in whose_turn_posts.posts_of_pr(pr) if not ghtext.is_bot(p["author"])]
    last = whose_turn_posts.latest(reviewed + [p["at"] for p in posts if people.login(p["author"]) == who])
    pushed = whose_turn_posts.head_commit(pr)["committedDate"]
    if not pushed or pushed <= last:
        return None
    called = [p["at"] for p in posts
              if people.login(p["author"]) in holders and p["at"] > last and any(whose_turn_posts.same_login(who, m) for m in ghtext.mentions(p["body"]))]
    return max(pushed, min(called)) if called else None


def recalled(pr):
    """呼び戻しのターンの人 → 始まった日時。候補はレビューを出した返答できる人"""
    reviewers = {people.login(r["author"]) for r in pr["reviews"]["nodes"] if people.answerable(r["author"])}
    return {w: at for w in sorted(reviewers, key=str) for at in [recall_since(pr, w)] if at}


def before_turn(pr, who, t):
    """返事を待っているスレッド t で、その人の発言が全部、その人のターンの始まり（数えるレビュー依頼か呼び戻し）より前か。
    依頼の後も古い待ちのスレッドで相手のターンに下げると、作者が依頼を出し直した PR がレビュアーの自分の番に出ない
    （実測 2026-10-30・example-org/example-app #1962: 10-30 の依頼より前の待ちのスレッド 6 本で相手の番になっていた）"""
    start = whose_turn_posts.latest((review_since(pr, who), recall_since(pr, who)))
    if not start:
        return False
    said = [c["createdAt"] for c in t["comments"]["nodes"] if people.login(c["author"]) == who]
    return bool(said) and max(said) < start


def conversation_balls(pr):
    """未解決スレッド・未送信のレビュー・assignee から立つ行。形式上の状態と違い、draft でも消えない。

    1 つのスレッドは 2 人に載る——返す側と、返事を待っている側。待っている側の行を立てないと、
    自分の指摘が何日返ってこなくても、その PR は自分の一覧のどこにも出ない。

    持ち主には担当の行を立てない。持ち主には写された形式上の行があり、そこへ担当を足すと draft・
    未依頼が「まだ誰にも渡していない」段から外れる。"""
    holders = turn.owners(pr)
    created = pr["createdAt"]
    rows = []
    # 下書きのレビューは相手を待たせないが、送れるのは書いた本人だけ。行を立てないと、
    # 依頼が既に消えている PR では 16 件書いたまま誰の一覧にも出ない。持ち主が書いた下書きは
    # pr_balls の「まだ行がない」判定で持ち主の行に数える——awaiting_review を足すと merge_rows が
    # since を依頼日へ倒し、書きかけを送るだけの PR が放置に見える。段は届いていない下書きの段 2
    draft = pr.get("pendingReview")
    if draft:
        rows.append((draft["by"], "pending_review", draft["since"]))
    turns = turn.thread_turns(pr)
    rows += _thread_rows("recheck", [(w, c["createdAt"]) for _, w, c, ps in turns if not ps])
    rows += _thread_rows("thread_reply", [(w, c["createdAt"]) for _, w, c, ps in turns if ps])
    rows += _waiting_rows(pr, turns, holders)
    rows += [(a, "assigned", received_at(pr, a) or created) for a in people.assigned_people(pr) if a not in holders]
    rows += [(w, "recall", at) for w, at in recalled(pr).items()]
    return rows


def _thread_rows(kind, spoken):
    """(ターンの人, 読む発言の日時) を人ごとにまとめた行。いつからは、その人の最も古い発言"""
    return [(who, kind, min(at for w, at in spoken if w == who)) for who in sorted({w for w, _ in spoken}, key=str)]


def _waiting_rows(pr, turns, holders):
    """自分の問いに返事を待っている人の awaiting_reply の行"""
    # 持ち主が 2 人いて両方に返すターンが立っても、待っている側から見れば 1 スレッド。持ち主が自分で
    # 立てた問いには立てない——持ち主の形式上の行（draft・マージなど）は持ち主にしか動かせず、問いを
    # 1 本投げただけで相手の番へ沈めたり、日数を問いの日へ戻したりすると誰も動かさない
    # 依頼か呼び戻しより前に返事を待ち始めたスレッド（before_turn）は、その人の待ちに数えない。数えると merge_rows が since を
    # そのスレッドの日へ倒し、依頼し直された人の日数が古い問いの日まで引き戻される（#1962）
    owed = list({id(t): (t, c, ps) for t, _, c, ps in turns if ps}.values())
    rows = []
    for p in sorted({p for _, _, waiting in owed for p in waiting} - set(holders), key=str):
        since = [c["createdAt"] for t, c, waiting in owed if p in waiting and not before_turn(pr, p, t)]
        if since:
            rows.append((p, "awaiting_reply", min(since)))
    return rows


def owes_thread(kinds):
    """未解決スレッドに返すターンが残っているか。形式上の状態（rerequest・review）と違い実際に何かを負う"""
    return any(k in ("thread_reply", "recheck") for k in kinds)


def merge_rows(rows):
    """同じ人の行をまとめる。{誰: ([種別...], 最も古い日時)}"""
    out = {}
    for who, kind, since in rows:
        kinds, old = out.get(who, ([], None))
        out[who] = (kinds + [kind], min(since, old) if old else since)
    return out


def check_time(c):
    # 実行中の再実行には completedAt がない。時刻のないものを最新に倒さないと古い失敗が残る
    return c.get("completedAt") or c.get("createdAt") or "\uffff"


def red_checks(pr):
    """緑でないチェック。同じ名前が複数あるときは最後の実行だけを見る。

    rollup は名前ごとに 1 件ではなく check suite ごとに 1 件返す。ラベル付与や再実行で
    workflow がもう一度走ると、同じ名前の古い失敗と新しい成功が並んで入る（実測: #1468 の
    head a17e8a25 で render-check が failure 2026-08-21T08:52:08Z と
    success 08:55:11Z の 2 件。08:54:43 の cloud-render-change ラベル付与による再実行で
    通っている）。全件を走査すると古い方を拾い、その PR は永久に赤のままになる。

    別々の workflow が同名の job を持つと畳んでしまうが、必須チェックは名前で指定するもので、
    その状態は元から区別がつかない。
    """
    rollup = whose_turn_posts.head_commit(pr)["statusCheckRollup"]
    checks = rollup["contexts"]["nodes"] if rollup else []
    newest = {}
    for c in checks:
        key = c.get("name") or c.get("context")
        if key not in newest or check_time(c) > check_time(newest[key]):
            newest[key] = c
    return [
        c
        for c in newest.values()
        if (c.get("conclusion") or c.get("state") or "") not in GREEN
    ]


def answered_threads(pr):
    """未解決スレッドのターンを、(答える側が返してレビュアーが再確認するターン, 答える側が返すターン) に分ける。

    どちらも [(そのターンの人, 読む発言の日時, 差分が動いたか)]。3 つ目は isOutdated——「指摘の後にその行を
    触った」印で、対応済みとは限らない（相手が別の理由で動かした行にも付く）。誰のターンかは変えず、
    内訳に数だけ添える。判定に使うのは読む側。"""
    rechecks, owed = [], []
    for t, who, c, waiting in turn.thread_turns(pr):
        (owed if waiting else rechecks).append((who, c["createdAt"], t["isOutdated"]))
    return rechecks, owed


def owed_count(pr, who):
    """その人に返すターンがある（返事を待っている人がいる）未解決スレッドの数。再確認だけのスレッドは数えない"""
    return len({id(t) for t, w, _, waiting in turn.thread_turns(pr) if w == who and waiting})


def turn_threads(pr, who):
    """その人に返すターンがある未解決スレッド。[(スレッド, 読む発言)]。

    数だけでは「相手が直した報告（見て resolve するだけ）」と「相手が問いを返した（答えないと
    止まる）」が区別できない。分けるのに要るのは発言の本文なので、材料として渡す。"""
    return [(t, c) for t, w, c, _ in turn.thread_turns(pr) if w == who]
