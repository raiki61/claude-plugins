"""打った会話の部署（か窓口）の場所に結び付く口の引数と段: 結果報告（--deliver）・回答待ち（--wait）・区切り（--rest・--compact）・終わりの印（--done）・
引き継ぎ（--handover）。流れは delivers.py・endings.py・compacts.py・handover.py が持つ。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import argparse
    from wiring import Ports


def options(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 結果報告・待ち・引き継ぎ・区切り・終わりの印。"""
    ap.add_argument("--deliver", metavar="要約のファイル", help="部署の場所から、要約を依頼元へ返す（項目が足りなければ送らない。- は標準入力）")
    ap.add_argument("--for", dest="for_ask", metavar="タスク番号", help="--deliver と一緒に: --ask … --forward で回して閉じたタスク（回した元か"
                    "回した先の番号）か、--forward なしの --ask で回した子のタスク（子の番号か、その親（回した時に受けていたタスク）の番号）の、元の依頼元へ返す。--wait --park で保留にした"
                    "タスク番号なら、そのタスクを依頼元へ返して閉じる。前に結果報告したタスク（company.delivered）の番号なら、その後に別のタスクを"
                    "受けていても、そのタスクの続きとして前の結果報告と同じ依頼元へ返す（回した行にも当たる番号は、この部署が書いた行なら回した行で返す。"
                    "どれも今受けているタスクは閉じない）")
    ap.add_argument("--again", action="store_true", help="--deliver と一緒に: 今受けているタスクを結果報告した後に、同じタスクの続き（結果報告の後に"
                    "出た、判断の要ること・直し）をもう一度返す（無ければ、結果報告済みのタスクへの --deliver は止まる）。今受けているタスクを"
                    "まだ結果報告していなければ、どのタスクの続きか決まらないので止まる")
    ap.add_argument("--wait", metavar="訳", help="部署の場所から、今のタスクを人の回答待ちと印す（止まる前のフックが結果報告を促さない。"
                    "人がその会話に打つか、結果報告すると外れる）")
    ap.add_argument("--park", action="store_true", help="--wait と一緒に: 回答待ちのタスクを保留にして今のタスクを空ける（順番待ちの次のタスクを"
                    "受けられる。保留のタスクはログで回答待ちのまま閉じず、答えは --deliver --for <タスク番号> で返す）")
    ap.add_argument("--handover", metavar="前の名前", help="後継の部署の場所から、そのターンの中で: 同じ会社の部署か窓口（前の名前）の宛先・"
                    "未読の知らせ・順番待ち・保留のタスクをこの部署へ移し、前の場所の属性を消す（タスク番号と依頼元は替えない。--dry-run で移す物を出す）")
    ap.add_argument("--rest", action="store_true", help="部署か窓口の場所から、今は会話を空にしてよい区切りと印す（このターンの終わりに、"
                    "入力フィールドが空なら機械が窓に /clear を打つ。人がその会話に打つと外れる）")
    ap.add_argument("--compact", nargs="?", const="", metavar="焦点", help="部署か窓口の場所から、同じ仕事の前の部分が完了したので、ここで"
                    "compact してよい区切りと印す（このターンの終わりに、文脈が大きく入力フィールドが空なら、機械が窓に /compact <焦点> を打ち、"
                    "完了したら続きをさせる 1 行を会話に渡す。結果報告の前でも印せる。人がその会話に打つと外れる）")
    ap.add_argument("--done", action="store_true", help="畳む部署の場所から、結果報告してメインブランチに入れ終えたので片付けてよいと印す（このターンの"
                    "終わりに、機械が会話を止めて部屋を --clean と同じ決まりで片付ける。人がその会話に打つと外れる）")


def handover_mixed(a: argparse.Namespace, ap: argparse.ArgumentParser) -> bool:
    """--handover にほかの引数を足したか（足したなら、止めた訳を出して真）。"""
    flag = {x.dest: x.option_strings[0] for x in ap._actions if x.option_strings}
    with_ = [flag.get(k, k) for k, v in vars(a).items() if k not in ("handover", "dry_run", "config") and v != ap.get_default(k)]
    if with_:
        print(f"止めた: --handover は {'・'.join(with_)} と一緒に使えない（引き継ぎだけを打ち、完了してからほかのコマンドを打つ）")
        return True
    return False


def handover_commands(a: argparse.Namespace, ports: Ports) -> object:
    """--handover と、その前後に止める引数（--wait・--deliver とだけ一緒に使う物）。"""
    if a.park and a.wait is None:
        return routing.refused("--park は --wait と一緒にだけ使う")
    if a.handover is not None:
        import handover
        return handover.handover(a, ports, ports.cwd())
    return routing.checked(_deliver_flags_refused(a))


def _deliver_flags_refused(a: argparse.Namespace) -> str | None:
    """--deliver と一緒に使う引数（--for・--again）の組み合わせを断る訳。断らなければ None。"""
    if a.for_ask is not None and a.deliver is None:
        return "--for は --deliver と一緒にだけ使う"
    if a.again and a.deliver is None:
        return "--again は --deliver と一緒にだけ使う"
    if a.again and a.for_ask is not None:
        return "--again と --for は一緒に使わない（--for の返しは今のタスクを閉じないので、--again は要らない）"
    return None


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """打った会話の部署の場所で読む口（--deliver・--wait・--rest・--compact・--done）。"""
    if not (a.deliver is not None or a.wait is not None or a.rest or a.compact is not None or a.done):
        return routing.NEXT
    # 場所に結び付く口は、打った会話の部署の場所で読む（会話がシェルでほかの部署の場所へ移って打っても。convos.own_place）
    import convos
    cwd, moved = convos.own_place(ports, os.getcwd())
    if moved:
        print(moved)
    if a.deliver is not None:
        return _deliver_here(a, ports, cwd)
    if a.wait is not None:
        import endings
        return endings.wait_for_input(a, ports, cwd)
    if a.rest:
        import endings
        return endings.rest_here(a, ports, cwd)
    if a.compact is not None:
        import compacts
        return compacts.compact_here(a, ports, cwd)
    import endings
    return endings.finish_here(a, ports, cwd)   # 残るのは --done


def _deliver_here(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--deliver。通れば（--dry-run でなければ）--due を裏で打つ。終了の値を返す。"""
    import delivers
    rc = delivers.deliver_summary(a, ports, cwd)
    if rc == 0 and not a.dry_run:
        import starts
        starts.due_later(a, ports, cwd, "結果報告")
    return rc
