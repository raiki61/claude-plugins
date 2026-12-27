"""git の口の土台。外のコマンドの既定の起動・エラー・git を打つ最小の部品を持つ。

gitx.py（口そのもの）・gitattrs.py・gitland.py が使う。git の操作そのもの〔ブランチや commit を読む・書く〕はここに置かない。
"""

from __future__ import annotations

import typing
from kit import cmdrun

if typing.TYPE_CHECKING:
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
    p = runner(argv)
    if p.returncode != 0:
        raise GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def is_ancestor(cwd: str, a: str, b: str, runner: Runner = default_runner) -> bool:
    """a が b の祖先（同じ commit も含む）か。読めなければ偽。"""
    return runner(["git", "-C", cwd, "merge-base", "--is-ancestor", a, b]).returncode == 0


def rev(cwd: str, ref: str, runner: Runner = default_runner) -> str | None:
    """ref の commit。無ければ None。"""
    return run_git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner) or None
