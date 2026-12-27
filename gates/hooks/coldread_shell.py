"""coldread-gate.py の部品: シェルの字のトークン化と単純コマンドへの区切り。語の中の展開される $・` の印(mark_words)。
gh の呼び出しかどうかは見ない(それは coldread_classify)。字句の下回りは coldread_lex、置換の範囲は coldread_subst、ヒアドキュメントの盾は
coldread_shield、行継続と注釈の除去は coldread_normalize。"""
import bisect
import re
import shlex

from coldread_lex import FUNCTION_BODY_HEADS, OP_CHARS, REDIRECT_OPS, RESERVED, TIME_PREFIXES, TIMED_HEADS
from coldread_subst import _live, substitution_spans


# 展開される $ と `、字のままの $ を一時に退ける字(私用の領域の字)。語ごとに、どの $・` が展開されるかを運ぶ(mark_words)
LIVE_DOLLAR, LIVE_TICK, HELD_DOLLAR = "", "", ""


class Word(str):
    """tokenize の語 1 つ。marked は同じ長さの写しで、展開される $・` だけを LIVE_DOLLAR・LIVE_TICK に替えた物
    (重ねられなければ None)。shlex は引用を落とすので、語の字だけでは '$t'(字のまま)と "$t"(展開)を見分けられない。
    subs は、語に留めた引用の外の $( )・<( ) など(bare_spans)の中身の並びで、rest はそれらを語から抜いた残り(無ければ None)。
    語の字は引用を落とした後なので、語から置換を探し直すと引用の中の ) で閉じたと読み違える(探しのゲートは subs を読む)。"""
    marked = None
    subs = ()
    rest = None
    # 引用か \ の後の ( ) だけでできた語(`echo ")"` の `)`・`\(`)。split_commands は演算子の字だけの語を区切りと読むので、括弧の
    # 区切りに数えるが、シェルは字と読む。tokenize が印を付け、閉じたサブシェルの読み(BodyFiles._closed_before)は印が在れば止める側に倒す
    quoted_op = False


def mark_words(norm, tokens):
    """tokenize の語の列(tokens)に、どの $・` が展開されるかの印(Word.marked)を重ねる。重ねられなければ tokens のまま。

    印が無い頃は、本文の値の $名前 と置換の頭をコマンド全体で見ていた。`for t in …; do gh api graphql -f query='mutation($t: ID!) …'
    -f t="$t"` の query は単一引用で字のままなのに、同じ名前が展開される所にも在るので読めない物と見て止め、`X=$((1+2)); gh pr comment
    1 --body 'run $(npm bin)/x'` の本文は、ほかの語の $( の頭を含むので止めていた。印は、展開される $・`(_live と同じ見方)を
    私用の字に替えた写しを同じ shlex に通して作る。替えるのは 1 字を 1 字にだけで、引用と区切りの字は替えないので語の切れ目は
    変わらない。それでも写しの語を元の字に戻して元の語と 1 つでも違えば、印を付けずに元の見方(全体で見る)に倒す。
    字のままの $ が後ろの字と $名前 の語を作りうるコマンド('$'S・"$"S。_DOLLAR_JOIN_RE)と、私用の字を元から含むコマンドも同じ。
    """
    if any(c in norm for c in (LIVE_DOLLAR, LIVE_TICK, HELD_DOLLAR)) or _DOLLAR_JOIN_RE.search(norm):
        return tokens
    spots, in_dq = [], set()
    _live(norm, lambda t, i: t[i] in "$`" and spots.append(i))
    _live(norm, lambda t, i: t[i] == "$" and in_dq.add(i), where=('"',))
    if not spots or _quote_in_substitution(norm, spots, in_dq):
        return tokens
    chars = list(norm)
    for i in spots:
        chars[i] = LIVE_DOLLAR if norm[i] == "$" else LIVE_TICK
    marked = tokenize("".join(chars))
    if marked is None or len(marked) != len(tokens):
        return tokens
    words = []
    for tok, m in zip(tokens, marked):
        if m.replace(LIVE_DOLLAR, "$").replace(LIVE_TICK, "`") != tok:
            return tokens
        w = Word(tok)
        w.marked, w.subs, w.rest = m, getattr(tok, "subs", ()), getattr(tok, "rest", None)
        w.quoted_op = getattr(tok, "quoted_op", False)
        words.append(w)
    return words


def _quote_in_substitution(norm, spots, in_dq):
    """二重引用の中で展開される $( ・ ${ と、`…` の中に引用符が在るか。在れば、bash が置換の中で引用を数え直す所を、_live・shlex は
    外の引用の続きと読む(`"$(printf %s "'")"`・`"${X:-"'"}"`)ので、語の印が bash と食い違う。mark_words は印を付けずに全体で見る
    側へ倒す。in_dq は、二重引用の中で展開される $ の位置。

    引用の外の $( と ${ の中は見ない。bash はその中の引用を外と同じに数え、_live・shlex も同じに読むので、印は食い違わない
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


def _quote_in_ticks(norm, spots):
    """_quote_in_substitution の、展開される `…`(spots の ` を前から 2 つずつ組にした間。閉じなければ終わりまで)の中に引用符が在るか。"""
    ticks = [i for i in spots if norm[i] == "`"]
    for a, b in zip(ticks[::2], ticks[1::2] + [len(norm)]):
        if "'" in norm[a + 1:b] or '"' in norm[a + 1:b]:
            return True
    return False


def _quote_in_pairs(norm, opener, closer, heads, quotes):
    """_quote_in_substitution の、1 種類の括弧(opener と closer)の読み。heads の位置で開いた括弧から、組になる閉じ(閉じなければ
    終わり)までの間に、引用符の位置(quotes。並べた物)が在るか。"""
    opened, end = [], len(norm)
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


def _any_between(sorted_positions, a, b):
    """並べた位置(sorted_positions)のどれかが a と b の間(両端を含まない)に在るか。"""
    k = bisect.bisect_right(sorted_positions, a)
    return k < len(sorted_positions) and sorted_positions[k] < b


# tokenize が引用の外の $( )・<( ) などを 1 語に留めるため、shlex に渡す写しで中身の代わりに置く印の字(私用の領域の字)
SUB_OPEN, SUB_CLOSE = "\ue003", "\ue004"

_SUB_SLOT_RE = re.compile(SUB_OPEN + r"(\d+)" + SUB_CLOSE)

_UNMARK = str.maketrans({LIVE_DOLLAR: "$", LIVE_TICK: "`"})


def bare_spans(text):
    """text の、引用の外の $( )・$(( ))・<( )・>( ) の (頭, 閉じる字の位置) の並び(substitution_spans の、種類が ( で二重引用の
    外の物)。語の印(mark_words)の字は元の字に戻して読み、印を付けた写しでも元と同じ所を並べる。"""
    return [(a, b) for a, b, kind, in_dq in substitution_spans(text.translate(_UNMARK)) or () if kind == "(" and not in_dq]


def tokenize(text, words=True):
    """POSIX の引用規則でトークン化する。引用が閉じない等で解析できなければ None。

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
        parts, at = [], 0
        for k, (a, b) in enumerate(spans):
            parts += [text[at:a], "%s%d%s" % (SUB_OPEN, k, SUB_CLOSE)]
            at = b + 1
        shown = "".join(parts) + text[at:]
    tokens = _shlex_words(shown)
    if tokens is None:
        return None
    if any(_paren_word(t) for t in tokens):
        tokens = _mark_quoted_ops(shown, tokens)
    if spans:
        tokens = [_slot_word(t, text, spans) if SUB_OPEN in t else t for t in tokens]
    return tokens


def _shlex_words(text):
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


def _paren_word(tok):
    """語 tok が、split_commands が区切りと読む演算子の字だけでできていて、( か ) を含むか。"""
    return bool(tok) and ("(" in tok or ")" in tok) and all(c in OP_CHARS for c in tok)


def _quoted_parens(text):
    """text の、shlex が引用の中か \\ の後と読む ( ) の位置の並び。"""
    out, i, quote = [], 0, None
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = _paren_in_quote(c, i, quote, out)
        elif c == "\\":
            if text[i + 1:i + 2] in ("(", ")"):
                out.append(i + 1)
            i += 1
        elif quote == '"':
            quote = _paren_in_quote(c, i, quote, out)
        elif c in "'\"":
            quote = c
        i += 1
    return out


def _paren_in_quote(c, i, quote, out):
    """_quoted_parens の、引用 quote(' か ")の中の字 c(位置 i)の読み。( ) なら位置を out に積む。後ろの引用の状態(閉じれば None)を返す。"""
    if c == quote:
        return None
    if c in "()":
        out.append(i)
    return quote


def _mark_quoted_ops(text, tokens):
    """text を割った語の並び tokens のうち、引用か \\ の後の ( ) から来た括弧の語(`echo ")"` の `)`)に印(Word.quoted_op)を付けた並び。

    引用・\\ の後の ( ) を字に替えた写しを同じ shlex に通し、括弧の語が写しで違う語になれば、その語は引用から来た物。替えるのは
    1 字を 1 字にだけなので、語の切れ目は変わらない。それでも語の数が違えば、括弧の語の全部に印を付ける(止める側に倒す)。
    前は引用か \\ の後の ( ) がコマンドのどこかに 1 つでも在れば閉じたサブシェルを読まず、`(cd sub && make) && gh pr create
    --title "feat(gates): y"` の宛先と本文ファイルを決まらない物として止めていた。"""
    spots = _quoted_parens(text)
    if not spots:
        return tokens
    chars = list(text)
    for i in spots:
        chars[i] = "_"
    masked = _shlex_words("".join(chars))
    same = masked is not None and len(masked) == len(tokens)
    out = []
    for n, tok in enumerate(tokens):
        if _paren_word(tok) and not (same and masked[n] == tok):
            tok = Word(tok)
            tok.quoted_op = True
        out.append(tok)
    return out


def _slot_word(tok, text, spans):
    """tokenize が置いた印を元の置換の字に戻した語(Word。subs と rest を付ける)。"""
    held = [spans[int(k)] for k in _SUB_SLOT_RE.findall(tok)]
    w = Word(_SUB_SLOT_RE.sub(lambda m: text[spans[int(m.group(1))][0]:spans[int(m.group(1))][1] + 1], tok))
    w.subs = tuple(text[a + 2:b] for a, b in held)
    w.rest = _SUB_SLOT_RE.sub("", tok)
    return w


class Simple:
    """単純コマンド 1 件: 引数列・リダイレクト((演算子, 行き先) の列)・直前の区切り。

    ops は直前の区切りの演算子と、それが現れた括弧の深さの列((演算子, 深さ))。depth はこのコマンドの深さ
    (サブシェル `( … )` の中なら 1 以上。引用の外の `$( … )` は tokenize が 1 語に留めるので、中を割るのは閉じる所を言い切れない
    物か、tokenize の words を偽にしたときだけ)。sep は ops のうち括弧でないものの代表(効果が届かない演算子が
    在ればそれ、無ければ最後のもの。先頭のコマンドは "")。
    """

    __slots__ = ("args", "redirects", "sep", "ops", "depth")

    def __init__(self, args, redirects, ops, depth):
        self.args, self.redirects, self.ops, self.depth = args, redirects, ops, depth
        plain = [op for op, _ in ops if op not in "()"] or [op for op, _ in ops][-1:]
        weak = [op for op in plain if op not in _SEQUENTIAL]
        self.sep = weak[0] if weak else (plain[-1] if plain else "")


_OP_RE = re.compile(r"&&|\|\||;;|[;&|()\n]")


def head_break(cur, tok):
    """組み立て中の単純コマンドの語 cur の後ろの tok が、コマンドの頭として読まれるか。"time" は cur が `time`・`time -p` などで、
    tok がその後ろの予約語のとき(cur を捨て、tok からがコマンド)。"function" は cur が `function 名前` で、tok が本体の頭の
    ときで(cur を 1 つのコマンドとして閉じ、tok からが本体。`f() { …; }` と同じく、本体は定義の所で走ると読む)。でなければ None。
    split_commands と探しのゲートの layout が同じ所で区切るように、両方がここを通る。"""
    if tuple(cur) in TIME_PREFIXES and tok in TIMED_HEADS:
        return "time"
    if len(cur) == 2 and cur[0] == "function" and tok in FUNCTION_BODY_HEADS:
        return "function"
    return None


def procsub_split(nxt):
    """リダイレクトの後ろの語(0 か 1 個の並び)が、shlex が区切りに割ったプロセス置換の頭(`<(`・`>(`)か。split_commands と探しの
    ゲートの layout が同じ所で読み飛ばすように、両方がここを通る。"""
    return bool(nxt) and nxt[0][:2] in ("<(", ">(") and all(c in OP_CHARS for c in nxt[0])


def _push_ops(tok, ops, depth):
    """区切りの語 tok を演算子に割って (演算子, 括弧の深さ) を ops に積み、後ろの深さを返す。shlex は続いた区切りを 1 語にする(`);`)。"""
    for op in _OP_RE.findall(tok):
        if op == ")":
            depth -= 1
        ops.append((op, depth))
        if op == "(":
            depth += 1
    return depth


def _close_command(cmds, cur, redirects, ops, depth):
    """split_commands の、組み立て中の単純コマンドを cmds に閉じる手 → 次のコマンドの (語, リダイレクト, 前の区切り)。
    語がまだ無ければ閉じる物が無く、リダイレクトと区切りは次の語のコマンドに残す。"""
    if not cur:
        return cur, redirects, ops
    cmds.append(Simple(cur, redirects, ops, depth))
    return [], [], []


def split_commands(tokens):
    """演算子で区切った単純コマンド(Simple)の列。リダイレクトは引数列から除き、redirects に残す。

    区切りを残すのは、本文ファイルのパスを静的に解くとき(変数の代入・cd)に、前のコマンドの効果が
    gh まで届くか(; && 改行なら届く。| & ( ) は別のプロセスなので届かない)を見るため。
    """
    cmds, cur, redirects, ops, depth, cmd_depth, i = [], [], [], [], 0, 0, 0
    while i < len(tokens):
        tok = tokens[i]
        if tok and all(c in OP_CHARS for c in tok):
            if tok in REDIRECT_OPS:
                i = _take_redirect(tokens, i, tok, cur, redirects)
                continue
            # ; | & && || 改行 () は単純コマンドの区切り。shlex は続いた区切りを 1 語にする(`);`)ので演算子に割る
            cur, redirects, ops = _close_command(cmds, cur, redirects, ops, cmd_depth)
            depth = _push_ops(tok, ops, depth)
            i += 1
            continue
        # 予約語はコマンド位置(蓄積中の単純コマンドが空)でだけ読み飛ばす。ここで捌くのは、
        # 同じ意味の `( gh … )` が `(` の区切りとして既に通っていたのに `{ gh …; }` は
        # 抜ける、という非対称を構成として消すため。gh_calls と wants_skip の両方が
        # simple_commands を通るので、表の読者が増えても片方だけ外れることが起きない。
        # 全トークンから除いてはいけない——`--body do` の本文が空になる(実測)。
        brk = head_break(cur, tok)
        if brk == "time":
            cur = []   # `time { gh …; }` の `time` は予約語で、後ろの予約語からがコマンド(前の区切りは後ろのコマンドに残す)
        elif brk == "function":
            # `function f { gh …; }` の `function f` は 1 つのコマンド
            cur, redirects, ops = _close_command(cmds, cur, redirects, ops, cmd_depth)
        if not cur and tok in RESERVED:
            i += 1
            continue
        if not cur:
            cmd_depth = depth
        cur.append(tok)
        i += 1
    _close_command(cmds, cur, redirects, ops, cmd_depth)
    return cmds


def _take_redirect(tokens, i, tok, cur, redirects):
    """split_commands の、i のリダイレクトの演算子 tok の読み。行き先と組にして redirects に積み(先行の fd 番号は cur から外す)、
    次に読む位置を返す。"""
    # 2>&1 の 2 のような先行 fd 番号はリダイレクトの一部で、引数ではない
    if cur and cur[-1].isdigit():
        cur.pop()
    redirects.append((tok, tokens[i + 1] if i + 1 < len(tokens) else ""))
    # 行き先のプロセス置換(`< <(…)`・`> >(…)`)は、ふつう tokenize が 1 語に留める(中は analyze が別に読む)。閉じる所を
    # 言い切れずに shlex が `<(` を区切りに割ったときは、演算子だけを読み飛ばし、`(` をサブシェルの開きに数える。
    # 前は `<(` ごと読み飛ばして中の語を外のコマンドの引数にし、`cat < <(gh pr comment 1 --body-file x.md)` の gh を見落とした
    i += 1 if procsub_split(tokens[i + 1:i + 2]) else 2
    return i


def simple_commands(tokens):
    """演算子で区切った単純コマンドのトークン列を返す。リダイレクトは演算子と行き先ごと除く。"""
    return [c.args for c in split_commands(tokens)]


_SEQUENTIAL = (";", "&&", "\n")   # 前のコマンドの効果(代入・cd)が後ろへ届く区切り


# $ の後に引用か \\ が続き、その後ろが名前の字(字のままの $ と後ろの字が $名前 の語を作りうる: '$'S・"$"S・\\$'S')
_DOLLAR_JOIN_RE = re.compile(r"""\$['"\\]+[A-Za-z_{]""")
