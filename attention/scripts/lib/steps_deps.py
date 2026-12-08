"""/check-world の依存の一覧（設計 attention/docs/small-workflows-design.md の 3.2）。

PR の記録の head のマニフェスト（pyproject.toml・package.json）とロックファイル（uv.lock・package-lock.json）から、直の依存の
名前と版を取り、変えたコードのファイルが import している物に印を付ける。入口は `collect_deps`。
TOML を読む口（tomllib）は Python 3.11 からで、attention の台本は 3.9 で動かす（scripts/run-python.sh）ので、要る所
（[project] の dependencies の配列と、uv.lock の [[package]] の name・version・source）だけを読む。
前は steps-prep.py に在った（2026-12-08、タスク f641c7 で下ろした）。
"""

import json
import posixpath
import re

import steps_io

CODE_EXT = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
PEP508 = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$")


def norm(name):
    """名前の照合の形（PEP 503 の正規化。npm の名もこれで比べる）"""
    return re.sub(r"[-_.]+", "-", name).lower()


def toml_section(text, header):
    """[header] の本文（次の [ の行まで）"""
    m = re.search(r"(?m)^\[%s\]\s*$" % re.escape(header), text)
    if not m:
        return ""
    rest = text[m.end():]
    n = re.search(r"(?m)^\[", rest)
    return rest[:n.start()] if n else rest


def _quoted(body, i, quote):
    """i から閉じの quote までの字と、閉じの次の位置。" の中だけ \\ が次の 1 字をそのまま取る。閉じが無ければ (None, 末尾)"""
    cur = []
    while i < len(body):
        ch = body[i]
        if ch == "\\" and quote == '"':
            cur.append(body[i + 1] if i + 1 < len(body) else "")
            i += 2
            continue
        if ch == quote:
            return "".join(cur), i + 1
        cur.append(ch)
        i += 1
    return None, i


def _line_end(body, i):
    """i から行の終わり（改行の位置。無ければ末尾）"""
    n = body.find("\n", i)
    return len(body) if n < 0 else n


def toml_strings(body, key):
    """key = [ "...", ... ] の文字列の配列（複数行でも）"""
    m = re.search(r"(?m)^%s\s*=\s*\[" % re.escape(key), body)
    if not m:
        return []
    depth, i, out = 1, m.end(), []
    while i < len(body) and depth:
        ch = body[i]
        if ch in "\"'":
            text, i = _quoted(body, i + 1, ch)
            if text is not None:
                out.append(text)
            continue
        if ch == "#":
            i = _line_end(body, i)
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        i += 1
    return out


def py_deps(text):
    """pyproject.toml の [project] の dependencies。(名, 版か None, 指定の文)"""
    out = []
    for spec in toml_strings(toml_section(text, "project"), "dependencies"):
        m = PEP508.match(spec)
        if not m:
            continue
        rest = m.group(2).split(";")[0].strip()
        pin = re.match(r"^===?\s*([^,\s]+)$", rest)
        out.append((m.group(1), pin.group(1) if pin else None, rest))
    return out


def uv_lock(text):
    """uv.lock の [[package]]。{正規化の名: (版, 自前か)}。自前は source が editable・virtual・workspace のもの"""
    out = {}
    for block in re.split(r"(?m)^\[\[package\]\]\s*$", text)[1:]:
        block = re.split(r"(?m)^\[", block)[0]
        name = re.search(r'(?m)^name\s*=\s*"([^"]+)"', block)
        ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"', block)
        src = re.search(r"(?m)^source\s*=\s*\{([^}]*)\}", block)
        if name:
            own = bool(src and re.search(r"\b(editable|virtual|workspace)\s*=", src.group(1)))
            out[norm(name.group(1))] = (ver.group(1) if ver else None, own)
    return out


def npm_deps(text):
    try:
        d = json.loads(text)
    except ValueError:
        return []
    deps = d.get("dependencies") if isinstance(d, dict) else None
    return [(k, v) for k, v in (deps or {}).items() if isinstance(k, str) and isinstance(v, str)]


def npm_lock(text):
    try:
        d = json.loads(text)
    except ValueError:
        return {}
    pk = d.get("packages") if isinstance(d, dict) else None
    out = {}
    for k, v in (pk or {}).items():
        if k.startswith("node_modules/") and isinstance(v, dict) and isinstance(v.get("version"), str):
            out.setdefault(k[len("node_modules/"):], v["version"])
    return out


def nearest(files, start, names):
    """start（フォルダ）から上へ、names のどれかのある最初のフォルダの (フォルダ, 名)。なければ None"""
    d = start
    while True:
        for n in names:
            p = posixpath.join(d, n) if d else n
            if p in files:
                return p
        if not d:
            return None
        d = posixpath.dirname(d)


def import_names(text, path):
    """変えたコードのファイルが import している頭の名（Python はモジュール、JS は包みの名）"""
    if path.endswith(".py"):
        return {m.group(2) for m in re.finditer(r"(?m)^\s*(from|import)\s+([A-Za-z0-9_]+)", text)}
    out = set()
    for m in re.finditer(r"""(?:from|import|require\()\s*['"]([^'"./][^'"]*)['"]""", text):
        spec = m.group(1)
        parts = spec.split("/")
        out.add("/".join(parts[:2]) if spec.startswith("@") else parts[0])
    return out


def _lock_of(files, head, folder, lock_name, parse):
    """folder から上で最初のロックファイルを読んだ物（無ければ空の dict）"""
    lockp = nearest(files, folder, [lock_name])
    return parse(steps_io.show(head, lockp) or "") if lockp else {}


def _py_rows(files, head, manifest, text):
    """pyproject.toml 1 本の直の依存の行。uv.lock で自前（editable・virtual・workspace）の物は外す"""
    lock = _lock_of(files, head, posixpath.dirname(manifest), "uv.lock", uv_lock)
    rows = []
    for name, pin, _ in py_deps(text):
        ver, own = lock.get(norm(name), (None, False))
        if not own:
            rows.append({"name": name, "version": pin or ver or "", "ecosystem": "pypi", "manifest": manifest})
    return rows


def _npm_rows(files, head, manifest, text):
    """package.json 1 本の直の依存の行。file:・workspace:・link: の物は外す"""
    lock = _lock_of(files, head, posixpath.dirname(manifest), "package-lock.json", npm_lock)
    return [{"name": name, "version": lock.get(name) or spec.lstrip("^~"), "ecosystem": "npm", "manifest": manifest}
            for name, spec in npm_deps(text) if not spec.startswith(("file:", "workspace:", "link:"))]


def _manifest_rows(files, head, manifests):
    rows = []
    for m in manifests:
        text = steps_io.show(head, m) or ""
        rows += (_py_rows if m.endswith("pyproject.toml") else _npm_rows)(files, head, m, text)
    return rows


def _imported(files, head, touched):
    """変えたコードのファイルが import している頭の名（正規化した形）"""
    imported = set()
    for t in touched:
        if t.endswith(CODE_EXT) and t in files:
            imported |= {norm(n) for n in import_names(steps_io.show(head, t) or "", t)}
    return imported


def _unique(rows, imported):
    """同じ生態系の同じ名は最初の行だけ。生態系と名の順に並べる"""
    seen, out = set(), []
    for r in rows:
        key = (r["ecosystem"], norm(r["name"]))
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": r["name"], "version": r["version"], "ecosystem": r["ecosystem"],
                    "imported_by_touched": norm(r["name"]) in imported})
    out.sort(key=lambda r: (r["ecosystem"], norm(r["name"])))
    return out


def collect_deps(head, touched):
    """(依存の一覧, deps_note)。変えたファイルにいちばん近いマニフェストの直の依存を取り、無ければリポジトリの全部の
    マニフェストから取って、その訳を deps_note に書く"""
    files = set(steps_io.must_git("ls-tree", "-r", "--name-only", head).splitlines())
    manifests = sorted(p for p in files if posixpath.basename(p) in ("pyproject.toml", "package.json")
                       and "node_modules/" not in p)
    near = sorted({m for t in touched for m in [nearest(files, posixpath.dirname(t), ["pyproject.toml"]),
                                                  nearest(files, posixpath.dirname(t), ["package.json"])] if m})
    rows = _manifest_rows(files, head, near)
    note = ""
    if not rows:
        rows = _manifest_rows(files, head, manifests)
        # terms: english-begin
        note = ("The changed files' nearest manifests (%s) declare no direct dependencies, so these are the direct "
                "dependencies (not dev) of every manifest in the repository (%d manifests). Versions come from the "
                "lock files where they exist." % (", ".join(near) or "none", len(manifests)))
        # terms: english-end
    return _unique(rows, _imported(files, head, touched)), note
