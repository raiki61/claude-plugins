#!/usr/bin/env bash
# ページの JS を、版を固定した TypeScript の tsc（checkJs。JS に JSDoc で型を書き、検査だけを足す）で見る。Python が組んでページに埋める JSON と、それを読む
# JS の鍵の食い違い・在り得る null の見落とし・引数の渡し違いを、ページを描かずに止める。2 つの段を回す。
# 1. Python の型（TypedDict）から JS の側の型（*.d.ts）を作り、commit した物と違えば赤。JSON の形を Python の 1 か所だけに書くため。
#    作るのは既製品の 2 つ: pydantic（型 → JSON Schema。scripts/typeddict-schema.py）と json-schema-to-typescript（JSON Schema → *.d.ts。
#    https://github.com/bcherny/json-schema-to-typescript ）。1 つで済む typtyp 0.2.0 と py2ts 0.8.1 は、TypedDict の無いことの有る鍵（total=False）を
#    必ず在る鍵にして出した（2026-12-28 に確かめた）ので使わない
# 2. git が追う tsconfig.json（どのフォルダに在っても。*/tsconfig.json）の全部で tsc を回す。プラグインの名前は並べない（置けば回り始める）。設定の土台は
#    ルートの tsconfig.base.json
# 使い方: 検査は引数なし。Python の型を変えたら `bash scripts/js-types.sh --write` で *.d.ts を作り直し、同じ commit に入れる。
# 回すのは 2 か所: 軽い検査（scripts/light-check.sh）と CI の段（.github/workflows/test.yml の js-types）。
# Node で動く JS（"types": ["node"] と書いた tsconfig.json）には、Node の型 @types/node を渡す。リポジトリに package.json が無く tsc が自分では見つけられないので、
# npx が同じ場所に取った物を --typeRoots で指す
# 版: pydantic は scripts/lint-requirements.txt の行、npm の 3 つは下の TYPESCRIPT・NODE_TYPES・JSON2TS（npx で取る）。
# 終わりの値: 0 は指摘なし、1 は指摘あり、3 は同じ版のツールを用意できない（軽い検査は見送りの行を出して止めない。CI では赤）。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/pinned.sh"
cd "$ROOT" || exit 1
TYPESCRIPT=typescript@7.1.2
NODE_TYPES=@types/node@24.19.5
JSON2TS=json-schema-to-typescript@16.0.0
# Python の型から作る物。1 行に 1 つ: <モジュールの在るフォルダ> <モジュール> <型の名前> <作るファイル>
SHAPES="attention/scripts/lib catchup_pagetypes PageData attention/templates/catchup/page-data.d.ts
works-dispatch/dispatch taskcore.pagetypes Page works-dispatch/dispatch/templates/board/page-data.d.ts
works-dispatch/dispatch mdtypes TextAnswer works-dispatch/dispatch/templates/board/text-data.d.ts
works-dispatch/dispatch apitypes ApiAnswer works-dispatch/dispatch/templates/board/api-answer.d.ts
works-dispatch/dispatch tests.browsertypes Run works-dispatch/dispatch/tests/browser-data.d.ts"
pinned_npx "$TYPESCRIPT" && pinned_npx "$JSON2TS" || exit $?
pydantic=$(pin pydantic) || exit $?
# pydantic が読む TypedDict は Python 3.12 からの標準の物なので、それより古い解釈系では作れない
python=(python3)
if ! python3 -c "import sys, pydantic; sys.exit(sys.version_info < (3, 12) or pydantic.VERSION != '$pydantic')" 2>/dev/null; then
    python=(uvx --python '>=3.12' --with "pydantic==$pydantic" python)
    if ! "${python[@]}" -c 'import pydantic' 2>/dev/null; then
        echo "js-types.sh: pydantic $pydantic を用意できない（Python 3.12 以上に同じ版が無く、uvx でも取れない）"
        exit 3
    fi
fi
# declare_shape <フォルダ> <モジュール> <型の名前>: その型の *.d.ts の中身を標準出力に出す
declare_shape() {
    "${python[@]}" scripts/typeddict-schema.py "$1" "$2" "$3" | npx -y "$JSON2TS" --additionalProperties=false \
        --bannerComment="// scripts/js-types.sh が $1/${2//.//}.py の $3 から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。"
}
# check_project <tsconfig.json>: その設定で tsc を回す
check_project() {
    CONFIG=$1 npx -y -p "$TYPESCRIPT" -p "$NODE_TYPES" -c 'tsc --typeRoots "$(dirname "$(command -v tsc)")/../@types" --project "$CONFIG"'
}
rc=0
while read -r folder module name target; do
    made=$(declare_shape "$folder" "$module" "$name") && [ -n "$made" ] || { echo "js-types.sh: $target を作れない（上の訳）"; exit 1; }
    if [ "${1-}" = --write ]; then
        printf '%s\n' "$made" > "$target"
    elif ! diff -u "$target" <(printf '%s\n' "$made"); then
        echo "js-types.sh: $target が $folder/${module//.//}.py の $name と違う。bash scripts/js-types.sh --write で作り直して同じ commit に入れる"
        rc=1
    fi
done <<< "$SHAPES"
configs=$(git ls-files -- '*/tsconfig.json') && [ -n "$configs" ] || { echo "js-types.sh: git が追う */tsconfig.json を読めないか、1 つも無い" >&2; exit 1; }
while IFS= read -r config; do
    check_project "$config" || rc=1
done <<< "$configs"
[ "$rc" = 0 ] && echo "js-types.sh: 指摘なし（$TYPESCRIPT・$NODE_TYPES・$JSON2TS・pydantic $pydantic）"
exit "$rc"
