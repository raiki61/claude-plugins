"""使用率の控えとアカウントの写しの読み書き。控えの JSON を書く部品と、取り直しの失敗の控え、写しの形（Snap）を持つ（読むのは filex.read_dict）。
控えの中身を作る・出す規則（limits.py）や、API への問い合わせ（limits_probe.py）は持たない。
タブバーから呼ぶ道が引くので、macOS 付属の Python 3.9 でも読める形で書く。
"""

from __future__ import annotations

import json
import pathlib
import typing

from kit import filex

if typing.TYPE_CHECKING:
    from accounttypes import AccountLike, FailNote
    from collections.abc import Iterable
    from _typeshed import StrPath


# config は tomllib を引くので、ここでは import せず、同じ名前のフィールドを持つ型を別に持つ
class Snap(typing.NamedTuple):
    """写しから読んだアカウント。dispatch の設定の Account と同じ名前のフィールドを持つ。"""

    name: str
    command: str | None
    config_dir: str | None
    keychain_service: str | None
    limits: bool
    plan: str | None
    token_file: str | None = None


SNAPSHOT_NAME = "accounts.json"

FAILED = "probe-failed-{}.json"   # 取り直しに失敗したアカウントの {at, reason}。取れたら消す


def write_json(path: StrPath, data: object) -> None:
    filex.replace(path, json.dumps(data, ensure_ascii=False) + "\n")


def failure(limits_dir: StrPath, name: str) -> FailNote | None:
    """取り直しの失敗の控え {at, reason}。無ければ None。"""
    return typing.cast("FailNote | None", filex.read_dict(pathlib.Path(limits_dir) / FAILED.format(name)))


def write_snapshot(path: StrPath, accounts: Iterable[AccountLike], limits_dir: StrPath) -> None:
    """タブバーから呼ぶ道が読むアカウントの写しを書く。"""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"schema": 1, "limits_dir": str(limits_dir),
                      "accounts": [{"name": a.name, "command": a.command, "config_dir": a.config_dir,
                                    "keychain_service": a.keychain_service, "limits": a.limits, "plan": a.plan,
                                    "token_file": a.token_file} for a in accounts]})


def read_snapshot(path: StrPath) -> tuple[tuple[Snap, ...], str]:
    """(アカウントの並び, limits_dir)。写しが読めなければ ValueError。"""
    try:
        raw = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        accts = tuple(Snap(a["name"], a.get("command"), a.get("config_dir"), a.get("keychain_service"), a.get("limits", True),
                           a.get("plan"), a.get("token_file"))
                      for a in raw["accounts"])
        return accts, raw["limits_dir"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"アカウントの写し {path} が読めない（{e}）。limits.py herdr-config を走らせ直す") from e
