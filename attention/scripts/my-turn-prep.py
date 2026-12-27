#!/usr/bin/env python3
"""/my-turn の PR の先頭への追いつき（--sync）。

使い方:
  my-turn-prep.py --sync <PR 番号>          PR のブランチに居て遅れているだけなら、PR の先頭へ fast-forward する

PR の作業場（cwd）で打つ。判定はしない。終了の値は、続けてよいとき 0、止めるとき 1（`ok: false`）、使い方の誤りは 2。
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from kit import gitremote, localgit  # noqa: E402 — remote の URL の読みと、ローカルの git の部品（has_commit）
from kit.localgit import Branch, Oid  # noqa: E402
import my_turn_git  # noqa: E402 — git の呼び口

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


@dataclasses.dataclass(frozen=True)
class PrView:
    """gh pr view の答えのうち、追いつきに使う値。"""

    head_oid: Oid     # headRefOid
    repo_name: str    # url の "owner/name"（base のリポジトリ）
    head_ref: Branch  # headRefName。読めなければ ""
    head_repo: str    # head の在るリポジトリの "owner/name"（headRepositoryOwner.login と headRepository.name）。読めなければ ""
    cross: bool       # isCrossRepository


def emit(obj: Mapping[str, object], code: int) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def stop_obj(code: my_turn_git.StopCode, message: str) -> dict[str, object]:
    return {"ok": False, "stop": code, "message": message}


def pr_remote(repo_name: str) -> str:
    """PR のリポジトリを指す remote の名。fork の作業場では origin が自分の fork を指すので、URL で探す。見つからなければ origin。"""
    rc, out = my_turn_git.git("remote", "-v")
    pat = re.compile(r"[/:]%s(?:\.git)?/?$" % re.escape(repo_name), re.I)
    names: list[str] = []
    for line in out.splitlines() if rc == 0 else []:
        f = line.split()
        if len(f) >= 3 and f[2] == "(fetch)" and pat.search(f[1]) and f[0] not in names:
            names.append(f[0])
    if not names:
        return "origin"
    return "origin" if "origin" in names else names[0]


def repo_of_remote(remote: str) -> str | None:
    """branch.<名>.remote の値（remote の名か URL）が指すリポジトリの "owner/name"（小文字）。読めなければ None。"""
    url = remote
    if not re.search(r"[/:\\]", remote):
        rc, out = my_turn_git.git("remote", "get-url", remote)
        url = out.strip() if rc == 0 else ""
    repo = gitremote.repo_of(url)
    return repo.lower() if repo else None


def is_pr_branch(cur: Branch, pr: int, view: PrView) -> bool:
    """今のブランチ cur が PR の head のブランチか。追跡先が PR の head を指すか（gh pr checkout・/catchup が作る形:
    同じリポジトリの refs/heads/<head>、fork の URL の refs/heads/<head>、base の refs/pull/N/head）、同じリポジトリの
    PR で名前が head と同じなら、そう見る。fork の PR は名前だけでは見ない（fork の head が main のような名前で来ると、
    base 側のローカルの main を PR の先頭へ進めてしまう）。"""
    rc, merge = my_turn_git.git("config", "--get", "branch.%s.merge" % cur)
    rc2, remote = my_turn_git.git("config", "--get", "branch.%s.remote" % cur)
    merge, remote = (merge.strip() if rc == 0 else ""), (remote.strip() if rc2 == 0 else "")
    if remote:
        at = repo_of_remote(remote)
        if merge == "refs/pull/%d/head" % pr and at == view.repo_name.lower():
            return True
        if view.head_ref and merge == "refs/heads/" + view.head_ref and view.head_repo and at == view.head_repo.lower():
            return True
    return not view.cross and bool(view.head_ref) and cur == view.head_ref


def sync(pr: int) -> dict[str, object]:
    """PR のブランチに居てローカルが遅れているだけなら、PR の先頭まで fast-forward する（/my-turn の手順 2）。
    進めるのは、PR のブランチに居て・追跡ファイルに未コミットの変更がなく・ローカルの先頭が PR の先頭の祖先のときだけ。
    それ以外は動かさずに止まる（別のブランチ・detached は /catchup で移る。ローカルのブランチが先に進んでいる・分かれているときは、
    どちらを残すかを人が決める）。git pull --ff-only でなく PR の先頭の commit へ merge --ff-only するのは、追跡先の
    設定のないブランチでも、追跡先が PR の head と別の所を指していても、行き先を PR の先頭に決めるため。"""
    view = _sync_pr_view(pr)
    head_oid = view.head_oid
    old = Oid(my_turn_git.must_git("rev-parse", "HEAD").strip())
    if old == head_oid:
        return {"ok": True, "synced": False, "head": old}
    cur = _sync_require_pr_branch(pr, view)
    dirty = [ln for ln in my_turn_git.must_git("status", "--porcelain", "--untracked-files=no").splitlines() if ln.strip()]
    if dirty:
        raise my_turn_git.Stop("dirty", "追跡ファイルに未コミットの変更が %d 件あるので、PR の先頭へ更新しません。自分の編集か確かめ、"
                   "commit か stash してから呼び直してください" % len(dirty))
    _sync_fetch_head(pr, head_oid, view.repo_name)
    _sync_require_fast_forward(old, head_oid, cur)
    # 書く操作は timeout で殺さない（途中で殺すと書きかけの木と index.lock が残る）
    git_rc = my_turn_git.run(["git", "merge", "--ff-only", "-q", head_oid], timeout=None)[0]
    new = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if new != head_oid:
        raise my_turn_git.Stop("ff-failed", "git merge --ff-only %s が通りませんでした（終了の値 %s。未追跡のファイルが上書きされる、など）。"
                   "手で打って訳を見てください" % (head_oid[:7], git_rc))
    count = my_turn_git.must_git("rev-list", "--count", "%s..%s" % (old, new)).strip()
    return {"ok": True, "synced": True, "branch": cur, "from": old, "head": new, "commits": int(count)}


def _sync_pr_view(pr: int) -> PrView:
    """gh pr view で PR の先頭の commit とリポジトリ名を読む。読めなければ Stop。"""
    rc, out = my_turn_git.run(["gh", "pr", "view", str(pr), "--json",
                   "headRefOid,headRefName,isCrossRepository,headRepository,headRepositoryOwner,url"], timeout=60)
    view = _parse_pr_view(out) if rc == 0 else None
    if view is None:
        raise my_turn_git.Stop("gh-failed", "gh pr view %s が失敗したか、読めない答えでした。gh auth status と PR の番号を確かめてください" % pr)
    return view


def _parse_pr_view(out: str) -> PrView | None:
    """gh pr view の JSON を PrView に。先頭の commit と PR の URL が読めなければ None。"""
    try:
        info: Any = json.loads(out)
    except ValueError:
        return None
    if not isinstance(info, dict):
        return None
    head_oid, url = info.get("headRefOid"), info.get("url")
    m = re.match(r"https?://[^/]+/([^/]+/[^/]+)/pull/\d+", url) if isinstance(url, str) else None
    if not (isinstance(head_oid, str) and head_oid and m):
        return None
    owner, name = _field(info.get("headRepositoryOwner"), "login"), _field(info.get("headRepository"), "name")
    return PrView(head_oid=Oid(head_oid), repo_name=m.group(1), head_ref=Branch(str(info.get("headRefName") or "")),
                  head_repo="%s/%s" % (owner, name) if owner and name else "", cross=bool(info.get("isCrossRepository")))


def _field(node: object, key: str) -> str:
    """node の key の文字。node が object でないか値が無ければ ""。"""
    value = node.get(key) if isinstance(node, dict) else None
    return str(value or "")


def _sync_require_pr_branch(pr: int, view: PrView) -> Branch:
    """今のブランチが PR のブランチでなければ Stop。PR のブランチなら、その名前を返す。"""
    rc, out = my_turn_git.git("symbolic-ref", "--short", "-q", "HEAD")
    cur = Branch(out.strip() if rc == 0 else "")
    if not cur or not is_pr_branch(cur, pr, view):
        where = "ブランチ %s" % cur if cur else "detached HEAD"
        raise my_turn_git.Stop("not-pr-branch", "ローカルは %s で、PR #%s のブランチ（%s）ではありません。/catchup %s で PR のブランチへ切り替えてから呼び直してください"
                   % (where, pr, view.head_ref or "?", pr))
    return cur


def _sync_fetch_head(pr: int, head_oid: Oid, repo_name: str) -> None:
    """PR の先頭の commit がローカルになければ fetch する。それでもなければ Stop。"""
    if localgit.has_commit(head_oid):
        return
    remote = pr_remote(repo_name)
    my_turn_git.git("fetch", "--no-tags", remote, "refs/pull/%s/head" % pr)
    if not localgit.has_commit(head_oid):
        raise my_turn_git.Stop("fetch-failed", "PR の先頭の commit %s を %s から取れませんでした。ネットワークと %s の設定を確かめてください"
                   % (head_oid[:7], remote, remote))


def _sync_require_fast_forward(old: Oid, head_oid: Oid, cur: Branch) -> None:
    """ローカルの先頭が PR の先頭の祖先でなければ Stop（先に進んでいる・分かれている）。"""
    if my_turn_git.git("merge-base", "--is-ancestor", old, head_oid)[0] == 0:
        return
    if my_turn_git.git("merge-base", "--is-ancestor", head_oid, old)[0] == 0:
        raise my_turn_git.Stop("ahead", "ローカルの %s は PR の先頭より先に進んでいます（push していない commit がある）。push してから呼び直してください" % cur)
    raise my_turn_git.Stop("diverged", "ローカルの %s と PR の先頭が分かれています（ローカルにだけある commit と、PR にだけある commit が両方ある。"
               "force push の後など）。どちらを残すかを決めて揃えてから呼び直してください" % cur)


def emit_run(fn: Callable[[], Mapping[str, object]]) -> int:
    """fn の答えを終了の値 0 で出す。Stop で止まったら止まりの形を 1 で出す"""
    try:
        return emit(fn(), 0)
    except my_turn_git.Stop as e:
        return emit(stop_obj(e.code, e.message), 1)


def main(argv: Sequence[str]) -> int:
    ap = argparse.ArgumentParser(prog="my-turn-prep.py", add_help=True)
    ap.add_argument("--sync", type=int, metavar="PR", required=True)
    a = ap.parse_args(argv)
    return emit_run(lambda: sync(a.sync))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
