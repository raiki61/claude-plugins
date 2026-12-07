"""searchgate の cd と変数の追い: 単純コマンドごとの囲むブロックと区切り(layout)と、k 番目のコマンドが走りうる cwd(ScopeFlow)。

ScopeFlow は coldread の BodyFiles に足して使う(scope_class。self._cr は読み込んだ coldread-gate.py)。coldread-gate.py は重いので、
入口の main は探すツールの語が在るときだけ読み込み、そのときに型を作る。
"""
import bisect
import os

from searchgate_limits import DESTS_MAX, PLACES_MAX, SPENT, STEPS_MAX, STEP_COST, WALKS_MAX, _shallow
from searchgate_paths import expand_home, home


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
            top = self.stack[-1] if self.stack else None
            if top and top[1] == "case" and top[4] and op in "()":
                top[4] = op == "("   # 型の頭の ( と閉じの ): 括弧ではない
                continue
            if op == ";;" and top and top[1] == "case":
                top[2], top[4] = top[2] + 1, True
            if op == ")" and not self.depth:
                continue   # 開いていない閉じ括弧は引用符で囲んだ字(`echo ')'`。トークン化で引用符が落ちる)。区切りでない
            if op == ")":
                self.depth -= 1
            self.ops.append((op, self.depth))
            if op == "(":
                self.depth += 1
        i += 1
        return i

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
        stack = self.stack
        top = stack[-1] if stack else None
        if tok == "{":
            self.opened.append(len(self.out))
        if tok == "!":
            self.neg = True if self.neg is None else "?"
        elif self.neg and tok in ("{", "if", "while", "until"):
            self.neg = "?"
        if tok in ("if", "while", "until"):
            self.nid += 1
            stack.append([self.nid, tok, 0, True, False])
            if self.kinds is not None:
                self.kinds[self.nid] = tok
        elif top and tok in ("then", "do", "else"):
            top[2], top[3] = top[2] + 1, False
        elif top and tok == "elif":
            top[2], top[3] = top[2] + 1, True
        i += 1
        return i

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


LOOPS = {"for", "select", "while", "until"}


class ScopeFlow:
    """変数と cd の追い方は coldread と同じ 1 本。~ と $HOME だけ先にホームへ開く(coldread は本文のパスでしか開かない)。"""

    outer = None   # 外のコマンドの Scope(このコマンドが $( … )・bash -c・eval・ヒアドキュメントの中身のとき)

    def assigned(self):
        if self._assigned is None:
            table = super().assigned()
            if "HOME" not in table:   # 代入の値の中の ~・$HOME も開く(D=$HOME; find $D)
                self._assigned = {n: v and (expand_home(v[0]), v[1]) for n, v in table.items()}
        return self._assigned

    def var(self, value):
        got = super().var(expand_home(value) if "HOME" not in self.assigned() else value)
        if got is None and self.outer is not None:
            got = self.outer.var(value)   # 中で解けない変数は外の代入で解く(D=/; bash -c "find $D")
        return got

    def __init__(self, cmds, cwd, heredocs, norm, tokens=()):
        super().__init__(cmds, cwd, heredocs, norm, tokens)
        # 代入は、if・繰り返しの中でも解く(走ったときの値を起点として見る。止める側に倒す)。前は 1 つでも在れば
        # コマンド全体で変数と cd を解かず、`for f in *; do n=$f; done; cd / && find .` を通していた。
        # cd が走るかは、cd ごとに cwds_here で見る
        self.conditional = False
        self.kinds = {}   # ブロックの番号 → 頭の語
        self.negs = {}   # `!` で裏返したコマンドの番号 → True か "?"(layout)
        self.braces = {}   # `{ }` のまとまりの最初のコマンドの番号 → 閉じの `}` の番号(layout)
        # cwds_here の控え: (cd, k) → (届くか, 必ず走ったか)・(cd, 前の場所) → 行き先・繰り返しの番号 → 中のコマンド・回の頭の場所
        self._flow, self._dests, self._insides, self._tops = {}, {}, {}, {}
        self._passes, self._afters = {}, {}   # (繰り返し, 1 回目の頭の場所) → 回の頭の場所・(繰り返し, 場所, k) → 抜けた後の場所
        self._ends = {}   # 条件の中の cd の番号 → then・do の後ろのコマンドの番号(_then_end)
        self._units = {}   # cd の番号 → まとめて走る組の後ろのコマンドの番号(_unit_end)
        self._facts = {}   # cd の番号 → k に依らない届き方の控え(_fact)
        self._moves = {}   # (cd の番号, 前の場所だけが来るか, 前の場所の列) → 後の場所の列(_walk)
        self._cds = {m for m, c in enumerate(cmds) if any(t in self._cr.CD_WORDS for t in c.args)}
        self._via = False   # _surely の中で、cd が落ちた側が後ろの cd を飛ばして k に来ると見たか(_skips_pass)
        lay = layout(self._cr, tokens, self.kinds, self.negs, self.braces)
        self.lay = lay if lay is not None and len(lay) == len(cmds) else None

    def _reaches(self, j, k):
        """j 番目の cd の効果が k 番目に届くか(同じシェルの中か)。届かないのは、パイプの中・& で後ろに回した・
        サブシェル(`( … )`・`$( … )`)が k より前に閉じたとき。cd を囲む `{ }` のまとまりがパイプの中か & で後ろに回したとき
        も、まとまりは別のシェルで走るので、閉じの `}` より後ろには届かない(前は届くと見て、`{ cd proj; } | cat; rg x .` を
        ホームで打つと ~/proj で探すと読んで通していた)。"""
        cut, _, _, _, _ = self._fact(j)
        return cut > k and self.lay[k][1] >= self.lay[j][1]

    def _fact(self, j):
        """j 番目の cd の、後ろのコマンド(k)に依らない届き方の控え: (届かなくなる最初のコマンドの番号〔0 は、パイプの中か & で
        後ろに回して、どこにも届かない〕, 前の区切りが ; 改行 && だけか, 前の区切りに && が在るか, j より後ろで同じ深さ以浅に ; 改行 &
        が来る最初の番号, 同じ深さ以浅に || が来る番号の列)。届かなくなるのは、cd を囲む `{ }` のまとまりがパイプの中か & で後ろに
        回したときの閉じの `}` の次と、囲むサブシェル(`( … )`・`$( … )`)の閉じる所。cd ごとに 1 度だけ引く(前は _reaches・_surely の
        たびに k までを読み直し、長いスクリプトで cd の数 × コマンドの数 × コマンドの数の時間がかかっていた)。"""
        if j not in self._facts:
            _, d, ops, _ = self.lay[j]
            n = len(self.lay)
            cut = n
            if (any(op == "|" and dep == d for op, dep in ops)
                    or any(op in ("|", "&") and dep == d for op, dep in self.lay[j + 1][2])):
                cut = 0
            for start, end in self.braces.items():
                if start <= j < end < n - 1 and (
                        any(op == "|" and dep == self.lay[start][1] for op, dep in self.lay[start][2])
                        or any(op in ("|", "&") and dep == self.lay[end][1] for op, dep in self.lay[end + 1][2])):
                    cut = min(cut, end + 1)
            cut = min(cut, next((m for m in range(j + 1, n) if any(op == ")" and dep < d for op, dep in self.lay[m][2])), n))
            # cd を囲む `{ }` のまとまりは、頭の前の && || で全部が走るか決まるので、頭の前の区切りも cd の物と見る(前は見ず、
            # `[ -d proj ] && { echo found; cd proj; }; rg foo .` の cd を必ず走ると読み、ホームで打つと通していた)
            ops = list(ops) + [op for start, _ in self._groups(j) for op in self.lay[start][2]]
            plain = not any(op not in (";", "\n", "&&") for op, _ in ops if op not in "()")
            chained = any(op == "&&" for op, _ in ops)
            sep = next((m for m in range(j + 1, n) if any(op in (";", "\n", "&") and dep <= d for op, dep in self.lay[m][2])), n)
            ors = [m for m in range(j + 1, n) if any(op == "||" and dep <= d for op, dep in self.lay[m][2])]
            self._facts[j] = (cut, plain, chained, sep, ors)
        return self._facts[j]

    def _surely(self, j, k):
        """届く cd(j 番目)が、k 番目が走るときには必ず走ったか。前の区切りが ; 改行 && だけ(&& なら k までも && だけ)で、k までに || が無い
        (`cd x || exit 1`・繰り返しの中の `cd x || continue` のような逃げ口〔_escapes〕の || は除く)うえ、cd を囲むブロックがどれも
        k も囲むか、cd が if・elif・while・until の条件の中で、k が cd の移れたときにだけ走る所に在るとき(_by_condition)。"""
        path, d, _, _ = self.lay[j]
        _, plain, chained, sep, ors = self._fact(j)
        if not plain:
            return False
        kpath = self.lay[k][0]
        same = 0
        while same < min(len(path), len(kpath)) and path[same] == kpath[same]:
            same += 1
        rest = path[same:]
        # 条件の中の cd から、同じブロックの後ろの区画の k を見るときは、&& の繋がりを条件の終わりまでで見る(_by_condition。
        # `if [ -d x ] && cd x; then find .; fi` の then の前の ; は、条件が通ったときにだけ then へ進む)
        in_block = len(rest) == 1 and rest[0][2] and len(kpath) > same and kpath[same][0] == rest[0][0]
        if chained and not in_block and sep <= k:
            # `test -d sub && cd sub; find .` の cd は前が落ちると走らず、; の後ろの find はそれでも走る。&& の後の cd は、
            # k までが && だけで繋がる(同じ深さ以浅に ; 改行 & が無い)ときだけ必ず走った
            return False
        escape = self._escapes(j, k)
        # 逃げ口の中(cd が落ちたときにだけ走る)の || は除いて、k までに || が在れば必ず走ったとは限らない
        at = bisect.bisect_right(ors, j if escape is None else max(j, escape))
        if at < len(ors) and ors[at] <= k:
            return False
        if not rest:
            return True
        bid, sec, cond = rest[0]
        return len(rest) == 1 and cond and self._by_condition(j, k, bid, sec, same)

    def _by_condition(self, j, k, bid, sec, at):
        """ブロック bid(if・while・until)の区画 sec の条件の中の cd(j 番目。囲むブロックの道の at 番目が bid)が、k 番目の走る
        ときに必ず移れたか。条件の値が cd の値で決まるのは、cd の後ろが && だけで条件の終わりまで繋がる(条件が通れば cd は移れた)
        か、`!` で裏返した cd が条件の最後で、必ず走る(条件が落ちれば cd は移れた)とき。

        条件が通れば移れた cd は、then・while の do で必ず移れた。条件が落ちれば移れた cd(`if ! cd x`・`until ! cd x`)は、
        then より後ろの elif・else・until の do で必ず移れた。ブロックの後ろでは、cd が落ちたときに走る区画がシェルを抜ける
        (exit・return で終わるか、continue・break で k を飛ばす〔_exits〕)とき(`if ! cd x; then exit 1; fi`・`if cd x; then :; else exit 1; fi`)と、cd が移れるまで
        回る繰り返し(`until cd x; do …; done`・`while ! cd x; do …; done`。中に break が無い)の後ろで必ず移れた(前は条件の中の
        cd を then・do の中でだけ移れたと見て、これらの後ろの探すコマンドを止め、`if ! cd x; then find .; fi` の then を移れた
        後と見て通していた)。"""
        kind = self.kinds.get(bid)
        neg = self.negs.get(j)
        if kind not in ("if", "while", "until") or neg == "?":
            return False
        _, d, ops, _ = self.lay[j]
        inside = self._inside(bid)
        section = [m for m in inside if self.lay[m][0][at:at + 1] == ((bid, sec, True),)]
        tail = [m for m in section if m > j]
        # 条件が通れば移れた: 裏返さず、後ろが && だけで条件の終わりまで繋がる
        held = not neg and not any(op in (";", "\n", "&") and dep <= d for m in tail for op, dep in self.lay[m][2])
        # 条件が落ちれば移れた: 裏返して条件の最後に在り、必ず走る(前の && は、cd が条件の頭ならブロックの前の物)
        failed = neg is True and not tail and (section[0] == j or not any(op == "&&" for op, _ in ops))
        kpath = self.lay[k][0]
        if len(kpath) > at and kpath[at][0] == bid:   # k はこのブロックの中
            ksec = kpath[at][1]
            if kind == "if":
                return held if ksec == sec + 1 else failed and ksec > sec + 1
            return ksec == 1 and (held if kind == "while" else failed)
        # k はブロックの後ろ。ブロックは必ず走り(前が && || でない)、パイプ・& の中でない
        end = inside[-1]
        if k <= end or any(op in ("&&", "||") and dep <= d for op, dep in self.lay[inside[0]][2]):
            return False
        if any(op in ("|", "&") and dep <= d for op, dep in self.lay[end + 1][2]):
            return False
        if kind == "if":
            if sec != 0:
                return False   # 前の then を通った後ろにも来る
            if failed:
                return self._exits(bid, 1, at, d, k)
            sections = {self.lay[m][0][at][1:] for m in inside}
            return held and sections == {(0, True), (1, False), (2, False)} and self._exits(bid, 2, at, d, k)
        if any(self.lay[m][3] == "break" for m in inside):
            return False
        return held if kind == "until" else failed

    def _exits(self, bid, sec, at, d, k):
        """ブロック bid の区画 sec が、必ずシェルを抜けるか、k 番目を走らせずに飛ばすか: その区画のじかの(入れ子のブロック・
        サブシェル・パイプ・&& || の中でない)exit・return か、k を飛ばす continue・break(_skips_pass)が在る(前は exit・return
        だけを見て、`for d in */; do if ! cd "$d"; then continue; fi; rg x .; cd ..; done` の cd を移れたと限らないと見て止めていた)。"""
        inside = self._inside(bid)
        for m in inside[:-1]:
            p, dep, ops, head = self.lay[m]
            if (len(p) == at + 1 and p[at] == (bid, sec, False) and dep == d
                    and (head in ("exit", "return") or self._skips_pass(m, k, [x for x in inside if x < m and
                                                                               self.lay[x][0][at:at + 1] == p[at:]]))
                    and all(op in (";", "\n") for op, _ in ops)
                    and not any(op in ("|", "&") for op, _ in self.lay[m + 1][2])):
                return True
        return False

    def _skips_pass(self, m, k, before):
        """m 番目のコマンドが continue・break(引数が無いか 1)で、cd が落ちたときに k を走らせないか(before は、cd が落ちたときに
        m の前に走るコマンドの番号の列)。continue はその繰り返しのこの回の残り、break は繰り返しの全部を飛ばすので、k が m を囲む
        いちばん内の繰り返しの中の、閉じの done より前に在るとき。k がその done(次の回の頭の場所を引くとき。_heads)なら、break は
        done に来させず、continue は cd の前の場所のまま done に来させる(_walk はそれを、移れた場所の列とは別に足す。self._via に
        印を付ける)。continue のこの形は、before に cd が在れば取らない(落ちた側の場所が cd の前の場所でなくなる)。"""
        if self.lay[m][3] not in ("continue", "break") or self.cmds[m].args[1:] not in ([], ["1"]):
            return False
        loop = self._loop_of(m)
        if loop is None:
            return False
        inside = self._inside(loop)
        if k in inside and k < inside[-1] or k == inside[-1] and self.lay[m][3] == "break":
            return True
        if k != inside[-1] or any(t in self._cr.CD_WORDS for x in before for t in self.cmds[x].args):
            return False
        self._via = True
        return True

    def _loop_of(self, m):
        """m 番目を囲むいちばん内の繰り返しの番号(無ければ None)。"""
        return next((bid for bid, _, _ in reversed(self.lay[m][0]) if self.kinds.get(bid) in LOOPS), None)

    def _escapes(self, j, k, leaves=("exit", "return")):
        """j 番目の cd の後ろの `|| <コマンド>`・`|| { …; <コマンド>; }` が、cd が落ちたときに k 番目を走らせない逃げ口なら、
        逃げ口の最後のコマンドの番号(でなければ None)。逃げ口は、exit・return(シェルを抜ける)と、continue・break(その繰り返しの
        この回の残り〔break は繰り返しの全部〕を飛ばす。_skips_pass)。
        `{ }` のまとまりは、最後のじかのコマンドが逃げ口なら逃げ口(前は exit・return だけを、`{ }` で囲まずに書いたときだけ見て、
        `for d in */; do cd "$d" || continue; rg x .; cd ..; done` の cd を走るとは限らないと見て、動かなかった場所からの `cd ..` で
        / やホームに届いたと読み、`cd proj || { echo no; exit 1; }; rg foo .` も止めていた)。サブシェルの中の exit
        (`|| ( exit 1 )`)はサブシェルを抜けるだけなので逃げ口でない。逃げ口の後ろが & やパイプなら、cd ごと別のシェルで走る。
        leaves は、逃げ口と見る最後のコマンドの頭の語(continue・break のほかに)。"""
        m = j + 1
        if m >= len(self.lay) or not any(op == "||" for op, _ in self.lay[m][2]):
            return None
        d = self.lay[j][1]
        end = self.braces.get(m)
        last = m if end is None else end - 1
        if end is not None and (self.lay[last][0] != self.lay[m][0] or self.lay[end][0] != self.lay[m][0]
                                or any(op not in (";", "\n") for op, _ in self.lay[end][2])):
            return None
        stop = last if end is None else end
        if stop + 1 < len(self.lay) and any(op in ("|", "&") and dep <= d for op, dep in self.lay[stop + 1][2]):
            return None
        mpath, mdepth, ops, head = self.lay[last]
        ops = [op for op, _ in ops]
        if last == m:
            ops.remove("||")
        if mdepth != d or any(op not in (";", "\n") for op in ops) or k <= stop:
            return None
        return stop if head in leaves or self._skips_pass(last, k, range(m, last)) else None

    def cwds_here(self, k=None):
        """k 番目(既定は今のコマンド)が走りうる cwd の列(None は決まらない)。前の cd を順にたどる: 必ず走る cd は行き先、
        走るとは限らない cd(if・繰り返し・|| の中)は行き先と前の場所の両方、効果が届かない cd(サブシェル・パイプ)は
        前の場所のまま。行き先の読めない cd(`cd -`・`cd $X`)の行き先は決まらない(走るとは限らない cd なら前の場所も見る。
        前は `cd /; if [ -n "$X" ]; then cd "$X"; fi; find .` を通していた)。相対の行き先は、そこまでに
        決まった場所に繋ぐ(`cd .. && find .`)。

        k が繰り返し(for・while・until・select)の中なら、2 回目からは、前の回の終わりの場所から回の頭に戻って走る。そこで、
        回の頭の走りうる場所(_top)から、回の頭から k の前までの cd をたどった場所も足す(前は k より前の cd だけを見て、
        `for d in a b; do find .; cd ..; done` の 2 回目の find が 1 つ上で走るのを見落とした)。"""
        k = self.k if k is None else k
        if self.moved:
            return [None]
        return self._places(k)

    def _places(self, k, skip=None):
        """k 番目が走りうる cwd の列(cwds_here の中身)。繰り返しの番号 skip と、その中の繰り返しの 2 回目からは足さない
        (_top が skip の回の頭の 1 回目の場所を引くとき)。"""
        places = self._walk(range(k), [self.cwd], k)
        if not self.lay:
            return places
        for bid, _, _ in self.lay[k][0]:   # 外の繰り返しから順に
            if bid == skip:
                break
            if self.kinds.get(bid) not in LOOPS:
                continue
            top = self._top(bid)
            inside = self._inside(bid)
            places = _shallow(list(dict.fromkeys(places + self._walk([m for m in inside if m < k], top, k))))
        return places

    def _inside(self, bid):
        """番号 bid のブロックの中の単純コマンドの番号の列(最後は閉じの done。ブロックの道は閉じる前に取る)。"""
        if bid not in self._insides:
            self._insides[bid] = [m for m in range(len(self.cmds)) if any(e[0] == bid for e in self.lay[m][0])]
        return self._insides[bid]

    def _top(self, bid):
        """繰り返し bid の回の頭の、走りうる cwd の列(1 回目と、前の回の終わりから戻った 2 回目から)。回の中身の cd を、場所が
        増えなくなるまで繰り返してたどる。1 回で浅くなるのは .. の数だけなので、/ に届くまでの回数は、いちばん深い場所の区切りの
        数で足りる(絶対の行き先の cd は 1・2 回で増えなくなる)。前に落とした深い場所は、また出ても新しいと数えない(数えると
        増え続けて時間切れになる)。"""
        if bid not in self._tops:
            self._tops[bid] = self._heads(bid, self._places(self._inside(bid)[0], skip=bid))
        return self._tops[bid]

    def _heads(self, bid, places):
        """1 回目の回の頭の場所の列 places から、繰り返し bid の回の頭の走りうる cwd の列(_top の中身)。cd は場所ごとに
        別々に効くので、場所ごとに引いて控える(入れ子の繰り返しで、外の回ごとに中の繰り返しを引き直すと時間切れになる)。"""
        inside = self._inside(bid)
        out = []
        for place in places:
            if (bid, place) not in self._passes:
                seen = [place]
                ever, frontier = set(seen), seen
                for _ in range(min(PLACES_MAX, 2 + (place or "").count("/"))):
                    SPENT["walks"] += len(inside)
                    if SPENT["walks"] > WALKS_MAX:
                        raise ValueError("繰り返しの入れ子の cd が多く、探す場所を読み切れない")
                    frontier = [p for p in self._walk(inside[:-1], frontier, inside[-1], bid) if p not in ever]
                    if not frontier:
                        break
                    ever.update(frontier)
                    seen = _shallow(seen + frontier)
                self._passes[bid, place] = seen
            out += self._passes[bid, place]
        return _shallow(list(dict.fromkeys(out)))

    def _through(self, bid, places, k):
        """places から繰り返し bid に入り、抜けて k 番目に来るまでの場所の列。for・select は回の頭で抜けるので回の頭の走りうる
        場所(_heads)、while・until は回の頭から条件をたどった場所。中の cd が k に届かなければ(サブシェル・パイプの中)入る前の
        場所のまま。break・continue 2 などで回の途中から抜けうるときと、届き方が cd ごとに違うときは、回の頭から回の中身を、
        どの cd も走るとは限らないとしてたどる(途中で抜けた場所も入る)。"""
        inside = self._inside(bid)
        cds = [m for m in inside if any(t in self._cr.CD_WORDS for t in self.cmds[m].args)]
        reach = {self._reaches(m, k) for m in cds}
        if reach == {False}:
            return places
        out = []
        for place in places:
            if (bid, place, k) not in self._afters:
                heads = self._heads(bid, [place])
                if (reach != {True} or any(self.lay[m][3] == "break" or self.lay[m][3] == "continue"
                                           and self.cmds[m].args[1:] not in ([], ["1"]) for m in inside)):
                    after = self._walk(inside[:-1], heads, k, bid)
                elif self.kinds.get(bid) in ("while", "until"):
                    after = self._walk([m for m in inside if (bid, 0, True) in self.lay[m][0]], heads, k, bid)
                else:
                    after = heads
                # 前の読み方(回の中身を 1 回だけ、どの cd も走るとは限らないとしてたどる)の場所も足す(if の中の cd と同じく、
                # `for d in a b; do cd $d; make; cd ..; done; rg y .` を ~/src で止めるのは変えない)
                after = after + self._walk(inside, [place], k, bid)
                self._afters[bid, place, k] = _shallow(list(dict.fromkeys(after)))
            out += self._afters[bid, place, k]
        return _shallow(list(dict.fromkeys(out)))

    def _closed(self, j, k, within):
        """j 番目を囲む繰り返しのうち、繰り返し within(None は無し)の中で k より前に閉じる、いちばん外の物の番号(無ければ None)。"""
        path = [bid for bid, _, _ in self.lay[j][0]]
        path = path[path.index(within) + 1:] if within in path else path
        return next((bid for bid in path if self.kinds.get(bid) in LOOPS and self._inside(bid)[-1] < k), None)

    @staticmethod
    def _spend(steps):
        """_walk がたどった数を足し、1 つのコマンドの検査の全体で STEPS_MAX を超えたら読み切れないとして止める。"""
        SPENT["steps"] += steps
        if SPENT["steps"] > STEPS_MAX:
            raise ValueError("コマンドと cd が多く、探す場所を読み切れない")

    def _walk(self, js, places, k, within=None):
        """js の順の単純コマンドのうちの cd を、places から k 番目までたどった場所の列(届くか・必ず走ったかは k から見る)。
        k より前に閉じる繰り返しの中の cd は、回の頭の走りうる場所(_heads。回ごとに cd が重なる)から回の中身をたどった場所に
        する(_through。前は 1 回だけたどり、`for i in 1 2; do cd ..; done; find .` の 2 回目の cd .. を見落として通していた)。js が繰り返し
        within の中身なら、within そのものはまとめない。"""
        closed = -1   # 回の頭からまとめてたどった繰り返しの、閉じの done の番号
        passed = []   # cd が落ちて、後ろの cd を飛ばして k に来る場所
        stays = []    # 条件の中の cd が落ちて、then・do を飛ばす場所と、then・do の後ろのコマンドの番号の組の列(_then_end)
        entered = set()   # 入らなかった側の場所を stays に回した区画の道(後ろの cd の場所は、どれも区画に入った側の物)
        escape = -1   # 前の cd の逃げ口(_escapes)の最後のコマンドの番号。逃げ口の中の cd は k に届かない
        self._spend(len(js))
        for j in js:
            if stays and j >= stays[0][0]:
                places = _shallow(list(dict.fromkeys(places + [p for r, p in stays if r <= j])))
                stays = [(r, p) for r, p in stays if r > j]
            if j <= closed or j <= escape:
                continue
            c = self.cmds[j]
            if (within is not None and self.lay[j][3] == "continue" and c.args[1:] in ([], ["1"])
                    and k == self._inside(within)[-1] and self._loop_of(j) == within):
                passed += places   # この繰り返しの continue は、そこまでの場所のまま次の回の頭に来る(_heads)
            if j not in self._cds:
                continue
            loop = self._closed(j, k, within) if self.lay else None
            if loop is not None:
                places, closed = self._through(loop, places, k), self._inside(loop)[-1]
                continue
            if (j, k) not in self._flow:
                self._flow[j, k] = self._flow_of(j, k)
            reach, surely, via, out = self._flow[j, k]
            if not reach:
                continue
            escape = max(escape, out)
            if via:
                passed += places   # cd が落ちると、continue・break で後ろの cd を飛ばして k に来る(_skips_pass)
            end = None if surely else self._then_end(j)
            if end is not None:
                path = self.lay[j][0]
                entered.add(path[:-1] + ((path[-1][0], path[-1][1] + 1, False),))
            elif not surely:
                end, key = self._unit_end(j)
                if key in entered:
                    surely, end = True, None   # 区画に入った側の場所だけが来る: 区画のじかの cd は必ず走る
                elif key is not None:
                    entered.add(key)
            if end is not None:
                stays = sorted(stays + [(end, p) for p in places], key=lambda e: e[0])
            alone = surely or end is not None   # 落ちた側の場所は stays で then・do を飛ばす
            places = self._cd_places(j, c, places, alone)
        # then・do を飛ばした場所は、k が then・do の後ろなら k に来る(k が then・do の中なら、cd が移れたときにだけ走る)
        passed += [p for r, p in stays if r <= k]
        return _shallow(list(dict.fromkeys(places + passed))) if passed else places

    def _flow_of(self, j, k):
        """j 番目の cd から k 番目への届き方 (届くか, 必ず走ったか, continue・break で後ろの cd を飛ばして k に来るか,
        逃げ口の最後のコマンドの番号か -1)。_walk が (j, k) ごとに 1 度だけ引いて self._flow に覚える。"""
        self._spend(STEP_COST)   # 届き方を k ごとに引く(_reaches・_surely・_escapes)
        self._via = False
        flow = (self._reaches(j, k), self._surely(j, k)) if self.lay else (True, False)
        via = flow[1] and self._via
        # 逃げ口(`cd x || { cd ..; exit 1; }`)は、cd が落ちたときに走って抜けるので、中の cd は k に来る場所を変えない
        # (前は中の `cd ..` を移れた側の場所にも当て、`cd sub || { cd ..; exit 1; }; cd ../..; rg foo .` を止めていた)
        # return で終わる逃げ口は除く: 関数の中では呼んだ所に戻って後ろが走り、関数の外では return が落ちて後ろが走る
        # ので、中の cd は後ろに届く(前は除かず、`cd sub || { cd /; return 1; }; rg foo .` を通していた)
        out = self._escapes(j, k, ("exit",)) if self.lay and flow[0] else None
        return flow + (via, -1 if out is None else out)

    def _cd_places(self, j, c, places, alone):
        """j 番目の cd(単純コマンド c)を、places の場所ごとに当てた後の場所の列。alone が偽なら、cd が落ちて元の場所に残る物も
        並べる。行き先が解けない物は None。同じ cd を同じ場所の列から引いた答えは self._moves に覚える。"""
        move = (j, alone, tuple(places))
        if move in self._moves:
            # 同じ cd を同じ場所の列から引くのは、後ろのコマンド(k)ごとに頭からたどり直すときに繰り返す。控えから引き、
            # 列を写す分だけ数える(前は毎回場所ごとに引き直し、長いスクリプトで、読む字の上限より先にたどる数の上限に当たった)
            self._spend(len(places))
            places = list(self._moves[move])
            return places
        self._spend(STEP_COST * len(places))
        new = []
        for place in places:
            if (j, place) not in self._dests:
                if len(self._dests) >= DESTS_MAX:
                    raise ValueError("繰り返しの中の cd が多く、探す場所を読み切れない")
                # コマンド名の位置の展開だけの語(`$(true) cd /`・`$X cd /`)も越える: 展開が空なら cd が走る(前はその語を
                # コマンド名と読み、cd の行き先を見ずに通していた)
                dest = self.cd_dest(c.args[self._cr.command_start(c.args, skipped=[]):], place)
                self._dests[j, place] = self._cr.native_path(dest) if dest else None
            dest = self._dests[j, place]
            if not (dest and os.path.isabs(dest)):
                new += [None] if alone else [None, place]
            else:
                new += [dest] if alone else [dest, place]
        places = _shallow(list(dict.fromkeys(new)))
        self._moves[move] = tuple(places)
        return places

    def _then_end(self, j):
        """j 番目の cd が if・elif・while の条件の最後のコマンドで、then・do が cd の移れたときにだけ走るなら、then・do の後ろの
        コマンドの番号(でなければ None)。cd の前が || でなく(`a || cd x` の条件は cd が走らずに通る)、裏返さない(`!`)とき。
        _walk は、cd が落ちた側の場所を then・do の中の cd に通さず、then・do の後ろに足す(前は落ちた側の場所にも then の
        `cd ..` を当て、`if cd sub; then make; cd ..; fi; rg bar .` を ~/src で打つとホームに届いたと読んで止めていた)。"""
        if j not in self._ends:
            self._ends[j] = None
            path, d, ops, _ = self.lay[j]
            if path and path[-1][2] and self.kinds.get(path[-1][0]) in ("if", "while") and not self.negs.get(j):
                bid, sec, _ = path[-1]
                at = len(path) - 1
                inside = self._inside(bid)
                cond = [m for m in inside if len(self.lay[m][0]) > at and self.lay[m][0][at] == (bid, sec, True)]
                body = [m for m in inside if len(self.lay[m][0]) > at and self.lay[m][0][at] == (bid, sec + 1, False)]
                if (cond[-1] == j and body and (j == cond[0] or all(op in (";", "\n", "&&") for op, _ in ops))
                        and all(op in (";", "\n") for op, _ in self.lay[j + 1][2]) and self.lay[j + 1][1] == d):
                    self._ends[j] = body[-1] + 1
        return self._ends[j]

    def _groups(self, j, own=False):
        """j 番目を囲む `{ }` のまとまりの (頭のコマンドの番号, 閉じの } の番号) の列(内から順)。j が頭のまとまりは、own の
        ときだけ入れる。"""
        return sorted(((start, end) for start, end in self.braces.items() if (start <= j if own else start < j) and j < end),
                      reverse=True)

    def _unit_end(self, j):
        """j 番目の cd が、まとめて走るか走らない組(if の then・elif・else の区画と、&& の繋がり)の中に在り、組が走れば必ず
        走るなら、(組の後ろのコマンドの番号, 区画の組なら区画の道) (でなければ (None, None))。区画の組は、cd が区画のじかのコマンドで、区画の頭から cd までが
        ; 改行だけで繋がり、cd の後ろが || でないとき。&& の組は、cd の前が && のときで、組は cd の後ろの && だけで繋がる所まで。
        _walk は _then_end と同じく、組に入らなかった側の場所を組の中の後ろの cd に通さず、組の後ろに足す(前は入らなかった側の
        場所にも組の後ろの `cd ..` を当て、`for d in a b; do if [ -d build ]; then cd build; make; cd ..; fi; done; rg x .` を、回ごとに
        1 つずつ上がって / に届いたと読んで止めていた)。区画の 2 つ目からの cd(と、条件の cd が移れたときに入る then の cd)には、
        区画に入った側の場所だけが来るので、_walk は必ず走ると見る。繰り返しの do の後の区画は組にしない(回ごとに重ねてたどる。_heads)。
        && の後ろの `{ }` のまとまりは 1 つのコマンドと見て、まとまりの頭から ; 改行だけで繋がる cd を同じ組に入れ、まとまりの
        印を区画の道の代わりに返す(2 つ目からの cd は、区画と同じく必ず走ると見る)。"""
        if j not in self._units:
            self._units[j] = (None, None)
            path, d, ops, _ = self.lay[j]
            after = self.lay[j + 1][2] if j + 1 < len(self.lay) else []
            if any(op == "||" and dep <= d for op, dep in after):
                return self._units[j]   # cd が落ちても後ろが走る
            # cd がまとまり(`{ }`)の頭か、頭から ; 改行だけで繋がる所に在れば、まとまりを 1 つのコマンドと見て、頭の前の && と
            # 閉じの } の後ろの && の繋がりまでを組にする(前は cd の前の区切りだけを見て、`[ -d build ] && { cd build; make; cd ..; }`
            # の組を make の前で切り、入らなかった場所にも cd .. を当てていた)
            head, scan, key = j, j + 1, None
            for start, end in self._groups(j, True):
                # cd がまとまりのじかのコマンドでなければ(if・case・サブシェルの中)、まとまりが走っても走るとは限らない。じかか
                # は閉じの } と道・深さが同じかで見る(頭のコマンドは if の条件の中のこともある)。前は見ず、`true && { cd ..;
                # if [ -d build ]; then cd build; fi; }; rg foo .` の if の中の cd もまとまりの組に入れて必ず走ると読み、~/src で通していた
                if self.lay[end][0] != path or self.lay[end][1] != d:
                    break
                if start < head and (any(op not in (";", "\n", "(", ")") for m in range(start + 1, head + 1)
                                         if self.lay[m][0] == path and self.lay[m][1] == d for op, _ in self.lay[m][2])
                                     or any(self.lay[m][3] in ("break", "continue", "return") for m in range(start, head))):
                    break
                head, scan, key = start, end + 1, ("{", start)
                if scan < len(self.lay) and any(op == "||" and dep <= d for op, dep in self.lay[scan][2]):
                    return self._units[j]   # まとまりが落ちても後ろが走る
            plain = [(op, dep) for op, dep in self.lay[head][2] if op not in "()"]
            if plain and all(op == "&&" and dep == d for op, dep in plain):
                for m in range(scan, len(self.lay)):
                    if len(self.lay[m][0]) <= len(path) and any(
                            op not in ("&&", "(", ")") and dep <= d or op == ")" and dep < d
                            for op, dep in self.lay[m][2]):
                        self._units[j] = (m, key)
                        break
                else:
                    self._units[j] = (len(self.lay), key)   # 組がコマンドの終わりまで続く(`a && { b; cd x; rg y .; }`)
            elif path and not path[-1][2] and self.kinds.get(path[-1][0]) == "if":
                inside = [m for m in self._inside(path[-1][0]) if self.lay[m][0] == path]
                # 区画の中で cd より前に break・continue・return が在れば(入れ子の中も)、区画に入った場所が cd の前で抜けて
                # 後ろに来る(前は組と見て後ろの cd を必ず走ると読み、`for i in 1 2; do if true; then cd ..; if [ -f .zshrc ]; then
                # break; fi; cd src; fi; done; rg foo .` を ~/src で通していた)。exit はシェルを抜けるので後ろに来ない
                jumps = any(self.lay[m][3] in ("break", "continue", "return") for m in self._inside(path[-1][0])
                            if m < j and self.lay[m][0][:len(path)] == path)
                if not jumps and all(op in (";", "\n", "(", ")") for m in inside if m <= j and self.lay[m][1] == d
                                     for op, _ in self.lay[m][2]):
                    self._units[j] = (inside[-1] + 1, path)
        return self._units[j]

    def cd_dest(self, args, base=None):
        """`cd <行き先>`・`pushd <行き先>` の行き先。引数の無い cd はホーム。相対の行き先は base に繋ぐ。読めなければ None。"""
        while args[:1] in (["builtin"], ["command"]):
            args = args[1:]
        if args[:1] not in (["cd"], ["pushd"]):
            return None
        rest = args[1:]
        if args[0] == "cd":
            while rest[:1] and rest[0] in ("-P", "-L", "-e", "-@", "-Pe", "-eP"):
                rest = rest[1:]
            if rest[:1] == ["--"]:
                rest = rest[1:]
            if not rest:
                return home()
        if len(rest) != 1 or rest[0] == "-" or rest[0].startswith(("-", "+")) and args[0] == "pushd":
            return None
        dest = self.var(rest[0])
        if dest is None:
            return None
        if os.path.isabs(dest):
            return dest
        if dest.startswith("~") or not base or not os.path.isabs(base):
            return None
        return os.path.normpath(os.path.join(base, dest))


def scope_class(cr):
    """coldread の BodyFiles に ScopeFlow を足した Scope の型。cr は読み込んだ coldread-gate.py(gate_shell.load_coldread の答え)。"""
    return type("Scope", (ScopeFlow, cr.BodyFiles), {"_cr": cr})
