r"""シェルの字を 1 字ずつ読む部品(coldread_*・searchgate_*・waitgate_*)が共有する、字の位置の探し。シェルの文法も、ゲートの決まりも
持たない。

位置を返す物は、見つからなければ文字列の長さを返す(閉じない引用と、行の終わりの無い最後の行は、残りの全部を中身と読む)。見つかったかで
分ける呼び手は、答えを文字列の長さと比べる。
"""
from __future__ import annotations

from collections.abc import Iterator

__all__ = ["find_or_end", "past", "past_escaped", "past_plain", "quoted_chars", "unescaped"]


def find_or_end(text: str, what: str, start: int) -> int:
    """start から後の、最初の what の位置。無ければ文字列の長さ。"""
    found = text.find(what, start)
    return len(text) if found < 0 else found


def past(text: str, what: str, start: int) -> int:
    """start から後の、最初の what の次の位置。無ければ文字列の長さ。"""
    return min(find_or_end(text, what, start) + len(what), len(text))


def past_escaped(text: str, i: int) -> int:
    r"""i の字の次の位置。\ なら、それが引用する字も越える。"""
    return i + (2 if text[i] == "\\" else 1)


def unescaped(text: str, char: str, start: int) -> int:
    r"""start から後の、\ で引用していない最初の char の位置。無ければ文字列の長さ。start の字は引用していないと見る。"""
    i, n = start, len(text)
    while i < n and text[i] != char:
        i = past_escaped(text, i)
    return min(i, n)


def quoted_chars(text: str) -> Iterator[tuple[int, str | None]]:
    r"""text の字を左から (位置, 引用) の組で渡す。引用は、外なら None、'…' か "…" の中ならその引用符、\ の後の字なら "\\"。
    引用符と \ の字そのものは渡さない。引用の中の置換は数え直さず、"…" の中の字と読む。"""
    quote: str | None
    i, quote, n = 0, None, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
            if i < n:
                yield i, "\\"
        elif c == quote:
            quote = None
        elif quote is None and c in "'\"":
            quote = c
        else:
            yield i, quote
        i += 1


def past_plain(text: str, i: int, in_dq: bool) -> tuple[int, bool]:
    r"""置換の始まりでない i の字を越える手 → (次に読む位置, その後が二重引用の中か)。in_dq は i の字が二重引用の中か。\ は次の字
    ごと、二重引用の外の '…' は閉じまで越える。"""
    c = text[i]
    if c == "\\":
        return i + 2, in_dq
    if c == "'" and not in_dq:
        return past(text, "'", i + 1), in_dq
    return i + 1, not in_dq if c == '"' else in_dq
