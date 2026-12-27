"""行の中の Markdown（字の中のコード・リンク・太字・斜体・取り消し線）を HTML にする（inline）。受け持つのは、本文の字をページに安全に載せる守り:
字は全部エスケープしてから組み、リンクにするのは http・https・mailto の URL だけで、行き先にコードやリンクの形が在る物もリンクにしない
（属性の中にタグを入れない）。リンクは別のタブで開き、開いた先にこのページを触らせない（noopener）。
段落や表に分ける読み方（mdblocks.py）と、本文のパネルの組み立て（mdview.py）は持たない。mdview.py から分けた（タスク 2a3479）。"""

from __future__ import annotations

import html
import re
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable

URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
SAFE_HREF = re.compile(r"^(?:https?://|mailto:)", re.I)
TICKS = re.compile(r"`+")
HOLD = "\x00"   # 字の中のコードとリンクを、太字などの置き換えから外しておく印（本文の \x00 は先に消す）


def inline(text: str) -> str:
    """行の中の字を HTML にする。コード・リンク・URL を先に取り出して印に置き換え、残りをエスケープしてから太字などを当て、最後に戻す。"""
    held = []

    def hold(s: str) -> str:
        held.append(s)
        return f"{HOLD}{len(held) - 1}{HOLD}"

    text = _spans(text, hold, bare=True)
    while HOLD in text:   # リンクの字の中にも印が在るので、無くなるまで戻す
        text = re.sub(f"{HOLD}(\\d+){HOLD}", lambda m: held[int(m.group(1))], text)
    return text


def _spans(text: str, hold: Callable[[str], str], bare: bool) -> str:
    """inline の中身。印に置き換えた所（hold が返す字）は戻さずに返す。リンクの字（bare=False）では、地の文の URL をリンクにしない
    （リンクの中にリンクを作らない）。"""
    text = _code_spans(text, hold)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|~<>])", lambda m: hold(esc(m.group(1))), text)
    if bare:
        text = re.sub(r"<(https?://[^\s<>\x00]+|mailto:[^\s<>\x00]+)>", lambda m: hold(_link(m.group(1), esc(m.group(1)))), text)
        text = re.sub(r"\[([^\[\]]*)\]\(\s*+([^\s()\x00]*+(?:\([^\s()\x00]*+\)[^\s()\x00]*+)*+)(?:\s++\"[^\"]*+\")?\s*+\)",
                      lambda m: hold(_link(m.group(2), _spans(m.group(1), hold, bare=False))), text)
        text = URL.sub(lambda m: _bare(m.group(0), hold), text)
    text = esc(text)
    # 中身は次の同じ印を越えない形にする（閉じの無い印が多い行でも、行の長さに比例する手間で済む）
    text = re.sub(r"\*\*(?=\S)((?:[^*]|\*(?!\*))+?)(?<=\S)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])__(?=\S)((?:[^_]|_(?!_))+?)(?<=\S)__(?![\w*])", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?!\*)", r"<em>\1</em>", text)
    return re.sub(r"~~(?=\S)((?:[^~]|~(?!~))+?)(?<=\S)~~", r"<del>\1</del>", text)


def _code_spans(text: str, hold: Callable[[str], str]) -> str:
    """` の並びで開き、同じ長さの次の ` の並びで閉じた所をコードにする（組みは tick_pairs）。"""
    parts, pos = [], 0
    for start, inner_start, inner_end, end in tick_pairs(text):
        inner = text[inner_start:inner_end]
        parts += [text[pos:start], hold(f"<code>{esc(inner.strip() or inner)}</code>")]
        pos = end
    return "".join(parts) + text[pos:]


def tick_pairs(text: str) -> list[tuple[int, int, int, int]]:
    """字の中のコードの組み（開きの頭・中身の頭・中身の終わり・閉じの後）を前から順に返す。` の並びは、同じ長さの次の並びで閉じ、
    閉じの無い並びは字のまま。並びを 1 度だけ数えて、閉じの位置を後ろから引く（行の長さに比例する手間）。"""
    runs = [(m.start(), m.end()) for m in TICKS.finditer(text)]
    after: list[int | None] = [None] * len(runs)
    seen: dict[int, int] = {}
    for k in range(len(runs) - 1, -1, -1):   # 各並びについて、同じ長さの次の並び
        size = runs[k][1] - runs[k][0]
        after[k] = seen.get(size)
        seen[size] = k
    pairs: list[tuple[int, int, int, int]] = []
    k = 0
    while k < len(runs):
        j = after[k]
        if j is None:
            k += 1
            continue
        pairs.append((runs[k][0], runs[k][1], runs[j][0], runs[j][1]))
        k = j + 1
    return pairs


def _bare(url: str, hold: Callable[[str], str]) -> str:
    """地の文の URL をリンクにする。終わりの句読点と、対になっていない閉じ括弧はリンクに入れない。"""
    end, opened, closed = len(url), url.count("("), url.count(")")   # 括弧は 1 度だけ数え、削るたびに引く
    while end and (url[end - 1] in ".,;:!?'" or (url[end - 1] == ")" and opened < closed)):
        closed -= url[end - 1] == ")"
        end -= 1
    return hold(_link(url[:end], esc(url[:end]))) + url[end:]


def _link(href: str, label: str) -> str:
    """label は HTML にした後の字。http・https・mailto でない行き先はリンクにせず、字と行き先を並べて出す。"""
    href = href.strip()
    if HOLD in href:   # 印（先に置き換えたコードやリンク）を含む行き先は、戻すと属性の中に HTML が入るのでリンクにしない
        return label
    if not SAFE_HREF.match(href):
        return f'{label}<span class="href">（{esc(href)}）</span>' if href else label
    return f'<a href="{esc(href)}" target="_blank" rel="noopener noreferrer">{label}</a>'


def esc(s: object) -> str:
    return html.escape(str(s), quote=True)
