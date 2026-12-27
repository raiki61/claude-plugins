"""coldread-gate.py の部品: シェルの字のトークン化と単純コマンドへの区切り。語の中の展開される $・` の印(mark_words)。
gh の呼び出しかどうかは見ない(それは coldread_classify)。字句の下回りは coldread_lex、置換の範囲は coldread_subst、ヒアドキュメントの盾は
coldread_shield、行継続と注釈の除去は coldread_normalize。"""
from __future__ import annotations

import bisect
import itertools
import re
import shlex
from collections.abc import Sequence

from coldread_lex import FUNCTION_BODY_HEADS, OP_CHARS, REDIRECT_OPS, RESERVED, TIME_PREFIXES, TIMED_HEADS
from coldread_subst import live_places, substitution_spans
from gate_chars import quoted_chars


# 展開される $ と `、字のままの $ を一時に退ける字(私用の領域の字)。語ごとに、どの $・` が展開されるかを運ぶ(mark_words)
LIVE_DOLLAR, LIVE_TICK, HELD_DOLLAR = "", "", ""


class Operator(str):
    """tokenize の、引用の外の区切り 1 つ(;・&&・|・(・> など。shlex は続いた区切りを 1 つにするので `);` も)。引用か \\ の後の同じ字
    (`')'`・`\\;`)は語で、この型にしない。字だけでは見分けられないので、区切りかは型で見る。"""


class Word(str):
    """tokenize の語 1 つ。marked は同じ長さの写しで、展開される $・` だけを LIVE_DOLLAR・LIVE_TICK に替えた物
    (重ねられなければ None)。shlex は引用を落とすので、語の字だけでは '$t'(字のまま)と "$t"(展開)を見分けられない。
    subs は、語に留めた引用の外の $( )・<( ) など(bare_spans)の中身の並びで、rest はそれらを語から抜いた残り(無ければ None)、cuts は
    subs の 1 つずつを抜いた、rest の中の位置の並び。
    語の字は引用を落とした後なので、語から置換を探し直すと引用の中の ) で閉じたと読み違える(探しのゲートは subs を読む)。
    shown は、rest(無ければ語)と同じ長さの写しで、単一引用の中と \\ の後の、字のままの $・` を DEAD に替えた物(無ければ None)。
    語の中の置換(二重引用の中の $( ) と ` … `)は、ここから探す。marked と違い、どのコマンドでも付く。"""
    marked: str | None = None
    subs: tuple[str, ...] = ()
    cuts: tuple[int, ...] = ()
    rest: str | None = None
    shown: str | None = None

    def with_subs_of(self, tok: str) -> Word:
        """tok(tokenize の語)の置換の値(subs・cuts・rest・shown)を写した、この語。"""
        self.subs, self.cuts, self.rest = getattr(tok, "subs", ()), getattr(tok, "cuts", ()), getattr(tok, "rest", None)
        self.shown = getattr(tok, "shown", None)
        return self


def expanded_text(word: str) -> tuple[str, str]:
    """語 word の (残りの字, その写しで、字のままの $・` を DEAD に替えた物)。残りの字は、引用の外の置換(subs)を抜いた物。"""
    rest = getattr(word, "rest", None)
    rest = str(word) if rest is None else rest
    shown = getattr(word, "shown", None)
    return rest, rest if shown is None else shown


def mark_words(norm: str, tokens: list[str]) -> list[str]:
    """tokenize の語の列(tokens)に、どの $・` が展開されるかの印(Word.marked)を重ねる。重ねられなければ tokens のまま。

    印が無い頃は、本文の値の $名前 と置換の頭をコマンド全体で見ていた。`for t in …; do gh api graphql -f query='mutation($t: ID!) …'
    -f t="$t"` の query は単一引用で字のままなのに、同じ名前が展開される所にも在るので読めない物と見て止め、`X=$((1+2)); gh pr comment
    1 --body 'run $(npm bin)/x'` の本文は、ほかの語の $( の頭を含むので止めていた。印は、展開される $・`(live_places)を
    私用の字に替えた写しを同じ shlex に通して作る。替えるのは 1 字を 1 字にだけで、引用と区切りの字は替えないので語の切れ目は
    変わらない。それでも写しの語を元の字に戻して元の語と 1 つでも違えば、印を付けずに元の見方(全体で見る)に倒す。
    字のままの $ が後ろの字と $名前 の語を作りうるコマンド('$'S・"$"S。_DOLLAR_JOIN_RE)と、私用の字を元から含むコマンドも同じ。
    """
    if any(c in norm for c in (LIVE_DOLLAR, LIVE_TICK, HELD_DOLLAR)) or _DOLLAR_JOIN_RE.search(norm):
        return tokens
    spots = [i for i in live_places(norm) if norm[i] in "$`"]
    in_dq = {i for i in live_places(norm, where=('"',)) if norm[i] == "$"}
    if not spots or _quote_in_substitution(norm, spots, in_dq):
        return tokens
    chars = list(norm)
    for i in spots:
        chars[i] = LIVE_DOLLAR if norm[i] == "$" else LIVE_TICK
    marked = tokenize("".join(chars))
    if marked is None or len(marked) != len(tokens):
        return tokens
    words: list[str] = []
    for tok, m in zip(tokens, marked):
        if m.replace(LIVE_DOLLAR, "$").replace(LIVE_TICK, "`") != tok:
            return tokens
        words.append(_marked_word(tok, m))
    return words


def _marked_word(tok: str, marked: str) -> str:
    """tokenize の語 tok に印 marked を重ねた語。区切り(Operator)には印が要らないので、そのまま返す。"""
    if isinstance(tok, Operator):
        return tok
    w = Word(tok).with_subs_of(tok)
    w.marked = marked
    return w


def _quote_in_substitution(norm: str, spots: list[int], in_dq: set[int]) -> bool:
    """二重引用の中で展開される $( ・ ${ と、`…` の中に引用符が在るか。在れば、bash が置換の中で引用を数え直す所を、quoted_chars・shlex は
    外の引用の続きと読む(`"$(printf %s "'")"`・`"${X:-"'"}"`)ので、語の印が bash と食い違う。mark_words は印を付けずに全体で見る
    側へ倒す。in_dq は、二重引用の中で展開される $ の位置。

    引用の外の $( と ${ の中は見ない。bash はその中の引用を外と同じに数え、quoted_chars・shlex も同じに読むので、印は食い違わない
    (中で二重引用の中に置いた $( は、in_dq に入るのでここで見る)。前は引用の外の $( の中の引用符でも印を落とし、
    `id=$(gh api … --jq '.[0].node_id'); gh api graphql -f query='mutation($id: ID!) …' -f id="$id"` の単一引用の中の $id を
    展開される名前と見て止めた(印の無い見方に倒れた)。

    $( と ${ の中は、開く字と閉じる字を数えて閉じる所までとする(\\ も引用も見ない。閉じなければ終わりまで)。前は $( ごとに
    閉じる所まで読み直していたので、閉じない $( が並ぶと長さの 2 乗の時間がかかった(`$(:\\()` を並べた 24KB で 2 秒、
    100KB で 40 秒。フックの時間切れを過ぎると止めずに通る)。今は括弧の種類ごとに 1 度だけ読み、開いた位置を積んで閉じる所と組にする。"""
    if _quote_in_ticks(norm, spots):
        return True
    heads = {i + 1 for i in spots if i in in_dq and norm[i + 1:i + 2] in ("(", "{")}
    if not heads:
        return False
    quotes = [m.start() for m in re.finditer(r"['\"]", norm)]
    if not quotes:
        return False
    for opener, closer in (("(", ")"), ("{", "}")):
        if _quote_in_pairs(norm, opener, closer, heads, quotes):
            return True
    return False


def _quote_in_ticks(norm: str, spots: list[int]) -> bool:
    """_quote_in_substitution の、展開される `…`(spots の ` を前から 2 つずつ組にした間。閉じなければ終わりまで)の中に引用符が在るか。"""
    ticks = [i for i in spots if norm[i] == "`"]
    for a, b in zip(ticks[::2], ticks[1::2] + [len(norm)]):
        if "'" in norm[a + 1:b] or '"' in norm[a + 1:b]:
            return True
    return False


def _quote_in_pairs(norm: str, opener: str, closer: str, heads: set[int], quotes: list[int]) -> bool:
    """_quote_in_substitution の、1 種類の括弧(opener と closer)の読み。heads の位置で開いた括弧から、組になる閉じ(閉じなければ
    終わり)までの間に、引用符の位置(quotes。並べた物)が在るか。"""
    opened: list[int] = []
    end = len(norm)
    for m in re.finditer(re.escape(opener) + "|" + re.escape(closer), norm):
        k = m.start()
        if norm[k] == opener:
            opened.append(k)
        elif opened:
            head = opened.pop()
            if head in heads and _any_between(quotes, head, k):
                return True
    if any(head in heads and _any_between(quotes, head, end) for head in opened):
        return True
    return False


def _any_between(sorted_positions: Sequence[int], a: int, b: int) -> bool:
    """並べた位置(sorted_positions)のどれかが a と b の間(両端を含まない)に在るか。"""
    k = bisect.bisect_right(sorted_positions, a)
    return k < len(sorted_positions) and sorted_positions[k] < b


# tokenize が引用の外の $( )・<( ) などを 1 語に留めるため、shlex に渡す写しで中身の代わりに置く印の字(私用の領域の字)
SUB_OPEN, SUB_CLOSE = "\ue003", "\ue004"

_SUB_SLOT_RE = re.compile(SUB_OPEN + r"(\d+)" + SUB_CLOSE)

# 字のままの $・` を、語の写し(Word.shown)で替える字。展開の頭にも、変数の名前の頭にもならない字にする
DEAD = "."

_UNMARK = str.maketrans({LIVE_DOLLAR: "$", LIVE_TICK: "`"})


def bare_spans(text: str) -> list[tuple[int, int]]:
    """text の、引用の外の $( )・$(( ))・<( )・>( ) の (頭, 閉じる字の位置) の並び(substitution_spans の、種類が ( で二重引用の
    外の物)。語の印(mark_words)の字は元の字に戻して読み、印を付けた写しでも元と同じ所を並べる。"""
    return [(a, b) for a, b, kind, in_dq in substitution_spans(text.translate(_UNMARK)) or () if kind == "(" and not in_dq]


def tokenize(text: str | None, words: bool = True) -> list[str] | None:
    """POSIX の引用規則でトークン化し、語(str か Word)と区切り(Operator)の並びにする。引用が閉じない等で解析できなければ None。

    渡すのは prepare() を通した文字列。ここで正規化しないのは、生の文字列を見る検査
    (live_substitutions)と同じ 1 本を共有させるため——ここに隠すと呼び出し側ごとに
    正規化を掛け直すことになり、100KB の本文で 1 回 6ms を余分に払う。

    引用の外の $( )・$(( ))・<( )・>( )(bare_spans)は、中身ごと 1 語の中に留める(`a$(b)c` は 1 語。二重引用の中の $( ) と同じ)。
    shlex は ( を区切りと見るので、そのままでは置換を閉じる ) の後ろの語を別のコマンドと読み、`gh pr comment $(cat n.txt)
    --body-file x.md` の本文の旗を落とした。中のコマンドは、analyze が read_substitutions で、探しのゲートが語の中身から読む。
    words が偽なら前の割り方のまま(置換の中のコマンドも単純コマンドに割る。書き込み先を拾う _written_by_command と wants_skip)。
    """
    if text is None:
        return None   # normalize_shell が読めない形と見た
    spans = bare_spans(text) if words and SUB_OPEN not in text and SUB_CLOSE not in text else []
    shown = text
    if spans:
        parts: list[str] = []
        at = 0
        for k, (a, b) in enumerate(spans):
            parts += [text[at:a], "%s%d%s" % (SUB_OPEN, k, SUB_CLOSE)]
            at = b + 1
        shown = "".join(parts) + text[at:]
    held, back, dead = _hold_quoted(shown)
    tokens = _shlex_words(held)
    if tokens is None:
        return None
    return [Operator(t) if ops_only(t) else _word(t, text, spans, back, dead) for t in tokens]


def _shlex_words(text: str) -> list[str] | None:
    """text を shlex で語と区切りに割った並び。引用が閉じない等で割れなければ None。"""
    lex = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace = " \t\r"  # 改行は区切りの演算子として残す
    # shlex 自身の注釈処理は使わない(上で bash の規則どおりに落とした)。既定のままだと
    # 語の途中の # でも行末まで読み捨てるので、`--title fix#123 \` の次行の本文旗が消える。
    lex.commenters = ""
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError:
        return None


def ops_only(text: str) -> bool:
    """text が、区切りの字だけでできているか(空なら偽)。"""
    return text[:1] in OP_CHARS and OP_CHARS.issuperset(text)


def _hold_quoted(text: str) -> tuple[str, dict[int, str], dict[int, str]]:
    """text を shlex に渡す写しにする → (写し, 写しの字を元に戻す表, 語の写し〔Word.shown〕に替える表)。

    shlex は引用を落とすので、割った後の語の字だけでは、`')'` と区切りの )、`'$(x)'` と展開される "$(x)" を見分けられない。そこで、
    引用で字のままになった区切りの字と、二重引用の外で引用された $・`(二重引用の中の物は展開される)を、割る前に、text に無い私用の字に
    1 字ずつ替える。区切りの字だけで残った語は、引用の外の区切りと言い切れる。引用符は替えないので、語の切れ目は変わらない。"""
    spots = [i for i, quote in quoted_chars(text) if quote and (text[i] in OP_CHARS or (text[i] in "$`" and quote != '"'))]
    if not spots:
        return text, {}, {}
    free = (c for c in map(chr, range(0xE010, 0x110000)) if c not in text)
    stand_in = {c: next(free) for c in sorted({text[i] for i in spots})}
    chars = list(text)
    for i in spots:
        chars[i] = stand_in[chars[i]]
    back = {ord(s): c for c, s in stand_in.items()}
    return "".join(chars), back, {k: DEAD if c in "$`" else c for k, c in back.items()}


def _word(tok: str, text: str, spans: list[tuple[int, int]], back: dict[int, str], dead: dict[int, str]) -> str:
    """_hold_quoted の写しを割った語 tok を、元の字に戻した語。引用の外の置換の印(SUB_OPEN)か、字のままの $・` を持てば Word で、
    印は text の spans の置換の字に戻し、subs・cuts・rest を付ける。"""
    if not spans or SUB_OPEN not in tok:
        rest, shown = tok.translate(back), tok.translate(dead)
        if shown == rest:
            return rest
        w = Word(rest)
    else:
        parts = _SUB_SLOT_RE.split(tok)   # 残りの字と置換の番号が交互に並ぶ
        held = [spans[int(k)] for k in parts[1::2]]
        bare = "".join(parts[::2])
        rest, shown = bare.translate(back), bare.translate(dead)
        w = Word("".join(itertools.chain.from_iterable(
            (part.translate(back), text[a:b + 1]) for part, (a, b) in zip(parts[::2], held))) + parts[-1].translate(back))
        w.subs = tuple(text[a + 2:b] for a, b in held)
        w.cuts = tuple(itertools.accumulate(len(part) for part in parts[:-1:2]))
        w.rest = rest
    w.shown = None if shown == rest else shown
    return w


class Simple:
    """単純コマンド 1 件: 引数列・リダイレクト((演算子, 行き先) の列)・直前の区切り。

    ops は直前の区切りの演算子と、それが現れた括弧の深さの列((演算子, 深さ))。depth はこのコマンドの深さ
    (サブシェル `( … )` の中なら 1 以上。引用の外の `$( … )` は tokenize が 1 語に留めるので、中を割るのは閉じる所を言い切れない
    物か、tokenize の words を偽にしたときだけ)。sep は ops のうち括弧でないものの代表(効果が届かない演算子が
    在ればそれ、無ければ最後のもの。先頭のコマンドは "")。
    """

    __slots__ = ("args", "redirects", "sep", "ops", "depth")
    args: list[str]                     # 語(Word のことがある)
    redirects: list[tuple[str, str]]    # (演算子, 行き先)
    sep: str
    ops: list[tuple[str, int]]          # (演算子, 括弧の深さ)
    depth: int

    def __init__(self, args: list[str], redirects: list[tuple[str, str]], ops: list[tuple[str, int]], depth: int) -> None:
        self.args, self.redirects, self.ops, self.depth = args, redirects, ops, depth
        plain = [op for op, _ in ops if op not in "()"] or [op for op, _ in ops][-1:]
        weak = [op for op in plain if op not in _SEQUENTIAL]
        self.sep = weak[0] if weak else (plain[-1] if plain else "")


_OP_RE = re.compile(r"&&|\|\||;;|[;&|()\n]")


def head_break(cur: Sequence[str], tok: str) -> str | None:
    """組み立て中の単純コマンドの語 cur の後ろの tok が、コマンドの頭として読まれるか。"time" は cur が `time`・`time -p` などで、
    tok がその後ろの予約語のとき(cur を捨て、tok からがコマンド)。"function" は cur が `function 名前` で、tok が本体の頭の
    ときで(cur を 1 つのコマンドとして閉じ、tok からが本体。`f() { …; }` と同じく、本体は定義の所で走ると読む)。でなければ None。
    split_commands と探しのゲートの layout が同じ所で区切るように、両方がここを通る。"""
    if tuple(cur) in TIME_PREFIXES and tok in TIMED_HEADS:
        return "time"
    if len(cur) == 2 and cur[0] == "function" and tok in FUNCTION_BODY_HEADS:
        return "function"
    return None


def procsub_split(nxt: Sequence[str]) -> bool:
    """リダイレクトの後ろの語(0 か 1 個の並び)が、shlex が区切りに割ったプロセス置換の頭(`<(`・`>(`)か。split_commands と探しの
    ゲートの layout が同じ所で読み飛ばすように、両方がここを通る。"""
    return bool(nxt) and isinstance(nxt[0], Operator) and nxt[0][:2] in ("<(", ">(")


def _push_ops(tok: str, ops: list[tuple[str, int]], depth: int) -> int:
    """区切りの語 tok を演算子に割って (演算子, 括弧の深さ) を ops に積み、後ろの深さを返す。shlex は続いた区切りを 1 語にする(`);`)。"""
    for op in _OP_RE.findall(tok):
        if op == ")":
            depth -= 1
        ops.append((op, depth))
        if op == "(":
            depth += 1
    return depth


def split_commands(tokens: Sequence[str]) -> list[Simple]:
    """演算子で区切った単純コマンド(Simple)の列。リダイレクトは引数列から除き、redirects に残す。

    区切りを残すのは、本文ファイルのパスを静的に解くとき(変数の代入・cd)に、前のコマンドの効果が
    gh まで届くか(; && 改行なら届く。| & ( ) は別のプロセスなので届かない)を見るため。
    """
    return _Splitter().run(tokens)


class _Splitter:
    """split_commands の 1 回の読み。閉じた単純コマンドの列(cmds)と、組み立て中のコマンドの語・リダイレクト・前の区切りと、
    括弧の深さ(depth は今、cmd_depth は組み立て中のコマンドの頭)を持つ。"""

    cmds: list[Simple]
    cur: list[str]
    redirects: list[tuple[str, str]]
    ops: list[tuple[str, int]]

    def __init__(self) -> None:
        self.cmds, self.cur, self.redirects, self.ops = [], [], [], []
        self.depth = self.cmd_depth = 0

    def run(self, tokens: Sequence[str]) -> list[Simple]:
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if not isinstance(tok, Operator):
                self._on_word(tok)
            elif tok in REDIRECT_OPS:
                i = self._on_redirect(tokens, i, tok)
                continue
            else:
                # ; | & && || 改行 () は単純コマンドの区切り。shlex は続いた区切りを 1 語にする(`);`)ので演算子に割る
                self._close()
                self.depth = _push_ops(tok, self.ops, self.depth)
            i += 1
        self._close()
        return self.cmds

    def _close(self) -> None:
        """組み立て中の単純コマンドを閉じる。語がまだ無ければ閉じる物が無く、リダイレクトと区切りは次の語のコマンドに残す。"""
        if self.cur:
            self.cmds.append(Simple(self.cur, self.redirects, self.ops, self.cmd_depth))
            self.cur, self.redirects, self.ops = [], [], []

    def _on_word(self, tok: str) -> None:
        # 予約語はコマンド位置(蓄積中の単純コマンドが空)でだけ読み飛ばす。ここで捌くのは、
        # 同じ意味の `( gh … )` が `(` の区切りとして既に通っていたのに `{ gh …; }` は
        # 抜ける、という非対称を構成として消すため。gh_calls と wants_skip の両方が
        # simple_commands を通るので、表の読者が増えても片方だけ外れることが起きない。
        # 全トークンから除いてはいけない——`--body do` の本文が空になる(実測)。
        brk = head_break(self.cur, tok)
        if brk == "time":
            self.cur = []   # `time { gh …; }` の `time` は予約語で、後ろの予約語からがコマンド(前の区切りは後ろのコマンドに残す)
        elif brk == "function":
            self._close()   # `function f { gh …; }` の `function f` は 1 つのコマンド
        if not self.cur:
            if tok in RESERVED:
                return
            self.cmd_depth = self.depth
        self.cur.append(tok)

    def _on_redirect(self, tokens: Sequence[str], i: int, tok: str) -> int:
        """i のリダイレクトの演算子 tok。行き先と組にして積み(先行の fd 番号は引数から外す)、次に読む位置を返す。"""
        # 2>&1 の 2 のような先行 fd 番号はリダイレクトの一部で、引数ではない
        if self.cur and self.cur[-1].isdigit():
            self.cur.pop()
        self.redirects.append((tok, tokens[i + 1] if i + 1 < len(tokens) else ""))
        # 行き先のプロセス置換(`< <(…)`・`> >(…)`)は、ふつう tokenize が 1 語に留める(中は analyze が別に読む)。閉じる所を
        # 言い切れずに shlex が `<(` を区切りに割ったときは、演算子だけを読み飛ばし、`(` をサブシェルの開きに数える。
        # 前は `<(` ごと読み飛ばして中の語を外のコマンドの引数にし、`cat < <(gh pr comment 1 --body-file x.md)` の gh を見落とした
        return i + (1 if procsub_split(tokens[i + 1:i + 2]) else 2)


def simple_commands(tokens: Sequence[str]) -> list[list[str]]:
    """演算子で区切った単純コマンドのトークン列を返す。リダイレクトは演算子と行き先ごと除く。"""
    return [c.args for c in split_commands(tokens)]


_SEQUENTIAL = (";", "&&", "\n")   # 前のコマンドの効果(代入・cd)が後ろへ届く区切り


# $ の後に引用か \\ が続き、その後ろが名前の字(字のままの $ と後ろの字が $名前 の語を作りうる: '$'S・"$"S・\\$'S')
_DOLLAR_JOIN_RE = re.compile(r"""\$['"\\]+[A-Za-z_{]""")
