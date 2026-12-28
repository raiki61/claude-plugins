"""waitgate: 手で書いた待ちのループを、Bash で走る前に止める PreToolUse フック。

止めるのは次の 2 つ。
1. `while`・`until` のループ、または `sleep` を回す `for` のループを持つコマンドの中の、
   `pgrep`・`pidwait` の `-f`(`--full`)、`pkill -0`、`ps … | grep`。コマンド行の全体から探すので、
   同じ文字列で待つ別のシェル(同じ形の待ちのループ)に当たり、互いに相手を見つけて終わらない
   (my_notes の調べものの部署が約 11 時間止まった)。`sleep` の無い `for` は回数が決まっていて待ちでないので、
   `ps | grep` は通す(`pgrep -f` などは止める)。`while read` は行を読み終えれば終わるので見ない。
2. `sleep` を回す `while`・`until` のループ。待つ条件が満たされなければ終わらない。前景で打っても、
   Claude Code は時間の上限に届いた Bash のコマンドを止めずに裏へ移す(公式 https://code.claude.com/docs/en/tools-reference
   の「Foreground commands that move to the background」)ので、終わらずに残る(28 時間・16 時間回った会話がある)。
   そのため前景か裏かを問わず止める。
ループの語はコマンドの頭に在るものだけを見る(`--until` のようなオプションは見ない)。終わる条件の無い `for ((;;))` は
`while` と同じに見る。引用符の中とヒアドキュメントの
中身は見ないが、`bash -c` と `eval` の引数と、ダブルクォートの中と終わりの語を引用しないヒアドキュメントの中身の `$( )` と `` ` ` `` は見る。
見えない形: `awk` で `ps` の出力を絞る形、`python3 -c` の中のループ、別のスクリプトの中のループ、ダブルクォートかヒアドキュメントの
中身の `$( )` の中の、`case` のパターンの `)` より後の字(そこに在るループと、`case` を囲むループの `sleep`。パターンの `)` を
`$( )` の閉じと読む。ダブルクォートの中では、その後ろに引用符が在ると、後の行のループも見えないことがある。2026-12-28 に、会話の記録の `case … esac` を持つコマンド 357 本を調べると、
この形は 0 本だったので、読みを足していない)。

写した元: my_notes の master 2d951aab の tools/no_wait_loop.py(判定)と tools/no_preread.py の executed_text
(引用符とヒアドキュメントを外す)。変えたのは、落ちたら止める・止めた記録を書く・`while read` を外す・`for ((;;))` を待ちと見る・`bash -o pipefail -c`
の中も見る・コメントを外す・パスで呼ぶシェルと長いオプションのシェル(`/bin/bash -c`・`bash --norc -c`)の中も見る・引用符とコメントの中の `<<WORD` をヒアドキュメントと読まない(ダブルクォートの中の `$( )` の中は読む)・
終わりの語を `\\` で引用する形と `-` を持つ形(`<<\\EOF`・`<<'END-1'`)もヒアドキュメントと読む・
`$( )` と `` ` ` `` の中のヒアドキュメントは閉じる記号(`EOF)`・`` EOF` ``)でも終わると読む、の 10 個。

中身の字の読み(引用符・コメント・ヒアドキュメントを外して、シェルが走らせる所だけを取り出す)は隣の waitgate_text.py に在る。
このファイルは入口で、ループと待ちの語の形・止める訳の文・判定(reason_in)を持つ。
"""
from __future__ import annotations

import os
import re
import sys

sys.dont_write_bytecode = True
# `sys.path[0]` に頼らない(coldread-gate.py が claude_auth を読むのと同じ)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate_shell  # noqa: E402
from hook_input import read_hook_input  # noqa: E402
from waitgate_flags import read_both_ways  # noqa: E402
from waitgate_text import executed_text  # noqa: E402

# コマンドの頭(行頭・区切りの記号・括弧・do/then/else/if/elif/coproc/time〔-p〕の後)に在るループの語
# 区切りの後は空白とタブだけを飛ばす(改行は区切りの側で読む)。\s* にすると、空の行が続く所で改行ごとに残りの改行の全部を
# 読み直して長さの 2 乗の手間になり、8 万行で 50 秒かかってフックの時間切れで通っていた
_LOOP_HEAD = r"(?:^|[;&|(){}!\n]|\b(?:do|then|else|if|elif|coproc|time(?:[ \t]+-p)?)\b)[ \t]*"
FOR = re.compile(_LOOP_HEAD + r"for\s")
# `while read` は行を読み終えれば終わるので待ちでない(`ps aux | grep x | while read p; do kill $p; done`)。
# 終わる条件の無い `for ((;;))` は while と同じに見る(写した元から足した)
# read の前の空白は先読みの中で読む(外で \s+ と読むと、空白が 2 つ以上のとき 1 つ手前で切れて read を見落とし、`while  read p` を止めていた)
WHILE_UNTIL = re.compile(_LOOP_HEAD + r"(?:(?:while|until)(?!\s+(?:IFS=\S*\s+)?read\b)\s|for\s*\(\([^;]*;\s*;)")
# コマンド行の全体から探す形。pgrep・pidwait の -f(-fl・-af など)と --full、pkill -0(生きているかだけを見る)、
# ps の出力を grep する形。`2>&1` の & では切らない
_ARGS = r"(?:[^|;&\n]|\d?>&\d?)*?"
PGREP_FULL = re.compile(
    r"\b(?:pgrep|pidwait)\b" + _ARGS + r"\s(?:-[A-Za-z]*f[A-Za-z]*|--full)\b"
    r"|\bpkill\b" + _ARGS + r"\s-0\b"
)
PS_GREP = re.compile(r"\bps\b(?:[^;&\n]|\d?>&\d?)*\|&?\s*(?:grep|egrep|fgrep|rg)\b")
SLEEP = re.compile(r"\bsleep\b")
# 前段の絞り: ループの語が無ければ解析しない
LOOP_WORD_RE = re.compile(r"\b(?:while|until|for)\b")

HOW_TO_WAIT = (
    "待つ対象のコマンドそのものを Bash の `run_in_background` で走らせ、ターンを終えて終わりの知らせを待つ"
    "(`nohup … &` で出した処理には終わりの知らせが来ない)。待つ先が出力ファイルなら、それを書くコマンドを "
    "`run_in_background` で走らせる。外の状態(PR の検査・マージキュー・ほかの PR のマージ)を待つときは、状態が変わると"
    "終わるコマンドが在れば、それ(PR の検査なら `gh pr checks <番号> --watch`)を `run_in_background` で走らせる。待つコマンドの無い状態"
    "(PR のマージ・マージキューなど)は、回数の決まった `for` のループ(例: `for i in $(seq 1 120); do s=$(gh pr view <番号> --json state "
    "-q .state); [ -n \"$s\" ] && [ \"$s\" != OPEN ] && break; sleep 60; done; echo $s`)を `run_in_background` で走らせる。"
    "`sleep` を回す `for` は、`pgrep -f`・`pkill -0`・`ps | grep` を一緒に置かなければこのゲートを通る。回数を使い切って"
    "終わったら、状態を確かめて置き直す。止めた形のまま通す逃げ道は無い。"
)
REASON_FULL = (
    "waitgate: 裏の処理の終わりを `pgrep -f`・`pkill -0`・`ps | grep` のループで待たない。コマンド行の全体から探すので、"
    "同じ文字列を持つ別の裏のシェル(同じ形の待ちのループ)に当たり、互いに相手を見つけて終わらない"
    "(調べものの部署が約 11 時間止まった)。待ちでないループ(回数の決まった `for` など)と一緒に打ったなら、"
    "`pgrep -f` を別の Bash の呼び出しに分けて打てば通る。\n" + HOW_TO_WAIT
)
REASON_SLEEP = (
    "waitgate: `sleep` を回す `while`・`until` の待ちのループは、前景でも裏でも置かない。待つ条件(出力ファイルの文字、"
    "pid の生き死に)が満たされなければ終わらず、止まったことに気づけない。前景で打っても、Bash の時間の上限を超えると "
    "Claude Code が止めずに裏へ移し、終わらずに残る(28 時間回った会話がある)。\n" + HOW_TO_WAIT
)


def reason_for(command: str) -> str | None:
    """止める訳。通すなら None。読み方の迷う所(# と `$( )` の中のヒアドキュメントの閉じ方)は、waitgate_flags の read_both_ways が
    読み方を替えて reason_in を回す。"""
    return read_both_ways(command, reason_in)


def reason_in(command: str) -> str | None:
    text = executed_text(command)
    while_until = WHILE_UNTIL.search(text)
    sleeps = SLEEP.search(text)
    if while_until or (FOR.search(text) and sleeps):
        waits_on_command_line = PGREP_FULL.search(text) or PS_GREP.search(text)
    else:
        # 回数の決まった for は待ちでない。ps | grep は通すが、pgrep -f は互いに当たって終わらない形になりうるので止める
        waits_on_command_line = FOR.search(text) and PGREP_FULL.search(text)
    if waits_on_command_line:
        return REASON_FULL
    if while_until and sleeps:
        return REASON_SLEEP
    return None


def main() -> None:
    hook = read_hook_input()
    if hook.tool_name != "Bash":
        return
    command = hook.command()
    if not LOOP_WORD_RE.search(command):
        return   # ループの語が無い(bash -c・eval・$( ) の中も字としては同じ文字列に在る)
    reason = reason_for(command)
    if reason is None:
        return
    gate_shell.refuse("waitgate", "deny %s" % " ".join(command.split())[:200], reason)


if __name__ == "__main__":
    gate_shell.run(main, lambda why: "waitgate: 待ちのループの検査自体に失敗した(%s)。" % why)
