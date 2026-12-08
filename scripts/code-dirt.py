#!/usr/bin/env python3
"""コードの汚れ（大きさ・複雑さ・重なり）を物ごとに数えて基準と比べ、悪くした直しを止める（ラチェット）。

持ち主「しっかりメンテしやすい構成にリファクタリングしていこう」「今朝からリファクタリングをいっぱいしてもらってるが、
何もしなければ、また汚れていくでしょ」（2026-12-08）。リファクタリングで減らした汚れが戻らないようにする。
回す所は 3 つ: 軽い検査（scripts/light-check.sh。main へ入れるゲートと main への push の前のフックが回す）、main に入った後の
CI（.github/workflows/test.yml の code-dirt の段）、業務改革の週 1 回の測り（docs/reform/ledger.md の「タスク 5da377」。--table）。

見るファイル: git が追う .py・.js・.mjs・.sh のうち works/ と生成したファイルを除いた物。生成したファイルは、行の全体が
`// Code generated <何から> DO NOT EDIT.`（Python などは // の代わりに #）の行を持つ物で、形は Go の決まりに倣う
（https://pkg.go.dev/cmd/go#hdr-Generate_Go_files_by_processing_source ）。人が直すのは生成の元なので、元のほうを数える
（attention の Workflow の台本は、1 本のファイルしか読めない台本を attention/workflow-parts/ の部品から組んで書く）。試験は、tests か test のフォルダの下・test_ で始まる・
_test.py で終わるファイル。数える物と線（線を超えた物だけを数えるので、線より小さい新しいファイルは基準に載らずに通る）:
- long_files: 本体は 500 行、試験は 1000 行を超えるファイル
- long_funcs: 50 行を超える本体の Python の関数（def の行から終わりの行まで。デコレータは数えない）
- complex: 本体の Python の関数のうち、ruff の C901（McCabe の複雑さ）が既定の線 10 を超えると言う物
- clones: 本体の重なったコード（jscpd の既定の線〔50 トークン・5 行〕で見つかった組を、ファイルの組ごとに行数で足す。
  意図した写し〔scripts/shared-copies.py の印 `shared-copy:` が同じ正本を名指す 2 本〕の組は数えない）
- 基準に載せない物（1 件でも赤）: 試験も入れた全部の .py の、定義されていない名前（ruff の F821・F822・F823）と構文の誤り。
  2026-12-08 に import を消した commit が main の CI を NameError で赤にした（タスク a42bbe）。もう 1 つは、訳を書かずに例外を
  握りつぶす except（本体が pass か continue だけ。ruff の S110・S112 を、型を書いた except も見る check-typed-exception で）。
  訳は `# noqa: S110 <訳>` に書く（docs/standards/machine-readable-values.md の決まり 4。前は tests/value-rules.py が数えていた。
  タスク f48a3a）。字のまま写した第三者の文（attention/steps/world/copied/）は見ない

比べ方: 基準（scripts/code-dirt-baseline.json）は測りごとに「物の名前 → 大きさ（行数・複雑さ）」。基準に無い物が出た・基準より
大きくなった物が在れば赤（悪くした）。基準に在る物が消えた・小さくなったのに基準を書き直していなくても赤（下げ忘れ。
scripts/terms.py と同じく、減った分を --update で基準に書かせて、次の直しが同じ所まで戻せないようにする）。

線を超えたファイルや関数に足す直しは赤になるので、同じブランチで分けて線の内に収める（ボーイスカウトの決まり）。関数の名前を
替えた・別のファイルへ移しただけ、などで新しい名前に見える物と、分けられない訳の有る物だけを --update で基準に足す。
足すと --land が「検査の基準を緩める書き換え」として出す（.claude/company.toml の [land] の baselines）ので、訳を結果報告の決め手に書く。

基準との比べを自前で持つ訳: サーバーもアカウントも要らずに、コミットした基準と物ごとに比べる既製品が無い（2026-12-08 に調べた。
ruff は基準の機能を持たない〔https://github.com/astral-sh/ruff/issues/1149 〕、SonarQube の Clean as You Code と qlty のゲートは
サーバーかクラウドの機能、diff-cover・qlty の --upstream は変えた行だけを見てファイルの行数と重なりの悪化を見ない、
betterer は Node の試験の形で Python の測りを包む手が今の比べより大きい）。測り自体は ruff と jscpd に任せる。

ツールの版は固定する（版が替わると数が動く）。ruff の版は scripts/lint-requirements.txt、jscpd の版は JSCPD。ruff は uvx で取り、uvx が無ければ PATH の同じ版の ruff を使う。
jscpd は npx で取る（どちらも初回だけ取りに行き、後は cache）。

使い方:
    python3 scripts/code-dirt.py            # 測って基準と比べる
    python3 scripts/code-dirt.py --table    # 上に加えて、受け持ち（会社の形の [[skills]] の paths）ごとの数を出す（週 1 回の測り）
    python3 scripts/code-dirt.py --update   # 今の測りを基準に書く（定義されていない名前・構文の誤りが在れば書かない）

終了コード: 0 = 基準どおり / 1 = 悪くした・下げ忘れ・基準に載せない物（定義されていない名前・構文の誤り・訳の無い例外の握りつぶし）が在る / 2 = 基準が無い・読めない /
3 = 同じ版のツールを用意できない（取りに行けない・起動できない。軽い検査は見送りの行を出して止めない。CI では赤）。
用意できたツールが測りの途中で落ちたときは 1（見送らない）
"""
import argparse
import ast
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts/code-dirt-baseline.json"


def _pinned(name):
    """版の正本 scripts/lint-requirements.txt の `<名前>==<版>` の行の版（CI も同じファイルから入れる。2 か所に版を書かない）。"""
    for row in (ROOT / "scripts/lint-requirements.txt").read_text(encoding="utf-8").splitlines():
        if row.startswith(f"{name}=="):
            return row.split("==", 1)[1].strip()
    raise SystemExit(f"code-dirt: scripts/lint-requirements.txt に {name}==<版> の行が無い")


RUFF = _pinned("ruff")
PY_TARGET = "py312"  # ルートの README が書く、要る Python の下限（3.12）。ruff の既定（--isolated では py39）だと新しい構文を誤りに読む
JSCPD = "jscpd@4.0.5"
BODY_FILE_LINES = 500
TEST_FILE_LINES = 1000
FUNC_LINES = 50
EXTS = (".py", ".js", ".mjs", ".sh")
NO_DUTY = "受け持ちなし"
MEASURES = ("long_files", "long_funcs", "complex", "clones")
BUG_RULES = ("F821", "F822", "F823", "S110", "S112")
# ruff の設定（--isolated の下で --config で渡す）: S110・S112 は型を書いた except も見る。字のまま写した文は直さないので見ない
RUFF_CONFIG = ("lint.flake8-bandit.check-typed-exception = true",
               'lint.per-file-ignores = {"attention/steps/world/copied/*" = ["S110", "S112"]}')
MARK = re.compile(r"^(?:#[ \t]*)?shared-copy:[ \t]*(\S+)[ \t]*$", re.M)
GENERATED = re.compile(r"^(?://|#) Code generated .* DO NOT EDIT\.$", re.M)


class ToolMissing(Exception):
    """同じ版のツールを用意できない（終了コード 3。軽い検査は見送る）。"""


class ToolFailed(Exception):
    """用意できたツールが測りの途中で落ちた（終了コード 1。見送らずに赤）。"""


def rel(name):
    """ツールが返したファイルの名前（絶対でも相対でも）を、ルートからの / 区切りの相対の名前にする。"""
    return pathlib.Path(os.path.relpath(os.path.realpath(os.path.join(ROOT, name)), ROOT)).as_posix()


def is_test(path):
    parts = path.split("/")
    name = parts[-1]
    return any(p in ("tests", "test") for p in parts[:-1]) or name.startswith("test_") or name.endswith("_test.py")


def read(path):
    return (ROOT / path).read_text(encoding="utf-8", errors="replace")


def is_generated(text):
    """生成したファイルか（行の全体が生成の印の行を持つ）。数えるのは生成の元のほう。"""
    return GENERATED.search(text) is not None


def tracked_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return [p for p in out.splitlines()
            if p.endswith(EXTS) and not p.startswith("works/") and (ROOT / p).is_file() and not is_generated(read(p))]


def long_files(files):
    found = {}
    for p in files:
        n = len(read(p).splitlines())
        if n > (TEST_FILE_LINES if is_test(p) else BODY_FILE_LINES):
            found[p] = n
    return found


def _qualnames(tree):
    """関数ごとの (修飾名, ノード)。入れ子の関数とクラスのメソッドも拾う。"""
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


def read_funcs(py_files):
    """(50 行を超える関数, (ファイル, def の行) → 修飾名, 構文木に読めないファイルの行の並び)。
    修飾名の表は、ruff の C901 が裸の関数名しか言わないので、同じファイルの同じ名前のメソッドを分けるのに使う。"""
    found, names, broken = {}, {}, []
    for p in py_files:
        try:
            tree = ast.parse(read(p), filename=p)
        except SyntaxError as e:
            broken.append(f"{p}:{e.lineno}: 構文の誤り（{e.msg}）")
            continue
        for name, node in _qualnames(tree):
            names[(p, node.lineno)] = name
            n = node.end_lineno - node.lineno + 1
            if n > FUNC_LINES:
                found[f"{p}::{name}"] = n
    return found, names, broken


def _run(cmd, what):
    try:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    except FileNotFoundError as e:
        raise ToolMissing(f"{what} を起動できない（{cmd[0]} が PATH に無い）") from e


def _ready(cmd, what):
    """--version で起動を確かめる。取りに行けない・起動できないのはここで ToolMissing にし、測りの本番の失敗と分ける。"""
    r = _run([*cmd, "--version"], what)
    if r.returncode != 0:
        raise ToolMissing(f"{what} を用意できない（終了コード {r.returncode}）: {r.stderr.strip()[-400:]}")
    return cmd


def ruff_command():
    """固定した版の ruff を起動する字の並び。uvx を先に使い、無ければ PATH の ruff が同じ版のときだけ使う。"""
    if shutil.which("uvx"):
        return _ready(["uvx", f"ruff@{RUFF}"], f"ruff（{RUFF}）")
    if shutil.which("ruff"):
        version = _run(["ruff", "--version"], "ruff").stdout.split()
        if version[-1:] == [RUFF]:
            return ["ruff"]
        raise ToolMissing(f"PATH の ruff が {' '.join(version)} で、固定した版 {RUFF} でない（uv を入れるか pip install ruff=={RUFF}）")
    raise ToolMissing(f"uvx も ruff も PATH に無い（uv を入れるか pip install ruff=={RUFF}）")


def ruff_hits(py_files):
    cmd = [*ruff_command(), "check", "--isolated", "--target-version", PY_TARGET, *(a for c in RUFF_CONFIG for a in ("--config", c)),
           "--select", ",".join(("C901", *BUG_RULES)), "--output-format", "json", *py_files]
    r = _run(cmd, f"ruff（{RUFF}）")
    if r.returncode not in (0, 1):
        raise ToolFailed(f"ruff（{RUFF}）が終了コード {r.returncode} で落ちた: {r.stderr.strip()[-400:]}")
    return json.loads(r.stdout or "[]")


def complex_and_bugs(py_files, names):
    """(複雑さの線を超えた本体の関数, 基準に載せない物の行の並び)。C901 は試験のファイルの物を数えない。
    関数の名前は def の行から修飾名（クラス名つき）に引く（引けなければ ruff の言う裸の名前）。"""
    found, bugs = {}, []
    for hit in ruff_hits(py_files):
        p = rel(hit["filename"])
        m = re.match(r"`([^`]+)` is too complex \((\d+) > \d+\)", hit["message"])
        if hit.get("code") == "C901" and m:
            if not is_test(p):
                found[f"{p}::{names.get((p, hit['location']['row']), m.group(1))}"] = int(m.group(2))
            continue
        bugs.append(f"{p}:{hit['location']['row']}: {hit.get('code') or '構文の誤り'} {hit['message']}")
    return found, bugs


def clones(body):
    marks = {p: (MARK.search(read(p)) or [None, None])[1] for p in body}
    cmd = _ready(["npx", "-y", JSCPD], f"jscpd（{JSCPD}）")
    with tempfile.TemporaryDirectory() as out:
        r = _run([*cmd, "--silent", "--reporters", "json", "--max-size", "10mb",
                  "--output", out, *body], f"jscpd（{JSCPD}）")
        report = pathlib.Path(out) / "jscpd-report.json"
        if r.returncode != 0 or not report.is_file():
            raise ToolFailed(f"jscpd（{JSCPD}）が報告を出さなかった（終了コード {r.returncode}）: {r.stderr.strip()[-400:]}")
        dups = json.loads(report.read_text(encoding="utf-8"))["duplicates"]
    found = {}
    for d in dups:
        a, b = sorted((rel(d["firstFile"]["name"]), rel(d["secondFile"]["name"])))  # 組の向きで新しい物に見せない
        if marks.get(a) and marks.get(a) == marks.get(b):
            continue
        key = f"{a} と {b}"  # 行の範囲は名前に入れない（数行ずれただけで新しい物と読まない）
        found[key] = found.get(key, 0) + d["lines"]
    return found


def measure():
    """({"tools": …, "items": {測り: {名前: 大きさ}}}, 基準に載せない物の行の並び)。"""
    files = tracked_files()
    body = [p for p in files if not is_test(p)]
    if not body:
        raise ToolFailed("見るファイルが 1 本も無い（git ls-files の結果か、絞り方が壊れている）")
    py_files = [p for p in files if p.endswith(".py")]
    funcs, names, broken = read_funcs([p for p in body if p.endswith(".py")])
    complex_found, bugs = complex_and_bugs(py_files, names)
    items = {"long_files": long_files(files), "long_funcs": funcs, "complex": complex_found, "clones": clones(body)}
    return {"tools": [f"ruff@{RUFF}", JSCPD], "items": items}, sorted(set(broken + bugs))


def compare(now, base):
    """(悪くした物, 下げ忘れの物)。どちらも (測り, 名前, 基準の大きさか None, 今の大きさか None) の並び。"""
    worse, stale = [], []
    for m in MEASURES:
        cur, old = now["items"].get(m, {}), base.get("items", {}).get(m, {})
        for key in sorted(set(cur) | set(old)):
            o, c = old.get(key), cur.get(key)
            if c is not None and (o is None or c > o):
                worse.append((m, key, o, c))
            elif o is not None and (c is None or c < o):
                stale.append((m, key, o, c))
    return worse, stale


def duty_table():
    shape = tomllib.loads((ROOT / ".claude/company.toml").read_text(encoding="utf-8"))
    pairs = [(prefix, s["name"]) for s in shape.get("skills", []) for prefix in s.get("paths", [])]
    return sorted(pairs, key=lambda pair: -len(pair[0]))


def duties_of(key, table):
    """物の受け持ち。重なりの組は両方のファイルの受け持ち。"""
    names = set()
    for path in key.split("::")[0].split(" と "):
        names.add(next((n for prefix, n in table if path == prefix or (prefix.endswith("/") and path.startswith(prefix))),
                       NO_DUTY))
    return sorted(names)


def counts_by_duty(items, table):
    rows = {}
    for m in MEASURES:
        for key in items.get(m, {}):
            for duty in duties_of(key, table):
                row = rows.setdefault(duty, dict.fromkeys(MEASURES, 0))
                row[m] += 1
    return rows


def show_table(now, base):
    table = duty_table()
    cur, old = counts_by_duty(now["items"], table), counts_by_duty(base.get("items", {}), table)
    print("受け持ち: " + " / ".join(MEASURES) + "（括弧は基準の数）")
    for duty in sorted(set(cur) | set(old)):
        cells = [f"{cur.get(duty, {}).get(m, 0)}（{old.get(duty, {}).get(m, 0)}）" for m in MEASURES]
        print(f"- {duty}: " + " / ".join(cells))


def _size(n):
    return "無し" if n is None else str(n)


def report(worse, stale, bugs):
    table = duty_table()
    for line in bugs:
        print(f"code-dirt: 基準に載せない物（定義されていない名前・構文の誤り・訳の無い例外の握りつぶし）: {line}")
    for m, key, o, c in worse:
        print(f"code-dirt: 悪くした（{'・'.join(duties_of(key, table))}）: {m} {key}（基準 {_size(o)} → 今 {c}）")
    if worse:
        print("code-dirt: 線を超えた物を同じブランチで分けて線の内に収める（名前を替えた・移しただけの物と、分けられない訳の有る物だけ"
              " --update で基準に足し、訳を結果報告の決め手に書く）")
    for m, key, o, c in stale:
        print(f"code-dirt: 減った: {m} {key}（基準 {o} → 今 {_size(c)}）")
    if stale:
        print("code-dirt: 減った分を python3 scripts/code-dirt.py --update で基準に書いて commit する")


def load_base():
    try:
        return json.loads(BASELINE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"code-dirt: 基準 {BASELINE.relative_to(ROOT)} を読めない（{e}。--update で書く）")
        return None


def write_base(now, bugs):
    if bugs:
        report([], [], bugs)
        print("code-dirt: 基準に載せない物（定義されていない名前・構文の誤り・訳の無い例外の握りつぶし）は基準に書けないので、直してから書き直す")
        return 1
    BASELINE.write_text(json.dumps(now, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"code-dirt: 基準を書いた（{BASELINE.relative_to(ROOT)}）")
    return 0


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # 日本語の行を、端末の符号化が UTF-8 でない機械（Windows など）でも出す
    ap = argparse.ArgumentParser(description="コードの汚れを物ごとに数えて基準と比べる（ラチェット）")
    ap.add_argument("--update", action="store_true", help="今の測りを基準（scripts/code-dirt-baseline.json）に書く")
    ap.add_argument("--table", action="store_true", help="受け持ちごとの数も出す")
    a = ap.parse_args()
    try:
        now, bugs = measure()
    except ToolMissing as e:
        print(f"code-dirt: {e}")
        return 3
    except ToolFailed as e:
        print(f"code-dirt: {e}")
        return 1
    if a.update:
        return write_base(now, bugs)
    base = load_base()
    if base is None:
        return 2
    if a.table:
        show_table(now, base)
    worse, stale = compare(now, base)
    report(worse, stale, bugs)
    if worse or stale or bugs:
        return 1
    print(f"code-dirt: 基準どおり（{sum(len(v) for v in now['items'].values())} 件。ツール {', '.join(now['tools'])}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
