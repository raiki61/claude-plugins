#!/usr/bin/env bash
# works-dispatch が Python の台本を起動する入口（フック・herdr のタブバー・サイドバーの作業内容・スキルが書くコマンド）。
# 使い方: bash run-python.sh [--once] [--min <版>] <台本> [引数...]（--min を省けば 3.11。tomllib を使う台本の下限）
# 選び方の本体は同じ置き場の pick-python.sh（各プラグインに同じ本文を写して持つ。訳はその頭）。ここはこのプラグインの名前・
# 省いたときの下限・選べないときの知らせに足す一言を決めて読むだけ。
# shellcheck disable=SC2034  # 下で読む pick-python.sh が使う
plugin=works-dispatch min=3.11 stopped=''
case $0 in */*) here=${0%/*} ;; *) here=. ;; esac
# shellcheck source=pick-python.sh
. "$here/pick-python.sh"
