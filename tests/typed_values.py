"""試験の部品: None になりうる値から、在る値を取り出す。型の検査は TestCase.assertIsNotNone では「在る」と分からない。"""
from __future__ import annotations

import re
from typing import Optional, TypeVar

T = TypeVar("T")


def given(value: Optional[T]) -> T:
    """None でないことを確かめた値"""
    assert value is not None, "値が無い"
    return value


def found(pattern: str, text: str, flags: int = 0) -> re.Match[str]:
    """pattern が text に当たったこと"""
    hit = re.search(pattern, text, flags)
    assert hit, f"当たる所が無い: {pattern}"
    return hit
