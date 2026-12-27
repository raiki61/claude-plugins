"""会社の形と部署の属性の口の引数と段: 見る・そろえる（--tree・--sync）・初めの設定（--init・--init-company）・付け替え（--reorg・--desk）・畳む（--retire）。
流れは shapes.py・inits.py・reorg.py・retire.py が持つ。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import argparse
    from wiring import Ports


def options_init(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 設定と会社の形の下書き。"""
    ap.add_argument("--init", action="store_true", help="設定の下書きを書く（--repo と --source が要る。有れば上書きしない）")
    ap.add_argument("--source", help="--init と一緒に: そのリポジトリの代表の clone")
    ap.add_argument("--init-company", action="store_true",
                    help="会社の形（.claude/company.toml）の下書きを書く（--repo に代表の clone のパス。省けば今いる場所。有れば上書きしない）")
    ap.add_argument("--local", action="store_true",
                    help="--init-company と一緒に: リポジトリの中でなく、設定の置き場の companies/ に書く（commit しない側）")


def options_tree(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 会社の一覧。"""
    from ports import term
    ap.add_argument("--tree", action="store_true", help=f"{term.NAME} に開いている会社ごとに、会社の情報と部署の様子を出す")
    ap.add_argument("--json", action="store_true", help="--tree か --todo か --rent-effect と一緒に: JSON で出す")


def options_sync(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 表示の付け直し。"""
    from ports import term
    ap.add_argument("--sync", action="store_true", help=f"部署の属性から、{term.NAME} のペインの名前・表示名・札を付け直す")


def options_retire(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 部署を畳む。"""
    ap.add_argument("--retire", metavar="部署", help="畳む部署の会話を止めてから、部屋を --clean と同じ決まりで片付ける（--done の"
                    "ターンの終わりに機械が打つ。段取りが残った部屋を止めると決めたときも打つ。作業場が先に消えた部署は、"
                    "残った会話と作業場を名前か会話の id で引いて畳む）")


def options_reorg(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 付け替え・窓口。"""
    from ports import term
    ap.add_argument("--reorg", action="store_true",
                    help=f"今いる部署の名前・役・always かどうか・依頼元・席の会話を付け替え、{term.NAME} の表示を付け直す（--name・--role・--persistent か --ephemeral・--boss・--seat）")
    ap.add_argument("--name", help="--reorg と一緒に: 部署の新しい名前（前の名前は覚え、--land・--ask は前の名前でも引く）")
    ap.add_argument("--ephemeral", action="store_true",
                    help="--reorg と一緒に: 畳む部署にする（always をやめる）")
    ap.add_argument("--boss", help="--reorg と一緒に: 新しい依頼元（結果報告を返す会話）の名前")
    ap.add_argument("--boss-account", help="--reorg と一緒に: 新しい依頼元のアカウントの名（省けば名前だけで引く）")
    ap.add_argument("--seat", action="store_true",
                    help="--reorg と一緒に: 打った会話（手で起動した物）を部署の会話の席に付ける（前の部署の会話が動いていれば止まる）")
    ap.add_argument("--desk", metavar="名前", nargs="?", const="",
                    help="本社で持ち主と話す今の会話を窓口として名付ける（役は --role、会社の形の desk_role、今の役、窓口 の順。"
                         f"名前を省けば今の名前か役の名前）。{term.NAME} の表示も付け直す")


def init(a: argparse.Namespace, ports: Ports) -> object:
    """--init。"""
    if not a.init:
        return routing.NEXT
    import inits
    return inits._init(a, ports)


def retire_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--retire。"""
    if a.retire is None:
        return routing.NEXT
    import deptstart
    import retire
    return retire.retire(a, ports, os.getcwd(), deptstart._task)


def reorg_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--reorg と --desk。"""
    if a.reorg and a.desk is not None:
        return routing.refused("--reorg と --desk は一緒に使えない（部署は --reorg、本社の窓口は --desk）")
    if a.reorg or a.desk is not None:
        import desks
        import reorg
        return reorg.reorg(a, ports, ports.cwd()) if a.reorg else desks.desk(a, ports, ports.cwd())
    return routing.NEXT


def shape_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--tree・--sync・--init-company と、--reorg・--init-company とだけ一緒に使う引数の確かめ。"""
    why = _stray_flags(a)
    if why:
        return routing.refused(why)
    if a.tree or a.sync or a.json:
        import shapes
        return shapes._company(a, ports)
    if a.init_company:
        import inits
        return inits._init_company(a, ports, ports.cwd())
    return routing.NEXT


def _stray_flags(a: argparse.Namespace) -> str | None:
    """相手のコマンドの無い引数。止める訳か None。"""
    reorg_args = [n for n, v in (("--name", a.name), ("--ephemeral", a.ephemeral), ("--boss", a.boss),
                                 ("--boss-account", a.boss_account), ("--seat", a.seat)) if v]
    if reorg_args:
        return f"{', '.join(reorg_args)} は --reorg と一緒にだけ使う"
    if a.local and not (a.init_company or a.tree or a.sync or a.json):
        return "--local は --init-company と一緒にだけ使う"
    return None
