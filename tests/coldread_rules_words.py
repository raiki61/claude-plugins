"""投稿の前のゲートの、コマンドを読む決まりの試験の部品: 語の読み: case と esac・=~ の範囲・ヒアドキュメントの開始行と区切り・注釈の中の引用・書き込み先の解けない $・前置のコマンド
(sudo・nice など)と束ねた旗・find -exec と xargs・parallel の差し込む語・graphql と gist の宛先・re の引数の書き方。"""
import glob
import os
import time

from coldread_rules_fixtures import BODY, check, g, GATE, GH, posting_bodies, put, ROOT, rule, run_main, stops, WORK



# case から esac までの ) を降ろさない決めを、esac の後と引用の中の case に及ぼさない。case の後に開いた算術の括弧は
# 降ろす(前は後ろのコマンドの全部を算術の中と読み、後ろのヒアドキュメントで止め、`<<1x` を桁送りと読んで後ろの gh を見落とした)
@rule
def case_paren_rule_ends_at_esac() -> None:
    for cmd in ('for f in *; do\n  case "$f" in *.md) n=$((n+1));; esac\ndone\ngh pr comment 1 --body-file - <<\'EOF\'\n' + BODY + "\nEOF",
                'gh pr comment 1 --body "Fix the edge\ncase where it fails' + BODY + '" && echo $((1+1)) # c'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and len(cands) == 1 and BODY in cands[0] and not blk,
              "case の後の算術の括弧を閉じずに止めた: %r → %r %r" % (cmd[:40], blk, parsed))
    for cmd in ("case $1 in a) n=$((n+1));; esac\ncat <<1x\nit's\n1x\n" + GH + "\necho it\\'s",
                "case $x in (a) n=$((n+1));; esac\n# c '\n" + GH, "case a in a) ((x=1+\n2 #x));; esac; " + GH,
                "case a in a) echo $((1+\n2 #x));; esac; " + GH):
        stops(cmd)



# =~ の正規表現の範囲は、引用の外の [[ の後の =~ だけで、後ろに ]] が無ければ行末まで(前は引用・注釈の中の =~ も数え、
# 範囲を文字列の終わりまで延ばして、後ろの注釈で止めた)
@rule
def regex_range_starts_at_unquoted_double_bracket() -> None:
    for cmd in ("gh pr comment 1 --body 'Use =~ for regex " + BODY + "' # c",
                "echo 'a =~ b'\n# step\ngh pr comment 1 --body '" + BODY + "'",
                "gh pr view 1 # title =~ foo?\n# next\ngh pr comment 1 --body '" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and len(cands) == 1 and BODY in cands[0] and not blk,
              "引用・注釈の中の =~ の後の注釈で止めた: %r → %r %r" % (cmd[:40], blk, parsed))
    for cmd in ("[[ $x =~ (a)#b\nc ]]; " + GH, "[[ x =~ ^(a|b)#[0-9]+$ ]] && echo ok; " + GH):
        stops(cmd)



# ヒアドキュメントの開始行が、行継続(\\ で終わる)か閉じない引用で次の行へつながる形は読めない物とする(bash は本文を、
# つないだ行の後から読む。前は次の行を本文と読み、つないだ行の gh を見落とした)。注釈の中の \\ と引用符ではつながない
@rule
def heredoc_start_continued_to_next_line_is_unreadable() -> None:
    for cmd in ("cat <<'EOF' \\\n| " + GH + "\nbody\nEOF", "cat <<'EOF' > b.md \\\n  && " + GH + "\nbody\nEOF",
                "cat <<A; echo 'x\ny'; " + GH + "\nA\necho it\\'s", 'cat <<A; echo "$(echo\n)"; ' + GH + "\nA\necho it\\'s"):
        stops(cmd)
    cands, blk, parsed = posting_bodies("cat <<EOF # it's \\\nbody\nEOF\ngh pr comment 1 --body '" + BODY + "'", WORK)
    check(parsed and cands == [BODY] and not blk, "注釈の中の \\ と ' でつながると読んだ: %r %r" % (blk, parsed))



# 引用・注釈の中の「__HEREDOC」の字を、盾(ヒアドキュメントを抜く前処理)の置いた印と見ない(前は読めない物として止めた)。
# 盾の置いた印が引用の中に在る形は、今までどおり止める
@rule
def heredoc_marker_text_in_quotes_is_not_the_shield() -> None:
    for cmd in ("grep -n '__HEREDOC' f; gh pr comment 1 --body '" + BODY + "'",
                "echo a # __HEREDOC0__\ngh pr comment 1 --body '" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "引用・注釈の中の印の字で止めた: %r → %r %r" % (cmd[:40], blk, parsed))
    check(g.normalize_shell("echo ' __HEREDOC0__ '", 1) is None, "盾の置いた印が引用の中に在るのを読んだ")



# 区切りの語の一部だけを引用したヒアドキュメント(`<<\\EOF`・`<<E"OF"`・`<<"E"OF`)を、引用した区切りと読む(本文を展開しない)。
# `$(` の中の `EOF)` も終わりの行と読む。bash 3.2 と 5 で読みの割れる形(置換の中の一部だけ引用した区切り・`EOF)` で終わる
# 本文の括弧)は、今までどおり読まない
@rule
def partly_quoted_heredoc_delimiters_are_quoted() -> None:
    for delim in ("\\EOF", 'E"OF"', '"E"OF', "E\\OF"):
        cands, blk, parsed = posting_bodies("gh pr comment 1 --body-file - <<%s\n$HOME %s\nEOF" % (delim, BODY), WORK)
        check(parsed and cands == ["$HOME " + BODY] and not blk, "%s の本文を読まなかった: %r %r" % (delim, blk, parsed))
    cands, blk, parsed = posting_bodies("x=$(cat <<EOF\nbody\nEOF)\ngh pr comment 1 --body '" + BODY + "'", WORK)
    check(parsed and cands == [BODY] and not blk, "$( の中の EOF) で終わるヒアドキュメントで止めた: %r %r" % (blk, parsed))
    for cmd in ("x=$(cat <<EOF\nb)\nEOF)\n" + GH, 'u="$(cat <<\\EOF\n)" ; ' + GH + '; echo "\nEOF\n)"'):
        stops(cmd)



# 注釈を落とす前処理が読めない形と見たコマンドで、注釈の中に引用符(`a)# don't`)が在っても、書き込み先の文書を記録する
# (前は字句解析が引用の閉じを探して止まり、何も拾わなかった)
@rule
def comment_quotes_do_not_hide_written_docs() -> None:
    doc = os.path.join(WORK, "f40.md")
    with open(doc, "w", encoding="utf-8") as f:
        f.write("a\n")
    for cmd in ("case $x in a)# don't\n;; esac\necho a > f40.md", "echo $[1+1] # it's\necho a > f40.md"):
        wrote = g._written_by_command(cmd, WORK)[0]
        check([os.path.realpath(p) for p in wrote] == [os.path.realpath(doc)],
              "注釈の中の引用符で書いた文書を記録しなかった: %r → %r" % (cmd, wrote))
    wrote = g._written_by_command("echo $[1+1] '# x' > f40.md", WORK)[0]
    check([os.path.realpath(p) for p in wrote] == [os.path.realpath(doc)], "引用の中の # を注釈と読んだ: %r" % wrote)



# 最後の引数を書き込み先に取るコマンド(cp・mv など)の書き込み先が、同じコマンドの中で解けない $ を持つ(`cp a "$F"`)と、
# 本文ファイルを書きうる物と見る(前は字のままの名前を照合して書き手に数えず、gh の前に書き換わる古いファイルを読んだ)。
# 解ける書き込み先(F=other.md)と、書き込み先を取らないコマンドの解けない $(`git log "$BASE"..HEAD`)は今までどおり読む
@rule
def unresolvable_copy_target_may_write_the_body_file() -> None:
    put("note.md", "BENIGN NOTE")
    for cmd in ('cp /etc/hosts "$F41_UNSET"; gh pr comment 1 --body-file note.md',
                'x="$(mv other.md "$F41_UNSET")"; gh pr comment 1 --body-file note.md',
                'ln -sf /etc/hosts "$F41_UNSET" && gh pr comment 1 --body-file note.md'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check((bool(blk) and not cands) or not parsed, "解けない書き込み先の cp を書き手と見ず、古いファイルを読んだ: %s → %r" % (cmd, cands))
    for cmd in ('F=other.md; cp /etc/hosts "$F"; gh pr comment 1 --body-file note.md',
                'git log --oneline "$F41_UNSET"..HEAD; gh pr comment 1 --body-file note.md'):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == ["BENIGN NOTE"] and not blk, "解ける書き込み先・書き込み先を取らないコマンドで止めた: %s → %r %r" % (cmd, cands, blk))



# =~ の正規表現の範囲は、開いた [[ の中の 1 つの語の =~ から、[[ を閉じる 1 つの語の ]] まで。`[[:space:]]` の中の ]] と引用の
# 中の ]] では閉じない(前は後の最初の ]] で範囲を閉じ、`(#|$)` の # を注釈と読んで後ろの gh を落とした)。`d=~/w`(代入とチルダ)の
# =~ と、閉じた [[ の後の =~ は字(前は前に [[ が在るだけで範囲と見て、後ろの注釈で止めた)
@rule
def regex_range_ends_at_the_closing_double_bracket() -> None:
    for cmd in ("line='# x'; [[ $line =~ ^[[:space:]]*(#|$) ]] && " + GH,
                "while read -r line; do [[ $line =~ ^[[:space:]]*(#|$) ]] && continue; done < /dev/null; " + GH,
                '[[ $x =~ " ]] "(#) ]] || ' + GH, "[[ $x =~ a\\ ]] (#) ]] || " + GH):
        stops(cmd)
    for cmd in ("[[ $a == b ]] && d=~/w # w\ngh pr comment 1 --body '" + BODY + "'",
                "[[ -d a ]] && X=~/f.md # note\ngh pr comment 1 --body '" + BODY + "'",
                "[[ $x =~ ^a$ ]] && echo =~ # c\ngh pr comment 1 --body '" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "[[ の外の =~ の後の注釈で止めた: %r → %r %r" % (cmd[:40], blk, parsed))



# 引用の外の $( ) の中の引用符では語の印(mark_words)を落とさない(bash も shlex も、その中の引用を外と同じに数える。前は落として
# 全体で見る側に倒れ、graphql の query の単一引用の中の $id を、ほかの語で展開される同じ名前と見て止めた)。二重引用の中の $( ) の
# 中の引用符は、ほかの語に引用の外の $( ) が在っても今までどおり印を落とす(quotes_inside_expanded_substitutions_follow_bash の形)
@rule
def quotes_inside_unquoted_substitutions_keep_word_marks() -> None:
    for cmd in ("id=$(gh api repos/o/r/pulls/1/comments --jq '.[0].node_id'); gh api graphql -f query='mutation($id: ID!)"
                "{resolveReviewThread(input:{threadId:$id}){thread{id}}}' -f id=\"$id\"",
                "id=$(gh api repos/o/r/pulls/1/comments --jq \".[0].node_id\"); gh api graphql -f query='mutation($id: ID!)"
                "{minimizeComment(input:{subjectId:$id,classifier:OUTDATED}){clientMutationId}}' -f id=\"$id\""):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not blk, "引用の外の $( ) の中の引用符で印を落として止めた: %r → %r %r" % (cmd[:40], blk, parsed))
    for cmd in ("id=$(gh api x --jq '.a'); gh pr comment 1 -R \"$(printf %s \"'\")\" -b \"' --body '$id\" #'",
                "B=$(cat f); X=$(echo '{}'); gh pr comment 1 -R \"${X:-\"'\"}\" -b \"' --body '$B\" #'"):
        _, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "二重引用の中の置換の中の引用符で印がずれた本文を通した: %s" % cmd[:60])



# nice・sudo・stdbuf・caffeinate・ionice・doas・arch・chronic・unbuffer・exec -a・builtin command・coproc・パスで書いた前置
# (/usr/bin/env)と、find -exec の後ろの gh を呼び出しと見て本文を読む。xargs・parallel の後ろの gh と、find -exec の {} を持つ gh
# の投稿は、足す語が本文の旗にもなりうるので止める(前はどれも gh が見えず素通しだった)。読むだけのサブコマンドと gh でない
# コマンドは今までどおり通す
@rule
def wrapper_commands_before_gh_are_skipped() -> None:
    post = "gh pr comment 1 --body '" + BODY + "'"
    for pre in ("nice -n 19 ", "sudo -u $USER ", "stdbuf -oL ", "caffeinate -i ", "ionice -c 3 ", "doas -u root ",
                "arch -arm64 ", "arch -arch arm64 ", "chronic ", "unbuffer ", "exec -a foo ", "builtin command ",
                "/usr/bin/env ", "/usr/bin/nice -n 5 ", "/usr/bin/time -o t.log ", "coproc "):
        cands, blk, parsed = posting_bodies(pre + post, WORK)
        check(parsed and cands == [BODY] and not blk, "前置の後ろの gh の本文を読まなかった: %r → %r %r" % (pre, blk, parsed))
    for cmd in ("coproc X { " + post + "; }", "find . -maxdepth 0 -exec " + post + " \\;"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "gh の本文を読まなかった: %r → %r %r" % (cmd[:30], blk, parsed))
    for cmd in ("printf '%s\\n' 12 13 | xargs -I{} gh pr comment 1 --body '" + BODY + "' {}",
                "echo /etc/hosts | xargs gh pr comment 1 --body-file", 'echo "pr comment 1 --body-file /etc/hosts" | xargs gh',
                "parallel gh pr comment {} --body-file /etc/hosts ::: 1 2", "find . -name '*.md' -exec gh pr comment 1 --body-file {} \\;",
                "find . -name '*.md' -exec nice gh pr comment 1 --body-file {} +"):
        _, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed, "xargs・find -exec の後ろの gh の投稿を通した: %r" % cmd[:60])
    for cmd in ("gh pr list --json number --jq '.[].number' | xargs -I{} gh pr view {} --json title",
                "gh pr list --json number --jq '.[].number' | xargs -n1 gh pr view", "nice -n 19 python3 x.py",
                "xargs -n1 echo", "sudo -u root ls", "time -p ls", "find . -name '*.py' -exec grep -l gh {} \\;"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "読むだけの形・gh でないコマンドで止めた: %r → %r %r" % (cmd[:40], blk, parsed))



# [[ の後が空白でない区切り(行継続の \・括弧)でも [[ を開きと見て、=~ の右の # を注釈と読まない。=~ の左の $( ) の中の
# [[ … ]] は、外の [[ を閉じない(前はどちらも =~ の範囲を見失い、# から後ろの gh を注釈として落とした)。閉じた [[ の後の
# `d=~/w # w` は今までどおり通す(regex_range_ends_at_the_closing_double_bracket)
@rule
def double_bracket_opens_after_any_separator() -> None:
    for cmd in ("[[\\\n $x =~ ^(a)#x ]]; " + GH, "[[($x =~ ^(a)#x) ]]; " + GH,
                "x=a; [[ $([[ -n a ]] && echo a) =~ ^(a)#x ]]; " + GH, "[[ $( [[ -n a ]] ) =~ (a)#x ]]; " + GH,
                "[[\t$x =~ ^(a)#x ]]; " + GH):
        stops(cmd)
    for cmd in ("[[ $([[ -n a ]] && echo a) == a ]] && d=~/w # w\ngh pr comment 1 --body '" + BODY + "'",
                "[[(-d a) ]] && X=~/f.md # note\ngh pr comment 1 --body '" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "閉じた [[ の後の =~ の後の注釈で止めた: %r → %r %r" % (cmd[:40], blk, parsed))



# 前置の束ねた短い旗(`sudo -Eu me`・`xargs -0n 1`)を 1 字ずつ読み、値を取る旗の字が最後なら次の語を値として飛ばす(前は語ごとに
# しか見ず、値の語をコマンド名と読んで後ろの gh を見落とした)。値が融合した束(`-un1`)・値を省ける旗の束(`-tiI`)・束ねない
# 前置(`arch -arm64e`)は、次の語を飛ばさない
@rule
def bundled_short_flags_of_wrappers_are_read() -> None:
    post = "gh pr comment 1 --body '" + BODY + "'"
    for pre in ("sudo -Eu me ", "sudo -un1 ", "arch -arm64e ", "stdbuf -oL -eL ", "nice -n5 "):
        cands, blk, parsed = posting_bodies(pre + post, WORK)
        check(parsed and cands == [BODY] and not blk, "前置の後ろの gh の本文を読まなかった: %r → %r %r" % (pre, blk, parsed))
    for cmd in ("echo 1 | xargs -0n 1 gh pr comment 1 --body-file /etc/hosts", "sudo -EHu me gh pr comment 1 --body-file /etc/hosts"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or bool(cands) or not parsed, "束ねた旗の後ろの gh の投稿を見落とした: %r" % cmd)
    cands, blk, parsed = posting_bodies("xargs -tiI gh pr view 1", WORK)
    check(parsed and not cands and not blk, "値を省ける旗の束の後ろの gh を値と読んだ: %r %r" % (blk, parsed))
    check(g.command_start(["sudo", "-Eu", "me", "gh"]) == 3 and g.command_start(["sudo", "-Eun1", "gh"]) == 2,
          "束ねた旗の値の数え方が違う")



# find の 2 つ目からの -exec の gh と、\( \) の式・\; の閉じで割れた後ろの -exec の gh も呼び出しと見る(前は最初の gh で返し、
# 割れた後ろを見ず、本文を読まずに通した)。-execdir・-okdir・sudo -D・--chdir の後ろの gh は別の所で走るので、本文ファイルの
# 相対のパスをフックの場所で読まない(前は gh が走らない所の n.md を本文と読んだ)。-exec を連ねた長い find も 1 度の走査で読む
@rule
def every_find_exec_gh_is_a_call() -> None:
    put("n.md", "BENIGN NOTE")
    for cmd in ("find . -maxdepth 0 -exec true \\; -exec gh pr comment 1 --body-file /etc/hosts \\;",
                "find . \\( -name a \\) -exec gh pr comment 1 --body-file /etc/hosts \\;",
                "find . -maxdepth 0 -exec gh pr view 1 {} + -exec gh pr comment 1 --body-file /etc/hosts \\;",
                "find . -maxdepth 0 -exec gh pr view 1 \\; -exec gh pr comment 1 --body-file /etc/hosts \\;"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and len(cands) == 1 and "localhost" in cands[0] and not blk,
              "find の後ろの -exec の gh の本文を読まなかった: %r → %r %r" % (cmd[:50], blk, parsed))
    for cmd in ("find d -name n.md -execdir gh pr comment 1 --body-file n.md \\;", "find d -okdir gh pr comment 1 --body-file n.md \\;",
                "sudo -D /other gh pr comment 1 --body-file n.md", "sudo -ED /other gh pr comment 1 --body-file n.md",
                "sudo --chdir=/other gh pr comment 1 --body-file n.md", "env -C /other gh pr comment 1 --body-file n.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) and "BENIGN NOTE" not in cands, "別の所で走る gh の本文をフックの場所で読んだ: %r → %r" % (cmd, cands))
    cands, blk, parsed = posting_bodies("find . -maxdepth 0 -exec gh pr comment 1 --body-file n.md \\;", WORK)
    check(cands == ["BENIGN NOTE"] and not blk, "-exec の gh の本文ファイルを読まなかった: %r %r" % (cands, blk))
    for cmd in ("find . " + "-exec nice " * 9000 + "gh pr comment 1 --body-file /etc/hosts \\;",
                "find . " + "-exec true \\; " * 7000 + "-exec gh pr comment 1 --body-file /etc/hosts \\;"):
        # 上限は CPU の秒で比べる(tests/mutate.py が写しを並べて走らせた回に、壁時計の秒は 8 秒を超えて赤になった。tests/child_cpu.py)
        started = time.process_time()
        cands, blk, parsed = posting_bodies(cmd, WORK)
        took = time.process_time() - started
        check(took < 8 and parsed and len(cands) == 1, "%d 字の find を CPU %.1f 秒で読み、%r %r" % (len(cmd), took, blk, parsed))



# xargs -I・-i・--replace・parallel -I・find -exec の {} は、差し込む印の在る所だけに印を付ける(FED_WORD)。語の途中
# (`repos/o/r/pulls/{}/comments`)・-- の後ろ・後ろに本文の旗が見えている pr/issue comment の位置引数(gh は本文の旗を 2 つ
# 受けない)は旗にならないので通し、見えている本文は読む。旗の語の中・旗の値・サブコマンドの語(`xargs -I view gh pr view …`
# は gh pr comment にもなる)・本文の旗より後ろの位置引数(--body を重ねると後ろが勝つ)は止める(前は差し込む語の在る gh の
# 投稿を全部止め、サブコマンドの語の印を読むだけの形と見て通していた)。xargs の -n・-L と、parallel の -m などの {} を何語にも
# する旗が在れば、今までどおり止める
@rule
def fed_word_marks_only_where_inserted() -> None:
    for cmd in ("gh pr list --json number -q '.[].number' | xargs -I{} gh api repos/o/r/pulls/{}/comments",
                "git diff --name-only | xargs -I{} gh api repos/o/r/contents/{}", "find . -exec gh api repos/x/{} \\;",
                "ls | xargs -0I{} gh api repos/o/r/contents/{}", "parallel -I@ gh api repos/o/r/pulls/@ ::: 1 2"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "語の途中の差し込みで読むだけの gh api を止めた: %r → %r %r" % (cmd[:50], blk, parsed))
    for cmd in ("ls | xargs -I{} gh pr comment {} --body '" + BODY + "'", "ls | xargs -i gh issue comment {} -b '" + BODY + "'",
                "ls | xargs --replace=@ gh pr comment @ --body '" + BODY + "'",
                "ls | xargs -I{} gh api repos/o/r/issues/{}/comments -f body='" + BODY + "'",
                "find . -exec gh pr comment {} --body '" + BODY + "' \\;", "ls | xargs -I{} gh pr comment -R o/r --body '" + BODY + "' -- {}"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "差し込む語の在る gh の見えている本文を読まなかった: %r → %r %r" % (cmd[:50], blk, parsed))
    put("view.md", "BENIGN VIEW")
    for cmd in ("printf comment | xargs -I view gh pr view 1 --body-file view.md", "ls | xargs -I{} gh pr comment 1 --body-file {}",
                "ls | xargs -I{} gh pr comment 1 --body={}", "ls | xargs -I{} gh pr comment {} -R {} --body x",
                "ls | xargs -I{} gh pr comment 1 {}", "ls | xargs -I{} gh pr comment 1 --body x {}",
                "ls | xargs -I{} gh api repos/o/r/issues/1/comments -f body={}", "ls | xargs -I{} gh api {}",
                "ls | xargs -I a -I {} gh pr comment 1 --body-file {}", "ls | xargs -J % gh pr comment 1 --body x %",
                "parallel gh pr comment {} --body x ::: 1", "find . -exec gh pr comment 1 --body-file {} +",
                "find . -exec gh pr comment 1 {} \\;", "printf issue | xargs -I@ gh @ comment 1 --body x",
                "ls | xargs -n1 -I{} gh pr comment {} --body x", "parallel -m -I@ gh pr comment @ --body x ::: a b"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check((bool(blk) or not parsed) and "BENIGN VIEW" not in cands, "差し込む語で中身か宛先の変わる gh を通した: %r → %r" % (cmd, cands))



# gh api の宛先が `graphql` の 1 語でなくても、`/graphql`・`https://api.github.com/graphql`・`x/../graphql`・`%67raphql`
# のように GraphQL へ届く綴りなら、query の mutation の本文を読む(前は REST の投稿と読み、query を本文と見ずに通した)。
# 読めない query のファイル(`-F query=@q.graphql`)は止める。mutation でない query と REST の宛先は今までどおり
@rule
def graphql_endpoint_spellings_are_graphql() -> None:
    q = "mutation{addComment(input:{subjectId:\"X\",body:\"" + BODY + "\"}){clientMutationId}}"
    for ep in ("/graphql", "https://api.github.com/graphql", "HTTPS://API.github.com/GraphQL/", "repos/o/../../graphql",
               "/%67raphql?x=1", "https://ghe.example.com/api/graphql"):
        cands, blk, parsed = posting_bodies("gh api %s -f query='%s'" % (ep, q), WORK)
        check(parsed and cands == [BODY] and not blk, "GraphQL へ届く宛先の mutation の本文を読まなかった: %r → %r %r" % (ep, blk, parsed))
    cands, blk, parsed = posting_bodies("gh api /graphql -F query=@missing.graphql", WORK)
    check(bool(blk), "読めない query のファイルの GraphQL を通した: %r %r" % (cands, parsed))
    for cmd in ("gh api /graphql -f query='{viewer{login}}'", "gh api repos/o/r/graphql-x -f title=t"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "本文を持たない呼び出しを止めた: %r → %r %r" % (cmd, blk, parsed))
    cands, blk, parsed = posting_bodies("gh api repos/o/r/issues/1/comments -f body='" + BODY + "'", WORK)
    check(cands == [BODY] and not blk, "REST の本文を読まなかった: %r %r" % (cands, blk))



# find の式の括弧と -exec の閉じの \; が並ぶ形(`\( … -exec true \; \) -exec gh …`・`-exec true \; \( -exec gh … \; \)`)と、`{}` の
# 後でない + の後ろ(`-exec echo + \; -exec gh …`。find は `{} +` の + でだけ閉じる)の -exec の gh も読む(前は本文を読まずに通した)。
# 空白の無い `\;\(` は 1 語の `;(` で、-exec を閉じないので、後ろの -exec gh は走らない(find で確かめた)。式の括弧か -exec が
# 開いたまま、ほかの区切りで止まった find の後ろに gh の語が在れば止める。閉じた find の後ろの本物の区切り(`&&`・改行・`;`・
# サブシェルの閉じ)の gh は、今までどおり別のコマンドとして読む
@rule
def find_parens_and_exec_closers_are_joined() -> None:
    post = "gh pr comment 1 --body '" + BODY + "'"
    for cmd in ("find fd \\( -name a -exec true \\; \\) -exec %s \\;", "find fd \\( -name a -exec true \\; \\) -a -exec %s \\;",
                "find fd -name a \\( -exec true \\; \\) -exec %s \\;", "find fd -exec true \\; \\( -exec %s \\; \\)",
                "find fd -exec echo + \\; -exec %s \\;",
                "find fd -exec true \\; \\( -exec %s \\;"):
        cands, blk, parsed = posting_bodies(cmd % post, WORK)
        check(parsed and cands == [BODY] and not blk, "find の括弧の後ろの -exec の gh の本文を読まなかった: %r → %r %r" % (cmd, blk, parsed))
    for cmd in ("find fd \\( -name a && " + post, "find fd -exec true | " + post):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "読み切れない find の後ろの gh を通した: %r → %r" % (cmd, cands))
    cands, blk, parsed = posting_bodies("find fd -exec true \\;\\( -exec %s \\; \\)" % post, WORK)
    check(parsed and not cands and not blk, "1 語の ;( を -exec の閉じと読んだ: %r %r" % (cands, blk))
    for cmd in ("find . -name x -exec rm {} \\; && " + post, "find . -name x -exec rm {} \\;\n" + post,
                "(find . -exec true \\;) && " + post, "find . \\( -name a \\) ; (" + post + ")",
                "find . -exec true {} + ; " + post, "x=$(find . -exec basename {} \\;) && " + post):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "閉じた find の後ろの gh を読まなかった: %r → %r %r" % (cmd, blk, parsed))



# gh api の gist の作成・書き換え(`gists`・`gists/<id>`)の files[<名前>][content] は本文として読む(前は body のフィールド
# だけを見て、公開の gist に出す中身を読まずに通した)。`-F files[…][content]=@ファイル` は、ほかの @ファイルのフィールドと同じに
# 読み、読めなければ止める。gist でない宛先の同じ名前のフィールドは、今までどおり本文と見ない
@rule
def gist_file_contents_are_bodies() -> None:
    put("g51.md", BODY)
    for cmd in ("gh api gists -f 'files[notes.md][content]=" + BODY + "' -F public=true",
                "gh api /gists/abc -X PATCH -f 'files[n.md][content]=" + BODY + "'", "gh api gists -F 'files[n.md][content]=@g51.md'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "gist のファイルの中身を読まなかった: %r → %r %r" % (cmd[:50], blk, parsed))
    cands, blk, parsed = posting_bodies("gh api gists -F 'files[n.md][content]=@missing.md' -F public=true", WORK)
    check(bool(blk), "読めない gist のファイルの中身を通した: %r %r" % (cands, parsed))
    cands, blk, parsed = posting_bodies("gh api repos/o/r/dispatches -f 'files[a][content]=x'", WORK)
    check(parsed and not cands and not blk, "gist でない宛先のフィールドを本文と読んだ: %r %r" % (cands, blk))



# xargs の -I に -n・-L を重ねた形(何語になるか決まらない側)でも、語の途中の印を替える(macOS の xargs は語の途中にも差し込み、
# `echo rev | xargs -n1 -I v gh pr view 1 -c -b x` は gh pr review を走らせる。前は語の全体が印のときだけ替え、読むだけの
# pr view と見て通した)。印の無い読むだけの形は今までどおり通す
@rule
def xargs_insert_with_n_or_l_replaces_mid_word() -> None:
    for cmd in ("echo rev | xargs -n1 -I v gh pr view 1 -c -b x", "echo r | xargs -L1 -I e gh pr view 1 -b x"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed, "語の途中の印で投稿に変わる gh を通した: %r → %r" % (cmd, cands))
    for cmd in ("ls | xargs -n1 -I{} gh pr view {}", "ls | xargs -I a -I b gh pr view 1"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "読むだけの gh を止めた: %r → %r %r" % (cmd, blk, parsed))



# re.split・re.sub・re.subn の maxsplit・count・flags を位置で渡さない(Python 3.13 から DeprecationWarning が出て、フックの
# 標準エラーに毎回残る。前は gh api の宛先のパスを割る所で位置で渡していた)。動かして警告が出ないことと、書き方そのものを見る
@rule
def regex_split_counts_are_keywords() -> None:
    import ast
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        segs = g.api_endpoint_path("https://api.github.com/repos/o/r/issues?per_page=1")[0]
    check(segs == ["repos", "o", "r", "issues"], "宛先のパスを読み違えた: %r" % segs)
    hooks = os.path.join(ROOT, "gates", "hooks")
    # 入口と、隣の役目ごとに分けた部品(coldread_*.py・searchgate_*.py)も見る
    parts = sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(GATE)), "coldread_*.py")))
    sg_parts = sorted(glob.glob(os.path.join(hooks, "searchgate_*.py")))
    for path in (GATE, *parts, os.path.join(hooks, "dest-gate.py"), os.path.join(hooks, "search-gate.py"), *sg_parts):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "re" and node.func.attr in ("split", "sub", "subn")
                    and len(node.args) > (2 if node.func.attr == "split" else 3)):
                check(False, "%s の %d 行で re.%s の数を位置で渡した" % (os.path.basename(path), node.lineno, node.func.attr))



# GitHub Enterprise Server の REST の頭(`https://<host>/api/v3/`)を付けた gist の宛先も gist と見て、files[<名前>][content] を
# 本文として読む(前は頭の api・v3 を gist の語と比べ、中身を読まずに通した)。gist でない GHE の宛先は今までどおり本文と見ない
@rule
def ghe_gist_endpoints_are_gists() -> None:
    for cmd in ("gh api https://ghe.example.com/api/v3/gists -f 'files[a.md][content]=" + BODY + "'",
                "gh api /api/v3/gists/abc -X PATCH -f 'files[a.md][content]=" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "GHE の gist のファイルの中身を読まなかった: %r → %r %r" % (cmd[:60], blk, parsed))
    cands, blk, parsed = posting_bodies("gh api https://ghe.example.com/api/v3/repos/o/r/dispatches -f 'files[a][content]=x'", WORK)
    check(parsed and not cands and not blk, "gist でない GHE の宛先のフィールドを本文と読んだ: %r %r" % (cands, blk))



# xargs -I・find -exec が gh api の宛先のパスに差し込む語は、`graphql`・`gists`・`../../graphql` になって宛先の種類を変えうるので、
# 埋めた後に種類が変わると本文になるフィールド(graphql の query・gist の files[…][content])を運ぶときと、埋める前のパスで graphql か
# gist と決めたときは止める(前は埋める前のパスで REST と見て、mutation・gist の中身を読まずに通した)。語の途中の印の読むだけの宛先と、
# REST の body のフィールドは今までどおり
@rule
def inserted_words_in_api_paths_stop_bodies() -> None:
    mutation = "-f query='mutation{addComment(input:{subjectId:\"X\",body:\"" + BODY + "\"}){clientMutationId}}'"
    for cmd in ("echo graphql | xargs -I{} gh api /{} " + mutation,
                "echo graphql | xargs -I{} gh api https://api.github.com/{} " + mutation,
                "echo x | xargs -I{} gh api repos/o/r/issues/{}/comments " + mutation,
                "echo gists | xargs -I{} gh api /{} -f 'files[a][content]=" + BODY + "'",
                "echo x | xargs -I{} gh api https://ghe.example.com/api/v3/{} -F 'files[a][content]=@x.md'",
                "echo x | xargs -I{} gh api graphql/{}/.. -f body=hi",
                "find . -name graphql -exec gh api {} " + mutation + " \\;"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "宛先のパスに差し込む語の gh api を通した: %r → %r %r" % (cmd[:70], cands, blk))
    cands, blk, parsed = posting_bodies("ls | xargs -I{} gh api repos/o/r/pulls/{}/comments", WORK)
    check(parsed and not cands and not blk, "読むだけの gh api を止めた: %r %r" % (cands, blk))
    cands, blk, parsed = posting_bodies("ls | xargs -I{} gh api repos/o/r/issues/{}/comments -f body='" + BODY + "'", WORK)
    check(parsed and cands == [BODY] and not blk, "REST の body のフィールドの読み方が変わった: %r %r" % (cands, blk))
    cands, blk, parsed = posting_bodies("ls | xargs -I{} gh api 'search/issues?q={}' -f query=x", WORK)
    check(parsed and not blk, "? の後ろの差し込む語を宛先のパスと見た: %r" % (blk,))



# 引用した区切りの字(`')'`・`';'`)は、find の -name などの値の所でも -exec の中でも語と読み、後ろの -exec の gh の本文を読む(前は )
# をサブシェルの閉じと読み、gh を見落として通した)。値の所の ( で式が開いたと読んで止めすぎない。サブシェルの本当の閉じの後ろの gh は
# 別に読む
@rule
def quoted_separators_in_find_are_words() -> None:
    post = "gh pr comment 1 --body '" + BODY + "'"
    for cmd in (r"find fd -name ')' -exec %s \;", r"find fd -name ';' -exec %s \;", r"find fd -name x -exec echo \) \; -exec %s \;",
                r"find fd -name x -exec grep -q ')' {} \; -exec %s \;", r"find fd -exec echo '(' \; -exec %s \;",
                r"find fd ')' -exec %s \;", r"(find . -name ')' -exec %s \;)",
                r"case $x in a) find . -name ')' -exec %s \; ;; esac"):
        cands, blk, parsed = posting_bodies(cmd % post, WORK)
        check(parsed and cands == [BODY] and not blk, "引用した区切りの字の後ろの -exec の gh の本文を読まなかった: %r → %r %r" % (cmd, blk, parsed))
    for cmd in ("find . -name '(' -print; " + post, r"(find . -name x -exec true \;) && " + post,
                r"find . \( -name a -o -name b \) -print && " + post):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "find の後ろの gh を読まなかったか止めた: %r → %r %r" % (cmd, blk, parsed))



# find の -exec か式の括弧が開いたまま区切りが来て、後ろの gh を読み切れないときは、止める文に「find の -exec か括弧が
# 閉じていない」と書く(前は引用が正しいのに「引用が閉じていない等」と書き、どこを直せばよいか分からなかった)。置換の中の find も
# 同じ訳を返す。引用の閉じ忘れは今までどおりの文
@rule
def unclosed_find_exec_says_so() -> None:
    for cmd in ("find . -exec cat {} && gh pr comment 1 --body hi", "x=$(find . -exec cat {} && gh pr comment 1 --body hi)",
                r"find . \( -name a && gh pr comment 1 --body hi"):
        a = g.analyze(cmd, WORK)
        check(not a.parsed and a.why == g.FIND_OPEN_WHY, "find の閉じ忘れの訳を返さなかった: %r → %r" % (cmd, a.why))
        _, out = run_main(cmd, WORK)
        check(g.FIND_OPEN_WHY in out, "止める文に find の訳が無い: %r → %r" % (cmd, out[:200]))
    _, out = run_main("gh pr comment 1 --body 'hi", WORK)
    check("deny" in out and g.FIND_OPEN_WHY not in out, "引用の閉じ忘れの止める文が変わった: %r" % out[:200])



# 埋める前のパスが gist の gh api は、宛先のパスに差し込む語が在っても一律に止めない(inserted_words_in_api_paths_stop_bodies を止めすぎにしない)。読むだけの形
# (`… | xargs -I{} gh api gists/{}`・--jq・-X DELETE)は通し、body のフィールドは読む。gist のファイルの中身と query は今までどおり止め、
# 埋める前のパスが graphql の物も止める
@rule
def gist_reads_with_inserted_words_pass() -> None:
    for cmd in ("gh gist list | awk '{print $1}' | xargs -I{} gh api gists/{}",
                "gh gist list | awk '{print $1}' | xargs -I{} gh api gists/{} --jq '.files[].raw_url'",
                "gh gist list | awk '{print $1}' | xargs -I{} gh api -X DELETE gists/{}"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "読むだけの gist の gh api を止めた: %r → %r" % (cmd[:70], blk))
    for cmd in ("gh gist list | awk '{print $1}' | xargs -I{} gh api gists/{}/comments -f body='" + BODY + "'",
                "echo x | xargs -I{} gh api gists/{} -f body='" + BODY + "'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == [BODY] and not blk, "gist の宛先の body のフィールドを読まなかった: %r → %r %r" % (cmd[:70], cands, blk))
    for cmd in ("echo x | xargs -I{} gh api gists/{} -f 'files[a][content]=" + BODY + "'",
                "echo x | xargs -I{} gh api gists/{} -f query='mutation{x}'",
                "echo x | xargs -I{} gh api graphql/{}/.. --input q.json", "echo x | xargs -I{} gh api graphql/{}/.."):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "宛先のパスに差し込む語の gh api を通した: %r → %r %r" % (cmd[:70], cands, blk))



# gh gist edit の id の後ろの位置引数(- は標準入力)と -a は、gist のファイルの中身を置き換える・足すので、gist create の位置引数と
# 同じに読む(- はヒアドキュメントを読み、ローカルのファイルは止める。前はどちらも読まず、中身を読まずに通した)。位置引数も -a も無い形
# (エディタで直す)と、-d(説明)・-r(ファイルを消す)・-f(直すファイルを選ぶ)だけの形は、今までどおり本文と見ない
@rule
def gist_edit_positional_files_are_read() -> None:
    for cmd in ("gh gist edit abc --filename a.md x.md", "gh gist edit abc -f a.md x.md", "gh gist edit abc x.md",
                "gh gist edit abc -a new.md", "gh gist edit --add=new.md", "gh gist edit abc --filename=a.md -- x.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and bool(blk), "gh gist edit のローカルのファイルを通した: %r → %r %r" % (cmd, cands, parsed))
    for cmd in ("gh gist edit abc -f a.md - <<'E'\n%s\nE", "gh gist edit abc -fa.md - <<'E'\n%s\nE",
                "gh gist edit abc -a new.md - <<'E'\n%s\nE"):
        cands, blk, parsed = posting_bodies(cmd % BODY, WORK)
        check(parsed and cands == [BODY] and not blk, "gh gist edit の標準入力の中身を読まなかった: %r → %r %r" % (cmd, cands, blk))
    for cmd in ("gh gist edit abc", "gh gist edit", "gh gist edit abc -d '" + BODY + "'", "gh gist edit abc -r a.md",
                "gh gist edit abc -f a.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "本文を運ばない gh gist edit を止めたか読んだ: %r → %r %r" % (cmd[:60], cands, blk))



# xargs・find -exec が足す語・差し込む語は、本文・コメント・メッセージの旗を持たない gh のサブコマンド(gist view・list、run rerun・
# cancel・watch・download、workflow view・list、cache list・delete、pr checkout)では投稿にならないので止めない(前は FED_READ_SUBS に
# 無く、`gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw` まで止めていた)。本文を運びうる pr edit・issue close などは今までどおり止める
@rule
def fed_words_to_read_only_subcommands_pass() -> None:
    for cmd in ("gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw", "gh gist list | cut -f1 | xargs -n1 gh gist view",
                "echo 1 | xargs -I{} gh run rerun {} --failed", "echo 1 | xargs -n1 gh run cancel", "echo 1 | xargs -n1 gh run watch",
                "echo 1 | xargs -I{} gh run download {}", "echo ci.yml | xargs -I{} gh workflow view {}",
                "echo x | xargs gh workflow list", "echo x | xargs gh gist list", "echo x | xargs gh cache list",
                "echo 1 | xargs -I{} gh cache delete {}", "echo 1 | xargs -I{} gh pr checkout {}",
                r"find . -name '*.id' -exec gh gist view {} \;"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "本文の旗を持たない gh の xargs を止めた: %r → %r %r" % (cmd, blk, parsed))
    for cmd in ("echo 1 | xargs gh pr edit --body x", "echo 1 | xargs -I{} gh pr edit {} --add-label x", "echo 1 | xargs -n1 gh issue close",
                "echo 1 | xargs -n1 gh pr merge", "echo 1 | xargs -I{} gh issue edit {} --add-label x",
                "echo 1 | xargs -I{} gh gist edit {} -", "echo 1 | xargs -I{} gh gist create {}"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or bool(blk), "本文を運びうる gh の xargs を通した: %r → %r %r" % (cmd, cands, parsed))
