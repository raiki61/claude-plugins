#!/usr/bin/env bash
# コードの汚れ（ファイルと関数の大きさ・複雑さ・重なり）と、定義されていない名前・訳の無い例外の握りつぶしを、1 件でも止める。
# 持ち主「今朝からリファクタリングをいっぱいしてもらってるが、何もしなければ、また汚れていくでしょ」（2026-12-08、タスク 75911e）。
# 測りと線は既製品とその設定に任せる（持ち主「自作しなくてもあるってことかな」2026-12-08、タスク 358a2e）:
# - ruff（ルートの ruff.toml）: 関数の複雑さ C901（McCabe の複雑さ 10 まで）・関数の文の数 PLR0915（50 まで）・定義されていない名前と
#   構文の誤り（F821・F822・F823）・訳を書かずに例外を握りつぶす except（S110・S112）。線と見ない所はその設定の頭
# - jscpd（ルートの .jscpd.json）: 本体の重なったコード（既定の線の 50 トークン・5 行。1 組でも赤）。見ない所の訳は下の「jscpd の見ない所」
# - ファイルの行数だけはここで数える: 本体は 500 行、試験は 1000 行まで。.py・.js・.mjs・.sh のどれにも当てる既製品が無い
#   （ruff は pylint の C0302 を持たない https://github.com/astral-sh/ruff/issues/970 。ESLint の max-lines は JS だけ）
# 前の自前の scripts/code-dirt.py（基準 scripts/code-dirt-baseline.json と物ごとに比べるラチェット）を置き換えた。基準が 0 件になり、
# 1 件でも止める線で足りる。落とした物: 関数の長さを行（50 行）で数えるのをやめ、文の数（PLR0915。pylint の既定）にした。
# 受け持ちごとの数（--table）と基準の下げ忘れの検査も、基準が無いので持たない。
# 試験のファイル: tests か test のフォルダの下・test_ で始まる・_test.py で終わる物（ruff.toml・.jscpd.json の同じ形の glob と揃える）。
# jscpd の見ない所（.jscpd.json の ignore）: works/（標準の対象の外）、試験、写し（vendor/ の下。写しは正本と同じ中身なので、正本で
# 1 回だけ見る）、生成した attention/workflows/（生成の元の部品を見る）。vendor/ の外に置いた写しは正本との重なりとして赤になり、
# これが写しの置き場の決まり（docs/standards/shared-libraries.md の決まり 5）を守る唯一の検査（scripts/shared-copies.py は揃いだけを見る。
# jscpd が見ない .md・短いファイル・上の見ない所の写しは止まらない。範囲は同じ標準の「守らせ方」）。
# ファイルの行数は写しも数える（中身が正本と同じなので答えは変わらない）。
# ignorePattern は標準出力を UTF-8 にする 3 行の決まり文句（docs/standards/machine-readable-values.md の「直さないと決めた物」）。
# 回す所: 軽い検査（scripts/light-check.sh。main へ入れるゲートと main への push の前のフック）と main に入った後の CI
# （.github/workflows/test.yml の code-dirt の段）。線を超えた所は同じブランチで分けて線の内に収める。分けられない訳が有る
# Python の行だけ `# noqa: C901 <訳>` の形で外す（訳の書き方は docs/standards/machine-readable-values.md の決まり 4 と同じ）。
# 版: ruff は scripts/lint-requirements.txt の行（PATH の ruff が同じ版ならそれ、無ければ uvx で取る）、jscpd は下の JSCPD（npx で取る）。
# 終わりの値: 0 は当たりなし、1 は当たりあり、3 は同じ版のツールを用意できない（軽い検査は見送りの行を出して止めない。CI では赤）。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
pin() { tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p"; }  # 版の正本 scripts/lint-requirements.txt から読む
RUFF=$(pin ruff)
[ -n "$RUFF" ] || { echo "code-dirt.sh: scripts/lint-requirements.txt に ruff==<版> の行が無い"; exit 1; }
JSCPD=jscpd@4.0.5
BODY_FILE_LINES=500
TEST_FILE_LINES=1000
want="ruff $RUFF"
if command -v ruff >/dev/null 2>&1 && [ "$(ruff --version 2>/dev/null | tr -d '\r')" = "$want" ]; then
    ruff=(ruff)
elif command -v uvx >/dev/null 2>&1 && [ "$(uvx "ruff@$RUFF" --version 2>/dev/null | tr -d '\r')" = "$want" ]; then
    ruff=(uvx "ruff@$RUFF")
else
    echo "code-dirt.sh: 版 $RUFF の ruff を用意できない（PATH に同じ版が無く、uvx でも取れない。uv を入れるか、pip install ruff==$RUFF）"
    exit 3
fi
if ! command -v npx >/dev/null 2>&1 || ! npx -y "$JSCPD" --version >/dev/null 2>&1; then
    echo "code-dirt.sh: $JSCPD を用意できない（npx が無いか、npm から取れない。Node を入れる）"
    exit 3
fi
rc=0
"${ruff[@]}" check --quiet --output-format concise . || rc=1
# 当たりの無いときの集計の表は出さない（軽い検査の出力を短く保つ）
if ! cpd_out=$(npx -y "$JSCPD" . 2>&1); then
    printf '%s\n' "$cpd_out"
    rc=1
fi
# ファイルの行数（最後の行に改行が無くても 1 行に数える）。生成した台本は jscpd と同じく見ない
long=$(git ls-files -z -- '*.py' '*.js' '*.mjs' '*.sh' ':!:works/' ':!:attention/workflows/' \
    | xargs -0 awk -v body="$BODY_FILE_LINES" -v test="$TEST_FILE_LINES" '
        { n[FILENAME]++ }
        END {
            for (f in n) {
                cap = (f ~ /(^|\/)tests?\// || f ~ /(^|\/)test_[^\/]*$/ || f ~ /_test\.py$/) ? test : body
                if (n[f] > cap) printf "code-dirt.sh: %s が %d 行（線 %d 行）。役目ごとに分けて線の内に収める\n", f, n[f], cap
            }
        }' | sort)
if [ -n "$long" ]; then
    printf '%s\n' "$long"
    rc=1
fi
[ "$rc" = 0 ] && echo "code-dirt.sh: 当たりなし（ruff $RUFF・$JSCPD・ファイルの行数）"
exit "$rc"
