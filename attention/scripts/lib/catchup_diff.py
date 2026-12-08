"""/catchup のページの差分の部品。差分の文字列から file ごとの増減と、指摘の行を含む hunk の抜粋を作る。

2026-10-15 に承認された試作（render.py）を写した。試作は catchup.py の文字の入力データを読み直していたが、
ここは catchup.py が組んだ構造をそのまま受け取る。catchup_html.py から分けた（分け方は
attention/docs/code-layout.md）。呼び手は catchup_html の同じ名前で読む。
"""

import hashlib
import re

import gitdiff  # 同じ lib/ にある。呼び手が lib/ を sys.path に足してから読む


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


def file_lines(text):
    """git・GitHub と同じ数え方の行。改行でだけ分ける——splitlines は ^L（改ページ）・U+2028 などでも分け、1 行が 2 行に
    なって後ろの行番号がずれる。"""
    lines = re.split(r"\r?\n", text or "")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _new_file(raw):
    """`diff --git` の行から file の入れ物を作る。"""
    # path の読み方（引用形・a/ b/ の外し方・' b/' を含む path）は gitdiff と 1 つにしてある
    old, new = gitdiff.head_paths(raw) or ("", raw[len("diff --git "):])
    return {"path": new, "old": old, "add": 0, "del": 0, "hunks": [], "head": [raw]}


def _head_line(f, raw):
    """最初の hunk の前の行（index・---・+++ など）を head に足し、path と old を拾う。"""
    f["head"].append(raw)
    side = gitdiff.side_path(raw) if raw.startswith(("+++ ", "--- ")) else None
    if raw.startswith("+++ ") and side:
        f["path"] = side
    elif raw.startswith("--- ") and side and not f["old"]:
        f["old"] = side


def _new_hunk(raw):
    """`@@` の行から hunk の入れ物を作る。読めない行は None。"""
    m = HUNK.match(raw)
    if not m:
        return None
    return {"o": int(m.group(1)), "n": int(m.group(3)), "ctx": m.group(5).strip(), "rows": []}


def _body_row(f, h, raw, o, n):
    """hunk の本文 1 行を rows に足し、f の add・del を数えて、次の (前の行番号, 今の行番号) を返す。"""
    mark, body = raw[:1] or " ", raw[1:]
    if mark == "+":
        h["rows"].append(("+", None, n, body))
        f["add"] += 1
        return o, n + 1
    if mark == "-":
        h["rows"].append(("-", o, None, body))
        f["del"] += 1
        return o + 1, n
    h["rows"].append((" ", o, n, body))
    return o + 1, n + 1


def parse_diff(text):
    """unified diff を file ごと・hunk ごとに分ける。各行は (印, 前の行番号, 今の行番号, 中身)。"""
    files, f, h = [], None, None
    o = n = 0
    for raw in file_lines(text):
        if raw.startswith("diff --git "):
            f, h = _new_file(raw), None
            files.append(f)
        elif f is None:
            continue
        elif h is None and not raw.startswith("@@"):
            _head_line(f, raw)
        elif raw.startswith("@@"):
            new_h = _new_hunk(raw)
            if new_h is None:
                continue
            h = new_h
            f["hunks"].append(h)
            o, n = h["o"], h["n"]
        elif raw.startswith(("\\", "diff ", "index ")):
            continue
        else:
            o, n = _body_row(f, h, raw, o, n)
    return files


def anchor(path):
    """GitHub の Files changed の file の飛び先は `#diff-<path の sha256>`。"""
    return "diff-" + hashlib.sha256(path.encode("utf-8")).hexdigest()


def summary(files, since_paths=()):
    return [{"path": f["path"], "add": f["add"], "del": f["del"], "anchor": anchor(f["path"]),
             "since": f["path"] in since_paths} for f in files]


def excerpt(f, line, before=5, after=4, old=False):
    """指摘の行を含む hunk から、その行の前後を抜いた小さな unified diff を作る（なければ None）。
    GitHub のレビューのスレッドが出す断片と同じ形。old は削除された側（diffSide が LEFT）への指摘で、line は
    base の版の行番号。"""
    col = 1 if old else 2
    for h in f["hunks"]:
        idx = next((i for i, r in enumerate(h["rows"]) if r[col] == line), None)
        if idx is None:
            continue
        rows = h["rows"][max(0, idx - before):idx + after + 1]
        o0 = next((r[1] for r in rows if r[1] is not None), h["o"])
        n0 = next((r[2] for r in rows if r[2] is not None), h["n"])
        oc = sum(1 for r in rows if r[0] != "+")
        nc = sum(1 for r in rows if r[0] != "-")
        body = "\n".join(r[0] + r[3] for r in rows)
        return "\n".join(f["head"] + [f"@@ -{o0},{oc} +{n0},{nc} @@ {h['ctx']}", body]) + "\n"
    return None


def context_excerpt(path, lines, line, before=5, after=4):
    """差分にない行への指摘は、head の行を変わっていない行だけの断片にして見せる（行番号は head のもの）。"""
    if not lines or not line or line > len(lines):
        return None
    lo, hi = max(1, line - before), min(len(lines), line + after)
    return context_diff(path, lines[lo - 1:hi], lo)


def context_diff(path, rows, first):
    """変わっていない行だけの unified diff（first は rows の先頭の行番号）。差分と同じ部品で描ける。"""
    n = len(rows)
    head = [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", f"@@ -{first},{n} +{first},{n} @@"]
    return "\n".join(head + [" " + x for x in rows]) + "\n"


def filter_diff(text, paths):
    """diff の文字列から、paths の file の塊だけを残す。"""
    want = set(paths)
    keep = []
    for block in re.split(r"(?m)^(?=diff --git )", text or ""):
        if not block.startswith("diff --git "):
            continue
        got = parse_diff(block)
        if got and (got[0]["path"] in want or got[0]["old"] in want):
            keep.append(block)
    return "".join(keep)


def view(view_id, name, text, url="", note="", since_paths=()):
    """変更のセクションの 1 つの見え方（前回から・PR 全体・未コミットなど）。"""
    return {"id": view_id, "name": name, "text": text, "url": url, "note": note,
            "files": summary(parse_diff(text), since_paths)}

