"""JSONC（// と /* */ の注記と、閉じ括弧の前の余分な , を許す JSON）を読み、注記を残したまま key を足す。

VS Code の settings.json のように、人が注記を書くファイルのための部品。注記を落とした JSON の文字（strip_comments）は json.loads で
読める。書き戻すと注記が消えるので、足すときは元の文字に差し込む（add_member）。"""

from __future__ import annotations

import json
from collections.abc import Iterator

__all__ = ["strip_comments", "add_member"]

_STRING, _COMMENT, _SPACE, _MARK = "string", "comment", "space", "mark"
_DEPTH = {"{": 1, "[": 1, "}": -1, "]": -1}  # 括弧 1 つで深さがいくつ変わるか


def strip_comments(text: str) -> tuple[str, bool]:
    """注記と、閉じ括弧の前の余分な , を落とす（文字列の中は触らない）。戻り値は (JSON, 注記が有ったか)。"""
    pieces = [(kind, chunk) for _, kind, chunk in _scan(text)]
    kept = [(kind, chunk) for kind, chunk in pieces if kind != _COMMENT]
    out: list[str] = []
    following = ""  # 後ろから見る。following は、すぐ後ろの空白でない 1 つ
    for kind, chunk in reversed(kept):
        if chunk != "," or following not in ("}", "]"):
            out.append(chunk)
        if kind != _SPACE:
            following = chunk
    return "".join(reversed(out)), len(kept) < len(pieces)


def add_member(text: str, key: str, value: object, inside: str | None = None) -> str | None:
    """注記を残したまま、{…}（inside を渡せば、その key の値の {…}）の末尾に "key": value を足した文字を返す。
    形が読めなければ None。"""
    toks = [(pos, chunk) for pos, kind, chunk in _scan(text) if kind in (_STRING, _MARK)]
    span = _object_span(toks, inside)
    if span is None:
        return None
    start, close = span
    nl = "\r\n" if "\r\n" in text else "\n"  # 元の改行にそろえる
    member = _member_indent(text, toks, start, close) + json.dumps(key, ensure_ascii=False) + ": " \
        + json.dumps(value, ensure_ascii=False)
    last_pos, last = toks[close - 1]
    end = last_pos + len(last)
    head = text[:end] + ("" if last in ("{", ",") else ",")  # 中が空か、もう , で終わっていれば足さない
    pos = toks[close][0]
    line = _line_start(text, pos)
    if not text[line:pos].strip():  # 閉じが行の頭にある: その行の前に 1 行足す
        return head + text[end:line] + member + nl + text[line:]
    return head + text[end:pos] + nl + member + nl + _line_indent(text, toks[start][0]) + text[pos:]


def _scan(text: str) -> Iterator[tuple[int, str, str]]:
    """頭から順に (位置, 種別, 文字)。文字列（引用符ごと）と注記は全体で 1 つ、ほかは 1 文字ずつ。"""
    i = 0
    while i < len(text):
        kind, end = _piece(text, i)
        yield i, kind, text[i:end]
        i = end


def _piece(text: str, i: int) -> tuple[str, int]:
    """text[i] から始まる 1 つの (種別, 終わりの次の位置)。閉じのない文字列と注記は末尾まで。"""
    if text[i] == '"':
        return _STRING, _string_end(text, i)
    if text.startswith("//", i):
        return _COMMENT, _index_or_end(text, "\n", i)
    if text.startswith("/*", i):
        return _COMMENT, _index_or_end(text, "*/", i + 2) + len("*/")
    return (_SPACE if text[i] in " \t\r\n" else _MARK), i + 1


def _index_or_end(text: str, what: str, start: int) -> int:
    found = text.find(what, start)
    return len(text) if found < 0 else found


def _string_end(text: str, i: int) -> int:
    """text[i] の '"' で始まる文字列の、閉じの次の位置（閉じがなければ末尾）。"""
    j = i + 1
    while j < len(text) and text[j] != '"':
        j += 2 if text[j] == "\\" else 1
    return j + 1


def _object_span(toks: list[tuple[int, str]], inside: str | None) -> tuple[int, int] | None:
    """いちばん外の {…}（inside を渡せば、その key の値の {…}）の、開きと閉じの添字。{…} でなければ None。"""
    if not toks or toks[0][1] != "{":
        return None
    start, close = 0, _close_of(toks, 0)
    if inside is not None and close is not None:
        value = _member_value(toks, close, inside)
        if value is None or toks[value][1] != "{":
            return None
        start, close = value, _close_of(toks, value)
    return None if close is None else (start, close)


def _close_of(toks: list[tuple[int, str]], start: int) -> int | None:
    """toks[start] の開きの括弧と対の、閉じの添字（なければ None）。"""
    depth = 0
    for i in range(start, len(toks)):
        depth += _DEPTH.get(toks[i][1], 0)
        if depth == 0:
            return i
    return None


def _member_value(toks: list[tuple[int, str]], close: int, key: str) -> int | None:
    """いちばん外の '{' の直下で key の値が始まる添字（なければ None）。同じ key が 2 つ有れば、json.loads と同じく後の方。"""
    depth, found = 0, None
    for i in range(1, close):
        if depth == 0 and i + 1 < close and toks[i + 1][1] == ":" and _is_string(toks[i][1], key):
            found = i + 2
        depth += _DEPTH.get(toks[i][1], 0)
    return found


def _is_string(token: str, want: str) -> bool:
    """token が、want を書いた JSON の文字列か。"""
    if not token.startswith('"'):
        return False
    try:
        return bool(json.loads(token) == want)
    except ValueError:
        return False  # 閉じのない文字列


def _member_indent(text: str, toks: list[tuple[int, str]], start: int, close: int) -> str:
    """足す key の字下げ。中の最初の key が行の頭にあればそれにそろえ、なければ開きの行より 4 つ深くする。"""
    if close > start + 1:
        first = toks[start + 1][0]
        if not text[_line_start(text, first):first].strip():
            return _line_indent(text, first)
    return _line_indent(text, toks[start][0]) + "    "


def _line_start(text: str, pos: int) -> int:
    return text.rfind("\n", 0, pos) + 1


def _line_indent(text: str, pos: int) -> str:
    """pos のある行の頭の空白。"""
    line = text[_line_start(text, pos):]
    return line[:len(line) - len(line.lstrip(" \t"))]
