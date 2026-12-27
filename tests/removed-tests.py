#!/usr/bin/env python3
"""ブランチが消した試験の一覧を出す。止めない（終わりの値はいつも 0）——消したことを見えるようにするだけ。

試験の件数の定数（tests/run.sh の EXPECTED_CHECKS・pytest の置き場の EXPECTED_ITEMS など）で「試験が消えた」を止める形は
2026-11-18 にやめた（持ち主の決め。docs/reform/ledger.md）。消した本人が同じ commit で数を下げれば通るので、わざと消した試験は
止められず、試験を足すたびの数の直しと、並行の部署どうしの衝突だけが残った。代わりに、消えた試験を名前で並べて人と照合役に見せる。

比べるのは、origin/main との分かれ目（git merge-base）の版と、今の作業ツリー（commit していない変更も入る）。見るのは分かれ目から
変わった .py と .sh だけ:
- .py は def test_*（pytest・unittest）
- .sh は expect_output の 3 つ目の引数と expect_exit の 2 つ目の引数（検査の説明。ルートの tests/run.sh の形）。行末のバックスラッシュで
  折り返した行はつないでから、shell と同じ引用の規則（shlex）で引数に分ける
ファイルの中で消えた名前のうち、変わったほかのファイルに新しく現れた名前は、移しただけと見なして出さない。.py では、新しく現れた
文字列（表の行の説明）と、docstring の行も名前に数える——台本の検査を pytest へ移すときは、説明の字をそのまま表か docstring に写す。
説明を書き換えた検査は、消えた側に出る（書き換えたのか消したのかは、読む人が差分で見分ける）。
見ないもの: 台本の中の check の 1 件・parametrize の 1 行（名前の単位でなく、行の単位の消し方は差分で読む）。
移したと見なすのは名前だけで決めるので、変わったほかのファイルが同じ名前の試験を足すと、消えた側に出ない。

使い方: python3 tests/removed-tests.py [<分かれ目の rev>]   （rev の既定は origin/main との分かれ目）
読む人: main へ入れるゲート（scripts/light-check.sh が回す）・結果報告の前の部署（一覧を要約の決め手に書く。ルートの CLAUDE.md の「試験」）
"""
from __future__ import annotations

import ast
import itertools
import pathlib
import re
import shlex
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY_TEST = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(", re.M)
SH_ARG = {"expect_output": 3, "expect_exit": 2}   # 検査の説明が何番目の語か（0 番目は関数の名前）


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")


def sh_name(line: str) -> str | None:
    """シェルの 1 行が検査（SH_ARG の関数の呼び）なら、その説明。検査の行でなければ None"""
    head = line.split(None, 1)
    if not head or head[0] not in SH_ARG:
        return None
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    try:   # 要る語の数だけ読む——説明より後の引数は次の行へ続く引用（python3 -c "…" など）でもよい
        words = list(itertools.islice(lex, SH_ARG[head[0]] + 1))
    except ValueError:   # 説明までの引用が閉じない行は試験の行でない
        return None
    if len(words) <= SH_ARG[head[0]]:
        return None
    return words[-1].replace("\\$", "$").replace("\\`", "`")   # 二重引用の中の \$ と \` は、シェルが字の $ と ` にする（shlex は \ を残す）


def names(path: str, text: str) -> set[str]:
    """ファイルの本文から試験の名前の集合を取る（形の分からないファイルは空）"""
    if path.endswith(".py"):
        return set(PY_TEST.findall(text))
    if path.endswith(".sh"):
        return {n for line in re.sub(r"\\\r?\n", " ", text).splitlines() if (n := sh_name(line)) is not None}
    return set()


def mentions(path: str, text: str) -> set[str]:
    """移した先として見る名前: 試験の名前と、.py では文字列の定数とその行（docstring の 1 行も）"""
    found = names(path, text)
    try:
        tree = ast.parse(text if path.endswith(".py") else "")
    except SyntaxError:   # 書きかけの .py。名前だけで比べる
        return found
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found |= {node.value, *(line.strip() for line in node.value.splitlines())}
    return found


def removed(base: str) -> list[tuple[str, str]]:
    """[(パス, 名前)]。base の版にあって今の作業ツリーで消えた試験（移しただけの物を除く）"""
    diff = git("diff", "--name-only", "--no-renames", base, "--", "*.py", "*.sh")
    if diff.returncode != 0:
        raise RuntimeError(diff.stderr.strip())
    gone: set[tuple[str, str]] = set()
    moved_in: set[str] = set()
    for path in diff.stdout.splitlines():
        shown, now = git("show", f"{base}:{path}"), ROOT / path
        old = shown.stdout if shown.returncode == 0 else ""
        new = now.read_text(encoding="utf-8", errors="replace") if now.is_file() else ""
        gone |= {(path, name) for name in names(path, old) - names(path, new)}
        moved_in |= mentions(path, new) - mentions(path, old)
    return sorted((path, name) for path, name in gone if name not in moved_in)


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("使い方: python3 tests/removed-tests.py [<分かれ目の rev>]")
        return 0
    if argv:
        base = argv[0]
    else:
        mb = git("merge-base", "HEAD", "origin/main")
        if mb.returncode != 0:
            print("removed-tests: origin/main との分かれ目が取れないので、消えた試験を数えなかった（" + mb.stderr.strip() + "）")
            return 0
        base = mb.stdout.strip()
    try:
        gone = removed(base)
    except RuntimeError as e:
        print(f"removed-tests: {base} との差分が取れないので、消えた試験を数えなかった（{e}）")
        return 0
    if not gone:
        print(f"removed-tests: 消えた試験は無い（{base[:7]} から）")
        return 0
    print(f"removed-tests: 消えた試験 {len(gone)} 件（{base[:7]} から。止めない——意図どおりなら、結果報告の決め手に一覧を書く）:")
    for path, name in gone:
        print(f"  {path}: {name}")
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
