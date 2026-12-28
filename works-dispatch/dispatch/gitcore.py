"""git の口の土台。外のコマンドの既定の起動・エラー・git を打つ最小の部品を持つ。

gitx.py（口そのもの）・gitattrs.py・gitland.py が使う。git の操作そのもの〔ブランチや commit を読む・書く〕はここに置かない。
"""

from __future__ import annotations

import typing
from kit import cmdrun

if typing.TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence
    from kit.cmdrun import Runner

default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


GitDir = typing.NewType("GitDir", str)   # worktree の .git の置き場のパス（gitx.git_dir。作業場のパスとは別の物）


class GitError(Exception):
    pass


class AttrError(GitError):
    """git の設定に入れた属性の値（JSON）が読めない。書き足す道は、読めないまま空として上書きせずに止める。"""


def run_git(cwd: str, args: Sequence[str], runner: Runner) -> str | None:
    p = runner(["git", "-C", cwd, *args])
    return p.stdout.strip() if p.returncode == 0 else None


def must(argv: Sequence[str], runner: Runner) -> str:
    return _done(argv, runner(argv))


def must_past_records(argv: Sequence[str], runner: Runner) -> str:
    """past_records で打ち、だめなら GitError。"""
    return _done(argv, past_records(argv, runner))


def _done(argv: Sequence[str], p: subprocess.CompletedProcess[str]) -> str:
    if p.returncode != 0:
        raise GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


RECORDS = ".git/worktrees/"   # git が worktree ごとの記録を置く所。読めない記録を断る git の文は、このパスを名指す（文は利用者の言葉に訳されるが、パスは替わらない）
READS = 5                     # 記録が消えるのに当たったコマンドを打つ回数の上限（初めの 1 回を入れる）


def past_records(argv: Sequence[str], runner: Runner) -> subprocess.CompletedProcess[str]:
    """リポジトリの worktree の記録（RECORDS）を全部読む git のコマンドを打つ。worktree list・add・remove と fetch・branch -D は、これで打つ。

    git は記録のファイルが在るのを見てから開くので、その間にほかの処理が記録を消すと、自分と関わりの無い worktree でも読めずに落ちる
    （setup.c の get_common_dir_noenv の「failed to read …/commondir」。https://github.com/git/git/blob/master/setup.c ）。読むのは何かを変える前なので、
    同じコマンドを打ち直せば済む。ロックで順に打たないのは、同じ記録を herdr や Claude Code の打つ git も消し、それはこちらのロックを
    待たないため。何度打っても読めない記録（壊れた物）は、最後の答えを返す。"""
    for _ in range(READS - 1):
        p = runner(argv)
        if p.returncode == 0 or RECORDS not in p.stderr:
            return p
    return runner(argv)


def list_argv(source: str) -> list[str]:
    return ["git", "-C", source, "worktree", "list", "--porcelain"]


def worktree_list(source: str, runner: Runner) -> str:
    """git worktree list --porcelain の字。読めなければ空の字。"""
    p = past_records(list_argv(source), runner)
    return p.stdout.strip() if p.returncode == 0 else ""


def is_ancestor(cwd: str, a: str, b: str, runner: Runner = default_runner) -> bool:
    """a が b の祖先（同じ commit も含む）か。読めなければ偽。"""
    return runner(["git", "-C", cwd, "merge-base", "--is-ancestor", a, b]).returncode == 0


def rev(cwd: str, ref: str, runner: Runner = default_runner) -> str | None:
    """ref の commit。無ければ None。"""
    return run_git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner) or None
