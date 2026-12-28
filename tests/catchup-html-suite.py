#!/usr/bin/env python3
"""attention/scripts/lib/catchup_html.py（/catchup の報告を 1 枚の HTML に描く部品）と、catchup.py の
--render・HTML の材料の規則を固定する。GitHub にも git にも VS Code にも触らない。

固定するのは: AI のフィールドの検査（直す所を日本語で 1 件 1 行）、雛形への差し込み（`</script>` で閉じない）、
置き場と index の組み直し（頭の行だけを読む・消えたページは落とす・新しい順）、差分の抜粋、
VS Code の socket の選び方（新しい順・生きているものだけ・全部で開く・0 で開かない・紐付けが無ければ添える）、Machine の設定の
足し方（他の key を消さない・控えを置く・注記の有る file は注記を残して差し込み、別の値の有る key は書かない）、PR の材料のターンと止めているもの、
雛形の作り（発言の Markdown を固定した版で描き生の HTML を描かない・ターンの動きは会話の流れの形・持ち主の値が無い）。

試験は役目ごとの部品（tests/catchup_html_*.py）に在り、ここは部品を読んで unittest に渡す入口。
試す 2 本の読み込みと材料を作る関数は catchup_html_fixtures に在る。
"""

import importlib
import sys
import unittest
from typing import Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

PARTS = ("catchup_html_page", "catchup_html_settings", "catchup_html_shapes", "catchup_html_wiring")


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: Optional[str]) -> unittest.TestSuite:
    """unittest の load_tests の決まり（https://docs.python.org/3/library/unittest.html#load-tests-protocol ）で、部品の試験を足す。"""
    for name in PARTS:
        tests.addTests(loader.loadTestsFromModule(importlib.import_module(name)))
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=1)
