"""配るツール（scripts/spread-plugins.py）の設定: 配る先のアカウントと、その人だけの除外。

works-dispatch の設定の accounts に、ローカルの設定 `~/.config/claude-plugins/spread.toml` の accounts・skip・no_install を足す
（それぞれの意味は spread-plugins.py の頭のすること 1 と 3）。
"""

import json
import os
import pathlib
import tomllib
import typing
from collections.abc import Mapping

__all__ = ["LOCAL", "Settings", "Target", "read"]

DISPATCH_CONFIG = "~/.config/works-dispatch/dispatch.toml"   # works-dispatch の設定の既定の場所（WORKS_DISPATCH_CONFIG で替わる）
LOCAL = "~/.config/claude-plugins/spread.toml"             # その人だけの配る先の足しと除外


Target = tuple[str, str | None]   # 配る先のアカウント (名前, 設定のフォルダか None)
_Item = typing.TypeVar("_Item")


class Settings(typing.NamedTuple):
    """配る 1 回の設定。"""
    dry: bool                # 空打ちか
    accounts: list[Target]   # 配る先のアカウントの並び
    skip: list[str]          # /reload-plugins を打たない herdr の作業場の名前
    no_install: list[str]    # 入れないプラグインの名前


def read_toml(path: str) -> dict[str, typing.Any]:
    p = pathlib.Path(os.path.expanduser(path))
    return tomllib.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def listed(table: Mapping[str, typing.Any], key: str, kind: type[_Item], where: str) -> list[_Item]:
    """設定の表の key の並び。並びでないか、kind でない物が混ざれば ValueError（黙って飛ばすと、配る先や除外が知らずに減る）。"""
    got = table.get(key, [])
    if not isinstance(got, list) or not all(isinstance(x, kind) for x in got):
        raise ValueError(f"{where} の {key} が {kind.__name__} の並びでない")
    return got


def configured(env: Mapping[str, str], local: str) -> list[dict[str, typing.Any]]:
    """works-dispatch の設定の accounts（設定が無いか空なら既定の 1 つ）に、ローカルの設定の accounts を足した並び。"""
    path = env.get("WORKS_DISPATCH_CONFIG") or DISPATCH_CONFIG
    found = listed(read_toml(path), "accounts", dict, path) or [{"name": "default"}]
    found = found + listed(read_toml(local), "accounts", dict, local)
    for a in found:
        if not all(isinstance(a.get(k, ""), str) for k in ("name", "config_dir")):
            raise ValueError(f"accounts の name・config_dir が文字列でない: {a}")
    return found


def accounts(env: Mapping[str, str], local: str) -> list[Target]:
    """配る先のアカウントの並び [(名前, 設定のフォルダか None)]。同じ設定のフォルダは先の 1 つだけ残す。"""
    out: list[Target] = []
    seen: set[str | None] = set()
    for a in configured(env, local):
        folder = a.get("config_dir")
        key = os.path.realpath(os.path.expanduser(folder)) if folder else None
        if key in seen:
            continue
        seen.add(key)
        name = a.get("name") or "?"
        # 名前は結果を数える鍵（配り直す先・入った物の照合）。設定のフォルダの違う同じ名前を 1 つに数えると、片方の入った物で
        # もう片方の入っていない物が隠れるので、設定のフォルダを添えて分ける
        if name in {n for n, _ in out}:
            name = f"{name}（{folder}）"
        out.append((name, folder))
    return out


def read(stdin: typing.TextIO, env: Mapping[str, str], local: str) -> Settings:
    """入力の JSON と 2 つの設定のファイルから Settings を作る。読めなければ例外（OSError・ValueError）。"""
    value = json.loads(stdin.read() or "{}")
    if not isinstance(value, dict):
        raise ValueError("JSON の物で無い")
    accs, mine = accounts(env, local), read_toml(local)
    return Settings(bool(value.get("dry_run")), accs, listed(mine, "skip", str, local), listed(mine, "no_install", str, local))
