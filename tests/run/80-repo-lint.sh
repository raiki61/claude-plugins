# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- shell の静的検査（shellcheck） ----
# **定番解を入れて、自作の regex を落とした。** 自作のチェックは for の位置しか見ず、同じ問題クラス
# （SC2086 系の無引用展開）の他の位置は誰も見ていなかった——「射程が狭い」と注記で断る零処方を
# 3 周続けた結果、同じ断り書きが 3 か所に増えただけで母数は 1 件も減らなかった。
# **配布の必須依存は増えない**: shellcheck は利用者が入れる物ではなく、CI と開発者のローカルで動くツールである
# （README の「必須」は git / python3 / bash のまま）。
# 回すのは scripts/shellcheck.sh（CI と同じ版を PATH か uvx で選ぶ。軽い検査〔scripts/light-check.sh〕も同じ物を回す）。
# 同じ版を用意できなければ（終わりの値 3）回さないが、**黙って消えない**——tests/py/test_workflows.py が「CI が回す設定か」を見る。
sc_rc=0
sc_out=$(bash "$ROOT/scripts/shellcheck.sh" 2>&1) || sc_rc=$?
if [ "$sc_rc" = 0 ]; then
    echo "  ok   SHELLCHECK_OK リポジトリの .sh が shellcheck -S warning を通る"
elif [ "$sc_rc" = 3 ]; then
    sc_skip="  ok   リポジトリの .sh が shellcheck -S warning を通る # SKIP shellcheck: CI と同じ版の shellcheck がローカルに無い（CI はどの OS にも入れる。tests/py/test_workflows.py がその設定を見る）"
    echo "$sc_skip"
    note_skips "$sc_skip"
else
    printf '%s\n' "$sc_out"
    echo "  FAIL shellcheck が指摘を出した"
    fail=1
fi
# 見送りも計画の件数に入れる——回した分岐でだけ数えていたとき、ツールの無い環境で件数の照合が合わなくなった。合格とは別の印で出し、末尾の一覧に載る
ran=$((ran + 1))
