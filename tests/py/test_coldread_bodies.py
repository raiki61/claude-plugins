"""投稿の初見読みのゲートが、コマンドの外に在る本文（ファイル・変数・ヒアドキュメント）を、gh が読むとおりに読むか。

方針は「出来る限りフックで止める。本文が読めない形は止める。読める形は止めずに読む」。2026-10-16 に記録と会話の記録を突き合わせて見つけた
取りこぼしの穴から始めた表（BODIES）で、1 行がコマンド 1 本と求める答え（作りは gate_hook.py）。«FILES» は、fixture の files が作る置き場。
"""
import os
import pathlib
import stat

import pytest
from gate_hook import BODY, PAD, Case, Desk, fill, judge, reads, refused, shell_path, silent, stops

BODIES = [
    # 1. 400 字未満のコマンドを解析の前に通していた。本文ファイル・変数を運ぶ短いコマンドが読まれずに出ていた
    reads("400 字未満のコマンドでも、--body-file の実ファイルを読んで読み役に渡す", "gh issue comment 1 --body-file «FILES»/body.md", "MARK_FILE"),
    refused("400 字未満のコマンドでも、変数で渡す本文は止める", 'gh issue comment 1 --body "$MSG"'),
    # 短いコマンドも解析するので、投稿しない短い gh(--version・--help)を「サブコマンドを特定できない」で止めない
    silent("gh --version は止めない", "gh --version"),
    silent("--help の付いた gh は本文旗が在っても投稿しないので止めない", "gh pr --help && gh issue comment 1 --help --body-file /no/such.md"),
    # 2. review の JSON で .body が在ると comments[].body を見ていなかった
    reads("review の JSON は .body が空でも comments[].body を読ませる",
         """gh api repos/o/r/pulls/9/reviews --input - <<'EOF'
{"body": "", "event": "COMMENT", "comments": [{"path": "a.py", "line": 1, "body": "MARK_C «LONG»"}]}
EOF""", "MARK_C"),
    reads("review の JSON は長い .body と並ぶ comments[].body も読ませる(最長の 1 本で落とさない)",
         """gh api repos/o/r/pulls/9/reviews --input - <<'EOF'
{"body": "«LONG» «PAD»", "event": "COMMENT", "comments": [{"path": "a.py", "line": 1, "body": "MARK_C は短い"}]}
EOF""", "MARK_C"),
    # 3. 本文がファイルに在る形は止めて書き直させていた(往復 124 回)。フックが自分で読む
    reads("gh api -F body=@<絶対パス> はファイルを読んで読み役に渡す", "gh api repos/o/r/issues/1/comments -F body=@«FILES»/body.md", "MARK_FILE"),
    reads("gh api --input <絶対パス> は JSON を読んで .body を読み役に渡す", "gh api repos/o/r/issues/1/comments --input «FILES»/payload.json", "MARK_FILE"),
    reads("gh pr create -F <絶対パス>(--body-file の短縮形)も読む", "gh pr create -t T -F «FILES»/body.md", "MARK_FILE"),
    reads("相対パスはフックの入力の cwd で解いて読む", "gh issue comment 1 --body-file body.md", "MARK_FILE", cwd="«FILES»"),
    refused("cwd の無い相対パスは決まらないので止める", "gh issue comment 1 --body-file body.md"),
    reads("cd <絶対パス> && の後の相対パスは、cd の先で解いて読む", "cd «FILES» && gh issue comment 1 --body-file body.md", "MARK_FILE", cwd="/"),
    refused("cd の後 ; で続く相対パスは、cd の成否で指す先が変わるので止める", "cd «FILES»; gh issue comment 1 --body-file body.md", cwd="/"),
    reads("同じコマンドの中で絶対パスを代入した変数のパスは、静的に解いて読む", 'S=«FILES»/body.md; gh issue comment 1 --body-file "$S"', "MARK_FILE"),
    reads("代入と gh の間に $( … ) が在っても、変数のパスを解いて読む", 'S=«FILES»; N=$(wc -c < "$S/body.md"); gh issue comment 1 --body-file "$S/body.md"', "MARK_FILE"),
    refused("サブシェルの中の代入は gh に届かないので止める", '( S=«FILES» ); gh issue comment 1 --body-file "$S/body.md"'),
    refused("パイプの中の代入は gh に届かないので止める", 'S=«FILES» | true; gh issue comment 1 --body-file "$S/body.md"'),
    reads("ホームの下を ~/ で書いたパスは HOME で解いて読む", "gh issue comment 1 --body-file ~/body.md", "MARK_FILE", env=(("HOME", "«FILES»"),)),
    refused("解けない変数のパスは止める", 'gh issue comment 1 --body-file "$NOPE"'),
    # Claude Code が Bash のツールとフックに同じ値で渡す変数(CLAUDE_JOB_DIR など)は、フックの環境の値で解く(タスク 8cac6e)。
    # コマンドの中で入れ直す名前・絶対パスでない値は解かない
    reads("$CLAUDE_JOB_DIR で始まるパスは、フックの環境の値で解いて読む", 'gh issue comment 1 --body-file "$CLAUDE_JOB_DIR/body.md"', "MARK_FILE", env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    reads("F=$CLAUDE_JOB_DIR/… と代入した変数のパスも、フックの環境の値で解いて読む",
         'F=$CLAUDE_JOB_DIR/body.md; gh issue comment 1 --body-file "$F"', "MARK_FILE", env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    refused("コマンドの中で read で入れ直す CLAUDE_JOB_DIR は解かずに止める",
         'read CLAUDE_JOB_DIR < /dev/null; gh issue comment 1 --body-file "$CLAUDE_JOB_DIR/body.md"', env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    refused("絶対パスでない CLAUDE_JOB_DIR は解かずに止める", 'gh issue comment 1 --body-file "$CLAUDE_JOB_DIR/body.md"', env=(("CLAUDE_JOB_DIR", "rel"),)),
    refused("フックと同じ値と言えない環境変数(TMPDIR)のパスは止める", 'gh issue comment 1 --body-file "$TMPDIR/body.md"', env=(("TMPDIR", "«FILES»"),)),
    refused("名前の側に変数を持つ export(CLAUDE_JOB_$X=…)が在れば CLAUDE_JOB_DIR を解かずに止める",
         'X=DIR; export CLAUDE_JOB_$X=/evil; gh issue comment 1 --body-file "$CLAUDE_JOB_DIR/body.md"', env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    refused("command eval が在れば CLAUDE_JOB_DIR を解かずに止める",
         'command eval "$(cat /dev/null)"; gh issue comment 1 --body-file "$CLAUDE_JOB_DIR/body.md"', env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    refused(r"\$CLAUDE_JOB_DIR(シェルが字のまま渡す)は解かずに止める", r"gh issue comment 1 --body-file \$CLAUDE_JOB_DIR/body.md", env=(("CLAUDE_JOB_DIR", "«FILES»"),)),
    refused(r"引用で割った名前で HOME を入れ直す(read HO\ME)なら ~/ を解かずに止める", r"read HO\ME < /dev/null; gh issue comment 1 --body-file ~/body.md", env=(("HOME", "«FILES»"),)),
    reads("同じコマンドで cat > f <<EOF と書いてから渡す本文は、ディスクの古い中身でなくヒアドキュメントを読む",
         """cat > «FILES»/w.md <<'EOF'
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/w.md""", "MARK_HD"),
    # 読めなかった訳の合図の字と本文が同じでも、本文は本文として読む(短いので読み手に渡さずに通す)
    *(silent("同じコマンドで書いた本文が %s の 1 語でも、本文ファイルを読めない物として止めない" % word,
             "cat > «FILES»/w.md <<'EOF'\n%s\nEOF\ngh issue comment 1 --body-file «FILES»/w.md" % word)
      for word in ("writer", "path", "expand")),
    refused("同じコマンドの中で別のコマンドが本文ファイルを書き換えうるなら止める", "cp «FILES»/w.md «FILES»/body.md && gh issue comment 1 --body-file «FILES»/body.md"),
    # 名前を引数でなくヒアドキュメントの中に持つ書き手(python3 - <<'EOF' … open(p,'w'))も止める。読むと書き換える前の中身を検査する(タスク 6d61ca)
    refused("ヒアドキュメントの中で本文ファイルの名前を持つ python も書き手に数えて止める",
         """python3 - <<'EOF'
p='«FILES»/body.md'; open(p, 'w').write('new')
EOF
gh issue comment 1 --body-file «FILES»/body.md"""),
    # まだ無いファイルを作るヒアドキュメントは、gh が読めば必ずその中身なので、`mkdir -p d &&` の後でも読む(タスク 8cac6e)。
    # 前から在るファイルは、cat が走らない回に古い中身を gh が読むので止める
    reads("mkdir -p d && cat > d/新しいファイル <<EOF の後に改行で続く gh は、ヒアドキュメントを読む",
         """mkdir -p «FILES»/fresh && cat > «FILES»/fresh/h.md <<'EOF'
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/fresh/h.md""", "MARK_HD"),
    refused("mkdir -p d && cat > d/前から在るファイル <<EOF の後の gh は止める",
         """mkdir -p «FILES» && cat > «FILES»/w.md <<'EOF'
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/w.md"""),
    refused("まだ無いファイルでも、cat の前に名前を引数に持たない書き手が在れば止める",
         """python3 gen.py && cat > «FILES»/fresh/g.md <<'EOF'
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/fresh/g.md"""),
    refused("まだ無いファイルでも、条件の中の cat のヒアドキュメントは読まずに止める",
         """if test -d «FILES»; then cat > «FILES»/fresh/o.md <<'EOF'
MARK_HD «LONG»
EOF
fi
gh issue comment 1 --body-file «FILES»/fresh/o.md"""),
    refused("まだ無いファイルでも、cat の前のコマンドがリダイレクトで書く(リンクを通して書きうる)なら止める",
         """echo x > «FILES»/fresh/link && cat > «FILES»/fresh/r.md <<'EOF'
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/fresh/r.md"""),
    refused("まだ無いファイルでも、cat と gh の間に || が在れば止める",
         """mkdir -p «FILES»/fresh && cat > «FILES»/fresh/p.md <<'EOF' || true
MARK_HD «LONG»
EOF
gh issue comment 1 --body-file «FILES»/fresh/p.md"""),
    reads("gh の後に走る後片付け(&& rm f)は書き手に数えない", "gh issue comment 1 --body-file «FILES»/body.md && rm -f «FILES»/no-such-copy/body.md", "MARK_FILE"),
    refused("UTF-8 でない本文ファイルは止める", "gh issue comment 1 --body-file «FILES»/latin.md", "UTF-8 でない"),
    refused("上限より大きい本文ファイルは止める", "gh issue comment 1 --body-file «FILES»/body.md", "上限より大きい", env=(("COLDREAD_MAX_LEN", "300"),)),
    refused("無い本文ファイルは止める", "gh issue comment 1 --body-file «FILES»/no-such.md", "読めない"),
    # 別の目のレビュー(2026-10-16)が見つけた、読んだ中身と gh が読む中身がずれる形。どれも「読めない」に倒す
    refused("if の条件の cd の後の相対パスは止める(cd が先頭の語でなくても見る)", "if cd «FILES»/b; then gh issue comment 1 --body-file body.md; fi", cwd="«FILES»"),
    # builtin cd も cd と見る(絶対パスへの builtin cd は cd と同じく行き先で解くので、相対の行き先で確かめる)
    refused("builtin cd の後の相対パスも止める", "builtin cd b && gh issue comment 1 --body-file body.md", cwd="«FILES»"),
    refused("|| の先の cd(走るかどうかが決まらない)の後の相対パスは止める", "true || cd «FILES»/b && gh issue comment 1 --body-file body.md", cwd="«FILES»"),
    refused("env -C<dir> の 1 語の形の後の相対パスも止める", "env -C«FILES»/b gh issue comment 1 --body-file body.md", cwd="«FILES»"),
    refused("走るかどうかが決まらない cat > f <<EOF の書き手は、ヒアドキュメントを本文と見なさずに止める",
         """[ -e «FILES»/body.md ] || cat > «FILES»/body.md <<'EOF'
«LONG»
EOF
gh issue comment 1 --body-file «FILES»/body.md"""),
    refused("if の中の cat > f <<EOF は走るとは限らないので、ヒアドキュメントを本文と見なさずに止める",
         """if false; then cat > «FILES»/body.md <<'EOF'
«LONG»
EOF
fi; gh issue comment 1 --body-file «FILES»/body.md"""),
    reads("cat > f <<EOF の後の $(gh …) の中の gh も、ヒアドキュメントを本文として読む",
         """cat > «FILES»/w.md <<'EOF'
MARK_HD «LONG»
EOF
URL=$(gh pr create -t t --body-file «FILES»/w.md)""", "MARK_HD"),
    refused("区切りを引用しないヒアドキュメントの中の $ や ` は展開されるので止める",
         """gh issue comment 1 --body-file - <<EOF
«BODY» $(cat «FILES»/b/body.md) «PAD»
EOF"""),
    refused("+= で書き足す変数の本文は、最初の代入だけで読まずに止める", '''B='«LONG»'; B+=' more'; gh issue comment 1 --body "$B"'''),
    refused("read で入れ直す変数の本文は止める", '''B='«LONG»'; read -r B < «FILES»/b/body.md; gh issue comment 1 --body "$B"'''),
    refused("|| の先の代入は効くかどうかが決まらないので止める", '''true || B='«LONG»'; gh issue comment 1 --body "$B"'''),
    refused('本文の一部に変数が混じる二重引用の本文("See: $B")は止める', 'B="$(cat «FILES»/b/body.md)"; gh issue comment 1 --body "See: $B"'),
    stops("単一引用の中の $ は字のままなので、本文として読ませる", "gh issue comment 1 --body '$HOME は展開されない。«LONG»'"),
    stops("if・while・until の直後の gh もゲートに掛かる", "if gh issue comment 1 --body '«LONG»'; then echo ok; fi"),
    reads("<<EOF(- の無い形)は字下げした区切りの行で終わらない(本文の続きまで読ませる)",
         """gh issue comment 1 --body-file - <<'EOF'
«LONG»
  EOF
MARK_TAIL
EOF""", "MARK_TAIL"),
    refused("繰り返しの中では、gh の後のコマンドも次の gh の前に走るので書き手に数える",
         "for i in 1 2; do gh issue comment 1 --body-file «FILES»/body.md; cp «FILES»/b/body.md «FILES»/body.md; done"),
    # 4. ヒアドキュメントの開始行で、区切りの後ろに同じ行で文字が続く形を見落とし、「別プロセスからの stdin」で誤って止めていた
    stops("区切りの後ろに旗が続くヒアドキュメント(<<'J' -q .html_url)も本文として読む",
         """gh api repos/o/r/issues/1/comments --input - <<'J' -q .html_url
{"body": "«LONG»"}
J"""),
    stops("区切りの後ろにパイプが続くヒアドキュメント(<<'EOF' | tail)も本文として読む",
         """gh issue comment 1 --body-file - <<'EOF' | tail -1
«LONG»
EOF"""),
    reads("1 行に 2 つのヒアドキュメントが在っても、gh に付いた方を本文にする",
         """cat <<'A' > /dev/null; gh issue comment 1 --body-file - <<'B'
MARK_A «PAD»
A
MARK_B «LONG»
B""", "MARK_B"),
    # 5. timeout の前置で gh が見えず素通しだった
    stops("timeout 180 の前置でも gh を見失わない", "timeout 180 gh pr create --title t --body '«LONG»'"),
    stops("timeout の -s・-k の値と長さを読み飛ばしても gh を見失わない", "timeout -s KILL -k 5 2m gh pr create --title t --body '«LONG»'"),
]


@pytest.fixture
def files(tmp_path: pathlib.Path) -> pathlib.Path:
    """本文のファイルの置き場"""
    folder = tmp_path / "files"
    (folder / "b").mkdir(parents=True)
    long = "%s %s" % (BODY, PAD)
    (folder / "body.md").write_text("MARK_FILE %s\n" % long, encoding="utf-8")
    (folder / "payload.json").write_text('{"body": "MARK_FILE %s"}\n' % long, encoding="utf-8")
    (folder / "w.md").write_text("MARK_OLD %s\n" % long, encoding="utf-8")
    (folder / "b" / "body.md").write_text("MARK_OTHER %s\n" % long, encoding="utf-8")
    (folder / "latin.md").write_bytes(b"\xff\xfe not utf-8 %s\n" % PAD.encode("ascii"))
    return folder


@pytest.mark.parametrize("case", BODIES, ids=lambda case: case.was)
def test_body(case: Case, desk: Desk, files: pathlib.Path) -> None:
    shell = {"FILES": shell_path(files)}
    native = {"FILES": str(files)}   # フックの環境と入力の cwd は、Git Bash が起動した子に渡す形（元の形）
    env = [(name, fill(value, native)) for name, value in case.env]
    judge(case, desk.post(fill(case.command, shell), case.reader, cwd=fill(case.cwd, native), env=env))


def test_a_fifo_is_not_waited_for(desk: Desk, files: pathlib.Path) -> None:
    """FIFO の本文ファイルは待たずに止める

    FIFO は書き手を待ってフックを止める（止まるとフックの時間切れで、無検査で通る）。Windows の Git Bash の mkfifo が作る物は、ネイティブの
    Python からは FIFO に見えない（run 38840103784 で実測。gh もネイティブなので待たされない）"""
    if not hasattr(os, "mkfifo"):
        pytest.skip("SKIP fifo: この OS の Python は FIFO を作れない")
    os.mkfifo(files / "fifo.md")
    assert stat.S_ISFIFO(os.stat(files / "fifo.md").st_mode)
    judge(refused("FIFO", "", "通常のファイルでない"), desk.post("gh issue comment 1 --body-file %s/fifo.md" % files))
