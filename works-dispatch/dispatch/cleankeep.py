#!/usr/bin/env python3
"""cleankeep: 場所や部署を消す前に残す物の写し（会話の一時の置き場と graphloops の盤面）と、写しの片付け（古い物・上限を超えた分を消す）。
どの場所を消してよいかの選び方と、場所を消す手は持たない（nodes/clean.py が持ち、ここを読む）。ノードも流れも import しない共有の部品。
nodes/clean.py から分けた。"""

import os
import pathlib
import shutil
import stat
import sys
import time

import filex
import gitx

KEPT_TMP = ("company", "kept-tmp")   # 共通の .git の下の、消した部署の会話の一時の置き場の写し
# 写しの片付け: 写すたびと --clean --apply のたびに、KEPT_DAYS 日より古い物と、合計が KEPT_LIMIT を超えた分の古い物を消す（誰も消さず、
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
BOARDS = "graphloops"   # graphloops が linked worktree の git の置き場（.git/worktrees/<名前>）に作る、run の記録（盤面）の置き場
BOARDS_ARCHIVE = ("graphloops", "boards-archive")   # 共通の .git の下の、消した場所の盤面の写し（graphloops の replay_boards.py と quality-ledger.py が読む）
ARCHIVED = ".works-dispatch-archived"   # 写しに works-dispatch が置く印。片付けは印の有る写しだけを消し、手で写した物には触らない
# 盤面の写しの片付け: 写すたびに、印の有る写しの合計が ARCHIVE_LIMIT を超えた分の古い物を消す（年齢では消さない。写しは盤面の再生と
# engine の版ごとの質の数に使うので、古い版の盤面ほど要る。盤面 1 つは 1〜7 MB〔graphloops の engine/commands.py の測り〕で、2 GiB で数百本）
ARCHIVE_LIMIT = 2 * 1024 * 1024 * 1024


def tmp_entries(path):
    """会話の一時の置き場の中の名前の並び（無ければ空）。会話の Bash の TMPDIR（TMPDIR_NAME）は写さないので数えない。"""
    try:
        return [n for n in os.listdir(path) if n != TMPDIR_NAME]
    except OSError:
        return []


def _skip_in_tmp(tmp):
    """keep_tmp が写さない物を見分ける skip（copy_over に渡す）。写さなかった物は (置き場からのパス, 大きさか None) で並びに足す。"""
    skipped = []

    def skip(path, is_dir):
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


def keep_tmp(tmp, source, session, g=gitx):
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


def kept_entries(kept):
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


def _tree_size(path):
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


def prune_kept(kept, now, keep=(), days=None, limit=None, listed=kept_entries):
    """写しの置き場 kept から、days 日（既定は KEPT_DAYS。0 なら年齢では消さない）より古い物と、合計が limit（既定は KEPT_LIMIT）を
    超えた分の古い物を消す（keep に挙げた物は残す）。並べるのは listed（既定は置き場の中の全部）。消した数。消せなかった物は残し、
    --tree が古い物か大きさの超えとして出す。"""
    days = KEPT_DAYS if days is None else days
    limit = KEPT_LIMIT if limit is None else limit
    entries = [(t, p, _tree_size(p)) for t, p in listed(kept) if p not in keep]
    total = sum(s for _, _, s in entries) + sum(_tree_size(p) for p in keep)
    gone = 0
    for t, p, size in entries:
        if (not days or now - t <= days * 86400) and total <= limit:
            continue
        shutil.rmtree(p, ignore_errors=True)
        if not os.path.exists(p):
            gone += 1
            total -= size
    return gone


def archived_entries(archive):
    """盤面の写しの置き場 archive のうち、works-dispatch が写した物（印 ARCHIVED が有る）の (印の更新の時刻, パス) の古い順。"""
    try:
        names = os.listdir(archive)
    except OSError:
        return []
    got = []
    for n in names:
        p = os.path.join(archive, n)
        try:
            got.append((os.stat(os.path.join(p, ARCHIVED)).st_mtime, p))
        except OSError:   # noqa: S112 印が無い物は手で写した物（INDEX.md などのファイルも）。片付けの外に置く
            continue
    return sorted(got)


def archived_size(archive):
    """盤面の写しの置き場 archive のうち、works-dispatch が写した物の合計の大きさ。写したときに印へ書いた大きさを足す（--tree が
    打つたびに数百本の盤面を辿らない）。印の中身が読めなければ、その写しだけ辿って測る。"""
    total = 0
    for _, p in archived_entries(archive):
        try:
            total += int(pathlib.Path(p, ARCHIVED).read_text(encoding="utf-8"))
        except (OSError, ValueError):   # 印の中身が無い・壊れている。辿って測る
            total += _tree_size(p)
    return total


def boards_of(path, g=gitx):
    """場所 path（元の clone の linked worktree）の git の置き場に在る graphloops の盤面の置き場と、写す先の組 (盤面, 写す先)。
    無ければ None。写す先は <共通の .git>/graphloops/boards-archive/<git の置き場の名前>/graphloops で、graphloops の init と status が
    出す写し方と同じ先（手で写した物と同じ名前なら、その上に写す。印は付けないので片付けの外のまま）。"""
    here, common = g.git_dir(path), g.common_dir(path)
    if not here or not common or os.path.realpath(here) == os.path.realpath(common):
        return None
    boards = os.path.join(here, BOARDS)
    if not os.path.isdir(boards):
        return None
    return boards, os.path.join(common, *BOARDS_ARCHIVE, os.path.basename(here), BOARDS)


def keep_boards(path, g=gitx):
    """場所 path の git の置き場に graphloops の盤面（graphloops/）が在れば、git worktree remove が一緒に消す前に共通の .git の
    boards-archive へ写し、写した先を返す（無ければ None）。写せなければ OSError。graphloops は works-dispatch の無いリポジトリでも
    動くので、消す側のこちらが写す（2026-10-19、タスク番号 5f414f）。写すたびに印の有る写しを ARCHIVE_LIMIT に収める（標準の決まり 5）。"""
    got = boards_of(path, g)
    if not got:
        return None
    boards, dest = got
    top = os.path.dirname(dest)
    mine = not os.path.lexists(top) or os.path.exists(os.path.join(top, ARCHIVED))   # 手で写した物には印を足さない
    copy_over(boards, dest)
    if mine:
        pathlib.Path(top, ARCHIVED).write_text(str(_tree_size(top)), encoding="utf-8")   # 大きさは archived_size が読む
    prune_kept(os.path.dirname(top), time.time(), keep=(top,) if mine else (), days=0, limit=ARCHIVE_LIMIT, listed=archived_entries)
    return dest


def _unlink(path):
    """ファイルを消す。Windows は読み取り専用のファイルを消せない（WinError 5。POSIX はフォルダの権限で決まる）ので、書ける印に
    してから消し直す。"""
    try:
        os.unlink(path)
    except PermissionError:
        if os.name != "nt":
            raise
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)


def _again_writable(func, path, err):
    """shutil.rmtree の失敗の受け口（err は 3.12 からの onexc なら例外、前の onerror なら sys.exc_info の組）: 読み取り専用で
    消せなかった物を、書ける印にしてから消し直す（_unlink と同じ訳。使用中で消せない物は、消し直しでもう一度 PermissionError になって止まる）。"""
    err = err[1] if isinstance(err, tuple) else err
    if os.name != "nt" or not isinstance(err, PermissionError):
        raise err
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _copy_entry(s, d):
    """ファイル・リンク・パイプ 1 つを s から d へ写す。d に前の回の物が在れば先に消す（フォルダは読み取り専用でも消す）。"""
    mode = os.lstat(s).st_mode
    if os.path.isdir(d) and not os.path.islink(d):
        shutil.rmtree(d, **{"onexc" if sys.version_info >= (3, 12) else "onerror": _again_writable})
    elif os.path.lexists(d):
        _unlink(d)
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(s), d)
    elif stat.S_ISFIFO(mode):
        os.mkfifo(d, stat.S_IMODE(mode))
    else:
        shutil.copy2(s, d)


def copy_over(src, dest, skip=None):
    """src の木を dest に写す。前の回が途中で止まって dest に写しが残っていても、打ち直せば写し終える: 写し先に在る物は
    消してから写し直す（git の objects は読み取り専用で写るので、上に書けず Errno 13 になる。前の回が写したシンボリックリンクは、
    在ると作れず Errno 17 になる。2026-10-17 の --retire 点検で 701 件と 5 件）。写し先の同じ名前の物が、写し元と種類が違えば
    （ファイルとフォルダ、リンクとフォルダ）、それも消す（リンクを辿って外へ書かない）。フォルダの権限は写さない（読み取り専用の
    フォルダに写すと、次の回が中に書けない）。名前付きパイプ（FIFO）は中身を持たないので、同じ名前のパイプを作り直す（同じ日の
    点検の置き場に 9 個在った）。読めないフォルダやソケットなど、写せない物が有れば OSError（読めないフォルダを飛ばさない）。
    skip(パス, フォルダか) が真の物は写さない（フォルダなら中も辿らない）。写し先に前の回の同じ物が在っても消さない。"""
    def stop(e):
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

