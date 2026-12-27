#!/usr/bin/env python3
"""whose-turn.py の判定規則を pin する回帰テスト。GitHub には触らず固定の材料で回す。

規則は whose-turn.py 冒頭の定義が正本で、ここは 1 行ずつそれを入力で叩く。
実データには出ない値（未知のチェック結論、退会済みユーザー、Team 宛の依頼）も含める——
こういう値は「出ないから」で落としやすく、落ちた先が黙って消える方向なので。

試験は役目ごとの部品（tests/whose_turn_suite_*.py）に在り、ここは部品を読んで unittest に渡す入口。
材料を作る関数と、固定の材料で報告を出す関数は whose_turn_suite_fixtures に在る。
"""

import importlib
import sys
import unittest
from typing import Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

PARTS = ("whose_turn_suite_balls", "whose_turn_suite_facts", "whose_turn_suite_threads", "whose_turn_suite_output")


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: Optional[str]) -> unittest.TestSuite:
    """unittest の load_tests の決まり（https://docs.python.org/3/library/unittest.html#load-tests-protocol ）で、部品の試験を足す。"""
    for name in PARTS:
        tests.addTests(loader.loadTestsFromModule(importlib.import_module(name)))
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=1)
