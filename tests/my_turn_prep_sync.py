"""my-turn-prep の試験の部品: ローカルのブランチを PR の先頭へそろえる（--sync）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import NamedTuple

from my_turn_prep_fixtures import check, commit, Env, GIT, git, POSIX, PREP, Prepared, skip, with_env, write


class Commits(NamedTuple):
    """_sync_moves が作った commit。後ろの段が使う"""
    base: str   # main の先頭
    c2: str     # PR のブランチの、1 つ前
    c3: str     # PR の先頭


def gh(e: Env, head: str, ref: str = "feat", cross: bool = False, owner: str = "o") -> None:
    """偽の gh が答える PR 7 番。"""
    e.set_gh(json.dumps({"headRefOid": head, "baseRefName": "main", "headRefName": ref,
                         "isCrossRepository": cross, "headRepository": {"name": "r"},
                         "headRepositoryOwner": {"login": owner},
                         "url": "https://github.com/o/r/pull/7"}))


def at(e: Env) -> str:
    return git(e.repo, "rev-parse", "HEAD")


def sync(e: Env) -> tuple[int, Prepared]:
    return e.prep("--sync", "7")


def _sync_moves(e: Env) -> Commits:
    """ローカルのブランチを PR の先頭へ進める形（先頭に居る・遅れている・先頭の commit がローカルに無い）。"""
    base = e.base_commit(a_DOT_txt="a\n")
    git(e.repo, "switch", "-q", "-c", "feat")
    c1 = commit(e.repo, "c1", b_DOT_txt="1\n")
    c2 = commit(e.repo, "c2", b_DOT_txt="2\n")
    git(e.repo, "push", "-q", "origin", "feat", "feat:refs/pull/7/head")

    # 既に先頭に居る: 動かさない
    gh(e, c2)
    rc, o = sync(e)
    check(rc == 0 and o["ok"] and o["synced"] is False and o["head"] == c2, "同じ head %r" % o)
    # 遅れているだけで、先頭の commit がローカルに在る（PR #2574 の形）: 進める
    git(e.repo, "reset", "-q", "--hard", c1)
    rc, o = sync(e)
    check(rc == 0 and o["synced"] is True and o["from"] == c1 and o["head"] == c2 and o["commits"] == 1
          and o["branch"] == "feat" and at(e) == c2, "遅れ（ローカルに在る） %r" % o)
    # 先頭の commit がローカルに無い: base の remote の refs/pull/7/head から取って進める
    other = os.path.join(e.tmp, "other")
    subprocess.run([*GIT, "clone", "-q", "-b", "feat", e.origin, other], check=True, capture_output=True)
    c3 = commit(other, "c3", b_DOT_txt="3\n")
    git(other, "push", "-q", "origin", "feat", "feat:refs/pull/7/head")
    gh(e, c3)
    rc, o = sync(e)
    check(rc == 0 and o["synced"] is True and o["head"] == c3 and at(e) == c3, "遅れ（取ってくる） %r" % o)
    return Commits(base, c2, c3)


def _sync_stays_dirty_or_off_branch(e: Env, made: Commits) -> None:
    """動かさない形（未コミットの変更・別のブランチ・detached）。"""
    # 追跡ファイルに未コミットの変更: 動かさない
    git(e.repo, "reset", "-q", "--hard", made.c2)
    write(e.repo, "a.txt", "changed\n")
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "dirty" and at(e) == made.c2, "未コミット %r" % o)
    git(e.repo, "checkout", "-q", "--", "a.txt")
    # 別のブランチ（main は PR の先頭の祖先だが、PR のブランチではない）: 動かさず /catchup を案内する
    git(e.repo, "switch", "-q", "main")
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "not-pr-branch" and "/catchup 7" in o["message"] and at(e) == made.base, "別のブランチ %r" % o)
    # detached: 動かさない
    git(e.repo, "switch", "-q", "--detach", made.c2)
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "not-pr-branch" and at(e) == made.c2, "detached %r" % o)


def _sync_stays_moved(e: Env, made: Commits) -> None:
    """動かさない形（ローカルのブランチが先に進んでいる・分かれている）。"""
    git(e.repo, "switch", "-q", "feat")
    git(e.repo, "reset", "-q", "--hard", made.c3)
    c4 = commit(e.repo, "c4", d_DOT_txt="4\n")
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "ahead" and at(e) == c4, "先に進んでいる %r" % o)
    git(e.repo, "reset", "-q", "--hard", made.c2)
    c5 = commit(e.repo, "c5", d_DOT_txt="5\n")
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "diverged" and at(e) == c5, "分かれている %r" % o)


def _sync_fork(e: Env, made: Commits) -> None:
    """fork の PR。名前が同じだけのブランチは動かさず、PR を追跡するブランチは進める。"""
    # fork の PR で head の名前が main: ローカルの main は名前が同じでも PR のブランチと見ない
    git(e.repo, "switch", "-q", "main")
    gh(e, made.c3, ref="main", cross=True, owner="f")
    rc, o = sync(e)
    check(rc == 1 and o["stop"] == "not-pr-branch" and at(e) == made.base, "fork の main %r" % o)
    # fork の PR を base の refs/pull/7/head で追跡するブランチ（gh pr checkout の形）: 進める
    up = os.path.join(e.tmp, "o", "r.git")
    subprocess.run([*GIT, "clone", "-q", "--bare", e.origin, up], check=True, capture_output=True)
    git(e.repo, "remote", "add", "up", up)
    git(e.repo, "switch", "-q", "-c", "pr7", made.c2)
    git(e.repo, "config", "branch.pr7.remote", "up")
    git(e.repo, "config", "branch.pr7.merge", "refs/pull/7/head")
    rc, o = sync(e)
    check(rc == 0 and o["synced"] is True and o["branch"] == "pr7" and at(e) == made.c3, "fork の追跡 %r" % o)


def _sync_usage(e: Env) -> None:
    """使い方: --sync の無い形は使い方の誤り。"""
    r = subprocess.run([sys.executable, PREP, "7"], cwd=e.repo, env=e.env(), capture_output=True)
    check(r.returncode == 2, "--sync の無い形が 2 でない")


def _sync_steps(e: Env) -> None:
    made = _sync_moves(e)
    for step in (_sync_stays_dirty_or_off_branch, _sync_stays_moved, _sync_fork):
        step(e, made)
    _sync_usage(e)


def case_sync() -> None:
    """--sync: PR のブランチに居て遅れているだけなら PR の先頭まで fast-forward し、それ以外はローカルのブランチを動かさずに止まる。"""
    if POSIX:
        with_env(_sync_steps)
    else:
        skip("sync")
