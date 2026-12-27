#!/usr/bin/env bash
# 型を書き終えた Python のファイルを、版を固定した mypy（https://mypy.readthedocs.io/ ）で見る。見るファイルと強さはルートの mypy.ini。
# 辞書のまま受け渡す値（ログの射影・順番待ちの件）のフィールドの名前の打ち間違いと、引数の渡し違いを、試験を走らせずに止める。
# pyright でなく mypy にした訳: 止めたい型はどちらも同じに拾い（TypedDict の [] の外れた鍵・値のクラスの無いフィールド）、mypy は PyPI の 1 つで動く。
# pyright の PyPI の物は包みで、Node と npm の本体を実行のときに取りに行くので、版を固定する物が 1 つ増える。
# 回すのは 2 か所: 軽い検査（scripts/light-check.sh）と CI の段（.github/workflows/test.yml の typecheck）。版は scripts/lint-requirements.txt の mypy の行。
# mypy の選び方は scripts/pinned.sh の頭。前に見た結果の控え（.mypy_cache/）は使わない（全部見直しても 1 秒かからない）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版の mypy を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/pinned.sh"
pinned_tool mypy mypy 'mypy %s (compiled: yes)' || exit $?
cd "$ROOT" || exit 1
"${PINNED[@]}" --config-file mypy.ini --cache-dir /dev/null || exit 1
