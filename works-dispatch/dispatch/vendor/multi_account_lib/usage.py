"""使用率の控え（<limits_dir>/<名前>.json。{"five_hour": {used_percentage, resets_at, updated_at}, "seven_day": {...}}）の読み方。
控えは読むだけで、書くのは使う側。

shared-copy: libs/multi-account/multi_account_lib/usage.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない（決まりは __init__.py）。
"""

import json
import pathlib

from .settings import is_num

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["WINDOWS", "TRUST_HOURS", "windows_of", "stale", "read_usage"]

WINDOWS = ("seven_day", "five_hour")   # 控えの枠の鍵（週の枠を先に）
TRUST_HOURS = 3   # 控えがこれより古ければ当てにしない


def windows_of(snap):
    return [w for w in (snap.get("five_hour"), snap.get("seven_day")) if isinstance(w, dict)]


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
