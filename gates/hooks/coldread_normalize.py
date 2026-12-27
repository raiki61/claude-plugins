"""coldread-gate.py の部品: 字句解析の前に、bash が入力段で落とす行継続と注釈を落とす(normalize_shell)。盾と合わせた前処理の口(prepare)。"""
import re

from coldread_lex import _case_at, _CASE_EVENT, _case_word, _close_paren, _comment_at, HEREDOC_MARK_RE, _open_paren, _Unreadable
from coldread_subst import _live
from coldread_shield import shield_heredocs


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
        """引用と置換の段を追う。盾の印・\・` と、単一引用・`…` の段の中の字はここで読み、引用符の " と '・`${` と、二重引用・${ } の
        段の中の字は _in_open に、引用の外(と $( ) の中)のほかの字は _in_open から _in_code に渡す。"""
        text, stack = self.text, self.stack
        i = 0
        while True:
            m = _EVENT_RE.search(text, i)
            if m is None:
                break
            i = m.start()
            c, top = text[i], stack[-1]
            if c == "_":   # 盾の印
                i = self._on_mark(i, top)
            elif top[0] == "'":
                if c == "'":
                    stack.pop()
                i += 1
            elif c == "\\":
                i = self._on_backslash(i)
            elif c == "`":
                i = self._on_backtick(i, top)
            elif top[0] == "`":
                i += 1
            else:
                i = self._in_open(i, c, top, m)

    def _on_mark(self, i, top):
        """盾の印。引用・${ } の段の中に在れば、盾とこちらで引用の読みが割れているので読めない。次に読む位置を返す。"""
        if top[0] in ("'", '"', "{") and self._real_mark(i):
            raise _Unreadable
        i += len("__HEREDOC")
        return i

    def _on_backtick(self, i, top):
        """`。`…` の段の中なら閉じ、外なら開く。次に読む位置を返す。"""
        if top[0] == "`":
            self.stack.pop()
        else:
            self.stack.append(["`", 0])
        return i + 1

    def _in_open(self, i, c, top, m):
        """_read の続き(単一引用・`…` の段の外の、盾の印・\・` でない字)。引用符の " と '・`${` と、二重引用・${ } の段の中の字を
        読み、引用の外(と $( ) の中)のほかの字は _in_code に渡す。次に読む位置を返す。"""
        stack = self.stack
        if c == '"':
            if top[0] == '"':
                stack.pop()
            else:
                stack.append(['"', 0])
            i += 1
        elif top[0] == '"':
            i = self._in_double_quote(i)
        elif c == "'":
            stack.append(["'", 0])
            i += 1
        elif self.text.startswith("${", i):
            stack.append(["{", 0])
            i += 2
        elif top[0] == "{":
            if c == "}":
                stack.pop()
            i += 1
        else:
            i = self._in_code(i, c, top, m)
        return i

    def _in_double_quote(self, i):
        """二重引用の段の中の、盾の印・\・` でも閉じの " でもない字。`$(`・`${` は置換の段を積む。次に読む位置を返す。"""
        if self.text.startswith("$(", i):
            self.stack.append(["(", 1])
            return i + 2
        if self.text.startswith("${", i):
            self.stack.append(["{", 0])
            return i + 2
        return i + 1

    def _in_code(self, i, c, top, m):
        """引用の外(と $( ) の中)の、case・esac・[[ ]] と =~・括弧・<・#。"""
        text = self.text
        if m.group(0) in ("case", "esac"):
            _case_word(text, i, m.group(0), self.parens, self.case_marks)
            i += 4
        elif c in "=[]":   # 引用の外の =~・[[・]]
            i = self._on_cond(i, c)
        elif c in "()":
            i = self._on_paren(i, c, top)
        elif c == "<":
            i = self._on_redirect(i)
        elif c == "#":
            i = self._on_hash(i)
        else:  # 引用の中の #、語中の #、引用の外の $ はどれも、ここで落とす物の境目ではない
            i += 1
        return i

    def _on_paren(self, i, c, top):
        """引用の外の ( と )。$( の段なら開いた括弧の数を足し引きし、最後の ) で段を閉じる。ほかの ) は引用の外の ( の積みから下ろす。"""
        if top[0] == "(":
            top[1] += 1 if c == "(" else -1
        if c == "(":
            _open_paren(self.text, i, self.parens)
        elif top[0] == "(" and not top[1]:
            self.stack.pop()
            self.closed[i] = "word" if i < self.case_at else None
        else:
            # 開きの無い ) は case のパターンか、置換の中の case が置換の括弧を先に閉じた後の ) で、どちらか言い切れない
            _close_paren(i, self.parens, self.closed, self.case_at, self.case_marks)
        return i + 1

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
