"""/whose-turn の材料の読み。PR と issue の発言の並び・メンションに本人が返したか・draft へ戻した時・担当になった日・
取得の上限に当たった行と、時刻と表示の幅。

判定（whose_turn_signals・whose_turn_tiers）と報告（whose_turn_facts・whose_turn_report）が読むいちばん下の層で、
ほかの whose_turn_ の部品を読まない。gh は呼ばない（GitHub から取るのは whose_turn_cli）。
メンションの決まりは、入口 whose-turn.py の冒頭の docstring の〈メンション〉。
"""

# shared-copy: attention/scripts/lib/whose_turn_posts.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_posts.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_posts.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_posts.py。

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any, Optional, Union

import ghnode
import ghpage
import ghtext
import people
from whose_turn_open import OpenIssue, OpenPr

Item = Union[OpenPr, OpenIssue]

# GitHub の時刻は UTC（Z 終端）。見出しだけローカル（%Z 付き）にして各行を生のまま出すと、
# 同じ報告の中で 9 時間ずれる（実測 2026-09-01・JST: 見出し 06:32 JST、行は 21:32 のまま）。
# 全部ローカルへ寄せる。None は「この機械のローカル」で、夏時間のある地域でも時刻ごとに
# 正しいオフセットが付く（now().astimezone().tzinfo だと今の固定オフセットになり、冬の
# 時刻を夏に見ると 1 時間ずれる）。検査はこの値を UTC に固定して回す
LOCAL_TZ: Optional[dt.tzinfo] = None


@dataclasses.dataclass(frozen=True)
class Post:
    """PR か issue の発言 1 つ（本文・コメント・レビュー・スレッドの発言）。"""

    id: str
    author: Optional[ghnode.Actor]
    at: str
    body: str


@dataclasses.dataclass(frozen=True)
class Mention:
    """返していないメンションの、材料にする 1 件（最初の未返信のもの）。"""

    post_id: str
    since: str
    by: Optional[str]
    excerpt: str
    text: str
    reply_to_own: bool     # 直前の人の発言が、呼ばれた本人の物か
    reacted: bool = False  # 本人のリアクションが付いているか（whose_turn_cli が後から引いて埋める）


def local_time(ts: str, fmt: str = "%m-%d %H:%M") -> str:
    """ISO 8601（UTC）をローカル時刻で整形する"""
    at = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return at.astimezone(LOCAL_TZ).strftime(fmt)


def latest(values: Iterable[Optional[str]]) -> Optional[str]:
    """いちばん後の日時。どれも無ければ None"""
    return max((v for v in values if v), default=None)


def back_to_draft_at(pr: OpenPr) -> Optional[str]:
    """draft の PR を最後に draft へ戻した日時。draft でないか、戻した記録がなければ None"""
    if not pr.draft:
        return None
    return latest(e.at for e in pr.events if e.kind == "ConvertToDraftEvent")


def before_draft(pr: OpenPr, at: str) -> bool:
    """draft の PR で、その日時が最後に draft へ戻した時以前か。戻す前の依頼・頼みは「直すから待って」で止まっている——
    GitHub は draft へ戻してもレビュー依頼を消さないので、数えると作者が直している最中の PR がレビュアーの自分の番に
    出続ける。戻した記録のない draft（最初から draft）では偽——draft の間に付けた依頼は作者が意図して出した「今見て
    ほしい」の合図（GitHub は CODEOWNERS への依頼を ready for review にした時に出すので、draft の間の依頼は人が付けたもの。
    実測 2026-10-28・example-org/example-app #2233: draft のまま設計書のレビューを頼まれ、レビュアーの一覧に出なかった）"""
    back = back_to_draft_at(pr)
    return back is not None and at <= back


def posts_of_issue(issue: OpenIssue) -> list[Post]:
    return [Post(issue.id, issue.author, issue.created_at, issue.body), *comment_posts(issue.comments)]


def posts_of_pr(pr: OpenPr) -> list[Post]:
    """PR の発言を時刻の順に。未送信のレビュー（日時がない）は drop_pending が先に外している。"""
    posts = comment_posts(pr.comments)
    posts += [Post(r.id, r.author, r.submitted_at, r.body) for r in pr.reviews.nodes if r.body and r.submitted_at]
    for t in pr.threads.nodes:
        posts += comment_posts(t.comments)
    return sorted(posts, key=lambda p: p.at)


def comment_posts(comments: ghnode.Conn[ghnode.Comment]) -> list[Post]:
    return [Post(c.id, c.author, c.at, c.body) for c in comments.nodes]


def latest_human_post(posts: Iterable[Post]) -> Optional[Post]:
    humans = [p for p in posts if not ghtext.is_bot(p.author)]
    return humans[-1] if humans else None


def issue_refs(text: str, repo: Optional[ghnode.Repo]) -> set[int]:
    """本文が指す自リポジトリの issue / PR の番号。#1466 と、完全 URL（CLAUDE.md が短縮参照を禁じている
    箇所は URL でしか書かれない）の両方。読み方は lib/ghtext.py に 1 つだけ置く。"""
    return ghtext.repo_refs(text, repo)


def unverified_replies(pr: OpenPr, who: Optional[str]) -> list[Post]:
    """本文コメントで who が呼ばれ、その後に who が発言しているもの。返したかは見ていない。

    メンションは「後に本人の発言があれば返した」で倒している。スレッドと違い本文コメントは
    返信が紐づかないので、別の話で発言しただけでも返したことになる。ここは機械では決められ
    ないので、件数とあり処だけ出して読む側が見に行けるようにする（黙って倒したままにすると、
    見ていないことが報告のどこにも残らない）。"""
    posts = [p for p in posts_of_pr(pr) if not ghtext.is_bot(p.author)]
    body = {c.id for c in pr.comments.nodes}
    return [
        p
        for i, p in enumerate(posts)
        if p.id in body
        and not same_login(people.login(p.author), who)
        and ghtext.mentioned(p.body, who)
        and any(same_login(people.login(q.author), who) for q in posts[i + 1 :])
    ]


def same_login(a: Optional[str], b: Optional[str]) -> bool:
    """GitHub の login は大文字小文字を区別しない（@Bob は bob を呼んでいる）"""
    return bool(a and b and a.casefold() == b.casefold())


def excerpt(body: str, who: str, width: int = 60) -> str:
    text = ghtext.readable(body)
    m = re.search(re.escape("@" + who), text, re.I)
    return cut(text[m.start() if m else 0 :], width)


def unanswered(posts: Sequence[Post], known: Iterable[Optional[str]] = ()) -> dict[str, Mention]:
    """{呼ばれた login: 材料}。その後に本人のコメントがあれば外す。材料は最初の未返信のメンションのもの。

    login は大文字小文字を区別せず突き合わせる。キーは、この PR の発言者か known（呼ぶ側が知っている login）に
    いればその正しい綴りで、いなければ本文に打たれたまま。"""
    canon = {x.casefold(): x for x in [*known, *(people.login(p.author) for p in posts)] if x}
    out: dict[str, Mention] = {}
    for n, p in enumerate(posts):
        if ghtext.is_bot(p.author):
            continue
        by = people.login(p.author)
        later = {who.casefold() for who in (people.login(q.author) for q in posts[n + 1:]) if who}
        prev = latest_human_post(posts[:n])
        # 知らない login は最初に打たれた綴りに寄せる（@Dave と後の @dave を 2 人にしない）
        for who in sorted({canon.setdefault(m.casefold(), m) for m in ghtext.mentions(p.body)}):
            if same_login(who, by) or who.casefold() in later or who in out:
                continue
            out[who] = Mention(post_id=p.id, since=p.at, by=by, excerpt=excerpt(p.body, who), text=ghtext.readable(p.body),
                               reply_to_own=_said_by(prev, who))
    return out


def _said_by(post: Optional[Post], who: str) -> bool:
    return post is not None and same_login(people.login(post.author), who)


def pr_unanswered(pr: OpenPr, known: Iterable[Optional[str]] = ()) -> dict[str, Mention]:
    """PR のメンション（unanswered）。draft へ戻した PR では、戻した後にも返していないメンションがある人は、その最初のものを
    材料にする——戻す前のメンションが残ったまま戻した後に新しく頼まれると、最初の 1 件だけでは before_draft が真になり、
    後の頼みの本文も読む側に届かない"""
    posts = posts_of_pr(pr)
    # 戻した後の発言だけで呼ぶ回も、PR 全体の発言者の綴りで突き合わせる（@Bob と bob を 2 人にしない）
    known = [*known, *(people.login(p.author) for p in posts)]
    out = unanswered(posts, known)
    back = back_to_draft_at(pr)
    if back is None:
        return out
    for who, info in unanswered([q for q in posts if q.at > back], known).items():
        out = {k: v for k, v in out.items() if not same_login(k, who)}
        # 直前の発言は戻す前のものも含めて見る（戻した後の最初のメンションで「直前はあなたの発言」を落とさない）
        prev = latest_human_post([q for q in posts if q.at < info.since])
        out[who] = dataclasses.replace(info, reply_to_own=_said_by(prev, who))
    return out


def participants(item: Item) -> list[Optional[str]]:
    """PR・issue の作者・assignee・レビューを頼まれた人。メンションの login の正しい綴りを引くのに使う"""
    asked = map(people.reviewer, item.requests.nodes) if isinstance(item, OpenPr) else ()
    return [people.login(item.author), *people.logins(item), *asked]


def open_prs_referencing(issue: OpenIssue, prs: Iterable[OpenPr] = ()) -> list[int]:
    """issue を相互参照している open PR と、ブランチ名か題名に issue 番号を含む open PR。
    後者は本文で参照していない PR（例: feature/1127-… から作った PR）を拾うため。"""
    refs = {e.source.number for e in issue.events if e.source and e.source.is_pr and e.source.state == "OPEN"}
    token = re.compile(rf"(?<!\d){issue.number}(?!\d)")
    refs |= {p.number for p in prs if token.search(p.head_ref + " " + p.title)}
    return sorted(refs)


def assigned_at(item: Item, who: Optional[str]) -> Optional[str]:
    """who が担当になった最後の日時。履歴になければ None"""
    return latest(e.at for e in item.events if e.kind == "AssignedEvent" and people.login(e.target) == who)


TIMELINE_LAST = 100  # whose_turn_open の PR_QUERY の timelineItems(last: …) と同じ数


def timeline_cut(item: Item) -> bool:
    """履歴（timelineItems の last: 100）の古い方が切れている恐れがあるか。100 件ちょうど取れたら切れているとみなす"""
    return len(item.events) >= TIMELINE_LAST


def post_conns(pr: OpenPr) -> list[tuple[ghnode.Conn[Any], str]]:
    """発言を運ぶ接続（posts_of_pr が読むもの）と、上限の行に出す名前"""
    return [
        (pr.reviews, "レビュー"),
        (pr.comments, "コメント"),
        (pr.threads, "スレッド"),
        *((t.comments, "スレッド内コメント") for t in pr.threads.nodes),
    ]


# timelineItems は上限検査に入れない。totalCount が itemTypes で絞る前の総数を返すため
# （実測: #1471 は履歴 5 件のうち対象 1 件）、比べても常に「足りない」になる。代わりに last: 100 で取る
def limits_of_pr(pr: OpenPr) -> list[str]:
    conns: list[tuple[ghnode.Conn[Any], str]] = [
        (pr.assignees, "assignee"),
        (pr.requests, "レビュー依頼"),
        # 切れていると指摘対応を集約値どおり残す（turn.owes_change_requests）
        (pr.opinions, "人ごとの意見"),
        *post_conns(pr),
    ]
    if pr.checks:
        conns.append((pr.checks, "チェック"))
    return _cut_lines(conns, pr.number)


def limits_of_issue(issue: OpenIssue) -> list[str]:
    return _cut_lines([(issue.assignees, "担当"), (issue.comments, "コメント")], issue.number)


def _cut_lines(conns: Iterable[tuple[ghnode.Conn[Any], str]], number: int) -> list[str]:
    """取得の上限に当たった一覧の行"""
    return [line for line in (ghpage.truncated(c, what, f"#{number}") for c, what in conns) if line]


def width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def cut(s: str, w: int) -> str:
    used = 0
    for i, c in enumerate(s):
        used += width(c)
        if used > w:
            return s[:i] + "…"
    return s
