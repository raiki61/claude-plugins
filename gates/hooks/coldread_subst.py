"""coldread-gate.py の部品: $( )・` `・${ } の置換の範囲と、展開される置換・変数が在るかの見分け。"""
import re

from coldread_lex import _CASE_WORD_RE, push_open, _tick_end


def has_live_variable(text):
    """引用の外(または二重引用の中)に $名前・${ があるか(変数の展開)。単一引用の中は展開されない。"""
    return _live(text, lambda t, i: t[i] == "$" and i + 1 < len(t) and (t[i + 1].isalpha() or t[i + 1] in "_{"))


# 展開される $( と ` の頭(引用・\\ の手前まで)。語は shlex が引用を落とすので、語の中の $( が展開されるかは語の側では分からない
_SUB_HEAD_RE = re.compile(r"""(?:\$\(|`)[^\\"'`()]*""")


def live_substitutions(text):
    """引用の外と二重引用の中の $( と ` の、頭の字の並び。単一引用の中は展開されないので拾わない。
    引用の種別は shlex が落としてしまうので、生の文字列の側で見る(見ないと、本文に ``` を含むだけの文章まで置換渡しと読む)。

    本文の値がこの頭を含めば、その所は展開される置換と見る(coldread_values の BodySink.add)。値の先頭だけを見ていた頃は、
    `--body "See: $(cat x)"` の $(…) を字のまま読ませ、ファイルの中身が出ていた。使うのは語の印(mark_words)が
    重ねられなかったときだけで、そのときは単一引用の中に同じ字が在る本文も止まる(止める側に倒す)。"""
    heads = []

    def hit(t, i):
        if t[i] == "`" or t.startswith("$(", i):
            heads.append(_SUB_HEAD_RE.match(t, i).group(0))
        return False
    _live(text, hit)
    return heads


def substitution_spans(norm):
    """bash が 1 つの語の中で走らせる置換の、(頭, 閉じる字の位置, 種類, 二重引用の中か) の並び。閉じる所を言い切れなければ None。

    見るのは、二重引用の中の $( )・${ } と、`…` と、引用の外の ${ }・$( )・$(( ))・<( )・>( )。種類は ` か ( か { で、
    引用の外の ( の物(bare_spans)は、tokenize が 1 語に留める(前は shlex が ( を区切りと見て語に割り、閉じの ) の後ろの語を
    別のコマンドと読んで、`gh pr comment $(cat n.txt) --body-file x.md` の本文の旗を落とした)。二重引用の中の $( ) と `…` も
    shlex には 1 語で、中の gh の投稿(`u="$(gh pr create --body '…')"`)が語からは見えないので、analyze が中身を別のコマンドとして読む。
    引用の外の ( の物で閉じる所を言い切れない物(case・`…` を含むなど)は並べず、前と同じく 1 字ずつ読み進めて shlex に割らせる。
    1 つでも言い切れなければ、後ろの引用の外の ( の物も並べない(閉じない $( が並ぶと、閉じを探す読みが長さの 2 乗になる)。
    bash は置換の中で引用符を数え直す。中に " を持つ置換は、shlex が置換の途中で二重引用を閉じて語の切れ目が bash と違う
    (`-t "$(printf %s "'")" -b "' -t '$(cat f)' --body 'hello" #'`)ので、analyze が中身を字のままの埋め草に替えてから語に割る。"""
    spans, i, quote, bare = [], 0, None, True
    while i < len(norm):
        c = norm[i]
        if c == "\\":
            i += 1
        elif bare and quote is None and c in "$<>" and norm[i + 1:i + 2] == "(":
            end = substitution_end(norm, i)
            if end is None:
                bare = False
            else:
                spans.append((i, end, "(", False))
                i = end
        elif c == "`" or norm.startswith("${", i) or (quote == '"' and norm.startswith("$(", i)):
            end = substitution_end(norm, i)
            if end is None:
                return None
            spans.append((i, end, "`" if c == "`" else norm[i + 1], quote == '"'))
            i = end
        elif c == '"':
            quote = None if quote == '"' else '"'
        elif c == "'" and quote is None:
            # 単一引用の中は字のまま。閉じの ' まで飛ばす(閉じなければ、残りの全部が引用の中)
            j = norm.find("'", i + 1)
            i = len(norm) if j < 0 else j
        i += 1
    return spans


def _quoted_step(text, i, stack, opens):
    """substitution_end の二重引用の段で i の字を読み、読んだ最後の字の位置を返す。中の ` は数え方が bash とずれうるので None。"""
    c = text[i]
    if c == "\\":
        i += 1
    elif c == '"':
        stack.pop()
    elif c == "`":
        return None
    elif opens:
        i = push_open(text, i, stack)
    return i


def substitution_end(text, start):
    """start の $( ・ ${ ・ ` を bash が閉じる字の位置。言い切れなければ None。

    段(置換・二重引用)を積んで読む。単一引用は組を飛ばす(${ } の段では、組の中に } が在れば読み方が版で割れるので None)。
    `…` の入れ子・$'…'・case(パターンの ) が閉じに見える)・語の頭の #(注釈は normalize_shell が落としたので、残っていれば
    読み方がずれている)・読めなかったヒアドキュメントの <<(shield_heredocs が読めた物は印に替えたので、残った物は中身が
    置換の中に残り、中身の ) で閉じたと見てしまう。`<<\\EOF`)・${ } の段の中の ( { \\・$( ) の段の中の対にならない ) は、
    数え方が bash とずれうるので None。"""
    if text[start] == "`":
        j = _tick_end(text, start)
        return j if j < len(text) else None
    stack, i = [")" if text[start + 1] == "(" else "}"], start + 2
    while i < len(text):
        c, top = text[i], stack[-1]
        opens = text.startswith("$(", i) or text.startswith("${", i)
        if top == '"':
            i = _quoted_step(text, i, stack, opens)
        else:
            i = _unquoted_step(text, i, c, top, stack, opens)
        if i is None:
            return None
        # 段を下ろして空になるのは、start の段を閉じた所だけ(二重引用の段の下には必ず start の段が在る)
        if not stack:
            return None if _CASE_WORD_RE.search(text, start, i) else i
        i += 1
    return None


def _unquoted_step(text, i, c, top, stack, opens):
    """substitution_end の、二重引用の外の段(top は ) か })で i の字 c を読み、読んだ最後の字の位置を返す。数え方が bash と
    ずれうる形(`…`・$'…'・語の頭の #・読めなかった << など)なら None。"""
    if c == "`" or text.startswith("$'", i) or (c == "\\" and top == "}"):
        return None
    elif c == "\\":
        i += 1
    elif c == "'":
        j = text.find("'", i + 1)
        if j < 0 or (top == "}" and "}" in text[i:j]):
            return None
        i = j
    elif c == '"':
        stack.append('"')
    elif c == "#" and top == ")" and text[i - 1] in " \t\n;|&()<>":
        return None
    elif text.startswith("<<", i) and not text.startswith("<<<", i):
        return None
    else:
        i = _nesting_step(text, i, c, top, stack, opens)
    return i


def _nesting_step(text, i, c, top, stack, opens):
    """_unquoted_step の続きで、置換の段の開閉を読む。$( ・ ${ と ( で段を積み、組になる ) ・ } で下ろす。${ } の段の中の ( { と、
    対にならない ) は None。読んだ最後の字の位置を返す。"""
    if opens:
        i = push_open(text, i, stack)
    elif c in "({" and top == "}":
        return None
    elif c == "(":
        stack.append(")")
    elif c in ")}":
        if c == top:
            stack.pop()
        elif c == ")":
            return None
    return i


def _live(text, hit, where=(None, '"')):
    """where に挙げた引用の中(None は引用の外)で hit(text, 位置) が真になる位置が在るか。既定は単一引用の外。"""
    i, quote = 0, None
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote, found = _in_quote(text, i, quote, hit, where)
            if found:
                return True
        elif c == "\\":
            i += 1
        elif quote == '"':
            quote, found = _in_quote(text, i, quote, hit, where)
            if found:
                return True
        elif c in "'\"":
            quote = c
        elif None in where and hit(text, i):
            return True
        i += 1
    return False


def _in_quote(text, i, quote, hit, where):
    """_live の、引用 quote(' か ")の中の i の字の読み → (後ろの引用の状態, hit が真になったか)。閉じの字なら引用を閉じ(None)、
    ほかの字は quote が where に在るときだけ hit に渡す。"""
    if text[i] == quote:
        return None, False
    if quote in where and hit(text, i):
        return quote, True
    return quote, False
