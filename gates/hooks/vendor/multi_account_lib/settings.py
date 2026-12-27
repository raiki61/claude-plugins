"""設定の読み方。TOML を読んだ表から、アカウントの並びと選び方の値（Settings）を作る。

shared-copy: libs/multi-account/multi_account_lib/settings.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない（決まりは __init__.py）。
"""

from __future__ import annotations

import datetime
import os
import re
import zoneinfo
from typing import TYPE_CHECKING, NamedTuple, Optional, TypeVar, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any, TypeGuard

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["DEFAULT_LIMIT", "DEFAULT_LIMITS_DIR", "DEFAULT_EARLY_PERCENT", "DEFAULT_EARLY_RESET_HOURS",
           "DEFAULT_HOURS_MARGIN_MINUTES", "HOURS_FORM", "HOURS_EXAMPLE", "Hours", "Account", "Settings", "zone_of",
           "parse_hours", "is_num", "tables_of", "parse_accounts", "parse_settings"]

_T = TypeVar("_T")

DEFAULT_LIMIT = 95
DEFAULT_LIMITS_DIR = "~/.cache/claude-limits"
# 早めにほかのアカウントへ移す目安。5 時間か週の枠がこの使用率に達し、その枠が DEFAULT_EARLY_RESET_HOURS より先まで戻らなければ、
# 順で後ろに回す（lasting_hot）。上限（limit_percent）より手前で、上限に当たってターンの途中で切られる前に移すため
DEFAULT_EARLY_PERCENT = 93
DEFAULT_EARLY_RESET_HOURS = 1.0   # 達した枠がこの時間以内に戻るなら後ろに回さない
# 使える時間帯（アカウントの hours）の終わりのこの分数より手前から、そのアカウントを選ばない。終わりで要求が断られ、
# ターンの途中で切られる前に移すため
DEFAULT_HOURS_MARGIN_MINUTES = 30
HOURS_FORM = re.compile(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2}) +(\S+)")
HOURS_EXAMPLE = 'hours = "08:00-16:00 UTC" か hours = "17:00-25:00 Asia/Tokyo"'


class Hours(NamedTuple):
    """アカウントの使える時間帯。毎日 start 分（0 時からの分）から length 分の間。zone は時刻の基準（UTC か IANA の地域の名前）。"""
    start: int
    length: int
    zone: str
    text: str  # 設定に書いた字のまま（表示と訳に使う）


class Account(NamedTuple):
    """アカウント 1 つ。選び方（rank）とコマンドが読む鍵だけを持つ。使う側は同じ名前の属性を持つ別の型を渡してもよい。"""
    name: str  # 使用率の控えのファイル名（<limits_dir>/<name>.json）
    command: str  # そのアカウントで Claude Code を起動するシェルのコマンド
    config_dir: Optional[str] = None  # Claude Code の設定のフォルダ。None は既定のフォルダ（親の CLAUDE_CONFIG_DIR か ~/.claude）
    limits: bool = True  # 使用率の枠があるか。false は枠の無いアカウントで、控えを読まず使用率で外さない
    hours: Optional[Hours] = None  # 使える時間帯。None は一日中使える。外では選ばない（rank）
    named_only: bool = False  # 名指しのときだけ使うか。真なら自動の選び方（rank の eligible）に入れない


class Settings(NamedTuple):
    limit_percent: int
    limits_dir: str
    accounts: tuple[Account, ...]
    early_percent: int = DEFAULT_EARLY_PERCENT
    early_reset_hours: float = DEFAULT_EARLY_RESET_HOURS
    hours_margin_minutes: float = DEFAULT_HOURS_MARGIN_MINUTES


def zone_of(name: str) -> Optional[datetime.tzinfo]:
    """時刻の基準の名前の tzinfo。UTC は地域の表（tzdata）の無い環境〔Windows など〕でも読めるよう、表を引かない。読めなければ None。"""
    if name == "UTC":
        return datetime.timezone.utc
    # 地域の名前（「/」を含み、表にちょうど同じ字で在る物）だけ受ける。EST・Japan のような略や別名は、夏時間の有無などで書き手の思う
    # 基準とずれうる。大文字と小文字の違う名前は、macOS では通り Linux では止まるので、表の字と比べて揃える
    if "/" not in name or name not in zoneinfo.available_timezones():
        return None
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return None   # 表に在っても読めない物は、読めない基準として呼び手が止める


def parse_hours(text: object) -> Hours | str:
    """「HH:MM-HH:MM <時刻の基準>」を Hours にする。形が違えば、直し方を添えた訳の文（str）を返す。
    時刻の基準は書き落としを許さない（日本時間か UTC かを書き手が取り違えないため）。終わりが始まり以下か 24:00 を超えれば、翌日にまたぐ。"""
    said = text.strip() if isinstance(text, str) else ""
    m = HOURS_FORM.fullmatch(said)
    if not m:
        return f"hours が「HH:MM-HH:MM <時刻の基準>」の形で無い（時刻の基準は UTC か Asia/Tokyo などの地域の名前を必ず書く。例 {HOURS_EXAMPLE}）"
    sh, sm, eh, em, zone = int(m[1]), int(m[2]), int(m[3]), int(m[4]), m[5]
    if sh > 23 or sm > 59 or em > 59 or eh > 48:
        return f"hours の時刻が範囲の外（始まりは 00:00〜23:59、終わりは 48:00 まで。例 {HOURS_EXAMPLE}）"
    start, end = sh * 60 + sm, eh * 60 + em
    length = end - start if end > start else end + 24 * 60 - start if end < start else 0   # 同じ時刻は長さ 0（一日中は 00:00-24:00）
    if not 0 < length <= 24 * 60:
        return f"hours の長さが 0 分か 24 時間を超える（例 {HOURS_EXAMPLE}）"
    if zone_of(zone) is None:
        if not zoneinfo.available_timezones():
            return f"hours の時刻の基準 {zone} を読めない（この機械には地域の時刻の表〔tzdata〕が無いので、UTC で書く）"
        return f"hours の時刻の基準 {zone} を読めない（UTC か Asia/Tokyo などの IANA の地域の名前を書く。JST・EST のような略は読まない）"
    return Hours(start, length, zone, said)


def _int(v: object) -> TypeGuard[int]:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v: object) -> TypeGuard[str]:
    return isinstance(v, str)


def _filled(v: object) -> TypeGuard[str]:
    return isinstance(v, str) and v != ""


def _text_or_none(v: object) -> TypeGuard[Optional[str]]:
    return v is None or isinstance(v, str)


def _flag(v: object) -> TypeGuard[bool]:
    return isinstance(v, bool)


def _not_negative(v: object) -> TypeGuard[float]:
    return is_num(v) and not v < 0


def is_num(v: object) -> TypeGuard[float]:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


class _Table(NamedTuple):
    """読む表 values と、形の違う値を見つけた時の問題の文を足す先 problems と、その文の頭に付ける表の在りか where。"""
    values: Mapping[str, object]
    problems: list[str]
    where: str = ""

    def take(self, key: str, default: _T, ok: Callable[[object], TypeGuard[_T]], bad: str) -> _T:
        """key の値（無ければ default）。ok(値) が偽なら「<where><key> が<bad>」を problems に足し、default を返す。
        bad は「が」の直後に字のまま続く（英数字で始まる bad は頭に空白を持つ）。"""
        v = self.values.get(key, default)
        if ok(v):
            return v
        self.problems.append(f"{self.where}{key} が{bad}")
        return default


def _account_of(a: Mapping[str, object], where: str, margin: float, seen: dict[str, str], problems: list[str]) -> Account:
    """表 1 つ（accounts の 1 要素）から Account を作る。name の重なりと、margin（hours_margin_minutes）が hours の長さ以上で
    一度も選ばれないことも問題にする。"""
    at = f"{where}: "
    got = _Table(a, problems, at)
    name, command = [got.take(k, None, _filled, "文字列で無い") for k in ("name", "command")]
    if name in seen:   # 名前で引く表（使用率の控えのファイル <limits_dir>/<name>.json など）で、後の 1 つが前の 1 つを隠す
        problems.append(f"{at}name の {name} が {seen[name]} と重なる")
    elif name:
        seen[name] = where
    cdir = got.take("config_dir", None, _text_or_none, "文字列で無い")
    has_limits = got.take("limits", True, _flag, " true か false で無い")
    named_only = got.take("named_only", False, _flag, " true か false で無い")
    hours = None if a.get("hours") is None else parse_hours(a["hours"])
    if isinstance(hours, str):
        problems.append(at + hours)
        hours = None
    elif hours is not None and hours.length < 24 * 60 and margin >= hours.length:
        problems.append(f"{at}hours_margin_minutes（{margin:g} 分）が hours の長さ以上なので、このアカウントは一度も選ばれない")
    # 形の違う name と command は None のまま入る。訳が problems に在り、呼び手は使う前に止めるか、name が None の物を飛ばす
    return Account(cast(str, name), cast(str, command), os.path.expanduser(cdir) if cdir else None, has_limits, hours, named_only)


def tables_of(raw: Mapping[str, Any], key: str) -> tuple[list[tuple[str, Mapping[str, Any]]], list[str]]:
    """TOML を読んだ表 raw の、表の並びの鍵 key（[[accounts]] など）を (表の並び, 問題の文の並び) にする。表は在りか（例 accounts[0]）と組で、
    並びの順に返す。並びで無い値と、並びの中の表で無い要素は、問題にして飛ばす。鍵が無ければ空。
    使う側が同じ並びから自分の鍵も読むときは、raw から直に回さず、これで読む（部品と同じ要素が同じ順に並ぶ）。"""
    items = raw.get(key, [])
    if not isinstance(items, list):
        return [], [f"{key} が表の並び（[[{key}]]）で無い"]
    placed = [(f"{key}[{i}]", item) for i, item in enumerate(items)]
    return ([(where, item) for where, item in placed if isinstance(item, dict)],
            [f"{where} が表で無い" for where, item in placed if not isinstance(item, dict)])


def parse_accounts(raw: Mapping[str, Any], margin: float) -> tuple[list[Account], list[str]]:
    """TOML を読んだ表 raw の accounts を (Account の並び, 問題の文の並び) にする。margin は hours_margin_minutes。
    Account は表 1 つにつき 1 つ、tables_of と同じ順に返す。問題が在っても、読めた分は返す（呼び手が問題をまとめて止める）。
    知らない鍵は見ない（呼び手が注記にするか、自分の鍵として読む）。"""
    seen: dict[str, str] = {}
    tables, problems = tables_of(raw, "accounts")
    return [_account_of(a, where, margin, seen, problems) for where, a in tables], problems


def parse_settings(raw: Mapping[str, Any]) -> tuple[Settings, list[str]]:
    """TOML を読んだ表 raw の、アカウントの選び方の鍵（limit_percent・limits_dir・move_early_percent・move_early_reset_hours・
    hours_margin_minutes・accounts）を (Settings, 問題の文の並び) にする。ほかの鍵は見ない（同じファイルにほかのツールの鍵が在ってよい）。
    形の違う値は既定の値に替える。accounts を書かなければ Settings.accounts は空（既定の 1 つを足すかは呼び手が決める）。"""
    problems: list[str] = []
    got = _Table(raw, problems)
    limit = got.take("limit_percent", DEFAULT_LIMIT, _int, "整数で無い")
    limits_dir = got.take("limits_dir", DEFAULT_LIMITS_DIR, _text, "文字列で無い")
    early = got.take("move_early_percent", DEFAULT_EARLY_PERCENT, _int, "整数で無い")
    early_hours = got.take("move_early_reset_hours", DEFAULT_EARLY_RESET_HOURS, _not_negative, " 0 以上の数で無い")
    margin = got.take("hours_margin_minutes", DEFAULT_HOURS_MARGIN_MINUTES, _not_negative, " 0 以上の数で無い")
    accounts, bad = parse_accounts(raw, margin)
    return Settings(limit, os.path.expanduser(limits_dir), tuple(accounts), early, early_hours, margin), problems + bad
