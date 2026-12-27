"""目標（--goal など）と領域（--area-add など）の引数と段。--ask と共に使う --under・--single・--area の確かめもここ。流れは goals.py・areas.py が持つ。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import argparse
    from wiring import Ports


def options_goals(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 目標（--ask と一緒にも使う --under・--single を含む）。"""
    ap.add_argument("--goal", metavar="題", help="目標をログに立てる（--goal-source・--by-owner・--under・--text・--on・--order を付けられる。"
                    "docs/ledger.md の「目標」）")
    ap.add_argument("--goal-set", metavar="目標", help="目標を直す（g- 付きの id か 6 文字。書いたフィールドだけ直し、値を - にすると消す。持ち主の目標の親・"
                    "completed・retired・owner への上げには --by-owner が要る）")
    ap.add_argument("--goal-update", metavar="目標", help="目標の進みの一言を書く（--text に一言、--about にタスク番号）")
    ap.add_argument("--goal-link", metavar="タスク番号", help="タスクを目標に結ぶ・結び直す（--under <目標>）か外す（--single）")
    ap.add_argument("--goals", action="store_true", help="開いている目標の木と、結んだタスクの数と状態を出す（--all で completed・retired も）")
    ap.add_argument("--goal-source", metavar="owner|ai", help="--goal・--goal-set と一緒に: 持ち主の目標（owner）か AI が追っている物（ai。--goal の既定）")
    ap.add_argument("--goal-status", metavar="状態", help="--goal-set と一緒に: active・paused・retired・completed")
    ap.add_argument("--by-owner", action="store_true", help="--goal・--goal-set・--goal-update・--goal-link と一緒に: 持ち主の言葉で書く"
                    "（行の by が owner になる。持ち主の目標を立てる・親を変える・閉じる・上げる時に要る）")
    ap.add_argument("--order", metavar="数", help="--goal・--goal-set と一緒に: 並び（小さいほど上。- で消す）")
    ap.add_argument("--momentum", metavar="勢い", help="--goal-set と一緒に: on_track・at_risk・behind（- で消す）")
    ap.add_argument("--momentum-note", metavar="文", help="--goal-set と一緒に: 勢いの一言（- で消す）")
    ap.add_argument("--about", metavar="タスク番号", help="--goal-update と一緒に: どのタスクについての記録か")
    ap.add_argument("--under", metavar="目標", help="--goal・--goal-set と一緒に: 親の目標（- で外す）。--ask・--goal-link と一緒に: "
                    "タスクをその目標に結ぶ")
    ap.add_argument("--single", action="store_true", help="--ask と一緒に: どの目標にも結ばない（ログに領域の在る会社では要らない）。--goal-link と一緒に: 結びを外す")
    ap.add_argument("--title", dest="goal_title", metavar="題", help="--goal-set・--area-set と一緒に: 目標・領域の題を替える")
    ap.add_argument("--done-when", metavar="1 行", help="--goal・--goal-set と一緒に: 目標の終わりの条件（何をしたら終わるか。AI の目標を立てる時に要る。"
                    "- で消す）")


def options_areas(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 領域（--ask・--goal-move と一緒にも使う --area を含む）。"""
    ap.add_argument("--area-add", metavar="題", help="領域（終わりの無い分類。docs/ledger.md の「領域」）をログに立てる（--text・--order を付けられる）")
    ap.add_argument("--area-set", metavar="領域", help="領域を直す（a- 付きの id か 6 文字か題。--title・--text・--order・--area-status。値を - にすると消す）")
    ap.add_argument("--area-link", metavar="タスク番号", help="タスクを領域に結ぶ・結び直す（--area <領域>）か外す（--area -）")
    ap.add_argument("--areas", action="store_true", help="領域の並びと、領域ごとの終わっていないタスクの数を出す（--all で archived も）")
    ap.add_argument("--goal-move", metavar="目標", help="終わりの無い分類だった目標を領域へ移す（--area に移す先。結んだタスクも移る。"
                    "持ち主の目標は --by-owner が要る）")
    ap.add_argument("--area", metavar="領域", help="--ask と一緒に: タスクをその領域に結ぶ（ログに領域の在る会社のルートのタスクは要る）。"
                    "--area-link・--goal-move と一緒に: 結ぶ・移す先の領域")
    ap.add_argument("--area-status", metavar="状態", help="--area-set と一緒に: active・archived")


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """目標・領域のコマンド（_goal）と、それらとだけ一緒に使う引数の確かめ。"""
    goal_cmds = [n for n, v in (("--goal", a.goal), ("--goal-set", a.goal_set), ("--goal-update", a.goal_update),
                                ("--goal-link", a.goal_link), ("--goals", a.goals), ("--area-add", a.area_add),
                                ("--area-set", a.area_set), ("--area-link", a.area_link), ("--areas", a.areas), ("--goal-move", a.goal_move))
                 if v is not None and v is not False]
    if len(goal_cmds) > 1:
        return routing.refused(f"{'・'.join(goal_cmds)} は一緒に使えない（1 つずつ打つ）")
    if goal_cmds:
        return _goal(a, ports, goal_cmds[0])
    if (a.under is not None or a.single) and a.ask is None:
        return routing.refused("--under・--single は --ask と、目標のコマンド（--goal・--goal-set・--goal-link）と一緒にだけ使う")
    if a.area is not None and a.ask is None:
        return routing.refused("--area は --ask と、--area-link・--goal-move と一緒にだけ使う")
    goal_only = [f for f, v in (("--goal-source", a.goal_source), ("--goal-status", a.goal_status), ("--by-owner", a.by_owner),
                                ("--order", a.order), ("--momentum", a.momentum), ("--momentum-note", a.momentum_note), ("--about", a.about),
                                ("--title", a.goal_title), ("--done-when", a.done_when), ("--area-status", a.area_status))
                 if v is not None and v is not False]
    if goal_only:
        return routing.refused(f"{'・'.join(goal_only)} は目標・領域のコマンド（--goal・--goal-set・--goal-update・--goal-link・--area-add・--area-set など）"
                               "と一緒にだけ使う")
    return routing.NEXT


def _goal(a: argparse.Namespace, ports: Ports, which: str) -> object:
    """目標の口（goals.py）へ渡す。一緒に使えないオプションを先に止める。"""
    allowed = {"--goal": ("goal-source", "by-owner", "under", "text", "on", "order", "done-when"),
               "--goal-set": ("title", "text", "under", "on", "order", "goal-status", "goal-source", "momentum", "momentum-note", "by-owner",
                              "done-when"),
               "--goal-update": ("text", "about", "by-owner"), "--goal-link": ("under", "single", "by-owner"), "--goals": ("all",),
               "--area-add": ("text", "order"), "--area-set": ("title", "text", "order", "area-status"),
               "--area-link": ("area",), "--areas": ("all",), "--goal-move": ("area", "by-owner")}[which]
    flags = {"goal-source": a.goal_source, "goal-status": a.goal_status, "by-owner": a.by_owner, "under": a.under, "text": a.text, "on": a.on,
             "order": a.order, "momentum": a.momentum, "momentum-note": a.momentum_note, "about": a.about, "single": a.single,
             "title": a.goal_title, "state": a.state, "all": a.all, "after": a.after, "ask": a.ask, "board": a.board, "todo": a.todo,
             "remind": a.remind, "done-when": a.done_when, "area": a.area, "area-status": a.area_status}
    extra = [f"--{k}" for k, v in flags.items() if v not in (None, False, []) and k not in allowed]
    if extra:
        return routing.refused(f"{'・'.join(extra)} は {which} と一緒に使えない")
    cwd = os.getcwd()
    import areas
    import goals
    return {"--goal": goals.add, "--goal-set": goals.change, "--goal-update": goals.note, "--goal-link": goals.link,
            "--goals": goals.show, "--area-add": areas.add, "--area-set": areas.change,
            "--area-link": areas.link, "--areas": areas.show, "--goal-move": areas.move}[which](a, ports, cwd)
