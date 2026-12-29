"""時や呼び出しで部署を動かす口の引数と段: 機械窓口のツール（--call）・起動方法（--start・--due）・リマインダー（--remind・--remind-done）。
流れは calls.py・starts.py・reminds.py が持つ。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import argparse
    from wiring import Ports


def options(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 機械窓口・起動方法・リマインダー。"""
    ap.add_argument("--call", nargs=2, metavar=("会社/役", "ツール"),
                    help="役の機械窓口のツールを呼ぶ（会社の形の [[roles.tools]]。片づかなければ同じ役か回す役の AI の部署に回す）")
    ap.add_argument("--input", help="--call と一緒に: ツールへの入力（JSON の字か @ファイル。省けば {}）")
    ap.add_argument("--start", metavar="受け持ち", help="会社の形の起動方法（[skills.start]）の有る受け持ちを今起動する（名前か「会社/名前」。"
                    "結果報告は起動方法の report_to に返る）")
    from ports import term
    ap.add_argument("--due", action="store_true", help=f"{term.NAME} に開いている会社の、周期（[skills.start] の every）の来た受け持ちを全部起動し、"
                    "見る時の来たリマインダーを担当者に、返事の期限を過ぎたタスクを依頼元に知らせる（--ask と --deliver が通るたびに裏で打つ。手で打ってもよい）")
    ap.add_argument("--remind", metavar="何を見るか", help="部署か窓口の場所から、後で見ることをログにリマインダーとして残す（--on か --after を"
                    "付ける。見る時が来たら --due がこの会話に知らせ、--todo にも出る）")
    ap.add_argument("--on", metavar="日時", help="--remind と一緒に: 見る日（ローカルの時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）。"
                    "条件を文でしか書けない待ちは、見直す日をここに付ける。--ask と一緒に: 返事の期限（省けば頼んでから 1 日。過ぎても返事が"
                    "無ければ、--due が頼んだ会話に 1 度だけ知らせる）")
    ap.add_argument("--after", metavar="タスク番号", action="append", help="--remind と一緒に: このタスクが閉じたら見る（何度でも付けられ、"
                    "--on と合わせて先に来た方で知らせる）")
    ap.add_argument("--remind-done", metavar="タスク番号", help="見たリマインダーを閉じる")


def stray_input(a: argparse.Namespace, ports: Ports) -> object:
    """--call の無い --input を止める。"""
    return routing.checked("--input は --call と一緒にだけ使う" if a.input is not None and a.call is None else None)


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """--remind・--remind-done・--call・--start・--due。--on と --after は目標のコマンド（goalcmds.py）も受けるので、その段の後に見る。"""
    if a.remind is None and (a.after or a.on is not None and a.ask is None):
        return routing.refused("--on は --ask・--remind・--goal・--goal-set と、--after は --remind と一緒にだけ使う")
    if a.remind is not None:
        import reminds
        return reminds.put(a, ports, os.getcwd())
    if a.remind_done is not None:
        import reminds
        return reminds.close(a, ports, os.getcwd())
    if a.call is not None:
        import calls
        import deptstart
        return calls.call(a, ports, os.getcwd(), deptstart._task)
    if a.start is not None or a.due:
        return _start_or_due(a, ports)
    return routing.NEXT


def _start_or_due(a: argparse.Namespace, ports: Ports) -> int:
    """--start か --due。終了の値を返す。"""
    if a.start is not None and a.due:
        return routing.refused("--start と --due は一緒に使えない（--start は 1 つを今、--due は周期の来た物を全部）")
    if a.start is not None:
        import deptstart
        import starts
        return starts.start_now(a, ports, os.getcwd(), deptstart._task)
    import catchup_fold
    import deptstart
    import starts
    return starts.due_all(a, ports, deptstart._task, fold=lambda root: catchup_fold.fold_company(a, ports, root))
