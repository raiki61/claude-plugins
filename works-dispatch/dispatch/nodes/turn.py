#!/usr/bin/env python3
"""turn ノード: 会話にターンを送る（設計書のセクション 2 の 7）。外に書く。

1 ターン目の `/catchup <番号>` は待ち付きで送る。herdr の agent prompt --wait は、送った後に動き出したのを見てから止まるまで待つ。
`herdr agent wait` だけで待たないのは、それがターンの区切りを追わず、始まる前の idle に当たりうるため。
2 ターン目は、1 ターン目が idle か done で終えた時だけ、待たずに送る。2 ターン目の文が無ければ（--no-second）、
`/catchup <番号>` だけを待たずに送って終える。blocked（許可の確認などで止まっている）と
stalled（送って動き出さなかった。herdr の組み込みの見張りの結末）なら送らない。
2 ターン目の文の後ろには、1 ターン目の調べを引き継いでよいという一言（CARRY）を、改行を挟まずに足す。1 ターン目が /catchup で
あることはこのノードが決めているので、引き継ぎの一言もここが持つ。2 ターン目に何を送るかは持ち主の設定（second_prompt_file）が
持ち、一言は 2 ターン目のコマンドの中身を名指さない（/catchup と 2 ターン目のコマンドは互いを知らない部品のままにする）。
同じ場所で前に開いた会話が残した報告（1 ターン目の後のターンの最後の答え）は、keep_report が場所の git の置き場に書き残し、
そのパスを渡す一言（EARLIER）を同じ道で足す（GitHub に出していない下書きや前の回の発見を、次の会話が読めるように。持ち主
2026-10-27「前の回の発見もいい情報なので、枝になるかもしれないし、議題になるかもしれないしね」）。前の報告が無ければ足さない。
1 ターン目の終わりは、入口が state を渡せば、Claude Code 自身が返す会話の状態（claude agents --json の status。idle・busy・waiting）で見る。
herdr は画面の下の行で作業中かを決めるので、会話が裏に待ちのコマンドを残すと、ターンが終わっても作業中と見続ける（2026-10-15 に
#2003 で 54 分止まり、2 ターン目も報告も出なかった）。動き出したことだけは herdr の --wait --until working で見る（herdr の
組み込みの見張りが、動き出さなければ stalled で返す）。その後、Claude Code が idle を返すまで間をおいて見る。herdr が blocked
（許可の確認など）を返せば blocked。期限は足さない（D5）。

in_order は、--then のコマンドを 1 本ずつ、前のターンの終わりを待ってから順に打つ（タスク 96bf89）。どの 1 本も、打つ直前に
会話が手すき（herdr の見立てで working・blocked でない）で、入力フィールドに人の打ちかけの字が無いことを確かめ（free）、
そうでなければそこで止めて、何本目まで打ったかを返す。

会話を /exit で終える close_session は、2026-12-10 に PR・issue の会話を部署にしたときに消した（部署の窓は裏の会話の attach で、/exit を
打てない。送り直しは movestop.stop_talk が会話を止め、片付けは窓を閉じるか --retire と同じ手で畳む。タスク 957fdb）。

送るのはプラグイン名つきの `/<プラグイン名>:catchup <番号>`（名前の組み立ては claudex.catchup_commands）。人が画面で `/catchup` と
打つと補完がプラグイン名を足すが、herdr は打った文字をそのまま送るので、`/catchup` のままだと Claude Code が「Unknown command」と
返す（2026-10-14 に 2.1.299 で見た）。

使い方: python3 nodes/turn.py --pane <ペイン ID> --text <文> [--wait] [--out <パス>]
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import pathlib
import sys
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ports import chat, chat_talk, term  # noqa: E402
import jsonio  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Callable, Sequence
    from depttypes import PaneResult, SendWord, TurnEnd
    from porttypes import AgentStatus, TalkState, TalkStatus, Term

FINISHED: tuple[AgentStatus, ...] = ("idle", "done")


POLL_S = 5                         # 1 ターン目の終わりを Claude Code に問う間
CARRY = ("この会話の前のターン（{catchup}）で調べた物は、材料として引き継いでよい。取り直すのは、前のターンの後に変わった物と、"
         "前のターンで調べていない物だけ。前のターンで問うた事と、いま問う事が違えば調べ直す。")


EARLIER = "前にこの PR を開いた会話の報告（GitHub に出していない発見を含みうる）を {path} に残した。前の回の発見として読んでよい。"
REPORTS_HEAD = "# 前にこの PR を開いた会話の報告\n\n会話の記録: {talk}\n"


def with_carry(second: str, catchup: str, earlier: str | None = None) -> str:
    """2 ターン目の文の後ろに引き継ぎの一言と、前の会話の報告を残した場所 earlier（有れば）を渡す一言を足す。ペインに打ち込むので、
    改行で途中送信しないよう空白 1 つでつなぐ。"""
    return " ".join(filter(None, (second.rstrip(), CARRY.format(catchup=catchup), earlier and EARLIER.format(path=earlier))))


def _catchup_turn(said: str, catchup: str | None) -> bool:
    """そのターンを始めた文が 1 ターン目の /catchup か。記録には、打った字のままか、スラッシュコマンドの印（<command-name>）で残る。
    コマンドの名前が分からなければ（catchup が None）見分けず、そのターンの答えも残す。"""
    head = said.lstrip()
    return bool(catchup) and (head.split(None, 1)[:1] == [catchup]
                              or head.startswith("<command-") and f"<command-name>{catchup}</command-name>" in head)


def keep_report(talk: str, folder: str, catchup: str | None, replies: Callable[[str], list[tuple[str, str]]] = chat_talk.turn_replies) -> str | None:
    """前の会話の記録 talk の、1 ターン目（catchup。最初に出てくる物だけ。後から打った /catchup の答えは残す）の外のターンの最後の答えを、
    folder/<記録の名前>.md に古い順に書き、そのパスを返す。答えが無ければ（/catchup だけで終えた会話など）書かずに None。同じ会話は
    同じファイルに書き直し、ほかの会話の物は消さない。"""
    turns = replies(talk)
    first = next((i for i, (said, _) in enumerate(turns) if _catchup_turn(said, catchup)), None)
    if first is not None:
        turns = turns[:first] + turns[first + 1:]
    if not turns:
        return None
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, os.path.splitext(os.path.basename(talk))[0] + ".md")
    body = "".join(f"\n## {said.strip().splitlines()[0][:120] if said.strip() else '（文の無いターン）'}\n\n{reply}\n" for said, reply in turns)
    with open(path, "w", encoding="utf-8") as f:
        f.write(REPORTS_HEAD.format(talk=talk) + body)
    return path


def send(pane: PaneId, text: str, wait: bool, h: Term = term, until: Sequence[AgentStatus] = ()) -> PaneResult[TurnEnd]:
    try:
        status = h.prompt(pane, text, wait, until=until) if until else h.prompt(pane, text, wait)
        return {"pane": pane, "status": status, "detail": None}
    except h.Error as e:
        return {"pane": pane, "status": "failed", "detail": str(e)}


@dataclasses.dataclass(frozen=True)
class Talk:
    """ターンを送る相手の会話: 窓 pane・herdr の口 h・その会話の状態を Claude Code 自身に問う口 state（idle・busy・waiting・None を返す。口が None なら、
    ターンの終わりも herdr の見立てで待つ）・見直す前に間を置く口 pause。"""

    pane: PaneId
    h: Term = term
    state: Callable[[], TalkStatus | TalkState | None] | None = None
    pause: Callable[[], object] = lambda: time.sleep(POLL_S)


def _turn_over(pane: PaneId, h: Term, got: TalkStatus | TalkState | None) -> typing.Literal["idle", "blocked"] | None:
    """state() の答え got と herdr の見立てから、ターンの終わり方（idle・blocked）。まだ終わっていなければ None。"""
    if got == "idle":
        return "idle"
    if got == chat.WAITING:
        return "blocked"
    seen = h.agent(pane).get("agent_status")
    if got is None and seen in FINISHED:
        return "idle"
    return "blocked" if seen == "blocked" else None


def _turn_end(talk: Talk) -> typing.Literal["idle", "blocked"]:
    """動き出した後、Claude Code が idle を返すまで待つ。idle・blocked のどちらか。Claude Code が waiting（確かめの画面で人の答えを
    待つ）を返せば blocked。state() が None（会話が見えない）の回は herdr の見立てを使う。"""
    assert talk.state is not None   # 呼ぶ側は、状態を問う口が在るときだけ呼ぶ
    while True:
        over = _turn_over(talk.pane, talk.h, talk.state())
        if over:
            return over
        talk.pause()


def _held(end: TurnEnd) -> typing.Literal["blocked", "stalled"] | None:
    """待って送った文の結末 end が、次を続けない物ならその語（blocked のほかは、動き出したのを見ていないので stalled）。続けてよければ None。"""
    if end in FINISHED:
        return None
    return "blocked" if end == "blocked" else "stalled"


def catchup_then_second(talk: Talk, number: int, second: str | None, *, catchup: str, earlier: str | None = None) -> SendWord:
    """結末の語 sent・blocked・stalled・send_failed のどれかを返す。second が None なら 1 ターン目だけ送る。
    catchup は送るコマンドの名前（例 /attention:catchup）。入口がアカウントのプラグインから組み立てて渡す。
    talk は送る相手の会話（Talk）。earlier は前の会話の報告を残したパス（keep_report。無ければ None）。"""
    pane, h = talk.pane, talk.h
    if second is None:
        only = send(pane, f"{catchup} {number}", False, h)
        return "sent" if only["status"] == "sent" else "send_failed"
    first = send(pane, f"{catchup} {number}", True, h, until=("working", "blocked") if talk.state else ())
    if first["status"] == "failed":
        return "send_failed"
    end = first["status"]
    if talk.state is not None and end == "working":
        try:
            end = _turn_end(talk)
        except h.Error:   # 長い 1 ターン目の間に窓が閉じた・herdr が落ちた。ほかの PR の結末を道連れにしない
            return "send_failed"
    if held := _held(end):
        return held
    second_result = send(pane, with_carry(second, catchup, earlier), False, h)
    return "sent" if second_result["status"] == "sent" else "send_failed"


BUSY: tuple[AgentStatus, ...] = ("working", "blocked")   # herdr の見立てで、会話がターンの途中か確かめの画面で止まっている
TYPING: typing.Final = "typing"   # 入力フィールドに人の打ちかけの字が在るか、入力フィールドが見えない（打つと字が混ざる・消える）


def free(pane: PaneId, h: Term = term, busy: bool = True) -> typing.Literal["busy", "typing"] | None:
    """会話に今 1 行を打ってよいか。打ってよければ None、だめなら busy（herdr の見立てでターンの途中か確かめの画面）か TYPING。
    入力フィールドの薄字（Claude Code の次の文の候補）は打ちかけと数えない（claudex.typed）。窓を読めなければ h.Error。
    busy が偽なら herdr の見立ては見ない（Claude Code 自身が idle を返した直後。会話が裏に待ちのコマンドを残すと、herdr はターンが
    終わっても working と見続ける。上の #2003 の件）。"""
    if busy and h.agent(pane).get("agent_status") in BUSY:
        return "busy"
    box = chat.typed(h.read(pane, 40, ansi=True))
    return TYPING if box is None or box else None


def _type_one(talk: Talk, text: str, last: bool, ended: bool) -> tuple[SendWord | None, bool, bool]:
    """in_order の 1 本を打つ。last は最後の 1 本か、ended は前の 1 本の終わりを Claude Code 自身の idle で見たか。
    (止まる結末の語。続けてよければ None, この 1 本を打ったか, この 1 本の終わりを idle で見たか)。"""
    pane, h = talk.pane, talk.h
    try:
        if ended:
            talk.pause()
        held = free(pane, h, busy=not ended)
    except h.Error:
        return "send_failed", False, False
    if held:
        return held, False, False
    got = send(pane, text, False, h) if last else send(pane, text, True, h, until=("working", "blocked") if talk.state else ())
    if last or got["status"] == "failed":
        sent = got["status"] == "sent"
        return "sent" if sent else "send_failed", sent, False
    end, idle = got["status"], ended
    if talk.state is not None and end == "working":
        try:
            end = _turn_end(talk)
        except h.Error:
            return "send_failed", True, False
        idle = end == "idle"
    return _held(end), True, idle   # 続けない回も、打った 1 本は数える


def in_order(talk: Talk, commands: Sequence[str]) -> tuple[SendWord, int]:
    """commands（1 行ずつのコマンド）を、前のターンが終わってから 1 本ずつ順に打つ。(結末の語, 打った本数) を返す。
    結末の語は sent（全部打った）・busy・typing（打つ前に会話が手すきでない・入力フィールドに字が在る）・blocked・stalled・send_failed。
    どの 1 本も、打つ直前に free で確かめる。最後の 1 本は終わりを待たずに打つ（catchup_then_second の 2 ターン目と同じ）。
    途中の 1 本の終わりは catchup_then_second の 1 ターン目と同じに見る（state が有れば Claude Code 自身の状態で）。Claude Code が
    idle を返して終えた後は、画面が描き直されるまで 1 回 pause してから、入力フィールドだけを見る（free の busy を偽に）。"""
    ended = False
    for i, text in enumerate(commands):
        word, typed, ended = _type_one(talk, text, i + 1 == len(commands), ended)
        if word is not None:
            return word, i + typed
    return "sent", len(commands)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pane", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    jsonio.dump({"turn": send(a.pane, a.text, a.wait)}, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
