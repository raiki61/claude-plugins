"""ルートの tests/run.sh を、bash が読むとおりの 1 本の台本の行として読む部品。

tests/run.sh は検査の本体を tests/run/ の部品（NN-<名前>.sh）に置き、`# >>> parts` と `# <<< parts` の印の間の loop で、
名前の順に同じシェルで source する（決まりは tests/layout.md）。台本の本文を読むツール（セクションを抜き出して回す tests/py/coverage_proof.py
など）が tests/run.sh だけを読むと、頭の部分しか見えずに黙って何も見ないので、ここで印の間を部品の本文に置き換える。部品が在るのに印が無ければ止める（部品をどこに置くか分からない）。
"""
from __future__ import annotations

import pathlib

BEGIN, END = "# >>> parts", "# <<< parts"


def parts(root: str | pathlib.Path) -> list[pathlib.Path]:
    """部品のパスの並び（tests/run.sh が source する順。名前の字の並び）"""
    return sorted((pathlib.Path(root) / "tests" / "run").glob("*.sh"))


def script_lines(root: str | pathlib.Path) -> list[str]:
    """tests/run.sh の行のうち、印の間（部品を読む loop）を部品の本文の行に置き換えた並び"""
    lines = (pathlib.Path(root) / "tests" / "run.sh").read_text(encoding="utf-8").splitlines()
    found = parts(root)
    if BEGIN not in lines and not found:
        return lines   # 部品を持たない台本（試験が一時の置き場に書く小さな tests/run.sh）
    a = lines.index(BEGIN) if BEGIN in lines else None
    if a is None or END not in lines[a:]:
        raise SystemExit(f"tests/run.sh に部品を読む印 {BEGIN} … {END} がこの順で無い——台本の読み方を変えたら、tests/run_parts.py も直せ")
    b = lines.index(END, a)
    return lines[:a] + [line for p in found for line in p.read_text(encoding="utf-8").splitlines()] + lines[b + 1:]
