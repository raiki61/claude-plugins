"""searchgate の cd と変数の追いの部品: 単純コマンドごとの囲むブロックと区切り(layout)。
ブロックは if・繰り返し・case と `{ }`・括弧で、ScopeFlow が cd の届き方と走る順を読む元になる。"""

# 繰り返しの頭の語(kinds の値。ScopeFlow と CdReach が繰り返しを見分ける)
LOOPS = {"for", "select", "while", "until"}

# if・while・until のブロックで次の区画を始める語 → その区画が条件か
_NEXT_PART = {"then": False, "do": False, "else": False, "elif": True}


def layout(cr, tokens, kinds=None, negs=None, braces=None):
    """単純コマンドごと(split_commands と同じ順)の (囲むブロックの道, 括弧の深さ, 直前の区切り((演算子, 深さ) の列), 語の頭)。
    split_commands と数が合わなければ None。kinds を渡せば、ブロックの番号 → 頭の語(if・while・for など)を書き込む。
    negs を渡せば、`!` で終わりの値を裏返したコマンドの番号 → True を書き込む(`if ! cd x`)。`!` の後に `{`・`(`・if・while・
    until・`!` が続くときは、裏返すのが中の 1 つのコマンドか分からないので、続く頭のコマンドに "?" を書き込む。braces を渡せば、
    `{ }` のまとまりの最初のコマンドの番号 → 閉じの `}` の番号を書き込む。

    道は外から順の (ブロックの番号, 区画の番号, 条件の区画か)。区画は if の条件・then・elif の条件・else、繰り返しの条件と do の後、
    case の ;; ごとに分ける。case の型の閉じ `a)` は括弧に数えない(coldread の深さはそこで負になり、cd が届くかを読み違える)。"""
    return _Layout(cr, tokens, kinds, negs, braces).run()


class _Layout:
    """layout の 1 回の読み。語を左から 1 度だけ読み、読みの状態(開いたブロックの積み・括弧の深さ・前の区切り・今のコマンドの語と
    頭・`!` の裏返し・開いた `{`)を持つ。区切りの語は _on_operator、ほかの語は _on_word で読み、どちらも次に読む位置を返す。"""

    def __init__(self, cr, tokens, kinds, negs, braces):
        self.cr, self.tokens, self.kinds, self.negs, self.braces = cr, tokens, kinds, negs, braces
        self.out, self.stack, self.ops, self.depth, self.cur, self.head, self.nid, self.neg, self.opened = (
            [], [], [], 0, [], None, 0, None, [])
        self.taken = ([], None)   # 今のコマンドの頭で取った前の区切りと `!`(`time` を捨てるときに戻す)

    def _close(self):
        """今のコマンドに語が在れば、その頭を out に足して、今のコマンドを空にする。"""
        if self.cur:
            self.out.append(self.head)
            self.cur.clear()

    def run(self):
        tokens = self.tokens
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok and all(ch in self.cr.OP_CHARS for ch in tok):
                i = self._on_operator(i, tok)
                continue
            i = self._on_word(i, tok)
        self._close()
        return self.out

    def _on_operator(self, i, tok):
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

    def _take_op(self, op):
        """区切りの語を割った演算子 1 つ。case の ;; で区画を替え、括弧の深さを数えて、前の区切り(ops)に積む。"""
        top = self.stack[-1] if self.stack else None
        if top and top[1] == "case" and top[4] and op in "()":
            top[4] = op == "("   # 型の頭の ( と閉じの ): 括弧ではない
            return
        if op == ";;" and top and top[1] == "case":
            top[2], top[4] = top[2] + 1, True
        if op == ")" and not self.depth:
            return   # 開いていない閉じ括弧は引用符で囲んだ字(`echo ')'`。トークン化で引用符が落ちる)。区切りでない
        if op == ")":
            self.depth -= 1
        self.ops.append((op, self.depth))
        if op == "(":
            self.depth += 1

    def _on_word(self, i, tok):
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

    def _on_reserved(self, i, tok):
        """コマンドの頭の予約語。`{`・`!` と、if・while・until のブロックの開きと区画の替わり(then・do・else・elif)を覚える。"""
        top = self.stack[-1] if self.stack else None
        if tok == "{":
            self.opened.append(len(self.out))
        if tok == "!":
            self.neg = True if self.neg is None else "?"
        elif self.neg and tok in ("{", "if", "while", "until"):
            self.neg = "?"
        if tok in ("if", "while", "until"):
            self._open_block(tok)
        elif top and tok in _NEXT_PART:
            top[2], top[3] = top[2] + 1, _NEXT_PART[tok]
        return i + 1

    def _open_block(self, tok):
        """if・while・until のブロックを開く。初めの区画は条件。"""
        self.nid += 1
        self.stack.append([self.nid, tok, 0, True, False])
        if self.kinds is not None:
            self.kinds[self.nid] = tok

    def _on_head(self, tok):
        """コマンドの頭の語。頭(囲むブロックの道・深さ・前の区切り・語)を決め、for・select・case のブロックの開きと閉じを覚える。"""
        stack, out = self.stack, self.out
        self.head = (tuple((e[0], e[2], e[3]) for e in stack), self.depth, self.ops, tok)
        self.taken = (self.ops, self.neg)
        self.ops = []
        if self.neg and self.negs is not None:
            self.negs[len(out)] = self.neg
        self.neg = None
        if tok == "}" and self.opened:
            at = self.opened.pop()
            if self.braces is not None:
                self.braces[at] = len(out)
        if tok in ("for", "select", "case"):
            self.nid += 1
            stack.append([self.nid, tok, 1 if tok == "case" else 0, False, tok == "case"])
            if self.kinds is not None:
                self.kinds[self.nid] = tok
        elif tok in ("fi", "done", "esac") and stack:
            stack.pop()
