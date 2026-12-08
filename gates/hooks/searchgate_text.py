"""searchgate のコマンドの字の読み: $( )・` `・<( ) の置換の中身を取り出す・引用したヒアドキュメントの本文を除く・
二重引用の中の置換を埋め草に替える。
"""
import re

from searchgate_limits import CUT_QUOTES, READS_MAX, SPENT


# _close の答え(text → {$( の位置: 閉じる ) の次の位置か None})。1 つのコマンドの検査で同じ字を何度も渡すので覚えておく
_CLOSES = {}


def _close(text, i):
    """i の $( を閉じる ) の次の位置を、中の単一引用・二重引用・\\・` … `・入れ子の $( ) を見て決める。閉じなければ None。
    中の $( は、その $( から読んだ答えを使う(引用の外でも二重引用の中でも、そこから閉じるまでの読み方は外の $( と同じ)。
    答えは text ごとに覚え、字を 1 度ずつ読む(前は $( ごとに初めから読み直し、閉じない $( が並ぶと字の数の 2 乗の時間が
    かかって、`$($\\)` を 2 万並べたヒアドキュメントで 60 秒かかり、フックの時間切れで探すコマンドを通していた)。それでも
    読んだ字が多すぎれば、読み切れないとして止める(READS_MAX)。"""
    memo = _CLOSES.get(text)
    if memo is None:
        if len(_CLOSES) > 64:
            _CLOSES.clear()
        memo = _CLOSES[text] = {}
    if i in memo:
        return memo[i]
    read = _close_scan(text, i, memo)
    SPENT["reads"] += read
    if SPENT["reads"] > READS_MAX:
        raise ValueError("$( ) と引用が多く、探す場所を読み切れない")
    return memo[i]


def _pair_end(text, j):
    """j の ` か ' の組の閉じの位置。閉じなければ None。"""
    if text[j] == "`":
        return _tick_end(text, j)
    end = text.find("'", j + 1)
    return end if end >= 0 else None


def _scan_open(j, memo, stack):
    """_close_scan の、j の $(。memo に答えが在ればそれ(閉じる ) の次の位置か、閉じなかった印の None)を、無ければ stack に
    積んで中を読む位置を返す。"""
    if j in memo:
        return memo[j]
    stack.append([j, 1, False])
    j += 2
    return j


def _scan_char(c, j, top, stack, memo):
    """_close_scan の、引用の頭・\\・$( ・` でない字 c(j の字)。読んでいる $( の top の二重引用と括弧の深さを替え、閉じた $( を
    stack から降ろして memo に置く。→ 次に読む位置。"""
    if top[2]:
        if c == '"':
            top[2] = False
        j += 1
    elif c == '"':
        top[2] = True
        j += 1
    elif c == "(":
        top[1] += 1
        j += 1
    elif c == ")":
        top[1] -= 1
        j += 1
        if not top[1]:
            memo[stack.pop()[0]] = j
    else:
        j += 1
    return j


def _close_scan(text, i, memo):
    """_close の読み。i の $( から字を 1 度ずつ読み、閉じた $( ごとに閉じる ) の次の位置を memo に置く(閉じなかった物は None)。
    → 読んだ字の数。"""
    n, read = len(text), 0
    # 読んでいる途中の $( ごとに [始まり, 括弧の深さ, 二重引用の中か]。内側の $( が閉じたら外側の続きに戻る
    stack, j = [[i, 1, False]], i + 2
    while stack:
        top = stack[-1]
        if j >= n:
            break
        c = text[j]
        if c == "\\":
            j += 2
        elif text.startswith("$(", j):
            j = _scan_open(j, memo, stack)
            if j is None:
                break
        elif c == "`" or (c == "'" and not top[2]):
            end = _pair_end(text, j)
            if end is None:
                break
            read += end - j
            j = end + 1
        else:
            j = _scan_char(c, j, top, stack, memo)
        read += 1
    for start, _, _ in stack:   # 閉じなかった $( (中の $( が閉じないなら外も閉じない)
        memo[start] = None
    return read


# _count_close の答え(text → {( の位置: 引用を見ずに数えて閉じる ) の次の位置})
_COUNTS = {}


def _count_close(text, i):
    """i の $( を、引用を見ずに括弧を数えて閉じる ) の次の位置。閉じなければ None。括弧の対応は text ごとに 1 度だけ決める
    (前は $( ごとに終わりまで数え直し、閉じない $( を 9000 並べた 99KB の語で 40 秒を超え、フックの時間切れで探すコマンドを
    通していた)。"""
    memo = _COUNTS.get(text)
    if memo is None:
        if len(_COUNTS) > 64:
            _COUNTS.clear()
        memo, opened = {}, []
        for k, c in enumerate(text):
            if c == "(":
                opened.append(k)
            elif c == ")" and opened:
                memo[opened.pop()] = k + 1
        _COUNTS[text] = memo
    return memo.get(i + 1)


def _plain_end(text, j):
    """j から、次の " ・` ・$( (\\ の後の字は飛ばす)の手前までの終わり。"""
    n = len(text)
    while j < n and text[j] not in '"`' and not text.startswith("$(", j):
        j += 2 if text[j] == "\\" else 1
    return min(j, n)


def _tick_end(text, i):
    """i の ` を閉じる ` の位置(\\ の後の字は飛ばす)。閉じなければ None。"""
    j = i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == "`":
            return j
        else:
            j += 1
    return None


def substitutions(text, bare=True, heredoc=False):
    """引用の単一の外にある $( … ) と ` … ` の中身。二重引用の中も読む(シェルが展開する)。bare が偽なら、引用の外の $( … ) は
    返さない(トークン化がその語に中身を subs として残すか、閉じる所を言い切れなければ単純コマンドに割り、外のコマンドの cd と
    代入の中で見るので)。heredoc が真なら、text は
    区切りを引用しないヒアドキュメントの本文で、' と " は引用でなく字(シェルは本文の中のどこの $( … ) も走らせる)。"""
    out, i, quote, n = [], 0, None, len(text)
    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            i += 1
        elif c == "'" and quote is None and not heredoc:
            quote = "'"
        elif c == '"' and not heredoc:
            quote = None if quote == '"' else '"'
        elif text.startswith("$(", i) and not text.startswith("$((", i):
            i = _paren_substitution(text, i, n, bare, quote, out)
            continue
        elif c == "`":
            j = text.find("`", i + 1)
            if j < 0:
                break
            out.append(text[i + 1:j])
            i = j
        i += 1
    return out


def _paren_substitution(text, i, n, bare, quote, out):
    """substitutions の、i の $( … )。中身を out に足し(bare が偽で引用の外なら、中の ` … ` だけ)、閉じる ) の次の位置を返す。
    quote は i の所の引用(二重引用の中なら '"')。"""
    jc = _count_close(text, i)
    j = jc or n
    # 引用の中の ) では閉じない(前は引用を見ずに数え、`x=$(echo ')' `rg foo /`)` の ' の中の ) で閉じたと読んで、後ろの
    # ` … ` を単一引用の中と見て通していた)。引用を見て閉じる所が決まればそこまでを中身にし、決まらないときだけ引用を
    # 見ない数え方の所にする(前は遠い方まで中身にし、`x=$(sed 's/(.*//' f); n=`rg foo /`` の引用の中の ( で数え方が
    # 閉じずに終わりまで中身と読み、後ろの ` … ` を外のコマンドとして見ずに通していた)
    jq = _close(text, i)
    j = jq or j
    if bare or quote == '"':
        if jq and (jc is None or jq < jc):
            _read_past_close(text, i, jc, jq, out)
        out.append(text[i + 2:j - 1])
    else:
        if "`" in text[i + 2:j - 1]:
            # 中に ` が在る引用の外の $( … ) は、トークン化が語に留めず単純コマンドに割る。割った語は ` の中身を持たないので、
            # 中の ` … ` をここで拾う(前は $( … ) ごと飛ばし、`x=$(echo `rg foo /`)` を通していた)
            out.extend(substitutions(text[i + 2:j - 1], bare=False))
    return j


def _read_past_close(text, i, jc, jq, out):
    """substitutions の、i の $( を引用を見て閉じる所(jq)が、引用を見ない数え方の閉じ(jc。閉じなければ None)より手前のとき、
    数え方の中身も out に足す。読んだ字は予算(SPENT)に数える。"""
    # 引用を見る閉じが数え方の閉じより手前のときは、数え方の中身も読む(引用を見る閉じは case の型・# の注釈・${ } の
    # 中の ) を知らないので、`x="$(echo "(" ; case a in a) :;; esac; rg foo /)"` を手前で閉じ、rg を落としていた)。
    # 数え方が閉じないときは、引用を見る閉じの後ろにすぐ " ・` ・$( が来るなら、そこで閉じたと見て足さない(終わりまで
    # 読むと、`echo "$(echo '(')"; git commit -m "note; find / -name x"` の後ろの引用の中の字をコマンドと読んで止めすぎ、
    # 引用した ( を持つ置換を 600 並べた語で 30 秒を超えていた)。ほかの字が続くなら、手前で閉じたと読み違えた見込みが
    # あるので終わりまで読む(次の " の手前までにすると、`…; esac; echo "hi"; rg foo /)"` の rg を落とす)。読んだ字は
    # 予算に数える。終わりまで読むときは、後ろの " ごとにその手前で切った中身と、終わりの 1 字を落とした中身も読む
    # (外の閉じの " まで中身にすると、`x="$(…; rg foo /)"; echo ok` の中の rg を引用の中と読む)。切るのは、後ろの
    # 初めの CUT_QUOTES 個の " と、その先は ) ごとにその後ろの次の " だけ(" ごとに全部切ると、`echo "$(grep -c "(" f) done"` の後ろに
    # echo "step" を 150 行続けた 11KB の台本で、読んだ量が " の数と長さの積で増えて予算に当たり、止めすぎていた。) の直後の
    # " だけにすると、`x="$(…; rg foo /) tail"; echo ok` の rg を落とす)
    n = len(text)
    end = jc - 1 if jc else n if _plain_end(text, jq) > jq else jq
    if end > jq:
        cuts, shut = [end], False
        if end == n:
            cuts = []
            for k in range(jq, n):
                if text[k] == '"' and (len(cuts) < CUT_QUOTES or shut):
                    cuts.append(k)
                shut = text[k] == ")" or (shut and text[k] != '"')
            cuts += [n - 1, n]
        for cut in cuts:
            out.append(text[i + 2:cut])
            SPENT["reads"] += cut - i
        if SPENT["reads"] > READS_MAX:
            raise ValueError("$( ) と引用が多く、探す場所を読み切れない")


# ${名前} のうち、中に引用も置換も持たない物(without_quoted_bodies が読み飛ばせる形)
_PLAIN_BRACE_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")

_CASE_RE = re.compile(r"(?<![\w.-])(?:case|esac)(?![\w.-])")

_HERE_HEAD_RE = re.compile(r"<<(-)?[ \t]*")


def _past_double_quote(text, i):
    """_closes_in の、i の " を閉じる " の次の位置(\\ の後の字は飛ばす)。閉じなければ text の終わりより後ろ。"""
    j = i + 1
    while j < len(text) and text[j] != '"':
        j += 2 if text[j] == "\\" else 1
    i = j + 1
    return i


def _closes_in(text, s, end, comments):
    """s の `$(` を、bash 3.2 のように括弧と引用符を数えて閉じる ) が、end より前に在るか。3.2 は置換の中のヒアドキュメントを
    知らずに数えるので、本文の中の ) で置換を閉じ、本文の後ろの字をコマンドとして走らせる(`x=$(cat <<'E'` の次の行の
    `a) echo RAN` は 3.2 で echo が走る)。comments が真なら、語の頭の # から行の終わりまでを数えない。"""
    depth, i = 1, s + 2
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return False
            i = j + 1
            continue
        if c == '"':
            i = _past_double_quote(text, i)
            continue
        if comments and c == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            nl = text.find("\n", i)
            i = len(text) if nl < 0 else nl
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return True
        i += 1
    return False


# 標準入力や置換の中身をスクリプトとして走らせうる語(bash <<'EOF'・ssh host bash <<'EOF'・bash -c "$(cat <<'EOF'"・eval)
_SHELL_WORD_RE = re.compile(r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|eval|source)(?![\w.-])")


def _opening_lines(command, at, start):
    """at の `<<` を書いた開始行(\\ で前の行からつながるなら、つないだ行の全部)から、本文の前(start)まで。"""
    head = command.rfind("\n", 0, at) + 1
    while head > 1 and command[head - 2] == "\\" and (head < 3 or command[head - 3] != "\\"):
        head = command.rfind("\n", 0, head - 1) + 1
    return command[head:start]


def without_quoted_bodies(cr, command):
    """区切りを引用したヒアドキュメント(`<<'EOF'`・`<<"EOF"`・`<<\\EOF`・`<<E"OF"`)の本文を除いたコマンド。シェルはその本文を
    展開も実行もしないので、本文の中の字は探すツールの語でない。除く本文が無いか、読み切れない形(閉じない引用・バッククォート・
    `$((`・`$'`・中身の在る `${ }`・case・迷う #・終わりの行の無い本文・bash 3.2 が本文の中で置換を閉じる形)なら None。

    区切りを引用しない本文は除かない(シェルが中の `$( )` を走らせる)。開始行(\\ でつないだ行を含む)にシェル・eval・source の語が
    在る本文も除かない(`bash <<'EOF'`・`ssh host bash <<'EOF'`・`bash -s <<'EOF'` の本文はシェルが走らせるスクリプト。前は除いて、
    `x=$[1+1]; bash <<'EOF'` の本文の `find / -name x` を通していた)。開始行が \\ で次の行へつながるときは、つないだ行の後から
    本文を読む(bash と同じ。つないだ行はコマンドとして残る)。置換の中では、終わりの語に ) を続けた行(`EOF)`)でも本文を閉じる
    (bash 5 の読み。zsh は `EOF` だけの行で閉じるので、zsh の本文はこれより長く、除く字はどちらでも本文の中に在る)。"""
    try:
        spans = _QuotedBodies(cr, command).run()
    except _Unreadable:
        return None
    if not spans:
        return None
    out, at = [], 0
    for start, end in spans:
        out.append(command[at:start])
        at = end
    return "".join(out) + command[at:]


class _Unreadable(Exception):
    """without_quoted_bodies が読み切れない形。without_quoted_bodies は None を返す。"""


class _QuotedBodies:
    """without_quoted_bodies の 1 回の読み。字を左から 1 度だけ読み、読みの状態(開いた $( ・( ・二重引用の積み・次の行から本文を
    読むヒアドキュメント・\\ で引用した字の位置)と、除く本文の範囲(spans)を持つ。字の種類ごとの読みは _in_code と _on_* の
    メソッドで、どれも次に読む位置を返す。読み切れない形なら _Unreadable を投げる。"""

    def __init__(self, cr, command):
        self.cr, self.command = cr, command
        self.stack, self.pending, self.spans = [], [], []
        self.n, self.escaped = len(command), -1

    def run(self):
        """→ 除く本文の (始まり, 終わり) の並び。"""
        command, n, stack = self.command, self.n, self.stack
        i = 0
        while i < n:
            c = command[i]
            top = stack[-1][0] if stack else None
            if c == "\\":
                self.escaped = i + 1
                i += 2
                continue
            if c == "`" or command.startswith(("$((", "$'", '$"'), i):
                raise _Unreadable
            if command.startswith("${", i):
                i = self._on_brace(i)
                continue
            if command.startswith("$(", i):
                stack.append(("$(", i))
                i += 2
                continue
            if top == '"':
                if c == '"':
                    stack.pop()
                i += 1
                continue
            if c == "'":
                i = self._on_single_quote(i)
                continue
            i = self._in_code(i, c, top)
        if stack or self.pending:
            raise _Unreadable
        return self.spans

    def _in_code(self, i, c, top):
        """引用の外の、二重引用の頭・括弧・#・case・<< と、本文を読み待ちのときの改行。"""
        command, stack = self.command, self.stack
        if c == '"':
            stack.append(('"', i))
        elif c == "(":
            self._on_open(i)
        elif c == ")":
            if not stack:
                raise _Unreadable
            stack.pop()
        elif c == "#":
            return self._on_hash(i)
        elif c in "ce" and _CASE_RE.match(command, i):
            raise _Unreadable   # 型の閉じの ) を括弧と数えてしまう
        elif command.startswith("<<<", i):
            i += 3
            return i
        elif command.startswith("<<", i):
            i = self._on_heredoc_head(i, top)
            return i
        elif c == "\n" and self.pending:
            i = self._on_bodies(i)
            return i
        i += 1
        return i

    def _on_brace(self, i):
        """${。中に引用も置換も持たない ${名前} だけを読み飛ばし、閉じの } の次の位置を返す。"""
        command = self.command
        m = _PLAIN_BRACE_RE.match(command, i)
        if m is None:
            raise _Unreadable
        i = m.end()
        return i

    def _on_single_quote(self, i):
        """引用の外の '。閉じの ' の次の位置を返す。"""
        command = self.command
        j = command.find("'", i + 1)
        if j < 0:
            raise _Unreadable
        i = j + 1
        return i

    def _on_open(self, i):
        """引用の外の (。(( は読み切れない。"""
        command, stack = self.command, self.stack
        if command.startswith("((", i):
            raise _Unreadable
        stack.append(("(", i))

    def _on_hash(self, i):
        """引用の外の #。語の頭の # なら行の終わり(改行の位置)へ飛ぶ。→ 次に読む位置。"""
        command = self.command
        prev = command[i - 1] if i else "\n"
        if i - 1 != self.escaped and prev in " \t\n;&|":
            nl = command.find("\n", i)
            i = self.n if nl < 0 else nl
            return i
        if i - 1 != self.escaped and prev in "()<>":
            raise _Unreadable   # zsh はパターンの字と読みうる(`(#i)`)
        i += 1
        return i

    def _on_heredoc_head(self, i, top):
        """<<。区切りの語を読み、次の行から読む本文として pending に積む。"""
        command, cr = self.command, self.cr
        head = _HERE_HEAD_RE.match(command, i)
        j, parts = head.end(), []
        while True:
            p = cr._DELIM_PART_RE.match(command, j)
            if p is None:
                break
            parts.append(p.group(0))
            j = p.end()
        delim = "".join(w[1:] if w[0] == "\\" else w[1:-1] if w[0] in "'\"" else w for w in parts)
        if not cr._DELIM_RE.fullmatch(delim) or not cr._WORD_END_RE.match(command, j):
            raise _Unreadable
        self.pending.append((any(w[0] in "\\'\"" for w in parts), bool(head.group(1)), delim,
                             [at for kind, at in self.stack if kind == "$("], top == "$(", i))
        i = j
        return i

    def _on_bodies(self, i):
        """本文を読み待ちのときの改行。この行で始まったヒアドキュメントの本文を順に読み、除く物を spans に足す。"""
        command, n, pending = self.command, self.n, self.pending
        i += 1
        for quoted, dash, delim, subs, in_sub, at in pending:
            start, close = i, None
            while close is None:
                if i >= n:
                    raise _Unreadable   # 終わりの行が無い
                nl = command.find("\n", i)
                end = n if nl < 0 else nl
                line = command[i:end]
                word = line.lstrip("\t") if dash else line
                if word.rstrip("\r") == delim:
                    close = end + 1
                elif in_sub and word.startswith(delim + ")"):
                    if len(pending) > 1:
                        raise _Unreadable
                    close = i + len(line) - len(word) + len(delim)   # ) からはコマンド
                else:
                    i = end + 1
            if any(_closes_in(command, s, i, comments) for s in subs for comments in (True, False)):
                raise _Unreadable
            if quoted and i > start and not _SHELL_WORD_RE.search(_opening_lines(command, at, start)):
                self.spans.append((start, i))
            i = close
        self.pending = []
        return i


def _filled_copy(cr, text):
    """text の置換のうち、中に " を持つ二重引用の中の $( )・${ } と、全ての ` … ` の中身を、投稿の前のゲートと同じ埋め草に
    替えた写し。` … ` は語に割ると中の空白・; で割れ、x=`echo a` find / の後ろの find をコマンドと読まないので、中身を問わず替える。
    替える物が無いか、閉じる所を言い切れなければ None。"""
    spans = cr.substitution_spans(text)
    chars = None
    for start, end, kind, in_dq in spans or ():
        if kind == "(" and not in_dq:
            continue
        head = start + (1 if kind == "`" else 2)
        body = text[head:end]
        if (in_dq and '"' in body) if kind == "{" else (kind == "`" or '"' in body):
            chars = chars or list(text)
            chars[head:end] = cr.SUB_FILL * (end - head)
    return None if chars is None else "".join(chars)


def word_substitutions(word):
    """語に残った置換(二重引用の中の $( … ) と ` … `)の中身。引用の外の $( … ) は語の subs に在るので、残りの字から探す。"""
    return substitutions(word if getattr(word, "rest", None) is None else word.rest)
