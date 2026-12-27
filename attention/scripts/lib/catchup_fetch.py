"""/catchup の取得。PR・issue を GraphQL で引く問い（QUERY・LEGACY_QUERY）、番号・URL・ブランチ名・commit の
範囲から対象を決める resolve_target、gh と git を呼ぶ口（gh_try・plain_diff・head_reader・local_slug など）。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import dataclasses
import functools
import os
import re
import shutil
import sys
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple, Optional, Union
from urllib.parse import quote

from kit import extcmd, gitremote, localgit
from ghcli import GH_TIMEOUT_SEC, gh
from ghpage import stop_on_errors
import ghnode
from ghnode import Repo
import turn
import people
import catchup_diff
import catchup_node
import pagefile
from catchup_node import Email, Node, PullRequest

if TYPE_CHECKING:
    from catchup_code import ReadLines
    from catchup_pagetypes import Head, LocalKind


def _pr_fields(assignees: str) -> str:
    """query の PullRequest の側で取るフィールド。"""
    return """\
        number title url state isDraft createdAt body
        headRefName headRepository{nameWithOwner} baseRefOid headRefOid
        maintainerCanModify baseRepository{defaultBranchRef{name}}
        baseRefName isCrossRepository
        baseRef{name associatedPullRequests(last:5){totalCount nodes{number title state reviewDecision
          isCrossRepository author{login}}}}
        suggestedReviewers{isAuthor isCommenter reviewer{login}}
        additions deletions changedFiles mergeable reviewDecision
        files(first:100){totalCount nodes{path changeType additions deletions}}
        author { __typename login }
        """ + assignees + """
        reviewRequests(first:20){nodes{requestedReviewer """ + people.REVIEWER + """}}
        closingIssuesReferences(first:10){nodes{number title state url body}}
        comments(last:100){totalCount nodes{createdAt body author{__typename login}}}
        reviews(last:60){totalCount nodes{submittedAt state body author{__typename login}
          commit{oid}}}
        latestReviews(first:100){nodes{author{__typename login}}}
        """ + turn.OPINIONS + """
        reviewThreads(last:80){totalCount nodes{isResolved isOutdated path line diffSide
          comments(first:60){nodes{createdAt body url author{__typename login} originalCommit{oid}}}}}
        allCommits: commits(last:100){totalCount nodes{commit{
          oid committedDate messageHeadline additions deletions parents{totalCount}
          author{user{login} name email} committer{user{login}}}}}
        head: commits(last:1){nodes{commit{oid statusCheckRollup{contexts(first:100){
          totalCount nodes{__typename
            ... on CheckRun{name conclusion status detailsUrl}
            ... on StatusContext{context state targetUrl}}}}}}}
        requestEvents: timelineItems(last:100, itemTypes:[REVIEW_REQUESTED_EVENT]){
          pageInfo{hasPreviousPage} nodes{__typename
            ... on ReviewRequestedEvent{createdAt actor{login}
              requestedReviewer """ + people.REVIEWER + """}}}
        timelineItems(last:100, itemTypes:[ASSIGNED_EVENT,
            READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT, CROSS_REFERENCED_EVENT]){
          nodes{__typename
            ... on AssignedEvent{createdAt actor{login} assignee{... on User{login}}}
            ... on ReadyForReviewEvent{createdAt actor{login}}
            ... on ConvertToDraftEvent{createdAt actor{login}}
            ... on CrossReferencedEvent{createdAt source{__typename
              ... on PullRequest{number title state url}
              ... on Issue{number title state url}}}}}
"""


def _issue_fields(assignees: str) -> str:
    """query の Issue の側で取るフィールド。"""
    return """\
        number title url state createdAt body
        author { __typename login }
        """ + assignees + """
        labels(first:20){nodes{name}}
        comments(last:100){totalCount nodes{createdAt body author{__typename login}}}
        timelineItems(last:100, itemTypes:[ASSIGNED_EVENT, CROSS_REFERENCED_EVENT]){
          nodes{__typename
            ... on AssignedEvent{createdAt actor{login} assignee{... on User{login}}}
            ... on CrossReferencedEvent{createdAt source{__typename
              ... on PullRequest{number title state url}
              ... on Issue{number title state url}}}}}
"""


def query(assignees: str) -> str:
    return """
query($owner:String!,$name:String!,$num:Int!){
  repository(owner:$owner,name:$name){
    issueOrPullRequest(number:$num){
      __typename
      ... on PullRequest {
""" + _pr_fields(assignees) + """      }
      ... on Issue {
""" + _issue_fields(assignees) + """      }
    }
  }
}
"""

QUERY = query(turn.ASSIGNEES)
# assignedActors のない GitHub（GHES）で取り直す形。assignee の種別は取れない
LEGACY_QUERY = query(turn.LEGACY_ASSIGNEES)


# ---- 取得 ------------------------------------------------------------------


def local_email() -> Email:
    """ローカルの git config の user.email（小文字）。GitHub の login に結び付いていない commit を
    自分のものと見分けるのに使う。git がない・未設定・応答がないなら空文字で、その場合は照合しない
    （本体の報告は成り立つ）。待つ秒は lib/kit/localgit.py の run の既定、gh の秒は lib/ghcli.py。"""
    return Email((localgit.git("config", "--get", "user.email") or "").strip().lower())


URL_RE = re.compile(r"https?://[^/]+/([^/]+)/([^/]+)/(?:pull|issues)/(\d+)")


# ブランチ名の日付（release/2026-10-30・hotfix/2026-10・backup-20261030）。年を issue の番号に読むと、関係のない
# #2026 の報告を出すか「#2026 がない」で止まる
DATE_IN_BRANCH = re.compile(r"(?<!\d)(?:19|20)\d{2}(?:[-_.](?:0[1-9]|1[0-2])(?:[-_.](?:0[1-9]|[12]\d|3[01]))?"
                            r"|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)")


def branch_number(branch: str) -> Optional[int]:
    """ブランチ名の中の issue / PR 番号。区切り（/ _ -）に挟まれた数字だけを取る——`python3.12` の
    12 や `node-20.x` の 20 を番号にしない。1 桁も通す（issue-9）。日付（DATE_IN_BRANCH）は番号にしない。なければ None。"""
    m = re.search(r"(?:^|[/_-])#?(\d+)(?=[/_-]|$)", DATE_IN_BRANCH.sub("/", branch))
    return int(m.group(1)) if m else None


def current_pr_url() -> str:
    """今のブランチの PR の URL。なければ ""。gh がない・未認証・失敗は止まる——「PR がない」に潰すと、
    認証切れのときに「今のブランチに PR はない」と断定した報告が出る（突合で実測）。GitHub の remote が
    ないリポジトリだけは PR が有り得ないので「ない」と同じに扱う（ローカルだけの repo でも this が使える）。"""
    exe = shutil.which("gh")
    if not exe:
        sys.exit("gh が見つからない（PATH に通す）")
    done = extcmd.run([exe, "pr", "view", "--json", "url", "-q", ".url"], timeout=GH_TIMEOUT_SEC)
    if done.code is None:
        sys.exit(f"gh pr view が走らない（{done.err}）")
    if done.code == 0:
        return done.out.strip()
    err = done.err.strip()
    # no git remotes found / none of the git remotes（remote なし）、not on any branch（detached）は PR が有り得ない
    if ("no pull requests found" in err or "git remotes" in err or "not on any branch" in err
            or "could not determine current branch" in err):
        return ""
    sys.exit("gh pr view が失敗（今のブランチに PR がないのとは別。理由: " + err + "）")


# 両端は . を含んでよい（v1.2.0 のタグ・release/1.2 のブランチ）。ref の名前に .. は使えないので、最初の .. が区切り
RANGE_RE = re.compile(r"^(?P<a>\S+?)(?P<sep>\.\.\.?)(?P<b>\S+)$")


def resolve_range(token: str, cwd: extcmd.Where = None) -> Optional[localgit.Range]:
    """`A..B` / `A...B` の両端がローカルの commit に解ければ "oidA..oidB"（`...` は merge-base から）。違えば None。
    会話の話題がこのセッションの commit 数件に結び付いているとき（「今の修正」）、AI が
    `<一番古い sha>^..<一番新しい sha>` で呼ぶ口。"""
    m = RANGE_RE.match(token)
    if not m:
        return None
    a, b = localgit.commit_oid(m["a"], cwd), localgit.commit_oid(m["b"], cwd)
    if not (a and b):
        return None
    start = (localgit.git("merge-base", a, b, cwd=cwd) or "").strip() if m["sep"] == "..." else a
    return localgit.Range(f"{start}..{b}") if start else None


# 今のブランチとの関係: "pr"（今のブランチの PR）か、"branch"（PR がなく、ブランチ名の番号を issue と見た。chore/1513-fold-remainders → #1513）
Via = Literal["pr", "branch"]


class Item(NamedTuple):
    """GitHub の PR か issue 1 件。via は番号や URL で呼んだなら None。"""

    repo: Repo
    number: int
    via: Optional[Via] = None


@dataclasses.dataclass(frozen=True)
class RangeRef:
    """ローカルの commit の範囲。"""

    range: localgit.Range


@dataclasses.dataclass(frozen=True)
class CommitRef:
    """ローカルの commit 1 つ。"""

    oid: localgit.Oid


@dataclasses.dataclass(frozen=True)
class BranchRef:
    """ブランチの名前。そこへ切り替えるか、PR か tip の commit として出すかは呼び手が決める。"""

    name: localgit.Branch


@dataclasses.dataclass(frozen=True)
class NoTarget:
    """PR も番号もない今のブランチ。GitHub 側の入力データはなく、ローカルのブランチだけを出す——止めると、main で書きかけの
    人に何も返らない。"""


Rev = Union[RangeRef, CommitRef]
Settled = Union[Item, Rev, NoTarget]  # 報告を出せる対象
Target = Union[Settled, BranchRef]


def item_of(url: str, via: Optional[Via] = None) -> Optional[Item]:
    """PR / issue の URL が指す件。違えば None。"""
    m = URL_RE.match(url)
    return Item(Repo(m.group(1), m.group(2)), int(m.group(3)), via) if m else None


def resolve_target(token: str, repo_opt: Optional[str]) -> Target:
    """番号・URL・this・ローカルの commit から対象を決める。URL なら -R は要らない。"""
    if token == "this":
        return resolve_this(repo_opt)
    return item_of(token) or _resolve_local(token) or _resolve_number(token, repo_opt)


def _resolve_number(token: str, repo_opt: Optional[str], via: Optional[Via] = None) -> Item:
    """番号の指す件。"""
    digits = token.lstrip("#")
    if not digits.isdigit():
        sys.exit(f"番号か PR / issue の URL、ローカルの commit を渡す（受け取った値: {token}。"
                 "引数なしか this なら今のブランチ、番号でない語は会話の話題として"
                 " what-am-i-doing.py --topic で追う）")
    slug = repo_opt or gh("repo", "view", "--json", "nameWithOwner",
                          "-q", ".nameWithOwner").strip()
    if "/" not in slug:
        sys.exit("リポジトリを特定できない（-R owner/repo を渡すか、リポジトリ内で実行する）")
    return Item(ghnode.repo(slug), int(digits), via)


def resolve_this(repo_opt: Optional[str]) -> Settled:
    """今のブランチの PR。なければブランチ名の番号の件、番号もなければ none。"""
    found = item_of(current_pr_url(), "pr")
    if found:
        return found
    num = branch_number(localgit.current_branch() or "")
    if num is None:
        return NoTarget()
    return _resolve_oid(str(num)) or _resolve_number(str(num), repo_opt, "branch")


def _resolve_local(token: str) -> Union[Rev, BranchRef, None]:
    """token がローカルの範囲・ブランチ名・commit に当たれば、その対象。当たらなければ None。"""
    if ".." in token:
        # ブランチの名前に .. は使えない（git の禁則）ので、範囲としてだけ読む
        rng = resolve_range(token)
        if rng:
            return RangeRef(rng)
        sys.exit(f"範囲 {token} の両端がローカルの commit に解けない（A..B の A と B は sha・HEAD~n・タグ・ブランチ名）")
    if not token.lstrip("#").isdigit() and localgit.branch_exists(token):
        return BranchRef(localgit.Branch(token))
    return _resolve_oid(token)


def _resolve_oid(token: str) -> Optional[CommitRef]:
    """token がローカルの commit に当たれば、その対象。"""
    # 数字だけの語は番号が先。ただし 7 桁以上（PR / issue の番号はそこまで行かない）でローカルの commit に
    # 解けるなら短縮 sha（git log --oneline の 7 桁は 3 本に 1 本ほどが全数字。実測 113 本中 6 本）
    if token.lstrip("#").isdigit() and (len(token) < 7 or token.startswith("#")):
        return None
    oid = localgit.commit_oid(token)
    return CommitRef(oid) if oid else None


def fetch(repo: Repo, num: int) -> Node:
    """assignedActors のない GitHub では種別なしで取り直し、kinds_unknown の印を付ける——止めると、
    その GitHub では /catchup が丸ごと走らない"""
    def ask(q: str) -> ghnode.Answer:
        return ghnode.answer(gh("api", "graphql", "-f", "query=" + q, "-f", "owner=" + repo.owner,
                                "-f", "name=" + repo.name, "-F", "num=%d" % num, graphql_errors=True))
    answer = ask(QUERY)
    legacy = answer.missing_only({turn.KINDS_FIELD})
    if legacy:
        answer = ask(LEGACY_QUERY)
    stop_on_errors(answer.errors)
    raw = answer.data["repository"]["issueOrPullRequest"]
    if not raw:
        sys.exit(f"{repo.slug} に #{num} がない")
    return dataclasses.replace(catchup_node.read_item(raw), kinds_unknown=legacy)


def local_range(repo: Repo, *oids: localgit.Oid) -> Optional[localgit.Top]:
    """ローカルがこのリポジトリの checkout で、oids の commit を全部持っていればそのルート。なければ None。
    関数まるごとの diff（pr_function_diff）と痕跡以降の file（since_files_git）が同じ門を通る。"""
    top = local_checkout(repo)
    return top if top and all(localgit.has_commit(o, top) for o in oids) else None


def gh_try(*args: str) -> Optional[str]:
    """gh を呼ぶが、失敗しても止めない。地図の入力データはなくても本体の報告は成り立つ。"""
    exe = shutil.which("gh")
    return extcmd.output([exe, *args], timeout=GH_TIMEOUT_SEC) if exe else None


@functools.lru_cache(maxsize=None)
def local_checkout(repo: Repo) -> Optional[localgit.Top]:
    """ローカル（cwd）がこのリポジトリの checkout ならそのルート、違えば None。地図・指摘・ローカルのセクションがそれぞれ聞くので
    覚えておく（同じ rev-parse と remote get-url を 1 回の実行で 4〜5 回 spawn していた）。ルートと origin は
    git switch でブランチを切り替えても変わらない。"""
    top = localgit.repo_top()
    return top if top and gitremote.origin_matches(top, *repo) else None


@functools.lru_cache(maxsize=None)
def gh_pr_diff(repo: Repo, num: int) -> Optional[str]:
    """gh pr diff（文脈 3 行）。地図（ローカルに commit がないとき）と HTML の差分が同じ 1 回を使う。"""
    return gh_try("pr", "diff", str(num), "-R", repo.slug)


def head_reader(repo: Repo, oid: Optional[localgit.Oid]) -> ReadLines:
    """PR の head にあるファイルの行を返す関数を作る。ローカルの checkout が同じリポジトリで、その
    commit を持っていれば `git show <oid>:<path>` で（working tree は読まない——未コミットの編集が
    「head の行」に混ざる。実測: ローカルで短くした file の窓が空で出た）、なければ GitHub から取る
    （取れなければ None）。同じ path は 1 回だけ読む。"""
    top = local_checkout(repo)
    local = bool(top and oid)
    cache: dict[str, Optional[list[str]]] = {}

    def read(path: str) -> Optional[list[str]]:
        if path in cache:
            return cache[path]
        text = localgit.git("show", f"{oid}:{path}", cwd=top) if local else None
        if text is None and oid:
            text = gh_try("api", "-H", "Accept: application/vnd.github.raw",
                          f"repos/{repo.slug}/contents/{quote(path)}?ref={oid}")
        cache[path] = catchup_diff.file_lines(text) if text is not None else None
        return cache[path]
    return read


class Fork(NamedTuple):
    """PR の head が在る、base とは別のリポジトリ。repo は、fork が消えていて出所が分からなければ None。"""

    repo: Optional[Repo]

    @property
    def label(self) -> str:
        return f"fork {self.repo.slug}" if self.repo else "消えた fork"


def fork_of(node: PullRequest, repo: Repo) -> Optional[Fork]:
    """PR の head が repo と別のリポジトリ（fork）なら、その fork。同じなら None。消えた fork も fork として扱う
    （名前だけでは切り替えない）。"""
    if node.head_repo is None:
        return Fork(None)
    return Fork(node.head_repo) if node.head_repo.slug.lower() != repo.slug.lower() else None


def local_slug(cwd: extcmd.Where = None) -> tuple[str, str]:
    """ローカルの git の対象（commit・範囲・ローカルのブランチ）の置き場の名前と owner/repo。origin がなければルートの名前。"""
    top = localgit.repo_top(cwd)
    repo = gitremote.repo_of(gitremote.origin_url(top)) if top else None
    if repo:
        return repo.replace("/", "-"), repo
    return "local-" + pagefile.safe_name(os.path.basename(top) if top else "unknown"), ""


def plain_diff(rev: str, cwd: extcmd.Where = None, paths: Sequence[str] = (), opts: Iterable[str] = ()) -> Optional[str]:
    """git diff の本文。失敗なら None。改名の探し方は、端末に出すコードブロックと同じく localgit.run が既定に固定する
    （diff.renames=copies のままだと、そのままの複写は元との差になって中身がない）。"""
    return localgit.git("-c", "core.quotePath=false", "diff", *localgit.DIFF_SANE, *opts, rev, "--",
                         *localgit.pathspecs(paths), cwd=cwd)


def local_head(kind: LocalKind, ref: str, title: str, author: str = "", notes: Iterable[str] = ()) -> Head:
    """ローカルの git の対象（commit・範囲・ローカルのブランチ）の見出し。GitHub の札（状態・ターン・規模）は空。"""
    return {"kind": kind, "ref": ref, "title": title, "url": "", "state": "", "draft": False,
            "author": author, "role": "", "turn": {"kind": "none", "label": "", "reasons": [], "detail": ""},
            "files": None, "additions": None, "deletions": None, "notes": [*notes, "GitHub 側は見ていない"]}
