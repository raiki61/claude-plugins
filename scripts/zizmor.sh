#!/usr/bin/env bash
# GitHub Actions の設定（.github/ の workflow と同じリポジトリの action）を、版を固定した zizmor（https://docs.zizmor.sh/ ）で見る。
# 外の action を commit の SHA で固定しているか（監査 unpinned-uses）、行末の版の注が SHA と食い違わないか（ref-version-mismatch。GitHub の
# API を引くので GH_TOKEN が在るときだけ）、ほかの既定の監査（checkout の資格情報の残り・cache の汚染など）を見る。
# 前の自前の scripts/action-pins.py を置き換えた（タスク f48a3a。版の注が無いだけの行は見なくなる。業界の標準に合わせる線で受け入れた）。
# 回すのは 2 か所: 軽い検査（scripts/light-check.sh）と CI の段（.github/workflows/test.yml の zizmor）。版は scripts/lint-requirements.txt の zizmor の行。
# zizmor の選び方: PATH の zizmor が同じ版ならそれ、無ければ uvx で同じ版を取る（初回だけ PyPI から取り、後は uv の cache）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の zizmor を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p"; }  # 版の正本 scripts/lint-requirements.txt から読む
ZIZMOR=$(pin zizmor)
[ -n "$ZIZMOR" ] || { echo "zizmor.sh: scripts/lint-requirements.txt に zizmor==<版> の行が無い"; exit 1; }
want="zizmor $ZIZMOR"
if command -v zizmor >/dev/null 2>&1 && [ "$(zizmor --version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    zz=(zizmor)
elif command -v uvx >/dev/null 2>&1 && [ "$(uvx "zizmor@$ZIZMOR" --version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    zz=(uvx "zizmor@$ZIZMOR")
else
    echo "zizmor.sh: 版 $ZIZMOR の zizmor を用意できない（PATH に同じ版が無く、uvx でも取れない。uv を入れるか、pip install zizmor==$ZIZMOR）"
    exit 3
fi
net=()
if [ -z "${GH_TOKEN:-}" ]; then
    unset GH_TOKEN   # 空の GH_TOKEN を zizmor は誤りとして止めるので消し、API を引く監査を外して回す
    net=(--offline)
fi
cd "$ROOT" || exit 1
# net の空の配列は bash 3.2（macOS）の set -u で落ちるので、在るときだけ展開する
"${zz[@]}" ${net[@]+"${net[@]}"} --quiet .github || exit 1
