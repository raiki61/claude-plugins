"""coldread-gate.py の部品: ヒアドキュメントの盾。本文を取り出して番号付きの印に替え、$'…' を単一引用の形に書き直す(shield_heredocs)。"""
from __future__ import annotations

import re
from collections.abc import Callable

from coldread_lex import (
    ANSI_C_MARK, _case_at, _CASE_EVENT, _close_paren, _comment_at, Expands, heredoc_delimiter, HEREDOC_MARK, HEREDOC_RE,
    ParenKind, Parens, push_open, _skip_escape, Stage, StagedReader, _Unreadable,
)
from gate_chars import find_or_end, past, unescaped


# $'…'(ANSI-C の引用)の中の \ の書き方のうち、1 字に決まる物(bash の文書の「ANSI-C Quoting」)
_ANSI_C_SIMPLE = {"a": b"\a", "b": b"\b", "e": b"\x1b", "E": b"\x1b", "f": b"\f", "n": b"\n", "r": b"\r",
                  "t": b"\t", "v": b"\v", "\\": b"\\", "'": b"'", '"': b'"', "?": b"?"}


# 盾置換の走査が止まる字(引用・置換の開閉・注釈・ヒアドキュメントの開始)と case・esac の語。間はまとめて飛ばす
_SHIELD_EVENT_RE = re.compile(r"""[\\'"`$()#<}]|""" + _CASE_EVENT)

_OCT_RE = re.compile(r"[0-7]{0,2}")

_HEX_RES = {e: re.compile(r"[0-9A-Fa-f]{1,%d}" % k) for e, k in (("x", 2), ("u", 4), ("U", 8))}


def _ansi_c(text: str, i: int) -> tuple[str, int] | None:
    r"""text[i] から始まる $'…' を、同じ字を運ぶ単一引用の形に書き直す。(書き直した字, 閉じの次の位置)。閉じが無ければ None。

    $'…' の中は \ が書き方の始まりで、\' は閉じにならない。単一引用と同じに読むと閉じの位置を取り違え、
    `--body $'\''"$(cat x)"\'` の $(…) を単一引用の中の字と読んで、ファイルの中身が出るのに字のままの本文を読ませていた。
    中身は bash 5 と同じに開く: \0 などの NUL はそこから後を捨て、知らない書き方(\q・\x の後に 16 進の字が無い)は \ ごと残す。
    \c(制御の字)・UTF-8 にならない字・字の番号の外の \u は読めない物として ANSI_C_MARK を置く(本文に在れば止める)。
    """
    opened, j = _ansi_c_open(text, i + 2)
    if opened is not None and j >= len(text):
        return None
    # 読めない物の閉じが無ければ、文字列の終わりまでを替える(字句解析が引用の閉じ忘れとして止める)
    return "'%s'" % _ansi_c_quoted(opened), min(unescaped(text, "'", j) + 1, len(text))


def _ansi_c_open(text: str, j: int) -> tuple[bytearray | None, int]:
    """_ansi_c の、位置 j からの中身を開いた bytes と、読み終えた位置(閉じの '。無ければ文字列の終わり)。読めない書き方が在れば、
    bytes を None にして、その書き方の次の位置を返す。"""
    out, cut, n = bytearray(), False, len(text)
    while j < n and text[j] != "'":
        if text[j] == "\\" and j + 1 < n:
            got, j = _ansi_c_escape(text, j)
            if got is None:
                return None, j
        else:
            got, j = text[j].encode("utf-8", "surrogatepass"), j + 1
        cut = cut or b"\0" in got
        if not cut:
            out += got
    return out, j


def _ansi_c_quoted(opened: bytearray | None) -> str:
    """開いた bytes を、単一引用の中に書く字にする。開けなかった物(None)と UTF-8 にならない物は ANSI_C_MARK。"""
    if opened is None:
        return ANSI_C_MARK
    try:
        return opened.decode("utf-8").replace("'", "'\\''")
    except UnicodeDecodeError:
        return ANSI_C_MARK


def _ansi_c_octal(e: str, text: str, j: int) -> tuple[bytes, int]:
    r"""\ooo(8 進の番号 1〜3 桁)。"""
    m = _OCT_RE.match(text, j)
    assert m is not None   # 0 字にも当たる
    return bytes([int(e + m.group(0), 8) & 0xFF]), m.end()


def _ansi_c_hex(e: str, text: str, j: int) -> tuple[bytes | None, int]:
    r"""\xHH・\uHHHH・\UHHHHHHHH。16 進の字が続かなければ字のまま、字の番号の外の \u・\U は読めない。"""
    m = _HEX_RES[e].match(text, j)
    if m is None:
        return _ansi_c_literal(e, text, j)
    number = int(m.group(0), 16)
    if e == "x":
        return bytes([number]), m.end()
    if number > 0x10FFFF or 0xD800 <= number <= 0xDFFF:
        return None, m.end()
    return chr(number).encode("utf-8"), m.end()


def _ansi_c_control(e: str, text: str, j: int) -> tuple[None, int]:
    r"""\cX(制御の字)は開かない。"""
    return None, j


def _ansi_c_literal(e: str, text: str, j: int) -> tuple[bytes, int]:
    r"""知らない書き方は \ ごと残す。"""
    return ("\\" + e).encode("utf-8", "surrogatepass"), j


# \ の次の字 → 書き方の読み (その字, text, 続きの位置) → (開いた bytes か None, 次に読む位置)。載せていない字は _ansi_c_literal
_ANSI_C_READERS: dict[str, Callable[[str, str, int], tuple[bytes | None, int]]] = {**dict.fromkeys("01234567", _ansi_c_octal), **dict.fromkeys("xuU", _ansi_c_hex), "c": _ansi_c_control}


def _ansi_c_escape(text: str, j: int) -> tuple[bytes | None, int]:
    r"""_ansi_c の、$'…' の中の位置 j の \ で始まる書き方 1 つの読み → (開いた bytes, 次に読む位置)。読めない書き方(\c・字の番号の
    外の \u)なら bytes を None にする(_ansi_c が ANSI_C_MARK を置く)。"""
    e, j = text[j + 1], j + 2
    if e in _ANSI_C_SIMPLE:
        return _ANSI_C_SIMPLE[e], j
    return _ANSI_C_READERS.get(e, _ansi_c_literal)(e, text, j)


_HEREDOC_HEAD_RE = re.compile(r"<<(-)?\s*")


def _heredoc_at(text: str, i: int, in_sub: bool, top_level: bool) -> tuple[bool, str, str, int] | None:
    r"""i の << が開くヒアドキュメント → (区切りを引用したか, 開始行の続き, 本文, 終わりの行の次の位置)。読めなければ None。

    区切りの語の一部だけを引用した形(`<<\EOF`・`<<E"OF"`・`<<"E"OF`)も読む。bash は語から引用を除いた物(EOF)を区切りにし、
    語のどこかを引用していれば本文を展開しない。前は読めない物として止め、`git commit -F - <<\EOF` の本文に「find」の字が
    在るだけで探しのゲートにも止められた。引用を除いた後に区切りに使えない字の残る形(`<<E\$`)は、今までどおり読まない。
    in_sub(`$(` の段の中)なら、区切りの直後の ) も終わりの行と見る(`x=$(cat <<EOF` … `EOF)`。bash は 3.2 も 5 も、
    そこでヒアドキュメントを終えて置換を閉じ、後ろの行をコマンドとして走らせる。前は読めない物として止めた)。

    置換の中(top_level でない)では、一部だけ引用した区切りの形と、`EOF)` で終わる本文に括弧・引用符・\ を含む形は読まない。
    bash 3.2 は置換の閉じる ) を、ヒアドキュメントを知らずに括弧と引用符を数えて探すので、本文の中の ) で置換を閉じ、
    bash 5 と走る物が割れる(`u="$(cat <<\EOF` の次の行の `)" ; gh …`)。"""
    hm = None if in_sub else HEREDOC_RE.match(text, i)
    if hm:
        return bool(hm.group(2)), hm.group(4), hm.group(5) or "", hm.end()
    head = _HEREDOC_HEAD_RE.match(text, i)
    assert head is not None   # 呼ぶ側は << の位置で呼ぶ
    word = heredoc_delimiter(text, head.end())
    if word is None:
        return None
    parts, quoted, delim, j = word
    partly = len(parts) > 1 or parts[0][0] == "\\"   # 区切りの語の一部だけを引用した形
    # 置換の中では一部だけ引用した区切りを読まない。置換の外の 1 語の区切りは、HEREDOC_RE が読めなかった物(終わりの行が無い)
    # なので、同じ探しを 2 度しない
    if (partly and not top_level) or (not partly and not in_sub):
        return None
    got = _heredoc_tail(text, j, bool(head.group(1)), delim, in_sub)
    return None if got is None else (quoted, *got)


def _heredoc_tail(text: str, j: int, dash: bool, delim: str, in_sub: bool) -> tuple[str, str, int] | None:
    r"""_heredoc_at の、区切りの語の次の位置 j から、(開始行の続き, 本文, 終わりの行の次の位置)。終わりの行が無いか、`EOF)` で終わる
    本文の括弧・引用符で bash 3.2 が置換を閉じる所が割れるなら None。dash は `<<-` か(終わりの行の頭のタブを許す)。"""
    tail = re.compile(r"([^\r\n]*)\r?\n(?:(.*?)\r?\n)??%s%s(?:\r?\n|\r?$%s)"
                      % ("\t*" if dash else "", re.escape(delim), r"|(?P<paren>)(?=\))" if in_sub else ""), re.S)
    tm = tail.match(text, j)
    if tm is None:
        return None
    body = tm.group(2) or ""
    if in_sub and tm.group("paren") is not None and re.search(r"""[()'"`\\]""", body):
        return None
    return tm.group(1), body, tm.end()


def _line_runs_on(rest: str) -> bool:
    r"""ヒアドキュメントの開始行の続き(HEREDOC_RE の群 4)の後で、bash がその行を次の行へつなぐか。行継続(奇数個の \ で終わる)・
    閉じない引用(' " $'…')・閉じない置換(`$(`・`${`・`` ` ``)で終われば真。bash は本文を、つないだ行の終わりの後から読むので、
    次の行を本文と読むと、つないだ行のコマンド(`cat <<'EOF' \` の次の行の `| gh pr comment 1 --body-file -`)を見落とす。
    注釈(語の頭の #)から後ろは見ない(注釈の中の \ と引用符はつながない)。置換の中の注釈は閉じる ) を隠すので真にする。"""
    stack: list[str] = []
    i, n, escaped = 0, len(rest), -2
    while i < n:
        c, top = rest[i], (stack[-1] if stack else None)
        if c == "\\":
            if i + 1 >= n:
                return True
            escaped = i + 1
            i += 2
            continue
        if top == '"':
            i = _runs_on_quoted(rest, i, c, stack)
            continue
        i, verdict = _runs_on_code(rest, i, c, top, stack, escaped)
        if verdict is not None:
            return verdict
        i += 1
    return bool(stack)


def _runs_on_quoted(rest: str, i: int, c: str, stack: list[str]) -> int:
    """_line_runs_on の、二重引用の段の中の字 c(位置 i)の読み。閉じの " で段を下ろし、` と $( ・ ${ で段を積む。次に読む位置を返す。"""
    if c == '"':
        stack.pop()
    elif c == "`":
        stack.append("`")
    elif rest.startswith(("$(", "${"), i):
        i = push_open(rest, i, stack)
    i += 1
    return i


def _runs_on_code(rest: str, i: int, c: str, top: str | None, stack: list[str], escaped: int) -> tuple[int, bool | None]:
    """_line_runs_on の、二重引用の外の字 c(位置 i)の読み → (読んだ最後の字の位置, 答え)。答えが None でなければ、_line_runs_on は
    それを返す(閉じない単一引用・$'…' なら真、注釈の頭なら段が残るか)。escaped は直前に \\ で引用した字の位置。"""
    if c == "'" or rest.startswith("$'", i):
        close = _single_quote_close(rest, i)
        return (i, True) if close is None else (close, None)
    if c == "#" and i - 1 != escaped and (i == 0 or rest[i - 1] in " \t;&|"):
        return i, bool(stack)
    if rest.startswith(("$(", "${"), i):
        i = push_open(rest, i, stack)
    elif c == top:
        stack.pop()
    elif c in '"`':
        stack.append(c)
    elif c == "(" and top == ")":
        stack.append(")")
    return i, None


def _single_quote_close(rest: str, i: int) -> int | None:
    """i で始まる $'…'(中は \\ が次の字を引用する)か '…' の、閉じの ' の位置。閉じなければ None。"""
    j = unescaped(rest, "'", i + 2) if rest[i] == "$" else find_or_end(rest, "'", i + 1)
    return j if j < len(rest) else None


def shield_heredocs(command: str) -> tuple[str | None, list[str]]:
    """ヒアドキュメント本文を取り出し、解析用の文字列では番号付きの印に置き換える。$'…' は単一引用の形に書き直す。
    → (解析用の文字列, 本文の並び)。読む所を言い切れなければ解析用の文字列を None にする。

    番号を振るのは、どの単純コマンドに付いたヒアドキュメントかを後で見分けるため。
    番号が無いと、同じ行の別コマンド(cat > f <<EOF)の中身まで gh の本文候補に混ざる。

    開始の << と見るのは引用の外(と、$(…)・`…` の中)だけ。引用の中と ${ } の中の << は字で、bash もヒアドキュメントにしない
    (`${x:-<<EOF}` の後の行は走る)。前は文字列全体を正規表現で置き換えていたので、`--body $'…\ncat <<EOF\n…\nEOF\n…'` や、
    二重引用の本文に引いた `python3 - <<'PY' … PY` の行が本文から抜かれ、読み手には印(__HEREDOC0__)が届いていた。
    引用の状態は左から 1 度だけ追う。置き換えた後は開始行の続きから読み直すので、同じ行の 2 本目の開始
    (`cat <<A > f; gh … <<B`)も拾う(bash も本文を開始の順に読む)。注釈の中の ' や << は数えない。注釈かどうかは
    normalize_shell と同じ _comment_at で決める(normalize_shell は、盾と読みが割れた所を読めない物として止める)。

    `…` は、bash と同じく閉じる ` を先に決め、中で引用を読み違えても閉じる ` で外へ戻る。置換(`$( )`・`…`)の中のヒアドキュメントの
    本文が、置換を閉じた後の行に在る形(`` x=`cat <<EOF` `` と次の行の本文、`$(cat <<EOF)`)は、bash がその行をコマンドとして
    走らせる(`$( )` は bash 3.2。bash 5 は本文と読む)ので、読めない物とする。
    """
    return _Shield(command).run()


class _Shield(StagedReader):
    """shield_heredocs の 1 回の読み。読みながら text を書き換え、StagedReader の状態のほかに、取り出した本文・
    `…` の段・行継続を持つ。"""

    def __init__(self, command: str) -> None:
        super().__init__(command)
        self.bodies: list[str] = []
        self.ticks: list[int] = []      # stack の中の `…` の段の番号(内側が後ろ)。段は閉じる ` の位置と、入る前の括弧の積みも持つ
        self.pending: list[tuple[int, int]] = []    # 置換の中のヒアドキュメントの (段の深さ, 開始行の終わりの改行の位置)。段がそれより前で閉じれば読めない
        self.joins: dict[int, int] = {}      # 行継続の後の位置 → 直前の字の位置

    def run(self) -> tuple[str | None, list[str]]:
        """→ (解析用の文字列, 本文の並び)。読む所を言い切れなければ (None, 本文の並び)。"""
        try:
            return self._read()
        except _Unreadable:
            return None, self.bodies

    def _read(self) -> tuple[str, list[str]]:
        i = 0
        while True:
            m = _SHIELD_EVENT_RE.search(self.text, i)
            if self.ticks and (m is None or m.start() >= self.stack[self.ticks[-1]].end):
                end = self.stack[self.ticks[-1]].end
                if not self._pop_to(self.ticks[-1], end):
                    raise _Unreadable
                i = end + 1
            elif m is None:
                return self.text, self.bodies
            else:
                i = self._read_event(m)

    def _pop_to(self, k: int, at: int) -> bool:
        """stack を k 段に戻す。戻す段の中のヒアドキュメントの本文が、閉じる所(at)より後の行に在れば読めない。
        `…` の段を戻すときは、括弧の積みを入る前に戻す(normalize_shell は `…` の中の括弧を数えない)。"""
        stack, ticks, pending = self.stack, self.ticks, self.pending
        while pending and pending[-1][0] > k:
            if at < pending.pop()[1]:
                return False
        while ticks and ticks[-1] >= k:
            self.parens[:] = stack[ticks.pop()].parens
        del stack[k:]
        return True

    def _on_escape(self, i: int, top: Stage) -> int:
        """二重引用と ${ } の中の \\。"""
        return _skip_escape(self.text, i, bool(self.ticks))

    def _on_single_quote(self, i: int, top: Stage) -> int:
        """'。閉じの次まで飛ばす。"""
        return past(self.text, "'", i + 1)

    def _on_double_quote(self, i: int, top: Stage) -> int:
        """二重引用の外の "。段を開く。"""
        self.stack.append(Stage('"'))
        return i + 1

    def _on_backtick(self, i: int, top: Stage) -> int:
        """`。閉じる ` の位置を先に決めて段を開く(閉じるのは _read)。"""
        self.ticks.append(len(self.stack))
        self.stack.append(Stage("`", end=unescaped(self.text, "`", i + 1), parens=self.parens[:]))
        return i + 1

    def _shift(self, at: int, end: int, delta: int) -> None:
        """text の at から end の手前までを書き換えて、長さが delta だけ変わった後に、後ろの位置をずらす。
        書き換えた所に在った case(ヒアドキュメントの本文の中など)は、書き換えた所から探し直す。"""
        stack, pending = self.stack, self.pending
        for k in self.ticks:
            if stack[k].end > at:
                stack[k].end += delta
        k = len(pending) - 1
        while k >= 0 and pending[k][1] > at:   # 改行の位置の順に並ぶ
            pending[k] = (pending[k][0], pending[k][1] + delta)
            k -= 1
        if self.case_at >= end - 1:
            self.case_at += delta
        elif self.case_at >= at:
            self.case_at = _case_at(self.text, at)

    def _on_backslash(self, i: int, top: Stage) -> int:
        """引用の外の \\。改行の前(行継続)なら、つないだ後の位置から直前の字を引けるように覚える。ほかは次の字を引用する。"""
        text = self.text
        if text.startswith(("\\\n", "\\\r\n"), i):
            k = i + (3 if text[i + 1] == "\r" else 2)
            self.joins[k] = self.joins.get(i, i - 1)
            return k
        i = _skip_escape(text, i, bool(self.ticks))
        self.escaped_at = i - 1
        return i

    def _on_dollar(self, i: int, top: Stage) -> int:
        """引用の外の $。$'…' は単一引用の形に書き直し、$( と ${ は段を開く。"""
        if self.text.startswith("$$", i):
            return i + 2   # $$'…' の $$ は番号の展開で、後ろの ' は単一引用
        if not self.text.startswith("$'", i):
            return self._on_expansion(i, top)
        got = _ansi_c(self.text, i)
        if got is None:
            return i + 2   # 閉じの無い $'…'。字句解析が引用の閉じ忘れとして止める
        self.text = self.text[:i] + got[0] + self.text[got[1]:]
        self._shift(i, got[1], len(got[0]) - (got[1] - i))
        return i + len(got[0])

    def _on_close_paren(self, i: int, top: Stage) -> int:
        """)。$( の段の最後の ) なら段を閉じ、ほかは引用の外の ( の積みから下ろす。"""
        if top.kind == "(":
            top.opened -= 1
            if not top.opened:
                if not self._pop_to(len(self.stack) - 1, i):
                    raise _Unreadable
                self.closed[i] = "word" if i < self.case_at else None
                i += 1
                return i
        _close_paren(i, self.parens, self.closed, self.case_at, self.case_marks)
        i += 1
        return i

    def _on_hash(self, i: int, top: Stage) -> int:
        """#。注釈か言い切れない(normalize_shell が読めない物とする)なら、行の終わりまで飛ばす。"""
        if _comment_at(self.text, self.joins.get(i, i - 1), self.escaped_at, self.closed) is False:
            return i + 1
        return find_or_end(self.text, "\n", i)

    def _on_redirect(self, i: int, top: Stage) -> int:
        """<。ヒア文字列の <<< は越え、<< はヒアドキュメントとして読む。"""
        if self.text.startswith("<<<", i):
            return i + 3
        if self.text.startswith("<<", i):
            return self._on_heredoc(i, top)
        return i + 1

    def _on_heredoc(self, i: int, top: Stage) -> int:
        """<<。本文を取り出し、解析用の文字列では番号付きの印と開始行の続きに置き換える。"""
        hd = _heredoc_at(self.text, i, top.kind == "(", len(self.stack) == 1)
        if hd is None:
            i += 2   # 読めない形(`<<1`・`<<E\$` など)。normalize_shell が、残った << を読めない物として止める
            return i
        quoted, rest, body, end = hd
        if self.ticks and end > self.stack[self.ticks[-1]].end:
            raise _Unreadable   # 本文が閉じる ` の後の行に在る。bash はその行をコマンドとして走らせる
        if _line_runs_on(rest):
            raise _Unreadable   # 開始行が次の行へつながる。bash は本文を、つないだ行の後から読む
        if self.parens and self.parens[-1][1]:
            # 算術の中の << は桁送りで、bash は後ろの行をコマンドとして走らせる(`$((1<<x))` の後の行)。`((cat <<x)` のように
            # (( を 2 つのサブシェルと読み直す形ではヒアドキュメントになるので、どちらか言い切れない
            raise _Unreadable
        self.bodies.append(Expands(body) if not quoted and re.search(r"[$`]", body) else body)
        head = " " + (HEREDOC_MARK % (len(self.bodies) - 1)) + " "
        new = head + rest + "\n"
        self.text = self.text[:i] + new + self.text[end:]
        self._shift(i, end, len(new) - (end - i))
        if len(self.stack) > 1:
            self.pending.append((len(self.stack), i + len(new) - 1))
        i += len(head)
        return i

    # 段は、二重引用・${ }・それ以外(引用の外と、$(…)・`…` の中)。${ } の中の # と << は字(normalize_shell の ${ } の段と同じ)
    _STEPS = {
        '"': {**StagedReader._QUOTED, "\\": _on_escape, "`": _on_backtick},
        "{": {**StagedReader._BRACE, "\\": _on_escape, "'": _on_single_quote, '"': _on_double_quote, "`": _on_backtick},
    }
    _CODE = {
        **StagedReader._CODE, "\\": _on_backslash, "'": _on_single_quote, '"': _on_double_quote, "`": _on_backtick,
        "$": _on_dollar, ")": _on_close_paren, "#": _on_hash, "<": _on_redirect,
    }
