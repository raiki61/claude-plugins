#!/usr/bin/env python3
"""子の出力を文字で読む呼びが encoding を明示しているか、日本語を出す入口と台本に埋めた Python が標準出力の encoding を直しているかを見る。

Windows の既定は cp1252（日本語 Windows なら cp932）で、このリポジトリの子プロセスはほぼ日本語を出す——`text=True` だけ付けると
UnicodeDecodeError で落ち、標準出力を直さずに日本語を print すると UnicodeEncodeError で落ちる。同じ欠陥をこのリポジトリは既に 2 度直しており
（出力ストリームの reconfigure、検査の subprocess）、3 度目を新しいチェック自身がやった（実測 2026-09-13: 足した doc-cli.py が
windows-latest だけで落ちた。知識はリポジトリに在ったのに、新しい場所に適用されなかった）。母数を機械で持つ。
バイトで読む呼び（text= を付けない）は対象外——復号が起きないので既定コーデックに依らない。

回すのは 2 か所: 軽い検査（scripts/light-check.sh。--land のゲートと main への push の前のフック）と、main に入った後の CI（照合の腕ごとの
見本の表と一緒に tests/py/test_repo_code.py が回す）。試験を走らせず、ast で木を読むだけで
約 3 秒（2026-12-08 の実測で 2.6 秒）。2026-12-08 まではその部品の中の台本で、main に入った後の CI でしか回らず、入口を足した部署が気づかないまま
main を赤にした（run 47997376795。57db0d5d と 39cc4b33 が足した 2 件。タスク 9fc694）ので、軽い検査でも回せるよう移した。
引数はリポジトリのルート（無ければこのファイルの 1 つ上）。終わりの値: 0 は緑、1 は赤。
"""
import ast
import dataclasses
import functools
import pathlib
import re
import sys
from collections.abc import Collection, Iterable, Mapping

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# **構文は ast で見る。** 自作の正規表現で `subprocess.…(…)` を拾っていたとき、括弧の入れ子を 1 段しか
# 許さず、`str(pathlib.Path(x).resolve())` を含む呼びが母数から静かに落ちた（実測 2026-09-13:
# AST で 68 件・正規表現で 67 件。落ちた 1 件は graphloops/tests/simulate.py の `Run.cmd` で、
# **チェックが防ぐと名乗った当の事故（台本の全 engine 呼びを通す 1 行）が母数の外**だった）。
# 名前表の並べ直しの検査（tests/py/test_repo_code.py）は同種の走査を ast で解いている——定番解はこの中に在った。
RUNNERS = ("run", "check_output", "Popen")

Trees = Mapping[pathlib.Path, ast.Module]   # 見るファイルの構文木
Scripts = list[tuple[str, str]]             # 埋めた script の (置き場, 本文)


class EmptyScan(Exception):
    """母数が 0 件で、検査が何も測っていない（走査が空回りしている）。"""


# ---- 読むファイル ----

# **区切りは `/` に正規化する。** `str(p)` は Windows で `\\` になるので `".git/" in str(p)` が
# 一致せず、除外したはずの .git の中まで走査に入る（実測 2026-09-14: 同じ形が ratchet.py で
# windows-latest だけ赤くした。除外が効かない側は静かに母数が広がるので、緑のまま気づかない）
def skipped(path: pathlib.Path, root: pathlib.Path) -> bool:
    parts = path.relative_to(root).parts
    return ".git" in parts or "node_modules" in parts


def parse(path: pathlib.Path) -> ast.Module | None:
    """Python のファイルの構文木。構文の誤りは scripts/code-dirt.sh（ruff）が 1 件でも止めるので、ここでは None にして母数から外すだけ。"""
    try:
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None


# ---- 読む側: 子の出力を文字で読む呼び ----

@dataclasses.dataclass
class Calls:
    """子を起動する呼びの数え。**母数と当たりの差を印字する。** 呼びの総数だけを出していたので、そのうち何件が
    この不変条件の当たる面（文字で読む呼び）かが緑の顔からは見えなかった"""
    total: int = 0
    textual: int = 0


# **module の綴りを決め打ちしない。** `mod != "subprocess"` で見ていたとき、
# `import subprocess as sp` → `sp.run(...)` が母数から静かに落ちた（実測 2026-09-14: 修正を
# 残したまま破りに行って見つけた——チェックが名乗るのは「子の出力を文字で読む呼び」であって
# 「subprocess と綴られた呼び」ではない）。import の別名を先に集める
def subprocess_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """(subprocess を指す module の名の集まり, 直に import した起動の関数の名の集まり)。"""
    mods: set[str] = set()
    funcs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {(a.asname or a.name) for a in node.names if a.name == "subprocess"}
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            funcs |= {(a.asname or a.name) for a in node.names if a.name in RUNNERS}
    return mods, funcs


def starts_child(func: ast.expr, mods: Collection[str], funcs: Collection[str]) -> bool:
    """呼ばれた物（Call の func）が、子を起動する関数か。"""
    if isinstance(func, ast.Attribute):
        return func.attr in RUNNERS and getattr(func.value, "id", "") in mods
    return isinstance(func, ast.Name) and func.id in funcs


def child_calls(tree: ast.Module) -> list[ast.Call]:
    mods, funcs = subprocess_names(tree)
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and starts_child(n.func, mods, funcs)]


def reads_text(keywords: Mapping[str, ast.expr]) -> bool:
    return any(isinstance(v := keywords.get(a), ast.Constant) and v.value is True for a in ("text", "universal_newlines"))


def check_reading(root: pathlib.Path, trees: Trees) -> tuple[Calls, list[str]]:
    """(呼びの数え, 違反の行の並び)。"""
    calls = Calls()
    bad: list[str] = []
    for path, tree in trees.items():
        for call in child_calls(tree):
            calls.total += 1
            keywords = {k.arg: k.value for k in call.keywords if k.arg}
            if not reads_text(keywords):
                continue
            calls.textual += 1
            if "encoding" not in keywords:
                bad.append(f"{path.relative_to(root)}:{call.lineno}: 子の出力を文字で読むのに encoding が無い（Windows の既定 cp1252 で日本語が落ちる）")
    if not calls.total:
        raise EmptyScan("subprocess の呼びが 1 件も見つからない（走査が空回り）")
    return calls, bad


# ---- 書く側 1: tests/run.sh と部品に埋めた script ----

# **書く側も見る。** 読む側だけを見ていたので、今日足したチェック 4 本が「合格の行に日本語を print する」
# ところで windows-latest だけ落ちた（実測 2026-09-13）——**チェックの名乗り（encoding を明示している）が、
# 測る面（読む側だけ）より広かった**。埋め込みの script は自分で標準出力を直せるので、そこを要求する。
# **母数は tests/run.sh のヒアドキュメントの 2 つの形**——ファイルに書く形（cat > "$WORK/<名前>" <<'<印>'）と、標準入力で
# 渡す形（"$PY_BIN" - <引数> <<'<印>'）。前者だけを数えていたとき、後者の 1 本（ENTRY_SURFACE_OK）が日本語の合格行を
# print して windows-latest だけで落ちた（実測 2026-09-26、run 36206449136）。`"$PY_BIN" -c` の 1 行形は数えない——
# 合格の出力は ASCII か、PYTHONIOENCODING=utf-8 を前置した呼びだけで、日本語を stdout に出す形はここに来ない。
# tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、tests/run.sh と部品を 1 本ずつ見る
# （heredoc はファイルをまたがない。tests/run.sh だけを見ると、部品の埋め込みの script が黙って母数から落ちる）
def embedded_scripts(root: pathlib.Path) -> tuple[Scripts, Scripts]:
    """(ファイルに書く形の [(置き場, 本文)], 標準入力の形の [(置き場, 本文)])。"""
    written: Scripts = []
    piped: Scripts = []
    for sh in [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))]:
        rel, text = sh.relative_to(root).as_posix(), sh.read_text(encoding="utf-8")
        written += [(f"{rel} の {m.group(1)}", m.group(3))
                    for m in re.finditer(r"cat > \"\$WORK/([\w.-]+)\" <<'(\w+)'\n(.*?)\n\2\n", text, re.S)]
        piped += [(f"{rel} の 標準入力の {m.group(1)}（{text.count(chr(10), 0, m.start()) + 1} 行）", m.group(2))
                  for m in re.finditer(r"\"\$PY_BIN\" - [^\n]*<<'(\w+)'[^\n]*\n(.*?)\n\1\n", text, re.S)]
    if not written or not piped:
        raise EmptyScan(f"tests/run.sh と部品（tests/run/）の埋め込みの script を拾えない（ファイルに書く形 {len(written)} 本・標準入力の形 {len(piped)} 本。走査が壊れている）")
    return written, piped


# **平坦な部分一致で見ない。** `"reconfigure" not in body` で見ていたとき、実コードを消して
# コメントに語だけ残す退行が通った（実測 2026-09-13）——**呼びの形まで見る**。
# 同じ commit が stdout-shape.py で潰した `"def bullet" not in t` と同型の穴だった。
def check_embedded(scripts: Scripts) -> list[str]:
    """埋めた script のうち、標準出力の encoding を直す呼びの無い物の行の並び。"""
    return [f"{name}: 標準出力の encoding を直す呼びが無い"
            "（Windows の既定 cp1252 で、日本語を print した時点で落ちる。語がコメントに在るだけでは足りない）"
            for name, body in scripts if not re.search(r"^\s*_s\.reconfigure\(encoding=", body, re.M)]


# ---- 書く側 2: 起動の口を持つ .py ----

def fixes_encoding(tree: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "reconfigure"
               and any(k.arg == "encoding" for k in n.keywords) for n in ast.walk(tree))


# **同じ置き場の部品に寄せた呼びも辿る。** そのファイルの ast だけを見ていたとき、検証器 4 本が同じ try/except の
# reconfigure を隣の record_common.py の 1 つの関数に寄せられず、4 つの写しを持った（2026-10-26、タスク 4bd6d4・4bd18a）。
# チェックが名乗るのは「encoding を直す呼びが在る」で、「そのファイルに綴られている」ではない。辿るのは 1 段だけ——
# 起動の口のファイルが、同じ置き場の .py（直に起動したスクリプトの置き場は sys.path に入る。検証器は自分でも足す）から import した関数を呼び、
# その関数の本体が reconfigure(encoding=…) を直に呼ぶ形。import しただけで呼ばない形と、`from … import *` で取り込んだ形は受けない
@functools.cache
def sibling_fixers(path: pathlib.Path) -> set[str]:
    """部品のファイルの、encoding を直す関数の名の集まり（ファイルが無いか読めなければ空）。"""
    tree = parse(path) if path.is_file() else None
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and fixes_encoding(n)} if tree else set()


def imported_fixers(folder: pathlib.Path, tree: ast.Module) -> tuple[set[str], dict[str, set[str]]]:
    """同じ置き場から import した、encoding を直す関数。(名で呼ぶ物の集まり, {module の名: 関数の名の集まり})。"""
    names: set[str] = set()
    mods: dict[str, set[str]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and not n.level:
            fixers = sibling_fixers(folder / f"{n.module}.py")
            names |= {(a.asname or a.name) for a in n.names if a.name in fixers}
        elif isinstance(n, ast.Import):
            mods.update({a.asname or a.name: fixers for a in n.names if (fixers := sibling_fixers(folder / f"{a.name}.py"))})
    return names, mods


def calls_sibling_fixer(folder: pathlib.Path, tree: ast.Module) -> bool:
    names, mods = imported_fixers(folder, tree)
    called = [n.func for n in ast.walk(tree) if isinstance(n, ast.Call)]
    return any((isinstance(f, ast.Name) and f.id in names)
               or (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.attr in mods.get(f.value.id, ()))
               for f in called)


def writes(nodes: Iterable[ast.stmt]) -> bool:
    return any((isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print")
               or (isinstance(n, ast.Attribute) and n.attr in ("stdout", "stderr") and getattr(n.value, "id", "") == "sys")
               for top in nodes for n in ast.walk(top))


# **起動の口を持つ .py も書く側に入れる。** 埋め込みの script だけを見ていたとき、単体の入口（2026-12-06 に消した tests/mutate.py）が
# 日本語を print して windows-latest だけで落ちた（実測: 25d6338 以降の Windows の run すべて）。母数は
# `if __name__ == "__main__"` を持ち、print か sys.stdout / sys.stderr に触れるファイルと、その形を持たずに、頂の直下の def と class を除いた
# 頂の文の中で触れるファイル（import しても何かを書く物は、直に起動する台本と見る）。頂の main() の呼びから def の中で書く台本は数えない。
# __main__ の形を持たない物を数えていなかったとき、この検査自身（2026-12-08 に
# tests/run/ の台本から scripts/sub-encoding.py に移した）と scripts/doc-symbols.py が、reconfigure を消しても緑のままだった（タスク 51985d の
# 見直し）。呼びの形は ast で見る
def is_writing_entry(tree: ast.Module) -> bool:
    guarded = any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body)
    top = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    return writes(tree.body if guarded else top)


def check_entries(root: pathlib.Path, trees: Trees) -> tuple[int, int, list[str]]:
    """(起動の口の数, そのうち同じ置き場の関数で直す数, 違反の行の並び)。"""
    entries = {p: t for p, t in trees.items() if is_writing_entry(t)}
    if not entries:
        raise EmptyScan("起動の口を持つ .py が 1 本も見つからない（走査が空回り）")
    indirect = {p: t for p, t in entries.items() if not fixes_encoding(t)}
    unfixed = [p for p, t in indirect.items() if not calls_sibling_fixer(p.parent, t)]
    return len(entries), len(indirect) - len(unfixed), [
        f"{p.relative_to(root).as_posix()}: 起動の口を持ち標準出力に書くのに、encoding を直す呼び（reconfigure）が無い"
        "（同じ置き場から import して呼ぶ関数の中にも無い）" for p in unfixed]


def check(root: pathlib.Path) -> tuple[list[str], str]:
    """(違反の行の並び, 合格の行)。母数が 0 件なら EmptyScan。"""
    files = [p for p in root.rglob("*.py") if not skipped(p, root)]
    if not files:
        raise EmptyScan("走査対象が 0 件（母数が取れていない）")
    trees = {p: tree for p in files if (tree := parse(p)) is not None}
    calls, bad_calls = check_reading(root, trees)
    written, piped = embedded_scripts(root)
    entries, via_helper, bad_entries = check_entries(root, trees)
    ok = (f"SUB_ENCODING_OK（走査した呼び {calls.total} 件のうち文字で読む {calls.textual} 件を突合／対象外 {calls.total - calls.textual} 件: バイトで読むので既定コーデックに依らない"
          f"・{len(files)} ファイル・書く側 ファイルに書く形 {len(written)} 本・標準入力の形 {len(piped)} 本と起動の口 {entries} 本〔うち同じ置き場の関数で直す {via_helper} 本〕）")
    return bad_calls + check_embedded(written + piped) + bad_entries, ok


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parent.parent
    try:
        bad, ok = check(root)
    except EmptyScan as e:
        bad = [str(e)]
    if bad:
        print("\n".join(f"NG {b}" for b in bad))
        return 1
    print(ok)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
