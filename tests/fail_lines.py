"""試験の出力の字から、落ちた物の名前を拾う部品（tests/land-check.py と tests/gh_runs.py が使う）。

unittest・pytest・tests/run.sh が落ちた試験を出す機械向けの口は無く、字しか無いので、赤の行の形はここの正規表現にだけ書く。
"""
from __future__ import annotations

import re

FAIL_LINE = re.compile(r"^  FAIL (.+?) — ", re.M)   # tests/run.sh の expect_output が出す赤の行（名前と食い違いの間に「 — 」）
ANY_FAIL = re.compile(r"^  FAIL ", re.M)   # 赤の行の全部（expect_output の外の検査は「 — 」を書かないことがある）
INNER = (re.compile(r"^(?:FAIL|ERROR): (\S+) \(([^)\s]+)\)", re.M),   # unittest の赤（名前と、モジュール.クラス。3.11 からはその後ろに .名前）
         re.compile(r"^(?:FAIL|ERROR): (\S+)$", re.M),                    # works-dispatch/dispatch/tests/parallel.py の赤（試験の id だけ）
         re.compile(r"^(?:FAILED|ERROR) (\S+::\S+)", re.M),             # pytest の -r の要約の行
         re.compile(r"^\s*FAIL (.+?) — ", re.M))                          # 中で回した別の台本（tests/run.sh の形）の赤の行


def inner_names(text: str) -> list[str]:
    """出力の字 text に在る、中で落ちたテストの名前（INNER の形）の並び。同じ名前は 1 つ。"""
    names: list[str] = []
    for i, pat in enumerate(INNER):
        for m in pat.finditer(text):
            n = m.group(1)
            if i == 0:   # 名前と（モジュール.クラス）の形
                n = m.group(2) if m.group(2).endswith("." + n) else "%s.%s" % (m.group(2), n)
            if n not in names:
                names.append(n)
    return names


def odd_fails(out: str) -> list[str]:
    """名前と食い違いの間に「 — 」の無い赤の行（ANY_FAIL に当たり FAIL_LINE に当たらない行）の、FAIL の後ろの字の並び。"""
    return [line[len("  FAIL "):].strip() for line in out.splitlines() if ANY_FAIL.match(line) and not FAIL_LINE.match(line)]
