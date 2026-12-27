"""waitgate の字の読みの部品: # をコメントの始まりと読むか(comment_at)と、文字列ごとの # の位置と読み方(hash_kinds の 1 回の読み _HashScan)。"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from typing import Literal

import waitgate_flags as flags
from gate_chars import find_or_end, past, unescaped
from waitgate_ends import HEREDOC, heredoc_body_end, heredoc_word

_HASH_EVENT = re.compile(r"[\\\n'\"`$(){}\[\]#<]")
_HASH_QUOTED_EVENT = re.compile(r'[\\"`]|\$\(')
_ANSI_QUOTED = re.compile(r"(?:[^'\\]|\\.)*'?", re.S)
# 終わりの語を引用しないヒアドキュメントの中身で、外のシェルが外す `\`(`\\`・`\` と改行・`\``・`\${`・`\$(`・`\$[`)。
# 外した後は # の読みが変わりうる(`\${x%% #*}` の # は中のシェルでコメントでない)。`\$HOME` は読みを変えない
_OUTER_UNESCAPES = re.compile(r"\\(?:[\\\n`]|\$[{(\[])")
# 配列の代入の `NAME=(`(行の頭・演算子の後・declare などの後)。中の # はコメント。ほかの語の中の `=(` は zsh でパターン
_ARRAY_OPEN = re.compile(r"(?:^|[\n;&|({]|\b(?:declare|local|typeset|readonly|export)(?:[ \t]+-\w+)*)[ \t]*"
                         r"[A-Za-z_]\w*(?:\[[^\]\n]*\])?\+?=$")


def comment_at(text: str, index: int) -> bool:
    """text[index] の # をコメントの始まり(語の頭)と読むか。迷う # は COMMENTS のとおりに読む(read_both_ways が両方で見る)。
    迷わない # まで読み替えると、本物のコメントの中の `'`・`<<WORD`・ループの語をコードと読み、後の行のループを見落としたり、
    走らないループの語で止めたりする。"""
    kind = hash_kinds(text).get(index, "unsure")
    if kind == "unsure":
        flags.COMMENTED.append(index)
        return flags.COMMENTS
    return kind == "comment"


def hash_kinds(text: str, depth: int = 0) -> dict[int, flags.HashKind]:
    r"""text の、引用符の外の # の位置ごとの読み方(語の中の字 code・コメントの始まり comment・迷う unsure)。載っていない位置は unsure。

    - 語の頭(行の頭・空白・`;`・`&`・`|`・`<`・`>` の後)の # はコメント。ただし、閉じていない `${ }`・`[[ ]]`・`(( ))`・
      `$(( ))`・語の中の `( )`(`@( )`)の中(`${x%% #*}`・`[[ x =~ (a|#) ]]`・`(( x = 1 #2 ))`・`${y:-` の次の行の #)
      では、シェルがコメントにしないことがあるので迷う。ただの `{ }` のまとまり・サブシェルの `( )`・配列の `a=( )`・`[ ]` の中はコメント。
      括弧はコマンドの全体で数え、`$( )` と `` ` ` `` の中は別に数える(中の `}` で外の `${` を閉じない)。
    - `(`・`)` の後の # は迷う(`$(date)#notes`・`a=(x)#` は語の中の字、`case a in a)# it's` はコメント、zsh の `(#i)` と
      bash の `@(#|x)` はパターンの字)。
    - `\` で引用した字の後(`my\ #1`)と、ほかの字の後の # は語の中の字。`\` と改行は行をつなぐので、つないだ先の前の字で見る。
      コメントの中の `\` は行をつながない(コメントは行の終わりまで飛ばす)。
    - 迷う # の後は、同じ行の # と、その行の `\` でつないだ次の行の # も迷う(迷う # がコメントなら、その後の字は読めない)。
    - ヒアドキュメントの中身(終わりの語だけの行まで)は、それだけで 1 つのコマンドとして読む。ただし、終わりの語の行が無い中身
      (`$(cat <<EOF` を `EOF)` で閉じた後ろは外の `${ }` の中のことがある)と、外のシェルが `\` を外す、終わりの語を引用しない
      中身の `\` の在る物と、入れ子の 3 段目からの中身は読まない(中の # は迷う。入れ子を全部読み直すと深さ × 長さの手間になる)。
    一度だけ読んで KINDS に置く(# の多い長いコマンドで手間を掛け算にしない)。"""
    if not depth and text in flags.KINDS:
        return flags.KINDS[text]
    kinds = _HashScan(text, depth).run()
    if not depth:
        flags.KINDS[text] = kinds
    return kinds


@dataclasses.dataclass
class _Frame:
    """_HashScan の段 1 つ。"""

    kind: Literal["code", "sub", "`", '"']   # sub=$( )・`=`…`・"=二重引用
    opens: list[int] = dataclasses.field(default_factory=lambda: [0, 0, 0])   # この段で開いた {・[・( の数
    close: int = -1   # `…` の段の、閉じる ` の位置


class _HashScan:
    """hash_kinds の 1 回の読み。字を先頭から 1 度だけ読み、読みの状態(開いた段・行のつなぎ・引用した字・読み待ちの
    ヒアドキュメント・迷う # の続く所)を持つ。字の種類ごとの読みは _on_* のメソッド(字の位置と今の段を受け、次に読む位置を返す)で、
    どの字をどれで読むかは表(_QUOTED・_CODE)に在る。"""

    def __init__(self, text: str, depth: int) -> None:
        self.text, self.depth, self.size = text, depth, len(text)
        self.kinds: dict[int, flags.HashKind] = {}
        self.frames = [_Frame("code")]
        self.joins: dict[int, bool] = {}       # 行をつなぐ \ と改行の、改行の位置 → 迷う # の後のつなぎか
        self.escaped: set[int] = set()  # \ で引用した字の位置
        self.pending: list[tuple[str, bool, bool]] = []     # この行で始まり、次の行から中身を読むヒアドキュメント(終わりの語, -, 引用したか)
        self.unsure_until = self.line_end = -1

    def run(self) -> dict[int, flags.HashKind]:
        """段ごとに、次の止まる字を探し、その字の読みを段の表(_QUOTED・_CODE)で引く。止まる字が残っていなければ終わる。"""
        index = 0
        while index < self.size:
            frame = self.frames[-1]
            event, reads = (_HASH_QUOTED_EVENT, self._QUOTED) if frame.kind == '"' else (_HASH_EVENT, self._CODE)
            match = event.search(self.text, index)
            if match is None:
                break
            index = reads[self.text[match.start()]](self, match.start(), frame)
        return self.kinds

    def _on_quoted_backslash(self, index: int, frame: _Frame) -> int:
        """二重引用の中の \\。次の字ごと越える。"""
        return index + 2

    def _on_double_quote(self, index: int, frame: _Frame) -> int:
        """"。二重引用の段の中なら閉じ、外なら開く。"""
        return self._toggle('"', index, frame)

    def _on_backtick(self, index: int, frame: _Frame) -> int:
        """`。`…` の段の中なら閉じ、ほかは開く。"""
        return self._toggle("`", index, frame)

    def _toggle(self, char: Literal["`", '"'], index: int, frame: _Frame) -> int:
        if frame.kind == char:
            self.frames.pop()
        else:
            self.frames.append(_Frame(char))
        return index + 1

    def _on_dollar(self, index: int, frame: _Frame) -> int:
        """$。$( は置換の段を開く。$(( )) は ( を 1 つ開いた置換と数える。ほかの $ は字。"""
        if not self.text.startswith("$(", index):
            return index + 1
        arithmetic = self.text.startswith("$((", index)
        self.frames.append(_Frame("sub", opens=[0, 0, int(arithmetic)]))
        return index + 2 + arithmetic

    def _on_backslash(self, index: int, frame: _Frame) -> int:
        if self.text.startswith("\n", index + 1):
            self.joins[index + 1] = index < self.unsure_until
        else:
            self.escaped.add(index + 1)
        return index + 2

    def _on_newline(self, index: int, frame: _Frame) -> int:
        """改行。この行で始まったヒアドキュメントの中身を飛ばし、読める物は別のコマンドとして読む。"""
        text = self.text
        index += 1
        for word, dash, quoted in self.pending:
            start, index, closed = index, *heredoc_body_end(text, index, word, dash)
            # 中身は別のコマンドとして読む(`bash <<'X'` の中身はシェルが読む。中身を除くのは drop_heredoc_bodies の役)
            body = text[start:index]
            if self.depth < 2 and closed and (quoted or not _OUTER_UNESCAPES.search(body)):
                self.kinds.update((start + at, kind) for at, kind in hash_kinds(body, self.depth + 1).items())
        self.pending = []
        return index

    def _on_single_quote(self, index: int, frame: _Frame) -> int:
        """引用の外の '。閉じの次まで飛ばす($'…' は中の \\ が次の字を引用する)。"""
        text = self.text
        if index and text[index - 1] == "$" and index - 1 not in self.escaped:
            quoted = _ANSI_QUOTED.match(text, index + 1)
            assert quoted is not None   # 0 字にも当たる
            return quoted.end()
        return past(text, "'", index + 1)

    def _on_open(self, index: int, frame: _Frame) -> int:
        """{・[・(。"""
        text, char = self.text, self.text[index]
        slot = "{[(".index(char)
        prev = text[index - 1] if index else "\n"
        # 数えるのは、中の # をシェルがコメントにしないことのある括弧だけ: ${ }・[[ ]]・(( ))・$(( ))・語の中の ( (@( ) など)
        # と、それらの中の括弧。ただの { } のまとまり・サブシェルの ( )・配列の a=( )・[ ] の試験の中の # はコメント
        if frame.opens[slot] or (char == "{" and prev == "$" and index - 1 not in self.escaped) \
                or (char != "{" and text.startswith(char, index + 1)) \
                or (char == "(" and (prev not in " \t\n;&|<>()" or index - 1 in self.escaped)
                    and not (prev == "=" and _ARRAY_OPEN.search(text, max(0, index - 200), index))):
            frame.opens[slot] += 1
        return index + 1

    def _on_close(self, index: int, frame: _Frame) -> int:
        """}・]・)。"""
        char = self.text[index]
        slot = "}])".index(char)
        if char == ")" and frame.kind == "sub" and not frame.opens[2]:
            self.frames.pop()
        else:
            frame.opens[slot] = max(frame.opens[slot] - 1, 0)
        return index + 1

    def _on_hash(self, index: int, frame: _Frame) -> int:
        """#。読み方を決めて kinds に置き、コメントなら行の終わり(`…` の中は閉じる ` まで)へ飛ぶ。"""
        kind = self.kinds[index] = self._kind_at(index, frame)
        if self.line_end < index:   # 同じ行の # ごとに行の終わりを探し直さない(改行の無い長い行で掛け算にしない)
            self.line_end = find_or_end(self.text, "\n", index)
        if kind == "unsure":
            self.unsure_until = self.line_end
        if kind != "comment":
            return index + 1
        if frame.kind != "`":
            return self.line_end
        if frame.close < index:   # 閉じる ` は段ごとに一度だけ探す(コメントごとに探すと長さの 2 乗)
            frame.close = unescaped(self.text, "`", index)
        return min(self.line_end, frame.close)

    def _kind_at(self, index: int, frame: _Frame) -> flags.HashKind:
        """index の # の読み方。前の字(\\ と改行の行継続は、つないだ先の前の字)と、開いた括弧と、迷う # の後かで決める。"""
        text = self.text
        at, sure = index - 1, True
        while at >= 1 and text[at] == "\n" and at in self.joins:
            sure = sure and not self.joins[at]
            at -= 2
        prev = text[at] if at >= 0 else "\n"
        if at in self.escaped or prev not in " \t\n;&|<>()":
            return "code"
        if prev in "()" or any(frame.opens) or not sure or index < self.unsure_until:
            return "unsure"
        return "comment"

    def _on_heredoc_head(self, index: int, frame: _Frame) -> int:
        """< の字。`<<WORD` なら、次の行から読む中身として pending に積む。"""
        match = HEREDOC.match(self.text, index)
        if not match:
            return index + 1
        quoted = any(quote in match.group("raw") for quote in "'\"\\")
        self.pending.append((heredoc_word(match), bool(match.group("dash")), quoted))
        return match.end()

    # 止まる字 → 読み。二重引用の段の中と外
    _QUOTED: dict[str, Callable[[_HashScan, int, _Frame], int]] = {"\\": _on_quoted_backslash, '"': _on_double_quote, "`": _on_backtick, "$": _on_dollar}
    _CODE: dict[str, Callable[[_HashScan, int, _Frame], int]] = {
        "\\": _on_backslash, "\n": _on_newline, "'": _on_single_quote, '"': _on_double_quote, "`": _on_backtick, "$": _on_dollar,
        **dict.fromkeys("{[(", _on_open), **dict.fromkeys("}])", _on_close), "#": _on_hash, "<": _on_heredoc_head,
    }
