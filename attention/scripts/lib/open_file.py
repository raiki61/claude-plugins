"""attention-open の本体。使い方と終了の値は、入口 open-file.py の docstring。

入口は起動だけを持つ。名前にハイフンが在って import できず、型の検査から見えないため。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from collections.abc import Sequence

import vscode_opener

PROTO = 2  # ホームの下のファイルと行を受ける拡張の頼みの版（extension.js の PROTO）
SETUP = "/catchup setup で入れ、VS Code の窓で Developer: Reload Window を打つ"


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="attention-open", description="ホームの下のファイルを、フォーカスを取らずに VS Code で開く")
    ap.add_argument("path", help="開くファイル")
    ap.add_argument("line", nargs="?", type=int, help="カーソルを置く行（1 から数える）")
    return ap.parse_args(argv)


def target(path: str, home: pathlib.Path) -> pathlib.Path:
    """開くファイルの実の path。開けない引数なら、訳の 1 行を ValueError で投げる（拡張も同じ線で断る）。"""
    real = pathlib.Path(path).expanduser().resolve()
    if not real.is_file():
        raise ValueError(f"通常のファイルでない: {real}")
    if not real.is_relative_to(pathlib.Path(home).resolve()):
        raise ValueError(f"ホーム（{home}）の下でない: {real}")
    return real


def not_running(home: pathlib.Path) -> str:
    """頼める拡張が無い訳の 1 行。"""
    if vscode_opener.receivers(home):
        return f"動いている拡張が古い（ファイルと行を受けない版）。{SETUP}（入れ直してあれば読み直しだけ）"
    if vscode_opener.installed_dirs(home):
        return "フォーカスを取らずに開く拡張は入っているが、動いている窓が無い（VS Code を繋ぐか、入れた後なら窓を読み直す）"
    return f"フォーカスを取らずに開く拡張が入っていない。{SETUP}"


def main(argv: Sequence[str] | None = None, home: str | os.PathLike[str] | None = None) -> int:
    args = parse(argv)
    home = pathlib.Path(home or pathlib.Path.home())
    if args.line is not None and args.line < 1:
        print("attention-open: 行は 1 以上の整数", file=sys.stderr)
        return 2
    try:
        path = target(args.path, home)
    except ValueError as e:
        print(f"attention-open: {e}", file=sys.stderr)
        return 2
    got = vscode_opener.request_open(path, None, home, line=args.line, preview=False, proto=PROTO)
    if got is None:
        print(f"attention-open: 開いていない（{not_running(home)}）", file=sys.stderr)
        return 1
    waited, acks = got
    opened = sum(1 for a in acks if a.ok)
    if opened:
        print(f"VS Code の窓 {opened} 個で、フォーカスを取らずに開いた: {path}" + (f":{args.line}" if args.line else ""))
        return 0
    why = (f"拡張の答え: {acks[0].error or '訳なし'}" if acks
           else f"拡張が {waited} 個の窓で動いているはずが、{vscode_opener.ACK_WAIT_SEC} 秒のうちに応えなかった")
    print(f"attention-open: 開いていない（{why}）", file=sys.stderr)
    return 1
