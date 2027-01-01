#!/usr/bin/env bash
# 終わりのあるバックグラウンド（run_in_background の Bash と Monitor〔印 herdr:ignore の付いた終わらない見張りは数えない〕と、
# バックグラウンドで起動したサブエージェント）の本数を出す。statusline.sh が「⧖ バックグラウンド作業中 N 本」の N に使う。
#
# 使い方: bg-count.sh <会話の記録 transcript_path>（statusline の入力の transcript_path。空ならサブエージェントは数えない）
#
# 元は持ち主のローカルの ~/.claude/herdr-bg-hold.sh の --count（2026-10-19 に tiers へ移した）。herdr へ作業中を報告し続ける見張り
# （--hook と report-agent の繰り返し）は 2026-10-13 に止めてあったので写していない。2026-10-12 から herdr の Claude 連携が会話の
# 持ち主を herdr:claude に登録し、ほかの報告を捨てるため、作業中は画面の印と herdr の判定ルール（claude-rule.toml）で出す。
#
# 決まり:
# - 数えるのは、この Claude の直下の Bash（shell-snapshots を source する bash -c）。終わらない見張り（使用率の見張りなど）は、
#   コマンドに印 `herdr:ignore` を書けば数えない（数えると作業中が解けない）。印は終わらない物だけに付ける。長く走る外の処理
#   の起動・承認・試験のような終わりのある背景に付けると、走っている間ずっと待機に見える（2026-10-01、work1 の Claude が run の起動
#   全部に付けていて、処理が 19 本走る間 idle だった）。
set -u
case $0 in */* | *\\*) here=${0%[/\\]*} ;; *) here=. ;; esac

# Windows の Git Bash の ps は、Windows の処理の番号・親・経過時間・コマンド行を出せない。シェルもサブエージェントも lib/tiers_bg.py が数える
# （数え方の決まりは下と同じ）。Python は、python3 が無い（python だけの）機械でも動くよう bin/ の入口と同じ選び方で選ぶ。選べない訳と、Claude が
# 見つからない訳は、statusline.sh と同じエラーの記録に残す
case "${OSTYPE:-}" in
  msys* | cygwin*)
    exec 2>>"${TMPDIR:-/tmp}/statusline-errors.log"
    # shellcheck disable=SC2034  # 下で読む pick-python.sh が使う
    plugin=tiers-bg-count min=3.8 stopped=
    set -- "$here/../lib/tiers_bg.py" windows "${1:-}"
    # shellcheck source=../bin/vendor/pick-python.sh
    . "$here/../bin/vendor/pick-python.sh" ;;
esac

# この台本を起動した Claude の pid を、親をたどって探す。
# 背景の Bash の親になる、いちばん近い Claude を採る。Claude のプロセスの名前（comm）は起動方法で 3 通りある:
#   - claude: 端末で ~/.local/bin/claude を起動した会話
#   - 2.1.302 など: ~/.local/share/claude/versions/<版> を直に起動した会話（名前が版の数字になる）。macOS の comm はパスごと
#     出るので */claude/versions/* で当たるが、Linux の comm はパスを持たず版の数字だけになるので、実行ファイルのパス（/proc/<pid>/exe）で見る
#     （2026-10-26 に python:3.14-slim で、versions/2.1.302 を直に起動した処理の comm が「2.1.302」、exe がパスごとなのを見た）
#   - claude bg-spare: claude --bg や claude attach で開く背景の会話。会話は daemon（claude）→ bg-pty-host → bg-spare の
#     bg-spare の中で動き、背景の Bash はその直下に付く。名前が「claude」とだけ合う物を探すと、上の daemon を採って
#     直下に Bash が無く、0 本と数えていた（2026-10-18、example-app の w9R:p1 で「1 shell」なのに印が出なかった）。
find_claude() {
  local p=$1 c
  while [ -n "$p" ] && [ "$p" -gt 1 ]; do
    c=$(ps -o comm= -p "$p" 2>/dev/null)
    case "$c" in
      "claude bg-spare"*|*/claude/versions/*|claude|*/claude) echo "$p"; return ;;
    esac
    case "$(readlink "/proc/$p/exe" 2>/dev/null)" in
      */claude/versions/*) echo "$p"; return ;;
    esac
    p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
  done
}
# この Claude の直下の背景（Bash と Monitor）の pid を並べる
# ps には -ww を付けて、コマンド行を幅で切らせない。ps はコマンド行を環境変数 COLUMNS の幅で切り（Linux の procps も macOS の ps も）、
# Claude Code は statusline を走らせる前に COLUMNS を端末の幅にする。幅 86 桁のペインでは行が「…/.claude-p3/shell-snapshots/」で切れて
# 目印の snapshot- が消え、裏のシェルが走っていても 0 本と数えていた（2026-12-05、my_notes の調べものの部署 3 つで「1 shell still running」
# なのに印が出ず、herdr が done と出した。タスク 7518c4。設定のフォルダの名前が長いアカウントほど、幅の広いペインでも切れる）。
bg_pids() {
  ps -ww -Ao pid=,ppid=,command= | awk -v c="$1" '$2==c && /shell-snapshots\/snapshot-/ && !/herdr:ignore/ {print $1}'
}
# 会話の記録 $1 の隣のサブエージェントのうち、まだ走っている物の本数。$2 はこの Claude のプロセスが起きた時刻（UNIX 秒。空なら見ない）。
# 終わったと見る決まりは lib/tiers_bg.py の agents。
bg_agents() {
  [ -n "${1:-}" ] || { echo 0; return; }
  python3 "$here/../lib/tiers_bg.py" agents "$1" "${2:-}" 2>/dev/null || echo 0
}

claude_pid=$(find_claude "$PPID")
# 会話でない Claude（背景の会話をまとめる daemon）を採ったか、見つからなかったときは、シェルを 0 本と数えて黙って待機に見せず、
# statusline.sh と同じエラーの記録に残す。Claude Code が起動方法やプロセスの名前を変えるとここが外れる（上の find_claude の
# 2026-10-18 の外れ方は、どこにも記録されずに続いていた）。
case "$(ps -ww -o command= -p "${claude_pid:-0}" 2>/dev/null)" in
  ""|*" daemon run"*)
    printf '%s %s bg-count: 会話の Claude が見つからない（親の名前: %s）\n' "$(date '+%m-%dT%H:%M:%S')" "${HERDR_PANE_ID:-?}" \
      "$(p=$PPID; while [ "${p:-0}" -gt 1 ]; do ps -o comm= -p "$p" | sed 's#.*/##'; p=$(ps -o ppid= -p "$p" | tr -d ' '); done | paste -sd '<' -)" \
      >> "${TMPDIR:-/tmp}/statusline-errors.log"
    claude_pid="" ;;
esac
shells=0
[ -n "$claude_pid" ] && shells=$(bg_pids "$claude_pid" | wc -l | tr -d ' ')
born=""
# 起きた時刻は ps の経過時間（etime。[[dd-]hh:]mm:ss。macOS にも Linux にも在る）を今から引いて出す。BSD の date -j -f で ps の lstart を
# 読むと、macOS でも GNU coreutils の date が先に PATH に在る（Homebrew の gnubin）環境では date が -j を知らず空になり、知らせ無しに
# 終わったサブエージェントを 6 時間走っていると数える。lstart を読むと LC_TIME が日本語のときも読めなかったが、etime は数字だけで言葉に依らない
[ -n "$claude_pid" ] && born=$(ps -o etime= -p "$claude_pid" 2>/dev/null | tr -d ' ' \
  | awk -F'[-:]' -v now="$(date +%s)" 'NF >= 2 && NF <= 4 { s = $1; for (i = 2; i <= NF; i++) s = s * (NF == 4 && i == 2 ? 24 : 60) + $i; print now - s }')
echo $(( shells + $(bg_agents "${1:-}" "$born") ))
