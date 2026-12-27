"""このプラグイン自身の事: 名前と標準エラーの 1 行、フックの会話の id、CLAUDE_PLUGIN_DATA に置く物（中継の置き場と会話の印）。"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import shutil
import sys
import time
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["NAME", "DataDir", "Hook", "say", "session_id"]

NAME = "launch-auth"
BIN = "bin"   # CLAUDE_PLUGIN_DATA の下の、中継の置き場
SESSIONS = "sessions"   # CLAUDE_PLUGIN_DATA の下の、もう見なくてよい会話の印（会話の id ごとに 1 つ。中継が効くか、知らせ済み）
KEEP = (BIN, SESSIONS)   # CLAUDE_PLUGIN_DATA に置く物。ほかの物は前の作りの残り（2026-12-13 までの控えの tickets など）なので消す
SESSION_DAYS = 30   # 打つ前のフックが触らずにこれだけ経った印は消す（終わった会話の物）
# フックの標準入力の JSON のうち、読むフィールド。Claude Code が書く外の値なので、中身の型は読む所で確かめる
Hook = typing.TypedDict("Hook", {"session_id": object, "tool_input": object}, total=False)
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")   # 印のファイルの名前にしてよい会話の id


def say(text: str) -> None:
    """標準エラーに、このプラグインの名前を頭に付けた 1 行を出す。"""
    sys.stderr.write("%s: %s\n" % (NAME, text))


def session_id(hook: Hook | None) -> str | None:
    """フックの入力の session_id。印のファイルの名前にできなければ None。"""
    sid = hook.get("session_id") if isinstance(hook, dict) else None
    return sid if isinstance(sid, str) and SESSION_ID.fullmatch(sid) else None


class DataDir:
    """CLAUDE_PLUGIN_DATA のフォルダ。同じアカウントの会話が 1 つを使い合う。"""

    def __init__(self, path: str) -> None:
        self._path = pathlib.Path(path)
        self._sessions = self._path / SESSIONS
        self.bin = self._path / BIN

    @classmethod
    def of(cls, env: Mapping[str, str]) -> DataDir | None:
        """env の CLAUDE_PLUGIN_DATA の物。無ければ None。"""
        path = env.get("CLAUDE_PLUGIN_DATA")
        return cls(path) if path else None

    def marked(self, sid: str) -> bool:
        """会話 sid に、もう打つ前に見なくてよい、の印が在るか。"""
        return os.path.isfile(self._sessions / sid)   # 読めない置き場も「無い」と見る

    def mark(self, sid: str) -> None:
        """会話 sid はもう打つ前に見なくてよい、の印を置く（既に在れば触って新しくする）。置けなければ黙る（次の Bash でまた見るだけ）。"""
        with contextlib.suppress(OSError):
            self._sessions.mkdir(parents=True, exist_ok=True)
            (self._sessions / sid).touch()

    def tidy(self) -> None:
        """KEEP に無い物と、古い会話の印を消す。消せない物は次の会話の開始に任せる。"""
        with contextlib.suppress(OSError):
            self._drop_leftovers()
            self._drop_old_marks()

    def _drop_leftovers(self) -> None:
        for old in self._path.iterdir():
            if old.name in KEEP or old.name.startswith("."):
                continue
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    old.unlink()

    def _drop_old_marks(self) -> None:
        cutoff = time.time() - SESSION_DAYS * 86400
        for mark in self._sessions.iterdir():
            with contextlib.suppress(OSError):
                if mark.stat().st_mtime < cutoff:
                    mark.unlink()
