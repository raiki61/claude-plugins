# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- gates: 広い所からの探しと、待ちのループを止めるフックの unittest の一式 ----
# 投稿の初見読みと宛先のゲート・ローカルの文書の読みの検査は tests/py（test_coldread_*.py・test_destgate.py・test_gate_*.py）に在る
scope gates tests/searchgate tests/waitgate
# ---- searchgate: / やホームの全体から探すのを止める(ローカルの資源を守る軸。止める形と通す形の表は suite の中) ----
expect_output 0 "OK" "searchgate: / やホームの全体を起点にした find・fd・rg・grep -r と Glob・Grep を止め、それより下と作業場の中は通す・入れ子と変数と cd を読む・検査が落ちたら止める（unittest）" \
    "$PY_BIN" "$ROOT/tests/searchgate-suite.py"

# ---- waitgate: 手で書いた待ちのループを止める(会話が止まったまま残るのを防ぐ軸。止める形と通す形の表は suite の中) ----
expect_output 0 "OK" "waitgate: sleep を回す while・until と、pgrep -f・pkill -0・ps | grep で待つループを前景でも裏でも止め、1 回の探しと回数の決まった for は通す・引用符とヒアドキュメントの中は見ない・検査が落ちたら止める（unittest）" \
    "$PY_BIN" "$ROOT/tests/waitgate-suite.py"
