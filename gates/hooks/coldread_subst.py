"""coldread-gate.py の部品: $( )・` `・${ } の置換の範囲と、展開される置換・変数が在るかの見分け。"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Literal, NamedTuple

from coldread_lex import _CASE_WORD_RE, push_open
from gate_chars import past_escaped, past_plain, quoted_chars, unescaped


def has_live_variable(text: str) -> bool:
    """引用の外(または二重引用の中)に $名前・${ があるか(変数の展開)。単一引用の中は展開されない。"""
    return live_anywhere(text, lambda i: text[i] == "$" and i + 1 < len(text) and (text[i + 1].isalpha() or text[i + 1] in "_{"))


# 展開される $( と ` の頭(引用・\\ の手前まで)。語は shlex が引用を落とすので、語の中の $( が展開されるかは語の側では分からない
_SUB_HEAD_RE = re.compile(r"""(?:\$\(|`)[^\\"'`()]*""")


def live_substitutions(text: str) -> list[str]:
    """引用の外と二重引用の中の $( と ` の、頭の字の並び。単一引用の中は展開されないので拾わない。
    引用の種別は shlex が落としてしまうので、生の文字列の側で見る(見ないと、本文に ``` を含むだけの文章まで置換渡しと読む)。

    本文の値がこの頭を含めば、その所は展開される置換と見る(coldread_values の BodySink.add)。値の先頭だけを見ていた頃は、
    `--body "See: $(cat x)"` の $(…) を字のまま読ませ、ファイルの中身が出ていた。使うのは語の印(mark_words)が
    重ねられなかったときだけで、そのときは単一引用の中に同じ字が在る本文も止まる(止める側に倒す)。"""
    return [head.group(0) for i in live_places(text) if (text[i] == "`" or text.startswith("$(", i)) and (head := _SUB_HEAD_RE.match(text, i))]


# 中に引用符を持つ置換の中身を替える埋め草。変数の名前に使えない字にする(_ だと `${x:-"…"}` が `${____}` という名前の
# 変数に見え、前の `____=…` の代入の値を本文と読んでいた)
SUB_FILL = "."

SpanKind = Literal["`", "(", "{"]   # 置換の種類: `…`・$( )と <( ) など・${ }


class Span(NamedTuple):
    """置換 1 つの範囲。"""
    start: int       # 頭
    end: int         # 閉じる字の位置
    kind: SpanKind
    in_dq: bool      # 二重引用の中か


def substitution_spans(norm: str, heredoc: bool = False) -> list[Span] | None:
    """bash が 1 つの語の中で走らせる置換の範囲の並び。閉じる所を言い切れなければ None。heredoc が真なら、norm は区切りを引用しない
    ヒアドキュメントの本文で、置換の外の ' と " は引用でなく字(どの置換も、二重引用の中の物と同じに走る)。

    見るのは、二重引用の中の $( )・${ } と、`…` と、引用の外の ${ }・$( )・$(( ))・<( )・>( )。種類は ` か ( か { で、
    引用の外の ( の物(bare_spans)は、tokenize が 1 語に留める(前は shlex が ( を区切りと見て語に割り、閉じの ) の後ろの語を
    別のコマンドと読んで、`gh pr comment $(cat n.txt) --body-file x.md` の本文の旗を落とした)。二重引用の中の $( ) と `…` も
    shlex には 1 語で、中の gh の投稿(`u="$(gh pr create --body '…')"`)が語からは見えないので、analyze が中身を別のコマンドとして読む。
    引用の外の ( の物で閉じる所を言い切れない物(case・`…` を含むなど)は並べず、前と同じく 1 字ずつ読み進めて shlex に割らせる。
    1 つでも言い切れなければ、後ろの引用の外の ( の物も並べない(閉じない $( が並ぶと、閉じを探す読みが長さの 2 乗になる)。
    bash は置換の中で引用符を数え直す。中に " を持つ置換は、shlex が置換の途中で二重引用を閉じて語の切れ目が bash と違う
    (`-t "$(printf %s "'")" -b "' -t '$(cat f)' --body 'hello" #'`)ので、analyze が中身を字のままの埋め草に替えてから語に割る。"""
    spans: list[Span] = []
    i, in_dq, bare = 0, heredoc, True
    while i < len(norm):
        kind = _substitution_kind(norm, i, in_dq)
        if kind is None or (kind == "(" and not in_dq and not bare):
            i, in_dq = (past_escaped(norm, i), True) if heredoc else past_plain(norm, i, in_dq)
            continue
        end = substitution_end(norm, i)
        if end is not None:
            spans.append(Span(i, end, kind, in_dq))
            i = end
        elif kind == "(" and not in_dq:
            bare = False
        else:
            return None
        i += 1
    return spans


def _substitution_kind(norm: str, i: int, in_dq: bool) -> SpanKind | None:
    """i の字から始まる、substitution_spans が見る置換の種類(` か ( か {)。始まらなければ None。"""
    c = norm[i]
    if c == "`":
        return "`"
    if norm.startswith("${", i):
        return "{"
    return "(" if c in ("$" if in_dq else "$<>") and norm.startswith("(", i + 1) else None


def _quoted_step(text: str, i: int, stack: list[str], opens: bool) -> int | None:
    """substitution_end の二重引用の段で i の字を読み、読んだ最後の字の位置を返す。中の ` は数え方が bash とずれうるので None。"""
    c = text[i]
    if c == "\\":
        i += 1
    elif c == '"':
        stack.pop()
    elif c == "`":
        return None
    elif opens:
        i = push_open(text, i, stack)
    return i


def substitution_end(text: str, start: int) -> int | None:
    """start の $( ・ ${ ・ ` を bash が閉じる字の位置。言い切れなければ None。

    段(置換・二重引用)を積んで読む。単一引用は組を飛ばす(${ } の段では、組の中に } が在れば読み方が版で割れるので None)。
    `…` の入れ子・$'…'・case(パターンの ) が閉じに見える)・語の頭の #(注釈は normalize_shell が落としたので、残っていれば
    読み方がずれている)・読めなかったヒアドキュメントの <<(shield_heredocs が読めた物は印に替えたので、残った物は中身が
    置換の中に残り、中身の ) で閉じたと見てしまう。`<<\\EOF`)・${ } の段の中の ( {・引用と波括弧の前の \\・$( ) の段の中の対にならない ) は、
    数え方が bash とずれうるので None。"""
    if text[start] == "`":
        j = unescaped(text, "`", start + 1)
        return j if j < len(text) else None
    stack, i = [")" if text[start + 1] == "(" else "}"], start + 2
    while i < len(text):
        c, top = text[i], stack[-1]
        opens = text.startswith("$(", i) or text.startswith("${", i)
        if top == '"':
            read = _quoted_step(text, i, stack, opens)
        else:
            read = _unquoted_step(text, i, c, top, stack, opens)
        if read is None:
            return None
        i = read
        # 段を下ろして空になるのは、start の段を閉じた所だけ(二重引用の段の下には必ず start の段が在る)
        if not stack:
            return None if _CASE_WORD_RE.search(text, start, i) else i
        i += 1
    return None


def _unquoted_step(text: str, i: int, c: str, top: str, stack: list[str], opens: bool) -> int | None:
    """substitution_end の、二重引用の外の段(top は ) か })で i の字 c を読み、読んだ最後の字の位置を返す。数え方が bash と
    ずれうる形なら None。"""
    if text.startswith("<<<", i):
        return i + 2   # ヒア文字列。3 字を一度に越えないと、残りの << をヒアドキュメントの頭と読む
    if _miscounted(text, i, c, top):
        return None
    if c == "\\":
        return i + 1
    if c == "'":
        j = text.find("'", i + 1)
        return None if j < 0 or (top == "}" and "}" in text[i:j]) else j
    if c == '"':
        stack.append('"')
        return i
    return _nesting_step(text, i, c, top, stack, opens)


# ${ } の中の \ のうち、次の字が引用か波括弧の物(か、終わりの \)。ほかの \(`${b//\//-}`)は、次の字ごと越えれば数え方が変わらない
_BRACE_ESCAPE_RE = re.compile(r"""\\(?:['"`{}]|\Z)""")


def _miscounted(text: str, i: int, c: str, top: str) -> bool:
    """_unquoted_step の、i の字 c から先の数え方が bash とずれうるか(`…`・$'…'・${ } の段の、引用と波括弧の前の \\・語の頭の #・読めなかった <<)。"""
    return (c == "`" or text.startswith("$'", i) or (top == "}" and _BRACE_ESCAPE_RE.match(text, i) is not None)
            or (c == "#" and top == ")" and text[i - 1] in " \t\n;|&()<>")
            or text.startswith("<<", i))


def _nesting_step(text: str, i: int, c: str, top: str, stack: list[str], opens: bool) -> int | None:
    """_unquoted_step の続きで、置換の段の開閉を読む。$( ・ ${ と ( で段を積み、組になる ) ・ } で下ろす。${ } の段の中の ( { と、
    対にならない ) は None。読んだ最後の字の位置を返す。"""
    if opens:
        i = push_open(text, i, stack)
    elif c in "({" and top == "}":
        return None
    elif c == "(":
        stack.append(")")
    elif c in ")}":
        if c == top:
            stack.pop()
        elif c == ")":
            return None
    return i


def live_places(text: str, where: tuple[str | None, ...] = (None, '"')) -> Iterator[int]:
    """シェルが展開しうる字(where に挙げた引用の中。None は引用の外)の位置の列。既定は単一引用の外の全部。引用符と、\\ とその次の
    字は入らない。"""
    return (i for i, quote in quoted_chars(text) if quote in where)


def live_anywhere(text: str, hit: Callable[[int], bool]) -> bool:
    """単一引用の外の、\\ で引用していない字のどれかの位置で hit(位置) が真になるか。"""
    return any(hit(i) for i in live_places(text))


