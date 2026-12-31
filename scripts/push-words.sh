#!/usr/bin/env bash
# push する commit に、この機械の持ち主が公開しないと決めた語が入っていれば止める。.githooks/pre-push が、どのブランチの push でも呼ぶ。
# 語の一覧はリポジトリに置かず、機械ごとの設定 ${XDG_CONFIG_HOME:-~/.config}/claude-plugins/push-words.txt に置く
# （1 行に 1 つの拡張正規表現。大文字と小文字は分けない。空の行と # で始まる行は読まない）。一覧の無い機械では、無いと 1 行出して通す。
# 見る範囲は、渡した commit から辿れて、push 先に今在るどのブランチからも辿れない commit の全部。途中の commit に入れて後の commit で消した語も、
# 履歴に残るので止める。push 先に在る物は、手元の写し（refs/remotes）でなく push 先に聞く。写しが古い clone で、push 先にもう無い履歴を
# 公開済みと数えないため。push 先の先頭が手元に無ければ、その先頭は除けないので履歴の全部を見る（十数秒）。
# 見る所は、push 先の ref の名前・commit のメッセージと作者・注釈付きの tag の文・足した行・足したか変えたファイルのパス。消した行は見ない（語を消す commit は通す）。
# merge の commit は、merge が自分で足した行だけを見る（取り込んだ行は、元の commit の側で見る）。親が 3 つ以上の merge の足した行と、差分に出ない
# バイナリのファイルの中身（圧縮した物など）は見ない。--no-verify の push と GitHub の画面での変更は通る（scripts/light-check.sh の頭と同じ）。
# 既製品を使わない訳: git-secrets（https://github.com/awslabs/git-secrets ）は一覧を外に置けるが、フックは commit の時だけで、push する範囲を
# 見る口が無い。gitleaks（https://github.com/gitleaks/gitleaks ）は範囲を見られるが、文書に在るのは差分の足した行だけで、メッセージを見るとは無い。
# 使い方: scripts/push-words.sh <commit か tag> <push 先の URL> <push 先の ref>。終わりの値: 0 は無し（か一覧が無い）、1 は見つけた、
# ほかは調べられない（push は止める）。
set -euo pipefail
export LC_ALL=C.UTF-8
list="${XDG_CONFIG_HOME:-$HOME/.config}/claude-plugins/push-words.txt"
if [ ! -e "$list" ] && [ ! -L "$list" ]; then
    echo "push-words: 公開しない語の一覧（$list）が無いので見ない"
    exit 0
fi
words=$(sed -E -e 's/\r$//' -e '/^[[:space:]]*(#|$)/d' "$list") || { echo "push-words: $list を読めない"; exit 2; }
[ -n "$words" ] || { echo "push-words: $list に語が 1 つも無い"; exit 2; }
# search <何を見たか>: 標準入力から語を探し、在れば頭の 20 行を出して found を 1 にする
found=0
search() {
    local out rc=0
    out=$(grep -aniE -f <(printf '%s\n' "$words")) || rc=$?
    case $rc in
        0) echo "push-words: $1に、公開しない語が在る"; head -n 20 <<<"$out" | cut -c1-200; found=1 ;;
        1) ;;
        *) echo "push-words: $list の正規表現を grep が読めない"; exit 2 ;;
    esac
}
heads=$(git ls-remote --heads "$2") || { echo "push-words: push 先（$2）に在るブランチを読めない"; exit 2; }
range=("$1" --not)
while read -r sha _; do
    if [ -n "$sha" ] && git cat-file -e "$sha^{commit}" 2>/dev/null; then range+=("$sha"); fi
done <<<"$heads"
search "ref の名前" <<<"$3"
messages=$(git log --format='%h %an <%ae> %cn <%ce>%n%B' "${range[@]}")
if [ "$(git cat-file -t "$1")" = tag ]; then messages+=$'\n'$(git cat-file tag "$1"); fi
search "メッセージか作者" <<<"$messages"
show=(git -c core.quotePath=false log --diff-merges=remerge --no-renames --no-color --no-ext-diff --no-textconv --format=)
paths=$("${show[@]}" --diff-filter=d --name-only "${range[@]}")
search "ファイルのパス" <<<"$paths"
# -U0: 変えていない行を出さない。+ で始まる行だけを残す
added=$("${show[@]}" -p -U0 "${range[@]}" | sed -n '/^+/p')
search "足した行" <<<"$added"
exit "$found"
