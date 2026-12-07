"""/catchup のページで、変更点と図の箱が指すコードを差分から引く部品（説明からその場で開く差分）。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。フィールドの検査
（catchup_fields）が指した先の在るかを見るのにも使う。
"""

from catchup_diff import anchor, context_diff, parse_diff  # 同じ lib/ にある


class _Files(dict):
    """差分の file を path ごとに。read は差分の外の file の行を PR の先頭の版から返す関数（なければ None）。"""
    read = None


def diff_files(data, read=None):
    """描く入力データの差分のうち、いちばん広い見え方（PR 全体・この commit など）を path ごとに。"""
    out = _Files()
    out.read = read
    views = [v for v in (data or {}).get("views") or [] if v.get("text")]
    if views:
        v = next((x for x in views if x.get("id") == "all"), views[-1])
        out.update({f["path"]: f for f in parse_diff(v["text"])})
    return out


# 差分の外の file は、find の行の前 2 行から、その行の塊（字下げが find の行より深い間）の終わりまでを見せる。
# 短すぎれば 8 行は見せ、長くても 40 行で切る（決まった行数で切ると、型の後ろの import まで出た）
OUTSIDE_BEFORE, OUTSIDE_MIN, OUTSIDE_MAX = 2, 8, 40


def _indent(s):
    return len(s) - len(s.lstrip())


def _outside_text(path, lines, find):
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


def pick_hunks(f, find=None):
    """file の変更の塊（hunk）のうち、find の文字列を含むもの。find がなければ全部。"""
    return [h for h in f["hunks"] if not find or find in h["ctx"] or any(find in r[3] for r in h["rows"])]


def hunks_text(f, hunks):
    """選んだ塊だけの unified diff（diff2html がそのまま描ける形）。"""
    body = []
    for h in hunks:
        oc = sum(1 for r in h["rows"] if r[0] != "+")
        nc = sum(1 for r in h["rows"] if r[0] != "-")
        body.append(f"@@ -{h['o']},{oc} +{h['n']},{nc} @@ {h['ctx']}".rstrip())
        body.extend(r[0] + r[3] for r in h["rows"])
    return "\n".join(f["head"] + body) + "\n"


def _resolve(files, refs):
    out = []
    for ref in refs or []:
        f = files.get(ref.get("path"))
        hs = pick_hunks(f, ref.get("find")) if f else []
        if hs:
            out.append({"path": f["path"], "anchor": anchor(f["path"]), "text": hunks_text(f, hs)})
        elif f is None and files.read and ref.get("find"):
            got = files.read(ref["path"])
            text = _outside_text(ref["path"], got, ref["find"]) if got is not None else None
            if text:
                out.append({"path": ref["path"], "text": text, "outside": True})
    return out


def point_code(data, fields, read=None):
    """指したコードの差分。{"points": [変更点ごとの並び], "nodes": {"図の番号.箱の id": 並び}, "edges": {"図の番号.線の番号": 並び}}。
    引けないものは空。線は同じ箱の間に何本でも引けるので、"from>to" でなく図（figure の並びの何番目か）と線の何番目かで鍵にする。
    箱の id は図ごとにしか一意でない（変更前と変更後の図で "api" を両方に置くなど）ので、箱も図の番号を付けて鍵にする。"""
    files = diff_files(data, read)
    fields = fields or {}
    items = (fields.get("points") or {}).get("items") or []
    figs = fields.get("figure") or []
    dicts = [f1 for f1 in (figs if isinstance(figs, list) else [figs]) if isinstance(f1, dict)]  # ページ側の FIGS と同じ並び
    found = {f"{fi}.{n['id']}": _resolve(files, n.get("code")) for fi, g in enumerate(dicts) if g.get("kind") == "graph"
             for n in g.get("nodes") or [] if n.get("code")}
    edges = {f"{fi}.{ei}": _resolve(files, e["code"]) for fi, g in enumerate(dicts) if g.get("kind") == "graph"
             for ei, e in enumerate(g.get("edges") or []) if e.get("code")}
    return {"points": [_resolve(files, it.get("code")) for it in items],
            "nodes": {k: v for k, v in found.items() if v},
            "edges": {k: v for k, v in edges.items() if v}}

