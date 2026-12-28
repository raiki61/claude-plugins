"""窓の会話に打つ回のノード: /clear・/compact・/exit などのコマンドを打ち、効いたのを画面と会話の一覧で見届ける。残った字への Enter と
Ctrl+U もここ。

機械が部署と窓口の会話の窓にコマンドを打つのは、どれも type_command を通す（打つ前に打った字を控え、送られずに入力フィールドに残った字を
wakenames.own_typed が人の打ちかけと見分ける）。中身を決めるノード（nodes/deliver.py など）は窓に打たない。呼ぶのは待ち受けの
wake_window.py（/clear・/compact）、--move の movestop.py（/exit と、残った字を消す Ctrl+U）、refresh_hook.py（/reload-plugins）。
どれも herdr の口（h。ports.term。/clear と /compact では打つ口の束 Hands にまとめる）と、控えを書く口（record）を引数で受ける。
"""

from __future__ import annotations

import contextlib
import dataclasses
import time
import typing

from ports import chat, chat_proc, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from depttypes import ClearEnd
    from collections.abc import Callable, Sequence
    from porttypes import Session, Term
    Record = Callable[[str], object]   # 打つ前に、打つ字を控えに書く口


@dataclasses.dataclass(frozen=True)
class Hands:
    """会話の窓を読んで字を打つ口の束。h は herdr の口、me は自分の会話の処理の番号を返す口（その処理が前に居る窓だけに打つ）、pause は打った字が
    効いたかを見直す前に間を置く口、looks は見直す回数（/compact の完了）。pause と looks は、None なら打つコマンドの既定（paced）。
    listed は自分の会話のアカウントの会話の一覧を読む口（窓の状態の見立てを chat.talk_status で突き合わせる）。"""

    h: Term = term
    me: Callable[[], int | None] = lambda: chat_proc.host()[0]
    pause: Callable[[], object] | None = None
    looks: int | None = None
    listed: Callable[[], Sequence[Session]] = lambda: chat.sessions(None)

    def paced(self, seconds: float, looks: int | None = None) -> Hands:
        """pause と looks の None を、コマンドの既定（seconds 秒ごと・looks 回）で埋めた束。"""
        return dataclasses.replace(self, pause=self.pause or (lambda: time.sleep(seconds)), looks=looks if self.looks is None else self.looks)


# 窓に打った /clear の確かめで画面を見る回数（1 回ごとに pause）
CONFIRM_LOOKS = 8


CLEAR = chat.CLEAR   # 会話を空にする打ち込み（会話の口の物。前の名前を残す）


def type_command(pane: PaneId, h: Term, text: str, record: Record) -> None:
    """窓の会話にコマンド text を、待たずに打つ。書く口。打つ前に record(text) で、打った字を控える（呼ぶ側が属性 company.typed に
    wakenames.typed_mark を書く）。控えを書けなければ record の誤りをそのまま上げて打たない。打てなければ h.Error。"""
    record(text)
    h.prompt(pane, text, False)


def clear_talk(pane: PaneId, hands: Hands, cleared: Callable[[], bool], record: Record, left: bool = False) -> tuple[ClearEnd, str | None]:
    """窓の会話に /clear を打ち（type_command。record は控えを書く口）、会話が空になった（cleared() が真。会話の一覧の id が変わった）のを
    見てから返す。書く口。(cleared・unconfirmed・failed, 訳)。入力フィールドに /clear が残っていれば Enter を 1 回足す（残ったままタスクを
    打つと、タスクの頭に /clear が付いて届く）。見えなくても打ち直さない（2 度打っても害は無いが、空になったかは一覧でしか分からない）。
    left なら、前に打って入力フィールドに残った /clear（wakenames.own_typed）を Enter で送るだけで、打ち足さない（打ち足すと
    /clear/clear になる）。hands は打つ口の束（Hands。pause は埋めてある物）。"""
    h, pause = hands.h, hands.pause
    assert pause is not None   # 呼ぶ側が paced で埋めた束を渡す
    try:
        if left:
            h.send_keys(pane, "enter")
        else:
            type_command(pane, h, CLEAR, record)
    except h.Error as e:
        return "failed", str(e)
    entered = left
    for _ in range(CONFIRM_LOOKS):
        pause()
        if cleared():
            return "cleared", None
        try:
            box = chat.input_box(h.read(pane, 40)) or ""
        except h.Error:  # noqa: S112 読めない回は次の拍で見直す
            continue
        if CLEAR in box and not entered:
            press_enter(h, pane)
            entered = True
    return "unconfirmed", f"{CLEAR} を打ったが、会話の id が変わったのを見られなかった（前の会話のままタスクが届いたかもしれない）"


def compact_talk(pane: PaneId, hands: Hands, compacted: Callable[[], bool], text: str, record: Record) -> str | None:
    """窓の会話に text（/compact <焦点>）を打ち（type_command。record は控えを書く口）、完了した（compacted() が真。compact の後の会話の始まりの待ち受けが印を外した）のを見たら
    None。書く口。hands は打つ口の束（Hands。pause と looks は埋めてある物）。打てない・looks 回見ても完了したのを見られない訳を返す。入力フィールドに /compact が残っていれば Enter を 1 回足す
    （clear_talk の /clear と同じ。残ったまま次の字を打つと、/compact に連なって届く）。"""
    h, pause = hands.h, hands.pause
    assert pause is not None and hands.looks is not None   # 呼ぶ側が paced で埋めた束を渡す
    try:
        type_command(pane, h, text, record)
    except h.Error as e:
        return f"打てない（{e}）"
    entered = False
    for _ in range(hands.looks):
        pause()
        if compacted():
            return None
        if entered:
            continue
        try:
            if chat.COMPACT in (chat.input_box(h.read(pane, 40)) or ""):
                h.send_keys(pane, "enter")
                entered = True
        except h.Error:  # noqa: S112 読めない回は次の拍で見直す
            continue
    return "打ったが、完了したのを見られない"


def wipe_box(pane: PaneId, h: Term, pause: Callable[[], object]) -> str | None:
    """機械が打って送られずに残ったコマンド（wakenames.own_typed）を Ctrl+U で消し、1 拍おいて読み直した入力フィールドの字を返す（空なら
    消えた）。書く口。窓を読めなければ h.Error。"""
    h.send_keys(pane, "ctrl+u")
    pause()   # 画面の書き直しを待ってから読み直す
    return chat.typed(h.read(pane, 40, ansi=True))


def press_enter(h: Term, pane: PaneId) -> None:
    """入力フィールドに残った文に Enter を足す。Enter は足しの手なので、herdr の誤りは捨てる（届かなければ文は入力フィールドに
    残ったままになり、見直す呼び元はその末に failed か unconfirmed を返す）。"""
    with contextlib.suppress(h.Error):
        h.send_keys(pane, "enter")


# 前の会話を終えるコマンドと、シェルに戻るのを見る回数（1 回ごとに pause）
EXIT = chat.EXIT
EXIT_LOOKS = 20


def exit_talk(pane: PaneId, h: Term, pause: Callable[[], object], record: Record, looks: int = EXIT_LOOKS) -> str | None:
    """窓の前の会話（持ち主の前で動く窓口など）に /exit を打ち（type_command。record は控えを書く口）、シェルが前に戻ったら None、戻らなければ訳。書く口。
    前が裏の会話（claude --bg）を開いた attach なら打たない（/exit は attach だけを閉じ、裏の会話を残して窓に会話の一覧の画面が残る）。"""
    try:
        if chat.attach_view(h.foreground(pane)):
            return f"窓 {pane} は裏の会話を開いた attach の窓なので {EXIT} を打たない（{EXIT} は attach だけを閉じ、会話の一覧の画面が残る）"
        type_command(pane, h, EXIT, record)
    except h.Error as e:
        return f"窓 {pane} に {EXIT} を打てない（{e}）"
    for _ in range(looks):
        pause()
        try:
            if h.shell_in_front(pane):
                return None
        except h.Error as e:
            return f"窓 {pane} を読めない（{e}）"
    return f"窓 {pane} に {EXIT} を打ったが、シェルに戻らない"
