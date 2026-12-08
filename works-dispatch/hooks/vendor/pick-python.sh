# shellcheck shell=bash disable=SC2154
# （plugin・stopped・missing_status は読む側が決める。1 本ずつ見る shellcheck には見えないので SC2154 を外す）
# shared-copy: libs/pick-python/pick-python.sh
# プラグインが Python の台本を起動するときの、Python の選び方の本体。読む側（各プラグインの run-python.sh と、tiers・rent-or-buy の
# bin/ の入口）が、名前（plugin）・省いたときの下限（min）・選べないときの知らせに足す一言（stopped）を決めてから、この本文を . で読む。
# 本文は POSIX の sh（dash など）でも読める。bash だけの書き方は --once を渡したときに通る所だけで、sh で読む物（sh と Python の両方が読む台本の
# bin/ の入口。#!/bin/sh で起動する）は --once を渡さない。プラグインは 1 つずつ
# 配られ、入れた後はほかのプラグインのファイルを読めないので、同じ本文を各プラグインに写して持つ（scripts/shared-copies.py が
# 写しを同じに保つ。正本はリポジトリの libs/pick-python/pick-python.sh で、直すのは正本、配るのは
# python3 scripts/shared-copies.py --sync libs/pick-python/pick-python.sh。決まりは docs/standards/shared-libraries.md）。
#
# 公開の口（docs/standards/shared-libraries.md の決まり 4）: 読む側が先に決める変数は plugin・min・stopped・missing_status・
# missing_message の 5 つ。missing_message は選べないときに出す 1 行で、省けば下の日本語の 1 行（rent-or-buy は、ほかの訳と同じ英語の
# 1 行を渡す）。missing_status は選べないときの終了の値で、省けば 1。台本の終了の値の 1 や 2 に意味を持たせている読む側（convergence-loops は
# 記録の検証器の「阻害要因あり」「記録が不正」に使い、選べないときは 127 で分ける。tiers の tiers-statusline も 127 で、statusline.sh が
# refresh の失敗の 1 と分ける）が、混ざらない値を決める。この本文は
# 選んだ Python で台本を exec するか、選べなければ missing_status で終わるので、読む側へ返す変数と関数は無い。
#
# 使い方（run-python.sh が受ける引数）: [--once] [--min <版>] <台本> [引数...]。bin/ の入口は自分の path を頭に足して
# （set -- "$0" "$@"）読み、選んだ Python で自分を起動し直す。
# python3・python・版の付いた名前（python3.20 から --min の版まで、新しい順）・py -3 の順に、実際に起きて --min 以上の物を選ぶ。
# 版の付いた名前を試すのは、uv で入れた Python がその名前でだけ PATH に在り、PATH の python3 が macOS 付属の 3.9 のことがあるため
# （uv は既定で版の付いた名前だけを入れる。https://docs.astral.sh/uv/guides/install-python/ 。docs/standards/cross-os.md の決まり 1）。
# python3・python の後に置くのは、今動いている機械で選ばれる Python を変えないため。上の端の 3.20 は、新しい版が出るたびに
# 直さずに済むよう今の最新より先まで含めた決めた値。PATH の頭の物をそのまま使わないのは、Windows の python3・python が、
# Python を入れていないと Microsoft Store へ誘う代わりの物（WindowsApps の中の物。起動すると案内を出して終わる）に当たり、
# `command -v python3 || command -v python` ではその物を選んで python に落ちないため（フックが毎回落ち、Claude Code はフックの
# 落ちを会話を止めない誤りとして扱うので、フックが黙って外れる）。
# 選べなければ、訳と直し方を 1 行で stderr に出し、終了の値 missing_status（省けば 1）で終わる（Claude Code はフックの終了の値 1 を、
# 会話を止めない誤りとして見せる）。PATH の外のツールに頼らない（bash の組み込みだけで書く。試験は PATH を偽の名前だけにして回す）。
once=
while :; do
  case "$1" in
    --min) min=$2; shift 2 ;;
    # --once: 選べないときの知らせを、会話ごとに 1 回だけ誤り（終了の値 missing_status）として出す。フックはターンごと・Bash のたび・
    # 起動するたびに走るので、毎回出すと画面がその 1 行で埋まる（works-dispatch のまっさらな環境での 4 回目・5 回目の試し）。
    # 会話の id はフックの入力から読み、そのプラグインの全部のフックで同じ印を使う（1 つの会話で 1 回）
    --once) once=1; shift ;;
    *) break ;;
  esac
done
want="(${min%%.*}, ${min#*.})"
# 版の付いた名前は 3 系の --min（ドット付き）のときだけ足す（--min 99.0 で python3.N を試しても当たらない）
named='' tried='' n=20
case "$min" in
  3.*) while [ "$n" -ge "${min#*.}" ]; do named="$named python3.$n"; n=$((n - 1)); done
       [ -n "$named" ] && tried="python3.20〜python3.${min#*.}・" ;;
esac
# shellcheck disable=SC2086
for cand in python3 python $named "py -3"; do
  command -v "${cand%% *}" >/dev/null 2>&1 || continue
  # shellcheck disable=SC2086
  if $cand -c "import sys; sys.exit(0 if sys.version_info >= $want else 1)" >/dev/null 2>&1; then
    # shellcheck disable=SC2086
    exec $cand "$@"
  fi
done
if [ -n "$once" ]; then
  IFS= read -r -d '' input || true   # bash の組み込みだけで読む（PATH の外のツールに頼らない）
  re='"session_id"[[:space:]]*:[[:space:]]*"([^"]*)"'
  sid=
  [[ $input =~ $re ]] && sid=${BASH_REMATCH[1]}
  mark="${TMPDIR:-/tmp}/${plugin}-no-python-${sid:-none}"
  [ -e "$mark" ] && exit 0
  : > "$mark" 2>/dev/null
fi
[ -n "${missing_message-}" ] || missing_message="${plugin}: Python $min 以上が見つからない${stopped}（python3・python・${tried}py -3 を試した）。Python $min 以上を入れる。入れてあるのに見つからないなら、入れた場所を PATH に足す。Windows で python3 や python が Microsoft Store へ誘うなら、設定 → アプリ → アプリ実行エイリアス で python.exe と python3.exe の「アプリ インストーラー」を切る"
echo "$missing_message" >&2
exit "${missing_status:-1}"
