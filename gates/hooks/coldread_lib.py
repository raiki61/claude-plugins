"""coldread-gate.py の部品: OS のファイルと git の扱い(ロック・原子的な書き込み・控えと記録の読み書き・git の呼び方)。

ゲートの決まり(置き場・上限の値・知らせの文)を持たず、標準ライブラリだけを使う。使い回せる物の置き場で、2 つ目のプラグインが要る
ときに libs/ へ切り出す元になる(docs/standards/shared-libraries.md の決まり 1)。続けられる失敗は、呼ぶ側が渡す warn(何が, 訳) で知らせて
続ける。例外を外へ出すかは、各関数の docstring に書く。"""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Iterable, Iterator
from typing import IO, Any, Callable, NewType
if sys.platform == "win32":
    import msvcrt
else:
    import fcntl
if sys.version_info >= (3, 11):
    import tomllib

__all__ = ["CAN_READ_TOML", "Commit", "drop_oldest", "git_bytes", "git_text", "GitRoot", "json_lines", "locked", "read_dict", "read_toml", "RelPath",
           "remove_file", "replace_text", "rotate", "safe_name", "tail_lines", "write_private"]

# git の作業ツリーのルート・commit の SHA・ルートからのパス(区切りは /)。どれも字なので、並べて渡すときに取り違えないよう型を分ける
GitRoot = NewType("GitRoot", str)
Commit = NewType("Commit", str)
RelPath = NewType("RelPath", str)
Warn = Callable[[str, object], None]   # 続けられる失敗の知らせ方(何が, 訳)

GIT_TIMEOUT = 5   # git 1 回の上限(秒)。PostToolUse のフックの timeout(10s)に収める。超えたら静的な読みだけにする


def _acquire(f: IO[bytes]) -> None:
    """開いたロックのファイル f を排他で取る。取れるまで待つ。
    Windows の LK_LOCK は約 10 秒待つと EDEADLK で諦めるので、POSIX の flock と同じく取れるまで取り直す(並ぶ書き手が多いと
    10 秒を超えて待つ。諦めてロック無しで書くと片方の行を消す。2026-10-19 の windows-latest で 40 本の書き手のうち 1 本が落ちた)。"""
    if sys.platform == "win32":
        f.seek(0)
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                return
            except OSError as exc:
                if exc.errno != errno.EDEADLK:
                    raise
    else:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)


def _release(f: IO[bytes]) -> None:
    if sys.platform == "win32":
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(path: str, warn: Warn) -> Iterator[None]:
    """path の隣の .lock を排他で取る間だけ中を走らせる(並ぶフックが同じ帳面を読み書きして、片方の行を消さない)。
    ロックの置き場を作れない・ロックを取れないときは、warn で知らせてロック無しで走る。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        f = open(path + ".lock", "a+b")
    except OSError as exc:
        warn("ロックを取れない(%s)" % path, exc)
        yield
        return
    with f:
        try:
            _acquire(f)
        except OSError as exc:
            warn("ロックを取れない(%s)" % path, exc)
            yield
            return
        try:
            yield
        finally:
            _release(f)


def read_dict(path: str, warn: Warn | None = None, what: str = "") -> dict[str, Any] | None:
    """path の JSON の物(dict)。無ければ None。壊れている・読めない・物でないときも None で、warn を渡せば warn(what, 訳) で知らせる
    (無いのは知らせない)。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        if not isinstance(got, dict):
            raise ValueError("JSON の物でない(%s)" % type(got).__name__)
        return got
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        if warn:
            warn(what, exc)
        return None


CAN_READ_TOML = sys.version_info >= (3, 11)   # TOML を読む標準ライブラリ(tomllib)が在るか


def read_toml(text: str) -> dict[str, Any] | None:
    """TOML の字 text の中身。TOML を読む標準ライブラリの無い Python(3.10 以前)では None。TOML でなければ ValueError。"""
    if sys.version_info >= (3, 11):
        return tomllib.loads(text)
    else:
        return None


def json_lines(rows: Iterable[object]) -> str:
    """rows を JSON の行(1 つ 1 行)の字にする。"""
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def replace_text(path: str, text: str) -> None:
    """path を text に替える。一時のファイルに書き切ってから名前を替えるので、読む口は書きかけを見ない。一時のファイルは
    口(プロセス)とスレッドごとに分ける(並んだ口どうしと、1 つの口で並べた読み手どうしで、同じ一時のファイルを取り合わない)。
    名前は <path>.<pid>.<スレッド>.tmp で、置き場を見て回る口は .tmp で終わる名前を控えに数えない。書けなければ OSError。"""
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def write_private(path: str, text: str, append: bool = False) -> None:
    """path に text を、本人だけが読める権限(0600)で書く(append なら末尾に足す)。本文や指摘を持つ物に使う。書けなければ OSError。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC), 0o600)
    with os.fdopen(fd, "a" if append else "w", encoding="utf-8") as f:
        f.write(text)


def remove_file(path: str, warn: Warn, what: str) -> None:
    """path を消す。もう無ければ何もしない。消せなければ warn(what, 訳) で知らせる。"""
    try:
        os.remove(path)
    except FileNotFoundError:  # noqa: S110
        pass   # もう無い: 消す物は無い
    except OSError as exc:
        warn(what, exc)


def drop_oldest(folder: str, keep: int) -> None:
    """folder の中を、新しい keep 個を残して古い順に消す。見て回る間に、並んだ口が名前を替えたか消した物(replace_text の一時の
    ファイルなど)は飛ばす。消せなければ OSError。"""
    found = []
    for e in os.scandir(folder):
        with contextlib.suppress(FileNotFoundError):
            found.append((e.stat().st_mtime, e.path))
    for _, path in sorted(found)[:-keep]:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)


def rotate(path: str, limit: int, warn: Warn) -> None:
    """path が limit(バイト)を超えていたら <path>.1 に替える(前の .1 は消える)。替えるかはロックの中で測り直して決める(並ぶ口が
    同時に超えたのを見て続けて替えると、先の口が替えた後の短い記録を後の口がまた .1 に替え、前の .1 の中身が消える)。
    替えられなければ warn で知らせる(書き足しは続けてよい)。"""
    try:
        if os.path.getsize(path) <= limit:
            return
        with locked(path, warn):
            if os.path.getsize(path) > limit:
                os.replace(path, path + ".1")
    except FileNotFoundError:  # noqa: S110
        pass   # ほかの口が先に替えたか消した: 替える物が無い
    except OSError as exc:
        warn("記録を回せない(%s。書き足しは続ける)" % path, exc)


def tail_lines(path: str, n: int, chunk: int = 256 << 10) -> list[str]:
    """path の最後の n 行(行末は外す)。末尾の chunk バイトだけを読む(途中から読んだ最初の欠けた行は捨てる)。
    バイトで読むので、行末は字で読むときのように \n にそろわない。Windows で書いた記録の行末 \r\n の \r も外す(残すと、行の
    最後の列の値が \r 付きになり、deny_streak が同じ書き手の行を数えない)。読めなければ OSError。"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        start = max(0, f.tell() - chunk)
        f.seek(start)
        data = f.read()
    lines = [line.rstrip("\r") for line in data.decode("utf-8", errors="replace").split("\n")]   # splitlines は \x0c なども切る
    if lines and not lines[-1]:
        lines.pop()   # 最後の行末の後の空
    return (lines[1:] if start else lines)[-n:]


def safe_name(name: str) -> str:
    """name を、ファイルの名前に使える字(英数字と _ と -)だけにする。"""
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def git_bytes(args: list[str], cwd: str, stdin: bytes | None = None) -> bytes | None:
    """git を読み取りで走らせ、標準出力(bytes)を返す。失敗・時間切れは None。index の lock を取らない(並行の会話と競らない)。
    stdin(bytes)を渡せば標準入力に流す(cat-file --batch・check-attr --stdin)。"""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], input=stdin, capture_output=True, timeout=GIT_TIMEOUT,
                           env=dict(os.environ, GIT_OPTIONAL_LOCKS="0", LC_ALL="C"))   # 訳されない形で読む(coldread_doc_record の OWN_COMMIT_MSGS)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def git_text(args: list[str], cwd: str) -> str | None:
    """git_bytes の標準出力を字で返す(UTF-8 で読み、読めない字は置き換える)。失敗・時間切れは None。
    パス・ブランチの名前など、字として扱う出力はこれで読む(commit の SHA のように bytes のまま比べる物は git_bytes)。"""
    out = git_bytes(args, cwd)
    return None if out is None else out.decode("utf-8", "replace")
