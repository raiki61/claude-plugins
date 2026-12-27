"""catchup --switch の試験の部品: 一時の git リポジトリ（origin はその場に作った bare）と、PR の材料、切り替えを呼ぶ口。
ケースの台本 catchup-switch-case.py と、でたらめな順の操作で回す catchup_switch_machine.py が使う。"""
from __future__ import annotations

import contextlib
import itertools
import os
import subprocess
from collections.abc import Callable
from typing import Optional, TYPE_CHECKING

from catchup_case_fixtures import Head, pr, PrAnswer  # attention/scripts/ を sys.path に足す
import catchup_node
import catchup_switch
from ghnode import Repo
from kit import extcmd, localgit
from typed_fakes import swap

if TYPE_CHECKING:
    from typing_extensions import Unpack

GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
       "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
REPO = Repo("o", "r")
HEAD_REF = "feat/1569-x"
NUM = 1569


def git(repo: str, *args: str) -> str:
    r = subprocess.run([*GIT, "-C", repo, *args], check=True, capture_output=True,
                       encoding="utf-8", errors="replace")
    return r.stdout.strip()


def write(repo: str, rel: str, text: str) -> str:
    path = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def read(repo: str, rel: str) -> str:
    with open(os.path.join(repo, rel), encoding="utf-8") as f:
        return f.read()


def make_repo(tmp: str) -> str:
    """main に 2 file の commit、origin は o/r、head のブランチ feat/1569-x は main と同じ先端。"""
    repo = os.path.join(tmp, "r")
    os.makedirs(repo)
    git(repo, "init", "-q")
    write(repo, "a.txt", "a\n")
    write(repo, "same.txt", "same\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    git(repo, "branch", HEAD_REF)
    return repo


def make_origin(tmp: str, repo: str, owner: str = "o", name: str = "r") -> str:
    """origin を、その場に作った bare リポジトリに向ける（path の末尾が owner/name.git なので origin_is が
    通る）。ローカルに無いブランチを fetch する検査用——GitHub には触らない。戻り値は bare の path。"""
    bare = os.path.join(tmp, owner, f"{name}.git")
    os.makedirs(os.path.dirname(bare), exist_ok=True)
    git(tmp, "init", "-q", "--bare", bare)
    git(repo, "remote", "set-url", "origin", bare)
    return bare


def new_commit(repo: str, parent: str, msg: str) -> str:
    """parent の子 commit を、木はそのままで作る（ブランチは動かさない）。"""
    return git(repo, "commit-tree", git(repo, "write-tree"), "-p", parent, "-m", msg)


def head_at(oid: str) -> Head:
    """head の commit が oid の PR の答え（チェックは 1 本も無い）"""
    return {"nodes": [{"commit": {"oid": oid, "statusCheckRollup": None}}]}


def node(repo: str, **over: Unpack[PrAnswer]) -> catchup_node.PullRequest:
    """読み終えた PR。over は GitHub の答えの形で渡す（state・既定ブランチ・maintainerCanModify などの既定は pr が持つ）。"""
    answer: PrAnswer = {"headRefName": HEAD_REF, "head": head_at(git(repo, "rev-parse", "HEAD")), **over}
    return pr(**answer)


def call(repo: str, n: Optional[catchup_node.Node] = None, num: int = NUM) -> tuple[str, Optional[str]]:
    """戻り値は (見出しの行, 居るブランチ名 or None)。"""
    lines, on = catchup_switch.switch_branch(REPO, num, n if n is not None else node(repo), cwd=repo)
    return "\n".join(lines), on


def current(repo: str) -> str:
    return git(repo, "branch", "--show-current")


def heads(repo: str) -> list[str]:
    return git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/").splitlines()


class Died(BaseException):
    """処理が途中で落ちたことの代わり。後始末の except に受けられないよう、Exception にしない"""


def instead_of_write(nth: int, act: Callable[[], None]) -> contextlib.AbstractContextManager[None]:
    """追跡先の設定の nth 番目（0 から）の書き込みを、書かずに act に替える。act が落ちなければ、その 1 個だけ書けなかった事になる。"""
    count, real = itertools.count(), localgit.git

    def git_but_one(*args: str, cwd: extcmd.Where = None) -> Optional[str]:
        if args[0] == "config" and args[1].startswith("branch.") and next(count) == nth:
            act()
            return None
        return real(*args, cwd=cwd)
    return swap(localgit, localgit.git)(git_but_one)


def call_dying(repo: str, n: catchup_node.PullRequest, writes: int) -> bool:
    """追跡先の設定を writes 個書いた後、次の 1 個の手前で落ちる切り替え。書く物が残らず最後まで動いたら False。"""
    def die() -> None:
        raise Died
    with instead_of_write(writes, die):
        try:
            call(repo, n)
        except Died:
            return True
    return False


def tracking(repo: str, branch: str) -> tuple[str, ...]:
    """branch の追跡先 (remote, pushRemote, merge)。無い物は空の字。"""
    return tuple(git(repo, "config", "--default", "", "--get", f"branch.{branch}.{k}") for k in ("remote", "pushRemote", "merge"))
