"""gh が返す JSON の形（gh の --json の並びと、GraphQL・REST の答え）。ghx.py だけが読み、口の形（porttypes の PrInfo・BranchPr など）に
組み直す。口の外は、この形を知らない。フィールドの名前は、ghx.py が gh に渡す --json の並びと ACTIVITY_QUERY にそろえる。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from porttypes import IssueState, PrState

_Item = typing.TypeVar("_Item")


class RawPr(typing.TypedDict):
    """gh pr view（number,title,headRefName,url,state,isCrossRepository）"""

    number: int
    title: str
    headRefName: str
    url: str
    state: PrState
    isCrossRepository: bool


class RawTip(typing.TypedDict):
    """gh pr view（headRefOid,baseRefName）"""

    headRefOid: str
    baseRefName: str


class RawBranchPr(RawTip):
    """gh pr list --head（number,state,headRefOid,isCrossRepository,baseRefName,url）"""

    number: int
    state: PrState
    isCrossRepository: bool
    url: str


class RawNumber(typing.TypedDict):
    """gh pr list --base（number）"""

    number: int


class RawRef(typing.TypedDict):
    ref: str


class RawCommitPr(typing.TypedDict):
    """GET /repos/{owner}/{repo}/commits/{sha}/pulls の 1 件"""

    number: int
    merged_at: str | None
    base: RawRef


class RawOwner(typing.TypedDict):
    login: str


class RawRepository(typing.TypedDict):
    name: str
    owner: RawOwner


class RawClosingPr(typing.TypedDict):
    number: int
    repository: RawRepository


class RawIssue(typing.TypedDict):
    """gh issue view（number,title,url,state,closedByPullRequestsReferences）"""

    number: int
    title: str
    url: str
    state: IssueState
    closedByPullRequestsReferences: list[RawClosingPr]


class RawRun(typing.TypedDict, total=False):
    """gh run list・gh run view（databaseId,status,conclusion,url,createdAt）"""

    databaseId: typing.Required[int]
    status: str
    conclusion: str
    url: str
    createdAt: str


class RawStep(typing.TypedDict, total=False):
    name: typing.Required[str]
    conclusion: str


class RawJob(typing.TypedDict, total=False):
    """gh run view --json jobs の 1 件"""

    name: typing.Required[str]
    conclusion: str
    steps: list[RawStep]


class Nodes(typing.TypedDict, typing.Generic[_Item]):
    """GraphQL の並び"""

    nodes: list[_Item]


class Actor(typing.TypedDict, total=False):
    """GraphQL の Actor。消えたアカウントは null"""

    __typename: str
    login: str


class RawReviewRequest(typing.TypedDict):
    requestedReviewer: Actor | None


class RawReview(typing.TypedDict):
    author: Actor | None
    submittedAt: str | None


class RawComment(typing.TypedDict):
    author: Actor | None
    createdAt: str


class RawCommitAuthor(typing.TypedDict):
    user: Actor | None


class RawCommit(typing.TypedDict):
    committedDate: str
    authors: Nodes[RawCommitAuthor]


class RawPrCommit(typing.TypedDict):
    commit: RawCommit


class RawActivity(typing.TypedDict):
    """ACTIVITY_QUERY の pullRequest"""

    author: Actor | None
    headRefOid: str
    reviewRequests: Nodes[RawReviewRequest]
    reviews: Nodes[RawReview]
    comments: Nodes[RawComment]
    commits: Nodes[RawPrCommit]
