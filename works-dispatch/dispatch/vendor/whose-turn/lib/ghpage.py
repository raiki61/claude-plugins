"""GitHub の GraphQL の一覧を全部のページまで取る共通部。/whose-turn・/milestone-map・project-dates.py で共用。

fetch_all() はカーソルで最後のページまで取り、GraphQL のエラーなら止める（検索の search_all() も同じページ送り）。ただし、呼ぶ側が optional に挙げた
フィールドをその GitHub が持たないとき（GHES の古い版など）だけは MissingField を投げ、呼ぶ側が別の問い合わせで
取り直せるようにする。truncated() は、ページを取らない入れ子の一覧（first: N）が上限に当たったかを 1 行で言う。
"""

# shared-copy: attention/scripts/lib/ghpage.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/ghpage.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/ghpage.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/ghpage.py。

import json
import sys

from ghcli import gh
from turn import missing_only


class MissingField(Exception):
    """問い合わせたフィールドをその GitHub が持たない（graphql-ruby の静的検証の undefinedField）"""


def stop_on_errors(data):
    """GraphQL の答えにエラーがあれば止める。なければそのまま返す"""
    if data.get("errors"):
        sys.exit("GraphQL エラー: " + json.dumps(data["errors"], ensure_ascii=False))
    return data


def dig(data, path):
    """data["data"]["repository"] から、点で区切った path（"milestone.issues" など）をたどる。"""
    node = data["data"]["repository"]
    for key in path.split("."):
        node = node[key]
    return node


def _pages(args, at, optional=()):
    """gh api graphql の args の問いを、カーソル（$cursor）で最後のページまで取る。at は答えから一覧（nodes と pageInfo を
    持つ物）を取る関数。戻り値は (全ページの nodes, 最後のページの一覧)。optional は fetch_all と同じ"""
    nodes, cursor = [], None
    while True:
        data = json.loads(gh(*args, *(["-f", "cursor=" + cursor] if cursor else []), graphql_errors=bool(optional)))
        if missing_only(data.get("errors"), optional):
            raise MissingField()
        conn = at(stop_on_errors(data))
        nodes += conn["nodes"]
        if not conn["pageInfo"]["hasNextPage"]:
            return nodes, conn
        cursor = conn["pageInfo"]["endCursor"]


def fetch_all(query, owner, name, field, optional=(), variables=()):
    """field（"pullRequests" や "milestone.issues"）の全ページ。variables は gh の -F に渡す "key=value" の並び
    （数は -F で Int になる）。optional に挙げたフィールドがないと返ったときだけ MissingField を投げ、ほかのエラーは止める"""
    args = ["api", "graphql", "-f", "query=" + query, "-f", "owner=" + owner, "-f", "name=" + name]
    for v in variables:
        args += ["-F", v]
    return _pages(args, lambda data: dig(data, field), optional)[0]


def search_all(query, q, fields=()):
    """GraphQL の search（$q に検索の字）の全ページ。fields は gh の -f に字のまま渡す "key=value" の並び。
    戻り値は (取れた issue。null は外す, 検索に当たった数 issueCount。問いに無ければ 0)。GraphQL のエラーは止める"""
    args = ["api", "graphql", "-f", "query=" + query, "-f", "q=" + q]
    for f in fields:
        args += ["-f", f]
    nodes, last = _pages(args, lambda data: data["data"]["search"])
    return [n for n in nodes if n], last.get("issueCount", 0)


def truncated(conn, what, where):
    """取得上限に当たったら、その旨の 1 行。全件取れていれば None。"""
    if conn["totalCount"] > len(conn["nodes"]):
        return f"{where}: {what} {conn['totalCount']} 件のうち {len(conn['nodes'])} 件しか見ていない"
    return None
