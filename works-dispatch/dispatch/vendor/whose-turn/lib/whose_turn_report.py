"""/whose-turn の報告の JSON の形。全件の報告（json_report）と、番号で指した PR の役割（roles_report）。

並べる中身は whose_turn_scan の Scan が決め、行に添える事実は whose_turn_facts が組む。ここはキーと並べ方だけを持つ。
"""

# shared-copy: attention/scripts/lib/whose_turn_report.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_report.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_report.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_report.py。

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Any

import ghtext
import people
import whose_turn_facts
import whose_turn_posts
import whose_turn_signals
from whose_turn_open import OpenIssue, OpenPr
from whose_turn_scan import Scan, Wait
from whose_turn_tiers import Tier
from ghnode import Repo

Json = dict[str, Any]          # 報告の JSON のオブジェクト 1 つ


# tier() が返す段。0〜2 は今日動かせる（自分の番）、3 は相手が動くまで進まない（相手の番）。
# 報告は 2 つ（mine・theirs）に分けて出し、段そのものは並びのキーとしてだけ使う——動かせる中での優先順は
# 「その人しか動かせない」→「動ける人はほかにもいる」→「まだ誰にも渡していない」の順
MINE: tuple[Tier, ...] = (0, 1, 2)


def json_report(s: Scan) -> Json:
    """全件の報告。キーの意味は各行の注記。読む側（/whose-turn の AI と works-dispatch の dispatch）はキーで読む。"""
    data: Json = {
        "schema": 1,
        "repo": s.view.repo.slug,
        "login": s.view.me,
        "generated_at": s.view.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        # 「自分の番」の PR（読む側: works-dispatch の dispatch）。集合と並びは mine と同じ
        "prs": _mine_items(s),
        # 走査の上限に当たった open な PR の番号（prs にないものも含む）。自分の番かの判定が取りこぼしで外れうる。
        # 判定に効かないリアクションの上限は入れない
        "limited": sorted(s.limited),
        "scope": {"open_prs": len(s.prs), "open_issues": len(s.issues), "unassigned_issues": s.unassigned,
                  # Bot だけが担当の open な issue の数。種別の取れない GitHub では null
                  "bot_only_issues": s.bot_only},
        # 「自分の番」と「相手の番」の PR。並びは段の順・古い順
        "mine": [_pr_item(s, since, n, mine=True) for t, since, n in s.pr_rows() if t in MINE],
        "theirs": [_pr_item(s, since, n, mine=False) for t, since, n in s.pr_rows() if t not in MINE],
        # 返していないメンション（古い順）。--materials なら text に投稿の全文（1500 字まで）
        "waits": [_wait_item(s, w) for w in s.waits],
        # 担当 issue
        "assigned_issues": [_issue_item(s, i) for i in s.assigned_sorted()],
        "limits": s.limits,
        # 見ていないもの。死角の確認（スキルの手順 5）が引く数は blind_spots に、全文は not_seen に
        "blind_spots": {
            "team_review_requests": s.teams,
            "unverified_replies": [{"number": n, "count": s.unverified[n]} for n in sorted(s.unverified)],
        },
        "not_seen": s.not_seen,
    }
    if s.view.materials:
        # 返すターンがあるスレッドの、相手の最後の発言の全文（1500 字まで）
        data["threads"] = _thread_items(s)
    return data


def roles_report(repo: Repo, me: str, prs: Iterable[OpenPr]) -> Json:
    """--role の報告。番号で指した PR ごとの、me の役割。決め方は全件の報告の role と同じ（whose_turn_facts.role_key）"""
    return {"schema": 1, "repo": repo.slug, "login": me,
            "roles": [{"number": p.number, "role": whose_turn_facts.role_key(p, me)} for p in prs]}


def _mine_items(s: Scan) -> list[Json]:
    """全件の報告の prs。"""
    me = s.view.me
    mine = [(s.by_number[n], since) for t, since, n in s.pr_rows() if t in MINE]
    return [
        {
            "number": p.number,
            "url": p.url,
            "title": p.title,
            "head": p.head_ref,
            "role": whose_turn_facts.role_key(p, me),
            "days": s.days(since),
            # 返すターンが自分にある、人の未解決スレッドの数（Bot だけのスレッドは数えない）。dispatch が、部署の PR を
            # 部署に回すかと、前に送った後に相手が動いていない PR を開き直すかを、この数で決める
            "owed_threads": whose_turn_signals.owed_count(p, me),
        }
        for p, since in mine
    ]


def _issue_item(s: Scan, i: OpenIssue) -> Json:
    assigned = whose_turn_posts.assigned_at(i, s.view.me)
    return {
        "number": i.number,
        "url": i.url,
        "title": i.title,
        "assigned_days": s.days(assigned) if assigned else None,
        "updated_at": i.updated_at,
        "referenced_by_open_prs": whose_turn_posts.open_prs_referencing(i, s.prs),
    }


def _thread_items(s: Scan) -> list[Json]:
    """--materials の threads。返すターンがあるスレッドごとに、相手の最後の発言。"""
    return [
        {
            "number": n,
            "url": s.by_number[n].url,
            "path": t.path,
            "line": t.line,
            "outdated": t.outdated,
            "author": people.login(last.author),
            "at": last.at,
            "text": whose_turn_posts.cut(ghtext.readable(last.body), 1500),
        }
        for n, t, last in s.owed_threads()
    ]


def _pr_item(s: Scan, since: str, n: int, mine: bool) -> Json:
    p, me = s.by_number[n], s.view.me
    author = people.login(p.author)
    item: Json = {
        "number": n,
        "url": p.url,
        "title": p.title,
        "head": p.head_ref,
        "author": author,
        "role": whose_turn_facts.role_key(p, me),
        "days": s.days(since),
        # 行に添える事実（人向けの文。読む側が写すもので、語で分岐しない）
        "facts": whose_turn_facts.pr_facts(p, me, s.targets, s.view.repo, intro=mine),
    }
    if mine and author != me:
        item["intro"] = whose_turn_facts.intro_line(p.body) or None
        item["size"] = dataclasses.asdict(p.size) if p.size else None
    return item


def _wait_item(s: Scan, w: Wait) -> Json:
    who, info, item = w
    pr = item if isinstance(item, OpenPr) else None
    out: Json = {
        "kind": "pr" if pr else "issue",
        "number": item.number,
        "url": item.url,
        "title": item.title,
        "since": info.since,
        "days": s.days(info.since),
        "by": info.by,
        "excerpt": info.excerpt,
        "reply_to_own": info.reply_to_own,
        "reacted": info.reacted,
        "referenced_by_open_prs": _referencing(s, item),
        # PR のメンションの役割（mine・theirs の role と同じ決め方）。issue には PR の役割がないので null
        "role": whose_turn_facts.role_key(pr, who) if pr else None,
        # draft の PR で、最後に draft へ戻した時以前のメンションか。戻す前のレビューの頼みは、作者が直している間は
        # 返さなくてよい（中身がレビューの頼みかは読む側が決める）。issue は false
        "before_draft": pr is not None and whose_turn_posts.before_draft(pr, info.since),
    }
    if s.view.materials:
        out["text"] = whose_turn_posts.cut(info.text, 1500)
    return out


def _referencing(s: Scan, item: whose_turn_posts.Item) -> list[int]:
    """メンションの在る issue を参照している open な PR。PR のメンションには出さない"""
    return whose_turn_posts.open_prs_referencing(item, s.prs) if isinstance(item, OpenIssue) else []
