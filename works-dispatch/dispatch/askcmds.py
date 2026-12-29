"""タスクのやりとりの口の引数と段: 頼む --ask・順番待ちを動かす --take・--withdraw・--first・--nudge・足しと知らせの --note・--say。
流れは askflow.py・queuecmds.py・nudges.py・says.py が持つ。"""

from __future__ import annotations

import argparse
import os
import typing

from kit.outcome import Refused
import routing

if typing.TYPE_CHECKING:
    from wiring import Ports


def options_ask(ap: argparse.ArgumentParser) -> None:
    """引数の定義: タスクを頼む。"""
    ap.add_argument("--ask", metavar="宛先", help="「会社/役」か部署の名前の部署か、会社の名前だけならその会社の窓口に頼む（--text か --brief。部署が無ければ --task と --branch で立てる）")
    ap.add_argument("--text", help="--ask・--note・--say・--settle と一緒に: タスク・足し・知らせ・問いを閉じた訳の文（長い物は --brief のファイルで渡す）")
    ap.add_argument("--forward", action="store_true", help="--ask と一緒に: 部署か窓口の場所から、受けているタスクをこのタスクで回したとして"
                    "閉じる（回した先はログにだけ書き、依頼元の会話は起動しない。回した先の結果報告はこの会話に届き、--deliver --for <受けていたタスク> で"
                    "依頼元へ返す。返すまで Stop フックが差し戻す）")
    ap.add_argument("--take", metavar="タスク番号", help="順番待ちの 1 件を、積んだ順を飛ばして取り出す。部署の場所から打てばその部署が今受け、"
                    "--ask <宛先>（と --task・--branch）を添えれば、タスク番号と依頼元をそのままにほかの部署へ頼み直す（--text は元の本文の前に置く添え書き）")


def options_queue(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 順番待ちを動かす・知らせる。"""
    ap.add_argument("--withdraw", metavar="タスク番号", help="順番待ちの 1 件を、渡さずに中止する（ログに残す）。順番待ちに無いタスク番号なら、ログで開いていると出るタスクを、"
                    "中止の行を足して閉じる（受けた部署がまだ受けていれば止まる）")
    ap.add_argument("--nudge", metavar="部署", help="順番待ちが渡らずに止まった部署を動かす（会話が落ちていれば attach で戻し、"
                    "待ち受けが居ないか渡さずに待っていれば、窓に字を打たずに、手の空いた裏の会話を止めて attach で起動し直す。"
                    "受けたタスクを結果報告しないまま手の空いた部署には、順番待ちが空でも結果報告を促す 1 行をログに置く。ログに残す）")
    ap.add_argument("--first", metavar="タスク番号", help="順番待ちの 1 件を、その順番待ちの先頭に回す（急ぐ物を先にする。ログに残す）")
    ap.add_argument("--note", metavar="タスク番号", help="タスク番号のタスクに、変更・足し・中止を届ける（--text か --brief。部署がターンの途中でも、"
                    "ログの知らせでターンの終わりに待ち受けが渡す。そのターンのうちに結果報告するなら --deliver が渡して止まる。"
                    "順番待ちのタスクなら、渡すときの 1 行に添える）")
    ap.add_argument("--say", metavar="宛先", help="タスクに結び付かない、返事の要らない知らせを届ける（--text か --brief。宛先は部署の名前・"
                    "「会社/名前」・会社の名前〔窓口〕・作業場のブランチの名前・PR の「#番号」か「会社/#番号」。窓には打たず、いつもログに"
                    "知らせを置き、待ち受けが裏で渡す〔居なければ、ターンの終わりか会話の始まりに張られる待ち受けが渡す。手の空いた部署の"
                    "会話は裏で起動し直す〕。端末のペインに直に打つ代わり）")


def stray_forward(a: argparse.Namespace, ports: object) -> object:
    """--ask の無い --forward を止める。"""
    if a.forward and (a.ask is None or a.take is not None):
        return routing.refused("--forward は --ask と一緒にだけ使う（--take --ask はタスク番号と依頼元をそのまま回すので要らない）")
    return routing.NEXT


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """タスクのやりとり（--take・--withdraw・--first・--nudge・--note・--say・--ask）。"""
    cwd = os.getcwd()
    rc = _queue_orders(a, ports, cwd)
    if rc is not routing.NEXT:
        return rc
    if a.note is not None:
        import says
        return says.note(a, ports, cwd)
    if a.say is not None:
        import says
        return says.say(a, ports, cwd)
    if a.ask is not None:
        return _ask(a, ports)
    return routing.NEXT


def _queue_orders(a: argparse.Namespace, ports: Ports, cwd: str) -> object:
    """順番待ちを動かす口（--take・--withdraw・--first・--nudge）。"""
    if a.take is not None:
        import deptstart
        import queuecmds
        return queuecmds.take(a, ports, cwd, deptstart._task)
    if a.withdraw is not None:
        import queuecmds
        return queuecmds.withdraw(a, ports, cwd)
    if a.first is not None:
        import queuecmds
        return queuecmds.first(a, ports, cwd)
    if a.nudge is not None:
        import nudges
        return nudges.nudge(a, ports, cwd)
    return routing.NEXT


def _ask(a: argparse.Namespace, ports: Ports) -> int:
    """--ask（askflow.send）。目標の結び忘れを先に止め、送れたら --due を裏で打つ（starts.due_later）。"""
    cwd = os.getcwd()
    if a.under is not None and a.single:
        return routing.refused("--under（目標に結ぶ）と --single（どの目標にも結ばない）は一緒に使わない")
    import goals
    rule = goals.for_ask(a, ports, cwd)   # 結び忘れの規則（判じるのは askflow._Asking。cause を決めた後）
    if isinstance(rule, Refused):
        print(rule.why)
        return 2
    import deptstart
    import askflow
    asked = askflow.send(a, ports, cwd, deptstart._task, goal=rule)
    if asked.code == 0 and not a.dry_run:
        import starts
        starts.due_later(a, ports, cwd, "タスク")
    return asked.code


def stray_text(a: argparse.Namespace, ports: object) -> object:
    """文を受ける口がここまでに無かった --text を止める。"""
    return routing.checked("--text は --ask と一緒にだけ使う" if a.text is not None else None)
