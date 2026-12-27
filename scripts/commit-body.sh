#!/usr/bin/env bash
# main に入れる前の commit（origin/main..<版>。<版> は引数で、省けば HEAD）のうち、1 行目が feat か fix の物に本文が在るかを、版を固定した gitlint で見る
# （設定と訳はルートの .gitlint の頭。司令塔が決まりで承認した。タスク 776aa1）。回すのは軽い検査（scripts/light-check.sh）と、
# 緑の印で軽い検査を飛ばす push の前のフック（.githooks/pre-push。印は tree を鍵にし、メッセージだけの書き換えを見られないので）で、
# main に入った後の CI では回さない（main に入った commit は書き直せないので、止める意味が無い）。版は scripts/lint-requirements.txt の gitlint-core の行。
# gitlint の選び方は scripts/pinned.sh の頭。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の gitlint か origin/main を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REV="${1:-HEAD}"
. "$ROOT/scripts/pinned.sh"
pinned_tool gitlint-core gitlint 'gitlint, version %s' || exit $?
cd "$ROOT" || exit 1
git rev-parse --verify -q origin/main >/dev/null || { echo "commit-body.sh: origin/main が無いので、main に入れる前の commit を決められない"; exit 3; }
[ -n "$(git rev-list "origin/main..$REV")" ] || exit 0
"${PINNED[@]}" --config .gitlint --ignore-stdin --commits "origin/main..$REV" && exit 0
echo "commit-body.sh: 上の commit は 1 行目が feat か fix なのに本文が無い。利用者に効く違い（足した口・変えた動き・直した不具合）を本文に書くか、"
echo "  利用者に効かない後追いの直し（指摘を直しただけなど）なら 1 行目の型を refactor・docs などにする（docs/releasing.md の「作業ブランチで」）。"
echo "  直し方: 最後の commit は git commit --amend、前の commit は git rebase で書き直す"
exit 1
