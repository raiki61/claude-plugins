#!/usr/bin/env bash
# プラグインの中のモジュールの依存の向きを、版を固定した Tach（https://github.com/gauge-sh/tach ）で見る。
# 決まりは docs/standards/module-boundaries.md の 2〜4（向きは各プラグインのフォルダの tach.toml に書き、循環を作らない）。
# 回すのは 2 か所: CI の段（.github/workflows/test.yml の tach。pip で同じ版の tach を入れて、この台本を回す）と、軽い検査（scripts/light-check.sh）。
# 回す先は、リポジトリの直下のフォルダのうち tach.toml を持つ物（*/tach.toml）。プラグインの名前は並べない（tach.toml を置けば回り始める）。
# 1 つも無ければ緑で終わる。フォルダごとに cd して `tach check` を打つ（tach は今のフォルダから上へ tach.toml を探す）。
# tach の選び方: PATH の tach が同じ版のときだけ使う。ローカルのマシンに入れる道（uvx で取るなど）は作らない（ローカルで回してよいのは軽い検査と
# 語の直しだけ、の決め〔ルートの CLAUDE.md の「試験」〕の下で、入れるかは持ち主が決める。タスク 9947df）。
# 版は scripts/lint-requirements.txt の tach の行。CI も同じファイルから入れる。
# tach は外へ送る物を持たない（0.35.3 のソースで、ネットワークを使う所は無い）。調べた物の印を、tach.toml の隣の .tach/ に書く
# （中に「*」の .gitignore を置くので、git の作業ツリーは汚れない）。
# 終わりの値: 0 は指摘なし（tach.toml が 1 つも無いときも）、1 は指摘あり、3 は同じ版の tach が無い。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pin() { tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p"; }  # 版の正本 scripts/lint-requirements.txt から読む
TACH_VERSION=$(pin tach)
[ -n "$TACH_VERSION" ] || { echo "tach.sh: scripts/lint-requirements.txt に tach==<版> の行が無い"; exit 1; }
cd "$ROOT" || exit 1
shopt -s nullglob
tomls=(*/tach.toml)
if [ "${#tomls[@]}" -eq 0 ]; then
    echo "tach.sh: tach.toml を持つフォルダが無いので、見る物が無い"
    exit 0
fi
if ! command -v tach >/dev/null 2>&1; then
    echo "tach.sh: tach が PATH に無い（CI は版 $TACH_VERSION を入れて回す）"
    exit 3
fi
got=$(tach --version 2>/dev/null | head -n 1 | tr -d '\r')
if [ "$got" != "tach $TACH_VERSION" ]; then
    echo "tach.sh: PATH の tach が「${got:-版を出さない}」で、版 $TACH_VERSION でない（CI は版 $TACH_VERSION を入れて回す）"
    exit 3
fi
rc=0
for toml in "${tomls[@]}"; do
    dir=${toml%/tach.toml}
    echo "tach.sh: $dir"
    (cd "$dir" && tach check) || rc=1
done
exit "$rc"
