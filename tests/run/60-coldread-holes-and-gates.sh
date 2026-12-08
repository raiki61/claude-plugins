# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# scope は前の部品の宣言（gates tests/coldread tests/destgate tests/searchgate tests/waitgate）を継ぐ
# ---- coldread: 取りこぼしの穴(2026-10-16 に記録と会話の記録を突き合わせて見つけた) ----------------
# 方針は「出来る限りフックで止める。本文が読めない形は止める(fail-closed)。読める形は止めずに読む」。
# 読み役の代役は、届いた依頼文+本文に印(ASCII)が在るかで返す文言を変える——deny になった事実でなく、
# 本文が実際に読み役へ届いたことまで見るため
CR_STUB_SEES_FILE=$(cr_stub_sees MARK_FILE)
CR_FDIR="$WORK/cr-files"; mkdir -p "$CR_FDIR"
printf 'MARK_FILE %s %s\n' "$CR_BODY" "$CR_PAD" > "$CR_FDIR/body.md"
printf '{"body": "MARK_FILE %s %s"}\n' "$CR_BODY" "$CR_PAD" > "$CR_FDIR/payload.json"
# 1. 400 字未満のコマンドを解析の前に通していた。本文ファイル・変数を運ぶ短いコマンドが読まれずに出ていた
expect_output 0 "MARK_FILE が届いた" "400 字未満のコマンドでも、--body-file の実ファイルを読んで読み役に渡す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh issue comment 1 --body-file $CR_FDIR/body.md"
expect_output 0 "取り出せない" "400 字未満のコマンドでも、変数で渡す本文は止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body \"\$MSG\""
# 短いコマンドも解析するので、投稿しない短い gh(--version・--help)を「サブコマンドを特定できない」で止めない
expect_output 0 "ALLOW_EMPTY" "gh --version は止めない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh --version"
expect_output 0 "ALLOW_EMPTY" "--help の付いた gh は本文旗が在っても投稿しないので止めない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh pr --help && gh issue comment 1 --help --body-file /no/such.md"
# 2. review の JSON で .body が在ると comments[].body を見ていなかった
CR_STUB_SEES_C=$(cr_stub_sees MARK_C)
expect_output 0 "MARK_C が届いた" "review の JSON は .body が空でも comments[].body を読ませる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_C" "gh api repos/o/r/pulls/9/reviews --input - <<'EOF'
{\"body\": \"\", \"event\": \"COMMENT\", \"comments\": [{\"path\": \"a.py\", \"line\": 1, \"body\": \"MARK_C $CR_BODY $CR_PAD\"}]}
EOF"
expect_output 0 "MARK_C が届いた" "review の JSON は長い .body と並ぶ comments[].body も読ませる(最長の 1 本で落とさない)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_C" "gh api repos/o/r/pulls/9/reviews --input - <<'EOF'
{\"body\": \"$CR_BODY $CR_PAD $CR_PAD\", \"event\": \"COMMENT\", \"comments\": [{\"path\": \"a.py\", \"line\": 1, \"body\": \"MARK_C は短い\"}]}
EOF"
# 3. 本文がファイルに在る形は止めて書き直させていた(往復 124 回)。フックが自分で読む
expect_output 0 "MARK_FILE が届いた" "gh api -F body=@<絶対パス> はファイルを読んで読み役に渡す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh api repos/o/r/issues/1/comments -F body=@$CR_FDIR/body.md"
expect_output 0 "MARK_FILE が届いた" "gh api --input <絶対パス> は JSON を読んで .body を読み役に渡す" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh api repos/o/r/issues/1/comments --input $CR_FDIR/payload.json"
expect_output 0 "MARK_FILE が届いた" "gh pr create -F <絶対パス>(--body-file の短縮形)も読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh pr create -t T -F $CR_FDIR/body.md"
expect_output 0 "MARK_FILE が届いた" "相対パスはフックの入力の cwd で解いて読む" \
    env COLDREAD_TEST_CWD="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh issue comment 1 --body-file body.md"
expect_output 0 "取り出せない" "cwd の無い相対パスは決まらないので止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file body.md"
expect_output 0 "MARK_FILE が届いた" "cd <絶対パス> && の後の相対パスは、cd の先で解いて読む" \
    env COLDREAD_TEST_CWD=/ "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "cd $CR_FDIR && gh issue comment 1 --body-file body.md"
expect_output 0 "取り出せない" "cd の後 ; で続く相対パスは、cd の成否で指す先が変わるので止める" \
    env COLDREAD_TEST_CWD=/ "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cd $CR_FDIR; gh issue comment 1 --body-file body.md"
expect_output 0 "MARK_FILE が届いた" "同じコマンドの中で絶対パスを代入した変数のパスは、静的に解いて読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "S=$CR_FDIR/body.md; gh issue comment 1 --body-file \"\$S\""
expect_output 0 "MARK_FILE が届いた" "代入と gh の間に \$( … ) が在っても、変数のパスを解いて読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "S=$CR_FDIR; N=\$(wc -c < \"\$S/body.md\"); gh issue comment 1 --body-file \"\$S/body.md\""
expect_output 0 "取り出せない" "サブシェルの中の代入は gh に届かないので止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "( S=$CR_FDIR ); gh issue comment 1 --body-file \"\$S/body.md\""
expect_output 0 "取り出せない" "パイプの中の代入は gh に届かないので止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "S=$CR_FDIR | true; gh issue comment 1 --body-file \"\$S/body.md\""
expect_output 0 "MARK_FILE が届いた" "ホームの下を ~/ で書いたパスは HOME で解いて読む" \
    env HOME="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh issue comment 1 --body-file ~/body.md"
expect_output 0 "取り出せない" "解けない変数のパスは止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file \"\$NOPE\""
# Claude Code が Bash のツールとフックに同じ値で渡す変数(CLAUDE_JOB_DIR など)は、フックの環境の値で解く(タスク 8cac6e)。
# コマンドの中で入れ直す名前・絶対パスでない値は解かない
expect_output 0 "MARK_FILE が届いた" "\$CLAUDE_JOB_DIR で始まるパスは、フックの環境の値で解いて読む" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh issue comment 1 --body-file \"\$CLAUDE_JOB_DIR/body.md\""
expect_output 0 "MARK_FILE が届いた" "F=\$CLAUDE_JOB_DIR/… と代入した変数のパスも、フックの環境の値で解いて読む" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "F=\$CLAUDE_JOB_DIR/body.md; gh issue comment 1 --body-file \"\$F\""
expect_output 0 "取り出せない" "コマンドの中で read で入れ直す CLAUDE_JOB_DIR は解かずに止める" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "read CLAUDE_JOB_DIR < /dev/null; gh issue comment 1 --body-file \"\$CLAUDE_JOB_DIR/body.md\""
expect_output 0 "取り出せない" "絶対パスでない CLAUDE_JOB_DIR は解かずに止める" \
    env CLAUDE_JOB_DIR=rel "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file \"\$CLAUDE_JOB_DIR/body.md\""
expect_output 0 "取り出せない" "フックと同じ値と言えない環境変数(TMPDIR)のパスは止める" \
    env TMPDIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file \"\$TMPDIR/body.md\""
expect_output 0 "取り出せない" "名前の側に変数を持つ export(CLAUDE_JOB_\$X=…)が在れば CLAUDE_JOB_DIR を解かずに止める" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "X=DIR; export CLAUDE_JOB_\$X=/evil; gh issue comment 1 --body-file \"\$CLAUDE_JOB_DIR/body.md\""
expect_output 0 "取り出せない" "command eval が在れば CLAUDE_JOB_DIR を解かずに止める" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "command eval \"\$(cat /dev/null)\"; gh issue comment 1 --body-file \"\$CLAUDE_JOB_DIR/body.md\""
expect_output 0 "取り出せない" "\\\$CLAUDE_JOB_DIR(シェルが字のまま渡す)は解かずに止める" \
    env CLAUDE_JOB_DIR="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file \\\$CLAUDE_JOB_DIR/body.md"
expect_output 0 "取り出せない" "引用で割った名前で HOME を入れ直す(read HO\\ME)なら ~/ を解かずに止める" \
    env HOME="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "read HO\\ME < /dev/null; gh issue comment 1 --body-file ~/body.md"
printf 'MARK_OLD %s %s\n' "$CR_BODY" "$CR_PAD" > "$CR_FDIR/w.md"
CR_STUB_SEES_HD=$(cr_stub_sees MARK_HD)
expect_output 0 "MARK_HD が届いた" "同じコマンドで cat > f <<EOF と書いてから渡す本文は、ディスクの古い中身でなくヒアドキュメントを読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_HD" "cat > $CR_FDIR/w.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/w.md"
expect_output 0 "取り出せない" "同じコマンドの中で別のコマンドが本文ファイルを書き換えうるなら止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "cp $CR_FDIR/w.md $CR_FDIR/body.md && gh issue comment 1 --body-file $CR_FDIR/body.md"
# 名前を引数でなくヒアドキュメントの中に持つ書き手(python3 - <<'EOF' … open(p,'w'))も止める。読むと書き換える前の中身を検査する(タスク 6d61ca)
expect_output 0 "取り出せない" "ヒアドキュメントの中で本文ファイルの名前を持つ python も書き手に数えて止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "python3 - <<'EOF'
p='$CR_FDIR/body.md'; open(p, 'w').write('new')
EOF
gh issue comment 1 --body-file $CR_FDIR/body.md"
# まだ無いファイルを作るヒアドキュメントは、gh が読めば必ずその中身なので、`mkdir -p d &&` の後でも読む(タスク 8cac6e)。
# 前から在るファイルは、cat が走らない回に古い中身を gh が読むので止める
expect_output 0 "MARK_HD が届いた" "mkdir -p d && cat > d/新しいファイル <<EOF の後に改行で続く gh は、ヒアドキュメントを読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_HD" "mkdir -p $CR_FDIR/fresh && cat > $CR_FDIR/fresh/h.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/fresh/h.md"
expect_output 0 "取り出せない" "mkdir -p d && cat > d/前から在るファイル <<EOF の後の gh は止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "mkdir -p $CR_FDIR && cat > $CR_FDIR/w.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/w.md"
expect_output 0 "取り出せない" "まだ無いファイルでも、cat の前に名前を引数に持たない書き手が在れば止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "python3 gen.py && cat > $CR_FDIR/fresh/g.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/fresh/g.md"
expect_output 0 "取り出せない" "まだ無いファイルでも、条件の中の cat のヒアドキュメントは読まずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "if test -d $CR_FDIR; then cat > $CR_FDIR/fresh/o.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
fi
gh issue comment 1 --body-file $CR_FDIR/fresh/o.md"
expect_output 0 "取り出せない" "まだ無いファイルでも、cat の前のコマンドがリダイレクトで書く(リンクを通して書きうる)なら止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "echo x > $CR_FDIR/fresh/link && cat > $CR_FDIR/fresh/r.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/fresh/r.md"
expect_output 0 "取り出せない" "まだ無いファイルでも、cat と gh の間に || が在れば止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "mkdir -p $CR_FDIR/fresh && cat > $CR_FDIR/fresh/p.md <<'EOF' || true
MARK_HD $CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/fresh/p.md"
expect_output 0 "MARK_FILE が届いた" "gh の後に走る後片付け(&& rm f)は書き手に数えない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILE" "gh issue comment 1 --body-file $CR_FDIR/body.md && rm -f $CR_FDIR/no-such-copy/body.md"
printf '\377\376 not utf-8 %s\n' "$CR_PAD" > "$CR_FDIR/latin.md"
expect_output 0 "UTF-8 でない" "UTF-8 でない本文ファイルは止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file $CR_FDIR/latin.md"
expect_output 0 "上限より大きい" "上限より大きい本文ファイルは止める" \
    env COLDREAD_MAX_LEN=300 "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file $CR_FDIR/body.md"
expect_output 0 "読めない" "無い本文ファイルは止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file $CR_FDIR/no-such.md"
# FIFO は書き手を待ってフックを止める(止まるとフックの timeout で無検査で通る)。O_NONBLOCK で開き、fstat で通常のファイルかを見る。
# 走らせるのはフックの Python から FIFO に見えるときだけ——Windows の Git Bash の mkfifo が作る物は、ネイティブの Python からは
# FIFO に見えない(run 38840103784 で実測。読むと UTF-8 でない中身が返った)。gh もネイティブなので待たされない
if mkfifo "$CR_FDIR/fifo.md" 2>/dev/null \
    && "$PY_BIN" -c 'import os, stat, sys; sys.exit(not stat.S_ISFIFO(os.stat(sys.argv[1]).st_mode))' "$CR_FDIR/fifo.md"; then
    expect_output 0 "通常のファイルでない" "FIFO の本文ファイルは待たずに止める" \
        "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file $CR_FDIR/fifo.md"
else
    skip_check "FIFO の本文ファイルは待たずに止める" "fifo: mkfifo が無いか、フックの Python から FIFO に見えない"
fi
# Windows の Bash のツールは Git Bash なので、コマンドの中のパスは /c/…・/tmp/… の形で来る。ネイティブの Python のフックは
# cygpath で直して読む(上の本文ファイルの検査が Windows でこの道を通る)。cygpath が無いときの倒れ方は、ここで os.name を
# 差し替えてどの OS でも見る: ドライブの形だけを直し、/tmp のような割り当ては推し量らずに止める側(None)へ
expect_output 0 "NATIVE_PATH_OK" "Windows では Git Bash の形のパスを cygpath で直し、無ければドライブの形だけを直して、ほかは止める側に倒す" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''import os, shutil
same = all(g.native_path(p) == p for p in ("/tmp/x.md", "C:/x.md", "rel/x.md"))
real, os.name = os.name, "nt"
try:
    g._native_cache.clear()
    drive = g.native_path("/c/Users/a b/x.md") == "C:\\Users\\a b\\x.md" and g.native_path("/d") == "D:\\"
    kept = all(g.native_path(p) == p for p in ("C:/x.md", "rel/x.md", "//srv/share/x.md"))
    tmp = g.native_path("/tmp/x.md")
finally:
    os.name = real
tmp_ok = tmp is None if shutil.which("cygpath") is None else bool(tmp) and not tmp.startswith("/")
print("NATIVE_PATH_OK" if (same or real == "nt") and drive and kept and tmp_ok else "BAD same=%r drive=%r kept=%r tmp=%r" % (same, drive, kept, tmp))' "$ROOT/gates/hooks/coldread-gate.py"
# 別の目のレビュー(2026-10-16)が見つけた、読んだ中身と gh が読む中身がずれる形。どれも「読めない」に倒す
mkdir -p "$CR_FDIR/b"
printf 'MARK_OTHER %s %s\n' "$CR_BODY" "$CR_PAD" > "$CR_FDIR/b/body.md"
expect_output 0 "取り出せない" "if の条件の cd の後の相対パスは止める(cd が先頭の語でなくても見る)" \
    env COLDREAD_TEST_CWD="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "if cd $CR_FDIR/b; then gh issue comment 1 --body-file body.md; fi"
# builtin cd も cd と見る(絶対パスへの builtin cd は cd と同じく行き先で解くので、相対の行き先で確かめる)
expect_output 0 "取り出せない" "builtin cd の後の相対パスも止める" \
    env COLDREAD_TEST_CWD="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "builtin cd b && gh issue comment 1 --body-file body.md"
expect_output 0 "取り出せない" "|| の先の cd(走るかどうかが決まらない)の後の相対パスは止める" \
    env COLDREAD_TEST_CWD="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "true || cd $CR_FDIR/b && gh issue comment 1 --body-file body.md"
expect_output 0 "取り出せない" "env -C<dir> の 1 語の形の後の相対パスも止める" \
    env COLDREAD_TEST_CWD="$CR_FDIR" "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "env -C$CR_FDIR/b gh issue comment 1 --body-file body.md"
expect_output 0 "取り出せない" "走るかどうかが決まらない cat > f <<EOF の書き手は、ヒアドキュメントを本文と見なさずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "[ -e $CR_FDIR/body.md ] || cat > $CR_FDIR/body.md <<'EOF'
$CR_BODY $CR_PAD
EOF
gh issue comment 1 --body-file $CR_FDIR/body.md"
expect_output 0 "取り出せない" "if の中の cat > f <<EOF は走るとは限らないので、ヒアドキュメントを本文と見なさずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "if false; then cat > $CR_FDIR/body.md <<'EOF'
$CR_BODY $CR_PAD
EOF
fi; gh issue comment 1 --body-file $CR_FDIR/body.md"
expect_output 0 "MARK_HD が届いた" "cat > f <<EOF の後の \$(gh …) の中の gh も、ヒアドキュメントを本文として読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_HD" "cat > $CR_FDIR/w.md <<'EOF'
MARK_HD $CR_BODY $CR_PAD
EOF
URL=\$(gh pr create -t t --body-file $CR_FDIR/w.md)"
expect_output 0 "取り出せない" "区切りを引用しないヒアドキュメントの中の \$ や \` は展開されるので止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "gh issue comment 1 --body-file - <<EOF
$CR_BODY \$(cat $CR_FDIR/b/body.md) $CR_PAD
EOF"
expect_output 0 "取り出せない" "+= で書き足す変数の本文は、最初の代入だけで読まずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "B='$CR_BODY $CR_PAD'; B+=' more'; gh issue comment 1 --body \"\$B\""
expect_output 0 "取り出せない" "read で入れ直す変数の本文は止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "B='$CR_BODY $CR_PAD'; read -r B < $CR_FDIR/b/body.md; gh issue comment 1 --body \"\$B\""
expect_output 0 "取り出せない" "|| の先の代入は効くかどうかが決まらないので止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "true || B='$CR_BODY $CR_PAD'; gh issue comment 1 --body \"\$B\""
expect_output 0 "取り出せない" "本文の一部に変数が混じる二重引用の本文(\"See: \$B\")は止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "B=\"\$(cat $CR_FDIR/b/body.md)\"; gh issue comment 1 --body \"See: \$B\""
expect_output 0 "$CR_DENIED" "単一引用の中の \$ は字のままなので、本文として読ませる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body '\$HOME は展開されない。$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "if・while・until の直後の gh もゲートに掛かる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "if gh issue comment 1 --body '$CR_BODY $CR_PAD'; then echo ok; fi"
CR_STUB_SEES_TAIL=$(cr_stub_sees MARK_TAIL)
expect_output 0 "MARK_TAIL が届いた" "<<EOF(- の無い形)は字下げした区切りの行で終わらない(本文の続きまで読ませる)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_TAIL" "gh issue comment 1 --body-file - <<'EOF'
$CR_BODY $CR_PAD
  EOF
MARK_TAIL
EOF"
expect_output 0 "取り出せない" "繰り返しの中では、gh の後のコマンドも次の gh の前に走るので書き手に数える" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_FAIL" "for i in 1 2; do gh issue comment 1 --body-file $CR_FDIR/body.md; cp $CR_FDIR/b/body.md $CR_FDIR/body.md; done"
# 4. ヒアドキュメントの開始行で、区切りの後ろに同じ行で文字が続く形を見落とし、「別プロセスからの stdin」で誤って止めていた
expect_output 0 "$CR_DENIED" "区切りの後ろに旗が続くヒアドキュメント(<<'J' -q .html_url)も本文として読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh api repos/o/r/issues/1/comments --input - <<'J' -q .html_url
{\"body\": \"$CR_BODY $CR_PAD\"}
J"
expect_output 0 "$CR_DENIED" "区切りの後ろにパイプが続くヒアドキュメント(<<'EOF' | tail)も本文として読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue comment 1 --body-file - <<'EOF' | tail -1
$CR_BODY $CR_PAD
EOF"
CR_STUB_SEES_B=$(cr_stub_sees MARK_B)
expect_output 0 "MARK_B が届いた" "1 行に 2 つのヒアドキュメントが在っても、gh に付いた方を本文にする" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_B" "cat <<'A' > /dev/null; gh issue comment 1 --body-file - <<'B'
MARK_A $CR_PAD
A
MARK_B $CR_BODY $CR_PAD
B"
# 5. timeout の前置で gh が見えず素通しだった
expect_output 0 "$CR_DENIED" "timeout 180 の前置でも gh を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "timeout 180 gh pr create --title t --body '$CR_BODY $CR_PAD'"
expect_output 0 "$CR_DENIED" "timeout の -s・-k の値と長さを読み飛ばしても gh を見失わない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "timeout -s KILL -k 5 2m gh pr create --title t --body '$CR_BODY $CR_PAD'"
# 6. misses.log: 短いコマンドも記録し、ヒアドキュメントの中身は見ず、当たった単純コマンドの先頭の語を添える
CR_MISS_CFG="$WORK/coldread-cfg-miss"; mkdir -p "$CR_MISS_CFG"
"$CR_CASE" "$CR_MISS_CFG" "$CR_STUB_FAIL" "sh -c 'gh issue comment 1 --body hi'" >/dev/null 2>&1
"$CR_CASE" "$CR_MISS_CFG" "$CR_STUB_FAIL" "cat > /dev/null <<'EOF'
gh issue comment 1 --body の書き方の説明
EOF
gh pr view 1" >/dev/null 2>&1
expect_output 0 "MISS_OK" "misses.log は短いコマンドの落ちも旗と先頭の語で残し、ヒアドキュメントの中身の綴りは数えない" \
    "$PY_BIN" -c 'import sys
rows = [l.rstrip("\n").split("\t")[1:] for l in open(sys.argv[1], encoding="utf-8")]
print("MISS_OK" if rows == [["--body", "sh"]] else "BAD %r" % rows)' "$CR_MISS_CFG/coldread-gate/misses.log"
# 7. 試験が本物の記録(~/.claude*/coldread-gate/denies.log)に書いていた(セッション ID の空の parse-fail の塊)
mkdir -p "$WORK/cr-home"
expect_output 0 "NO_LEAK" "解析の例外の検査は、本物の設定フォルダに記録を書かない" \
    env -u CLAUDE_CONFIG_DIR HOME="$WORK/cr-home" sh -c '"$1" "$2" >/dev/null; if [ -e "$3/.claude/coldread-gate" ]; then echo LEAKED; else echo NO_LEAK; fi' sh "$PY_BIN" "$ROOT/tests/coldread-raise-case.py" "$WORK/cr-home"

# 8. フックの入力を読めないときは通さない(前は allow していた。決まり 4)。ローカルの文書の口は止める物が無いので、標準エラーに出す
expect_output 0 "フックの入力(JSON)を読めない" "投稿のゲートは、読めないフックの入力を通さない" \
    sh -c 'printf "not json" | env CLAUDE_CONFIG_DIR="$2" "$1" "$3"' sh "$PY_BIN" "$CR_CFG" "$ROOT/gates/hooks/coldread-gate.py"
expect_output 0 "PAYLOAD_LOST_OK" "ローカルの文書の口は、読めないフックの入力を黙って捨てず標準エラーに出す" \
    sh -c 'e=$(printf "[1]" | env CLAUDE_CONFIG_DIR="$2" "$1" "$3" docs-record 2>&1 >/dev/null); case "$e" in *"フックの入力(JSON)を読めない"*) echo PAYLOAD_LOST_OK;; *) echo "BAD $e";; esac' sh "$PY_BIN" "$CR_CFG" "$ROOT/gates/hooks/coldread-gate.py"
# 9. 画面のページ送りが GH_PAGES で切れたら、切れたと画面に書く(黙って新しいコメントを落とさない)
expect_output 0 "PAGES_CUT_OK" "ページ送りが上限で切れたら、画面に取っていないと書く" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''s = g.Screen(None)
s.json = lambda argv: [{"id": 1}] * 100
got = s.pages("repos/o/r/issues/1/comments")
print("PAGES_CUT_OK" if len(got) == g.GH_PAGES * 100 and s.cut and s.cut_lines() else "BAD %r" % s.cut)' "$ROOT/gates/hooks/coldread-gate.py"
# 10. 帳面と読んだ中身の一覧は、並ぶ書き手どうしで行を消さない(ロックの中で読み書きする)
expect_output 0 "LOCK_OK" "読んだ中身の一覧は、並んで覚えても片方の分を消さない" \
    env CLAUDE_CONFIG_DIR="$WORK/cr-lock" "$PY_BIN" -c "$CR_LOAD"$'\n''import threading
ts = [threading.Thread(target=g._remember, args=(["d%03d" % i],)) for i in range(40)]
[t.start() for t in ts]
[t.join() for t in ts]
print("LOCK_OK" if len(g._seen()) == 40 else "BAD %d" % len(g._seen()))' "$ROOT/gates/hooks/coldread-gate.py"

# ---- destgate: 投稿先の許可一覧(coldread と独立の軸。一覧が無ければ眠る) ----
DG_CASE="$ROOT/tests/destgate-case.sh"
DG_CFG="$WORK/destgate-cfg"; mkdir -p "$DG_CFG/destgate"
printf 'good/*\nallowed/repo\n' > "$DG_CFG/destgate/allowlist"
DG_NOCFG="$WORK/destgate-nocfg"; mkdir -p "$DG_NOCFG"
DG_POST_EVIL="gh issue comment 1 -R evil/place --body 'こんにちは、これは宛先検査のテスト本文です'"

expect_output 0 "ALLOW_EMPTY" "destgate: 一覧が無ければ眠る(投稿でも素通し)" \
    "$DG_CASE" "$DG_NOCFG" "$WORK" "$DG_POST_EVIL"
expect_output 0 "ALLOW_EMPTY" "destgate: 一覧内の宛先(完全一致)は通る" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh issue comment 1 -R allowed/repo --body 'テストの本文です'"
expect_output 0 "ALLOW_EMPTY" "destgate: owner/* パターンで通る" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh pr comment 2 -R good/anything --body 'テストの本文です'"
expect_output 0 "許可一覧に無い" "destgate: 一覧外の宛先は deny" \
    "$DG_CASE" "$DG_CFG" "$WORK" "$DG_POST_EVIL"
expect_output 0 "許可一覧に無い" "destgate: COLDREAD_SKIP=1 でも宛先検査は外れない" \
    "$DG_CASE" "$DG_CFG" "$WORK" "COLDREAD_SKIP=1 $DG_POST_EVIL"
expect_output 0 "許可一覧に無い" "destgate: 行継続で折り返しても宛先検査は外れない" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh issue comment 1 -R evil/place \\
  --body 'こんにちは、これは宛先検査のテスト本文です'"
expect_output 0 "ALLOW_EMPTY" "destgate: 読み取り系は宛先が一覧外でも素通し" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh pr list -R evil/place --limit 5"
expect_output 0 "許可一覧に無い" "destgate: gh api の repos/ パスから宛先を取る" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh api repos/evil/place/issues/1/comments -f body='宛先検査のテスト本文です'"
expect_output 0 "特定できない" "destgate: 宛先を特定できない投稿は deny(-R の明示を促す)" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh api graphql -f query='mutation { m }' -f body='宛先検査のテスト本文です'"

# 明示の -R が無い投稿は、gh が投稿する先と同じ解き方(gh repo view --json nameWithOwner)で宛先を引く。origin は読まない
# (gh は gh repo set-default の印や upstream の remote を選びうる)。gh は COLDREAD_GH_CMD の代役で差し替え、代役は
# 呼ばれた引数と場所が決めた形のときだけ、場所の .gh-repo に書いた repo を返す
DG_GH='case "$*" in "repo view --json nameWithOwner") [ -f .gh-repo ] && printf "{\"nameWithOwner\": \"%s\"}\n" "$(cat .gh-repo)" && exit 0;; esac; echo "no repo: $*" >&2; exit 1'
DG_REPO_OK="$WORK/dg-repo-ok"; mkdir -p "$DG_REPO_OK"; echo good/things > "$DG_REPO_OK/.gh-repo"
DG_REPO_NG="$WORK/dg-repo-ng"; mkdir -p "$DG_REPO_NG"; echo evil/place > "$DG_REPO_NG/.gh-repo"
DG_REPO_NONE="$WORK/dg-repo-none"; mkdir -p "$DG_REPO_NONE"
expect_output 0 "ALLOW_EMPTY" "destgate: -R 無しは gh が解いた repo を宛先にする(一覧内)" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "許可一覧に無い" "destgate: -R 無しで gh が解いた repo が一覧外なら deny" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "特定できない" "destgate: -R 無しで gh が repo を解けなければ、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NONE" "gh issue comment 1 --body 'テストの本文です'"
# origin が一覧内でも、gh が選ぶ repo が一覧外なら止める(前は origin を決め打ちで読み、gh が投稿する先と違う repo を見ていた)
git init -q "$DG_REPO_NG"; git -C "$DG_REPO_NG" remote add origin git@github.com:good/things.git
expect_output 0 "許可一覧に無い" "destgate: origin でなく gh が選ぶ repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh issue comment 1 --body 'テストの本文です'"
# gh は、コマンドの中で移った先の場所と、環境変数 GH_REPO に従って投稿先を決める。前はフックの cwd だけを見ていて、
# `cd <別のリポジトリ> && gh …` と `GH_REPO=o/r gh …` は許可一覧の repo と取り違えて通っていた
expect_output 0 "許可一覧に無い" "destgate: 前の cd <絶対パス> && で移った先の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "cd $DG_REPO_NG && gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "特定できない" "destgate: 移った先を読み切れない（相対パスの cd）なら、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "cd ../dg-repo-ng && gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "特定できない" "destgate: GH_REPO を書いたコマンドの -R 無しの投稿は、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "GH_REPO=evil/place gh issue comment 1 --body 'テストの本文です'"
# gh は -R を何度も書くと最後の値へ投稿し、環境に GH_REPO が在ればその repo へ投稿する。前は最初の -R だけを見て、
# 殻の環境の GH_REPO を見ずに、許可一覧の repo と取り違えて通していた
expect_output 0 "特定できない" "destgate: 食い違う -R を何度も書いた投稿は、宛先不明で止める" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh issue comment 1 -R allowed/repo -R evil/place --body 'テストの本文です'"
expect_output 0 "特定できない" "destgate: 環境に GH_REPO が在れば、-R 無しの投稿は宛先不明で止める" \
    env GH_REPO=evil/place COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh issue comment 1 --body 'テストの本文です'"
# 投稿先の issue・PR を URL で書けば、gh は走る場所でなく URL の repo へ投稿する。前は走る場所の repo を見て通していた
expect_output 0 "許可一覧に無い" "destgate: 位置引数の issue・PR の URL の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh pr comment https://github.com/evil/place/pull/3 --body 'テストの本文です'"
expect_output 0 "許可一覧に無い" "destgate: 旗の後ろに書いた PR の URL も宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh pr review --approve https://github.com/evil/place/pull/3 -b ok"
# 題の値が -R で始まっても gh は -R と読まない。前はそれを宛先と読み、走る場所の repo へ出す投稿を通していた
expect_output 0 "特定できない" "destgate: 題・本文の値が -R で始まる投稿は、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh issue create --title -Rallowed/repo --body-file p.md"
expect_output 0 "特定できない" "destgate: 閉じる時のコメント(-c)の値が -R で始まる投稿も、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh issue close 5 -c -Rallowed/repo"
# 本文の旗(-c・--comment・--notes・-n)の値の頭の URL は宛先でない。前は -b・-t の値しか外さず、URL の repo を宛先と読み、
# 走る場所の repo(一覧外)へ出す投稿を通していた
expect_output 0 "許可一覧に無い" "destgate: 閉じる時のコメント(-c)の頭の URL を宛先と読まない" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh issue close 5 -c 'https://github.com/good/things/pull/9 で直した'"
expect_output 0 "許可一覧に無い" "destgate: リリースノート(--notes)の頭の URL を宛先と読まない" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh release create v1 --notes 'https://github.com/good/things/pull/12 を入れた'"
# gh は大文字の scheme の URL(HTTPS://)も受けて、その repo へ投稿する。前は URL と読まず、走る場所の repo を宛先にしていた
expect_output 0 "許可一覧に無い" "destgate: 大文字の scheme の PR の URL の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh pr comment HTTPS://github.com/evil/place/pull/3 --body 'テストの本文です'"
# gh は GIT_DIR などの git の環境変数に従って宛先の repo を引く。前は GH_REPO だけを見て、走る場所の repo と取り違えて通していた
expect_output 0 "特定できない" "destgate: GIT_DIR を書いたコマンドの -R 無しの投稿は、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "GIT_DIR=$DG_REPO_NG/.git gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "特定できない" "destgate: 環境に GIT_DIR が在れば、-R 無しの投稿は宛先不明で止める" \
    env GIT_DIR="$DG_REPO_NG/.git" COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh issue comment 1 --body 'テストの本文です'"
# GIT_CONFIG_* も git の設定(remote.*.url など)を足して宛先の repo を替えうる。起動役は呼び手の環境の分を外す(試験を回す側の
# 環境で答えを変えない。2026-12-06 に消した tests/mutate.py の写しは GIT_CONFIG_COUNT を立てていた)ので、在る形は起動役の 4 つ目からの引数で渡す
expect_output 0 "特定できない" "destgate: 環境に GIT_CONFIG_COUNT が在れば、-R 無しの投稿は宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh issue comment 1 --body 'テストの本文です'" \
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.url GIT_CONFIG_VALUE_0=https://github.com/evil/place
expect_output 0 "ALLOW_EMPTY" "destgate: 試験の起動役は、呼び手の環境の GIT_CONFIG_* を外してゲートを起動する" \
    env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=gc.auto GIT_CONFIG_VALUE_0=0 COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh issue comment 1 --body 'テストの本文です'"
# サブコマンドを読めない gh は、走る場所の repo に倒さない。前は倒していて、api のパスの repo(一覧外)への投稿を通していた
expect_output 0 "特定できない" "destgate: サブコマンドを読めない投稿は、-R が無ければ宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh api --bogus repos/evil/place/issues/1/comments -f body='宛先検査のテスト本文です'"
# 値を取らない旗(--squash・--edit-last・pr review の -c など。サブコマンドごとの表)の後の PR の URL は、投稿先を選ぶ位置引数。
# 前は全部の旗を値を取ると見て、URL の repo に加えて走る場所の repo(一覧外)も宛先と見て止めていた
expect_output 0 "ALLOW_EMPTY" "destgate: 値を取らない旗(--squash --delete-branch)の後の PR の URL の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh pr merge --squash --delete-branch https://github.com/good/things/pull/3 --body 'テストの本文です'"
expect_output 0 "ALLOW_EMPTY" "destgate: 値を取らない旗(--edit-last)の後の PR の URL の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh pr comment --edit-last https://github.com/good/things/pull/3 -b 'テストの本文です'"
expect_output 0 "ALLOW_EMPTY" "destgate: pr review の -c(値を取らない)の後の PR の URL の repo を宛先にする" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh pr review -c https://github.com/good/things/pull/3 -b 'テストの本文です'"
expect_output 0 "許可一覧に無い" "destgate: pr close の -c(本文の値を取る)の値の URL は投稿先と読まない" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh pr close -c https://github.com/good/things/pull/3 5"
# まだ無い場所では gh に宛先を引かせない(前はフックの場所で引き、その repo を宛先と取り違えて通していた)。フックは一覧内の repo で起動する
expect_output 0 "特定できない" "destgate: 移った先がまだ無い場所なら、宛先不明で止める" \
    sh -c 'cd "$0" && exec "$@"' "$DG_REPO_OK" env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "git clone https://github.com/evil/place $WORK/dg-not-yet && cd $WORK/dg-not-yet && gh issue create -t t -b 'テストの本文です'"
# 同じコマンドの中で gh が宛先に選ぶ repo を替える(set-default・remote の書き換え)なら、走る前に引いた repo は宛先と違いうる
expect_output 0 "特定できない" "destgate: 同じコマンドで gh repo set-default を打った -R 無しの投稿は、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh repo set-default evil/place && gh pr create -t t -b 'テストの本文です'"
expect_output 0 "特定できない" "destgate: 同じコマンドで git remote set-url を打った -R 無しの投稿は、宛先不明で止める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "git remote set-url origin https://github.com/evil/place && gh issue comment 1 --body 'テストの本文です'"
expect_output 0 "ALLOW_EMPTY" "destgate: remote の一覧を出すだけ(git remote -v)なら、今までどおり宛先を引く" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "git remote -v && gh issue comment 1 --body 'テストの本文です'"
# gh api のパスの {owner}・{repo} は、gh が -R 無しの投稿と同じ repo で埋める。前は字のまま {owner}/{repo} を宛先と読んで止めていた
expect_output 0 "ALLOW_EMPTY" "destgate: gh api の {owner}/{repo} を走る場所の repo で埋める(一覧内)" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh api repos/{owner}/{repo}/pulls/3/comments/9/replies -f body='宛先検査のテスト本文です'"
expect_output 0 "宛先 evil/place は" "destgate: gh api の {owner}/{repo} を埋めた repo が一覧外なら deny" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_NG" "gh api repos/{owner}/{repo}/pulls/3/comments/9/replies -f body='宛先検査のテスト本文です'"
expect_output 0 "宛先 evil/things は" "destgate: gh api の字の owner と {repo} の組は、{repo} だけを埋める" \
    env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK" "gh api repos/evil/{repo}/issues/1/comments -f body='宛先検査のテスト本文です'"
# xargs -I・find -exec が差し込む語は、投稿先を選ぶ語・-R の値・gh api のパスの host と owner/repo に在れば、標準入力の URL や
# -R が宛先を決める。前は差し込む語を URL でない番号と読み、走る場所の repo(一覧内)を宛先にして通していた。本文の中と、パスの
# owner/repo より後ろ(番号)の差し込む語は宛先を変えないので、今までどおり通す
expect_output 0 "DG_FED_OK" "destgate: xargs -I などが差し込む語で宛先の変わる投稿は、宛先不明で止める" \
    sh -c 'ok=1
for c in "gh search prs x --json url -q .[].url | xargs -I{} gh pr comment {} --body-file b.md" \
         "ls | xargs -I{} gh pr comment 1 -R good/{} --body-file b.md" "ls | xargs -I@ gh pr comment 1 --repo=@ --body x" \
         "ls | xargs -I{} gh api repos/{}/issues/1/comments -f body=x" "ls | xargs -I{} gh api https://{}/repos/good/things/issues/1/comments -f body=x" \
         "find . -exec gh issue comment {} --body x \\;" "ls | xargs gh pr comment --body x"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
for c in "ls | xargs -I{} gh api repos/good/things/issues/{}/comments -f body=x" "ls | xargs -I{} gh pr comment 1 --body \"see {}\""; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
[ $ok = 1 ] && echo DG_FED_OK' sh env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# gh api のパスの . と ..(`repos/許可した/repo/../../外/repo/…`)は、送る先で畳まれると別の repo を指しうる。前は頭の owner/repo を
# 宛先と読んで通していた。GraphQL へ届く綴り(`/graphql`・`https://api.github.com/graphql`)は、宛先の repo をパスに持たない
expect_output 0 "DG_API_PATH_OK" "destgate: gh api のパスの . と .. と、GraphQL へ届く綴りは、宛先不明で止める" \
    sh -c 'ok=1
for c in "gh api repos/good/things/../../evil/place/issues/1/comments -f body=x" "gh api repos/good/things/%2e%2e/%2e%2e/evil/place/issues/1/comments -f body=x" \
         "gh api repos/good/./things/issues/1/comments -f body=x" "gh api /graphql -F query=@q.graphql" \
         "gh api https://api.github.com/graphql -F query=@q.graphql"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
[ "$("$@" "gh api https://api.github.com/repos/good/things/issues/1/comments -f body=x")" = ALLOW_EMPTY ] || { ok=0; echo "一覧内の repo を止めた"; }
[ $ok = 1 ] && echo DG_API_PATH_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# xargs -I が gist の宛先のパスに差し込む語は、読むだけの gh api(`gh gist list | … | xargs -I{} gh api gists/{}`)を投稿にしない。
# 前は coldread が一律に止め、それを投稿と見て宛先不明で止めていた
expect_output 0 "ALLOW_EMPTY" "destgate: 差し込む語の在る gist の読むだけの gh api は、投稿と見ずに通す" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh gist list | awk '{print \$1}' | xargs -I{} gh api gists/{} --jq '.files[].raw_url'"
# gh api の gist の宛先(`gists`・`gists/<id>`・GitHub Enterprise Server の `api/v3/gists`)は、gh gist create と同じ gist。前は宛先不明と
# 見て、一覧に gist が在っても止めていた。一覧に gist が無ければ今までどおり止める
DG_GIST_CFG="$WORK/destgate-gist-cfg"; mkdir -p "$DG_GIST_CFG/destgate"
printf 'allowed/repo\ngist\n' > "$DG_GIST_CFG/destgate/allowlist"
expect_output 0 "DG_API_GIST_OK" "destgate: gh api の gist の宛先は gist と見る" \
    sh -c 'ok=1
for c in "gh api gists -f \"files[a.md][content]=x\"" "gh api https://ghe.example.com/api/v3/gists -f \"files[a.md][content]=x\"" \
         "gh api -X PATCH gists/abc -f \"files[a.md][content]=x\"" "gh api gists/abc/comments -f body=x"; do
  [ "$("$3" "$1" "$4" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
  "$3" "$2" "$4" "$c" | grep -q "宛先 gist は" || { ok=0; echo "一覧に無い gist を通した: $c"; }
done
"$3" "$1" "$4" "gh api gists/abc/../../repos/evil/place/issues/1/comments -f body=x" | grep -q 特定できない || { ok=0; echo ".. で外へ出る gist のパスを通した"; }
[ $ok = 1 ] && echo DG_API_GIST_OK' sh "$DG_GIST_CFG" "$DG_CFG" "$DG_CASE" "$WORK"
# gh gist edit の位置引数・-a で gist のファイルの中身を置き換える・足す形は、gh gist create と同じく宛先 gist の投稿と見る(前は coldread が
# 本文と見ず、一覧に gist が無くても通していた)。説明(-d)だけの形は今までどおり投稿と見ない
expect_output 0 "DG_GIST_EDIT_OK" "destgate: gh gist edit でファイルの中身を置き換える・足す形は、宛先 gist の投稿と見る" \
    sh -c 'ok=1
for c in "gh gist edit abc --filename a.md x.md" "gh gist edit abc x.md" "gh gist edit abc -a new.md"; do
  "$1" "$2" "$3" "$c" | grep -q "宛先 gist は" || { ok=0; echo "一覧に無い gist を通した: $c"; }
  [ "$("$1" "$4" "$3" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "一覧に在る gist を止めた: $c"; }
done
[ "$("$1" "$2" "$3" "gh gist edit abc -d desc")" = ALLOW_EMPTY ] || { ok=0; echo "説明だけの gh gist edit を止めた"; }
[ $ok = 1 ] && echo DG_GIST_EDIT_OK' sh "$DG_CASE" "$DG_CFG" "$WORK" "$DG_GIST_CFG"
# gh に組み込みの別名(`issue new`・`pr new`・`gist new`)は本当の名前と同じ投稿と見る(前は短い本文の旗 -b を本文と見ず、
# `gh issue new -R 外/repo -t T -b hi` を一覧の外へ通し、`gh gist new a.md` も一覧に gist が無いのに通していた)
expect_output 0 "DG_ALIAS_OK" "destgate: gh の組み込みの別名の投稿も、本当の名前と同じに宛先を確かめる" \
    sh -c 'ok=1
for c in "gh issue new -R evil/place -t T -b hi" "gh pr new -R evil/place -t T -b hi" "gh release new v1 -R evil/place -n hi"; do
  "$1" "$2" "$3" "$c" | grep -q "許可一覧に無い" || { ok=0; echo "一覧の外への投稿を通した: $c"; }
done
"$1" "$2" "$3" "gh gist new a.md" | grep -q "宛先 gist は" || { ok=0; echo "一覧に無い gist を通した"; }
[ "$("$1" "$2" "$3" "gh issue new -R allowed/repo -t T -b hi")" = ALLOW_EMPTY ] || { ok=0; echo "一覧に在る repo への投稿を止めた"; }
[ $ok = 1 ] && echo DG_ALIAS_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# gh agent-task create(Copilot のエージェントに仕事を渡す。説明が GitHub へ出る)も投稿と見て宛先を確かめる。説明の中の URL は宛先でない(タスク 76475f)
expect_output 0 "DG_AGENT_TASK_OK" "destgate: gh agent-task create も投稿と見て宛先を確かめ、説明の中の URL は宛先と読まない" \
    sh -c 'ok=1
for c in "gh agent-task create -R evil/place \"仕事の説明\"" "gh agent create -R evil/place \"仕事の説明\"" \
         "gh agents create -R evil/place \"仕事の説明\"" "gh agent-tasks create -R evil/place \"仕事の説明\"" "gh agent-task create --repo=evil/place -F - <<E
仕事の説明
E"; do
  "$1" "$2" "$3" "$c" | grep -q "許可一覧に無い" || { ok=0; echo "一覧の外への投稿を通した: $c"; }
done
[ "$("$1" "$2" "$3" "gh agent-task create -R allowed/repo \"https://github.com/evil/place/issues/1 を直す\"")" = ALLOW_EMPTY ] \
  || { ok=0; echo "説明の中の URL を宛先と読んだ"; }
[ "$("$1" "$2" "$3" "gh agent-task list -R evil/place")" = ALLOW_EMPTY ] || { ok=0; echo "投稿でない agent-task list を止めた"; }
[ $ok = 1 ] && echo DG_AGENT_TASK_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# ファイルの名前の無い gh gist create は標準入力を gist に出す。前は coldread が本文と見ず、一覧に gist が無いのに通していた
expect_output 0 "宛先 gist は" "destgate: ファイルの名前の無い gh gist create も、宛先 gist の投稿と見る" \
    "$DG_CASE" "$DG_CFG" "$WORK" "cat notes.md | gh gist create -d desc"
# xargs・find -exec が語を足す・差し込む gh のうち、本文・コメント・メッセージの旗を持たないサブコマンド(gist view、run rerun・cancel、
# cache delete、pr checkout など)は投稿でないので、宛先を確かめずに通す(前は coldread が止め、それを投稿と見て宛先不明で止めていた)。
# 本文を運びうる pr edit・issue close は今までどおり宛先不明で止める
expect_output 0 "DG_FED_READ_OK" "destgate: xargs が語を足す本文の旗の無い gh は、投稿と見ずに通す" \
    sh -c 'ok=1
for c in "gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw" "echo 1 | xargs -n1 gh run cancel" \
         "echo 1 | xargs -I{} gh run rerun {} --failed" "echo 1 | xargs -I{} gh cache delete {}" "echo 1 | xargs -I{} gh pr checkout {}"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
for c in "echo 1 | xargs -I{} gh pr edit {} --add-label x" "echo 1 | xargs -n1 gh issue close"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
[ $ok = 1 ] && echo DG_FED_READ_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# gh api の --input の JSON は、coldread が .body の外の短い文字列を本文と見ないので、graphql の mutation の短いコメントと gist の短い
# 中身は本文が見つからない。宛先が graphql・gist になりうる --input は投稿と見る(前は投稿でないと見て、一覧の外へコメントを出せた)
DG_INPUT="$WORK/destgate-input"; mkdir -p "$DG_INPUT"
printf '%s' '{"query":"mutation{addComment(input:{subjectId:\"I_x\",body:\"short\"}){clientMutationId}}"}' > "$DG_INPUT/q.json"
printf '%s' '{"files":{"a.md":{"content":"short"}}}' > "$DG_INPUT/g.json"
expect_output 0 "DG_API_INPUT_OK" "destgate: gh api の graphql・gist への --input は、本文が見つからなくても投稿と見る" \
    sh -c 'ok=1
for c in "gh api graphql --input q.json" "gh api --input=q.json https://api.github.com/graphql" \
         "echo graphql | xargs -I{} gh api /{} --input q.json"; do
  "$1" "$2" "$3" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
"$1" "$2" "$3" "gh api gists --input g.json" | grep -q "宛先 gist は" || { ok=0; echo "一覧に無い gist への --input を通した"; }
[ "$("$1" "$4" "$3" "gh api gists --input g.json")" = ALLOW_EMPTY ] || { ok=0; echo "一覧に在る gist への --input を止めた"; }
[ $ok = 1 ] && echo DG_API_INPUT_OK' sh "$DG_CASE" "$DG_CFG" "$DG_INPUT" "$DG_GIST_CFG"
# 引用の外の $( )・$(( )) は 1 つの語で、後ろの -R・api の path も同じ gh の語(前は ( を区切りと読み、閉じの ) の後ろを別のコマンドに
# 割って、-R evil/x を見ずに通していた)
expect_output 0 "DG_BARE_SUB_OK" "destgate: 引用の外の \$( ) の後ろの -R と、\$( ) を含む api の path を宛先にする" \
    sh -c 'ok=1
for c in "gh issue comment \$(cat n.txt) -R evil/x --body hi" "gh pr comment \$((1+1)) -R evil/x --body hi" \
         "gh api repos/evil/x/issues/\$(cat n.txt)/comments -f body=hi"; do
  "$@" "$c" | grep -q "宛先 evil/x は" || { ok=0; echo "通した: $c"; }
done
[ "$("$@" "gh issue comment \$(cat n.txt) -R allowed/repo --body hi")" = ALLOW_EMPTY ] || { ok=0; echo "一覧に在る repo への投稿を止めた"; }
[ $ok = 1 ] && echo DG_BARE_SUB_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# 投稿先を選ぶ語が同じコマンドの中で URL を代入した変数なら、その URL の repo が宛先(前は $u を URL でない語と読み、走る場所の
# repo を宛先にして通していた)。URL でない値(番号)は今までどおり
expect_output 0 "DG_VAR_URL_OK" "destgate: 投稿先を選ぶ変数を代入で解き、URL の repo を宛先にする" \
    sh -c 'ok=1
for c in "u=https://github.com/evil/x/pull/1; gh pr comment \"\$u\" --body hi" \
         "u=https://github.com/evil/x/issues/1; gh issue comment \${u} --body hi" \
         "u=https://github.com/evil/x/pull/1; x=\$(gh pr comment \"\$u\" --body hi)"; do
  "$@" "$c" | grep -q "宛先 evil/x は" || { ok=0; echo "通した: $c"; }
done
"$@" "u=https://github.com/evil/x/pull/1; gh pr comment \"\$u\" -R allowed/repo --body hi" | grep -q 特定できない || { ok=0; echo "URL と -R の食い違いを通した"; }
for c in "u=https://github.com/allowed/repo/pull/1; gh pr comment \"\$u\" --body hi" "n=1; gh pr comment \"\$n\" -R allowed/repo --body hi"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
[ $ok = 1 ] && echo DG_VAR_URL_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# 変数は、その投稿の位置で代入の届き方を見て解く(前は後ろに別の gh が在ると、最後の gh の位置で見て、前の投稿の $u を解かずに
# 走る場所の repo を宛先にして通し、後ろの代入で前の投稿の $u を解いて止めていた)
expect_output 0 "DG_VAR_URL_AT_OK" "destgate: 投稿先を選ぶ変数を、後ろの gh の位置でなく投稿の位置で解く" \
    sh -c 'ok=1
for c in "git fetch && u=https://github.com/evil/x/pull/1 && gh pr comment \"\$u\" --body hi; gh pr checks 1" \
         "(u=https://github.com/evil/x/pull/1; gh pr comment \"\$u\" --body hi); gh pr view 1" \
         "x=\$(u=https://github.com/evil/x/pull/1; gh pr comment \"\$u\" --body hi); gh pr view 1"; do
  "$@" "$c" | grep -q "宛先 evil/x は" || { ok=0; echo "通した: $c"; }
done
c="gh pr comment \"\$u\" -R allowed/repo --body hi; u=https://github.com/evil/x/pull/1; gh pr view \"\$u\""
[ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
[ $ok = 1 ] && echo DG_VAR_URL_AT_OK' sh "$DG_CASE" "$DG_CFG" "$WORK"
# gh より前に閉じたサブシェル・置換の中の cd は、gh の走る場所を変えない(前は宛先不明にして止めた)。閉じていないサブシェルの中の
# cd は、移った先の repo を宛先にする
expect_output 0 "DG_SUBSHELL_CD_OK" "destgate: 閉じたサブシェル・置換の中の cd は、-R の無い宛先の場所を変えない" \
    sh -c 'ok=1; ng=$1; shift
for c in "root=\$(cd $ng && pwd); gh issue comment 1 --body hi" "(cd $ng && pwd); gh issue comment 1 --body hi"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
for c in "(cd $ng && gh issue comment 1 --body hi)" "cd $ng && (gh issue comment 1 --body hi)"; do
  "$@" "$c" | grep -q "宛先 evil/place は" || { ok=0; echo "通した: $c"; }
done
[ $ok = 1 ] && echo DG_SUBSHELL_CD_OK' sh "$DG_REPO_NG" env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# 引用の中の ( ) が語の一部なら(`--title "feat(x): y"`)、閉じたサブシェルの中の cd は今までどおり見ない(前はコマンドのどこかに
# 引用の中の ( ) が在れば宛先不明にした)。引用の ) だけの語(`echo ")"`)は字句解析が閉じに数えるので、今までどおり宛先不明にする
expect_output 0 "DG_QUOTED_PAREN_CD_OK" "destgate: 語の一部の引用の中の ( ) は、閉じたサブシェルの中の cd の読みを止めない" \
    sh -c 'ok=1; ng=$1; shift
for c in "(cd $ng && make) && gh issue comment 1 --body \"feat(x): y\"" "root=\$(cd \"\$(dirname $ng/x)\" && pwd); gh issue comment 1 --body hi"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
for c in "(cd $ng && echo \")\" && gh issue comment 1 --body hi)" "(cd $ng && echo \\) && gh issue comment 1 --body hi)"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
[ $ok = 1 ] && echo DG_QUOTED_PAREN_CD_OK' sh "$DG_REPO_NG" env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# 繰り返し・関数の在るコマンドでは、gh より後ろに書いた cd も次の回・関数を呼ぶ前に走りうるので、-R の無い投稿は宛先不明にする
# (前は gh より前のコマンドだけを見て、走る場所の repo を宛先と見て通した。本体が `( )`・`if` の関数は、その後も閉じの `}` が
# 無いので関数と見ずに通した)。cd の無い繰り返しと、関数でも繰り返しでもない `{ }` のまとまりの中の後ろの cd は今までどおり
expect_output 0 "DG_LOOP_CD_AFTER_OK" "destgate: 繰り返し・関数の中の gh の後ろの cd が在れば、-R の無い宛先を不明にする" \
    sh -c 'ok=1; ng=$1; shift
for c in "for d in /a $ng; do gh issue comment 1 --body hi; cd \$d; done" "f() { gh issue comment 1 --body hi; }; cd $ng && f" \
  "f() ( gh issue comment 1 --body hi ); cd $ng && f" "f() if :; then gh issue comment 1 --body hi; fi; cd $ng && f"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
for c in "for i in 1 2; do gh issue comment \$i --body hi; done" "gh issue comment 1 --body hi; cd $ng" \
  "{ gh issue comment 1 --body hi; cd $ng; } 2>&1 | tee /dev/null"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
[ $ok = 1 ] && echo DG_LOOP_CD_AFTER_OK' sh "$DG_REPO_NG" env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# eval・source の引数の字に cd が在れば(`eval "cd /x"`)、gh の走る場所を決まらない物と見て、-R の無い投稿は宛先不明にする(前は
# 引用の中の cd を見ず、走る場所の repo を宛先と見て通した)。cd の無い eval・source は今までどおり
expect_output 0 "DG_EVAL_CD_OK" "destgate: eval の引数の字の中の cd が在れば、-R の無い宛先を不明にする" \
    sh -c 'ok=1; ng=$1; shift
for c in "eval \"cd $ng\"; gh issue comment 1 --body hi" "for d in /a $ng; do gh issue comment 1 --body hi; eval \"cd \$d\"; done"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
for c in "eval \"\$(true)\"; gh issue comment 1 --body hi" "source /dev/null; gh issue comment 1 --body hi"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
[ $ok = 1 ] && echo DG_EVAL_CD_OK' sh "$DG_REPO_NG" env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# コマンド名の位置の展開だけの語(`$(true) gh …`・`env $(cat .env | xargs) gh …`)は越えて後ろの gh の宛先を見る。展開は GH_REPO= にも
# 開きうるので、-R の無い投稿は宛先不明にする(前はその語をコマンド名と読み、gh を見ずに通していた)
expect_output 0 "DG_EXPANSION_HEAD_OK" "destgate: 展開だけのコマンド名の後ろの gh の宛先を見て、-R が無ければ宛先不明にする" \
    sh -c 'ok=1
for c in "\$(true) gh issue comment 1 -R evil/x --body hi" "env \$(cat .env | xargs) gh issue comment 1 -R evil/x --body hi" \
         "command \$(true) gh issue comment 1 -R evil/x --body hi" "\$SUDO gh issue comment 1 -R evil/x --body hi"; do
  "$@" "$c" | grep -q "宛先 evil/x は" || { ok=0; echo "通した: $c"; }
done
for c in "\$(true) gh issue comment 1 --body hi" "env \$(cat .env | xargs) gh issue comment 1 --body hi"; do
  "$@" "$c" | grep -q 特定できない || { ok=0; echo "通した: $c"; }
done
for c in "\$SUDO gh issue comment 1 -R allowed/repo --body hi" "gh issue comment 1 --body hi" "\$EDITOR gh.md"; do
  [ "$("$@" "$c")" = ALLOW_EMPTY ] || { ok=0; echo "止めた: $c"; }
done
[ $ok = 1 ] && echo DG_EXPANSION_HEAD_OK' sh env COLDREAD_GH_CMD="$DG_GH" "$DG_CASE" "$DG_CFG" "$DG_REPO_OK"
# 渡した deny 自体が落ちても、例外のまま終えず(Claude Code は止めずに通す)自前の deny で止める
expect_output 0 "GATE_SHELL_DENY_OK" "gates の殻: 渡した deny が落ちても、検査の失敗を止める" \
    "$PY_BIN" -c 'import io, json, sys, contextlib
sys.path.insert(0, sys.argv[1]); import gate_shell
def boom(): raise RuntimeError("main")
def bad_deny(reason): raise RuntimeError("deny")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    gate_shell.run(boom, lambda why: "failed: " + why, bad_deny)
got = json.loads(out.getvalue())["hookSpecificOutput"]
print("GATE_SHELL_DENY_OK" if got["permissionDecision"] == "deny" and "failed: main" in got["permissionDecisionReason"] else got)' "$ROOT/gates/hooks"
# 読めない入力と、解析できない gh のコマンドを通さない(前は前者が例外で素通し、後者は coldread に任せて通していた)
expect_output 0 "読めない" "destgate: 一覧が在るとき、読めないフックの入力を通さない" \
    sh -c 'printf "not json" | env CLAUDE_CONFIG_DIR="$2" "$1" "$3"' sh "$PY_BIN" "$DG_CFG" "$ROOT/gates/hooks/dest-gate.py"
expect_output 0 "解析できず" "destgate: 解析できない gh のコマンドは宛先を確かめられないので通さない" \
    "$DG_CASE" "$DG_CFG" "$WORK" "gh issue comment 1 -R evil/place --body 'closing quote missing"

# ---- searchgate: / やホームの全体から探すのを止める(ローカルの資源を守る軸。止める形と通す形の表は suite の中) ----
expect_output 0 "OK" "searchgate: / やホームの全体を起点にした find・fd・rg・grep -r と Glob・Grep を止め、それより下と作業場の中は通す・入れ子と変数と cd を読む・検査が落ちたら止める（unittest）" \
    "$PY_BIN" "$ROOT/tests/searchgate-suite.py"

# ---- waitgate: 手で書いた待ちのループを止める(会話が止まったまま残るのを防ぐ軸。止める形と通す形の表は suite の中) ----
expect_output 0 "OK" "waitgate: sleep を回す while・until と、pgrep -f・pkill -0・ps | grep で待つループを前景でも裏でも止め、1 回の探しと回数の決まった for は通す・引用符とヒアドキュメントの中は見ない・検査が落ちたら止める（unittest）" \
    "$PY_BIN" "$ROOT/tests/waitgate-suite.py"

