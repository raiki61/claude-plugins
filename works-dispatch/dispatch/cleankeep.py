#!/usr/bin/env python3
"""cleankeep: 部署を消す前に残す、会話の一時の置き場の写しと、写しの片付け（古い物・上限を超えた分を消す）。
どの場所を消してよいかの選び方と、場所を消す手は持たない（nodes/clean.py が持ち、ここを読む）。ノードも流れも import しない共有の部品。
nodes/clean.py から分けた。"""

from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import stat
import sys
import time
import typing

from kit import filex
import gitx

if typing.TYPE_CHECKING:
    from taskcore.ids import TalkId
    import types
    from collections.abc import Callable, Sequence
    from gittypes import Git

KEPT_TMP = ("company", "kept-tmp")   # 共通の .git の下の、消した部署の会話の一時の置き場の写し
# 写しの片付け: 写すたびと、--clean --apply のたびと、--tree が期限を過ぎた物を見つけたとき（どちらも sweep_kept）に、KEPT_DAYS 日より古い物と、合計が KEPT_LIMIT を超えた分の古い物を消す（誰も消さず、
# 3 日で claude-plugins に 223MB、my_notes に 132MB 溜まった。2026-10-19）。写しは消した部署の一時のファイルを後で拾うための物で、要るかは
# 数日で分かる。2026-11-28 に my_notes で 3 日で 126 件・1.2 GB になり、VM の / が満杯になった（タスク 96620c）ので、14 日・1 GiB から縮めた
KEPT_DAYS = 7
KEPT_LIMIT = 512 * 1024 * 1024
# 部署の会話の Bash の TMPDIR（役を足すフックが、会話の一時の置き場の下のこの名前のフォルダに向ける。role_hook.put_tmpdir）。TMPDIR に
# 置く物は使い捨ての決まり（mktemp・tempfile・pip・uv の作業の置き場など）なので、写さずに会話と一緒に消す
TMPDIR_NAME = "tmpdir"
# 写さない物: 作り直せる依存と生成物のフォルダと、KEPT_FILE_LIMIT より大きいファイル。部署が残すと書く物（要約・台本・メモ）は小さい。
# 写さなかった物は写しの SKIPPED に並べる（何を残さなかったかを後で見られる）
REBUILT_DIRS = frozenset({".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox"})
KEPT_FILE_LIMIT = 8 * 1024 * 1024
SKIPPED = "SKIPPED.txt"


def tmp_entries(path: str) -> list[str]:
    """会話の一時の置き場の中の名前の並び（無ければ空）。会話の Bash の TMPDIR（TMPDIR_NAME）は写さないので数えない。"""
    try:
        return [n for n in os.listdir(path) if n != TMPDIR_NAME]
    except OSError:
        return []


def _skip_in_tmp(tmp: str) -> tuple[Callable[[str, bool], bool], list[tuple[str, int | None]]]:
    """keep_tmp が写さない物を見分ける skip（copy_over に渡す）。写さなかった物は (置き場からのパス, 大きさか None) で並びに足す。"""
    skipped: list[tuple[str, int | None]] = []

    def skip(path: str, is_dir: bool) -> bool:
        rel = os.path.relpath(path, tmp)
        if is_dir:
            if rel == TMPDIR_NAME:
                skipped.append((rel + "/", None))   # 会話の Bash の TMPDIR。使い捨ての決まりの置き場なので写さないが、並びには出す
                return True
            if os.path.basename(path) in REBUILT_DIRS:
                skipped.append((rel + "/", None))
                return True
            return False
        try:
            size = os.lstat(path).st_size
        except OSError:
            return False   # 読めない物は写す側で OSError にする（黙って飛ばさない）
        if size > KEPT_FILE_LIMIT and stat.S_ISREG(os.lstat(path).st_mode):
            skipped.append((rel, size))
            return True
        return False
    return skip, skipped


def keep_tmp(tmp: str, source: str, session: TalkId, g: Git = gitx) -> tuple[int, str | None]:
    """会話の一時の置き場 tmp に物が在れば <共通の .git>/company/kept-tmp/<会話の id> に写し、(写した数, 写した先) を返す
    （空か無ければ (0, None)）。写せなければ OSError。会話の Bash の TMPDIR（TMPDIR_NAME）と、作り直せる依存のフォルダ（REBUILT_DIRS）と、
    KEPT_FILE_LIMIT より大きいファイルは写さず、写さなかった物を写しの SKIPPED に並べる（写すために満杯に近いディスクへ同じ量を書かない。
    2026-11-28 の VM の / の満杯。タスク 96620c）。"""
    n = len(tmp_entries(tmp))
    if not n:
        return 0, None
    common = g.common_dir(source)
    if not common:
        raise OSError(f"{source} の共通の .git を読めない")
    dest = os.path.join(common, *KEPT_TMP, session)
    skip, skipped = _skip_in_tmp(tmp)
    copy_over(tmp, dest, skip)
    if skipped:
        pathlib.Path(dest, SKIPPED).write_text(
            "写さなかった物（会話の Bash の TMPDIR と、作り直せる依存のフォルダと、" f"{KEPT_FILE_LIMIT // (1024 * 1024)} MiB より大きいファイル）:\n"
            + "".join(f"{rel}\t{'-' if size is None else size}\n" for rel, size in skipped), encoding="utf-8")
    prune_kept(os.path.dirname(dest), time.time(), keep=(dest,))
    return n, dest


def kept_entries(kept: str) -> list[tuple[float, str]]:
    """写しの置き場 kept の (更新の時刻, パス) の古い順。"""
    try:
        names = os.listdir(kept)
    except OSError:
        return []
    got = []
    for n in names:
        p = os.path.join(kept, n)
        try:
            got.append((os.stat(p).st_mtime, p))
        except FileNotFoundError:  # noqa: S112
            continue   # 並べた後に消えた（ほかの片付けが先に消した）
        except OSError as e:
            filex.warn(f"注記: 写しの置き場の {p} の時刻を読めない（{e}）。古さで消すかと --tree の古い物の数から外した")
            continue
    return sorted(got)


def _tree_size(path: str) -> int:
    if not os.path.isdir(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0   # 並べた後に消えたか読めない。大きさの合計から外す
    total = 0
    for top, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(top, f)).st_size
            except FileNotFoundError:  # noqa: S112
                continue   # 歩く間に消えた（消えた物は大きさに入れない）
            except OSError as e:
                filex.warn(f"注記: {os.path.join(top, f)} の大きさを読めない（{e}）。写しの大きさの合計から外した")
                continue
    return total


def old_entries(kept: str, now: float) -> list[str]:
    """写しの置き場 kept の、KEPT_DAYS 日より古い物のパスの並び。"""
    return [p for t, p in kept_entries(kept) if now - t > KEPT_DAYS * 86400]


def prune_kept(kept: str, now: float, keep: Sequence[str] = ()) -> int:
    """写しの置き場 kept から、KEPT_DAYS 日より古い物と、合計が KEPT_LIMIT を超えた分の古い物を消す（keep に挙げた物は残す）。人が置いた
    ファイルも、写しのフォルダと同じ決まりで消す。消した数。消せなかった物は残し、--tree が古い物として出す。"""
    entries = [(t, p, _tree_size(p)) for t, p in kept_entries(kept) if p not in keep]
    total = sum(s for _, _, s in entries) + sum(_tree_size(p) for p in keep)
    gone = 0
    for t, p, size in entries:
        if now - t <= KEPT_DAYS * 86400 and total <= KEPT_LIMIT:
            continue
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):   # 消せなければ残り、下で数えない
                _unlink(p)
        if not os.path.lexists(p):
            gone += 1
            total -= size
    return gone


def sweep_kept(kept: str, now: float) -> int:
    """写していないとき（--clean --apply・--tree）の片付け: prune_kept を、1 日より新しい写しは上限の超えでは消さずに回す（畳んだばかりの
    部署の写しは、claude rm の後に残るただ 1 つの写しなので）。消した数。"""
    return prune_kept(kept, now, keep=tuple(p for t, p in kept_entries(kept) if now - t < 86400))


def _unlink(path: str) -> None:
    """ファイルを消す。Windows は読み取り専用のファイルを消せない（WinError 5。POSIX はフォルダの権限で決まる）ので、書ける印に
    してから消し直す。"""
    try:
        os.unlink(path)
    except PermissionError:
        if os.name != "nt":
            raise
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)


def _again_writable(func: Callable[[str], object], path: str, err: BaseException | tuple[type[BaseException], BaseException, types.TracebackType]) -> None:
    """shutil.rmtree の失敗の受け口（err は 3.12 からの onexc なら例外、前の onerror なら sys.exc_info の組）: 読み取り専用で
    消せなかった物を、書ける印にしてから消し直す（_unlink と同じ訳。使用中で消せない物は、消し直しでもう一度 PermissionError になって止まる）。"""
    err = err[1] if isinstance(err, tuple) else err
    if os.name != "nt" or not isinstance(err, PermissionError):
        raise err
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _copy_entry(s: str, d: str) -> None:
    """ファイル・リンク・パイプ 1 つを s から d へ写す。d に前の回の物が在れば先に消す（フォルダは読み取り専用でも消す）。"""
    mode = os.lstat(s).st_mode
    if os.path.isdir(d) and not os.path.islink(d):
        handler: dict[str, typing.Any] = {"onexc" if sys.version_info >= (3, 12) else "onerror": _again_writable}   # 引数の名前が版で違う
        shutil.rmtree(d, **handler)
    elif os.path.lexists(d):
        _unlink(d)
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(s), d)
    elif stat.S_ISFIFO(mode):
        os.mkfifo(d, stat.S_IMODE(mode))
    else:
        shutil.copy2(s, d)


def copy_over(src: str, dest: str, skip: Callable[[str, bool], bool] | None = None) -> None:
    """src の木を dest に写す。前の回が途中で止まって dest に写しが残っていても、打ち直せば写し終える: 写し先に在る物は
    消してから写し直す（git の objects は読み取り専用で写るので、上に書けず Errno 13 になる。前の回が写したシンボリックリンクは、
    在ると作れず Errno 17 になる。2026-10-17 の --retire 点検で 701 件と 5 件）。写し先の同じ名前の物が、写し元と種類が違えば
    （ファイルとフォルダ、リンクとフォルダ）、それも消す（リンクを辿って外へ書かない）。フォルダの権限は写さない（読み取り専用の
    フォルダに写すと、次の回が中に書けない）。名前付きパイプ（FIFO）は中身を持たないので、同じ名前のパイプを作り直す（同じ日の
    点検の置き場に 9 個在った）。読めないフォルダやソケットなど、写せない物が有れば OSError（読めないフォルダを飛ばさない）。
    skip(パス, フォルダか) が真の物は写さない（フォルダなら中も辿らない）。写し先に前の回の同じ物が在っても消さない。"""
    def stop(e: OSError) -> None:
        raise e
    for root, dirs, files in os.walk(src, onerror=stop):
        here = os.path.join(dest, os.path.relpath(root, src))
        if os.path.islink(here) or (os.path.lexists(here) and not os.path.isdir(here)):
            _unlink(here)
        os.makedirs(here, exist_ok=True)
        if skip:
            dirs[:] = [n for n in dirs if os.path.islink(os.path.join(root, n)) or not skip(os.path.join(root, n), True)]
        for name in dirs + files:
            s = os.path.join(root, name)
            if stat.S_ISDIR(os.lstat(s).st_mode) or (skip and name in files and skip(s, False)):
                continue
            _copy_entry(s, os.path.join(here, name))

