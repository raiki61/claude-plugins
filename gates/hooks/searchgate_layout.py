"""searchgate の cd と変数の追いの部品: 単純コマンドごとの囲むブロックと区切り(layout)。
ブロックは if・繰り返し・case と `{ }`・括弧で、ScopeFlow が cd の届き方と走る順を読む元になる。"""
from __future__ import annotations

import dataclasses
import types
from typing import Literal, NamedTuple, Protocol, Tuple, Union

# ブロックの頭の語(kinds の値)。条件から始まるブロックと、そうでない物
CondWord = Literal["if", "while", "until"]
BlockWord = Union[CondWord, Literal["for", "select", "case"]]
_COND_WORDS: tuple[CondWord, ...] = ("if", "while", "until")
_LIST_WORDS: tuple[Literal["for", "select", "case"], ...] = ("for", "select", "case")
# 繰り返しの頭の語(kinds の値。ScopeFlow と CdReach が繰り返しを見分ける)
LOOPS = {"for", "select", "while", "until"}

# if・while・until のブロックで次の区画を始める語 → その区画が条件か
_NEXT_PART = {"then": False, "do": False, "else": False, "elif": True}


# 道の 1 段: (ブロックの番号, 区画の番号, 条件の区画か)
Part = Tuple[int, int, bool]


class Command(Protocol):
    """coldread の単純コマンドのうち、cd の追いと探しのゲートが読む所。"""

    args: list[str]
    redirects: list[tuple[str, str]]
    ops: list[tuple[str, int]]
    depth: int


class Head(NamedTuple):
    """単純コマンド 1 つの layout。"""
    path: tuple[Part, ...]        # 囲むブロックの道
    depth: int                    # 括弧の深さ
    ops: list[tuple[str, int]]    # 直前の区切り
    word: str                     # 語の頭


@dataclasses.dataclass
class _Block:
    """開いているブロック 1 つ。"""
    nid: int
    word: BlockWord      # 頭の語
    sec: int             # 区画の番号
    cond: bool           # 条件の区画か
    in_pattern: bool     # case の型を読んでいるか


# `!` の裏返し: True か "?"
Neg = Literal[True, "?"]


def layout(cr: types.ModuleType, tokens: list[str], kinds: dict[int, BlockWord] | None = None, negs: dict[int, Neg] | None = None,
           braces: dict[int, int] | None = None) -> list[Head]:
    """単純コマンドごと(split_commands と同じ順)の (囲むブロックの道, 括弧の深さ, 直前の区切り((演算子, 深さ) の列), 語の頭)。
    閉じの足りない・余るコマンドでは split_commands と数が合わないことがある(呼ぶ側が比べる)。kinds を渡せば、ブロックの番号 → 頭の語(if・while・for など)を書き込む。
    negs を渡せば、`!` で終わりの値を裏返したコマンドの番号 → True を書き込む(`if ! cd x`)。`!` の後に `{`・`(`・if・while・
    until・`!` が続くときは、裏返すのが中の 1 つのコマンドか分からないので、続く頭のコマンドに "?" を書き込む。braces を渡せば、
    `{ }` のまとまりの最初のコマンドの番号 → 閉じの `}` の番号を書き込む。

    道は外から順の (ブロックの番号, 区画の番号, 条件の区画か)。区画は if の条件・then・elif の条件・else、繰り返しの条件と do の後、
    case の ;; ごとに分ける。case の型の閉じ `a)` は括弧に数えない(coldread の深さはそこで負になり、cd が届くかを読み違える)。"""
    return _Layout(cr, tokens, kinds, negs, braces).run()


class _Layout:
    """layout の 1 回の読み。語を左から 1 度だけ読み、読みの状態(開いたブロックの積み・括弧の深さ・前の区切り・今のコマンドの語と
    頭・`!` の裏返し・開いた `{`)を持つ。区切りの語は _on_operator、ほかの語は _on_word で読み、どちらも次に読む位置を返す。"""

    def __init__(self, cr: types.ModuleType, tokens: list[str], kinds: dict[int, BlockWord] | None, negs: dict[int, Neg] | None,
                 braces: dict[int, int] | None) -> None:
        self.cr, self.tokens, self.kinds, self.negs, self.braces = cr, tokens, kinds, negs, braces
        self.out: list[Head] = []
        self.stack: list[_Block] = []
        self.ops: list[tuple[str, int]] = []
        self.cur: list[str] = []
        self.opened: list[int] = []
        self.depth, self.nid = 0, 0
        self.head: Head       # cur に語が在るときだけ読む(_on_head が入れる)
        self.neg: Neg | None = None
        self.taken: tuple[list[tuple[str, int]], Neg | None] = ([], None)   # 今のコマンドの頭で取った前の区切りと `!`(`time` を捨てるときに戻す)

    def _close(self) -> None:
        """今のコマンドに語が在れば、その頭を out に足して、今のコマンドを空にする。"""
        if self.cur:
            self.out.append(self.head)
            self.cur.clear()

    def run(self) -> list[Head]:
        tokens = self.tokens
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if isinstance(tok, self.cr.Operator):
                i = self._on_operator(i, tok)
                continue
            i = self._on_word(i, tok)
        self._close()
        return self.out

    def _on_operator(self, i: int, tok: str) -> int:
        """区切りの語(;・&&・|・( など)。リダイレクトは行き先ごと飛ばし、ほかは今のコマンドを閉じて区切りを覚える。"""
        cr, cur, tokens = self.cr, self.cur, self.tokens
        if tok in cr.REDIRECT_OPS:
            if cur and cur[-1].isdigit():
                cur.pop()
            # 行き先が、shlex が区切りに割ったプロセス置換(`< <(…)`)なら、split_commands と同じく `(` をサブシェルの開きに数える
            i += 1 if cr.procsub_split(tokens[i + 1:i + 2]) else 2
            return i
        self._close()
        if self.neg and "(" in tok:
            self.neg = "?"
        for op in cr._OP_RE.findall(tok):
            self._take_op(op)
        i += 1
        return i

    def _take_op(self, op: str) -> None:
        """区切りの語を割った演算子 1 つ。case の ;; で区画を替え、括弧の深さを数えて、前の区切り(ops)に積む。"""
        top = self.stack[-1] if self.stack else None
        if top and top.word == "case" and top.in_pattern and op in "()":
            top.in_pattern = op == "("   # 型の頭の ( と閉じの ): 括弧ではない
            return
        if op == ";;" and top and top.word == "case":
            top.sec, top.in_pattern = top.sec + 1, True
        if op == ")" and not self.depth:
            return   # 開いていない閉じ括弧。引用の外では構文の誤りなので、中に " を持つ置換(`"$(echo ")")"`)を割り違えた字。区切りでない
        if op == ")":
            self.depth -= 1
        self.ops.append((op, self.depth))
        if op == "(":
            self.depth += 1

    def _on_word(self, i: int, tok: str) -> int:
        """区切りでない語。`time`・`function` の頭を読み替え、予約語は _on_reserved、コマンドの頭の語は _on_head で読む。"""
        brk = self.cr.head_break(self.cur, tok)
        if brk == "time":
            # split_commands と同じく `time`・`time -p` を捨てて、後ろの予約語からをコマンドにする。`time` の頭で取った前の区切りと
            # `!` は後ろのコマンドに戻す(`[ -d x ] && time { cd x; }` の cd の前は &&)
            self.cur.clear()
            self.ops, self.neg = self.taken
            if self.negs is not None:
                self.negs.pop(len(self.out), None)
        elif brk == "function":
            self._close()   # `function f { …; }` の `function f` は 1 つのコマンド(`f() { …; }` と同じ)
        if not self.cur and tok in self.cr.RESERVED:
            return self._on_reserved(i, tok)
        if not self.cur:
            self._on_head(tok)
        self.cur.append(tok)
        i += 1
        return i

    def _on_reserved(self, i: int, tok: str) -> int:
        """コマンドの頭の予約語。`{`・`!` と、if・while・until のブロックの開きと区画の替わり(then・do・else・elif)を覚える。"""
        top = self.stack[-1] if self.stack else None
        if tok == "{":
            self.opened.append(len(self.out))
        if tok == "!":
            self.neg = True if self.neg is None else "?"
        elif self.neg and tok in ("{", "if", "while", "until"):
            self.neg = "?"
        if tok in _COND_WORDS:
            self._open_block(tok)
        elif top and tok in _NEXT_PART:
            top.sec, top.cond = top.sec + 1, _NEXT_PART[tok]
        return i + 1

    def _open_block(self, tok: CondWord) -> None:
        """if・while・until のブロックを開く。初めの区画は条件。"""
        self.nid += 1
        self.stack.append(_Block(self.nid, tok, 0, True, False))
        if self.kinds is not None:
            self.kinds[self.nid] = tok

    def _on_head(self, tok: str) -> None:
        """コマンドの頭の語。頭(囲むブロックの道・深さ・前の区切り・語)を決め、for・select・case のブロックの開きと閉じを覚える。"""
        stack, out = self.stack, self.out
        self.head = Head(tuple((e.nid, e.sec, e.cond) for e in stack), self.depth, self.ops, tok)
        self.taken = (self.ops, self.neg)
        self.ops = []
        if self.neg and self.negs is not None:
            self.negs[len(out)] = self.neg
        self.neg = None
        if tok == "}" and self.opened:
            at = self.opened.pop()
            if self.braces is not None:
                self.braces[at] = len(out)
        if tok in _LIST_WORDS:
            self.nid += 1
            stack.append(_Block(self.nid, tok, 1 if tok == "case" else 0, False, tok == "case"))
            if self.kinds is not None:
                self.kinds[self.nid] = tok
        elif tok in ("fi", "done", "esac") and stack:
            stack.pop()
