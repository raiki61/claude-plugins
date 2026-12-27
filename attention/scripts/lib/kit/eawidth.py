"""東アジア幅で桁を数える物差し。全角の字を 2 桁、ほかを 1 桁に数える。

変更の枠の帯（changeframe）・変更ファイルの木（filetree）・絵の桁の検査（figure-check.py）が同じ物差しで数える
——物差しが違うと、枠の 60 桁と絵の 60 桁が揃わない。"""

from __future__ import annotations

import unicodedata

__all__ = ["width"]


def width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)
