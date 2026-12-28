"""waitgate の字の読みの部品: ヒアドキュメントの中身を外す(drop_heredoc_bodies)。中身をシェルが読む形(`bash <<EOF`)と、
終わりの語を引用しない中身の `$( )`・`` `…` ``(外のシェルが走らせる)は残す。
引用符と `$( )` の閉じる位置も、同じ読み(Scan)が答える。別の読みにすると、コメントの中の `'` などで閉じる所が食い違い、
残した置換の中の引用符が後の行のループを隠す。"""
from __future__ import annotations

import re
from typing import NamedTuple

from gate_chars import find_or_end, past
from waitgate_ends import backtick_end, end_mark, HEREDOC, heredoc_end, heredoc_quoted, heredoc_word, HeredocEnd, logical_line_start, shell_read_body
from waitgate_hash import comment_at
from waitgate_shells import SHELL_STDIN

_EXPANDS = re.compile(r"\$[$(]|`")   # 置換の頭と、`$$`(pid。後の `(` は置換でない)

Span = tuple[int, int]


class _Heredoc(NamedTuple):
    """見つけたヒアドキュメント 1 つ。"""

    head: re.Match[str]   # 演算子と終わりの語(HEREDOC の当たり)
    start: int            # 中身の頭
    end: HeredocEnd
    runs: list[Span]      # 中身のうち、外のシェルが走らせる置換


def drop_heredoc_bodies(command: str) -> str:
    r"""ヒアドキュメントの中身を、シェルが走らせる所だけにする。終わりの語の行は印の行(end_mark)に替える。

    `bash -c "…"` と `` `…` `` の中は、executed_text が `\` を外してから読み直すときに除く。終わりの語の行まで除いていると、2 度目は
    `<<EOF` の後のコードを中身と見て落とし、後の行のループを見落とす(何度除いても同じ結果になるようにする)。
    終わりの語の行をそのまま残すと、語が `while`・`until` ならループの語に、`it's` なら引用符の始まりに見えるので、
    どの語のヒアドキュメントも閉じる印の行に替える。
    `$( )` の中のヒアドキュメントは、外の読みが一緒に見つけて積んでいる。置換ごとに読み直すと、入れ子の深さ × 長さの手間になる。"""
    if "<<" not in command:
        return command
    cuts: list[tuple[int, int, str]] = []   # (頭, 次の位置, 替える字)。互いに重ならない
    starts: dict[int, int] = {}
    for doc in Scan(command).heredocs():
        at = doc.start
        for start, stop in doc.runs:   # 置換は、中の引用符やコメントに隠れないように、1 つずつ行に分けて前に残す
            cuts += (at, start, ""), (stop, stop, "\n")
            at = stop
        if _read_by_shell(command, doc.head.start(), starts):
            rest = drop_heredoc_bodies(_shell_code(command, doc))
        else:
            rest = end_mark(heredoc_word(doc.head)) + "\n" if doc.end.keep > doc.end.stop else ""
        cuts.append((at, doc.end.keep, rest))
    return _replaced(command, sorted(cuts, key=lambda cut: cut[:2]))


def _replaced(text: str, cuts: list[tuple[int, int, str]]) -> str:
    """text の、cuts(頭の順)の所を替えた字。"""
    out: list[str] = []
    copied = 0
    for start, stop, instead in cuts:
        out += text[copied:start], instead
        copied = stop
    return "".join(out) + text[copied:]


def _read_by_shell(command: str, start: int, starts: dict[int, int]) -> bool:
    """start の演算子のヒアドキュメントを、シェルがコードとして読むか(`bash <<EOF`)。starts は logical_line_start の控え。"""
    # 見るのは演算子の前の 1000 字まで(続く行の多い 1 行に演算子が何千も在っても、前を毎回全部は読まない)
    line_start = max(logical_line_start(command, start, starts), start - 1000)
    return SHELL_STDIN.search(command[line_start:start].replace("\\\n", " ")) is not None


def _shell_code(command: str, doc: _Heredoc) -> str:
    """シェルが読む中身のコード。外のシェルが走らせる置換の所は、中のシェルにはその出力が渡るので空白にする。中身の中の
    ヒアドキュメントは、呼び元が除く(`bash <<'X'` の中の `cat <<'E'` の中身の `'` で、後の行のループを引用符の中と取り違えない)。"""
    at = doc.start
    body = _replaced(command[at:doc.end.stop], [(start - at, stop - at, " ") for start, stop in doc.runs])
    return shell_read_body(body, command[doc.end.stop:doc.end.keep], bool(doc.head.group("dash")), heredoc_quoted(doc.head))


class Scan:
    """コマンドの字の読み。ヒアドキュメント(heredocs)と、引用符と `$( )` の閉じる位置(quote_end・paren_end)を探す。引用符とコメントの中の `<<WORD` はヒアドキュメントを始めない(後の行を
    中身と見て落とすとループが見えない)。ダブルクォートの中と、終わりの語を引用しない中身の `$( )` はシェルが走らせるので、中のヒアドキュメントも
    読む(`git commit -m "$(cat <<'EOF'` の中身の `'` で、後の行のループを引用符の中と取り違えない)。行ごとでなくコマンドの
    全体で読むので、複数の行にまたがる引用符も閉じる所まで読む。
    `` `…` `` の中は読まずに越える。シェルは先に閉じる `` ` `` を探し、`\\` を 1 段外してから中を読むので、外した字を持つ
    executed_text が別のコマンドとして読む。"""

    def __init__(self, text: str) -> None:
        self.text = text
        # 中身の中の置換を読む間は、その中身の読み方に替える(_runs)
        self.size = len(text)   # 読む所の終わり(閉じない置換が、中身の後の行を飲まない)
        self.tabs = False       # 行の頭のタブを、外のシェルが `<<-` で除いているか
        self.found: list[_Heredoc] = []
        self.ends: dict[int, int] = {}   # `"` と `$(` の位置 → 閉じる位置(無ければ読む所の終わり)。中の物も一緒に控えるので、入れ子ごとに読み直さない

    def heredocs(self) -> list[_Heredoc]:
        """コマンドの全体の読みで見つけたヒアドキュメント。"""
        self._code(0, False)
        return self.found

    def quote_end(self, start: int) -> int:
        """start の引用符を閉じる位置。閉じていなければ末尾。"""
        if self.text[start] == "'":
            return find_or_end(self.text, "'", start + 1)
        if start not in self.ends:
            self._double_quote(start)
        return self.ends[start]

    def paren_end(self, start: int) -> int:
        """start の `$(` を閉じる `)` の位置。閉じていなければ末尾。"""
        if start not in self.ends:
            self._code(start + 2, True)
        return self.ends[start]

    def _code(self, index: int, in_parens: bool) -> int:
        """index から、シェルが語として読む所を読み、閉じる `)`(in_parens のとき。index は `$(` の次)の位置を返す。無ければ読む所の終わり。"""
        pending: list[re.Match[str]] = []   # この行で始まり、次の行から中身を読むヒアドキュメント
        first, depth = index, 0
        while index < self.size:
            char = self.text[index]
            if char == ")" and in_parens and depth == 0:
                break
            if char == "\n":
                index = self._bodies(index + 1, pending, in_parens)
                pending = []
            elif char == "<" and (head := HEREDOC.match(self.text, index, self.size)):
                pending.append(head)
                index = head.end()
            else:
                if char in "()":
                    depth = max(depth + (1 if char == "(" else -1), 0)
                index = self._past(index, char)
        end = min(index, self.size)
        if in_parens:
            self.ends[first - 2] = end
        return end

    def _past(self, index: int, char: str) -> int:
        """index の char(引用符・コメント・置換の頭なら、その全体)を越えた位置。"""
        if char == "\\":
            return index + 2
        if char == "#" and comment_at(self.text, index):
            return find_or_end(self.text, "\n", index)
        if char == "'":
            return past(self.text, "'", index + 1)
        if char == '"':
            return self._double_quote(index)
        if char == "`":
            return backtick_end(self.text, index) + 1
        if self.text.startswith("$(", index):
            return self._code(index + 2, True) + 1
        return index + 1

    def _double_quote(self, start: int) -> int:
        """start の `"` から始まる引用の次の位置。"""
        index = start + 1
        while index < self.size and self.text[index] != '"':
            char = self.text[index]
            if self.text.startswith("$(", index):
                index = self._code(index + 2, True) + 1
            elif char == "`":
                index = backtick_end(self.text, index) + 1
            else:
                index += 2 if char == "\\" else 1
        self.ends[start] = min(index, self.size)
        return index + 1

    def _bodies(self, index: int, pending: list[re.Match[str]], in_parens: bool) -> int:
        """index の行から、その前の行で始まったヒアドキュメント(pending の順)の中身を読み、読み終えた位置を返す。"""
        for head in pending:
            dash = bool(head.group("dash")) or self.tabs
            end = heredoc_end(self.text[:self.size], index, heredoc_word(head), dash, in_parens)
            self.found.append(_Heredoc(head, index, end, [] if heredoc_quoted(head) else self._runs(index, end.stop, dash)))
            index = end.after
            if end.after != end.keep:
                break   # 置き換えが閉じた。残りのヒアドキュメントの中身は落とさない(見える側に倒す)
        return index

    def _runs(self, index: int, stop: int, tabs: bool) -> list[Span]:
        """終わりの語を引用しない中身(index から stop まで)の中の置換。引用符は字のままで、`'$(…)'` の中も走る。"""
        outer = self.size, self.tabs
        self.size, self.tabs = stop, tabs
        runs: list[Span] = []
        while hit := _EXPANDS.search(self.text, index, stop):
            start = hit.start()
            before = self.text[index:start]
            if (len(before) - len(before.rstrip("\\"))) % 2:
                index = start + 1   # `\` で引用した字
                continue
            if hit.group() == "$$":
                index = hit.end()
                continue
            known = len(self.found)
            index = self._code(start + 2, True) + 1 if hit.group() == "$(" else backtick_end(self.text, start) + 1
            if index > stop:   # 閉じない置換は走らない。残すと、中の引用符が中身の後の行を隠す
                del self.found[known:]
                break
            runs.append((start, index))
        self.size, self.tabs = outer
        return runs
