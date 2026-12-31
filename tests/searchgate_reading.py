"""searchgate の試験の部品: コマンドの字の読み。置き換え（$( )・` `）の中と後ろ・前置きのコマンド（xargs・parallel など）・
find の式・ヒアドキュメント・シェルに渡す台本を読み、長い字や深い入れ子も時間内に読み切る。"""
import os
import random
import unittest

from searchgate_hook import HOME, WORK, cpu_used, posix_cd, run


# 手書きの台本に在る形。(乱数がこれより小さければ選ぶ, 行の並び)。{s} はディレクトリ、{n} はそれまでの行の数に替わる
_SCRIPT_PARTS = (
    (0.15, ('cd "$ROOT/{s}"', 'rg -n "TODO" . | head -5 || true', 'cd "$ROOT"')),
    (0.25, ('if [ -d {s} ]; then', '  cd {s}', '  find . -name "*.py" -newer Makefile | wc -l', '  cd - >/dev/null', 'fi')),
    (0.35, ('for f in $(find {s} -name "*.sh"); do', '  echo "checking $f"', '  shellcheck "$f" || echo "fail $f"', 'done')),
    (0.45, ('count=$(grep -rc "import" {s} | wc -l)', 'echo "count=$count"')),
    (0.55, ('pushd {s} >/dev/null', 'fd -e md . | xargs wc -l', 'popd >/dev/null')),
    (0.65, ('while read -r line; do', '  echo "$line" | cut -d: -f1', 'done < <(rg -l "fixme" {s})')),
    (0.72, ('(cd {s} && make -s test) || echo "make failed"',)),
    (0.8, ('ver=$(python3 -c "import sys; print(sys.version)")', 'echo "$ver $(date +%s) $(basename "$PWD")"')),
    (0.88, ('case "$1" in', '  build) make;;', '  test) "$ROOT/scripts/test.sh" {s};;', '  *) echo usage;;', 'esac')),
    (1.0, ('f{n}() {', '  local d="$1"', '  grep -rn "def " "$d" | head', '}', 'f{n} {s}')),
)


def _long_script() -> str:
    """cd と置換の多い 600 行ほどの手書きの台本。末尾で src を探す。"""
    rand = random.Random(1)
    subs = ["src", "tests", "docs", "pkg/a", "pkg/b", "tools", "web/app"]
    lines = ['#!/bin/bash', 'set -euo pipefail', 'ROOT="$(git rev-parse --show-toplevel)"', 'cd "$ROOT"']
    while len(lines) < 600:
        r, s = rand.random(), rand.choice(subs)
        part = next(part for limit, part in _SCRIPT_PARTS if r < limit)
        n = str(len(lines))
        lines += [x.replace("{s}", s).replace("{n}", n) for x in part]
    return "\n".join(lines + ['rg -n "main" src'])


class BashReading(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_substitution_runs_in_the_cwd_of_its_command(self) -> None:
        # $( ) の中は、それを持つコマンドの場所(前の cd)と変数で走る
        self.assertIsNotNone(run("Bash", {"command": 'cd / && echo "$(find . -name x)"'})[0])
        self.assertIsNotNone(run("Bash", {"command": 'D=/; echo "$(find $D -name x)"'})[0])
        self.assertIsNotNone(run("Bash", {"command": "cd ~ && for f in $(find . -name '*.json'); do echo; done"})[0])
        self.assertIsNone(run("Bash", {"command": 'cd /tmp && echo "$(find . -name foo)"'}, cwd=HOME)[0])

    def test_wrappers_after_hops_are_skipped(self) -> None:
        # nice・sudo の後ろの timeout・env も前置きとして飛ばす
        self.assertIsNotNone(run("Bash", {"command": "nice -n 19 timeout 300 find / -name x"})[0])
        self.assertIsNotNone(run("Bash", {"command": "sudo env X=1 find / -name x"})[0])

    def test_bare_substitution_after_a_wrapper_is_skipped(self) -> None:
        # env・sudo の後ろの引用の外の置換だけの語(`env $(cat .env | xargs)`)は代入と同じに越え、後ろのコマンドを見る
        # (前は置換を語に留めた後、その語をコマンド名と読み、後ろの find・rg を見ずに通していた。タスク cae1e2)
        for command in posix_cd(("env $(cat .env | xargs) find / -name x", "sudo env $(cat .env) rg foo /",
                                 'env $(cat .env) sh -c "cd / && find ."')):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        self.assertIsNone(run("Bash", {"command": "env $(cat .env | xargs) find . -name x"})[0])
        # 前置の無い頭の展開だけの語(`$(true)`・`$SUDO`・`` `true` ``)も越える。展開は空にも前置にもなりうるので、後ろの語を
        # コマンドと見て読む(前はその語をコマンド名と読んで通していた)
        for command in ("$(true) find / -name x", "$(: ) rg foo /", "$SUDO find / -name x", "${X} rg foo ~",
                        "`true` rg foo /", "$(true) env X=1 rg foo /"):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("$(true) find . -name x", "$(cd /) rg foo .", "$SUDO rg foo src"):
            self.assertIsNone(run("Bash", {"command": command})[0], command)
        # 頭の展開だけの語の後ろの cd も行き先を見る(前は cd を見ず、`$(true) cd /; rg foo .` を作業場の中の . と読んで通していた)
        for command in posix_cd(("$(true) cd /; rg foo .", "$X cd ~ && rg foo .", "`true` cd /; find . -name x")):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("$(true) cd src; rg foo .", "echo cd /; rg foo ."):
            self.assertIsNone(run("Bash", {"command": command})[0], command)

    def test_assignments_only_command_reads_earlier_assignments(self) -> None:
        # 代入だけのコマンド(`D=/ x=$(rg foo $D)`)は左から順に代入するので、後ろの語の $( ) は前の語の代入を見て起点を解く
        # (前は前の語の値を知らず、起点の $D を解けずに通していた。タスク cae1e2)
        for command in ("D=/ x=$(rg foo $D)", "d=~ out=$(grep -rl foo $d)", 'D=/ x="$(find $D -name y)"',
                        "D=/ x=$(echo $(rg foo $D))", "D=/ x=$(rg foo $D) >/dev/null",
                        "D=/ bash -c 'find $D -name x' > log"):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("D=src x=$(rg foo $D)", "x=$(rg foo $D) D=/", "D=/; D=src x=$(rg foo $D)", "D=/ rg foo $D",
                        "D=src bash -c 'find $D -name x' > log"):
            self.assertIsNone(run("Bash", {"command": command})[0], command)
        # コマンドの前に並べた代入の語も同じ(前は代入だけのコマンドでしか前の語を見ず、`D=/ x=$(rg foo $D) true` を通していた)。
        # env の後ろの語は代入より先に展開するので、前の D=/ を見ない(前は `D=/ env x=$(rg foo $D)` を代入だけと読んで止めていた)
        for command in ("D=/ x=$(rg foo $D) true", "D=/ x=$(rg foo $D) y=1 make", 'D=/ x="$(rg foo $D)" true'):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("D=src x=$(rg foo $D) true", "D=/ env x=$(rg foo $D)", "x=$(rg foo $D) D=/ true"):
            self.assertIsNone(run("Bash", {"command": command})[0], command)

    def test_backticks_inside_a_bare_substitution_are_read(self) -> None:
        # 引用の外の $( … ) の中の ` … ` も読む(中に ` が在るとトークン化が単純コマンドに割り、割った語は ` の中身を持たない。
        # 前は外の読み直しが $( … ) ごと飛ばし、`x=$(echo `rg foo /`)` を通していた。タスク cae1e2)
        for command in posix_cd(("x=$(echo `rg foo /`)", "x=$(cd / && n=`find . -name x`)", "x=$(echo $(echo `rg foo /`))",
                                 "cat <(echo `find / -name x`)")):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("x=$(echo `rg foo src`)", "x=$(cd ~/p && n=`find . -name x`)"):
            self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0], command)

    def test_quoted_close_parens_do_not_end_a_substitution(self) -> None:
        # 置換の中の引用の中の ) では置換を閉じない(前は引用を見ずに数え、' の中の ) で閉じたと読んで、後ろの ` … ` と rg を
        # 単一引用の中と見て通していた)
        for command in ("x=$(echo ')' `rg foo /`)", "x=$(printf '%s)' `rg foo /`)", "echo \"$(printf '%s)\\n' x; rg foo /)\"",
                        'x=$(echo ")" `rg foo /`)', 'x=$(echo "(" `rg foo /`)'):
            self.assertIsNotNone(run("Bash", {"command": command})[0], command)
        for command in ("x=$(echo ')' `rg foo src`)", "echo \"$(printf '%s)\\n' x; rg foo src)\""):
            self.assertIsNone(run("Bash", {"command": command})[0], command)

    def test_quoted_open_parens_do_not_keep_a_substitution_open(self) -> None:
        # 置換の中の引用の中や \ の後の ( では置換を開いたままにしない(前は引用を見ない数え方の閉じない遠い所まで中身と読み、
        # 後ろの ` … ` を外のコマンドとして見ずに通していた。タスク cae1e2)
        for command, cwd in posix_cd((("x=$(sed 's/(.*//' f); n=`rg foo /`", WORK), ("x=$(grep -c '(' f); n=`find / -name x`", WORK),
                                      ("echo \"$(echo '(')\"; echo `rg foo /`", WORK), ("x=$(echo \\(); n=`rg foo /`", WORK),
                                      ("x=$(echo '(' ); cd /; y=`rg foo .`", WORK),
                                      ("cd ~ && x=$(git log --format='%s (%h' -1); n=`rg -l TODO .`", HOME))):
            self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0], command)
        for command in ("x=$(sed 's/(.*//' f); n=`rg foo src`", "x=$(echo \\(); n=`rg foo src`"):
            self.assertIsNone(run("Bash", {"command": command})[0], command)
        # 引用を見る閉じが case の型・${ } の中の ) で手前に来ても、数え方の中身も読む(タスク cae1e2)
        for command in ('x="$(echo "(" ; case a in a) :;; esac; rg foo /)"', "echo \"$(echo '(' ; case $x in a) :;; esac; find / -name x)\"",
                        'echo "$(echo "(" ${x:-)} ; rg foo /)"'):
            self.assertIsNotNone(run("Bash", {"command": command}, cwd=WORK)[0], command)

    def test_an_unclosed_count_is_not_read_to_the_end(self) -> None:
        # 数え方が閉じないときは、終わりまでを中身として読まない。後ろの引用の中の字をコマンドと読まず、引用した ( を持つ置換を
        # 600 並べた語も時間切れの前に読み終える(タスク cae1e2)
        for command in ("echo \"$(echo '(')\"; git commit -m \"note; find / -name x\"", "n=$(printf '(('); git commit -m \"fix; rg foo /\"",
                        'x="$(echo "(" ; true)" rg foo src', "x=\"$(grep -c '(' f)\"; echo \"hint; rg foo /\"",
                        "x=\"$(echo \"(\")\"; echo '\"; rg foo /'"):
            self.assertIsNone(run("Bash", {"command": command}, cwd=WORK)[0], command)
        started = cpu_used()
        self.assertIsNotNone(run("Bash", {"command": 'echo "' + "$(echo '(')" * 600 + '"; rg foo /'}, cwd=WORK)[0])
        self.assertLess(cpu_used() - started, 10)

    def test_words_after_an_early_close_by_quotes_are_read(self) -> None:
        # 数え方が閉じなくても、引用を見る閉じの後ろの、外の読みが引用の中と見て飛ばす字は読む(commit bf89c7f2 で読むのを
        # やめたとき、引用した ( を 2 つ持ち case の型か ${y%)} で手前に閉じる置換の、後ろの rg を落としていた。タスク cae1e2)
        for command in ('x="$(echo "((" ; case a in a) :;; esac; rg foo /)"', "x=\"$(grep -c '((' f; case $a in y) :;; esac; rg foo /)\"",
                        'x="$(echo "(("; echo ${y%)}; rg foo /)"', "x=\"$(sed 's/(//;s/(//' f; echo ${y%)}; find / -name x)\"",
                        # 手前の閉じの後ろに " や ` … ` が在っても読む(次の " の手前まで読む形では落としていた)
                        'x="$(echo "(("; case a in a) :;; esac; echo "hi"; rg foo /)"', 'x="$(echo "(("; case a in a) :;; esac; echo `date`; rg foo /)"',
                        'x="$(echo "(("; echo ${y%)}; echo "z"; find / -name x)"',
                        # 外の閉じの " の後ろに字が続いても読む(終わりの 1 字を落とすだけでは、中の rg を引用の中と読んでいた)
                        'x="$(echo "((" ; case a in a) :;; esac; echo "hi"; rg foo /)"; echo ok',
                        'echo "$(echo "((" ; case a in a) :;; esac; echo "hi"; rg foo /)" && echo ok',
                        # 中に " を持つ二重引用の中の置換の後ろのコマンドも、語の切れ目を bash に合わせて見る(前は ( をコマンドの名前と読み、
                        # 後ろの find・rg を引数と見て通していた)
                        'x="$(echo "(" ; true)" find / -name x', 'x="$(echo ")" ; true)" rg foo /', 'x="$(echo "(" ; true)" xargs rg foo /',
                        # 中に空白か ; を持つ ` … ` を前置きの代入に置いた後ろのコマンドも見る(前は ` … ` が空白で割れ、find を引数と見ていた)
                        'x=`echo a` find / -name x', 'x=`echo a; echo b` find / -name x', 'FOO=1 x=`echo a` rg foo ~',
                        'x=`git rev-parse HEAD` sudo rg foo /',
                        # 置換の閉じの後ろに字が続いてから外の " が閉じる形も、" の手前で切って読む
                        'x="$(echo "((" ; case a in a) :;; esac; rg foo /) tail"; echo ok',
                        'x="$(echo "((" ; case a in a) :;; esac; ' + 'echo "1"; ' * 12 + 'rg foo /) tail"; echo ok'):
            self.assertIsNotNone(run("Bash", {"command": command}, cwd=WORK)[0], command)
        for command in ('x=`git rev-parse HEAD` rg foo src', "v=`git log -1 --format='%s'`; echo \"$v\""):
            self.assertIsNone(run("Bash", {"command": command}, cwd=WORK)[0], command)

    def test_unclosed_substitutions_in_long_words_are_read_in_time(self) -> None:
        # 閉じない置換の後ろの " を全部は切らず、初めの 16 個と、) の後ろの次の " でだけ切る(" ごとに切ると、後ろに echo "step" を 150 行続けた 11KB の
        # 台本で読んだ量が予算に当たり、止めていた。タスク cae1e2)
        script = 'echo "count: $(grep -c "(" f.txt) done"\n' + 'echo "step"; grep -rn "foo" src/ | head -5\nfind . -name "*.py" | wc -l\n' * 150
        self.assertIsNone(run("Bash", {"command": script}, cwd=WORK)[0])
        # 閉じない $( を 9000 並べた 99KB の語も、$( ごとに終わりまで数え直さず、時間切れの前に読み終える(タスク cae1e2)
        started = cpu_used()
        self.assertIsNotNone(run("Bash", {"command": 'echo "' + "$(echo '(')" * 9000 + '"; rg foo /'}, cwd=WORK)[0])
        self.assertIsNone(run("Bash", {"command": 'echo "' + "$(echo '(')" * 9000 + '"; rg foo src'}, cwd=WORK)[0])
        self.assertLess(cpu_used() - started, 10)

    def test_parallel_runs_the_command_after_it(self) -> None:
        # GNU parallel の後ろのコマンドも見る。値を取る旗(-j 4・-S host)の値は飛ばし、::: の後ろの値はコマンドに足して走る
        # (前は parallel を前置と見ず、`parallel rg {} / ::: foo bar` を通していた)
        for command in ("parallel rg {} / ::: foo bar", "parallel -j 4 rg foo ::: / ~", "parallel find / -name {} ::: a b",
                        "parallel find {} -name x ::: / ~", "parallel --jobs 4 grep -rn x / ::: a", "ls | parallel -j4 rg x /",
                        "parallel -S host1 find / -name x"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 探さないコマンド・作業場の中の値・標準入力やファイルから値を読む形は通す
        for command in ("parallel gzip ::: *.log", "parallel -j 8 gzip ::: *.log", "parallel rg -l {} ::: TODO FIXME",
                        "parallel -j4 find {} -name '*.py' ::: src tests", "ls *.txt | parallel grep -r foo",
                        "parallel rg foo :::: list.txt"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])

    def test_long_and_bundled_flags_of_xargs_and_parallel_take_their_values(self) -> None:
        # xargs の長い形の旗(--arg-file・--delimiter など)と parallel の値を取る旗(--block-size など)と、束ねた 1 字の旗
        # (-0n 2・-kS host)の値を飛ばす(前は値をコマンドと読み、後ろの rg を見落とした)
        for command in ("xargs --arg-file list rg foo /", "xargs --delimiter , rg foo /", "xargs --max-args 2 rg foo /",
                        "xargs --max-procs 4 find / -name x", "xargs --process-slot-var S rg foo /",
                        "xargs -0n 2 rg foo /", "parallel --block-size 1M rg foo ::: /", "parallel --pipe --block 1M rg foo /",
                        "parallel -kS host rg foo ::: /", "parallel --max-lines rg foo ::: /",
                        "parallel --max-lines 3 rg foo ::: /"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 作業場の中を探す形と、値を = で付けた形・数だけを取る旗(-l 3)は通す
        for command in ("xargs --max-args=2 rg foo", "xargs --arg-file list rg foo src", "xargs -0n 2 rg foo src",
                        "parallel --block-size 1M rg foo ::: src", "parallel -l 3 rg foo ::: src", "sudo -Eu root rg foo src",
                        "nice -n19 rg foo src", "xargs -r0 rg foo"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])

    def test_parallel_runs_a_one_word_command_through_the_shell(self) -> None:
        # 1 語の文字列で渡したコマンド・シェルに渡すコマンド・コマンドの無い parallel は、::: の値を {} に入れるか後ろに足した
        # 文字列をシェルが走らせる(前は 1 語のコマンドを名前と読み、どれも通していた)
        for command in ('parallel "rg foo {}" ::: /', "parallel 'find {} -name x' ::: /",
                        "parallel bash -c 'find {} -name x' ::: /", 'parallel ::: "find / -name x"',
                        "parallel -j4 'rg foo {}' ::: src /", 'parallel "rg foo" ::: /', "parallel ::: find ::: /"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 探さないコマンド・作業場の中の値・標準入力やファイルから読む値(決まらない)は通す
        for command in ("parallel gzip ::: *.log", 'parallel -j4 "gzip {}" ::: *.log', "ls | parallel rg foo {}",
                        'parallel "rg foo {}" ::: src lib', 'ls | parallel "rg foo {}"', 'parallel "rg foo {}" :::: list.txt',
                        "parallel bash -c 'echo {}' ::: a b", 'parallel ::: "echo a" "echo b"'):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])

    def test_wrappers_written_as_full_paths_are_skipped(self) -> None:
        for command in ("/usr/bin/time find / -name x", "/usr/bin/env find / -name x", "/usr/bin/timeout 60 find / -name x"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])

    def test_find_paths_after_the_expression_are_read(self) -> None:
        # Claude Code の find は bfs で走り、式の後ろに書いたパスも起点にする
        for command in ("find -name x /", "find . -name x /", "find -maxdepth 3 ~", "find . -type f -name '*.json' /Users"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 値を取る式の値(-path の値・-newer のファイル)と -exec の中は起点でない
        for command in ('find . -path "/Users/me/*" -name x', "find src -name '*.py' -newer Makefile",
                        "find . -name x -exec grep -l y {} \\;"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])

    def test_find_exec_after_a_closing_semicolon_and_a_parenthesis_is_read(self) -> None:
        # -exec の閉じの \; と式の括弧が並んでも、後ろの -exec を繋いで読む。-exec は `{} +` の + か ; でだけ閉じる(前は
        # 区切りの組で見て割れた後ろを読まず、+ の語でも閉じたと見て、どれも通していた)
        for command in ("find . \\( -name a -exec true \\; \\) -exec rg x / \\;",
                        "find . -exec true \\; \\( -exec rg x / \\; \\)", "find . -exec echo + \\; -exec rg x / \\;"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 括弧か -exec が開いたまま区切りが来て繋ぎ切れず、後ろに探すツールの語が在れば止める(読み切れない)
        self.assertIsNotNone(run("Bash", {"command": "find . -exec true && rg x src"})[0])
        # 閉じた -exec・式の括弧の後ろの区切りと、作業場の中の探すコマンドは通す
        for command in ("find . -exec rg x {} + ; rg y src", "find . -exec true \\; \\( -name a \\) -exec rg x {} \\;",
                        "find . -exec echo + \\; -print", "find . -exec echo {} \\; && rg x src",
                        "find . -exec true && echo done"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])

    def test_find_exec_closes_only_at_a_plus_after_braces(self) -> None:
        # -exec の後ろのコマンドの引数の + は閉じでない(前は + で閉じたと見て、後ろの / を find の式の語と読んで通していた)
        for command in ("find . -exec rg + -newer / \\;", "find . -exec echo + \\; -name x /", "find . -exec rg x {} + /"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # {} の直後の + と ; で閉じた -exec と、引数に + を持つ作業場の中のコマンドは通す
        for command in ("find . -name '*.py' -exec rg -l x {} +", "find . -exec rg -l x {} + -name y",
                        "find src -exec grep -l + {} +", "find . -exec echo + \\; -print"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])

    def test_quoted_substitutions_are_text(self) -> None:
        # 単一引用の中と \ の後の $( )・` ` は、シェルが走らせない字(commit の本文に書いたコマンドの例で止めない)
        for command in ("git commit -m 'x $(rg foo /) y'", "git commit -m 'x `rg foo /` y'", 'echo "\\$(rg foo /)"',
                        "echo '$(rg foo /)'\"$(rg foo src)\"", "echo '`'; echo '$(find / -name x)'"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])
        # 二重引用の中と引用の外の置換は走る。同じ語に字のままの $( が在っても、走る方を見落とさない
        for command in ('git commit -m "x $(rg foo /) y"', 'git commit -m "x `rg foo /` y"', "echo '$('\"$(rg foo /)\"",
                        "echo '$(date)'$(rg foo /)", "git commit -m \"it's $(rg foo /)\""):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])

    def test_words_joined_for_a_shell_are_read_again(self) -> None:
        # bash -c・eval・parallel・シェルの標準入力に渡した字は、渡し先のシェルがもう 1 度読むので、引用した置換と区切りも走る。
        # 引用した区切りは、受け取ったコマンドの名前に依らず、シェルに渡されうると見る
        for command in posix_cd(("bash -c 'x=$(rg foo /)'", "eval 'echo $(rg foo /)'", "echo '$(rg foo /)' | sh", "eval cd / '&&' rg foo .",
                                 "parallel cd {} '&&' rg foo . ::: /", "parallel echo '$(rg foo /)' ::: 1",
                                 "watch true ';' find / -name x", "timeout 9 watch true \\; rg foo /",
                                 "D=/; watch true ';' find \"$D\" -name x", "watch '(' rg foo / ')'")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        for command in ("eval cd src '&&' rg foo .", "parallel cd {} '&&' rg foo . ::: src", "parallel rg '(a|b)' {} ::: src",
                        "watch true ';' rg foo src", "cut -d '|' -f1 x; rg foo src", "D=src; watch true ';' rg foo \"$D\"", "rg ';' src"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])

    def test_quoted_closing_parenthesis_is_not_a_subshell_close(self) -> None:
        # 引用か \ の後の閉じ括弧(`')'`・`\)`)は語と見る(前はサブシェルの閉じと見て、find の後ろを読まず、cd が後ろに届かないと
        # 読んで通していた)
        for command in posix_cd(("find fd -name ')' -exec rg x / \\;", "find fd -exec echo \\) \\; -exec rg x / \\;",
                                 "cd /; echo ')'; rg x .", "cd / && echo ')' && rg x .",
                                 "echo ')'; find fd -name ')' -exec rg x / \\;", "(find . -name x) && rg y /")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])
        # 本物のサブシェルの閉じと、括弧の字を探す作業場の中のコマンドは通す
        for command in ("find . -name ')' -print", "find fd -exec echo \\) \\; -print", "(find . -name x); rg y src",
                        "(cd /; echo ')'); rg x .", "(cd /tmp); rg x .", "echo ')'; rg x src"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/repo")[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_process_substitution_after_a_redirect_is_a_subshell(self) -> None:
        # リダイレクトの行き先のプロセス置換(`< <(…)`・`> >(…)`)は別のプロセスで、中の cd は後ろに届かない(前は `<(` ごと
        # 読み飛ばして中の語を外のコマンドに繋ぎ、`(` を数えず、中の cd が後ろに届くと読んでホームの `rg foo .` を通していた)
        for command, cwd in (("mapfile -t a < <(cd src && ls); rg foo .", HOME), ("cat < <(cd src; ls); rg foo .", HOME),
                             ("echo hi > >(cd src; cat); rg foo .", HOME), ("cd /; exec > >(tee log) 2>&1; rg x .", WORK),
                             ("cat < <(rg foo /)", WORK)):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        for command in ("cat < <(cd /; ls); rg foo src", 'while read f; do rg foo "$f"; done < <(ls)', "cat < <(rg foo .)"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=WORK)[0])

    def test_words_after_an_unquoted_substitution_belong_to_the_same_command(self) -> None:
        # 引用の外の `$( )`・`<( )` の閉じの後ろの語も同じコマンドの語(前は ( を区切りと読み、閉じの ) の後ろを別のコマンドに割って、
        # 作業場の中の `rg $(cat pat.txt) /` の起点 / を見なかった)。置換の中の探すコマンドと cd は今までどおり読む
        for command in posix_cd(("rg $(cat pat.txt) /", 'grep -r "$(cat p)" /', "rg foo < <(echo) /", "grep -r $((1+1)) /",
                                 "echo $(cd /; rg foo .)", "x=$(echo $(rg foo /))")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=WORK)[0])
        for command in ("cd $(git rev-parse --show-toplevel) && rg x .", "rg $(cat pat.txt) src", "rg foo < <(echo) src"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=WORK)[0])

    def test_nested_substitutions_after_maybe_cds_stop_before_the_timeout(self) -> None:
        # $( ) の中身は外のコマンドの走りうる cwd ごとに読み直すので、走るとは限らない cd の後の入れ子の $( ) は掛け算で増える
        # (前は 7 段で 2 分かかり、時間切れは通す)。cd の無いコマンドを並べた長い 1 本も、cd をたどる数が増える(前は 2 万本で
        # 40 秒)。どちらも時間切れの前に、読み切れないとして止める
        nest = "rg foo src"
        for _ in range(7):
            nest = "[ -d a ] && cd a; [ -d b ] && cd b; [ -d c ] && cd c; echo $(%s)" % nest
        for command in (nest, ":; " * 20000 + "rg foo src"):
            with self.subTest(command=command[:40]):
                started = cpu_used()
                self.assertIn("読み切れない", run("Bash", {"command": command})[0] or "")
                self.assertLess(cpu_used() - started, 15)
        # 浅い入れ子と、cd の無いコマンドを数千本並べた 1 本は今までどおり読み切る
        shallow = "rg foo src"
        for _ in range(3):
            shallow = "[ -d a ] && cd a; [ -d b ] && cd b; [ -d c ] && cd c; echo $(%s)" % shallow
        for command in (shallow, ":; " * 3000 + "rg foo src"):
            with self.subTest(command=command[:40]):
                self.assertIsNone(run("Bash", {"command": command})[0])
        self.assertIsNotNone(run("Bash", {"command": shallow.replace("src", "/")})[0])

    def test_many_unclosed_substitutions_are_read_before_the_timeout(self) -> None:
        # 閉じない $( が多く並んでも、閉じる所を $( ごとに初めから読み直さない(前は字の数の 2 乗の時間がかかり、10 万字の
        # ヒアドキュメントで 60 秒・二重引用で 40 秒を超え、フックの時間切れで後ろの rg foo / を通していた。タスク cae1e2)
        for command in ("cat <<EOF >/dev/null\n" + "$($\\)" * 20000 + "\nEOF\nrg foo /",
                        'echo "' + "$(\\)" * 25000 + '"; rg foo /'):
            with self.subTest(command=command[:40]):
                started = cpu_used()
                self.assertIsNotNone(run("Bash", {"command": command})[0])
                self.assertLess(cpu_used() - started, 10)

    def test_long_scripts_with_cds_and_assignments_are_read_to_the_end(self) -> None:
        # cd と置換の多い数百行の手書きの台本は読み切って通す。前は、代入だけのコマンドの語の置換を 2 度読み直し、cd ごとの
        # 場所の動きも cd の後ろのコマンドごとに引き直していたので、600 行の台本と、`a=$(pwd) b=$(rg -c x .)` の並ぶ 100 行を
        # 読み切れないとして止めていた
        script = _long_script()
        multi = "\n".join(["cd ~/src/repo"] + ["cd pkg/a%d && a=$(pwd) b=$(rg -c x .) c=$(git log -1) && cd ../.." % i
                                               for i in range(100)])
        for command in (script, multi):
            with self.subTest(command=command[-60:]):
                started = cpu_used()
                self.assertIsNone(run("Bash", {"command": command})[0])
                self.assertLess(cpu_used() - started, 10)
        # 読み切った上で、末尾の / からの探しと、代入の語の置換の中の / からの探しは今までどおり止める
        self.assertIsNotNone(run("Bash", {"command": script + "\nrg foo /"})[0])
        self.assertIsNotNone(run("Bash", {"command": multi + "\na=$(pwd) b=$(rg -c x /)"})[0])

    def test_contents_past_the_deepest_level_are_not_passed_unread(self) -> None:
        # 読む段の終わり(8 段)より深い二重引用の中の $( )・bash -c に探すツールの語が在れば、読み切れないとして止める(前は黙って
        # 通していた)。探すツールの語の無い深い入れ子は今までどおり通す
        def wrap(inner: str, levels: int) -> str:
            for _ in range(levels):
                inner = "echo $(%s)" % inner
            return inner
        for command in (wrap('echo "$(rg foo /)"', 8), wrap("bash -c 'rg foo /'", 8), wrap('echo "$(find / -name x)"', 11)):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        self.assertIsNone(run("Bash", {"command": wrap('echo "$(echo hi)"', 10) + "; rg foo src"})[0])

    def test_heredocs_inside_a_substitution_are_read(self) -> None:
        # $( )・<( ) の中のヒアドキュメントの本文も読む(中のシェルが走らせる本文と、区切りを引用しない本文の $( ))。前は中身を
        # 読み直すときに本文を持たず、`x=$(bash <<'EOF'` の本文の rg foo / を通していた。区切りを引用した本文の字は今までどおり通す
        for command in posix_cd(("x=$(bash <<'EOF'\nrg foo /\nEOF\n)", "x=$(sh -s <<EOF\nfind / -name x\nEOF\n)",
                                 "for f in $(cat <<EOF\n$(find / -name '*.log')\nEOF\n); do echo $f; done",
                                 "diff <(cat <<EOF\n$(rg foo /)\nEOF\n) b", "x=$(bash <<'EOF'\ncd /\nrg foo .\nEOF\n)",
                                 "x=\"$(bash <<'EOF'\nrg foo /\nEOF\n)\"", "echo \"$(cat <<EOF\n$(rg foo /)\nEOF\n)\"",
                                 "x=`bash <<'EOF'\nrg foo /\nEOF\n`")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        for command in ("x=$(cat <<'EOF'\nrg foo /\nEOF\n)", "x=$(bash <<'EOF'\nrg foo src\nEOF\n)"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])

    def test_fd_exec_command_is_read(self) -> None:
        # fd の -x・-X・--exec・--exec-batch の後ろのコマンドも探すコマンドとして読む(前は読まず、`fd foo -x rg y / {}` を通していた)
        for command in ("fd foo -x rg y / {}", "fd -e py -X rg -l foo /", "fd -Hx rg y /", "fd --exec=rg y /",
                        "fd --exec-batch rg -l foo ~", "fd -e x foo -x find / -name {}", 'fd -e x foo -x sh -c "rg y /"',
                        "fd foo / -x echo"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # fd が見つけた物({})や作業場の中を探すコマンド、旗の値の x、; の後ろの fd の起点は通す
        for command in ("fd foo -x rg y {}", "fd -e py -X rg -l foo", "fd -e x foo", "fd -tf -x wc -l",
                        "fd foo -x echo {} \\; src"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])
        # 置き換えの印の無いコマンドには fd が {} を足すので、ホームで打っても見つけた物だけを探す(前は止めていた)。fd そのものが
        # / やホームを探す形と、印の外で / やホームを渡す形・中の殻が cwd を探す形は今までどおり止める
        for command in ("fd -e py . ~/src/repo -x rg -l TODO", "fd . src -X rg TODO", "fd . src -x grep -rl foo",
                        "fd . src -x rg TODO {//}"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])
        for command in ("fd . / -x rg TODO", "fd . -x rg TODO", "fd . src -x rg TODO ~ {}", "fd . src -x sh -c 'rg TODO'"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    def test_grep_with_a_number_flag_is_recursive(self) -> None:
        # Claude Code の grep は ugrep で走り、-NUM と --depth は下をたどる深さ
        self.assertIsNotNone(run("Bash", {"command": "git log | grep -5 needle"}, cwd=HOME)[0])
        for command in ("grep -9 needle ~", "grep --depth=5 needle /", "grep -5r needle /", "rgrep needle /"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        self.assertIsNone(run("Bash", {"command": "grep -5 needle file.txt"})[0])
        self.assertIsNone(run("Bash", {"command": "grep -A5 needle file.txt"})[0])

    def test_scripts_given_to_a_shell_are_read(self) -> None:
        # stdin に渡すスクリプト・bash -c と eval の中の外の変数・名前付きのホーム
        for command in posix_cd(("bash <<'EOF'\nfind / -name x\nEOF", "sh -s <<EOF\nfind / -name x\nEOF",
                                 'D=/; bash -c "find $D -name x"', 'D=/; eval "find $D -name x"', "D=/; eval 'find $D -name x'",
                                 "export D=/; bash -c 'find $D -name x'", "D=/ bash -c 'find $D -name x'",
                                 "D=/ bash <<'EOF'\nfind $D -name x\nEOF",
                                 "D=/ timeout 60 bash -c 'find $D -name x'", "env D=/ sh -c 'find \"$D\" -name x'",
                                 "echo \"it's\"; D=/; bash -c 'find $D -name x'", "printf 'cd /\\nfind . -name x\\n' | sh",
                                 "find ~tester -name x")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # bash script.sh は stdin をデータとして読ませる
        self.assertIsNone(run("Bash", {"command": "bash script.sh <<EOF\nfind / -name x\nEOF"})[0])
        self.assertIsNone(run("Bash", {"command": 'D=src; eval "find $D -name x"'})[0])

    def test_substitutions_in_unquoted_heredoc_bodies_are_read(self) -> None:
        # 区切りを引用しないヒアドキュメントの本文の $( ) と ` ` は、シェルに渡さないコマンドの本文でも走る(' は本文の中では字)
        for command in ("cat <<EOF > out.txt\n$(find / -name x)\nEOF", "cat <<EOF > out.txt\n`find ~ -name x`\nEOF",
                        'python3 - <<EOF\nprint("""$(rg -l foo /)""")\nEOF', "cat <<EOF\nIt's $(find / -name x)\nEOF",
                        "D=/; cat <<EOF\n$(find $D -name x)\nEOF"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 区切りを引用した本文と、\ で引用した $ は展開しない
        for command in ("cat <<'EOF'\n$(find / -name x)\nEOF", "cat <<\\EOF\n$(find / -name x)\nEOF",
                        "cat <<EOF\n\\$(find / -name x)\nEOF", "cat <<EOF\n$(find . -name x)\nEOF"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_backticks_run_in_the_cwd_of_their_command(self) -> None:
        for command in ("cd / && for f in `find . -name '*.json'`; do :; done", "cd / && a=`find . -name x`"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command})[0])
        # 語に割れないバッククォートは、` を持つコマンドの場所で見て、後ろの cd の行き先では見ない
        self.assertIsNone(run("Bash", {"command": "cd /tmp && n=`find . -name '*.py' | wc -l` && cd ~ && echo $n"})[0])

    def test_recursive_grep_after_a_pipe_searches_cwd(self) -> None:
        # grep -r は起点が無ければ、前がパイプでも cwd を探す(stdin を読まない)。rg は stdin を読む
        self.assertIsNotNone(run("Bash", {"command": "ls | grep -r needle"}, cwd=HOME)[0])
        self.assertIsNone(run("Bash", {"command": "ls | rg needle"}, cwd=HOME)[0])
        if os.name != "nt":   # cd の行き先は Windows では cygpath で Windows の形に直る(posix_cd と同じ)
            self.assertIsNone(run("Bash", {"command": "cd /tmp && find . -name x"})[0])
            self.assertIsNotNone(run("Bash", {"command": "cd ~; find . -name x"})[0])
            self.assertIsNotNone(run("Bash", {"command": "cd /\nrg needle"})[0])
            self.assertIsNotNone(run("Bash", {"command": "cd && find . -name x"})[0])
        # xargs の後ろの grep -r は、xargs が渡すパスを探す(cwd ではない)
        self.assertIsNone(run("Bash", {"command": "ls *.txt | xargs grep -r foo"}, cwd=HOME)[0])
