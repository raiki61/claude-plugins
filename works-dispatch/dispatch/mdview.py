"""--board の本文のパネルで、タスクの本文と結果報告（Markdown のファイル）を描いた形で読むための HTML を作る（docs/board.md の「本文のパネル」）。

標準ライブラリだけで書いた、CommonMark と GitHub Flavored Markdown のうち、本文と結果報告で使う物だけの描き手。
- 描く物: 頭書き（1 行目の +++ の TOML か --- の YAML）・見出し（# の形）・段落・箇条（記号・番号・入れ子・チェックの印）・表（GFM の表）・
  囲み（``` か ~~~）・引用（>）・区切りの線・字の中のコード・リンク（[字](URL) と、地の文の http(s) の URL）・太字・斜体・取り消し線。
- 守り: 字は全部エスケープしてから組む。生の HTML は描かずに字で出す（< はそのまま < と見える）。リンクにするのは http・https・mailto の
  URL だけで、ほかの形（javascript: やローカルのパス）は字のまま出す。行き先の中にコードやリンクの形が在る物もリンクにしない（属性の中に
  タグを入れない）。リンクは別のタブで開き、開いた先にこのページを触らせない（noopener）。深すぎる入れ子・枡の多すぎる表など描けない字は、元の字のまま出す。
描き手は字を返すだけで、ファイルを読まない（読むのは boardsnap.Snapshot.text が、ログの行の file に書かれた受信箱の物だけ）。
"""

from __future__ import annotations

import re
import tomllib
import typing

import mdblocks
import mdinline

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from mdtypes import HolderItem, Outline, Section
    HolderReader = Callable[[str], tuple[int, str] | None]   # 箇条の 1 行 → 担当者の字の位置と名前

__all__ = ["render", "outline"]

HOLDER_MAX = 60   # これより長い担当者の字は、担当者の名前でなく文と見て札にしない


def render(text: str | None) -> str:
    """Markdown の字 → HTML の字（<div class="md"> で包む）。"""
    text = (text or "").replace("\x00", "").lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    try:
        head, lines = _front(text.split("\n"))
        return f'<div class="md">{head}{mdblocks.blocks(lines)}</div>'
    except Exception:   # 描けない字でも本文のパネルを落とさず、元の字のまま出す
        return f'<div class="md"><pre><code>{mdinline.esc(text)}</code></pre></div>'


def outline(text: str | None, holder: HolderReader | None = None) -> Outline | None:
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


def _front(lines: list[str]) -> tuple[str, list[str]]:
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
        body = "<table>" + "".join(f"<tr><th>{mdinline.esc(k)}</th><td>{_value(v)}</td></tr>" for k, v in data.items()) + "</table>"
    else:
        keys = [m.group(1) for m in re.finditer(r"^([A-Za-z0-9_.\-\[\]]+)\s*[:=]", raw, re.M)]
        body = f"<pre><code>{mdinline.esc(raw)}</code></pre>"
    name = "・".join(dict.fromkeys(k.strip("[]") for k in keys))
    summary = f"頭書き（{mdinline.esc(name)}）" if name else "頭書き"
    return f'<details class="front"><summary>{summary}</summary>{body}</details>', lines[end + 1:]


def _value(v: object) -> str:
    """頭書きの値を字にする。表は「名前: 値」の並び、表の並び（[[open]] など）は 1 件ずつの箇条にする。"""
    if isinstance(v, dict):
        return "<br>".join(f"<b>{mdinline.esc(k)}</b>: {_value(x)}" for k, x in v.items()) or "（空）"
    if isinstance(v, list):
        if not v:
            return "（なし）"
        return "<ul>" + "".join(f"<li>{_value(x)}</li>" for x in v) + "</ul>"
    if isinstance(v, bool):
        return "true" if v else "false"
    return mdinline.esc(v)


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """囲みの外の、字下げしない見出しの行（行の番号・深さ・字）。"""
    out, fence = [], None
    for k, line in enumerate(lines):
        if fence:
            if fence.match(line):
                fence = None
            continue
        if m := mdblocks.FENCE.match(line):
            mark = m.group(2) or m.group(4)
            fence = re.compile(rf"^ {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t]*$")
            continue
        if line.startswith("#") and (m := mdblocks.HEADING.match(line)):
            out.append((k, len(m.group(1)), mdblocks.heading(m.group(2))))
    return out


def _trim(lines: list[str]) -> list[str]:
    """セクションの中身の頭と終わりの空の行と、終わりの区切りの線（セクションの間に引いた ---）を外す。"""
    lines = list(lines)
    while lines and (not lines[-1].strip() or mdblocks.RULE.match(lines[-1])):
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    return lines


def _section(title: str, level: int, lines: list[str], holder: HolderReader | None) -> Section:
    body = _trim(lines)
    return {"title": mdinline.inline(title), "plain": title, "level": level, "html": mdblocks.blocks(body),
            "size": sum(len(x.strip()) for x in body), "items": _holders(body, holder) if holder else None}


def _holders(body: list[str], holder: HolderReader) -> list[HolderItem] | None:
    """中身が 1 つの箇条だけで、項目の最後の行に holder が担当者を見つけた物が 1 つでも在れば、項目ごとに {html, holder} を返す。"""
    if not body or not (head := mdblocks.ITEM.match(body[0])) or head.group(1):   # 字下げしない箇条で始まるセクションだけ
        return None
    _, items, loose, end = mdblocks.scan(body, 0)
    if end < len(body) or not items:
        return None
    out: list[HolderItem] = []
    for _, lines in items:
        lines = list(lines)
        name = None
        k = max((j for j, x in enumerate(lines) if x.strip()), default=None)
        nested = k and mdblocks.ITEM.match(lines[k])   # 最後の行が入れ子の箇条なら、その担当者は入れ子の物なので親の札にしない
        if k is not None and not nested and (hit := holder(lines[k])) and len(hit[1]) <= HOLDER_MAX:
            start, name = hit
            lines[k] = lines[k][:start].rstrip()
        out.append({"html": mdblocks.item(lines, loose, 1), "holder": name})
    return out if any(x["holder"] for x in out) else None
