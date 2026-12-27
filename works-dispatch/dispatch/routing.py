"""コマンドの振り分けの約束。コマンドの口（*cmds.py。--move なら movecmds.py）は、1 つの口に関わる物を 1 本に持つ: 引数の定義（options*。引数の表に
足す）と、段（引数 a と口の束 ports を受け、一緒に使えない引数を止めるか、受け持つ入口を回して終了の値を返す。受け持たなければ NEXT を返す）。
どの順に並べるかは dispatch.py の OPTIONS（--help に並ぶ順）と STAGES（止める順と回す順）だけが持つ。
引数の説明（--help）に出る値のうち、流れの部品に置くと説明を組むだけで流れを読んでしまう物（BOARD_PORT・TOKEN_SCOPES）もここに置く。"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable
    from wiring import Ports

# 段が返す「この段の入口ではないので、次の段へ」の印。入口の関数は None も返しうる（そのまま終了の値 0 になる）ので、None と分ける
NEXT = object()
BOARD_PORT = 8790   # --board が待ち受けるポート（--port を省いたとき）
TOKEN_SCOPES = ("read", "ask", "owner")   # API のトークンの範囲（--scope。意味は api_tokens.SCOPES）


def refused(why: object) -> int:
    """止めた訳を出し、終了の値 2 を返す。"""
    print(f"止めた: {why}")
    return 2


def checked(why: str | None) -> object:
    """止める訳 why が在れば止め（refused）、無ければ次の段へ進む（NEXT）。"""
    return refused(why) if why else NEXT


def first_taken(stages: Iterable[Callable[[argparse.Namespace, Ports], object]], a: argparse.Namespace, ports: Ports) -> object:
    """段を順に回し、初めに受け持った段の終了の値を返す。どの段も受け持たなければ NEXT。"""
    for stage in stages:
        rc = stage(a, ports)
        if rc is not NEXT:
            return rc
    return NEXT
