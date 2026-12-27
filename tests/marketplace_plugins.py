"""marketplace.json と、そこに載る、このリポジトリの中のプラグインを読む試験の部品（skill-body-case.py・skill-descriptions-case.py・
python-launch-case.py・plugin-validate.py）。"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import typing
from collections.abc import Iterable, Iterator, Mapping

__all__ = ["Entry", "Market", "Plugin", "local_plugins", "read_market"]


@dataclasses.dataclass(frozen=True)
class Entry:
    """marketplace.json の plugins の項目 1 つ。"""

    name: str
    folder: str | None      # このリポジトリの中のフォルダ（相対パスの source）。ほかのリポジトリを指す項目（source が github などの object）は None
    held: tuple[str, ...]   # 項目が自分で持つ、plugin.json に書くはずのフィールド（description・version）の名前

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> Entry:
        source = raw.get("source")
        if not isinstance(source, (str, dict)):   # 黙ってほかのリポジトリの物と数えると、検査がこの項目を見ずに緑になる
            raise ValueError(f"marketplace.json の項目 {raw['name']} の source が、相対パスでも object でもない: {source!r}")
        return cls(raw["name"], source if isinstance(source, str) else None, tuple(k for k in ("description", "version") if k in raw))


@dataclasses.dataclass(frozen=True)
class Market:
    """marketplace.json の中身。name と owner は、無ければ ""（欠けは公式の検査が見る）。"""

    name: str
    owner: str   # owner.name
    entries: tuple[Entry, ...]


def read_market(root: pathlib.Path) -> Market:
    raw = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    return Market(raw.get("name") or "", (raw.get("owner") or {}).get("name") or "", tuple(Entry.of(p) for p in raw["plugins"]))


class Plugin(typing.NamedTuple):
    name: str
    src: pathlib.Path        # プラグインのルート
    manifest: pathlib.Path   # plugin.json の置き場（無いこともある）
    declared: dict[str, typing.Any]   # plugin.json の中身（無ければ {}）

    def moved(self, keys: Iterable[str]) -> list[str]:
        """plugin.json が置き場 keys のどれかを変えていれば、その食い違いの文 1 つの list。変えた置き場は走査が見ないので、黙って
        チェックの外に出さずに落とす。hooks は路の文字列のときだけ置き場の変更（object なら直に書いたフック）"""
        custom = [k for k in keys if k in self.declared and not (k == "hooks" and isinstance(self.declared[k], dict))]
        return [f"{self.name}: plugin.json が置き場（{', '.join(custom)}）を変えている。このチェックの走査も合わせて直す"] if custom else []


def local_plugins(root: pathlib.Path) -> Iterator[Plugin]:
    """root の marketplace.json の、source が相対パスのプラグインを順に返す。ほかのリポジトリを指す項目（arsenal）は、そのリポジトリが
    見る（docs/standards/plugin-manifest.md の決まり 6）"""
    for entry in read_market(root).entries:
        if entry.folder is not None:
            src = root / entry.folder
            manifest = src / ".claude-plugin" / "plugin.json"
            yield Plugin(entry.name, src, manifest, json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {})
