#!/usr/bin/env python3
"""catchup.py の判定を、GitHub に触らず固定の材料で回す。

テストに載せるのは「材料 → 出力」の規則だけ。取得（gh / GraphQL）は対象外で、ここで
モックしても検査になるのは自分で書いたモックの方になる。

ケースは役目ごとの部品（tests/catchup_case_*.py）に在り、ここは部品を読んでケースの表を組み、引数の名前のケースを回す入口。
材料を作る関数とケースの表は catchup_case_fixtures に在る。"""

import importlib
import sys

# Windows では stdio が locale 既定の code page になり(GitHub Actions windows-latest で
# cp1252 を実測。日本語 Windows なら cp932)、日本語の出力が UnicodeEncodeError で落ちる。
# 報告そのものが日本語なので、落ちるとツールが丸ごと使えない。UTF-8 に固定する
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from catchup_case_fixtures import CASES  # noqa: E402

PARTS = ("catchup_case_turns", "catchup_case_threads", "catchup_case_branch", "catchup_case_since")   # 読むとケースを CASES に載せる
for _name in PARTS:
    importlib.import_module(_name)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        sys.exit("使い方: catchup-case.py <" + "|".join(CASES) + ">")
    print(CASES[sys.argv[1]]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
