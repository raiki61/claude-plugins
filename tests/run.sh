#!/usr/bin/env bash
# 配布物の検証。CI とローカルで同じものを回す（/review-loop の P0-2 が「CI のテスト・lint を
# ローカル実行し緑を確認」を要求するので、その実体がこれ）。
#
# set -e は使わない——各ケースの終了コードを検査するのが目的で、
# 非ゼロで即死すると検査そのものが成立しない。
#
# graphloops の engine（2026-12-06 にプラグインを消し、今は works の写し works/.shared/core/graphloops）が起動した子（役・任せ先・
# 書く子。環境に GRAPHLOOPS_ENGINE_CHILD が立つ）からは走らせない——人の方針
# 『テスト（今だけ）』: ローカルで e2e の一式を回さない（CI で回す）。宣言の deny は sh -c や絶対パスの呼びに当たらないので入口でも拒む。
# 方針を解くときにこの段を消す（docs/adr/0069-engine-launches-skill-node-and-lanes.md の結果）
if [ -n "${GRAPHLOOPS_ENGINE_CHILD:-}" ]; then
    echo "tests/run.sh: engine が起動した子からは走らせない（人の方針: ローカルで e2e の一式を回さない。CI で回る）" >&2
    exit 2
fi
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# CL を読むのは tests/run/ の部品だけで、1 本ずつ見る shellcheck には読む側が見えない
# shellcheck disable=SC2034
CL="$ROOT/convergence-loops"   # convergence-loops の置き場（marketplace.json の source が指す）
# 置き場は TMPDIR から明示で取る——macOS の mktemp -d（型なし）は TMPDIR を見ずに利用者の一時ディレクトリ（/var/folders/…）へ
# 作る（実測 2026-09-25・macOS 26.6.2）。engine が sandbox の中で起動する役（investigator）が書けるのは TMPDIR だけなので、
# 型なしのままだとこの台本が mkdtemp の Operation not permitted で崩れる
WORK="$(mktemp -d "${TMPDIR:-/tmp}/run.XXXXXX")"
# **最後まで走らずに 0 で抜けた回は赤（2）。** 走った件数の定数（EXPECTED_CHECKS）で途中の抜けを見ていた形は 2026-11-18 にやめた
# （持ち主の決め。docs/reform/ledger.md）。代わりに、最後の行の直前で RUN_DONE=1 を立て、立たないまま 0 で終わる回
# （途中の exit 0・読み込んだ台本の exit）を終わりの値 2 にする。0 でない終わりの値はそのまま返す。
# 印の間は下の DONE_GUARD_OK が取り出して赤と緑を確かめる。( ) と $( ) の子のシェルは EXIT の trap を継がない（bash の仕様）
# >>> done-guard
RUN_DONE=
# trap の本文は関数に置く。文字列の中で rc を代入すると shellcheck が代入を読めず SC2154 で CI を赤にした（run 44272400817）
on_exit() {
    local rc=$?
    rm -rf "$WORK"
    if [ -z "$RUN_DONE" ] && [ "$rc" -eq 0 ]; then
        echo "tests/run.sh が最後の行まで走らずに終わりの値 0 で抜けた——残りの検査が走っていない（途中の exit 0 か、読み込んだ台本の exit）"
        exit 2
    fi
}
trap on_exit EXIT
# <<< done-guard

PY_BIN=$(command -v python3 || command -v python || true)
[ -n "$PY_BIN" ] || { echo "python3 / python が PATH に無い"; exit 2; }
# **この中の Python 検査は判定を `assert` に載せている。** `PYTHONOPTIMIZE`（`python -O` 相当）が
# 効いていると `assert` が 1 つ残らず消え、**全部が無条件に緑になる**。環境変数 1 つで検証が
# 丸ごと空振りする形なので、外して、外れたことを確かめる。
unset PYTHONOPTIMIZE
# 止める猶予の環境変数（graphloops の engine の role_run.py の GRACE_ENV。今は works の写しに在る）は外して走る——外の土台の下で engine がこの一式を
# 走らせると値を継ぎ、既定の 5 秒を前提に子を止める検査がその下でだけ崩れる（読めない値なら engine の import で全部落ちる）
unset GL_KILL_GRACE
# Claude Code の会話の中で回すと、会話の入口(cli・sdk-cli)と会話の一時の置き場を継ぐ。gates のローカルの文書の初見読みは
# これで親の Stop を待って読むか裏で読むか・どこを一時の置き場と見るかを変えるので、外して CI と同じ前提で走る(要る検査は自分で渡す)。
# GH_REPO は destgate が -R の無い投稿を宛先不明と見る環境の値なので、ローカルの値を継がない
unset CLAUDE_CODE_ENTRYPOINT CLAUDE_JOB_DIR GH_REPO
# **番人自身に `assert` を使うな。** 最適化が効いていると `assert __debug__` ごと消えるので、
# 番人が常に通る（実測: この形で書いたとき、最適化を効かせた写しが 529 件すべて緑になった）。
# 検査したい当のものを、検査のツールに使わない——値を印字して外から見る。
# 版も見る。Python 2 だと f-string が構文エラーになり、終了コード 1（＝「阻害要因あり」）で
# 落ちて、壊れているのか未収束なのかが区別できない——契約の 3 値が 1 つ潰れる。
"$PY_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' 2>/dev/null || {
    echo "$PY_BIN が Python 3.6 未満——この検査一式は f-string を使うので構文エラーになり、"
    echo "終了コード 1（阻害要因あり）と区別が付かない。python3 を PATH に入れてから走らせろ"
    exit 2
}
[ "$("$PY_BIN" -c 'print(__debug__)' 2>/dev/null)" = "True" ] || {
    echo "assert が無効（PYTHONOPTIMIZE か -O）——この検査一式は判定を assert に載せているので、"
    echo "このまま走らせると全件緑になる。無効化を外してから走らせろ"
    exit 2
}

fail=0
ran=0
# **環境で走れなかった検査（見送り）は合格と別に数える。** 各台本は見送りを 1 行ずつ「  ok   <検査> # SKIP <能力>: <理由>」
# （TAP 14 の SKIP 指示子。説明文の頭に欠けた能力の名前）で出すだけで、
# 拾う・数える・一覧にする・名前で許すか決めて FAIL_ON_SKIP=1 で失敗に数えるのはここ 1 か所——層ごとに一覧を作ると同じ見送りを二重に数える。
# 合格と同じ「ok」だけで出していたとき、ツールや OS の機能の無い CI は走らないまま緑になり、止める口が無かった
SKIP_MARK=' # SKIP'
SKIPS=()
# unittest の一式の見送り（「OK (skipped=N)」。予期した失敗が有れば「OK (skipped=N, expected failures=M)」と続く）。見送りの行を出さない一式の分で、
# FAIL_ON_SKIP には数えず、本数を最後に出す（expect_output の緑の腕）
UT_SKIP_RE='OK \(skipped=([0-9]+)[,)]'
UT_SKIPS=()
note_skips() {
    [[ "$1" == *"$SKIP_MARK"* ]] || return 0
    local l
    while IFS= read -r l; do
        l=${l%$'\r'}   # Windows の Python の出力の CRLF（expect_output を通らない呼びもここに来る）
        [[ "$l" == "  ok   "*"$SKIP_MARK"* ]] && SKIPS+=("${l#  ok   }")
    done <<< "$1"
}
# 拾った見送りの行から能力の名前を出す。名前の形（小文字・数字・-）でなければ空——名前の無い見送りは許しようが無いので、
# FAIL_ON_SKIP=1 の下では必ず失敗に数える（名前の打ち間違いも同じく失敗に倒れる）
skip_capability() {
    local rest=${1#*"$SKIP_MARK"}
    rest=${rest# }
    [[ "$rest" == *:* ]] || return 0
    local cap=${rest%%:*}
    [[ "$cap" =~ ^[a-z0-9][a-z0-9-]*$ ]] && printf '%s' "$cap"
}
# 走らせなかった検査の見送りの行を出し、拾い、1 件に数える（環境で走れない・変えた所に当たらない・変異の腕の回でない）。引数: 検査の名前・「<能力>: <理由>」
skip_check() {
    local line="  ok   $1$SKIP_MARK $2"
    echo "$line"; note_skips "$line"; ran=$((ran + 1))
}
# **変えた所だけを回す回（メインブランチに入れるゲート。tests/land-check.py が TESTS_AFFECTED と TESTS_CHANGED を渡す）。**
# scope で入力を宣言した検査は、宣言したプラグイン（TESTS_AFFECTED。変わったプラグインと、それに依存するプラグイン）がどれも無く、
# 宣言したパス（/ か . を含む語。頭で当てる）に当たる変わったファイル（TESTS_CHANGED。1 行に 1 本）も無ければ、走らせずに見送る。
# 宣言は次の scope まで続き、引数の無い scope で解く（「# ---- 」の区切りのコメントでは切り替わらない）。宣言の無い検査と、渡されない回（CI・ローカル）は全部を回す。
# 宣言は検査が読むプラグインとファイルを全部書く（漏れると、変えた所の赤を main に入った後の CI まで見落とす）。
# 子に継がせない——写しの上で tests/run.sh や台本を起動する検査まで見送りの回になる
LAND_AFFECTED=${TESTS_AFFECTED-} LAND_CHANGED=${TESTS_CHANGED-} LAND_SCOPED=${TESTS_AFFECTED+1}
unset TESTS_AFFECTED TESTS_CHANGED
SCOPE=()
scope() { SCOPE=("$@"); }
in_scope() {
    [ -n "$LAND_SCOPED" ] && [ "${#SCOPE[@]}" -gt 0 ] || return 0
    local s c
    for s in "${SCOPE[@]}"; do
        if [[ "$s" == */* || "$s" == *.* ]]; then
            while IFS= read -r c; do [[ -n "$c" && "$c" == "$s"* ]] && return 0; done <<< "$LAND_CHANGED"
        elif [[ " $LAND_AFFECTED " == *" $s "* ]]; then
            return 0
        fi
    done
    return 1
}
# どの OS で見送りを許すかは実装側で決めない——CI の定義か人が渡す
report_skips() {
    [ "${#SKIPS[@]}" -gt 0 ] || return 0
    local list=${SKIP_ALLOW:-} allow=() s cap a allowed denied=0
    list=${list//$'\n'/ }
    read -ra allow <<< "${list//,/ }"
    echo "見送り ${#SKIPS[@]} 件（この環境で走らなかった検査。FAIL_ON_SKIP=1 で、SKIP_ALLOW に能力の名前が無いものを失敗に数える）:"
    for s in "${SKIPS[@]}"; do
        cap=$(skip_capability "$s"); allowed=0
        if [ -n "$cap" ]; then
            for a in ${allow[@]+"${allow[@]}"}; do [ "$a" = "$cap" ] && allowed=1; done
        fi
        if [ "$allowed" = 1 ]; then
            echo "  - ${s}（SKIP_ALLOW で許した）"
        else
            echo "  - $s"
            denied=$((denied + 1))
        fi
    done
    if [ "${FAIL_ON_SKIP:-}" = 1 ] && [ "$denied" -gt 0 ]; then
        echo "見送りを失敗に数えた: $denied 件（FAIL_ON_SKIP=1。SKIP_ALLOW に無い能力か、名前の無い見送り）"
        fail=1
    fi
}

# 出力と終了コードの**両方**を検査する。終了コードを見ないと、対象が異常終了しても
# そのエラーメッセージが期待文字列を偶然含んでいれば ok になる（fail-open）。
# REVIEW.md のコード衛生観点が「検査自体が実行不能に終わったとき赤くなるか」を
# 要求しているので、それを配るスイート自身が満たしていなければならない。
#
# **期待メッセージを指定できることが要件。** スクリプトは末尾の例外境界で想定外の例外も
# exit 2 に倒すので、終了コードだけを見る検査は個別の型検査を消しても緑のまま通る
# （＝恒真）。どの検査が発火したかはメッセージでしか区別できない。
# 出力を見ないことが意図の呼び出しが渡す番兵。空文字を「見ない」の合図に使うと、
# 表の行から `|` が落ちて空文字で来たものと区別が付かない。
ANY_OUTPUT='__any_output__'

expect_output() {
    local want_exit=$1 want=$2 desc=$3
    shift 3
    # **期待メッセージが空の呼び出しをここで赤にする。** 空だと下の部分一致が恒真になり、
    # 終了コードだけを見る検査に静かに退化する（冒頭のとおり、その形は個別の検査を消しても
    # 緑のまま通る）。表駆動のループは 9 箇所あって、どの行から `|` が落ちても必ず空文字で
    # ここへ来る——**ガードを入口ごとに書き足すのでなく、全部が通るこの 1 本に持たせる**
    # （入口の片方だけを塞いで残りから通られたのが、この差分が 2 周かけて直した形である）。
    if [ -z "$want" ]; then
        echo "  FAIL $desc — 期待メッセージが空（表の行から | が落ちていないか）"
        fail=1; ran=$((ran + 1)); return
    fi
    if ! in_scope; then
        skip_check "$desc" "unchanged: 入力（${SCOPE[*]}）がこの変更で変わっていない（main に入った後の CI が回す）"; return
    fi
    local got
    got=$("$@" 2>&1)
    local got_exit=$?
    # **CRLF は差ではない。** 複数行の期待文字列（$'…\n…'）が windows でだけ 1 件も一致しなくなる
    # ので、CRLF を畳んでから比べる（実測 2026-09-16: これで記録レンズの 2 件が緑になった。中身は
    # 同じで、見えない \r が行末に付いていた）。**なぜ \r が付くかは未確定**——「Windows の Python は
    # 標準出力の \n を \r\n にする」だけでは、同じ python の出力を行末アンカーの sed で拾っている
    # 別の台本（2026-12-06 に消した graphloops/tests/run.sh）が windows で緑なことを説明できない。CR を全部落とすのではなく CRLF
    # だけを畳むのは、行の中に \r が残ること自体を見ている腕（CRLF で届く本文の検査）を消さないため。
    # 末尾の 1 つは別に見る（$() が改行を落とした後なので \r だけが残る）。**後置パターン除去
    # `${got%…}` は使わない**——bash では文字列長の 2 乗で効き、出力の大きい 1 ケースだけで 200ms
    # 使っていた（実測: 35,803 字で 201ms → 0.5ms）。
    got=${got//$'\r'$'\n'/$'\n'}
    case $got in *$'\r') got=${got:0:${#got} - 1};; esac
    ran=$((ran + 1))
    note_skips "$got"
    # **赤の行は検査の名前と食い違いだけにし、捕った出力は次の行から貼る。** 同じ行に続けると、出力の
    # 1 行目（多くは先に走った台本の見出し）が赤の中身に読める（実測: 0.21.4 の取りまとめ）
    if [ "$got_exit" != "$want_exit" ]; then
        echo "  FAIL $desc — exit $want_exit を期待したが $got_exit$(got_where "$got")"
        [ -n "$got" ] && printf '%s\n' "$got"
        fail=1
    elif [ "$want" = "$ANY_OUTPUT" ] || [[ "$got" == *"$want"* ]]; then
        echo "  ok   $desc"
        # **unittest の見送りを数えて出す。** unittest の一式（parallel.py・unittest discover）は見送りを「OK (skipped=N)」の 1 行にしか
        # 出さず、上の「OK」の部分一致で緑になる。見送りの行（SKIP_MARK）を出さないので FAIL_ON_SKIP にも載らず、CI のログにも残らなかった
        # （2026-11-28 の点検のタスク 900eef。Windows で 114 本が黙って抜けていた）。ここでは失敗にせず、本数を一覧に足して最後に出す
        if [[ "$got" =~ $UT_SKIP_RE ]]; then UT_SKIPS+=("${BASH_REMATCH[1]} 本: $desc"); fi
    else
        echo "  FAIL $desc — 出力に '$want' が無い$(got_where "$got")"
        [ -n "$got" ] && printf '%s\n' "$got"
        fail=1
    fi
}

got_where() {
    if [ -n "$1" ]; then echo "（出力は下の行）"; else echo "（出力は空）"; fi
}

# 終了コードだけを見る検査。`expect_output` に番兵を渡して委譲する（実行・集計・出力整形を二重に持たない。番兵の理由は上の定義位置）。
expect_exit() {
    local want=$1 desc=$2
    shift 2
    expect_output "$want" "$ANY_OUTPUT" "$desc" "$@"
}

# **空期待ガード自身の腕。** このガードは表駆動ループ 9 箇所すべての恒真化を 1 本で塞いで
# いるのに、それを守るものが何も無かった——検査を守る最後の 1 枚を誰も守っていない形で、
# この差分が 3 周かけて直してきたものと同じである。**副シェルで呼ぶ**——本体の fail / ran を
# 汚さずに、ガードの出力と副作用（実行せずに 1 件だけ赤で数える）だけを見る。
guard_probe=$( fail=0; ran=0; expect_output 2 "" "空期待の番人（この行の出力を検査する）" true
               printf '|ran=%s|fail=%s' "$ran" "$fail" )
ran=$((ran + 1))
case "$guard_probe" in
    *"期待メッセージが空"*"|ran=1|fail=1")
        echo "  ok   期待メッセージが空の呼び出しは、対象を実行せずに赤くなる（恒真に退化しない）" ;;
    *)
        echo "  FAIL 期待メッセージが空の呼び出しが赤にならない: $guard_probe"
        fail=1 ;;
esac

# **赤の行の形の腕。** 赤の 1 行目に捕った出力の本文が続かず、本文は次の行から行頭で出る。副シェルで本体を汚さない。
fail_probe=$( fail=0; ran=0
              expect_output 1 "x" "終了コードの腕" printf '別の台本の見出し\n'
              expect_output 0 "無い語" "出力の腕" printf '別の台本の見出し\n'
              expect_output 1 "x" "空の腕" true )
ran=$((ran + 1))
want_probe=$'  FAIL 終了コードの腕 — exit 1 を期待したが 0（出力は下の行）\n別の台本の見出し\n'
want_probe+=$'  FAIL 出力の腕 — 出力に \'無い語\' が無い（出力は下の行）\n別の台本の見出し\n'
want_probe+='  FAIL 空の腕 — exit 1 を期待したが 0（出力は空）'
if [ "$fail_probe" = "$want_probe" ]; then
    echo "  ok   赤の行は検査の名前と食い違いだけで、捕った出力は次の行から出る"
else
    echo "  FAIL 赤の行の形が違う（出力は下の行）"
    printf '%s\n' "$fail_probe"
    fail=1
fi

# **unittest の見送りの数え手の腕。** 緑の「OK (skipped=N)」だけを本数で一覧に足し、見送りの無い「OK」と赤の回は足さない。
# 一覧に足すだけで緑のままにする（FAIL_ON_SKIP に数えない）。副シェルで本体を汚さない。範囲の回（SCOPE）でも見送らせない
ut_probe=$( UT_SKIPS=(); fail=0; ran=0; SCOPE=()
            expect_output 0 "OK" "見送りの有る一式" printf 'Ran 5 tests\n\nOK (skipped=3)\n' >/dev/null
            expect_output 0 "OK" "見送りの無い一式" printf 'Ran 5 tests\n\nOK\n' >/dev/null
            expect_output 0 "OK" "予期した失敗も有る一式" printf 'Ran 5 tests\n\nOK (skipped=2, expected failures=1)\n' >/dev/null
            expect_output 0 "OK" "赤の一式" sh -c 'echo "OK (skipped=2)"; exit 1' >/dev/null
            printf '%s|' ${UT_SKIPS[@]+"${UT_SKIPS[@]}"}; printf 'fail=%s' "$fail" )
ran=$((ran + 1))
if [ "$ut_probe" = "3 本: 見送りの有る一式|2 本: 予期した失敗も有る一式|fail=1" ]; then
    echo "  ok   unittest の一式の「OK (skipped=N)」は緑の回だけ本数で一覧に足し、見送りの無い回と赤の回は足さない"
else
    echo "  FAIL unittest の見送りの数え方が違う: $ut_probe"
    fail=1
fi

# **見送りの拾い手自身の腕。** 行頭が「  ok   」で印を含む行だけを拾い（理由の無い印も拾う——拾い損ねは合格に化ける）、
# 行の途中の印は拾わない。副シェルで本体を汚さない。
# 引数: FAIL_ON_SKIP・SKIP_ALLOW・台本の出力（見送りの行の並び）。返り: |拾った件数|fail|失敗に数えた件数|許した印の件数|拾った行
skip_probe() {
    ( SKIPS=(); fail=0; ran=0; FAIL_ON_SKIP=$1; SKIP_ALLOW=$2
      expect_output 0 "終わり" "見送りの拾い手の腕" printf '%s終わり\n' "$3" >/dev/null
      report_skips > "$WORK/skip-probe.out"
      rep=$(cat "$WORK/skip-probe.out")
      denied=0
      [[ "$rep" =~ 失敗に数えた:\ ([0-9]+)\ 件 ]] && denied=${BASH_REMATCH[1]}
      marked=$(grep -c "（SKIP_ALLOW で許した）" "$WORK/skip-probe.out")
      printf '|n=%s|fail=%s|denied=%s|allowed=%s|%s' "${#SKIPS[@]}" "$fail" "$denied" "$marked" "${SKIPS[*]}" )
}
skip_in=$'  ok   甲 # SKIP 理由\n  ok   乙\nx  ok   丙 # SKIP fifo: 理由\n  ok   丁 # SKIP\n  ok   戊 # SKIP fifo: 理由\n  ok   己 # SKIP sh: 理由\n  ok   庚 # SKIP Fifo: 理由\n  ok   辛 # SKIP symlink: 理由\n'
skip_all="甲 # SKIP 理由 丁 # SKIP 戊 # SKIP fifo: 理由 己 # SKIP sh: 理由 庚 # SKIP Fifo: 理由 辛 # SKIP symlink: 理由"
skip_off=$(skip_probe "" "" "$skip_in")                 # 既定: 一覧に出すだけ
skip_on=$(skip_probe 1 "" "$skip_in")                   # 一覧が空: 全部を失敗に数える
skip_part=$(skip_probe 1 "fifo, sh,Fifo" "$skip_in")    # 許した名前だけ除く。名前無し・形でない名前（一覧に在っても Fifo）・一覧に無い名前は失敗
skip_off_allow=$(skip_probe "" "fifo,sh" "$skip_in")    # 一覧だけ渡しても FAIL_ON_SKIP が無ければ失敗にしない
skip_ok=$(skip_probe 1 "sh fifo" $'  ok   戊 # SKIP fifo: 理由\n  ok   己 # SKIP sh: 理由\n')   # 全部許せば緑
ran=$((ran + 1))
if [ "$skip_off" = "|n=6|fail=0|denied=0|allowed=0|$skip_all" ] && [ "$skip_on" = "|n=6|fail=1|denied=6|allowed=0|$skip_all" ] \
    && [ "$skip_part" = "|n=6|fail=1|denied=4|allowed=2|$skip_all" ] && [ "$skip_off_allow" = "|n=6|fail=0|denied=0|allowed=2|$skip_all" ] \
    && [ "$skip_ok" = "|n=2|fail=0|denied=0|allowed=2|戊 # SKIP fifo: 理由 己 # SKIP sh: 理由" ]; then
    echo "  ok   見送りの行は行頭の印で拾われ、既定では失敗にせず、FAIL_ON_SKIP=1 のとき SKIP_ALLOW に能力の名前が無い見送りだけを失敗に数える"
else
    echo "  FAIL 見送りの拾い手が期待と違う: 既定 $skip_off / 一覧が空 $skip_on / 一部許す $skip_part / 一覧だけ $skip_off_allow / 全部許す $skip_ok"
    fail=1
fi
# **変えた所だけを回す回の見送りの腕。** 入力のプラグインが変わったか、入力のパスの頭に当たる変わったファイルが在る検査は走り、
# どちらも無い検査は走らせずに見送りの行を出して 1 件に数え、宣言の無い検査と、渡されない回は走る。副シェルで本体を汚さない
scope_run() {
    ( LAND_SCOPED=$1; LAND_AFFECTED=gates; LAND_CHANGED=$'docs/a.md\ntests/removed-tests.py'; fail=0; ran=0; SKIPS=()
      scope tiers; expect_output 0 x "甲" echo x
      scope tiers gates; expect_output 0 x "乙" echo x
      scope tests/removed; expect_output 0 x "丙" echo x
      scope; expect_output 0 x "丁" echo x
      printf '|ran=%s|fail=%s|skips=%s' "$ran" "$fail" "${#SKIPS[@]}" )
}
scope_on=$(scope_run 1)
scope_off=$(scope_run "")
ran=$((ran + 1))
want_on=$'  ok   甲 # SKIP unchanged: 入力（tiers）がこの変更で変わっていない（main に入った後の CI が回す）\n  ok   乙\n  ok   丙\n  ok   丁\n|ran=4|fail=0|skips=1'
want_off=$'  ok   甲\n  ok   乙\n  ok   丙\n  ok   丁\n|ran=4|fail=0|skips=0'
if [ "$scope_on" = "$want_on" ] && [ "$scope_off" = "$want_off" ]; then
    echo "  ok   変えた所だけを回す回は、入力のプラグインもパスも変わっていない検査だけを見送って 1 件に数え、渡されない回は全部を回す"
else
    echo "  FAIL 変えた所だけを回す回の見送りが期待と違う: 渡した回 $scope_on / 渡さない回 $scope_off"
    fail=1
fi
# >>> parts
# **検査の本体は tests/run/ の部品（NN-<名前>.sh）に置き、名前の順（頭の 2 桁の番号の順）に、この同じシェルで source する。** 1 本で 6000 行を
# 超えた台本を、試験のファイルを 1000 行以下にする決まり（tests/layout.md の決まり 6）に合わせて分けた（タスク a967e5）。同じシェルで読むので、
# 変数・関数・scope の宣言・trap・exit・$0 は 1 本だった頃と同じに効く。読む部品は置き場の glob から取り、一覧を手で持たない
# ——置き場に在る .sh は必ず 1 回ずつ読まれる（名前の形と順は下の RUN_PARTS_OK が見る）。
# 読む前に構文を確かめる: source した部品の構文の誤りは、bash がその部品の残りを飛ばして次の部品へ進む（1 本の台本なら、そこで終わりの値 2 で
# 止まった）ので、同じく残りを走らせずに 2 で止める。
# この台本の本文を読むツール（scripts/doc-symbols.py・tests/run_parts.py を通す tests/py の台帳など）は、この印の間を部品の本文に置き換えて読む
run_parts=()
for run_part in "$ROOT"/tests/run/*.sh; do
    "$BASH" -n "$run_part" || { echo "tests/run.sh: 部品 $run_part を読めない（無いか、構文が壊れている。上の行）。残りの検査を走らせずに終わりの値 2 で止める"; exit 2; }
    run_parts+=("${run_part##*/}")
    # shellcheck source=/dev/null
    source "$run_part"
done
# <<< parts
# 部品の名前は NN-<名前>.sh（NN は部品ごとに違う 2 桁の番号）で、上の loop が字の並び（LC_ALL=C）と同じ順に 1 回ずつ読んだ。形の違うファイル
# （.sh でない・番号の無い物）は、置き場に在っても読まれないか、ロケールによって読む順が変わりうるので赤にする。部品の scope を継がずに必ず回す
scope
expect_output 0 "RUN_PARTS_OK" "tests/run/ の部品が、どれも番号の違う NN-<名前>.sh で、名前の順に 1 回ずつ読まれた" \
    bash -c 'want=$(cd "$1" && LC_ALL=C ls -A); shift; got=$(printf "%s\n" "$@")
        bad=$(printf "%s\n" "$want" | grep -Ev "^[0-9]{2}-[a-z0-9-]+\.sh\$")
        dup=$(printf "%s\n" "$want" | cut -c1-2 | uniq -d)
        if [ -n "$want" ] && [ -z "$bad" ] && [ -z "$dup" ] && [ "$want" = "$got" ]; then echo RUN_PARTS_OK
        else printf "置き場: %s\n読んだ: %s\n形の違う名前: %s\n重なった番号: %s\n" "$want" "$got" "$bad" "$dup"; fi' _ "$ROOT/tests/run" ${run_parts[@]+"${run_parts[@]}"}
# 同じ見送りを二重に数えていない（子の見送りの行をそのまま数えていたとき、見送りの件数と FAIL_ON_SKIP の数が倍になった）。
# 並べて比べるのは字の並び（LC_ALL=C）で——macOS の sort と uniq は en_US.UTF-8 の照合で、日本語の字だけが違う別の行を同じと見なし、
# 入力の変わっていない検査を見送るメインブランチに入れるゲートの回で、attention の 5 件の別の見送りを二重に数えたと赤にした
SKIPS_DUPS='d=$(printf "%s\n" "$@" | LC_ALL=C sort | LC_ALL=C uniq -d); [ -z "$d" ] && echo SKIPS_UNIQUE || printf "二重に数えた見送り:\n%s\n" "$d"'
expect_output 0 "SKIPS_DUPS_OK" "見送りの重なりの探し方が、日本語の字だけが違う別の行を同じと見なさず、同じ行の重なりは拾う" \
    bash -c 'a=$(bash -c "$1" _ "$2" "$3"); b=$(bash -c "$1" _ "$2" "$2")
        [ "$a" = SKIPS_UNIQUE ] && [[ "$b" == "二重に数えた見送り:"* ]] && echo SKIPS_DUPS_OK || printf "%s\n%s\n" "$a" "$b"' \
    _ "$SKIPS_DUPS" "catchup --switch: 同名のタグがあってもブランチを見失わない # SKIP x" "catchup --switch: 既に居れば移らず、居る扱い # SKIP x"
expect_output 0 "SKIPS_UNIQUE" "同じ見送りの行を二重に数えていない" \
    bash -c "$SKIPS_DUPS" _ ${SKIPS[@]+"${SKIPS[@]}"}

echo
report_skips
if [ "${#UT_SKIPS[@]}" -gt 0 ]; then
    echo "unittest の一式が見送った試験（見送りの行を出さない一式の分。FAIL_ON_SKIP には数えない）:"
    printf '  - %s\n' "${UT_SKIPS[@]}"
fi
if [ "$fail" = 0 ]; then
    echo "$ran 件すべて緑${SKIPS[0]+（見送り ${#SKIPS[@]} 件は上の一覧）}"
else
    echo "$ran 件のうち失敗あり"
fi
RUN_DONE=1   # 頭の done-guard の印（ここまで来た回だけ立つ）
exit "$fail"
