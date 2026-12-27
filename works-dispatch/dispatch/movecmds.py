"""--move（立っている部署か窓口の会話を起動し直す）の引数と段。--task・--ask と共に使う --model・--effort の確かめもここ。流れは move.py が持つ。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import argparse
    from wiring import Ports


def options(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --move と、部署だけのモデルと effort。"""
    ap.add_argument("--move", metavar="部署か窓口", nargs="?", const="", help="立っている部署か本社の窓口の会話を、ほかのアカウントで起動し直す（前の会話を"
                    "止めてから。--account が無ければ使用率の順で空いている物。ターンの途中ならそのターンの終わりに移す予約。--from でアカウントの全部）")
    ap.add_argument("--account", help="--move と一緒に: 移る先のアカウントの名（今のアカウントを名指せば、同じアカウントのまま"
                    "会社の形の今の起動の設定で起動し直す）")
    import rolelaunch
    ap.add_argument("--model", help="--task か --ask（部署を新しく立てるとき）か --move と一緒に: その部署だけのモデル（opus・sonnet など）。"
                    "会社の形の受け持ち・役の model より先に効き、部署の属性 company.model に残る（起動し直しても戻さない）。"
                    f"--move では、立っている部署の値を替えて起動し直す（{rolelaunch.OWN_CLEAR} なら外して会社の形の値に戻す）")
    from nodes import role
    ap.add_argument("--effort", help="--model と同じく、その部署だけの effort（" + "・".join(role.EFFORTS) + "）。属性 company.effort に残る")
    ap.add_argument("--if-limited", action="store_true",
                    help="--move と一緒に: 今のアカウントの使用率が上限に達しているときだけ移す（上限で止まったときのフックが付ける）")
    ap.add_argument("--if-changed", action="store_true", help="--move と一緒に: 会社の形の model・effort が起動したときと違うときか、ほかのアカウントへ"
                    "移す訳が在るときだけ起動し直す（今のアカウントに空きがあれば同じアカウントで。待ち受けが区切りとターンの終わりに付ける）")
    ap.add_argument("--mid-task", action="store_true", help="--if-changed と一緒に: 移す費用の安い時でないので、move_early_percent では移さない（待ち受けが付ける）")
    ap.add_argument("--from", dest="move_from", metavar="アカウント", help="--move と一緒に: そのアカウントで動いている全部の部署と窓口を移す（ターンの途中なら予約）")


def own_flags(a: argparse.Namespace, ports: object) -> object:
    """--model・--effort を、受ける入口と一緒に、正しい値で渡したかを確かめる。"""
    if a.model is None and a.effort is None:
        return routing.NEXT
    # 部署だけのモデルと effort（rolelaunch.OWN_MODEL）。部署を立てる口（--task・--ask）と、立っている部署の値を替える --move だけが受ける
    if (a.task is None and a.ask is None and a.move is None or a.take is not None or a.start is not None or a.due
            or a.call is not None or a.after_task is not None):
        return routing.refused("--model・--effort は --task か --ask（部署を新しく立てるとき）か --move と一緒にだけ使う")
    if a.move is not None and (a.if_limited or a.if_changed):
        return routing.refused("--model・--effort は --if-limited・--if-changed と一緒に使わない（--move <部署> --model … で値を替える）")
    import rolelaunch
    why = rolelaunch.own_problem(a.model, a.effort, clear=a.move is not None)
    return routing.checked(why)


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """--move と、--move とだけ一緒に使う引数の確かめ。"""
    if a.move is not None:
        return _move(a, ports)
    if a.account or a.if_limited or a.if_changed or a.move_from or a.mid_task:
        return routing.refused("--account・--if-limited・--if-changed・--mid-task・--from は --move と一緒にだけ使う")
    return routing.NEXT


def _move(a: argparse.Namespace, ports: Ports) -> int:
    """--move（--from が在れば、そのアカウントの全部）。終了の値を返す。"""
    why = _flag_problem(a)
    if why:
        return routing.refused(why)
    import deptstart
    import move
    return (move.move_from if a.move_from else move.move)(a, ports, os.getcwd(), deptstart._task)


def _flag_problem(a: argparse.Namespace) -> str | None:
    """--move の引数の組み合わせの誤り（無ければ None）。--from は部署の名前を書かずに打つ（--move --from <アカウント>）。"""
    if a.mid_task and not a.if_changed:
        return "--mid-task は --move <部署か窓口> --if-changed と一緒にだけ使う（待ち受けが付ける）"
    if not a.move and not a.move_from:
        return "--move には部署か窓口の名前か、--from <アカウント> が要る"
    if a.move_from and (a.move or a.account or a.if_limited or a.if_changed or a.model or a.effort):
        return ("--move --from <アカウント> は部署の名前・--account・--if-limited・--if-changed・--model・--effort と一緒に使わない"
                "（移す先は会話ごとに使用率の順で選ぶ）")
    return None
