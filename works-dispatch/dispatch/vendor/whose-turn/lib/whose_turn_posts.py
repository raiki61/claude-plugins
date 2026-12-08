"""/whose-turn の材料の読み。PR と issue の発言の並び・メンションに本人が返したか・draft へ戻した時・担当になった日・
取得の上限に当たった行と、時刻と表示の幅。

判定（whose_turn_signals・whose_turn_tiers）と報告（whose_turn_facts・whose_turn_report）が読むいちばん下の層で、
ほかの whose_turn_ の部品を読まない。gh は呼ばない（GitHub から取るのは入口 whose-turn.py）。
メンションの決まりは、入口 whose-turn.py の冒頭の docstring の〈メンション〉。
"""

# shared-copy: attention/scripts/lib/whose_turn_posts.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_posts.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_posts.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_posts.py。

import datetime as dt
import re
import unicodedata

import ghpage
import ghtext
import people


# GitHub の時刻は UTC（Z 終端）。見出しだけローカル（%Z 付き）にして各行を生のまま出すと、
# 同じ報告の中で 9 時間ずれる（実測 2026-09-01・JST: 見出し 06:32 JST、行は 21:32 のまま）。
# 全部ローカルへ寄せる。None は「この機械のローカル」で、夏時間のある地域でも時刻ごとに
# 正しいオフセットが付く（now().astimezone().tzinfo だと今の固定オフセットになり、冬の
# 時刻を夏に見ると 1 時間ずれる）。検査はこの値を UTC に固定して回す
LOCAL_TZ = None


def local_time(ts, fmt="%m-%d %H:%M"):
    """ISO 8601（UTC）をローカル時刻で整形する"""
    at = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return at.astimezone(LOCAL_TZ).strftime(fmt)


def latest(values):
    values = [v for v in values if v]
    return max(values) if values else None


def head_commit(pr):
    return pr["commits"]["nodes"][0]["commit"]


def back_to_draft_at(pr):
    """draft の PR を最後に draft へ戻した日時。draft でないか、戻した記録がなければ None"""
    if not pr["isDraft"]:
        return None
    return latest(e["createdAt"] for e in pr["timelineItems"]["nodes"] if e["__typename"] == "ConvertToDraftEvent")


def before_draft(pr, at):
    """draft の PR で、その日時が最後に draft へ戻した時以前か。戻す前の依頼・頼みは「直すから待って」で止まっている——
    GitHub は draft へ戻してもレビュー依頼を消さないので、数えると作者が直している最中の PR がレビュアーの自分の番に
    出続ける。戻した記録のない draft（最初から draft）では偽——draft の間に付けた依頼は作者が意図して出した「今見て
    ほしい」の合図（GitHub は CODEOWNERS への依頼を ready for review にした時に出すので、draft の間の依頼は人が付けたもの。
    実測 2026-10-28・IL-SW-AI/guided-resolver #2233: draft のまま設計書のレビューを頼まれ、レビュアーの一覧に出なかった）"""
    back = back_to_draft_at(pr)
    return bool(back) and at <= back


def posts_of_issue(issue):
    return [post(issue["id"], issue["author"], issue["createdAt"], issue["body"])] + comment_posts(issue["comments"])


def posts_of_pr(pr):
    posts = comment_posts(pr["comments"])
    posts += [
        post(r["id"], r["author"], r["submittedAt"], r["body"])
        for r in pr["reviews"]["nodes"]
        if r.get("body")
    ]
    for t in pr["reviewThreads"]["nodes"]:
        posts += comment_posts(t["comments"])
    return sorted(posts, key=lambda p: p["at"])


def post(node_id, actor, at, body):
    return {"id": node_id, "author": actor, "at": at, "body": body or ""}


def comment_posts(conn):
    return [post(c["id"], c["author"], c["createdAt"], c["body"]) for c in conn["nodes"]]


def latest_human_post(posts):
    humans = [p for p in posts if not ghtext.is_bot(p["author"])]
    return humans[-1] if humans else None


def issue_refs(text, repo):
    """本文が指す自リポジトリの issue / PR の番号。#1466 と、完全 URL（CLAUDE.md が短縮参照を禁じている
    箇所は URL でしか書かれない）の両方。読み方は lib/ghtext.py に 1 つだけ置く。"""
    return ghtext.repo_refs(text, repo)


def unverified_replies(pr, who):
    """本文コメントで who が呼ばれ、その後に who が発言しているもの。返したかは見ていない。

    メンションは「後に本人の発言があれば返した」で倒している。スレッドと違い本文コメントは
    返信が紐づかないので、別の話で発言しただけでも返したことになる。ここは機械では決められ
    ないので、件数とあり処だけ出して読む側が見に行けるようにする（黙って倒したままにすると、
    見ていないことが報告のどこにも残らない）。"""
    posts = [p for p in posts_of_pr(pr) if not ghtext.is_bot(p["author"])]
    body = {c["id"] for c in pr["comments"]["nodes"]}
    return [
        p
        for i, p in enumerate(posts)
        if p["id"] in body
        and not same_login(people.login(p["author"]), who)
        and any(same_login(who, m) for m in ghtext.mentions(p["body"]))
        and any(same_login(people.login(q["author"]), who) for q in posts[i + 1 :])
    ]


def same_login(a, b):
    """GitHub の login は大文字小文字を区別しない（@Bob は bob を呼んでいる）"""
    return bool(a) and bool(b) and a.casefold() == b.casefold()


def excerpt(body, who, width=60):
    text = ghtext.readable(body)
    m = re.search(re.escape("@" + who), text, re.I)
    return cut(text[m.start() if m else 0 :], width)


def unanswered(posts, known=()):
    """{呼ばれた login: 材料}。その後に本人のコメントがあれば外す。材料は最初の未返信のメンションのもの。

    login は大文字小文字を区別せず突き合わせる。キーは、この PR の発言者か known（呼ぶ側が知っている login）に
    いればその正しい綴りで、いなければ本文に打たれたまま。"""
    canon = {x.casefold(): x for x in [*known, *(people.login(p["author"]) for p in posts)] if x}
    out = {}
    for n, p in enumerate(posts):
        if ghtext.is_bot(p["author"]):
            continue
        later = {people.login(q["author"]).casefold() for q in posts[n + 1 :] if people.login(q["author"])}
        prev = latest_human_post(posts[:n])
        # 知らない login は最初に打たれた綴りに寄せる（@Dave と後の @dave を 2 人にしない）
        for who in sorted({canon.setdefault(m.casefold(), m) for m in ghtext.mentions(p["body"])}):
            if same_login(who, people.login(p["author"])) or who.casefold() in later or who in out:
                continue
            out[who] = {
                "post_id": p["id"],
                "since": p["at"],
                "by": people.login(p["author"]),
                "excerpt": excerpt(p["body"], who),
                "text": ghtext.readable(p["body"]),
                "reacted": False,  # 後から REACTIONS_QUERY で埋める
                "reply_to_own": bool(prev) and same_login(people.login(prev["author"]), who),
            }
    return out


def pr_unanswered(pr, known=()):
    """PR のメンション（unanswered）。draft へ戻した PR では、戻した後にも返していないメンションがある人は、その最初のものを
    材料にする——戻す前のメンションが残ったまま戻した後に新しく頼まれると、最初の 1 件だけでは before_draft が真になり、
    後の頼みの本文も読む側に届かない"""
    posts = posts_of_pr(pr)
    # 戻した後の発言だけで呼ぶ回も、PR 全体の発言者の綴りで突き合わせる（@Bob と bob を 2 人にしない）
    known = [*known, *(people.login(p["author"]) for p in posts)]
    out = unanswered(posts, known)
    back = back_to_draft_at(pr)
    if back:
        for who, info in unanswered([q for q in posts if q["at"] > back], known).items():
            out = {k: v for k, v in out.items() if not same_login(k, who)}
            # 直前の発言は戻す前のものも含めて見る（戻した後の最初のメンションで「直前はあなたの発言」を落とさない）
            prev = latest_human_post([q for q in posts if q["at"] < info["since"]])
            out[who] = {**info, "reply_to_own": bool(prev) and same_login(people.login(prev["author"]), who)}
    return out


def participants(node):
    """PR・issue の作者・assignee・レビューを頼まれた人。メンションの login の正しい綴りを引くのに使う"""
    asked = (people.reviewer(rq["requestedReviewer"]) for rq in node.get("reviewRequests", {}).get("nodes", []))
    return [people.login(node.get("author")), *map(people.login, people.assignee_nodes(node)), *asked]


def open_prs_referencing(issue, prs=()):
    """issue を相互参照している open PR と、ブランチ名か題名に issue 番号を含む open PR。
    後者は本文で参照していない PR（例: feature/1127-… から作った PR）を拾うため。"""
    refs = {
        e["source"]["number"]
        for e in issue["timelineItems"]["nodes"]
        if e["__typename"] == "CrossReferencedEvent"
        and (e.get("source") or {}).get("__typename") == "PullRequest"
        and e["source"].get("state") == "OPEN"
    }
    token = re.compile(rf"(?<!\d){issue['number']}(?!\d)")
    refs |= {
        p["number"] for p in prs if token.search(p["headRefName"] + " " + p["title"])
    }
    return sorted(refs)


def assigned_at(item, who):
    return latest(
        e["createdAt"]
        for e in item["timelineItems"]["nodes"]
        if e["__typename"] == "AssignedEvent"
        and (e.get("assignee") or {}).get("login") == who
    )


TIMELINE_LAST = 100  # PR_QUERY の timelineItems(last: …) と同じ数


def timeline_cut(item):
    """履歴（timelineItems の last: 100）の古い方が切れている恐れがあるか。100 件ちょうど取れたら切れているとみなす"""
    return len(item["timelineItems"]["nodes"]) >= TIMELINE_LAST


def post_conns(pr):
    """発言を運ぶ接続（posts_of_pr が読むもの）と、上限の行に出す名前"""
    conns = [
        (pr["reviews"], "レビュー"),
        (pr["comments"], "コメント"),
        (pr["reviewThreads"], "スレッド"),
    ]
    return conns + [
        (t["comments"], "スレッド内コメント") for t in pr["reviewThreads"]["nodes"]
    ]


# timelineItems は上限検査に入れない。totalCount が itemTypes で絞る前の総数を返すため
# （実測: #1471 は履歴 5 件のうち対象 1 件）、比べても常に「足りない」になる。代わりに last: 100 で取る
def limits_of_pr(pr):
    where = f"#{pr['number']}"
    conns = [
        (pr["assignees"], "assignee"),
        (pr["reviewRequests"], "レビュー依頼"),
        # 切れていると指摘対応を集約値どおり残す（turn.owes_change_requests）
        (pr["latestOpinionatedReviews"], "人ごとの意見"),
    ] + post_conns(pr)
    rollup = head_commit(pr)["statusCheckRollup"]
    if rollup:
        conns.append((rollup["contexts"], "チェック"))
    return [ghpage.truncated(c, w, where) for c, w in conns]


def limits_of_issue(issue):
    where = f"#{issue['number']}"
    conns = [
        (issue["assignees"], "担当"),
        (issue["comments"], "コメント"),
    ]
    return [ghpage.truncated(c, w, where) for c, w in conns]


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def cut(s, w):
    used = 0
    for i, c in enumerate(s):
        used += width(c)
        if used > w:
            return s[:i] + "…"
    return s
