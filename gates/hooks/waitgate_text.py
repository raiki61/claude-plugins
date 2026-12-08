"""waitgate の字の読み: コマンドの字から、シェルが走らせる所だけを取り出す(executed_text)。引用符の中身・コメント・
ヒアドキュメントの中身を外し、`bash -c`・`eval` の引数と、ダブルクォートの中の `$( )`・`` ` ` `` は残す。

読み方の迷う所(コメントと読むか分からない #・`$( )` の中のヒアドキュメントの閉じ方)は、waitgate_flags の旗(COMMENTS・EARLY_CLOSE)で
読み方を選ぶ。旗を替えて読み直すのは waitgate_flags.read_both_ways だけ。入口は wait-gate.py(このファイルはその部品)。
下回りは隣の部品に在る: 閉じの位置 waitgate_ends・# の読み waitgate_hash・中身をシェルが走らせる形 waitgate_shells・
ヒアドキュメントの中身を外す waitgate_heredoc。
"""
import re

from waitgate_ends import backtick_end, backtick_inner, next_backtick, paren_end, quote_end
from waitgate_hash import comment_at
from waitgate_shells import shell_argument_before
from waitgate_heredoc import drop_heredoc_bodies


def executed_text(command):
    """シェルが走らせる所だけを残したコマンド。

    引用符の中の文字は空白に替え、走る中身(`bash -c` と `eval` の引数、ダブルクォートの中の `$(…)` と `` `…` ``、
    引用符の外の `` `…` ``)は括弧で囲んで残す。
    """
    command = drop_heredoc_bodies(command)
    out = []
    solid = 0   # out の、空白だけでない最後の片の次の位置(shell_argument_before が末尾の空白を読み直さないため)
    index = 0
    while index < len(command):
        if len(out) > solid and not out[-1].isspace():
            solid = len(out)
        char = command[index]
        if char == "\\":
            out.append(" ")
            index += 2
        elif char == "#" and comment_at(command, index):
            # 語の頭の # から行末まではコメントで走らない。中の引用符を数えると、後の行のループを引用符の中と取り違える
            end = command.find("\n", index)
            index = len(command) if end < 0 else end
        elif char in "'\"":
            end = quote_end(command, index)
            inner = command[index + 1:end]
            out.append(quoted_text(inner, char, out, solid))
            index = end + 1
        elif char == "`":
            # シェルは先に閉じる `` ` `` で閉じる。中の引用符をその先まで数えると、後の行のループを引用符の中と取り違える
            end = next_backtick(command, index + 1)
            out.append(" (%s) " % executed_text(backtick_inner(command[index + 1:end])))
            index = end + 1
        else:
            out.append(char)
            index += 1
    return "".join(out)


def quoted_text(inner, quote, out, solid):
    if shell_argument_before(out, solid):
        if quote == '"':
            inner = re.sub(r"\\([\"\\$`])", r"\1", inner)
        return " (%s) " % executed_text(inner)
    if quote == '"':
        return "".join(" (%s) " % found for found in substitutions(inner)) or " "
    return " "


def substitutions(text):
    """ダブルクォートの中の `$(…)` と `` `…` `` の中身を、走る形にして返す。"""
    found = []
    index = 0
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text.startswith("$(", index):
            end = paren_end(text, index + 1)
            found.append(executed_text(text[index + 2:end]))
            index = end + 1
        elif text[index] == "`":
            end = backtick_end(text, index)
            found.append(executed_text(backtick_inner(text[index + 1:end], quoted=True)))
            index = end + 1
        else:
            index += 1
    return found
