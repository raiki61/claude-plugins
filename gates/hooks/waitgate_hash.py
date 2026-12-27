"""waitgate の字の読みの部品: # をコメントの始まりと読むか(comment_at)と、文字列ごとの # の位置と読み方(hash_kinds の 1 回の読み _HashScan)。"""
import re

import waitgate_flags as flags
from waitgate_ends import HEREDOC, heredoc_body_end, HEREDOC_PIECE, next_backtick

CODE, COMMENT, UNSURE = 0, 1, 2
_HASH_EVENT = re.compile(r"[\\\n'\"`$(){}\[\]#<]")
_HASH_QUOTED_EVENT = re.compile(r'[\\"`]|\$\(')
_ANSI_QUOTED = re.compile(r"(?:[^'\\]|\\.)*'?", re.S)
# 終わりの語を引用しないヒアドキュメントの中身で、外のシェルが外す `\`(`\\`・`\` と改行・`\``・`\${`・`\$(`・`\$[`)。
# 外した後は # の読みが変わりうる(`\${x%% #*}` の # は中のシェルでコメントでない)。`\$HOME` は読みを変えない
_OUTER_UNESCAPES = re.compile(r"\\(?:[\\\n`]|\$[{(\[])")
# 配列の代入の `NAME=(`(行の頭・演算子の後・declare などの後)。中の # はコメント。ほかの語の中の `=(` は zsh でパターン
_ARRAY_OPEN = re.compile(r"(?:^|[\n;&|({]|\b(?:declare|local|typeset|readonly|export)(?:[ \t]+-\w+)*)[ \t]*"
                         r"[A-Za-z_]\w*(?:\[[^\]\n]*\])?\+?=$")


def comment_at(text, index):
    """text[index] の # をコメントの始まり(語の頭)と読むか。迷う # は COMMENTS のとおりに読む(read_both_ways が両方で見る)。
    迷わない # まで読み替えると、本物のコメントの中の `'`・`<<WORD`・ループの語をコードと読み、後の行のループを見落としたり、
    走らないループの語で止めたりする。"""
    kind = hash_kinds(text).get(index, UNSURE)
    if kind == UNSURE:
        flags.COMMENTED.append(index)
        return flags.COMMENTS
    return kind == COMMENT


def hash_kinds(text, depth=0):
    r"""text の、引用符の外の # の位置ごとの読み方(CODE・COMMENT・UNSURE)。載っていない位置は UNSURE。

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


class _HashScan:
    """hash_kinds の 1 回の読み。字を先頭から 1 度だけ読み、読みの状態(開いた段・行のつなぎ・引用した字・読み待ちの
    ヒアドキュメント・迷う # の続く所)を持つ。字の種類ごとの読みは _on_* のメソッドで、どれも次に読む位置を返す。"""

    def __init__(self, text, depth):
        self.text, self.depth, self.size = text, depth, len(text)
        self.kinds = {}
        self.frames = [["code", 0, 0, 0, -1]]   # 段(code・sub=$( )・`=`…`・"=二重引用)と、{・[・( の開いた数と、閉じる ` の位置
        self.joins = {}       # 行をつなぐ \ と改行の、改行の位置 → 迷う # の後のつなぎか
        self.escaped = set()  # \ で引用した字の位置
        self.pending = []     # この行で始まり、次の行から中身を読むヒアドキュメント(終わりの語, -, 引用したか)
        self.unsure_until = self.line_end = -1

    def run(self):
        index = 0
        while index is not None and index < self.size:
            frame = self.frames[-1]
            index = self._in_double_quote(index) if frame[0] == '"' else self._in_code(index, frame)
        return self.kinds

    def _in_double_quote(self, index):
        """二重引用の中。見るのは \・閉じる "・`…`・$( ) の頭だけ。読む物が残っていなければ None。"""
        text, frames = self.text, self.frames
        match = _HASH_QUOTED_EVENT.search(text, index)
        if match is None:
            return None
        index = match.start()
        char = text[index]
        if char == "\\":
            return index + 2
        if char == '"':
            frames.pop()
            return index + 1
        if char == "`":
            frames.append(["`", 0, 0, 0, -1])
            return index + 1
        arithmetic = text.startswith("$((", index)
        frames.append(["sub", 0, 0, int(arithmetic), -1])
        return index + 2 + arithmetic

    def _in_code(self, index, frame):
        """引用の外。次の読む字を探し、字の種類ごとのメソッドに渡す。読む物が残っていなければ None。"""
        text = self.text
        match = _HASH_EVENT.search(text, index)
        if match is None:
            return None
        index = match.start()
        char = text[index]
        if char == "\\":
            return self._on_backslash(index)
        if char == "\n":
            return self._on_newline(index)
        if char in "'\"`":
            return self._on_quote(index, frame, char)
        if text.startswith("$(", index):
            return self._on_substitution(index)
        if char in "{[(}])":
            return self._on_bracket(index, frame, char)
        if char == "#":
            return self._on_hash(index, frame)
        return self._on_heredoc_head(index)

    def _on_quote(self, index, frame, char):
        """引用の外の '・"・`。'…' は閉じの次まで飛ばし、" は段を開き、` は段を開くか閉じる。"""
        if char == "'":
            return self._on_single_quote(index)
        if char == "`":
            return self._on_backtick(index, frame)
        self.frames.append(['"', 0, 0, 0, -1])
        return index + 1

    def _on_backtick(self, index, frame):
        """引用の外の `。`…` の中なら閉じ、外なら開く。"""
        if frame[0] == "`":
            self.frames.pop()
        else:
            self.frames.append(["`", 0, 0, 0, -1])
        return index + 1

    def _on_substitution(self, index):
        """引用の外の $( 。置換の段を開く。"""
        text = self.text
        arithmetic = text.startswith("$((", index)   # $(( )) は ( を 1 つ開いた置換と数える
        self.frames.append(["sub", 0, 0, int(arithmetic), -1])
        return index + 2 + arithmetic

    def _on_backslash(self, index):
        if self.text.startswith("\n", index + 1):
            self.joins[index + 1] = index < self.unsure_until
        else:
            self.escaped.add(index + 1)
        return index + 2

    def _on_newline(self, index):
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

    def _on_single_quote(self, index):
        text = self.text
        if index and text[index - 1] == "$" and index - 1 not in self.escaped:
            return _ANSI_QUOTED.match(text, index + 1).end()
        found = text.find("'", index + 1)
        return self.size if found < 0 else found + 1

    def _on_bracket(self, index, frame, char):
        """{・[・( は _on_open に、}・]・) は _on_close に渡す。"""
        if char in "{[(":
            return self._on_open(index, frame, char)
        if char in "}])":
            return self._on_close(index, frame, char)

    def _on_open(self, index, frame, char):
        text = self.text
        slot = 1 + "{[(".index(char)
        prev = text[index - 1] if index else "\n"
        # 数えるのは、中の # をシェルがコメントにしないことのある括弧だけ: ${ }・[[ ]]・(( ))・$(( ))・語の中の ( (@( ) など)
        # と、それらの中の括弧。ただの { } のまとまり・サブシェルの ( )・配列の a=( )・[ ] の試験の中の # はコメント
        if frame[slot] or (char == "{" and prev == "$" and index - 1 not in self.escaped) \
                or (char != "{" and text.startswith(char, index + 1)) \
                or (char == "(" and (prev not in " \t\n;&|<>()" or index - 1 in self.escaped)
                    and not (prev == "=" and _ARRAY_OPEN.search(text, max(0, index - 200), index))):
            frame[slot] += 1
        return index + 1

    def _on_close(self, index, frame, char):
        slot = 1 + "}])".index(char)
        if char == ")" and frame[0] == "sub" and not frame[3]:
            self.frames.pop()
        else:
            frame[slot] = max(frame[slot] - 1, 0)
        return index + 1

    def _on_hash(self, index, frame):
        """#。読み方(CODE・COMMENT・UNSURE)を決めて kinds に置き、コメントなら行の終わり(`…` の中は閉じる ` まで)へ飛ぶ。"""
        text = self.text
        at, sure = index - 1, True
        while at >= 1 and text[at] == "\n" and at in self.joins:
            sure = sure and not self.joins[at]
            at -= 2
        prev = text[at] if at >= 0 else "\n"
        if at in self.escaped or prev not in " \t\n;&|<>()":
            kind = CODE
        elif prev in "()" or frame[1] or frame[2] or frame[3] or not sure or index < self.unsure_until:
            kind = UNSURE
        else:
            kind = COMMENT
        self.kinds[index] = kind
        if self.line_end < index:   # 同じ行の # ごとに行の終わりを探し直さない(改行の無い長い行で掛け算にしない)
            self.line_end = text.find("\n", index)
            self.line_end = self.size if self.line_end < 0 else self.line_end
        if kind == UNSURE:
            self.unsure_until = self.line_end
        if kind == COMMENT and frame[0] == "`":
            if frame[4] < index:   # 閉じる ` は段ごとに一度だけ探す(コメントごとに探すと長さの 2 乗)
                frame[4] = next_backtick(text, index)
            return min(self.line_end, frame[4])
        if kind == COMMENT:
            return self.line_end
        return index + 1

    def _on_heredoc_head(self, index):
        """< の字。`<<WORD` なら、次の行から読む中身として pending に積む。"""
        match = HEREDOC.match(self.text, index)
        if not match:
            return index + 1
        word = "".join("".join(piece) for piece in HEREDOC_PIECE.findall(match.group("raw")))
        raw = match.group("raw")
        self.pending.append((word, match.group("dash"), any(quote in raw for quote in "'\"\\")))
        return match.end()
