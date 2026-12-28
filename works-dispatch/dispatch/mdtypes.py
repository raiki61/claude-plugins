"""--board の本文のパネルに渡す、Markdown を分けた物の形。作るのは mdview.outline と boardsnap（/text の答え）で、読むのはページ。

どれも実行時は普通の dict で、ここは型だけを持つ。ページの JS の側の型 templates/board/text-data.d.ts は、TextAnswer から scripts/js-types.sh が
作る（直し方と、型の部品を TYPE_CHECKING の下に置かない訳は taskcore/pagetypes の頭と同じ）。
"""

from __future__ import annotations

import typing

from taskcore.viewtypes import FileRef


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


class TextFile(FileRef):
    """/text が返すファイル 1 つ（タスクの本文か結果報告）。html は text を Markdown として描いた物、outline は見出しで分けられなければ None。"""

    text: str
    html: str
    outline: Outline | None


class TextAnswer(typing.TypedDict):
    """/text の答え。id は要求のタスク番号。"""

    id: str
    texts: list[TextFile]
