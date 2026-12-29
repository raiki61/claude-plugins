"""Python の入口が、同じ置き場から import する部品をたどる。被覆の包含の測り（tests/py/coverage_proof.py）と、名前表の並べ直しの決まり
（tests/repo_rules.py）が使う。部品の名前を手で並べた一覧を持つと、入口から部品を分けるたびに、足し忘れた部品が黙って落ちる。"""
from __future__ import annotations

import modulefinder
import pathlib
import typing


class Finder(modulefinder.ModuleFinder):
    """標準の modulefinder は、__init__.py の無い置き場（名前空間パッケージ。プラグインの vendor/ など）の import で AttributeError で落ちるので、
    見つからなかった import（ModuleFinder が飛ばす物）に数える"""

    def find_module(self, name: str, path: str | None, parent: modulefinder.Module | None = None,
                    ) -> tuple[typing.IO[typing.Any] | None, str | None, tuple[str, str, int]]:
        try:
            return super().find_module(name, path, parent)
        except AttributeError as broken:
            raise ImportError(name) from broken


def sibling_modules(entry: pathlib.Path) -> set[pathlib.Path]:
    """entry（Python のファイル）と、それが同じ置き場から直にか間接に import するファイルのパスの集合"""
    finder = Finder(path=[str(entry.parent)])
    finder.run_script(str(entry))
    files = {pathlib.Path(at).resolve() for m in finder.modules.values() if (at := getattr(m, "__file__", None))}
    return {f for f in files if f.parent == entry.parent.resolve()}
