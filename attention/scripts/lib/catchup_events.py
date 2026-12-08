"""/catchup の出来事の並び（collect_events）と、私の最後の発言（find_anchor）。発言・push・レビュー依頼・受け渡しを
時刻の順に並べ、報告の行に使う整形の補助（時刻・名前・抜粋・スレッドの場所）も持つ。取得も出力もしない。

catchup_judge.py から分けた（分け方は attention/docs/code-layout.md）。判定（CI と承認の状態・誰のターンか・
私への依頼）は catchup_judge に在り、ここを読む。ほかの catchup_* の部品は `catchup_events.ts` のように
モジュール名を付けて呼ぶ。"""

import datetime as dt
import re

from ghtext import is_bot, mentioned
import people

# 出来事の種別。spoken だけが「発言」で、依頼を探す範囲の切れ目になる。push は痕跡だが返事ではない
SPOKEN, PUSH, EVENT = "spoken", "push", "event"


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


# ---- 出来事の並び ------------------------------------------------------------


def collect_events(node, me, my_email=""):
    """全部の発言・push・受け渡しを 1 本の時系列にする。基準探しも表示もこれを使う。

    戻り値は (出来事, 参照, 結び付きなし)。参照（他の PR / issue がこの番号を書いた）は出来事に
    混ぜない——この件の状態を変えないのに表示枠を食う。my_email はローカルの git config の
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
        to = people.reviewer(r) if people.requested_person(r) else f"{r.get('__typename') or '（不明）'}（依頼に数えない）"
        tl.add(it["createdAt"], name_of(it.get("actor")), "レビュー依頼", "→ " + to, EVENT,
               key="review_request", to=people.reviewer(r))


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
