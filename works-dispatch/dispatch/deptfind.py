"""起動した裏の会話を、会話の一覧から探す段（部署を立てる `deptstart.py` が呼ぶ）。会話を起動する処理や部署の属性は持たない。

deptstart.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5）。
"""

from __future__ import annotations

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


def _shown_on_screen(screen: str, items: Iterable[Session]) -> Session | None:
    """画面に起きたと出た id の、一覧（items）の会話。画面に出ていないか、一覧に無ければ None。"""
    shown = BACKGROUNDED.search(screen)
    if not shown:
        return None
    # 画面には起きたと出た: 一覧のその id の会話を使う（名前の字が一覧で違って見えるときも拾う）
    return next((s for s in items if (s.get("id") or "").startswith(shown.group(1))
                 or (s.get("sessionId") or "").startswith(shown.group(1))), None)


def started(ports: Ports, config_dir: str | None, name: str, path: str, pane: PaneId) -> Session | Refused:
    """起動した裏の会話を、そのアカウントの会話の一覧（終わった物も）から、名前と場所で探す。無ければ訳。
    出るまで STARTED_LOOKS 回まで見直す。見つからなければ、ペインの画面の終わりを訳に添える。"""
    tail = ""
    for look in range(STARTED_LOOKS):
        if look:
            ports.pause()
        try:
            items = ports.list_sessions(config_dir, include_done=True)
        except chat.Error as e:
            return Refused(f"起動した後に会話の一覧を読めない（{e}）")
        mine = [s for s in items if s.get("name") == name and s.get("cwd") and filex.inside(s["cwd"], path)]
        if mine:
            return max(mine, key=lambda s: s.get("startedAt") or 0)
        try:
            screen = ports.term.read(pane, 6)
        except term.Error as e:
            screen = f"画面も読めない（{e}）"
        tail = " ".join(screen.split())[-300:]
        hit = _shown_on_screen(screen, items)
        if hit is not None:
            return hit
    return Refused(f"打ち込んだが、会話の一覧に「{name}」の裏の会話が出ない（{STARTED_LOOKS} 回見た。画面の終わり: {tail}）")
