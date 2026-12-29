"""メインブランチに入れた後に、会社の形の [[land.after]] に書いたツールを順に呼ぶ合図（fire）。--land が push し終えた後に呼ぶ。どの並びを・
どの依頼元で呼ぶかを持つ。1 本のツールの走らせ方と、片づかない仕事の回し方は calls.py（invoke）。

calls.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import os
import typing

import calls
import config
import deptattrs
import autoask
from nodes import role, tree

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from companytypes import AfterCall


WORKS_LAND_MEMBERS = "WORKS_LAND_MEMBERS"   # 束の合図でツールに渡す、束の部署の名前の並び（改行で区切る。束の設計 9）


def fire(after: Sequence[AfterCall], root: str, asks: autoask.AutoAsk, attrs: deptattrs.Attrs, members: Sequence[deptattrs.Attrs] = ()) -> list[str]:
    """--land の合図: メインブランチに入れた後に [[land.after]] のツールを順に呼ぶ。出す行の並び（終了の値は --land に響かせない）。
    root は代表の clone のルート、asks（autoask.AutoAsk）は片づかない仕事を回す口。attrs はメインブランチに入れた部署の属性で、その依頼元を
    回すタスクの依頼元に、そのタスク（ask）を回すタスクの親（ログの cause）にする。
    members は束（束の設計 9）で一緒に入れた部署の属性の並び。ツールに部署の名前の並び（$WORKS_LAND_MEMBERS。改行で区切る）を渡し、
    どの部署の変更が原因か分からないので、乗った部署の受けているタスクも回すタスクの親に並べる（タスクの行の causes）。"""
    if not after:
        return []
    company = calls.Company.read(root, tree.read_info(root, config.folder_of(asks.args.config, os.environ), asks.ports.git))
    boss = {k: attrs.value(k) for k in ("ask", "boss", "boss-account", "boss-session", "boss-pane", "boss-inbox")}
    env = {WORKS_LAND_MEMBERS: "\n".join(m.name or "" for m in [attrs, *members])} if members else None
    causes = tuple(m.ask for m in members if m.ask and m.delivered != m.ask and m.ask != attrs.ask)
    lines = []
    for x in after:
        rc, out = calls.invoke(company, calls.Request(role.current(company.shape, x["role"]), x["tool"], x.get("input") or {}), asks,
                               calls.Origin(boss=boss, env=env, causes=causes))
        # 1 は、ツールが片づけず（知らせる物が在る、など。ツールの正しい終わり方）AI に回そうとして回せなかったか、空打ちなので回さなかったか、
        # ツールを走らせる場所を作れなかった。どれも訳は下の行に在る。前は 1 も「呼べなかった」と出し、ツールが壊れたように読めた（タスク c02eef）
        state = {0: "片づいた", calls.CALLED: "AI に回した", 2: "呼べなかった"}.get(rc, "AI に回さなかったか回せなかった（訳は下の行）")
        lines.append(f"合図（メインブランチに入れた後）: {x['role']}/{x['tool']} {state}")
        lines += [f"  {line}" for item in out for line in item.splitlines()]
    return lines
