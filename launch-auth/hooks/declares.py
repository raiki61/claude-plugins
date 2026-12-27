"""ツールの宣言を読む: どのプログラムのどのファイルが、認証を足す起動スクリプトか。

宣言は、ツールの側の plugin.json の metadata の launchers（{"program", "script"} の並び。script はルートからの path）。字の形を確かめるのは
ここの 1 か所だけで、使う側は Launcher（字 2 つの組）を受ける。
"""

from __future__ import annotations

import os
import pathlib
import re
import typing

import kit
from vendor import claude_auth

if typing.TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = ["Launcher", "declared", "installed"]

DECLARE = "launchers"   # 宣言のキー
MANIFEST = (".claude-plugin", "plugin.json")
INSTALLED = ("plugins", "installed_plugins.json")   # 設定のフォルダの下の、入れたプラグインの一覧（Claude Code が書く）
PROGRAM = re.compile(r"[\w.+-]+")   # 中継の名前にしてよい字（/ を含まない素の名前。宣言の program がこれでなければ中継を置かない）


class Launcher(typing.NamedTuple):
    """宣言 1 つ: 起動するプログラムの名前と、ツールのルートから見た起動スクリプトの path。"""
    program: str
    script: str


def declared(program: str, script: str) -> bool:
    """script（起動スクリプトの絶対パス）から上へたどって最初に在る plugin.json が、(program, script) を宣言しているか。"""
    path = pathlib.Path(script)
    for root in path.parents:
        if os.path.isfile(root.joinpath(*MANIFEST)):   # 読めない置き場も「無い」と見る（Path.is_file は権限の誤りを投げる）
            return Launcher(program, path.relative_to(root).as_posix()) in _launchers(root)
    return False


def installed(env: Mapping[str, str]) -> set[Launcher]:
    """入れたプラグインが宣言する Launcher の集まり。プログラムが中継にしてよい名前でない物は外す。"""
    return {found for root in _install_roots(env) for found in _launchers(root) if _shimmable(found.program)}


def _shimmable(program: str) -> bool:
    return bool(PROGRAM.fullmatch(program)) and program not in (".", "..")


def _install_roots(env: Mapping[str, str]) -> Iterator[pathlib.Path]:
    """設定のフォルダの installed_plugins.json の installPath を順に出す。形の違う所は飛ばす。"""
    plugins = kit.read_dict(pathlib.Path(claude_auth.config_dir(env)).joinpath(*INSTALLED)).get("plugins")
    for installs in plugins.values() if isinstance(plugins, dict) else ():
        for install in installs if isinstance(installs, list) else ():
            root = install.get("installPath") if isinstance(install, dict) else None
            if isinstance(root, str):
                yield pathlib.Path(root)


def _launchers(root: pathlib.Path) -> list[Launcher]:
    """root の plugin.json が宣言する Launcher の並び。読めない・形が違えば空。"""
    metadata = kit.read_dict(root.joinpath(*MANIFEST)).get("metadata")
    entries = metadata.get(DECLARE) if isinstance(metadata, dict) else None
    pairs = [(e.get("program"), e.get("script")) for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    # 字の物だけを受ける（list・dict の値は集まりに入れられず、宣言 1 つの誤りでほかの宣言の中継まで止まる）
    return [Launcher(p, s) for p, s in pairs if isinstance(p, str) and isinstance(s, str)]
