"""origin の remote URL を読む。末尾の owner/name を取り出し、当のリポジトリか比べ、fork の URL に差し替える。

/catchup（ローカルの checkout が PR のリポジトリか・--switch の fork の取り込み先）が使う。"""

from __future__ import annotations

import re

from . import extcmd, localgit

__all__ = ["REPO_TAIL", "origin_url", "repo_of", "origin_is", "swap_repo", "origin_matches"]


def origin_url(top: extcmd.Where) -> str:
    """origin の URL。なければ ""。"""
    return (localgit.git("remote", "get-url", "origin", cwd=top) or "").strip()


# remote URL の末尾「<区切り><owner>/<name>[.git]」。読む（origin_is）のと差し替える（swap_repo）のとで
# 同じ形を 2 度書かないための 1 本——ssh の : ・.git・末尾 / の扱いが、片方だけ直る余地をなくす。
# **区切りに `\` も数える。** Windows の checkout では remote が `C:\...\o\r.git` の形で来るので、
# `/` 固定だと末尾が取れず、origin が当のリポジトリでも「ローカルの origin が o/r でない」と読んで
# --switch が何もしない（実測 2026-09-16: windows-latest だけで catchup --switch の 6 件が赤かった）。
# owner と name の間の区切りは group に取り、swap_repo が同じ字で書き戻す（`\` の path に `/` を混ぜない）
REPO_TAIL = re.compile(r"([:/\\])([^/\\:]+)([/\\])([^/\\]+?)(\.git)?[/\\]?$")


def repo_of(url: str | None) -> str | None:
    """remote URL の "owner/name"。形が読めなければ None。"""
    m = REPO_TAIL.search((url or "").strip())
    return f"{m.group(2)}/{m.group(4)}" if m else None


def origin_is(url: str | None, owner: str, name: str) -> bool:
    """url が owner/name か。末尾 2 セグメントの等値で見る——部分一致だと org/platform-docs の
    checkout を org/platform と誤認し、別リポジトリの名前が「同じ階層の既存」に混ざる（実測）。"""
    return (repo_of(url) or "").lower() == f"{owner}/{name}".lower()


def swap_repo(url: str, repo: str) -> str:
    """remote URL の owner/name を repo（"owner/name"）に差し替える。scheme・host・.git はそのまま
    （/catchup が origin の URL から fork の URL を作る。API の url を使わないのは、origin と同じ
    scheme・認証を引き継ぐため）。"""
    return REPO_TAIL.sub(
        lambda m: m.group(1) + repo.replace("/", m.group(3)) + (m.group(5) or ""), url.strip())


def origin_matches(top: extcmd.Where, owner: str, name: str) -> bool:
    """ローカルの checkout の origin が owner/name か。"""
    return origin_is(origin_url(top), owner, name)
