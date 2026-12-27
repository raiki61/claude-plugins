"""coldread-gate.py の部品: シェルの字を読む下回り。本文を運ぶ旗と予約語と区切りの表・盾の印の形・ヒアドキュメントの区切りの語・括弧と case と # の読み(どの段の読みも使う小さな関数)・
段を積んで読む class の土台(StagedReader)。"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping
from typing import List, Literal, Tuple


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
BodyKind = Literal["text", "file", "json"]   # 本文の旗の値の種類。json は gh api の --input(classify が積む)
LONG_TEXT_FLAGS: dict[str, BodyKind] = {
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


# $'…' を読めないときに、書き直した単一引用の中に置く印。本文の値に在れば止める(coldread_values の BodySink.add)
ANSI_C_MARK = "__ANSI_C_UNREADABLE__"


# 区切りの語の部品: 引用しない字の並び・\ で引用した 1 字・単一引用・二重引用(中は区切りに使える字だけ)
_DELIM_PART_RE = re.compile(r"""[A-Za-z0-9_.-]+|\\[A-Za-z0-9_.-]|'[A-Za-z0-9_.-]*'|"[A-Za-z0-9_.-]*\"""")

_DELIM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")

_WORD_END_RE = re.compile(r"(?=[ \t\r\n;&|<>()`]|$)")


def heredoc_delimiter(text: str, j: int) -> tuple[list[str], bool, str, int] | None:
    """j から始まる、ヒアドキュメントの区切りの語 → (書いた字のままの部品の並び, 語のどこかを引用したか, 引用を除いた区切り,
    語の次の位置)。引用を除いた後に区切りに使えない字の残る語(`<<E\\$`)と、語の切れ目で終わらない語は None。探しのゲートの
    without_quoted_bodies も同じ語を区切りと読むように、両方がここを通る。"""
    parts = []
    while (p := _DELIM_PART_RE.match(text, j)) is not None:
        parts.append(p.group(0))
        j = p.end()
    delim = "".join(w[1:] if w[0] == "\\" else w[1:-1] if w[0] in "'\"" else w for w in parts)
    if not _DELIM_RE.fullmatch(delim) or not _WORD_END_RE.match(text, j):
        return None
    return parts, any(w[0] in "\\'\"" for w in parts), delim, j


# case と esac の語(コマンドの語の位置かは _command_word_at が見る)。case から esac までは、パターンの ) を括弧の閉じと数えない
_CASE_EVENT = r"(?<![\w-])(?:case(?=[ \t\n])|esac(?=[ \t\r\n;&|)]|$))"


# 引用の外の括弧の種類。word=置換・プロセス置換・配列の括弧(閉じる ) の後も語が続く)、group=サブシェル・関数・(( )) の括弧(閉じる ) の後は語頭)
ParenKind = Literal["word", "group"]
Parens = List[Tuple[ParenKind, bool]]   # 開いた括弧の (種類, 算術の中か)


def _comment_at(text: str, at: int, escaped_at: int, closed: Mapping[int, ParenKind | None]) -> bool | None:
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


def _open_paren(text: str, i: int, parens: Parens) -> None:
    """引用の外の ( を積む。`((・`$((` とその中の括弧は算術の中で、# は注釈にならない
    (bash は (( から )) までを 1 つの式として読み、行をまたいでも続く)。"""
    arith = text.startswith("((", i) or (i > 0 and text[i - 1] == "(") or bool(parens and parens[-1][1])
    parens.append(("word" if i and text[i - 1] in "$<>=" else "group", arith))


def _close_paren(i: int, parens: Parens, closed: dict[int, ParenKind | None], case_at: int, case_marks: list[int]) -> None:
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


def _command_word_at(text: str, i: int) -> bool:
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


def _case_word(text: str, i: int, word: str, parens: Parens, case_marks: list[int]) -> None:
    """引用の外の case・esac の語。コマンドの語の位置の case で括弧の積みの深さを積み、esac で降ろして、case の後に積んだ
    括弧を捨てる(パターンの ) で降ろさなかった開き〔`(a)` の ( 〕が残らないように)。引用の中・語の途中の case は数えない。"""
    if not _command_word_at(text, i):
        return
    if word == "case":
        case_marks.append(len(parens))
    elif case_marks:
        del parens[case_marks.pop():]


def _case_at(text: str, start: int = 0) -> int:
    """コマンドの語の位置に書いた最初の case の位置(無ければ文字列の長さ)。"""
    m = _CASE_WORD_RE.search(text, start)
    return m.start() if m else len(text)


def _skip_escape(text: str, i: int, in_tick: bool) -> int:
    r"""\ と、それが引用する字を越えた位置。`…` の中では、bash が先に \\ を \ にしてから中を読むので、\\ の後の字も引用された字
    になる(`` `echo \\'` `` の ' は引用符でない。前は ' を単一引用の始まりと読み、閉じる ` を越えて後ろのヒアドキュメントを
    読み飛ばした)。"""
    if in_tick and text.startswith("\\\\", i):
        j = i + 2
        return j + (2 if text.startswith("\\", j) and text[j + 1:j + 2] in ("\\", "`", "$") else 1)
    return i + 2


class _Unreadable(Exception):
    """読む所を言い切れない。shield_heredocs は解析用の文字列を None にし、normalize_shell は None を返す。"""


# コマンドの語の位置に書いた case(演算子・括弧・改行と、後ろにコマンドを取る予約語の後)。case のパターンの ) は、置換を
# 閉じる ) と見分けられない。語の位置だけを見るのは、`$(cat docs/use-case.md)`・`grep 'test case'` のように、コマンドの
# 語でない case まで読めない物として止めないため(前は語の境目の case と esac をすべて見て、置換の中に在れば止めていた)
_CASE_WORD_RE = re.compile(r"(?:^|[;&|(){}!`\n]|(?<![\w-])(?:do|then|else|elif|if|while|until|time))[ \t]*case(?=[ \t\n])")


def push_open(text: str, i: int, stack: list[str]) -> int:
    """i の `$(` か `${` の段(閉じの字の ) か })を stack に積み、開きの 2 字目の位置を返す(置換の段を積んで読む関数の共通の手)。"""
    stack.append(")" if text[i + 1] == "(" else "}")
    return i + 1


@dataclasses.dataclass
class Stage:
    """StagedReader の段 1 つ。"""

    kind: str | None   # None=引用の外、"'"・'"'=引用、"`"=`…`、"("=$(…)、"{"=${ }
    opened: int = 0    # $( の段で開いた括弧の数
    end: int = 0       # 盾の `…` の段の、閉じる ` の位置
    parens: Parens = dataclasses.field(default_factory=list)   # 盾の `…` の段に入る前の括弧の積み


class StagedReader:
    """引用と置換の段を積みながら、シェルの字を左から 1 度だけ読む class の土台(盾の _Shield と normalize_shell の _Normalize)。

    読みの状態は、段の積み(stack)・引用の外の括弧と case の積み・\\ で引用した字の位置。どの段でどの字をどう読むかは、下の class が
    2 つの表に書く: _STEPS は段の種類 → {止まった字 → 読みのメソッド}、_CODE は _STEPS に無い段(引用の外)の同じ表。表に無い字は 1 字
    進むだけ。読みのメソッドは (字の位置, 一番上の段) を受け、次に読む位置を返す。読む所を言い切れないときは _Unreadable を投げる。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.stack = [Stage(None)]
        # 引用の外の ( の積み(_open_paren)と、閉じた ) の位置ごとの種類(_comment_at が # の前の ) を見る)
        self.parens: Parens = []
        self.closed: dict[int, ParenKind | None] = {}
        self.case_marks: list[int] = []   # 開いている case ごとの、case の所の括弧の積みの深さ(_case_word)
        self.case_at = _case_at(text)
        self.escaped_at = -2   # \ で引用した字の位置。その後の # は語の途中(`a\ #x`。行継続をまたいでも同じ)

    def _read_event(self, m: re.Match[str]) -> int:
        """止まった所(正規表現の当たり m)を、今の段の表で引いた読みに渡す。"""
        top = self.stack[-1]
        read = self._STEPS.get(top.kind, self._CODE).get(m.group(0))
        return m.start() + 1 if read is None else read(self, m.start(), top)

    def _on_close(self, i: int, top: Stage) -> int:
        """段の閉じの字。"""
        self.stack.pop()
        return i + 1

    def _on_brace(self, i: int, top: Stage) -> int:
        """$( が段を開かない所の $。${ だけが段を開く。"""
        if not self.text.startswith("${", i):
            return i + 1
        self.stack.append(Stage("{"))
        return i + 2

    def _on_expansion(self, i: int, top: Stage) -> int:
        """$( と ${ が段を開く所の $。"""
        if not self.text.startswith("$(", i):
            return self._on_brace(i, top)
        self.stack.append(Stage("(", opened=1))
        return i + 2

    def _on_case_word(self, i: int, top: Stage) -> int:
        """case・esac の語(どちらも 4 字)。"""
        _case_word(self.text, i, self.text[i:i + 4], self.parens, self.case_marks)
        return i + 4

    def _on_open_paren(self, i: int, top: Stage) -> int:
        """引用の外の (。$( の段なら開いた括弧の数を足し、引用の外の ( の積みに載せる。"""
        if top.kind == "(":
            top.opened += 1
        _open_paren(self.text, i, self.parens)
        return i + 1

    # どちらの class でも同じ読みの字。下の class の表は、これに自分の読みを足す。
    # 表の値は class の関数そのもので、第 1 引数は下の class のことがあるので、引数の型は書かない
    _QUOTED: dict[str, Callable[..., int]] = {'"': _on_close, "$": _on_expansion}   # 二重引用の段
    _BRACE: dict[str, Callable[..., int]] = {"}": _on_close, "$": _on_brace}         # ${ } の段
    # 引用の外。$( は、盾では $ の読みが段を開き、normalize_shell では ( の読みが括弧として数える
    _CODE: dict[str, Callable[..., int]] = {"$": _on_brace, "(": _on_open_paren, "case": _on_case_word, "esac": _on_case_word}
    _STEPS: dict[str | None, dict[str, Callable[..., int]]] = {'"': _QUOTED, "{": _BRACE}
