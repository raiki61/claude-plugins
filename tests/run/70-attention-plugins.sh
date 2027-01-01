# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- attention・works-dispatch・tiers・rent-or-buy・launch-auth・multi-account・login-shell・winproc の unittest の一式 ----
# ケースの台本を起動して出力を見る表（/catchup など）は tests/py/test_attention_cases.py に在る
scope attention tests/catchup tests/changemap tests/vscode-opener tests/whose-turn tests/whose_turn tests/people tests/gh_answers tests/typed_
# ---- attention/scripts/lib/changemap ほか: 変更の地図の部品（/catchup が使う。役目ごとに分けた gitdiff・changeframe・filetree・localgit など） ----
# git にも GitHub にも触らない。diff の分解・骨組み・木の描画を固定の材料で叩く
expect_output 0 "OK" "changemap: 変更の地図の部品の回帰（unittest。引用形の日本語 path・改名・木の周辺）" \
    "$PY_BIN" "$ROOT/tests/changemap-suite.py"

# ---- attention/scripts/lib/catchup_html: /catchup の報告を 1 枚の HTML に描く部品と catchup.py --render ----
# GitHub にも git にも VS Code にも触らない。VS Code の CLI は差し替え、置き場と設定は一時の階層に書く
expect_output 0 "OK" "catchup_html: フィールドの検査・雛形への差し込み・index の組み直し・socket の選び方・Machine の設定の足し方・PR の材料のターンと止めているもの・--render の出力・雛形の作り（unittest）" \
    "$PY_BIN" "$ROOT/tests/catchup-html-suite.py"
# ページを DOM の実装 jsdom で本当に描き、押したときの振る舞いまで見る。jsdom は CI がどの OS にも入れる。ローカルに無ければ見送りにし、
# CI の FAIL_ON_SKIP=1 が SKIP_ALLOW に無い名前（jsdom）として赤にする（スキルの説明のチェックの pyyaml と同じ形）
if "$PY_BIN" "$ROOT/tests/catchup-dom-suite.py" --has-jsdom; then
    expect_output 0 "OK" "catchup のページ: 材料ごとのセクション・図の 7 つの形・押したときの札とコードの窓・差分の切り替えと畳み・発言の無害化・目次の開閉（unittest。jsdom で描く）" \
        "$PY_BIN" "$ROOT/tests/catchup-dom-suite.py"
else
    skip_check "catchup のページを描く試験" "jsdom: DOM の実装（npm の jsdom）がローカルに無い（CI はどの OS にも入れる）"
fi
# ---- attention/vscode-opener: フォーカスを取らずに開く VS Code の拡張 ----
# 偽の vscode の API を渡して node で動かす。VS Code は要らない
expect_output 0 "OK" "vscode-opener: 頼みを古い順に 1 回ずつ開く・行とプレビュー・前からのタブ・無いエディタ・断る頼みと訳・動いている印（unittest）" \
    "$PY_BIN" "$ROOT/tests/vscode-opener-suite.py"

# ---- attention/whose-turn: open 全件から誰のターンか ----
# GitHub には触らない。判定は純粋関数で、固定の材料が規則を 1 行ずつ固定する
expect_output 0 "OK" "whose-turn: 判定規則の回帰（unittest。時刻はローカル、検査は UTC 固定）" \
    "$PY_BIN" "$ROOT/tests/whose-turn-suite.py"
# ---- attention/lib/people: その件に関わっている人の事実（/whose-turn・/catchup で共用） ----
# 担当者・レビューの依頼先の事実と、ほかのスクリプトがそれを読み直していないことを固定する
expect_output 0 "OK" "people: 人の事実の回帰と、各スクリプトが people.py の外で読み直していないこと（unittest）" \
    "$PY_BIN" "$ROOT/tests/people-suite.py"

# works-dispatch の試験は、このリポジトリの会社の形（.claude/company.toml）の鍵も読む（test_known_keys.py）
scope works-dispatch .claude/company.toml
# ---- works-dispatch/dispatch: 自分の番の PR を herdr の作業場に広げるライン ----
# 試験と、設計書のセクション 4 の決まりのチェック（works-dispatch/dispatch/tests/test_rules.py）を 1 本で回す。herdr・gh・claude には触らない。
# 試験は git の子のプロセスを待つ時間が長いので、tests/parallel.py がクラスを小さい組に分けて別のプロセスで並べる（中身は unittest discover と同じ）
expect_output 0 "OK" "works-dispatch/dispatch: ノードの試験と決まりのチェック（D1〜D6・D8）" \
    "$PY_BIN" -B "$ROOT/works-dispatch/dispatch/tests/parallel.py"
# でたらめな順の操作で条件を確かめる試験（works-dispatch と launch-auth の test_stateful.py）は、Hypothesis が無いと各々の一式の中で見送られる。unittest の見送りは FAIL_ON_SKIP に
# 数えないので、ここで見送りの行を出し、CI の FAIL_ON_SKIP=1 が SKIP_ALLOW に無い名前（hypothesis）として赤にする（上の jsdom と同じ形）
if ! "$PY_BIN" -c 'import hypothesis' >/dev/null 2>&1; then
    skip_check "works-dispatch と launch-auth のでたらめな順の操作の試験" "hypothesis: 操作の列を作る Hypothesis がローカルに無い（CI はどの OS にも入れる）"
fi

scope tiers
# ---- tiers: 要るツールの段ごとの点検（ほかのプラグインが依存として入れ、使い始めに bin/tiers を呼ぶ）----
# 外のツール（claude・gh・herdr・archon）は起動せず、口（Probe）を偽物に替える
expect_output 0 "OK" "tiers: 段ごとの点検が足りない物と入れ方を返し、--json の形と終了コードを守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/tiers/tests"
scope
# ---- rent-or-buy: 借りるか買うかの部品（アルゴリズムと Claude への当てはめの 2 モジュール。ネットワークと ~/.cache には触らない）----
scope rent-or-buy
expect_output 0 "OK" "rent-or-buy: fixed の最悪 2 倍未満・問い合わせ口の 2 回の呼び方・境目の 4 つの決まり・モデル名の揃えを守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/rent-or-buy/tests"

# ---- launch-auth: ツールが宣言した起動スクリプトに認証を足すフック（会話の開始に置く中継・宣言の読み方・打ち方に依らず届く・認証を子にだけ渡す）----
scope launch-auth
expect_output 0 "OK" "launch-auth: 会話の開始に中継を置き、打ち方に依らず、宣言された起動スクリプトにだけ認証を子に渡してトークンを出さない" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/launch-auth/tests"

# ---- multi-account（libs/multi-account/）: 複数アカウントの部品（アカウントの選び方・CLAUDE_CONFIG_DIR と GH_TOKEN を子の環境にだけ渡す。写しは works-dispatch/dispatch/vendor/）----
scope libs/multi-account/ works-dispatch/dispatch/vendor/multi_account_lib/
expect_output 0 "OK" "multi-account: 設定の読み方・選ぶ順・gh の鍵を子にだけ渡し出力に書かない・境目（標準ライブラリだけ・3.9 で読める・使う側の言葉を持たない）を守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/libs/multi-account/tests"
scope
# ---- login-shell（libs/login-shell/）: 利用者のシェルでコマンドを探す部品（アカウントの起動コマンドの点検。写しは works-dispatch/dispatch/vendor/ と tiers/lib/vendor/）----
scope libs/login-shell/ works-dispatch/dispatch/vendor/login_shell.py tiers/lib/vendor/login_shell.py
expect_output 0 "OK" "login-shell: POSIX はログインかつ対話のシェルに聞き、Windows は PATH の次に PowerShell に聞き、起動できなければ見つからないと答える・境目（標準ライブラリだけ・3.8 で読める）を守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/libs/login-shell/tests"
scope
# ---- winproc（libs/winproc/）: Windows の処理を読む部品（ps の代わり。写しは works-dispatch/dispatch/vendor/ と tiers/lib/vendor/）----
scope libs/winproc/ works-dispatch/dispatch/vendor/winproc.py tiers/lib/vendor/winproc.py
expect_output 0 "OK" "winproc: Windows の処理の番号・親・起きた時刻・コマンド行を読み、会話の Claude Code を見つけ、ほかの OS では何も読めないと答える・境目（標準ライブラリだけ・3.8 で読める）を守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/libs/winproc/tests"
scope
