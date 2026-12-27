"""ツールを使う前のフックが、Bash のツールが打つコマンドの字を、打つ前に 1 つずつのコマンドの語の並びに分ける部品。

PR を人に渡す gh のコマンドの前に確かめるフック（prcheck_hook.py）が読む。
読むのは、行と ; && || | & と括弧で分けた 1 つずつのコマンドで、頭の環境変数の代入と前置き（env・command・exec・time・nohup・sudo）を
読み飛ばし、sh・bash・zsh の -c の字は 1 段だけ中を読む。見ない形: 変数に入れたコマンドや引数・eval・2 段より深い -c・別の台本の中・
値を取る前置きのオプション（env -u X・sudo -u root）の後ろ・{ } や if … then の中。
"""

from __future__ import annotations

import re
import shlex
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
# コマンドの前に置ける語: 環境変数の代入（X=v）と、次の語をコマンドとして起動する前置き（と、その前置きのオプション）
WRAPPERS = {"env", "command", "exec", "time", "nohup", "sudo"}
SHELLS = {"sh", "bash", "zsh"}   # `<シェル> -c '<字>'` は、字の中を 1 段だけ同じに読む


def segments(text: str) -> list[list[str]]:
    """コマンドの字を、シェルの区切り（行・; && || | & と括弧）で分けた語の並びの並び。読めない行（閉じない引用符など）は見ない。"""
    out = []
    for line in text.splitlines():
        cur: list[str] = []
        for w in _words(line):
            if w in SEPARATORS:
                out.append(cur)
                cur = []
            else:
                cur.append(w)
        out.append(cur)
    return [s for s in out if s]


def _words(line: str) -> list[str]:
    """1 行をシェルの語と区切りの記号に分けた並び。読めない行（閉じない引用符など）は空（その行は見ない）。"""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError:
        return []


def value(words: Sequence[str], *names: str) -> str | None:
    """words のうち、names のオプションの値（`--x v` と `--x=v`）。無ければ None。"""
    for i, w in enumerate(words):
        for n in names:
            if w == n and i + 1 < len(words):
                return words[i + 1]
            if n.startswith("--") and w.startswith(n + "="):
                return w[len(n) + 1:]
    return None


def command_at(words: Sequence[str]) -> int | None:
    """words の中で起動されるコマンドの頭の位置（環境変数の代入と WRAPPERS の前置き・そのオプションを読み飛ばす）。無ければ None。"""
    i, wrapped = 0, False
    while i < len(words):
        w = words[i]
        if "=" in w and not w.startswith("-") or (wrapped and w.startswith("-")):
            i += 1
        elif name_of(w) in WRAPPERS:
            i, wrapped = i + 1, True
        else:
            return i
    return None


def name_of(word: str) -> str:
    """コマンドの語のプログラムの名前（/usr/bin/gh なら gh）。"""
    return word.rsplit("/", 1)[-1]


def commands(text: str) -> list[list[str]]:
    """コマンドの字のうち、起動される 1 つずつのコマンドの語の並び（頭の代入と前置きも含めたまま）。sh -c '…' はその中の
    コマンドに替える（中の sh -c はもう開かない）。-c の無いシェルの起動（台本を打つ形）は、そのまま 1 つのコマンドにする。"""
    out = []
    for words in segments(text):
        at = command_at(words)
        if at is None:
            continue
        rest = words[at + 1:]
        if name_of(words[at]) not in SHELLS:
            out.append(words)
            continue
        flag = next((i for i, w in enumerate(rest) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", w)), None)   # -c・-lc・-ec
        if flag is None:
            out.append(words)   # 台本の起動（bash x.sh 引数…）はそのまま 1 つのコマンド
        elif flag + 1 < len(rest):
            out.extend(segments(rest[flag + 1]))
    return out
