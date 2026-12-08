#!/usr/bin/env bash
# convergence-loops が Python の台本を起動する入口（スキルの手順書のコマンドの行と comment-ratio.sh）。
# 使い方: bash run-python.sh [--min <版>] <台本> [引数...]（--min を省けば 3.12。README の「Dependencies」の下限で、CI が測っている版）
# 選び方の本体は同じ置き場の vendor/pick-python.sh（正本 libs/pick-python/pick-python.sh の写し。訳はその頭）。ここはこのプラグインの名前・
# 省いたときの下限・選べないときの知らせに足す一言・選べないときの終了の値を決めて読むだけ。
# 選べないときの終了の値を 127（シェルの「コマンドが無い」と同じ値）にするのは、1 や 2 だと検証器がそれぞれ意味を持たせている値
# （review-record.py の 1 は阻害要因あり、2 は記録が不正）と混ざるため。comment-ratio.sh も 127 を見て「測れなかった」に直す。
# shellcheck disable=SC2034  # 下で読む vendor/pick-python.sh が使う
plugin=convergence-loops min=3.12 stopped='' missing_status=127
# 同じ置き場は、読んでいるこのファイルの path から取る。Windows の Git Bash は \ 区切りの path で起動されることがあるので、
# / と \ のどちらでも切る（区切りが無ければ今の場所から起動された）
src=${BASH_SOURCE[0]:-$0}
case $src in */* | *\\*) here=${src%[/\\]*} ;; *) here=. ;; esac
# shellcheck source=vendor/pick-python.sh
. "$here/vendor/pick-python.sh"
