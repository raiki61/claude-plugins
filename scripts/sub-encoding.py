#!/usr/bin/env python3
"""子の出力を文字で読む呼びが encoding を明示しているか、日本語を出す入口と台本に埋めた Python が標準出力の encoding を直しているかを見る。

Windows の既定は cp1252（日本語 Windows なら cp932）で、このリポジトリの子プロセスはほぼ日本語を出す——`text=True` だけ付けると
UnicodeDecodeError で落ち、標準出力を直さずに日本語を print すると UnicodeEncodeError で落ちる。同じ欠陥をこのリポジトリは既に 2 度直しており
（出力ストリームの reconfigure、検査の subprocess）、3 度目を新しいチェック自身がやった（実測 2026-09-13: 足した doc-cli.py が
windows-latest だけで落ちた。知識はリポジトリに在ったのに、新しい場所に適用されなかった）。母数を機械で持つ。
バイトで読む呼び（text= を付けない）は対象外——復号が起きないので既定コーデックに依らない。

回すのは 2 か所: 軽い検査（scripts/light-check.sh。--land のゲートと main への push の前のフック）と、main に入った後の CI（tests/run.sh の
部品 tests/run/80-repo-lint.sh の SUB_ENCODING_OK。照合の腕ごとの見本の表も同じ部品の scan-arms.py）。試験を走らせず、ast で木を読むだけで
約 3 秒（2026-12-08 の実測で 2.6 秒）。2026-12-08 まではその部品の中の台本で、main に入った後の CI でしか回らず、入口を足した部署が気づかないまま
main を赤にした（run 47997376795。57db0d5d と 39cc4b33 が足した 2 件。タスク 9fc694）ので、軽い検査でも回せるよう移した。
引数はリポジトリのルート（無ければこのファイルの 1 つ上）。終わりの値: 0 は緑、1 は赤。
"""
import ast, re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
# **構文は ast で見る。** 自作の正規表現で `subprocess.…(…)` を拾っていたとき、括弧の入れ子を 1 段しか
# 許さず、`str(pathlib.Path(x).resolve())` を含む呼びが母数から静かに落ちた（実測 2026-09-13:
# AST で 68 件・正規表現で 67 件。落ちた 1 件は graphloops/tests/simulate.py の `Run.cmd` で、
# **チェックが防ぐと名乗った当の事故（台本の全 engine 呼びを通す 1 行）が母数の外**だった）。
# 同じ差分の table-copies.py は同種の走査を ast で解いている——定番解はこの中に在った。
RUNNERS = ("run", "check_output", "Popen")
bad = []
# **区切りは `/` に正規化する。** `str(p)` は Windows で `\\` になるので `".git/" in str(p)` が
# 一致せず、除外したはずの .git の中まで走査に入る（実測 2026-09-14: 同じ形が ratchet.py で
# windows-latest だけ赤くした。除外が効かない側は静かに母数が広がるので、緑のまま気づかない）
# works は CI を macOS だけで回し（.github/workflows/test.yml の works の job）、利用者も macOS の keychain でログインする
# ので、Windows の既定コーデックのチェックの外（2026-10-09 の掃除）
def skip(p):
    parts = p.relative_to(root).parts
    return ".git" in parts or "node_modules" in parts or parts[0] == "works"


files = [p for p in root.rglob("*.py") if not skip(p)]
if not files:
    print("NG 走査対象が 0 件（母数が取れていない）")
    sys.exit(1)
calls = 0
textual = 0
for p in files:
    src = p.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(src)
    except SyntaxError:  # noqa: S112 構文の誤りは scripts/code-dirt.sh（ruff）が 1 件でも止めるので、ここでは読めないファイルを母数から外すだけ
        continue
    # **module の綴りを決め打ちしない。** `mod != "subprocess"` で見ていたとき、
    # `import subprocess as sp` → `sp.run(...)` が母数から静かに落ちた（実測 2026-09-14: 修正を
    # 残したまま破りに行って見つけた——チェックが名乗るのは「子の出力を文字で読む呼び」であって
    # 「subprocess と綴られた呼び」ではない）。import の別名を先に集める
    mods, funcs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {(a.asname or a.name) for a in node.names if a.name == "subprocess"}
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            funcs |= {(a.asname or a.name) for a in node.names if a.name in RUNNERS}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute):
            if f.attr not in RUNNERS or getattr(f.value, "id", "") not in mods:
                continue
        elif isinstance(f, ast.Name):
            if f.id not in funcs:
                continue
        else:
            continue
        calls += 1
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        textish = any(isinstance(kw.get(a), ast.Constant) and kw[a].value is True
                      for a in ("text", "universal_newlines"))
        # **母数と当たりの差を印字する。** 呼びの総数だけを出していたので、そのうち何件が
        # この不変条件の当たる面（文字で読む呼び）かが緑の顔からは見えなかった
        textual += 1 if textish else 0
        if textish and "encoding" not in kw:
            bad.append(f"{p.relative_to(root)}:{node.lineno}: 子の出力を文字で読むのに encoding が無い（Windows の既定 cp1252 で日本語が落ちる）")
if not calls:
    print("NG subprocess の呼びが 1 件も見つからない（走査が空回り）")
    sys.exit(1)
# **書く側も見る。** 読む側だけを見ていたので、今日足したチェック 4 本が「合格の行に日本語を print する」
# ところで windows-latest だけ落ちた（実測 2026-09-13）——**チェックの名乗り（encoding を明示している）が、
# 測る面（読む側だけ）より広かった**。埋め込みの script は自分で標準出力を直せるので、そこを要求する。
# **母数は tests/run.sh のヒアドキュメントの 2 つの形**——ファイルに書く形（cat > "$WORK/<名前>" <<'<印>'）と、標準入力で
# 渡す形（"$PY_BIN" - <引数> <<'<印>'）。前者だけを数えていたとき、後者の 1 本（ENTRY_SURFACE_OK）が日本語の合格行を
# print して windows-latest だけで落ちた（実測 2026-09-26、run 36206449136）。`"$PY_BIN" -c` の 1 行形は数えない——
# 合格の出力は ASCII か、PYTHONIOENCODING=utf-8 を前置した呼びだけで、日本語を stdout に出す形はここに来ない。
# tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、tests/run.sh と部品を 1 本ずつ見る
# （heredoc はファイルをまたがない。tests/run.sh だけを見ると、部品の埋め込みの script が黙って母数から落ちる）
here, stdin_here = [], []
for sh in [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))]:
    rel = sh.relative_to(root).as_posix()
    run_sh = sh.read_text(encoding="utf-8")
    here += [(f"{rel} の {name}", tag, body) for name, tag, body in re.findall(r"cat > \"\$WORK/([\w.-]+)\" <<'(\w+)'\n(.*?)\n\2\n", run_sh, re.S)]
    stdin_here += [(f"{rel} の 標準入力の {m.group(1)}（{run_sh.count(chr(10), 0, m.start()) + 1} 行）", m.group(1), m.group(2))
                   for m in re.finditer(r"\"\$PY_BIN\" - [^\n]*<<'(\w+)'[^\n]*\n(.*?)\n\1\n", run_sh, re.S)]
if not here or not stdin_here:
    print(f"NG tests/run.sh と部品（tests/run/）の埋め込みの script を拾えない（ファイルに書く形 {len(here)} 本・標準入力の形 {len(stdin_here)} 本。走査が壊れている）")
    sys.exit(1)
for name, _tag, body in here + stdin_here:
    # **平坦な部分一致で見ない。** `"reconfigure" not in body` で見ていたとき、実コードを消して
    # コメントに語だけ残す退行が通った（実測 2026-09-13）——**呼びの形まで見る**。
    # 同じ commit が stdout-shape.py で潰した `"def bullet" not in t` と同型の穴だった。
    if not re.search(r"^\s*_s\.reconfigure\(encoding=", body, re.M):
        bad.append(f"{name}: 標準出力の encoding を直す呼びが無い"
                   "（Windows の既定 cp1252 で、日本語を print した時点で落ちる。語がコメントに在るだけでは足りない）")


def fixes_encoding(tree):
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "reconfigure"
               and any(k.arg == "encoding" for k in n.keywords) for n in ast.walk(tree))


# **同じ置き場の部品に寄せた呼びも辿る。** そのファイルの ast だけを見ていたとき、検証器 4 本が同じ try/except の
# reconfigure を隣の record_common.py の 1 つの関数に寄せられず、4 つの写しを持った（2026-10-26、タスク 4bd6d4・4bd18a）。
# チェックが名乗るのは「encoding を直す呼びが在る」で、「そのファイルに綴られている」ではない。辿るのは 1 段だけ——
# 起動の口のファイルが、同じ置き場の .py（直に起動したスクリプトの置き場は sys.path に入る。検証器は自分でも足す）から import した関数を呼び、
# その関数の本体が reconfigure(encoding=…) を直に呼ぶ形。import しただけで呼ばない形と、`from … import *` で取り込んだ形は受けない
helpers = {}
def sibling_fixers(path):
    if path not in helpers:
        names = set()
        if path.is_file():
            try:
                names = {n.name for n in ast.walk(ast.parse(path.read_text(encoding="utf-8", errors="replace")))
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and fixes_encoding(n)}
            except SyntaxError:  # noqa: S110 構文の誤りは scripts/code-dirt.sh（ruff）が 1 件でも止めるので、ここでは読めないファイルを母数から外すだけ
                pass
        helpers[path] = names
    return helpers[path]


def calls_sibling_fixer(p, tree):
    names, mods = set(), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and not n.level:
            fixers = sibling_fixers(p.parent / f"{n.module}.py")
            names |= {(a.asname or a.name) for a in n.names if a.name in fixers}
        elif isinstance(n, ast.Import):
            for a in n.names:
                fixers = sibling_fixers(p.parent / f"{a.name}.py")
                if fixers:
                    mods[a.asname or a.name] = fixers
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id in names:
            return True
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.attr in mods.get(f.value.id, ()):
            return True
    return False


# **起動の口を持つ .py も書く側に入れる。** 埋め込みの script だけを見ていたとき、単体の入口（2026-12-06 に消した tests/mutate.py）が
# 日本語を print して windows-latest だけで落ちた（実測: 25d6338 以降の Windows の run すべて）。母数は
# `if __name__ == "__main__"` を持ち、print か sys.stdout / sys.stderr に触れるファイルと、その形を持たずに、頂の直下の def と class を除いた
# 頂の文の中で触れるファイル（import しても何かを書く物は、直に起動する台本と見る）。頂の main() の呼びから def の中で書く台本は数えない。
# __main__ の形を持たない物を数えていなかったとき、この検査自身（2026-12-08 に
# tests/run/ の台本から scripts/sub-encoding.py に移した）と scripts/doc-symbols.py が、reconfigure を消しても緑のままだった（タスク 51985d の
# 見直し）。呼びの形は ast で見る
def writes(nodes):
    return any((isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print")
               or (isinstance(n, ast.Attribute) and n.attr in ("stdout", "stderr") and getattr(n.value, "id", "") == "sys")
               for top in nodes for n in ast.walk(top))


entries = 0
via_helper = 0
for p in files:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:  # noqa: S112 構文の誤りは scripts/code-dirt.sh（ruff）が 1 件でも止めるので、ここでは読めないファイルを母数から外すだけ
        continue
    guarded = any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body)
    top = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    if not writes(tree.body if guarded else top):
        continue
    entries += 1
    if fixes_encoding(tree):
        continue
    if calls_sibling_fixer(p, tree):
        via_helper += 1
        continue
    bad.append(f"{p.relative_to(root).as_posix()}: 起動の口を持ち標準出力に書くのに、encoding を直す呼び（reconfigure）が無い"
               "（同じ置き場から import して呼ぶ関数の中にも無い）")
if not entries:
    print("NG 起動の口を持つ .py が 1 本も見つからない（走査が空回り）")
    sys.exit(1)
if bad:
    for b in bad:
        print(f"NG {b}")
    sys.exit(1)
print(f"SUB_ENCODING_OK（走査した呼び {calls} 件のうち文字で読む {textual} 件を突合／対象外 {calls - textual} 件: バイトで読むので既定コーデックに依らない"
      f"・{len(files)} ファイル・書く側 ファイルに書く形 {len(here)} 本・標準入力の形 {len(stdin_here)} 本と起動の口 {entries} 本〔うち同じ置き場の関数で直す {via_helper} 本〕）")
