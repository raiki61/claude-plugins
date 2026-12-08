#!/usr/bin/env python3
"""複数のアカウントの Claude Code と gh を使い分ける部品。アカウントの一覧を読み、使用率の控えと使える時間帯から 1 つを選び、
選んだアカウントの設定のフォルダ（CLAUDE_CONFIG_DIR）や gh の鍵（GH_TOKEN）を、子のプロセスの環境にだけ入れて起動する。

shared-copy: multi-account/multi_account.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `multi-account/multi_account.py` 1 本で、写しを直さない。
直すのは正本で、写しへ配るのは `python3 scripts/shared-copies.py --sync multi-account/multi_account.py`。
別のリポジトリへは、正本の commit の SHA を決めてこのファイルを写し、写した元の SHA を写した側に書いて使う（設計 docs/design.md の 4）。

決まり:
- 標準ライブラリだけで書き、1 ファイルで写せるようにする。Python 3.9 で読める文法で書く（macOS に付いてくる python3 が 3.9 のことがあるため）。
  TOML を読む CLI だけは tomllib の在る 3.11 以上が要る。
- 値（アカウントの名前・フォルダ・コマンド・gh のアカウント）はコードに書かず、設定のファイルと引数から入れる。
- 鍵・トークンを標準出力・標準エラー・ファイルに書かない。gh の鍵は子のプロセスの環境にだけ入れ、マシン全体の gh の有効なアカウント
  （gh auth switch）は替えない（https://cli.github.com/manual/gh_help_environment の GH_TOKEN は保存したログインより優先される）。
- Claude Code のアカウントは設定のフォルダで分ける（https://code.claude.com/docs/en/env-vars の CLAUDE_CONFIG_DIR。ログインの記録は
  フォルダごとに別に持つ）。

使い方（設定のファイルは --config か環境変数 MULTI_ACCOUNT_CONFIG。形は README.md）:
  python3 multi_account.py [--config <パス>] rank [--now <Unix 時刻>]   … 全部のアカウントの順を JSON で出す
  python3 multi_account.py [--config <パス>] pick [--json]              … 1 つ選び、名前と起動コマンドと選んだ訳を出す
  python3 multi_account.py [--config <パス>] exec [--account <名前>] -- <コマンド> …
      … 名指したアカウントか選んだアカウントの CLAUDE_CONFIG_DIR を子の環境に入れて <コマンド> を起動する
  python3 multi_account.py gh-exec (--user <gh のアカウント> | --owner <OWNER> | --repo <OWNER/NAME>) [--owners <対応表>] -- <コマンド> …
      … gh のアカウントの鍵を GH_TOKEN として子の環境にだけ入れて <コマンド> を起動する
選べるアカウントが無ければ、終了の値は 1。設定の形が違えば 2。exec と gh-exec は子の終了の値を返す。
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import zoneinfo
from typing import NamedTuple, Optional

CONFIG_ENV = "CLAUDE_CONFIG_DIR"   # Claude Code の設定のフォルダを指す環境変数
SETTINGS_ENV = "MULTI_ACCOUNT_CONFIG"   # この部品の設定のファイルを指す環境変数
OWNERS_ENV = "MULTI_ACCOUNT_GH_OWNERS"   # gh の OWNER → アカウントの対応表を指す環境変数
DEFAULT_COMMAND = "claude"   # アカウントを書かない設定のときの、起動のコマンド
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
WINDOWS = ("seven_day", "five_hour")   # 控えの枠の鍵（週の枠を先に）
TRUST_HOURS = 3   # 控えがこれより古ければ当てにしない
WEEK_HOURS = 7 * 24   # 週の枠の長さ。切り替わりの時刻が分からない週の枠は、今から 1 週間で切り替わるとみなす
MIN_HOURS = 1   # 週の切り替わりまでの時間の下限。切り替わりの直前で点数が際限なく大きくならないため
NAMED_ONLY = "名指しのときだけ使うアカウント（設定の named_only = true）"   # 自動で選ばない訳


class Hours(NamedTuple):
    """アカウントの使える時間帯。毎日 start 分（0 時からの分）から length 分の間。zone は時刻の基準（UTC か IANA の地域の名前）。"""
    start: int
    length: int
    zone: str
    text: str  # 設定に書いた字のまま（表示と訳に使う）


class Account(NamedTuple):
    name: str  # 使用率の控えのファイル名（<limits_dir>/<name>.json）
    command: str  # そのアカウントで Claude Code を起動するシェルのコマンド
    config_dir: Optional[str] = None  # Claude Code の設定のフォルダ。None は既定のフォルダ（親の CLAUDE_CONFIG_DIR か ~/.claude）
    keychain_service: Optional[str] = None  # 鍵を置いた macOS の Keychain の項目の名前。None は設定のフォルダから導く
    limits: bool = True  # 使用率の枠があるか。false は枠の無いアカウントで、控えを読まず使用率で外さない
    plan: Optional[str] = None  # 持ち主が教えたプラン（例 default_claude_max_20x）。ログインの記録からプランが読めないときに使う
    hours: Optional[Hours] = None  # 使える時間帯。None は一日中使える。外では選ばない（rank）
    named_only: bool = False  # 名指しのときだけ使うか。真なら自動の選び方（rank の eligible）に入れない
    max_open: int = 1  # 名指して使うとき、そのアカウントに開いていてよい終わっていない会話の数
    # `claude setup-token` で作った鍵を、中身がその鍵だけのファイルに置いたときのパス（Keychain の無い環境で鍵を読む先）
    token_file: Optional[str] = None


class Settings(NamedTuple):
    limit_percent: int
    limits_dir: str
    accounts: tuple
    early_percent: int = DEFAULT_EARLY_PERCENT
    early_reset_hours: float = DEFAULT_EARLY_RESET_HOURS
    hours_margin_minutes: float = DEFAULT_HOURS_MARGIN_MINUTES


class TokenError(Exception):
    """gh のアカウントの鍵を取り出せない。"""


# ---- 設定 ----

def zone_of(name):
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


def parse_hours(text):
    """「HH:MM-HH:MM <時刻の基準>」を Hours にする。形が違えば、直し方を添えた訳の文（str）を返す。
    時刻の基準は書き落としを許さない（日本時間か UTC かを書き手が取り違えないため）。終わりが始まり以下か 24:00 を超えれば、翌日にまたぐ。"""
    m = HOURS_FORM.fullmatch(text.strip()) if isinstance(text, str) else None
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
    return Hours(start, length, zone, text.strip())


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _take(d, key, default, ok, bad, problems, where=""):
    """表 d の key の値（無ければ default）。ok(値) が偽なら「<where><key> が<bad>」を problems に足し、default を返す。
    bad は「が」の直後に字のまま続く（英数字で始まる bad は頭に空白を持つ）。"""
    v = d.get(key, default)
    if ok(v):
        return v
    problems.append(f"{where}{key} が{bad}")
    return default


def _account_of(a, where, margin, seen, problems):
    """表 1 つ（accounts の 1 要素）から Account を作る。name の重なりと、margin（hours_margin_minutes）が hours の長さ以上で
    一度も選ばれないことも問題にする。"""
    at = f"{where}: "
    name, command = [_take(a, k, None, lambda v: isinstance(v, str) and v != "", "文字列で無い", problems, at) for k in ("name", "command")]
    if name in seen:   # 名前で引く表（使用率の控えのファイル <limits_dir>/<name>.json など）で、後の 1 つが前の 1 つを隠す
        problems.append(f"{at}name の {name} が {seen[name]} と重なる")
    elif name:
        seen[name] = where
    cdir, service = [_take(a, k, None, lambda v: v is None or isinstance(v, str), "文字列で無い", problems, at)
                     for k in ("config_dir", "keychain_service")]
    token_file = _take(a, "token_file", None, lambda v: v is None or (isinstance(v, str) and v != ""), "空でない文字列で無い", problems, at)
    has_limits = _take(a, "limits", True, lambda v: isinstance(v, bool), " true か false で無い", problems, at)
    plan = a.get("plan")
    if plan is not None and not (isinstance(plan, str) and re.fullmatch(r"[a-z0-9_]+", plan)):
        problems.append(f"{at}plan がログインの記録と同じ形（英小文字・数字・_ の語。例 default_claude_max_20x）で無い")
        plan = None
    elif plan is not None and not has_limits:
        problems.append(f"{at}limits = false のアカウントにはプランが無いので、plan は書かない")
        plan = None
    named_only = _take(a, "named_only", False, lambda v: isinstance(v, bool), " true か false で無い", problems, at)
    max_open = _take(a, "max_open", 1, lambda v: _int(v) and v >= 1, " 1 以上の整数で無い", problems, at)
    hours = None if a.get("hours") is None else parse_hours(a["hours"])
    if isinstance(hours, str):
        problems.append(at + hours)
        hours = None
    elif hours is not None and hours.length < 24 * 60 and margin >= hours.length:
        problems.append(f"{at}hours_margin_minutes（{margin:g} 分）が hours の長さ以上なので、このアカウントは一度も選ばれない")
    return Account(name, command, os.path.expanduser(cdir) if cdir else None, service or None, has_limits, plan,
                   hours, named_only, max_open, os.path.expanduser(token_file) if token_file else None)


def parse_accounts(items, margin):
    """設定の accounts の並び（TOML を読んだ表の並び）を (Account の並び, 問題の文の並び) にする。margin は hours_margin_minutes。
    問題が在っても、読めた分は返す（呼び手が問題をまとめて止める）。知らない鍵は見ない（呼び手が注記にする）。"""
    accounts, seen, problems = [], {}, []
    for i, a in enumerate(items):
        if isinstance(a, dict):
            accounts.append(_account_of(a, f"accounts[{i}]", margin, seen, problems))
        else:
            problems.append(f"accounts[{i}] が表で無い")
    return accounts, problems


def parse_settings(raw):
    """TOML を読んだ表 raw の、アカウントの選び方の鍵（limit_percent・limits_dir・move_early_percent・move_early_reset_hours・
    hours_margin_minutes・accounts）を (Settings, 問題の文の並び) にする。ほかの鍵は見ない（同じファイルにほかのツールの鍵が在ってよい）。
    形の違う値は既定の値に替える。accounts を書かなければ Settings.accounts は空（既定の 1 つを足すかは呼び手が決める）。"""
    problems = []
    limit = _take(raw, "limit_percent", DEFAULT_LIMIT, _int, "整数で無い", problems)
    limits_dir = _take(raw, "limits_dir", DEFAULT_LIMITS_DIR, lambda v: isinstance(v, str), "文字列で無い", problems)
    early = _take(raw, "move_early_percent", DEFAULT_EARLY_PERCENT, _int, "整数で無い", problems)
    early_hours = _take(raw, "move_early_reset_hours", DEFAULT_EARLY_RESET_HOURS, lambda v: is_num(v) and not v < 0, " 0 以上の数で無い", problems)
    margin = _take(raw, "hours_margin_minutes", DEFAULT_HOURS_MARGIN_MINUTES, lambda v: is_num(v) and not v < 0, " 0 以上の数で無い", problems)
    accounts, bad = parse_accounts(raw.get("accounts", []), margin)
    return Settings(limit, os.path.expanduser(limits_dir), tuple(accounts), early, early_hours, margin), problems + bad


def config_env(env, config_dir):
    """env の写しに、アカウントの設定のフォルダ config_dir を CLAUDE_CONFIG_DIR として入れて返す。config_dir が None なら写しのまま
    （親の CLAUDE_CONFIG_DIR か、無ければ Claude Code の既定の ~/.claude を使う）。env は変えない。"""
    out = dict(env)
    if config_dir:
        out[CONFIG_ENV] = os.path.expanduser(config_dir)
    return out


# ---- 使用率の控え（<limits_dir>/<名前>.json。{"five_hour": {used_percentage, resets_at, updated_at}, "seven_day": {...}}） ----

def windows_of(snap):
    return [w for w in (snap.get("five_hour"), snap.get("seven_day")) if isinstance(w, dict)]


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def stale(snap, now):
    """控えが古くて当てにならないか: どれかの枠の updated_at が TRUST_HOURS より古い。100% の枠がまだ切り替わっていない間は、
    取り直さないので古くない。控えが無ければ False（無いことは呼ぶ側が見る）。"""
    if not isinstance(snap, dict):
        return False
    ws = windows_of(snap)
    if any(is_num(w.get("used_percentage")) and w["used_percentage"] >= 100 and is_num(w.get("resets_at")) and w["resets_at"] > now
           for w in ws):
        return False
    times = [w["updated_at"] for w in ws if is_num(w.get("updated_at"))]
    return bool(times) and now - min(times) > TRUST_HOURS * 3600   # 時刻の無い控え（試験の形など）は古さが分からないので信じる


def read_usage(limits_dir, names):
    """<limits_dir>/<名>.json を読む。無い・JSON でない・枠が表でないものは None。枠が null（429 で断られた枠の片方だけが見出しに
    載った控えなど）は、その枠だけ分からないとして読む（全体を None にすると、断られているアカウントを使用率の分からない物として選ぶ）。"""
    out = {}
    for n in names:
        try:
            raw = json.loads((pathlib.Path(limits_dir) / f"{n}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict) or not all(raw.get(k) is None or isinstance(raw[k], dict) for k in WINDOWS):
            raw = None
        out[n] = raw
    return out


# ---- 選び方 ----

def window(raw, now):
    """控えの 1 つの枠を {used, resets_at} にする。切り替わりの過ぎた枠は used 0・resets_at None。"""
    if not isinstance(raw, dict):
        return {"used": None, "resets_at": None}
    used, at = raw.get("used_percentage"), raw.get("resets_at")
    if isinstance(at, (int, float)) and at <= now:
        return {"used": 0, "resets_at": None}
    return {"used": used if isinstance(used, (int, float)) else None,
            "resets_at": int(at) if isinstance(at, (int, float)) else None}


def opening(hours, now):
    """使える時間帯 hours（Hours）の今 now の様子。{"open": 中か, "closes_at": 中なら終わりの Unix 時刻, "opens_at": 外なら次の始まり}。"""
    tz = zone_of(hours.zone)
    day = datetime.datetime.fromtimestamp(now, tz).date()
    starts = [datetime.datetime(d.year, d.month, d.day, tzinfo=tz) + datetime.timedelta(minutes=hours.start)
              for d in (day - datetime.timedelta(days=1), day, day + datetime.timedelta(days=1))]
    for s in starts:
        begin, end = s.timestamp(), (s + datetime.timedelta(minutes=hours.length)).timestamp()
        if begin <= now < end:
            return {"open": True, "closes_at": int(end), "opens_at": None}
    return {"open": False, "closes_at": None, "opens_at": int(next(s.timestamp() for s in starts if s.timestamp() > now))}


def shut(hours, now, margin_minutes):
    """使える時間帯の外か、終わりまで margin_minutes を切ったなら、訳の文。ほかは None。"""
    if hours is None or hours.length >= 24 * 60:
        return None   # 一日中（00:00-24:00）は、日の境目で終わらない
    got = opening(hours, now)
    if not got["open"]:
        at = datetime.datetime.fromtimestamp(got["opens_at"], zone_of(hours.zone)).strftime("%H:%M")
        return f"使える時間帯（{hours.text}）の外（次は {at} {hours.zone} に始まる）"
    if got["closes_at"] - now <= margin_minutes * 60:
        return f"使える時間帯（{hours.text}）が {left(got['closes_at'] - now)}後に終わる（終わりの {margin_minutes:g} 分前からは選ばない）"
    return None


def reopens(hours, now):
    """使える時間帯 hours の外か終わる手前なら、次に時間帯が始まる Unix 時刻。"""
    got = opening(hours, now)
    return got["opens_at"] if not got["open"] else opening(hours, got["closes_at"])["opens_at"]


def urgency(seven_day, five_hour, limit_percent, now):
    """選ぶ順の点数。5 時間の枠の上限までの残りの割合 ÷ 週の切り替わりまでの時間（MIN_HOURS より短くしない）。週の切り替わりの早いほど高い。
    枠は window の形。使用率の分からない枠と、控えに無い枠（5 時間の枠の無いアカウント）は 0% とみなす（その項は 1）。上限に達した枠が在れば 0。
    週の残りの量は点数に入れない（残りの少ないアカウントも、切り替わりが早ければ先に上限の手前まで使う）。週の上限は eligible で外す。"""
    used7, used5 = seven_day["used"] or 0, five_hour["used"] or 0
    if used7 >= limit_percent:
        return 0.0
    at = seven_day["resets_at"]
    hours_left = WEEK_HOURS if at is None else max((at - now) / 3600, MIN_HOURS)
    return (max(limit_percent - used5, 0) / limit_percent) / hours_left


def lasting_hot(windows, early_percent, reset_hours, now):
    """早めに移す目安 early_percent に達し、reset_hours より先まで戻らない枠の名の並び。windows は枠の名 → window の形。"""
    return [k for k in WINDOWS if windows[k]["used"] is not None and windows[k]["used"] >= early_percent
            and (windows[k]["resets_at"] is None or windows[k]["resets_at"] - now > reset_hours * 3600)]


def _row(a, limits, limit_percent, now, running, margin_minutes, early_percent, early_reset_hours):
    """アカウント 1 つの行（rank の 1 要素）。"""
    raw = limits.get(a.name) if a.limits else None
    old = stale(raw, now)   # 古い控え（取り直せていない）は、使用率が分からない物と同じに扱う
    known = isinstance(raw, dict) and not old
    w = {k: window(raw.get(k) if known else None, now) for k in WINDOWS}
    over = [k for k in WINDOWS if w[k]["used"] is not None and w[k]["used"] >= limit_percent]
    used = [w[k]["used"] for k in WINDOWS if w[k]["used"] is not None]
    last = [window(raw.get(k), now)["used"] for k in WINDOWS] if old else []
    closed = shut(a.hours, now, margin_minutes)
    ends = [w[k]["resets_at"] for k in over] + ([reopens(a.hours, now)] if closed else [])
    why_not = [f"{k} が {w[k]['used']}% で上限 {limit_percent}% に達した" for k in over] + ([closed] if closed else [])
    named_only = getattr(a, "named_only", False)
    return {
        "name": a.name,
        "command": a.command,
        "config_dir": a.config_dir,
        "seven_day": w["seven_day"],
        "five_hour": w["five_hour"],
        "known": known,
        "absent": [k for k in WINDOWS if known and raw.get(k) is None and any(isinstance(raw.get(j), dict) for j in WINDOWS)],
        "stale": old,
        "stale_over": any(u is not None and u >= limit_percent for u in last),
        "eligible": not why_not and not named_only,
        "reason": "、".join(why_not) or (NAMED_ONLY if named_only else None),
        "named_only": named_only,
        "named_ok": named_only and not why_not,
        "eligible_at": max(ends) if why_not and None not in ends and not named_only else None,
        "hours": a.hours.text if a.hours else None,
        "shut": closed is not None,
        "score": urgency(w["seven_day"], w["five_hour"], limit_percent, now) if known else None,
        "held": known and bool(lasting_hot(w, early_percent, early_reset_hours, now)),
        "peak": max(used) if used else None,
        "running": running.get(a.name, 0),
    }


def rank(accounts, limits, limit_percent, now, running=None, margin_minutes=DEFAULT_HOURS_MARGIN_MINUTES,
         early_percent=DEFAULT_EARLY_PERCENT, early_reset_hours=DEFAULT_EARLY_RESET_HOURS):
    """アカウントを選ぶ順に並べた行の並び。limits は名 → 控え（read_usage の形）、running は名 → 動いている会話の数（無い名は 0）。
    並びは、選べる（eligible）物 → 使用率の分かる（known）物 → 早めに移す目安に達していない（held でない）物 → 点数（score。urgency）の
    高い順 → 動いている会話の少ない順 → 設定の順。
    - eligible: 使用率の上限に達した枠が無く、使える時間帯の中で、名指しのときだけ使うアカウントでない。reason は選べない訳。
    - known: 控えが在り、古くない（stale でない）。古い控えは使用率の分からない物と同じに扱い、stale を真にする。stale_over は、
      古い控えの最後の値で上限に達していたか。
    - held: 早めに移す目安 early_percent に達した枠が early_reset_hours より先まで戻らないか（lasting_hot。known のときだけ）。
    - shut: 使える時間帯の外か、終わりまで margin_minutes を切ったか。
    - eligible_at: 選べないアカウントがまた選べるようになる時刻（上限に達した枠の切り替わりと、使える時間帯の始まりの遅い方。
      分からなければ None。名指しのときだけ使うアカウントは自動では選べるようにならないので None）。
    - named_ok: 名指しのときだけ使うアカウントで、上限にも時間帯にも外れていない（名指せば使える）か。
    - absent: known なのに null だった枠の名の並び（5 時間の枠の無いアカウントなら ["five_hour"]）。どの枠も null のときは空。"""
    rows = [_row(a, limits, limit_percent, now, running or {}, margin_minutes, early_percent, early_reset_hours) for a in accounts]
    # 並べ替えは安定なので、同じ順の物は設定の順に残る
    return sorted(rows, key=lambda r: (not r["eligible"], not r["known"], r["held"], -(r["score"] or 0), r["running"]))


def named(rows, name):
    """名指したアカウント name を rows（rank の並び）の頭に出す。名指しのときだけ使うアカウントで名指せば使える（named_ok）なら、
    その行を選べる（eligible）にする。ほかの行はそのまま。"""
    row = next((r for r in rows if r["name"] == name), None)
    if row is None:
        return rows
    return [{**row, "eligible": True} if row.get("named_ok") else row] + [r for r in rows if r is not row]


def next_look(rows, now, wait):
    """選べるアカウントを待つときに、次に見直す Unix 時刻。選べるアカウントが在れば now + wait。無ければ、また選べるように
    なる時刻（rank の eligible_at）のうち最も早い物で、now + wait より早くしない（分からなければ now + wait）。"""
    if any(r["eligible"] for r in rows):
        return now + wait
    soon = [r["eligible_at"] for r in rows if r.get("eligible_at") is not None]
    return max(min(soon, default=now + wait), now + wait)


def pct(v):
    return "不明" if v is None else f"{v:g}%"


def left(sec):
    h, m = divmod(max(int(sec), 0) // 60, 60)
    return f"{h} 時間 {m} 分" if h else f"{m} 分"


def why(row, now):
    """順の頭に来た 1 件を選んだ訳を、人が読む 1 文にする。"""
    tail = f"動いている会話 {row['running']} 件"
    if row.get("stale"):
        return f"使用率が分からない（控えが {TRUST_HOURS} 時間より古い。取り直せていない）。{tail}"
    if not row["known"]:
        return f"使用率が分からない（控えが無いか、使用率の枠の無いアカウント）。{tail}"
    at = row["seven_day"]["resets_at"]
    reset = "週の枠の切り替わりの時刻は不明" if at is None else f"週の枠は {left(at - now)}後に切り替わる"
    held = "。使用率の分かるどのアカウントも区切りで早めに移す目安に達しているので、その中で選んだ" if row.get("held") else ""
    five, formula = ((f"5 時間 {pct(row['five_hour']['used'])}", "5 時間の残りの割合 ÷ 週の切り替わりまでの時間")
                     if "five_hour" not in row.get("absent", ()) else
                     ("5 時間の枠なし", "1 ÷ 週の切り替わりまでの時間。5 時間の枠が無いので、その残りの割合は掛けない"))
    return (f"{five}・週 {pct(row['seven_day']['used'])}（{reset}）で、点数 {row['score']:.3f}（{formula}。早く切り替わる物から使い切る）が"
            f"選べるものの中で最も高い{held}。{tail}")


# ---- gh のアカウント ----

def owner_of(repo):
    """OWNER/NAME（https://github.com/OWNER/NAME の形も可）の OWNER。読めなければ None。"""
    m = re.search(r"(?:^|github\.com[/:])([A-Za-z0-9-]+)/[A-Za-z0-9._-]+?(?:\.git)?/?$", repo.strip()) if repo else None
    return m[1] if m else None


def read_owners(path):
    """gh の OWNER → アカウントの対応表を読む。1 行に「OWNER アカウント」、# から行の終わりは注記、OWNER は大文字と小文字を区別しない。
    返すのは小文字の OWNER → アカウント。ファイルが無ければ空。"""
    out = {}
    try:
        text = pathlib.Path(os.path.expanduser(path)).read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            out.setdefault(parts[0].lower(), parts[1])
    return out


def user_for(owner, owners):
    """OWNER の gh のアカウント（対応表 owners は read_owners の形）。無ければ None。"""
    return owners.get(owner.lower()) if owner else None


def _run(argv, env=None):
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


def gh_env(user, base_env, runner=None):
    """base_env の写しに、gh のアカウント user の鍵を GH_TOKEN として入れて返す。base_env は変えない。取り出せなければ TokenError
    （訳に鍵は載せない）。runner は gh を起動する口（試験が差し替える。省くと _run）。"""
    p = (runner or _run)(["gh", "auth", "token", "--user", user], env=dict(base_env))
    token = p.stdout.strip()
    if p.returncode != 0 or not token:
        raise TokenError(f"gh のアカウント {user} の鍵を取り出せない（gh auth status で、ログインしているかを確かめる）: "
                         f"{p.stderr.strip()[:200]}")
    return {**base_env, "GH_TOKEN": token}


# ---- CLI ----

def load_settings(path, env=os.environ):
    """設定のファイル（TOML）を読んで (Settings, 問題の文の並び)。accounts を書かなければ、`claude` 1 つだけのアカウントにする。"""
    import tomllib   # 3.11 から。CLI だけが要る（ライブラリとして読むだけの 3.9 では import しない）
    where = os.path.expanduser(path or env.get(SETTINGS_ENV) or "")
    if not where:
        return None, [f"設定のファイルを --config か環境変数 {SETTINGS_ENV} で指す"]
    try:
        with open(where, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        return None, [f"設定のファイルが無い: {where}"]
    except tomllib.TOMLDecodeError as e:
        return None, [f"設定のファイルを TOML として読めない: {where}（{e}）"]
    s, problems = parse_settings(raw)
    if not s.accounts:
        s = s._replace(accounts=(Account("default", DEFAULT_COMMAND),))
    return s, problems


def _say(msg, code):
    """msg を標準エラーに出し、終わりの値 code を返す。"""
    print(msg, file=sys.stderr)
    return code


def _child(cmd, env):
    """子を起動して終了の値を返す。起動できなければ 127。"""
    cmd = cmd[1:] if cmd[:1] == ["--"] else cmd
    if not cmd:
        return _say("起動するコマンドを -- の後に書く", 2)
    try:
        return subprocess.run(cmd, env=env).returncode
    except OSError as e:
        return _say(f"{cmd[0]} を起動できない（{e.strerror}）", 127)


def _parser():
    """コマンドの引数の表（rank・pick・exec・gh-exec）。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help=f"設定のファイル（TOML）。省くと環境変数 {SETTINGS_ENV}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rank", help="全部のアカウントの順を JSON で出す")
    p = sub.add_parser("pick", help="1 つ選び、名前と起動コマンドと選んだ訳を出す")
    p.add_argument("--json", action="store_true")
    x = sub.add_parser("exec", help="アカウントの CLAUDE_CONFIG_DIR を子の環境に入れてコマンドを起動する")
    x.add_argument("--account", help="名指すアカウント（省くと選ぶ）")
    g = sub.add_parser("gh-exec", help="gh のアカウントの鍵を子の環境にだけ入れてコマンドを起動する")
    who = g.add_mutually_exclusive_group(required=True)
    for opt in ("--user", "--owner", "--repo"):
        who.add_argument(opt)
    g.add_argument("--owners", help=f"OWNER → アカウントの対応表。省くと環境変数 {OWNERS_ENV}")
    for q in (x, g):
        q.add_argument("rest", nargs=argparse.REMAINDER)
    for q in (r, p, x):
        q.add_argument("--now", type=float, help="時刻を固定する（試験用）。省くと今")
    return ap


def _gh_exec(a, env):
    """gh-exec。gh のアカウントの鍵を子の環境にだけ入れて起動し、終わりの値を返す。OWNER が対応表に無ければ、gh の今の設定のまま起動する。"""
    user, owner, table = a.user, a.owner or owner_of(a.repo), a.owners or env.get(OWNERS_ENV)
    if not user:
        if not owner:
            return _say(f"--repo {a.repo} から OWNER を読めない（OWNER/NAME の形で書く）", 2)
        if not table:
            return _say(f"--owner と --repo には、対応表を --owners か環境変数 {OWNERS_ENV} で指す", 2)
        if not os.path.isfile(os.path.expanduser(table)):
            return _say(f"対応表 {table} が無い（--owners か環境変数 {OWNERS_ENV} のパスを確かめる）", 2)
        user = user_for(owner, read_owners(table))
        if not user:
            print(f"対応表に {owner} が無いので、gh の今の設定のまま起動する", file=sys.stderr)
            return _child(a.rest, dict(env))
    try:
        child = gh_env(user, env)
    except TokenError as e:
        return _say(e, 2)
    child.pop("GITHUB_TOKEN", None)   # gh の外のツールが古い鍵を拾わないよう、渡すのは GH_TOKEN だけにする
    return _child(a.rest, child)


def main(argv=None, env=os.environ):
    a = _parser().parse_args(argv)
    if a.cmd == "gh-exec":
        return _gh_exec(a, env)
    s, problems = load_settings(a.config, env)
    if problems:
        return _say("設定の形が違う: " + "／".join(problems), 2)
    now = a.now or time.time()
    rows = rank(s.accounts, read_usage(s.limits_dir, [x.name for x in s.accounts if x.limits]), s.limit_percent, now,
                margin_minutes=s.hours_margin_minutes, early_percent=s.early_percent, early_reset_hours=s.early_reset_hours)
    if a.cmd == "rank":
        print(json.dumps({"accounts": rows}, ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "exec" and a.account:
        rows = named(rows, a.account)
        if not rows or rows[0]["name"] != a.account:
            return _say(f"アカウント {a.account} は設定に無い", 2)
        if not rows[0]["eligible"]:
            return _say(f"アカウント {a.account} は選べない（{rows[0]['reason']}）", 1)
    if not rows or not rows[0]["eligible"]:
        return _say("選べるアカウントが無い: " + "／".join(f"{x['name']}（{x['reason']}）" for x in rows), 1)
    head = rows[0]
    if a.cmd == "pick":
        pick = {"name": head["name"], "command": head["command"], "config_dir": head["config_dir"], "why": why(head, now)}
        print(json.dumps({"pick": pick, "accounts": rows}, ensure_ascii=False, indent=2) if a.json
              else f"{pick['name']}: {pick['command']} — {pick['why']}")
        return 0
    return _child(a.rest, config_env(env, head["config_dir"]))


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")   # Windows の既定の cp1252 などで日本語を書くと落ちるので UTF-8 に直す
    sys.exit(main())
