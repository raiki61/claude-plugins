#!/usr/bin/env python3
"""プラグインの Stop フックの入口（`python3 orders.py stop`。hooks/hooks.json が指すパスなので替えない）。判定の本体は stops.py（stops.stop_hook）。
部署でない場所では何もしない。差し戻しの文は stops.stop_reason が決める（結果報告の後の文は stops.stop_after）。

依頼の流れ（--ask）は askflow.py に在る。前はこのファイルに在り、Stop フックがターンごとに頼む流れの部品まで読んでいた（タスク a54539）。
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import py311  # noqa: E402,F401 読むだけで版を確かめる
    import stops  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # Stop のフックはどの会話の終わりにも走るので、古い Python（tomllib の無い 3.10 以前）でも traceback を出さず、短い言葉で
    # 知らせて会話を止めない（終了の値 1 は、Claude Code が会話を止めない誤りとして stderr を見せる）。ターンごとに出さず、
    # 会話ごとに 1 回だけ出す（hooks/run-python.sh の --once と同じ。会話の id はフックの入力から読む）
    try:
        _got: Payload = json.loads(sys.stdin.read() or "{}")
        _sid = (_got or {}).get("session_id") or "none"
    except ValueError:
        _sid = "none"
    _mark = pathlib.Path(tempfile.gettempdir()) / f"works-dispatch-no-python-{_sid}"
    if _mark.exists():
        sys.exit(0)
    try:
        _mark.touch()
    except OSError:  # noqa: S110 印を書けなくても続ける
        pass
    print(f"works-dispatch: 止まる前のフックを動かせない（Python 3.11 以上が要る: {_e}）", file=sys.stderr)
    sys.exit(1)

if typing.TYPE_CHECKING:
    from porttypes import Payload

for _s in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        try:
            sys.exit(stops.stop_hook())
        except Exception as e:  # フックの誤りで会話を止めない。訳は利用者に見せる（終了の値 1 は止めずに stderr を出す）
            print(f"works-dispatch の Stop フックが動かなかった: {e}", file=sys.stderr)
            sys.exit(1)
    print("使い方: python3 orders.py stop（Stop フックとして。--ask・--deliver は dispatch.py から）", file=sys.stderr)
    sys.exit(2)
