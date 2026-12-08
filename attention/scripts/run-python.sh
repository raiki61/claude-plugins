#!/usr/bin/env bash
# attention の台本（scripts/*.py）を起動する入口。スキルとコマンドの本文が打つ行はこれを通す。
# 使い方: bash run-python.sh [--once] [--min <版>] <台本> [引数...]（--min を省けば 3.9。macOS 付属の python3 の版で、attention の台本はそれで動く）
# 選び方の本体は同じ置き場の vendor/pick-python.sh（正本 libs/pick-python/pick-python.sh の写し。訳はその頭。リポジトリのルートの
# docs/standards/cross-os.md の決まり 1）。ここはこのプラグインの名前・下限・選べないときの知らせに足す一言を決めて読むだけ。
# 選べなければ、訳と直し方を 1 行で stderr に出し、終了の値 1 で終わる。
# shellcheck disable=SC2034  # 下で読む vendor/pick-python.sh が使う
plugin=attention min=3.9 stopped=''
# 同じ置き場は、読んでいるこのファイルの path から取る。Windows の Git Bash は \ 区切りの path で起動されることがあるので、
# / と \ のどちらでも切る（区切りが無ければ今の場所から起動された）
src=${BASH_SOURCE[0]:-$0}
case $src in */* | *\\*) here=${src%[/\\]*} ;; *) here=. ;; esac
# shellcheck source=vendor/pick-python.sh
. "$here/vendor/pick-python.sh"
