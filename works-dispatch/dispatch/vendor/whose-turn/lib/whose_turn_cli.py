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


def fetch_prs(owner: str, name: str) -> list[opened.OpenPr]:
    return fetch_kinds(opened.PR_QUERY, opened.LEGACY_PR_QUERY,
                       lambda query, optional: fetch_all(query, owner, name, "pullRequests", opened.read_pr, optional))


def fetch_numbered_prs(owner: str, name: str, numbers: Sequence[int]) -> list[opened.OpenPr]:
    """番号の PR を、番号の並びのまま。閉じた PR も取る"""
    return fetch_kinds(opened.ONE_PR_QUERY, opened.LEGACY_ONE_PR_QUERY,
                       lambda query, optional: [fetch_one(query, owner, name, "pullRequest", n, opened.read_pr, optional) for n in numbers])


def fetch_issues(owner: str, name: str) -> list[opened.OpenIssue]:
    return fetch_kinds(opened.ISSUE_QUERY, opened.LEGACY_ISSUE_QUERY,
                       lambda query, optional: fetch_all(query, owner, name, "issues", opened.read_issue, optional))


def fetch_reactions(ids: Sequence[str]) -> list[opened.Reactions]:
    """投稿ごとのリアクション。50 件ずつ引く。"""
    found: list[opened.Reactions] = []
    for start in range(0, len(ids), 50):
        batch = [a for i in ids[start : start + 50] for a in ("-f", f"ids[]={i}")]
        answer = ghnode.answer(gh("api", "graphql", "-f", "query=" + opened.REACTIONS_QUERY, *batch, graphql_errors=True))
        # 本体の取得から今までの間に発言が消えると、その id は NOT_FOUND で null になる。それだけは進め、ほかのエラーは止める
        stop_on_errors([e for e in answer.errors if e.kind != "NOT_FOUND"])
        found += opened.read_reactions(answer.data)
    return found


def fill_reactions(waits: Sequence[whose_turn_scan.Wait]) -> tuple[list[whose_turn_scan.Wait], list[str]]:
    """メンション候補の投稿に、呼ばれた本人がリアクションしているかを埋めた並びと、上限到達の行。"""
    found = fetch_reactions(sorted({w.info.post_id for w in waits}))
    logins = {r.post_id: r.logins.nodes for r in found}
    cuts = [truncated(r.logins, "リアクション", r.post_id) for r in found]
    return [_with_reaction(w, logins.get(w.info.post_id, ())) for w in waits], [line for line in cuts if line]


def _with_reaction(w: whose_turn_scan.Wait, logins: Sequence[Optional[str]]) -> whose_turn_scan.Wait:
    reacted = any(whose_turn_posts.same_login(w.who, r) for r in logins)
    return w._replace(info=dataclasses.replace(w.info, reacted=reacted))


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
    ap.add_argument("--all", action="store_true", help="自分ではなく全員分を人別に出す")
    ap.add_argument(
        "--materials",
        action="store_true",
        help="末尾に、メンションの投稿と、返すターンがあるスレッドの最後の発言の全文を判定の入力データとして付ける（印より下は貼らない前提。gh で読み直さずに済む）",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="「自分の番」の PR だけを機械が読む JSON で出す（番号・URL・タイトル・head のブランチ・役割・日数）。"
        "集合と並びは報告の「自分の番」のセクションと同じ。limited に、判定に使う入力データ（コメント・レビュー・スレッド・チェック・"
        "履歴）が走査の上限に当たった open な PR の番号（自分の番かの判定が取りこぼしで外れうるもの。prs にないものも含む）。"
        "--materials・--all・--out と一緒に使え、報告と同じ中身（人ごとのセクション・メンション・担当 issue・上限・見ていないもの・入力データ）をキーで出す",
    )
    ap.add_argument(
        "--role",
        type=int,
        action="append",
        metavar="N",
        help="番号で指した PR（閉じた PR でもよい。複数なら重ねる）の、対象の人の役割だけを JSON で出す（roles に番号と role。"
        "決め方は --json の role と同じ）。全件の走査はしないので、--all・--materials とは一緒に使えない",
    )
    outfile.add_flag(ap)
    return ap


def main(definition: str, argv: Optional[Sequence[str]] = None) -> None:
    ap = parser(definition)
    a = ap.parse_args(argv)
    if a.role and (a.all or a.materials):
        ap.error("--role は --all・--materials と一緒に使えない")
    if not a.out:
        return report(a)
    return outfile.run_to_file(
        lambda: report(a), "whose-turn", stop=(whose_turn_report.MATERIALS_MARK, "入力データ")
    )


def report(a: argparse.Namespace) -> None:
    if a.role:
        repo, me = target(a)
        owner, name = repo.split("/", 1)
        got = whose_turn_report.roles_report(repo, me, fetch_numbered_prs(owner, name, a.role))
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return
    s = scan(a)
    if a.json:
        print(json.dumps(whose_turn_report.json_report(s), ensure_ascii=False, indent=2))
        return
    whose_turn_report.text_report(s)


def target(a: argparse.Namespace) -> tuple[str, str]:
    """引数の指す (リポジトリ OWNER/NAME, 対象の人の login)。省けば、カレントリポジトリと gh の認証ユーザー"""
    repo = a.repo or gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    return repo, a.login or gh("api", "user", "--jq", ".login").strip()


def scan(a: argparse.Namespace) -> whose_turn_scan.Scan:
    """引数の指すリポジトリの、open な PR と issue の全件を取って判定する。"""
    repo, me = target(a)
    owner, name = repo.split("/", 1)
    view = whose_turn_scan.View(repo, me, dt.datetime.now(dt.timezone.utc), everyone=a.all, materials=a.materials)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        prs = pool.submit(fetch_prs, owner, name)
        issues = pool.submit(fetch_issues, owner, name)
        return whose_turn_scan.Scan(view, prs.result(), issues.result(), fill_reactions)
