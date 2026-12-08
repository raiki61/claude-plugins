"""/catchup の取得。PR・issue を GraphQL で引く問い（QUERY・LEGACY_QUERY）、番号・URL・ブランチ名・commit の
範囲から対象を決める resolve_target、gh と git を呼ぶ口（gh_try・plain_diff・head_reader・local_slug など）。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import functools
import json
import os
import re
import shutil
import sys
from urllib.parse import quote

import extcmd
import gitremote
import localgit
from ghcli import GH_TIMEOUT_SEC, gh
import turn
import people
import catchup_html
import pagefile


def _pr_fields(assignees):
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


def _issue_fields(assignees):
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


def query(assignees):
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


def local_email():
    """ローカルの git config の user.email（小文字）。GitHub の login に結び付いていない commit を
    自分のものと見分けるのに使う。git がない・未設定・応答がないなら空文字で、その場合は照合しない
    （本体の報告は成り立つ）。待つ秒は lib/localgit.py の run の既定、gh の秒は lib/ghcli.py。"""
    return (localgit.git("config", "--get", "user.email") or "").strip().lower()
URL_RE = re.compile(r"https?://[^/]+/([^/]+)/([^/]+)/(?:pull|issues)/(\d+)")


# ブランチ名の日付（release/2026-10-30・hotfix/2026-10・backup-20261030）。年を issue の番号に読むと、関係のない
# #2026 の報告を出すか「#2026 がない」で止まる
DATE_IN_BRANCH = re.compile(r"(?<!\d)(?:19|20)\d{2}(?:[-_.](?:0[1-9]|1[0-2])(?:[-_.](?:0[1-9]|[12]\d|3[01]))?"
                            r"|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)")


def branch_number(branch):
    """ブランチ名の中の issue / PR 番号。区切り（/ _ -）に挟まれた数字だけを取る——`python3.12` の
    12 や `node-20.x` の 20 を番号にしない。1 桁も通す（issue-9）。日付（DATE_IN_BRANCH）は番号にしない。なければ None。"""
    m = re.search(r"(?:^|[/_-])#?(\d+)(?=[/_-]|$)", DATE_IN_BRANCH.sub("/", branch or ""))
    return int(m.group(1)) if m else None


def current_pr_url():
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


def resolve_range(token, cwd=None):
    """`A..B` / `A...B` の両端がローカルの commit に解ければ "oidA..oidB"（`...` は merge-base から）。違えば None。
    会話の話題がこのセッションの commit 数件に結び付いているとき（「今の修正」）、AI が
    `<一番古い sha>^..<一番新しい sha>` で呼ぶ口。"""
    m = RANGE_RE.match(token)
    if not m:
        return None
    a, b = localgit.commit_oid(m["a"], cwd), localgit.commit_oid(m["b"], cwd)
    if not (a and b):
        return None
    if m["sep"] == "...":
        a = (localgit.git("merge-base", a, b, cwd=cwd) or "").strip()
        if not a:
            return None
    return f"{a}..{b}"


def resolve_target(token, repo_opt):
    """番号・URL・this から (owner, name, number, 今のブランチとの関係) を決める。関係は None
    （番号や URL で呼んだ）／"pr"（今のブランチの PR）／"branch"（PR がなく、ブランチ名の番号を
    issue と見た。chore/1513-fold-remainders → #1513）／"none"（PR も番号もない。GitHub 側の入力データは
    なく、ローカルのブランチだけを出す——止めると、main で書きかけの人に何も返らない）。URL なら -R は要らない。"""
    m = URL_RE.match(token)
    if m:
        return m.group(1), m.group(2), int(m.group(3)), None
    local = None
    if token == "this":
        done, token = _resolve_this()
        if done:
            return done
        local = "branch"
    digits = token.lstrip("#").isdigit()
    found = _resolve_local(token, digits)
    if found:
        return found
    if not digits:
        sys.exit(f"番号か PR / issue の URL、ローカルの commit を渡す（受け取った値: {token}。"
                 "引数なしか this なら今のブランチ、番号でない語は会話の話題として"
                 " what-am-i-doing.py --topic で追う）")
    slug = repo_opt or gh("repo", "view", "--json", "nameWithOwner",
                          "-q", ".nameWithOwner").strip()
    if "/" not in slug:
        sys.exit("リポジトリを特定できない（-R owner/repo を渡すか、リポジトリ内で実行する）")
    owner, name = slug.split("/", 1)
    return owner, name, int(token.lstrip("#")), local


def _resolve_this():
    """token が this のとき、(確定した 4 つ組か None, 番号として続ける token) を返す。今のブランチの PR があれば
    確定、なければブランチ名の番号を token にして続け、番号もなければ関係 none で確定する。"""
    m = URL_RE.match(current_pr_url())
    if m:
        return (m.group(1), m.group(2), int(m.group(3)), "pr"), None
    num = branch_number(localgit.current_branch() or "")
    if num is None:
        return (None, None, None, "none"), None
    return None, str(num)


def _resolve_local(token, digits):
    """token がローカルの範囲・ブランチ名・commit に当たれば (None, None, 値, 種類)、当たらなければ None。"""
    if ".." in token:
        # ブランチの名前に .. は使えない（git の禁則）ので、範囲としてだけ読む
        rng = resolve_range(token)
        if rng:
            return None, None, rng, "range"
        sys.exit(f"範囲 {token} の両端がローカルの commit に解けない（A..B の A と B は sha・HEAD~n・タグ・ブランチ名）")
    if not digits and localgit.branch_exists(token):
        return None, None, token, "branchname"
    # 数字だけの語は番号が先。ただし 7 桁以上（PR / issue の番号はそこまで行かない）でローカルの commit に
    # 解けるなら短縮 sha（git log --oneline の 7 桁は 3 本に 1 本ほどが全数字。実測 113 本中 6 本）
    if not digits or (len(token) >= 7 and not token.startswith("#")):
        oid = localgit.commit_oid(token)
        if oid:
            return None, None, oid, "commit"
    return None


def fetch(owner, name, num):
    """assignedActors のない GitHub では種別なしで取り直し、assigneeKindsUnknown の印を付ける——止めると、
    その GitHub では /catchup が丸ごと走らない"""
    def ask(q):
        return json.loads(gh("api", "graphql", "-f", "query=" + q, "-f", "owner=" + owner,
                             "-f", "name=" + name, "-F", "num=%d" % num, graphql_errors=True))
    data = ask(QUERY)
    legacy = turn.missing_only(data.get("errors"), {turn.KINDS_FIELD})
    if legacy:
        data = ask(LEGACY_QUERY)
    if data.get("errors"):
        sys.exit("GraphQL エラー: " + json.dumps(data["errors"], ensure_ascii=False))
    node = data["data"]["repository"]["issueOrPullRequest"]
    if not node:
        sys.exit(f"{owner}/{name} に #{num} がない")
    if legacy:
        node["assigneeKindsUnknown"] = True
    return node


def local_range(owner, name, *oids):
    """ローカルがこのリポジトリの checkout で、oids の commit を全部持っていればそのルート。なければ None。
    関数まるごとの diff（pr_function_diff）と痕跡以降の file（since_files_git）が同じ門を通る。"""
    top = local_checkout(owner, name)
    return top if top and all(localgit.has_commit(o, top) for o in oids) else None
                         # 抽出をやめる。-W は文脈が関数まるごとに広がるので、同じ PR でも gh より早く当たる


def gh_try(*args):
    """gh を呼ぶが、失敗しても止めない。地図の入力データはなくても本体の報告は成り立つ。"""
    exe = shutil.which("gh")
    if not exe:
        return None
    done = extcmd.run([exe, *args], timeout=GH_TIMEOUT_SEC)
    return done.out if done.code == 0 else None  # 時間切れ・失敗でも、地図の入力データはなくても本体の報告は成り立つ


@functools.lru_cache(maxsize=None)
def local_checkout(owner, name):
    """ローカル（cwd）がこのリポジトリの checkout ならそのルート、違えば None。地図・指摘・ローカルのセクションがそれぞれ聞くので
    覚えておく（同じ rev-parse と remote get-url を 1 回の実行で 4〜5 回 spawn していた）。ルートと origin は
    git switch でブランチを切り替えても変わらない。"""
    top = localgit.repo_top()
    return top if top and gitremote.origin_matches(top, owner, name) else None


@functools.lru_cache(maxsize=None)
def gh_pr_diff(owner, name, num):
    """gh pr diff（文脈 3 行）。地図（ローカルに commit がないとき）と HTML の差分が同じ 1 回を使う。"""
    return gh_try("pr", "diff", str(num), "-R", f"{owner}/{name}")


def head_oid(node):
    heads = node.get("head", {}).get("nodes") or []
    return (heads[0].get("commit") or {}).get("oid") if heads else None


def head_reader(owner, name, oid):
    """PR の head にあるファイルの行を返す関数を作る。ローカルの checkout が同じリポジトリで、その
    commit を持っていれば `git show <oid>:<path>` で（working tree は読まない——未コミットの編集が
    「head の行」に混ざる。実測: ローカルで短くした file の窓が空で出た）、なければ GitHub から取る
    （取れなければ None）。同じ path は 1 回だけ読む。"""
    top = local_checkout(owner, name)
    local = bool(top and oid)
    cache = {}

    def read(path):
        if path in cache:
            return cache[path]
        text = localgit.git("show", f"{oid}:{path}", cwd=top) if local else None
        if text is None and oid:
            text = gh_try("api", "-H", "Accept: application/vnd.github.raw",
                          f"repos/{owner}/{name}/contents/{quote(path)}?ref={oid}")
        cache[path] = catchup_html.file_lines(text) if text is not None else None
        return cache[path]
    return read
GONE = "消えた fork"  # headRepository が null（fork が消えている）のときの呼び名。出所が分からないので fork として扱う


def fork_of(node, owner, name):
    """PR の head が別のリポジトリ（fork）なら、その owner/name。同じなら None。fork が消えていると
    headRepository は null——出所が分からないので GONE を返し、fork として扱う（名前だけでは切り替えない）。"""
    if "headRepository" in node and node["headRepository"] is None:
        return GONE
    repo = (node.get("headRepository") or {}).get("nameWithOwner") or ""
    return repo if repo and repo.lower() != f"{owner}/{name}".lower() else None


def default_branch(node):
    """base リポジトリの既定ブランチ名。node になければ ""。"""
    return ((node.get("baseRepository") or {}).get("defaultBranchRef") or {}).get("name") or ""


def local_slug(cwd=None):
    """ローカルの git の対象（commit・範囲・ローカルのブランチ）の置き場の名前と owner/repo。origin がなければルートの名前。"""
    top = localgit.repo_top(cwd)
    repo = gitremote.repo_of(gitremote.origin_url(top)) if top else None
    if repo:
        return repo.replace("/", "-"), repo
    return "local-" + pagefile.safe_name(os.path.basename(top) if top else "unknown"), ""


def plain_diff(rev, cwd=None, paths=(), opts=()):
    """git diff の本文。失敗なら None。改名の探し方は、端末に出すコードブロックと同じく localgit.run が既定に固定する
    （diff.renames=copies のままだと、そのままの複写は元との差になって中身がない）。"""
    return localgit.git("-c", "core.quotePath=false", "diff", *localgit.DIFF_SANE, *opts, rev, "--",
                         *localgit.pathspecs(paths), cwd=cwd)


def local_head(kind, ref, title, author="", notes=()):
    """ローカルの git の対象（commit・範囲・ローカルのブランチ）の見出し。GitHub の札（状態・ターン・規模）は空。"""
    return {"kind": kind, "ref": ref, "title": title, "url": "", "state": "", "draft": False,
            "author": author, "role": "", "turn": {"kind": "none", "label": "", "reasons": [], "detail": ""},
            "files": None, "additions": None, "deletions": None, "notes": [*notes, "GitHub 側は見ていない"]}
