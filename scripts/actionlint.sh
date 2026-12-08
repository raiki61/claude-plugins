#!/usr/bin/env bash
# workflow（.github/workflows/）の書き方を、版を固定した actionlint で見る。回すのは 2 か所: 軽い検査（scripts/light-check.sh）と、
# CI の段（.github/workflows/test.yml の actionlint。pip で同じ版の actionlint-py を入れて、この台本を回す）。
# 足した訳: 前は tests/run.sh の CI_LINT_OK が test.yml を YAML の読み手（PyYAML）で読むだけだった。PyYAML は重複した key を黙って後勝ちで
# 読み、test.yml のほかの workflow は誰も読まなかった。actionlint は重複した key・式の型・runner の名前・危ない式の展開を、全部の workflow で見る
# （https://github.com/rhysd/actionlint 。Anthropic の buffa の CI も回す: https://github.com/anthropics/buffa/blob/main/.github/workflows/ci.yml ）。
# 版は scripts/lint-requirements.txt の actionlint-py の行（PyPI の actionlint-py の版。頭の 3 つが actionlint の版）。CI も同じファイルから入れる。
# actionlint の選び方: PATH の actionlint が同じ版ならそれ、無ければ uvx で同じ版を取る（初回だけ PyPI から取る。actionlint-py は
# 作るときに GitHub の release から本体を落とす）。run: の中のシェルは、CI と同じ版の shellcheck（scripts/lint-requirements.txt の shellcheck-py）が
# 用意できるときだけ actionlint に渡して見させ、用意できなければ渡さない（ローカルの別の版の shellcheck で、ローカルと CI の答えを割らない）。
# pyflakes は渡さない（shell: python の段が無い。ローカルに在るかで答えを割らない）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の actionlint を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p"; }  # 版の正本 scripts/lint-requirements.txt から読む
ACTIONLINT_PY=$(pin actionlint-py)
sc_py=$(pin shellcheck-py)
[ -n "$ACTIONLINT_PY" ] && [ -n "$sc_py" ] || { echo "actionlint.sh: scripts/lint-requirements.txt に actionlint-py==<版> か shellcheck-py==<版> の行が無い"; exit 1; }
want="${ACTIONLINT_PY%.*}"
if command -v actionlint >/dev/null 2>&1 && [ "$(actionlint -version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    al=(actionlint)
elif command -v uvx >/dev/null 2>&1 && [ "$(uvx --from "actionlint-py==$ACTIONLINT_PY" actionlint -version 2>/dev/null | head -n 1 | tr -d '\r')" = "$want" ]; then
    al=(uvx --from "actionlint-py==$ACTIONLINT_PY" actionlint)
else
    echo "actionlint.sh: 版 $want の actionlint を用意できない（PATH に同じ版が無く、uvx でも取れない。uv を入れるか、pip install actionlint-py==$ACTIONLINT_PY）"
    exit 3
fi
sc_want="version: ${sc_py%.*}"
sc=""
if command -v shellcheck >/dev/null 2>&1 && shellcheck --version 2>/dev/null | tr -d '\r' | grep -qx "$sc_want"; then
    sc=$(command -v shellcheck)
elif command -v uvx >/dev/null 2>&1; then
    # uvx の環境の bin に在る shellcheck の置き場を引く（actionlint は実行するファイルのパスを受ける）
    cand=$(uvx --from "shellcheck-py==$sc_py" python -c 'import os, sys; print(os.path.join(os.path.dirname(sys.executable), "shellcheck"))' 2>/dev/null | tr -d '\r')
    if [ -n "$cand" ] && [ -x "$cand" ] && "$cand" --version 2>/dev/null | tr -d '\r' | grep -qx "$sc_want"; then
        sc=$cand
    fi
fi
[ -n "$sc" ] || echo "actionlint.sh: 版 ${sc_py%.*} の shellcheck が無いので、run: の中のシェルは見ない（CI の段は見る）"
cd "$ROOT" || exit 1
"${al[@]}" -shellcheck="$sc" -pyflakes= || exit 1
