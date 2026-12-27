"""coldread-gate.py の部品: 1 つのコマンド文字列の中で、gh が読む本文ファイルと変数を静的に解く(BodyFiles)。
本文ファイルを同じコマンドの中で書く物の見分けは coldread_bodywriters の FileWriters に在る。"""
from __future__ import annotations

import os
import re
from collections.abc import Sequence

from coldread_shell import HELD_DOLLAR, LIVE_DOLLAR, Simple
from coldread_heads import command_start, ENV_PREFIX_RE, moves_dir
from coldread_bodywriters import FileWriters
from coldread_bodyenv import (
    _APPEND_RE, changes_dir, CONDITIONAL_WORDS, defines_function, _dollar_names, native_path, REASSIGN_CMDS, _RUNS_BEFORE, SHARED_ENV, _VAR_REF_RE,
)


def _plain_assigns(c: Simple) -> list[tuple[str, str]]:
    """単純コマンド c がただの代入だけ(`A=x B=y`・`export A=x`。リダイレクトも無い)なら、その (名前, 値) の並び。でなければ空。"""
    args = c.args[1:] if c.args[:1] == ["export"] else c.args
    if c.redirects or not all(ENV_PREFIX_RE.match(a) for a in args):
        return []
    return [(name, value) for name, _, value in (a.partition("=") for a in args)]


class BodyFiles(FileWriters):
    """1 つのコマンド文字列の中で、k 番目の単純コマンド(gh)が読む本文ファイルと変数を静的に解く。

    解くのは、前のコマンドが必ず走って効果が gh まで届くと字面で言えるときだけ。言えなければ None(止める側)。
    """

    def __init__(self, cmds: list[Simple], cwd: str | None, heredoc_bodies: list[str], norm: str, tokens: Sequence[str] = (),
                 hidden: Sequence[tuple[list[str], list[tuple[str, str]]]] = (), blind: bool = False) -> None:
        self.cmds, self.heredocs, self.norm = cmds, heredoc_bodies, norm
        # hidden は二重引用の中の置換で走るコマンドの (引数列, リダイレクト)。blind は置換の中を読むときで、外のコマンドの
        # cd・代入・書き込みが見えないので、ファイルもフックの環境の値も読まない
        self.hidden, self.blind = hidden, blind
        # if・case・繰り返しの中のコマンドは、区切りが ; でも走るとは限らない(予約語は単純コマンドから落ちるので、語の列で見る)
        self.conditional = any(t in CONDITIONAL_WORDS for t in tokens)
        self._branchy = self.conditional   # 探しのゲート(search-gate.py の Scope)は conditional を落とすので、cwd_here 用に別に持つ
        self.cwd = cwd if cwd and os.path.isabs(cwd) else None
        self.k, self.moved = 0, False
        self._assigned: dict[str, tuple[str, int] | None] | None = None
        self._sq: tuple[set[str], set[str]] | tuple[()] | None = None
        # 繰り返し・関数の中では、gh の後に書いたコマンドも次の gh の前に走る。繰り返しは閉じの `done` か頭の `for`・`select`
        # (本体を `{ }` で書く `for x in a b; { …; }` も)で、関数は本体の形(`{ }`・`( )`・`if`)に依らず定義で見る(前は閉じの `done`・`}`
        # だけを見て、`f() ( gh …; ); cd /x && f` の gh の本文ファイルを cd の前の場所で読み、関数でも繰り返しでもない `{ gh …; cd /x; } | tee
        # log` の gh の本文ファイルと宛先を決まらない物として止めていた)
        self.looped = any(c.args[:1] in (["done"], ["for"], ["select"]) for c in cmds) or defines_function(cmds)

    def at(self, k: int, prefix: list[str]) -> BodyFiles:
        """k 番目の gh 呼び出しを見る。prefix は gh より前の語(env -C・sudo -D・--chdir・find -execdir などは cwd を変える。moves_dir)。"""
        self.k = k
        self.moved = any(moves_dir(t) for t in prefix)
        return self

    def _flows(self, j: int, k: int | None = None) -> bool:
        """j 番目のコマンド(変数の代入)が必ず走り、その値が k 番目(既定は gh)まで届くか。

        届かないのは: 条件・繰り返しの中・`|| B=x`(走らないことがある)・`B=x |`・`B=x &`(別のプロセスで代入される)・
        `( B=x ); gh`(サブシェルが先に閉じる)。`a && B=x` は、そこから gh まで && だけで続くときだけ(B=x が走らなければ
        gh も走らない)。間に在るほかのコマンドのパイプや `$( … )` は、親のシェルの変数を変えないので見ない。
        """
        k = self.k if k is None else k
        if not (j < k) or self.conditional or not self._between(j, k, None, below_ok=False):
            return False
        d = self.cmds[j].depth
        if any(op in ("|", "&") and dep == d for op, dep in self.cmds[j + 1].ops):
            return False
        if self._runs(j, ()):
            return True
        return self._runs(j, ("&&",)) and self._between(j, k, ("&&",), below_ok=False)

    def _runs(self, j: int, also: tuple[str, ...]) -> bool:
        """j 番目のコマンドが前の成否に関わらず走るか(直前の区切りのうち括弧でないものが ; 改行 か also だけ)。"""
        return all(op in _RUNS_BEFORE + also for op, _ in self.cmds[j].ops if op not in "()")

    def _between(self, j: int, k: int, allowed: tuple[str, ...] | None, below_ok: bool) -> bool:
        """j の後から k までの区切りのうち、j の深さ以下に現れた演算子がどれも allowed か(None なら演算子は問わない)。

        j より深いところ(後の `$( … )` の中)の演算子は、j の効果(代入・cd・書き込み)の届き方に関わらないので見ない。
        below_ok が偽なら、j を囲むサブシェルが k より前に閉じる(深さが j より浅くなる)ことも許さない
        (`( S=x ); gh` の S は gh に届かない)。ファイルへの書き込みは届くので、書き手の順を見るときは真にする。
        """
        d = self.cmds[j].depth
        if not all(self._op_ok(m, d, allowed, below_ok) for m in range(j + 1, k + 1)):
            return False
        return below_ok or self.cmds[k].depth >= d

    def _op_ok(self, m: int, d: int, allowed: tuple[str, ...] | None, below_ok: bool) -> bool:
        """m 番目のコマンドの前の区切りが、深さ d のコマンドの効果を通すか(_between の 1 本ぶん)。"""
        for op, dep in self.cmds[m].ops:
            if op in "()":
                if not below_ok and op == ")" and dep < d:
                    return False
                continue
            if allowed is not None and dep <= d and op not in allowed:
                return False
        return True

    def _reach(self, j: int, allowed: tuple[str, ...]) -> int:
        """_between(j, m, allowed, below_ok=True) が真になる m の上の端(この番号より前の m だけが真)。

        below_ok が真なら、_between は m までの区切りがどれも _op_ok かだけで決まり、m を伸ばすと一度偽になった後は
        真に戻らない。なので j の後ろを 1 度だけ走って端を求められる(前は書き手の候補ごとに _between を打ち、
        `find . -exec true \\; …` を 7000 回連ねた 98054 字の find で CPU 6〜10 秒かかった。tests/coldread_rules_words.py の every_find_exec_gh_is_a_call)。
        """
        d = self.cmds[j].depth
        m = j + 1
        while m < len(self.cmds) and self._op_ok(m, d, allowed, True):
            m += 1
        return m

    def assigned(self) -> dict[str, tuple[str, int] | None]:
        """変数名 → (値, 位置)。値が 1 つに決まらない名前は None(代入せずに入れ直すだけの名前も None で載せ、eval などで
        どの名前でも入れ直しうれば "*" を載せる)。

        決まらないのは: 2 度代入された・`+=` で書き足された・read・printf -v・declare・local・mapfile・for・unset などで
        入れ直されうる(`B=x; read -r B < f` の B は f の中身)。
        """
        if self._assigned is None:
            table: dict[str, tuple[str, int]] = {}
            spoiled: set[str] = set()
            for j, c in enumerate(self.cmds):
                spoiled |= self._reassigned(c)
                for name, value in _plain_assigns(c):
                    if name in table:
                        spoiled.add(name)
                    table[name] = (value, j)
            self._assigned = {n: (None if n in spoiled or "*" in spoiled else v) for n, v in table.items()}
            self._assigned.update((n, None) for n in spoiled if n not in table)
        return self._assigned

    def _reassigned(self, c: Simple) -> set[str]:
        """単純コマンド c が、ただの代入でない形で入れ直しうる名前の集まり。どの名前でも入れ直しうれば "*" も入れる。"""
        names = {m.group(1) for m in map(_APPEND_RE.match, c.args) if m}
        head = c.args[0] if c.args else None
        if head in ("eval", "source", "."):
            names.update(a.split("=", 1)[0] for cc in self.cmds for a in cc.args)
            names.add("*")
        if head in REASSIGN_CMDS:
            names.update(a.split("=", 1)[0] for a in c.args[1:])
        return names

    def inherited(self, name: str) -> str | None:
        """コマンドの中で代入も入れ直しもしない SHARED_ENV の名前の、フックの環境の値(絶対パスのときだけ)。ほかは None。

        assigned() が拾わない入れ直し(`N=x 2>/dev/null`・`export -- N=x`・`declare -n R=N`・`read HO\\ME` のように引用で
        割った名前)も逃さないよう、次のどれかなら解かない: 名前が $ の参照の外に 1 度でも出る・`\\$` が在る(シェルは $ を
        字のまま渡す)・eval・source の類が在る・入れ直すコマンド(printf は -v のときだけ)の名前の側に変数が在る。
        前置(env など)と `command`・`builtin` の後ろのコマンド名で見る。値が空白を持てば、引用の無い $名前 は割れるので解かない。
        """
        value = os.environ.get(name) if name in SHARED_ENV and not self.blind else None
        table = self.assigned()
        if (not value or not os.path.isabs(value) or any(ch in value for ch in "$`\"' \t\n") or name in table
                or "*" in table or "\\$" in self.norm
                or re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % name, _VAR_REF_RE.sub("", self.norm))):
            return None
        for c in self.cmds:
            words = c.args[command_start(c.args):]
            if words[:1] in (["eval"], ["source"], ["."]):
                return None
            if words[:1] == ["export"] or (words and words[0] in REASSIGN_CMDS
                                           and (words[0] != "printf" or any(a.startswith("-v") for a in words))):
                if any(ch in a.split("=", 1)[0] for a in words[1:] for ch in "$`"):
                    return None
        return value

    def var(self, value: str, marked: str | None = None) -> str | None:
        """$名前・${名前} を同じコマンドの中の代入で置き換えた値。解けなければ None。

        単一引用の中(と \\$ の後)の $名前 は字のまま残す。語の印(marked。mark_words の Word.marked)が有れば、印の無い $ を
        字のままと見て退け、印の付いた(展開される)$名前 だけを解く。印が無ければ語の側では引用が落ちていて '$S' と "$S" を
        見分けられないので、名前で見分ける: コマンドの中で字のままの所にだけ在る名前は字のまま、展開される所にも在る名前は解かない。
        前は単一引用の中に $ が 1 つでも在れば全部の変数を解かず、`D=/; find "$D" -name 'x$'` の起点を読めずに通していた
        (探す範囲のゲートも同じ口)。
        """
        if "$" not in value:
            return value
        if marked is not None and len(marked) == len(value) and HELD_DOLLAR not in value:
            held = "".join(HELD_DOLLAR if c == "$" and m != LIVE_DOLLAR else c for c, m in zip(value, marked))
            if "$" not in held:
                return value   # 語の中の $ は全部字のまま(単一引用の中・\\$ の後)
            got = self._var(held, True)
            return None if got is None else got.replace(HELD_DOLLAR, "$")
        return self._var(value, False)

    def _var(self, value: str, live_here: bool) -> str | None:
        """var の本体。live_here なら value に残る $名前 は全部展開される所(語の印で確かめた)で、字のままの名前と見ない。"""
        if self._sq is None:
            self._sq = _dollar_names(self.norm) or ()
        if not self._sq:
            return None   # $ の後に引用・\\ が続き、字のままの $名前 を作りうる('$'S・"$"S)
        literal, live = self._sq
        subst = _VarSubst(self, literal, live, self.assigned(), live_here)
        out = _VAR_REF_RE.sub(subst.sub, value)
        if subst.failed or "$" in out:
            return None
        return re.sub(r"\0(\d+)\0", lambda m: subst.kept[int(m.group(1))], out) if subst.kept else out

    def cwd_here(self, k: int | None = None) -> str | None:
        """k 番目(既定は gh)のコマンドが走る cwd。決まらなければ None。

        cwd を変えるコマンド(changes_dir。cd・pushd・popd を語のどこかに持つもの・引数の字に cd を持つ eval など)が前に在れば、
        `cd <絶対パス>` が必ず走り、そこから k まで CD_BETWEEN(既定は && だけ)で続く形でだけ、その先を cwd と見る。
        k より前に閉じたサブシェル・置換の中の cd は、k の走る場所を変えないので見ない(_closed_before)。
        繰り返し・関数の在るコマンド(looped)では、k より後ろに書いた cd も次の回・関数を呼ぶ前に走りうるので、在れば決まらない物と
        見る(前は前のコマンドだけを見て、`for d in /a /evil; do gh pr comment 1 -b hi; cd $d; done` の 2 回目の gh の場所と、
        `f() { gh …; }; cd /x && f` の gh の本文ファイルを、cd の前の場所で読んでいた)。
        """
        k = self.k if k is None else k
        if self.moved:
            return None
        if self.looped and any(changes_dir(c.args) for c in self.cmds[k + 1:]):
            return None
        cwd = self.cwd
        for j in range(k):
            c = self.cmds[j]
            if not changes_dir(c.args) or self._closed_before(j, k):
                continue
            dest = self.cd_dest(c.args[command_start(c.args):])
            dest = native_path(dest) if dest else None
            ok = (dest and os.path.isabs(dest) and not self.conditional and self._runs(j, ("&&",))
                  and self._between(j, k, self.CD_BETWEEN, below_ok=False))
            cwd = dest if ok else None
        return cwd

    CD_BETWEEN = ("&&",)   # cd から k までをつないでよい区切り

    def _closed_before(self, j: int, k: int) -> bool:
        """j 番目のコマンドを囲むサブシェル・置換(`x=$(cd /a && pwd)`・`(cd /a && make)`)が、k より前に閉じるか。閉じれば j の cd は
        k に届かない(前は届き方を読めない cd と見て、`root=$(cd /a && pwd); gh pr comment 1 --body-file x.md` の本文ファイルの
        パスと -R の無い宛先を決まらない物として止めた)。

        case の型の ) も閉じに数えるので、if・case・繰り返しの在るコマンドでは、届き方を読めない cd と見る(止める側に倒す)。引用か
        \\ の後の ( )(`echo ")"`・`--title "feat(x): y"`)は語で、区切りに数えない(tokenize の Operator)。"""
        d = self.cmds[j].depth
        if self._branchy or d <= 0:
            return False
        return any(op == ")" and dep < d for m in range(j + 1, k + 1) for op, dep in self.cmds[m].ops)

    def place_lost(self, k: int | None = None) -> bool:
        """k 番目(既定は gh)が走る場所を、前の cd・-C が読めなくしたか(フックの入力に cwd が無いだけなら False)。"""
        if self.cwd is not None:
            return self.cwd_here(k) is None
        self.cwd = os.sep   # 仮の場所を置き、それでも決まらなければ cd・-C のせい
        try:
            return self.cwd_here(k) is None
        finally:
            self.cwd = None

    def cd_dest(self, args: list[str]) -> str | None:
        """`cd <行き先>` の行き先(変数を解いた字)。cd でないか読めなければ None。"""
        return self.var(args[1]) if args[:1] == ["cd"] and len(args) == 2 else None

    def path(self, value: str, k: int | None = None) -> str | None:
        """本文ファイルの実パス(k 番目のコマンドの cwd で解く)。字のまま決まらなければ None。"""
        if self.blind:
            return None
        v = self.var(value)
        home = self.inherited("HOME") if v and v.startswith("~/") else None
        if v and home:
            # `~/` はシェルが HOME で開く(`$HOME/` と同じ扱い)。`~user/` の形は開かない
            v = os.path.join(home, v[2:])
        if not v or v.startswith("~") or "__HEREDOC" in v or any(ch in v for ch in "*?["):
            return None
        v = native_path(v)
        if not v:
            return None
        if not os.path.isabs(v):
            cwd = self.cwd_here(k)
            if not cwd:
                return None
            v = os.path.join(cwd, v)
        return os.path.realpath(v)


class _VarSubst:
    """BodyFiles._var の 1 回の置き換え。_VAR_REF_RE.sub に渡す手(sub・shared・plain)と、解けなかった所(failed)・字のまま残す所
    (kept)を持つ。files は呼んだ BodyFiles で、代入が届くか(_flows)とフックの環境の値(inherited)をそこから引く。literal と live は
    _dollar_names の 2 つの名前の集まり、table は assigned の代入の表、live_here は _var の同じ名前の引数。"""

    def __init__(self, files: BodyFiles, literal: set[str], live: set[str], table: dict[str, tuple[str, int] | None], live_here: bool) -> None:
        self.files, self.literal, self.live, self.table, self.live_here = files, literal, live, table, live_here
        self.failed: list[str] = []
        self.kept: list[str] = []

    def plain(self, m: re.Match[str]) -> str:
        """字のままの所にだけ在る名前は印に替えて残す(最後に戻す)。両方に在る名前は解かない。"""
        if (m.group(1) or m.group(2)) in self.live:
            self.failed.append(m.group(0))
            return ""
        self.kept.append(m.group(0))
        return "\0%d\0" % (len(self.kept) - 1)

    def shared(self, m: re.Match[str], top: bool = False) -> str:
        """コマンドの中で代入していない名前を、フックの環境の値(inherited)で解く。top でなければ、字のままの所に在る名前は plain に渡す。"""
        if (m.group(1) or m.group(2)) in self.literal and not top:
            return self.plain(m)
        got = self.files.inherited(m.group(1) or m.group(2))
        if got is None:
            self.failed.append(m.group(0))
        return got or ""

    def sub(self, m: re.Match[str]) -> str:
        """$名前・${名前} 1 つの置き換え。同じコマンドの中の代入が gh まで届けばその右辺で、無ければ shared で解く。"""
        name = m.group(1) or m.group(2)
        if name in self.literal and not self.live_here:
            return self.plain(m)
        if name not in self.table:
            return self.shared(m, self.live_here)
        entry = self.table[name]
        if not entry or not self.files._flows(entry[1]) or "`" in entry[0]:
            self.failed.append(m.group(0))
            return ""
        return _VAR_REF_RE.sub(self.shared, entry[0])   # F=$CLAUDE_JOB_DIR/tmp/a.md の右辺も、フックの環境の値でだけ解く
