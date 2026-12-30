#!/usr/bin/env python3
"""--move が起動し直した会話へ渡す最初の文（続きへ戻る手がかり・前の会話の引継ぎ・止めた裏の処理）と、ログの why の字。
会話を止める所は movestop、起動する所は movelaunch が持つ。movelaunch から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク a25238）。
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import sys
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import deptattrs  # noqa: E402
import wakenames  # noqa: E402
from nodes import role  # noqa: E402

if typing.TYPE_CHECKING:
    from talktypes import StoppedShells
    from collections.abc import Callable
    from companytypes import Department
    from waketypes import IdleWait


LIMITED = "使用上限に当たった"   # ログの why（--if-limited で移したとき）
CLOSED = "使える時間帯の外か終わる手前で止まった"   # ログの why（--if-limited で、今のアカウントが時間帯で選べないので移したとき）
CHANGED = "会社の形の起動の設定（model・effort・settings）が替わった"   # ログの why（--if-changed で起動し直したとき）
SAME = "持ち主か窓口が同じアカウントのまま起動し直した"   # ログの why（--account に今のアカウントを名指したとき）
OWN = "部署だけのモデル・effort を替えた"   # ログの why（--model・--effort で値を替え、同じアカウントのまま起動し直したとき）
EARLY = wakenames.EARLY   # ログの why（--if-changed で、使用率の目安か --move の名指しで移したとき・移さなかったとき）


# why → 最初の文の頭。ほかの why（ほかのアカウントの名指しなど）は _MOVED
_OPENINGS = {
    LIMITED: "前の会話（アカウント {old}）が使用上限に当たったので、アカウント {chosen} で起動し直した。",
    CLOSED: "前の会話（アカウント {old}）が使える時間帯の外か終わる手前で止まったので、アカウント {chosen} で起動し直した。",
    CHANGED: CHANGED + "ので、アカウント {chosen} で起動し直した。",
    SAME: "前の会話を、同じアカウント {chosen} のまま、会社の形の今の起動の設定で起動し直した（--move）。",
    OWN: "部署だけのモデル・effort を替えたので、同じアカウント {chosen} のまま起動し直した（--move）。",
    EARLY: "前の会話（アカウント {old}）を、使用上限か使える時間帯の終わりに当たる前の区切りで、アカウント {chosen} へ移して起動し直した。",
}
_MOVED = "前の会話（アカウント {old}）を、アカウント {chosen} へ移して起動し直した（--move）。"


def _pending_file(attrs: deptattrs.Attrs) -> tuple[str, str] | None:
    """受けていて、まだ結果報告していないタスクの (番号, 本文の場所の字)。無ければ None。"""
    ask = attrs.ask
    if not ask or attrs.delivered == ask:
        return None
    file = os.path.join(attrs.boss_inbox or "", f"{ask}-ask.md")
    return ask, file if os.path.isfile(file) else "受信箱の " + ask + "-ask.md"


def first_text(attrs: deptattrs.Attrs, dept: Department, old: str | None, chosen: str, why: str) -> str:
    """起動し直した会話への最初の文。会話の記憶は引き継がないので、続きへ戻る手がかり（タスクとブランチ）を渡す。attrs は前の会話を止めた後の
    属性、dept は部署か窓口の 1 行（tree.build の形）、old と chosen は前と今のアカウント。"""
    head = bool(dept.get("head_office"))
    text = _OPENINGS.get(why, _MOVED).format(old=old or "-", chosen=chosen) + "前の会話の記憶は引き継いでいない。"
    if head:
        text += (f" まず、この会話の中から works-dispatch の --desk {attrs.name or ''} を打って、窓口の席をこの会話に移す。"
                 "次に、受信箱のログ（log.jsonl）と、本社の属性のタスク（company.ask）から、受けていた仕事の続きへ戻る。")
    pending = _pending_file(attrs)
    if pending:
        return text + (f" 受けているタスクはタスク番号 {pending[0]}（本文: {pending[1]}）。"
                       f"作業場のブランチ {dept['branch'] or '-'} の commit と差分（git status・git log）から、続きを再開する。")
    if role.is_pr(attrs):
        # PR の部署（prdept.open_pr）はタスクを受けない。続きの手がかりは PR そのもの
        return text + (f" この部署は {attrs.name or '-'}（ブランチ {dept['branch'] or '-'}）の PR の部署。"
                       f"gh pr view と作業場の commit と差分（git status・git log）から今の状態を読み直し、続きを再開する。")
    return text if head else text + " 受けているタスクは無い。次のタスクを待つ。"


def handoff(folder: str) -> tuple[str, Callable[[], None]]:
    """前の会話が folder（作業場の git ディレクトリ）に書いた引継ぎ（wakenames.HANDOFF）の (最初の文に足す一文, 起動できた後に呼ぶ片付け)。
    一文は、書いた時刻の名前（handoff-<時刻>.md）の写しを指す。元のファイルは起動できてから消す: 残すと、後のタスクの --move が前のタスクの
    引継ぎを指し続け、起動の前に消すと、起動できなかった後の打ち直しが引継ぎを指さない。写せなければ元の場所を指し、消さない。"""
    path = os.path.join(folder, wakenames.HANDOFF)
    try:
        written = os.stat(path).st_mtime
    except OSError:
        return "", lambda: None   # 引継ぎを書いていない
    at = time.localtime(written)
    kept = os.path.join(folder, f"handoff-{time.strftime('%Y%m%d-%H%M%S', at)}.md")
    try:
        shutil.copy2(path, kept)
    except OSError:
        kept = path   # 写せなくても、引継ぎは指す

    def settle() -> None:
        with contextlib.suppress(OSError):   # 消せなければ、次の --move がもう一度指すだけ
            if kept != path and os.stat(path).st_mtime == written:   # 起動した会話が書き直した引継ぎは消さない
                os.unlink(path)
    return f" 前の会話が書いた引継ぎ {kept}（{time.strftime('%Y-%m-%d %H:%M', at)} に書いた）が在る。続きを再開する前に読む。", settle


def dropped_line(idle: IdleWait | None, shells: StoppedShells | None) -> str:
    """前の会話の裏の処理をどうしたかを、新しい会話への最初の文とログに足す文。無ければ空。idle は裏の処理を残してターンを終えた控え
    （movestop.DeptTalk.idle）、shells は残った裏の Bash を止めた結果（shells_said）。"""
    if not idle:
        return shells_said(shells)
    count = f" {idle['tasks']} 本" if idle.get("tasks") else ""
    return (f" 前の会話がターンの終わりに残していた裏の処理{count}（run_in_background の Bash・裏のサブエージェントなど）は、新しい会話へ"
            "引き継げない。" + (shells_said(shells) or " 前の会話の裏の Bash は、処理の一覧に見つからなかった。要る物は、動いていないかを確かめてからやり直す。"))


def shells_said(shells: StoppedShells | None) -> str:
    """前の会話が残した裏の Bash を止めた結果（ports.stop_shells。裏の会話を止めていなければ {}）を言う文。言うことが無ければ空。
    止めたと書くのは、止まったのを読み戻したときだけ（2026-12-22 に、止めたと書いた裏の Bash が動き続け、新しい会話が同じ作業場で
    同じ処理を重ねるところだった。タスク 740a8a）。"""
    if shells is None:
        return " 前の会話の裏の Bash が残っていないかは、処理の一覧を読めず確かめていない。同じ処理を走らせる前に、動いていないかを確かめる。"
    said, left = "", shells.get("left")
    if shells.get("stopped"):
        said += f" 前の会話の裏の Bash {shells['stopped']} 本を止めた。要る物はやり直す。"
    if left:
        said += (f" 前の会話の裏の処理が、止められずに同じ作業場で動いている（処理の組 {'・'.join(map(str, left))}。"
                 "`ps -A -o pgid,pid,etime,command` で見える）。終わるのを確かめるまで、同じ処理を走らせず、同じファイルに書かない。")
    return said


def unmoved_text(why: str, kept: bool) -> str:
    """予約した移しができなかったことを会話に知らせる文。kept は予約がまだ残っているか。"""
    left = ("予約は残っているので、次のターンの終わりに待ち受けがまた試す" if kept
            else "予約は外れたので、まだ移すなら --move を打ち直す")
    return f"{wakenames.UNMOVED}。訳: {why}。{left}。この訳と次の手を、返事の 1〜2 行で持ち主に伝える"
