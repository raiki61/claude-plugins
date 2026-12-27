"""coldread-gate.py の部品: 本文ファイルと変数を静的に解く下回り。書く・読むコマンドの表・変数の参照の形・Windows のパスの写し・
cd と関数の定義の見分け・本文ファイルの読み(read_body_file)。"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Callable

from coldread_common import MAX_LEN
from coldread_shell import _DOLLAR_JOIN_RE, Simple
from coldread_heads import command_start


# ---- 本文ファイル(フックが自分で読む) ----------------------------------------
# 本文がファイルに在る形(--body-file f・-F f・-F body=@f・--input f)を「取り出せない」で止めて書き直させて
# いた頃は、往復が 124 回あり、うち 22 回は逃げ道で未検査のまま出た。フックが自分で読めば往復は要らない。
# 読むのは gh がそのファイルを読むときに同じ中身だと静的に言えるときだけで、言えなければ止める:
#   - パスは字のまま・同じコマンドの中で代入した変数・フックと同じ値の環境変数(SHARED_ENV)・cwd(フックの入力)からの
#     相対・`cd <絶対パス> &&` の先の相対まで解く。それ以外(解けない変数・~・グロブ・`;` で続く cd の後の相対)は止める
#   - 同じコマンドの中で本文ファイルを書く単純コマンドが在れば、`cat > f <<EOF` 1 本だけならそのヒアドキュメントを
#     読む(フックの時点のファイルは古い中身)。それ以外の書き手(cp・mv・sed・tee・>…)が在れば止める
#   - 開くのは O_NONBLOCK で、開いた後に fstat で通常のファイルかを見る(FIFO が書き手を待ってフックを止めると、
#     フックの timeout で無検査で通る)。上限(COLDREAD_MAX_LEN 字)を超える・UTF-8 でないものは止める
# 残る穴: フックが読んだ後、gh が読むまでの間に別のプロセスが書き換える余地(チェックと実行の間。gates/README.md)。
WRITE_OPS = {">", ">>", ">|", "&>", "&>>"}


# 本文ファイルの名前を引数に持っていても、ファイルを書き換えないコマンド(書くリダイレクトは別に見る)
READ_ONLY_CMDS = {"cat", "wc", "head", "tail", "ls", "test", "[", "stat", "file", "grep", "diff", "less",
                  "jq", "echo", "printf", "cd"}


# 最後の引数を書き込み先に取るコマンド。書き込み先が解けない $ を持つ(`cp a "$F"`)と、本文ファイルを書きうる物と見る
DEST_CMDS = {"cp", "mv", "install", "ln", "rsync", "scp", "gcp", "gmv", "ginstall", "gln"}

_RUNS_BEFORE = ("", ";", "\n")     # 直前の区切りがこれなら、そのコマンドは前の成否に関わらず必ず走る

CD_WORDS = {"cd", "pushd", "popd", "chdir"}

CONDITIONAL_WORDS = {"if", "then", "else", "elif", "fi", "case", "esac", "while", "until", "for", "do", "done", "select"}


# 変数を入れ直しうるコマンド(引数に名前を取る)。この名前は同じコマンドの中の代入から解かない
REASSIGN_CMDS = {"read", "printf", "declare", "typeset", "local", "readonly", "mapfile", "readarray", "for",
                 "select", "unset", "let", "getopts"}

_APPEND_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+=")

_VAR_REF_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def _dollar_names(norm: str) -> tuple[set[str], set[str]] | None:
    """コマンドの $名前・${名前} を (字のままの所の名前, 展開される所の名前) に分ける。字のままの所は単一引用の中と \\$ の後。
    字のままの $ が後ろの字と $名前 の語を作りうる(_DOLLAR_JOIN_RE)なら None(名前では見分けられない)。"""
    if _DOLLAR_JOIN_RE.search(norm):
        return None
    literal: set[str] = set()
    live: set[str] = set()
    i = 0
    quote: str | None = None
    while i < len(norm):
        c = norm[i]
        if c == "\\" and quote != "'":
            _add_ref(literal, norm, i + 1)
            i += 1
        elif c in "'\"" and quote in (None, c):
            quote = None if quote else c   # ほかの引用の中の引用符は字
        elif c == "$":
            _add_ref(literal if quote == "'" else live, norm, i)
        i += 1
    return literal, live


def _add_ref(names: set[str], norm: str, at: int) -> None:
    """norm の at から $名前・${名前} が始まれば、その名前を names に足す(_dollar_names の手)。"""
    m = _VAR_REF_RE.match(norm, at)
    if m:
        names.add(m.group(1) or m.group(2))


# コマンドの中で代入していなければ、フックの環境の値で解く変数。どれも Claude Code が Bash のツールとフックの両方に同じ値で渡す
# (HOME は同じ利用者、CLAUDE_JOB_DIR は裏の会話の一時の置き場。works-dispatch の待ち受けもフックが継ぐ CLAUDE_JOB_DIR で窓を
# 確かめる)。裏の会話の指示が一時のファイルを $CLAUDE_JOB_DIR/tmp に置けと言うので、
# 結果報告をそこに書いて --deliver $CLAUDE_JOB_DIR/tmp/… と打つ部署が多く、解けなかった頃は「パスが決まらない」で止めていた
# (2026-10-20〜27 の dispatch.py の止めた回 419 回のうち 231 回。my_notes のタスク 8cac6e)。TMPDIR は Bash のツールが替え、
# CLAUDE_CONFIG_DIR はアカウントを切り替える人が shell の設定ファイル(Bash のツールは読み、フックは読まない)で別の値を
# export しうるので入れない
SHARED_ENV = ("HOME", "CLAUDE_JOB_DIR")

_MSYS_DRIVE_RE = re.compile(r"/([A-Za-z])(?=/|$)")

_native_cache: dict[str, str | None] = {}


def native_path(p: str) -> str | None:
    """コマンドに書かれたパスを、フックの Python が開ける形にする。直せなければ None(止める側)。

    Windows の Claude Code は Bash のツールを Git Bash(MSYS2)で走らせるので、コマンドの中のパスは `/c/Users/…`・
    `/tmp/…` の POSIX 形で書かれうる。フックの Python はネイティブの Windows で動き、その形を開けない(`/tmp/x` は
    `C:\\tmp\\x` と読まれる)。MSYS2 が同梱する cygpath(`-w` で Windows の形を出す)で直し、cygpath が無ければ
    ドライブの形(`/c/…` → `C:\\…`)だけを直す。`/tmp` などの割り当ては Git の入れ場所で変わるので推し量らない。
    Windows 以外と、`/` で始まらないパス(`C:/…`・相対パス)はそのまま返す。
    """
    if os.name != "nt" or not p.startswith("/") or p.startswith("//"):
        return p
    if p not in _native_cache:
        out: str | None = None
        try:
            r = subprocess.run(["cygpath", "-w", p], capture_output=True, timeout=5,   # 掛かれば止める側に倒す
                               env=dict(os.environ, LC_ALL="C.UTF-8"))
            if r.returncode == 0:
                out = r.stdout.decode("utf-8").strip() or None
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):  # noqa: S110
            pass   # cygpath が無い・答えない: 元の綴りのまま返す(下の out が None)。読めないパスは後の open で止まる
        if out is None:
            m = _MSYS_DRIVE_RE.match(p)
            out = m.group(1).upper() + ":\\" + p[3:].replace("/", "\\") if m else None
        _native_cache[p] = out
    return _native_cache[p]


def _dest_unresolved(args: list[str], at: int, resolve: Callable[[str], str | None]) -> bool:
    """args[at] が最後の引数を書き込み先に取るコマンド(DEST_CMDS)で、その書き込み先が resolve で解けないか。"""
    if at >= len(args) or os.path.basename(args[at]) not in DEST_CMDS:
        return False
    operands = [a for a in args[at + 1:] if not a.startswith("-")]
    return bool(operands) and "$" in operands[-1] and resolve(operands[-1]) is None


# eval・source・. の引数の字の中の cd などの語(`eval "cd /x"`・`eval "x=1; cd $d"`)。語の前後は空白・区切り・引用か字の端で、
# `./cd.sh`・`$cd`・`--cd` は語に数えない
_TEXT_CD_RE = re.compile(r"(?:^|(?<=[\s;&|(){}'\"`!\\]))(?:%s)(?=$|[\s;&|()<>{}'\"`])" % "|".join(sorted(CD_WORDS)))


def changes_dir(args: list[str]) -> bool:
    """単純コマンドの引数列が cwd を変えうるか。cd・pushd・popd を語のどこかに持つ(`if cd x`・`builtin cd x` も)か、eval・source・.
    で、引数の字に cd などの語を持つ(`eval "cd /x"`。前は引用の中の cd を見ず、`eval "cd /o"; gh … --body-file x.md` の gh の本文
    ファイルと -R の無い宛先を、cd の前の場所で読んでいた)。行き先は読まない(cd_dest は eval の形を解かないので、決まらない物になる)。
    eval の引数の置換の出力(`eval "$(ssh-agent -s)"`)と、source が読むファイルの中は見ない。"""
    if any(t in CD_WORDS for t in args):
        return True
    words = args[command_start(args):]   # command・builtin も前置(WRAPPERS)として越えた後
    return words[:1] in (["eval"], ["source"], ["."]) and any(_TEXT_CD_RE.search(t) for t in words[1:])


def defines_function(cmds: list[Simple]) -> bool:
    """単純コマンドの列(split_commands)が関数の定義を持つか。`function 名前` で始まるコマンドか、1 語のコマンドの直後の空の `()`
    (`f() { …; }`・`f ( ) …`)が在れば持つ。本体が `{ }` でない定義(`f() ( gh …; )`・`f() if …; fi`)も同じに見る。
    空の `()` の前が代入の語(`a=()` の空の配列)なら定義に数えない。"""
    for m, c in enumerate(cmds):
        if c.args[:1] == ["function"]:
            return True
        ops = c.ops
        if m and len(cmds[m - 1].args) == 1 and "=" not in cmds[m - 1].args[0] and any(
                ops[i][0] == "(" and ops[i + 1] == (")", ops[i][1]) for i in range(len(ops) - 1)):
            return True
    return False


def _read_up_to(fd: int, size: int) -> bytes:
    """fd から、終わりまでか size バイトまでを読む(os.read は 1 回で全部を返すとは限らない)。"""
    chunks: list[bytes] = []
    left = size
    while left > 0:
        chunk = os.read(fd, left)
        if not chunk:
            break
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


# O_NONBLOCK で開くのは、FIFO が書き手を待ってフックを止めないため
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)


def read_body_file(path: str) -> tuple[str | None, str | None]:
    """通常のファイルを UTF-8 で読む → (本文, None) か (None, 理由)。理由は unreadable・notreg・large・utf8。"""
    data, why = _read_regular(path, MAX_LEN * 4)   # UTF-8 の 1 字は 4 バイトまで
    if data is None:
        return None, why
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "utf8"
    return (text, None) if len(text) <= MAX_LEN else (None, "large")


def _read_regular(path: str, limit: int) -> tuple[bytes | None, str | None]:
    """limit バイトまでの通常のファイルの中身 → (bytes, None) か (None, 理由)。

    開いてから fstat で確かめる(stat と open の間に差し替えられても FIFO を掴まない)。大きさの食い違い(読む間の書き換え)も止める。
    """
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError:
        return None, ("notreg" if os.path.isdir(path) else "unreadable")   # Windows はディレクトリを開けない
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "notreg"
        if st.st_size > limit:
            return None, "large"
        data = _read_up_to(fd, limit + 1)
    except OSError:
        return None, "unreadable"
    finally:
        os.close(fd)
    return (data, None) if len(data) == st.st_size else (None, "unreadable")
