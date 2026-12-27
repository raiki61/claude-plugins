#!/usr/bin/env python3
"""tmproom: 会話の一時の置き場（$CLAUDE_JOB_DIR/tmp）の大きさを測り、本人に知らせるかを決め、知らせる文を作る。
何も消さない（要るかは会話が決める）。いつ測るか・どう届けるかは持たない（待ち受けの wake_room.py が持つ）。ノードも流れも import しない。

2026-12-23 に、部署のサブエージェントが別のリポジトリの古い版を 7 つ丸ごと（各 2 GB）と 1 つを一部だけ取り出し、ディスクの空きが 16 GB から
4.6 GB に減って、ほかの部署 3 つが立てなかった。作った会話には何の知らせも無かった（タスク 917e0a。数と作った者は、その会話の記録で確かめた）。

測り方は定期の走査。Kubernetes の kubelet が emptyDir の量を測る既定の形と同じ（https://kubernetes.io/docs/concepts/storage/ephemeral-storage/ ）。
もう 1 つの形のファイルシステムの project quota は、root の権限と mount の設定が要るので使わない。
"""

from __future__ import annotations

import os
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from smalltypes import RoomKept

GIB = 1024 ** 3
# 知らせる線。2026-12-23 に 84 個の置き場を測ると、大きい順に 1.2 GB・0.9 GB・0.5 GB・0.4 GB で、ほかは 0.3 GB に届かず、ふだんの仕事では
# 鳴らない。部署を立てるときに残す空き（provision.ROOM_RESERVE の 5 GB）の半分より小さいので、1 つの会話が残す空きを食い切る前に鳴る
LINE = 2 * GIB
SHOWN = 3   # 文に並べる大きいフォルダの数
QUIET = 1800   # 前の知らせからこの秒の間は、前に知らせた大きさの倍になったときだけ知らせる（リポジトリの大きい古い版を 1 つずつ取り出しては消す仕事で、版ごとに知らせない）

# 知らせの頭。この文で始まるターンを、待ち受けが人の文と取り違えない印にもする（wake_compact.sent）
# terms: english-begin
HEAD = "works-dispatch, scratch space:"
READ_OLD = ("To read an old version of a repository, do not extract the whole tree: `git show <commit>:<path>` for one file, "
            "`git grep <word> <commit> -- <path>` to search, `git archive <commit> <folder> | tar -x -C <dir>` for only the folder you need. "
            "If a tool needs the whole tree, extract one version at a time and delete it before the next. "
            "Subagents do not see this text; put it in the brief of any that read old versions.")
# terms: english-end


def _bytes(path: str, seen: set[tuple[int, int]]) -> int:
    """ファイルがディスクで使う量。同じ中身を指すハードリンクは 1 度だけ数える（seen）。測る間に消えたか読めなければ 0。"""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if st.st_nlink > 1:
        if (st.st_dev, st.st_ino) in seen:
            return 0
        seen.add((st.st_dev, st.st_ino))
    blocks = getattr(st, "st_blocks", None)   # Windows には無い
    return st.st_size if blocks is None else blocks * 512


def measure(root: str) -> dict[str, int]:
    """root とその下のフォルダごとの、中の全部を足した量 {フォルダ: バイト}。symlink の先は数えない。root が無ければ空。"""
    sizes: dict[str, int] = {}
    seen: set[tuple[int, int]] = set()
    for top, folders, files in os.walk(root, topdown=False):
        sizes[top] = sum(_bytes(os.path.join(top, f), seen) for f in files) + sum(sizes.get(os.path.join(top, d), 0) for d in folders)
    return sizes


def biggest(root: str, sizes: Mapping[str, int]) -> list[tuple[str, int]]:
    """消す物を選べるように並べる、大きいフォルダの [(フォルダ, バイト)]（大きい順に SHOWN 個まで）。1 つの子がほぼ全部を持つ間は
    その中へ降りる（tmp → tmpdir → … の入れ物の名前だけを並べない）。フォルダに入らないファイルが大半なら、その入れ物を 1 つ返す。"""
    children: dict[str, list[tuple[str, int]]] = {}
    for path, size in sizes.items():
        if path != root and size:
            children.setdefault(os.path.dirname(path), []).append((path, size))
    top = root
    while True:
        rows = sorted(children.get(top, []), key=lambda r: (-r[1], r[0]))
        if rows and rows[0][1] >= 0.9 * sizes[top]:
            top = rows[0][0]
            continue
        return rows[:SHOWN] if 2 * sum(s for _, s in rows) >= sizes[top] and rows else [(top, sizes.get(top, 0))]


def judge(size: int, kept: RoomKept, now: float) -> tuple[bool, RoomKept]:
    """今の大きさ size と控え kept（{base, told, at}。まだ知らせていなければ空）から (知らせるか, 残す控え)。told と at は前に知らせた大きさと
    時刻、base は次に比べる大きさ。線 LINE 以上で base の倍になったら知らせる。base の半分より小さく片づいたら base を下げ、次に膨らんだときに
    また知らせるが、前の知らせから QUIET 秒の間は told の倍になるまで待つ。"""
    base, told, at = kept.get("base", 0), kept.get("told", 0), kept.get("at", 0)
    if size >= LINE and size >= 2 * base and (size >= 2 * told or now - at >= QUIET):
        return True, {"base": size, "told": size, "at": now}
    return False, {**kept, "base": size} if 2 * size < base else kept


def note(root: str, sizes: Mapping[str, int], free: int | None) -> str:
    """会話に渡す文。free はそのディスクの空き（バイト。読めなければ None）。部署と窓口の会話だけが読むので英語で書く（ルートの CLAUDE.md の「会話」）。"""
    # terms: english-begin
    rows = "\n".join(f"- {size / GIB:.1f} GB  {path}" for path, size in biggest(root, sizes))
    left = "" if free is None else f" The disk has {free / GIB:.1f} GB free, and other departments cannot start when it runs low."
    return (f"{HEAD} {root} of this conversation now holds {sizes[root] / GIB:.1f} GB.{left} Largest folders:\n{rows}\n"
            "Delete what you no longer need now, including what your subagents left there (nothing is deleted for you; do not delete what a "
            f"running subagent or command still uses). If you need all of it, keep it. {READ_OLD} "
            "Then go back to what you were doing or waiting for. This notice comes again only when the size doubles, or when the area grows back later after a cleanup.")
    # terms: english-end
