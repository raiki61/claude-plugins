"""変更ファイルの木。git の一覧（status --porcelain・--name-status・--numstat の出力）を木の行の材料に読み、木を描く。

git は呼ばない（呼ぶのは changemap）。

〈木〉IDE の変更ファイル一覧と同じ形にする。path と ±行数だけで説明語を書かない。周辺の既存も
薄く並べる（同じ階層で名前の近いものを数件と「… ほか N」）——変更ファイルだけの木では
「全体のどこか」が読めない（実測）。新規は行頭 `+`（diff の枠に入れると緑になる）、既存への
変更は `~`、削除は `-`。"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Dict, Literal, NamedTuple, Optional, Tuple

import filelang  # 同じ lib/ にある。呼び手が lib/ を sys.path に足してから読む
from kit import eawidth


SIBLINGS_SHOWN = 4   # 木で 1 階層に薄く並べる周辺の名前の数
TREE_NOTE_COL = 42   # 木の ±行数を置く桁

Numstat = Dict[str, Tuple[Optional[int], Optional[int]]]  # path → (追加, 削除)。バイナリは (None, None)


Mark = Literal["+", "~", "-"]  # 木の行頭の印: 新規・変更・削除（diff の枠に入れると色が付く）


@dataclasses.dataclass(frozen=True)
class Entry:
    """木に出す変更ファイル 1 つ。"""

    path: str
    mark: Mark
    note: str = ""  # "+526" や "+5/-1"


class Record(NamedTuple):
    """git status --porcelain の 1 件。"""

    xy: str
    path: str
    old: str | None  # 改名・複写の元の path


def _tokens(name: str) -> set[str]:
    name = name.rstrip("/")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    # check / checks を同じ語に
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in re.split(r"[-_.]+", stem.lower()) if len(t) >= 3}


def rank_siblings(names: Sequence[str] | None, changed: Collection[str], shown: int = SIBLINGS_SHOWN) -> list[str]:
    """周辺から薄く見せる名前を選ぶ。変更ファイルと語（-_. 区切り）と拡張子を共有するものを
    先に。判断ではなく近さの目安で、読む人が「同じ階層の何の隣か」を掴むためのもの。"""
    if not names:
        return []
    ctoks: set[str] = set().union(*map(_tokens, changed))
    cexts = {e for e in map(filelang.ext_of, changed) if e}
    def score(n: str) -> tuple[int, int, bool, str]:
        ext = filelang.ext_of(n)
        # 語の共有 → 拡張子の一致 → dotfile でない → 名前順。dotfile は設定で、隣として掴む相手ではない
        return (-len(_tokens(n) & ctoks), -(ext in cexts and ext != ""), n.startswith("."), n)
    pool = [n for n in names if n.rstrip("/") not in changed]
    return sorted(pool, key=score)[:shown]


def parent_dir(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


def render_tree(entries: Sequence[Entry], siblings: Mapping[str, list[str] | None] | None = None,
                root_label: str = ".") -> list[str]:
    """変更ファイルの木。entries は Entry の列。siblings は 階層 → 追跡ファイル名（None なら周辺は出さない）。
    行頭 1 桁が mark。diff の枠に入れると + が緑、- が赤になる。"""
    by_dir: dict[str, list[tuple[str, Entry]]] = {}
    for e in entries:
        d, base = (e.path.rsplit("/", 1) if "/" in e.path else (".", e.path))
        by_dir.setdefault(d, []).append((base, e))
    tree = _Tree(by_dir, siblings or {}, root_label)
    tree.walk(".", 0)
    return tree.out


class _Tree:
    """render_tree の 1 回分。階層ごとの変更ファイル（by_dir）と、木に出る階層（dirs）から行を積む。"""

    def __init__(self, by_dir: dict[str, list[tuple[str, Entry]]], siblings: Mapping[str, list[str] | None],
                 root_label: str) -> None:
        self.by_dir, self.siblings, self.root_label = by_dir, siblings, root_label
        # 木に出る階層: 変更のある階層と、その親
        self.dirs = set()
        for d in by_dir:
            parts = [] if d == "." else d.split("/")
            for i in range(len(parts) + 1):
                self.dirs.add("/".join(parts[:i]) or ".")
        self.out: list[str] = []

    def label(self, d: str, depth: int, marker: str = " ") -> list[str]:
        names = self.siblings.get(d)
        shown_children = {b for b, _ in self.by_dir.get(d, [])}
        shown_children |= {c.split("/")[-1] for c in self.dirs if c != "." and parent_dir(c) == d}
        picked = rank_siblings(names, shown_children) if names else []
        bare = {n.rstrip("/") for n in names} if names else set()
        rest = len(names) - len(shown_children & bare) - len(picked) if names else 0
        text = (self.root_label + "/") if d == "." else (d.rsplit("/", 1)[-1] + "/")
        line = marker + "  " * depth + text
        if rest > 0:
            line += f"  … ほか {rest}"
        self.out.append(line)
        return picked

    def walk(self, d: str, depth: int) -> None:
        picked = self.label(d, depth)
        if picked:
            row = " " + "  " * (depth + 1)
            joined = row + "  ".join(picked)
            if eawidth.width(joined) <= 60:
                self.out.append(joined)
            else:
                for n in picked:
                    self.out.append(row + n)
        for base, e in sorted(self.by_dir.get(d, []), key=lambda x: x[0]):
            self.file_line(base, e, depth)
        children = sorted(c for c in self.dirs if c != "." and c != d and parent_dir(c) == d)
        for c in children:
            self.walk(c, depth + 1)

    def file_line(self, base: str, e: Entry, depth: int) -> None:
        line = e.mark + "  " * (depth + 1) + base
        note = e.note
        if note:
            pad = max(2, TREE_NOTE_COL - eawidth.width(line))
            if eawidth.width(line) + pad + eawidth.width(note) <= 60:
                line += " " * pad + note
            else:
                # 長い名前は注記を次の行に落とす。折り返すと行頭の印が消える
                self.out.append(line)
                line = " " + "  " * (depth + 1) + "  " + note
        self.out.append(line)


def porcelain_records(porcelain: str | None) -> list[Record]:
    """git status --porcelain -z の出力を Record（XY, path, 改名・複写の元の path か None）の列にする。
    -z では 1 件が "XY path" の NUL 区切りで、改名・複写（X か Y が R / C）だけ次のフィールドが元の path。"""
    out: list[Record] = []
    fields = (porcelain or "").split("\0")
    i = 0
    while i < len(fields):
        field = fields[i]
        i += 1
        # 位置で切らない。出力全体を strip されると 1 件目の先頭空白が消えて桁がずれる
        # （" M docs/a.md" → "M docs/a.md"。3 桁目から切ると "ocs/a.md" になる。実測）
        parts = field.split(maxsplit=1)
        if len(parts) < 2:
            continue
        xy, path = parts
        old = None
        if "R" in xy or "C" in xy:
            old = fields[i] if i < len(fields) else None
            i += 1
        out.append(Record(xy, path, old))
    return out


def status_mark(codes: str) -> Mark:
    """状態の文字（git status --porcelain の XY か、--name-status の 1 字目）を木の印に。
    ローカルの木（entries_from_records）と commit の木（commit_tree）が共用する——片方だけ直すと、同じ変更が
    ローカルと commit で別の印に読める。複写（C）は来ない（localgit.run が改名だけを探す既定に固定する）。"""
    if "?" in codes or "A" in codes:
        return "+"
    if "D" in codes:
        return "-"
    return "~"


def entries_from_records(records: Iterable[Record], numstat: Numstat | None = None) -> list[Entry]:
    """porcelain_records の列を木の Entry にする。numstat は path → (追加, 削除)。"""
    numstat = numstat or {}
    entries = []
    for xy, path, old in records:
        whole_dir = path.endswith("/")  # "?? newdir/"（-uall なし）。階層ごと新規
        path = path.rstrip("/")
        if not path:
            continue
        mark = status_mark(xy)
        note = change_note(mark, *numstat.get(path, (None, None)), whole_dir=whole_dir, old=old)
        entries.append(Entry(path, mark, note))
    return entries


def change_note(mark: Mark, a: int | None, d: int | None, whole_dir: bool = False, old: str | None = None) -> str:
    """木の行の右に出す ±行数（と改名の旧名）。ローカルの未コミットと commit の両方が使う。"""
    if mark == "+" and a is None:
        note = "新規（階層ごと。中は git status -uall で）" if whole_dir else "新規"
    elif a is None:
        note = ""
    elif mark == "-":
        note = f"-{d}"
    else:
        note = f"+{a}" if not d else f"+{a}/-{d}"
    return (note + "  " if note else "") + "旧: " + old if old else note


def parse_numstat(text: str | None) -> Numstat:
    """git diff --numstat -z の出力を path → (追加, 削除) にする。バイナリは (None, None)。
    -z では 1 件が "追加 TAB 削除 TAB path" の NUL 区切りで、改名・複写だけ path が空になり、
    続く 2 つのフィールドが元の path と新しい path。"""
    out: Numstat = {}
    fields = (text or "").split("\0")
    i = 0
    while i < len(fields):
        parts = fields[i].split("\t", 2)  # path にタブが入っても割らない
        i += 1
        if len(parts) != 3:
            continue
        a, d, path = parts
        if not path:
            path = fields[i + 1] if i + 1 < len(fields) else ""
            i += 2
        if not path:
            continue
        try:
            out[path] = (int(a), int(d))
        except ValueError:
            out[path] = (None, None)  # バイナリは "-"
    return out
