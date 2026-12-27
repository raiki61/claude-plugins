"""Markdown の行の並びを、ブロック（見出し・段落・箇条・表・囲み・引用・区切りの線）に分けて HTML にする（blocks）。受け持つのは、CommonMark と
GitHub Flavored Markdown のブロックの読み方（どの行からどのブロックが始まり、どこで終わるか）と、描く量の上限（DEPTH・CELLS）。
行の中の字は mdinline.py が描く。頭書きとセクション分け（mdview.py）は知らない。mdview.py から分けた（タスク 2a3479）。"""

from __future__ import annotations

import re

import mdinline

FENCE = re.compile(r"^( {0,3})(?:(`{3,})([^`]*)|(~{3,})(.*))$")   # ` の囲みの情報欄に ` は入らない（CommonMark 4.5）
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")   # 閉じの # は heading で外す（正規表現で外すと空白の多い行で遅い）
RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])( +|\t|$)(.*)$")
TASK = re.compile(r"^\[([ xX])\][ \t]+")
DELIM = re.compile(r"^\|? *:?-+:? *(?:\| *:?-+:? *)*\|?$")   # 両端の空白を外した行に当てる（空白の並びを 2 つの * で取り合わせない）
DEPTH = 24     # 箇条と引用の入れ子の深さの上限。より深い所は囲みの形で字のまま出す（「- - - …」の行で再帰が尽きない）
CELLS = 20000  # 表の枡の数の上限。より多い表は字のまま出す（広い頭の行の後に短い行を並べても、出す量が入力の二乗に増えない）


def blocks(lines: list[str], depth: int = 0) -> str:
    if depth >= DEPTH:
        return f"<pre><code>{mdinline.esc(chr(10).join(lines))}</code></pre>"
    out: list[str] = []
    i = 0
    while i < len(lines):
        i = _block(lines, i, out, depth) if lines[i].strip() else i + 1
    return "".join(out)


def _block(lines: list[str], i: int, out: list[str], depth: int) -> int:
    """i 行目（空でない行）から始まるブロックを 1 つ out に足し、次の行の番号を返す。"""
    line = lines[i]
    if m := FENCE.match(line):
        return _fence(lines, i, m, out)
    if m := HEADING.match(line):
        out.append(_heading_block(m))
        return i + 1
    if RULE.match(line):
        out.append("<hr>")
        return i + 1
    if QUOTE.match(line):
        return _quote(lines, i, out, depth)
    if ITEM.match(line):
        return _list(lines, i, out, depth)
    if _starts_table(lines, i):
        return _table(lines, i, out)
    return _paragraph(lines, i, out)


def _heading_block(m: re.Match[str]) -> str:
    """見出しの行の match から、見出しの 1 ブロックの HTML。"""
    level = len(m.group(1))
    return f'<div class="h h{level}" role="heading" aria-level="{min(level + 3, 6)}">{mdinline.inline(heading(m.group(2)))}</div>'


def _quote(lines: list[str], i: int, out: list[str], depth: int) -> int:
    """i 行目から続く引用を out に足し、次の行の番号を返す。"""
    n = len(lines)
    body = []
    while i < n and lines[i].strip():
        if q := QUOTE.match(lines[i]):
            body.append(q.group(1))
        elif not _starts_block(lines[i]):   # > を付けない続きの行（段落の続き）
            body.append(lines[i])
        else:
            break
        i += 1
    out.append(f"<blockquote>{blocks(body, depth + 1)}</blockquote>")
    return i


def _paragraph(lines: list[str], i: int, out: list[str]) -> int:
    """i 行目から続く段落を out に足し、次の行の番号を返す。"""
    n = len(lines)
    para = [lines[i]]
    i += 1
    while i < n and lines[i].strip() and not _starts_block(lines[i]) and not _starts_table(lines, i):   # 表は段落の途中からも始まる（GFM）
        para.append(lines[i])
        i += 1
    out.append("<p>" + "<br>".join(mdinline.inline(p.strip()) for p in para) + "</p>")
    return i


def _starts_table(lines: list[str], i: int) -> bool:
    """i 行目が表の頭の行か（次の行が、枡の数の同じ区切りの行）。"""
    line = lines[i]
    return i + 1 < len(lines) and "|" in line and bool(DELIM.match(lines[i + 1].strip())) and len(_cells(lines[i + 1])) == len(_cells(line))


def _starts_block(line: str) -> bool:
    """段落を切る行か（囲み・見出し・区切り・引用・箇条の頭）。"""
    return bool(FENCE.match(line) or HEADING.match(line) or RULE.match(line) or QUOTE.match(line) or ITEM.match(line))


def heading(text: str | None) -> str:
    """見出しの字から、終わりの空白と閉じの #（空白の後に続く # の並び）を外す。"""
    text = (text or "").rstrip(" \t")
    bare = text.rstrip("#")
    if not bare:
        return ""
    return bare.rstrip(" \t") if bare != text and bare[-1] in " \t" else text


def _fence(lines: list[str], i: int, m: re.Match[str], out: list[str]) -> int:
    indent, mark = len(m.group(1)), m.group(2) or m.group(4)
    close = re.compile(rf"^ {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t]*$")
    body = []
    i += 1
    while i < len(lines) and not close.match(lines[i]):
        body.append(re.sub(rf"^ {{0,{indent}}}", "", lines[i]))
        i += 1
    out.append(f"<pre><code>{mdinline.esc(chr(10).join(body))}</code></pre>")
    return i + 1   # 閉じの行を飛ばす（閉じが無ければ最後まで囲みの中）


def _list(lines: list[str], i: int, out: list[str], depth: int) -> int:
    """箇条を 1 つ読む。同じ字下げで同じ種類（記号の箇条は同じ記号、番号の箇条は同じ . か )）の頭が続く間を 1 つの箇条にし、頭より深く下げた行を、その項目の中身として
    読み直す（入れ子の箇条・続きの段落・囲み）。中身の字下げが頭の字の幅に足りなくても、頭より 2 つ以上下げた行は中身に入れる。"""
    ordered, items, loose, i = scan(lines, i)
    tag = "ol" if ordered else "ul"
    attr = f' start="{items[0][0]}"' if ordered and items[0][0] != 1 else ""
    out.append(f"<{tag}{attr}>" + "".join(f"<li>{item(body, loose, depth)}</li>" for _, body in items) + f"</{tag}>")
    return i


def _list_kind(m: re.Match[str]) -> tuple[int, str, bool]:
    """箇条の頭の行の match から、同じ箇条に続く物かを比べる値（字下げ・記号か番号の後の字・番号の箇条か）。記号（- * +）や、番号の後の
    . と ) が替わると別の箇条（CommonMark と同じ）。"""
    return len(m.group(1)), m.group(2)[-1], m.group(2)[0].isdigit()


def scan(lines: list[str], i: int) -> tuple[bool, list[tuple[int | None, list[str]]], bool, int]:
    """i 行目から始まる箇条を項目に分ける（_list の読み方）。返す物: 番号の箇条か・[(番号, 中身の行)]・項目の間を空けた箇条か・次の行の番号。"""
    first = ITEM.match(lines[i])
    assert first is not None   # 呼ぶ側（_block・mdview._holders）が、i 行目が箇条の頭だと確かめている
    kind = _list_kind(first)
    base, _, ordered = kind
    items: list[tuple[int | None, list[str]]] = []
    loose = False

    def head(k: int) -> re.Match[str] | None:   # k 行目が、この箇条の次の項目の頭なら、その match
        m = ITEM.match(lines[k]) if k < len(lines) else None
        return m if m and _list_kind(m) == kind else None

    while m := head(i):
        width = base + len(m.group(2)) + (len(m.group(3)) if m.group(3) and m.group(3) != "\t" else 1)
        body, spaced, blank, i = _item_lines(lines, i + 1, m.group(4), width, min(width, base + 2))
        loose = loose or spaced or bool(blank and head(i))   # 項目の間に空の行を置いた箇条も、空けた形
        items.append((int(m.group(2)[:-1]) if ordered else None, body))
    return ordered, items, loose, i


def _item_lines(lines: list[str], i: int, first: str, width: int, deep: int) -> tuple[list[str], bool, bool, int]:
    """箇条の 1 項目の中身の行を集める。first は頭の行の字、i はその次の行、width は中身の字下げ、deep は中身と見る一番浅い字下げ。
    返す物: 中身の行・中身の間を空けた項目か・空の行で終わったか・次の行の番号。"""
    body = [first]
    filled = bool(first.strip())   # 項目に字の在る行がもう在るか（空の行の後の行で、箇条を空けた形と見るため）
    spaced = blank = False
    while i < len(lines):
        line = lines[i]
        indent = len(line) - len(line.lstrip(" "))
        if not line.strip():
            blank = True
            body.append("")
            i += 1
            continue
        if indent >= deep:
            spaced = spaced or (blank and filled and not ITEM.match(line[deep:]))
            body.append(line[min(indent, width):] if indent >= width else line[deep:])
            blank = False
        elif not blank and not _starts_block(line):   # 字下げしない続きの行（段落の続き）
            body.append(line.strip())
        else:
            break
        filled = True
        i += 1
    while body and not body[-1].strip():
        body.pop()
    return body, spaced, blank, i


def item(body: list[str], loose: bool, depth: int) -> str:
    box = ""
    if body and (t := TASK.match(body[0])):
        box = '<span class="box">☑</span> ' if t.group(1) in "xX" else '<span class="box">☐</span> '
        body = [body[0][t.end():]] + body[1:]
    inner = blocks(body, depth + 1)
    if not inner.startswith("<p>"):
        return box + inner
    if loose:
        return "<p>" + box + inner[3:]
    end = inner.find("</p>")   # 項目の間を詰めた箇条は、項目の頭の段落を <p> で包まない（字の間が空かない）
    return box + inner[3:end] + inner[end + 4:]


def _unbordered(line: str) -> str:
    """表の 1 行から、前後の空きと両端の区切りの | を除いた字。"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return s


def _cells(line: str) -> list[str]:
    """表の 1 行を枡に分ける。\\| と、字の中のコード（` の並びで開いて同じ長さの並びで閉じた所。閉じの無い ` は字）の | では切らない。"""
    s = _unbordered(line)
    spans = {start: end for start, _, _, end in mdinline.tick_pairs(s)}   # コードの開きの位置 → 閉じの後の位置
    cells, cur = [], []
    k = 0
    while k < len(s):
        c = s[k]
        if c == "\\" and k + 1 < len(s) and s[k + 1] == "|":
            cur.append("|")
            k += 2
            continue
        if k in spans:   # 字の中のコード（_code_spans と同じ組み）の中の | では切らない
            cur.append(s[k:spans[k]].replace("\\|", "|"))
            k = spans[k]
            continue
        if c == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        k += 1
    cells.append("".join(cur).strip())
    return cells


def _table(lines: list[str], i: int, out: list[str]) -> int:
    head = _cells(lines[i])
    aligns = []
    for c in _cells(lines[i + 1]):
        c = c.strip()
        aligns.append("center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":") else "left" if c.startswith(":") else "")
    start = i
    i += 2
    rows = []
    while i < len(lines) and lines[i].strip() and "|" in lines[i] and not _starts_block(lines[i]):
        rows.append(_cells(lines[i]))
        i += 1
    if len(head) * (len(rows) + 1) > CELLS:
        out.append(f"<pre><code>{mdinline.esc(chr(10).join(lines[start:i]))}</code></pre>")
        return i

    def cell(tag: str, k: int, text: str) -> str:
        a = aligns[k] if k < len(aligns) else ""
        style = f' style="text-align:{a}"' if a else ""
        return f"<{tag}{style}>{mdinline.inline(text)}</{tag}>"

    width = len(head)
    body = "".join("<tr>" + "".join(cell("td", k, t) for k, t in enumerate((r + [""] * width)[:width])) + "</tr>" for r in rows)
    out.append('<div class="tbl"><table><thead><tr>' + "".join(cell("th", k, h) for k, h in enumerate(head))
               + f"</tr></thead><tbody>{body}</tbody></table></div>")
    return i
