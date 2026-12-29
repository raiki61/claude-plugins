#!/usr/bin/env bash
# 軽い検査: main へ入る commit に、--land でも直接の push でも通させる 19 個（共有の写し・語・機械が読む値の決まり・action の SHA の固定・feat と fix の commit の本文・
# 文書が名指す定数の実在・木を読むだけで破れが分かる決まり・スキルの本文・Python の起動の形・子の出力と標準出力の文字コード・works-dispatch の決まり D1〜D9 のチェック・部署に足す役の文の字数・コードの汚れの照合〔大きさ・複雑さ・重なり・定義されていない名前・試験からしか使われていないコード〕・shellcheck・
# actionlint・型の検査の mypy・ページの JS の型の検査の tsc・モジュールの依存の向きの Tach・毎回走る入口が読むモジュールの数の線）と、ブランチが消した試験の一覧（tests/removed-tests.py。止めずに出すだけ。試験の件数の定数を突き合わせる形は 2026-11-18 にやめた。docs/reform/ledger.md）。全部で数十秒
# （2026-11-18 の実測で、shellcheck を足す前が約 9 秒、shellcheck だけで約 15 秒）。
# 回すのは 2 か所: main へ入れるコマンド（works-dispatch の --land）のゲート（.claude/company.toml の [land] の check の頭）と、
# main への push の前のフック（.githooks/pre-push）。--land を通さない急ぎの直接の push でも、フックがこれを回し、落ちれば push を止める
# （2026-10-20、タスク 2ee37b。ゲートを通らずに直接 push された commit d3be9e43 が語の検査に落ち、main が赤になってほかの --land が全部落ちた）。
# 試験を走らせる物はここに入れない。試験は main に入った後の CI だけが回す（持ち主 2026-11-23「重いのでテストはCIで回すようにしてね」。docs/adr/0077-tests-run-only-in-ci.md）。
# 緑で、作業ツリーに変更が無ければ、その tree の印を共通の git の場所（light-check-ok/<tree>）に残す。フックは同じ tree の印を見たら
# 回し直さない（--land はゲートで回した後に同じ commit を push するので、二度回さない）。
# 止めない道: --no-verify の push と GitHub の画面での変更。サーバの側（GitHub の ruleset の必須の status check）で止めると、
# --land も main へ入れる前に CI を待つことになり、「--land は CI を待たない」決め（持ち主 2026-10-16。ルートの CLAUDE.md の「判断の線」）とぶつかる。
# 入った後の赤は main の CI（.github/workflows/test.yml。tests/run.sh が actionlint と mypy と tsc と Tach のほかの 9 つを回し〔works-dispatch の決まりのチェックは
# その試験 test_rules の中で、役の文の字数は test_role_size の中で〕、actionlint と mypy と tsc と Tach とコードの汚れの照合は test.yml の段が回す）が見つける。
# core.hooksPath がどの設定（clone・global など）にも無ければ、この clone に .githooks を書く（clone ごとの入れ忘れを、--land のゲートで塞ぐ。worktree は設定を共有する）。
# clone の設定の値が、このリポジトリのどれかの作業ツリーの .githooks を指す別の書き方（絶対パスなど）なら、.githooks に書き戻して続ける。Claude Code は
# サブエージェントの作業場（Agent の isolation: "worktree"）を切るときに、相対の値を代表の clone の絶対パスに書き換える（2026-12-08 に 2 回。
# 書き換わった時刻が作業場を切った時刻と 1 秒以内で合った。タスク a1ad13）。絶対パスのままだと、どの作業場の push でも代表の clone のフックが走り、
# 代表の clone が遅れていると古いゲートが走る（works-dispatch/dispatch/landing.py の push の所の 2026-10-17 の件）。
# 書き戻すのはこの検査が走ったときだけで、それまでの push では代表の clone の .githooks/pre-push が走る。その pre-push も検査は push を打った
# 作業ツリーの scripts/light-check.sh を回すので、最初の push の検査で書き戻る。
# ほかの値なら止める（持ち主の他のフックを黙って外さない）。終わりの値: 0 は緑、それ以外は赤。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
hooks=$(git config --get core.hooksPath || true)
# 値がこのリポジトリのどれかの作業ツリーの .githooks を指すか（相対の値は git と同じく作業ツリーの頂から解く）
own_hooks() {
    local want wt
    want=$(cd "$ROOT" && cd -- "$1" 2>/dev/null && pwd -P) || return 1
    while read -r wt; do
        [ "$want" = "$(cd -- "$wt/.githooks" 2>/dev/null && pwd -P)" ] && return 0
    done < <(git worktree list --porcelain | sed -n 's/^worktree //p')
    return 1
}
if [ -n "$hooks" ] && [ "$hooks" != .githooks ] && [ "$(git config --local --get core.hooksPath || true)" = "$hooks" ] && own_hooks "$hooks"; then
    git config --local core.hooksPath .githooks
    echo "light-check: core.hooksPath が $hooks（このリポジトリの .githooks の別の書き方）だったので .githooks に書き戻した（Claude Code がサブエージェントの作業場を切ると書き換える）"
    hooks=.githooks
fi
if [ -z "$hooks" ]; then
    git config --local core.hooksPath .githooks
    echo "light-check: この clone の core.hooksPath に .githooks を書いた（main への push の前に軽い検査を回す）"
elif [ "$hooks" != .githooks ]; then
    echo "light-check: core.hooksPath が $hooks で、.githooks でない（main への push の前の軽い検査が回らない）。git config core.hooksPath .githooks で直す"
    exit 1
fi
# optional <名前> <赤のときの文>: 同じ版のツールを用意できない機械では終わりの値 3 を返す台本 scripts/<名前>.sh を回す。3 なら見送りの行を出して
# 続け（main に入った後の CI が回す）、ほかの 0 でない値なら赤で止める
optional() {
    local rc=0
    bash "scripts/$1.sh" || rc=$?
    case $rc in
        0) ;;
        3) echo "light-check: $1 を見送った（上の訳${3-。main に入った後の CI が回す}）" ;;
        *) echo "light-check: $1 が$2（上の行を直す）"; exit 1 ;;
    esac
}
PY_BIN=$(command -v python3 || command -v python || true)
[ -n "$PY_BIN" ] || { echo "light-check: python3 / python が PATH に無い"; exit 2; }
"$PY_BIN" scripts/shared-copies.py
"$PY_BIN" tests/removed-tests.py
"$PY_BIN" scripts/terms.py
"$PY_BIN" tests/value-rules.py
# 文書とコメントが名指す大文字の名が、コードに実在するか（決まりと、外の名に出典の URL で印を付ける書き方は scripts/doc-symbols.py の頭。
# main に入った後は tests/py/test_repo_docs.py が回す）。約 1 秒。2026-12-06 の 1 日に、外の名を書いた文書が main に入るたびに CI を 3 回赤にした
# （run 47620822955・run 47638430237 と GET の名指し。タスク 1a899f）ので、main に入る前に書いた部署が気づけるよう足した
"$PY_BIN" scripts/doc-symbols.py >/dev/null
# 子の出力を文字で読む呼びが encoding を付けているか、日本語を出す入口と tests/run.sh の台本に埋めた Python が標準出力の encoding を直しているか
# （Windows の既定 cp1252 で落ちる形。訳と母数の取り方は scripts/sub-encoding.py の頭。main に入った後は tests/py/test_repo_code.py が回す）。ast で読むだけで約 3 秒。
# main に入った後の CI でしか見ていなかったので、入口を足した部署が気づかないまま main を赤にした（run 47997376795。タスク 9fc694）ので足した
"$PY_BIN" scripts/sub-encoding.py
# 木を読むだけで破れが分かる決まり（試験の置き場の定数の訳・検証器の名前表の写し・/catchup の文書と機械の語や数値。一覧と訳は台本の頭）と、
# スキルの本文の長さとリンクの先・Python を素の名前で起動していないか（見ることは台本の頭）。合わせて約 1 秒。main に入った後は tests/py/ の
# test_repo_code.py と test_repo_docs.py が回す。CI でしか見ていなかったので、定数の訳の書き忘れが 2 度 main を赤にした（run 51268854722・
# run 52480091073。タスク 2e3b09）。YAML を読む照合（スキルの説明・CI の設定）は、PyYAML が要るので CI だけが回す
"$PY_BIN" tests/repo_rules.py
"$PY_BIN" tests/skill-body-case.py tree
"$PY_BIN" tests/python-launch-case.py tree
# works-dispatch の決まり D1〜D9（外に書く関数を呼んでよい所・外のツールの名前を書いてよい所など。works-dispatch/dispatch/tests/fences.py の頭）。
# 構文木を読むだけで約 1 秒。main の CI はこの照合を試験（test_rules の RealTree）で回すが、2026-12-06 に役のフックの違反が main に入り、
# CI を赤にした（run 47632087952、タスク e138bf）。持ち主の決め（2026-12-05、タスク 20b983 の答え: 赤を減らすなら速い物だけを
# main へ入れる前に回す。作るかは点検が決める）に沿って足した
"$PY_BIN" works-dispatch/dispatch/tests/fences.py --check
# 毎回走る入口（フックなど）が起動で読む自前のモジュールの数が、<プラグイン>/import-lines.toml に書いた数と同じか（数え方と、既製品を使わない訳は
# 台本の頭。main に入った後は tests/py/test_repo_code.py が回す）。入口を空の設定で 1 度ずつ起動するだけで、約 1 秒。2026-12-27 に部品を細かく
# 分けた後、フックの読み込みが 1.2 倍に延びていたのに、どの検査も言わなかったので足した（タスク 101ff2）
"$PY_BIN" scripts/import-lines.py
# 会社の形（.claude/company.toml）が部署と窓口に足す役の文が、フックの上限 10,000 字から余裕を引いた線に収まるか（数え方と線は台本の頭）。約 0.1 秒。
# 超えたことは会話が始まった後の --tree の注記でしか分からず、超えた会社の形が 2 度 main に入った（タスク d32ad0・26ccf8）ので足した
"$PY_BIN" works-dispatch/dispatch/rolesize.py .
# コードの汚れ（ファイルと関数の大きさ・複雑さ・重なり）と定義されていない名前・訳の無い例外の握りつぶし・試験からしか使われていないコードを
# 1 件でも止める（ruff と ESLint と jscpd と vulture をルートの ruff.toml・eslint.config.mjs・.jscpd.json・vulture.toml の線で回し、ファイルの行数だけ台本が数える。
# 線と訳は scripts/code-dirt.sh の頭）。約 9 秒（vulture は約 1 秒、ESLint は約 2 秒）。持ち主「今朝から
# リファクタリングをいっぱいしてもらってるが、何もしなければ、また汚れていくでしょ」（2026-12-08、タスク 75911e）。同じ版の ruff・vulture・jscpd・ESLint を
# 用意できない機械（uvx・npx が無い・取りに行けない）では見送りの行を出して止めない（main に入った後の CI が回す）
optional code-dirt 汚れか定義されていない名前か使われていないコードを出した
# 静的検査の shellcheck（CI と同じ版。足した訳と版の選び方は scripts/shellcheck.sh の頭）。同じ版を用意できない機械（uv が無い・PyPI に届かない）では
# 見送りの行を出して止めない。tests/run.sh もローカルに shellcheck が無ければ見送り、入った後の CI がどの OS でも回す（docs/reform/ledger.md のタスク c2aa8f）
optional shellcheck 指摘を出した
# workflow の書き方の検査 actionlint（CI と同じ版。足した訳と版の選び方は scripts/actionlint.sh の頭）。shellcheck と同じく、用意できない機械では見送る
optional actionlint 指摘を出した
# GitHub Actions の設定の検査 zizmor（外の action の SHA 固定・checkout の資格情報の残りなど。CI と同じ版。訳と版の選び方は scripts/zizmor.sh の頭）。
# 用意できない機械では見送る
optional zizmor 指摘を出した
# 型の検査 mypy（CI と同じ版。見るファイルはプラグインごとの mypy.ini、訳と版の選び方は scripts/typecheck.sh の頭）。用意できない機械では見送る
optional typecheck 指摘を出した
# ページの JS の型の検査（TypeScript の checkJs）と、Python の型から作る *.d.ts の作り直し忘れ（CI と同じ版。訳は scripts/js-types.sh の頭）。約 3 秒。
# 用意できない機械では見送る
optional js-types 指摘を出した
# 1 行目が feat か fix の commit に本文が在るか（gitlint の B6。設定と訳はルートの .gitlint と scripts/commit-body.sh の頭）。決まりを文で頼むだけでは
# 3 割の commit にしか届かなかった（2026-12-20 の測り。docs/reform/ledger.md のタスク 8d1492）。用意できない機械では見送る（CI では回さない）
optional commit-body "本文の無い feat・fix の commit を出した" ""
# モジュールの依存の向きの検査 Tach（CI と同じ版。足した訳と版の選び方は scripts/tach.sh の頭。docs/standards/module-boundaries.md の決まり 2〜4）。
# 同じ版の tach が PATH に無い機械では見送りの行を出して止めない（ローカルのマシンに入れるかは持ち主の決め待ち。main に入った後の CI が回す）
# 見送りは 1 行にまとめる（台本の訳の行を、見送りの行の中に入れて出す）
tc_rc=0
tc_out=$(bash scripts/tach.sh 2>&1) || tc_rc=$?
if [ "$tc_rc" = 3 ]; then
    echo "light-check: tach を見送った（${tc_out#tach.sh: }。main に入った後の CI が回す）"
else
    [ -n "$tc_out" ] && printf '%s\n' "$tc_out"
fi
if [ "$tc_rc" != 0 ] && [ "$tc_rc" != 3 ]; then
    echo "light-check: tach が外れた import を出した（上の行を直すか、意図した向きなら tach.toml の depends_on に書く）"
    exit 1
fi
if [ -z "$(git status --porcelain)" ]; then
    mark="$(git rev-parse --path-format=absolute --git-common-dir)/light-check-ok"
    mkdir -p "$mark"
    : > "$mark/$(git rev-parse 'HEAD^{tree}')"
fi
