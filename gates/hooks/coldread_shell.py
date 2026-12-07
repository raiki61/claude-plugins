"""coldread-gate.py の部品: シェルの字の解析。ヒアドキュメントの盾置換・$( ) と ` ` の置換の範囲・トークン化・単純コマンドへの区切り。
gh の呼び出しかどうかは見ない(それは coldread_classify)。"""
import bisect
import re
import shlex


# ---- 投稿の判定 ------------------------------------------------------------
# 「gh らしさ」と「旗らしさ」を文字列全体へ独立に照合する方式は、複合コマンドで別コマンドの
# 旗を gh の物と誤認し(git checkout -b)、引用・短縮形で取りこぼした(0.2.x で実測)。
# 代わりに、ヒアドキュメントを盾置換 → shlex でトークン化 → 単純コマンドに区切り、gh の
# 引数列の中だけで「本文を運ぶ旗」を見る。単純コマンド分割と旗表は自作なので網羅性はテストで
# 守る。なぜこの方式か・いつ乗り換えるかは docs/coldread-gate-next.md(正本)。
# 対象外と受容した形は gates/README.md「Reach of the net (honest limits)」。
# デリミタは引用の有無(' か " か無し)と . - を許し、<<- の字下げ終端も拾う。
# 行末は \r?\n。コマンド文字列が CRLF で届くと \n 固定では開始行も終端行もマッチせず、
# 正しく書いたヒアドキュメントが「stdin 渡し」という嘘の理由で止まる(実測)。
# 開始行の区切りの後ろには、同じ行で旗やパイプが続きうる(`<<'J' -q .html_url`・`<<'EOF' | tail`)。
# 区切りの直後に改行を求めていた頃は、この形を見落として「別プロセスからの stdin」で止めていた(33 件)。
# 続きは群 3 に取って解析用の文字列に残す(旗もパイプも gh の引数列と区切りとして読む)。区切りの直後に
# 語の切れ目が続くこと((?=…))を求めるのは、`<<EOFX` を区切り EOF と続き X に割らないため。`<<EOF'x` も、bash は
# 引用の続きまでを区切りの語に含める(引用が行をまたげば、区切りの語も行をまたぐ)ので、区切り EOF とは読まない。
# 終わりの行の字下げを許すのは `<<-` のときだけで、許すのもタブだけ(bash と同じ)。`<<EOF` で字下げした `  EOF` の行を
# 終わりと読むと、本文の続きがシェルとして解析され、gh が出す本文の後半が読み役に届かない。
# 本文の無いヒアドキュメント(開始行の次の行が終わりの行)も読む(群 5 は None)。読めないと << が残り、normalize_shell が
# 読めない物として止める。
# 群は 1=`-` 2=引用 3=区切り 4=開始行の続き 5=本文。
HEREDOC_RE = re.compile(
    r"""<<(-)?\s*(['"]?)([A-Za-z_][A-Za-z0-9_.-]*)\2(?=[ \t\r\n;&|<>()`]|$)([^\r\n]*)\r?\n(?:(.*?)\r?\n)??(?(1)\t*)\3(?:\r?\n|\r?$)""",
    re.S,
)

# 本文を運ぶ旗の表(非 api 経路はこれを引く。api・gist 経路は下でハードコード)。
# text=次の値が本文 / file=ファイル指定(- は stdin)。
#
# 長い旗は綴りだけで判定してよい——gh 2.96.0 の全サブコマンドを走査した結果、この 5 つが
# 本文以外を指すのは secret/variable set の --body(値は秘密そのもの)だけだった。
LONG_TEXT_FLAGS = {
    "--body": "text", "--notes": "text", "--comment": "text", "--readme": "text",
    "--body-file": "file", "--notes-file": "file",
}
# シェルの予約語。単純コマンドの先頭語になりうるが、コマンド名ではないので読み飛ばす。
# 飛ばさないと `{ gh …; }`・`if …; then gh …`・`while …; do gh …`・`! gh …` の gh が
# 見えず、投稿が無検査・無記録で通る(両ゲートとも。実測)。同じ意味の `( gh … )` は
# `(` が OP_CHARS にあるので元から通っていた——書き方だけで片方が抜ける状態だった。
# if・while・until も直後に条件のコマンドを取る(`if gh … --body-file f; then` の gh が見えず素通しだった)。
# 載せるのは「直後にコマンドが来る」語だけ。done・fi・in は後ろにコマンドを取らないので
# 入れない(入れても発火させられず、表の全メンバーを検査する回帰が張れない)。
RESERVED = {"{", "!", "then", "else", "elif", "do", "if", "while", "until"}
# 単純コマンドの頭の `time`(予約語。旗は -p と -- だけ)の後ろで、コマンドの頭として読まれる予約語(bash 5.3 で確かめた)。
# `function 名前` の後ろで関数の本体の頭になる語(`function f { …; }` は `f() { …; }` と同じ)。どちらも前は予約語をコマンドの
# 頭でだけ見て、`time { gh …; }`・`time ! gh …`・`function f { gh …; }` の gh を `time`・`function` の引数と読み、見落としていた
TIME_PREFIXES = (("time",), ("time", "-p"), ("time", "--"), ("time", "-p", "--"))
TIMED_HEADS = {"{", "!", "if", "while", "until", "for", "select", "case", "function"}
FUNCTION_BODY_HEADS = {"{", "if", "while", "until", "for", "select", "case"}
OP_CHARS = set("();<>|&\n")
# リダイレクト演算子(演算子と行き先を読み飛ばす)。&> >& <& は & を含むが区切りではない。
REDIRECT_OPS = {"<", ">", ">>", "<<", "<<<", "<&", ">&", "&>", "&>>", ">|"}
# ゲートから漏れたことの検出だけに使う綴り(判定には使わない)。本文旗が単純コマンドの語にあるのに
# 候補も blocked も空なら、投稿でないのではなく解析が取りこぼした疑いがある(当て方は analyze())。
# 権威表から導出する——手で 2 本目の綴り表を持つと、旗を足したとき計器だけが黙り、
# 最も新しい=最も取りこぼしやすい旗のところで数えられなくなる(表と検査の突合は
# tests/coldread-table-case.py)。--body-file は --body\b が既に当てるので重複は無害。
API_BODY_FLAGS = {"--input"}  # classify() の api 経路が本文と見る旗
BODY_FLAG_RE = re.compile(
    "|".join(sorted(re.escape(f) + r"\b" for f in set(LONG_TEXT_FLAGS) | API_BODY_FLAGS))
    + r"|-[fF]\s*body="
)
# 前段の粗選別。gh か dispatch.py の語が無いコマンドは解析しない
SEND_WORD_RE = re.compile(r"\bgh\b|\bdispatch\.py\b")


HEREDOC_MARK = "__HEREDOC%d__"
HEREDOC_MARK_RE = re.compile(r"__HEREDOC\d+__")


class Expands(str):
    """区切りを引用しないヒアドキュメント(`<<EOF`)で、本文に $ か ` が在るもの。シェルが展開するので、字のままの
    本文は実際に出る本文と違う。読ませずに止める印(中身は普通の str として扱える)。"""


# $'…'(ANSI-C の引用)の中の \ の書き方のうち、1 字に決まる物(bash の文書の「ANSI-C Quoting」)
_ANSI_C_SIMPLE = {"a": b"\a", "b": b"\b", "e": b"\x1b", "E": b"\x1b", "f": b"\f", "n": b"\n", "r": b"\r",
                  "t": b"\t", "v": b"\v", "\\": b"\\", "'": b"'", '"': b'"', "?": b"?"}
# $'…' を読めないときに、書き直した単一引用の中に置く印。本文の値に在れば止める(coldread_classify の BodySink.add)
ANSI_C_MARK = "__ANSI_C_UNREADABLE__"
# case と esac の語(コマンドの語の位置かは _command_word_at が見る)。case から esac までは、パターンの ) を括弧の閉じと数えない
_CASE_EVENT = r"(?<![\w-])(?:case(?=[ \t\n])|esac(?=[ \t\r\n;&|)]|$))"
# 盾置換の走査が止まる字(引用・置換の開閉・注釈・ヒアドキュメントの開始)と case・esac の語。間はまとめて飛ばす
_SHIELD_EVENT_RE = re.compile(r"""[\\'"`$()#<}]|""" + _CASE_EVENT)
_OCT_RE = re.compile(r"[0-7]{0,2}")
_HEX_RES = {e: re.compile(r"[0-9A-Fa-f]{1,%d}" % k) for e, k in (("x", 2), ("u", 4), ("U", 8))}


def _ansi_c(text, i):
    r"""text[i] から始まる $'…' を、同じ字を運ぶ単一引用の形に書き直す。(書き直した字, 閉じの次の位置)。閉じが無ければ None。

    $'…' の中は \ が書き方の始まりで、\' は閉じにならない。単一引用と同じに読むと閉じの位置を取り違え、
    `--body $'\''"$(cat x)"\'` の $(…) を単一引用の中の字と読んで、ファイルの中身が出るのに字のままの本文を読ませていた。
    中身は bash 5 と同じに開く: \0 などの NUL はそこから後を捨て、知らない書き方(\q・\x の後に 16 進の字が無い)は \ ごと残す。
    \c(制御の字)・UTF-8 にならない字・字の番号の外の \u は読めない物として ANSI_C_MARK を置く(本文に在れば止める)。
    """
    out, j, n, cut = bytearray(), i + 2, len(text), False
    while j < n and text[j] != "'":
        c = text[j]
        if c != "\\" or j + 1 >= n:
            got = c.encode("utf-8", "surrogatepass")
            j += 1
        else:
            e, j = text[j + 1], j + 2
            if e in _ANSI_C_SIMPLE:
                got = _ANSI_C_SIMPLE[e]
            elif e in "01234567":
                m = _OCT_RE.match(text, j)
                got, j = bytes([int(e + m.group(0), 8) & 0xFF]), m.end()
            elif e in "xuU":
                m = _HEX_RES[e].match(text, j)
                if m is None:
                    got = ("\\" + e).encode("utf-8")
                elif e == "x":
                    got, j = bytes([int(m.group(0), 16)]), m.end()
                else:
                    point, j = int(m.group(0), 16), m.end()
                    if point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
                        return "'%s'" % ANSI_C_MARK, _ansi_c_end(text, j)
                    got = chr(point).encode("utf-8")
            elif e == "c":
                return "'%s'" % ANSI_C_MARK, _ansi_c_end(text, j)
            else:
                got = ("\\" + e).encode("utf-8", "surrogatepass")
        if b"\0" in got:
            cut = True
        if not cut:
            out += got
    if j >= n:
        return None
    try:
        decoded = out.decode("utf-8")
    except UnicodeDecodeError:
        return "'%s'" % ANSI_C_MARK, j + 1
    return "'%s'" % decoded.replace("'", "'\\''"), j + 1


def _ansi_c_end(text, j):
    """$'…' の途中の位置 j から、閉じの次の位置。閉じが無ければ文字列の終わり(字句解析が引用の閉じ忘れとして止める)。"""
    while j < len(text) and text[j] != "'":
        j += 2 if text[j] == "\\" else 1
    return min(j + 1, len(text))


def _comment_at(text, at, escaped_at, closed):
    r"""# が注釈の始まりか。言い切れなければ None。at は # の直前の字の位置(行継続〔\ と改行〕は前後をつなぐので、その手前の字。
    無ければ -1)、escaped_at は直前に \ で引用した字の位置、closed は閉じた ) の位置ごとの種類(_close_paren が書く)。

    shield_heredocs と normalize_shell は、この 1 本で注釈を見分ける。前は盾の側が別の決め方を持ち、置換を閉じる ) の後
    (`cat $(echo a)#x <<EOF`)・\ で引用した空白の後(`a\ #x`)・`${ }`・`…` の中の # を注釈と読んで、その行のヒアドキュメントを
    読み飛ばした。そのため、本文の中の ' を引用の始まりと読み、後ろの gh を引用の中と取り違えていた。

    `)` の後は、閉じた括弧の種類で分ける。置換・プロセス置換・配列の括弧を閉じる `)`(`$(echo a)#x`・`$((1+2))#x`・`<(ls)#x`・
    `a=(x)#x`)の後の # は語の途中で、注釈と見て落とすと同じ行の後ろの gh を見落とす。サブシェル・関数・`(( ))` の括弧を閉じる `)`
    (`(cd x)# …`・`f()# …`)の後は語頭で、注釈の中の引用符を語と読むと次の行の gh を引用の中と取り違える。開きの無い `)` と、
    case の後の `)`(パターンの `)` と置換を閉じる `)` を見分けられない)の後は、読めない物とする(None)。"""
    if at < 0:
        return True
    if at == escaped_at:
        return False   # `a\ #x` の # は語の途中(bash も注釈にしない)
    if text[at] == ")":
        kind = closed.get(at)
        return None if kind is None else kind == "group"
    return text[at] in " \t\n;|&("


def _open_paren(text, i, parens):
    """引用の外の ( を積む。積むのは (種類, 算術の中か)。種類は "word"=置換・プロセス置換・配列の括弧(閉じる ) の後も語が続く)、
    "group"=サブシェル・関数・(( )) の括弧(閉じる ) の後は語頭)。`((`・`$((` とその中の括弧は算術の中で、# は注釈にならない
    (bash は (( から )) までを 1 つの式として読み、行をまたいでも続く)。"""
    arith = text.startswith("((", i) or (i > 0 and text[i - 1] == "(") or bool(parens and parens[-1][1])
    parens.append(("word" if i and text[i - 1] in "$<>=" else "group", arith))


def _close_paren(i, parens, closed, case_at, case_marks):
    """引用の外の ) で積んだ ( を降ろし、閉じた種類を closed に書く。開きの無い ) は種類を言い切れない(None)。
    case の後の ) は、パターンの ) か括弧を閉じる ) か見分けられないので、種類を None にする。case から esac までの間
    (case_marks。_case_word が積む)は、積みも降ろさない(降ろすと、算術の中の印が早く外れて、算術の中の # を注釈と読む)。
    ただし、case の後に開いた算術の括弧は降ろす。パターンの ) は算術の中に来ないので、算術を閉じる ) と言い切れる。前は case の
    後の ) を esac の後も引用の中の case の後も一切降ろさず、`case … in a) n=$((n+1));; esac` の後ろのコマンドの全部を算術の中と
    読んでいた(後ろのヒアドキュメントで止め、`<<1x` を桁送りと読んで本文の中の ' で後ろの gh を引用の中に隠した)。"""
    if i > case_at or case_marks:
        closed[i] = None
        if case_marks and not (len(parens) > case_marks[-1] and parens[-1][1]):
            return
        if parens:
            parens.pop()
        return
    closed[i] = parens.pop()[0] if parens else None


def _command_word_at(text, i):
    """i の語がコマンドの語の位置に在るか(_CASE_WORD_RE と同じ字と予約語の後)。"""
    j = i
    while j > 0 and text[j - 1] in " \t":
        j -= 1
    if j == 0 or text[j - 1] in ";&|(){}!`\n":
        return True
    for w in ("do", "then", "else", "elif", "if", "while", "until", "time"):
        k = j - len(w)
        if k >= 0 and text.startswith(w, k) and (k == 0 or not (text[k - 1].isalnum() or text[k - 1] in "_-")):
            return True
    return False


def _case_word(text, i, word, parens, case_marks):
    """引用の外の case・esac の語。コマンドの語の位置の case で括弧の積みの深さを積み、esac で降ろして、case の後に積んだ
    括弧を捨てる(パターンの ) で降ろさなかった開き〔`(a)` の ( 〕が残らないように)。引用の中・語の途中の case は数えない。"""
    if not _command_word_at(text, i):
        return
    if word == "case":
        case_marks.append(len(parens))
    elif case_marks:
        del parens[case_marks.pop():]


def _case_at(text, start=0):
    """コマンドの語の位置に書いた最初の case の位置(無ければ文字列の長さ)。"""
    m = _CASE_WORD_RE.search(text, start)
    return m.start() if m else len(text)


def _skip_escape(text, i, in_tick):
    r"""\ と、それが引用する字を越えた位置。`…` の中では、bash が先に \\ を \ にしてから中を読むので、\\ の後の字も引用された字
    になる(`` `echo \\'` `` の ' は引用符でない。前は ' を単一引用の始まりと読み、閉じる ` を越えて後ろのヒアドキュメントを
    読み飛ばした)。"""
    if in_tick and text.startswith("\\\\", i):
        j = i + 2
        return j + (2 if text.startswith("\\", j) and text[j + 1:j + 2] in ("\\", "`", "$") else 1)
    return i + 2


def _tick_end(text, i):
    """i の ` を閉じる ` の位置(bash と同じく、\\ の後の字は飛ばして探す)。閉じなければ文字列の長さ。"""
    j = i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == "`":
            return j
        else:
            j += 1
    return len(text)


_HEREDOC_HEAD_RE = re.compile(r"<<(-)?\s*")
# 区切りの語の部品: 引用しない字の並び・\ で引用した 1 字・単一引用・二重引用(中は区切りに使える字だけ)
_DELIM_PART_RE = re.compile(r"""[A-Za-z0-9_.-]+|\\[A-Za-z0-9_.-]|'[A-Za-z0-9_.-]*'|"[A-Za-z0-9_.-]*\"""")
_DELIM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_WORD_END_RE = re.compile(r"(?=[ \t\r\n;&|<>()`]|$)")


def _heredoc_at(text, i, in_sub, top_level):
    r"""i の << が開くヒアドキュメント → (区切りを引用したか, 開始行の続き, 本文, 終わりの行の次の位置)。読めなければ None。

    区切りの語の一部だけを引用した形(`<<\EOF`・`<<E"OF"`・`<<"E"OF`)も読む。bash は語から引用を除いた物(EOF)を区切りにし、
    語のどこかを引用していれば本文を展開しない。前は読めない物として止め、`git commit -F - <<\EOF` の本文に「find」の字が
    在るだけで探しのゲートにも止められた。引用を除いた後に区切りに使えない字の残る形(`<<E\$`)は、今までどおり読まない。
    in_sub(`$(` の段の中)なら、区切りの直後の ) も終わりの行と見る(`x=$(cat <<EOF` … `EOF)`。bash は 3.2 も 5 も、
    そこでヒアドキュメントを終えて置換を閉じ、後ろの行をコマンドとして走らせる。前は読めない物として止めた)。

    置換の中(top_level でない)では、一部だけ引用した区切りの形と、`EOF)` で終わる本文に括弧・引用符・\ を含む形は読まない。
    bash 3.2 は置換の閉じる ) を、ヒアドキュメントを知らずに括弧と引用符を数えて探すので、本文の中の ) で置換を閉じ、
    bash 5 と走る物が割れる(`u="$(cat <<\EOF` の次の行の `)" ; gh …`)。"""
    if not in_sub:
        hm = HEREDOC_RE.match(text, i)
        if hm:
            return bool(hm.group(2)), hm.group(4), hm.group(5) or "", hm.end()
    head = _HEREDOC_HEAD_RE.match(text, i)
    j, parts = head.end(), []
    while True:
        p = _DELIM_PART_RE.match(text, j)
        if p is None:
            break
        parts.append(p.group(0))
        j = p.end()
    quoted = any(w[0] in "\\'\"" for w in parts)
    delim = "".join(w[1:] if w[0] == "\\" else w[1:-1] if w[0] in "'\"" else w for w in parts)
    if not _DELIM_RE.fullmatch(delim) or not _WORD_END_RE.match(text, j):
        return None
    if not top_level and (len(parts) > 1 or parts[0][0] == "\\"):
        return None   # 置換の中の、一部だけ引用した区切り
    if not in_sub and len(parts) == 1 and parts[0][0] != "\\":
        return None   # HEREDOC_RE が読めなかった 1 語の区切り(終わりの行が無い)。同じ探しを 2 度しない
    tail = re.compile(r"([^\r\n]*)\r?\n(?:(.*?)\r?\n)??%s%s(?:\r?\n|\r?$%s)"
                      % ("\t*" if head.group(1) else "", re.escape(delim), r"|(?P<paren>)(?=\))" if in_sub else ""), re.S)
    tm = tail.match(text, j)
    if tm is None:
        return None
    body = tm.group(2) or ""
    if in_sub and tm.group("paren") is not None and re.search(r"""[()'"`\\]""", body):
        return None   # `EOF)` で終わる本文の括弧・引用符で、bash 3.2 が置換を閉じる所が割れる
    return quoted, tm.group(1), body, tm.end()


def _line_runs_on(rest):
    r"""ヒアドキュメントの開始行の続き(HEREDOC_RE の群 4)の後で、bash がその行を次の行へつなぐか。行継続(奇数個の \ で終わる)・
    閉じない引用(' " $'…')・閉じない置換(`$(`・`${`・`` ` ``)で終われば真。bash は本文を、つないだ行の終わりの後から読むので、
    次の行を本文と読むと、つないだ行のコマンド(`cat <<'EOF' \` の次の行の `| gh pr comment 1 --body-file -`)を見落とす。
    注釈(語の頭の #)から後ろは見ない(注釈の中の \ と引用符はつながない)。置換の中の注釈は閉じる ) を隠すので真にする。"""
    stack, i, n, escaped = [], 0, len(rest), -2
    while i < n:
        c, top = rest[i], (stack[-1] if stack else None)
        if c == "\\":
            if i + 1 >= n:
                return True
            escaped = i + 1
            i += 2
            continue
        if top == '"':
            if c == '"':
                stack.pop()
            elif c == "`":
                stack.append("`")
            elif rest.startswith(("$(", "${"), i):
                stack.append(")" if rest[i + 1] == "(" else "}")
                i += 1
            i += 1
            continue
        if c == "`" and top == "`":
            stack.pop()
        elif rest.startswith("$'", i):
            j = i + 2
            while j < n and rest[j] != "'":
                j += 2 if rest[j] == "\\" else 1
            if j >= n:
                return True
            i = j
        elif c == "'":
            j = rest.find("'", i + 1)
            if j < 0:
                return True
            i = j
        elif c in '"`':
            stack.append(c)
        elif rest.startswith(("$(", "${"), i):
            stack.append(")" if rest[i + 1] == "(" else "}")
            i += 1
        elif c == "(" and top == ")":
            stack.append(")")
        elif c in ")}" and c == top:
            stack.pop()
        elif c == "#" and i - 1 != escaped and (i == 0 or rest[i - 1] in " \t;&|"):
            return bool(stack)
        i += 1
    return bool(stack)


def shield_heredocs(command):
    """ヒアドキュメント本文を取り出し、解析用の文字列では番号付きの印に置き換える。$'…' は単一引用の形に書き直す。
    → (解析用の文字列, 本文の並び)。読む所を言い切れなければ解析用の文字列を None にする。

    番号を振るのは、どの単純コマンドに付いたヒアドキュメントかを後で見分けるため。
    番号が無いと、同じ行の別コマンド(cat > f <<EOF)の中身まで gh の本文候補に混ざる。

    開始の << と見るのは引用の外(と、$(…)・`…` の中)だけ。引用の中と ${ } の中の << は字で、bash もヒアドキュメントにしない
    (`${x:-<<EOF}` の後の行は走る)。前は文字列全体を正規表現で置き換えていたので、`--body $'…\ncat <<EOF\n…\nEOF\n…'` や、
    二重引用の本文に引いた `python3 - <<'PY' … PY` の行が本文から抜かれ、読み手には印(__HEREDOC0__)が届いていた。
    引用の状態は左から 1 度だけ追う。置き換えた後は開始行の続きから読み直すので、同じ行の 2 本目の開始
    (`cat <<A > f; gh … <<B`)も拾う(bash も本文を開始の順に読む)。注釈の中の ' や << は数えない。注釈かどうかは
    normalize_shell と同じ _comment_at で決める(normalize_shell は、盾と読みが割れた所を読めない物として止める)。

    `…` は、bash と同じく閉じる ` を先に決め、中で引用を読み違えても閉じる ` で外へ戻る。置換(`$( )`・`…`)の中のヒアドキュメントの
    本文が、置換を閉じた後の行に在る形(`` x=`cat <<EOF` `` と次の行の本文、`$(cat <<EOF)`)は、bash がその行をコマンドとして
    走らせる(`$( )` は bash 3.2。bash 5 は本文と読む)ので、読めない物とする。
    """
    return _Shield(command).run()


class _Unreadable(Exception):
    """読む所を言い切れない。shield_heredocs は解析用の文字列を None にし、normalize_shell は None を返す。"""


class _Shield:
    """shield_heredocs の 1 回の読み。字を左から 1 度だけ読み、読みの状態(書き換えた字・取り出した本文・引用と置換の段・
    括弧と case の積み・行継続)を持つ。段ごとの読みは _in_* のメソッド、引用の外の字の種類ごとの読みは _on_* のメソッドで、
    どれも次に読む位置を返す。読む所を言い切れないときは _Unreadable を投げる。"""

    def __init__(self, command):
        self.bodies = []
        self.text = command
        # 文脈と、$( の段なら開いた括弧の数、`…` の段なら閉じる ` の位置と入る前の括弧の積み。None=引用の外、'"'=二重引用、
        # "("=$(…)、"`"=`…`、"{"=${ }
        self.stack = [[None, 0]]
        self.ticks = []      # stack の中の `…` の段の番号(内側が後ろ)
        self.pending = []    # 置換の中のヒアドキュメントの (段の深さ, 開始行の終わりの改行の位置)。段がそれより前で閉じれば読めない
        # 引用の外の ( の積み(_open_paren)と、閉じた ) の種類と、行継続の後の位置 → 直前の字の位置
        self.parens, self.closed, self.joins = [], {}, {}
        self.case_marks = []   # 開いている case ごとの、case の所の括弧の積みの深さ(_case_word)
        self.escaped_at = -2
        self.case_at = _case_at(self.text)

    def run(self):
        """→ (解析用の文字列, 本文の並び)。読む所を言い切れなければ (None, 本文の並び)。"""
        try:
            return self._read()
        except _Unreadable:
            return None, self.bodies

    def _read(self):
        i = 0
        while True:
            m = _SHIELD_EVENT_RE.search(self.text, i)
            if self.ticks and (m is None or m.start() >= self.stack[self.ticks[-1]][1]):
                end = self.stack[self.ticks[-1]][1]
                if not self._pop_to(self.ticks[-1], end):
                    raise _Unreadable
                i = end + 1
                continue
            if m is None:
                return self.text, self.bodies
            i, c, top = m.start(), m.group(0), self.stack[-1]
            if top[0] == '"':
                i = self._in_double_quote(i, c)
                continue
            if top[0] == "{":
                i = self._in_brace(i, c)
                continue
            i = self._in_code(i, c, top)

    def _pop_to(self, k, at):
        """stack を k 段に戻す。戻す段の中のヒアドキュメントの本文が、閉じる所(at)より後の行に在れば読めない。
        `…` の段を戻すときは、括弧の積みを入る前に戻す(normalize_shell は `…` の中の括弧を数えない)。"""
        stack, ticks, pending = self.stack, self.ticks, self.pending
        while pending and pending[-1][0] > k:
            if at < pending.pop()[1]:
                return False
        while ticks and ticks[-1] >= k:
            self.parens[:] = stack[ticks.pop()][2]
        del stack[k:]
        return True

    def _open_tick(self, at):
        self.ticks.append(len(self.stack))
        self.stack.append(["`", _tick_end(self.text, at), self.parens[:]])

    def _shift(self, at, end, delta):
        """text の at から end の手前までを書き換えて、長さが delta だけ変わった後に、後ろの位置をずらす。
        書き換えた所に在った case(ヒアドキュメントの本文の中など)は、書き換えた所から探し直す。"""
        stack, pending = self.stack, self.pending
        for k in self.ticks:
            if stack[k][1] > at:
                stack[k][1] += delta
        k = len(pending) - 1
        while k >= 0 and pending[k][1] > at:   # 改行の位置の順に並ぶ
            pending[k] = (pending[k][0], pending[k][1] + delta)
            k -= 1
        if self.case_at >= end - 1:
            self.case_at += delta
        elif self.case_at >= at:
            self.case_at = _case_at(self.text, at)

    def _in_double_quote(self, i, c):
        """二重引用の中。見るのは \\・閉じる "・`…`・$( )・${ } の頭だけ。"""
        text, stack = self.text, self.stack
        if c == "\\":
            i = _skip_escape(text, i, bool(self.ticks))
        elif c == '"':
            stack.pop()
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        elif text.startswith("$(", i):
            stack.append(["(", 1])
            i += 2
        elif text.startswith("${", i):
            stack.append(["{", 0])
            i += 2
        else:
            i += 1
        return i

    def _in_brace(self, i, c):
        """${ } の中: 引用と入れ子だけを追う(# も << も字。normalize_shell の ${ } の段と同じ)。"""
        text, stack = self.text, self.stack
        if c == "\\":
            i = _skip_escape(text, i, bool(self.ticks))
        elif c == "'":
            j = text.find("'", i + 1)
            i = len(text) if j < 0 else j + 1
        elif c == '"':
            stack.append(['"', 0])
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        elif text.startswith("${", i):
            stack.append(["{", 0])
            i += 2
        elif c == "}":
            stack.pop()
            i += 1
        else:
            i += 1
        return i

    def _in_code(self, i, c, top):
        """引用の外(と、$(…)・`…` の中)。字の種類ごとに読む。"""
        text = self.text
        if c == "\\":
            i = self._on_backslash(i)
        elif c == "'":
            j = text.find("'", i + 1)
            i = len(text) if j < 0 else j + 1
        elif c == '"':
            self.stack.append(['"', 0])
            i += 1
        elif c == "`":
            self._open_tick(i)
            i += 1
        elif c == "$":
            i = self._on_dollar(i)
        elif c == "(":
            if top[0] == "(":
                top[1] += 1
            _open_paren(text, i, self.parens)
            i += 1
        elif c == ")":
            i = self._on_close_paren(i, top)
        elif c in ("case", "esac"):
            _case_word(text, i, c, self.parens, self.case_marks)
            i += 4
        elif c == "#":
            i = self._on_hash(i)
        elif text.startswith("<<<", i):
            i += 3   # ヒア文字列
        elif text.startswith("<<", i):
            i = self._on_heredoc(i, top)
        else:
            i += 1
        return i

    def _on_backslash(self, i):
        """\\ と改行(行継続)は、つないだ後の位置から直前の字を引けるように覚える。ほかの \\ は次の字を引用する。"""
        text = self.text
        if text.startswith(("\\\n", "\\\r\n"), i):
            k = i + (3 if text[i + 1] == "\r" else 2)
            self.joins[k] = self.joins.get(i, i - 1)
            i = k
        else:
            i = _skip_escape(text, i, bool(self.ticks))
            self.escaped_at = i - 1
        return i

    def _on_dollar(self, i):
        """$。$'…' は単一引用の形に書き直し、$( と ${ は段を開く。"""
        if self.text.startswith("$'", i):
            got = _ansi_c(self.text, i)
            if got is None:
                i += 2   # 閉じの無い $'…'。字句解析が引用の閉じ忘れとして止める
            else:
                self.text = self.text[:i] + got[0] + self.text[got[1]:]
                self._shift(i, got[1], len(got[0]) - (got[1] - i))
                i += len(got[0])
        elif self.text.startswith("$(", i):
            self.stack.append(["(", 1])
            i += 2
        elif self.text.startswith("${", i):
            self.stack.append(["{", 0])
            i += 2
        else:
            i += 2 if self.text.startswith("$$", i) else 1   # $$'…' の $$ は番号の展開で、後ろの ' は単一引用
        return i

    def _on_close_paren(self, i, top):
        """)。$( の段の最後の ) なら段を閉じ、ほかは引用の外の ( の積みから下ろす。"""
        if top[0] == "(":
            top[1] -= 1
            if not top[1]:
                if not self._pop_to(len(self.stack) - 1, i):
                    raise _Unreadable
                self.closed[i] = "word" if i < self.case_at else None
                i += 1
                return i
        _close_paren(i, self.parens, self.closed, self.case_at, self.case_marks)
        i += 1
        return i

    def _on_hash(self, i):
        """#。注釈か言い切れない(normalize_shell が読めない物とする)なら、行の終わりまで飛ばす。"""
        text = self.text
        if _comment_at(text, self.joins.get(i, i - 1), self.escaped_at, self.closed) is False:
            i += 1
        else:   # 注釈か、言い切れない(normalize_shell が読めない物とする)
            nl = text.find("\n", i)
            i = len(text) if nl < 0 else nl
        return i

    def _on_heredoc(self, i, top):
        """<<。本文を取り出し、解析用の文字列では番号付きの印と開始行の続きに置き換える。"""
        hd = _heredoc_at(self.text, i, top[0] == "(", len(self.stack) == 1)
        if hd is None:
            i += 2   # 読めない形(`<<1`・`<<E\$` など)。normalize_shell が、残った << を読めない物として止める
            return i
        quoted, rest, body, end = hd
        if self.ticks and end > self.stack[self.ticks[-1]][1]:
            raise _Unreadable   # 本文が閉じる ` の後の行に在る。bash はその行をコマンドとして走らせる
        if _line_runs_on(rest):
            raise _Unreadable   # 開始行が次の行へつながる。bash は本文を、つないだ行の後から読む
        if self.parens and self.parens[-1][1]:
            # 算術の中の << は桁送りで、bash は後ろの行をコマンドとして走らせる(`$((1<<x))` の後の行)。`((cat <<x)` のように
            # (( を 2 つのサブシェルと読み直す形ではヒアドキュメントになるので、どちらか言い切れない
            raise _Unreadable
        self.bodies.append(Expands(body) if not quoted and re.search(r"[$`]", body) else body)
        head = " " + (HEREDOC_MARK % (len(self.bodies) - 1)) + " "
        new = head + rest + "\n"
        self.text = self.text[:i] + new + self.text[end:]
        self._shift(i, end, len(new) - (end - i))
        if len(self.stack) > 1:
            self.pending.append((len(self.stack), i + len(new) - 1))
        i += len(head)
        return i


def has_live_variable(text):
    """引用の外(または二重引用の中)に $名前・${ があるか(変数の展開)。単一引用の中は展開されない。"""
    return _live(text, lambda t, i: t[i] == "$" and i + 1 < len(t) and (t[i + 1].isalpha() or t[i + 1] in "_{"))


# 展開される $( と ` の頭(引用・\\ の手前まで)。語は shlex が引用を落とすので、語の中の $( が展開されるかは語の側では分からない
_SUB_HEAD_RE = re.compile(r"""(?:\$\(|`)[^\\"'`()]*""")


def live_substitutions(text):
    """引用の外と二重引用の中の $( と ` の、頭の字の並び。単一引用の中は展開されないので拾わない。
    引用の種別は shlex が落としてしまうので、生の文字列の側で見る(見ないと、本文に ``` を含むだけの文章まで置換渡しと読む)。

    本文の値がこの頭を含めば、その所は展開される置換と見る(coldread_classify の BodySink.add)。値の先頭だけを見ていた頃は、
    `--body "See: $(cat x)"` の $(…) を字のまま読ませ、ファイルの中身が出ていた。使うのは語の印(mark_words)が
    重ねられなかったときだけで、そのときは単一引用の中に同じ字が在る本文も止まる(止める側に倒す)。"""
    heads = []

    def hit(t, i):
        if t[i] == "`" or t.startswith("$(", i):
            heads.append(_SUB_HEAD_RE.match(t, i).group(0))
        return False
    _live(text, hit)
    return heads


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
    ticks = [i for i in spots if norm[i] == "`"]
    for a, b in zip(ticks[::2], ticks[1::2] + [len(norm)]):
        if "'" in norm[a + 1:b] or '"' in norm[a + 1:b]:
            return True
    heads = {i + 1 for i in spots if i in in_dq and norm[i + 1:i + 2] in ("(", "{")}
    if not heads:
        return False
    quotes = [m.start() for m in re.finditer(r"['\"]", norm)]
    if not quotes:
        return False
    for opener, closer in (("(", ")"), ("{", "}")):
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
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "\\":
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
            quote = "'"
        i += 1
    return spans


# コマンドの語の位置に書いた case(演算子・括弧・改行と、後ろにコマンドを取る予約語の後)。case のパターンの ) は、置換を
# 閉じる ) と見分けられない。語の位置だけを見るのは、`$(cat docs/use-case.md)`・`grep 'test case'` のように、コマンドの
# 語でない case まで読めない物として止めないため(前は語の境目の case と esac をすべて見て、置換の中に在れば止めていた)
_CASE_WORD_RE = re.compile(r"(?:^|[;&|(){}!`\n]|(?<![\w-])(?:do|then|else|elif|if|while|until|time))[ \t]*case(?=[ \t\n])")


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
            if c == "\\":
                i += 1
            elif c == '"':
                stack.pop()
            elif c == "`":
                return None
            elif opens:
                stack.append(")" if text[i + 1] == "(" else "}")
                i += 1
        elif c == "`" or text.startswith("$'", i) or (c == "\\" and top == "}"):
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
        elif opens:
            stack.append(")" if text[i + 1] == "(" else "}")
            i += 1
        elif c == "(":
            if top == "}":
                return None
            stack.append(")")
        elif c == "{" and top == "}":
            return None
        elif c in ")}":
            if c == top:
                stack.pop()
                if not stack:
                    return None if _CASE_WORD_RE.search(text, start, i) else i
            elif c == ")":
                return None
        i += 1
    return None


def _live(text, hit, where=(None, '"')):
    """where に挙げた引用の中(None は引用の外)で hit(text, 位置) が真になる位置が在るか。既定は単一引用の外。"""
    i, quote = 0, None
    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = None
            elif "'" in where and hit(text, i):
                return True
        elif c == "\\":
            i += 1
        elif quote == '"':
            if c == '"':
                quote = None
            elif '"' in where and hit(text, i):
                return True
        elif c in "'\"":
            quote = c
        elif None in where and hit(text, i):
            return True
        i += 1
    return False


# 正規化で出力が実際に変わるのは注釈と行継続の 2 事象だけ。事象の起きうる文字へ正規表現で
# 跳び、その間はスライスで一括複製する。1 文字ずつ積むと 100KB の本文で 5ms/回掛かる
# 読む所を言い切れないので、在れば読めない物とする形。`$[`(古い算術)の中の # は字。`$$(`・`$${` は、二重引用の中で
# bash 3.2 が `(`・`{` を開く括弧と数えて引用の閉じる所が変わり、bash 5 は字と読む(版で割れる)
UNREADABLE_OPENERS = ("$[", "$$(", "$${")
_EVENT_RE = re.compile(r"""[#\\'"`$()}<]|__HEREDOC|=~|\[\[|\]\]|""" + _CASE_EVENT)
# 算術の中の << の後に、引用か \ で始まる区切りが続く形(ヒアドキュメントで、盾が読めなかった物)
_QUOTED_DELIM_RE = re.compile(r"""[ \t]*[\\'"]""")


def _cond_word(text, i, at, escaped_at):
    r"""i の `[[`・`]]`・`=~` が 1 つの語か(前が語の切れ目で、後が空白か区切り)。at は直前に出力した字の位置(行継続を落とした後は
    その手前の字。無ければ -1)、escaped_at は直前に \ で引用した字の位置。

    bash は `[[ … =~ 正規表現 ]]` の =~ の右を、括弧と | を含めて 1 つの語として読むので、`^(a|b)#[0-9]+` の # は注釈にならない。
    こちらは ( をサブシェルの括弧と数えるので、閉じた ) の後の # を注釈と読み、後ろの gh を落としていた。そこで、開いた [[ の中の
    =~ から、[[ を閉じる ]] までを正規表現の範囲とし、範囲の中で注釈に見える # は読めない物とする。bash が [[ を閉じるのは、
    1 つの語の ]] だけで、`[[:space:]]` の中の ]] では閉じない(前は後の最初の ]] を範囲の終わりと見て、`^[[:space:]]*(#|$)` の
    # を注釈と読み、後ろの gh を落とした)。=~ も、1 つの語のときだけ正規表現の印で、`d=~/w`(代入とチルダ)の =~ は字(前は
    前に [[ が在るだけで数え、後ろの注釈で止めた)。"""
    before = at < 0 or (at != escaped_at and text[at] in " \t\n;|&(")
    if text.startswith("=~", i):
        return before
    nxt = text[i + 2:i + 3]
    if text.startswith("[[", i):
        # 後が語の字でなければ開く(空白・区切り・括弧・<>・行継続の \)。前は空白だけで見て、`[[\<改行> $x =~ …`・`[[($x =~ …)`
        # の [[ を開きと見ず、=~ の右の # を注釈と読んで後ろの gh を落とした。多めに開く分には止めすぎに倒れるだけ
        return nxt in ("", " ", "\t", "\r", "\n", ";", "&", "|", "(", ")", "<", ">", "\\")
    return before and at >= 0 and text[at] in " \t\n" and (nxt in ("", " ", "\t", "\r", "\n", ";", "&", "|", ")"))


def normalize_shell(text, marks=None):
    r"""字句解析の前に、bash が入力段で落とす 2 つ(行継続・注釈)を 1 度の走査で落とす。

    bash は行継続の除去と注釈の認識を同じ 1 パスでやる。こちらも 1 パスにしないと、
    どちらを先に置いても bash が実行する gh を見失う形が残る(両方とも bash で実測):
      注釈が先   `echo x\<改行>#y; gh …` の gh が消える。bash は行を連結するので #y は
                 語中の # であって注釈ではない
      行継続が先 `echo a # メモ \<改行>gh …` の gh が消える。bash は注釈を行末で切るので
                 その \ は注釈の一部であって行継続ではない
    どちらも「gh は実行されるのにゲートには見えない」= 無検査・無記録の素通しになる。
    1 パスなら両方が自然に出る——注釈の判定に使う直前の 1 文字を、入力側ではなく
    出力側(prev)で見るため。行継続を落としても prev を据え置くので前後の語が連結し、
    注釈を落とす分岐は行末までしか進まないので次の行は残る。

    落とすもの:
      行継続 …… 引用の外と二重引用の中の `\`+改行。空白に置換せず削除する
                 (POSIX の行継続は前後の語を連結する。`--bo\<改行>dy` は `--body`)。
                 単一引用の中は行継続にならないので残す
      注釈 …… 引用の外の、語頭の # から行末まで。改行は区切りとして残す

    引用は段を積んで追う。bash は二重引用の中の $( ) の中で引用符を数え直すので、平らに数えると
    `-t "$(echo " #" )" --body '…'` の 2 つ目の " で二重引用が閉じたと見て、bash では引用の中の # から
    行末までを注釈として落とし、本文の旗を消す。$( ) の段の中は引用の外と同じに読み、${ } の段の中の #
    (`${x#pat}`)は注釈にしない。`…` の段の中は、閉じる ` を探すだけにする(bash も閉じる所を先に決め、
    中身はその後で読む。中身の注釈は read_substitutions が中身を読む前に落とす)。

    落とさないと何が起きるか:
      行継続 …… tokenize は改行を区切りの演算子として残すので、1 つの gh 呼び出しが複数の
        単純コマンドに割れる。旗だけが載った断片は gh 呼び出しと認識されず(gh_calls が空)、
        本文を運ぶ旗が引数列から消えて、候補も blocked も無い状態=投稿でないとして素通しになる。
        2026-09-03 の issue 3 本(skip.log 53-55 行)は逃げ道 COLDREAD_SKIP=1 で通ったので記録は
        残るが、同じ 3 本から逃げ道を外して掛け直すと、この経路で記録の無い素通しになることを
        実測した——同じコマンドに独立した穴が 2 つ在り、こちらは黙って外れる方である。
        同じ解析層を import している destgate の宛先検査も同時に外れていた。
      注釈 …… shlex の既定の注釈処理は readline() で改行ごと捨てるので、改行を区切りにしている
        tokenize では 2 つの単純コマンドが 1 本に融合し、先頭語が cd や echo になって gh が
        見えなくなる。かといって注釈をただ切ると、注釈の語が引数として残り、gist create のように
        位置引数を本文と見る経路で嘘の deny が出る。bash と同じ「語頭の # から行末まで」だけを
        落とすのが、どちらにも倒れない唯一の形。

    盾(shield_heredocs)と読みが割れた所は、読めない物とする。盾が印に替えなかった << が引用の外に残っていれば(`<<\EOF`
    などの読めない区切りや、盾が注釈と読んで飛ばした行の <<)、本文の行をシェルとして読むことになり、本文の中の ' が後ろの
    gh を引用の中に隠す。印(__HEREDOC0__)が引用・${ }・注釈の中に在れば、盾とこちらで引用の読みが割れている。印と見るのは、
    盾が置いた番号(marks 個。None なら番号を問わない)の印の形の字だけで、引用の中の「__HEREDOC」の字(`grep '__HEREDOC' f`)は
    印と見ない(前は見て、そうしたコマンドを読めない物として止めた)。
    """
    return _Normalize(text, marks).run()


class _Normalize:
    """normalize_shell の 1 回の読み。字を左から 1 度だけ読み、読みの状態(出力の切れ端と複製待ちの区間の頭・直前に出力した字・
    引用と置換の段・括弧と case の積み・開いた [[)を持つ。引用の外の字の種類ごとの読みは _on_* のメソッドで、どれも次に読む
    位置を返す。読めない物と決めたときは _Unreadable を投げる(normalize_shell は None を返す)。"""

    def __init__(self, text, marks):
        self.text, self.marks = text, marks
        self.out, self.n, self.copied = [], len(text), 0
        self.escaped_at = -2   # \ で引用した字の位置。その後の # は語の途中(`a\ #x`。行継続をまたいでも同じ)
        # 直前に出力した字の位置。複製待ちの区間が空のとき(行継続・注釈を落とした直後)に、# の前の字として見る
        self.gap_at = -1
        # 引用の外の ( の積み(_open_paren)と、閉じた ) の位置ごとの種類(_comment_at が # の前の ) を見る)
        self.parens, self.closed, self.case_marks = [], {}, []
        self.case_at = _case_at(text)
        # 開いた [[ の積み。1 つの [[ ごとに [段の数, 括弧の積みの数, その中の =~ の正規表現の範囲に居るか](_cond_word)。]] は同じ深さの
        # 一番上の [[ だけを閉じる。前は 1 つしか覚えず、=~ の左の $( ) の中の [[ … ]](`[[ $([[ -n a ]] && echo a) =~ ^(a)#x ]]`)が外の
        # [[ を忘れさせ、=~ の右の # を注釈と読んで後ろの gh を落とした。どれかの [[ の正規表現の範囲に居れば、# は読めない物とする
        self.cond = []
        # 段と、$( の段なら開いた括弧の数。None=引用の外、"'"・'"'=引用、"`"=`…`、"("=二重引用の中の $( )、"{"=${ }
        self.stack = [[None, 0]]

    def run(self):
        """→ 行継続と注釈を落とした字。読めない物なら None。"""
        if _live(self.text, lambda t, k: t.startswith(UNREADABLE_OPENERS, k)):
            return None
        try:
            self._read()
        except _Unreadable:
            return None
        if not self.out:
            return self.text  # 落とす物が 1 件も無ければ複製しない
        self.out.append(self.text[self.copied:])
        return "".join(self.out)

    def _real_mark(self, k):
        got = HEREDOC_MARK_RE.match(self.text, k)
        return bool(got) and (self.marks is None or int(got.group(0)[9:-2]) < self.marks)

    def _read(self):
        """引用と置換の段を追う。盾の印・\・引用符・`${` と、引用・`…`・${ } の段の中の字はここで読み、引用の外(と $( ) の中)の
        ほかの字は _in_code に渡す。"""
        text, stack = self.text, self.stack
        i = 0
        while True:
            m = _EVENT_RE.search(text, i)
            if m is None:
                break
            i = m.start()
            c, top = text[i], stack[-1]
            if c == "_":   # 盾の印
                if top[0] in ("'", '"', "{") and self._real_mark(i):
                    raise _Unreadable
                i += len("__HEREDOC")
            elif top[0] == "'":
                if c == "'":
                    stack.pop()
                i += 1
            elif c == "\\":
                i = self._on_backslash(i)
            elif c == "`":
                if top[0] == "`":
                    stack.pop()
                else:
                    stack.append(["`", 0])
                i += 1
            elif top[0] == "`":
                i += 1
            elif c == '"':
                if top[0] == '"':
                    stack.pop()
                else:
                    stack.append(['"', 0])
                i += 1
            elif top[0] == '"':
                if text.startswith("$(", i):
                    stack.append(["(", 1])
                    i += 2
                elif text.startswith("${", i):
                    stack.append(["{", 0])
                    i += 2
                else:
                    i += 1
            elif c == "'":
                stack.append(["'", 0])
                i += 1
            elif text.startswith("${", i):
                stack.append(["{", 0])
                i += 2
            elif top[0] == "{":
                if c == "}":
                    stack.pop()
                i += 1
            else:
                i = self._in_code(i, c, top, m)

    def _in_code(self, i, c, top, m):
        """引用の外(と $( ) の中)の、case・esac・[[ ]] と =~・括弧・<・#。"""
        text = self.text
        if m.group(0) in ("case", "esac"):
            _case_word(text, i, m.group(0), self.parens, self.case_marks)
            i += 4
        elif c in "=[]":   # 引用の外の =~・[[・]]
            i = self._on_cond(i, c)
        elif c == "(":
            if top[0] == "(":
                top[1] += 1
            _open_paren(text, i, self.parens)
            i += 1
        elif c == ")":
            if top[0] == "(":
                top[1] -= 1
            if top[0] == "(" and not top[1]:
                self.stack.pop()
                self.closed[i] = "word" if i < self.case_at else None
            else:
                # 開きの無い ) は case のパターンか、置換の中の case が置換の括弧を先に閉じた後の ) で、どちらか言い切れない
                _close_paren(i, self.parens, self.closed, self.case_at, self.case_marks)
            i += 1
        elif c == "<":
            i = self._on_redirect(i)
        elif c == "#":
            i = self._on_hash(i)
        else:  # 引用の中の #、語中の #、引用の外の $ はどれも、ここで落とす物の境目ではない
            i += 1
        return i

    def _on_backslash(self, i):
        """\\。改行の前なら行継続として落とし、ほかは次の字を引用する。"""
        text = self.text
        if text.startswith(("\\\r\n", "\\\n"), i):
            # 連結するので gap_at(直前に出力した 1 文字)は据え置く。ここを改行や空白に
            # すると `echo x\<改行>#y` の # が語頭に見え、注釈として次の gh まで消える
            self.gap_at = i - 1 if i > self.copied else self.gap_at
            self.out.append(text[self.copied:i])
            i += 3 if text[i + 1] == "\r" else 2
            self.copied = i
        else:
            self.escaped_at = i + 1
            i += 2  # 退避された 1 文字は事象として見ない(`\#` は注釈の開始ではない)
        return i

    def _on_cond(self, i, c):
        """引用の外の =~・[[・]]。1 つの語なら、開いた [[ の積みと、=~ の正規表現の範囲に居るかを覚える。"""
        cond = self.cond
        word = _cond_word(self.text, i, i - 1 if i > self.copied else self.gap_at, self.escaped_at)
        if c == "[" and word:
            cond.append([len(self.stack), len(self.parens), False])
        elif c == "=" and word and cond:
            cond[-1][2] = True
        elif c == "]" and word and cond and cond[-1][:2] == [len(self.stack), len(self.parens)]:
            cond.pop()
        i += 2
        return i

    def _on_redirect(self, i):
        """<。盾が印に替えなかった << が残っていれば読めない(算術の桁送りは除く)。"""
        text = self.text
        if text.startswith("<<<", i):
            i += 3   # ヒア文字列
        elif not text.startswith("<<", i):
            i += 1
        elif self.parens and self.parens[-1][1] and not _QUOTED_DELIM_RE.match(text, i + 2):
            i += 2   # 算術の桁送り
        else:
            raise _Unreadable   # 盾が読めなかったヒアドキュメント
        return i

    def _on_hash(self, i):
        """#。注釈なら行の終わりまでを落とす(改行は残す)。注釈か言い切れなければ読めない。"""
        text = self.text
        # # の前の字は、入力側の text[i-1] でなく直前に出力した字で見る。複製待ちの区間が残っていればその末尾、
        # 区間が空なら直前に落とした物の手前の字(gap_at)。`echo x\<改行>#y` は行継続を落とした後の直前の出力が x なので
        # # は語の途中。入力側で見ると改行が直前になり、注釈として後ろの gh まで消える
        at = i - 1 if i > self.copied else self.gap_at
        head = _comment_at(text, at, self.escaped_at, self.closed)
        if head is False:
            i += 1
            return i
        if head is None or (self.parens and self.parens[-1][1]) or any(e[2] for e in self.cond):
            # 注釈か言い切れない。算術の (( ))・$(( )) の中の # は字で bash は注釈にしないが、どこで閉じるかを
            # 括弧の数え方だけでは言い切れない。=~ の右の # も字(_cond_word)
            raise _Unreadable
        nl = text.find("\n", i)
        nl = self.n if nl < 0 else nl
        if any(self._real_mark(k.start()) for k in HEREDOC_MARK_RE.finditer(text, i, nl)):
            raise _Unreadable   # 盾は注釈と読まず、印を置いた
        self.gap_at = i - 1 if i > self.copied else self.gap_at
        self.out.append(text[self.copied:i])
        i = nl  # 改行は残す(単純コマンドの区切り)
        self.copied = i
        return i


def prepare(command):
    r"""生のコマンド → (解析用に正規化した文字列, ヒアドキュメント本文)。解析する側は必ずここを通る。

    盾置換が先で正規化が後。順序は入れ替えられない——ヒアドキュメント本文の中の # や
    `\`+改行 は構文ではなく投稿する散文の中身なので、先に正規化すると本文が壊れる。
    字句解析(tokenize)と生の文字列を見る検査(live_substitutions)が同じ 1 本の文字列を
    見ることを、この入口で構成として保証する——別々に正規化させると、片方だけ更新されて
    食い違う(destgate が現にそうなっていた)。
    """
    shielded, bodies = shield_heredocs(command)
    return (None if shielded is None else normalize_shell(shielded, len(bodies))), bodies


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
            if c == "'":
                quote = None
            elif c in "()":
                out.append(i)
        elif c == "\\":
            if text[i + 1:i + 2] in ("(", ")"):
                out.append(i + 1)
            i += 1
        elif quote == '"':
            if c == '"':
                quote = None
            elif c in "()":
                out.append(i)
        elif c in "'\"":
            quote = c
        i += 1
    return out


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
                # 2>&1 の 2 のような先行 fd 番号はリダイレクトの一部で、引数ではない
                if cur and cur[-1].isdigit():
                    cur.pop()
                redirects.append((tok, tokens[i + 1] if i + 1 < len(tokens) else ""))
                # 行き先のプロセス置換(`< <(…)`・`> >(…)`)は、ふつう tokenize が 1 語に留める(中は analyze が別に読む)。閉じる所を
                # 言い切れずに shlex が `<(` を区切りに割ったときは、演算子だけを読み飛ばし、`(` をサブシェルの開きに数える。
                # 前は `<(` ごと読み飛ばして中の語を外のコマンドの引数にし、`cat < <(gh pr comment 1 --body-file x.md)` の gh を見落とした
                i += 1 if procsub_split(tokens[i + 1:i + 2]) else 2
                continue
            # ; | & && || 改行 () は単純コマンドの区切り。shlex は続いた区切りを 1 語にする(`);`)ので演算子に割る
            if cur:
                cmds.append(Simple(cur, redirects, ops, cmd_depth))
                cur, redirects, ops = [], [], []
            for op in _OP_RE.findall(tok):
                if op == ")":
                    depth -= 1
                ops.append((op, depth))
                if op == "(":
                    depth += 1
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
            cmds.append(Simple(cur, redirects, ops, cmd_depth))   # `function f { gh …; }` の `function f` は 1 つのコマンド
            cur, redirects, ops = [], [], []
        if not cur and tok in RESERVED:
            i += 1
            continue
        if not cur:
            cmd_depth = depth
        cur.append(tok)
        i += 1
    if cur:
        cmds.append(Simple(cur, redirects, ops, cmd_depth))
    return cmds


def simple_commands(tokens):
    """演算子で区切った単純コマンドのトークン列を返す。リダイレクトは演算子と行き先ごと除く。"""
    return [c.args for c in split_commands(tokens)]


_SEQUENTIAL = (";", "&&", "\n")   # 前のコマンドの効果(代入・cd)が後ろへ届く区切り
# $ の後に引用か \\ が続き、その後ろが名前の字(字のままの $ と後ろの字が $名前 の語を作りうる: '$'S・"$"S・\\$'S')
_DOLLAR_JOIN_RE = re.compile(r"""\$['"\\]+[A-Za-z_{]""")
