"""使用率の控えとアカウントの写しの読み書き。控えの JSON を読む・書く部品と、取り直しの失敗の控え、写しの形（Snap）を持つ。
控えの中身を作る・出す規則（limits.py）や、API への問い合わせ（limits_probe.py）は持たない。
タブバーから呼ぶ道が引くので、macOS 付属の Python 3.9 でも読める形で書く。
"""

import collections
import json
import pathlib

import filex

# 写しから読んだアカウント。dispatch の設定の Account と同じ名前のフィールドを持つ（config は tomllib を引くので、ここでは import しない）
Snap = collections.namedtuple("Snap", "name command config_dir keychain_service limits plan token_file", defaults=(None,))
SNAPSHOT_NAME = "accounts.json"

FAILED = "probe-failed-{}.json"   # 取り直しに失敗したアカウントの {at, reason}。取れたら消す


def read_json(path):
    try:
        raw = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def write_json(path, data):
    filex.replace(path, json.dumps(data, ensure_ascii=False) + "\n")


def failure(limits_dir, name):
    """取り直しの失敗の控え {at, reason}。無ければ None。"""
    got = read_json(pathlib.Path(limits_dir) / FAILED.format(name))
    return got if isinstance(got, dict) else None


def write_snapshot(path, accounts, limits_dir):
    """タブバーから呼ぶ道が読むアカウントの写しを書く。"""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"schema": 1, "limits_dir": str(limits_dir),
                      "accounts": [{"name": a.name, "command": a.command, "config_dir": a.config_dir,
                                    "keychain_service": a.keychain_service, "limits": a.limits, "plan": a.plan,
                                    "token_file": a.token_file} for a in accounts]})


def read_snapshot(path):
    """(アカウントの並び, limits_dir)。写しが読めなければ ValueError。"""
    try:
        raw = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        accts = tuple(Snap(a["name"], a.get("command"), a.get("config_dir"), a.get("keychain_service"), a.get("limits", True),
                           a.get("plan"), a.get("token_file"))
                      for a in raw["accounts"])
        return accts, raw["limits_dir"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"アカウントの写し {path} が読めない（{e}）。limits.py herdr-config を走らせ直す") from e
