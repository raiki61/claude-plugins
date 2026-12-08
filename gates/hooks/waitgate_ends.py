"""waitgate の字の読みの部品: 引用符・括弧・バッククォート・ヒアドキュメントの閉じの位置と、ヒアドキュメントの頭の形。"""
import re

import waitgate_flags as flags


# `<<<`(here-string)は除く。終わりの語は引用符で囲む形(`<<'END-1'`)と、`\` を前に付けて引用する形(`<<\EOF`)と、
# 引用した片とそのままの片を続けた形(`<<"EO"F`・`<<E\OF`)も読み、シェルと同じく引用を外した字を終わりの語にする。
# 引用の無い頭は英字か _ だけにする(`$((1<<2))` の 2 を終わりの語と読んで後の行を中身と見て落とさない)
_HEREDOC_PIECE = r"'[^'\n]*'|\"[^\"\n]*\"|\\[^\n]"
HEREDOC = re.compile(r"(?<!<)<<(?!<)(?P<dash>-?)[ \t]*(?P<raw>(?:%s|[A-Za-z_])(?:%s|[^\s;&|()<>'\"\\`])*)" % (_HEREDOC_PIECE, _HEREDOC_PIECE))
HEREDOC_PIECE = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|\\([^\n])|(.)")


def heredoc_body_end(text, index, word, dash):
    """index の行から始まるヒアドキュメントの中身の、終わりの語の行(印の行も)の後の位置と、その行が在ったか。無ければ(末尾, 偽)。
    行ごとに読まずに正規表現で探す(入れ子のヒアドキュメントごとに後ろの全部を読むので、行ごとだと深さ × 長さの手間になる)。"""
    ends = re.compile(r"^%s%s$|^%s$" % ("\t*" if dash else "", re.escape(word), re.escape(end_mark(word))), re.M)
    hit = ends.search(text, index) if index == 0 or text[index - 1] == "\n" else None
    if hit is None:
        return len(text), False
    end = text.find("\n", hit.start())
    return (len(text) if end < 0 else end + 1), True


def backtick_inner(text, quoted=False):
    r"""`` `…` `` の中身を、シェルが読む形にする。シェルは先に `\\`・`\$`・`` \` `` の `\` を外してから読む
    (`` `echo \${x%% #*}; …` `` の # は、外した後の `${ }` の中なのでコメントでない)。ダブルクォートの中では `\"` の `\` も外す。"""
    return re.sub(r"\\([\\$`\"])" if quoted else r"\\([\\$`])", r"\1", text)


def quote_end(text, start):
    """start の引用符を閉じる位置。閉じていなければ末尾。"""
    if text[start] == "'":
        end = text.find("'", start + 1)
        return end if end >= 0 else len(text)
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


def paren_end(text, start):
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


def backtick_end(text, start):
    end = text.find("`", start + 1)
    return end if end >= 0 else len(text)


def end_mark(word):
    """ヒアドキュメントの中身を除いた後の、終わりの語の行に替える印の行。シェルに渡るコマンドは C の文字列なので NUL を
    持たず、本物の行と取り違えない。語を 16 進で添えるのは、置換の中のヒアドキュメントの印で、それを囲むヒアドキュメントを
    閉じないため(16 進の字は引用符もループの語も作らない)。"""
    return "\x00" + word.encode().hex()


def shell_read_body(body, dash, closed, quoted):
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


def logical_line_start(text, index, starts):
    """index の在る行の頭。`\\` で前の行に続く行は、続けて 1 行と読む(`bash \\` の次の行の `<<EOF`)。
    starts に行の頭ごとの答えを控え、続く行が多くても前の行を何度もたどらない。"""
    line_start = text.rfind("\n", 0, index) + 1
    chain = []
    while line_start >= 2 and text[line_start - 2] == "\\" and line_start not in starts:
        chain.append(line_start)
        line_start = text.rfind("\n", 0, line_start - 2) + 1
    line_start = starts.get(line_start, line_start)
    for seen in chain:
        starts[seen] = line_start
    return line_start


def _jump(text, index, jumps, ends, early):
    """heredoc_end が index から読む行の頭: 終わりの語の行(ends)・早く閉じる行(early)・`` ` `` を持つ行のどれかに当たりうる、
    いちばん前の行(無ければ末尾)。jumps は種類ごとの前の答えで、読む位置が越えた物だけ探し直して書き換える。"""
    if jumps["ends"] < index:
        hit = ends.search(text, index)
        jumps["ends"] = hit.start() if hit else len(text)
    if jumps["early"] < index:
        hit = early.search(text, index)
        jumps["early"] = hit.start() if hit else len(text)
    if jumps["tick"] < index:
        tick = text.find("`", index)
        jumps["tick"] = len(text) if tick < 0 else text.rfind("\n", 0, tick) + 1
    return max(index, min(jumps.values()))


def heredoc_end(text, index, match, found, stop=None):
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
    word = "".join("".join(piece) for piece in HEREDOC_PIECE.findall(match.group("raw")))
    body_start = index
    closed = False
    keep = len(text)
    tabs = "\t*" if match.group("dash") else ""
    ends = re.compile(r"^%s%s$|^%s$" % (tabs, re.escape(word), re.escape(end_mark(word))), re.M)
    early = re.compile(r"^%s%s[^\n]*\)" % (tabs, re.escape(word)), re.M) if stop == ")" and flags.EARLY_CLOSE else None
    # 下のどれかに当たりうる行の頭(無ければ末尾)。探すのは、読む位置が前の答えを越えたときだけ(当たらない行が続いても
    # 探し直しを掛け算にしない)
    jumps = {"ends": -1, "early": -1 if early else len(text), "tick": -1 if stop == "`" else len(text)}
    while index < len(text):
        # 当たりうる行まで飛ぶ(行ごとに読むと、閉じない入れ子のヒアドキュメントで深さ × 長さの手間になる)
        index = _jump(text, index, jumps, ends, early)
        if index >= len(text):
            break
        end = text.find("\n", index)
        line_end = len(text) if end < 0 else end
        line = text[index:line_end]
        tick = unescaped_backtick(line) if stop == "`" else -1
        if tick >= 0:
            index, closed = index + tick, True
            keep = index
            break
        stripped = line.lstrip("\t") if match.group("dash") else line
        if stripped == word or line == end_mark(word):
            index = len(text) if end < 0 else end + 1
            keep = -index   # 負の数は「終わりの語の行を印の行に替えて、その後から写す」(drop_heredoc_bodies)
            break
        if stop == ")" and flags.EARLY_CLOSE and stripped.startswith(word) and ")" in stripped[len(word):]:
            keep = index
            index, closed = line_end - len(stripped) + len(word), True
            flags.EARLY_CLOSED.append(index)
            break
        index = len(text) if end < 0 else end + 1
    found.append((match.start(), body_start, keep, word))
    return index, closed


def next_backtick(text, start):
    """text の start から後の、`\\` で引用していない最初の `` ` `` の位置。無ければ末尾。"""
    found = unescaped_backtick(text, start)
    return len(text) if found < 0 else found


def unescaped_backtick(line, index=0):
    """line の index から後の、`\\` で引用していない最初の `` ` `` の位置。無ければ -1。"""
    while index < len(line):
        if line[index] == "\\":
            index += 2
        elif line[index] == "`":
            return index
        else:
            index += 1
    return -1
