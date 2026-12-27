"""UNIX 時刻（秒）と字の間の書き換え。

前は同じ strftime と fromisoformat の 1 行を、画面に出す所・ログに書く所・外のツールの時刻を読む所が別々に持っていた。人に見せる字は
この機械の時刻、ファイルと外のツールに渡す字は UTC、と使い分ける。
"""

from __future__ import annotations

import datetime
import time

__all__ = ["epoch", "local", "utc", "when"]


def local(at: float, form: str = "%m-%d %H:%M") -> str:
    """時刻 at を、この機械の時刻の字にする（人に見せる字）。form は strftime の形。"""
    return time.strftime(form, time.localtime(at))


def when(at: float | None) -> str:
    """無いかもしれない時刻を表に出す字。無ければ「-」。"""
    return local(at) if at else "-"


def utc(at: float) -> str:
    """時刻 at を、ISO 8601 の UTC の字（2026-12-27T01:02:03Z）にする（記録と、外のツールに渡す字）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def epoch(text: object) -> float | None:
    """ISO 8601 の字（末尾が Z か時差）の UNIX 時刻。字でないか読めなければ None。"""
    if not isinstance(text, str):
        return None
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
