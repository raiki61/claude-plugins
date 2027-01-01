"""ファイルの読み書きの部品: 原子的な書き込み・ファイルのロック・JSON Lines（ログ log.jsonl など）の足しと読み。

前は同じ処理を 6 か所（原子的な書き込み）と 2 か所（ロック）に写していて、名前の決まった一時ファイル（<名前>.tmp）を使う物は、
同じ時に 2 つが書くと互いの一時ファイルを上書きしえた。ログはロック無しで足し、読む 4 か所が読めない行を黙って飛ばしていた。
標準ライブラリに無い物なので、ここに 1 か所の実装を置く（機械が読む値の受け渡しの標準 docs/standards/machine-readable-values.md の
決まり 4・5）。macOS 付属の Python 3.9 でも読める形で書く（limits.py が herdr のタブバーから 3.9 で引く）。

- replace: 一時ファイル（同じフォルダに一意の名前）に書いてから差し替える。読む側は書きかけを見ない。
- write_json: 値を 1 行の JSON にして replace で書く。
- lock: 開いたファイルに掛けるロック（POSIX は flock、Windows は msvcrt.locking）。持つ処理が落ちれば OS が外す。
- try_lock・unlock: 呼ぶ側が開いて持っているファイルに、待たずに掛ける・外す（札や列のように、掛けたファイルを自分で消す物）。
- rotate: 大きくなり過ぎた JSON Lines のファイルを <名前>.1 に退ける（1 世代だけ残す）。
- append_line: ロックを取って 1 行足す。途中で書けなくなれば（ディスクの空きが無いなど）、書いた分を消して誤りを投げる（行は全部
  入るか、全く入らないか）。前に書いた処理が改行の前で落ちていれば、改行を補ってから足す（切れた行に次の行をつなげない。切れた行は、
  読む側が読めない行として出す）。
- read_jsonl: 書き終わった行（改行まで）だけを読み、読めない行を数えて返す（黙って飛ばさない）。
- read_dict: 控えの JSON（1 つの物）を読む。無い・読めない・物でなければ None（前は wakestate と limits_store に同じ物を写していた。タスク 8a91a7）。
- read_rows: read_jsonl の行だけが要る読み手の口（読めない行は標準エラーに知らせて飛ばす）。
- stream_dict: 開いたファイル（フックの標準入力など）から JSON の物を 1 つ読む。
- tail: 大きなファイルの終わりだけを読む。
- rmtree: フォルダを木ごと消し、消え切ったかを返す（Windows の読み取り専用と、一時の使用中では諦めない）。
- same: 2 つのパスが同じ場所か。
- folded: パスを、同じ場所なら同じ字になる形に直す（鍵にする・集まりと突き合わせる）。
- inside: cwd が置き場かその下か。リンクを辿った実際のパスで比べる（前はノードの 6 か所に写していた）。
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import shutil
import stat
import sys
import time
import typing
import uuid

if typing.TYPE_CHECKING:
    import types
    from collections.abc import Callable, Iterator, Sequence
    from _typeshed import StrPath, SupportsWrite

__all__ = ["LOCK_SUFFIX", "append_line", "bad_text", "folded", "inside", "lock", "read_dict", "read_jsonl", "read_rows", "replace", "rmtree", "rotate", "same", "stream_dict",
           "tail", "try_lock", "unlock", "warn", "write_json"]

LOCK_SUFFIX = ".lock"
REMOVE_WAIT = 2.0   # rmtree が Windows で消し直しを続ける長さ（秒。Go の testing.removeAll と同じ長さ）。外の仕事に足す期限（決まり D5）ではなく、自分の消し直しの限り


def replace(path: StrPath, text: str) -> None:
    """path を text に替える（一時ファイルに書いてから os.replace）。一時ファイルの名前は処理と乱数で一意にし、同じ時に書く物どうしで
    上書きし合わない。前のファイルが在れば、その権限を引き継ぐ（無ければ umask に従う）。"""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f".{os.path.basename(path)}.{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        try:
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        except FileNotFoundError:  # noqa: S110
            pass   # 新しく作るファイルは umask のまま
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_json(path: StrPath, value: object, **form: typing.Any) -> None:
    """path を value の JSON に替える（replace で書く。日本語はそのまま書く）。form は json.dumps に渡す形（indent・sort_keys）。"""
    replace(path, json.dumps(value, ensure_ascii=False, **form))


def _grab(f: typing.IO[bytes], wait: bool, pause: Callable[[float], object]) -> bool:
    """開いたファイル f のロックを取る。取れたか（wait が真なら、ほかが持っている間は待つ）。"""
    if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError as e:
                if e.errno not in (13, 36):   # EACCES・EDEADLOCK はほかが持っている。ほかの誤りは待たずに投げる
                    raise
            if not wait:
                return False
            pause(0.2)
    else:
        import fcntl
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            return False
        return True


def _no_wait(_seconds: float) -> None:
    """待たずに 1 度だけ試すロックの、間を置く口（呼ばれない）。"""


def try_lock(f: typing.IO[bytes]) -> bool:
    """開いたファイル f に、待たずに排他のロックを掛ける。掛かったか（ほかが持っていれば偽）。閉じるか unlock で外れる。"""
    return _grab(f, False, _no_wait)


def unlock(f: typing.IO[bytes]) -> None:
    """掛けたロックを外す（Windows は閉じたときの外しが遅れうるので、閉じる前に外す）。"""
    if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def lock(path: str, wait: bool = True, pause: Callable[[float], object] = time.sleep) -> Iterator[bool]:
    """path のファイルにロックを掛けて持つ。wait が真なら、ほかが持っている間は待つ（True を渡す）。偽なら待たず、取れなければ
    False を渡す。ロックのファイルは消さない（消すと、開いている物と新しく作った物で別のロックになる）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a+b") as f:
        got = _grab(f, wait, pause)
        try:
            yield got
        finally:
            if got:
                unlock(f)


def append_line(path: str, line: str) -> None:
    """path に 1 行足す（line の末尾の改行は 1 つにそろえる）。path + LOCK_SUFFIX のロックを持って書く（長い行を書く間に、ほかの
    処理の行が割り込まない）。書き切れなければ、足す前の長さに戻してから誤りを投げる。空きが足りないと write は書けた分だけを書いて
    返り、次の write が断られるので、戻さないと切れた行が残る（2027-01-01 に my_notes のログに 2 行残った。タスク aad950）。誤りには
    path を入れる（write の誤りはファイルの名前を持たない）。"""
    data = (line.rstrip("\n") + "\n").encode("utf-8")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with lock(path + LOCK_SUFFIX):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
        try:
            size = os.fstat(fd).st_size
            if size:
                with open(path, "rb") as f:
                    f.seek(size - 1)
                    if f.read(1) != b"\n":
                        data = b"\n" + data   # 前に書いた処理が行の途中で落ちた
            try:
                while data:
                    data = data[os.write(fd, data):]
            except BaseException as e:
                with contextlib.suppress(OSError):   # 戻せなければ切れた行が残り、次に足す処理が改行を補う
                    os.ftruncate(fd, size)
                if isinstance(e, OSError) and not e.filename:
                    e.filename = path
                raise
        finally:
            os.close(fd)


def rotate(path: str, limit: int) -> None:
    """path が limit バイトを超えていれば <path>.1 に退ける（前の .1 は消える。logrotate の rotate 1 と同じ）。append_line と同じロックを
    持って替えるので、足している途中の行を割らない。無ければ何もしない。"""
    def over() -> bool:
        try:
            return os.path.getsize(path) > limit
        except FileNotFoundError:
            return False
    if over():
        with lock(path + LOCK_SUFFIX):
            if over():   # 待つ間に、ほかの処理が退けた
                os.replace(path, path + ".1")


def read_dict(path: StrPath) -> dict[str, typing.Any] | None:
    """path の JSON の物（dict）。無い・読めない・物でない（並びなど）ときは None。空の控えを {} で読みたい側は `or {}` を付ける。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def stream_dict(stream: typing.IO[str]) -> dict[str, typing.Any] | None:
    """開いたファイル stream の JSON の物（dict）。空か null なら {}。読めない・物でないときは None。"""
    try:
        got = json.loads(stream.read() or "{}") or {}
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def tail(path: StrPath, size: int) -> bytes:
    """path の終わりの size バイト（ファイルが小さければ全部）。頭の行や字は途中から始まることがある。読めなければ OSError。"""
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - size))
        return f.read()


class BadLine(typing.TypedDict):
    """読めない行 1 つ: 行の頭のバイト at・訳 why・行の頭の字 text。"""

    at: int
    why: str
    text: str


class _Read:
    """read_jsonl の結果。rows は読めた行（dict）の並び、pos は読み終えた所（バイト）、bad は読めない行の並び
    [{"at": 行の頭のバイト, "why": 訳, "text": 行の頭の字}]。"""

    def __init__(self, rows: list[dict[str, typing.Any]], pos: int, bad: list[BadLine]) -> None:
        self.rows, self.pos, self.bad = rows, pos, bad


def _row(line: bytes) -> dict[str, typing.Any] | str:
    """JSON Lines の 1 行（バイト列）の物（dict）。読めないか物でなければ、その訳の字。"""
    try:
        got = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return str(e)
    return got if isinstance(got, dict) else f"JSON の物でない（{type(got).__name__}）"


def read_jsonl(path: StrPath, start: int = 0, end: int | None = None, want: Callable[[bytes], object] | None = None) -> _Read:
    """path の start バイト目から end バイト目（None なら終わり）までの、書き終わった行（改行まで）を JSON として読む。
    終わりの改行の無い行は、書いている途中なので読まず、pos もその頭で止める。JSON の物（dict）でない行は bad に入れる。
    読めない行は飛ばして終わりまで読む（pos は書き終わった行の終わり）。ファイルが無ければ空。
    want（行のバイト列 → 真偽）を渡せば、偽の行は JSON に直さずに飛ばす（読めない行かも見ない）。"""
    try:
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read() if end is None else f.read(max(end - start, 0))
    except FileNotFoundError:
        return _Read([], start, [])
    rows: list[dict[str, typing.Any]] = []
    bad: list[BadLine] = []
    at = start
    for chunk in data.splitlines(keepends=True):
        if not chunk.endswith(b"\n"):
            break   # 書いている途中の行
        line = chunk.strip()
        if line and (want is None or want(line)):
            got = _row(line)
            if isinstance(got, str):
                bad.append({"at": at, "why": got, "text": line[:120].decode("utf-8", "replace")})
            else:
                rows.append(got)
        at += len(chunk)
    return _Read(rows, at, bad)


_warned: set[str] = set()


def warn(text: str, err: SupportsWrite[str] | None = None) -> None:
    """text を標準エラーに出す。同じ処理の中で同じ字は 1 度だけ（待ち受けのように同じ所を何度も読む物が、同じ訳を出し続けない）。"""
    if text in _warned:
        return
    _warned.add(text)
    print(text, file=err or sys.stderr)


def bad_text(path: StrPath, bad: Sequence[BadLine], what: str = "ログ") -> str:
    """読めない行の知らせの字（1 件目と数）。"""
    first = bad[0]
    more = f"ほか {len(bad) - 1} 行。" if len(bad) > 1 else ""
    return (f"{what} {path} の {first['at']} バイト目の行が読めない（{first['why']}。行の頭: {first['text']}）。{more}"
            "直すなら、行の長さを変えずに書き換える（長さが変わると、待ち受けの読んだ所がずれる）")


def read_rows(path: StrPath, *, end: int | None = None, want: Callable[[bytes], object] | None = None) -> list[dict[str, typing.Any]]:
    """read_jsonl の読めた行の並び。読めない行は飛ばし、標準エラーに知らせる（黙って飛ばすと、その行が無かったのと同じに見える）。"""
    got = read_jsonl(path, end=end, want=want)
    if got.bad:
        warn("注記: " + bad_text(path, got.bad) + "（その行を飛ばして読んだ）")
    return got.rows


def _again_writable(func: Callable[..., object], name: str, err: BaseException | tuple[type[BaseException], BaseException, types.TracebackType]) -> None:
    """shutil.rmtree の失敗の受け口（err は 3.12 からの onexc なら例外、前の onerror なら sys.exc_info の組）。Windows の読み取り専用の
    ファイル（git の objects など）は、書ける印にしてから消し直す。ほかの失敗は飛ばす（消え切ったかは rmtree が終わりに見る）。"""
    cause = err[1] if isinstance(err, tuple) else err
    if os.name == "nt" and isinstance(cause, PermissionError):
        with contextlib.suppress(OSError):   # 使用中などで消し直しも断られた物
            os.chmod(name, stat.S_IWRITE)
            func(name)


def rmtree(path: StrPath, pause: Callable[[float], object] = time.sleep) -> bool:
    """path の木を消し、消え切ったか（初めから無くても真）を返す。消せない物が在っても、残りは消す。
    Windows では、ほかの処理（ウイルスの検査・終わりかけの子の処理など）が開いているファイルを消せない。たいてい一瞬なので、
    間を倍に延ばしながら REMOVE_WAIT 秒まで消し直す（Go の testing.removeAll・CPython の test.support.os_helper と同じ解）。
    shutil.rmtree の ignore_errors は、消し残しても黙って戻るので使わない。"""
    wait, waited = 0.001, 0.0
    while True:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_again_writable)
        else:
            shutil.rmtree(path, onerror=_again_writable)
        if not os.path.lexists(path):
            return True
        if os.name != "nt" or wait <= 0:
            return False
        pause(wait)
        waited += wait
        wait = min(wait * 2, REMOVE_WAIT - waited)


def same(a: StrPath, b: StrPath) -> bool:
    """2 つのパスが同じ場所か。リンクを辿った実際のパスで比べる。"""
    return os.path.realpath(a) == os.path.realpath(b)


def folded(path: str) -> str:
    """path を、同じ場所なら同じ字になる形に直す（リンクを解き、OS の決まりで大文字小文字と区切りを揃える）。"""
    return os.path.normcase(os.path.realpath(path))


def inside(cwd: StrPath, path: StrPath) -> bool:
    """cwd が path かその下か。リンクを辿った実際のパスで比べる（~/src がリンクでも見落とさない）。"""
    c, p = pathlib.PurePath(os.path.realpath(cwd)), pathlib.PurePath(os.path.realpath(path))
    return c == p or p in c.parents
