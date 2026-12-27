"""投稿の前のゲートの、コマンドを読む決まりの試験の部品: 注釈(#)の読み: 盾と注釈を落とす前処理を揃える・`…` の中の \\・${ } の中の引用・読めない区切り・算術・case の型・行継続・
[[ =~ ]]。置換の中の case と cd、長いコマンドでの時間、読めない形でも書き込み先を記録すること、コマンド名の前のヒアドキュメント。"""
import os
import time

from coldread_rules_fixtures import BODY, check, g, GH, posting_bodies, rule, stops, TAIL, WORK



# 盾(ヒアドキュメントを抜く前処理)と注釈を落とす前処理が、同じ # を注釈かどうかで割れない
# (置換を閉じる ) の後・\ で引用した空白の後・`…` の中・${ } の中の #)。盾が置換の中に置いたヒアドキュメントの本文が、
# 置換を閉じた後の行に在る形(bash はその行をコマンドとして走らせる)も見落とさない
@rule
def shield_and_comment_strip_agree_on_hash() -> None:
    for cmd in ("cat $(echo a)#x " + TAIL, "echo `echo #x` " + TAIL, "cat a\\ #x " + TAIL, "echo ${x:-a #b} " + TAIL,
                "x=`cat <<EOF`\n" + GH + "\nEOF", "echo ${x:-<<EOF}\n" + GH + "\nEOF",
                "x=$(cat <<EOF)\n" + GH + "\nEOF", 'x="$(cat <<EOF)"\n' + GH + "\nEOF", "echo $((1<<x))\n" + GH + "\nx"):
        stops(cmd)



# `…` の中は bash が先に \\ を \ にしてから読むので、`echo \\'` の ' は引用符でない
@rule
def backslashes_in_backticks_are_unescaped_first() -> None:
    for cmd in ("echo `echo \\\\'` ; cat " + TAIL, "echo \"`echo \\\\'`\" ; cat " + TAIL):
        stops(cmd)



# 二重引用の中の ${ } の中の引用を追う
@rule
def quotes_inside_braces_in_double_quotes_are_tracked() -> None:
    stops("echo \"${x:-'\"'}\" " + TAIL)



# 盾が読めない区切りの << を読み飛ばさない。本文の無いヒアドキュメントは読む(読めないと止めすぎになる)
@rule
def unreadable_heredoc_delimiters_are_not_skipped() -> None:
    for delim in ("\\EOF", 'E"OF"', "1", "@E", "E\\$", "EOF'x"):
        stops("cat <<%s\nit's\nEOF\n%s #'" % (delim, GH))
    cands, blk, parsed = posting_bodies("cat > f <<'EOF'\nEOF\ngh pr comment 1 --body ok", WORK)
    check(parsed and cands == ["ok"] and not blk, "本文の無いヒアドキュメントで止めた: %r %r %r" % (cands, blk, parsed))



# 算術の (( )) の中の # は、行をまたいでも注釈と読まない
@rule
def hash_in_arithmetic_is_not_a_comment() -> None:
    for cmd in ("((x=1+\n2 #x)); " + GH, "((x=1+\\\n2 #x)); " + GH, "(( 1 + ((2)) #c )); " + GH):
        stops(cmd)



# 置換の中の case のパターンの ) を、置換を閉じる ) と読まない(bash 4 以降)
@rule
def case_pattern_paren_does_not_close_substitution() -> None:
    stops("( echo $(case a in a) :;; esac)#x; " + GH + " )")



# \ で引用した字の後に行継続が続いても、次の行の頭の # は語の途中
@rule
def hash_after_escaped_char_and_continuation_is_mid_word() -> None:
    stops("echo a\\ \\\n#x; " + GH)



# [[ … =~ 正規表現 ]] の正規表現の中の # を注釈と読まない
@rule
def hash_in_double_bracket_regex_is_not_a_comment() -> None:
    for cmd in ("[[ x =~ ^(a|b)#[0-9]+$ ]] && echo ok; " + GH, "[[ x =~ (#b) ]]; " + GH, "[[ x =~ a|#b ]]; " + GH):
        stops(cmd)



# 置換の中の case を読めない物とするのは、コマンドの語の位置の case だけ(前は `use-case.md` の case でも止めていた)
@rule
def case_in_substitution_is_unreadable_only_at_command_position() -> None:
    for cmd in ('x="$(cat docs/use-case.md)"; gh pr comment 1 --body ok', "x=\"$(grep 'test case' f)\"; gh pr comment 1 --body ok",
                'x="$(echo esac)"; gh pr comment 1 --body ok'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == ["ok"] and not blk, "語の位置でない case で止めた: %r → %r %r %r" % (cmd[:40], cands, blk, parsed))
    for cmd in ('x="$(case a in a) echo;; esac)"; gh pr comment 1 --body ok', 'x="$(echo; case a in a) :;; esac)"; gh pr comment 1 --body ok',
                'x="$(if case a in a) :;; esac; then :; fi)"; gh pr comment 1 --body ok'):
        _, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed, "置換の中の本物の case を読んだ: %r" % cmd[:40])



# 外の cd の後で走る置換の中の gh を、フックの場所で走る物と読まない(前は画面をフックの場所のリポジトリの
# 同じ番号のスレッドから引いていた)。cd の無い置換の中の gh は、今までどおりフックの場所で走る物と読む
@rule
def gh_in_substitution_after_outer_cd_runs_there() -> None:
    a = g.analyze('cd /other/repo && x="$(' + 'g' + 'h pr comment 5 --body hi)"; echo "$x"', WORK)
    check(a.parsed and a.run_place("hi", WORK) is None,
          "cd の後の置換の中の gh の走る場所をフックの場所と読んだ: %r" % a.run_place("hi", WORK))
    a = g.analyze('x="$(' + 'g' + 'h pr comment 5 --body hi)"; echo "$x"', WORK)
    check(a.parsed and a.run_place("hi", WORK) == WORK,
          "cd の無い置換の中の gh の走る場所を読めない物にした: %r" % a.run_place("hi", WORK))



# 置換の中の引用符を探す読みが、閉じない $( ・入れ子の ${ の並ぶ長いコマンドで長さの 2 乗の時間をかけない
# (前は 70KB で 15 秒を超え、100KB の上限の近くで 40 秒。フックの時間切れを過ぎると止めずに通る)
@rule
def quote_search_in_substitutions_is_not_quadratic() -> None:
    for cmd in ("echo " + "$(:\\()" * 12000 + "; gh pr comment 1 --body x",
                "gh pr comment 1 --body ${a:-" + "${a:-" * 12000 + "x" + "}" * 12001):
        started = time.process_time()   # 上限は CPU の秒(every_find_exec_gh_is_a_call の注釈)
        posting_bodies(cmd, WORK)
        took = time.process_time() - started
        check(took < 8, "%d 字のコマンドを読むのに CPU %.1f 秒かかった: %r" % (len(cmd), took, cmd[:30]))



# 注釈を落とす前処理が読めない形と見たコマンドでも、字面に書いた書き込み先の文書を記録する(前は何も拾わず、
# git の外に書いた文書が検査から漏れた)。読めるコマンドの拾い方は変えない
@rule
def unreadable_command_still_records_written_docs() -> None:
    doc = os.path.join(WORK, "f33.md")
    with open(doc, "w", encoding="utf-8") as f:
        f.write("a\n")
    for cmd in ("case $x in a)# c\necho a > f33.md;; esac", "echo $[1+1] > f33.md", "echo a > f33.md"):
        wrote = g._written_by_command(cmd, WORK)[0]
        check([os.path.realpath(p) for p in wrote] == [os.path.realpath(doc)],
              "書いた文書を記録しなかった: %r → %r" % (cmd, wrote))



# コマンド名の前に書いたヒアドキュメント(`<<'EOF' gh …`)の後ろの gh を見落とさず、本文も後ろに書いたのと同じに読む
@rule
def gh_after_a_leading_heredoc_is_read() -> None:
    stops("<<'EOF' " + GH + "\nx\nEOF")
    stops("<<'EOF' timeout 5 " + GH + "\nx\nEOF")
    cands, blk, parsed = posting_bodies("<<'EOF' gh issue comment 1 -F -\n" + BODY + "\nEOF", WORK)
    check(parsed and cands == [BODY] and not blk, "前に書いたヒアドキュメントの本文を読まなかった: %r %r" % (blk, parsed))
