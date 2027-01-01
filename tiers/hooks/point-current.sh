#!/bin/sh
# tiers の statusline を使うアカウントだけ、<プラグインのデータのフォルダ>/current を今の版へのリンクに張り替える（SessionStart のフック。訳は
# lib/tiers_statusline.py の頭）。リンクが無いときは、settings.json の statusLine がこのリンクの下を指していれば作る。どちらでもなければ何もしない。
# 会話に字は出さず、いつも 0 で終わる。
#
# 使い方: point-current.sh <${CLAUDE_PLUGIN_DATA}> <${CLAUDE_PLUGIN_ROOT}>
link="$1/current" root=$2 script="$1/current/statusline/statusline.sh"
# Git Bash の sh は OSTYPE を持つ。持たない sh（dash など）では空で、下の * に当たる
# shellcheck disable=SC3028
case "${OSTYPE:-}" in
  msys* | cygwin*)
    # Windows の Git Bash の ln -s は既定でフォルダを丸ごと写し、ジャンクションを張れないので、張るのは Python の側。Python を起動するのは
    # 指す先が違うときだけ。readlink は /c/… の形を返すので、字でなく同じフォルダかで比べる。パスに空白が在ると statusLine は引用符で囲んで
    # 書かれている（tiers_statusline.py の command_for）ので、囲みまでは見ない
    points() { [ "$link" -ef "$root" ]; }
    point() { "$root/bin/tiers-statusline" link "$1" "$root"; }
    used=$script ;;
  *)
    points() { [ "$(readlink "$link")" = "$root" ]; }
    point() { ln -sfn "$root" "$link"; }
    used="\"$script\"" ;;
esac
{
  if [ -L "$link" ]; then
    points || point "$1"
  elif [ ! -e "$link" ] && grep -qF "$used" "${1%/plugins/data/*}/settings.json"; then
    point "$1"
  fi
} >/dev/null 2>&1
exit 0
