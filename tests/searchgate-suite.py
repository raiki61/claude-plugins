"""gates の searchgate(gates/hooks/search-gate.py): / やホームの全体から探すのを止め、それより下と作業場の中は通す。

フックを本物と同じく別のプロセスで起動し、PreToolUse の入力(JSON)を stdin に渡して、deny の JSON か空の出力かを見る。
HOME と設定のフォルダ(CLAUDE_CONFIG_DIR。止めた記録の置き場)は一時の物にする。HOME は Python から子に渡す
(Windows の Git Bash から渡すと / で始まる値が Windows の形に書き換わる)。
"""

import importlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from searchgate_hook import HOME, HOOK, WORK, cpu_used, posix_cd, run  # noqa: E402

PARTS = ("searchgate_reading",)   # 試験の部品（コマンドの字の読み）。load_tests が足す


class Bash(unittest.TestCase):
    STOP = [
        "find / -name dag-executor.ts -not -path '*/node_modules/*' 2>/dev/null | head -1",
        "f=$(find / -name dag-executor.ts -path '*archon*' 2>/dev/null | head -1)",
        "find ~ -name research.json",
        "find ~/ -name x",
        "find $HOME -name x",
        'find "${HOME}" -name x',
        "find /home/tester -name x",
        "find /home/tester/src/.. -name x",
        "find /Users -name x",
        "find /System/Volumes/Data -name x",
        "find /Volumes /tmp -name x",
        "find -L / -name x",
        "/usr/bin/find / -name x",
        "bfs -S dfs / -name x",
        "gfind / -name x",
        "cd a && find ~ -name x",
        "timeout 60 find / -name x",
        "nice -n 19 find / -name x",
        "sudo find / -name x",
        'echo "$(find / -name x)"',
        "a=`find / -name x`",
        'bash -c "find / -name x"',
        "sh -lc 'cd /tmp && find / -name x'",
        'eval "find / -name x"',
        "D=/; find $D -name x",
        "D=$HOME && find $D -name x",
        "if true; then find / -name x; fi",
        "fd research.json /",
        "fd -e ts dag ~",
        "fd --search-path / x",
        "rg -n pattern /",
        "rg -e pattern ~",
        "grep -rn needle /",
        "grep -R --include='*.json' needle ~",
        "xargs -0 find / -name x",
        "xargs -I {} find / -name {}",
        "find ~/* -name x",
        "grep -rn needle /Users/*",
        "rg needle /*",
        # シェルが開く型: 名前を決めない区切りで終わる物・WIDE のどれかに開きうる物・下を全部たどりうる **
        "grep -rn needle /home/*/",
        "grep -rn needle /home/*/*",
        "grep -rn needle ~/.*",
        "grep -rn needle ~/.[!.]*",
        "grep -rn needle /hom*",
        "grep -rn needle ~/{*,.*}",
        "grep -rn needle ~/{,.}*",
        "grep -rn needle /{home,tmp}",
        "find ~/[[:alnum:]]* -name x",
        "find /[[:alpha:]]ome -name x",
        "grep -rn needle /*/tester",
        "grep -rn needle ~/**/settings.json",
        "find ~/src*/.. -name x",
        "bash -o pipefail -c 'find / -name x'",
        "bash -euo pipefail -c 'find ~ -name x'",
        # Linux の / の直下の大きいフォルダ
        "find /home -name x",
        "find /usr -name x",
        "rg needle /var",
        "fd x /mnt",
        "grep -rn needle /root",
        # Windows のドライブのルート(どの書き方でも)とその下の大きいフォルダ。大文字と小文字は区別しない
        "find C:/ -name x",
        "find 'C:\\' -name x",
        "find /c/ -name x",
        "find /cygdrive/c -name x",
        "find /mnt/c -name x",
        "find /c/Users -name x",
        "find 'C:\\Users' -name x",
        "find C:/Users/.. -name x",
        "find 'C:\\Windows\\..' -name x",
        "find /c/Windows -name x",
        "rg needle 'C:/Program Files'",
        "find /users -name x",
        "find /HOME -name x",
        # 旗の終わりの -- の後ろも起点(BSD・GNU・bfs の find)
        "find -- / -name x",
        "find -H -- /Users -name x",
    ]
    PASS = [
        "find . -name x",
        "find ~/.cache/works-factory -name dag-executor.ts",
        "find $HOME/.cache -name x",
        "find /home/tester/src/repo -name x",
        "find /tmp -name x",
        "find /opt/homebrew -name x",
        "find src -name x",
        'grep -rn "find /" README.md',
        "echo 'find / -name x'",
        "git log --grep find",
        "grep needle /etc/hosts",
        "ls / | grep -r needle",
        "cat a | rg needle",
        "rg needle",
        "fd x",
        "fd -x rm / x",
        "find $UNKNOWN -name x",
        "git status",
        "cat <<'EOF'\nfind / -name x\nEOF",
        "find ~/src/* -name x",
        # シェルが開く型でも、区切りが名前を決めていれば開いた先はその名前の物だけ
        "grep -rl needle ~/.claude*/settings.json",
        "grep -rn needle ~/*/settings.json",
        "grep -rn needle ~/{.claude,.config}*/settings.json",
        "grep -rn needle /home/tester/.claude*",
        "find ~/.claude*/projects -name x",
        "rg needle /home/*/src",
        "git log | grep -i needle",
        "find /usr/local/lib -name x",
        "find /c/Users/tester/src -name x",
        "find 'C:\\Users\\tester\\src' -name x",
        "find /mnt/data -name x",
    ]
    # 作業場がホームのときも通す形(起点を取らない呼び出し)
    PASS_IN_HOME = [
        "rg --version",
        "fd --help",
        "find --version",
        "command -v rg",
        "nice -n 19 pytest -k find",
        "fd -V",
    ]

    def test_stops_wide_starts(self) -> None:
        for command in self.STOP:
            with self.subTest(command=command):
                reason, _ = run("Bash", {"command": command})
                self.assertIsNotNone(reason, "止まらなかった")
                self.assertIn("searchgate", reason or "")
                self.assertIn("逃げ道は無い", reason or "")

    def test_passes_narrow_starts(self) -> None:
        for command in self.PASS:
            with self.subTest(command=command):
                reason, out = run("Bash", {"command": command})
                self.assertIsNone(reason, out)

    def test_passes_calls_without_a_start(self) -> None:
        for command in self.PASS_IN_HOME:
            with self.subTest(command=command):
                reason, out = run("Bash", {"command": command}, cwd=HOME)
                self.assertIsNone(reason, out)

    def test_names_the_start_it_stopped(self) -> None:
        reason, _ = run("Bash", {"command": "find ~ -name x"})
        self.assertIn("find の起点 /home/tester は", reason or "")

    def test_names_the_first_written_start_in_every_process(self) -> None:
        """止める起点が 2 つ以上在るコマンドは、決まった順に見て、最初に当たる起点を理由に出す。順は、単純コマンドごとに、引数の語の中の
        置換・リダイレクトの行き先の引用の外の置換・ヒアドキュメントの本文の置換・コマンド自身の起点で、それぞれの中は書いた順。
        リダイレクトの行き先の引用の中の置換と、語に割れた引用の外の ` … ` は、全部のコマンドの後。理由は、文字列のハッシュの種(PYTHONHASHSEED。省けばプロセスごとに替わる)に依らない。"""
        commands = (
            # 引用の中と外の置換が、別の語に並ぶ
            'echo "$(find /usr -name a)" $(find /opt -name b) "$(find /srv -name c)" $(find /home -name d)',
            # 1 つの語の中に並ぶ
            'echo "$(find /usr -name a)"$(find /opt -name b)"$(find /srv -name c)"$(find /home -name d)',
            # 同じ字が、置換でない字としても在る
            'echo "find /opt -name b $(find /usr -name a)"$(find /opt -name b)',
            # 波括弧で開く起点と、語の中の置換の後に見るコマンド自身の起点
            "find /{usr,opt,srv} -name a",
            'find /opt -name "$(find /usr -name a)"',
            # 頭に並んだ代入と、その後ろのコマンドの語
            'A=1 B=$(find /usr -name a) C=$(find /opt -name b) true "$(find /srv -name c)" $(find /home -name d)',
            # 引数の語の後ろの、リダイレクトの行き先とヒアドキュメントの本文
            'cat "$(find /usr -name a)" < <(find /opt -name b) <<EOF\n$(find /srv -name c) `find /home -name d`\nEOF',
            # 前の cd が 2 つ在り、どちらの場所で走るかを語から決められない置換(引用したリダイレクトの行き先)
            # と、語に割れた引用の外の ` … `
            *posix_cd(('cd /usr; cd /opt; cd /srv; cat > "$(find . -name a)"',
                       "cd /usr; echo `find . -name a`; cd /opt; echo `find . -name b`")),
        )
        for command in commands:
            for seed in ("0", "1", "2"):
                with self.subTest(command=command, seed=seed), mock.patch.dict(os.environ, PYTHONHASHSEED=seed):
                    self.assertIn("find の起点 /usr は", run("Bash", {"command": command})[0] or "")

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_relative_start_after_cd(self) -> None:
        self.assertIsNotNone(run("Bash", {"command": "cd / && find . -name x"})[0])
        # 探すコマンドより後ろの繰り返しの語は、前の cd が走るかを変えない
        self.assertIsNotNone(run("Bash", {"command": "cd / && find . -name x | while read f; do echo $f; done"})[0])
        self.assertIsNotNone(run("Bash", {"command": "cd / && find . -name x; for f in a; do :; done"})[0])
        # 前の繰り返しの中の cd は走りうるので、行き先と前の場所の両方を見る(前は解かずに通していた)
        self.assertIsNotNone(run("Bash", {"command": "for d in a; do cd /; done; find . -name x"})[0])
        self.assertIsNone(run("Bash", {"command": "for d in a; do cd /tmp; done; find . -name x"})[0])
        # 前の繰り返しの中の代入で、後ろの cd まで解くのをやめない
        self.assertIsNotNone(run("Bash", {"command": "for f in *; do n=$f; done; cd / && find . -name x"})[0])
        # 相対の cd は、そこまでに決まった場所に繋ぐ
        self.assertIsNotNone(run("Bash", {"command": "cd .. && find . -name x"}, cwd=HOME + "/src")[0])
        self.assertIsNotNone(run("Bash", {"command": "cd ../.. && rg needle"})[0])
        self.assertIsNone(run("Bash", {"command": "cd .. && find . -name x"})[0])
        self.assertIsNotNone(run("Bash", {"command": "cd ~ || exit 1; find ."})[0])
        # && の後の cd は、; の後ろのコマンドが走るときに走ったとは限らない。行き先の読めない cd も、走るとは限らなければ前の場所を見る
        self.assertIsNotNone(run("Bash", {"command": "test -d sub && cd sub; find . -name x"}, cwd=HOME)[0])
        self.assertIsNone(run("Bash", {"command": "test -d sub && cd sub && find . -name x"}, cwd=HOME)[0])
        self.assertIsNotNone(run("Bash", {"command": 'cd /; if [ -n "$X" ]; then cd "$X"; fi; find . -name x'})[0])
        # 走るとは限らない cd が続いても、場所は倍々に増えない(前は 20 個で時間切れになり、時間切れは通す)
        many = "".join("if [ -d d%d ]; then cd d%d; fi\n" % (i, i) for i in range(40)) + "find . -name x"
        started = cpu_used()
        self.assertIsNotNone(run("Bash", {"command": many}, cwd=HOME)[0])
        self.assertLess(cpu_used() - started, 10)
        # 前の繰り返しが cd・代入を持たなければ、後ろの cd はそのまま走る(前は語が在るだけで解くのをやめていた)
        self.assertIsNotNone(run("Bash", {"command": "for f in *.md; do echo $f; done; cd / && find . -name x"})[0])
        self.assertIsNotNone(run("Bash", {"command": "cd /; while read f; do :; done < list; find . -name x"})[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_later_cd_in_a_loop_moves_the_next_pass(self) -> None:
        # 繰り返しの中で探すコマンドの後ろに書いた cd は、2 回目からの探す場所を変える
        for command, cwd in (("for d in a b; do find . -name x; cd ..; done", HOME + "/src"),
                             ("for i in 1 2; do find . -name x; cd /; done", WORK),
                             ("while true; do find . -name x; cd ~; done", WORK),
                             ("for d in a b; do rg foo; cd ../..; done", WORK),
                             ("while cd ..; do find . -name x; done", HOME + "/src"),
                             ("for i in 1; do for j in 1 2; do find . -name x; cd ..; done; done", HOME + "/src")):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # サブシェルの中の cd と、戻ってくる cd は、次の回の場所を広げない
        for command in ("for d in a b; do (cd $d && find . -name x); done", "for d in a b; do find . -name x; (cd /); done",
                        "for d in a b; do cd a; find . -name x; cd ..; done", "for i in 1 2; do find . -name x; cd /tmp; done"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])
        # 走るとは限らない cd を繰り返しの中に並べても、時間切れ(時間切れは通す)にならない
        many = "".join("if [ -d d%d ]; then cd d%d; fi\n" % (i, i) for i in range(40))
        started = cpu_used()
        self.assertIsNotNone(run("Bash", {"command": "while true; do\n" + many + "find . -name x\n" + many + "done"},
                                 cwd=HOME)[0])
        self.assertLess(cpu_used() - started, 10)

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_in_a_loop_before_the_search_repeats(self) -> None:
        # 探すコマンドより前に閉じる繰り返しの中の cd は、回ごとに重なる(前は 1 回だけたどり、2 回目の cd .. を見落として通していた)
        cwd = HOME + "/src/repo"
        for command in ("for i in 1 2; do cd ..; done; find . -name x", "for i in 1 2 3; do cd ..; done; find . -name x",
                        "while [ ! -d .git ]; do cd ..; done; rg foo .", "for i in 1 2; do cd ..; done && find . -name x",
                        "for i in 1; do for j in 1 2; do cd ..; done; done; find . -name x"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 戻ってくる cd・絶対の行き先・サブシェルの中の cd・抜けた後の cd は、探す場所を広げない
        for command in ('for d in */; do cd "$d" || continue; make; cd ..; done; rg y .',
                        "for i in 1 2; do cd /tmp; done; find . -name x", "for i in 1 2; do (cd ..); done; find . -name x",
                        "while [ ! -d .git ]; do cd ..; done; cd /tmp; rg foo .",
                        "for d in a b; do cd a; make; cd ..; done; rg y ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 入れ子の繰り返しの cd で場所が増え続けても、時間切れ(時間切れは通す)の前に、読み切れないとして止める
        nest = "for a in 1; do " * 6 + "cd d; " + "done; " * 6 + "find . -name x"
        started = cpu_used()
        self.assertIsNotNone(run("Bash", {"command": nest}, cwd=cwd)[0])
        self.assertLess(cpu_used() - started, 10)

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_or_continue_skips_the_rest_of_the_pass(self) -> None:
        # `cd "$d" || continue`・`|| break` の cd が落ちると、この回の残り(後ろの cd .. も)を飛ばすので、動かなかった場所から
        # cd .. で / やホームに届くことはない(前は届くと読み、/tmp や ~/work の下を回る繰り返しを止めていた)
        for cwd in ("/tmp", HOME + "/work", "/usr/src"):
            for command in ('for d in */; do cd "$d" || continue; rg -l TODO .; cd ..; done',
                            'for d in */; do cd "$d" || break; rg -l TODO .; cd ..; done',
                            'for d in */; do cd "$d" || continue; find . -name x; cd ..; done'):
                with self.subTest(command=command, cwd=cwd):
                    self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 外の繰り返しへ抜ける continue 2・繰り返しの後ろ・サブシェルの中の exit は、落ちた cd の後ろを飛ばさない
        for command in ('for d in */; do cd "$d" || continue 2; rg x .; cd ..; done',
                        'for d in */; do cd "$d" || break; cd ..; done; rg x .',
                        "for d in a; do cd /tmp || continue; done; rg x .", "cd /tmp || ( exit 1 ); rg x ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_continue_where_a_condition_cd_failed_skips_the_rest_of_the_pass(self) -> None:
        # `if ! cd "$d"; then continue; fi` の then も、cd が落ちたときにこの回の残りを飛ばす(前は exit・return だけを見て、
        # 動かなかった場所からの cd .. でホームに届いたと読み、止めていた)
        for cwd in ("/tmp", HOME + "/work", HOME + "/src/repo"):
            for command in ('for d in */; do if ! cd "$d"; then continue; fi; rg x .; cd ..; done',
                            'for d in */; do if ! cd "$d"; then echo "skip $d"; continue; fi; rg x .; cd ..; done',
                            'for d in */; do if ! cd "$d"; then break; fi; rg x .; cd ..; done',
                            'for d in */; do if cd "$d"; then :; else continue; fi; rg x .; cd ..; done'):
                with self.subTest(command=command, cwd=cwd):
                    self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 外の繰り返しへ抜ける continue 2・繰り返しの後ろ・繰り返しの外・サブシェルや && の後ろの continue は飛ばさない
        for command in ('for d in */; do if ! cd "$d"; then continue 2; fi; rg x .; cd ..; done',
                        "for d in a; do if ! cd /tmp; then continue; fi; done; rg x .",
                        "if ! cd /tmp; then continue; fi; rg x .",
                        'for d in */; do if ! cd "$d"; then (continue); fi; rg x .; done',
                        'for d in */; do if ! cd "$d"; then false && continue; fi; rg x .; done'):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_then_after_a_condition_cd_runs_only_where_the_cd_moved(self) -> None:
        # 条件の最後の cd が移れたときにだけ走る then・do の cd は、cd が落ちた場所には当てない(前は落ちた場所にも then の cd .. を
        # 当て、~/src で打つとホームに届いたと読んで止めていた)
        for command in ("if cd sub; then make; cd ..; fi; rg bar .", "if [ -d sub ] && cd sub; then make; cd ..; fi; rg bar .",
                        "if cd sub; then make; cd ..; else echo no; fi; rg bar .",
                        "if x; then :; elif cd sub; then cd ..; fi; rg bar .",
                        "while cd sub; do cd ..; break; done; rg bar .",
                        "for d in a b; do if cd $d; then make; cd ..; fi; done; rg bar ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src")[0])
        # 条件が cd を走らせずに通る(||)・裏返す(!)・cd の後ろに条件が続く・then の後ろの cd・cd が落ちた場所そのものは、今までどおり
        for command, cwd in (("if foo || cd sub; then cd ..; fi; rg bar .", HOME + "/src"),
                             ("if ! cd sub; then cd ..; fi; rg bar .", HOME + "/src"),
                             ("if cd sub; [ -f y ]; then cd ..; fi; rg bar .", HOME + "/src"),
                             ("if cd sub; then make; fi; cd ..; rg bar .", HOME + "/src"),
                             ("if cd /tmp; then :; fi; rg foo .", HOME),
                             ("if cd sub; then make; cd ..; fi; rg bar .", HOME)):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 条件の中の cd を持つ if を並べても、時間切れ(時間切れは通す)にならない
        many = "".join("if cd d%d; then make; cd ..; fi\n" % i for i in range(60))
        started = cpu_used()
        self.assertIsNone(run("Bash", {"command": many + "rg y ."}, cwd=HOME + "/src/repo")[0])
        self.assertLess(cpu_used() - started, 10)

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cds_of_one_then_section_or_and_chain_run_together(self) -> None:
        # then・else の区画と && の繋がりの中の cd は、組に入らなければどれも走らない。入らなかった場所に組の後ろの cd .. を
        # 当てない(前は当てて、繰り返しの回ごとに 1 つずつ上がり、/ やホームに届いたと読んで止めていた)
        for command, cwd in (('for d in */; do [ -d "$d/.git" ] && cd "$d" && git pull && cd ..; done; rg x .', WORK + "/a/b"),
                             ("for d in a b; do if [ -d build ]; then cd build; make; cd ..; fi; done; rg x .", WORK + "/a/b"),
                             ('for d in */; do if [ -f "$d/Makefile" ]; then cd "$d" && make && cd ..; fi; done; rg TODO .',
                              WORK + "/a/b"),
                             ("for d in a b; do rg -l x .; if [ -d build ]; then cd build; make; cd ..; fi; done", WORK),
                             ("if [ -d build ]; then cd build; make; cd ..; fi; if [ -d docs ]; then cd docs; make; cd ..; fi; "
                              "rg x .", WORK),
                             ("if [ -d b ]; then cd /; cd /tmp; fi; rg x .", HOME + "/src"),
                             ("for a in x y; do cd a1; for b in p q; do cd b1; for c in 1 2; do if cd c1; then make; cd ..; fi; "
                              "done; cd ..; done; cd ..; done; rg x src", WORK),
                             ("for i in 1 2; do if true; then cd ..; if [ -f .zshrc ]; then exit; fi; cd src; fi; done; rg foo .",
                              HOME + "/src")):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # 組に入ったときに上がる cd・組の中で cd が落ちても走る後ろの cd(; の後ろ・|| の後ろ)・&& の途中で止まった場所は、今までどおり
        for command in ("if [ -d x ]; then cd ..; fi; rg x .", "for d in a b; do if [ -d build ]; then cd ..; fi; done; rg x .",
                        'for d in */; do [ -d "$d" ] && cd "$d" && make; cd ..; done; rg x .',
                        "if [ -d build ]; then cd build || true; cd ..; fi; rg x .",
                        "if [ -d b ]; then make && cd build; cd ..; fi; rg x .",
                        "[ -d x ] && cd / && false && cd /tmp; rg x .", "if [ -d b ]; then cd /; make; fi; rg x .",
                        "for d in a b; do if [ -d build ]; then cd build; make; cd ../..; fi; done; rg x .",
                        # 区画の中で cd の前の break・continue・return(入れ子の中も)で抜けた場所は、区画の後ろの cd を通らずに来る
                        "for i in 1 2; do if true; then cd ..; if [ -f .zshrc ]; then break; fi; cd src; fi; done; rg foo .",
                        "for i in 1 2; do if cd ..; then if [ -f .zshrc ]; then break; fi; cd src; fi; done; rg foo .",
                        "for i in 1 2; do if true; then cd ..; case $i in 1) break;; esac; cd src; fi; done; rg foo .",
                        "f() { if true; then cd ..; if [ -f .zshrc ]; then return; fi; cd src; fi; }; f; rg foo .",
                        "for i in 1 2; do if true; then cd ..; break; cd src; fi; done; rg foo .",
                        "for i in 1 2; do if true; then cd ..; [ -f .zshrc ] && continue; cd src; fi; done; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME + "/src")[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_in_a_group_after_and_or_runs_only_with_the_group(self) -> None:
        # `{ }` のまとまりの中の cd は、頭の前の && || でまとまりごと走らないことがある(前は頭でない cd を必ず走ると読み、
        # ホームで打つと ~/proj で探すと読んで通していた)
        for command in ("[ -d proj ] && { echo found; cd proj; }; rg foo .",
                        "[ -d proj ] || { git clone url proj; cd proj; }; rg foo .",
                        "[ -d proj ] && { echo; cd proj || exit 1; }; rg foo .", "x && { y; cd ..; }; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])
        # まとまりに入った場所だけが来る所(まとまりの中・後ろの && の繋がり)と、まとまりの前が && || でない形は通す
        for command in ("[ -d proj ] && { echo found; cd proj; rg foo .; }", "[ -d proj ] && { cd proj; rg foo .; }",
                        "[ -d proj ] && { echo; cd proj; } && rg foo .", "{ echo; cd proj; }; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])
        # まとまりは全部が走るか走らないかで、入らなかった場所にまとまりの後ろの cd .. を当てない(前は当てて、~/src で打つと
        # ホームに届いたと読んで止めていた)
        for command, cwd in (("[ -d build ] && { cd build; make; cd ..; }; rg x .", WORK + "/a/b"),
                             ("[ -d build ] && { cd build; make; cd ..; }; rg x .", HOME + "/src"),
                             ("for d in a b; do [ -d build ] && { cd build; make; cd ..; }; done; rg x .", HOME + "/src"),
                             ('for d in */; do [ -d "$d" ] && { cd "$d"; git pull; cd ..; }; done; rg x .', HOME + "/src"),
                             ("[ -d x ] && { cd ..; cd src; }; rg foo .", HOME + "/src")):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # まとまりに入ったときに上がる cd・まとまりの中で cd の前の break で抜けた場所・まとまりの後ろの || は、今までどおり
        for command, cwd in (("[ -d x ] && { cd ..; cd ..; }; rg foo .", HOME + "/src/a"),
                             ("for d in a b; do [ -d build ] && { cd build; make; cd ../..; }; done; rg x .", HOME + "/src"),
                             ("for i in 1 2; do [ -d x ] && { cd ..; if [ -f .zshrc ]; then break; fi; cd src; }; done; rg foo .",
                              HOME + "/src"),
                             ("[ -d x ] && { cd ..; cd src; } || true; rg foo .", HOME + "/src")):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # まとまりの中の if・case・サブシェルの中の cd は、まとまりが走っても走るとは限らない(前はまとまりの組に入れて必ず走ると
        # 読み、~/src で打つと通していた)
        for command, cwd in (("[ -d .git ] && { cd ..; if [ -d repo ]; then cd repo; fi; }; rg foo .", HOME + "/src"),
                             ("true && { cd ..; if [ -d build ]; then cd build; fi; }; rg foo .", HOME + "/src"),
                             ("true && { if [ -d sub ]; then cd sub; fi; cd ..; }; rg foo .", HOME + "/src"),
                             ("true && { cd ..; case $1 in a) cd sub;; esac; }; rg foo .", HOME + "/src"),
                             ("true && { cd ..; ( cd sub ); }; rg foo .", HOME + "/src"),
                             ("for i in 1 2; do true && { cd ..; if [ -d x ]; then cd x; fi; }; done; rg foo .", WORK)):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        # まとまりの頭が if・case でも、まとまりのじかの cd は今までどおりまとまりの組に入れる
        for command in ("[ -d b ] && { if x; then :; fi; cd build; make; cd ..; }; rg x .",
                        "[ -d b ] && { case $x in a) :;; esac; cd build; make; cd ..; }; rg x ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src")[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_or_a_group_that_exits_and_and_chained_cd_in_a_condition(self) -> None:
        # `|| { …; exit 1; }` のまとまりも、最後が exit なら cd が落ちたときに後ろを走らせない。条件の中で && で繋いだ cd は、
        # 条件が通ったときに走る then で移れた(前はどちらも止めていた)
        for command in ("cd proj || { echo no; exit 1; }; rg foo .", "cd proj || { echo no >&2; exit 1; }\nrg foo .",
                        "if [ -d proj ] && cd proj; then rg foo .; fi",
                        'for d in */; do cd "$d" || { echo skip; continue; }; rg x .; cd ..; done',
                        "while [ -d proj ] && cd proj; do rg foo .; break; done"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])
        # 抜けないまとまり・サブシェル・&& の後ろや入れ子の exit・まとまりの中の探すコマンド・& で後ろに回した cd と、条件の値が
        # cd で決まらない・条件が落ちたときに走る所・ブロックの後ろは、cd が移れたと限らない
        for command in ("cd proj || { echo no; }; rg foo .", "cd proj || ( echo no; exit 1 ); rg foo .",
                        "cd proj || { exit 1 & }; rg foo .", "cd proj || { echo no && exit 1; }; rg foo .",
                        "cd proj || { rg foo .; exit 1; }", "cd proj || { if x; then exit 1; fi; }; rg foo .",
                        "cd proj || exit 1 & rg foo .", "if [ -d proj ] && cd proj; true; then rg foo .; fi",
                        "if [ -d proj ] && cd proj; then :; fi; rg foo .", "if [ -d proj ] && cd proj || true; then rg foo .; fi",
                        "if [ -d proj ] && ! cd proj; then :; else rg foo .; fi",
                        "if [ -d proj ] && cd proj; then :; else rg foo .; fi"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_inside_an_escape_does_not_move_the_later_commands(self) -> None:
        # 逃げ口(`|| { …; exit 1; }`)の中の cd は、cd が落ちたときに走って抜けるので、後ろのコマンドの場所を変えない(前は中の
        # cd .. を移れた側にも当て、ホームに届いたと読んで止めていた)
        for command in ("cd sub || { cd ..; exit 1; }; cd ../..; rg foo .", "cd sub || { cd /; exit 1; }; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME + "/src/a")[0])
        # 抜けないまとまり・サブシェルの exit・|| の後ろのただの cd・逃げ口の中で探すコマンド・繰り返しの後ろは、今までどおり
        for command in ("cd sub || { cd ..; }; cd ../..; rg foo .", "cd sub || { cd ..; ( exit 1 ); }; cd ../..; rg foo .",
                        "cd sub || cd ..; cd ../..; rg foo .", "cd sub || { cd /; rg foo .; exit 1; }",
                        'for d in */; do cd "$d" || { cd ..; continue; }; done; rg x .',
                        # return で終わる逃げ口の中の cd は後ろに届く(関数の中では呼んだ所に戻り、関数の外では return が落ちる)
                        "f() { cd sub || { cd /; return 1; }; }; f; rg foo .", "cd sub || { cd /; return 1; }; rg foo .",
                        "cd sub || { cd ..; return 1; }; cd ../..; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME + "/src/a")[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_in_a_condition_is_sure_only_where_the_condition_held(self) -> None:
        # 条件の中の cd は、else・繰り返しの後ろ・until の do では落ちて移っていないことがある
        for command in ("if cd sub; then echo ok; else find . -name x; fi", "while cd sub; do break; done; find . -name x",
                        "until cd sub; do find . -name x; done", "if cd sub; then :; fi; find . -name x"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])
        # 条件が通ったときに走る then・elif の then・while の do の中では、今までどおり移った後の場所で見る
        for command in ("if cd sub; then find . -name x; fi", "while cd sub; do find . -name x; break; done",
                        "if false; then :; elif cd sub; then find . -name x; fi",
                        "cd sub && if cd x; then :; else find . -name y; fi"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_is_sure_where_only_a_moved_cd_reaches(self) -> None:
        # `!` で裏返した条件の cd は else で移れた。cd が落ちた区画が exit で終わる if と、cd が移れるまで回る until・while ! の
        # 後ろでも移れた(前は then・do の中でだけ移れたと見て止めていた)
        for command in ("if ! cd proj; then exit 1; fi; rg foo .", "if cd proj; then :; else exit 1; fi; rg foo .",
                        "until cd proj; do sleep 1; done; rg foo .", "while ! cd proj; do sleep 1; done; rg foo .",
                        "if ! cd proj; then echo no; else rg foo .; fi",
                        "if ! cd proj\nthen\n  echo no >&2\n  exit 1\nfi\nrg foo ."):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=HOME)[0])
        # 裏返した cd の then は cd が落ちた所(前は移れた所と見て通していた)。落ちた区画が抜けない・抜けるのがサブシェルや
        # && の後ろ・ブロックが走るとは限らない・条件の値が cd で決まらない・break で抜けうる繰り返しは、後ろで移れたと限らない
        for command in ("if ! cd proj; then find . -name x; fi", "if ! cd proj; then echo no; fi; rg foo .",
                        "if cd proj; then exit 1; fi; rg foo .", "until cd proj; do break; done; rg foo .",
                        "while cd proj; do sleep 1; done; rg foo .", "until ! cd proj; do sleep 1; done; rg foo .",
                        "if ! cd proj; then (exit 1); fi; rg foo .", "if ! cd proj; then false && exit 1; fi; rg foo .",
                        "x && if ! cd proj; then exit 1; fi; rg foo .", "if ! cd proj; then exit 1; fi | cat; rg foo .",
                        "if ! cd proj; true; then exit 1; fi; rg foo .", "if cd proj; true; then rg foo .; fi",
                        "if ! { cd proj; true; }; then exit 1; fi; rg foo .",
                        "if a; then :; elif ! cd proj; then exit 1; fi; rg foo .",
                        "if cd proj; then :; elif x; then :; else exit 1; fi; rg foo ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_cd_in_a_piped_or_backgrounded_group_does_not_reach_later_commands(self) -> None:
        # パイプの中か & で後ろに回した `{ }` のまとまりは別のシェルで走るので、中の cd は閉じの } の後ろに届かない(前は届くと見て、
        # ホームの `{ cd proj; } | cat; rg x .` を ~/proj で探すと読んで通し、~/src/repo の `{ cd ..; cd ..; } | tee log; rg x .` を止めていた)
        for command in ("{ cd proj; } | cat; rg x .", "{ cd proj; } & rg x .", "echo | { cd proj; }; rg x .",
                        "{ { cd proj; }; } | cat; rg x .", "{ cd /; rg x .; } | cat", "{ cd /; } && rg x ."):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])
        for command, cwd in (("{ cd ..; cd ..; } | tee log; rg x .", WORK), ("{ cd proj; rg x .; } | cat", HOME),
                             ("{ cd proj; }; rg x .", HOME)):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])

    @unittest.skipIf(os.name == "nt", "cd の行き先は Windows では cygpath で Windows の形に直る(coldread と同じ読み方)")
    def test_reserved_words_after_time_and_function_name_start_a_command(self) -> None:
        # `time`(予約語。旗は -p と --)の後ろの `{`・`!`・if などと、`function 名前` の後ろの `{` はコマンドの頭(前はどれも
        # `time`・`function` の引数と読み、中の探すコマンドと cd を見落として通していた)。`function f { … }` は `f() { … }` と同じに読む
        for command, cwd in (("function f { rg foo /; }; f", WORK), ("function f { cd /; }; f; rg foo .", WORK),
                             ("time { rg foo /; }", WORK), ("time { cd /; }; rg foo .", WORK), ("time ! rg foo /", WORK),
                             ("time -p { cd /; }; rg foo .", WORK), ("time -- { rg foo /; }", WORK), ("time -p -- ! rg foo /", WORK),
                             ("! time { rg foo /; }", WORK), ("time function f { rg foo /; }", WORK),
                             ("time for d in a; do cd /; done; rg foo .", WORK),
                             ("[ -d src ] && time { cd src; }; rg foo .", HOME), ("f() { cd /; }; f; rg foo .", WORK)):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=cwd)[0])
        for command, cwd in (("time { cd src; }; rg foo .", HOME), ("function f { cd src; }; f; rg foo .", HOME),
                             ("echo time { rg foo /; }", WORK), ("echo function f { rg foo /; }", WORK),
                             ("function f ( cd / ); f; rg foo .", WORK)):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNone(run("Bash", {"command": command}, cwd=cwd)[0])

    def test_drive_start_is_not_joined_to_cwd(self) -> None:
        # ドライブの形の起点(D:\)は絶対で、cwd に繋がない(繋ぐと /home/tester/src/repo/D: になって通っていた)
        self.assertIsNotNone(run("Bash", {"command": "find 'D:\\' -name x"})[0])

    @unittest.skipUnless(os.name == "nt", "C:\\… の cwd は Windows の Claude Code だけが渡す(ほかの OS では絶対のパスでないので cd の読み方が捨てる)")
    def test_relative_start_in_windows_cwd(self) -> None:
        self.assertIsNone(run("Bash", {"command": "find src -name x"}, cwd="C:\\Users\\tester\\repo")[0])
        self.assertIsNotNone(run("Bash", {"command": "find .. -name x"}, cwd="C:\\Users\\tester")[0])

    def test_relative_start_in_wide_cwd(self) -> None:
        self.assertIsNotNone(run("Bash", {"command": "find . -name x"}, cwd=HOME)[0])
        self.assertIsNotNone(run("Bash", {"command": "rg needle"}, cwd="/")[0])


class Tools(unittest.TestCase):
    def test_glob(self) -> None:
        stop = [{"pattern": "**/research.json", "path": "/"},
                {"pattern": "/Users/**/x.ts"},
                {"pattern": "**/x.ts", "path": "~"},
                {"pattern": "/home/tester/**/x"},
                {"pattern": "C:/**/x"},
                {"pattern": "**/x", "path": "C:\\Users"},
                {"pattern": "**/x", "path": "D:\\"}]
        for args in stop:
            with self.subTest(args=args):
                self.assertIsNotNone(run("Glob", args)[0])
        self.assertIsNotNone(run("Glob", {"pattern": "**/x"}, cwd=HOME)[0])
        passes = [{"pattern": "**/*.py"},
                  {"pattern": "**/x", "path": "/home/tester/.cache/works-factory"},
                  {"pattern": "/home/tester/.cache/**/x"},
                  {"pattern": "src/a.py"},
                  {"pattern": "~/.zshrc"},
                  {"pattern": "/opt/homebrew"},
                  {"pattern": "C:/Users/tester/src/**/x"},
                  {"pattern": "**/x", "path": "C:\\Users\\tester\\src"}]
        for args in passes:
            with self.subTest(args=args):
                self.assertIsNone(run("Glob", args)[0])

    def test_grep(self) -> None:
        self.assertIsNotNone(run("Grep", {"pattern": "x", "path": "/"})[0])
        self.assertIsNotNone(run("Grep", {"pattern": "x", "path": "$HOME"})[0])
        self.assertIsNone(run("Grep", {"pattern": "x", "path": "/home/tester/src"})[0])
        self.assertIsNone(run("Grep", {"pattern": "/"})[0])

    def test_other_tools_pass(self) -> None:
        self.assertIsNone(run("Read", {"file_path": "/"})[0])


class FailClosed(unittest.TestCase):
    def test_unreadable_input_is_stopped(self) -> None:
        reason, _ = run("", None, raw="not json")
        self.assertIn("検査自体に失敗した", reason or "")

    def test_unnormalizable_command_is_stopped(self) -> None:
        # coldread の正規化が読めない形(`$[ ]`)と見たコマンドは、どこで何を探すかを決められないので止める。字面の find だけを
        # 拾うと rg・cd の後の find を通す(前は None に正規表現を掛けて落ちていた)
        for command in ("echo $[1+1]; find / -name a", ": $[0]; rg foo /", "echo $[1+1]; cd / && find . -name x"):
            with self.subTest(command=command):
                self.assertIn("読めない形", run("Bash", {"command": command})[0] or "")

    def test_search_words_only_in_quoted_heredoc_bodies_pass(self) -> None:
        # 読めない形でも、探すツールの語が区切りを引用したヒアドキュメントの本文(展開も実行もしない字)の中にしか無ければ通す
        # (前は `git commit -m "$(cat <<'EOF'` の本文の字で止めていた)
        for command in ("git commit -m \"$(cat <<'EOF'\nfix: grep -r handling. Don't\nEOF)\"",
                        "git commit -m \"$(cat <<'EOF'\nfix: find handles (x)\nEOF)\"",
                        "git commit -m \"$(cat <<\\EOF\nfind x\nEOF\n)\""):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])
        # 本文の外の語・区切りを引用しない本文(中の $( ) が走る)・注釈の中の << と、bash 3.2 が本文の中で置換を閉じる形は止める。
        # `cat <<'EOF' | \` の次の行の rg は、bash が行をつないだ後のコマンドで本文の外なので、止めたままにする
        for command in ("git commit -m \"$(cat <<'EOF'\nDon't\nEOF)\" && rg foo /",
                        ": $[0]; cat <<EOF\n$(find / -name x)\nEOF", ": $[0] # <<'X'\nrg foo /\nX",
                        "x=$(cat <<'EOF'\na) rg foo /\nEOF)", "cat <<'EOF' | \\\n  rg foo /\nfind\nEOF",
                        "echo $[1]; find / -name x"):
            with self.subTest(command=command):
                self.assertIsNotNone(run("Bash", {"command": command}, cwd=HOME)[0])

    def test_quoted_bodies_given_to_a_shell_are_not_skipped(self) -> None:
        # 読めない形のコマンドでも、シェルが走らせる本文(bash・ssh … bash・bash -s・bash -c "$(cat <<'EOF'"・行を \ でつないだ
        # シェル・パイプの先のシェル)は除かずに見る(前は区切りを引用した本文をどれも除いて、本文の find / を通していた)
        for command in ("x=$[1+1]; bash <<'EOF'\nfind / -name x\nEOF", "x=$[1+1]; ssh host bash <<'EOF'\nfind / -name x\nEOF",
                        "x=$[1+1]; bash -s <<'EOF'\nfind / -name x\nEOF", "x=$[1+1]; /bin/sh \\\n  <<'EOF'\nfind / -name x\nEOF",
                        "x=$[1+1]; bash -c \"$(cat <<'EOF'\nfind / -name x\nEOF\n)\"",
                        "x=$[1+1]; cat <<'EOF' | bash\nfind / -name x\nEOF"):
            with self.subTest(command=command):
                self.assertIn("読めない形", run("Bash", {"command": command})[0] or "")
        # シェルに渡さない本文は今までどおり除く
        for command in ("x=$[1+1]; cat <<'EOF' > notes.md\nfind / -name x\nEOF", "x=$[1+1]; cat \\\n  <<'EOF'\nfind / -name x\nEOF"):
            with self.subTest(command=command):
                self.assertIsNone(run("Bash", {"command": command})[0])

    def test_stop_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as cfg:
            env = dict(os.environ, HOME=HOME, CLAUDE_CONFIG_DIR=cfg)
            data = json.dumps({"tool_name": "Bash", "tool_input": {"command": "find / -name x"}, "cwd": WORK})
            subprocess.run([sys.executable, str(HOOK)], input=data.encode("utf-8"), capture_output=True, env=env)
            log = pathlib.Path(cfg, "searchgate", "denies.log").read_text(encoding="utf-8")
            self.assertIn("deny find /", log)



def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    """unittest の load_tests の決まり（https://docs.python.org/3/library/unittest.html#load-tests-protocol ）で、部品の試験を足す。"""
    for name in PARTS:
        tests.addTests(loader.loadTestsFromModule(importlib.import_module(name)))
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=1)
