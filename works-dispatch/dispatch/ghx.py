"""gh への口（PR と issue を読む・アカウントの鍵を取り出す・issue にブランチを結ぶ）。dispatch で gh を直に呼ぶのはこの 1 か所だけ。

書く関数は issue_develop（GitHub にブランチを作って issue に結ぶ。持ち主が --issue で指したときだけ）と create_pr（取り込みのコマンド
--land が PR を出す）の 2 つで、呼んでよいノードはチェック（tests/fences.py の D4 の表 WRITES）が構文木で見る。

自分の番の PR の一覧は gh を直に呼ばず、写した whose-turn に任せる（nodes/prs.py）。

gh にはフォルダごとにアカウントを替える仕組みが無い。環境変数 GH_TOKEN が保存したログインより優先されるので、
リポジトリごとのアカウント（設定の gh_user）は、`gh auth token --user` で取り出した鍵を子の環境にだけ入れて替える。
マシン全体の有効なアカウント（gh auth switch）は替えない。並行するほかの作業まで巻き込むため。
"""

from __future__ import annotations

import json
import typing

from kit import cmdrun, timex
from vendor.multi_account_lib import gh as ma_gh

if typing.TYPE_CHECKING:
    from ghtypes import (Actor, Nodes, RawActivity, RawBranchPr, RawCommitPr, RawIssue, RawJob, RawNumber, RawPr, RawRun, RawTip)
    import subprocess
    from collections.abc import Callable, Mapping, Sequence
    from kit.cmdrun import Runner
    from porttypes import BranchPr, IssueInfo, PrActivity, PrInfo, Run


_Item = typing.TypeVar("_Item")

_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


class GhError(Exception):
    pass


def _said(p: subprocess.CompletedProcess[str]) -> str:
    """失敗した gh の言い分（長ければ頭の 200 字）。"""
    return (p.stderr or p.stdout).strip()[:200]


def _is_dict(got: object) -> bool:
    return isinstance(got, dict)


def _read(argv: Sequence[str], what: str, ok: Callable[[typing.Any], object], runner: Runner, env: Mapping[str, str] | None) -> typing.Any:
    """gh の答えの JSON。gh が失敗したか、JSON でないか、ok(答え) が偽なら GhError（「what を読めない」と gh の言い分）。"""
    p = runner(argv, env=env)
    try:
        got = json.loads(p.stdout) if p.returncode == 0 else None
    except ValueError:
        got = None
    if not ok(got):
        raise GhError(f"{what} を読めない: {_said(p)}")
    return got


def _listed(argv: Sequence[str], what: str, runner: Runner, env: Mapping[str, str] | None) -> list[typing.Any]:
    """gh の答えの JSON の並びのうち、物（dict）の要素。並びでなければ GhError。要素の形は呼ぶ側が ghtypes の名前で書く。"""
    got = _read(argv, what, lambda x: isinstance(x, list), runner, env)
    return [x for x in got if isinstance(x, dict)]


def env_for(user: str, base_env: Mapping[str, str], runner: Runner = _default_runner) -> dict[str, str]:
    """base_env の写しに、gh のアカウント user の鍵を GH_TOKEN として入れて返す。base_env は変えない。
    鍵の取り出しは複数アカウントの部品（vendor/multi_account_lib/gh.py の gh_env。正本はリポジトリの libs/multi-account/）に在る。"""
    try:
        return ma_gh.gh_env(user, base_env, runner)
    except ma_gh.TokenError as e:
        raise GhError(str(e)) from None


def pr_info(repo: str, number: int, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> PrInfo:
    """1 件の PR を、whose-turn --json の 1 件と同じ名前のフィールド（number・title・head・url。役割の role は無い）に、状態（state）と fork の PR か（fork。
    head が別のリポジトリ）を足して返す。読めなければ GhError。"""
    got: RawPr = _read(["gh", "pr", "view", str(number), "--repo", repo, "--json",
                "number,title,headRefName,url,state,isCrossRepository"],
                f"{repo} の #{number}", lambda x: isinstance(x, dict) and "headRefName" in x, runner, env)
    return {"number": got["number"], "title": got["title"], "head": got["headRefName"], "url": got.get("url"),
            "state": got.get("state"), "fork": bool(got.get("isCrossRepository"))}


def pr_tip(repo: str, target: str | int, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """target（PR の番号・URL・head のブランチの名前）の PR の (先頭の commit, マージ先のブランチ)。読めなければ GhError。"""
    got: RawTip = _read(["gh", "pr", "view", str(target), "--repo", repo, "--json", "headRefOid,baseRefName"],
                f"{repo} の PR {target}", lambda x: isinstance(x, dict) and x.get("headRefOid") and x.get("baseRefName"), runner, env)
    return got["headRefOid"], got["baseRefName"]


def pr_for_branch(repo: str, branch: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None, base: str | None = None) -> BranchPr | None:
    """そのブランチを head にする、このリポジトリの PR（fork の PR は数えない。base を渡せば、そこへマージする PR だけ）。
    開いているものが有ればそれ、無ければいちばん新しいもの。
    {number, state, head_sha, base, url} か、PR が無ければ None。読めなければ GhError（片付けは消さない側に倒す）。"""
    got: list[RawBranchPr] = _listed(["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "all", "--limit", "20"]
                                     + (["--base", base] if base else [])
                                     + ["--json", "number,state,headRefOid,isCrossRepository,baseRefName,url"],
                                     f"{repo} のブランチ {branch} の PR", runner, env)
    mine = [x for x in got if not x.get("isCrossRepository")]
    pick = next((x for x in mine if x.get("state") == "OPEN"), mine[0] if mine else None)
    return None if pick is None else {"number": pick["number"], "state": pick["state"], "head_sha": pick.get("headRefOid"),
                                      "base": pick.get("baseRefName"), "url": pick.get("url")}


def open_prs_onto(repo: str, base: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> list[int]:
    """base のブランチをマージ先にした、開いた PR の番号の並び（fork の PR も数える）。読めなければ GhError。
    base のブランチを消すと、GitHub はそれをマージ先にした開いた PR を閉じる（積み重ねた PR）ので、消す前に見る。"""
    got: list[RawNumber] = _listed(["gh", "pr", "list", "--repo", repo, "--base", base, "--state", "open", "--limit", "20", "--json", "number"],
                                   f"{repo} のブランチ {base} をマージ先にした PR", runner, env)
    return [x["number"] for x in got]


def merged_pr_of(repo: str, sha: str, base: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> int | None:
    """commit sha を含み、base のブランチにマージ済みの、このリポジトリの PR の番号。無ければ None。読めなければ GhError。
    GitHub の「commit に結び付く PR」（GET /repos/{owner}/{repo}/commits/{sha}/pulls）を読む。squash でマージした PR の元の commit も、
    束ねた別の PR（その commit を含むブランチを head にした PR）でマージした commit も、その PR を返す。"""
    return next((n for n, b in merged_prs_of(repo, sha, runner, env) if b == base), None)


def merged_prs_of(repo: str, sha: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> list[tuple[int, str]]:
    """commit sha を含み、どれかのブランチにマージ済みの、このリポジトリの PR の (番号, マージ先のブランチ) の並び。読めなければ GhError。
    読む所は merged_pr_of と同じ。ほかの部署のブランチへ squash でマージした PR（積み重ねた PR）の commit は、どのブランチの祖先にも
    ならないので、マージ先をここで知る（2026-11-01、example-app の #2280 が feat/base に squash で入り、--retire と
    引数なしの dispatch が部署を畳めなかった。タスク番号 bc8c0b）。"""
    got: list[RawCommitPr] = _listed(["gh", "api", f"repos/{repo}/commits/{sha}/pulls"], f"{repo} の commit {sha[:12]} の PR", runner, env)
    return [(x["number"], x["base"]["ref"]) for x in got if x.get("merged_at") and x.get("base") and x["base"].get("ref")]


def can_read(repo: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> bool:
    """gh がそのリポジトリを読めるか。ログインしていても、有効なアカウントが読めないリポジトリはある。gh が無ければ False。"""
    try:
        return runner(["gh", "repo", "view", repo, "--json", "name"], env=env).returncode == 0
    except FileNotFoundError:
        return False


def issue_info(repo: str, number: int, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> IssueInfo:
    """1 件の issue の {number, title, url, state, prs}。prs は、その issue を閉じる PR（Development のフィールド）の番号のうち、
    このリポジトリのもの。issue に結んだブランチから PR を作ると、GitHub はブランチの結びつきを外して PR に置き換える（GitHub の文書
    「Creating a branch to work on an issue」）ので、ブランチが見えなくなった issue は、この PR からブランチを辿る。読めなければ GhError。"""
    got: RawIssue = _read(["gh", "issue", "view", str(number), "--repo", repo, "--json",
                "number,title,url,state,closedByPullRequestsReferences"],
                f"{repo} の issue #{number}", lambda x: isinstance(x, dict) and "title" in x, runner, env)
    owner, name = repo.split("/", 1)
    prs = [r["number"] for r in got.get("closedByPullRequestsReferences") or []
           if r.get("repository") and r["repository"]["name"] == name and r["repository"]["owner"]["login"] == owner]
    return {"number": got["number"], "title": got["title"], "url": got.get("url"), "state": got.get("state"), "prs": prs}


# issue に結んだブランチ（GitHub の GraphQL の Issue.linkedBranches。`gh issue develop --list` が読むのと同じ物）
LINKED_BRANCHES = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) "
                   "{ issue(number: $number) { linkedBranches(first: 100) { nodes { ref { name } } } } } }")


def issue_branches(repo: str, number: int, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> list[str]:
    """issue に結んだブランチの名前の並び（gh api graphql の Issue.linkedBranches を JSON で読む。前は `gh issue develop --list` の
    人向けの表を列で切っていた）。読めない・issue が無ければ GhError。消えたブランチ（ref が null）は並べない。"""
    owner, _, name = repo.partition("/")
    p = runner(["gh", "api", "graphql", "-f", f"query={LINKED_BRANCHES}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"number={int(number)}"], env=env)
    if p.returncode != 0:
        raise GhError(f"{repo} の issue #{number} に結んだブランチを読めない: {_said(p)}")
    try:
        issue = json.loads(p.stdout)["data"]["repository"]["issue"]
        nodes = issue["linkedBranches"]["nodes"]
    except (ValueError, KeyError, TypeError) as e:
        raise GhError(f"{repo} の issue #{number} に結んだブランチの答えの形が違う（{type(e).__name__}: {e}）: {p.stdout.strip()[:200]}")
    return [n["ref"]["name"] for n in nodes if n and n.get("ref") and n["ref"].get("name")]


def issue_develop(repo: str, number: int, base: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> None:
    """GitHub に、base からブランチを作って issue に結ぶ（`gh issue develop <番号> --base <base>`）。書く口。ブランチの名前は gh の既定に任せ、
    作った後に issue_branches で読み戻す（ここでは返さない）。失敗は GhError。"""
    p = runner(["gh", "issue", "develop", str(number), "--repo", repo, "--base", base], env=env)
    if p.returncode != 0:
        raise GhError(f"{repo} の issue #{number} にブランチを結べない: {_said(p)}")


def login(runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> str:
    """gh の今のアカウントのログイン名（env の GH_TOKEN が有ればその鍵の持ち主）。読めなければ GhError。"""
    p = runner(["gh", "api", "user", "--jq", ".login"], env=env)
    name = p.stdout.strip()
    if p.returncode != 0 or not name:
        raise GhError(f"gh のログイン名を読めない: {_said(p)}")
    return name


ACTIVITY_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    author { login }
    headRefOid
    reviewRequests(first: 50) { nodes { requestedReviewer { __typename } } }
    reviews(last: 100) { nodes { author { __typename login } submittedAt } }
    comments(last: 100) { nodes { author { __typename login } createdAt } }
    commits(last: 100) { nodes { commit { committedDate authors(first: 10) { nodes { user { login } } } } } }
  } }
}"""


def _activity(repo: str, number: int, runner: Runner, env: Mapping[str, str] | None) -> RawActivity:
    """ACTIVITY_QUERY の答えの pullRequest。読めなければ GhError。"""
    owner, name = repo.split("/", 1)
    p = runner(["gh", "api", "graphql", "-f", f"query={ACTIVITY_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"number={number}"], env=env)
    try:
        got = json.loads(p.stdout)["data"]["repository"]["pullRequest"] if p.returncode == 0 else None
    except (ValueError, KeyError, TypeError):
        got = None
    if not isinstance(got, dict):
        raise GhError(f"{repo} の #{number} の動きを読めない: {_said(p)}")
    return typing.cast("RawActivity", got)


def _nodes(part: Nodes[_Item] | None) -> list[_Item]:
    """GraphQL の並び part の要素（null は空）。"""
    return (part.get("nodes") if part else None) or []


def _who(actor: Actor | None) -> str | None:
    return actor.get("login") if actor else None


def _human(actor: Actor | None) -> bool:
    return not actor or actor.get("__typename") != "Bot"


def _last_other(got: RawActivity, me: str) -> float | None:
    """me のほかの人の、最後のコメント・レビュー・commit の時刻（秒）。無ければ None。"""
    said: list[tuple[Actor | None, str | None]] = [(c.get("author"), c.get("createdAt")) for c in _nodes(got.get("comments"))]
    said += [(r.get("author"), r.get("submittedAt")) for r in _nodes(got.get("reviews"))]
    times = [timex.epoch(at) for author, at in said if _who(author) != me and _human(author)]
    for commit in (c["commit"] for c in _nodes(got.get("commits"))):
        if me not in [_who(a.get("user")) for a in _nodes(commit.get("authors"))]:
            times.append(timex.epoch(commit.get("committedDate")))
    return max([t for t in times if t is not None], default=None)


def pr_activity(repo: str, number: int, me: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> PrActivity:
    """PR の動きのうち、送り直す判断と、自分の PR にレビュアーが居るかの判断に要る物。
    {"reviewers": 人へのレビューの依頼か、作者のほかの人のレビューが有るか, "last_other": me のほかの人の最後のコメント・レビュー・
    commit の時刻（秒）, "head_sha": PR の今の head の commit}。Bot（copilot など）は、レビュアーにも、動きにも数えない。見分けは whose-turn と同じく GraphQL の
    __typename（login の形では見分けない）。レビューのスレッドへの返事は、返した人のレビューとして reviews に入る。読めなければ GhError。"""
    got = _activity(repo, number, runner, env)
    author = _who(got.get("author"))
    people = [r for r in _nodes(got.get("reviews")) if _human(r.get("author")) and _who(r.get("author")) not in (author, None)]
    wanted = [q.get("requestedReviewer") for q in _nodes(got.get("reviewRequests"))]
    asked = [who for who in wanted if who and who.get("__typename") in ("User", "Team")]
    return {"reviewers": bool(asked or people), "last_other": _last_other(got, me), "head_sha": got.get("headRefOid")}


# ゲートの CI を待つ・PR を出す（取り込みのコマンド --land。nodes/land.py）


def runs_for(repo: str, branch: str, sha: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> list[Run]:
    """そのブランチのその commit の GitHub Actions の run を新しい順に [{id, status, conclusion, url}]。読めなければ GhError。"""
    got: list[RawRun] = _listed(["gh", "run", "list", "--repo", repo, "--branch", branch, "--commit", sha, "--limit", "20",
                "--json", "databaseId,status,conclusion,url,createdAt"],
                f"{repo} のブランチ {branch} の run", runner, env)
    return [_run(x) for x in sorted(got, key=lambda x: x.get("createdAt") or "", reverse=True)]


def _run(x: RawRun) -> Run:
    return {"id": x["databaseId"], "status": x.get("status"), "conclusion": x.get("conclusion"), "url": x.get("url")}


def watch_run(repo: str, run_id: int, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> Run:
    """run が終わるまで待ち（gh run watch）、終わりの {id, status, conclusion, url} を読み直して返す。
    緑か赤かは、watch の終わりの値でなく読み直した conclusion で決める。読めない・まだ終わっていなければ GhError。"""
    runner(["gh", "run", "watch", str(run_id), "--repo", repo], env=env)
    got: RawRun = _read(["gh", "run", "view", str(run_id), "--repo", repo, "--json", "databaseId,status,conclusion,url"],
                f"{repo} の run {run_id}", _is_dict, runner, env)
    if got.get("status") != "completed":
        # watch が途中で切れた（通信・認証）。途中の run を赤と取り違えない
        raise GhError(f"{repo} の run {run_id} を待ち終える前に gh run watch が戻った（今の状態 {got.get('status')}）")
    return _run(got)


def run_failure(repo: str, run_id: int, lines: int = 20, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> list[str]:
    """赤の run の要点: 落ちた job と step の名前、落ちた step の記録の終わりの lines 行。読めない分は省く（GhError にしない）。"""
    out = []
    p = runner(["gh", "run", "view", str(run_id), "--repo", repo, "--json", "jobs"], env=env)
    jobs: list[RawJob]
    try:
        jobs = json.loads(p.stdout).get("jobs") or [] if p.returncode == 0 else []
    except (ValueError, AttributeError):
        jobs = []
    for j in jobs:
        if isinstance(j, dict) and j.get("conclusion") not in ("success", "skipped", None):
            steps = [s["name"] for s in j.get("steps") or [] if isinstance(s, dict) and s.get("conclusion") == "failure"]
            out.append(f"落ちた job: {j.get('name')}" + (f"（step: {', '.join(steps)}）" if steps else ""))
    p = runner(["gh", "run", "view", str(run_id), "--repo", repo, "--log-failed"], env=env)
    if p.returncode == 0:
        # 1 行は「job<TAB>step<TAB>時刻と本文」。本文だけを残す
        tail = [line.split("\t")[-1] for line in p.stdout.splitlines() if line.strip()][-lines:]
        out += tail
    return out


def create_pr(repo: str, branch: str, base: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> str:
    """ブランチ branch から base へ PR を出す（gh pr create --fill。題と本文は commit から）。書く口。PR の URL を返す。失敗は GhError。"""
    p = runner(["gh", "pr", "create", "--repo", repo, "--head", branch, "--base", base, "--fill"], env=env)
    url = (p.stdout or "").strip().splitlines()[-1:] if p.returncode == 0 else []
    if not url:
        raise GhError(f"{repo} のブランチ {branch} から PR を出せない: {_said(p)}")
    return url[0]
