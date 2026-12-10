#!/usr/bin/env python3
"""attention/scripts/my-turn-prep.py を、一時の git リポジトリと偽の gh で動かして確かめる。

GitHub に触れない。gh は一時の場所の bin/ に置いた偽物（PATH の先頭）。git だけ本物で、
origin は一時の bare リポジトリ。cwd はこのリポジトリではなく一時の作業場を渡す（本体に git を打たない）。
ケース名を引数で選び、通れば `<名前>_OK` を出す。知らない名前は「使い方」で落ちる。

ケースは役目ごとの部品（tests/my_turn_prep_*.py）に在り、ここはケースの表と、引数の名前のケースを回す入口。長いケースは、
段ごとの関数を順に回す（段から後ろの段へ渡す値は types.SimpleNamespace に載せる）。"""

import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from my_turn_prep_checks import case_diff, case_stops  # noqa: E402
from my_turn_prep_sync import case_rewritten_base, case_sync  # noqa: E402

CASES = {"stops": case_stops, "diff": case_diff, "sync": case_sync, "rewritten-base": case_rewritten_base}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        print("使い方: my-turn-prep-case.py <%s>" % "|".join(CASES))
        sys.exit(1)
    CASES[sys.argv[1]]()
    print(sys.argv[1].upper().replace("-", "_") + "_OK")
