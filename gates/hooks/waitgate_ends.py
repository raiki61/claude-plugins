"""waitgate の字の読みの部品: 引用符・括弧・バッククォート・ヒアドキュメントの閉じの位置と、ヒアドキュメントの頭の形。"""
from __future__ import annotations

import re
from typing import NamedTuple

import waitgate_flags as flags
from gate_chars import find_or_end, past, unescaped


# `<<<`(here-string)は除く。終わりの語は引用符で囲む形(`<<'END-1'`)と、`\` を前に付けて引用する形(`<<\EOF`)と、
# 引用した片とそのままの片を続けた形(`<<"EO"F`・`<<E\OF`)も読み、シェルと同じく引用を外した字を終わりの語にする。
# 引用の無い頭は英字か _ だけにする(`$((1<<2))` の 2 を終わりの語と読んで後の行を中身と見て落とさない)
_HEREDOC_PIECE = r"'[^'\n]*'|\"[^\"\n]*\"|\\[^\n]"
HEREDOC = re.compile(r"(?<!<)<<(?!<)(?P<dash>-?)[ \t]*(?P<raw>(?:%s|[A-Za-z_])(?:%s|[^\s;&|()<>'\"\\`])*)" % (_HEREDOC_PIECE, _HEREDOC_PIECE))
HEREDOC_PIECE = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|\\([^\n])|(.)")


class HeredocFound(NamedTuple):
    """見つけたヒアドキュメント 1 つ。"""

    start: int        # 演算子の位置
    body_start: int   # 中身の頭
    keep: int         # 写し直す位置(_BodyScan.run)
    word: str         # 終わりの語


def heredoc_word(match: re.Match[str]) -> str:
    """ヒアドキュメントの頭(HEREDOC の当たり)の終わりの語。シェルと同じく引用を外した字。"""
    return "".join("".join(piece) for piece in HEREDOC_PIECE.findall(match.group("raw")))


def _end_line(word: str, dash: bool) -> re.Pattern[str]:
    """終わりの語の行(印の行も)に当たる正規表現。"""
    return re.compile(r"^%s%s$|^%s$" % ("\t*" if dash else "", re.escape(word), re.escape(end_mark(word))), re.M)


def heredoc_body_end(text: str, index: int, word: str, dash: bool) -> tuple[int, bool]:
    """index の行から始まるヒアドキュメントの中身の、終わりの語の行(印の行も)の後の位置と、その行が在ったか。無ければ(末尾, 偽)。
    行ごとに読まずに正規表現で探す(入れ子のヒアドキュメントごとに後ろの全部を読むので、行ごとだと深さ × 長さの手間になる)。"""
    hit = _end_line(word, dash).search(text, index) if index == 0 or text[index - 1] == "\n" else None
    return (len(text), False) if hit is None else (past(text, "\n", hit.start()), True)


def backtick_inner(text: str, quoted: bool = False) -> str:
    r"""`` `…` `` の中身を、シェルが読む形にする。シェルは先に `\\`・`\$`・`` \` `` の `\` を外してから読む
    (`` `echo \${x%% #*}; …` `` の # は、外した後の `${ }` の中なのでコメントでない)。ダブルクォートの中では `\"` の `\` も外す。"""
    return re.sub(r"\\([\\$`\"])" if quoted else r"\\([\\$`])", r"\1", text)


def quote_end(text: str, start: int) -> int:
    """start の引用符を閉じる位置。閉じていなければ末尾。"""
    if text[start] == "'":
        return find_or_end(text, "'", start + 1)
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == '"':
            return index
        elif text.startswith("$(", index):
            index = paren_end(text, index + 1) + 1
        elif text[index] == "`":
            index = backtick_end(text, index) + 1
        else:
            index += 1
    return len(text)


def paren_end(text: str, start: int) -> int:
    """start の `(` を閉じる `)` の位置。引用符の中の括弧は数えない。"""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 1
        elif char in "'\"":
            index = quote_end(text, index)
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return len(text)


def backtick_end(text: str, start: int) -> int:
    return find_or_end(text, "`", start + 1)


def end_mark(word: str) -> str:
    """ヒアドキュメントの中身を除いた後の、終わりの語の行に替える印の行。シェルに渡るコマンドは C の文字列なので NUL を
    持たず、本物の行と取り違えない。語を 16 進で添えるのは、置換の中のヒアドキュメントの印で、それを囲むヒアドキュメントを
    閉じないため(16 進の字は引用符もループの語も作らない)。"""
    return "\x00" + word.encode().hex()


def shell_read_body(body: str, dash: bool, closed: bool, quoted: bool) -> str:
    r"""シェルが読むヒアドキュメントの中身を、外のシェルが中のシェルに渡す形にする。

    `<<-` は行の頭のタブを除く。終わりの語を引用しない中身は、`\\`・`\$`・`` \` `` の `\` と `\` + 改行を外す
    (外した `\` + 改行の次の行は、外のシェルが続きの行と読むので、頭のタブも除かない)。終わりの語の行(closed のとき
    末尾の行)と、その前の行の末尾の `\` + 改行は外さずに残す(つないで、閉じる行を消さない)。"""
    tail = ""
    if closed:
        cut = body.rfind("\n", 0, len(body) - 1) + 1 if body.endswith("\n") else body.rfind("\n") + 1
        body, tail = body[:cut], body[cut:]
    if dash:
        tail = tail.lstrip("\t")
    if quoted:
        return (re.sub(r"(?m)^\t+", "", body) if dash else body) + tail
    if tail and body.endswith("\\\n") and (len(body) - 1 - len(body[:-1].rstrip("\\"))) % 2:
        body, tail = body[:-2], body[-2:] + tail   # 終わりの語の行の前の行の `\` + 改行も残す
    pattern = r"\\([\\$`])|\\\n(\t*)" + (r"|(?m:^)\t+" if dash else "")
    return re.sub(pattern, lambda hit: hit.group(1) or hit.group(2) or "", body) + tail


def logical_line_start(text: str, index: int, starts: dict[int, int]) -> int:
    """index の在る行の頭。`\\` で前の行に続く行は、続けて 1 行と読む(`bash \\` の次の行の `<<EOF`)。
    starts に行の頭ごとの答えを控え、続く行が多くても前の行を何度もたどらない。"""
    line_start = text.rfind("\n", 0, index) + 1
    chain: list[int] = []
    while line_start >= 2 and text[line_start - 2] == "\\" and line_start not in starts:
        chain.append(line_start)
        line_start = text.rfind("\n", 0, line_start - 2) + 1
    line_start = starts.get(line_start, line_start)
    for seen in chain:
        starts[seen] = line_start
    return line_start


def heredoc_end(text: str, index: int, match: re.Match[str], found: list[HeredocFound], stop: str | None = None) -> tuple[int, bool]:
    """index の行から始まるヒアドキュメントの中身を found に積み、(読み終えた位置, 置き換えが閉じたか)を返す。

    ふつうは終わりの語の行の後の位置を返す。終わりが無ければ末尾。`$( )` と `` ` ` `` の中(stop)では、終わりの語の行より
    前に置き換えが閉じることがあり、閉じた後の行はシェルが走らせる。中身と見て末尾まで落とすと、後の行のループが見えない
    (`gh pr comment 5 --body "$(cat <<'EOF'` の終わりを `EOF)"` と書いた後の `until …; do sleep 30; done` を見落として通していた)。
    - `` ` ` `` の中: シェルは先に閉じる `` ` `` を探すので、中身の `` ` `` の所で閉じる(bash・zsh)。
    - `$( )` の中: 終わりの語で始まり、後に `)` を持つ行(`EOF)"`・`EOF )`)で閉じ、語の後はコードとして読む(bash 5 の読み方。
      bash 3.2 は先に `)` を探して閉じるので、どちらでも後の行は走る)。
      zsh は終わりの語だけの行まで中身と読むので、EARLY_CLOSE が偽のときはこの閉じ方をしない(read_both_ways が両方で見る。
      `EOF handling (#12) is fixed; it's …` のような中身の行を閉じと読むと、後の中身の `'` で後の行のループが引用符に隠れる)。
    閉じたときは、閉じる記号の手前(`$( )` は終わりの語の後)の位置を返し、呼び元はその記号から読み続ける。"""
    word = heredoc_word(match)
    end, keep, closed = _BodyScan(text, word, bool(match.group("dash")), stop).run(index)
    found.append(HeredocFound(match.start(), index, keep, word))
    return end, closed


class _BodyScan:
    """heredoc_end の、中身 1 つの終わりの探し。終わりうる行まで飛びながら読む(行ごとに読むと、閉じない入れ子のヒアドキュメントで
    深さ × 長さの手間になる)。"""

    def __init__(self, text: str, word: str, dash: bool, stop: str | None) -> None:
        self.text, self.word, self.dash, self.stop = text, word, dash, stop
        self.ends = _end_line(word, dash)
        self.early: re.Pattern[str] | None = None   # `$( )` を早く閉じる行(`EOF)"`)
        if stop == ")" and flags.EARLY_CLOSE:
            self.early = re.compile(r"^%s%s[^\n]*\)" % ("\t*" if dash else "", re.escape(word)), re.M)
        # 終わりうる行の頭の、種類ごとの前の答え(無ければ末尾)。探すのは、読む位置が前の答えを越えたときだけ(当たらない行が
        # 続いても探し直しを掛け算にしない)
        self.jumps = {"ends": -1, "early": -1 if self.early else len(text), "tick": -1 if stop == "`" else len(text)}

    def run(self, index: int) -> tuple[int, int, bool]:
        """→ (読み終えた位置, 呼び元が写し直す位置, 置き換えが閉じたか)。写し直す位置が負の数なら、「終わりの語の行を印の行に
        替えて、その後から写す」(drop_heredoc_bodies)。"""
        size = len(self.text)
        while (index := self._jump(index)) < size:
            line_end = find_or_end(self.text, "\n", index)
            got = self._closed_by(index, line_end)
            if got is not None:
                return got
            index = min(line_end + 1, size)
        return size, size, False

    def _jump(self, index: int) -> int:
        """index から読む行の頭: 終わりの語の行・早く閉じる行・`` ` `` を持つ行のどれかに当たりうる、いちばん前の行(無ければ末尾)。"""
        text, jumps = self.text, self.jumps
        for kind, line in (("ends", self.ends), ("early", self.early)):
            if line is not None and jumps[kind] < index:   # line が None の early は末尾のまま
                hit = line.search(text, index)
                jumps[kind] = hit.start() if hit else len(text)
        if jumps["tick"] < index:
            tick = text.find("`", index)
            jumps["tick"] = len(text) if tick < 0 else text.rfind("\n", 0, tick) + 1
        return max(index, min(jumps.values()))

    def _closed_by(self, index: int, line_end: int) -> tuple[int, int, bool] | None:
        """index から line_end までの行で中身が終わるなら run の答え、終わらなければ None。"""
        line = self.text[index:line_end]
        tick = unescaped(line, "`", 0) if self.stop == "`" else len(line)
        if tick < len(line):
            return index + tick, index + tick, True
        bare = line.lstrip("\t") if self.dash else line
        if bare == self.word or line == end_mark(self.word):
            after = min(line_end + 1, len(self.text))
            return after, -after, False
        if self.early and bare.startswith(self.word) and ")" in bare[len(self.word):]:
            close = line_end - len(bare) + len(self.word)
            flags.EARLY_CLOSED.append(close)
            return close, index, True
        return None


