"""catchup の試験の本体（tests/catchup-case.py）の部品: 試す catchup.py の読み込みと、GitHub の答えの形の材料を作る関数、
ケースの表 CASES と、ケースを表に載せる case・結果の 1 行を作る verdict。
材料（comment・thread・checks など）は GitHub の答えの JSON の形（下の TypedDict と gh_answers）で書き、pr・issue が本物の読み
（catchup_node）を通して型にする。"""
from __future__ import annotations

import dataclasses
import pathlib
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Optional, TypedDict, TypeVar

from gh_answers import Actor, Check, Comment, Conn, conn, Event, Name, Oid, Opinion, Review, ReviewRequest, Rollup, Thread, user

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "attention" / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "lib")]
import catchup_events  # noqa: E402
import catchup_html  # noqa: E402
import catchup_item  # noqa: E402
import catchup_judge  # noqa: E402
import catchup_node  # noqa: E402
import catchup_pagetypes  # noqa: E402
import catchup_since  # noqa: E402
import catchup_text  # noqa: E402

if TYPE_CHECKING:
    from typing_extensions import Unpack

ME = "me"
T1, T2, T3, T4 = (f"2026-09-01T0{n}:00:00Z" for n in (1, 2, 3, 4))


# ---- catchup_node が読む答えの形 ----
class ChangedFile(TypedDict):
    path: str
    changeType: str
    additions: int
    deletions: int


class ClosingIssue(TypedDict):
    number: int
    title: str
    state: str
    body: str


class BranchPr(TypedDict):
    number: int
    title: str
    state: str
    reviewDecision: Optional[str]
    isCrossRepository: bool
    author: Optional[Actor]


class BaseRef(Name):
    associatedPullRequests: Conn[BranchPr]


class DefaultBranch(TypedDict):
    defaultBranchRef: Optional[Name]


class HeadRepository(TypedDict):
    nameWithOwner: str


class Suggestion(TypedDict):
    isAuthor: bool
    isCommenter: bool
    reviewer: Actor


class Count(TypedDict):
    totalCount: int


class GitPerson(TypedDict, total=False):
    user: Optional[Actor]
    name: str
    email: str


class CommitFields(Oid):
    committedDate: str
    messageHeadline: str
    additions: int
    deletions: int
    parents: Count
    author: GitPerson
    committer: Optional[GitPerson]


class Commit(TypedDict):
    commit: CommitFields


class HeadFields(Oid):
    statusCheckRollup: Optional[Rollup]


class HeadCommit(TypedDict):
    commit: HeadFields


class Head(TypedDict):
    nodes: Sequence[HeadCommit]


_Kind = TypedDict("_Kind", {"__typename": str}, total=False)


class ItemAnswer(_Kind, total=False):
    """PR と issue の答えの、両方に在る鍵"""

    number: int
    title: str
    url: str
    state: str
    createdAt: str
    body: str
    author: Optional[Actor]
    assignees: Conn[Optional[Actor]]
    comments: Conn[Comment]
    timelineItems: Conn[Event]


class IssueAnswer(ItemAnswer, total=False):
    labels: Conn[Name]


class PrAnswer(ItemAnswer, total=False):
    isDraft: bool
    additions: int
    deletions: int
    changedFiles: int
    mergeable: str
    reviewDecision: Optional[str]
    baseRepository: Optional[DefaultBranch]
    headRefName: str
    headRepository: Optional[HeadRepository]
    maintainerCanModify: bool
    baseRefOid: str
    headRefOid: str
    files: Conn[ChangedFile]
    baseRefName: str
    baseRef: Optional[BaseRef]
    suggestedReviewers: Sequence[Suggestion]
    reviewRequests: Conn[ReviewRequest]
    closingIssuesReferences: Conn[ClosingIssue]
    reviews: Conn[Review]
    latestReviews: Conn[Review]
    latestOpinionatedReviews: Conn[Opinion]
    reviewThreads: Conn[Thread]
    allCommits: Conn[Commit]
    head: Head
    requestEvents: Conn[Event]


Case = Callable[[], str]
CaseT = TypeVar("CaseT", bound=Case)
GetGit = Callable[[str, str], Optional[list[tuple[str, str]]]]  # collect_since が git と gh から変わったファイルを読む口
GetGh = Callable[[str], Optional[str]]


# ---- 材料 ----
def comment(t: str, login: str, body: str) -> Comment:
    return {"createdAt": t, "body": body, "author": user(login)}


def pr(kinds_unknown: bool = False, **over: Unpack[PrAnswer]) -> catchup_node.PullRequest:
    """読み終えた PR。kinds_unknown は assignee の種別が取れない GitHub の印"""
    node = catchup_node.read_item(raw_pr(**over))
    assert isinstance(node, catchup_node.PullRequest)
    return dataclasses.replace(node, kinds_unknown=kinds_unknown)


def raw_pr(**over: Unpack[PrAnswer]) -> PrAnswer:
    """PR 1 件の GitHub の答え"""
    node: PrAnswer = {
        "__typename": "PullRequest",
        "number": 1, "title": "テスト用の PR", "url": "https://example.invalid/pull/1",
        "state": "OPEN", "isDraft": False, "createdAt": "2026-09-01T00:00:00Z",
        "body": "", "additions": 10, "deletions": 2, "changedFiles": 3,
        "mergeable": "MERGEABLE", "reviewDecision": "REVIEW_REQUIRED",
        "author": user("other"),
        "baseRepository": {"defaultBranchRef": {"name": "main"}},
        "headRefName": "topic", "headRepository": {"nameWithOwner": "o/r"}, "maintainerCanModify": False,
        "baseRefOid": "0" * 40, "headRefOid": "f" * 40, "files": conn([]),
        "baseRefName": "main", "baseRef": None,
        "suggestedReviewers": [],
        "assignees": conn([]),
        "reviewRequests": conn([]),
        "closingIssuesReferences": conn([]),
        "comments": conn([]),
        "reviews": conn([]),
        "latestReviews": conn([]),
        "latestOpinionatedReviews": conn([]),
        "reviewThreads": conn([]),
        "allCommits": conn([]),
        "head": {"nodes": []},
        "requestEvents": conn([]),
        "timelineItems": conn([]),
    }
    node.update(over)
    return node


def issue(kinds_unknown: bool = False, **over: Unpack[IssueAnswer]) -> catchup_node.Issue:
    """読み終えた issue"""
    node: IssueAnswer = {
        "__typename": "Issue",
        "number": 2, "title": "テスト用の issue", "url": "https://example.invalid/issues/2",
        "state": "OPEN", "createdAt": "2026-09-01T00:00:00Z", "body": "",
        "author": user("other"),
        "assignees": conn([]),
        "labels": conn([]),
        "comments": conn([]),
        "timelineItems": conn([]),
    }
    node.update(over)
    item = catchup_node.read_item(node)
    assert isinstance(item, catchup_node.Issue)
    return dataclasses.replace(item, kinds_unknown=kinds_unknown)


def checks(*contexts: Check, total: Optional[int] = None) -> Head:
    return {"nodes": [{"commit": {"oid": "f" * 40, "statusCheckRollup": {
        "contexts": conn(list(contexts), total=total)}}}]}


def check_run(name: str, conclusion: Optional[str], status: str = "COMPLETED", url: str = "") -> Check:
    return {"__typename": "CheckRun", "name": name,
            "conclusion": conclusion, "status": status, "detailsUrl": url}


def thread(path: str, resolved: bool, *comments: Comment) -> Thread:
    return {"isResolved": resolved, "path": path, "line": 10,
            "comments": conn(list(comments))}


def review_requested(t: str, actor: str, to: str) -> Event:
    return {"__typename": "ReviewRequestedEvent", "createdAt": t,
            "actor": {"login": actor},
            "requestedReviewer": {"__typename": "User", "login": to}}


class _PageInfo(TypedDict):
    hasPreviousPage: bool


class _Window(Conn[Event], total=False):
    """前のページの有る無しまで答える、出来事の窓"""

    pageInfo: _PageInfo


def event_window(nodes: Sequence[Event], more: Optional[bool]) -> Conn[Event]:
    """レビュー依頼の出来事の窓（requestEvents）。more は前のページが有るか。None なら pageInfo を持たない（件数だけで切れたと見る）"""
    if more is None:
        return conn(nodes)
    window: _Window = {"totalCount": len(nodes), "nodes": nodes, "pageInfo": {"hasPreviousPage": more}}
    return window


# QUERY の requestedReviewer は User の login と Team の combinedSlug しか取らない（people.REVIEWER）ので、Bot 宛は login を持たない
BOT_REVIEWER: Actor = {"__typename": "Bot"}


def review(t: str, login: str, state: str = "COMMENTED", bot: bool = False) -> Review:
    return {"submittedAt": None if state == "PENDING" else t, "state": state, "body": "見ました",
            "author": {"__typename": "Bot" if bot else "User", "login": login}, "commit": {"oid": "abc1234"}}


def opinion(login: str, state: str) -> Opinion:
    """人ごとの最新の意見（latestOpinionatedReviews）の 1 件"""
    return {"state": state, "author": user(login)}


def cross_ref(t: str, number: int, title: str) -> Event:
    return {"__typename": "CrossReferencedEvent", "createdAt": t,
            "source": {"__typename": "PullRequest", "number": number,
                       "title": title, "state": "OPEN", "url": ""}}


def commit(t: str, oid: str, msg: str, login: Optional[str] = None, name: str = "", email: str = "", parents: int = 1,
           committer: Optional[str] = None) -> Commit:
    # GitHub に結び付いていないメールで commit すると user が null になり、名前とメールだけ残る。
    # parents が 2 以上なら取り込み（merge）
    return {"commit": {"oid": oid, "committedDate": t, "messageHeadline": msg,
                       "additions": 1, "deletions": 0, "parents": {"totalCount": parents},
                       "author": {"user": {"login": login} if login else None,
                                  "name": name, "email": email},
                       "committer": {"user": {"login": committer}} if committer else None}}


def report_of(node: catchup_node.Node, my_email: catchup_node.Email = catchup_node.Email("")) -> catchup_text.Report:
    """固定の材料から組んだ、1 件の報告の材料。main() が取る材料（stacked・since など）と呼び方は、dataclasses.replace で足す。"""
    ev, refs, unlinked = catchup_events.collect_events(node, ME, my_email)
    return catchup_text.Report(node, ME, ev, refs, unlinked, catchup_events.find_anchor(ev, ME), caps=catchup_text.collect_caps(node))


def render(node: catchup_node.Node, full: bool = False, my_email: catchup_node.Email = catchup_node.Email(""), tails: bool = False,
           stacked: Sequence[catchup_node.StackedPr] = (), since: Optional[catchup_since.Since] = None) -> str:
    """tails=True なら main() と同じ経路（焦点なし）で末尾の材料の有無を決めて渡す。既定の False は
    材料を 1 つも付けない呼び方で、焦点で外したときの文言を見る。stacked / since は main() が取る材料を
    そのまま渡す口。"""
    picked = catchup_item.pick_tails(isinstance(node, catchup_node.PullRequest), set(), bool(catchup_judge.unresolved_threads(node, ME)),
                                bool(catchup_judge.check_state(node)[0])) if tails else catchup_text.Tails()
    return catchup_text.render(dataclasses.replace(report_of(node, my_email), full=full, stacked=stacked, since=since, tails=picked))


def base_pr(number: int, cross: bool, author: str = "hanako", state: str = "OPEN",
            decision: Optional[str] = "REVIEW_REQUIRED") -> BranchPr:
    return {"number": number, "title": "下の PR", "state": state, "reviewDecision": decision,
            "isCrossRepository": cross, "author": user(author)}


def assoc(*prs: BranchPr, total: Optional[int] = None) -> BaseRef:
    """baseRef.associatedPullRequests。GraphQL は古い順で、新しい 5 件を取る（last:5）。"""
    return {"name": "feat/x", "associatedPullRequests": conn(list(prs), total=total)}


def since_mine(node: catchup_node.PullRequest, get_git: GetGit = lambda base, head: None,
               get_gh: GetGh = lambda sha: None) -> Optional[catchup_since.Since]:
    """私の痕跡（find_anchor の mine）を基準に collect_since を回す。経路は差し替え可能。基準を置けなければ None。"""
    ev, _, _ = catchup_events.collect_events(node, ME)
    anchor = catchup_events.find_anchor(ev, ME)
    assert anchor and anchor.kind == "mine", anchor
    return catchup_since.collect_since(node, anchor.moment, get_git, get_gh)


def anchored(node: catchup_node.PullRequest, get_git: GetGit = lambda base, head: None,
             get_gh: GetGh = lambda sha: None) -> catchup_since.Since:
    """基準を置ける PR の since_mine。"""
    since = since_mine(node, get_git, get_gh)
    assert since, "基準を置けない"
    return since


def blank_page() -> catchup_pagetypes.Page:
    """中身の無いページの入力データ。描く関数の配線だけを見る試験が、組む関数の代わりに返す。"""
    return {
        "schema": catchup_html.SCHEMA, "kind": "commit", "page": "", "repo": "", "generated": "",
        "head": {"kind": "commit", "ref": "", "title": "", "url": "", "state": "", "draft": False, "author": "", "role": "",
                 "turn": {"kind": "none", "label": "", "reasons": [], "detail": ""},
                 "files": None, "additions": None, "deletions": None, "notes": []},
        "anchor": "", "anchor_label": "", "mine": None, "events": [], "status": [],
        "links": {"closes": [], "stacked": [], "refs": []}, "unseen": [], "threads": [], "ci": [], "views": [],
        "scale": "", "local": "",
    }


CASES: dict[str, Case] = {}


def verdict(tag: str, want: Mapping[str, object], detail: str) -> str:
    """want の値がどれも真なら「<tag>_OK」、偽が在れば「<tag>_NG <偽の名前,…>」の行に detail を続ける。"""
    bad = [k for k, v in want.items() if not v]
    return tag + "_OK" if not bad else tag + "_NG " + ",".join(bad) + "\n" + detail


def case(name: str) -> Callable[[CaseT], CaseT]:
    def deco(fn: CaseT) -> CaseT:
        CASES[name] = fn
        return fn
    return deco
