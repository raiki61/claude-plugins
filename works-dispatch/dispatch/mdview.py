"""--board の本文のパネルで、タスクの本文と結果報告（Markdown のファイル）を描いた形で読むための HTML を作る（docs/board.md の「本文のパネル」）。

標準ライブラリだけで書いた、CommonMark と GitHub Flavored Markdown のうち、本文と結果報告で使う物だけの描き手。
- 描く物: 頭書き（1 行目の +++ の TOML か --- の YAML）・見出し（# の形）・段落・箇条（記号・番号・入れ子・チェックの印）・表（GFM の表）・
  囲み（``` か ~~~）・引用（>）・区切りの線・字の中のコード・リンク（[字](URL) と、地の文の http(s) の URL）・太字・斜体・取り消し線。
- 守り: 字は全部エスケープしてから組む。生の HTML は描かずに字で出す（< はそのまま < と見える）。リンクにするのは http・https・mailto の
  URL だけで、ほかの形（javascript: やローカルのパス）は字のまま出す。行き先の中にコードやリンクの形が在る物もリンクにしない（属性の中に
  タグを入れない）。リンクは別のタブで開き、開いた先にこのページを触らせない（noopener）。深すぎる入れ子・枡の多すぎる表など描けない字は、元の字のまま出す。
描き手は字を返すだけで、ファイルを読まない（読むのは boardsnap.Snapshot.text が、ログの行の file に書かれた受信箱の物だけ）。
"""

import html
import re
import tomllib

__all__ = ["render", "outline"]

FENCE = re.compile(r"^( {0,3})(?:(`{3,})([^`]*)|(~{3,})(.*))$")   # ` の囲みの情報欄に ` は入らない（CommonMark 4.5）
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")   # 閉じの # は _heading で外す（正規表現で外すと空白の多い行で遅い）
RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])( +|\t|$)(.*)$")
TASK = re.compile(r"^\[([ xX])\][ \t]+")
DELIM = re.compile(r"^\|? *:?-+:? *(?:\| *:?-+:? *)*\|?$")   # 両端の空白を外した行に当てる（空白の並びを 2 つの * で取り合わせない）
URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
SAFE_HREF = re.compile(r"^(?:https?://|mailto:)", re.I)
DEPTH = 24     # 箇条と引用の入れ子の深さの上限。より深い所は囲みの形で字のまま出す（「- - - …」の行で再帰が尽きない）
CELLS = 20000  # 表の枡の数の上限。より多い表は字のまま出す（広い頭の行の後に短い行を並べても、出す量が入力の二乗に増えない）
TICKS = re.compile(r"`+")
HOLDER_MAX = 60   # これより長い担当者の字は、担当者の名前でなく文と見て札にしない
HOLD = "\x00"   # 字の中のコードとリンクを、太字などの置き換えから外しておく印（本文の \x00 は先に消す）


def render(text):
    """Markdown の字 → HTML の字（<div class="md"> で包む）。"""
    text = (text or "").replace("\x00", "").lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    try:
        head, lines = _front(text.split("\n"))
        return f'<div class="md">{head}{_blocks(lines)}</div>'
    except Exception:   # 描けない字でも本文のパネルを落とさず、元の字のまま出す
        return f'<div class="md"><pre><code>{_esc(text)}</code></pre></div>'


def outline(text, holder=None):
    """Markdown の字 → 見出しで分けたセクションの並び（本文のパネルで、結論を先に出し、長いセクションを畳み、未解決の質問を担当者ごとの札にするため）。
    返す形: {"title": 頭の見出しの字, "front": 頭書きの HTML, "sections": [セクション]}。セクションは {"title": 見出しの HTML（頭のセクションは ""）,
    "plain": 見出しの字, "level": 見出しの深さ, "html": 中身の HTML, "size": 中身の字の数, "items": 担当者つきの項目の並びか None}。
    分ける深さは、2 つ以上在る見出しのうち一番浅い物（無ければ一番浅い見出し）。中身の HTML は render と同じ描き手で作る（守りも同じ）。
    holder は箇条の 1 行 → (担当者の字の始まりの位置, 担当者の名前) か None を返す読み手。結果報告の書き方を知る呼ぶ側（board）が渡し、
    ここでは日本語の語を比べない（docs/standards/machine-readable-values.md の決まり 3）。渡さなければ items は全部 None。
    描けない字は None を返し、パネルは render の HTML をそのまま出す。"""
    text = (text or "").replace("\x00", "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    try:
        head, lines = _front(text.split("\n"))
        marks = _headings(lines)
        levels = [lv for _, lv, _ in marks]
        split = min((lv for lv in set(levels) if levels.count(lv) >= 2), default=min(levels, default=0))
        cuts = [(k, lv, t) for k, lv, t in marks if lv == split]
        first = cuts[0][0] if cuts else len(lines)
        lead = lines[:first]
        title = ""
        top = next(((k, t) for k, lv, t in marks if k < first and lv < split), None)
        if top:   # セクションより浅い、頭の見出し（# の題）は、セクションにせず題にする
            title = top[1]
            lead = lead[:top[0]] + lead[top[0] + 1:]
        sections = [_section("", 0, lead, holder)] if _trim(lead) else []
        for n, (k, lv, t) in enumerate(cuts):
            end = cuts[n + 1][0] if n + 1 < len(cuts) else len(lines)
            sections.append(_section(t, lv, lines[k + 1:end], holder))
        return {"title": title, "front": head, "sections": sections}
    except Exception:   # 分けられない字は、パネルが render の HTML に戻す
        return None


# ---- 頭書き ----

def _front(lines):
    """1 行目が +++ か --- で、同じ行で閉じていれば、そこまでを頭書きとして畳む。TOML（+++）として読めれば表にし、
    読めない物と YAML（---）は元の字のまま出す。"""
    if not lines or lines[0].strip() not in ("+++", "---"):
        return "", lines
    mark = lines[0].strip()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == mark), None)
    if end is None:
        return "", lines
    raw = "\n".join(lines[1:end])
    data = None
    if mark == "+++":
        try:
            data = tomllib.loads(raw)
        except Exception:   # 読めない TOML（深すぎる入れ子の RecursionError も）は元の字のまま出す
            data = None
    if isinstance(data, dict) and data:
        keys = list(data)
        body = "<table>" + "".join(f"<tr><th>{_esc(k)}</th><td>{_value(v)}</td></tr>" for k, v in data.items()) + "</table>"
    else:
        keys = [m.group(1) for m in re.finditer(r"^([A-Za-z0-9_.\-\[\]]+)\s*[:=]", raw, re.M)]
        body = f"<pre><code>{_esc(raw)}</code></pre>"
    name = "・".join(dict.fromkeys(k.strip("[]") for k in keys))
    summary = f"頭書き（{_esc(name)}）" if name else "頭書き"
    return f'<details class="front"><summary>{summary}</summary>{body}</details>', lines[end + 1:]


def _value(v):
    """頭書きの値を字にする。表は「名前: 値」の並び、表の並び（[[open]] など）は 1 件ずつの箇条にする。"""
    if isinstance(v, dict):
        return "<br>".join(f"<b>{_esc(k)}</b>: {_value(x)}" for k, x in v.items()) or "（空）"
    if isinstance(v, list):
        if not v:
            return "（なし）"
        return "<ul>" + "".join(f"<li>{_value(x)}</li>" for x in v) + "</ul>"
    if isinstance(v, bool):
        return "true" if v else "false"
    return _esc(v)


def _headings(lines):
    """囲みの外の、字下げしない見出しの行（行の番号・深さ・字）。"""
    out, fence = [], None
    for k, line in enumerate(lines):
        if fence:
            if fence.match(line):
                fence = None
            continue
        if m := FENCE.match(line):
            mark = m.group(2) or m.group(4)
            fence = re.compile(rf"^ {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t]*$")
            continue
        if line.startswith("#") and (m := HEADING.match(line)):
            out.append((k, len(m.group(1)), _heading(m.group(2))))
    return out


def _trim(lines):
    """セクションの中身の頭と終わりの空の行と、終わりの区切りの線（セクションの間に引いた ---）を外す。"""
    lines = list(lines)
    while lines and (not lines[-1].strip() or RULE.match(lines[-1])):
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    return lines


def _section(title, level, lines, holder):
    body = _trim(lines)
    return {"title": _inline(title), "plain": title, "level": level, "html": _blocks(body),
            "size": sum(len(x.strip()) for x in body), "items": _holders(body, holder) if holder else None}


def _holders(body, holder):
    """中身が 1 つの箇条だけで、項目の最後の行に holder が担当者を見つけた物が 1 つでも在れば、項目ごとに {html, holder} を返す。"""
    if not body or not (m := ITEM.match(body[0])) or m.group(1):   # 字下げしない箇条で始まるセクションだけ
        return None
    _, items, loose, end = _scan(body, 0)
    if end < len(body) or not items:
        return None
    out = []
    for _, lines in items:
        lines = list(lines)
        name = None
        k = max((j for j, x in enumerate(lines) if x.strip()), default=None)
        nested = k and ITEM.match(lines[k])   # 最後の行が入れ子の箇条なら、その担当者は入れ子の物なので親の札にしない
        if k is not None and not nested and (hit := holder(lines[k])) and len(hit[1]) <= HOLDER_MAX:
            start, name = hit
            lines[k] = lines[k][:start].rstrip()
        out.append({"html": _item(lines, loose, 1), "holder": name})
    return out if any(x["holder"] for x in out) else None


# ---- ブロック ----

def _blocks(lines, depth=0):
    if depth >= DEPTH:
        return f"<pre><code>{_esc(chr(10).join(lines))}</code></pre>"
    out = []
    i = 0
    while i < len(lines):
        i = _block(lines, i, out, depth) if lines[i].strip() else i + 1
    return "".join(out)


def _block(lines, i, out, depth):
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


def _heading_block(m):
    """見出しの行の match から、見出しの 1 ブロックの HTML。"""
    level = len(m.group(1))
    return f'<div class="h h{level}" role="heading" aria-level="{min(level + 3, 6)}">{_inline(_heading(m.group(2)))}</div>'


def _quote(lines, i, out, depth):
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
    out.append(f"<blockquote>{_blocks(body, depth + 1)}</blockquote>")
    return i


def _paragraph(lines, i, out):
    """i 行目から続く段落を out に足し、次の行の番号を返す。"""
    n = len(lines)
    para = [lines[i]]
    i += 1
    while i < n and lines[i].strip() and not _starts_block(lines[i]) and not _starts_table(lines, i):   # 表は段落の途中からも始まる（GFM）
        para.append(lines[i])
        i += 1
    out.append("<p>" + "<br>".join(_inline(p.strip()) for p in para) + "</p>")
    return i


def _starts_table(lines, i):
    """i 行目が表の頭の行か（次の行が、枡の数の同じ区切りの行）。"""
    line = lines[i]
    return i + 1 < len(lines) and "|" in line and bool(DELIM.match(lines[i + 1].strip())) and len(_cells(lines[i + 1])) == len(_cells(line))


def _starts_block(line):
    """段落を切る行か（囲み・見出し・区切り・引用・箇条の頭）。"""
    return bool(FENCE.match(line) or HEADING.match(line) or RULE.match(line) or QUOTE.match(line) or ITEM.match(line))


def _heading(text):
    """見出しの字から、終わりの空白と閉じの #（空白の後に続く # の並び）を外す。"""
    text = (text or "").rstrip(" \t")
    bare = text.rstrip("#")
    if not bare:
        return ""
    return bare.rstrip(" \t") if bare != text and bare[-1] in " \t" else text


def _fence(lines, i, m, out):
    indent, mark = len(m.group(1)), m.group(2) or m.group(4)
    close = re.compile(rf"^ {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t]*$")
    body = []
    i += 1
    while i < len(lines) and not close.match(lines[i]):
        body.append(re.sub(rf"^ {{0,{indent}}}", "", lines[i]))
        i += 1
    out.append(f"<pre><code>{_esc(chr(10).join(body))}</code></pre>")
    return i + 1   # 閉じの行を飛ばす（閉じが無ければ最後まで囲みの中）


def _list(lines, i, out, depth):
    """箇条を 1 つ読む。同じ字下げで同じ種類（記号の箇条は同じ記号、番号の箇条は同じ . か )）の頭が続く間を 1 つの箇条にし、頭より深く下げた行を、その項目の中身として
    読み直す（入れ子の箇条・続きの段落・囲み）。中身の字下げが頭の字の幅に足りなくても、頭より 2 つ以上下げた行は中身に入れる。"""
    ordered, items, loose, i = _scan(lines, i)
    tag = "ol" if ordered else "ul"
    attr = f' start="{items[0][0]}"' if ordered and items[0][0] != 1 else ""
    out.append(f"<{tag}{attr}>" + "".join(f"<li>{_item(body, loose, depth)}</li>" for _, body in items) + f"</{tag}>")
    return i


def _list_kind(m):
    """箇条の頭の行の match から、同じ箇条に続く物かを比べる値（字下げ・記号か番号の後の字・番号の箇条か）。記号（- * +）や、番号の後の
    . と ) が替わると別の箇条（CommonMark と同じ）。"""
    return len(m.group(1)), m.group(2)[-1], m.group(2)[0].isdigit()


def _scan(lines, i):
    """i 行目から始まる箇条を項目に分ける（_list の読み方）。返す物: 番号の箇条か・[(番号, 中身の行)]・項目の間を空けた箇条か・次の行の番号。"""
    kind = _list_kind(ITEM.match(lines[i]))
    base, _, ordered = kind
    items, loose = [], False

    def head(k):   # k 行目が、この箇条の次の項目の頭なら、その match
        m = ITEM.match(lines[k]) if k < len(lines) else None
        return m if m and _list_kind(m) == kind else None

    while m := head(i):
        width = base + len(m.group(2)) + (len(m.group(3)) if m.group(3) and m.group(3) != "\t" else 1)
        body, spaced, blank, i = _item_lines(lines, i + 1, m.group(4), width, min(width, base + 2))
        loose = loose or spaced or bool(blank and head(i))   # 項目の間に空の行を置いた箇条も、空けた形
        items.append((int(m.group(2)[:-1]) if ordered else None, body))
    return ordered, items, loose, i


def _item_lines(lines, i, first, width, deep):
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


def _item(body, loose, depth):
    box = ""
    if body and (t := TASK.match(body[0])):
        box = '<span class="box">☑</span> ' if t.group(1) in "xX" else '<span class="box">☐</span> '
        body = [body[0][t.end():]] + body[1:]
    inner = _blocks(body, depth + 1)
    if not inner.startswith("<p>"):
        return box + inner
    if loose:
        return "<p>" + box + inner[3:]
    end = inner.find("</p>")   # 項目の間を詰めた箇条は、項目の頭の段落を <p> で包まない（字の間が空かない）
    return box + inner[3:end] + inner[end + 4:]


def _unbordered(line):
    """表の 1 行から、前後の空きと両端の区切りの | を除いた字。"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return s


def _cells(line):
    """表の 1 行を枡に分ける。\\| と、字の中のコード（` の並びで開いて同じ長さの並びで閉じた所。閉じの無い ` は字）の | では切らない。"""
    s = _unbordered(line)
    spans = {start: end for start, _, _, end in _tick_pairs(s)}   # コードの開きの位置 → 閉じの後の位置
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


def _table(lines, i, out):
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
        out.append(f"<pre><code>{_esc(chr(10).join(lines[start:i]))}</code></pre>")
        return i

    def cell(tag, k, text):
        a = aligns[k] if k < len(aligns) else ""
        style = f' style="text-align:{a}"' if a else ""
        return f"<{tag}{style}>{_inline(text)}</{tag}>"

    width = len(head)
    body = "".join("<tr>" + "".join(cell("td", k, t) for k, t in enumerate((r + [""] * width)[:width])) + "</tr>" for r in rows)
    out.append('<div class="tbl"><table><thead><tr>' + "".join(cell("th", k, h) for k, h in enumerate(head))
               + f"</tr></thead><tbody>{body}</tbody></table></div>")
    return i


# ---- 行の中 ----

def _inline(text):
    """行の中の字を HTML にする。コード・リンク・URL を先に取り出して印に置き換え、残りをエスケープしてから太字などを当て、最後に戻す。"""
    held = []

    def hold(s):
        held.append(s)
        return f"{HOLD}{len(held) - 1}{HOLD}"

    text = _spans(text, hold, bare=True)
    while HOLD in text:   # リンクの字の中にも印が在るので、無くなるまで戻す
        text = re.sub(f"{HOLD}(\\d+){HOLD}", lambda m: held[int(m.group(1))], text)
    return text


def _spans(text, hold, bare):
    """_inline の中身。印に置き換えた所（hold が返す字）は戻さずに返す。リンクの字（bare=False）では、地の文の URL をリンクにしない
    （リンクの中にリンクを作らない）。"""
    text = _code_spans(text, hold)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|~<>])", lambda m: hold(_esc(m.group(1))), text)
    if bare:
        text = re.sub(r"<(https?://[^\s<>\x00]+|mailto:[^\s<>\x00]+)>", lambda m: hold(_link(m.group(1), _esc(m.group(1)))), text)
        text = re.sub(r"\[([^\[\]]*)\]\(\s*+([^\s()\x00]*+(?:\([^\s()\x00]*+\)[^\s()\x00]*+)*+)(?:\s++\"[^\"]*+\")?\s*+\)",
                      lambda m: hold(_link(m.group(2), _spans(m.group(1), hold, bare=False))), text)
        text = URL.sub(lambda m: _bare(m.group(0), hold), text)
    text = _esc(text)
    # 中身は次の同じ印を越えない形にする（閉じの無い印が多い行でも、行の長さに比例する手間で済む）
    text = re.sub(r"\*\*(?=\S)((?:[^*]|\*(?!\*))+?)(?<=\S)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])__(?=\S)((?:[^_]|_(?!_))+?)(?<=\S)__(?![\w*])", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?!\*)", r"<em>\1</em>", text)
    return re.sub(r"~~(?=\S)((?:[^~]|~(?!~))+?)(?<=\S)~~", r"<del>\1</del>", text)


def _code_spans(text, hold):
    """` の並びで開き、同じ長さの次の ` の並びで閉じた所をコードにする（組みは _tick_pairs）。"""
    parts, pos = [], 0
    for start, inner_start, inner_end, end in _tick_pairs(text):
        inner = text[inner_start:inner_end]
        parts += [text[pos:start], hold(f"<code>{_esc(inner.strip() or inner)}</code>")]
        pos = end
    return "".join(parts) + text[pos:]


def _tick_pairs(text):
    """字の中のコードの組み（開きの頭・中身の頭・中身の終わり・閉じの後）を前から順に返す。` の並びは、同じ長さの次の並びで閉じ、
    閉じの無い並びは字のまま。並びを 1 度だけ数えて、閉じの位置を後ろから引く（行の長さに比例する手間）。"""
    runs = [(m.start(), m.end()) for m in TICKS.finditer(text)]
    after, seen = [None] * len(runs), {}
    for k in range(len(runs) - 1, -1, -1):   # 各並びについて、同じ長さの次の並び
        size = runs[k][1] - runs[k][0]
        after[k] = seen.get(size)
        seen[size] = k
    pairs, k = [], 0
    while k < len(runs):
        j = after[k]
        if j is None:
            k += 1
            continue
        pairs.append((runs[k][0], runs[k][1], runs[j][0], runs[j][1]))
        k = j + 1
    return pairs


def _bare(url, hold):
    """地の文の URL をリンクにする。終わりの句読点と、対になっていない閉じ括弧はリンクに入れない。"""
    end, opened, closed = len(url), url.count("("), url.count(")")   # 括弧は 1 度だけ数え、削るたびに引く
    while end and (url[end - 1] in ".,;:!?'" or (url[end - 1] == ")" and opened < closed)):
        closed -= url[end - 1] == ")"
        end -= 1
    return hold(_link(url[:end], _esc(url[:end]))) + url[end:]


def _link(href, label):
    """label は HTML にした後の字。http・https・mailto でない行き先はリンクにせず、字と行き先を並べて出す。"""
    href = href.strip()
    if HOLD in href:   # 印（先に置き換えたコードやリンク）を含む行き先は、戻すと属性の中に HTML が入るのでリンクにしない
        return label
    if not SAFE_HREF.match(href):
        return f'{label}<span class="href">（{_esc(href)}）</span>' if href else label
    return f'<a href="{_esc(href)}" target="_blank" rel="noopener noreferrer">{label}</a>'


def _esc(s):
    return html.escape(str(s), quote=True)
