"""東アジア幅で桁を数える物差し。全角の字を 2 桁、ほかを 1 桁に数える。

変更の枠の帯（changeframe）と変更ファイルの木（filetree）が同じ物差しで数える。"""

from __future__ import annotations

import unicodedata

__all__ = ["width"]


def width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)
