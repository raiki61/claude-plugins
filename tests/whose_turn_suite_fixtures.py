"""whose-turn の試験（tests/whose-turn-suite.py）の部品: GitHub の答えの形の材料を作る関数と、固定の材料で報告を出す report。
材料（comment・thread・checks など）は GitHub の答えの JSON の形で書き、pr・issue が本物の読み（whose_turn_open）を通して型にする。
期待値は UTC の文字列で書いてあるので、読み込むときに whose-turn の時刻の表示を UTC に固定する。"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import io
import json
import pathlib
import sys
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Any, cast, Optional, TYPE_CHECKING, TypedDict, TypeVar, Union

import gh_answers
from gh_answers import Actor, Check, Comment, Conn, Event, Opinion, requests, Review, ReviewRequest, Rollup, Thread, user
from typed_fakes import swap

ROOT = pathlib.Path(__file__).resolve().parent.parent
# 部品どうしは `import whose_turn_open` の形で読み合うので、試験も lib/ を sys.path に足して同じ形で読む
sys.path.insert(0, str(ROOT / "attention" / "scripts" / "lib"))
import ghcli  # noqa: E402
import ghnode  # noqa: E402
import ghpage  # noqa: E402
import whose_turn_cli  # noqa: E402
import whose_turn_open  # noqa: E402
import whose_turn_posts  # noqa: E402
import whose_turn_tiers  # noqa: E402

if TYPE_CHECKING:
    from typing_extensions import Unpack

# 期待値は UTC の文字列で書いてある。走らせる機械のタイムゾーンに依らないよう固定する
whose_turn_posts.LOCAL_TZ = dt.timezone.utc

T = TypeVar("T")
T0, T1, T2, T3 = (f"2026-08-0{n}T00:00:00Z" for n in (1, 2, 3, 4))


class HeadFields(TypedDict):
    committedDate: str
    statusCheckRollup: Optional[Rollup]


class HeadCommit(TypedDict):
    commit: HeadFields


class Head(TypedDict):
    """head の commit 1 つ（commits(last: 1)）"""

    nodes: Sequence[HeadCommit]


class PrAnswer(TypedDict, total=False):
    """open な PR 1 件の答え（whose_turn_open.PR_QUERY が取る鍵）"""

    number: int
    title: str
    url: str
    headRefName: str
    isDraft: bool
    reviewDecision: Optional[str]
    mergeStateStatus: str
    createdAt: str
    updatedAt: str
    body: str
    additions: int
    deletions: int
    changedFiles: int
    author: Optional[Actor]
    assignees: Conn[Optional[Actor]]
    reviewRequests: Conn[ReviewRequest]
    reviews: Conn[Review]
    latestOpinionatedReviews: Conn[Opinion]
    comments: Conn[Comment]
    reviewThreads: Conn[Thread]
    timelineItems: Conn[Event]
    commits: Head


def conn(*nodes: T, total: Optional[int] = None) -> Conn[T]:
    """取れた nodes と、GitHub に在る数 total（省けば取れた数）"""
    return gh_answers.conn(nodes, total)


def review(actor: Optional[Actor], state: str, at: str, body: str = "") -> Review:
    # PENDING は未送信なので GraphQL が submittedAt を null で返す
    return {
        "id": f"R{at}{actor and actor.get('login')}",
        "state": state,
        "createdAt": at,
        "submittedAt": None if state == "PENDING" else at,
        "body": body,
        "author": actor,
    }


def comment(actor: Optional[Actor], at: str, body: str = "", state: str = "SUBMITTED") -> Comment:
    return {
        "id": f"C{at}{(actor or {}).get('login')}",
        "state": state,
        "createdAt": at,
        "body": body,
        "author": actor,
    }


def thread(*comments: Comment, resolved: bool = False, outdated: bool = False, path: str = "f.py", line: int = 1,
           total: Optional[int] = None) -> Thread:
    return {
        "isResolved": resolved,
        "isOutdated": outdated,
        "path": path,
        "line": line,
        "comments": conn(*comments, total=total),
    }


def requested(actor: Optional[Actor], at: str) -> Event:
    return {
        "__typename": "ReviewRequestedEvent",
        "createdAt": at,
        "requestedReviewer": actor,
    }


def assigned(login: str, at: str) -> Event:
    return {
        "__typename": "AssignedEvent",
        "createdAt": at,
        "assignee": {"login": login},
    }


def event(kind: str, at: str) -> Event:
    return {"__typename": kind, "createdAt": at}


def checks(*results: Union[Optional[str], tuple[str, str]]) -> Rollup:
    """conclusion 文字列、または ("state", 値) で StatusContext。名前は位置で振る——
    同じ名前は「同じ job の再実行」を意味するようになったので、別物には別の名前が要る。"""
    nodes: list[Check] = []
    for i, r in enumerate(results):
        if isinstance(r, tuple):
            nodes.append({"context": f"ctx{i}", "state": r[1], "createdAt": T2})
        else:
            nodes.append({"name": f"chk{i}", "conclusion": r, "completedAt": T2})
    return {"contexts": conn(*nodes)}


def runs(*specs: tuple[str, Optional[str], Optional[str]]) -> Rollup:
    """(名前, conclusion, completedAt) の CheckRun を並べる。同じ名前の再実行を作るため。"""
    nodes: list[Check] = [{"name": n, "conclusion": c, "completedAt": at} for n, c, at in specs]
    return {"contexts": conn(*nodes)}


def rollup(r: Optional[Rollup], at: str = T1) -> Head:
    return {"nodes": [{"commit": {"committedDate": at, "statusCheckRollup": r}}]}


def pr(pending: Optional[whose_turn_open.Pending] = None, kinds_unknown: bool = False,
       **kw: Unpack[PrAnswer]) -> whose_turn_open.OpenPr:
    """読み終えた PR。pending は drop_pending が畳んだ未送信のレビュー、kinds_unknown は assignee の種別が取れない GitHub の印"""
    return dataclasses.replace(whose_turn_open.read_pr(dict(raw_pr(**kw))), pending=pending, kinds_unknown=kinds_unknown)


def raw_pr(**kw: Unpack[PrAnswer]) -> PrAnswer:
    """PR 1 件の GitHub の答え"""
    p: PrAnswer = {
        "number": 1,
        "title": "t",
        "headRefName": "b",
        "isDraft": False,
        "reviewDecision": "REVIEW_REQUIRED",
        "mergeStateStatus": "CLEAN",
        "createdAt": T0,
        "updatedAt": T0,
        "author": user("alice"),
        "assignees": conn(),
        "reviewRequests": conn(),
        "reviews": conn(),
        "comments": conn(),
        "reviewThreads": conn(),
        "timelineItems": conn(),
        "commits": rollup(None),
    }
    p.update(kw)
    p.setdefault("url", f"https://example.invalid/pull/{p['number']}")
    p.setdefault("latestOpinionatedReviews", opinions_of(p["reviews"]))
    return p


def opinions_of(reviews: Conn[Review]) -> Conn[Opinion]:
    """GitHub が reviews から出す人ごとの最新の意見（latestOpinionatedReviews）。材料の reviews と食い違わせない"""
    latest: dict[Optional[str], Opinion] = {}
    for r in sorted(reviews["nodes"], key=lambda r: r["submittedAt"] or ""):
        if r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[(r["author"] or {}).get("login")] = {"state": r["state"], "author": r["author"]}
    return conn(*latest.values())


def tiers(p: whose_turn_open.OpenPr) -> dict[Optional[str], int]:
    return {w: t for w, (t, _) in whose_turn_tiers.pr_tiers(p).items()}


def full_history(*events: Event) -> Conn[Event]:
    """履歴の接続を last: 100 の窓いっぱいにする（古い方が切れている恐れがある形）。埋め草は判定が見ない種類"""
    pad: list[Event] = [{"__typename": "UnlabeledEvent", "createdAt": T0}] * (whose_turn_posts.TIMELINE_LAST - len(events))
    return conn(*events, *pad)


def issue(
    body: str = "",
    author: Optional[Actor] = user("alice"),
    comments: Iterable[tuple[Optional[Actor], str, str]] = (),
    assignees: Iterable[Union[str, Actor, None]] = (),
    timeline: Iterable[Event] = (),
    number: int = 1,
    created: str = T0,
    updated: str = T0,
) -> whose_turn_open.OpenIssue:
    return whose_turn_open.read_issue({
        "id": "I1",
        "number": number,
        "title": "t",
        "url": f"https://example.invalid/issues/{number}",
        "createdAt": created,
        "updatedAt": updated,
        "body": body,
        "author": author,
        # 字は User の login。Bot などは dict で渡す（ISSUE_QUERY は assignedActors で種別を取る）
        "assignees": conn(*(user(a) if isinstance(a, str) else a for a in assignees)),
        "comments": conn(*(comment(a, at, b) for a, at, b in comments)),
        "timelineItems": conn(*timeline),
    })


def report_with(argv: Sequence[str], prs: Sequence[whose_turn_open.OpenPr] = (), issues: Sequence[whose_turn_open.OpenIssue] = (),
                legacy: bool = False, reactions: Sequence[object] = ()) -> str:
    """固定の材料で main を回し、報告の全文を返す。GitHub には触らない。
    legacy は assignedActors の無い GitHub（フィールドが無いと返す）。reactions は呼びかけの投稿ごとのリアクションの答え"""

    def fetch_all(query: str, repo: ghnode.Repo, field: str, read: Callable[[ghnode.Raw], T],
                  optional: Collection[str] = ()) -> list[T]:
        if legacy and "assignedActors" in query:
            assert "assignedActors" in optional
            raise ghpage.MissingField()
        # 材料は、read（whose_turn_open の読み）を pr・issue で通し終えた物
        return cast("list[T]", list(prs if field == "pullRequests" else issues))

    def gh(*args: str, graphql_errors: bool = False) -> str:
        return json.dumps({"data": {"nodes": reactions}})

    buf = io.StringIO()
    with (
        swap(whose_turn_cli, ghpage.fetch_all)(fetch_all),
        swap(whose_turn_cli, ghcli.gh)(gh),
        contextlib.redirect_stdout(buf),
    ):
        whose_turn_cli.main("", argv)
    return buf.getvalue()


def report(*prs: whose_turn_open.OpenPr, issues: Sequence[whose_turn_open.OpenIssue] = (), who: str = "bob",
           args: Sequence[str] = (), legacy: bool = False, reactions: Sequence[object] = ()) -> dict[str, Any]:
    """who の報告。reactions を渡さなければ、呼びかけの投稿にリアクションは無い"""
    out: dict[str, Any] = json.loads(report_with([who, "--repo", "o/n", *args], prs, issues, legacy, reactions))
    return out
