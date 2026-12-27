"""coldread-gate.py の部品: 本文ファイルを同じコマンドの中で書く物の見分けと、本文ファイルの読み(BodyFiles の mixin の FileWriters)。"""
from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Literal, TYPE_CHECKING, Union

from coldread_lex import Expands
from coldread_shell import _SEQUENTIAL, Simple
from coldread_heads import command_start, ENV_PREFIX_RE
from coldread_values import own_heredocs, Unread
from coldread_bodyenv import _dest_unresolved, read_body_file, READ_ONLY_CMDS, REASSIGN_CMDS, _VAR_REF_RE, WRITE_OPS


# 入れ直すコマンドの引数のうち、変数の名前か `名前=値`・`名前+=値` の語
_NAME_WORD_RE = re.compile(r"([A-Za-z_]\w*)(?:\+?=|$)")

# `${名前:=値}`・`${名前=値}`(無ければ代入する展開)
_DEFAULT_ASSIGN_RE = re.compile(r"\$\{([A-Za-z_]\w*):?=")


# 本文ファイルを書く物: `cat > f <<EOF` 1 本で書くヒアドキュメントの番号か、中身の分からない書き手
_Writer = Union[int, Literal["writer"]]


class FileWriters:
    """BodyFiles の、本文ファイルを同じコマンドの中で書く単純コマンドの見分け(writer)と、本文ファイルの読み(read)。
    self は BodyFiles(cmds・k・var・path・_between・_reach などを持つ)。"""

    cmds: list[Simple]
    heredocs: list[str]
    hidden: Sequence[tuple[list[str], list[tuple[str, str]]]]
    k: int
    conditional: bool
    looped: bool

    if TYPE_CHECKING:   # 実体は BodyFiles に在る。型の検査だけに見せる
        def _runs(self, j: int, also: tuple[str, ...]) -> bool: raise NotImplementedError
        def _between(self, j: int, k: int, allowed: tuple[str, ...] | None, below_ok: bool) -> bool: raise NotImplementedError
        def _reach(self, j: int, allowed: tuple[str, ...]) -> int: raise NotImplementedError
        def var(self, value: str, marked: str | None = None) -> str | None: raise NotImplementedError
        def path(self, value: str, k: int | None = None) -> str | None: raise NotImplementedError

    def _writes_first(self, j: int) -> bool:
        """j 番目のコマンドが、gh が走るなら必ずその前に走り終えるか(ファイルへの書き込みの順だけを見る)。

        区切りは ; && 改行と、サブシェルの括弧(`URL=$(gh …)` の gh も cat の後に走る)まで許す。パイプ・& は同時に走り、
        `||`・条件・繰り返しの中は走らないことがある。`a && cat > f && gh` は && で gh まで続くときだけ。
        """
        if not (j < self.k) or self.conditional:
            return False
        if self._runs(j, ()):
            return self._between(j, self.k, _SEQUENTIAL, below_ok=True)
        return self._runs(j, ("&&",)) and self._between(j, self.k, ("&&",), below_ok=True)

    def _writes_first_or_creates(self, j: int, target: str) -> bool:
        """j 番目の書き込みが、gh が走るまでに済むか、まだ無いファイルを作る物か。まだ無ければ、j が走らない回の gh は
        読むファイルが無くて止まるので、gh が読むのは j の書いた中身だけ(`mkdir -p d && cat > d/f <<EOF` の後に改行で
        続く gh。2026-10-20〜27 に「書き換えうる」で止めた dispatch.py の --deliver に多い形。my_notes のタスク 8cac6e)。
        間の区切りは ; && 改行だけ(パイプ・& は同時に走り、`||` は走らないことがある)で、条件・繰り返しの中は見ない(前の回の
        gh が後の書き込みを読む)。j より前のコマンドは mkdir と読むだけのコマンドに限る(名前を引数に持たずにファイルを書く
        コマンドが先に在ると、j が走らない回に gh がその中身を読む)。それらのコマンドもリダイレクトで書かない(/dev/null は除く)。"""
        if self._writes_first(j):
            return True
        if not (j < self.k) or self.looped or self.conditional or os.path.lexists(target):
            return False
        for c in self.cmds[:j]:
            at = command_start(c.args)
            if at < len(c.args) and os.path.basename(c.args[at]) not in READ_ONLY_CMDS | {"mkdir"}:
                return False
            if any(op in WRITE_OPS and dest != "/dev/null" for op, dest in c.redirects):
                return False   # `echo x > link`: リンクを通して target を書きうる(書き手の照合は名前の末尾だけ)
        return self._between(j, self.k, _SEQUENTIAL, below_ok=True)

    def writer(self, target: str) -> str | None:
        """同じコマンドの中で target を書く単純コマンド。無ければ None、`cat > f <<EOF` 1 本ならその本文、ほかは "writer"。"""
        base = os.path.basename(target)
        named = re.compile(r"(?<![\w.-])%s(?![\w.-])" % re.escape(base))   # 名前を字として持つ所(ヒアドキュメントの本文・置換の中)
        found = self._writers_in_commands(target, base, named) + self._writers_in_substitutions(base, named)
        if not found:
            return None
        first = found[0]
        if len(found) > 1 or not isinstance(first, int):
            return "writer"
        return self.heredocs[first]

    def _writers_in_commands(self, target: str, base: str, named: re.Pattern[str]) -> list[_Writer]:
        """writer の、外から見える単純コマンドの書き手(リダイレクト・引数の名前・ヒアドキュメントの中の名前)。
        `cat > f <<EOF` 1 本で書く物はヒアドキュメントの番号、ほかは "writer" を並べて返す。"""
        found: list[_Writer] = []
        after = self.k if self.looped else self._reach(self.k, _SEQUENTIAL + ("||",))
        for j, c in enumerate(self.cmds):
            if self.k < j < after:
                continue   # gh が終わった後に走るコマンド(`gh … --body-file f && rm f` の後片付け)は gh の読む中身を変えない
            found.extend(self._redirect_writers(j, c, target, base))
            at = command_start(c.args)
            if j != self.k and at < len(c.args) and os.path.basename(c.args[at]) not in READ_ONLY_CMDS:
                found.extend(self._argument_writers(c.args, at, base, named))
        return found

    def _argument_writers(self, args: list[str], at: int, base: str, named: re.Pattern[str]) -> list[_Writer]:
        """_writers_in_commands の、書きうるコマンド(at 番目の語がコマンド名)の引数とヒアドキュメントの書き手。"writer" を並べて返す。"""
        found: list[_Writer] = ["writer" for t in args[1:] if os.path.basename((self.var(t) or t).rstrip("/")) == base]
        # 書き込み先が解けない $ を持つ(`cp /etc/hosts "$F"` の F が外で決まる)と、本文ファイルを書くかを決められない。
        # 前は字のままの "$F" の名前を照合して書き手に数えず、gh の前に書き換わる古いファイルを読んでいた
        if _dest_unresolved(args, at, self.var):
            found.append("writer")
        # 名前をヒアドキュメントの中に持つ書き手(`python3 - <<'EOF'` の中で open(p, 'w'))も数える。数えないと、フックは
        # 書き換える前のファイルを読み、直した後の本文に消した文の指摘を出し続けた(2026-10-29 の PR の本文の更新で 4 回。タスク 6d61ca)。
        # 名前を字として持つだけで数える(読むだけの台本も止める)のは承知の上で、止めても書き換えと投稿を分ければ通る
        if any(named.search(body) for body in own_heredocs(args, self.heredocs)):
            found.append("writer")
        return found

    def _redirect_writers(self, j: int, c: Simple, target: str, base: str) -> list[_Writer]:
        """_writers_in_commands の、j 番目の単純コマンド c のリダイレクトの書き手。`cat > f <<EOF` 1 本で書く物はヒアドキュメントの
        番号、ほかは "writer" を、リダイレクトの順に並べて返す。"""
        found: list[_Writer] = []
        # gh 自身のリダイレクト(`gh … --body-file f > f`)も書き手に数える: シェルが gh より先に f を空にする
        for op, dest in c.redirects:
            if op not in WRITE_OPS:
                continue
            d = self.var(dest)
            if d is None or os.path.basename(d) == base:
                marks = [t for t in c.args[1:] if t.startswith("__HEREDOC")]
                # ヒアドキュメントを本文と見るのは、その cat が必ず gh より先に走るか(`[ -e f ] || cat > f` は走らないことがある)
                # まだ無いファイルを作る物で(_writes_first_or_creates)、書く先が cat の cwd で解いて同じファイルのときだけ
                heredoc = (c.args[:1] == ["cat"] and len(c.args) == 2 and len(marks) == 1 and op in (">", ">|")
                           and d is not None and self.path(dest, j) == target and self._writes_first_or_creates(j, target))
                found.append(int(marks[0][9:-2]) if heredoc else "writer")
        return found

    def _writers_in_substitutions(self, base: str, named: re.Pattern[str]) -> list[_Writer]:
        """writer の、二重引用の中の置換で走るコマンド(self.hidden)の書き手。"writer" を並べて返す。
        `x="$(cp a f)"; gh … --body-file f` のような物で、走る順は読まずに書き手に数える。"""
        inner = self._hidden_names()
        return ["writer" for args, redirects in self.hidden if self._hidden_writes(args, redirects, inner, base, named)]

    def _hidden_names(self) -> set[str]:
        """置換の中(self.hidden)で代入・入れ直しをする変数の名前の集まり。"""
        names: set[str] = set()
        for args, redirects in self.hidden:
            at = command_start(args)
            names.update(t.split("=", 1)[0] for t in args[:at] if ENV_PREFIX_RE.match(t))
            if at < len(args) and args[at] in REASSIGN_CMDS | {"export"}:
                names.update(m.group(1) for m in map(_NAME_WORD_RE.match, args) if m)
            names.update(m.group(1) for t in list(args) + [d for _, d in redirects] for m in _DEFAULT_ASSIGN_RE.finditer(t))
        return names

    def _hidden_target(self, tok: str, inner: set[str]) -> str | None:
        """置換の中の語 tok の指すパス。置換の中の代入(`"$(f=note.md; cp evil $f)"`)は外から見えないので、置換の中で代入した名前
        (inner)を使う語は None(同じファイルかもしれない物)。"""
        if any((m.group(1) or m.group(2)) in inner for m in _VAR_REF_RE.finditer(tok)):
            return None
        return self.var(tok) or tok

    def _hidden_writes(self, args: list[str], redirects: list[tuple[str, str]], inner: set[str], base: str, named: re.Pattern[str]) -> bool:
        """置換の中の単純コマンド 1 件が、本文ファイル(名前 base)を書きうるか。"""
        writes = [self._hidden_target(d, inner) for op, d in redirects if op in WRITE_OPS]
        if any(d is None or os.path.basename(d) in ("", base) or "$" in d for d in writes):
            return True
        at = command_start(args)
        if at >= len(args) or os.path.basename(args[at]) in READ_ONLY_CMDS:
            return False
        targets = (self._hidden_target(t, inner) for t in args[1:])
        return (any(t is None or os.path.basename(t.rstrip("/")) == base for t in targets)
                or _dest_unresolved(args, at, self.var)
                or any(named.search(body) for body in own_heredocs(args, self.heredocs)))

    def read(self, value: str) -> str | Unread:
        """本文ファイルの中身。読めなければ Unread。"""
        target = self.path(value)
        if target is None:
            return Unread("path")
        w = self.writer(target)
        if w == "writer":
            return Unread("writer")
        if isinstance(w, Expands):
            return Unread("expand")
        return read_body_file(target) if w is None else w
