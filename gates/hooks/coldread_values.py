"""coldread-gate.py の部品: 本文の旗の値の読み。値を本文候補か検査できない本文の説明に積む口(BodySink)と、gh api の JSON・graphql の本文の取り出し。"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, List, Literal, NamedTuple, Protocol, Tuple, Union

from coldread_common import assert_never
from coldread_lex import ANSI_C_MARK, BodyKind, Expands, HEREDOC_MARK, HEREDOC_MARK_RE
from coldread_shell import LIVE_DOLLAR, LIVE_TICK, Word

Live = Union[bool, List[str]]          # 展開される置換が在るか。並びなら、その頭の字(coldread_subst の live_substitutions)
Judged = Tuple[List[str], List[str]]   # (本文候補, 検査できない本文の説明)

VAR_RE = re.compile(r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?\Z")


def own_heredocs(args: list[str], heredoc_bodies: list[str]) -> list[str]:
    """この単純コマンドに付いたヒアドキュメント本文だけを返す。"""
    marked = {int(a[len("__HEREDOC"):-2]) for a in args if HEREDOC_MARK_RE.fullmatch(a)}
    return [heredoc_bodies[i] for i in sorted(marked) if i < len(heredoc_bodies) and HEREDOC_MARK % i in args]


def word_tail(tok: str, start: int) -> Word:
    """語の start から後ろ(-f の key= の後・--body= の後)。語に印が有れば、印も同じ所で切って付ける。"""
    w = Word(tok[start:])
    marked = getattr(tok, "marked", None)
    if marked is not None:
        w.marked = marked[start:]
    return w


FileFail = Literal["path", "writer", "notreg", "large", "utf8", "unreadable", "expand", "noctx"]
# 本文ファイルを読まなかった理由(Unread の why)ごとの説明。直し方が違うので語を分ける。理由を足したら、実際に止まる例を
# tests/coldread-table-case.py の BLOCKED_CASES に足すまで赤い
FILE_FAILED: dict[FileFail, str] = {
    "path": "本文ファイルのパスが決まらない",
    "writer": "本文ファイルを同じコマンドの中で書き換えうる",
    "notreg": "本文ファイルが通常のファイルでない",
    "large": "本文ファイルが上限より大きい",
    "utf8": "本文ファイルが UTF-8 でない",
    "unreadable": "本文ファイルを読めない",
    "expand": "区切りを引用しないヒアドキュメントの展開",
    "noctx": "実ファイル指定",   # ctx の無い呼び手(destgate)
}


class Unread(NamedTuple):
    """本文ファイルを読まなかった。読めた中身(str)と別の型にして、理由を本文と取り違えないようにする。"""
    why: FileFail


class BadJson(NamedTuple):
    """--input の JSON から本文を取り出せない。json は JSON として読めない、pos は本文の位置の外に長い文字列が在る。"""
    why: Literal["json", "pos"]


class BodyReader(Protocol):
    """BodySink の ctx(coldread_bodyfiles の BodyFiles)のうち、使う口。"""

    def read(self, value: str) -> str | Unread: ...

    def var(self, value: str, marked: str | None = None) -> str | None: ...


class BodySink:
    """本文旗の値を判定して積む口。積んだ物は candidates(読ませる本文候補)と blocked(検査できない本文の説明)。

    gh の引数列(classify)と works-dispatch の送るコマンド(classify_dispatch)が同じ口で積む——ファイル・変数・
    標準入力の倒れ方を 2 か所に書くと、片方だけ外れる。引数の意味は classify と同じ。
    """

    def __init__(self, heredoc_bodies: list[str], live_substitution: Live, ctx: BodyReader | None, live_variable: bool) -> None:
        self.heredoc_bodies, self.live_substitution, self.ctx, self.live_variable = (
            heredoc_bodies, live_substitution, ctx, live_variable)
        self.candidates: list[str] = []
        self.blocked: list[str] = []
        # live_substitution は真偽か、展開される置換の頭の並び(live_substitutions)。並びなら、値の途中の置換も見分ける
        self.heads = live_substitution if isinstance(live_substitution, list) else []

    def _file_failed(self, why: FileFail) -> None:
        """本文ファイルを読まなかった理由を blocked へ積む。"""
        self.blocked.append(FILE_FAILED[why])

    def _read_file(self, value: str) -> str | None:
        """本文ファイルの中身。読めなければ理由を blocked へ積んで None。"""
        got = self.ctx.read(value) if self.ctx else Unread("noctx")
        if isinstance(got, Unread):
            self._file_failed(got.why)
            return None
        return got

    def add(self, kind: BodyKind, value: str) -> None:
        """本文旗 1 つ分を判定し、candidates(読ませる)か blocked(止める)へ必ず積む。

        積まないのは「本文でないと確かめた」ときだけで、それは not_body で明示する。
        main() は候補も blocked も無い状態を「投稿でない」と読んで allow するので、
        積み忘れは取り損ねを黙って素通しにする——`--input -` でヒアドキュメントを
        取り損ねた投稿が実際にこの形で allow に落ちていた(回帰テストは tests/py/test_coldread_commands.py)。
        """
        candidates, blocked = self.candidates, self.blocked
        mark = len(candidates) + len(blocked)
        not_body = False
        if ANSI_C_MARK in value:
            # $'…' の中身を開けなかった(\c・UTF-8 にならない字。shield_heredocs の _ansi_c)。字のままでは出る本文と違う
            blocked.append("$'…' の引用を読めない")
        else:
            not_body = self._add_kind(kind, value)
        if not not_body and len(candidates) + len(blocked) == mark:
            # 引き金は 2 つ: 表に知らない種別が足された・分岐が倒れ先を書き忘れた。
            blocked.append("本文旗の値を判定できない")

    def _add_kind(self, kind: BodyKind, value: str) -> bool:
        """種別ごとの判定。本文でないと確かめたら真。種別を足して分岐を書き忘れると、返す値の無い道が残るので mypy が止める
        (coldread_common の assert_never を使わないのは、走ったときに例外にせず、add が「判定できない」で止めるため)。"""
        if kind == "json":
            return self._add_json(value)
        if kind == "text":
            self._add_text(value)
            return False
        if kind == "file":
            self._add_file(value)
            return False

    def _add_json(self, value: str) -> bool:
        """gh api --input の値。本文らしい長さの文字列を持たない JSON だった(本文でないと確かめた)なら真。"""
        candidates, blocked = self.candidates, self.blocked
        not_body = False
        # gh api --input の中身は本文とは限らない(secrets の暗号値・設定の JSON 等)。
        # 本文の位置(.body と review の comments[].body)の中身だけを読ませる。
        for raw in self._json_inputs(value):
            got = json_bodies(raw)
            if got is None:
                not_body = True  # 本文らしい長さの文字列を持たない JSON
            elif isinstance(got, str):
                candidates.append(got)
            elif got.why == "json":
                blocked.append("JSON として読めない --input")
            elif got.why == "pos":
                # 本文の位置の外に長い文字列がある。投稿本文なのか設定値なのか
                # 判らないので、読み役へ送らず「検査できない」として止める。
                blocked.append("JSON の本文の位置を特定できない")
            else:
                assert_never(got.why)
        return not_body

    def _json_inputs(self, value: str) -> list[str]:
        """--input の値 value が指す JSON の字の並び。読めなければ理由を blocked へ積んで []。"""
        blocked = self.blocked
        if value not in ("-", ""):
            text = self._read_file(value)
            return [] if text is None else [text]
        if any(isinstance(b, Expands) for b in self.heredoc_bodies):
            self._file_failed("expand")
            return []
        if not self.heredoc_bodies:
            # パイプ・別プロセスからの stdin と、ヒアドキュメントを取り損ねた形は
            # ここでは区別できない。兄弟の file 分岐と同じ向きに倒す。
            blocked.append("別プロセスからの stdin 渡し")
        return self.heredoc_bodies

    def _add_text(self, value: str) -> None:
        """本文の字を直に渡す旗(--body など)の値。"""
        # 変数・コマンド置換は実行時まで中身が無い。変数だけは、同じコマンドの中の代入から
        # 静的に解けるなら読む(ctx.var)。解けなければ検査できない。
        # 引用されていない $(...) や `...` は shlex が演算子で割るので、値が "$" や
        # "`cat" のような断片になって届く。断片かどうかは形だけでは決まらない
        # (単一引用の中の ``` や $ は普通の文字)ので、生の文字列側の判定と併せて見る。
        # 本文の一部だけが変数の形("See: $B")も同じ——字のまま読ませると、実際に出る本文と違う。
        # 語の印(mark_words)が有れば、値の語の中で展開される $・` だけを見る。単一引用の中の $( や ` は字で、
        # ほかの語の置換の頭とも、ほかの語の同じ名前の変数とも関わらない。印が無ければコマンド全体で見る(止める側)。
        candidates, blocked = self.candidates, self.blocked
        marked = getattr(value, "marked", None)
        if marked is not None:
            looks_sub = (value == "" or LIVE_TICK in marked or LIVE_DOLLAR + "(" in marked
                         or marked.endswith(LIVE_DOLLAR))
        else:
            looks_sub = (value in ("$", "") or value.endswith("$")
                         or value.startswith("`") or value.startswith("$(")
                         or any(h in value for h in self.heads))
        # 置換の形を変数より先に見る。変数を解けた値でも、同じ語の置換(`--body "Fixed `cat f` in $HOME"`)は実行時に中身が替わる
        if self.live_substitution and looks_sub:
            blocked.append("変数・コマンド置換渡し")
        elif "$" in value and (self.live_variable or VAR_RE.match(value)):
            got = self.ctx.var(value, marked) if self.ctx else None
            if got is None:
                blocked.append("変数・コマンド置換渡し")
            else:
                candidates.append(got)
        else:
            candidates.append(value)

    def _add_file(self, value: str) -> None:
        """本文をファイルで渡す旗(--body-file など)の値。- と @- は標準入力(ヒアドキュメント)。"""
        candidates, blocked = self.candidates, self.blocked
        if value in ("-", "@-"):
            if any(isinstance(b, Expands) for b in self.heredoc_bodies):
                self._file_failed("expand")
            elif self.heredoc_bodies:
                candidates.extend(self.heredoc_bodies)
            else:
                blocked.append("別プロセスからの stdin 渡し")
        else:
            text = self._read_file(value)
            if text is not None:
                candidates.append(text)

    def field(self, typed: bool, value: str) -> str | None:
        """gh api の -f(typed が偽)・-F のフィールドの値 1 つを、本文の旗と同じ決まりで読む。graphql の query と、mutation の
        本文の変数に使う。読めれば中身、読めなければ None(理由は blocked へ積む)。-F の @名前 はファイル、@- は標準入力。

        前は値を字のまま使い、`-f b="$(cat f)"`・`-f b="$B"`・`-F b=@- <<EOF` の本文を字のまま読ませ、query が変数・置換・
        @- のときは mutation でないと見て通していた。"""
        candidates = self.candidates
        mark, before = len(candidates), len(self.blocked)
        if typed and value.startswith("@"):
            self.add("file", "@-" if value == "@-" else value[1:])
        else:
            self.add("text", value)
        got = candidates[mark:]
        del candidates[mark:]
        return None if len(self.blocked) > before else "\n".join(got)


# graphql の mutation で本文を運ぶフィールド。`$body:`(変数の宣言)はフィールドではないので、直前の $ と語の字を除く
GQL_BODY_FIELD_RE = re.compile(r"""(?<![\w$])(?:body|readme)\s*:\s*""")

GQL_STRING_RE = re.compile(r'"""(.*?)"""|"((?:[^"\\]|\\.)*)"|\$([A-Za-z_]\w*)', re.S)


def _gql_literal(v: re.Match[str]) -> str:
    """GQL_STRING_RE が当たった字の列(ブロック文字列か文字列)の中身。"""
    if v.group(1) is not None:
        return v.group(1)
    try:
        got: str = json.loads('"%s"' % v.group(2))
    except ValueError:
        return str(v.group(2))
    return got


def graphql_bodies(query: str, fields: dict[str, tuple[bool, str]], field: Callable[[bool, str], str | None]) -> list[str] | None:
    """mutation の本文のフィールドの値の列。値が決まらないフィールドが 1 つでも在れば None(止める)。

    値はブロック文字列・文字列・変数($名前 は -f/-F の同じ名前のフィールド)。変数として使われなかった
    body・…[body] のフィールド(input[body]= のように入れ物ごと渡す形)も本文として読む。フィールドの値は
    field(BodySink.field。型付きか, 値)で、本文の旗と同じ決まりで読む。
    """
    texts: list[str | None] = []
    used: set[str | None] = set()
    for m in GQL_BODY_FIELD_RE.finditer(query):
        v = GQL_STRING_RE.match(query, m.end())
        name = v.group(3) if v else None
        if v is None or (name is not None and name not in fields):
            return None   # 入れ物の変数・列挙など、文字列でない値か、値の渡されていない変数
        used.add(name)
        texts.append(_gql_literal(v) if name is None else field(*fields[name]))
    texts += [field(*value) for key, value in fields.items()
              if key not in used and (key == "body" or key.endswith("[body]"))]
    found = [t for t in texts if t is not None]
    return None if len(found) < len(texts) else found


def json_bodies(raw: str) -> str | BadJson | None:
    """--input の JSON の本文。本文を持たないと確かめたら None、取り出せなければ BadJson。

    本文の位置は .body と、review の行コメント comments[].body。.body だけを見ていた頃は、行コメントが
    読まれずに出ていた(27 件。.body が空の review も在った)。読ませるのは 1 本にまとめた全部——
    最長の 1 本だけを読ませる決まり(main)で行コメントが落ちないように。位置の外に長い文字列が残れば、
    本文なのか設定値なのか判らないので止める。
    """
    try:
        obj = json.loads(raw)
    except ValueError:
        return BadJson("json")
    texts: list[str] = []
    rest = obj
    if isinstance(obj, dict):
        rest = _pop_bodies(obj, texts)
    if json_has_long_text(rest):
        return BadJson("pos")
    if not texts:
        return None
    return "\n\n".join(t for t in texts if t.strip())


def _pop_bodies(obj: dict[str, Any], texts: list[str]) -> dict[str, Any]:
    """JSON の物 obj の本文の位置(.body と comments[].body)の文字列を texts に足し、それを抜いた残り(写し。obj は変えない)を返す。"""
    rest = dict(obj)
    body = rest.pop("body", None)
    if isinstance(body, str):
        texts.append(body)
    elif body is not None:
        rest["body"] = body
    comments = rest.pop("comments", None)
    if isinstance(comments, list):
        left = []
        for c in comments:
            if isinstance(c, dict) and isinstance(c.get("body"), str):
                c = dict(c)
                texts.append("[行コメント: %s]\n%s" % (c.get("path") or "?", c.pop("body")))
            left.append(c)
        rest["comments"] = left
    elif comments is not None:
        rest["comments"] = comments
    return rest


def json_has_long_text(obj: object, limit: int = 200) -> bool:
    """JSON のどこかに本文らしい長さの文字列があるか(位置は問わない)。"""
    if isinstance(obj, str):
        return len(obj.strip()) >= limit
    if isinstance(obj, dict):
        return any(json_has_long_text(v, limit) for v in obj.values())
    if isinstance(obj, list):
        return any(json_has_long_text(v, limit) for v in obj)
    return False
