"""部署の成果を PR で渡す道（取り込み方 pr の --land）: PR を人に渡す前の確かめを走らせ、部署のブランチを origin に出して PR を出す。
並べる順は landing.py が持つ。
"""

from __future__ import annotations

import typing

import prcheck
from nodes import land

if typing.TYPE_CHECKING:
    import landing


def offer(run: landing.Run, head: str) -> int:
    """確かめが通れば PR を出す（開いていれば push だけ）。終了の値。"""
    dept, main_ = run.dept, run.shape.main
    if not _checked(run, head):
        return 1
    url, how, onto = land.offer_pr(dept.source, dept.work_branch, main_, run.outer.ports.git, run.shape.hub)
    match how:
        case "stacked":
            print(land.stacked_text(dept.work_branch, url, onto, main_))
            return 1
        case "made":
            print(f"PR を出した: {url}")
        case "reused":
            print(f"PR は既に開いているので、ブランチを push しただけ: {url}")
        case never:
            typing.assert_never(never)
    return 0


def foresee(run: landing.Run, head: str) -> int:
    """空打ち（--dry-run）で、する事を文にして出す。PR を人に渡す前の確かめが通らなければ、本当の流れと同じく止めて 1。"""
    if not _checked(run, head):
        return 1
    print(f"する事: 部署のブランチ {run.dept.work_branch}（{head[:7]}）を origin に push し、メインブランチ {run.shape.main} への PR を出す"
          "（開いた PR が既に在れば push だけ。マージ先がメインブランチでない開いた PR しか無ければ、push だけして PR は出さずに止める）")
    return 0


def _checked(run: landing.Run, head: str) -> bool:
    """PR を出す（か push する）前に、会社の形の pr_check を走らせる（prcheck.py）。書いていなければ何もせずに真。
    通れば結果を出して真、通らなければ止めた訳と出力の終わりを出して偽。"""
    command = run.shape.rules["pr_check"]
    if not command:
        return True
    ok, said = prcheck.result(command, run.dept.path, f"origin/{run.shape.main}", head, run.outer.checker)
    print(f"{prcheck.ITEM}: {said}" if ok else f"止めた: PR を人に渡す前の確かめが通らないので、PR を出さない・push しない\n{said}")
    return ok
