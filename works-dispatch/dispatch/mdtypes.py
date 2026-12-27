"""--board の本文のパネルに渡す、Markdown を分けた物の形。作るのは mdview.outline で、読むのはページ（boardsnap が JSON にして渡す）。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing


class HolderItem(typing.TypedDict):
    """担当者つきの箇条の 1 項目（中身の HTML と担当者の名前）。"""

    html: str
    holder: str | None


class Section(typing.TypedDict):
    """見出しで分けたセクション 1 つ。"""

    title: str
    plain: str
    level: int
    html: str
    size: int
    items: list[HolderItem] | None


class Outline(typing.TypedDict):
    """Markdown 1 枚の分け方。"""

    title: str
    front: str
    sections: list[Section]
