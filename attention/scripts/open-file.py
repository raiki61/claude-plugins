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

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import open_file  # noqa: E402 — 本体

if __name__ == "__main__":
    # 訳と結果は日本語なので、標準出力を UTF-8 にする（Windows の既定 cp1252 では print した時点で落ちる）
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(open_file.main())
