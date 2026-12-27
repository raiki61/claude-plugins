#!/usr/bin/env bash
# workflow（.github/workflows/）の書き方を、版を固定した actionlint で見る。回すのは 2 か所: 軽い検査（scripts/light-check.sh）と、
# CI の段（.github/workflows/test.yml の actionlint。pip で同じ版の actionlint-py を入れて、この台本を回す）。
# 足した訳: 前は CI の設定の検査（今は tests/py/test_workflows.py）が test.yml を YAML の読み手（PyYAML）で読むだけだった。PyYAML は重複した key を黙って後勝ちで
# 読み、test.yml のほかの workflow は誰も読まなかった。actionlint は重複した key・式の型・runner の名前・危ない式の展開を、全部の workflow で見る
# （https://github.com/rhysd/actionlint 。Anthropic の buffa の CI も回す: https://github.com/anthropics/buffa/blob/main/.github/workflows/ci.yml ）。
# 版は scripts/lint-requirements.txt の actionlint-py の行（PyPI の actionlint-py の版。頭の 3 つが actionlint の版）。CI も同じファイルから入れる。
# actionlint の選び方は scripts/pinned.sh の頭（uvx で取る actionlint-py は、作るときに GitHub の release から本体を落とす）。
# run: の中のシェルは、CI と同じ版の shellcheck（scripts/lint-requirements.txt の shellcheck-py）が
# 用意できるときだけ actionlint に渡して見させ、用意できなければ渡さない（ローカルの別の版の shellcheck で、ローカルと CI の答えを割らない）。
# pyflakes は渡さない（shell: python の段が無い。ローカルに在るかで答えを割らない）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の actionlint を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/pinned.sh"
sc_py=$(pin shellcheck-py) || exit 1
pinned_tool actionlint-py actionlint '%s' || exit $?
al=("${PINNED[@]}")
sc=""   # actionlint に渡す shellcheck のファイルのパス（actionlint は実行するファイルのパスを受ける）
if pinned_tool shellcheck-py shellcheck 'version: %s' >/dev/null; then
    if [ "${PINNED[0]}" = uvx ]; then
        # uvx の環境の bin に在る shellcheck の置き場を引く
        sc=$("${PINNED[@]:0:3}" python -c 'import os, sys; print(os.path.join(os.path.dirname(sys.executable), "shellcheck"))' 2>/dev/null | tr -d '\r')
        [ -x "$sc" ] || sc=""
    else
        sc=$(command -v shellcheck)
    fi
fi
[ -n "$sc" ] || echo "actionlint.sh: 版 ${sc_py%.*} の shellcheck が無いので、run: の中のシェルは見ない（CI の段は見る）"
cd "$ROOT" || exit 1
"${al[@]}" -shellcheck="$sc" -pyflakes= || exit 1
