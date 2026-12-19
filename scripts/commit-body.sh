#!/usr/bin/env bash
# main に入れる前の commit（origin/main..<版>。<版> は引数で、省けば HEAD）のうち、1 行目が feat か fix の物に本文が在るかを、版を固定した gitlint で見る
# （設定と訳はルートの .gitlint の頭。司令塔が決まりで承認した。タスク 776aa1）。回すのは軽い検査（scripts/light-check.sh）と、
# 緑の印で軽い検査を飛ばす push の前のフック（.githooks/pre-push。印は tree を鍵にし、メッセージだけの書き換えを見られないので）で、
# main に入った後の CI では回さない（main に入った commit は書き直せないので、止める意味が無い）。版は scripts/lint-requirements.txt の gitlint-core の行。
# gitlint の選び方: PATH の gitlint が同じ版ならそれ、無ければ uvx で同じ版を取る（初回だけ PyPI から取り、後は uv の cache）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の gitlint か origin/main を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REV="${1:-HEAD}"
pin() { tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p"; }  # 版の正本 scripts/lint-requirements.txt から読む
GITLINT=$(pin gitlint-core)
[ -n "$GITLINT" ] || { echo "commit-body.sh: scripts/lint-requirements.txt に gitlint-core==<版> の行が無い"; exit 1; }
want="gitlint, version $GITLINT"
if command -v gitlint >/dev/null 2>&1 && [ "$(gitlint --version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    gl=(gitlint)
elif command -v uvx >/dev/null 2>&1 && [ "$(uvx --from "gitlint-core==$GITLINT" gitlint --version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    gl=(uvx --from "gitlint-core==$GITLINT" gitlint)
else
    echo "commit-body.sh: 版 $GITLINT の gitlint を用意できない（PATH に同じ版が無く、uvx でも取れない。uv を入れるか、pip install gitlint-core==$GITLINT）"
    exit 3
fi
cd "$ROOT" || exit 1
git rev-parse --verify -q origin/main >/dev/null || { echo "commit-body.sh: origin/main が無いので、main に入れる前の commit を決められない"; exit 3; }
[ -n "$(git rev-list "origin/main..$REV")" ] || exit 0
"${gl[@]}" --config .gitlint --ignore-stdin --commits "origin/main..$REV" && exit 0
echo "commit-body.sh: 上の commit は 1 行目が feat か fix なのに本文が無い。利用者に効く違い（足した口・変えた動き・直した不具合）を本文に書くか、"
echo "  利用者に効かない後追いの直し（指摘を直しただけなど）なら 1 行目の型を refactor・docs などにする（docs/releasing.md の「作業ブランチで」）。"
echo "  直し方: 最後の commit は git commit --amend、前の commit は git rebase で書き直す"
exit 1
