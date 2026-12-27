"""使い回せる部品（ライブラリの元）。標準ライブラリだけを読み、launch-auth の言葉（中継・宣言・会話の印）を知らない物だけを置く。

2 つ目のプラグインが同じ関数を要るときに、リポジトリの libs/ へ切り出せる形に保つ（docs/standards/shared-libraries.md の決まり 1・3・4）。
使う側は `__all__` に在る名前だけを使い、向きは tach.toml の kit（depends_on = []）が守る。

- ファイル: replace（原子的な書き込み）・append_once（無い行だけを足す）・read_dict と stream_dict（JSON の物を読む）
- パス: bash_path と native_path（Windows の path と Git Bash の path の書き換え）・without_place（PATH の字から置き場を 1 つ抜く）
- プロセス: become（ほかのプログラムに替わる）
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import typing

if typing.TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

__all__ = ["append_once", "bash_path", "become", "native_path", "read_dict", "replace", "stream_dict", "without_place"]


def replace(path: pathlib.Path, text: str, mode: int) -> None:
    """path（pathlib.Path）を、権限 mode の text に替える。別の処理が同じ時に読んでも半端な中身を見せないよう、横に書いてから置き換える。"""
    tmp = path.with_name(".%s.%d" % (path.name, os.getpid()))
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.chmod(mode)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):   # 置き換えられなかった横の書きかけを残さない
            tmp.unlink()


def append_once(path: str, line: str) -> None:
    """path の終わりに line（改行まで）を足す。同じ字が既に在れば足さない。前の中身は消さない。"""
    with open(path, "a+", encoding="utf-8") as f:
        f.seek(0)
        if line not in f.read():
            f.write(line)


def stream_dict(stream: typing.TextIO) -> dict[str, object]:
    """開いたファイル（フックの標準入力など）の JSON の物（dict）。読めない・物でなければ空の dict。"""
    try:
        got = json.load(stream)
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def read_dict(path: pathlib.Path) -> dict[str, object]:
    """path のファイルの JSON の物（dict）。無い・読めない・物でなければ空の dict。"""
    try:
        with open(path, encoding="utf-8") as f:
            return stream_dict(f)
    except (OSError, ValueError):   # ValueError は、path の字がファイルの名前にならないとき
        return {}


def bash_path(path: str, nt: bool = os.name == "nt") -> str:
    """Windows の path（C:\\Users\\…）を Git Bash の PATH に書ける形（/c/Users/…）に直す。ほかの OS ではそのまま。"""
    if not nt:
        return path
    path = path.replace("\\", "/")
    m = re.match(r"([A-Za-z]):(/.*)?$", path)
    return "/%s%s" % (m.group(1).lower(), m.group(2) or "") if m else path


def native_path(path: str, nt: bool = os.name == "nt") -> str:
    """bash_path の逆。Git Bash の形（/c/Users/…）を Windows の path（C:/Users/…）に直す。ほかの OS ではそのまま。"""
    m = re.match(r"/([A-Za-z])(/.*)?$", path) if nt else None
    return "%s:%s" % (m.group(1).upper(), m.group(2) or "/") if m else path


def without_place(path: str, place: str, cwd: str | None = None) -> str:
    """PATH の字 path から、place と物理の同じ置き場（symlink・相対・末尾の / を解いた先が同じ）の要素と空の要素を抜いた字。
    相対の要素は cwd（省けば今の作業のフォルダ）から解く。"""
    base = cwd or os.getcwd()

    def same(entry: str) -> bool:
        try:
            return os.path.samefile(os.path.join(base, native_path(entry)), os.path.join(base, native_path(place)))
        except OSError:   # 無い・読めない要素は place と同じでない
            return False

    return os.pathsep.join(e for e in path.split(os.pathsep) if e and not same(e))


def become(argv: list[str], env: Mapping[str, str]) -> int:
    """argv を起動する。POSIX では置き換わる（終わりの値・シグナルをそのまま渡す）。Windows では子の終わりの値を返す。"""
    if os.name == "posix":
        os.execve(argv[0], argv, env)
    return subprocess.run(argv, env=env).returncode
