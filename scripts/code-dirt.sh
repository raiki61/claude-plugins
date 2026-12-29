#!/usr/bin/env bash
# コードの汚れ（ファイルと関数の大きさ・複雑さ・重なり）と、定義されていない名前・訳の無い例外の握りつぶし・試験からしか使われていないコードを、1 件でも止める。
# 持ち主「今朝からリファクタリングをいっぱいしてもらってるが、何もしなければ、また汚れていくでしょ」（2026-12-08、タスク 75911e）。
# 測りと線は既製品とその設定に任せる（持ち主「自作しなくてもあるってことかな」2026-12-08、タスク 358a2e）:
# - ruff（ルートの ruff.toml）: 関数の複雑さ C901（McCabe の複雑さ）・関数の文の数 PLR0915・定義されていない名前と
#   構文の誤り（F821・F822・F823）・型の検査だけが読む import を実行時に使う所（TC004）・訳を書かずに例外を握りつぶす except（S110・S112）。
#   同じ線を試験のファイルにもかける
# - ESLint（ルートの eslint.config.mjs）: JavaScript の関数の複雑さ complexity と文の数 max-statements。線の数は ruff.toml から読み、
#   Python と同じ数にする。渡すのは git が追跡する .js・.mjs・.cjs（試験も。.html の中の JS は見ない）
# - jscpd（ルートの .jscpd.json）: 本体の重なったコード（既定の線の 50 トークン・5 行。1 組でも赤）。見ない所の訳は下の「jscpd の見ない所」
# - vulture（ルートの vulture.toml）: 試験からしか使われていない・どこからも使われていない関数・クラス・定数・別名・属性。試験のファイル（下の形）を
#   除いた本体だけを 1 回の起動で渡すので、試験だけが呼ぶ名前も当たる。渡すのは git が追跡する .py と、拡張子の無い sh と Python の両方が読む
#   入口（行頭が ''':' の行を持つ台本。tiers と rent-or-buy の bin/。docs/standards/cross-os.md）。ruff は別のモジュールから使われない関数を見ない（https://github.com/astral-sh/ruff/issues/872 ）ので、この役は vulture に任せる。
#   当たりは消すか、試験の側へ移す。標準ライブラリが名前で呼ぶ上書きなど、使う所が字に無い物だけ vulture.toml の ignore_names に訳つきで載せる。
#   型だけのファイル（*types.py）のクラスのフィールドは、当たりから落とす。辞書の鍵の字で読むので vulture には使う所が見えず、鍵の名前の合いは
#   型の検査（scripts/typecheck.sh）が見る。vulture に TypedDict を見分ける設定は無い（https://github.com/jendrikseipp/vulture/issues/335 ）。
#   同じファイルのモジュール直下の別名・定数・関数・クラスは、使われていなければ赤になる
# - ファイルの行数だけはここで数える: 本体は 500 行、試験は 1000 行まで。.py・.js・.mjs・.sh のどれにも当てる既製品が無い
#   （ruff は pylint の C0302 を持たない https://github.com/astral-sh/ruff/issues/970 。ESLint の max-lines は JS だけ）
# 前の自前の scripts/code-dirt.py（基準 scripts/code-dirt-baseline.json と物ごとに比べるラチェット）を置き換えた。基準が 0 件になり、
# 1 件でも止める線で足りる。落とした物: 関数の長さを行（50 行）で数えるのをやめ、文の数（PLR0915）にした。
# 受け持ちごとの数（--table）と基準の下げ忘れの検査も、基準が無いので持たない。
# 試験のファイル: tests か test のフォルダの下・test_ で始まる・_test.py で終わる物（.jscpd.json の同じ形の glob と揃える）。
# 本体と違う扱いをするのは、ファイルの行数の線・重なり（jscpd は見ない）・vulture に渡さないことの 3 つだけで、関数の線は同じ。
# jscpd の見ない所（.jscpd.json の ignore）: 試験、写し（vendor/ の下。写しは正本と同じ中身なので、正本で
# 1 回だけ見る）。vendor/ の外に置いた写しは正本との重なりとして赤になり、
# これが写しの置き場の決まり（docs/standards/shared-libraries.md の決まり 5）を守る唯一の検査（scripts/shared-copies.py は揃いだけを見る。
# jscpd が見ない .md・短いファイル・上の見ない所の写しは止まらない。範囲は同じ標準の「守らせ方」）。
# ファイルの行数は写しも数える（中身が正本と同じなので答えは変わらない）。
# ignorePattern は標準出力を UTF-8 にする 3 行の決まり文句（docs/standards/machine-readable-values.md の「直さないと決めた物」）。
# 回す所: 軽い検査（scripts/light-check.sh。main へ入れるゲートと main への push の前のフック）と main に入った後の CI
# （.github/workflows/test.yml の code-dirt の段）。線を超えた所は同じブランチで分けて線の内に収める。分けられない訳が有る
# 行だけ、Python は `# noqa: C901 <訳>`、JavaScript は `// eslint-disable-next-line complexity -- <訳>` の形で外す
# （訳の書き方は docs/standards/machine-readable-values.md の決まり 4 と同じ）。
# 版: ruff と vulture は scripts/lint-requirements.txt の行（選び方は scripts/pinned.sh の頭）、jscpd と ESLint は下の JSCPD と ESLINT（npx で取る）。
# 終わりの値: 0 は当たりなし、1 は当たりあり、3 は同じ版のツールを用意できない（軽い検査は見送りの行を出して止めない。CI では赤）。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
. "$ROOT/scripts/pinned.sh"
JSCPD=jscpd@4.0.5
ESLINT=eslint@10.17.0
BODY_FILE_LINES=500
TEST_FILE_LINES=1000
pinned_tool ruff ruff 'ruff %s' || exit $?
ruff=("${PINNED[@]}")
pinned_tool vulture vulture 'vulture %s' || exit $?
vulture=("${PINNED[@]}")
pinned_npx "$JSCPD" && pinned_npx "$ESLINT" || exit $?
# 試験でない Python（.py と、拡張子の無い sh と Python の両方が読む入口）のパスを NUL で区切って出す
python_bodies() {
    git ls-files -z -- '*.py' ':(glob,exclude)**/tests/**' ':(glob,exclude)**/test/**' ':(glob,exclude)**/test_*.py' \
        ':(glob,exclude)**/*_test.py'
    git grep -z -l "^''':'" -- ':(exclude)*.py'
}
# 名前を全部のファイルで突き合わせるので、本体を 1 回の起動で渡す（xargs で割ると、別の回のファイルが使う名前が当たりになる）。
# 落とすのは、*types.py の「字下げした 名前: 型」の行を指す当たりだけ（訳は頭の vulture の項）。= の在る行は、TYPE_CHECKING の下の別名か定数なので
# 落とさない（TypedDict のフィールドは値を持てない）。vulture は当たりが 1 件でもあると、読めないファイルが在っても 3 を返すので、標準エラーも
# 一緒に読み、落とさなかった行が 1 つでもあれば赤にする
check_unused() {
    local body=() f rcs
    while IFS= read -r -d '' f; do body+=("$f"); done < <(python_bodies)
    "${vulture[@]}" --config vulture.toml "${body[@]}" 2>&1 | awk -F: '
        function is_field(path, line,    text, n) {
            while ((getline text < path) > 0 && ++n < line) {}
            close(path)
            sub(/#.*/, "", text)
            return text ~ /^[ \t]+[A-Za-z_][A-Za-z0-9_]*[ \t]*:[^=]*$/
        }
        $1 ~ /types\.py$/ && $3 ~ /^ unused variable / && is_field($1, $2 + 0) { next }
        { print; found = 1 }
        END { exit found + 0 }'
    rcs=("${PIPESTATUS[@]}")
    # vulture の終わりの値: 0 は当たりなし、3 は当たりあり、1 と 2 は読めないファイルか引数の誤り
    [ "${rcs[1]}" = 0 ] && { [ "${rcs[0]}" = 0 ] || [ "${rcs[0]}" = 3 ]; }
}
# 設定を名指すのは、下のフォルダに置かれた別の設定に替わらないようにするため
check_js_functions() {
    git ls-files -z -- '*.js' '*.mjs' '*.cjs' | xargs -0 npx -y "$ESLINT" --config eslint.config.mjs
}
# 当たりの無いときの集計の表は出さない（軽い検査の出力を短く保つ）
check_copies() {
    local out
    out=$(npx -y "$JSCPD" . 2>&1) && return 0
    printf '%s\n' "$out"
    return 1
}
# 最後の行に改行が無くても 1 行に数える
check_file_lines() {
    local long
    long=$(git ls-files -z -- '*.py' '*.js' '*.mjs' '*.sh' \
        | xargs -0 awk -v body="$BODY_FILE_LINES" -v test="$TEST_FILE_LINES" '
            { n[FILENAME]++ }
            END {
                for (f in n) {
                    cap = (f ~ /(^|\/)tests?\// || f ~ /(^|\/)test_[^\/]*$/ || f ~ /_test\.py$/) ? test : body
                    if (n[f] > cap) printf "code-dirt.sh: %s が %d 行（線 %d 行）。役目ごとに分けて線の内に収める\n", f, n[f], cap
                }
            }' | sort)
    [ -z "$long" ] && return 0
    printf '%s\n' "$long"
    return 1
}
rc=0
"${ruff[@]}" check --quiet --output-format concise . || rc=1
check_unused || rc=1
check_js_functions || rc=1
check_copies || rc=1
check_file_lines || rc=1
[ "$rc" = 0 ] && echo "code-dirt.sh: 当たりなし（ruff $(pin ruff)・vulture $(pin vulture)・$JSCPD・$ESLINT・ファイルの行数）"
exit "$rc"
