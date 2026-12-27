"""searchgate の cd と変数の追い: k 番目のコマンドが走りうる cwd(ScopeFlow)。前の cd を順にたどり、繰り返しは回の頭と抜けた後の場所を見る。
囲むブロックと区切りの読みは searchgate_layout、cd の効果が届くか・必ず走ったかは searchgate_reach(基底の CdReach)。

ScopeFlow は coldread の BodyFiles に足して使う(scope_class。self._cr は読み込んだ coldread-gate.py)。coldread-gate.py は重いので、
入口の main は探すツールの語が在るときだけ読み込み、そのときに型を作る。
"""
from __future__ import annotations

import os
import types
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, NamedTuple, Optional

from searchgate_limits import DESTS_MAX, PLACES_MAX, SPENT, STEPS_MAX, STEP_COST, WALKS_MAX, _shallow
from searchgate_paths import expand_home, home
from searchgate_layout import layout, LOOPS, Command
from searchgate_reach import CdReach, UnitKey

# 変数名 → (値, 代入したコマンドの番号)。値が 1 つに決まらなければ None
Assigned = dict[str, Optional[tuple[str, int]]]

if TYPE_CHECKING:
    class _BodyFiles:
        """ScopeFlow が使う、coldread の BodyFiles の口(実体は scope_class が足す)。"""

        cwd: str | None
        k: int
        moved: bool
        conditional: bool
        _assigned: Assigned | None

        def __init__(self, cmds: list[Command], cwd: str | None, heredocs: list[str], norm: str, tokens: Sequence[str] = ()) -> None: ...
        def at(self, k: int, prefix: Sequence[str]) -> ScopeFlow: ...
        def assigned(self) -> Assigned: ...
        def var(self, value: str) -> str | None: ...
else:
    _BodyFiles = object


class Flow(NamedTuple):
    """cd から後ろのコマンドへの届き方(ScopeFlow._flow_of)。"""
    reach: bool     # 届くか
    surely: bool    # 必ず走ったか
    via: bool       # continue・break で後ろの cd を飛ばして来るか
    out: int        # 逃げ口の最後のコマンドの番号か -1


class ScopeFlow(CdReach, _BodyFiles):
    """変数と cd の追い方は coldread と同じ 1 本。~ と $HOME だけ先にホームへ開く(coldread は本文のパスでしか開かない)。"""

    outer: ScopeFlow | None = None   # 外のコマンドの Scope(このコマンドが $( … )・bash -c・eval・ヒアドキュメントの中身のとき)

    def assigned(self) -> Assigned:
        if self._assigned is None:
            table = super().assigned()   # self._assigned にも同じ表を入れる
            if "HOME" in table:
                return table
            # 代入の値の中の ~・$HOME も開く(D=$HOME; find $D)
            self._assigned = {n: v and (expand_home(v[0]), v[1]) for n, v in table.items()}
        return self._assigned

    def var(self, value: str) -> str | None:
        got = super().var(expand_home(value) if "HOME" not in self.assigned() else value)
        if got is None and self.outer is not None:
            got = self.outer.var(value)   # 中で解けない変数は外の代入で解く(D=/; bash -c "find $D")
        return got

    def __init__(self, cmds: list[Command], cwd: str | None, heredocs: list[str], norm: str, tokens: Sequence[str] = ()) -> None:
        super().__init__(cmds, cwd, heredocs, norm, tokens)
        # 代入は、if・繰り返しの中でも解く(走ったときの値を起点として見る。止める側に倒す)。前は 1 つでも在れば
        # コマンド全体で変数と cd を解かず、`for f in *; do n=$f; done; cd / && find .` を通していた。
        # cd が走るかは、cd ごとに cwds_here で見る
        self.conditional = False
        self.kinds: dict[int, str] = {}   # ブロックの番号 → 頭の語
        self.negs: dict[int, bool | str] = {}   # `!` で裏返したコマンドの番号 → True か "?"(layout)
        self.braces: dict[int, int] = {}   # `{ }` のまとまりの最初のコマンドの番号 → 閉じの `}` の番号(layout)
        # cwds_here の控え: (cd, k) → (届くか, 必ず走ったか)・(cd, 前の場所) → 行き先・繰り返しの番号 → 中のコマンド・回の頭の場所
        self._flow: dict[tuple[int, int], Flow] = {}
        self._dests: dict[tuple[int, str | None], str | None] = {}
        self._insides: dict[int, list[int]] = {}
        self._tops: dict[int, list[str | None]] = {}
        self._passes: dict[tuple[int, str | None], list[str | None]] = {}
        self._afters: dict[tuple[int, str | None, int], list[str | None]] = {}
        # (繰り返し, 1 回目の頭の場所) → 回の頭の場所・(繰り返し, 場所, k) → 抜けた後の場所
        self._ends = {}   # 条件の中の cd の番号 → then・do の後ろのコマンドの番号(_then_end)
        self._units = {}   # cd の番号 → まとめて走る組の後ろのコマンドの番号(_unit_end)
        self._facts = {}   # cd の番号 → k に依らない届き方の控え(_fact)
        self._moves: dict[tuple[int, bool, tuple[str | None, ...]], tuple[str | None, ...]] = {}   # (cd の番号, 前の場所だけが来るか, 前の場所の列) → 後の場所の列(_walk)
        self._cds = {m for m, c in enumerate(cmds) if any(t in self._cr.CD_WORDS for t in c.args)}
        self._via = False   # _surely の中で、cd が落ちた側が後ろの cd を飛ばして k に来ると見たか(_skips_pass)
        lay = layout(self._cr, list(tokens), self.kinds, self.negs, self.braces)
        self.lay = lay if lay is not None and len(lay) == len(cmds) else None  # type: ignore[assignment]  # 数が合わないときの None は、読む側が真偽で見分ける

    def cwds_here(self, k: int | None = None) -> list[str | None]:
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

    def _places(self, k: int, skip: int | None = None) -> list[str | None]:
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

    def _inside(self, bid: int) -> list[int]:
        """番号 bid のブロックの中の単純コマンドの番号の列(最後は閉じの done。ブロックの道は閉じる前に取る)。"""
        if bid not in self._insides:
            self._insides[bid] = [m for m in range(len(self.cmds)) if any(e[0] == bid for e in self.lay[m][0])]
        return self._insides[bid]

    def _top(self, bid: int) -> list[str | None]:
        """繰り返し bid の回の頭の、走りうる cwd の列(1 回目と、前の回の終わりから戻った 2 回目から)。回の中身の cd を、場所が
        増えなくなるまで繰り返してたどる。1 回で浅くなるのは .. の数だけなので、/ に届くまでの回数は、いちばん深い場所の区切りの
        数で足りる(絶対の行き先の cd は 1・2 回で増えなくなる)。前に落とした深い場所は、また出ても新しいと数えない(数えると
        増え続けて時間切れになる)。"""
        if bid not in self._tops:
            self._tops[bid] = self._heads(bid, self._places(self._inside(bid)[0], skip=bid))
        return self._tops[bid]

    def _heads(self, bid: int, places: list[str | None]) -> list[str | None]:
        """1 回目の回の頭の場所の列 places から、繰り返し bid の回の頭の走りうる cwd の列(_top の中身)。cd は場所ごとに
        別々に効くので、場所ごとに引いて控える(入れ子の繰り返しで、外の回ごとに中の繰り返しを引き直すと時間切れになる)。"""
        inside = self._inside(bid)
        out: list[str | None] = []
        for place in places:
            if (bid, place) not in self._passes:
                seen = [place]
                ever, frontier = set(seen), seen
                for _ in range(min(PLACES_MAX, 2 + (place or "").count("/"))):
                    SPENT.walks += len(inside)
                    if SPENT.walks > WALKS_MAX:
                        raise ValueError("繰り返しの入れ子の cd が多く、探す場所を読み切れない")
                    frontier = [p for p in self._walk(inside[:-1], frontier, inside[-1], bid) if p not in ever]
                    if not frontier:
                        break
                    ever.update(frontier)
                    seen = _shallow(seen + frontier)
                self._passes[bid, place] = seen
            out += self._passes[bid, place]
        return _shallow(list(dict.fromkeys(out)))

    def _through(self, bid: int, places: list[str | None], k: int) -> list[str | None]:
        """places から繰り返し bid に入り、抜けて k 番目に来るまでの場所の列。for・select は回の頭で抜けるので回の頭の走りうる
        場所(_heads)、while・until は回の頭から条件をたどった場所。中の cd が k に届かなければ(サブシェル・パイプの中)入る前の
        場所のまま。break・continue 2 などで回の途中から抜けうるときと、届き方が cd ごとに違うときは、回の頭から回の中身を、
        どの cd も走るとは限らないとしてたどる(途中で抜けた場所も入る)。"""
        inside = self._inside(bid)
        cds = [m for m in inside if any(t in self._cr.CD_WORDS for t in self.cmds[m].args)]
        reach = {self._reaches(m, k) for m in cds}
        if reach == {False}:
            return places
        out: list[str | None] = []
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

    def _closed(self, j: int, k: int, within: int | None) -> int | None:
        """j 番目を囲む繰り返しのうち、繰り返し within(None は無し)の中で k より前に閉じる、いちばん外の物の番号(無ければ None)。"""
        path = [bid for bid, _, _ in self.lay[j][0]]
        path = path[path.index(within) + 1:] if within in path else path
        return next((bid for bid in path if self.kinds.get(bid) in LOOPS and self._inside(bid)[-1] < k), None)

    @staticmethod
    def _spend(steps: int) -> None:
        """_walk がたどった数を足し、1 つのコマンドの検査の全体で STEPS_MAX を超えたら読み切れないとして止める。"""
        SPENT.steps += steps
        if SPENT.steps > STEPS_MAX:
            raise ValueError("コマンドと cd が多く、探す場所を読み切れない")

    def _walk(self, js: Sequence[int], places: list[str | None], k: int, within: int | None = None) -> list[str | None]:
        """js の順の単純コマンドのうちの cd を、places から k 番目までたどった場所の列(届くか・必ず走ったかは k から見る)。
        k より前に閉じる繰り返しの中の cd は、回の頭の走りうる場所(_heads。回ごとに cd が重なる)から回の中身をたどった場所に
        する(_through。前は 1 回だけたどり、`for i in 1 2; do cd ..; done; find .` の 2 回目の cd .. を見落として通していた)。js が繰り返し
        within の中身なら、within そのものはまとめない。"""
        self._spend(len(js))
        walk = _Walk(self, places, k, within)
        for j in js:
            walk.step(j)
        return walk.result()

    def _flow_at(self, j: int, k: int) -> Flow:
        """j 番目の cd から k 番目への届き方(_flow_of の答え)。(j, k) ごとに 1 度だけ引いて self._flow に覚える。"""
        if (j, k) not in self._flow:
            self._flow[j, k] = self._flow_of(j, k)
        return self._flow[j, k]

    def _flow_of(self, j: int, k: int) -> Flow:
        """j 番目の cd から k 番目への届き方 (届くか, 必ず走ったか, continue・break で後ろの cd を飛ばして k に来るか,
        逃げ口の最後のコマンドの番号か -1)。_flow_at が (j, k) ごとに 1 度だけ引いて self._flow に覚える。"""
        self._spend(STEP_COST)   # 届き方を k ごとに引く(_reaches・_surely・_escapes)
        self._via = False
        reach, surely = (self._reaches(j, k), self._surely(j, k)) if self.lay else (True, False)
        via = surely and self._via
        # 逃げ口(`cd x || { cd ..; exit 1; }`)は、cd が落ちたときに走って抜けるので、中の cd は k に来る場所を変えない
        # (前は中の `cd ..` を移れた側の場所にも当て、`cd sub || { cd ..; exit 1; }; cd ../..; rg foo .` を止めていた)
        # return で終わる逃げ口は除く: 関数の中では呼んだ所に戻って後ろが走り、関数の外では return が落ちて後ろが走る
        # ので、中の cd は後ろに届く(前は除かず、`cd sub || { cd /; return 1; }; rg foo .` を通していた)
        out = self._escapes(j, k, ("exit",)) if self.lay and reach else None
        return Flow(reach, surely, via, -1 if out is None else out)

    def _cd_places(self, j: int, c: Command, places: list[str | None], alone: bool) -> list[str | None]:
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
        new: list[str | None] = []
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

    def cd_dest(self, args: list[str], base: str | None = None) -> str | None:
        """`cd <行き先>`・`pushd <行き先>` の行き先。引数の無い cd はホーム。相対の行き先は base に繋ぐ。読めなければ None。"""
        while args[:1] in (["builtin"], ["command"]):
            args = args[1:]
        if args[:1] not in (["cd"], ["pushd"]):
            return None
        operands = _cd_operands(args[1:]) if args[0] == "cd" else args[1:]
        if args[0] == "cd" and not operands:
            return home()
        if len(operands) != 1 or operands[0] == "-" or args[0] == "pushd" and operands[0].startswith(("-", "+")):
            return None
        return _joined(base, self.var(operands[0]))


class _Walk:
    """ScopeFlow._walk の 1 回のたどり。flow は ScopeFlow で、届き方と cd の行き先はそこの
    中の表とメソッド(_ で始まる名前)から引く(_walk の本体を、たどりごとの状態を持たせるために分けた物なので)。k 番目へ来る場所を 3 つに
    分けて持つ: places は今の場所、passed は後ろの cd を飛ばして k に来る場所、stays は then・do(か、まとめて走る組)を飛ばす場所。"""

    def __init__(self, flow: ScopeFlow, places: list[str | None], k: int, within: int | None) -> None:
        self.flow, self.places, self.k, self.within = flow, places, k, within
        self.passed: list[str | None] = []
        self.stays: list[tuple[int, str | None]] = []       # (飛ばす所の後ろのコマンドの番号, 場所) の列。番号の順
        self.entered: set[UnitKey] = set()  # 入らなかった側の場所を stays に回した区画の道(後ろの cd の場所は、どれも区画に入った側の物)
        # この番号までのコマンドは見ない: まとめてたどった繰り返しの閉じの done と、cd の逃げ口(_escapes。中の cd は k に届かない)の終わり
        self.past = -1

    def step(self, j: int) -> None:
        """j 番目のコマンドを通る。"""
        self._rejoin(j)
        if j <= self.past:
            return
        if self._next_pass(j):
            self.passed += self.places
        flow = self.flow
        if j not in flow._cds:
            return
        loop = flow._closed(j, self.k, self.within) if flow.lay else None
        if loop is None:
            self._cd(j)
        else:
            self.places, self.past = flow._through(loop, self.places, self.k), flow._inside(loop)[-1]

    def result(self) -> list[str | None]:
        """k に来る場所の列。"""
        # then・do を飛ばした場所は、k が then・do の後ろなら k に来る(k が then・do の中なら、cd が移れたときにだけ走る)
        passed = self.passed + [p for r, p in self.stays if r <= self.k]
        return _shallow(list(dict.fromkeys(self.places + passed))) if passed else self.places

    def _rejoin(self, j: int) -> None:
        """then・do を飛ばした場所のうち、j 番目までに then・do の後ろへ来た物を places に合わせる。"""
        if self.stays and j >= self.stays[0][0]:
            self.places = _shallow(list(dict.fromkeys(self.places + [p for r, p in self.stays if r <= j])))
            self.stays = [(r, p) for r, p in self.stays if r > j]

    def _next_pass(self, j: int) -> bool:
        """j 番目が、たどっている繰り返し within の continue で、k が次の回の頭か(そこまでの場所のまま回の頭に来る。_heads)。"""
        flow, within = self.flow, self.within
        return (within is not None and flow.lay[j][3] == "continue" and flow.cmds[j].args[1:] in ([], ["1"])
                and self.k == flow._inside(within)[-1] and flow._loop_of(j) == within)

    def _cd(self, j: int) -> None:
        """j 番目の cd を通る。k に届かない cd は場所を変えない。"""
        reach, surely, via, out = self.flow._flow_at(j, self.k)
        if not reach:
            return
        self.past = max(self.past, out)
        if via:
            self.passed += self.places   # cd が落ちると、continue・break で後ろの cd を飛ばして k に来る(_skips_pass)
        surely, end = self._skip_end(j, surely)
        if end is not None:
            self.stays = sorted(self.stays + [(end, p) for p in self.places], key=lambda e: e[0])
        alone = surely or end is not None   # 落ちた側の場所は stays で then・do を飛ばす
        self.places = self.flow._cd_places(j, self.flow.cmds[j], self.places, alone)

    def _skip_end(self, j: int, surely: bool) -> tuple[bool, int | None]:
        """届く j 番目の cd の (必ず走ったか, 落ちた側の場所が飛ばす所の後ろのコマンドの番号か None)。飛ばす所は、条件の cd の
        then・do(_then_end)か、まとめて走る組(_unit_end)。入らなかった側の場所を回した区画の道は、ここで entered に足す。"""
        end = None if surely else self.flow._then_end(j)
        if end is not None:
            path = self.flow.lay[j][0]
            self.entered.add(path[:-1] + ((path[-1][0], path[-1][1] + 1, False),))
        elif not surely:
            end, key = self.flow._unit_end(j)
            if key in self.entered:
                return True, None   # 区画に入った側の場所だけが来る: 区画のじかの cd は必ず走る
            if key is not None:
                self.entered.add(key)
        return surely, end


def _cd_operands(rest: list[str]) -> list[str]:
    """cd の後ろの語 rest から、旗(-P・-L・-e・-@ とその束ね)と、旗の終わりの -- を越えた残り。"""
    while rest[:1] and rest[0] in ("-P", "-L", "-e", "-@", "-Pe", "-eP"):
        rest = rest[1:]
    if rest[:1] == ["--"]:
        rest = rest[1:]
    return rest


def _joined(base: str | None, dest: str | None) -> str | None:
    """base から見た dest の絶対パス。dest が解けない(None)・~ で始まる・相対なのに base が決まらないなら None。"""
    if dest is None or os.path.isabs(dest):
        return dest
    if dest.startswith("~") or not base or not os.path.isabs(base):
        return None
    return os.path.normpath(os.path.join(base, dest))


def scope_class(cr: types.ModuleType) -> type[ScopeFlow]:
    """coldread の BodyFiles に ScopeFlow を足した Scope の型。cr は読み込んだ coldread-gate.py(gate_shell.load_coldread の答え)。"""
    scope: type[ScopeFlow] = type("Scope", (ScopeFlow, cr.BodyFiles), {"_cr": cr})
    return scope
