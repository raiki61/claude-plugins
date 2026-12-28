# shellcheck shell=bash
# 静的検査のツールを、版の正本 scripts/lint-requirements.txt の版で用意する部品。scripts/ の台本が source して使う
# （ROOT にリポジトリのルートを入れてから `. "$ROOT/scripts/pinned.sh"`）。
# 使う口:
# - pin <パッケージ>: 版を標準出力に出す。行が無ければ訳を標準エラーに出して 1 を返す。
# - pinned_tool <パッケージ> <コマンド> <版の行>: 同じ版のツールを起動する字を、配列 PINNED に入れる。<版の行> は、ツールが --version で出す行の形で、
#   %s にツールの版が入る。選び方: PATH のコマンドが同じ版ならそれ、無ければ uvx で同じ版を取る（初回だけ PyPI から取り、後は uv の cache）。
#   返す値: 0 は用意できた、1 は版の行が無い、3 は用意できない（uv が無い・PyPI に届かない）。訳は呼んだ台本の名前を付けて出す。
#   3 を赤にするか見送りにするかは呼ぶ側が決める。
# - pinned_npx <パッケージ@版>: npm のツールを npx で起動できるか。取れなければ訳を出して 3 を返す（版は、使う台本が持つ）。
# 版を比べるときは CR を落とす（Windows の CI で CRLF の出力に当たっても同じ版と読む）。

pin() {
    local version
    version=$(tr -d '\r' < "$ROOT/scripts/lint-requirements.txt" | sed -n "s/^$1==\([0-9.]*\)\$/\1/p")
    [ -n "$version" ] || { echo "$(basename "$0"): scripts/lint-requirements.txt に $1==<版> の行が無い" >&2; return 1; }
    printf '%s\n' "$version"
}

# _says <版の行> <コマンド…>: コマンドの --version が、その行を出すか
_says() {
    local want=$1
    shift
    "$@" --version 2>/dev/null | tr -d '\r' | grep -Fx -- "$want" >/dev/null
}

pinned_tool() {
    local package=$1 command=$2 version tool_version want
    version=$(pin "$package") || return 1
    # PyPI の <ツール>-py は、頭の 3 つがツールの版で、4 つ目は包みの版
    case "$package" in *-py) tool_version=${version%.*} ;; *) tool_version=$version ;; esac
    want=${3//%s/$tool_version}
    PINNED=("$command")
    command -v "$command" >/dev/null 2>&1 && _says "$want" "${PINNED[@]}" && return 0
    PINNED=(uvx --from "$package==$version" "$command")
    command -v uvx >/dev/null 2>&1 && _says "$want" "${PINNED[@]}" && return 0
    echo "$(basename "$0"): 版 $tool_version の $command を用意できない（PATH に同じ版が無く、uvx でも取れない。uv を入れるか、pip install $package==$version）"
    return 3
}

pinned_npx() {
    command -v npx >/dev/null 2>&1 && npx -y "$1" --help >/dev/null 2>&1 && return 0
    echo "$(basename "$0"): $1 を用意できない（npx が無いか、npm から取れないか、Node が古い。新しい Node を入れる）"
    return 3
}
