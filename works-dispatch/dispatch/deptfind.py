"""起動した裏の会話を、会話の一覧から探す段（部署を立てる `deptstart.py` が呼ぶ）。会話を起動する処理や部署の属性は持たない。

deptstart.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5）。
"""

from __future__ import annotations

import dataclasses
import re
import typing

from kit import filex
from kit.outcome import Refused
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Iterable
    from porttypes import Session
    from wiring import Ports


# 起動した裏の会話が会話の一覧に出るのを見る回数（1 回ごとに ports.pause）。Windows の `claude --bg` は、裏の会話を受ける
# 仕組み（background service）を起動するのに 2〜3 秒かかり、その間もペインの前のプロセスを見る口（shell_in_front）は戻ったと
# 答える（2026-10-16 に Windows 11 ARM64 の Claude Code 2.1.301 で、打ってから一覧に出るまで 2.7 秒を測った）。1 回だけ
# 見ると、立った会話を見落として launch_failed にし、attach を打たなかった（まっさらな環境での 4 回目の試しの 2）。
STARTED_LOOKS = 20


# `claude --bg` が起動した後にペインへ出す行（「backgrounded · <短い id> · <名前>」）。一覧より先に画面に出ることがある
BACKGROUNDED = re.compile(r"backgrounded\s*·\s*([0-9a-f]{6,})\s*·")


@dataclasses.dataclass(frozen=True)
class Unsure(Refused):
    """会話を見つけられないが、起きていないとも言い切れない（一覧か端末を読めない・起動のコマンドがまだ前に居る・画面には起きたと出た）。"""


def _shown_on_screen(screen: str, items: Iterable[Session]) -> Session | None:
    """画面に起きたと出た id の、一覧（items）の会話。画面に出ていないか、一覧に無ければ None。"""
    shown = BACKGROUNDED.search(screen)
    if not shown:
        return None
    # 画面には起きたと出た: 一覧のその id の会話を使う（名前の字が一覧で違って見えるときも拾う）
    return next((s for s in items if (s.get("id") or "").startswith(shown.group(1))
                 or (s.get("sessionId") or "").startswith(shown.group(1))), None)


@dataclasses.dataclass(frozen=True)
class _Missed:
    """1 回見て、会話が見つからなかった。tail はペインの画面の終わり（一覧を読めなければその訳）、empty は、一覧と画面を読めて、画面にも
    起きたと出ていないか。"""

    tail: str
    empty: bool


def _look(ports: Ports, config_dir: str | None, name: str, path: str, pane: PaneId) -> Session | _Missed:
    """started の、会話の一覧とペインの画面を 1 回見る段。"""
    try:
        items = ports.list_sessions(config_dir, include_done=True)
    except chat.Error as e:
        return _Missed(f"会話の一覧を読めない（{e}）", False)
    mine = [s for s in items if s.get("name") == name and s.get("cwd") and filex.inside(s["cwd"], path)]
    if mine:
        return max(mine, key=lambda s: s.get("startedAt") or 0)
    try:
        screen = ports.term.read(pane, 6)
    except term.Error as e:
        return _Missed(f"画面も読めない（{e}）", False)
    return _shown_on_screen(screen, items) or _Missed(" ".join(screen.split())[-300:], not BACKGROUNDED.search(screen))


def started(ports: Ports, config_dir: str | None, name: str, path: str, pane: PaneId) -> Session | Refused:
    """起動した裏の会話を、そのアカウントの会話の一覧（終わった物も）から、名前と場所で探す。
    出るまで STARTED_LOOKS 回まで見直す（一覧を読めない回も見直す）。見つからなければ、ペインの画面の終わりを添えた訳。最後に一覧と画面を読めて、
    起動のコマンドが終わってシェルが前に戻り、画面にも起きたと出ていなければ、起きていない（Refused）。ほかは Unsure。"""
    got = _look(ports, config_dir, name, path, pane)
    for _ in range(STARTED_LOOKS - 1):
        if not isinstance(got, _Missed):
            break
        ports.pause()
        got = _look(ports, config_dir, name, path, pane)
    if not isinstance(got, _Missed):
        return got
    why = f"打ち込んだが、会話の一覧に「{name}」の裏の会話が出ない（{STARTED_LOOKS} 回見た。画面の終わり: {got.tail}）"
    try:
        ended = ports.term.shell_in_front(pane)
    except term.Error:
        ended = False
    return Refused(why) if ended and got.empty else Unsure(why + "。始まっていないとは言い切れないので、会話が動いているかをこのペインで見る")
