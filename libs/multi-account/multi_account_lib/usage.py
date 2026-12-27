"""使用率の控え（<limits_dir>/<名前>.json。{"five_hour": {used_percentage, resets_at, updated_at}, "seven_day": {...}}）の読み方。
控えは読むだけで、書くのは使う側。

shared-copy: libs/multi-account/multi_account_lib/usage.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない（決まりは __init__.py）。
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING, Literal, Optional, TypedDict

from .settings import is_num

if TYPE_CHECKING:
    import os
    from collections.abc import Iterable
    from typing import TypeGuard

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["WindowName", "SnapshotWindow", "Snapshot", "WINDOWS", "TRUST_HOURS", "windows_of", "stale", "read_usage"]

WindowName = Literal["seven_day", "five_hour"]
WINDOWS: tuple[WindowName, ...] = ("seven_day", "five_hour")   # 控えの枠の鍵（週の枠を先に）
TRUST_HOURS = 3   # 控えがこれより古ければ当てにしない

# 控えの枠 1 つ。書いた版と取った元によって、無いフィールドと null が在る
SnapshotWindow = TypedDict("SnapshotWindow", {
    "used_percentage": "float | None",
    "resets_at": "float | None",   # 切り替わりの Unix 時刻
    "updated_at": float,           # この枠を書いた Unix 時刻
}, total=False)

# 使用率の控えの 1 ファイル。枠の null は分からない枠（read_usage）。枠のほかは使う側が書く
Snapshot = TypedDict("Snapshot", {
    "seven_day": "SnapshotWindow | None",
    "five_hour": "SnapshotWindow | None",
    "updated_at": float,
    "source": str,                 # 取った元
    "unknown": "list[str]",        # 読み方を知らない値
}, total=False)


def windows_of(snap: Snapshot) -> list[SnapshotWindow]:
    return [w for w in (snap.get("five_hour"), snap.get("seven_day")) if isinstance(w, dict)]


def _full(w: SnapshotWindow, now: float) -> bool:
    """100% に達していて、まだ切り替わっていない枠か。"""
    used, at = w.get("used_percentage"), w.get("resets_at")
    return is_num(used) and used >= 100 and is_num(at) and at > now


def stale(snap: Optional[Snapshot], now: float) -> bool:
    """控えが古くて当てにならないか: どれかの枠の updated_at が TRUST_HOURS より古い。100% の枠がまだ切り替わっていない間は、
    取り直さないので古くない。控えが無ければ False（無いことは呼ぶ側が見る）。"""
    if not isinstance(snap, dict):
        return False
    ws = windows_of(snap)
    if any(_full(w, now) for w in ws):
        return False
    times = [at for w in ws if is_num(at := w.get("updated_at"))]
    return bool(times) and now - min(times) > TRUST_HOURS * 3600   # 時刻の無い控え（試験の形など）は古さが分からないので信じる


def _is_snapshot(raw: object) -> TypeGuard[Snapshot]:
    """JSON を読んだ値が控えの形（表で、どの枠も無い・null・表のどれか）か。"""
    return isinstance(raw, dict) and all(raw.get(k) is None or isinstance(raw[k], dict) for k in WINDOWS)


def read_usage(limits_dir: str | os.PathLike[str], names: Iterable[str]) -> dict[str, Optional[Snapshot]]:
    """<limits_dir>/<名>.json を読む。無い・JSON でない・枠が表でないものは None。枠が null（429 で断られた枠の片方だけが見出しに
    載った控えなど）は、その枠だけ分からないとして読む（全体を None にすると、断られているアカウントを使用率の分からない物として選ぶ）。"""
    out: dict[str, Optional[Snapshot]] = {}
    for n in names:
        try:
            raw = json.loads((pathlib.Path(limits_dir) / f"{n}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        out[n] = raw if _is_snapshot(raw) else None
    return out
