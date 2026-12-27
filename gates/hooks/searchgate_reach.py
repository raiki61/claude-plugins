"""searchgate の cd と変数の追いの部品: cd の効果が後ろのコマンドに届くか・必ず走ったか(ScopeFlow に足す CdReach)。
届き方はパイプ・&・サブシェル・`{ }` のまとまりで、必ず走ったかは区切り(; 改行 && ||)・if や繰り返しの条件・逃げ口の `|| exit` などで決める。"""
from __future__ import annotations

import bisect
import types
from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple, Optional, Tuple, Union

from searchgate_layout import LOOPS, BlockWord, Command, Head, Neg, Part

# まとめて走る組の印: 区画の道か、("{", まとまりの頭のコマンドの番号)
UnitKey = Union[Tuple[Part, ...], Tuple[Literal["{"], int]]
Unit = Tuple[Optional[int], Optional[UnitKey]]


class Fact(NamedTuple):
    """cd の、後ろのコマンドに依らない届き方(CdReach._fact)。"""
    cut: int          # 届かなくなる最初のコマンドの番号
    plain: bool       # 前の区切りが ; 改行 && だけか
    chained: bool     # 前の区切りに && が在るか
    sep: int          # ; 改行 & が来る最初の番号
    ors: list[int]    # || が来る番号の列


class CdReach:
    """cd の届き方の読み。ScopeFlow の基底で、self.lay・self.kinds・self.negs・self.braces と控えの表は ScopeFlow.__init__ が作る。"""

    lay: list[Head]
    kinds: dict[int, BlockWord]
    negs: dict[int, Neg]
    braces: dict[int, int]
    cmds: list[Command]
    _cr: types.ModuleType
    _facts: dict[int, Fact]
    _ends: dict[int, int | None]
    _units: dict[int, Unit]
    _via: bool

    if TYPE_CHECKING:
        def _inside(self, bid: int) -> list[int]: ...

    def _reaches(self, j: int, k: int) -> bool:
        """j 番目の cd の効果が k 番目に届くか(同じシェルの中か)。届かないのは、パイプの中・& で後ろに回した・
        サブシェル(`( … )`・`$( … )`)が k より前に閉じたとき。cd を囲む `{ }` のまとまりがパイプの中か & で後ろに回したとき
        も、まとまりは別のシェルで走るので、閉じの `}` より後ろには届かない(前は届くと見て、`{ cd proj; } | cat; rg x .` を
        ホームで打つと ~/proj で探すと読んで通していた)。"""
        cut = self._fact(j).cut
        return cut > k and self.lay[k][1] >= self.lay[j][1]

    def _fact(self, j: int) -> Fact:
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
            self._facts[j] = Fact(cut, plain, chained, sep, ors)
        return self._facts[j]

    def _surely(self, j: int, k: int) -> bool:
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

    def _by_condition(self, j: int, k: int, bid: int, sec: int, at: int) -> bool:
        """ブロック bid(if・while・until)の区画 sec の条件の中の cd(j 番目。囲むブロックの道の at 番目が bid)が、k 番目の走る
        ときに必ず移れたか。条件の値が cd の値で決まるのは、cd の後ろが && だけで条件の終わりまで繋がる(条件が通れば cd は移れた)
        か、`!` で裏返した cd が条件の最後で、必ず走る(条件が落ちれば cd は移れた)とき。

        条件が通れば移れた cd は、then・while の do で必ず移れた。条件が落ちれば移れた cd(`if ! cd x`・`until ! cd x`)は、
        then より後ろの elif・else・until の do で必ず移れた(前は `if ! cd x; then find .; fi` の then を移れた後と見て通していた)。
        ブロックの後ろの k は _after_block が見る。"""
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
        return self._after_block(k, bid, sec, at, d, held, failed)

    def _after_block(self, k: int, bid: int, sec: int, at: int, d: int, held: bool, failed: bool) -> bool:
        """_by_condition の、ブロック bid の後ろの k 番目が走るときに、条件の中の深さ d の cd が必ず移れたか。held は条件が通れば
        移れたか、failed は条件が落ちれば移れたか。

        必ず移れたのは、cd が落ちたときに走る区画がシェルを抜ける(exit・return で終わるか、continue・break で k を飛ばす〔_exits〕)
        とき(`if ! cd x; then exit 1; fi`・`if cd x; then :; else exit 1; fi`)と、cd が移れるまで回る繰り返し(`until cd x; do …; done`・
        `while ! cd x; do …; done`。中に break が無い)の後ろ(前は条件の中の cd を then・do の中でだけ移れたと見て、これらの後ろの
        探すコマンドを止めていた)。"""
        kind, inside = self.kinds.get(bid), self._inside(bid)
        # ブロックは必ず走り(前が && || でない)、パイプ・& の中でない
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

    def _exits(self, bid: int, sec: int, at: int, d: int, k: int) -> bool:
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

    def _skips_pass(self, m: int, k: int, before: Sequence[int]) -> bool:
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

    def _loop_of(self, m: int) -> int | None:
        """m 番目を囲むいちばん内の繰り返しの番号(無ければ None)。"""
        return next((bid for bid, _, _ in reversed(self.lay[m][0]) if self.kinds.get(bid) in LOOPS), None)

    def _escapes(self, j: int, k: int, leaves: tuple[str, ...] = ("exit", "return")) -> int | None:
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
        _, mdepth, ops, head = self.lay[last]
        words = [op for op, _ in ops]
        if last == m:
            words.remove("||")
        if mdepth != d or any(op not in (";", "\n") for op in words) or k <= stop:
            return None
        return stop if head in leaves or self._skips_pass(last, k, range(m, last)) else None

    def _then_end(self, j: int) -> int | None:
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

    def _groups(self, j: int, own: bool = False) -> list[tuple[int, int]]:
        """j 番目を囲む `{ }` のまとまりの (頭のコマンドの番号, 閉じの } の番号) の列(内から順)。j が頭のまとまりは、own の
        ときだけ入れる。"""
        return sorted(((start, end) for start, end in self.braces.items() if (start <= j if own else start < j) and j < end),
                      reverse=True)

    def _brace_unit(self, j: int, path: tuple[Part, ...], d: int) -> tuple[int, int, UnitKey | None] | None:
        """_unit_end の、j 番目の cd を頭か頭から ; 改行だけで繋がる所に持つ `{ }` のまとまりを外へ広げた (組の頭のコマンドの番号,
        組の後ろを探し始める番号, まとまりの印か None)。path・d は j の道と括弧の深さ。まとまりが落ちても後ろが走るなら None。"""
        head, scan = j, j + 1
        key: UnitKey | None = None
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
                return None   # まとまりが落ちても後ろが走る
        return head, scan, key

    def _unit_end(self, j: int) -> Unit:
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
            self._units[j] = self._unit_of(j)
        return self._units[j]

    def _unit_of(self, j: int) -> Unit:
        """_unit_end の答え(_unit_end が j ごとに 1 度だけ引く)。"""
        path, d, _, _ = self.lay[j]
        after = self.lay[j + 1][2] if j + 1 < len(self.lay) else []
        if any(op == "||" and dep <= d for op, dep in after):
            return None, None   # cd が落ちても後ろが走る
        # cd がまとまり(`{ }`)の頭か、頭から ; 改行だけで繋がる所に在れば、まとまりを 1 つのコマンドと見て、頭の前の && と
        # 閉じの } の後ろの && の繋がりまでを組にする(前は cd の前の区切りだけを見て、`[ -d build ] && { cd build; make; cd ..; }`
        # の組を make の前で切り、入らなかった場所にも cd .. を当てていた)
        got = self._brace_unit(j, path, d)
        if got is None:
            return None, None   # まとまりが落ちても後ろが走る
        head, scan, key = got
        plain = [(op, dep) for op, dep in self.lay[head][2] if op not in "()"]
        if plain and all(op == "&&" and dep == d for op, dep in plain):
            return self._chain_end(scan, path, d), key
        if path and not path[-1][2] and self.kinds.get(path[-1][0]) == "if":
            return self._part_unit(j, path, d)
        return None, None

    def _chain_end(self, scan: int, path: tuple[Part, ...], d: int) -> int:
        """&& の組の後ろのコマンドの番号。scan から見て、道 path・深さ d の && の繋がりが切れる所。"""
        for m in range(scan, len(self.lay)):
            if len(self.lay[m][0]) <= len(path) and any(
                    op not in ("&&", "(", ")") and dep <= d or op == ")" and dep < d
                    for op, dep in self.lay[m][2]):
                return m
        return len(self.lay)   # 組がコマンドの終わりまで続く(`a && { b; cd x; rg y .; }`)

    def _part_unit(self, j: int, path: tuple[Part, ...], d: int) -> Unit:
        """if の区画 path のじかの j 番目の cd(深さ d)の、区画の組 → _unit_end の答え。"""
        block = self._inside(path[-1][0])
        inside = [m for m in block if self.lay[m][0] == path]
        # 区画の中で cd より前に break・continue・return が在れば(入れ子の中も)、区画に入った場所が cd の前で抜けて
        # 後ろに来る(前は組と見て後ろの cd を必ず走ると読み、`for i in 1 2; do if true; then cd ..; if [ -f .zshrc ]; then
        # break; fi; cd src; fi; done; rg foo .` を ~/src で通していた)。exit はシェルを抜けるので後ろに来ない
        jumps = any(self.lay[m][3] in ("break", "continue", "return") for m in block
                    if m < j and self.lay[m][0][:len(path)] == path)
        if not jumps and all(op in (";", "\n", "(", ")") for m in inside if m <= j and self.lay[m][1] == d
                             for op, _ in self.lay[m][2]):
            return inside[-1] + 1, path
        return None, None
