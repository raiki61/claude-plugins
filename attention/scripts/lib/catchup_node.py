"""/catchup が GitHub から取る 1 件（PR か issue）の型と、答えを 1 度だけ直す読み（read_item）。

判定と報告（catchup_events から上）は、ここの型のフィールドだけを読む。PR か issue かは型で見分ける（isinstance）。問いと、gh を
呼ぶ所は catchup_fetch に在り、/whose-turn と同じ形の値の読みは ghnode に在る。
"""

from __future__ import annotations

import dataclasses
import json
from typing import NamedTuple, NewType, Optional, Union

import ghnode
from kit.localgit import Oid

Email = NewType("Email", str)  # commit の作者を引き当てるメール（小文字）


@dataclasses.dataclass(frozen=True)
class Commit:
    """PR の commit 1 つ。GitHub の login に結び付いていないメールの commit は、author が None で名前とメールだけが残る。"""

    oid: Oid
    at: str
    title: str
    additions: int
    deletions: int
    parents: int  # 2 つ以上なら取り込み（base の merge など）
    author: Optional[str]
    author_name: str
    author_email: str
    committer: Optional[str]


@dataclasses.dataclass(frozen=True)
class ChangedFile:
    """PR が変えたファイル 1 つ。change は GitHub の changeType（ADDED・MODIFIED・DELETED・RENAMED など）。"""

    path: str
    change: str
    additions: int
    deletions: int


@dataclasses.dataclass(frozen=True)
class ClosingIssue:
    """PR が閉じる issue。"""

    number: int
    title: str
    state: str
    body: str


@dataclasses.dataclass(frozen=True)
class BranchPr:
    """取り込み先のブランチを head に持つ PR。"""

    number: int
    state: str
    decision: Optional[str]
    from_fork: bool  # fork の同名のブランチの PR（取り込み先のブランチの PR ではない）
    author: Optional[ghnode.Actor]


@dataclasses.dataclass(frozen=True)
class Suggestion:
    """GitHub が提案する依頼先と、提案の根拠。"""

    reviewer: Optional[ghnode.Actor]
    commented: bool
    committed: bool


class Ends(NamedTuple):
    """PR の差分の両端の commit。"""

    base: Oid
    head: Oid


@dataclasses.dataclass(frozen=True)
class PullRequest(ghnode.PullRequest):
    """1 件の PR。"""

    size: ghnode.Size
    state: str
    ends: Ends
    base_ref: str
    default_branch: str                             # base のリポジトリの既定ブランチ。取れなければ ""
    base_prs: Optional[ghnode.Conn[BranchPr]]       # 取り込み先のブランチの PR。ブランチが消えていれば None
    head_oid: Optional[Oid]
    head_repo: Optional[ghnode.Repo]                # head の在るリポジトリ。消えた fork は None
    maintainer_can_modify: bool
    mergeable: str
    suggested: tuple[Suggestion, ...]
    files: ghnode.Conn[ChangedFile]
    closes: tuple[ClosingIssue, ...]
    latest_reviewers: tuple[Optional[ghnode.Actor], ...]  # 人ごとの最新のレビュー（latestReviews）の作者
    commits: ghnode.Conn[Commit]                    # 古い→新しい。取るのは新しい 100 本
    review_requests: tuple[ghnode.Event, ...]       # レビュー依頼の出来事だけの窓（requestEvents）
    more_requests: Optional[bool]                   # その窓より前が有るか（hasPreviousPage）。GitHub が言わなければ None


@dataclasses.dataclass(frozen=True)
class Issue(ghnode.Item):
    """1 件の issue。"""

    state: str
    labels: tuple[str, ...]


Node = Union[PullRequest, Issue]


@dataclasses.dataclass(frozen=True)
class StackedPr:
    """この PR のブランチを base にする open な PR（上に積む PR）。"""

    number: int
    title: str


# ---- 読み ------------------------------------------------------------------


def read_item(raw: ghnode.Raw) -> Node:
    """QUERY の issueOrPullRequest 1 件。"""
    return _pull(raw) if raw["__typename"] == "PullRequest" else _issue(raw)


def _issue(raw: ghnode.Raw) -> Issue:
    return Issue(**ghnode.item_fields(raw), state=raw["state"], labels=ghnode.conn(raw["labels"], lambda n: str(n["name"])).nodes)


def _pull(raw: ghnode.Raw) -> PullRequest:
    head = _head(raw["head"])
    asked = raw["requestEvents"]
    return PullRequest(
        **ghnode.pull_fields(raw, (head or {}).get("statusCheckRollup")),
        state=raw["state"], ends=_ends(raw), base_ref=raw["baseRefName"], default_branch=_default_branch(raw["baseRepository"]),
        base_prs=_base_prs(raw["baseRef"]), head_oid=Oid(head["oid"]) if head else None, head_repo=_repo(raw["headRepository"]),
        maintainer_can_modify=raw["maintainerCanModify"], mergeable=raw["mergeable"],
        suggested=tuple(_suggestion(s) for s in raw["suggestedReviewers"]),
        files=ghnode.conn(raw["files"], _changed_file),
        closes=ghnode.conn(raw["closingIssuesReferences"], _closing_issue).nodes,
        latest_reviewers=ghnode.conn(raw["latestReviews"], lambda r: ghnode.actor(r["author"])).nodes,
        commits=ghnode.conn(raw["allCommits"], _commit),
        review_requests=ghnode.conn(asked, ghnode.event).nodes,
        more_requests=(asked.get("pageInfo") or {}).get("hasPreviousPage"),
    )


def _head(raw: ghnode.Raw) -> Optional[ghnode.Raw]:
    """head の commit（commits(last:1)）。commit の無い PR では None。"""
    return next(iter(ghnode.conn(raw, _commit_of).nodes), None)


def _commit_of(raw: ghnode.Raw) -> ghnode.Raw:
    commit: ghnode.Raw = raw["commit"]
    return commit


def _ends(raw: ghnode.Raw) -> Ends:
    return Ends(Oid(raw["baseRefOid"]), Oid(raw["headRefOid"]))


def _default_branch(raw: Optional[ghnode.Raw]) -> str:
    return _name((raw or {}).get("defaultBranchRef"))


def _name(raw: Optional[ghnode.Raw]) -> str:
    return raw["name"] if raw else ""


def _repo(raw: Optional[ghnode.Raw]) -> Optional[ghnode.Repo]:
    return ghnode.repo(raw["nameWithOwner"]) if raw else None


def _base_prs(raw: Optional[ghnode.Raw]) -> Optional[ghnode.Conn[BranchPr]]:
    return ghnode.conn(raw["associatedPullRequests"], _branch_pr) if raw else None


def _branch_pr(raw: ghnode.Raw) -> BranchPr:
    return BranchPr(raw["number"], raw["state"], raw["reviewDecision"], raw["isCrossRepository"], ghnode.actor(raw["author"]))


def _suggestion(raw: ghnode.Raw) -> Suggestion:
    return Suggestion(ghnode.actor(raw["reviewer"]), commented=raw["isCommenter"], committed=raw["isAuthor"])


def _changed_file(raw: ghnode.Raw) -> ChangedFile:
    return ChangedFile(raw["path"], raw["changeType"], raw["additions"], raw["deletions"])


def _closing_issue(raw: ghnode.Raw) -> ClosingIssue:
    return ClosingIssue(raw["number"], raw["title"], raw["state"], raw["body"] or "")


def _commit(raw: ghnode.Raw) -> Commit:
    c = raw["commit"]
    author = c["author"] or {}
    return Commit(
        oid=Oid(c["oid"]), at=c["committedDate"], title=c["messageHeadline"], additions=c["additions"], deletions=c["deletions"],
        parents=c["parents"]["totalCount"], author=_login(author.get("user")), author_name=author.get("name") or "",
        author_email=author.get("email") or "", committer=_login((c["committer"] or {}).get("user")),
    )


def _login(raw: Optional[ghnode.Raw]) -> Optional[str]:
    return raw["login"] if raw else None


def read_ends(text: str) -> Ends:
    """gh pr view --json baseRefOid,headRefOid の標準出力。"""
    return _ends(json.loads(text))


def read_stacked(text: str) -> tuple[StackedPr, ...]:
    """gh pr list --json number,title の標準出力。"""
    return tuple(StackedPr(p["number"], p["title"]) for p in json.loads(text))


def read_line_counts(text: str) -> list[int]:
    """gh pr list --json additions,deletions の標準出力を、PR ごとの行数（追加＋削除）に。"""
    return [p["additions"] + p["deletions"] for p in json.loads(text)]
