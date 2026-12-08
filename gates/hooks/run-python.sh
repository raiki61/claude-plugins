#!/usr/bin/env bash
# gates が Python の台本を起動する入口（フックと、SKILL.md が書く手で打つコマンド）。
# 使い方: bash run-python.sh [--once] [--min <版>] <台本> [引数...]（--min を省けば 3.9。macOS 付属の版で、gates の台本が動く下限）
# 選び方の本体は同じ置き場の vendor/pick-python.sh（正本 libs/pick-python/pick-python.sh の写し。訳はその頭）。ここはこのプラグインの名前・
# 省いたときの下限・選べないときの知らせに足す一言を決めて読むだけ。
# shellcheck disable=SC2034  # 下で読む vendor/pick-python.sh が使う
plugin=gates min=3.9 stopped='ので、ゲートのフックが動いていない'
# 同じ置き場は、読んでいるこのファイルの path から取る。Windows の Git Bash は \ 区切りの path で起動されることがあるので、
# / と \ のどちらでも切る（区切りが無ければ今の場所から起動された）
src=${BASH_SOURCE[0]:-$0}
case $src in */* | *\\*) here=${src%[/\\]*} ;; *) here=. ;; esac
# shellcheck source=vendor/pick-python.sh
. "$here/vendor/pick-python.sh"
