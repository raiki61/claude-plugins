#!/usr/bin/env bash
# 型を書き終えた Python のファイルを、版を固定した mypy（https://mypy.readthedocs.io/ ）で見る。見るファイルと強さは、プラグインごとの mypy.ini。
# 回す先は、git が追う mypy.ini（どのフォルダに在っても。*/mypy.ini）の全部で、1 つずつ回す。プラグインの名前は並べない（mypy.ini を置けば回り始める）。
# 1 つの設定にまとめないのは、ソースのルートがプラグインごとに違い、同じ名前の部品（kit など）が在るため。
# 辞書のまま受け渡す値（ログの射影・順番待ちの件）のフィールドの名前の打ち間違いと、引数の渡し違いを、試験を走らせずに止める。
# pyright でなく mypy にした訳: 止めたい型はどちらも同じに拾い（TypedDict の [] の外れた鍵・値のクラスの無いフィールド）、mypy は PyPI の 1 つで動く。
# pyright の PyPI の物は包みで、Node と npm の本体を実行のときに取りに行くので、版を固定する物が 1 つ増える。
# 回すのは 2 か所: 軽い検査（scripts/light-check.sh）と CI の段（.github/workflows/test.yml の typecheck）。版は scripts/lint-requirements.txt の mypy の行。
# mypy の選び方は scripts/pinned.sh の頭。前に見た結果の控え（.mypy_cache/）は使わず、毎回全部見る。
# どの OS で回しても CI の段（ubuntu）と同じ答えにするため、Linux の型で見て（--platform linux。Windows の型では os.killpg などの POSIX だけの
# 名前が赤になる）、設定を UTF-8 で読ませる（PYTHONUTF8。日本語の Windows の既定の cp932 では mypy.ini を読めずに落ちる）。
# 終わりの値: 0 は指摘なし、1 は指摘ありか、回す mypy.ini が 1 つも無い、3 は同じ版の mypy を用意できない。3 を赤にするか見送りにするかは呼ぶ側が決める。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/pinned.sh"
pinned_tool mypy mypy 'mypy %s (compiled: yes)' || exit $?
cd "$ROOT" || exit 1
inis=$(git ls-files -- '*/mypy.ini') && [ -n "$inis" ] || { echo "typecheck.sh: git が追う */mypy.ini を読めないか、1 つも無い" >&2; exit 1; }
rc=0
while IFS= read -r ini; do
    echo "typecheck.sh: ${ini%/mypy.ini}"
    PYTHONUTF8=1 "${PINNED[@]}" --platform linux --config-file "$ini" --cache-dir /dev/null || rc=1
done <<< "$inis"
exit "$rc"
