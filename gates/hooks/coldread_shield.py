"""coldread-gate.py の部品: ヒアドキュメントの盾。本文を取り出して番号付きの印に替え、$'…' を単一引用の形に書き直す(shield_heredocs)。"""
import re

from coldread_lex import (
    ANSI_C_MARK, _case_at, _CASE_EVENT, _case_word, _close_paren, _comment_at, Expands, HEREDOC_MARK, HEREDOC_RE, _open_paren,
    push_open, _skip_escape, _tick_end, _Unreadable,
)


# $'…'(ANSI-C の引用)の中の \ の書き方のうち、1 字に決まる物(bash の文書の「ANSI-C Quoting」)
_ANSI_C_SIMPLE = {"a": b"\a", "b": b"\b", "e": b"\x1b", "E": b"\x1b", "f": b"\f", "n": b"\n", "r": b"\r",
                  "t": b"\t", "v": b"\v", "\\": b"\\", "'": b"'", '"': b'"', "?": b"?"}


# 盾置換の走査が止まる字(引用・置換の開閉・注釈・ヒアドキュメントの開始)と case・esac の語。間はまとめて飛ばす
_SHIELD_EVENT_RE = re.compile(r"""[\\'"`$()#<}]|""" + _CASE_EVENT)

_OCT_RE = re.compile(r"[0-7]{0,2}")

_HEX_RES = {e: re.compile(r"[0-9A-Fa-f]{1,%d}" % k) for e, k in (("x", 2), ("u", 4), ("U", 8))}


def _ansi_c(text, i):
    r"""text[i] から始まる $'…' を、同じ字を運ぶ単一引用の形に書き直す。(書き直した字, 閉じの次の位置)。閉じが無ければ None。

    $'…' の中は \ が書き方の始まりで、\' は閉じにならない。単一引用と同じに読むと閉じの位置を取り違え、
    `--body $'\''"$(cat x)"\'` の $(…) を単一引用の中の字と読んで、ファイルの中身が出るのに字のままの本文を読ませていた。
    中身は bash 5 と同じに開く: \0 などの NUL はそこから後を捨て、知らない書き方(\q・\x の後に 16 進の字が無い)は \ ごと残す。
    \c(制御の字)・UTF-8 にならない字・字の番号の外の \u は読めない物として ANSI_C_MARK を置く(本文に在れば止める)。
    """
    out, j, n, cut = bytearray(), i + 2, len(text), False
    while j < n and text[j] != "'":
        c = text[j]
        if c != "\\" or j + 1 >= n:
            got = c.encode("utf-8", "surrogatepass")
            j += 1
        else:
            got, j = _ansi_c_escape(text, j)
            if got is None:
                return "'%s'" % ANSI_C_MARK, _ansi_c_end(text, j)
        if b"\0" in got:
            cut = True
        if not cut:
            out += got
    if j >= n:
        return None
    try:
        decoded = out.decode("utf-8")
    except UnicodeDecodeError:
        return "'%s'" % ANSI_C_MARK, j + 1
    return "'%s'" % decoded.replace("'", "'\\''"), j + 1


def _ansi_c_escape(text, j):
    r"""_ansi_c の、$'…' の中の位置 j の \ で始まる書き方 1 つの読み → (開いた bytes, 次に読む位置)。読めない書き方(\c・字の番号の
    外の \u)なら bytes を None にする(_ansi_c が ANSI_C_MARK を置く)。"""
    e, j = text[j + 1], j + 2
    if e in _ANSI_C_SIMPLE:
        got = _ANSI_C_SIMPLE[e]
    elif e in "01234567":
        m = _OCT_RE.match(text, j)
        got, j = bytes([int(e + m.group(0), 8) & 0xFF]), m.end()
    elif e in "xuU":
        m = _HEX_RES[e].match(text, j)
        if m is None:
            got = ("\\" + e).encode("utf-8")
        elif e == "x":
            got, j = bytes([int(m.group(0), 16)]), m.end()
        else:
            point, j = int(m.group(0), 16), m.end()
            if point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
                return None, j
            got = chr(point).encode("utf-8")
    elif e == "c":
        return None, j
    else:
        got = ("\\" + e).encode("utf-8", "surrogatepass")
    return got, j


def _ansi_c_end(text, j):
    """$'…' の途中の位置 j から、閉じの次の位置。閉じが無ければ文字列の終わり(字句解析が引用の閉じ忘れとして止める)。"""
    while j < len(text) and text[j] != "'":
        j += 2 if text[j] == "\\" else 1
    return min(j + 1, len(text))


_HEREDOC_HEAD_RE = re.compile(r"<<(-)?\s*")


# 区切りの語の部品: 引用しない字の並び・\ で引用した 1 字・単一引用・二重引用(中は区切りに使える字だけ)
_DELIM_PART_RE = re.compile(r"""[A-Za-z0-9_.-]+|\\[A-Za-z0-9_.-]|'[A-Za-z0-9_.-]*'|"[A-Za-z0-9_.-]*\"""")

_DELIM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")

_WORD_END_RE = re.compile(r"(?=[ \t\r\n;&|<>()`]|$)")


def _heredoc_at(text, i, in_sub, top_level):
    r"""i の << が開くヒアドキュメント → (区切りを引用したか, 開始行の続き, 本文, 終わりの行の次の位置)。読めなければ None。

    区切りの語の一部だけを引用した形(`<<\EOF`・`<<E"OF"`・`<<"E"OF`)も読む。bash は語から引用を除いた物(EOF)を区切りにし、
    語のどこかを引用していれば本文を展開しない。前は読めない物として止め、`git commit -F - <<\EOF` の本文に「find」の字が
    在るだけで探しのゲートにも止められた。引用を除いた後に区切りに使えない字の残る形(`<<E\$`)は、今までどおり読まない。
    in_sub(`$(` の段の中)なら、区切りの直後の ) も終わりの行と見る(`x=$(cat <<EOF` … `EOF)`。bash は 3.2 も 5 も、
    そこでヒアドキュメントを終えて置換を閉じ、後ろの行をコマンドとして走らせる。前は読めない物として止めた)。

    置換の中(top_level でない)では、一部だけ引用した区切りの形と、`EOF)` で終わる本文に括弧・引用符・\ を含む形は読まない。
    bash 3.2 は置換の閉じる ) を、ヒアドキュメントを知らずに括弧と引用符を数えて探すので、本文の中の ) で置換を閉じ、
    bash 5 と走る物が割れる(`u="$(cat <<\EOF` の次の行の `)" ; gh …`)。"""
    if not in_sub:
        hm = HEREDOC_RE.match(text, i)
        if hm:
            return bool(hm.group(2)), hm.group(4), hm.group(5) or "", hm.end()
    head = _HEREDOC_HEAD_RE.match(text, i)
    j, parts = head.end(), []
    while True:
        p = _DELIM_PART_RE.match(text, j)
        if p is None:
            break
        parts.append(p.group(0))
        j = p.end()
    quoted = any(w[0] in "\\'\"" for w in parts)
    delim = "".join(w[1:] if w[0] == "\\" else w[1:-1] if w[0] in "'\"" else w for w in parts)
    if not _DELIM_RE.fullmatch(delim) or not _WORD_END_RE.match(text, j):
        return None
    if not top_level and (len(parts) > 1 or parts[0][0] == "\\"):
        return None   # 置換の中の、一部だけ引用した区切り
    if not in_sub and len(parts) == 1 and parts[0][0] != "\\":
        return None   # HEREDOC_RE が読めなかった 1 語の区切り(終わりの行が無い)。同じ探しを 2 度しない
    tail = re.compile(r"([^\r\n]*)\r?\n(?:(.*?)\r?\n)??%s%s(?:\r?\n|\r?$%s)"
                      % ("\t*" if head.group(1) else "", re.escape(delim), r"|(?P<paren>)(?=\))" if in_sub else ""), re.S)
    tm = tail.match(text, j)
    if tm is None:
        return None
    body = tm.group(2) or ""
    if in_sub and tm.group("paren") is not None and re.search(r"""[()'"`\\]""", body):
        return None   # `EOF)` で終わる本文の括弧・引用符で、bash 3.2 が置換を閉じる所が割れる
    return quoted, tm.group(1), body, tm.end()


def _line_runs_on(rest):
    r"""ヒアドキュメントの開始行の続き(HEREDOC_RE の群 4)の後で、bash がその行を次の行へつなぐか。行継続(奇数個の \ で終わる)・
    閉じない引用(' " $'…')・閉じない置換(`$(`・`${`・`` ` ``)で終われば真。bash は本文を、つないだ行の終わりの後から読むので、
    次の行を本文と読むと、つないだ行のコマンド(`cat <<'EOF' \` の次の行の `| gh pr comment 1 --body-file -`)を見落とす。
    注釈(語の頭の #)から後ろは見ない(注釈の中の \ と引用符はつながない)。置換の中の注釈は閉じる ) を隠すので真にする。"""
    stack, i, n, escaped = [], 0, len(rest), -2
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


def _runs_on_quoted(rest, i, c, stack):
    """_line_runs_on の、二重引用の段の中の字 c(位置 i)の読み。閉じの " で段を下ろし、` と $( ・ ${ で段を積む。次に読む位置を返す。"""
    if c == '"':
        stack.pop()
    elif c == "`":
        stack.append("`")
    elif rest.startswith(("$(", "${"), i):
        i = push_open(rest, i, stack)
    i += 1
    return i


def _runs_on_code(rest, i, c, top, stack, escaped):
    """_line_runs_on の、二重引用の外の字 c(位置 i)の読み → (読んだ最後の字の位置, 答え)。答えが None でなければ、_line_runs_on は
    それを返す(閉じない単一引用・$'…' なら真、注釈の頭なら段が残るか)。escaped は直前に \\ で引用した字の位置。"""
    if c == "`" and top == "`":
        stack.pop()
    elif rest.startswith("$'", i) or c == "'":
        i = _single_quote_close(rest, i)
        if i is None:
            return None, True
    elif c in '"`':
        stack.append(c)
    elif rest.startswith(("$(", "${"), i):
        i = push_open(rest, i, stack)
    elif c == "(" and top == ")":
        stack.append(")")
    elif c in ")}" and c == top:
        stack.pop()
    elif c == "#" and i - 1 != escaped and (i == 0 or rest[i - 1] in " \t;&|"):
        return i, bool(stack)
    return i, None


def _single_quote_close(rest, i):
    """i で始まる $'…'(中は \\ が次の字を引用する)か '…' の、閉じの ' の位置。閉じなければ None。"""
    n = len(rest)
    if rest.startswith("$'", i):
        j = i + 2
        while j < n and rest[j] != "'":
            j += 2 if rest[j] == "\\" else 1
        if j >= n:
            return None
        return j
    j = rest.find("'", i + 1)
    if j < 0:
        return None
    return j


def shield_heredocs(command):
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


class _Shield:
    """shield_heredocs の 1 回の読み。字を左から 1 度だけ読み、読みの状態(書き換えた字・取り出した本文・引用と置換の段・
    括弧と case の積み・行継続)を持つ。段ごとの読みは _in_* のメソッド、引用の外の字の種類ごとの読みは _on_* のメソッドで、
    どれも次に読む位置を返す。読む所を言い切れないときは _Unreadable を投げる。"""

    def __init__(self, command):
        self.bodies = []
        self.text = command
        # 文脈と、$( の段なら開いた括弧の数、`…` の段なら閉じる ` の位置と入る前の括弧の積み。None=引用の外、'"'=二重引用、
        # "("=$(…)、"`"=`…`、"{"=${ }
        self.stack = [[None, 0]]
        self.ticks = []      # stack の中の `…` の段の番号(内側が後ろ)
        self.pending = []    # 置換の中のヒアドキュメントの (段の深さ, 開始行の終わりの改行の位置)。段がそれより前で閉じれば読めない
        # 引用の外の ( の積み(_open_paren)と、閉じた ) の種類と、行継続の後の位置 → 直前の字の位置
        self.parens, self.closed, self.joins = [], {}, {}
        self.case_marks = []   # 開いている case ごとの、case の所の括弧の積みの深さ(_case_word)
        self.escaped_at = -2
        self.case_at = _case_at(self.text)

    def run(self):
        """→ (解析用の文字列, 本文の並び)。読む所を言い切れなければ (None, 本文の並び)。"""
        try:
            return self._read()
        except _Unreadable:
            return None, self.bodies

    def _read(self):
        i = 0
        while True:
            m = _SHIELD_EVENT_RE.search(self.text, i)
            if self.ticks and (m is None or m.start() >= self.stack[self.ticks[-1]][1]):
                end = self.stack[self.ticks[-1]][1]
                if not self._pop_to(self.ticks[-1], end):
                    raise _Unreadable
                i = end + 1
                continue
            if m is None:
                return self.text, self.bodies
            i, c, top = m.start(), m.group(0), self.stack[-1]
            if top[0] == '"':
                i = self._in_double_quote(i, c)
                continue
            if top[0] == "{":
                i = self._in_brace(i, c)
                continue
            i = self._in_code(i, c, top)

    def _pop_to(self, k, at):
        """stack を k 段に戻す。戻す段の中のヒアドキュメントの本文が、閉じる所(at)より後の行に在れば読めない。
        `…` の段を戻すときは、括弧の積みを入る前に戻す(normalize_shell は `…` の中の括弧を数えない)。"""
        stack, ticks, pending = self.stack, self.ticks, self.pending
        while pending and pending[-1][0] > k:
            if at < pending.pop()[1]:
                return False
        while ticks and ticks[-1] >= k:
            self.parens[:] = stack[ticks.pop()][2]
        del stack[k:]
        return True

    def _open_tick(self, at):
        self.ticks.append(len(self.stack))
        self.stack.append(["`", _tick_end(self.text, at), self.parens[:]])

    def _shift(self, at, end, delta):
        """text の at から end の手前までを書き換えて、長さが delta だけ変わった後に、後ろの位置をずらす。
        書き換えた所に在った case(ヒアドキュメントの本文の中など)は、書き換えた所から探し直す。"""
        stack, pending = self.stack, self.pending
        for k in self.ticks:
            if stack[k][1] > at:
                stack[k][1] += delta
        k = len(pending) - 1
        while k >= 0 and pending[k][1] > at:   # 改行の位置の順に並ぶ
            pending[k] = (pending[k][0], pending[k][1] + delta)
            k -= 1
        if self.case_at >= end - 1:
            self.case_at += delta
        elif self.case_at >= at:
            self.case_at = _case_at(self.text, at)

    def _in_double_quote(self, i, c):
        """二重引用の中。見るのは \\・閉じる "・`…`・$( )・${ } の頭だけ。"""
        text, stack = self.text, self.stack
        if c == "\\":
            i = _skip_escape(text, i, bool(self.ticks))
        elif c == '"':
            stack.pop()
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        elif text.startswith("$(", i):
            stack.append(["(", 1])
            i += 2
        elif text.startswith("${", i):
            stack.append(["{", 0])
            i += 2
        else:
            i += 1
        return i

    def _in_brace(self, i, c):
        """${ } の中: 引用と入れ子だけを追う(# も << も字。normalize_shell の ${ } の段と同じ)。"""
        text, stack = self.text, self.stack
        if c == "\\":
            i = _skip_escape(text, i, bool(self.ticks))
        elif c == "'":
            j = text.find("'", i + 1)
            i = len(text) if j < 0 else j + 1
        elif c == '"':
            stack.append(['"', 0])
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        elif text.startswith("${", i):
            stack.append(["{", 0])
            i += 2
        elif c == "}":
            stack.pop()
            i += 1
        else:
            i += 1
        return i

    def _in_code(self, i, c, top):
        """引用の外(と、$(…)・`…` の中)。字の種類ごとに読む。"""
        text = self.text
        if c == "\\":
            i = self._on_backslash(i)
        elif c in ("'", '"', "`"):
            i = self._on_quote(i, c)
        elif c == "$":
            i = self._on_dollar(i)
        elif c == "(":
            i = self._on_open_paren(i, top)
        elif c == ")":
            i = self._on_close_paren(i, top)
        elif c in ("case", "esac"):
            _case_word(text, i, c, self.parens, self.case_marks)
            i += 4
        elif c == "#":
            i = self._on_hash(i)
        elif text.startswith("<<<", i):
            i += 3   # ヒア文字列
        elif text.startswith("<<", i):
            i = self._on_heredoc(i, top)
        else:
            i += 1
        return i

    def _on_quote(self, i, c):
        """引用の外の '・"・`。'…' は閉じの次まで飛ばし、" と ` は段を開く。"""
        text = self.text
        if c == "'":
            j = text.find("'", i + 1)
            i = len(text) if j < 0 else j + 1
        elif c == '"':
            self.stack.append(['"', 0])
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        return i

    def _on_open_paren(self, i, top):
        """(。$( の段なら開いた括弧の数を足し、引用の外の ( の積みに載せる。"""
        text = self.text
        if top[0] == "(":
            top[1] += 1
        _open_paren(text, i, self.parens)
        i += 1
        return i

    def _on_backslash(self, i):
        """\\ と改行(行継続)は、つないだ後の位置から直前の字を引けるように覚える。ほかの \\ は次の字を引用する。"""
        text = self.text
        if text.startswith(("\\\n", "\\\r\n"), i):
            k = i + (3 if text[i + 1] == "\r" else 2)
            self.joins[k] = self.joins.get(i, i - 1)
            i = k
        else:
            i = _skip_escape(text, i, bool(self.ticks))
            self.escaped_at = i - 1
        return i

    def _on_dollar(self, i):
        """$。$'…' は単一引用の形に書き直し、$( と ${ は段を開く。"""
        if self.text.startswith("$'", i):
            got = _ansi_c(self.text, i)
            if got is None:
                i += 2   # 閉じの無い $'…'。字句解析が引用の閉じ忘れとして止める
            else:
                self.text = self.text[:i] + got[0] + self.text[got[1]:]
                self._shift(i, got[1], len(got[0]) - (got[1] - i))
                i += len(got[0])
        elif self.text.startswith("$(", i):
            self.stack.append(["(", 1])
            i += 2
        elif self.text.startswith("${", i):
            self.stack.append(["{", 0])
            i += 2
        else:
            i += 2 if self.text.startswith("$$", i) else 1   # $$'…' の $$ は番号の展開で、後ろの ' は単一引用
        return i

    def _on_close_paren(self, i, top):
        """)。$( の段の最後の ) なら段を閉じ、ほかは引用の外の ( の積みから下ろす。"""
        if top[0] == "(":
            top[1] -= 1
            if not top[1]:
                if not self._pop_to(len(self.stack) - 1, i):
                    raise _Unreadable
                self.closed[i] = "word" if i < self.case_at else None
                i += 1
                return i
        _close_paren(i, self.parens, self.closed, self.case_at, self.case_marks)
        i += 1
        return i

    def _on_hash(self, i):
        """#。注釈か言い切れない(normalize_shell が読めない物とする)なら、行の終わりまで飛ばす。"""
        text = self.text
        if _comment_at(text, self.joins.get(i, i - 1), self.escaped_at, self.closed) is False:
            i += 1
        else:   # 注釈か、言い切れない(normalize_shell が読めない物とする)
            nl = text.find("\n", i)
            i = len(text) if nl < 0 else nl
        return i

    def _on_heredoc(self, i, top):
        """<<。本文を取り出し、解析用の文字列では番号付きの印と開始行の続きに置き換える。"""
        hd = _heredoc_at(self.text, i, top[0] == "(", len(self.stack) == 1)
        if hd is None:
            i += 2   # 読めない形(`<<1`・`<<E\$` など)。normalize_shell が、残った << を読めない物として止める
            return i
        quoted, rest, body, end = hd
        if self.ticks and end > self.stack[self.ticks[-1]][1]:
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
