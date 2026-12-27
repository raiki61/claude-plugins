"""API のトークン: 会社の外の設定ファイル（tokens.toml、権限 600）に、値でなく SHA-256 の値で置き、名前と範囲（read・ask・owner）を結ぶ。
ファイルの形と、値を平文で残さないことをここに隠し、受け口の層（api_core.py）と HTTP の口（boardhttp.py）は、値から名前と範囲を引く
（Tokens.who）だけで使う。

api_core.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
import tomllib
import typing

from kit import filex, timex
import api_core
import routing
from taskcore import claim as C

if typing.TYPE_CHECKING:
    from apitypes import TokenEntry
    from boardtypes import TokenOwner
    from collections.abc import Callable, Iterable, Mapping


SCOPES = routing.TOKEN_SCOPES       # 範囲。後ろほど広い（owner は ask に加えて持ち主の問いを閉じられる）
PAGE = "board"                      # --board のページの使い捨ての鍵（page_token）の名前。トークンの名前には使えない


def config_dir(env: Mapping[str, str] = os.environ) -> str:
    """会社の外の設定の置き場（XDG_CONFIG_HOME〔既定 ~/.config〕の下の works-dispatch）。トークンと通知の設定を置く。"""
    return os.path.join(env.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "works-dispatch")


def tokens_path(env: Mapping[str, str] = os.environ) -> str:
    return os.path.join(config_dir(env), "tokens.toml")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_tokens(path: str) -> list[TokenEntry]:
    """tokens.toml の [[token]] の並び [{"name", "scope", "sha256"}]。無ければ []。形の外れた項目は飛ばす（範囲を広げない）。"""
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        return []
    out: list[TokenEntry] = []
    for t in raw.get("token") or []:
        if isinstance(t, dict) and C.NAME.fullmatch(str(t.get("name") or "")) and t.get("scope") in SCOPES \
                and re.fullmatch(r"[0-9a-f]{64}", str(t.get("sha256") or "")):
            out.append({"name": t["name"], "scope": t["scope"], "sha256": t["sha256"], "created": t.get("created")})
    return out


def _dump(entries: Iterable[TokenEntry]) -> str:
    """トークンの並びを tokens.toml の字にする。値は名前（C.NAME の字だけ）・範囲・16 進の字・日時なので、引用符の中で逃がす字は無い。"""
    lines = ["# works-dispatch の API のトークン（値でなく SHA-256 の値。--token new・--token revoke で書く）", ""]
    for t in entries:
        lines += ["[[token]]", f'name = "{t["name"]}"', f'scope = "{t["scope"]}"', f'sha256 = "{t["sha256"]}"']
        if t.get("created"):
            lines.append(f'created = "{t["created"]}"')
        lines.append("")
    return "\n".join(lines)


def _change_tokens(path: str, change: Callable[[list[TokenEntry]], list[TokenEntry] | None]) -> bool:
    """錠の中で tokens.toml を読み直し、change(並び) の返した並びで書き替える。初めて作るときは先に中身の無いファイルを 600 で作り、
    filex.replace がその権限を引き継ぐ（umask のままの権限で置かれる間を作らない）。change の返す None は書かない。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with filex.lock(path + filex.LOCK_SUFFIX):
        entries = load_tokens(path)
        got = change(entries)
        if got is None:
            return False
        if not os.path.exists(path):
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        filex.replace(path, _dump(got))
        os.chmod(path, 0o600)
        return True


def new_token(path: str, name: str, scope: str, now: Callable[[], float] = time.time) -> str:
    """名前 name・範囲 scope のトークンを作って書き、値を返す（値は 1 度だけ呼び手が画面に出す）。止める訳は ValueError。"""
    if not C.NAME.fullmatch(name or "") or name in (api_core.LOCAL, PAGE):
        raise ValueError(f"トークンの名前は [a-z0-9._-] の 1〜64 字で、{api_core.LOCAL}・{PAGE} 以外にする")
    if scope not in SCOPES:
        raise ValueError(f"範囲は {'・'.join(SCOPES)} のどれか")
    value = secrets.token_urlsafe(32)
    stamp = timex.utc(now())
    if not _change_tokens(path, lambda entries: None if any(t["name"] == name for t in entries)
                          else entries + [{"name": name, "scope": scope, "sha256": _hash(value), "created": stamp}]):
        raise ValueError(f"名前 {name} のトークンはもう在る（--token revoke {name} で消してから作り直す）")
    return value


def revoke_token(path: str, name: str) -> bool:
    """名前 name のトークンを消す。在れば True。"""
    if not os.path.exists(path):
        return False
    return _change_tokens(path, lambda entries: None if all(t["name"] != name for t in entries)
                          else [t for t in entries if t["name"] != name])


def page_token() -> tuple[str, TokenEntry]:
    """--board のページに埋める使い捨ての鍵: (値, Tokens の extra に渡す項目)。範囲は owner で、名前は PAGE（足しと閉じの記録の
    from に残る）。ファイルには書かず、--board を止めれば効かなくなる。"""
    value = secrets.token_urlsafe(32)
    entry: TokenEntry = {"name": PAGE, "scope": "owner", "sha256": _hash(value)}
    return value, entry


class Tokens:
    """要求ごとに設定ファイルの更新時刻を見て、変わっていれば読み直す（取り消しは --board を立て直さずに効く）。
    extra はファイルの外の項目（page_token の物）で、ファイルの項目と同じく比べる。"""

    def __init__(self, path: str, extra: Iterable[TokenEntry] = ()) -> None:
        self.path, self.lock = path, threading.Lock()
        self.key: tuple[int, int] | None = None
        self.entries: list[TokenEntry] = []
        self.extra = list(extra)

    def _fresh(self) -> list[TokenEntry]:
        try:
            st = os.stat(self.path)
            key = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            key = None
        with self.lock:
            if key != self.key:
                self.entries, self.key = (load_tokens(self.path) if key else []), key
            return self.entries

    def who(self, value: str | None) -> TokenOwner | None:
        """トークンの値 → {"name", "scope"} か None。全部の項目と compare_digest で比べる（途中で抜けない）。"""
        if not value:
            return None
        h = _hash(value)
        got: TokenOwner | None = None
        for t in self._fresh() + self.extra:
            if hmac.compare_digest(t["sha256"], h):
                got = {"name": t["name"], "scope": t["scope"]}
        return got


def allowed(scope: str, need: str) -> bool:
    """範囲 scope で、need（read・ask・owner）の操作ができるか。"""
    return scope in SCOPES and SCOPES.index(scope) >= SCOPES.index(need)
