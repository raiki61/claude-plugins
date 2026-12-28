"""投稿の前のゲートの、コマンドを読む決まりの試験の部品: コマンドの頭と gh の走る場所: プロセス置換・gh の別名・gist のファイルと旗・-h の読み・time と function・展開だけの語・
呼び出しごとの変数の解き方・サブシェルと繰り返しと関数と eval の中の cd・${ } の中の置換・飛ばしの印の検査が落ちたとき。"""
import json
import os
import subprocess
import sys
from typing import NoReturn

import child_cpu

from coldread_rules_fixtures import BODY, check, g, GATE, posting_bodies, put, rule, run_main, sh_path, WORK
from typed_fakes import swap
import coldread_postnotes   # 上の部品が、試すゲートの隣の置き場を sys.path に足した後に読む



# リダイレクトの行き先のプロセス置換(`< <(…)`・`> >(…)`)の中は別のコマンドとして読む(前は `<(` ごと読み飛ばして中の語を
# 外のコマンドの引数にし、`cat < <(gh pr comment 1 --body-file x.md)` の gh を見落として通した)。--body-file <(…) と、
# 標準入力をプロセス置換から渡す形は今までどおり止める
@rule
def process_substitution_after_redirect_is_a_command() -> None:
    put("x.md", BODY)
    for cmd in ("cat < <(gh pr comment 1 --body-file x.md)", "cat < <(gh pr comment 1 --body '%s')" % BODY):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "プロセス置換の中の gh を読まなかった: %r → %r %r" % (cmd[:60], cands, blk))
    for cmd in ("gh pr comment 1 --body-file <(cat x.md)", "gh pr comment 1 --body-file - < <(cat x.md)",
                "echo x > >(gh pr comment 1 --body-file -)"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "プロセス置換の本文を通した: %r → %r %r" % (cmd, cands, parsed))
    # 中のコマンドは、外のコマンドの前にサブシェルとして差し込む(unquoted_substitutions_stay_one_word の決まりを守る直しの後。前は shlex が `<(` を区切りに割った)。閉じる所を
    # 言い切れずに割ったとき(tokenize の words を偽にした形)も、中の語を外のコマンドの引数にしない
    line = "mapfile -t a < <(cd src && ls); gh pr view 1"
    for cmds, redirect in ((g.with_substitutions(g.split_commands(g.tokenize(line)), [], 0)[0], "<(cd src && ls)"),
                           (g.split_commands(g.tokenize(line, words=False)), "<(")):
        got = sorted([c.args, c.depth] for c in cmds)
        mapfile = [c for c in cmds if c.args[:1] == ["mapfile"]]
        check(got == [[["cd", "src"], 1], [["gh", "pr", "view", "1"], 0], [["ls"], 1], [["mapfile", "-t", "a"], 0]]
              and mapfile[0].redirects == [("<", redirect)],
              "プロセス置換の中を外のコマンドに繋いだ: %r" % [(c.args, c.redirects, c.depth) for c in cmds])



# gh に組み込みのサブコマンドの別名(`pr new`・`issue new`・`release new`・`gist new`・`ls`・`pr co`)は本当の名前と同じに読む
# (前は短い本文の旗 -b・-n・-F を本文と見ず、`gh gist new a.md` も投稿と見ずに通した)。新しい PR の題も別名の後ろから読む
@rule
def gh_builtin_aliases_read_as_real_names() -> None:
    put("a.md", BODY)
    pairs = (("gh pr new -t T -b '%s'", "gh pr create -t T -b '%s'"), ("gh issue new -t T -b '%s'", "gh issue create -t T -b '%s'"),
             ("gh release new v1 -n '%s'", "gh release create v1 -n '%s'"), ("gh pr new -F a.md", "gh pr create -F a.md"),
             ("gh issue new -F a.md", "gh issue create -F a.md"), ("gh release new v1 -F a.md", "gh release create v1 -F a.md"),
             ("gh gist new a.md", "gh gist create a.md"), ("gh gist new - <<'E'\n%s\nE", "gh gist create - <<'E'\n%s\nE"),
             ("gh -R o/r issue new -b '%s'", "gh -R o/r issue create -b '%s'"))
    for alias, real in pairs:
        got = [posting_bodies(c % BODY if "%s" in c else c, WORK) for c in (alias, real)]
        check(got[0] == got[1] and (got[0][0] or got[0][1]), "別名を本当の名前と違えて読んだ: %r → %r / %r" % (alias, got[0], got[1]))
    for words, subcommand in ((["pr", "new"], ("pr", "create")), (["pr", "ls"], ("pr", "list")), (["pr", "co", "3"], ("pr", "checkout")),
                        (["gist", "ls"], ("gist", "list")), (["repo", "new", "x"], ("repo", "create")), (["-R", "o/r", "run", "ls"], ("run", "list")),
                        (["api", "new"], ("api", "new"))):
        check(g.subcommand(words) == subcommand, "別名を本当の名前に直さなかった: %r → %r" % (words, g.subcommand(words)))
    check(g.create_flags(["pr", "new", "-t", "TITLE_MARK"], ("pr", "create")).title == "TITLE_MARK",
          "別名の新しい PR の題を読まなかった")
    cands, blk, parsed = posting_bodies("echo 1 | xargs -I{} gh pr co {}", WORK)
    check(parsed and not cands and not blk, "別名の pr co を xargs で止めた: %r" % blk)



# gh gist create はファイルの名前が無ければ標準入力を読む(- と同じ)ので、名前の無い形は - と同じに読む(パイプ・< ・<<< の標準入力は
# 止め、ヒアドキュメントは読む)。名前が在れば - の無い限り標準入力を読まないので、ヒアドキュメントを名前の代わりに読まない
@rule
def gist_create_without_names_reads_stdin() -> None:
    for cmd in ("cat a.md | gh gist create", "cat <<'E' | gh gist create -f notes.md -d desc\n%s\nE" % BODY, "gh gist create < a.md",
                "gh gist create <<< '%s'" % BODY, "gh gist create -d '%s'" % BODY, "gh gist new -p < a.md",
                "gh gist create zz-no-such.md <<'E'\nshort\nE"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "gh gist create の標準入力か名前のファイルを読まずに通した: %r → %r %r" % (cmd[:60], cands, parsed))
    for cmd in ("gh gist create <<'E'\n%s\nE", "gh gist create -f notes.md -d desc <<'E'\n%s\nE", "gh gist create - <<'E'\n%s\nE"):
        cands, blk, parsed = posting_bodies(cmd % BODY, WORK)
        check(parsed and cands == [BODY] and not blk, "gh gist create のヒアドキュメントを読まなかった: %r → %r %r" % (cmd, cands, blk))



# gh gist create・edit のローカルのファイルは、--body-file のファイルと同じ読み方で読む(前は読まずに一律に止め、gh の help の例の
# `gh gist edit <id> -f a.md a.md`・`gh gist edit <id> --add new.md`・`gh gist create a.md -d …` まで止めた)。読めないファイル・
# glob のままの名前・同じコマンドの中で書き換えうるファイルは、--body-file と同じく止める
@rule
def gist_local_files_are_read_like_body_files() -> None:
    for name in ("a.md", "b.md", "-"):
        put(name, BODY)
    for cmd in ("gh gist create a.md -d desc", "gh gist create -p a.md", "gh gist new --public a.md", "gh gist edit abc -f a.md a.md",
                "gh gist edit abc --add a.md", "gh gist edit abc --add=a.md", "gh gist edit abc -a - ", "gh gist edit abc -f x.md -- a.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "gh gist のローカルのファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    cands, blk, parsed = posting_bodies("gh gist create a.md b.md - <<'E'\n%s\nE" % BODY, WORK)
    check(parsed and cands == [BODY] * 3 and not blk, "gh gist create の名前のファイルとヒアドキュメントを全部読まなかった: %r" % blk)
    for cmd in ("gh gist create a.md zz-no-such.md", "gh gist create '*.md'", "echo x > a.md && gh gist create a.md",
                "gh gist edit abc -a zz-no-such.md", "gh gist edit abc -f a.md zz-no-such.md", "gh gist create ."):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "読めない gh gist のファイルを通した: %r → %r %r" % (cmd, cands, parsed))



# 値を取る旗の直後の -h・--help・--version は旗の値で、gh は案内を出さずに投稿する(前は `gh gist create -d -h a.md` を案内と見て、
# a.md を読まずに通した)。値を取る旗の直後でなければ、今までどおり案内と見て通す
@rule
def help_after_a_value_flag_is_a_value() -> None:
    put("a.md", BODY)
    for cmd in ("gh gist create -d -h a.md", "gh gist new --desc --help a.md", "gh pr create --title -h -F a.md",
                "gh issue comment 1 -b --version -F a.md", "gh -R --help pr comment 1 -F a.md",
                "gh api repos/o/r/issues/1/comments --jq -h -F body=@a.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and BODY in cands, "旗の値の -h を案内と見て本文を読まなかった: %r → %r %r" % (cmd, cands, blk))
    for cmd in ("gh pr comment -h", "gh pr comment 1 --body-file a.md --help", "gh gist create -d desc -h a.md", "gh --version",
                "gh pr -h", "gh gist create -p -h"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "案内を出すだけの gh を読んだか止めた: %r → %r %r" % (cmd, cands, blk))



# `time`(予約語)の後ろの `{`・`!`・if などと、`function 名前` の後ろの `{` は、コマンドの頭として読む(前はどれも `time`・
# `function` の引数と読み、`time { gh pr comment 1 --body-file x.md; }`・`function f { gh …; }; f` の本文を読まなかった)。
# 宛先のゲート(destgate)も同じ analyze の calls を見るので、gh の宛先を見る。予約語でない所の `time`・`function` は今までどおり
@rule
def time_and_function_bodies_start_commands() -> None:
    os.makedirs(os.path.join(WORK, "sub"), exist_ok=True)
    other = BODY + "(sub)"
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), other)):
        put(name, text)
    post = "gh pr comment 1 --body-file x.md"
    for cmd, want in (("function f { %s; }; f", BODY), ("time { %s; }", BODY), ("time ! %s", BODY), ("time -p { %s; }", BODY),
                      ("time -- { %s; }", BODY), ("time -p -- ! %s", BODY), ("time function f { %s; }", BODY),
                      ("time if true; then %s; fi", BODY), ("cd " + sh_path("sub") + " && time { %s; }", other)):
        cands, blk, parsed = posting_bodies(cmd % post, WORK)
        check(parsed and cands == [want] and not blk, "time・function の後ろの gh の本文を読まなかった: %r → %r %r" % (cmd, cands, blk))
    # `function f { … }` の中の cd は、`f() { … }` の中の cd と同じに読む
    for body in ("cd " + sh_path("sub"), "cd sub", "true"):
        got = [posting_bodies(form % (body, post), WORK) for form in ("function f { %s; }; f; %s", "f() { %s; }; f; %s")]
        check(got[0] == got[1], "function f { %s; } を f() と違えて読んだ: %r" % (body, got))
    calls = g.analyze("time { gh issue comment 1 -R o/r --body-file x.md; }", WORK).calls
    check([c[0] for c in calls] == [("issue", "comment")], "time の後ろの gh を宛先のゲートに渡さなかった: %r" % calls)
    for cmd in ("echo time { %s; }", "echo function f { %s; }"):
        cands, blk, parsed = posting_bodies(cmd % post, WORK)
        check(parsed and not cands and not blk, "予約語でない time・function の後ろを gh と読んだ: %r → %r %r" % (cmd, cands, blk))



# 引用の外の $( )・$(( ))・<( )・>( ) は、`"$( )"` と同じく 1 つの語に留める(前は shlex が ( を区切りと読み、閉じの ) の後ろの語を
# 別のコマンドに割って、`gh pr comment $(cat n.txt) --body-file x.md` の本文の旗を落として通した)。中のコマンドは今までどおり読み、
# 外の前の cd・代入・書き込みも中に届く
@rule
def unquoted_substitutions_stay_one_word() -> None:
    os.makedirs(os.path.join(WORK, "sub"), exist_ok=True)
    other = BODY + "(sub)"
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), other), ("n.txt", "1")):
        put(name, text)
    for cmd in ("gh pr comment $(cat n.txt) --body-file x.md", "gh pr comment $(gh pr view --json number -q .number) --body-file x.md",
                "gh issue comment $(cat n.txt) --body '%s'" % BODY, "gh pr review $(cat n.txt) --request-changes -b '%s'" % BODY,
                "gh pr comment 1 < <(echo y) --body-file x.md", "gh issue create -t T < <(true) -F x.md",
                "gh pr comment a$(cat n.txt)c --body-file x.md", "gh pr comment $(echo $(cat n.txt)) --body-file x.md",
                "gh pr comment $(( (1+2) )) --body-file x.md", "gh pr comment $((1+1)) --body-file x.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "引用の外の置換の後ろの本文を読まなかった: %r → %r %r" % (cmd[:70], cands, blk))
    # 中の gh は、外の前の cd・代入の後で走る所として読み、書き換えうる本文ファイルは止める
    for cmd, want in (("x=$(gh pr comment 1 --body-file x.md)", BODY), ("cd %s && x=$(gh pr comment 1 --body-file x.md)" % sh_path("sub"), other),
                      ("B=x.md; x=$(gh pr comment 1 --body-file $B)", BODY), ("GH_TOKEN=$(gh auth token) gh issue comment 1 --body-file x.md", BODY),
                      ("echo $(gh pr comment 1 --body-file x.md) done", BODY), ("cat < <(gh pr comment 1 --body-file x.md)", BODY),
                      ("x=$(find . -exec basename {} \\;) && gh pr comment 1 --body-file x.md", BODY)):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [want] and not blk, "置換の中の gh の本文を外の文脈で読まなかった: %r → %r %r" % (cmd[:70], cands, blk))
    for cmd in ("echo hi > x.md; x=$(gh pr comment 1 --body-file x.md)", "x=$(cd sub; gh pr comment 1 --body-file x.md)",
                "gh pr comment 1 --body-file <(cat x.md)"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "置換の中の読めない本文ファイルを通した: %r → %r %r" % (cmd, cands, parsed))
    # 外の gh の語は置換を含む 1 語で、後ろの -R も同じ gh の語(宛先のゲートが見る)
    calls = g.analyze("gh issue comment $(cat n.txt) -R evil/x --body hi", WORK).calls
    check(len(calls) == 1 and calls[0][1][-4:] == ["-R", "evil/x", "--body", "hi"] and calls[0][1][2] == "$(cat n.txt)",
          "置換の後ろの -R を同じ gh の語と読まなかった: %r" % calls)



# gh gist の束ねた短い旗(`-pf s.md`・`-wd 説明`)は、gh(pflag)と同じく 1 字ずつ読み、値を取る字(-f・-d など)は語の残りか次の語を
# 値に取る(前は語の頭の 2 字だけを見て、`cat a.md | gh gist create -pf s.md` の s.md を投稿するファイルと読み、gh が出す標準入力を
# 読まずに通した。`gh gist create -pd 説明 a.md` は 説明 をファイルと読んで止めた)
@rule
def bundled_gist_flags_are_read_per_letter() -> None:
    for name, text in (("a.md", BODY), ("s.md", "short")):
        put(name, text)
    for cmd in ("cat a.md | gh gist create -pf s.md", "cat a.md | gh gist create -wf s.md", "cat a.md | gh gist new -pwf s.md",
                "cat a.md | gh gist create -pd s.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "束ねた旗の値を投稿するファイルと読み、標準入力を読まずに通した: %r → %r %r" % (cmd, cands, parsed))
    for cmd in ("gh gist create -pd 'my desc' a.md", "gh gist create -wd desc a.md", "gh gist create -dp a.md", "gh gist create -pfs.md a.md",
                "gh gist create -pd=desc a.md", "gh gist edit abc -fs.md a.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "束ねた旗の後ろの gh gist のファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))



# -h・--help・--version の直前が = の無い旗(`-x`・`--xx`)なら、値を取らないと確かめた旗(--draft・gh gist create -p など)で
# ない限り、その旗の値と見て案内と見ない(前は値を取る旗の表で引き、表に無い --target・--add-label の直後の -h を案内と見て、
# 本文を読まずに通した)
@rule
def help_after_an_unknown_flag_is_a_value() -> None:
    put("a.md", BODY)
    for cmd in ("gh release create v1 --target -h --notes '%s'" % BODY, "gh pr edit 1 --add-label -h --body-file a.md",
                "gh issue edit 1 --milestone --help --body-file a.md", "gh pr create --base -h --head x -F a.md",
                "gh issue create -l -h -t T -F a.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and BODY in cands, "表に無い値を取る旗の直後の -h を案内と見て本文を読まなかった: %r → %r %r" % (cmd[:60], cands, blk))
    for cmd in ("gh -h", "gh pr -h", "gh pr comment -h", "gh pr comment --help", "gh pr comment 1 --body-file a.md -h",
                "gh pr create --draft -h", "gh issue comment 1 --web --help", "gh gist create -w -h", "gh pr comment --body=x -h"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "案内を出すだけの gh を止めた: %r → %r %r" % (cmd, cands, blk))



# コマンド名の位置の展開だけの語(`env $(cat .env | xargs) gh …`・`$(true) gh …`・`$SUDO gh …`)は、空にも代入にも開きうるので
# 越えて後ろの gh を読む(前はその語をコマンド名と読み、gh を引数と見て、本文も宛先も見ずに通した)。展開は env -C・GH_REPO= にも
# 開きうるので、gh が走る場所は読めない物とする(相対のパスの本文ファイルは止め、-R の無い宛先は宛先のゲートが不明と見る)。
# 旗の値の展開(`sudo -u $USER gh …`)と、gh でないコマンドの頭の展開(`$EDITOR x.md`)は今までどおり
@rule
def expansion_only_command_names_are_skipped() -> None:
    put("x.md", BODY)
    path = sh_path("x.md")
    for head in ("env $(cat .env | xargs)", "env -i $(cat .env)", "command $(true)", "$(true)", "$SUDO", "${SUDO}", '"$(which env)"',
                 "`true`", "$(true) $(true)", "X=1 $(true)"):
        cmd = "%s gh pr comment 1 --body-file %s" % (head, path)
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "展開だけのコマンド名の後ろの gh の本文を読まなかった: %r → %r %r" % (cmd, cands, blk))
        cmd = "%s gh pr comment 1 --body-file x.md" % head
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "展開が走る場所を変えうるのに相対のパスの本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))
    calls = g.analyze("$(true) gh pr comment 1 -R evil/x -b hi", WORK).calls
    check([c[0] for c in calls] == [("pr", "comment")] and calls[0][4] is None,
          "展開だけのコマンド名の後ろの gh を宛先のゲートに渡さなかったか、走る場所を読めると見た: %r" % calls)
    calls = g.analyze("find . -name x.md -exec $X gh pr comment 1 -R evil/x -b hi \\;", WORK).calls
    check([c[0] for c in calls] == [("pr", "comment")], "find -exec の後ろの展開を越えなかった: %r" % calls)
    for cmd in ("sudo -u $USER gh pr comment 1 --body-file x.md", "timeout $T gh pr comment 1 --body-file x.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "旗の値の展開で走る場所を読めないと見た: %r → %r %r" % (cmd, cands, blk))
    for cmd in ("$EDITOR x.md", '"$(which python3)" x.py --body-file x.md', "$(echo ls) gh.md", '"$(which gh)" pr comment 1 --body-file x.md'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "gh を走らせないコマンドを読んだか止めた: %r → %r %r" % (cmd, cands, blk))



# 宛先のゲート(destgate)に渡す、呼び出しごとの変数の解き方(Analysis.resolvers)は、その呼び出しの位置で代入の届き方を見る
# (前は全部の呼び出しが 1 つの BodyFiles を最後の gh の位置のまま使い、`u=<URL> && gh pr comment "$u" …; gh pr checks 1` の $u を
# 解かずに走る場所の repo を宛先にして通し、`gh pr comment "$u" …; u=<URL>; gh pr view "$u"` は後ろの代入で解いて止めていた)
@rule
def resolvers_follow_each_call_position() -> None:
    url = "https://github.com/evil/x/pull/1"
    for cmd in ('git fetch && u=%s && gh pr comment "$u" -b hi; gh pr checks 1', '(u=%s; gh pr comment "$u" -b hi); gh pr view 1',
                'x=$(u=%s; gh pr comment "$u" -b hi); gh pr view 1', 'u=%s; gh pr comment "$u" -b hi; gh pr view 2; gh pr view 3'):
        a = g.analyze(cmd % url, WORK)
        n = [c[0] for c in a.calls].index(("pr", "comment"))
        got = a.resolvers[n](a.calls[n][1][2])
        check(got == url, "投稿先の変数を投稿の位置で解かなかった: %r → %r" % (cmd, got))
    a = g.analyze('gh pr comment "$u" -b hi; u=%s; gh pr view "$u"' % url, WORK)
    got = [r(c[1][2]) for r, c in zip(a.resolvers, a.calls)]
    check(got == [None, url], "後ろの代入で前の gh の変数を解いた: %r" % got)



# gh より前に閉じたサブシェル・置換の中の cd(`root=$(cd /abs && pwd); gh …`・`(cd /abs && make); gh …`)は、gh の走る場所を
# 変えないので見ない(前は届き方を読めない cd と見て、本文ファイルの相対のパスを決まらない物として止めた)。まだ閉じていない
# サブシェルの中の cd(`(cd /abs && gh …)`)は今までどおり効き、引用の中の ( ) や case の型の ) が在れば今までどおり止める側に倒す
@rule
def cd_in_closed_subshells_does_not_move_gh() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    other = BODY + "(sub)"
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), other)):
        put(name, text)
    post = "gh pr comment 1 --body-file x.md"
    for cmd, want in (("x=$(cd %s && pwd); %s", BODY), ("(cd %s && pwd); %s", BODY), ("x=$(cd %s) && %s", BODY),
                      ("(pushd %s); %s", BODY), ("f() ( cd %s ); f; %s", BODY), ("(cd %s && gh pr comment 1 --body-file x.md)", other),
                      ("cd %s && (gh pr comment 1 --body-file x.md)", other), ("cd %s && (cd / && pwd) && %s", other),
                      ("(cd %s && (cd /; pwd) && gh pr comment 1 --body-file x.md)", other), ('cd %s && echo ")" && %s', other)):
        cmd = cmd % ((sub, post) if cmd.count("%s") == 2 else (sub,))
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [want] and not blk, "閉じたサブシェルの中の cd を gh の走る場所と読んだ: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze("root=$(cd %s && pwd); gh pr comment 1 -b hi" % sub, WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [WORK], "閉じた置換の中の cd で宛先の場所を見失った: %r" % calls)
    for cmd in ('echo "("; cd %s; echo ")"; %s', "case $x in a) cd %s;; b) pwd;; esac; %s", "f() { cd %s; }; f; %s"):
        cmd = cmd % ((sub, post) if cmd.count("%s") == 2 else (sub,))
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "閉じたと言い切れない括弧の中の cd を見ずに本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))



# コマンド名の位置の語が展開だけかを見るのに、語の長さに対して線形の時間で済む(前は 1 本の正規表現の `\$\(.*\)` を繰り返しの中に
# 置き、`$()$()…$()x` や `"$(echo a)…$(echo a)z foo"` のように最後で外れる語で割り方を全部試して、28 個で 30 秒かかった。
# フックの時間切れでは、コマンドがゲートを通らずに走る)。投稿の前のゲート・宛先のゲート・探しのゲートのフックを、数千個の形で回す
@rule
def expansion_only_word_check_is_linear() -> None:
    for word, want in (("$(a)$(b)", True), ("$X$(a) b $(c)${Y}", True), ("`a`$1$@", True), ("$()x", False), ("$(echo a)z foo", False),
                       ("$ab", True), ("$(a", False), ("x$(a)", False), ("", False)):
        check(g.expansion_only(word) is want, "展開だけの語かを読み違えた: %r → %r" % (word, g.expansion_only(word)))
    hooks = os.path.dirname(os.path.abspath(GATE))
    dg_cfg = os.path.join(WORK, "dg-cfg")
    os.makedirs(os.path.join(dg_cfg, "destgate"), exist_ok=True)
    with open(os.path.join(dg_cfg, "destgate", "allowlist"), "w", encoding="utf-8") as f:
        f.write("allowed/repo\n")
    env = dict(os.environ, COLDREAD_READER_CMD="false", COLDREAD_GH_CMD="exit 1")
    post = "; gh pr comment 1 -R evil/x --body-file long.md"
    for head in ("$()" * 3000 + "x", '"' + "$(echo a)" * 3000 + 'z foo"', '"$(echo a)"' * 3000 + '"z foo"'):
        for hook, tail, cfg in (("coldread-gate.py", post, os.environ["CLAUDE_CONFIG_DIR"]), ("dest-gate.py", post, dg_cfg),
                                ("search-gate.py", "; rg foo /", os.environ["CLAUDE_CONFIG_DIR"])):
            cmd = head + tail
            # 上限は CPU の 20 秒(every_find_exec_gh_is_a_call の注釈)。壁時計の 200 秒は止まらないフックを打ち切るだけ
            try:
                proc, cpu = child_cpu.run([sys.executable, os.path.join(hooks, hook)],
                                          json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": WORK}).encode("utf-8"),
                                          dict(env, CLAUDE_CONFIG_DIR=cfg), timeout=200, cwd=WORK)
            except subprocess.TimeoutExpired:
                check(False, "%s が展開を重ねた語で 200 秒を越えた: %r" % (hook, cmd[:40]))
                continue
            out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
            check(cpu < 20, "%s が展開を重ねた語で CPU を %.1f 秒使った: %r" % (hook, cpu, cmd[:40]))
            check('"deny"' in out, "%s が展開を重ねた語の後ろのコマンドを止めなかった: %r → %r %r"
                  % (hook, cmd[:40], out[:200], err[-200:]))



# 引用の中の ( ) が語の一部なら(`--title "feat(gates): y"`・`cd "$(dirname …)"`)、gh より前に閉じたサブシェル・置換の中の cd を
# 今までどおり見ない(前はコマンドのどこかに引用か \ の後の ( ) が 1 つでも在れば閉じたと読まず、本文ファイルの相対のパスを
# 決まらない物として止めた)。引用か \ の後の ( ) だけの語(`echo ")"`・`echo \)`)も字と読み、サブシェルの閉じに数えない: 閉じる前の gh は
# cd の先の本文ファイルを、本当の閉じの後ろの gh は元の場所の本文ファイルを読む(前は区切りに数えたので、読めない物として止めた)
@rule
def quoted_parens_do_not_hide_closed_subshells() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    other = BODY + "(sub)"
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), other)):
        put(name, text)
    for cmd in ('(cd %s && make) && gh pr create --title "feat(gates): y" --body-file x.md',
                'out=$(cd %s && git log -1); gh pr create --title "fix(x): y" --body-file x.md',
                'root=$(cd "$(dirname %s/x.md)" && pwd); gh pr comment 1 --body-file x.md',
                # パスを出すだけのコマンドは、本文ファイルの名前を引数に持っていても書き手に数えない
                *("n=$(" + tool + " %s/x.md); gh pr comment 1 --body-file x.md" for tool in ("dirname", "basename", "realpath", "readlink")),
                "x=$(cd %s && echo '(a)'); gh pr comment 1 --body-file x.md", "x=$(cd %s && echo a\\(b); gh pr comment 1 --body-file x.md"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "語の一部の引用の中の ( ) で閉じたサブシェルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze('(cd %s && make) && gh pr create --title "feat(gates): y" -b hi' % sub, WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "create")] == [WORK], "引用の中の ( ) で宛先の場所を見失った: %r" % calls)
    for cmd in ('(cd %s && echo ")" && gh pr comment 1 --body-file x.md)', "(cd %s && echo ')' && gh pr comment 1 --body-file x.md)",
                "(cd %s && echo $')' && gh pr comment 1 --body-file x.md)", '(cd %s && echo ")"")" && gh pr comment 1 --body-file x.md)',
                "(cd %s && echo \\) && gh pr comment 1 --body-file x.md)"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [other] and not blk, "引用か \\ の後の ) だけの語をサブシェルの閉じと読んだ: %r → %r %r" % (cmd, cands, blk))
    cands, blk, parsed = posting_bodies('x=$(cd %s && echo ")"); gh pr comment 1 --body-file x.md' % sub, WORK)
    check(parsed and cands == [BODY] and not blk, "引用した ) の後ろの本当の閉じを読まなかった: %r %r" % (cands, blk))



# 繰り返し・関数の在るコマンドでは、gh より後ろに書いた cd も次の回・関数を呼ぶ前に走りうるので、gh の走る場所を決まらない物と
# 見る(前は gh より前のコマンドだけを見て、`for i in 1 2; do gh … --body-file x.md; cd /o; done` の 2 回目が読む /o/x.md でなく
# フックの場所の x.md を読み、`for d in /a /evil; do gh pr comment 1 -b hi; cd $d; done` の宛先を走る場所の repo と見た)。
# cd の無い繰り返し・絶対パスの本文ファイル・繰り返しの無いコマンドの後ろの cd は今までどおり
@rule
def cd_after_gh_in_loops_makes_the_place_unsure() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), BODY + "(sub)")):
        put(name, text)
    for cmd in ("for i in 1 2; do gh pr comment 1 --body-file x.md; cd %s; done", "post() { gh pr comment 1 --body-file x.md; }; cd %s && post",
                "while true; do gh pr comment 1 --body-file x.md; pushd %s; done"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "繰り返しの中の gh の後ろの cd を見ずに本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))
    for cmd in ("for i in 1 2; do gh pr comment $i --body-file x.md; done", "gh pr comment 1 --body-file x.md; cd %s" % sub,
                "for i in 1 2; do gh pr comment $i --body-file %s; cd %s; done" % (sh_path("x.md"), sub)):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "繰り返しの外か cd の無い形で本文ファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze("for d in /a /evil; do gh pr comment 1 -b hi; cd $d; done", WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [None], "繰り返しの中の後ろの cd で宛先の場所を読めると見た: %r" % calls)
    calls = g.analyze("for i in 1 2; do gh pr comment $i -b hi; done", WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [WORK], "cd の無い繰り返しで宛先の場所を見失った: %r" % calls)



# 関数の本体が `{ }` でない定義(`f() ( gh …; )`・`function f ( … )`・`f() if …; fi`)も、関数の在るコマンドと見て、gh より後ろに書いた
# cd が在れば gh の走る場所を決まらない物と見る(前は閉じの `done`・`}` だけで繰り返し・関数を見つけ、`f() ( gh pr comment 1
# --body-file x.md ); cd /o && f` の gh が /o で読む本文ファイルでなく、フックの場所の x.md を読んでいた)。cd の無い関数と、
# 空の配列の代入(`a=()`)の後ろの cd は今までどおり
@rule
def functions_without_braces_make_the_place_unsure() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), BODY + "(sub)")):
        put(name, text)
    for cmd in ("f() ( gh pr comment 1 --body-file x.md ); cd %s && f", "function f ( gh pr comment 1 --body-file x.md ); cd %s && f",
                "f() if :; then gh pr comment 1 --body-file x.md; fi; cd %s && f", "f ( ) ( gh pr comment 1 --body-file x.md ); cd %s && f"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "本体が { } でない関数の後ろの cd を見ずに本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))
    for cmd in ("f() ( gh pr comment 1 --body-file x.md ); f", "a=(); gh pr comment 1 --body-file x.md; cd %s" % sub):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "cd の無い関数か配列の代入で本文ファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze("f() ( gh pr comment 1 -b hi ); cd %s && f" % sub, WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [None], "本体が ( ) の関数の後ろの cd で宛先の場所を読めると見た: %r" % calls)



# 関数でも繰り返しでもない `{ }` のまとまり(`{ gh … --body-file x.md; cd /o; } 2>&1 | tee log`)の中で gh より後ろに書いた cd は、
# gh より先に走らないので、gh の走る場所を変えない(前は繰り返しと関数の読み〔cd_after_gh_in_loops_makes_the_place_unsure〕が閉じの `}` を関数の印に数え、まとまりの中の
# gh の本文ファイルと -R の無い宛先を決まらない物として止めていた)。本体を `{ }` で書く繰り返し(`for x in a b; { …; }`)は今までどおり止める
@rule
def cd_after_gh_in_plain_braces_does_not_move_it() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), BODY + "(sub)")):
        put(name, text)
    for cmd in ("{ gh pr comment 1 --body-file x.md; cd %s; } 2>&1 | tee log", "{ gh pr comment 1 --body-file x.md; cd %s; }"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "{ } のまとまりの中の後ろの cd で本文ファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze("{ gh pr comment 1 -b hi; cd %s; } 2>&1 | tee log" % sub, WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [WORK], "{ } のまとまりの中の後ろの cd で宛先の場所を見失った: %r" % calls)
    for cmd in ("for x in a b; { gh pr comment 1 --body-file x.md; cd %s; }", "for ((i=0;i<2;i++)) { gh pr comment 1 --body-file x.md; cd %s; }",
                "f() { gh pr comment 1 --body-file x.md; }; cd %s && f"):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "本体が { } の繰り返し・関数の後ろの cd を見ずに本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))



# eval・source・. の引数の字に cd・pushd・popd の語が在れば(`eval "cd /o"`・`for d in …; do gh …; eval "cd $d"; done`)、行き先の
# 決まらない cd と見る(前は引用の外の `eval cd /o` だけを見て、引用の中の cd を見ず、gh の本文ファイルと -R の無い宛先を cd の前の場所で
# 読んでいた)。cd の語を持たない eval・source(`eval "$(ssh-agent -s)"`・`source .venv/bin/activate`)は今までどおり
@rule
def cd_in_eval_or_source_makes_the_place_unsure() -> None:
    sub = sh_path("sub")
    os.makedirs(sub, exist_ok=True)
    for name, text in (("x.md", BODY), (os.path.join("sub", "x.md"), BODY + "(sub)")):
        put(name, text)
    for cmd in ('eval "cd %s"; gh pr comment 1 --body-file x.md', "eval 'x=1; pushd %s'; gh pr comment 1 --body-file x.md",
                'command eval "cd %s" && gh pr comment 1 --body-file x.md', 'eval "\\cd %s"; gh pr comment 1 --body-file x.md',
                'for d in /tmp %s; do gh pr comment 1 --body-file x.md; eval "cd $d"; done'):
        cmd = cmd % sub
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "eval の引数の字の中の cd を見ずに本文ファイルを読んだ: %r → %r %r" % (cmd, cands, parsed))
    for cmd in ('eval "$(ssh-agent -s)"; gh pr comment 1 --body-file x.md', 'eval "$(direnv export bash)"; gh pr comment 1 --body-file x.md',
                "source .venv/bin/activate; gh pr comment 1 --body-file x.md", ". ./cd.sh; gh pr comment 1 --body-file x.md",
                'gh pr comment 1 --body-file x.md; eval "cd %s"' % sub):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "cd の語の無い eval・source の後で本文ファイルを読まなかった: %r → %r %r" % (cmd, cands, blk))
    calls = g.analyze('eval "cd %s"; gh pr comment 1 -b hi' % sub, WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [None], "eval の引数の字の中の cd で宛先の場所を読めると見た: %r" % calls)
    calls = g.analyze('eval "$(ssh-agent -s)"; gh pr comment 1 -b hi', WORK).calls
    check([c[4] for c in calls if c[0] == ("pr", "comment")] == [WORK], "cd の語の無い eval で宛先の場所を見失った: %r" % calls)



# ${ } の中の $( )・`…` は走る物として読む(前は読めない物として止め、`B=${B:-$(git branch --show-current)}; gh pr list` のような
# 読むだけのコマンドまで止めていた)。中の gh の投稿は本文ファイルまで読む
@rule
def substitutions_inside_braces_run() -> None:
    put("x.md", BODY)
    for cmd in ("B=${B:-$(git branch --show-current)}; gh pr list", 'echo "${X:-$(date)}"; gh pr list',
                'echo "${arr[0]:-$(date)}" ${#X} ${!p} ${X//a/$(echo b)}; gh pr list'):
        a = g.analyze(cmd, WORK)
        check(a.parsed, "${ } の中の $( ) で読むだけのコマンドを読めない物とした: %r → %r" % (cmd, a.why))
    for cmd in ("X=${X:-$(gh pr comment 1 --body-file x.md)}", 'echo "${X:-$(gh pr comment 1 --body-file x.md)}"',
                "echo ${X:-${Y:-$(gh pr comment 1 --body-file x.md)}}"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or cands == [BODY] or bool(blk), "${ } の中の gh の投稿の本文を読まなかった: %r → %r %r %r" % (cmd, cands, blk, parsed))



# 飛ばしの印を見る所(wants_skip)が落ちても、フックを倒さずに下の検査へ進む(前は try の外で、落ちるとフックが倒れ、無検査で通った)
@rule
def broken_skip_check_does_not_bypass_the_gate() -> None:
    asked: list[str] = []

    def broken(command: str, prepared: tuple[str | None, list[str]] | None = None) -> NoReturn:
        asked.append(command)
        raise RuntimeError("boom")
    with swap(g, coldread_postnotes.wants_skip)(broken):
        _, out = run_main("gh issue comment 1 --body-file /nonexistent/x.md", WORK)
    check(bool(asked), "落ちる wants_skip の代役が呼ばれていない")
    check('"deny"' in out, "wants_skip が落ちたときに止めなかった: %r" % out[:200])



# 二重引用の中の ${ } の ' は引用でなく字で、中の $( ) は走る。配列の添字の中の $( ) も走る(前は ${ } の中を読むように
# したとき、' と添字が中の gh を隠し、`X="${X:-'$(gh …)'}"`・`"${a[$(gh …)]}"` の投稿を無検査で通していた)
@rule
def quotes_and_subscripts_in_braces_do_not_hide_gh() -> None:
    put("x.md", BODY)
    for cmd in ("X=\"${X:-'$(gh pr comment 1 --body-file x.md)'}\"", "X=\"${X:+'`gh pr comment 1 --body-file x.md`'}\"",
                "X=\"${Y:-${X:-'$(gh pr comment 1 --body-file x.md)'}}\"", 'echo "${arr[$(gh pr comment 1 --body-file x.md)]}"',
                'echo ${arr["$(gh pr comment 1 --body-file x.md)"]}'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or cands == [BODY] or bool(blk), "${ } の中の ' か添字が gh の投稿を隠した: %r → %r %r %r" % (cmd, cands, blk, parsed))
    a = g.analyze("X=${X:-'$(gh pr comment 1 --body-file x.md)'}; gh pr list", WORK)
    check(a.parsed, "引用の外の ${ } の中の単一引用(走らない)まで読めない物とした: %r" % (a.why,))
