"""attention が描く 1 枚の HTML のページの、置き場と書き方の共通の決まり。/catchup が使う。

- 置き場: ~/.cache/attention/<コマンド>/ の下（cache_dir）。VS Code で開く拡張（attention/vscode-opener/）は
  ~/.cache/attention/ の下の .html だけを開くので、ページはここの下に書く。
- 材料の JSON は <script type="application/json"> に埋める（script_json）。
- file 名と <title> に使う字への直し（safe_name）。
"""

from __future__ import annotations

import json
import os
import pathlib
import re


def cache_dir(command: str, home: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """コマンドのページの置き場 ~/.cache/attention/<command>。フォーカスを取らずに開く拡張との受け渡し（vscode_opener）も
    "opener" の名でここを使う。"""
    return pathlib.Path(home or pathlib.Path.home()) / ".cache" / "attention" / command


def safe_name(s: str) -> str:
    """英数字と . _ - 以外の並びを _ 1 つにし、頭と末尾の _ を外す。全部外れたら "_"。"""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "_"


def script_json(obj: object) -> str:
    """<script type="application/json"> に埋める JSON。`<` を全部 \\u003c にする——`</script>` や `<!--` で
    script の中身が閉じない（JSON の構文に `<` はないので、文字列の中だけが変わる）。"""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")
