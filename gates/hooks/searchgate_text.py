"""searchgate のコマンドの字の読み: $( )・` `・<( ) の置換の中身を取り出す・引用したヒアドキュメントの本文を除く・
二重引用の中の置換を埋め草に替える。
"""
from __future__ import annotations

import re
import types
import typing
from collections.abc import Callable

from gate_chars import find_or_end, past_plain, unescaped
from searchgate_limits import CUT_QUOTES, READS_MAX, SPENT


# _close の答え(text → {$( の位置: 閉じる ) の次の位置か None})。1 つのコマンドの検査で同じ字を何度も渡すので覚えておく
_CLOSES: dict[str, dict[int, int | None]] = {}


def _close(text: str, i: int) -> int | None:
    """i の $( を閉じる ) の次の位置を、中の単一引用・二重引用・\\・` … `・入れ子の $( ) を見て決める。閉じなければ None。
    中の $( は、その $( から読んだ答えを使う(引用の外でも二重引用の中でも、そこから閉じるまでの読み方は外の $( と同じ)。
    答えは text ごとに覚え、字を 1 度ずつ読む(前は $( ごとに初めから読み直し、閉じない $( が並ぶと字の数の 2 乗の時間が
    かかって、`$($\\)` を 2 万並べたヒアドキュメントで 60 秒かかり、フックの時間切れで探すコマンドを通していた)。それでも
    読んだ字が多すぎれば、読み切れないとして止める(READS_MAX)。"""
    memo = _CLOSES.get(text)
    if memo is None:
        if len(_CLOSES) > 64:
            _CLOSES.clear()
        memo = _CLOSES[text] = {}
    if i in memo:
        return memo[i]
    read = _close_scan(text, i, memo)
    SPENT.reads += read
    if SPENT.reads > READS_MAX:
        raise ValueError("$( ) と引用が多く、探す場所を読み切れない")
    return memo[i]


def _scan_nested(text: str, j: int, memo: dict[int, int | None], stack: list[list[int]]) -> tuple[int | None, int]:
    """_close_scan の、j の $( か組(` … `・' … ')を越える手 → (次に読む位置。閉じなければ None, 越えた組の字の数)。$( は、memo に
    答えが在ればそれで越え、無ければ stack に積んで中を読む。"""
    if text[j] == "$" and j not in memo:
        stack.append([j, 1, False])
        return j + 2, 0
    if text[j] == "$":
        return memo[j], 0
    end = unescaped(text, "`", j + 1) if text[j] == "`" else find_or_end(text, "'", j + 1)
    return (end + 1 if end < len(text) else None), end - j


def _scan_char(c: str, j: int, top: list[int], stack: list[list[int]], memo: dict[int, int | None]) -> int:
    """_close_scan の、引用の頭・\\・$( ・` でない字 c(j の字)。読んでいる $( の top の二重引用と括弧の深さを替え、閉じた $( を
    stack から降ろして memo に置く。→ 次に読む位置。"""
    if top[2]:
        if c == '"':
            top[2] = False
        j += 1
    elif c == '"':
        top[2] = True
        j += 1
    elif c == "(":
        top[1] += 1
        j += 1
    elif c == ")":
        top[1] -= 1
        j += 1
        if not top[1]:
            memo[stack.pop()[0]] = j
    else:
        j += 1
    return j


def _close_scan(text: str, i: int, memo: dict[int, int | None]) -> int:
    """_close の読み。i の $( から字を 1 度ずつ読み、閉じた $( ごとに閉じる ) の次の位置を memo に置く(閉じなかった物は None)。
    → 読んだ字の数。"""
    n, read = len(text), 0
    # 読んでいる途中の $( ごとに [始まり, 括弧の深さ, 二重引用の中か]。内側の $( が閉じたら外側の続きに戻る
    stack: list[list[int]] = [[i, 1, False]]
    j = i + 2
    while stack and j < n:
        top, c = stack[-1], text[j]
        if c == "\\":
            j += 2
        elif text.startswith("$(", j) or c == "`" or (c == "'" and not top[2]):
            past, skipped = _scan_nested(text, j, memo, stack)
            if past is None:
                break
            j = past
            read += skipped
        else:
            j = _scan_char(c, j, top, stack, memo)
        read += 1
    for start, _, _ in stack:   # 閉じなかった $( (中の $( が閉じないなら外も閉じない)
        memo[start] = None
    return read


# _count_close の答え(text → {( の位置: 引用を見ずに数えて閉じる ) の次の位置})
_COUNTS: dict[str, dict[int, int]] = {}


def _count_close(text: str, i: int) -> int | None:
    """i の $( を、引用を見ずに括弧を数えて閉じる ) の次の位置。閉じなければ None。括弧の対応は text ごとに 1 度だけ決める
    (前は $( ごとに終わりまで数え直し、閉じない $( を 9000 並べた 99KB の語で 40 秒を超え、フックの時間切れで探すコマンドを
    通していた)。"""
    memo = _COUNTS.get(text)
    if memo is None:
        if len(_COUNTS) > 64:
            _COUNTS.clear()
        memo = {}
        opened: list[int] = []
        for k, c in enumerate(text):
            if c == "(":
                opened.append(k)
            elif c == ")" and opened:
                memo[opened.pop()] = k + 1
        _COUNTS[text] = memo
    return memo.get(i + 1)


def _plain_end(text: str, j: int) -> int:
    """j から、次の " ・` ・$( (\\ の後の字は飛ばす)の手前までの終わり。"""
    n = len(text)
    while j < n and text[j] not in '"`' and not text.startswith("$(", j):
        j += 2 if text[j] == "\\" else 1
    return min(j, n)


def _past_quote(text: str, i: int) -> int:
    """i の ' か " を閉じる引用符の次の位置(" の中は \\ の後の字を飛ばす)。閉じなければ text の終わりより後ろ。"""
    if text[i] == "'":
        return find_or_end(text, "'", i + 1) + 1
    return unescaped(text, '"', i + 1) + 1


def substitutions(text: str, bare: bool = True, heredoc: bool = False) -> list[str]:
    """引用の単一の外にある $( … ) と ` … ` の中身。二重引用の中も読む(シェルが展開する)。bare が偽なら、引用の外の $( … ) は
    返さない(トークン化がその語に中身を subs として残すか、閉じる所を言い切れなければ単純コマンドに割り、外のコマンドの cd と
    代入の中で見るので)。heredoc が真なら、text は
    区切りを引用しないヒアドキュメントの本文で、' と " は引用でなく字(シェルは本文の中のどこの $( … ) も走らせる)。"""
    return [inner for _, inner in _placed_substitutions(text, bare, heredoc)]


def _placed_substitutions(text: str, bare: bool = True, heredoc: bool = False) -> list[tuple[int, str]]:
    """substitutions の中身に、置換の頭の位置を添えた (位置, 中身) の並び(位置の順)。"""
    out: list[tuple[int, str]] = []
    i, in_dq, n = 0, False, len(text)
    while i < n:
        c = text[i]
        if text.startswith("$(", i) and not text.startswith("$((", i):
            head = i
            inners: list[str] = []
            i = _paren_substitution(text, i, n, bare or in_dq, inners)
            out += [(head, inner) for inner in inners]
        elif c == "`":
            j = text.find("`", i + 1)
            if j < 0:
                break
            out.append((i, text[i + 1:j]))
            i = j + 1
        elif heredoc:
            i += 2 if c == "\\" else 1
        else:
            i, in_dq = past_plain(text, i, in_dq)
    return out


def _paren_substitution(text: str, i: int, n: int, whole: bool, out: list[str]) -> int:
    """substitutions の、i の $( … )。中身を out に足し(whole が偽なら、中の ` … ` だけ)、閉じる ) の次の位置を返す。"""
    jc = _count_close(text, i)
    # 引用の中の ) では閉じない(前は引用を見ずに数え、`x=$(echo ')' `rg foo /`)` の ' の中の ) で閉じたと読んで、後ろの
    # ` … ` を単一引用の中と見て通していた)。引用を見て閉じる所が決まればそこまでを中身にし、決まらないときだけ引用を
    # 見ない数え方の所にする(前は遠い方まで中身にし、`x=$(sed 's/(.*//' f); n=`rg foo /`` の引用の中の ( で数え方が
    # 閉じずに終わりまで中身と読み、後ろの ` … ` を外のコマンドとして見ずに通していた)
    jq = _close(text, i)
    j = jq or jc or n
    if whole:
        if jq and (jc is None or jq < jc):
            _read_past_close(text, i, jc, jq, out)
        out.append(text[i + 2:j - 1])
    elif "`" in text[i + 2:j - 1]:
        # 中に ` が在る引用の外の $( … ) は、トークン化が語に留めず単純コマンドに割る。割った語は ` の中身を持たないので、
        # 中の ` … ` をここで拾う(前は $( … ) ごと飛ばし、`x=$(echo `rg foo /`)` を通していた)
        out.extend(substitutions(text[i + 2:j - 1], bare=False))
    return j


def _read_past_close(text: str, i: int, jc: int | None, jq: int, out: list[str]) -> None:
    """substitutions の、i の $( を引用を見て閉じる所(jq)が、引用を見ない数え方の閉じ(jc。閉じなければ None)より手前のとき、
    数え方の中身も out に足す。読んだ字は予算(SPENT)に数える。"""
    # 引用を見る閉じが数え方の閉じより手前のときは、数え方の中身も読む(引用を見る閉じは case の型・# の注釈・${ } の
    # 中の ) を知らないので、`x="$(echo "(" ; case a in a) :;; esac; rg foo /)"` を手前で閉じ、rg を落としていた)。
    # 数え方が閉じないときは、引用を見る閉じの後ろにすぐ " ・` ・$( が来るなら、そこで閉じたと見て足さない(終わりまで
    # 読むと、`echo "$(echo '(')"; git commit -m "note; find / -name x"` の後ろの引用の中の字をコマンドと読んで止めすぎ、
    # 引用した ( を持つ置換を 600 並べた語で 30 秒を超えていた)。ほかの字が続くなら、手前で閉じたと読み違えた見込みが
    # あるので終わりまで読む(次の " の手前までにすると、`…; esac; echo "hi"; rg foo /)"` の rg を落とす)。読んだ字は
    # 予算に数える。終わりまで読むときは、後ろの " ごとにその手前で切った中身と、終わりの 1 字を落とした中身も読む
    # (外の閉じの " まで中身にすると、`x="$(…; rg foo /)"; echo ok` の中の rg を引用の中と読む)。切るのは、後ろの
    # 初めの CUT_QUOTES 個の " と、その先は ) ごとにその後ろの次の " だけ(" ごとに全部切ると、`echo "$(grep -c "(" f) done"` の後ろに
    # echo "step" を 150 行続けた 11KB の台本で、読んだ量が " の数と長さの積で増えて予算に当たり、止めすぎていた。) の直後の
    # " だけにすると、`x="$(…; rg foo /) tail"; echo ok` の rg を落とす)
    n = len(text)
    end = jc - 1 if jc else n if _plain_end(text, jq) > jq else jq
    if end > jq:
        cuts, shut = [end], False
        if end == n:
            cuts = []
            for k in range(jq, n):
                if text[k] == '"' and (len(cuts) < CUT_QUOTES or shut):
                    cuts.append(k)
                shut = text[k] == ")" or (shut and text[k] != '"')
            cuts += [n - 1, n]
        for cut in cuts:
            out.append(text[i + 2:cut])
            SPENT.reads += cut - i
        if SPENT.reads > READS_MAX:
            raise ValueError("$( ) と引用が多く、探す場所を読み切れない")


# ${名前} のうち、中に引用も置換も持たない物(without_quoted_bodies が読み飛ばせる形)
_PLAIN_BRACE_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")

_CASE_RE = re.compile(r"(?<![\w.-])(?:case|esac)(?![\w.-])")

_HERE_HEAD_RE = re.compile(r"<<(-)?[ \t]*")


def _closes_in(text: str, s: int, end: int, comments: bool) -> bool:
    """s の `$(` を、bash 3.2 のように括弧と引用符を数えて閉じる ) が、end より前に在るか。3.2 は置換の中のヒアドキュメントを
    知らずに数えるので、本文の中の ) で置換を閉じ、本文の後ろの字をコマンドとして走らせる(`x=$(cat <<'E'` の次の行の
    `a) echo RAN` は 3.2 で echo が走る)。comments が真なら、語の頭の # から行の終わりまでを数えない。"""
    depth, i = 1, s + 2
    while depth and i < end:
        c = text[i]
        if c == "\\":
            i += 2
        elif c in "'\"":
            i = _past_quote(text, i)
        elif comments and c == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            i = find_or_end(text, "\n", i)
        else:
            depth += (c == "(") - (c == ")")
            i += 1
    return not depth


# 標準入力や置換の中身をスクリプトとして走らせうる語(bash <<'EOF'・ssh host bash <<'EOF'・bash -c "$(cat <<'EOF'"・eval)
_SHELL_WORD_RE = re.compile(r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|eval|source)(?![\w.-])")


def _opening_lines(command: str, at: int, start: int) -> str:
    """at の `<<` を書いた開始行(\\ で前の行からつながるなら、つないだ行の全部)から、本文の前(start)まで。"""
    head = command.rfind("\n", 0, at) + 1
    while head > 1 and command[head - 2] == "\\" and (head < 3 or command[head - 3] != "\\"):
        head = command.rfind("\n", 0, head - 1) + 1
    return command[head:start]


def without_quoted_bodies(cr: types.ModuleType, command: str) -> str | None:
    """区切りを引用したヒアドキュメント(`<<'EOF'`・`<<"EOF"`・`<<\\EOF`・`<<E"OF"`)の本文を除いたコマンド。シェルはその本文を
    展開も実行もしないので、本文の中の字は探すツールの語でない。除く本文が無いか、読み切れない形(閉じない引用・バッククォート・
    `$((`・`$'`・中身の在る `${ }`・case・迷う #・終わりの行の無い本文・bash 3.2 が本文の中で置換を閉じる形)なら None。

    区切りを引用しない本文は除かない(シェルが中の `$( )` を走らせる)。開始行(\\ でつないだ行を含む)にシェル・eval・source の語が
    在る本文も除かない(`bash <<'EOF'`・`ssh host bash <<'EOF'`・`bash -s <<'EOF'` の本文はシェルが走らせるスクリプト。前は除いて、
    `x=$[1+1]; bash <<'EOF'` の本文の `find / -name x` を通していた)。開始行が \\ で次の行へつながるときは、つないだ行の後から
    本文を読む(bash と同じ。つないだ行はコマンドとして残る)。置換の中では、終わりの語に ) を続けた行(`EOF)`)でも本文を閉じる
    (bash 5 の読み。zsh は `EOF` だけの行で閉じるので、zsh の本文はこれより長く、除く字はどちらでも本文の中に在る)。"""
    try:
        spans = _QuotedBodies(cr, command).run()
    except _Unreadable:
        return None
    if not spans:
        return None
    out: list[str] = []
    at = 0
    for start, end in spans:
        out.append(command[at:start])
        at = end
    return "".join(out) + command[at:]


class _Unreadable(Exception):
    """without_quoted_bodies が読み切れない形。without_quoted_bodies は None を返す。"""


class _Heredoc(typing.NamedTuple):
    """_QuotedBodies が次の行から本文を読むヒアドキュメント 1 つ。"""
    quoted: bool   # 区切りを引用したか
    dash: bool     # `<<-` か
    delim: str     # 引用を除いた区切りの語
    subs: list[int]   # 囲む $( の位置(外が先)
    in_sub: bool   # $( のじかの中か
    at: int        # `<<` の位置


class _QuotedBodies:
    """without_quoted_bodies の 1 回の読み。字を左から 1 度だけ読み、読みの状態(開いた $( ・( ・二重引用の積み・次の行から本文を
    読むヒアドキュメント・\\ で引用した字の位置)と、除く本文の範囲(spans)を持つ。読みは _on_* の
    メソッド(字の位置と一番上の段を受け、次に読む位置を返す)で、どの字をどれで読むかは表(_QUOTED・_CODE)に在る。読み切れない形なら _Unreadable を投げる。"""

    def __init__(self, cr: types.ModuleType, command: str) -> None:
        self.cr, self.command = cr, command
        self.stack: list[tuple[str, int]] = []
        self.pending: list[_Heredoc] = []
        self.spans: list[tuple[int, int]] = []
        self.n, self.escaped = len(command), -1

    def run(self) -> list[tuple[int, int]]:
        """→ 除く本文の (始まり, 終わり) の並び。"""
        i = 0
        while i < self.n:
            top = self.stack[-1][0] if self.stack else None
            i = self._read_at(i, top)
        if self.stack or self.pending:
            raise _Unreadable
        return self.spans

    def _read_at(self, i: int, top: str | None) -> int:
        """i の字を読み、次に読む位置を返す。読みは、二重引用の中なら _QUOTED、外なら _CODE の表で引く(載せていない字は越える)。"""
        if self.command.startswith(("`", "$((", "$'", '$"'), i):
            raise _Unreadable
        read = (self._QUOTED if top == '"' else self._CODE).get(self.command[i])
        return i + 1 if read is None else read(self, i, top)

    def _on_backslash(self, i: int, top: str | None) -> int:
        """\\。次の字を引用する。"""
        self.escaped = i + 1
        return i + 2

    def _on_dollar(self, i: int, top: str | None) -> int:
        """$。${名前} は越え、$( は段を開く。ほかの $ は字。"""
        if self.command.startswith("${", i):
            return self._on_brace(i)
        if not self.command.startswith("$(", i):
            return i + 1
        self.stack.append(("$(", i))
        return i + 2

    def _on_double_quote(self, i: int, top: str | None) -> int:
        """"。二重引用の段を閉じるか開く。"""
        if top == '"':
            self.stack.pop()
        else:
            self.stack.append(('"', i))
        return i + 1

    def _on_word_head(self, i: int, top: str | None) -> int:
        """c と e。case・esac の語は読み切れない(型の閉じの ) を括弧と数えてしまう)。"""
        if _CASE_RE.match(self.command, i):
            raise _Unreadable
        return i + 1

    def _on_redirect(self, i: int, top: str | None) -> int:
        """<。ヒア文字列の <<< は越え、<< はヒアドキュメントの頭として読む。"""
        if self.command.startswith("<<<", i):
            return i + 3
        return self._on_heredoc_head(i, top) if self.command.startswith("<<", i) else i + 1

    def _on_brace(self, i: int) -> int:
        """${。中に引用も置換も持たない ${名前} だけを読み飛ばし、閉じの } の次の位置を返す。"""
        m = _PLAIN_BRACE_RE.match(self.command, i)
        if m is None:
            raise _Unreadable
        return m.end()

    def _on_single_quote(self, i: int, top: str | None) -> int:
        """引用の外の '。閉じの ' の次の位置を返す。"""
        j = find_or_end(self.command, "'", i + 1)
        if j == self.n:
            raise _Unreadable
        return j + 1

    def _on_open(self, i: int, top: str | None) -> int:
        """引用の外の (。(( は読み切れない。"""
        if self.command.startswith("((", i):
            raise _Unreadable
        self.stack.append(("(", i))
        return i + 1

    def _on_close(self, i: int, top: str | None) -> int:
        """引用の外の )。開きの無い ) は読み切れない。"""
        if not self.stack:
            raise _Unreadable
        self.stack.pop()
        return i + 1

    def _on_hash(self, i: int, top: str | None) -> int:
        """引用の外の #。語の頭の # なら行の終わり(改行の位置)へ飛ぶ。→ 次に読む位置。"""
        prev = self.command[i - 1] if i else "\n"
        if i - 1 == self.escaped:
            return i + 1
        if prev in "()<>":
            raise _Unreadable   # zsh はパターンの字と読みうる(`(#i)`)
        return find_or_end(self.command, "\n", i) if prev in " \t\n;&|" else i + 1

    def _on_heredoc_head(self, i: int, top: str | None) -> int:
        """<<。区切りの語を読み、次の行から読む本文として pending に積む。"""
        head = _HERE_HEAD_RE.match(self.command, i)
        assert head is not None   # 呼ぶのは i が `<<` のときだけなので、必ず当たる
        word: tuple[object, bool, str, int] | None = self.cr.heredoc_delimiter(self.command, head.end())
        if word is None:
            raise _Unreadable
        _, quoted, delim, j = word
        subs = [at for kind, at in self.stack if kind == "$("]
        self.pending.append(_Heredoc(quoted, bool(head.group(1)), delim, subs, top == "$(", i))
        return j

    def _on_newline(self, i: int, top: str | None) -> int:
        """引用の外の改行。この行で始まったヒアドキュメントの本文を順に読み、除く物を spans に足す。→ 本文の後ろの位置。"""
        i += 1
        for here in self.pending:
            start = i
            i, after = self._body_end(here, start)
            if any(_closes_in(self.command, s, i, comments) for s in here.subs for comments in (True, False)):
                raise _Unreadable
            if here.quoted and i > start and not _SHELL_WORD_RE.search(_opening_lines(self.command, here.at, start)):
                self.spans.append((start, i))
            i = after
        self.pending = []
        return i

    def _body_end(self, here: _Heredoc, i: int) -> tuple[int, int]:
        """i の行から始まるヒアドキュメント here の本文の (終わり, コマンドの続きの位置)。終わりの行が無ければ読み切れない。"""
        while i < self.n:
            end = find_or_end(self.command, "\n", i)
            line = self.command[i:end]
            word = line.lstrip("\t") if here.dash else line
            if word.rstrip("\r") == here.delim:
                return i, end + 1
            if here.in_sub and word.startswith(here.delim + ")"):
                if len(self.pending) > 1:
                    raise _Unreadable
                return i, i + len(line) - len(word) + len(here.delim)   # ) からはコマンド
            i = end + 1
        raise _Unreadable

    # 止まる字 → 読み。二重引用の中と外(引用の外と、$( )・( ) の中)
    _QUOTED: typing.ClassVar[dict[str, Callable[[_QuotedBodies, int, str | None], int]]] = {"\\": _on_backslash, "$": _on_dollar, '"': _on_double_quote}
    _CODE: typing.ClassVar[dict[str, Callable[[_QuotedBodies, int, str | None], int]]] = {
        **_QUOTED, "'": _on_single_quote, "(": _on_open, ")": _on_close, "#": _on_hash, "c": _on_word_head, "e": _on_word_head,
        "<": _on_redirect, "\n": _on_newline,
    }


def _filled_copy(cr: types.ModuleType, text: str) -> str | None:
    """text の置換のうち、中に " を持つ二重引用の中の $( )・${ } と、全ての ` … ` の中身を、投稿の前のゲートと同じ埋め草に
    替えた写し。` … ` は語に割ると中の空白・; で割れ、x=`echo a` find / の後ろの find をコマンドと読まないので、中身を問わず替える。
    替える物が無いか、閉じる所を言い切れなければ None。"""
    spans = cr.substitution_spans(text)
    chars: list[str] | None = None
    for start, end, kind, in_dq in spans or ():
        if kind == "(" and not in_dq:
            continue
        head = start + (1 if kind == "`" else 2)
        body = text[head:end]
        if (in_dq and '"' in body) if kind == "{" else (kind == "`" or '"' in body):
            chars = chars or list(text)
            chars[head:end] = cr.SUB_FILL * (end - head)
    return None if chars is None else "".join(chars)


def word_substitutions(cr: types.ModuleType, word: str) -> list[str]:
    """語の中の置換の中身を、書いた順に並べる。引用の外の $( … )・<( … ) は語の subs に在り(抜いた位置が cuts)、二重引用の中の
    $( … ) と ` … ` は残りの字から探す。探すのは、字のままの $・`(単一引用の中と \\ の後)を伏せた写しで、中身は元の字から取る。
    語の ' と " は字(引用符はトークン化で落ちている)なので、ヒアドキュメントの本文と同じに読む。"""
    rest: str
    shown: str
    rest, shown = cr.expanded_text(word)
    bare: list[tuple[int, str]] = list(zip(getattr(word, "cuts", ()), getattr(word, "subs", ())))
    quoted: list[tuple[int, str]] = []
    for at, inner in _placed_substitutions(shown, heredoc=True):
        head = at + (1 if shown[at] == "`" else 2)
        quoted.append((at, rest[head:head + len(inner)]))
    # 残りの字の同じ位置なら、抜いた置換が先(sorted は同じ鍵の順を保つ)
    return [inner for _, inner in sorted(bare + quoted, key=lambda placed: placed[0])]
