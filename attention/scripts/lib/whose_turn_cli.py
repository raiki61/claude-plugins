"""/whose-turn の本体: 引数を読み、open な PR と issue の全件を取って判定に渡し、報告を出す。

入口 whose-turn.py は、判定の定義（--help に出す docstring）と起動だけを持つ。名前にハイフンが在って import できず、型の検査から
見えないため。
"""

# shared-copy: attention/scripts/lib/whose_turn_cli.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_cli.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_cli.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_cli.py。

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import datetime as dt
import json
from collections.abc import Callable, Collection, Sequence
from typing import Optional, TypeVar

import ghnode
import outfile
import turn
import whose_turn_open as opened
import whose_turn_posts
import whose_turn_report
import whose_turn_scan
from ghcli import gh
from ghpage import MissingField, fetch_all, fetch_one, stop_on_errors, truncated

ItemT = TypeVar("ItemT", bound=ghnode.Item)


def fetch_kinds(query: str, legacy: str, fetch: Callable[[str, Collection[str]], list[ItemT]]) -> list[ItemT]:
    """fetch(問い, その GitHub に無くてもよいフィールド) で取った PR か issue。assignedActors のない GitHub では種別なしで取り直す——止めると、その GitHub では
    /whose-turn が丸ごと走らない。取り直したものには kinds_unknown の印を付ける"""
    try:
        return fetch(query, {turn.KINDS_FIELD})
    except MissingField:
        return [dataclasses.replace(item, kinds_unknown=True) for item in fetch(legacy, ())]


def fetch_prs(repo: ghnode.Repo) -> list[opened.OpenPr]:
    return fetch_kinds(opened.PR_QUERY, opened.LEGACY_PR_QUERY,
                       lambda query, optional: fetch_all(query, repo, "pullRequests", opened.read_pr, optional))


def fetch_numbered_prs(repo: ghnode.Repo, numbers: Sequence[int]) -> list[opened.OpenPr]:
    """番号の PR を、番号の並びのまま。閉じた PR も取る"""
    return fetch_kinds(opened.ONE_PR_QUERY, opened.LEGACY_ONE_PR_QUERY,
                       lambda query, optional: [fetch_one(query, repo, "pullRequest", n, opened.read_pr, optional) for n in numbers])


def fetch_issues(repo: ghnode.Repo) -> list[opened.OpenIssue]:
    return fetch_kinds(opened.ISSUE_QUERY, opened.LEGACY_ISSUE_QUERY,
                       lambda query, optional: fetch_all(query, repo, "issues", opened.read_issue, optional))


def fetch_reactions(ids: Sequence[str]) -> dict[str, ghnode.Conn[Optional[str]]]:
    """投稿の id → リアクションした人。50 件ずつ引く。"""
    found: dict[str, ghnode.Conn[Optional[str]]] = {}
    for start in range(0, len(ids), 50):
        batch = [a for i in ids[start : start + 50] for a in ("-f", f"ids[]={i}")]
        answer = ghnode.answer(gh("api", "graphql", "-f", "query=" + opened.REACTIONS_QUERY, *batch, graphql_errors=True))
        # 本体の取得から今までの間に発言が消えると、その id は NOT_FOUND で null になる。それだけは進め、ほかのエラーは止める
        stop_on_errors([e for e in answer.errors if e.kind != "NOT_FOUND"])
        found.update(opened.read_reactions(answer.data))
    return found


def fill_reactions(waits: Sequence[whose_turn_scan.Wait]) -> tuple[list[whose_turn_scan.Wait], list[str]]:
    """メンション候補の投稿に、呼ばれた本人がリアクションしているかを埋めた並びと、上限到達の行。"""
    found = fetch_reactions(sorted({w.info.post_id for w in waits}))
    filled = []
    for w in waits:
        logins = found[w.info.post_id].nodes if w.info.post_id in found else ()
        reacted = any(whose_turn_posts.same_login(w.who, r) for r in logins)
        filled.append(w._replace(info=dataclasses.replace(w.info, reacted=reacted)))
    cuts = [truncated(logins, "リアクション", post_id) for post_id, logins in found.items()]
    return filled, [line for line in cuts if line]


def parser(definition: str) -> argparse.ArgumentParser:
    """definition は判定の定義（入口の docstring）。--help の頭に出す"""
    ap = argparse.ArgumentParser(
        description=definition + "\n" + whose_turn_scan.NOT_SEEN.format(teams="", unverified="", kinds=""),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "login", nargs="?", help="対象の GitHub ログイン（省略時は gh の認証ユーザー）"
    )
    ap.add_argument("--repo", help="OWNER/NAME（省略時はカレントリポジトリ）")
    ap.add_argument(
        "--materials",
        action="store_true",
        help="メンションの投稿（waits の text）と、返すターンがあるスレッドの最後の発言（threads）の全文を、判定の入力データとして付ける（gh で読み直さずに済む）",
    )
    ap.add_argument(
        "--role",
        type=int,
        action="append",
        metavar="N",
        help="番号で指した PR（閉じた PR でもよい。複数なら重ねる）の、対象の人の役割だけを JSON で出す（roles に番号と role。"
        "決め方は全件の報告の role と同じ）。全件の走査はしないので、--materials とは一緒に使えない",
    )
    outfile.add_flag(ap)
    return ap


def main(definition: str, argv: Optional[Sequence[str]] = None) -> None:
    ap = parser(definition)
    a = ap.parse_args(argv)
    if a.role and a.materials:
        ap.error("--role は --materials と一緒に使えない")
    if not a.out:
        return report(a)
    return outfile.run_to_file(lambda: report(a), "whose-turn")


def report(a: argparse.Namespace) -> None:
    if a.role:
        repo, me = target(a)
        got = whose_turn_report.roles_report(repo, me, fetch_numbered_prs(repo, a.role))
    else:
        got = whose_turn_report.json_report(scan(a))
    print(json.dumps(got, ensure_ascii=False, indent=2))


def target(a: argparse.Namespace) -> tuple[ghnode.Repo, str]:
    """引数の指す (リポジトリ, 対象の人の login)。省けば、カレントリポジトリと gh の認証ユーザー"""
    slug = a.repo or gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    return ghnode.repo(slug), a.login or gh("api", "user", "--jq", ".login").strip()


def scan(a: argparse.Namespace) -> whose_turn_scan.Scan:
    """引数の指すリポジトリの、open な PR と issue の全件を取って判定する。"""
    repo, me = target(a)
    view = whose_turn_scan.View(repo, me, dt.datetime.now(dt.timezone.utc), materials=a.materials)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        prs = pool.submit(fetch_prs, repo)
        issues = pool.submit(fetch_issues, repo)
        return whose_turn_scan.Scan(view, prs.result(), issues.result(), fill_reactions)
