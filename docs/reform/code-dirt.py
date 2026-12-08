#!/usr/bin/env python3
"""コードの汚れの量を受け持ちごとに数え、基準と比べる（業務改革の週 1 回の測り。タスク 5da377）。

持ち主「今朝からリファクタリングをいっぱいしてもらってるが、何もしなければ、また汚れていくでしょ」（2026-12-08）。
2026-12-08 のリファクタリングの後を基準（docs/reform/code-dirt-baseline.json）にし、週 1 回この照合を打って、
基準より悪くなった受け持ちに直しを頼む。回し方と記録は docs/reform/ledger.md の「タスク 5da377」。

見るファイル: git が追う .py・.js・.mjs・.sh のうち、works/ と試験（tests か test のフォルダの下・test_ で始まる・
_test.py で終わる）を除いた本体のコード。受け持ちは会社の形（.claude/company.toml）の [[skills]] の paths の、一番長く
合う物。どれにも合わないファイルは「受け持ちなし」（ルートの scripts/ など）。

数える物（4 つ）:
- long_files: 500 行を超えるファイル
- long_funcs: 50 行を超える関数（Python だけ。def の行から終わりの行まで。デコレータは数えない）
- complex: 複雑さの規則に当たる関数（Python だけ。ruff の C901〔McCabe の複雑さ〕が既定の 10 を超えると言う物）
- clones: 重なったコード（jscpd の既定の線〔50 トークン・5 行〕で見つかった組。両方の受け持ちに 1 ずつ数える。
  意図した写し〔scripts/shared-copies.py の印 `shared-copy:` が同じ正本を名指す 2 本〕の組は数えない）

ツールの版は下の RUFF・JSCPD に固定する（版が替わると数が動く）。ruff は uvx、jscpd は npx で取る（初回だけ取りに行き、後は cache）。

使い方:
    python3 docs/reform/code-dirt.py            # 測って基準と比べる。悪くなった受け持ちと、新しく線を超えた物・大きくなった物を出す
    python3 docs/reform/code-dirt.py --update   # 今の測りを基準に書く（悪くなった物が在れば書かずに止まる。減った分を基準に下げる）

終了コード: 0 = どの受け持ちも基準より悪くなっていない / 1 = 悪くなった受け持ちが在る（--update では書き直さずに止めた） / 2 = ツールを用意できない・基準が無い・読めない
"""
import argparse
import ast
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import tomllib

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASELINE = ROOT / "docs/reform/code-dirt-baseline.json"
RUFF = "ruff@0.14.8"
JSCPD = "jscpd@4.0.5"
FILE_LINES = 500
FUNC_LINES = 50
EXTS = (".py", ".js", ".mjs", ".sh")
NO_DUTY = "受け持ちなし"
MEASURES = ("long_files", "long_funcs", "complex", "clones")
MARK = re.compile(r"^(?:#[ \t]*)?shared-copy:[ \t]*(\S+)[ \t]*$", re.M)


class ToolMissing(Exception):
    pass


def is_test(path):
    parts = path.split("/")
    name = parts[-1]
    return any(p in ("tests", "test") for p in parts[:-1]) or name.startswith("test_") or name.endswith("_test.py")


def body_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines()
            if p.endswith(EXTS) and not p.startswith("works/") and not is_test(p) and (ROOT / p).is_file()]


def duty_table():
    shape = tomllib.loads((ROOT / ".claude/company.toml").read_text(encoding="utf-8"))
    pairs = [(prefix, s["name"]) for s in shape.get("skills", []) for prefix in s.get("paths", [])]
    return sorted(pairs, key=lambda pair: -len(pair[0]))


def duty_of(path, table):
    for prefix, name in table:
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
            return name
    return NO_DUTY


def read(path):
    return (ROOT / path).read_text(encoding="utf-8", errors="replace")


def long_files(files):
    items = []
    for p in files:
        n = len(read(p).splitlines())
        if n > FILE_LINES:
            items.append((p, f"{p}（{n} 行）"))
    return items


def _qualnames(tree):
    """関数ごとの (修飾名, セクション)。入れ子の関数とクラスのメソッドも拾う。"""
    stack = [("", tree)]
    while stack:
        prefix, node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                if not isinstance(child, ast.ClassDef):
                    yield name, child
                stack.append((name + ".", child))
            else:
                stack.append((prefix, child))


def long_funcs(files):
    items = []
    for p in files:
        if not p.endswith(".py"):
            continue
        try:
            tree = ast.parse(read(p), filename=p)
        except SyntaxError as e:
            raise ToolMissing(f"{p} を構文木に読めない（{e}）") from e
        for name, node in _qualnames(tree):
            n = node.end_lineno - node.lineno + 1
            if n > FUNC_LINES:
                items.append((p, f"{p}::{name}（{n} 行）"))
    return items


def _run(cmd, what):
    try:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise ToolMissing(f"{what} を起動できない（{cmd[0]} が PATH に無い）") from e


def complex_funcs(files):
    py = [p for p in files if p.endswith(".py")]
    r = _run(["uvx", RUFF, "check", "--isolated", "--select", "C901", "--output-format", "json", *py], f"ruff（{RUFF}）")
    if r.returncode not in (0, 1):
        raise ToolMissing(f"ruff（{RUFF}）が終了コード {r.returncode} で落ちた: {r.stderr.strip()[-400:]}")
    items = []
    for hit in json.loads(r.stdout or "[]"):
        if hit.get("code") != "C901":
            raise ToolMissing(f"ruff が C901 でない物を出した（{hit.get('filename')}: {hit.get('message')}）")
        p = pathlib.Path(hit["filename"]).resolve().relative_to(ROOT).as_posix()
        m = re.match(r"`([^`]+)` is too complex \((\d+) > \d+\)", hit["message"])
        name, score = (m.group(1), m.group(2)) if m else (hit["message"], "?")
        items.append((p, f"{p}::{name}（複雑さ {score}）"))
    return items


def clones(files):
    marks = {p: (MARK.search(read(p)) or [None, None])[1] for p in files}
    with tempfile.TemporaryDirectory() as out:
        r = _run(["npx", "-y", JSCPD, "--silent", "--reporters", "json", "--max-size", "10mb",
                  "--output", out, *files], f"jscpd（{JSCPD}）")
        report = pathlib.Path(out) / "jscpd-report.json"
        if r.returncode != 0 or not report.is_file():
            raise ToolMissing(f"jscpd（{JSCPD}）が報告を出さなかった（終了コード {r.returncode}）: {r.stderr.strip()[-400:]}")
        dups = json.loads(report.read_text(encoding="utf-8"))["duplicates"]
    items = []
    for d in dups:
        a, b = sorted((d["firstFile"], d["secondFile"]), key=lambda f: (f["name"], f["start"]))  # 組の向きで新しい物に見せない
        if marks.get(a["name"]) and marks.get(a["name"]) == marks.get(b["name"]):
            continue
        label = f"{a['name']}:{a['start']}-{a['end']} と {b['name']}:{b['start']}-{b['end']}（{d['lines']} 行）"
        for side in {a["name"], b["name"]}:
            items.append((side, label))
    return items


def measure():
    files = body_files()
    if not files:
        raise ToolMissing("見るファイルが 1 本も無い（git ls-files の結果か、絞り方が壊れている）")
    table = duty_table()
    found = {"long_files": long_files(files), "long_funcs": long_funcs(files),
             "complex": complex_funcs(files), "clones": clones(files)}
    duties = {}
    for measure_name, items in found.items():
        for path, label in items:
            row = duties.setdefault(duty_of(path, table), {m: [] for m in MEASURES})
            row[measure_name].append(label)
    for row in duties.values():
        for m in MEASURES:
            row[m] = sorted(set(row[m]))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return {"commit": commit, "files": len(files), "tools": [RUFF, JSCPD], "duties": duties}


def _key_and_size(label):
    """(名前, 大きさ)。名前は行数・複雑さの括弧と重なりの行の範囲を外した物（数行ずれただけで新しい物と読まない）。"""
    m = re.search(r"（[^（）0-9]*(\d+)[^（）]*）$", label)
    return re.sub(r":\d+-\d+", "", label[:m.start()] if m else label), int(m.group(1)) if m else 0


def compare(now, base):
    """受け持ちごとの (名前, 測り, 基準の数, 今の数, 悪くなった物) を返す。悪くなった物が 1 つでも在る測りだけ。
    悪くなった物は、基準に無い名前（新しく線を超えた物）と、基準より大きくなった物（伸びたファイル・関数、上がった複雑さ）。
    件数だけで比べないので、同じ受け持ちで 1 つ直して 1 つ増えても見逃さない。"""
    rises = []
    for duty in sorted(set(now["duties"]) | set(base["duties"])):
        cur = now["duties"].get(duty, {})
        old = base["duties"].get(duty, {})
        for m in MEASURES:
            c, o = cur.get(m, []), old.get(m, [])
            known = {}
            for x in o:
                k, n = _key_and_size(x)
                known[k] = max(n, known.get(k, 0))
            worse = [x for x in c if _key_and_size(x)[0] not in known or _key_and_size(x)[1] > known[_key_and_size(x)[0]]]
            if worse:
                rises.append((duty, m, len(o), len(c), worse))
    return rises


def show(now, base):
    print(f"commit {now['commit'][:8]}・本体のファイル {now['files']} 本・ツール {', '.join(now['tools'])}")
    print("受け持ち: " + " / ".join(MEASURES) + "（括弧は基準の数）")
    for duty in sorted(set(now["duties"]) | set((base or {}).get("duties", {}))):
        cur = now["duties"].get(duty, {})
        old = (base or {}).get("duties", {}).get(duty, {})
        cells = [f"{len(cur.get(m, []))}" + (f"（{len(old.get(m, []))}）" if base else "") for m in MEASURES]
        print(f"- {duty}: " + " / ".join(cells))


def main():
    ap = argparse.ArgumentParser(description="コードの汚れの量を受け持ちごとに数え、基準と比べる")
    ap.add_argument("--update", action="store_true", help="今の測りを基準（docs/reform/code-dirt-baseline.json）に書く")
    a = ap.parse_args()
    try:
        now = measure()
    except ToolMissing as e:
        print(f"code-dirt: {e}")
        return 2
    if a.update and BASELINE.is_file() and compare(now, json.loads(BASELINE.read_text(encoding="utf-8"))):
        print("code-dirt: 基準より悪くなった物が在るので、基準を書き直さない（引数なしで打って中身を見る。直しが入ってから書き直す）")
        return 1
    if a.update:
        BASELINE.write_text(json.dumps(now, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        show(now, None)
        print(f"code-dirt: 基準を書いた（{BASELINE.relative_to(ROOT)}）")
        return 0
    if not BASELINE.is_file():
        print(f"code-dirt: 基準 {BASELINE.relative_to(ROOT)} が無い（--update で書く）")
        return 2
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    show(now, base)
    rises = compare(now, base)
    for duty, m, o, c, new in rises:
        print(f"悪くなった: {duty} の {m}（件数 {o} → {c}）")
        for x in new:
            print(f"  新しいか大きくなった物: {x}")
    return 1 if rises else 0


if __name__ == "__main__":
    sys.exit(main())
