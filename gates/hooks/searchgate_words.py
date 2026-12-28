"""searchgate の語の読み: 置換の中身を隠した写しで語に割り(read_words)、語の中の置換の中身を取り出す(word_substitutions)。"""
from __future__ import annotations

import re
import types
import typing

from searchgate_text import placed_substitutions


# _held_copy が隠す ASCII の記号と空白 → 替える字(私用の領域の、元の字の番号を足した所)。戻すのは SHOW
_HIDE = {k: 0xF0000 + k for k in range(0x80) if not chr(k).isalnum()}

SHOW = {hidden: k for k, hidden in _HIDE.items()}

_HIDDEN_RE = re.compile("[%s-%s]" % (chr(min(SHOW)), chr(max(SHOW))))


def _held_copy(cr: types.ModuleType, text: str, heredoc: bool = False) -> str:
    """text を語に割るための写し。中に " を持つ二重引用の中の $( )・${ } と、全ての ` … ` の中身の記号と空白を、1 字ずつ私用の字に
    替えて隠す。閉じる所を言い切れない置換が在れば text のまま。隠した字は SHOW で元に戻る。heredoc は
    substitution_spans と同じ(中身を読む ${ } の、引用でなく字の " を持つ所)。

    bash は置換の中で引用を数え直すが、shlex は中の " で外の引用を閉じる。` … ` は中の空白・; でも割れる。隠さずに割ると、
    x=`echo a` find / の後ろの find や、`"$(echo "(" ; true)" find /` の find をコマンドと読まない。前は中身を戻せない埋め草に替え、
    中身は隠さない写しの側で読んでいたので、隠さない写しが語に割れない `echo "$(grep 'a"b' f | rg foo /)"` の rg を通していた。"""
    if _HIDDEN_RE.search(text):
        raise ValueError("私用の領域の字が在り、探す場所を読み切れない")
    chars = list(text)
    for start, end, kind, in_dq in cr.substitution_spans(text, heredoc) or ():
        head = start + (1 if kind == "`" else 2)
        body = text[head:end]
        if kind == "`" or (kind == "(" and in_dq and '"' in body):
            chars[head:end] = body.translate(_HIDE)
        elif kind == "{" and in_dq and '"' in body:
            # ${ } の中の $( ) と ` … ` も走るので、その頭は隠さない(中身は隠す)
            chars[head:end] = re.sub(r'["\\]', lambda m: m.group().translate(_HIDE), _held_copy(cr, body, heredoc=True))
    return "".join(chars)


def read_words(cr: types.ModuleType, text: str, whole: bool) -> tuple[str, list[str] | None]:
    """prepare した字 text を語に割る → (割った写し〔_held_copy〕, 元の字の語の列。割れなければ None)。隠した字は、語では、中の置換を探す
    写し(shown)にだけ残す(word_substitutions)。whole は cr.tokenize の words(引用の外の $( ) を 1 語に留めるか)。"""
    held = _held_copy(cr, text)
    tokens: list[str] | None = cr.tokenize(held, words=whole)
    return held, None if tokens is None else [_as_written(cr, tok) if _HIDDEN_RE.search(tok) else tok for tok in tokens]


def _as_written(cr: types.ModuleType, tok: str) -> str:
    """隠した字を持つ語 tok の、元の字の語。"""
    rest, shown = cr.expanded_text(tok)
    word: typing.Any = cr.Word(tok.translate(SHOW)).with_subs_of(tok)
    word.rest, word.shown = rest.translate(SHOW), shown
    return typing.cast(str, word)


def word_substitutions(cr: types.ModuleType, word: str) -> list[str]:
    """語の中の置換の中身を、書いた順に並べる。引用の外の $( … )・<( … ) は語の subs に在り(抜いた位置が cuts)、二重引用の中の
    $( … ) と ` … ` は残りの字から探す。探すのは、字のままの $・`(単一引用の中と \\ の後)を伏せた写しで、中身は元の字から取る。
    語の ' と " は字(引用符はトークン化で落ちている)なので、ヒアドキュメントの本文と同じに読む。"""
    rest: str
    shown: str
    rest, shown = cr.expanded_text(word)
    bare: list[tuple[int, str]] = list(zip(getattr(word, "cuts", ()), getattr(word, "subs", ())))
    quoted: list[tuple[int, str]] = []
    for at, inner in placed_substitutions(shown, heredoc=True):
        head = at + (1 if shown[at] == "`" else 2)
        quoted.append((at, rest[head:head + len(inner)]))
    # 残りの字の同じ位置なら、抜いた置換が先(sorted は同じ鍵の順を保つ)
    return [inner for _, inner in sorted(bare + quoted, key=lambda placed: placed[0])]
