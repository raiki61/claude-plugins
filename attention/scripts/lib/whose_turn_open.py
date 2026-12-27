"""/whose-turn が GitHub から取る物。open な PR と issue・番号で指した PR・投稿のリアクションの問い（GraphQL）と、答えを 1 度だけ直す型
（OpenPr・OpenIssue・Reactions）。

判定と報告（whose_turn_posts から上）は、ここの型のフィールドだけを読む。gh は呼ばない（呼ぶのは whose_turn_cli）。
/catchup と同じ形の値の読みは ghnode に在る。
"""

# shared-copy: attention/scripts/lib/whose_turn_open.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_open.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_open.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_open.py。

from __future__ import annotations

import dataclasses
from typing import Optional

import ghnode
import people
import turn

ACTOR = "{ login __typename }"


def pr_fields(assignees: str) -> str:
    """read_pr が読む、PR 1 件のフィールド"""
    return f"""
        number title url headRefName isDraft reviewDecision mergeStateStatus createdAt updatedAt
        body additions deletions changedFiles
        author {ACTOR}
        {assignees}
        reviewRequests(first: 20) {{ totalCount nodes {{ requestedReviewer {people.REVIEWER} }} }}
        reviews(last: 100) {{ totalCount nodes {{ id state createdAt submittedAt body author {ACTOR} }} }}
        {turn.OPINIONS}
        comments(last: 100) {{ totalCount nodes {{ id createdAt body author {ACTOR} }} }}
        reviewThreads(first: 50) {{ totalCount nodes {{ isResolved isOutdated path line
          comments(first: 30) {{ totalCount nodes {{ id state createdAt body author {ACTOR} }} }} }} }}
        timelineItems(last: 100, itemTypes: [REVIEW_REQUESTED_EVENT, READY_FOR_REVIEW_EVENT,
                                             CONVERT_TO_DRAFT_EVENT, ASSIGNED_EVENT]) {{
          nodes {{ __typename
            ... on ReviewRequestedEvent {{ createdAt requestedReviewer {people.REVIEWER} }}
            ... on ReadyForReviewEvent {{ createdAt }}
            ... on ConvertToDraftEvent {{ createdAt }}
            ... on AssignedEvent {{ createdAt assignee {{ ... on User {{ login }} }} }} }} }}
        commits(last: 1) {{ nodes {{ commit {{ committedDate statusCheckRollup {{
          contexts(first: 100) {{ totalCount nodes {{
            ... on CheckRun {{ name conclusion completedAt }}
            ... on StatusContext {{ context state createdAt }} }} }} }} }} }} }}
"""


def pr_query(assignees: str) -> str:
    """open な PR の全件"""
    return f"""
query($owner: String!, $name: String!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    pullRequests(first: 10, states: OPEN, after: $cursor) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{{pr_fields(assignees)}      }} }} }} }}
"""


def one_pr_query(assignees: str) -> str:
    """番号の PR 1 件（open でなくてもよい）"""
    return f"""
query($owner: String!, $name: String!, $number: Int!) {{
  repository(owner: $owner, name: $name) {{
    pullRequest(number: $number) {{{pr_fields(assignees)}    }} }} }}
"""


PR_QUERY = pr_query(turn.ASSIGNEES)
LEGACY_PR_QUERY = pr_query(turn.LEGACY_ASSIGNEES)
ONE_PR_QUERY = one_pr_query(turn.ASSIGNEES)
LEGACY_ONE_PR_QUERY = one_pr_query(turn.LEGACY_ASSIGNEES)

# メンション候補の投稿だけ、本人のリアクション（👍 で済ませた返答）を後から引く。
# 本体クエリに入れると GraphQL の資源上限に当たる（実測: issue 40 件/ページで "Resource limits exceeded"）
REACTIONS_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { id
    ... on Issue { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on IssueComment { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on PullRequestReview { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on PullRequestReviewComment { reactions(first: 50) { totalCount nodes { user { login } } } } } }
"""


def issue_query(assignees: str) -> str:
    return f"""
query($owner: String!, $name: String!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    issues(first: 40, states: OPEN, after: $cursor) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{
        id number title url createdAt updatedAt body
        author {ACTOR}
        {assignees}
        comments(last: 100) {{ totalCount nodes {{ id createdAt body author {ACTOR} }} }}
        timelineItems(last: 100, itemTypes: [ASSIGNED_EVENT, CROSS_REFERENCED_EVENT]) {{
          nodes {{ __typename
            ... on AssignedEvent {{ createdAt assignee {{ ... on User {{ login }} }} }}
            ... on CrossReferencedEvent {{ source {{ __typename
              ... on PullRequest {{ number state }} }} }} }} }}
      }} }} }} }}
"""


ISSUE_QUERY = issue_query(turn.ASSIGNEES)
LEGACY_ISSUE_QUERY = issue_query(turn.LEGACY_ASSIGNEES)


@dataclasses.dataclass(frozen=True)
class Pending:
    """自分の未送信のレビュー（PENDING）。書いた本人にだけ見える。"""

    by: Optional[str]
    comments: int
    since: str


@dataclasses.dataclass(frozen=True)
class OpenPr(ghnode.PullRequest):
    """PR。走査では open な物だけ、番号で指した PR（ONE_PR_QUERY）では閉じた物も入る。"""

    updated_at: str
    merge_state: str
    committed_at: str  # head commit の日時。push の日時は GitHub の記録にない
    pending: Optional[Pending] = None  # whose_turn_signals.drop_pending が、未送信の分を判定から外してここに畳む


@dataclasses.dataclass(frozen=True)
class OpenIssue(ghnode.Item):
    """open な issue。"""

    id: str
    updated_at: str


@dataclasses.dataclass(frozen=True)
class Reactions:
    """投稿 1 つに付いたリアクション。"""

    post_id: str
    logins: ghnode.Conn[Optional[str]]


def read_pr(raw: ghnode.Raw) -> OpenPr:
    # 閉じた PR は、head を base まで戻してあると commit が 1 つも無い。最後に動かした日は、作成日とする
    head: ghnode.Raw = next((c["commit"] for c in raw["commits"]["nodes"]), {"statusCheckRollup": None, "committedDate": raw["createdAt"]})
    return OpenPr(**ghnode.pull_fields(raw, head["statusCheckRollup"]), updated_at=raw["updatedAt"],
                  merge_state=raw["mergeStateStatus"], committed_at=head["committedDate"])


def read_issue(raw: ghnode.Raw) -> OpenIssue:
    return OpenIssue(**ghnode.item_fields(raw), id=raw["id"], updated_at=raw["updatedAt"])


def read_reactions(data: ghnode.Raw) -> list[Reactions]:
    """REACTIONS_QUERY の答え。取る前に消えた投稿は null で来るので飛ばす。"""
    return [Reactions(n["id"], ghnode.conn(n["reactions"], lambda r: people.login(ghnode.actor(r["user"]))))
            for n in data["nodes"] if n]
