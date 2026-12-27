"""attention の試験の部品: GitHub の GraphQL の答えの形（TypedDict）と、どの試験も同じに作る材料。

形は、答えを読む側（attention/scripts/lib/ の ghnode・catchup_node・whose_turn_open）が引く鍵。試験は答えの JSON をこの形で組み、本物の読みに
通して型にするので、材料の鍵の打ち間違いと値の取り違えは型の検査（attention/mypy.ini）が、読みの間違いは試験が止める。
total=False のクラスの鍵は、問いによって取らない物。"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Generic, Optional, TYPE_CHECKING, TypedDict, TypeVar

if TYPE_CHECKING:
    from typing_extensions import ReadOnly

T = TypeVar("T")

Actor = TypedDict("Actor", {"__typename": str, "login": str, "combinedSlug": str}, total=False)


class Conn(TypedDict, Generic[T]):
    """一覧（connection）。nodes を書き換えないと約束するので、人だけの一覧を、退会済み（None）も入る一覧の所に渡せる"""

    totalCount: int
    nodes: ReadOnly[Sequence[T]]


class Oid(TypedDict):
    oid: str


class Name(TypedDict):
    name: str


class _Comment(TypedDict):
    createdAt: str
    body: str
    author: Optional[Actor]


class Comment(_Comment, total=False):
    id: str
    state: str
    url: str
    originalCommit: Optional[Oid]


class Opinion(TypedDict):
    state: str
    author: Optional[Actor]


class _Review(Opinion):
    submittedAt: Optional[str]
    body: str


class Review(_Review, total=False):
    id: str
    createdAt: str
    commit: Oid


class _Thread(TypedDict):
    isResolved: bool
    path: str
    line: Optional[int]
    comments: Conn[Comment]


class Thread(_Thread, total=False):
    isOutdated: bool
    diffSide: str


class ReviewRequest(TypedDict):
    requestedReviewer: Optional[Actor]


Source = TypedDict("Source", {"__typename": str, "number": int, "title": str, "state": str, "url": str}, total=False)
Event = TypedDict("Event", {"__typename": str, "createdAt": str, "actor": Optional[Actor], "requestedReviewer": Optional[Actor],
                            "assignee": Optional[Actor], "source": Source}, total=False)
# CheckRun（name・conclusion）か StatusContext（context・state）
Check = TypedDict("Check", {"__typename": str, "name": str, "conclusion": Optional[str], "status": str, "completedAt": Optional[str],
                            "detailsUrl": str, "context": str, "state": str, "createdAt": str, "targetUrl": str}, total=False)


class Rollup(TypedDict):
    contexts: Conn[Check]


def user(login: str) -> Actor:
    return {"__typename": "User", "login": login}


def bot(login: str = "copilot-pull-request-reviewer") -> Actor:
    return {"__typename": "Bot", "login": login}


def mannequin(login: str) -> Actor:
    """他のサービスから移した履歴の、実在しない名義"""
    return {"__typename": "Mannequin", "login": login}


def team(slug: str = "org/team") -> Actor:
    return {"__typename": "Team", "combinedSlug": slug}


def conn(nodes: Sequence[T], total: Optional[int] = None) -> Conn[T]:
    """取れた nodes と、GitHub に在る数 total（省けば取れた数）"""
    return {"totalCount": len(nodes) if total is None else total, "nodes": nodes}


def requests(*reviewers: Optional[Actor]) -> Conn[ReviewRequest]:
    """レビューの依頼の一覧"""
    return conn([{"requestedReviewer": reviewer} for reviewer in reviewers])
