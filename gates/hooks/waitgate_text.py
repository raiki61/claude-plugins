"""waitgate の字の読み: コマンドの字から、シェルが走らせる所だけを取り出す(executed_text)。引用符の中身・コメント・
ヒアドキュメントの中身を外し、`bash -c`・`eval` の引数と、ダブルクォートの中と終わりの語を引用しないヒアドキュメントの中身の
`$( )`・`` ` ` `` は残す。

読み方の迷う所(コメントと読むか分からない #・`$( )` の中のヒアドキュメントの閉じ方)は、waitgate_flags の旗(COMMENTS・EARLY_CLOSE)で
読み方を選ぶ。旗を替えて読み直すのは waitgate_flags.read_both_ways だけ。入口は wait-gate.py(このファイルはその部品)。
下回りは隣の部品に在る: バッククォートとヒアドキュメントの閉じの位置 waitgate_ends・# の読み waitgate_hash・中身をシェルが
走らせる形 waitgate_shells・ヒアドキュメントの中身を外すのと、引用符と `$( )` の閉じの位置 waitgate_heredoc。
"""
from __future__ import annotations

import re

from gate_chars import find_or_end
from waitgate_ends import backtick_end, backtick_inner
from waitgate_hash import comment_at
from waitgate_shells import shell_argument_before
from waitgate_heredoc import drop_heredoc_bodies, Scan


def executed_text(command: str) -> str:
    """シェルが走らせる所だけを残したコマンド。

    引用符の中の文字は空白に替え、走る中身(`bash -c` と `eval` の引数、ダブルクォートの中の `$(…)` と `` `…` ``、
    引用符の外の `` `…` ``)は括弧で囲んで残す。ヒアドキュメントの中身で残す所は drop_heredoc_bodies が決める。
    """
    text = drop_heredoc_bodies(command)
    return _Executed(text).code(0, len(text))


class _Executed:
    """ヒアドキュメントの中身を外したコマンド 1 つの読み。置換の中は、切り出さずに同じ字の範囲で読む(閉じる位置と # の読みを
    1 つの読みで揃え、入れ子ごとに読み直さない)。"""

    def __init__(self, text: str) -> None:
        self.text, self.scan = text, Scan(text)

    def code(self, index: int, stop: int) -> str:
        """シェルが語として読む所(index から stop まで)の、executed_text。"""
        text = self.text
        out: list[str] = []
        solid = 0   # out の、空白だけでない最後の片の次の位置(shell_argument_before が末尾の空白を読み直さないため)
        while index < stop:
            if len(out) > solid and not out[-1].isspace():
                solid = len(out)
            char = text[index]
            if char == "#" and comment_at(text, index):
                # 語の頭の # から行末まではコメントで走らない。中の引用符を数えると、後の行のループを引用符の中と取り違える
                index = find_or_end(text, "\n", index)
            elif char in "'\"":
                end = self.scan.quote_end(index)
                if shell_argument_before(out, solid):
                    inner = text[index + 1:end]
                    out.append(" (%s) " % executed_text(inner if char == "'" else re.sub(r"\\([\"\\$`])", r"\1", inner)))
                else:
                    out.append(" " if char == "'" else self._double_quoted(index + 1, end))
                index = end + 1
            elif char == "`":
                end = backtick_end(text, index)
                out.append(" (%s) " % executed_text(backtick_inner(text[index + 1:end])))
                index = end + 1
            else:
                out.append(" " if char == "\\" else char)
                index += 2 if char == "\\" else 1
        return "".join(out)

    def _double_quoted(self, index: int, stop: int) -> str:
        """ダブルクォートの中(index から stop まで)の `$(…)` と `` `…` `` の中身を、走る形にして返す。"""
        text = self.text
        out = [" "]
        while index < stop:
            if text[index] == "\\":
                index += 2
            elif text.startswith("$(", index):
                end = self.scan.paren_end(index)
                out.append(" (%s) " % self.code(index + 2, end))
                index = end + 1
            elif text[index] == "`":
                end = backtick_end(text, index)
                out.append(" (%s) " % executed_text(backtick_inner(text[index + 1:end], quoted=True)))
                index = end + 1
            else:
                index += 1
        return "".join(out)
