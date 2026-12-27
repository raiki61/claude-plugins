#!/usr/bin/env bash
# リポジトリの .sh を、CI と同じ版の shellcheck（-S warning）で見る。回すのは 2 か所: 軽い検査（scripts/light-check.sh。
# main へ入れるゲートと main への push の前のフック）と tests/run.sh。CI の段（.github/workflows/test.yml の shellcheck）は
# pip で同じ版を入れて回す。版は scripts/lint-requirements.txt の shellcheck-py の行（CI も同じファイルから入れる）。
# 足した訳: ゲートが shellcheck を回さず、shellcheck の指摘は main に入った後の CI で初めて赤になった
# （2026-11-18 の run 44272400817。tests/run.sh の trap の SC2154 で test の全 job が赤。タスク c2aa8f）。
# 版の合う shellcheck の選び方は scripts/pinned.sh の頭。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の shellcheck を用意できない（uv が無い・PyPI に届かない）。
# 3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/pinned.sh"
pinned_tool shellcheck-py shellcheck 'version: %s' || exit $?
files=()
while IFS= read -r f; do files+=("$f"); done < <(find "$ROOT" -name "*.sh" -not -path "*/.git/*" | sort)
[ "${#files[@]}" -gt 0 ] || { echo "shellcheck.sh: 見る .sh が 1 本も無い（置き場の探し方が壊れている）"; exit 1; }
"${PINNED[@]}" -S warning "${files[@]}" || exit 1
