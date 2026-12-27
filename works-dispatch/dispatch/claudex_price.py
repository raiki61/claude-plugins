"""モデルごとの、キャッシュの書き込みと読みの値段（ふつうの入力の値段への倍率）。待ち受けが keepalive を続けて送る本数の上限を、借りるか
買うかの部品（rent-or-buy）が答えないときに計算するのに使う。額は部品が持ち、ここは倍率だけを持つ。

出どころは https://platform.claude.com/docs/en/about-claude/pricing の「Model pricing」の表と注、「Prompt caching」の倍率の表
（2026-12-22 に読んだ）。部品の値段表の写し（rent-or-buy/prompt_cache/snapshot.json）と食い違えば試験（tests/test_rentx.py）が落ちる。
"""

from __future__ import annotations

import re

CACHE_WRITE_RATE = {300: 1.25, 3600: 2.0}   # 寿命の秒 → 倍率
# 0.1 倍のモデルも省かずに並べる（省くと、書き足し忘れたモデルと見分けられない）
CACHE_READ_RATES = {f"claude-{name}": rate for rate, names in (
    (0.025, "fable-5-2 mythos-5-2 fable-5-1 mythos-5-1"),
    (0.05, "opus-5-6 sonnet-5-6 opus-5-5 sonnet-5-5"),
    (0.1, "fable-5 mythos-5 mythos-preview opus-5 opus-4-8 opus-4-7 opus-4-6 opus-4-5 sonnet-5 sonnet-4-6 sonnet-4-5 haiku-5-5 haiku-4-5"),
) for name in names.split()}
# 倍率の分からないモデルに当てる値。表の中で一番高い読みなので、送る本数が少ない側に倒れる
CACHE_READ_RATE = max(CACHE_READ_RATES.values())
_TAIL = re.compile(r"(-\d{8})?(-v\d+(:\d+)?)?(\[[^\]]*\])?$")   # モデルの名前の後ろに付く日付・版（-v1:0）・文脈の長さの印（[1m]）


def read_rate(model: str | None) -> float | None:
    """そのモデルのキャッシュの読みの値段の、入力の値段への倍率。後ろの日付・版・[1m] を除いた名前が表に無ければ None（名前の頭が同じだけの別の
    モデルの値段を当てない。呼ぶ側は CACHE_READ_RATE で計算し、知らないモデルだったことを残す）。"""
    return CACHE_READ_RATES.get(_TAIL.sub("", model or "", count=1))
