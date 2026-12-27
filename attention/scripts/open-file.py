"""attention-open（attention/bin/）の中身: ホームの下のファイルを、行を指して、フォーカスを取らずに VS Code で開く。

使い方: attention-open <path> [<行>]
- 開くのは、フォーカスを取らずに開く拡張（attention/vscode-opener/。/catchup setup が入れる）。動いている窓のすべてで開く
- タブはプレビューにしない（code -g で開いたのと同じ。続けて開いても前のタブが置き換わらない）
- 終了の値: 0 は 1 つ以上の窓で開いた。1 は開いていない（拡張が入っていない・古い・動いている窓が無い・応えない・開けなかった）。
  2 は引数の誤り（ファイルが無い・ホームの外・行が 1 以上の整数でない）。訳は stderr に 1 行
- 開けないときに code の CLI（code -r -g）へは戻さない。CLI はフォーカスを取る（attention/docs/catchup-spec.md の 5.10。
  持ち主 2026-12-08「ひらいていいけど、フォーカスは取らないで」。タスク 27f20b）
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from collections.abc import Sequence

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "lib"))
import vscode_opener  # noqa: E402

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


if __name__ == "__main__":
    # 訳と結果は日本語なので、標準出力を UTF-8 にする（Windows の既定 cp1252 では print した時点で落ちる）
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
