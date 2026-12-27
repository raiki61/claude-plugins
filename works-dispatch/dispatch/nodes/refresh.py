#!/usr/bin/env python3
"""refresh ノード: 古い版のプラグインで動いている会話を、手の空いた時に新しい版へ替える（自分の窓に /reload-plugins を打つ）。
流れ（いつ呼ぶか）はターンの終わりのフック refresh_hook.py が持つ。

起きている会話は、起きた時か最後の /reload-plugins の時に読んだプラグインのまま動く。/clear では替わらない（2026-10-17 に
Claude Code 2.1.302 の実物で、プラグインを更新した後の /clear の SessionStart のフックが前の版の置き場から走るのを見た）。替えるのは
/reload-plugins か起動し直し（Claude Code の文書 plugins/loading の「Loaded, in the running session」）。

古いかは時刻で決める。会話の処理（Claude Code）が起きた時刻と、この会話に前に /reload-plugins を打った時刻（属性 company.reloaded。
処理の番号と組で控える）の遅い方より後に、入れた物の控え（installed_plugins.json）のどれかのプラグインが更新されていれば古い。
どのプラグインの版を読んだかは外から読めないので、更新の時刻で比べる。人や配るツールが手で打った /reload-plugins は控えに無いので、
その後のターンの終わりにもう 1 度打つことがある（害は無い）。

打つのは、herdr が会話の手が空いたと見ていて（idle・done）、入力フィールドが空のときだけ。ターンの途中・入力フィールドに字が在る（人が書いている）
ときは打たず、次のターンの終わりにもう一度見る。同じターンの終わりに待ち受けのフック（wake_window.clear_now）が窓に /clear を打つ会話
（結果報告し終えた fresh の部署・区切りの印 company.rest の在る会話）では、/clear が完了して属性に印が付くのを待ってから打つ（2 つの
打ち込みを重ねない）。/reload-plugins は裏で待っているフック（asyncRewake の待ち受け）を止めない
（2026-10-17 に 2.1.302 で、待ち受けの最中に打っても、待ち受けが終わって会話を再開させるのを見た）。前の版で立った待ち受けは、
タスクを渡す前に自分で今入っている版に替わる（wake_wait.newer_self）。
"""

from __future__ import annotations

import json
import os
import typing

from kit import timex
import deptattrs
from nodes import role
from ports import chat, chat_talk

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from depttypes import ReloadEnd
    from collections.abc import Callable
    from talktypes import PluginEntry, PluginRecord
    from porttypes import AgentStatus, Term

RELOAD = chat.RELOAD   # 起きている会話にプラグインを読み直させる打ち込み（会話の口の物）
ATTR = "reloaded"           # 属性 company.reloaded = "<会話の処理の番号> <打った時刻（秒）>"
IDLE: tuple[AgentStatus, ...] = ("idle", "done")     # herdr が会話の手が空いたと見る状態（done はターンを終えたまま見られていない物）
BUSY: tuple[AgentStatus, ...] = ("working", "blocked")
LOOKS = 15                  # ターンの終わりのすぐ後は、まだ動いていると出ることがある。/clear が済むのも待つ。この回数だけ見直す


def installed_file(plugin_root: str | None) -> str | None:
    """このプラグインの置き場（<設定のフォルダ>/plugins/cache/<マーケット>/<プラグイン>/<版>）から、入れた物の控えのパス。
    置き場の外（リポジトリの checkout から読んだ物など）なら None。"""
    parts = os.path.normpath(plugin_root or "").split(os.sep)
    if len(parts) < 5 or parts[-4] != "cache":
        return None
    return os.sep.join(parts[:-4] + [chat_talk.PLUGINS_FILE])


def _applies(entry: PluginEntry, cwd: str) -> bool:
    """その控えの 1 件が、この場所の会話に読み込まれる物か（user の物か、この場所を含むプロジェクトの物）。"""
    if entry.get("scope", "user") == "user":
        return True
    project = entry.get("projectPath")
    if not project:
        return False
    here, there = os.path.realpath(cwd), os.path.realpath(project)
    return here == there or here.startswith(there.rstrip(os.sep) + os.sep)


def newest_update(path: str, cwd: str) -> float | None:
    """控えのうち、この場所の会話に効くプラグインの、いちばん新しい更新の時刻（秒）。読めなければ None。"""
    try:
        with open(path, encoding="utf-8") as f:
            record: PluginRecord = json.load(f)
        plugins = record.get("plugins") or {}
    except (OSError, ValueError, AttributeError):
        return None
    times = [timex.epoch(e.get("lastUpdated") or e.get("installedAt"))
             for entries in plugins.values() if isinstance(entries, list)
             for e in entries if isinstance(e, dict) and _applies(e, cwd)]
    return max((t for t in times if t is not None), default=None)


def reloaded_at(mark: str | None, pid: int | None) -> float | None:
    """属性の控えのうち、この処理に打った時刻。別の処理（起動し直す前の会話）の控えなら None。"""
    parts = (mark or "").split()
    if len(parts) == 2 and parts[0] == str(pid):
        try:
            return float(parts[1])
        except ValueError:
            return None
    return None


def stale(newest: float | None, started: float | None, reloaded: float | None = None) -> bool:
    """読み込んだ後に更新されたプラグインが在るか。"""
    if newest is None or started is None:
        return False
    return newest > max(started, reloaded or 0)


def clearing(attrs: deptattrs.Attrs) -> bool:
    """このターンの終わりに、待ち受けのフックが窓に /clear を打つ会話か（打ち終えると属性の印が替わり、偽になる）。"""
    ask = attrs.ask
    return bool(attrs.rest or ask and attrs.fresh == role.FRESH and attrs.delivered == ask
                and attrs.cleared != ask)


def _window_state(pane: PaneId, h: Term) -> typing.Literal["busy", "unseen", "typing"] | None:
    """今の窓の見立ての語（busy・unseen・typing）。手が空いていて入力フィールドが空なら None。"""
    try:
        state = h.agent(pane).get("agent_status")
        if state not in IDLE:
            return "busy" if state in BUSY else "unseen"
        box = chat.typed(h.read(pane, 40, ansi=True))
    except h.Error:
        return "unseen"
    if box is None:
        return "unseen"
    return "typing" if box else None


def reload_when_free(pane: PaneId, h: Term, pause: Callable[[], object], type_in: Callable[[str], object], hold: Callable[[], object] = lambda: False) -> ReloadEnd:
    """手が空いていて入力フィールドが空なら、窓に /reload-plugins を type_in(RELOAD) で打つ（呼ぶ側が、打った字を控えてから打つ
    keys.type_command を渡す。ノードはほかのノードを読まない）。hold() が真の間（ほかのフックが窓に打つ途中）は待つ。書く口。
    結末の語を返す: sent（打った）・busy（ターンが続いている）・typing（入力フィールドに字が在る）・clearing（/clear が済まない）・
    unseen（窓を読めない・形が見えない）・failed（herdr が受け付けない）。"""
    status: ReloadEnd = "unseen"
    for _ in range(LOOKS):
        pause()
        if hold():
            status = "clearing"
            continue
        seen = _window_state(pane, h)
        if seen == "typing":
            return seen   # 人が書いている文を壊さない（薄字の候補は数えない）
        if seen is None:
            try:
                type_in(RELOAD)
            except h.Error:
                return "failed"
            return "sent"
        status = seen
    return status


def mark_value(pid: int | None, now: float) -> str:
    return f"{pid} {int(now)}"

