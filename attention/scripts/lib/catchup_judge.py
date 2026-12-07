"""/catchup の判定。出来事の並び（collect_events）・私の最後の発言（find_anchor）・CI と承認とレビューの状態
（formal_state・reason_table）・誰のターンか（turn_reasons）・最後に私へ向けられた依頼（find_ask）。取得も出力もしない。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import datetime as dt
import re

from stance import stance
from ghtext import DONE_NOT_RED, is_bot, mentioned
import turn
import people

# CheckRun.conclusion / StatusContext.state のうち、赤ではないもの。未知の値は赤に倒す
# （CI の結論は増える。知らない値を緑に倒すと、増えた瞬間に検査が黙って甘くなる）
GREEN = DONE_NOT_RED

# API の値をそのまま出さず、中身を先に書いて括弧で原語を添える。戻ってきた人が読む報告で
# REVIEW_REQUIRED と書かれても、承認がないのか承認が要らないのかは読み取れない。原語を残すのは
# grep で追えるようにするためで、消すと GitHub の画面や他のツールの出力と突き合わせられなくなる
APPROVAL = {
    "REVIEW_REQUIRED": "まだ承認されていない（REVIEW_REQUIRED）",
    "CHANGES_REQUESTED": "要修正が付いている（CHANGES_REQUESTED）",
    "APPROVED": "承認済み（APPROVED）",
    # null は「まだ誰もレビューしていない」だけでなく、承認の規則がない base でも返る（そこでは承認しても null のまま）
    None: "承認・要修正の判定なし（reviewDecision なし——まだ誰もレビューしていないか、承認の規則がない base。"
          "後者では承認しても付かない）",
}

MERGEABLE = {
    "MERGEABLE": "衝突なし（MERGEABLE）",
    "CONFLICTING": "衝突あり。解消しないと入らない（CONFLICTING）",
    "UNKNOWN": "GitHub が判定中（UNKNOWN）",
}

# 出来事の種別。spoken だけが「発言」で、依頼を探す範囲の切れ目になる。push は痕跡だが返事ではない
SPOKEN, PUSH, EVENT = "spoken", "push", "event"


# QUERY の requestEvents の窓。formal_state はこの中しか見ない
REQUEST_WINDOW = 100


# ---- 整形の補助関数 ------------------------------------------------------------


def ts(raw):
    return dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()


def hhmm(t):
    return t.strftime("%m-%d %H:%M")


def excerpt(body, limit, keep_quotes=False):
    """本文を 1 行に畳む。引用（>）は落とす——引用だけの返信が自分の発言に化けるため。--full で出すときは
    keep_quotes で残す（GitHub の alert 記法 `> [!CAUTION]` のように引用行だけの発言は、落とすと --full でも
    「本文なし」になり、機械が約束した「発言の全文。--full で出る」が嘘になる。実走で実測）。"""
    lines = (body or "").splitlines() if keep_quotes else unquoted_lines(body)
    s = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if limit and len(s) > limit:
        return s[:limit] + "…"
    return s or "（本文なし）"


UNKNOWN = "（不明）"


def name_of(actor):
    """名前を出すときの文字。比べるのは people.login（退会済みは None。turn.py のターンの判定と同じ値）で、名前を出す所で
    だけ「（不明）」にする。比べる値を「（不明）」にすると、退会済みの作者が、持ち主の側（turn.owner_side。退会済みの
    作者は None で入る）の外の人に数えられる（タスク 48676c）"""
    return people.login(actor) or UNKNOWN


def thread_where(th):
    """スレッドの場所（path:行。行がなければ path だけ）。削除された行への指摘（diffSide が LEFT）は、行番号が base の版の
    ものなので、そう添える（head の同じ番号の行を開くと別のコードを読む）"""
    left = th.get("left") or th.get("diffSide") == "LEFT"
    return th["path"] + (f":{th['line']}" if th["line"] else "") + ("（削除された側。base の版の行）" if left and th["line"] else "")


def unquoted_lines(body):
    """発言の行から引用（>）を落とした列。"""
    return [ln for ln in (body or "").splitlines() if not ln.lstrip().startswith(">")]


def their_lines(body):
    """指摘の相手の発言の全文の行。引用は落とすが、引用行だけの発言（GitHub の alert 記法 `> [!NOTE]`）は落とさずに
    そのまま（落とすと本文が空のまま出る。excerpt の keep_quotes と同じ理由）。空行しか残らないときも同じ。"""
    kept = unquoted_lines(body)
    return kept if any(ln.strip() for ln in kept) else (body or "").splitlines()


def threads_awaiting(node, me):
    """未解決スレッドのうち、私が返すターンのもの。判定は unresolved_threads の my_turn そのもの（bot の発言は数えない。
    自分の件で私がまだ入っていない新しい指摘も数える——指摘の一覧で「私が返すターン」と出るものを 1 行目の理由から落とさない）。"""
    return [th for th in unresolved_threads(node, me) if th["my_turn"]]


# ---- 出来事の並び ------------------------------------------------------------


def collect_events(node, me, my_email=""):
    """全部の発言・push・受け渡しを 1 本の時系列にする。基準探しも表示もこれを使う。

    戻り値は (出来事, 参照, 結び付きなし)。参照（他の PR / issue がこの番号を書いた）は出来事に
    混ぜない——この件の状態を変えないのに表示枠を食う。my_email は手元の git config の
    user.email（小文字）で、login に結び付いていない commit をこれで自分のものと見分ける。
    結び付きなしは、それでも誰のものか決められなかった commit の author 名（申告用）。"""
    tl = _Timeline()
    _spoken_events(node, tl)
    _push_events(node, me, my_email, tl)
    _request_events(node, tl)
    _timeline_events(node, tl)
    tl.ev.sort(key=lambda e: e["t"])
    tl.refs.sort(key=lambda e: e["t"])
    return tl.ev, tl.refs, sorted(tl.unlinked)


class _Timeline:
    """collect_events が積む 3 つの列: 出来事・参照・結び付きなしの commit の author 名。"""

    def __init__(self):
        self.ev, self.refs, self.unlinked = [], [], set()

    def add(self, t, who, kind, text, cat, bot=False, oid=None, key=None, to=None, resolved=None):
        # kind は表示の語で、判定には使わない。判定は key（言語に依らない種類）・to（受け渡しの宛先の login）・
        # resolved（スレッドが解決済みか）で見る。表示の語を比べると、文言を直すと黙って判定が変わる。
        # oid は出来事が指す commit（レビューは提出時の head、スレッドの最初の発言は付けた時点の commit、
        # push はその commit）。「私の痕跡以降に変わった file」の基準になる。本文コメントとスレッドへの
        # 返信にはない——返信の originalCommit は元の発言の commit を継ぐので、返信の時点を指さない
        self.ev.append({"t": ts(t), "who": who, "kind": kind, "text": text,
                        "bot": bot, "cat": cat, "oid": oid, "key": key, "to": to, "resolved": resolved})


def _spoken_events(node, tl):
    """発言: 本文のコメント・送信済みのレビュー・スレッドの発言。"""
    for c in node["comments"]["nodes"]:
        tl.add(c["createdAt"], name_of(c["author"]), "コメント", c["body"], SPOKEN,
               is_bot(c["author"]), key="comment")

    for r in node.get("reviews", {}).get("nodes", []):
        # 未送信（PENDING）は submittedAt が null で、相手にも届いていない。時系列には入れず
        # 「止めているもの」側で自分の宿題として扱う
        if r["state"] == "PENDING" or not r["submittedAt"]:
            continue
        label = {"APPROVED": "レビュー（承認）",
                 "CHANGES_REQUESTED": "レビュー（要修正）"}.get(r["state"], "レビュー")
        tl.add(r["submittedAt"], name_of(r["author"]), label, r["body"], SPOKEN,
               is_bot(r["author"]), oid=(r.get("commit") or {}).get("oid"), key="review")

    for th in node.get("reviewThreads", {}).get("nodes", []):
        state = "解決済" if th["isResolved"] else "未解決"
        for k, c in enumerate(th["comments"]["nodes"]):
            tl.add(c["createdAt"], name_of(c["author"]), f"スレッド {thread_where(th)}（{state}）",
                   c["body"], SPOKEN, is_bot(c["author"]),
                   oid=(c.get("originalCommit") or {}).get("oid") if k == 0 else None,
                   key="thread", resolved=bool(th["isResolved"]))


def _push_events(node, me, my_email, tl):
    """push: commit ごとに、誰の push に数えるかを決めて積む。誰のものか決められなかった author 名は tl.unlinked へ。"""
    for n in node.get("allCommits", {}).get("nodes", []):
        c = n["commit"]
        who, name = _pusher(c, me, my_email)
        # login に結びつかない作者の commit でも、私の push に数えたものは「私の commit かもしれない」に挙げない
        if name is not None and who == name:
            tl.unlinked.add(name)
        tl.add(c["committedDate"], who, "push",
               f"{c['oid'][:9]} {c['messageHeadline']} (+{c['additions']}/-{c['deletions']})",
               PUSH, oid=c["oid"], key="push")


def _pusher(c, me, my_email):
    """commit を誰の push に数えるか。戻り値は (誰, author 名)。author 名は login に結び付いていないときだけで、ほかは None。"""
    actor = c.get("author") or {}
    who = (actor.get("user") or {}).get("login")
    name = None
    if not who:
        name, email = (actor.get("name") or "（不明）"), (actor.get("email") or "").lower()
        who = me if my_email and email == my_email else name
    # 私の commit を他の人が rebase して push すると、作者は私のまま committedDate だけ新しくなる。それを私の push
    # に数えると「私が最後にしたこと」が rebase の時刻へ進み、その間の相手の発言が「その後」から消える。committer
    # が私でない人なら、その人の push にする（web-flow は GitHub の画面で私が出した commit。提案の取り込みなど）。
    # 逆に、他の人の commit を私が rebase して push したら私の push にする——相手の push に数えると、私の push の
    # 後に「相手が push」が並ぶ
    pusher = ((c.get("committer") or {}).get("user") or {}).get("login")
    if who == me and pusher and pusher not in (me, "web-flow"):
        who = pusher
    elif who != me and pusher == me:
        who = me
    return who, name


def _request_events(node, tl):
    """レビュー依頼。依頼の出来事は他の出来事と窓を取り合わないよう別に取る（QUERY の requestEvents）。"""
    for it in node.get("requestEvents", {}).get("nodes", []):
        r = it.get("requestedReviewer") or {}
        to = reviewer_name(r) if is_person(r) else f"{r.get('__typename') or '（不明）'}（依頼に数えない）"
        tl.add(it["createdAt"], name_of(it.get("actor")), "レビュー依頼", "→ " + to, EVENT,
               key="review_request", to=reviewer_name(r))


def _timeline_events(node, tl):
    """受け渡し（担当・下書きの出し入れ）と、ほかの PR・issue からの参照（出来事に混ぜず tl.refs へ）。"""
    for it in node.get("timelineItems", {}).get("nodes", []):
        k = it["__typename"]
        if k == "AssignedEvent":
            tl.add(it["createdAt"], name_of(it.get("actor")), "担当",
                   "→ " + name_of(it.get("assignee")), EVENT,
                   key="assign", to=(it.get("assignee") or {}).get("login"))
        elif k == "ReadyForReviewEvent":
            tl.add(it["createdAt"], name_of(it.get("actor")), "下書き解除", "", EVENT, key="ready")
        elif k == "ConvertToDraftEvent":
            tl.add(it["createdAt"], name_of(it.get("actor")), "下書きへ戻す", "", EVENT, key="draft")
        elif k == "CrossReferencedEvent":
            s = it.get("source") or {}
            if s.get("number"):
                tl.refs.append({"t": ts(it["createdAt"]),
                                "text": f"#{s['number']} {s.get('title', '')}"})


def find_anchor(ev, node, me):
    """「私が最後にしたこと」を決める。戻り値は (出来事 or None, 種別)。種別は
    mine（私の痕跡）/ handover（私に渡された時点）/ created（作成時）。

    自分の痕跡 → 自分に渡された時点 → 作成時、の順に落とす。渡された時点まで落とすのは、
    まだ一度も触っていない件（依頼が来たきり）でも「何がいつ自分に来たか」は思い出す助けに
    なるため。ここを作成時に直行させると、依頼の存在が出力から消える。"""
    mine = [e for e in ev if e["who"] == me and e["cat"] in (SPOKEN, PUSH)]
    if mine:
        return mine[-1], "mine"

    handover = [e for e in ev
                if (e["key"] in ("review_request", "assign") and e["to"] == me)
                or (e["cat"] == SPOKEN and mentioned(e["text"], me))]
    if handover:
        return handover[-1], "handover"
    return None, "created"


def last_spoken(ev, me):
    """私の最後の発言（push は含まない）。私宛の依頼を探す範囲はここで切る。"""
    mine = [e for e in ev if e["who"] == me and e["cat"] == SPOKEN]
    return mine[-1] if mine else None


# ---- 状態 --------------------------------------------------------------------


def head_rollup(node):
    """head commit のチェックの束（statusCheckRollup）。head がなければ None"""
    heads = node.get("head", {}).get("nodes")
    return heads[0]["commit"].get("statusCheckRollup") if heads else None


def check_state(node):
    """head commit のチェックを ([(赤の名前, URL)], 実行中の数, 緑の数) に畳む。"""
    rollup = head_rollup(node)
    if not rollup:
        return [], 0, 0
    red, running, green = [], 0, 0
    for c in rollup["contexts"]["nodes"]:
        if c["__typename"] == "CheckRun":
            if c["status"] != "COMPLETED":
                running += 1
            elif c["conclusion"] in GREEN:
                green += 1
            else:
                red.append((c["name"], c.get("detailsUrl") or ""))
        else:
            if c["state"] in ("PENDING", "EXPECTED"):
                running += 1
            elif c["state"] == "SUCCESS":
                green += 1
            else:
                red.append((c["context"], c.get("targetUrl") or ""))
    return red, running, green


def role_of(node, me, ev):
    """この件での私の立場。判定は lib/stance.py（/what-am-i-doing と共用）で、ここは GraphQL の
    node から素の値を取り出すだけ。"""
    is_pr = node["__typename"] == "PullRequest"
    requested = [reviewer_name(r) for r in requested_reviewers(node)] if is_pr else []
    reviewed = is_pr and (
        any(people.login(r["author"]) == me for r in node["reviews"]["nodes"])
        or any(people.login(c["author"]) == me
               for th in node["reviewThreads"]["nodes"] for c in th["comments"]["nodes"]))
    return stance(me, people.login(node["author"]), is_pr, requested, reviewed,
                  people.logins(node),
                  any(e["who"] == me and e["cat"] == SPOKEN for e in ev))


def my_turn(node, me, red):
    """「なぜ今それが自分の番なのか」を機械で列挙する。空なら自分の番ではない。

    理由を出すのは、ターンだけ告げられても戻れないため——戻ったときに要るのは、自分が何を
    期待されているかの中身の方である。持ち主（作者か、作者から渡された担当）の分は reason_table が決める。"""
    reasons = []
    if node["__typename"] == "PullRequest":
        if any(reviewer_name(r) == me for r in requested_reviewers(node)):
            reasons.append("レビュー依頼が私に来ている")
        if any(r["state"] == "PENDING" and people.login(r["author"]) == me
               for r in node["reviews"]["nodes"]):
            reasons.append("書きかけのレビューが未送信（相手には届いていない）")

        waiting = sum(1 for _ in threads_awaiting(node, me))
        if waiting:
            reasons.append(f"未解決スレッド {waiting} 件で相手が返している（私が返すターン）")
    return reasons + reason_table(node, red).get(me, [])


ASSIGNED = "私が担当（assignee）"


def reason_table(node, red):
    """形式上の理由の表 {login: [理由]}。見る人に依らない——my_turn は自分の分を、waiting_on は待ち先を読む。

    持ち主は /whose-turn と同じ turn.owners: 作者が自分を入れずに人を assignee に付けた PR は、下書き・CI 赤・衝突・
    指摘対応・マージ・依頼先を決めるターンが担当に回る。"""
    author = turn.login(node["author"])
    table = {}
    if node["__typename"] != "PullRequest":
        # issue を持つのは返答できる担当（waiting_on・turn_reasons の own と同じ）。Bot だけに振った issue は起票者が持ち、
        # Bot には理由を立てない
        for a in turn.assigned_people(node):
            table.setdefault(a, []).append(ASSIGNED)
        return table
    holders = turn.owners(node)
    holder = "作者" if author in holders else "担当"
    owned = []
    if node["isDraft"]:
        owned.append("下書きのまま（渡すのは私）")
    if red:
        owned.append(f"CI 赤は{holder}（私）しか外せない")
    if node["mergeable"] == "CONFLICTING":
        owned.append(f"衝突の解消は{holder}（私）")
    # 変更要求を出した人全員に依頼し直していれば、ターンはレビュアー（#1843）
    if turn.owes_change_requests(node):
        owned.append("要修正が付いている（指摘対応は私）")
    elif node["reviewDecision"] == "APPROVED" and not requested_reviewers(node):
        owned.append("承認済みで依頼も残っていない（マージは私）")
    for o in holders:
        table.setdefault(o, []).extend(owned)
    kinds, asked = formal_state(node)
    for who, kind in kinds.items():
        if kind in ("unrequested", "review_requested"):
            # 誰にも渡していない PR は、渡すまで誰も動けない。ここを「待ち」に落とすと、
            # 自分が止めている件が相手のターンに見える
            table.setdefault(who, []).append("レビュー依頼が誰にも出ていない（依頼先を決めるのは私）")
        elif kind == "rerequest":
            table.setdefault(who, []).append(
                "作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は私）" if asked else
                "作者以外の人のレビューが付いた。人宛のレビュー依頼を出した記録はない（依頼先を決めるか指摘対応は私）")
    # 作者が assignee にもなっているのは普通の運用で、それだけではターンの理由にならない。持ち主でない assignee は、
    # 担当がターンの根拠
    for a in people.logins(node):
        if a != author and a not in holders:
            table.setdefault(a, []).append(ASSIGNED)
    return table


# Copilot などの Bot 宛の依頼は依頼に数えない（/whose-turn と同じ。事実は people.py）
is_person = people.requested_person


# レビューの依頼先の名前。User は login、Team は org/slug（/whose-turn と同じ文字。事実は people.py）
reviewer_name = people.reviewer


def requested_reviewers(node):
    return [r["requestedReviewer"] for r in node["reviewRequests"]["nodes"]
            if is_person(r["requestedReviewer"])]


def request_window_cut(node):
    """依頼の出来事の窓（REQUEST_WINDOW 件）が埋まり、それより前が有りうるか。timelineItems の totalCount は
    itemTypes で絞る前の総数で比べられず、hasPreviousPage が絞った後の意味かは GitHub の文書にない。どちらの意味でも
    偽なら前はないので、件数と両方で見る。"""
    req = node.get("requestEvents") or {}
    return len(req.get("nodes", [])) >= REQUEST_WINDOW \
        and (req.get("pageInfo") or {}).get("hasPreviousPage") is not False


def formal_state(node):
    """今の依頼がない PR を、人ごとに、もう渡したかで分けた {login: 分け方} と、人宛のレビュー依頼を出したか（asked）の組。
    対象外（issue・下書き・依頼が残る・要修正・承認済み）は ({}, None)。分け方のキーは、持ち主（turn.owners）に立つ
    依頼先を決めるターンの種別（turn.request_kind。/whose-turn と同じ判定で、rerequest・review_requested・
    unrequested）と、渡し終えた作者の assigned（依頼先を決めるのは担当で、作者のターンはない）。
    今の依頼の一覧だけで見ないのは、レビューを送った人を GitHub が依頼から外すため（#1901）。レビューは人ごとの
    最新（latestReviews）から、依頼は依頼の出来事だけの窓（requestEvents）から読み、他の出来事と窓を取り合わない。"""
    if not (node["__typename"] == "PullRequest"
            and not node["isDraft"] and not requested_reviewers(node)
            and node["reviewDecision"] not in ("CHANGES_REQUESTED", "APPROVED")):
        return {}, None
    # 窓になくても前が有りうるなら None。分け方は依頼していない側に倒し、見ていないものに読み違いを添える
    asked = any(is_person(it.get("requestedReviewer")) for it in node["requestEvents"]["nodes"]) \
        or (None if request_window_cut(node) else False)
    author = turn.login(node["author"])
    holders = turn.owners(node)
    kind = turn.request_kind(node, node["latestReviews"]["nodes"], asked)
    if author not in holders:
        return {author: "assigned", **{o: kind for o in holders}}, asked
    # 作者が持ち主のまま人へ渡した、まだ誰も依頼もレビューもしていない PR（assignee の種別が取れない GitHub）
    if kind == "unrequested" and turn.author_holds_handed(node):
        return {author: "assigned"}, asked
    return {author: kind}, asked


def shows_candidates(node, me):
    """依頼先の候補を出すか。依頼先を決める（決め直す）のが私の PR——誰にも渡していない・依頼がレビューなしで外れた・
    人宛の依頼の記録がないままレビューだけ付いた。my_turn の理由と、端末と HTML の候補が同じ述語を見る。"""
    kinds, asked = formal_state(node)
    kind = kinds.get(me)
    return kind in ("unrequested", "review_requested") or (kind == "rerequest" and not asked)


def request_cap_line(node, me):
    """依頼の出来事の窓が切れた PR の「見ていないもの」の 1 項（切れていなければ None）。私の分け方が、前に人へ
    依頼していれば変わるときだけ、その読み違いを添える（unrequested は、前に依頼していても review_requested と同じ
    出力なので添えない）。"""
    if not request_window_cut(node):
        return None
    kinds, asked = formal_state(node)
    kind = kinds.get(me)
    note = ""
    if asked is None and kind == "rerequest":
        note = "。前に人へ依頼していれば再依頼のターンで、出している依頼先の候補は要らない"
    elif asked is None and kind == "assigned" and turn.author_holds_handed(node):
        note = "。前に人へ依頼していれば、担当に渡したと分けたのは誤りで、依頼先を決めるのは私（依頼先の候補も出していない）"
    return (f"レビュー依頼の出来事の古い方（新しい {REQUEST_WINDOW} 件で窓が埋まり、それより前が有りうる。件数は"
            "読めない。Bot 宛の依頼もこの数に入る）。私宛の依頼がそこにだけあれば見落とす" + note)


def owner_cap_lines(node):
    """持ち主と指摘対応の判定が見ていないものの項。assignee の種別が取れない GitHub と、人ごとの意見が切れた要修正"""
    if node["__typename"] != "PullRequest":
        return []
    out = []
    author = turn.login(node["author"])
    if node.get("assigneeKindsUnknown") and any(a != author for a in people.logins(node)):
        out.append("assignee が人か Bot か（この GitHub は assignedActors を返さない。CI 赤・衝突・要修正・マージ・下書きの"
                   "ターンを担当へ移さず作者が持つ形で出した。Bot の assignee も人として数え、作者が assignee に入っていない"
                   "未依頼の PR は担当待ちと出した）")
    opinions = node["latestOpinionatedReviews"]
    if node["reviewDecision"] == "CHANGES_REQUESTED" and opinions["totalCount"] > len(opinions["nodes"]):
        out.append(f"人ごとの意見の残り {opinions['totalCount'] - len(opinions['nodes'])} 件（{opinions['totalCount']} 件中、"
                   f"{len(opinions['nodes'])} 件だけ取った）。変更要求の全員に依頼し直したかを見ずに、指摘対応を持ち主の"
                   "ターンとして出している")
    return out


def judge_cap_lines(node, me):
    """判定が見ていないものの項（依頼の出来事の窓と、持ち主・指摘対応の判定）。端末と HTML が同じ並びで使う。"""
    first = request_cap_line(node, me) if node["__typename"] == "PullRequest" else None
    return ([first] if first else []) + owner_cap_lines(node)


def waiting_on(node, me):
    """自分の番でないときに待っている相手。PR は依頼先、なければ形式上の理由を持つ人（持ち主を先に、次に返答できる
    作者）、それもなければ担当がターンの根拠の人。issue は担当、いなければ起票者。担当の印だけで選ばない——作者が持ち主のまま担当を付けた PR（assignee の種別が
    取れない GitHub）で依頼先を決めるターンが作者にあるとき、作者本人には自分の番と出しながら第三者には担当待ちと出す"""
    is_pr = node["__typename"] == "PullRequest"
    author = turn.login(node["author"])
    # 退会済みの作者は None で比べ、名前を出す所でだけ「（不明）」にする
    shown = name_of(node["author"])
    if is_pr:
        names = [reviewer_name(r) for r in requested_reviewers(node)]
        if names:
            return "レビュー待ち: " + ", ".join(names)
        table = reason_table(node, check_state(node)[0])
        owes = {p for p, rs in table.items() if any(r != ASSIGNED for r in rs)}
        who = [o for o in turn.owners(node) if o in owes] \
            or ([author] if turn.answerable(node["author"]) and author in owes else []) \
            or [a for a in turn.assigned_people(node) if table.get(a)]
        if who == [author]:
            return f"作者 {shown} 待ち"
        if who:
            return "担当 " + ", ".join(who) + " 待ち"
        if author != me:
            return f"作者 {shown} 待ち"
    # issue を持つのは、担当（返答できる assignee）がいれば担当で、いなければ起票者（turn_reasons の own と同じ。Bot だけが
    # assignee の issue は起票者が持つ）。私が担当なら自分の番なので、ここへは来ない
    elif assigned := [a for a in turn.assigned_people(node) if a != me]:
        return "担当 " + ", ".join(assigned) + " 待ち"
    elif author != me:
        return f"起票者 {shown} 待ち"
    return "待っている相手は記録にない"


def approval(decision):
    """reviewDecision の日本語。知らない値は生のまま出す（API の値を隠さない）。"""
    return APPROVAL.get(decision, str(decision))


def me_or(who, me):
    return "私" if who == me else who


# ---- 私への依頼とターンの理由 --------------------------------------------------


def find_ask(ev, node, me, cutoff, own):
    """最後に私へ向けられた依頼を 1 つ返す。cutoff より後だけを見る（None なら全期間）。

    自分の最後の発言だけでは戻れない——「相手が今その件で私に何を求めているか」が要る。
    メンション・レビュー依頼・私が返すターンの未解決スレッドを同じ土俵で見て、最も新しいものを取る。

    cutoff を None にできるのが要点。自分がまだ発言していない件では、依頼は「渡された時点」より
    前に来ていることがある（本文で頼まれた後にレビュー依頼ボタンが押される順序）。基準より後に
    限ると、その依頼が丸ごと消えて「依頼は来ていない」と出る（実測: レビュー依頼の 27 分前に
    本文で 3 点を名指しで委ねられていた PR で発生）。

    own（私が持っている自分の PR〔担当に渡していない〕/ 担当の issue・assignee のない自分の issue）では、名指しのない発言も最後の 1 件だけ拾う。自分の件への
    発言は宛先を書かないのが普通で（実測: 「main を取り込むと lint が赤になるので合わせて
    ほしい」が @ なしで来ていた）、名指しだけを待つと丸ごと落ちる。unaddressed=True を付けて
    返し、表示側で「名指しはない」と断る。拾うのは本文のある発言だけで、解決済みスレッドは
    見ない——本文なしの承認や、push で直して閉じたスレッドが「求められていること」に化ける。"""
    later = [e for e in ev if cutoff is None or e["t"] > cutoff]
    hits = [e for e in later if (
        (e["cat"] == SPOKEN and mentioned(e["text"], me) and not e["resolved"])
        or (e["key"] == "review_request" and e["to"] == me))]
    if hits:
        # 本文を持つ発言を、レビュー依頼ボタンより優先する。ボタンは中身がなく、押された順序も
        # 本文の依頼と前後する（本文で頼んでからボタンを押す運用が普通）。新しい方を機械的に
        # 取ると、実際の用件が書いてある方が消える
        spoken = [h for h in hits if h["cat"] == SPOKEN]
        chosen = spoken[-1] if spoken else hits[-1]
        buttons = [h for h in hits if h["cat"] != SPOKEN and h["t"] > chosen["t"]]
        if buttons:
            chosen = dict(chosen, followup=buttons[-1])
        return chosen

    # 名指しがなくても、私が返すターンの未解決スレッドに相手が返していれば、それが依頼にあたる。新しい返事のものを取る。
    # 私が入っているスレッドは、そのスレッドの私の発言の後に相手が返している（my_turn）ので、cutoff（ほかの所の私の
    # 発言かもしれない）で落とさない。落とすと、まだ返していない返事が「求められていること」から消える。私がまだ
    # 入っていないスレッド（自分の件の新しい指摘）は、cutoff より後のものだけを取り、名指しがないと断る
    waiting = [th for th in threads_awaiting(node, me)
               if th["mine_last"] or cutoff is None or ts(th["last"]["createdAt"]) > cutoff]
    if waiting:
        # 私が入っているスレッドの返事を、私がまだ入っていない新しい指摘より先に取る（名指しのない方を取ると、私への
        # 返事が「求められていること」から消え、理由も「問いかは本文で確かめる」に弱まる）
        th = max(waiting, key=lambda th: (bool(th["mine_last"]), ts(th["last"]["createdAt"])))
        c = th["last"]
        ask = {"t": ts(c["createdAt"]), "who": name_of(c["author"]),
               "kind": f"スレッド {thread_where(th)}（未解決）", "text": c["body"],
               "bot": is_bot(c["author"]), "cat": SPOKEN,
               "key": "thread", "to": None, "resolved": False}
        return ask if th["mine_last"] else dict(ask, unaddressed=True)

    # スレッドの発言は上の threads_awaiting が私のターンかを決め終えているので、ここでは見ない。担当に渡した自分の
    # PR は担当のターンで（unresolved_threads・/whose-turn と同じ）、own が偽で来る（turn_reasons）
    if own:
        others = [e for e in later if e["cat"] == SPOKEN and e["key"] != "thread" and e["who"] != me
                  and not e["bot"] and not e["resolved"] and (e["text"] or "").strip()]
        if others:
            return dict(others[-1], unaddressed=True)
    return None


def turn_reasons(node, me, ev, red):
    """自分の番の理由と、それを決めた入力データ。戻り値は (理由の列, 私宛の依頼か None, 私の最後の発言か None,
    名指しのない発言も見たか〔自分の件を私が持っている〕)。
    端末の報告（render）と HTML の入力データ（page_item）が同じ式を通る。"""
    reasons = my_turn(node, me, red)
    spoke = last_spoken(ev, me)
    # 名指しのない発言も私への依頼に読むのは、自分の件を私が持っているときだけ。担当に渡した自分の PR は担当のターン
    # で、名指しのない発言を見ない。issue も、ほかの人だけが assignee のものは起票者でなく assignee が持つ（/whose-turn
    # も issue のターンを assignee と名指しで決める）。見ていないのに「私の件への発言もない」と言わないよう、戻り値の
    # 4 つ目もこれにする
    if node["__typename"] == "PullRequest":
        own = owns(node, me) and me in turn.owners(node)
    else:
        # Bot（Copilot など）だけが assignee の issue は、作者が持ったまま（turn.owners と同じ）
        assigned = turn.assigned_people(node)
        own = me in assigned or (people.login(node.get("author")) == me and not assigned)
    ask = find_ask(ev, node, me, spoke["t"] if spoke else None, own)
    # 名指しで頼まれて返していない状態は、依頼ボタンも未解決スレッドもないまま成立する。
    # 形式の信号が 1 つも立たないときの取りこぼしを、これで塞ぐ。他の理由があっても足す——
    # 別の事実で、片方だけ告げると依頼の存在が 1 行目から消える。名指しのない発言（unaddressed）は
    # 問いかどうか機械では決められないが、自分の件で相手が最後に発言していれば少なくとも読むのは私
    if ask:
        reasons.append("私の件に相手の発言があり、その後に私は発言していない（問いかは本文で確かめる）"
                       if ask.get("unaddressed") else
                       "私宛の依頼が来ていて、その後に私は発言していない")
    return reasons, ask, spoke, own


def owns(node, me):
    """自分の件か（作者か assignee）。"""
    return people.login(node.get("author")) == me or me in people.logins(node)


def unresolved_threads(node, me):
    """未解決で人が入っているスレッド。相手（私でない人）の最後の発言と、私が返すターンかを添える。
    私しか発言していないスレッドは出さない——それは指摘ではなく、私が出した側。私が返すターンかは /whose-turn と
    同じ turn.thread_turns で決める（人の PR で他の人同士が話しているスレッドは、私が返すターンではない）。"""
    out = []
    own = owns(node, me)
    # 返すターンと再確認のターン。私が返すターンかと、私でない誰が返すターンかを、スレッドごとに引く
    turns = turn.thread_turns(node) if "reviewThreads" in node else []
    # 自分の件では、持ち主の側（作者と、作者から渡された担当）の返事も私の側の返事。担当の仲間が最後に返したスレッドは
    # 相手（レビュアー）のターンで、私が返すターンではない
    side = {me} | (set(turn.owner_side(node)) if own and node.get("assignees") else set())
    for th in node.get("reviewThreads", {}).get("nodes", []):
        if th["isResolved"]:
            continue
        cs = [c for c in th["comments"]["nodes"] if not is_bot(c["author"])]
        theirs = [c for c in cs if people.login(c["author"]) != me]
        if not theirs:
            continue
        mine = [c for c in cs if people.login(c["author"]) == me]
        last = people.login(cs[-1]["author"])
        # 仲間の返事を私の側に数えるのは、スレッドに持ち主の側の外の人（レビュアー）が居るときだけ。私と担当だけの
        # スレッドで担当が返せば、それは私への返事で私が返すターン
        ours = side if any(people.login(c["author"]) not in side for c in cs) else {me}
        opener = people.login(cs[0]["author"])
        # 持ち主の側の私以外の人（渡した担当など）が立てて、側の外の人（返答できる人）が返していないスレッドは、側の残り
        # （私を含む）への問い。答える側は立てた人を除いた残り（turn.thread_turns と同じ）。私が側に居ないとき（持ち主でない
        # 共同の担当）は当たらない
        osd = set(turn.owner_side(node)) if own else set()
        outsiders = {turn.answerable(c["author"]) for c in cs} - osd - {None}
        if me in osd and opener in osd - {me} and not outsiders:
            ours = osd - {opener}
        mine_turn = any(t is th and w == me for t, w, _, _ in turns)
        # 私でない人が返すターン。人の最後の発言が私でなく、私が書いたか自分の件のスレッドだけに添える（私が最後なら「私が
        # 最後に発言している」、人の PR で私の入っていないスレッドは「私は入っていない」）
        # 返答できない名義（退会済みの作者は None）は返せないので挙げない
        owes = ([w for t, w, _, ps in turns if t is th and ps and w and w != me]
                if last != me and not mine_turn and (mine or own) else [])
        # 削除された行への指摘（diffSide が LEFT）は、line が base の版の行番号。head の行として読むと別の行になる
        out.append({"path": th["path"], "line": th.get("line"), "outdated": th.get("isOutdated"),
                    "left": th.get("diffSide") == "LEFT",
                    "last": theirs[-1],
                    "my_turn": mine_turn,
                    # 人の最後の発言が私の側（私以外の持ち主）か。端末の「相手のターン」の言い方を分ける
                    "side_last": (last or UNKNOWN) if last != me and last in ours and not mine_turn else None,
                    "owes": owes,
                    # 私の最後の発言の時刻。私が返すターンで相手がその後に返していれば、「私の発言以降にその file が
                    # どう変わったか」を出す基準になる（直したと言われた件で要るのは関数の今の姿でなく差分）
                    "mine_t": ts(mine[-1]["createdAt"]) if mine else None,
                    "mine_last": mine[-1] if mine else None})
    # 私が返すターンを先に（並びはそのほかは GitHub の順のまま）。一覧は THREAD_CAP 件で切るので、他の人同士の
    # スレッドが前に 10 件並ぶと、1 行目が「私が返すターン」と言うスレッドが一覧から落ちた
    out.sort(key=lambda th: not th["my_turn"])
    return out
