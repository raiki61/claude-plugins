"""記録を見る口の引数と段: タスクの木（--todo）・ダッシュボード（--board）と、そこに出る問いを閉じる --settle。
流れは todo.py・board.py・boardsettle.py が持つ。"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import typing

import routing

if typing.TYPE_CHECKING:
    from boardtypes import SettleOut
    from wiring import Ports


def options_todo(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --todo。"""
    ap.add_argument("--todo", metavar="タスク番号", nargs="?", const="",
                    help="受信箱のログからタスクの木（タスク → 回した先・出したタスク、と未解決の質問の続き）を作って出す。完了したブランチは出さない"
                         "（タスク番号を渡せばそのタスクから下を全部。誰のターンかは出さない。作った物は保存せず、開くたびに作り直す）")
    ap.add_argument("--all", action="store_true", help="--todo と一緒に: 完了したブランチも出す")
    ap.add_argument("--blocked", action="store_true", help="--todo と一緒に: 待ちだけ（返事の期限の切れたタスクと人の回答待ち。閉じていない持ち主の問いは件数だけ）を、"
                    "次に動く部署か人と、止まっている時間を添えて、長く止まっている順に出す")
    ap.add_argument("--state", metavar="状態", help="--todo と一緒に: その状態のタスクだけを、木にせず更新の古い順に出す（カンマで区切って幾つでも。"
                    "queued・working・waiting・done・dropped・failed か、順番待ち・進行中・回答待ち・完了・中止・失敗）")
    ap.add_argument("--to", metavar="宛先", help="--todo と一緒に: 宛先がその部署の名前・会社の名前・「会社/名前」のタスクだけを、木にせず"
                    "更新の古い順に出す（--state を省けば開いている物だけ、--all で全部の状態）")


def options_board(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --board。"""
    ap.add_argument("--board", action="store_true", help="ログだけから、「お知らせ」・「要対応」（回答待ちのタスク・期限の近い目標・目標にするかを決める物）・「目標」・"
                    "「領域」・「完了」の 5 つの表示を切り替えるページを出す（127.0.0.1 だけで待ち受け、ログが変われば開き直さずに描き直す。docs/board.md）")
    ap.add_argument("--port", type=int, metavar="番号", help=f"--board と一緒に: 待ち受けるポート（省けば {routing.BOARD_PORT}）")


def options_settle(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --board の起動し直し・未解決の質問を閉じる --settle。"""
    ap.add_argument("--detach", action="store_true", help="--board と一緒に: 裏で起動して終わる（記録は ~/.cache/works-dispatch/board.log）")
    ap.add_argument("--restart", action="store_true", help="--board と一緒に: 同じポートで動いている --board を止めてから起動し直す（プラグインを更新した後など）")
    ap.add_argument("--settle", metavar="タスク番号[#番号]", nargs="+", help="持ち主が担当者の未解決の質問を閉じた印をログに残す（結果報告かタスク番号。"
                    "#番号でその結果報告の何番目の問いだけ。--text に訳。--board から消える。--answer で答えを届けてから閉じる）")
    ap.add_argument("--answer", action="store_true", help="--settle と一緒に: --text を持ち主の答えとして、問いを載せた結果報告を受けた会話へ"
                    "届けてから閉じる（問いの番号 1 つだけ。部署が次の仕事に移った・畳まれた後でも届く）")
    ap.add_argument("--result", help=argparse.SUPPRESS)   # 終わりの値（SettleOut）を JSON で書くファイル。--board の「答える」が渡し、人は打たない


def todo_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--todo と、--todo・--board・--settle とだけ一緒に使う引数の確かめ。"""
    if (a.all or a.state or a.to or a.blocked) and a.todo is None:
        return routing.refused("--all・--state・--to・--blocked は --todo と一緒にだけ使う")
    if a.blocked and (a.all or a.state or a.to or a.todo):
        return routing.refused("--blocked は、--all・--state・--to・タスク番号と一緒に使えない（待ちを全部出す）")
    if a.todo is not None:
        import todo
        return todo.todo(a, ports, os.getcwd())
    if (a.port is not None or a.detach or a.restart) and not a.board:
        return routing.refused("--port・--detach・--restart は --board と一緒にだけ使う")
    if (a.answer or a.result) and a.settle is None:
        return routing.refused("--answer は --settle と一緒にだけ使う")
    return routing.NEXT


def board_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--board と --settle。"""
    if a.board:
        import board
        return board.serve(a, ports, os.getcwd())
    if a.settle is not None:
        out: SettleOut = {}
        import boardsettle
        rc = boardsettle.settle(a, ports, os.getcwd(), out)
        if a.result:
            pathlib.Path(a.result).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return rc
    return routing.NEXT
