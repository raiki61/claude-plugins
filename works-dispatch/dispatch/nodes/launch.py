#!/usr/bin/env python3
"""launch ノード: 作業場のペインで、アカウントの Claude Code を起動する（設計書のセクション 2 の 6）。外に書く。

ペインのシェルに、アカウントの起動のコマンド（設定の accounts の command）を打ち込む。
`CLAUDE_CONFIG_DIR=… claude` の形は使わない。持ち主の claude はシェル関数で、既定のアカウントのトークンを入れてから起動するので、
設定のフォルダを替えても既定のアカウントで動いてしまう。herdr の agent start も使わない（素の claude を起動し、アカウントを選べない）。
打ち込む前に、ペインの前にシェルだけが居ることを確かめる。vim・dev server・別の会話が残っていれば打ち込まない（pane_busy）。
部署（入口の --task と、dispatch が開く PR・issue の部署）は start_background が、Claude Code の裏の会話（`claude --bg`）として部署の作業場で起動し、attach が同じ
ペインでその会話につなぐ（会社の形の設計 9.1）。持ち主のアカウントのコマンドはシェル関数のことがあり、鍵はその関数が入れる
（関数を通さずに打った回は blocked のまま進まなかった）ので、裏の会話も herdr のペインに打ち込んで起動する。
PR・issue の会話を前で動く会話として起動する start（`ATTENTION_CATCHUP_OPEN=0` を前に置き、`--settings templates/session-settings.json` を
付けた）は、2026-12-10 に PR・issue の会話を部署にしたときに消した（同じ 2 つは組み込みの役「PR」の設定が持つ。roleload.PR_SETTINGS。タスク 957fdb）。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import shlex
import sys
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ports import chat, term  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId
    from collections.abc import Callable
    from depttypes import LaunchRow, LaunchStatus, PaneResult
    from porttypes import Term

    Pause = Callable[[], object]   # 見直す前に間を置く口


def _quote(text: str, posix: bool) -> str:
    """シェルに 1 語で渡す形。POSIX のシェルは shlex の形、それ以外（Windows の PowerShell・cmd）は二重引用符で囲む。"""
    return shlex.quote(text) if posix else '"' + text.replace('"', '') + '"'


@dataclasses.dataclass(frozen=True)
class Shell:
    """作業場のペインのシェルの扱い方。posix は語の囲み方（None ならこの OS に合わせる）、pause は打ち込んだ後に、シェルが前に戻るのを見る間。"""
    posix: bool | None = None
    pause: Pause = lambda: time.sleep(1)

    def quote(self, text: str) -> str:
        """シェルに 1 語で渡す形（_quote）。"""
        return _quote(text, os.name != "nt" if self.posix is None else self.posix)


@dataclasses.dataclass(frozen=True)
class Talk:
    """起動する会話の中身。name は会話の名前、settings はその会話にだけ効く設定のファイル（None なら付けない）、text は最初の文（None なら
    付けず、会話は手の空いたまま居る）、model・effort は役の項目から入口が決めた値（会社の形の設計 4.8。rolelaunch.launch_flags。None なら
    旗を付けない）、resume は同じ id のまま続ける前の会話の長い id。"""
    name: str
    settings: str | None = None
    text: str | None = None
    model: str | None = None
    effort: str | None = None
    resume: str | None = None


BUSY = "作業場のペインの前で、シェルではない物が動いている（打ち込まない。そのペインを空けてから打ち直す）"


def _run_ready(h: Term, pane: PaneId, command: str, result: PaneResult[LaunchStatus], blocked_tail: str = "") -> PaneResult[LaunchStatus]:
    """ペインの前がシェルなら command（最初の文を付けた起動）を打ち、会話が始まるまで待って、result の status と detail を書いて返す。
    status は ready・pane_busy・blocked・launch_failed（result の始めの値）。blocked_tail は確認の画面で止まったときの訳に足す字。"""
    try:
        if not h.shell_in_front(pane):
            result.update({"status": "pane_busy", "detail": BUSY})
            return result
        h.run(pane, command)
        state = h.wait_ready(pane, until=term.STARTED)
        seen = h.agent(pane)
    except h.Error as e:
        result["detail"] = str(e)
        return result
    if state == "blocked":
        result.update({"status": "blocked", "detail": "起動した後に確認の画面で止まっている（フォルダの信頼・ログインなど）" + blocked_tail})
        return result
    if seen.get("agent") != chat.AGENT:
        result["detail"] = f"起動した後のペインに会話が見えない（agent={seen.get('agent')}, status={seen.get('agent_status')}）"
        return result
    result["status"] = "ready"
    return result


def _own_flags(talk: Talk, quote: Callable[[str], str]) -> str:
    """役の値で決まる起動の旗（--model・--effort）の字。値の無い旗は付けない。"""
    return "".join(f"--{k} {quote(v)} " for k, v in (("model", talk.model), ("effort", talk.effort)) if v)


def _label_pane(h: Term, pane: PaneId, label: str) -> str | None:
    """ペインに名前 label を付ける。付けられなければその訳の文、付けたら None。"""
    try:
        h.rename_pane(pane, label)
    except h.Error as e:
        return f"ペインに名前を付けられなかった（{e}）"
    return None


def _stops_at_prompt(h: Term, pane: PaneId, pause: Pause) -> bool:
    """打ち込んだコマンドでシェルが前に戻るのを待つ。戻る前に確認の画面で止まったら True。herdr の失敗はそのまま上げる。"""
    while not h.shell_in_front(pane):
        # 打ち込んだ直後は herdr がまだ会話を見つけておらず、agent get が agent_not_found で落ちる（herdr.wait_ready と同じ遅れ）。
        # 会話はそのまま始まるので、落ちた扱いにせず待って見直す
        try:
            status = h.agent(pane).get("agent_status")
        except h.Error as e:
            if getattr(e, "detail", None) != "agent_not_found":
                raise
            status = None
        if status == "blocked":
            return True
        pause()
    return False


def start_background(row: LaunchRow, pane: PaneId, talk: Talk, h: Term = term, shell: Shell = Shell()) -> PaneResult[LaunchStatus]:
    """部署の会話 talk（Talk）を裏で起動する: ペインに名前（row の label）を付け、
    `<アカウントのコマンド> --bg [--resume <会話の id>] --name <名前> --settings <ファイル> [--model <モデル>] [--effort <段>] [<最初の文>]` を打ち込み、シェルが前に戻る（--bg は起動してすぐ戻る）のを待つ。{pane, status, detail}。
    talk.resume が在れば、その会話を同じ id のまま裏で続ける（`claude --help` の --bg の「With --resume <session-id>, continues
    that session in the background under the same ID」）。status は sent（打ち込んで戻ったか、打ち込んだ後にペインを読めなくなった。会話が在るかは入口が会話の一覧で確かめる）・pane_busy・blocked（確認の画面で止まった）・launch_failed。
    gh のアカウントの鍵は、ここで環境変数として前に置いても裏の会話に届かない（--bg の会話は起動したシェルの環境を継がない。2026-10-16 に 2.1.301 で見た）ので、部署の属性から SessionStart のフックが入れる。
    確認の画面（フォルダの信頼など）で止まると、--bg も戻らない（2026-10-16 に信頼していないフォルダで見た）。herdr がその会話を
    blocked と見たら返す。期限は足さない（D5）。"""
    quote = shell.quote
    assert talk.settings is not None   # 裏の会話は、worktree を自分で作らせない設定のファイルを必ず付けて起動する
    command = (f"{row['account']['command']} --bg " + (f"--resume {quote(talk.resume)} " if talk.resume else "")
               + f"--name {quote(talk.name)} --settings {quote(talk.settings)} " + _own_flags(talk, quote)
               + ("" if talk.text is None else quote(talk.text))).rstrip()
    result: PaneResult[LaunchStatus] = {"pane": pane, "status": "launch_failed", "detail": None}
    try:
        if not h.shell_in_front(pane):
            result.update({"status": "pane_busy", "detail": BUSY})
            return result
        if row.get("label"):
            result["detail"] = _label_pane(h, pane, row["label"])
        h.run(pane, command)
    except h.Error as e:
        result["detail"] = str(e)
        return result
    result["status"] = "sent"
    shell.pause()
    try:
        if _stops_at_prompt(h, pane, shell.pause):
            result.update({"status": "blocked", "detail": "起動するときに確認の画面で止まっている（フォルダの信頼・ログインなど）。"
                                                          "そのペインで答えると会話が裏で始まる"})
    except h.Error as e:
        result["detail"] = f"起動を打ち込んだ後に、ペインの様子を読めなかった（{e}）"
    return result


# run_when_shell が、ペインの前にシェルが戻るのを見る回数と間（秒）。確認の画面に答えた後、起動の打ち込み（claude --bg）がシェルに
# 戻るのを待つ（役のフックの roleseat.take_seat が使う）
ATTACH_LOOKS, ATTACH_PAUSE = 20, 0.5


def run_when_shell(pane: PaneId, command: str, h: Term = term, pause: Pause | None = None, looks: int = ATTACH_LOOKS) -> bool:
    """ペインの前にシェルが戻るのを looks 回まで見て、戻ったら command を打ち込む。打てたら True、戻らなければ False。
    口の誤り（h.Error）は呼ぶ側へ投げる。"""
    pause = pause or (lambda: time.sleep(ATTACH_PAUSE))
    for look in range(looks):
        if look:
            pause()
        if h.shell_in_front(pane):
            h.run(pane, command)
            return True
    return False


def attach(row: LaunchRow, pane: PaneId, job: JobId, h: Term = term) -> PaneResult[LaunchStatus]:
    """同じペインで `<アカウントのコマンド> attach <id>` を打ち込み、裏の会話の画面をペインに出す。ペインを閉じても会話は続く
    （2026-10-16 に試した）。{pane, status: attached|launch_failed, detail}。"""
    try:
        h.run(pane, f"{row['account']['command']} attach {job}")
    except h.Error as e:
        return {"pane": pane, "status": "launch_failed", "detail": str(e)}
    return {"pane": pane, "status": "attached", "detail": None}


def end_stale_attach(pane: PaneId, h: Term = term) -> bool:
    """部署の窓の前に残った attach の画面を、Ctrl+Z でシェルに戻す。裏の処理が止まって会話が落ちた後も、attach は「Waking
    session …」のまま前に残る（Linux で見た。まっさらな環境での 7 回目の試しの 2）。`claude attach --help` は「Ctrl+Z drops back
    to your shell. The session keeps running either way.」と書き、Ctrl-C は attach を終わらせない（Linux の 2.1.301 で、生きた
    attach も止まった attach も確かめた。8 回目の試しの 3）。前に居るのが attach のときだけ送る。送ったら True。"""
    try:
        front = h.foreground(pane)
    except h.Error:
        return False
    if not chat.attach_view(front):
        return False
    h.send_keys(pane, "ctrl+z")
    return True


# 窓の前に居る物の見分け（front_kind）: シェルだけ・裏の会話を開いた attach の画面・窓の前で動く会話（`claude --resume <id>` などで
# 開いた、裏でない会話。herdr が会話と見る）・ほか（vim・dev server など）
SHELL, ATTACH, TALK, OTHER = "shell", "attach", "talk", "other"


def front_kind(pane: PaneId, h: Term = term) -> tuple[str, list[str]]:
    """窓の前に居る物の (種類, 前で動くコマンドの並び)。種類は SHELL・ATTACH・TALK・OTHER。読めなければ h.Error。"""
    if h.shell_in_front(pane):
        return SHELL, []
    commands = h.foreground(pane)
    if chat.attach_view(commands):
        return ATTACH, commands
    if h.agent(pane).get("agent") == chat.AGENT:
        return TALK, commands
    return OTHER, commands


def front_note(pane: PaneId, h: Term = term) -> str:
    """窓の前をシェルに戻せないときの、前に居る物と、持ち主が窓で閉じる手（訳に添える字）。"""
    try:
        kind, commands = front_kind(pane, h)
    except h.Error as e:
        return f"窓 {pane} を読めない（{e}）"
    shown = "・".join(commands)[:120] or "-"
    if kind == ATTACH:
        return f"前に裏の会話を開いた attach の画面（{shown}）が残り、Ctrl+Z と Esc でもシェルに戻らない。その窓で Ctrl+Z を押して閉じてから打ち直す"
    if kind == TALK:
        return (f"前で裏でない会話（{shown}）が動いている。その会話のターンが終わってから、その窓で {chat.EXIT} を打って閉じ、"
                "シェルが戻ってから打ち直す")
    if kind == OTHER:
        return f"前で会話でない物（{shown}）が動いている。それを終えてから打ち直す"
    return "シェルに戻った。打ち直す"


# 窓の前をシェルに戻すまでに見る回数（1 回ごとに pause）
SHELL_LOOKS = 10


def to_shell(pane: PaneId, h: Term = term, pause: Pause = lambda: time.sleep(1), looks: int = SHELL_LOOKS) -> bool:
    """窓の前の attach の画面を終わらせ、シェルが前に戻ったら True。Ctrl+Z の後、Claude Code 2.1.302 はシェルでなく会話の一覧の
    画面（claude agents）を出し、そこで Esc を押すとシェルに戻った（d7d50c。2.1.301 までは Ctrl+Z でシェルに戻った）ので、
    シェルが戻らなければ Esc を 1 回足す。前に attach が居なければ、シェルが居るかだけを返す。"""
    try:
        if h.shell_in_front(pane):
            return True
    except h.Error:
        return False
    return end_stale_attach(pane, h) and _shell_after_escape(pane, h, pause, looks)


def _shell_after_escape(pane: PaneId, h: Term, pause: Pause, looks: int) -> bool:
    """attach を終わらせた後、looks 回まで見てシェルが前に戻ったら True。戻らなければ Esc を 1 回足す。"""
    escaped = False
    for i in range(looks):
        pause()
        try:
            if h.shell_in_front(pane):
                return True
            if not escaped and i >= 1:
                h.send_keys(pane, "escape")
                escaped = True
        except h.Error:
            return False
    return False


def start_named(command: str, pane: PaneId, talk: Talk, h: Term = term, shell: Shell = Shell()) -> PaneResult[LaunchStatus]:
    """前の会話（持ち主の前で動く会話。窓口など）talk（Talk）を、そのペインのシェルで `<アカウントのコマンド> --name <名前> [--model <値>]
    [--effort <値>] [--settings <ファイル>] <最初の文>` で起動する。{pane, status: ready|pane_busy|blocked|launch_failed, detail}。"""
    quote = shell.quote
    assert talk.text is not None   # 窓の前で起動する会話には、最初の文を必ず付ける
    command = (f"{command} --name {quote(talk.name)} " + _own_flags(talk, quote)
               + (f"--settings {quote(talk.settings)} " if talk.settings else "") + quote(talk.text))
    return _run_ready(h, pane, command, {"pane": pane, "status": "launch_failed", "detail": None})


def close_confirm(pane: PaneId, h: Term = term, pause: Pause = lambda: time.sleep(1), looks: int = SHELL_LOOKS) -> bool:
    """起動した会話が始まる前の確認の画面（フォルダの信頼など）を Esc で取り消し、窓にシェルが戻るのを待つ。戻ったら True。確認には答えない
    （Esc は会話を始めずに終わる。docs/observed.md）。"""
    try:
        h.send_keys(pane, "escape")
        for _ in range(looks):
            pause()
            if h.shell_in_front(pane):
                return True
    except h.Error:
        return False
    return False


def bring_back(pane: PaneId, command: str, h: Term = term) -> str | None:
    """起動し直せなかったとき、ペインのシェルで command（前の会話へ戻るコマンド。`<コマンド> --resume <id>` か `<コマンド> attach <短い id>`）を
    打ち、会話が戻るのを待つ（戻った会話が動き出していても、手が空くのは待たない）。戻れば None、ほかは訳。"""
    try:
        if not h.shell_in_front(pane):
            return f"窓 {pane} の前にシェルが居ない"
        h.run(pane, command)
        state = h.wait_ready(pane, until=term.STARTED)
        seen = h.agent(pane)
    except h.Error as e:
        return str(e)
    if state == "blocked" or seen.get("agent") != chat.AGENT:
        return f"打った後に会話が見えない（{state}）"
    return None
