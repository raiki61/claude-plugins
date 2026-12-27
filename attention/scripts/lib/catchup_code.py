"""/catchup のページで、変更点と図の箱が指すコードを差分から引く部品（説明からその場で開く差分）。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。フィールドの検査
（catchup_fields）が指した先の在るかを見るのにも使う。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, List, Optional

from catchup_diff import DiffFile, DiffHunk, anchor, context_diff, parse_diff  # 同じ lib/ にある

if TYPE_CHECKING:
    from catchup_pagetypes import CodeBlock, Page, PageCode

Json = Mapping[str, object]  # AI が書いた JSON のオブジェクト。値の形は、読む所で確かめる
ReadLines = Callable[[str], Optional[List[str]]]  # 差分の外の file の行を PR の先頭の版から返す（読めなければ None）


@dataclasses.dataclass(frozen=True)
class DiffFiles:
    """差分の file を path ごとに。read は差分の外の file を読む関数（なければ None）。"""
    by_path: dict[str, DiffFile]
    read: ReadLines | None


@dataclasses.dataclass(frozen=True)
class CodeRef:
    """変更点・箱・線が指すコード 1 つ。find は塊を選ぶ文字列（書いていなければ None）。"""
    path: str
    find: str | None


def code_ref(v: object) -> CodeRef | None:
    """JSON の {"path", "find"} を読む。path が空でない文字列でなければ None。"""
    path, find = (v.get("path"), v.get("find")) if isinstance(v, dict) else (None, None)
    if not isinstance(path, str) or not path.strip():
        return None
    return CodeRef(path, find if isinstance(find, str) else None)


def diff_files(data: Page | None, read: ReadLines | None = None) -> DiffFiles:
    """描く入力データの差分のうち、いちばん広い見え方（PR 全体・この commit など）を path ごとに。"""
    views = [v for v in (data.get("views") if data else None) or [] if v.get("text")]
    if not views:
        return DiffFiles({}, read)
    v = next((x for x in views if x.get("id") == "all"), views[-1])
    return DiffFiles({f.path: f for f in parse_diff(v["text"])}, read)


# 差分の外の file は、find の行の前 2 行から、その行の塊（字下げが find の行より深い間）の終わりまでを見せる。
# 短すぎれば 8 行は見せ、長くても 40 行で切る（決まった行数で切ると、型の後ろの import まで出た）
OUTSIDE_BEFORE, OUTSIDE_MIN, OUTSIDE_MAX = 2, 8, 40


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip())


def _outside_text(path: str, lines: Sequence[str], find: str) -> str | None:
    """差分の外の file の抜き出しを、変わっていない行だけの unified diff にする（差分と同じ部品で描ける）。"""
    k = next((i for i, x in enumerate(lines) if find in x), None)
    if k is None:
        return None
    base, end = _indent(lines[k]), k + 1
    while end < len(lines) and end - k < OUTSIDE_MAX and (not lines[end].strip() or _indent(lines[end]) > base or end - k < OUTSIDE_MIN):
        end += 1
    while end > k + 1 and not lines[end - 1].strip():
        end -= 1
    lo = max(0, k - OUTSIDE_BEFORE)
    return context_diff(path, lines[lo:end], lo + 1)


def pick_hunks(f: DiffFile, find: str | None = None) -> list[DiffHunk]:
    """file の変更の塊（hunk）のうち、find の文字列を含むもの。find がなければ全部。"""
    return [h for h in f.hunks if not find or find in h.ctx or any(find in r.body for r in h.rows)]


def hunks_text(f: DiffFile, hunks: Iterable[DiffHunk]) -> str:
    """選んだ塊だけの unified diff（diff2html がそのまま描ける形）。"""
    body: list[str] = []
    for h in hunks:
        oc = sum(1 for r in h.rows if r.mark != "+")
        nc = sum(1 for r in h.rows if r.mark != "-")
        body.append(f"@@ -{h.old_start},{oc} +{h.new_start},{nc} @@ {h.ctx}".rstrip())
        body.extend(r.mark + r.body for r in h.rows)
    return "\n".join(f.head + body) + "\n"


def _resolve(files: DiffFiles, refs: Iterable[CodeRef]) -> list[CodeBlock]:
    out: list[CodeBlock] = []
    for ref in refs:
        f = files.by_path.get(ref.path)
        hs = pick_hunks(f, ref.find) if f else []
        if f and hs:
            out.append({"path": f.path, "anchor": anchor(f.path), "text": hunks_text(f, hs)})
        elif f is None and files.read and ref.find:
            got = files.read(ref.path)
            text = _outside_text(ref.path, got, ref.find) if got is not None else None
            if text:
                out.append({"path": ref.path, "text": text, "outside": True})
    return out


def _dicts(v: object) -> list[Json]:
    """JSON の並びのうち、オブジェクトの要素（並びでなければ空）。"""
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _refs(obj: Json) -> list[CodeRef]:
    """変更点・箱・線の code の指し先。"""
    return [ref for ref in map(code_ref, _dicts(obj.get("code"))) if ref]


def point_code(data: Page | None, fields: Json, read: ReadLines | None = None) -> PageCode:
    """指したコードの差分。{"points": [変更点ごとの並び], "nodes": {"図の番号.箱の id": 並び}, "edges": {"図の番号.線の番号": 並び}}。
    引けないものは空。線は同じ箱の間に何本でも引けるので、"from>to" でなく図（figure の並びの何番目か）と線の何番目かで鍵にする。
    箱の id は図ごとにしか一意でない（変更前と変更後の図で "api" を両方に置くなど）ので、箱も図の番号を付けて鍵にする。"""
    files = diff_files(data, read)
    points, figs = fields.get("points"), fields.get("figure")
    # 図の番号は、ページ側の FIGS と同じ並び
    graphs = [(fi, g) for fi, g in enumerate(_dicts(figs if isinstance(figs, list) else [figs])) if g.get("kind") == "graph"]
    nodes = {f"{fi}.{n.get('id')}": _resolve(files, _refs(n)) for fi, g in graphs for n in _dicts(g.get("nodes")) if n.get("code")}
    edges = {f"{fi}.{ei}": _resolve(files, _refs(e)) for fi, g in graphs
             for ei, e in enumerate(_dicts(g.get("edges"))) if e.get("code")}
    return {"points": [_resolve(files, _refs(it)) for it in _dicts(points.get("items") if isinstance(points, dict) else None)],
            "nodes": {k: v for k, v in nodes.items() if v},
            "edges": {k: v for k, v in edges.items() if v}}
