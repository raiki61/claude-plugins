"""/catchup のページの差分の部品。差分の文字列から file ごとの増減と、指摘の行を含む hunk の抜粋を作る。

2026-10-15 に承認された試作（render.py）を写した。試作は catchup.py の文字の入力データを読み直していたが、
ここは catchup.py が組んだ構造をそのまま受け取る。catchup_html.py から分けた（分け方は
attention/docs/code-layout.md）。呼び手は catchup_html の同じ名前で読む。
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Collection, Iterable, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple, cast

from kit import gitdiff

if TYPE_CHECKING:
    from catchup_pagetypes import FileRow, View, ViewId  # 同じ lib/ にある

RowMark = Literal["+", "-", " "]


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


class DiffRow(NamedTuple):
    """hunk の 1 行。行番号は、その側に無い行なら None。"""
    mark: RowMark
    old: int | None
    new: int | None
    body: str


@dataclasses.dataclass(frozen=True)
class DiffHunk:
    """変更の塊（hunk）1 つ。ctx は `@@` の行の後ろの文字。"""
    old_start: int
    new_start: int
    ctx: str
    rows: list[DiffRow]


@dataclasses.dataclass(frozen=True)
class DiffFile:
    """差分の file 1 つ。head は最初の hunk の前の行。"""
    path: str
    old: str
    add: int
    dels: int
    hunks: list[DiffHunk]
    head: list[str]


def file_lines(text: str | None) -> list[str]:
    """git・GitHub と同じ数え方の行。改行でだけ分ける——splitlines は ^L（改ページ）・U+2028 などでも分け、1 行が 2 行に
    なって後ろの行番号がずれる。"""
    lines = re.split(r"\r?\n", text or "")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _head_paths(head: Sequence[str]) -> tuple[str, str]:
    """最初の hunk の前の行（`diff --git`・index・---・+++ など）から (前の path, 今の path) を拾う。"""
    # path の読み方（引用形・a/ b/ の外し方・' b/' を含む path）は gitdiff と 1 つにしてある
    old, path = gitdiff.head_paths(head[0]) or ("", head[0][len("diff --git "):])
    for raw in head[1:]:
        side = gitdiff.side_path(raw) if raw.startswith(("+++ ", "--- ")) else None
        if raw.startswith("+++ ") and side:
            path = side
        elif raw.startswith("--- ") and side and not old:
            old = side
    return old, path


def _new_hunk(raw: str) -> DiffHunk | None:
    """`@@` の行から、行の入っていない hunk を作る。読めない行は None。"""
    m = HUNK.match(raw)
    if not m:
        return None
    return DiffHunk(old_start=int(m.group(1)), new_start=int(m.group(3)), ctx=m.group(5).strip(), rows=[])


def _body_row(raw: str, o: int, n: int) -> tuple[DiffRow, int, int]:
    """hunk の本文 1 行と、次の前の行番号・今の行番号を返す。"""
    mark, body = raw[:1] or " ", raw[1:]
    if mark == "+":
        return DiffRow("+", None, n, body), o, n + 1
    if mark == "-":
        return DiffRow("-", o, None, body), o + 1, n
    return DiffRow(" ", o, n, body), o + 1, n + 1


def parse_diff(text: str | None) -> list[DiffFile]:
    """unified diff を file ごと・hunk ごとに分ける。"""
    blocks: list[list[str]] = []
    for raw in file_lines(text):
        if raw.startswith("diff --git "):
            blocks.append([raw])
        elif blocks:
            blocks[-1].append(raw)
    return [_parse_file(b) for b in blocks]


def _parse_file(lines: Sequence[str]) -> DiffFile:
    """`diff --git` の行から始まる 1 file 分。"""
    head, o, n = [lines[0]], 0, 0
    hunks: list[DiffHunk] = []
    for raw in lines[1:]:
        if raw.startswith("@@"):
            h = _new_hunk(raw)
            if h:
                hunks.append(h)
                o, n = h.old_start, h.new_start
        elif not hunks:
            head.append(raw)
        elif not raw.startswith(("\\", "diff ", "index ")):
            row, o, n = _body_row(raw, o, n)
            hunks[-1].rows.append(row)
    old, path = _head_paths(head)
    marks = [r.mark for h in hunks for r in h.rows]
    return DiffFile(path=path, old=old, add=marks.count("+"), dels=marks.count("-"), hunks=hunks, head=head)


def anchor(path: str) -> str:
    """GitHub の Files changed の file の飛び先は `#diff-<path の sha256>`。"""
    return "diff-" + hashlib.sha256(path.encode("utf-8")).hexdigest()


def summary(files: Iterable[DiffFile], since_paths: Collection[str] = ()) -> list[FileRow]:
    return [{"path": f.path, "add": f.add, "del": f.dels, "anchor": anchor(f.path),
             "since": f.path in since_paths} for f in files]


def excerpt(f: DiffFile, line: int, before: int = 5, after: int = 4, old: bool = False) -> str | None:
    """指摘の行を含む hunk から、その行の前後を抜いた小さな unified diff を作る（なければ None）。
    GitHub のレビューのスレッドが出す断片と同じ形。old は削除された側（diffSide が LEFT）への指摘で、line は
    base の版の行番号。"""
    for h in f.hunks:
        idx = next((i for i, r in enumerate(h.rows) if (r.old if old else r.new) == line), None)
        if idx is None:
            continue
        rows = h.rows[max(0, idx - before):idx + after + 1]
        o0 = next((r.old for r in rows if r.old is not None), h.old_start)
        n0 = next((r.new for r in rows if r.new is not None), h.new_start)
        oc = sum(1 for r in rows if r.mark != "+")
        nc = sum(1 for r in rows if r.mark != "-")
        body = "\n".join(r.mark + r.body for r in rows)
        return "\n".join(f.head + [f"@@ -{o0},{oc} +{n0},{nc} @@ {h.ctx}", body]) + "\n"
    return None


def context_excerpt(path: str, lines: Sequence[str] | None, line: int | None, before: int = 5, after: int = 4) -> str | None:
    """差分にない行への指摘は、head の行を変わっていない行だけの断片にして見せる（行番号は head のもの）。"""
    if not lines or not line or line > len(lines):
        return None
    lo, hi = max(1, line - before), min(len(lines), line + after)
    return context_diff(path, lines[lo - 1:hi], lo)


def context_diff(path: str, rows: Sequence[str], first: int) -> str:
    """変わっていない行だけの unified diff（first は rows の先頭の行番号）。差分と同じ部品で描ける。"""
    n = len(rows)
    head = [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", f"@@ -{first},{n} +{first},{n} @@"]
    return "\n".join(head + [" " + x for x in rows]) + "\n"


def filter_diff(text: str | None, paths: Iterable[str]) -> str:
    """diff の文字列から、paths の file の塊だけを残す。"""
    want = set(paths)
    keep = []
    for block in re.split(r"(?m)^(?=diff --git )", text or ""):
        if not block.startswith("diff --git "):
            continue
        got = parse_diff(block)
        if got and (got[0].path in want or got[0].old in want):
            keep.append(block)
    return "".join(keep)


def view(view_id: ViewId, name: str, text: str, url: str = "", note: str = "", since_paths: Collection[str] = ()) -> View:
    """変更のセクションの 1 つの見え方（前回から・PR 全体・未コミットなど）。"""
    return {"id": view_id, "name": name, "text": text, "url": url, "note": note,
            "files": summary(parse_diff(text), since_paths)}

