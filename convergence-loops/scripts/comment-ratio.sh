#!/usr/bin/env bash
# 対象差分の追加行に占める注釈（コメント・docstring）の行数と比率を出す。
# 数えるのは Python と C 系コメント（`//` `/* */`）の言語だけ——それ以外（`#` 系の
# Ruby・Shell 等）と文書は、行数で別に測れ。
#
# review-loop の P4（ratchet 検出の scalar 記録）が使う。ラウンド間で比べるのが目的なので、
# 誰がいつ測っても同じ数字が出ることが要件——手計測に戻すとその前提が崩れる。
#
# **未追跡の新規ファイルは事前に `git add -N` で差分に載せろ。** 載せないと git diff に
# 現れず数えられない。載っていない対象言語のファイルは出力に列挙する——「計測漏れの 0」と
# 「本当に対象ファイルが無い 0」が同じ出力になるのを防ぐのが目的で、区別が付けば足りる。
# **両者が原理的に区別できなくなる場合（追加行が 1 行も無く、かつ未追跡の対象ファイルが
# ある）だけ exit 2 で止まる。** 数えられた場合に無関係な未追跡ファイルで止めるな——
# 実開発の作業ツリーには下書き・診断用スクリプトが普通に在り、P4 が本来の目的と無関係な
# 理由で毎回止まる。
#
# 測る範囲は git が見えているファイルだけ。`.gitignore` されたファイルは列挙にも計測にも
# 現れない（`git ls-files --others --exclude-standard` の守備範囲）。**「漏れがあれば必ず
# 止まる」ではない**——止まるのは上の 1 条件だけで、それ以外は列挙で見せる。
#
# 使い方: bash comment-ratio.sh [--json] <BASE の SHA> [<比較先の ref>]
#   比較先を省略すると作業ツリーと比べる。
#   --json を付けると、標準出力に JSON の 1 個だけを出す（プログラムが読む口）:
#   {"scalars": {"added_lines": N, "comment_lines": N[, "comment_ratio_pct": N]}, "unmeasured": [未計測のファイル]}
#   comment_ratio_pct は追加行が 0 のときだけ無い。付けないときの `scalars: k=v` の行は人と手順書の writer が読む物で、
#   プログラムに読ませない（docs/standards/machine-readable-values.md の決まり 1）。
#
# 終了コード: 0 測れた / 2 測れなかった。**計測不成立を 0 で返すな**——「注釈 0%」と
# 区別が付かず、測れていない数字がラウンド間の比較に混じる。
set -euo pipefail

# `${1:?...}` は使わない——bash の既定で **exit 1** になり、下の「0 測れた / 2 測れなかった」の
# 契約から外れる（引数が違うのは計測不成立であって、1 は契約に無い値）。
JSON=0
if [ "${1:-}" = "--json" ]; then
    JSON=1
    shift
fi
if [ $# -lt 1 ] || [ $# -gt 2 ]; then
    echo "comment-ratio: usage: comment-ratio.sh [--json] <BASE-sha> [<ref>]" >&2
    exit 2
fi
BASE="$1"
REF="${2:-}"

# 数える中身は同じフォルダの comment_ratio.py（このファイルは引数を見て Python を選ぶだけ。2026-12-08 までは下に埋め込んでいた）。
# Python は同じフォルダの run-python.sh で選ぶ（python3・python・版の付いた名前・py -3 の順に、実際に起きて 3.12 以上の物。Windows の
# python3 が Microsoft Store へ誘う代わりの物に当たっても先へ進む）。選べなければ run-python.sh は 127 で終わるので、
# 測れなかった 2 に直す（見つからないまま進むと空の集計が出る）。
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
rc=0
"$BASH" "$HERE/run-python.sh" "$HERE/comment_ratio.py" "$BASE" "$REF" "$JSON" || rc=$?
[ "$rc" -ne 127 ] || exit 2
exit "$rc"
