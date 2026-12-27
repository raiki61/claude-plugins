"""記録を見る口の引数と段: タスクの木（--todo）・ダッシュボード（--board）と、そこに出る問いを閉じる --settle・借りるか買うかの部品の集計（--rent-effect）。
流れは todo.py・board.py・boardsettle.py・rentfx.py が持つ。"""

from __future__ import annotations

import argparse
import os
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
    ap.add_argument("--state", metavar="状態", help="--todo と一緒に: その状態のタスクだけを、木にせず更新の古い順に出す（カンマで区切って幾つでも。"
                    "queued・working・waiting・done・dropped・failed か、順番待ち・進行中・回答待ち・完了・中止・失敗）")
    ap.add_argument("--to", metavar="宛先", help="--todo と一緒に: 宛先がその部署の名前・会社の名前・「会社/名前」のタスクだけを、木にせず"
                    "更新の古い順に出す（--state を省けば開いている物だけ、--all で全部の状態）")
    ap.add_argument("--html", metavar="ファイル", help="--todo と一緒に: 1 枚の HTML のページに書く（--all もタスク番号も無ければ完了したブランチを初めは隠し、ページの中で出せる）")


def options_board(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --board。"""
    ap.add_argument("--board", action="store_true", help="ログだけから、「お知らせ」・「要対応」（回答待ちのタスク・期限の近い目標・目標にするかを決める物）・「目標」・"
                    "「領域」・「完了」の 5 つの表示を切り替えるページを出す（127.0.0.1 だけで待ち受け、ログが変われば開き直さずに描き直す。docs/board.md）")
    ap.add_argument("--port", type=int, metavar="番号", help=f"--board と一緒に: 待ち受けるポート（省けば {routing.BOARD_PORT}）")
    ap.add_argument("--md", metavar="ファイル", action="append", help=argparse.SUPPRESS)   # 前の版の --board --md。打たれたら止める


def options_settle(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --board の起動し直し・未解決の質問を閉じる --settle。"""
    ap.add_argument("--detach", action="store_true", help="--board と一緒に: 裏で起動して終わる（記録は ~/.cache/works-dispatch/board.log）")
    ap.add_argument("--restart", action="store_true", help="--board と一緒に: 同じポートで動いている --board を止めてから起動し直す（プラグインを更新した後など）")
    ap.add_argument("--settle", metavar="タスク番号[#番号]", nargs="*", help="持ち主が担当者の未解決の質問を閉じた印をログに残す（結果報告かタスク番号。"
                    "#番号でその結果報告の何番目の問いだけ。--text に訳。--board から消える。--answer で答えを届けてから閉じる）")
    ap.add_argument("--answer", action="store_true", help="--settle と一緒に: --text を持ち主の答えとして、問いを載せた結果報告を受けた会話へ"
                    "届けてから閉じる（問いの番号 1 つだけ。部署が次の仕事に移った・畳まれた後でも届く）")
    ap.add_argument("--before", metavar="日付", help="--settle と一緒に: この日時（ローカルの時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）より前に"
                    "結果報告された持ち主の問いを全部閉じる（溜まった物の片づけ。--dry-run で数だけ見る）")
    ap.add_argument("--copies", action="store_true", help="--settle と一緒に: 上へ写して返した問いの写しの側だけ閉じて、元の側（下のタスクの"
                    "結果報告）が開いたまま残った物を拾って閉じる（of の無かった頃の写しの片づけ。--dry-run で先に見る）")


def options_rent(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 借りるか買うかの集計。"""
    ap.add_argument("--rent-effect", action="store_true",
                    help="借りるか買うかの部品（rent-or-buy）が効いたかの集計の点を出す（--since・--until の期間の会話の記録で、部品の"
                         "無かった世界との差を keepalive・compact の得失に分けて出し、閉じた待ちの結果を部品の判断の記録に足す。定義は docs/rent-effect.md）")
    ap.add_argument("--since", metavar="T", help="--rent-effect と一緒に: 期間の始まり（YYYY-MM-DDTHH:MM:SSZ。省けば 7 日前）")
    ap.add_argument("--until", metavar="T", help="--rent-effect と一緒に: 期間の終わり（含まない。省けば今）")


def rent_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--rent-effect と、それとだけ一緒に使う引数の確かめ。"""
    if (a.since or a.until) and not a.rent_effect:
        return routing.refused("--since と --until は --rent-effect と一緒にだけ使う")
    if not a.rent_effect:
        return routing.NEXT
    import rentfx
    return rentfx.main(a.since, a.until, a.json)


def gone_md(a: argparse.Namespace, ports: Ports) -> object:
    """もう無い --board --md を止める。"""
    return routing.checked("--md はもう無い。--board はログだけを読む（docs/board.md）" if a.md else None)


def todo_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--todo と、--todo・--board・--settle とだけ一緒に使う引数の確かめ。"""
    if (a.all or a.html or a.state or a.to) and a.todo is None:
        return routing.refused("--all・--html・--state・--to は --todo と一緒にだけ使う")
    if a.todo is not None:
        import todo
        return todo.todo(a, ports, os.getcwd())
    if (a.port is not None or a.detach or a.restart) and not a.board:
        return routing.refused("--port・--detach・--restart は --board と一緒にだけ使う")
    if (a.before is not None or a.copies or a.answer) and a.settle is None:
        return routing.refused("--before・--copies・--answer は --settle と一緒にだけ使う")
    return routing.NEXT


def board_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--board と --settle。"""
    if a.board:
        import api_core
        import apicmds
        import board
        return board.serve(a, ports, os.getcwd(), api=lambda inbox_for: api_core.Core(apicmds.api_entries(os.getcwd()), inbox_for, env=ports.env))
    if a.settle is not None:
        out: SettleOut = {}
        import boardsettle
        rc = boardsettle.settle(a, ports, os.getcwd(), out)
        import apicmds
        apicmds.result(a, **out)
        return rc
    return routing.NEXT
