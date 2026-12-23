# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- gates: フックの Python を選ぶ入口と coldread ゲート ----
# 変えた所だけを回す回の入力（scope の説明は上の in_scope）: ここから waitgate までは gates のフックと、その試験の台本
scope gates tests/coldread tests/destgate tests/searchgate tests/waitgate
# ---- gates/hooks/run-python.sh: フックと手で打つコマンドの、Python を選ぶ入口（docs/standards/cross-os.md の決まり 1） ----
# PATH を偽の名前だけにする。訳と形は tests/gates-run-python-case.sh の頭
expect_output 0 "PICKED" "gates run-python.sh: python3 が要る版に足りず、版の付いた名前（python3.10）が起きるなら、それを選ぶ" \
    bash "$ROOT/tests/gates-run-python-case.sh" versioned "$PY_BIN"
expect_output 0 "PICKED" "gates run-python.sh: python3 が起きて要る版なら、版の付いた名前が在っても python3 を選ぶ（今の機械で選ぶ物を変えない）" \
    bash "$ROOT/tests/gates-run-python-case.sh" order "$PY_BIN"
expect_output 1 "入れた場所を PATH に足す" "gates run-python.sh: 起きる Python が無ければ、試した物と、入れ方と PATH の直し方を出して 1 で終わる" \
    bash "$ROOT/tests/gates-run-python-case.sh" none "$PY_BIN"
# ---- coldread ゲート ------------------------------------------------------
# 読み役は COLDREAD_READER_CMD のスタブに差し替えて検査する(CI に claude も Keychain も無い)。
# allow 系は「出力が空」を ALLOW_EMPTY の目印に変換して検査する(空文字の contains は恒真のため)。
# 実際の LLM 読み役を通した実測は配布前にローカルで行う。
CR_CASE="$ROOT/tests/coldread-case.sh"
CR_CFG="$WORK/coldread-cfg"; mkdir -p "$CR_CFG"
# 「本文ファイルが無い」検査の置き場。run ごとの $WORK の下で作らないので、無いと決まる
# (/tmp/body.md のような決め打ちは、ほかの会話の下書きが在ると赤になった。タスク 8ae599)
CR_NOFILE="$WORK/no-such-dir"
CR_PAD=$("$PY_BIN" -c "print('x'*420)")
# 生成側の stdout を UTF-8 に固定する。Windows の既定 code page(cp1252/cp932)では
# 日本語が UnicodeEncodeError で落ち、CR_BODY が空のまま以降のテストが走っていた
# (日本語本文の検査が実質 x の羅列になる)。
CR_BODY=$(PYTHONIOENCODING=utf-8 "$PY_BIN" -c "print('これは検査対象の本文です。'*20)")
if [ "${#CR_BODY}" -lt 200 ]; then
    echo "  FAIL テスト土台: CR_BODY が生成できていない(長さ ${#CR_BODY})"
    fail=1
fi
CR_POST="gh issue comment 1 --body-file - <<'EOF'
$CR_BODY
$CR_PAD
EOF"
# 読み役の代役は claude -p --output-format json と同じ形の答えを出す(ゲートは structured_output を読む)。
# 答えは tests/coldread-reply.py で組む。$CR_ANS は、代役の文字列(sh -c で走る)の中で展開される字のまま入れる
export CR_PY="$PY_BIN" CR_REPLY_PY="$ROOT/tests/coldread-reply.py"
CR_ANS='"$CR_PY" "$CR_REPLY_PY"'
CR_STUB_CLEAN="cat >/dev/null; $CR_ANS"
CR_STUB_BLOCK="cat >/dev/null; $CR_ANS 'stuck=F3 が何か本文で解決できない' 'question=期限はいつか'"
# 読み役の詰まりで止めたときにだけ出る句(ゲートの deny の頭。coldread-gate.py)。「詰まり」だけを待つと、通した時の
# 「coldreader の検査を通過(詰まりゼロ)」にも当たり、止めるはずの投稿を通しても緑のままになる(タスク 900eef の点検)
CR_DENIED='がこの本文で詰まった('
CR_STUB_QUEST="cat >/dev/null; $CR_ANS 'question=期限はいつか'"
# 3 回目からは前の回から残った詰まりだけが止める。続けて止まる数を見る検査は、前の回の印の付いた詰まりを返す代役を使う
CR_STUB_CARRY="cat >/dev/null; $CR_ANS 'stuck+carried=F3 が何か本文で解決できない' 'question=期限はいつか'"
# 直した本文では止める数が前の回より 1 つ減るので、直しながら止まり続ける検査は 2 件返す代役を使う
CR_STUB_CARRY2="cat >/dev/null; $CR_ANS 'stuck+carried=F3 が何か本文で解決できない' 'stuck+carried=F4 が何か本文で解決できない'"
CR_STUB_FAIL='cat >/dev/null; exit 1'
# 読み役の代役: 届いた依頼文+本文に印(ASCII)が在るかで返す文言を変える(本文が実際に届いたことまで見る)。
# 印は字のまま比べる(空白・括弧を含んでよい。" と $ と ` と \ は含めない)
cr_stub_sees() { printf 'b=$(cat); case "$b" in *"%s"*) %s "stuck=%s が届いた";; *) %s "stuck=%s が届いていない";; esac' "$1" "$CR_ANS" "$1" "$CR_ANS" "$1"; }
# ゲートを module として読む前置き(-c の頭に付ける)
CR_LOAD='import importlib.util,sys
spec=importlib.util.spec_from_file_location("g", sys.argv[1]); g=importlib.util.module_from_spec(spec); spec.loader.exec_module(g)'
# deny 理由そのものを読む検査の口。ケースの stdout（フックの JSON）をパイプで受ける。
#
# **Python から bash を起動して引数で渡すな。** 改行を含む引数（ヒアドキュメントの投稿）は
# Windows で切り落とされ、ゲートは本文の無いコマンドを見て「投稿でない」と素通しにする
# （実測 2026-09-16: windows-latest だけでこの口を使う 2 件が赤く、同じケースを直に起動する
# 隣の検査は緑だった。JSON でなく ALLOW_EMPTY が返っていた）。
#
# **判定は file に置き、argv は ASCII だけにする。** 印字も ascii() で ASCII に落とす——Windows の
# stdio は locale 既定の code page（cp1252 を実測）で、日本語をそのまま印字すると化けるか落ちる。
# **落ちるときは長さを添える**: 語が見つからないのか理由そのものが短いのかは、長さを見ないと
# 切り分けられない（実測 2026-09-16: 理由が 49 字で届いていたのに『HEAD_OK が無い』しか出ず、
# 切り分けに CI を 1 周余計に使った）。
cat > "$WORK/cr-reason.py" <<'PY'
import json
import sys

# 埋め込みの script は自分で標準出力を直す（Windows の既定は cp1252。印字は ascii() で
# ASCII に落としているが、例外の文言は日本語なので、直さないと落ち方が化ける）
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

RAW = sys.stdin.buffer.read()
try:
    # 化けても落とさずに印字できる形で読む（backslashreplace）。復号で落とすと、
    # 「JSON が来ていない」のか「文字が化けた」のかが分からない
    reason = json.loads(RAW.decode("utf-8", "backslashreplace"))[
        "hookSpecificOutput"]["permissionDecisionReason"]
except Exception as exc:
    sys.exit("deny の JSON が読めない(%s): bytes=%d %s" % (exc, len(RAW), ascii(RAW[:200])))


def gate():
    """ゲートを module として読む（知らせの字を写さずに定数から引く mode が使う。パスは cr_reason が argv[2] に渡す）"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("g", sys.argv[2])
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


def carry_only_note(r):
    # 埋める値のうち続けて止まった数と字数の書き直しは回ごとに変わるので、】より後ろ（CARRY_ONLY_ROUND だけを埋める所）を引く
    g = gate()
    return g.STREAK_CARRY_NOTE.split("】", 1)[1] % g.CARRY_ONLY_ROUND in r


CHECKS = {
    # 連続の案内は書き手（session）ごと。他のセッションの deny は自分の 1 回目に出さない
    "no-streak": ("SID_ISOLATED", lambda r: "回続けて" not in r),
    # 続けて止まった知らせは deny 理由の先頭に在る（末尾に置いた案内は 36 回無視された）
    "streak-head": ("HEAD_OK", lambda r: r.startswith("【") and "回続けて止まった" in r[:40]),
    # 逃げ道（COLDREAD_SKIP=1）を付けて出せと案内しない（持ち主の判断 2026-10-16）
    "no-skip-advice": ("NO_SKIP_ADVICE", lambda r: "COLDREAD_SKIP=1 を付け" not in r and "でその本文を出す" not in r),
    # 続けて止まった知らせは、この先は前の回から残った物だけで止まると言う（STREAK_CARRY_NOTE を引く）
    "streak-carry": ("CARRY_ONLY_OK", carry_only_note),
}
mode = sys.argv[1]
if mode not in CHECKS:
    sys.exit("知らない mode: %s（在るのは %s）" % (mode, "/".join(CHECKS)))
mark, ok = CHECKS[mode]
print(mark if ok(reason) else "BAD: mode=%s bytes=%d chars=%d head=%s tail=%s"
      % (mode, len(RAW), len(reason), ascii(reason[:80]), ascii(reason[-40:])))
PY

# 使い方: cr_reason <session|-> <mode> <ケースの起動...>
# 本体（()）を副シェルにして、session の環境変数を後続の検査に残さない。
cr_reason() (
    sid=$1 mode=$2
    shift 2
    [ "$sid" = "-" ] || export COLDREAD_TEST_SESSION="$sid"
    "$@" | "$PY_BIN" "$WORK/cr-reason.py" "$mode" "$ROOT/gates/hooks/coldread-gate.py"
)

# 記録（skip.log・misses.log）を読む検査の口。新しい置き場でケースを 1 回だけ回し、その回が書いた記録を出す。
# 前は共有の置き場（$CR_CFG）に前の検査が書いた記録を後から読んでいて、前の検査の順や中身を変えると関係のない所で
# 赤になり、単独では走らなかった（2026-11-28 の点検の台帳）。記録が無ければ「記録なし」を出して 3 で終わる（無いのを緑にしない）。
# 使い方: cr_log <記録の名> <読み役の代役> <コマンド>
cr_log() (
    name=$1
    shift
    cfg=$(mktemp -d "$WORK/cr-log.XXXXXX")
    "$CR_CASE" "$cfg" "$@" >/dev/null
    [ -f "$cfg/coldread-gate/$name" ] || { echo "記録なし: $name"; exit 3; }
    cat "$cfg/coldread-gate/$name"
)
# 使い方: cr_log_count <語> <cr_log の引数...>。記録に語が在る行の数を grep -c の形で出す（記録が無ければ cr_log の 3）
cr_log_count() {
    local word=$1 out
    shift
    out=$(cr_log "$@") || { printf '%s\n' "$out"; return 3; }
    printf '%s\n' "$out" | grep -c -- "$word"
}

echo "coldread ゲート:"
expect_output 0 "ALLOW_EMPTY" "投稿以外の長いコマンドは素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "git status && echo $CR_PAD"
expect_output 0 "ALLOW_EMPTY" "gh の読み取りは素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr view 12 --json state # $CR_PAD"
expect_output 0 "ALLOW_EMPTY" "400 文字未満の返信は素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body 'ありがとうございます'"
# 逃げ道 COLDREAD_SKIP=1 はエージェントに使わせない(持ち主の判断 2026-10-16)。書かれていても検査を外さず、
# 書いた事実だけを記録に残す。持ち主が自分で出すときは Claude Code の ! か自分の端末で打つ(gates/README.md)
expect_output 0 "$CR_DENIED" "COLDREAD_SKIP=1 を付けても検査は外れない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "COLDREAD_SKIP=1 $CR_POST"
expect_output 0 "refused" "効かせなかった逃げ道も記録に残る" \
    cr_log skip.log "$CR_STUB_BLOCK" "COLDREAD_SKIP=1 $CR_POST"
expect_output 0 "NO_SKIP_ADVICE" "止めた理由の文は、逃げ道を付けて出せと案内しない" \
    cr_reason - no-skip-advice \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "COLDREAD_SKIP=1 $CR_POST"
# 本文や旗の値に逃げ道の文字列が入っていても、検査は外れない。「詰まり」を期待するのは、deny になった事実でなく
# 読み役が実際に本文を読んだことまで見るため($CR_STUB_FAIL だと「coldreader の起動に失敗」でも緑になる)
CR_BODY_MENTIONS="gh issue comment 1 --body-file - <<'EOF'
$CR_BODY
検査を飛ばすときは COLDREAD_SKIP=1 を付けて再実行します。
$CR_PAD
EOF"
expect_output 0 "$CR_DENIED" "本文が COLDREAD_SKIP=1 に言及するだけでは外れない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_BODY_MENTIONS"
expect_output 0 "$CR_DENIED" "旗の値としての COLDREAD_SKIP=1 でも外れない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body 'COLDREAD_SKIP=1 $CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "cd の次の行に逃げ道を前置しても外れない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "cd /tmp
COLDREAD_SKIP=1 $CR_POST"
expect_output 0 "$CR_DENIED" "&& の先に逃げ道を前置しても外れない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "cd /tmp && COLDREAD_SKIP=1 $CR_POST"
expect_output 0 "解析できない" "解析できないコマンドは、逃げ道を前置しても止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "COLDREAD_SKIP=1 gh issue comment 1 --body '引用が閉じない $CR_BODY $CR_PAD"
expect_output 0 "取り出せない" "本文ファイルが無ければ deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file $CR_NOFILE/real.md # $CR_PAD"
expect_output 0 "通じやすさのみ" "読み役が CLEAN なら通り、保証範囲の注が載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_CLEAN" "$CR_POST"
expect_output 0 "$CR_DENIED" "読み役の詰まりで deny になり指摘が載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_POST"
expect_output 0 "残った疑問" "疑問のみなら通り、申し送りが載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_QUEST" "$CR_POST"
expect_output 0 "coldreader(文脈ゼロの読み手)の起動に失敗" "読み役の故障は止めて、持ち主に渡す案内を出す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "$CR_POST"
expect_output 0 "NO_SKIP_ADVICE" "読み役の故障の理由の文も、逃げ道を案内しない" \
    cr_reason - no-skip-advice \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "$CR_POST"
# 行継続(`\` + 改行)。tokenize は改行を区切りの演算子として残すので、正規化しないと 1 つの
# gh 呼び出しが複数の単純コマンドに割れる。旗だけが載った断片は gh 呼び出しと認識されず、
# 本文旗が引数列から消えて「投稿でない」として無検査・無記録で素通しになっていた。
# 2026-09-03 の issue 3 本は逃げ道で通った(記録は残る)が、同じ 3 本から逃げ道を外すと
# この経路で記録の無い素通しになることを実測した——同じコマンドに独立した穴が 2 つ在った。
# 4 形を張るのは折り返す位置で壊れ方が変わるため。期待を「詰まり」にするのは、
# deny になった事実でなく読み役が実際に本文を読んだことまで見るため。
expect_output 0 "$CR_DENIED" "行継続: 旗の前で折り返してもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 \\
  --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "行継続: サブコマンドの後で折り返してもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue \\
  comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "行継続: gh api の本文をヒアドキュメント(-F body=@-)で渡し、旗ごとに折り返してもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api repos/o/r/issues -X POST \\
  -f title='t' \\
  -F body=@- <<'EOF'
$CR_BODY
$CR_PAD
EOF"
CR_CONT_CRLF=$(printf "gh issue comment 1 \\\\\r\n  --body '%s %s'" "$CR_BODY" "$CR_PAD")
expect_output 0 "$CR_DENIED" "行継続: CRLF で届いてもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_CONT_CRLF"
# 単一引用の中の `\`+改行 は行継続ではない(シェルが畳まない)。畳んでしまうと本文が
# 書かれたとおりに読み役へ渡らないので、こちらは保つ側を張る。
# 期待を「詰まり」にすると畳んでも緑になる(どちらでも読み役は走る)ので、読み役の側で
# 本文を実際に見て、畳まれたかどうかで返す文言を変える。
#
# **読み役の代役は file に置く（日本語を argv に載せない）。** grep の綴りを sh の引数で渡すと、
# 引用の層が 3 つ（run.sh → ケース → sh -c）重なった上に OS ごとの引数の受け渡しが混ざり、
# 空振りしても「畳まれてしまった」としか分からない。**何が届いたかを印字させる**——届いた
# バイト数と印の周りの生の姿を添える（実測 2026-09-16: windows-latest だけ赤く、畳まれたのか
# 行末に \r が付いたのかが分からず、切り分けに CI を 1 周余計に使った）。
cat > "$WORK/fold-stub.py" <<'PY'
import sys

# 埋め込みの script は自分で標準出力を直す（報告は UTF-8 の bytes で書くが、例外の文言は
# 日本語なので、Windows の既定 cp1252 のままだと落ち方が化ける）
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

RAW = sys.stdin.buffer.read()          # 依頼文＋本文（読み役に届くものそのまま）
MARK = "まえ".encode("utf-8")
at = RAW.find(MARK)
# 畳まずに届いたなら、印の直後は `\` と改行がそのまま在る（\r が挟まっていれば畳まれていない
# が「書かれたとおり」でもないので、こちらも落とす側に数える）
kept = at >= 0 and RAW[at + len(MARK):at + len(MARK) + 2] == b"\\\n"
near = ascii(RAW[at:at + 16].decode("utf-8", "backslashreplace")) if at >= 0 else "印が無い"
# 出力は UTF-8 の bytes で書く（stdout の code page に依らせない。ゲートは UTF-8 strict で読む）
sys.stdout.buffer.write(("詰まり: 行継続が畳まれ%s [%d バイト届いた・印の周り %s]\n"
                         % ("ずに届いた" if kept else "てしまった", len(RAW), near)).encode("utf-8"))
PY
CR_STUB_FOLD="'$PY_BIN' '$WORK/fold-stub.py'"
expect_output 0 "畳まれずに届いた" "単一引用の中の改行は畳まず、本文が書かれたとおり読み役へ渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FOLD" "gh issue comment 1 --body 'まえ\\
うしろ $CR_BODY $CR_PAD'"

# 注釈(#)。shlex の既定は行末まで読み捨てるので、区切りにしている改行まで消えて
# 単純コマンドが融合し、先頭語が cd や echo になって gh が見えなくなる。
# 行継続を畳むようにしたぶん融合の射程が「物理行」から「論理行」へ広がるので、
# 塞ぐ側を張る(1 件目は今回の変更が入れた退行、2 件目は元から在った穴)
expect_output 0 "$CR_DENIED" "語中の # があっても行継続の先の本文旗を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue create -R o/r --title fix#123 \\
  --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "注釈行の次の行の gh を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "cd /tmp  # 作業場所
gh issue comment 1 --body '$CR_BODY $CR_PAD'"

# 注釈と行継続は 1 パスで落とす。2 パスだと順序をどちらに置いても、bash が実行する gh を
# 片方で見失う(どちらも gh スタブを PATH に置いた bash で「実行される」ことを実測):
#   注釈が先   → 1 件目を落とす(行が連結されるので #y は語中の # であって注釈ではない)
#   行継続が先 → 2 件目を落とす(注釈は行末で切れるので、その \ は注釈の一部)
# 2 件同時に緑になるのは 1 パスのときだけなので、この 2 本で順序への逆戻りを縛る
expect_output 0 "$CR_DENIED" "行継続で連結した後の # は語中(注釈にせず、後ろの gh を残す)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "echo x\\
#y; gh issue comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "注釈の中の \\ は行継続にしない(次の行の gh を残す)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "echo a # メモ \\
gh issue comment 1 --body '$CR_BODY $CR_PAD'"

# シェルの予約語。( gh … ) は元からゲートに掛かるのに { gh …; } は抜ける、という
# 「書き方だけで片方が抜ける」状態だった
expect_output 0 "$CR_DENIED" "{ } で括った gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "{ gh issue comment 1 --body '$CR_BODY $CR_PAD'; }"
expect_output 0 "$CR_DENIED" "if の then に置いた gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "if true; then gh issue comment 1 --body '$CR_BODY $CR_PAD'; fi"
expect_output 0 "$CR_DENIED" "while の do に置いた gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "while true; do gh issue comment 1 --body '$CR_BODY $CR_PAD'; break; done"

# ゲートから漏れた投稿を数えられるようにする。sh -c は受容済みの限界(gates/README.md)だが、
# 落ちた事実が 0 行なのは「投稿でなかった」と区別が付かず、押し出しの量を測れない
expect_output 0 "ALLOW_EMPTY" "sh -c の中の gh は今も素通し(受容済みの限界)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "sh -c 'gh issue comment 1 --body \"$CR_BODY $CR_PAD\"'"
expect_output 0 "--body" "ゲートから漏れた投稿は旗の綴りだけ misses.log に残る" \
    cr_log misses.log "$CR_STUB_FAIL" "sh -c 'gh issue comment 1 --body \"$CR_BODY $CR_PAD\"'"

# 補完(読み手が推測で埋めた箇所)。詰まり 0 件で通る自信のある誤読を書き手に返すためのフィールドで、
# 投稿は止めない。事故で最悪だった誤読(「いま CI が壊れている」)がこの型
CR_STUB_FILL='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "guess=障害は今起きていると読んだ"'
CR_STUB_BLOCK_FILL='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck=F3 が何か本文で解決できない" "guess=障害は今起きていると読んだ"'
# 決めた形(JSON の findings)でない答えは、地の文で「無い」と書いてあっても「指摘ゼロ」と読まない
# 2 行の地の文(短い 1 行の JSON でない答えは、認証の失敗か使用枠の上限の形として別に止める。下の CR_STUB_AUTHFAIL)
CR_STUB_PROSE='cat >/dev/null; printf "詰まりは無い。\n本文は将来の話をしている。\n"'
expect_output 0 "推測で埋めた箇所" "補完のみなら通り、埋めた中身が載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FILL" "$CR_POST"
expect_output 0 "補完: 障害は今起きている" "補完は deny の指摘にも載る(直す機会があるのは deny の側)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK_FILL" "$CR_POST"
expect_output 0 "決めた形" "JSON でない地の文の答えは、指摘ゼロと読まずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_PROSE" "$CR_POST"
expect_output 0 "止めてはいないが" "deny の指摘は見出しで分ける(直す詰まりと、直さなくてよい補完)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK_FILL" "$CR_POST"
# 知らない種類の指摘を読み飛ばさない(読み飛ばすと、形の崩れた答えが指摘ゼロに見える)
CR_STUB_ODD_KIND='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "blocker=F3 が何か本文で解決できない"'
expect_output 0 "決めた形" "知らない種類の指摘が在る答えは止める(読み飛ばして通さない)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_ODD_KIND" "$CR_POST"
# misses.log は当たった旗の綴りだけを残す。コマンドの抜粋を残すと、gh secret set --body の値のような秘密そのものが平文で溜まる。
# 値を見るのは、miss の分岐に実際に落ちる形（sh -c の中の gh secret set。直に打つ gh secret set は今は記録を書かない
# ので、そちらで数えると記録が無いまま緑になる。2026-11-28 に手で確かめた）。記録が無ければ cr_log が 3 で赤にする
expect_output 0 "ALLOW_EMPTY" "gh secret set は投稿でないので素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh secret set MY_TOKEN --body 'sk-secret-value-$CR_PAD'"
expect_output 1 "0" "misses.log に秘密の値を残さない" \
    cr_log_count sk-secret-value misses.log "$CR_STUB_FAIL" "sh -c 'gh secret set MY_TOKEN --body \"sk-secret-value-$CR_PAD\"'"

# ゲートの掛け方: 「本文を運ぶ旗」を、ヒアドキュメント盾置換+shlex トークン化+単純コマンド単位の帰属で見る
CR_NOTES="gh release create v9.9.9 --notes-file - <<'EOF'
$CR_BODY
$CR_PAD
EOF"
expect_output 0 "$CR_DENIED" "release create --notes-file もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_NOTES"
expect_output 0 "$CR_DENIED" "issue close --comment もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue close 9 --comment '$CR_BODY $CR_PAD'"
expect_output 0 "ALLOW_EMPTY" "gh api graphql の長い読み取りは巻き込まない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api graphql -f query='query { repository { pullRequest { comments(first: 50) { nodes { body } } } } } # $CR_PAD'"
expect_output 0 "$CR_DENIED" "--body の長文が読み役に届く" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "-b 短縮形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh pr comment 1 -b '$CR_BODY $CR_PAD'"
CR_FDASH="gh issue comment 1 -F - <<'EOF'
$CR_BODY
$CR_PAD
EOF"
expect_output 0 "$CR_DENIED" "-F - (--body-file 短縮形)のヒアドキュメントもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_FDASH"
expect_output 0 "$CR_DENIED" "release create -n 短縮形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh release create v1 -n '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "gh api -f body= もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api repos/o/r/issues/1/comments -f body='$CR_BODY $CR_PAD'"
# gh api は自分の旗を endpoint の前に置ける。読むだけの形を「サブコマンドを特定できない」で止めない（2026-10-15 に実測した誤り）。
# 前に旗を置いた投稿は、旗の値ごと読み飛ばしたうえでゲートに掛かる
expect_output 0 "ALLOW_EMPTY" "gh api の読み取りは、endpoint の前に値を取らない旗が在っても素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "for j in 1 2; do gh api --allow-escape-sequences repos/o/r/actions/jobs/\$j/logs > w\$j.log; done # $CR_PAD"
expect_output 0 "ALLOW_EMPTY" "gh api の読み取りは、endpoint の前に値を取る旗が在っても素通し" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api -X GET --jq .name --paginate repos/o/r/actions/jobs/1 # $CR_PAD"
expect_output 0 "$CR_DENIED" "endpoint の前に旗を置いた gh api の投稿もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api --silent -XPOST repos/o/r/issues/1/comments -f body='$CR_BODY $CR_PAD'"
expect_output 0 "取り出せない" "gh api の知らない旗は今までどおり検査できない側に倒す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api --no-such-flag repos/o/r/issues/1/comments -f body='$CR_BODY $CR_PAD'"
CR_JSON_POST="gh api repos/o/r/issues/1/comments --input - <<'EOF'
{\"body\": \"$CR_BODY $CR_PAD\"}
EOF"
expect_output 0 "$CR_DENIED" "--input - の JSON 本文もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_JSON_POST"
expect_output 0 "$CR_DENIED" "graphql の mutation は body: の文字列を本文として読ませる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api graphql -f query='mutation { addComment(input:{subjectId:\"x\", body:\"$CR_BODY $CR_PAD\"}) }'"
expect_output 0 "$CR_DENIED" "列挙に無いサブコマンドでも本文の旗があればゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh discussion comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "複合コマンド中の gh も判定する" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "cd /tmp && gh issue comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "小文字・数字入りの環境変数前置でも gh を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "x1=1 gh issue comment 1 --body '$CR_BODY $CR_PAD'"
CR_GIST="gh gist create - <<'EOF'
$CR_BODY
$CR_PAD
EOF"
expect_output 0 "$CR_DENIED" "gist create - のヒアドキュメントもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_GIST"
# gh agent-task create(Copilot のエージェントに仕事を渡す)の説明は GitHub へ出る本文。位置引数と -F のファイル・標準入力を読む(タスク 76475f)
expect_output 0 "$CR_DENIED" "gh agent-task create の位置引数の説明もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh agent-task create --base main '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "gh agent-task の別名(gh agent create)の説明もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh agent create '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "gh agent-task create -F - のヒアドキュメントもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh agent-task create -F - <<'EOF'
$CR_BODY
$CR_PAD
EOF"
expect_output 0 "ALLOW_EMPTY" "gh agent-task create の -b はブランチ(--base)なので本文と見なさない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh agent-task create -b '$CR_BODY $CR_PAD'"
# 帰属の負例: 旗が gh 以外のコマンドに付いていても巻き込まない
expect_output 0 "ALLOW_EMPTY" "別コマンドの -b を gh の旗と誤認しない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr list --limit 100 && git checkout -b feature/x && echo '$CR_PAD'"
expect_output 0 "ALLOW_EMPTY" "引用の中の gh はコマンドと見なさない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "grep -r 'gh issue comment --body' . # $CR_PAD"
# --comment が真偽旗と分かっていないと、次の -b を値として食い、本文が位置引数に落ちて取りこぼす
expect_output 0 "$CR_DENIED" "pr review の --comment は真偽旗なので後続の -b を本文として拾う" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh pr review 12 --comment -b '$CR_BODY $CR_PAD'"
expect_output 0 "ALLOW_EMPTY" "pr review の --comment 自体は本文扱いしない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr review 12 --comment # $CR_PAD"
# 検査できない本文は fail-closed で止める
# 表そのものを走査して、各項目が実際に効いていることを確かめる(表が増えれば検査も増える)
# 判定表は works-dispatch の dispatch.py の本文を運ぶ旗（DISPATCH_BODY_FLAGS）と突き合わせる
scope gates tests/coldread tests/destgate works-dispatch
expect_output 0 "TABLE_OK" "判定表の全項目が効いている" "$PY_BIN" "$ROOT/tests/coldread-table-case.py"
scope gates tests/coldread tests/destgate
# ローカルの文書の口（書いた後に記録し、ターンの終わりにまとめて読む）。読み手は差し替え（COLDREAD_READER_CMD）で、
# 呼ばれた回数と渡った依頼文をファイルに残させて数える——指摘を返すかだけを見ると、読まずに通す形も緑になる
expect_output 0 "DOCS_GATE_OK" "coldread のローカルの文書: 文書だけを記録し、ターンの終わりに 1 本 1 回だけ投稿と同じ依頼文で読み、親には指摘をファイルに書いて短い知らせだけを返す" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-gate-case.py" "$ROOT" "$WORK/docs-gate" </dev/null
# 前に書き手へ返した詰まりは、引いた字の行が変わっていない限り、文書のほかの所を書き換えて読み直しても返し直さない（タスク 253822）
expect_output 0 "DOCS_TOLD_OK" "coldread のローカルの文書: 前に返した、変わっていない文への詰まりで書き手を呼び起こさず、新しい文・書き換えた文・引いた字の無い詰まりは返す" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-told-case.py" "$ROOT" "$WORK/docs-told" </dev/null

scope gates tests/coldread tests/destgate works-dispatch
# works-dispatch の送るコマンドは、結果報告の持ち主に向けた問いだけを送る前に読み、AI の会話どうしのタスク・足し・結果報告は止めない。
# 送った要約のファイルは、ターンの終わりのローカルの文書の読みが読み直さない（送った後に直せない指摘を出さない。タスク 5bb988）。宛先のゲートは問わない
expect_output 0 "DISPATCH_SEND_OK" "coldread: works-dispatch のタスク・足し・結果報告は止めず、結果報告の持ち主への問いだけを読み、送った要約をターンの終わりに読み直さない" \
    "$PY_BIN" "$ROOT/tests/coldread-dispatch-send-case.py" "$ROOT" "$WORK/dispatch-send" </dev/null
scope gates tests/coldread tests/destgate tests/searchgate tests/waitgate

# 待ちの一覧は読み終えてから消す: 読む口は一覧を読みかけ(<一覧>.<pid>.reading)に替えて取り、読む前に覚えた中身をそこに書き足す。
# 口が切られて残った読みかけは、同じ役の次の終わりに取り戻し、覚えた中身を忘れて読み直す(まだ読んでいる新しい読みかけには触らない)。
# 書いた役が終わったまま 1 日より古い待ちの一覧は、親の会話の終わりに 1 度だけ、文脈と持ち主の画面(systemMessage)に知らせる
expect_output 0 "DOCS_CLAIM_OK" "coldread のローカルの文書: 待ちの一覧を読み終えてから消し、切られた読みを次の終わりに読み直し、読まれずに残った古い一覧を 1 度だけ知らせる" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-claim-case.py" "$ROOT" "$WORK/docs-claim" </dev/null

# 記録は大きさで回し、続けて止まった数は記録の末尾だけを読んで数える(上限の無いログを投稿のたびに全部読まない)
expect_output 0 "LOG_BOUND_OK" "coldread: 記録が上限を超えたら .1 に替えて書き始め、末尾の行の読みは途中の欠けた行を捨てる" \
    "$PY_BIN" "$ROOT/tests/coldread-log-bound-case.py" "$ROOT" "$WORK/log-bound" </dev/null
# Bash・MCP のツールで書いた文書も拾う(持ち主の方針「防ぐより、ひっかける幅を増やす」)。Write・Edit の記録だけでは、
# cat > x.md <<EOF・tee・sed -i・python で書く・mv/cp で置く文書が 1 本も読まれなかった。Bash の前(PreToolUse)に
# git の変更一覧の文書の mtime と大きさを控え、後(PostToolUse)で取り直して、増えた・変わった文書を記録に載せる。
# git の外ではコマンドの中の書き込み先を静的に拾う
expect_output 0 "DOCS_BASH_OK" "coldread のローカルの文書: Bash が書いた文書を git の変更一覧の差と書き込み先の静的な読みで拾い、MCP の書くツールの path も拾う" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-bash-case.py" "$ROOT" "$WORK/docs-bash" </dev/null
# リベース・merge・checkout などで git が作業ツリーに持ち込んだ文書は、書いた役の書いた文書として拾わない。
# 2026-10-16 に、割り振りの部署が origin/main の上にリベースしたとき、メインブランチから入った文書 6 本を読み、書いていない役に直せない
# 指摘を返した(走る前と後の HEAD の差を丸ごと拾っていた)。HEAD の移動の記録(reflog)の見出しが commit の分だけを拾う
expect_output 0 "DOCS_GIT_OK" "coldread のローカルの文書: リベース・merge・checkout で入った文書は拾わず、同じコマンドで書いて commit した文書は拾う" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-git-case.py" "$ROOT" "$WORK/docs-git" </dev/null
# サブエージェントが書いた文書は、その役の終わり（SubagentStop）に読んで、指摘の全文をその役に返す。記録は PostToolUse の
# 入力の agent_id で分け、親の Stop はサブエージェントの記録を読まない（前は親の Stop で読み、指摘が親に届いて親の文脈を食った）
expect_output 0 "DOCS_AGENT_OK" "coldread のローカルの文書: 書いた役ごとに記録し、サブエージェントの分はその役の終わりに読んで全文をその役に返し、親の Stop は読まない" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-agent-case.py" "$ROOT" "$WORK/docs-agent" </dev/null
# 同じ checkout に並べた役は、ほかの役が書いた文書を自分の物にしない。2026-10-17 に、サブエージェント 7 本を並べた調べものの部署で、
# 3 分かかる検査を走らせたサブエージェントに、その間にほかのサブエージェントが書いたノートの指摘が届いた(Bash の前と後の変更一覧の差を、
# 走った役の物にしていた)。書いた印と Bash の窓で見分け、読む前にも最後に書いた役を確かめる
expect_output 0 "DOCS_SIBLINGS_OK" "coldread のローカルの文書: 並べたサブエージェントの Bash が走る間にほかのサブエージェントが書いた文書は、その Bash の役に載せず、書いた役に載せる" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-siblings-case.py" "$ROOT" "$WORK/docs-siblings" </dev/null
# 前から在る文書は、書き換えた所を含むセクションと冒頭だけを読ませる(全体を読ませていた頃は、長い文書に数行足すと読み手が時間切れになり、
# 直していないセクションの前からの疑問が毎回返った)。新しい文書は全体。linguist-generated の印が付いた文書(生成物)は読まない
expect_output 0 "DOCS_FOCUS_OK" "coldread のローカルの文書: 前から在る文書は書き換えたセクションと冒頭だけを読ませ、新しい文書は全体を読ませ、生成物の印の付いた文書は読まない" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-focus-case.py" "$ROOT" "$WORK/docs-focus" </dev/null
# 読む前に読む中身を覚え、読めなかった物だけ外す。読み終えてから覚えていた頃は、裏の読み(1 回 2〜4 分)の間に同じ文書が
# commit で記録し直され、次のターンの終わりの読みが同じ中身をもう一度読んだ(2026-10-17 に説明書の部署で、同じ 11 本を 2 回)
expect_output 0 "DOCS_RACE_OK" "coldread のローカルの文書: 読みの最中に同じ中身が記録し直されても、次の終わりの読みは読み直さず、読めなかった中身は次の終わりにまた読む" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-race-case.py" "$ROOT" "$WORK/docs-race" </dev/null
# メインブランチに入れる前のゲート(--land の check から呼ぶ branch-check): ブランチが足した・変えた文書だけを読み、詰まりが在れば 1 で止める。
# 前はローカルの文書の読みがターンの終わりに裏で走るだけで、部署が同じターンで --land まで済ませると、指摘はメインブランチに入った後に届いた
expect_output 0 "DOCS_BRANCH_OK" "coldread のブランチのゲート: メインブランチとの分かれ目からブランチが書いた文書だけを読み、同じブランチの打ち直しは前の回から変えた所だけを読んで前の詰まりは問い直し、詰まりで止め、推測だけなら通し、同じ依頼文は読み直さず、読めなければ止め、語の置き換えだけの行は数えない" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-branch-case.py" "$ROOT" "$WORK/docs-branch" </dev/null
# --land の束(works-dispatch/docs/specs/2026-10-26-land-batch-design.md の 5.3): ブランチに居ない HEAD がブランチの頭のちょうど 1 commit 先で、
# その commit が版上げの変えるファイルだけを変えたときに限り頭の字を読む。束で重ねた先頭(乗った部署の commit を写した物)を版上げと取り違えると、
# 乗った部署だけが変えた文書をメインブランチと同じ字で読み、書き換えが無いと見て読まずに通していた。--land が渡す環境変数は推し量りより先に使う
expect_output 0 "DOCS_BRANCH_LAND_OK" "coldread のブランチのゲート: 束で重ねた一時の場所では乗った部署の文書を作業ツリーから読み、--land の環境変数(読む commit・控えの鍵・帰属のブランチ)を推し量りより先に使い、読む commit が HEAD の祖先でなければ 2 で止める" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-branch-land-case.py" "$ROOT" "$WORK/docs-branch-land" </dev/null
# 一時の置き場に書いた git の外のファイル(書いた役が自分のために置いた写し・窓口が渡したタスクの文書)は読まない。
# 2026-10-16 に、scratchpad(/private/tmp/claude-<uid>/…)と /private/tmp の写しを読み、毎回「直さずに残す」で終わる指摘を出した。
# 一時フォルダの下でも git の中は読み、一時フォルダの外は今どおり読む。綴りと実体の違うルート(macOS の /var → /private/var)も効かせる
expect_output 0 "DOCS_TMP_OK" "coldread のローカルの文書: 一時の置き場とキャッシュの置き場の下の git の外のファイルは読まず、git の中と置き場の外は読む" \
    "$PY_BIN" "$ROOT/tests/coldread-docs-tmp-case.py" "$ROOT" "$WORK/docs-tmp" </dev/null
# 旗表・帰属の各分岐を個別に殺すテスト(消すとどれか 1 件だけが赤くなる形にする)
expect_output 0 "$CR_DENIED" "--旗=値 の密着形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body='$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "-b 値 の密着形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 -b'$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "release create --notes 長形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh release create v1 --notes '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "issue close -c 短縮形もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue close 9 -c '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "command 前置越しの gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "command gh issue comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "絶対パス起動の gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "/usr/local/bin/gh issue comment 1 --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "-R 前置があってもサブコマンドを見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh -R o/r pr review 12 --comment -b '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "-H 前置があっても graphql の mutation を見逃さない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api -H 'X-Foo: bar' graphql -f query='mutation { addComment(input:{body:\"$CR_BODY $CR_PAD\"}) }'"
# リダイレクトは区切りではない(演算子と行き先だけを除く)。挟まれた本文を見失えば無検査で通る
expect_output 0 "$CR_DENIED" "本文旗の直後のリダイレクトで本文を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 5 --body >&2 '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "2>&1 を挟んでも本文を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh pr comment 123 --body 2>&1 '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "出力リダイレクト付きでも本文を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 5 --body '$CR_BODY $CR_PAD' >/dev/null"
# ヒアドキュメントのデリミタ記法(gh --help や人が実際に書く形)
expect_output 0 "$CR_DENIED" '二重引用符デリミタのヒアドキュメントもゲートに掛かる' \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body-file - <<\"EOF\"
$CR_BODY
$CR_PAD
EOF"
expect_output 0 "$CR_DENIED" "ハイフン入りデリミタのヒアドキュメントもゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body-file - <<'JSON-EOF'
$CR_BODY
$CR_PAD
JSON-EOF"
# 本文でない値を読み役へ送らない・投稿でない gh を止めない
# 読み役に渡るのが JSON の殻だと、初見の読み手は本文でなくエスケープ済みの構造を読まされる
CR_STUB_SHELL='if grep -q body; then "$CR_PY" "$CR_REPLY_PY" "stuck=JSON の殻が読み役に渡った"; else "$CR_PY" "$CR_REPLY_PY"; fi'
expect_output 0 "検査を通過" "--input - の JSON は殻でなく .body が読み役に届く" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SHELL" "$CR_JSON_POST"
# 解析を打ち切る上限。超える入力を素通しにすると、長さで検査を外せる。
# あわせて「解析中の想定外の例外は deny に倒す」も検査する(上限超過は ValueError 以外で投がる)
expect_output 0 "COLDREAD_MAX_LEN" "上限を超える長さのコマンドは deny し、上げ方を案内する" \
    env COLDREAD_MAX_LEN=300 "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body '$CR_BODY $CR_PAD'"
# 引用が閉じない形は解析器が None を返す経路(例外ではない)
expect_output 0 "解析できない" "引用が閉じないコマンドは deny(fail-closed)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body '$CR_BODY $CR_PAD"
# 解析器が例外を投げる経路。実物の入力で非 ValueError を発生させる手段は Python の版に依存する
# ため、解析器を代役に差し替えて倒れ先だけを固定する
expect_output 0 "解析できない" "解析が例外で落ちても deny(fail-closed)" \
    "$PY_BIN" "$ROOT/tests/coldread-raise-case.py"
# 読み役の中で発火すると、読み役が読み役を起動する入れ子になる(外側はタイムアウトで無検査通過)
expect_output 0 "ALLOW_EMPTY" "読み役の中では発火しない(入れ子を作らない)" \
    env COLDREAD_IN_READER=1 "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body '$CR_BODY $CR_PAD'"
# 引用の中の ` や $( は展開されないので、本文の一部として読ませる(止めると普通の文章が通らない)
expect_output 0 "$CR_DENIED" "コードフェンスで始まる本文も読み役に届く" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body '\`\`\`
$CR_BODY $CR_PAD
\`\`\`'"
expect_output 0 "$CR_DENIED" "単一引用の中の \$( は展開されないので本文として読ませる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body '\$(cat x) と書く。$CR_BODY $CR_PAD'"
# ヒアドキュメントは付いた単純コマンドに帰属させる(同じ行の別コマンドの中身を巻き込まない)
expect_output 0 "ALLOW_EMPTY" "別コマンドのヒアドキュメントを gh の本文に混ぜない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cat > /tmp/cfg.json <<'SEC'
{\"api_key\": \"$CR_BODY $CR_PAD\"}
SEC
gh pr comment 123 -F - <<'BODY'
短い本文
BODY"
# 解析器が読めなかったものは「投稿でない」ではなく「検査できない」に倒す(素通りにしない)
expect_output 0 "$CR_DENIED" "融合形の global 旗(--repo=)でもサブコマンドを見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh --repo=o/r issue comment 1 -b '$CR_BODY $CR_PAD'"
expect_output 0 "取り出せない" "未クォートのコマンド置換は検査できないので deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body \$(cat /tmp/x) # $CR_PAD"
expect_output 0 "取り出せない" "バッククォートのコマンド置換も検査できないので deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body \`cat /tmp/x\` # $CR_PAD"
expect_output 0 "取り出せない" "知らない旗でサブコマンドを特定できないときは deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh --unknown-flag=x issue comment 1 -b '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "project edit の --readme もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh project edit 1 --readme '$CR_BODY $CR_PAD'"
# mutation は body 以外のフィールドにもブロック文字列を書ける。中身を丸ごと本文として抜くと ID・
# トークン・設定値まで読み役(外部プロセス)へ渡るので、body: のフィールドの値だけを抜く
CR_STUB_NO_SECRET='if grep -q DB_PASSWORD; then "$CR_PY" "$CR_REPLY_PY" "stuck=body 以外のフィールドの値が読み役に渡った"; else "$CR_PY" "$CR_REPLY_PY"; fi'
expect_output 0 "検査を通過" "graphql の mutation は body: のフィールドだけを読ませ、ほかのフィールドの値は読み役へ送らない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NO_SECRET" "gh api graphql -f query='mutation { addComment(input:{subjectId: \"\"\"DB_PASSWORD=$CR_PAD\"\"\", body: \"\"\"$CR_BODY\"\"\"}) }'"
# body のフィールドを持たない mutation(resolveReviewThread など)は投稿ではない。止めていた 57 件の往復の元
expect_output 0 "ALLOW_EMPTY" "body のフィールドを持たない graphql の mutation は止めない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api graphql -f query='mutation { resolveReviewThread(input:{threadId:\"PRRT_x\"}) { thread { isResolved } } }' # $CR_PAD"
CR_STUB_SEES_V=$(cr_stub_sees MARK_V)
expect_output 0 "MARK_V が届いた" "graphql の mutation の body: \$変数 は、-f で渡した値を読ませる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_V" "gh api graphql -f query='mutation(\$b: String!) { addComment(input:{subjectId:\"x\", body: \$b}) { clientMutationId } }' -f b='MARK_V $CR_BODY $CR_PAD'"
expect_output 0 "取り出せない" "graphql の mutation の body: \$変数 の値が無ければ止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api graphql -f query='mutation(\$b: String!) { addComment(input:{subjectId:\"x\", body: \$b}) { clientMutationId } }' # $CR_PAD"
# 短縮形は綴りが同じでも意味が違う。投稿でないサブコマンドの -b/-c/-n を本文と誤認すると、
# ローカル操作の引数が読み役(外部プロセス)へ渡り、的外れな deny で作業も止まる
expect_output 0 "ALLOW_EMPTY" "pr checkout の -b(ブランチ名)は本文扱いしない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr checkout 123 -b $CR_BODY$CR_PAD"
expect_output 0 "ALLOW_EMPTY" "issue develop の -n(ブランチ名)は本文扱いしない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue develop 5 -n $CR_BODY$CR_PAD"
expect_output 0 "ALLOW_EMPTY" "issue view の -c(--comments)は本文扱いしない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue view 12 -c # $CR_PAD $CR_BODY"
# gh api --input の中身は本文とは限らない(secrets の暗号値等)。.body を持つときだけ読ませる
expect_output 0 "取り出せない" "api --input の .body でない長い JSON は読み役に送らず deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api -X PUT /repos/o/r/actions/secrets/K --input - <<'EOF'
{\"encrypted_value\": \"$CR_PAD$CR_PAD\", \"key_id\": \"1\"}
EOF"
# secret/variable set は長い旗まで --body なので、綴りだけでは投稿と見分けられない
expect_output 0 "ALLOW_EMPTY" "secret set の値(--body)は読み役に送らない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh secret set DEPLOY_KEY --body '$CR_BODY $CR_PAD'"
expect_output 0 "ALLOW_EMPTY" "variable set の値(--body)は読み役に送らない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh variable set CONF --body '$CR_BODY $CR_PAD'"
expect_output 0 "ALLOW_EMPTY" "workflow run の -F は本文ではないので止めない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh workflow run deploy.yml -F name=scully -F greeting=hello # $CR_PAD"
# ファイルの名前の無い gh gist create は標準入力を読む(- と同じ)ので、説明文の検査は短い中身のヒアドキュメントを付けて回す
expect_output 0 "ALLOW_EMPTY" "gist create の説明文(-d)だけでは本文と見なさない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh gist create -d '$CR_BODY $CR_PAD' - <<'EOF'
短い中身
EOF"
expect_output 0 "別プロセスからの stdin 渡し" "gist create にファイルの名前が無ければ、標準入力を本文と見る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cat notes.md | gh gist create -d desc"
# 部分文字列で拾うと、gh コマンドの無い長文が「解析できない」で止まる(引用未終端で判別できる)
expect_output 0 "ALLOW_EMPTY" "gh を含む語(highlight 等)だけでは解析に入らない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "echo it's a highlight of the day # $CR_PAD"
# 検査できない本文は、読める本文が同居していても握り潰さない
expect_output 0 "取り出せない" "読める本文と同居しても、読めない本文ファイルは止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body '$CR_BODY $CR_PAD' && gh pr comment 2 --body-file $CR_NOFILE/x.md"
expect_output 0 "取り出せない" "--input の JSON ファイルが無ければ止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh api repos/o/r/issues/1/comments --input $CR_NOFILE/payload.json # $CR_PAD"
# --input - でヒアドキュメントを取り損ねると候補ゼロ・止めた理由ゼロになり、「投稿でない」と
# 読まれて無検査で通る。兄弟の --body-file - と同じ向きに倒すことの検査
expect_output 0 "取り出せない" "--input - にヒアドキュメントが無ければ検査できないので deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cat $CR_NOFILE/payload.json | gh api repos/o/r/issues/1/comments --input - # $CR_PAD"
# 行末が CRLF のヒアドキュメント。\n 固定で照合すると開始行・終端行ともマッチせず、正しく書いた
# 投稿が「stdin 渡し」という嘘の理由で止まる(--body-file)か、無検査で通る(--input)
CR_CRLF_FILE=$(printf 'gh issue comment 1 --body-file - <<'\''EOF'\''\r\n%s\r\n%s\r\nEOF\r\n' "$CR_BODY" "$CR_PAD")
expect_output 0 "$CR_DENIED" "行末が CRLF のヒアドキュメントでも本文を取り出す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_CRLF_FILE"
CR_CRLF_INPUT=$(printf 'gh api repos/o/r/issues/1/comments --input - <<'\''EOF'\''\r\n{"body": "%s%s"}\r\nEOF\r\n' "$CR_BODY" "$CR_PAD")
expect_output 0 "$CR_DENIED" "CRLF のヒアドキュメントを --input - で渡しても本文を検査する" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_CRLF_INPUT"
expect_output 0 "取り出せない" "-F(--body-file 短縮形)の本文ファイルが無ければ止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr create -t T -F $CR_NOFILE/body.md # $CR_PAD"
expect_output 0 "取り出せない" "パイプの stdin は検査できないので deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cat $CR_NOFILE/b.md | gh issue comment 1 --body-file - # $CR_PAD"
expect_output 0 "取り出せない" "変数渡しの本文は検査できないので deny" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body \"\$BODY\" # $CR_PAD"
expect_output 0 "解析できない" "引用が閉じない gh コマンドは deny(fail-closed)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body 'これは閉じない引用 $CR_PAD"

# 倒れ先の検査: 読み役出力が UTF-8 で読めないときは deny に倒す(復号を errors="replace" に
# 緩めると詰まりマーカーが化けて無音 allow になる——それを赤くする回帰テスト)
CR_STUB_SJIS='cat >/dev/null; printf "\213\154\202\334\202\350\072\040\223\307\202\337\202\310\202\242\012"'
expect_output 0 "coldreader(文脈ゼロの読み手)の起動に失敗" "読み役出力が UTF-8 でないときは deny に倒す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SJIS" "$CR_POST"
# stdio の UTF-8 固定を OS 非依存で検査する(reconfigure が消えると cp1252 強制下で
# UnicodeEncodeError → exit 1 = フック素通りになり、この 1 件が赤くなる)
expect_output 0 "$CR_DENIED" "stdio を cp1252 に強制しても deny 文言が出る" \
    env PYTHONIOENCODING=cp1252 "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_POST"

# 連続 deny: 専用 config で履歴を隔離し「ちょうど 3 回目」で知らせる境界を検査する。往復の上限は置かない(持ち主 2026-10-17)
# (共有 config だと先行テストの deny が積まれ、見る回数が先行テストの増減で揺れる)
CR_STREAK_CFG="$WORK/coldread-cfg-streak"; mkdir -p "$CR_STREAK_CFG"
env COLDREAD_TEST_SESSION=streak1 "$CR_CASE" "$CR_STREAK_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=streak1 "$CR_CASE" "$CR_STREAK_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
expect_output 0 "3 回続けて止まった" "同じ投稿が 3 回止まると、続けて止まったことと、この先の止まり方を知らせる(ちょうど 3 で発火)" \
    env COLDREAD_TEST_SESSION=streak1 "$CR_CASE" "$CR_STREAK_CFG" "$CR_STUB_CARRY" "$CR_POST"
# 続けて止まったことは別の記録(stuck.log)に残す。本文は写さない(宛先の種類と止めた理由の並びだけ)
expect_output 0 "STUCK_OK" "3 回続けて止まった投稿は stuck.log に宛先の種類と止めた理由の並びを残し、本文は写さない" \
    "$PY_BIN" -c 'import sys
t = open(sys.argv[1], encoding="utf-8").read()
ok = "kind=issue" in t and "why=finding,finding,finding" in t and "x" * 100 not in t
print("STUCK_OK" if ok else "BAD %r" % t[:300])' "$CR_STREAK_CFG/coldread-gate/stuck.log"
# 3 回の後も読み役を起動する(上限で読まずに止めない。CR_STUB_FAIL が起動したので「起動に失敗」になる)
expect_output 0 "coldreader(文脈ゼロの読み手)の起動に失敗" "3 回止まった後の書き直しも、読み役が読む(往復の上限は無い)" \
    env COLDREAD_TEST_SESSION=streak1 "$CR_CASE" "$CR_STREAK_CFG" "$CR_STUB_FAIL" "$CR_POST"
# 同じ書き手・同じ宛先でも、本文が似ていなければ別の投稿として数える
expect_output 0 "NO_STREAK_OTHER_BODY" "宛先が同じでも、本文の似ていない別の投稿は続けて止まった数に入れない" \
    sh -c '"$@" | grep -q "回続けて止まった" && echo BAD || echo NO_STREAK_OTHER_BODY' sh \
    env COLDREAD_TEST_SESSION=streak1 "$CR_CASE" "$CR_STREAK_CFG" "$CR_STUB_CARRY" "gh issue comment 1 --body '$(printf 'まったく別の話題の文章です。%.0s' $(seq 1 30)) $CR_PAD'"
# 連続 deny は書き手(session)ごと。log は profile 共有なので、並行セッションの deny を数えると
# 1 回目の書き手に「3 回連続」の案内が出て、他所の skip が自分の案内を消す(2026-09-07 に PR 1429 で実測:
# 7 回目の deny で案内が消えたのは、2 分前に別セッションが skip したため)
CR_SID_CFG="$WORK/coldread-cfg-sid"; mkdir -p "$CR_SID_CFG"
COLDREAD_TEST_SESSION=aaaa1111 "$CR_CASE" "$CR_SID_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
COLDREAD_TEST_SESSION=aaaa1111 "$CR_CASE" "$CR_SID_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
expect_output 0 "SID_ISOLATED" "他セッションの deny 2 回の後でも、自分の 1 回目に連続の案内は出ない" \
    cr_reason bbbb2222 no-streak \
    "$CR_CASE" "$CR_SID_CFG" "$CR_STUB_BLOCK" "$CR_POST"
COLDREAD_TEST_SESSION=bbbb2222 "$CR_CASE" "$CR_SID_CFG" "$CR_STUB_CLEAN" "$CR_POST" >/dev/null 2>&1
expect_output 0 "3 回続けて止まった" "他セッションの通過を挟んでも、自分の 3 回目で知らせる" \
    env COLDREAD_TEST_SESSION=aaaa1111 "$CR_CASE" "$CR_SID_CFG" "$CR_STUB_CARRY" "$CR_POST"
expect_output 0 "to=issue:cwd:1" "log の各行に session・版・投稿先が残る(どの版のどのセッションがどこへ出したかを grep で引く)" \
    grep -E $'deny\tfinding\t[0-9]+\tcold\tsid=aaaa1111\tv=[^\t]+\tto=issue:cwd:1' "$CR_SID_CFG/coldread-gate/denies.log"
# 本文を読めずに止めた回(本文を取り出せない形など)は、書き直しの回に数えない。読めた回の連続も切らない。前は本文ファイルを
# 同じコマンドの中で書き換えて止まった回が「4 回続けて止まった」に数えられた(2026-10-17 の works-factory)
CR_UNREAD_CFG="$WORK/coldread-cfg-unread"; mkdir -p "$CR_UNREAD_CFG"
CR_UNREAD_POST="gh issue comment 1 --body \"\$BODY\" # $CR_PAD"
env COLDREAD_TEST_SESSION=unread1 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=unread1 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_CARRY" "$CR_POST" >/dev/null 2>&1
expect_output 0 "SID_ISOLATED" "読めた回が 2 回続いた後の、本文を読めずに止めた回は、続けて止まった数に入れない" \
    cr_reason unread1 no-streak "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_FAIL" "$CR_UNREAD_POST"
# 読み手が動かない回(本文の指紋が有る)も、読めた回の連続に足さず、切りもしない。前は足されて「4 回」と出た
env COLDREAD_TEST_SESSION=unread1 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_FAIL" "$CR_POST" >/dev/null 2>&1
expect_output 0 "【同じ投稿が 3 回続けて止まった" "本文を読めずに止めた回・読み手が動かない回を挟んでも、読めた回の連続は切れず、足されもしない" \
    env COLDREAD_TEST_SESSION=unread1 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_CARRY" "$CR_POST"
env COLDREAD_TEST_SESSION=unread2 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_FAIL" "$CR_UNREAD_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=unread2 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_FAIL" "$CR_UNREAD_POST" >/dev/null 2>&1
expect_output 0 "3 回続けて、本文を読めずに止まった" "本文を読めずに止めた回だけが 3 回続けば、そのことを知らせる" \
    env COLDREAD_TEST_SESSION=unread2 "$CR_CASE" "$CR_UNREAD_CFG" "$CR_STUB_FAIL" "$CR_UNREAD_POST"
# 別の版の回は数えず、前の回の記録も引き継がない。前は 0.22.3 で止まった回が 0.23.0 の回に足され、新しい版の 2 回目で
# 「3 回続けて」と出た(2026-10-17 の works-factory)。前の版で止まった記録の版を書き換えて模す
CR_VER_CFG="$WORK/coldread-cfg-ver"; mkdir -p "$CR_VER_CFG"
env COLDREAD_TEST_SESSION=ver1 "$CR_CASE" "$CR_VER_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=ver1 "$CR_CASE" "$CR_VER_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
"$PY_BIN" -c 'import glob,json,re,sys
d = sys.argv[1]
p = d + "/denies.log"; t = open(p, encoding="utf-8").read(); open(p, "w", encoding="utf-8").write(re.sub(r"\tv=[^\t]+", "\tv=0.0.0", t))
for f in glob.glob(d + "/rounds/*.json"):
    r = json.load(open(f, encoding="utf-8")); r["v"] = "0.0.0"; json.dump(r, open(f, "w", encoding="utf-8"))' "$CR_VER_CFG/coldread-gate"
expect_output 0 "SID_ISOLATED" "前の版で止まった回は、今の版の続けて止まった数に入れない" \
    cr_reason ver1 no-streak "$CR_CASE" "$CR_VER_CFG" "$CR_STUB_BLOCK" "$CR_POST"
"$PY_BIN" -c 'import glob,json,sys
for f in glob.glob(sys.argv[1] + "/rounds/*.json"):
    r = json.load(open(f, encoding="utf-8")); r["v"] = "0.0.0"; json.dump(r, open(f, "w", encoding="utf-8"))' "$CR_VER_CFG/coldread-gate"
expect_output 0 "F3 が届いていない" "前の版の回の記録は引き継がず、1 回目として全体を読む" \
    env COLDREAD_TEST_SESSION=ver1 "$CR_CASE" "$CR_VER_CFG" "$(cr_stub_sees F3)" "$CR_POST"
# この検査が見るのは通じやすさだけ。中身の審査の問い(判断の材料・根拠・実例)は止める詰まりでなく疑問に回すよう、
# どの依頼文にも書く。前は 3 回目の読み手が「許していない範囲は前の点検と同じか」で止め、根拠を足すたびに足した文が
# また問われて、本文が 473 → 1,351 字に膨らんだ(2026-10-17 の works-factory の PR #677)
expect_output 0 "CLARITY_ONLY_OK" "依頼文は詰まりを語・指す先・筋・求めることの 4 つに絞り、中身の審査の問いを疑問に回す" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''prompts = [g.COLD_PROMPT, g.reader_prompt("画面", "PR"), g.reader_prompt("画面")]
# 詰まりの訳（cause の enum）と疑問の名は 1 か所の定義（CAUSES・KINDS）から引く。「判断の材料」は中身の審査の問いを疑問に回す決まりの
# 句で、定義が無いので字のまま見る（決まりが依頼文から落ちると、上の 473 → 1,351 字の膨らみが戻る）
words = (*g.CAUSES, g.KINDS["question"], "判断の材料")
ok = all(all(w in p for w in words) for p in prompts) and "判断の材料" in g.FOLLOWUP_NOTE
print("CLARITY_ONLY_OK" if ok else "BAD %r" % [w for w in words if not all(w in p for p in prompts)])' "$ROOT/gates/hooks/coldread-gate.py"

