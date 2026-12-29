#!/usr/bin/env python3
"""入口の --queue-run（works-dispatch の外のツールが、メインブランチへ入れる列に並んで 1 つのコマンドを走らせる）。dispatch.py の一部で、
landing.py と同じ入口の層に置く。

`dispatch.py [--repo <代表の clone>] --queue-run -- <コマンド> [<引数> ...]` は、打った場所（か --repo）の会社の形の [land] の queue の列
（nodes/landqueue.py）に申し出て、先頭を取ってからコマンドを打った場所で走らせ、終わったら列を抜けて次に渡す。--land と同じ列なので、
同じ clone（worktree を含む）で同時に走る --land とも 1 本ずつ通る。
- コマンドはシェルを通さずに起動し、標準入出力と環境はそのまま渡す。列で待つ間の行と止めた訳は標準エラーに出す（標準出力はコマンドの物）。
- 終了の値はコマンドの物。シグナルで落ちたら 128 + その番号（シェルと同じ）。コマンドを走らせる前に止めたときは、GNU の env・nice と
  同じに分ける: 列に入れない（会社の形が読めない・[land] に queue が無い・列のフォルダを書けない）は 125、コマンドが在るのに起動できない
  は 126、コマンドが見つからないは 127。
- コマンドが走っている間に Ctrl-C・SIGTERM・SIGHUP を受けても、列はコマンドが終わるまで持つ（Ctrl-C は同じプロセスグループのコマンドにも
  届き、SIGTERM と SIGHUP はコマンドに送り直す）。先に列を抜けると、次の処理がまだ走っているコマンドと同時に push しうるため。
  SIGKILL で落ちたときだけは持てない（OS がロックを外す）。
- 札は名乗らない（束に乗らず、1 本で通る）。待つ長さに上限は置かない（期限を足さない決まり D5）。
"""

from __future__ import annotations

import contextlib
import errno
import os
import signal
import subprocess
import sys
import threading
import typing

import config
import gitx
from kit.outcome import Refused
from nodes import land, landqueue, tree

if typing.TYPE_CHECKING:
    import types
    from collections.abc import Callable, Sequence
    from wiring import Ports

QUEUE_FAILED = 125   # 列に入れずコマンドを走らせなかった（GNU の env が自分の誤りで返す値と同じ）
FORWARD = tuple(getattr(signal, n) for n in ("SIGTERM", "SIGHUP") if hasattr(signal, n))   # コマンドに送り直す合図


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _wait_out(child: subprocess.Popen[bytes]) -> int:
    """child が終わるまで待って終了の値を返す。"""
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:   # noqa: S112 Ctrl-C は同じプロセスグループのコマンドにも届いている。コマンドが終わるのを待つ
            continue


def _run(command: Sequence[str]) -> int:
    """command を走らせ、終わるまで待って終了の値を返す。待つ間の合図はコマンドに送り直し、コマンドより先に抜けない。

    合図の受け手はコマンドを起動する前に据える。起動した後に据えると、起動の途中から据えるまでに届いた SIGTERM は元の受け手が受けて
    （既定なら --queue-run だけが落ちて列を抜け、コマンドは走り続ける）コマンドへ送り直されない。起動の途中に届いた合図は控えて、
    起動してから送る。"""
    child: subprocess.Popen[bytes] | None = None
    pending: list[int] = []
    old: dict[signal.Signals, typing.Any] = {}   # 値は signal.signal の返す前の受け手
    if threading.current_thread() is threading.main_thread():   # 合図の受け手は主のスレッドでしか替えられない

        def forward(signum: int, frame: types.FrameType | None) -> None:
            if child is None:   # まだ起動していない。起動してから送る
                pending.append(signum)
                return
            with contextlib.suppress(OSError):
                child.send_signal(signum)
        old = {s: signal.signal(s, forward) for s in FORWARD}
    try:
        child = subprocess.Popen(command)
        for signum in pending:
            with contextlib.suppress(OSError):
                child.send_signal(signum)
        return _wait_out(child)
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def _queue_of(repo: config.Repo, ports: Ports, config_path: str | None) -> str | Refused:
    """会社の形の [land] の queue が指す、列の置き場。会社の形を読めないか queue が無ければ訳。"""
    info = tree.read_info(repo.source, config.folder_of(config_path, os.environ),
                          committed=lambda root: tree.committed_info(root, ports.git))
    rules = land.read_rules(info.get("path"), None, info.get("text"))
    if rules["problems"]:
        return Refused("取り込みの決まりが読めない: " + " / ".join(rules["problems"]))
    if not rules["queue"]:
        return Refused("会社の形の [land] に queue が無い")
    common = ports.git.common_dir(repo.source)
    assert common is not None   # 代表の clone なので git の場所
    return os.path.join(common, rules["queue"])


def main(repo: config.Repo, command: Sequence[str], ports: Ports, config_path: str | None = None, run: Callable[[Sequence[str]], int] = _run) -> int:
    """--queue-run -- <コマンド>。列の先頭を取ってから command（引数の並び）を run で走らせ、その終了の値を返す。"""
    if not command:
        _say("止めた: --queue-run の後に -- と走らせるコマンドを書く（例 --queue-run -- git push origin HEAD:master）")
        return 2
    try:
        queue = _queue_of(repo, ports, config_path)
    except (OSError, gitx.GitError) as e:
        queue = Refused(f"会社の形を読めない（{e}）")
    if isinstance(queue, Refused):
        _say(f"止めた: メインブランチへ入れる列に入れない: {queue.why}。コマンドは走らせていない")
        return QUEUE_FAILED
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(landqueue.turn(queue, say=_say))
        except OSError as e:
            _say(f"止めた: メインブランチへ入れる列（{queue}）に入れない: {e}。コマンドは走らせていない")
            return QUEUE_FAILED
        except KeyboardInterrupt:
            return 130
        try:
            code = run(command)
        except OSError as e:
            _say(f"止めた: コマンド {command[0]} を起動できない（{e}）")
            code = 127 if e.errno == errno.ENOENT else 126
    return 128 - code if code < 0 else code
