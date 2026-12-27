"""GitHub の GraphQL の一覧を全部のページまで取る・番号の 1 件を取る共通部。/whose-turn が使う。

fetch_all() はカーソルで最後のページまで取り、fetch_one() は番号の 1 件を取る。どちらも GraphQL のエラーなら止める。ただし、呼ぶ側が optional に挙げた
フィールドをその GitHub が持たないとき（GHES の古い版など）だけは MissingField を投げ、呼ぶ側が別の問い合わせで
取り直せるようにする。truncated() は、ページを取らない入れ子の一覧（first: N）が上限に当たったかを 1 行で言う。
"""

# shared-copy: attention/scripts/lib/ghpage.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/ghpage.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/ghpage.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/ghpage.py。

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Collection, Sequence
from typing import Any, Optional, TypeVar

import ghnode
from ghcli import gh

T = TypeVar("T")


class MissingField(Exception):
    """問い合わせたフィールドをその GitHub が持たない（graphql-ruby の静的検証の undefinedField）"""


def stop_on_errors(errors: Sequence[ghnode.GraphError]) -> None:
    """GraphQL の答えにエラーがあれば止める"""
    if errors:
        sys.exit("GraphQL エラー: " + json.dumps([e.raw for e in errors], ensure_ascii=False))


def fetch_all(query: str, owner: str, name: str, field: str, read: Callable[[ghnode.Raw], T],
              optional: Collection[str] = ()) -> list[T]:
    """repository の一覧 field（"pullRequests" など）の全ページを、カーソル（$cursor）で最後のページまで取り、1 件ずつ read で直す。
    optional に挙げたフィールドがないと返ったときだけ MissingField を投げ、ほかのエラーは止める"""
    found: list[T] = []
    cursor: Optional[str] = None
    while True:
        page = _repository(query, owner, name, ["-f", "cursor=" + cursor] if cursor else [], optional)[field]
        found += map(read, page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return found
        cursor = page["pageInfo"]["endCursor"]


def fetch_one(query: str, owner: str, name: str, field: str, number: int, read: Callable[[ghnode.Raw], T],
              optional: Collection[str] = ()) -> T:
    """repository の番号の 1 件 field（"pullRequest" など。番号は $number）を取り、read で直す。無い番号は GraphQL のエラーなので止める。
    optional は fetch_all と同じ"""
    # -F は値を数として渡す（$number は Int!）
    return read(_repository(query, owner, name, ["-F", f"number={number}"], optional)[field])


def _repository(query: str, owner: str, name: str, variables: Sequence[str], optional: Collection[str]) -> ghnode.Raw:
    """query を 1 回投げた答えの repository。エラーの扱いは fetch_all・fetch_one の説明のとおり"""
    answer = ghnode.answer(gh("api", "graphql", "-f", "query=" + query, "-f", "owner=" + owner, "-f", "name=" + name, *variables,
                              graphql_errors=bool(optional)))
    if answer.missing_only(optional):
        raise MissingField()
    stop_on_errors(answer.errors)
    repository: ghnode.Raw = answer.data["repository"]
    return repository


def truncated(conn: ghnode.Conn[Any], what: str, where: str) -> Optional[str]:
    """取得上限に当たったら、その旨の 1 行。全件取れていれば None。"""
    if conn.missing:
        return f"{where}: {what} {conn.total} 件のうち {len(conn.nodes)} 件しか見ていない"
    return None
