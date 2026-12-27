#!/usr/bin/env python3
"""landrebase ノード: 部署のブランチをメインブランチの上へリベースする git の手（ぶつかりの機械での解決を含む）と、リベースを頼む文を持つ。外に書く。

持つのは、部署の場所のリベース（auto_rebase）・束の重ねる段（stack_one・drop_to）・受け取り（adopt）・その下の replay・変更の記録のぶつかりの解決。
決まりを読む・ゲートに出す・メインブランチへ入れるのは land.py、点検の文は landcheck.py。入口の --land（landing.py・landplace.py・landbatch.py）が呼ぶ。
"""

from __future__ import annotations

import os
import pathlib
import typing

if typing.TYPE_CHECKING:
    from landtypes import MoveStep
    from batchtypes import BatchRow
    from collections.abc import Callable
    from gittypes import Git


def rebase_text(branch: str, main: str) -> str:
    return (f"メインブランチ {main} が先に進んだので、ブランチ {branch} を入れられなかった。{branch} を origin/{main} の上にリベースし（rebase）、"
            "push し直して、--land を打ち直す。")


UNRELEASED = "## [Unreleased]"   # 変更の記録（Keep a Changelog の形）の、まだ版に入れていないセクションの見出し


def resolve_changelog(path: str) -> bool:
    """変更の記録（名前が CHANGELOG.md）のぶつかりを、どれも Unreleased のセクションの頭で起きた物なら解いて書き直し、True。
    リベースの途中のぶつかりの印は、<<<<<<< の側がリベースする先（メインブランチと、もうリベースした commit）、>>>>>>> の側が今リベースする commit。
    部署が版の見出しを作らない会社（部署は Unreleased の下に書き足すだけの会社）では、
    部署の側の書き足しはいつも Unreleased の頭に在り、メインブランチの側はそこへほかの部署の書き足しを入れた。解き方は、部署の側の書き足しを Unreleased のすぐ下に、メインブランチの側を
    その後に置く（2026-10-17 に手で 3 度解いた形）。ほかの所のぶつかり・ほかのファイルは解かない（False。部署の会話に頼む）。"""
    if os.path.basename(path) != "CHANGELOG.md":
        return False
    try:
        lines = pathlib.Path(path).read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        return False
    out: list[str] = []
    i, solved = 0, False
    while i < len(lines):
        if not lines[i].startswith("<<<<<<< "):
            out.append(lines[i])
            i += 1
            continue
        got = _solve_block(lines, i, out)
        if got is None:
            return False
        out, i, solved = got + (True,)
    if not solved:
        return False
    pathlib.Path(path).write_text("\n".join(out), encoding="utf-8")
    return True


def _solve_block(lines: list[str], i: int, out: list[str]) -> tuple[list[str], int] | None:
    """lines[i] から始まるぶつかり 1 つを、Unreleased の頭の物なら解く。(解いた後の out, ぶつかりの次の行) か、解けなければ None。"""
    before = [x for x in out if x.strip()]
    if not before or before[-1].strip() != UNRELEASED:
        return None
    try:
        mid = next(j for j in range(i + 1, len(lines)) if lines[j] == "=======")
        end = next(j for j in range(mid + 1, len(lines)) if lines[j].startswith(">>>>>>> "))
    except StopIteration:
        return None
    ours = lines[i + 1:mid]
    if any(x.startswith("## [") for x in lines[mid + 1:end]):
        return None   # 部署の側に版の見出しが在る（版の見出しを書く会社）。ほかの部署の書き足しを部署の版に入れない
    base = next((j for j in range(i + 1, mid) if lines[j].startswith("||||||| ")), None)   # diff3 の形なら共通の祖先を外す
    if base is not None:
        ours = lines[i + 1:base]
    theirs = lines[mid + 1:end]
    while theirs and not theirs[-1].strip():
        theirs.pop()
    return out + theirs + [""] + ours, end + 1


def replay(place: str, start: Callable[[], tuple[bool, list[str]]], g: Git) -> tuple[str | None, list[str]]:
    """place で start（rebase を始める関数。(進んだか, 解けていないファイル)）を呼び、ぶつかりを機械で解いて最後まで続ける。(写した後の HEAD か
    None, 解けなかったファイルの並び)。ぶつかりは、git rerere が前の解き方で解いた物と、変更の記録の Unreleased の頭の物（resolve_changelog）
    だけを解く。ほかが残れば rebase をやめて始める前の HEAD に戻す。部署の場所のリベース（auto_rebase）・束の重ねる段（stack_one）・
    受け取り（adopt）が使う（束の設計 12.4）。写す物が無くて HEAD が動かなくても誤りにしない（呼ぶ側が見る）。"""
    try:
        ok, files = start()
        while not ok:
            left = [f for f in files if not resolve_changelog(os.path.join(place, f))]
            if left:
                g.rebase_abort(place)
                return None, left
            for f in files:
                g.add_path(place, f)
            before = g.rev(place, "HEAD")
            ok, files = g.rebase_continue(place)
            if not ok and not files and g.rev(place, "HEAD") == before:
                g.rebase_abort(place)   # 解けていないファイルが無いのに進まない（空になった commit など）。人に任せる
                return None, ["（git rebase --continue が進まない）"]
    except (g.GitError, OSError) as e:
        if g.rebasing(place):
            g.rebase_abort(place)   # 途中のまま残さない
        return None, [f"（{e}）"]
    return g.rev(place, "HEAD"), []


def _push_branch(place: str, branch: str, new: str, g: Git) -> list[str]:
    """origin の部署のブランチを new にする（無ければ作る）。期待値は今の origin の値。出せなければ注記の並び。"""
    try:
        g.push_rebased(place, branch, g.remote_rev(place, branch) or "", new)
    except g.GitError as e:
        return [f"origin の {branch} は出せなかった（{e}）"]
    return []


def auto_rebase(place: str, branch: str, base: str, g: Git) -> tuple[str | None, list[str]]:
    """部署の場所で、ブランチをメインブランチ base の上に git でリベースし（replay）、origin の部署のブランチもリベースした物にする。(リベースした頭の commit か None,
    並び)。並びは、リベースできなければ解けなかったファイル、リベースできたら注記（origin に出せなかったなど）。ほかが残ればリベースをやめて
    元のブランチに戻す（部署の会話に頼む）。"""
    old = g.rev(place, "HEAD")
    new, left = replay(place, lambda: g.rebase(place, base), g)
    if new is None:
        return None, left
    if new == old:
        return None, ["（リベースしてもブランチが動かない）"]
    # origin の部署のブランチもリベースした物にする。メインブランチへ入れるのには要らないので、出せなくてもリベースは使う
    return new, _push_branch(place, branch, new, g)


def stack_one(stage: str, top: str, fork: str, tip: str, g: Git) -> tuple[str | None, list[str]]:
    """束の重ねる段（束の設計 4.3）: 一時の場所 stage（ブランチに乗らない HEAD が top に居る）で、分かれ目 fork から部署のブランチの先頭 tip
    までの commit を top の上へ写す。(写した後の先頭か None, 解けなかったファイル)。写せなければ stage は top に戻っている。"""
    return replay(stage, lambda: g.rebase_onto(stage, top, fork, tip), g)


def drop_to(stage: str, sha: str, g: Git) -> None:
    """一時の場所を前の先頭 sha へ戻す（重ねた部署を束から外す）。"""
    g.detach(stage, sha)


def adopt(place: str, branch: str, row: BatchRow, step: MoveStep, g: Git) -> tuple[str | None, list[str]]:
    """受け取りの git の手（束の設計 8.2）。部署の場所 place でだけ打つ。step が reset なら部署のブランチを写しへ替え（git reset --keep。重なる
    書きかけが有れば GitError）、onto なら束の後に足した commit を写しの上へ移す。どちらも origin の部署のブランチも替える（断られれば注記）。
    (受け取った後の HEAD か None, 並び)。並びは、移せなければ解けなかったファイル、移せたら注記。"""
    new: str | None
    if step == "reset":
        g.reset_to(place, row["stacked"])
        new = row["stacked"]
    else:
        new, left = replay(place, lambda: g.rebase_onto(place, row["stacked"], row["original"]), g)
        if new is None:
            return None, left
    return new, _push_branch(place, branch, new, g)

