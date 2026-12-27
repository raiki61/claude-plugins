"""読むだけで、Python が 3.11 より古ければ ImportError を出す。フックの入口が、頭の import のうち一番先に読む。

設定と会社の形を読む部品は tomllib（3.11 から）を使うが、フックは起動を軽くするため、それを使うときに読む。頭で確かめないと、古い Python では
途中まで動いてから落ちる。
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    raise ImportError("No module named 'tomllib'")
