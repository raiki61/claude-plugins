"""gh のアカウント。OWNER → アカウントの対応表を読み、アカウントの鍵を GH_TOKEN として子の環境にだけ入れる。

shared-copy: libs/multi-account/multi_account_lib/gh.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない（決まりは __init__.py）。
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from collections.abc import Mapping

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["Runner", "TokenError", "owner_of", "read_owners", "user_for", "gh_env"]


# gh を起動する口。argv と env（子の環境）を受け、終わりの値と出力（字）を返す
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class TokenError(Exception):
    """gh のアカウントの鍵を取り出せない。"""


def owner_of(repo: str | None) -> str | None:
    """OWNER/NAME（https://github.com/OWNER/NAME の形も可）の OWNER。読めなければ None。"""
    m = re.search(r"(?:^|github\.com[/:])([A-Za-z0-9-]+)/[A-Za-z0-9._-]+?(?:\.git)?/?$", repo.strip()) if repo else None
    return m[1] if m else None


def read_owners(path: str) -> dict[str, str]:
    """gh の OWNER → アカウントの対応表を読む。1 行に「OWNER アカウント」、# から行の終わりは注記、OWNER は大文字と小文字を区別しない。
    返すのは小文字の OWNER → アカウント。ファイルが無ければ空。"""
    out: dict[str, str] = {}
    try:
        text = pathlib.Path(os.path.expanduser(path)).read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            out.setdefault(parts[0].lower(), parts[1])
    return out


def user_for(owner: str | None, owners: Mapping[str, str]) -> str | None:
    """OWNER の gh のアカウント（対応表 owners は read_owners の形）。無ければ None。"""
    return owners.get(owner.lower()) if owner else None


def _run(argv: list[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


def gh_env(user: str, base_env: Mapping[str, str], runner: Runner | None = None) -> dict[str, str]:
    """base_env の写しに、gh のアカウント user の鍵を GH_TOKEN として入れて返す。base_env は変えない。取り出せなければ TokenError
    （訳に鍵は載せない）。runner は gh を起動する口（試験が差し替える。省くと _run）。"""
    p = (runner or _run)(["gh", "auth", "token", "--user", user], env=dict(base_env))
    token = p.stdout.strip()
    if p.returncode != 0 or not token:
        raise TokenError(f"gh のアカウント {user} の鍵を取り出せない（gh auth status で、ログインしているかを確かめる）: "
                         f"{p.stderr.strip()[:200]}")
    return {**base_env, "GH_TOKEN": token}
