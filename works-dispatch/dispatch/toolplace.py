"""機械窓口のツール（--call と合図）を走らせる場所を、同時に走る本数とディスクの空きで絞って作る。calls.py の下の段で、場所そのものの
作り方と消し方は nodes/tools.py（place・settle・sweep）が、並ぶ列は nodes/landqueue.py が持つ。

場所はメインブランチの中身を全部出した worktree なので大きく（2026-12-23 の my_notes で約 0.7 GB）、ツールは通信を待つ間もずっと場所を持つ。前は呼びの数だけ
作り、2026-12-23 に my_notes の写しのツールが 23 本並んで、145 GB のディスクの空きが 0 になった（タスク 59ec24）。
- ツール（名前ごと）に、同時に走る本数の枠（PARALLEL）を置く。枠が空くまでの待ちは、申し出た順に 1 本ずつ通す列（landqueue.turn）に並ぶ。
  ほかのツールの枠と列は別なので、1 つのツールが混んでも、ほかのツールは待たない。
- 要るフォルダを会社の形の paths に書いたツールは、場所にそのフォルダだけを出し、本数の枠を取らない。my_notes の写しは、長い取得の間は
  ツールのコードと来歴しか要らず（全部のファイルが要るのは、メインブランチへ入れる列の先頭の 1 本だけ）、それだけなら場所は約 32 MB で
  （2026-12-23）、何本並んでも全部を出した場所は 1 つで済む。枠は、全部を出すツールのためだけに在る。
- 列の先頭が枠を取り、ディスクの空きを確かめてから場所を作り、作り終えたら列を次に渡す。空きの確かめと場所を作るのが 1 本ずつになり、
  同じツールの呼びが同じ空きを当てにしない。
- 待つ間は場所を作らない。待つ長さに上限は置かない（期限を足さない決まり D5）。待っていることは標準エラーに出す。
- 枠と列はファイルのロック（flock・msvcrt.locking）なので、持つ処理が落ちれば OS が外す。落ちた処理の場所は、同じ会社で次に
  場所を作るときと、空きが足りずに待つ間に sweep が消す（Windows では処理が居るかを確かめないので消さない。procx.alive）。
- 場所は使い回さず、呼びごとに作って消す（2026-12-23 に my_notes で測ると、作るのに 3.2 秒・消すのに 0.7 秒で、ツールの走る 5〜20 分に
  比べて小さい。使い回すと、前の呼びの書きかけや残った処理が次の呼びに混じりうる）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import sys
import time
import typing

from kit import filex
from nodes import landqueue, provision, tools

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Iterator
    from companytypes import Tool
    from wiring import Ports

FOLDER = "tool-turns"   # 共通の .git の company/ の下の、枠と列の置き場（ツールごとに tool-<ツールの名前>）
# 同じツールが同時に走る本数の上限。2026-12-23 の my_notes の写し 109 本の始まりと長さで計算すると、10 本なら待ちと走りの和が全部 30 分
# （写しを呼ぶ my_notes の research_search.py が終わりを待つ長さ）に収まり、8 本では 3 本、6 本では 16 本が超える
PARALLEL = 10
# 場所を作った後に残す空き。部署を立てるときの残し（provision.ROOM_RESERVE）は部署が後から足す依存や build の分なので、足さないツールには
# 大きすぎる。Jenkins がノードを外す空きの既定（1GiB。AbstractDiskSpaceMonitor）に合わせる
RESERVE = provision.GIB
POLL = 1.0        # 枠の空きを見直す間（秒）
ROOM_POLL = 5.0   # ディスクの空きを見直す間（秒）


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


@dataclasses.dataclass(frozen=True)
class Wait:
    """順番と空きの待ち方。待っている訳を 1 行で出す say と、次に見直すまで眠る sleep。どの待ちも、訳を 1 度出してから眠って見直す。"""
    say: Callable[[str], object] = _say
    sleep: Callable[[float], object] = time.sleep


@contextlib.contextmanager
def place(root: str, inbox: InboxDir, tool: Tool, ports: Ports, wait: Wait = Wait()) -> Iterator[tuple[str, str | None]]:
    """tools.place と同じ (場所, 注記) を、枠とディスクの空きが取れてから渡す。inbox は会社の受信箱（置き場をその隣に置く）。
    tool はツールの定義（会社の形の [[roles.tools]]）で、名前 name と paths を見る。
    paths（ツールが要ると書いたフォルダ）が在れば、場所にはそれだけを出し、本数の枠は取らない。
    抜けると、場所を消してから枠を空ける。書く口（枠と列のファイル・一時の worktree）。"""
    folder = os.path.join(os.path.dirname(inbox), FOLDER, f"tool-{tool['name']}")
    with contextlib.ExitStack() as held:
        with landqueue.turn(os.path.join(folder, "queue"), say=wait.say, sleep=wait.sleep,
                            what=f"ツール {tool['name']} を走らせる順番の列"):
            if not tool["paths"]:
                _take_slot(held, folder, tool["name"], wait)
            _wait_room(root, tool, ports, wait)
            got = held.enter_context(tools.place(root, ports.git, paths=tool["paths"]))   # 既定のブランチの先頭は、待ち終えた今の物を読む
        yield got


def _take_slot(held: contextlib.ExitStack[bool | None], folder: str, tool_name: str, wait: Wait) -> None:
    """枠を 1 つ取り、held に積む（held が抜けるときに空く）。全部埋まっていれば、空くまで待つ。"""
    told = False
    while True:
        for i in range(PARALLEL):
            with contextlib.ExitStack() as one:
                if one.enter_context(filex.lock(os.path.join(folder, f"slot-{i}{filex.LOCK_SUFFIX}"), wait=False)):
                    held.enter_context(one.pop_all())
                    return
        if not told:
            wait.say(f"ツール {tool_name} は同時に {PARALLEL} 本まで走る。{PARALLEL} 本が走っているので、1 本終わるのを待つ（次に走るのはこの呼び）")
            told = True
        wait.sleep(POLL)


def _wait_room(root: str, tool: Tool, ports: Ports, wait: Wait) -> None:
    """場所を作っても RESERVE が残るだけの空きが在るまで待つ。空きを読めなければ待たない。足りない間は、落ちた処理の残した場所を消してみる。"""
    ref = ports.git.origin_head(root)
    if not ref:
        return   # 場所を作らず、代表の clone で走らせる（tools.place）
    base = tools.base()
    os.makedirs(base, exist_ok=True)
    checkout = ports.git.tree_bytes(root, ref, paths=tool["paths"])
    need = RESERVE + (provision.ROOM_FALLBACK if checkout is None else checkout)
    told = False
    while True:
        free = ports.free_bytes([base])
        if free is None or free >= need:
            return
        tools.sweep(root, ports.git)
        if not told:
            wait.say(f"ツール {tool['name']} を走らせる場所を作るディスクの空きが足りない（{provision.room_text(free, need)}）。空くのを待つ"
                     "（空けるなら dispatch.py --clean --apply で、畳める部署と作業場を片付ける）")
            told = True
        wait.sleep(ROOM_POLL)
