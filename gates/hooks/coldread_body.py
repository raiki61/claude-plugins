"""coldread-gate.py の部品: 本文の取り出し。コマンド文字列を解析し(analyze)、gh と works-dispatch の呼び出しごとの本文候補・止めた理由・
走る場所・取りこぼしの疑いを Analysis にまとめる。置換の中も読む(read_substitutions)。"""
from __future__ import annotations

import os
import re
import typing
from collections.abc import Callable, Iterable, Sequence

from coldread_common import Target
from coldread_lex import BODY_FLAG_RE, Expands
from coldread_normalize import normalize_shell, prepare
from coldread_shell import mark_words, Simple, split_commands, tokenize
from coldread_subst import has_live_variable, live_substitutions, Span, SpanKind, SUB_FILL, substitution_spans
from coldread_classify import classify, classify_dispatch, dispatch_flag, dispatch_mode
from coldread_ghargs import NON_POSTING, subcommand
from coldread_heads import (
    _base, command_start, dispatch_args, DISPATCH_SCRIPT, ENV_PREFIX_RE, FIND_NAMES, find_left_open, FIND_OPEN_WHY, gh_calls,
    GH_WORD_RE, rejoined,
)
from coldread_values import own_heredocs
from coldread_screen import Dest, destination, target_label
from coldread_bodyenv import changes_dir
from coldread_bodyfiles import BodyFiles


class Call(typing.NamedTuple):
    """gh か dispatch.py の呼び出し 1 件。"""
    sub: tuple[str, ...] | None
    args: list[str]
    candidates: list[str]
    blocked: list[str]
    cwd: str | None


class Analysis:
    """コマンド 1 本の解析の結果。calls は gh と works-dispatch の dispatch.py の呼び出しごとの
    (サブコマンド, 引数列, 本文候補, 止めた理由, cwd)。dispatch.py のサブコマンドは dispatch_mode の形(頭が DISPATCH_SUB)。
    cwd はその呼び出しが走る場所(前の cd を読んだもの。決まらなければ None)。why は解析できなかった訳(分かるときだけ。
    無ければ止める文は引用の閉じ忘れなどと書く)。"""

    def __init__(self, parsed: bool, candidates: Iterable[str] = (), blocked: Iterable[str] = (), calls: Iterable[Call] = (),
                 misses: Iterable[tuple[str, str]] = (), why: str | None = None) -> None:
        self.parsed, self.candidates, self.blocked, self.why = parsed, list(candidates), list(blocked), why
        self.calls, self.misses = list(calls), list(misses)
        self.lost: list[bool] = []   # calls と同じ順。前の cd・-C で走る場所が読めなくなった呼び出しは True
        self.runs: list[tuple[list[str], list[tuple[str, str]]]] = []   # 走る単純コマンド (引数列, リダイレクト) の全部(置換の中の物も)。外の BodyFiles が書き手を探す
        # calls と同じ順。その呼び出しの語(Word)の $名前 を、同じコマンドの中の代入で解く関数(解けなければ None)。
        # destgate が投稿先を選ぶ語(`gh pr comment "$u"`)の URL を読むのに使う
        self.resolvers: list[Callable[[str], str | None]] = []

    def run_place(self, body: str, cwd: str | None) -> str | None:
        """body を運んだ gh が走る場所。前の cd・-C で読めなくなったら None(フックの場所 cwd で代えない)。
        cd の無い呼び出しで cwd も無ければ "" (フックの場所)。"""
        for (_, _, cands, _, here), lost in zip(self.calls, self.lost):
            if body in cands:
                return None if lost else (here or cwd or "")
        return cwd or ""

    def call_of(self, body: str | None = None) -> tuple[tuple[str, ...] | None, list[str], str | None]:
        """body を運んだ呼び出し(無ければ止めた呼び出し)の (サブコマンド, 引数列, cwd)。無ければ (None, [], None)。"""
        for sub, args, cands, blk, cwd in self.calls:
            if (body is not None and body in cands) or (body is None and (blk or cands)):
                return sub, args, cwd
        return None, [], None

    def target_of(self, body: str | None = None) -> tuple[Target, Dest | None]:
        """log に残す投稿先と、画面を取る投稿先 (ラベル, dest)。"""
        sub, args, _ = self.call_of(body)
        if sub is None and not args:
            return Target("-"), None
        dest = destination(args, sub) if sub else None
        return target_label(sub, dest), dest


def _head_word(args: list[str]) -> str:
    """misses.log に添える、単純コマンドの先頭の語(環境変数の前置は値を残さないので飛ばす)。"""
    for t in args:
        if not ENV_PREFIX_RE.match(t):
            return re.sub(r"\s", "_", os.path.basename(t))[:40] or "-"
    return "-"


class _Source(typing.NamedTuple):
    """1 つのコマンドの本文の読みが、どの単純コマンドでも同じに使う物。"""
    files: BodyFiles   # 本文ファイルと変数の解き(BodyFiles)
    heredocs: list[str]   # ヒアドキュメントの本文の並び
    live: list[str]    # 展開される $( か ` の頭の字(live_substitutions)
    live_var: bool     # 展開される変数が在るか


def analyze(command: str, cwd: str | None = None, prepared: tuple[str | None, list[str]] | None = None, depth: int = 0) -> Analysis:
    """コマンド文字列を解析する(Analysis)。解析できなければ parsed=False。

    prepared は呼び元が先に通した prepare(command) の結果(渡せば prepare を 2 度回さない)。depth は置換の中を読む入れ子の段。"""
    norm, heredoc_bodies = prepared or prepare(command)
    if norm is None:
        return Analysis(False)
    try:
        cmds, words, inner, shown = _read_text(norm, heredoc_bodies, depth)
    except _Unparsed as unread:
        return Analysis(False, why=unread.why)
    hidden = [run for sub in inner for run in sub.runs]
    cmds = rejoined(cmds)
    files = BodyFiles(cmds, cwd, heredoc_bodies, shown, words, hidden, blind=depth > 0)
    out = Analysis(True)
    out.runs = [(c.args, c.redirects) for c in cmds] + hidden
    source = _Source(files, heredoc_bodies, live_substitutions(shown), has_live_variable(shown))
    for k in range(len(cmds)):
        if not _read_command(out, source, cmds, k):
            # find の式が閉じずに区切りが来て、後ろの gh を -exec の中のつもりで書いたかも決まらない。引用は閉じているので、止める文に訳を書く(前は
            # `find . -exec cat {} && gh …` を「引用が閉じていない等」で止め、どこを直せばよいか分からなかった)
            return Analysis(False, why=FIND_OPEN_WHY)
    _add_inner(out, cmds, inner)
    return out


def _read_command(out: Analysis, source: _Source, cmds: list[Simple], k: int) -> bool:
    """k 番目の単純コマンドの呼び出しを読み、out に積む。find の式が閉じずに後ろに gh が在れば偽。"""
    got = _calls_in(cmds, k)
    if got is None:
        return False
    found, sent = got
    cands, blk, sub = _read_calls(out, source, k, found, sent)
    # 素通しの理由が「投稿でない」なのか「ゲートから漏れた」なのかを後から数える。本文旗の綴りが単純コマンドに
    # 在るのに、その単純コマンドが候補も止めた理由も出さなかったら、解析の取りこぼしの疑いがある。
    if not cands and not blk and sub not in NON_POSTING:
        _note_miss(out, cmds[k], sent)
    return True


def _calls_in(cmds: list[Simple], k: int) -> tuple[list[tuple[list[str], list[str]]], tuple[list[str], list[str]] | None] | None:
    """k 番目の単純コマンドの gh の呼び出し (前の語, 引数列) の並びと、works-dispatch の送るコマンドなら dispatch_args の値
    (でなければ None)。find の式が閉じずに後ろに gh が在れば None。"""
    c = cmds[k]
    at = command_start(c.args, feeders=True, skipped=[])   # gh_calls と同じ所をコマンド名と見る
    if at < len(c.args) and _base(c.args[at]) in FIND_NAMES and find_left_open(cmds, k):
        if any(GH_WORD_RE.search(" ".join(later.args)) for later in cmds[k + 1:]):
            return None
    found = gh_calls(c.args)
    sent = dispatch_args(c.args) if not found else None
    if sent is not None:
        found = [(sent[0], sent[1])]
    return found, sent


def _read_calls(out: Analysis, source: _Source, k: int, found: list[tuple[list[str], list[str]]],
                sent: tuple[list[str], list[str]] | None) -> tuple[list[str], list[str], tuple[str, ...] | None]:
    """k 番目の単純コマンドの呼び出しごとに本文を読み(classify・classify_dispatch)、out に積む。
    → (この単純コマンドの本文候補, 止めた理由, 最後の呼び出しのサブコマンド。呼び出しが無ければ None)。"""
    files = source.files
    cands: list[str] = []
    blk: list[str] = []
    sub: tuple[str, ...] | None = None
    read, sub_of = (classify, subcommand) if sent is None else (classify_dispatch, dispatch_mode)
    for before, args in found:
        # 走る場所(files.at が覚える)は呼び出しごとに変わるので、本文の読みと cwd_here を続けて読む
        here = files.at(k, before)
        got, stop = read(args, source.heredocs, source.live, here, source.live_var)
        sub = sub_of(args)
        run = here.cwd_here()
        out.calls.append(Call(sub, args, got, stop, run))
        out.lost.append(run is None and files.place_lost())
        # 解くのは destgate が後で呼ぶときで、files.at は呼び出しごとに k を替えるので、この呼び出しの k と前の語を留めて
        # 呼ぶたびに置き直す(前は here を留めただけで、最後の gh の k で代入の届き方を見ていた。`u=…; gh pr comment "$u" …; gh pr
        # checks 1` の $u を後ろの gh には届かないと見て解かず、走る場所の repo を宛先にして通した)
        out.resolvers.append(_resolver(files, k, before))
        out.candidates.extend(got)
        out.blocked.extend(stop)
        cands, blk = cands + got, blk + stop
    return cands, blk, sub


def _resolver(files: BodyFiles, k: int, before: list[str]) -> Callable[[str], str | None]:
    """k 番目の呼び出し(前の語 before)の位置で、語の $名前 を解く関数。"""
    return lambda word: files.at(k, before).var(word, getattr(word, "marked", None))


def _note_miss(out: Analysis, c: Simple, sent: tuple[list[str], list[str]] | None) -> None:
    """候補も止めた理由も出さなかった単純コマンド c に、本文旗の綴りが在れば out.misses に残す(解析の取りこぼしの疑い)。
    見るのはヒアドキュメントを印に置き換えた後の語(本文の中の綴りは数えない)。gh の語を含む単純コマンドに
    限り、当たった旗と先頭の語(sh・python3・echo …)を残す——誤検知(別のツールの旗・文書の中の綴り)を後から分ける"""
    joined = " ".join(c.args)
    hit = BODY_FLAG_RE.search(joined)
    if hit and GH_WORD_RE.search(joined):
        out.misses.append((hit.group(0), _head_word(c.args)))
    # dispatch.py の語と本文の旗が在るのに、走らせる形と読めなかった(python3 "$D" --deliver …・sh -c "…")
    if sent is None and DISPATCH_SCRIPT in joined:
        flag = next(filter(None, map(dispatch_flag, c.args)), None)
        if flag:
            out.misses.append((flag[0], _head_word(c.args)))


def _add_inner(out: Analysis, cmds: list[Simple], inner: list[Analysis]) -> None:
    """置換の中を読んだ物(inner の Analysis)を out に足す。"""
    # 置換の中の gh は、外の cd の後で走りうるが、中を読むときには cd が見えず、走る場所をフックの場所と取り違える
    # (`cd /other/repo && x="$(gh pr comment 5 --body hi)"` の画面を、フックの場所のリポジトリの同じ番号から引いていた)。
    # 外のどこかに cwd を変える語が在れば、中の呼び出しの走る場所は読めない物とする
    moves = any(changes_dir(c.args) for c in cmds)
    for sub in inner:
        out.calls += sub.calls
        out.lost += [lost or moves for lost in sub.lost]
        out.resolvers += sub.resolvers
        out.candidates += sub.candidates
        out.blocked += sub.blocked
        out.misses += sub.misses


class _Unparsed(Exception):
    """置換の中身を解析できない。analyze が parsed=False の答えに替える。why は訳(分かるときだけ)。"""

    def __init__(self, why: str | None = None) -> None:
        super().__init__(why)
        self.why = why


class _Reading(typing.NamedTuple):
    """1 つの字を語と単純コマンドに割った読み。"""
    cmds: list[Simple]      # 単純コマンドの列(引用の外の置換の中のコマンドも差し込んだ物)
    words: list[str]        # 読んだ語の全部(差し込んだ置換の中の語も)
    inner: list[Analysis]   # 外の列に差し込まない置換(二重引用・`…`・${ }・ヒアドキュメントの本文の中の物)の中の読み
    shown: str              # 語に割った写し(read_substitutions が、引用符を持つ置換の中身を埋め草に替えた物)


def _read_text(text: str, heredoc_bodies: list[str], depth: int) -> _Reading:
    """prepare を通した字 text(コマンドの全体か、引用の外の置換の中身)を語に割り、単純コマンドの列にする。読めなければ _Unparsed を投げる。

    全体と置換の中身を同じ 1 本で読む。前は置換の中身の側が、その中の二重引用の中の置換を見ずに、`x=$(basename "$(gh pr create
    --body …)")` の gh を通していた。"""
    spans = substitution_spans(text)
    if spans is None:
        raise _Unparsed
    inner, shown = read_substitutions(text, spans, heredoc_bodies, depth)
    tokens = tokenize(shown, words=depth < SUB_DEPTH)
    if tokens is None:
        raise _Unparsed
    # 字句解析と同じ 1 本を見る。生の側を見ていると `--body "$\<改行>(cat x)"` が
    # 置換渡しと判定されず、実行時まで中身の無い文字列が本文候補として読み役へ回る
    if live_substitutions(shown) or has_live_variable(shown):
        tokens = mark_words(shown, tokens)   # 展開される $・` が無ければ印は要らない(100KB の本文で字句解析を 2 度回さない)
    cmds, words, more = with_substitutions(split_commands(tokens), heredoc_bodies, depth)
    return _Reading(cmds, tokens + words, inner + more, shown)


def with_substitutions(cmds: Sequence[Simple], heredoc_bodies: list[str], depth: int) -> tuple[list[Simple], list[str], list[Analysis]]:
    """単純コマンドの列に、語に留めた引用の外の $( )・<( ) など(Word.subs)の中のコマンドを差し込んだ列 → (列, 中の語の列, 差し込まない
    置換〔置換の中の二重引用の中の物と、ヒアドキュメントの本文の中の物〕の読み)。

    中のコマンドは、置換を持つコマンドの直前に、サブシェル(深さを 1 つ下げ、( と ) の区切りで囲む)として置く。置換は
    コマンドより先に走り、中の cd・代入は外へ届かないが、外の前のコマンドの cd・代入・書き込みは中に届くので、中の gh の
    本文ファイルと変数を、外のコマンドの列と同じ見方で読める(前は shlex が置換を語に割っていたので、中の gh は外の列に並んで
    いた)。外のコマンドの前の区切り(&& など)は、中の頭と外のコマンドの両方に残す。入れ子は SUB_DEPTH 段まで語に留め、
    その先は前の割り方(中の置換も単純コマンドに割る)で読む。"""
    out: list[Simple] = []
    words: list[str] = []
    inner: list[Analysis] = []
    for c in cmds:
        inner += _heredoc_runs(c.args, heredoc_bodies, depth)
        plain = [(op, dep) for op, dep in c.ops if op not in "()"]
        ops, down = c.ops, c.depth + 1
        for code in [x for a in list(c.args) + [d for _, d in c.redirects] for x in getattr(a, "subs", ())]:
            read = _read_text(code, heredoc_bodies, depth + 1)
            words += read.words
            inner += read.inner
            before = ops + [("(", c.depth)]   # 中の頭のコマンドの前にだけ置く
            for g in read.cmds:
                out.append(Simple(g.args, g.redirects, before + [(op, dep + down) for op, dep in g.ops], g.depth + down))
                before = []
            if read.words:
                ops = [(")", c.depth)] + plain
        out.append(c if ops is c.ops else Simple(c.args, c.redirects, ops, c.depth))
    return out, words, inner


def _heredoc_runs(args: list[str], heredoc_bodies: list[str], depth: int) -> list[Analysis]:
    """引数列 args のコマンドに付いた、区切りを引用しないヒアドキュメント(Expands)の本文の中の置換の読み。シェルは本文を渡す前に
    中の $( )・`…` を走らせる(前は本文を字とだけ見て、`cat > n.md <<EOF` の本文の `$(gh pr comment …)` を通していた)。"""
    out: list[Analysis] = []
    for body in own_heredocs(args, heredoc_bodies):
        spans = substitution_spans(body, heredoc=True) if isinstance(body, Expands) else []
        if spans is None:
            raise _Unparsed
        for start, end, kind, in_dq in spans:
            inside = body[start + (1 if kind == "`" else 2):end]
            if not _runs_code(inside, kind):
                continue
            if _beyond_reading(inside, kind, in_dq, depth):
                raise _Unparsed
            # 本文は prepare が字のまま抜いた物なので、中身は初めから(prepare から)読む
            sub = analyze(_sub_code(body, start, end, kind, in_dq=False), depth=depth + 1)
            if not sub.parsed:
                raise _Unparsed(sub.why)
            out.append(sub)
    return out


# 二重引用の中の置換を、中身を別のコマンドとして読む入れ子の深さの上限。深い入れ子は段ごとに全体を読み直すので、
# 100KB に 100 段で 1 分かかり、フックの timeout(275s)を過ぎるとコマンドは素通しになる(2026-10-30 に実測。タスク cae1e2)
SUB_DEPTH = 4


# ${ } の中身の頭の、変数の名前(長さの # と間接の !)。配列の添字は外さない(添字の中の $( ) も走るので、`"${a[$(gh …)]}"` の
# gh を落としていた)
_PARAM_NAME_RE = re.compile(r"^[#!]?(?:\w+|[@*#?$!-])")


def read_substitutions(norm: str, spans: list[Span], heredoc_bodies: list[str], depth: int) -> tuple[list[Analysis], str]:
    """substitution_spans の置換の中身を、別のコマンドとして読む → (中の Analysis の並び, 語に割る写し)。読めなければ _Unparsed を投げる。

    中の gh は、外のコマンドの cd・代入・ファイルへの書き込みの後で走るが、中を読むときにはそれが見えないので、走る場所を
    知らない物として読む(本文ファイルと変数の本文は止まる側に倒れる)。`…` の中身は、bash と同じく \\$ \\` \\\\
    (二重引用の中なら \\" も)の \\ を外し、注釈を落としてから読む。${ } の中の $( )・`…` は走るかが値しだいなので
    走る物として読む。中に " を持つ置換と、引用符を持つ `…` は、語の切れ目を bash に合わせるため、写しの中身を埋め草に
    替える(頭の $( ・` と閉じる字は残すので、本文に在れば置換渡しとして止まる)。引用の外の $( )・<( ) などは替えない
    (tokenize が中身ごと 1 語にする)。"""
    inner: list[Analysis] = []
    chars: list[str] | None = None
    for start, end, kind, in_dq in spans:
        head = start + (1 if kind == "`" else 2)
        body = norm[head:end]
        runs = _runs_code(body, kind)
        if runs and _beyond_reading(body, kind, in_dq, depth):
            raise _Unparsed
        if kind == "(" and not in_dq:
            continue   # 引用の外の ( の物は、tokenize が中身ごと 1 語に留め、中のコマンドは with_substitutions が外の列に差し込む
        if runs:
            code = _sub_code(norm, start, end, kind, in_dq)
            # `…` の中身は注釈を落とす(ほかの種類の中身は、外の prepare が落とした)
            sub = analyze("", None, (normalize_shell(code, len(heredoc_bodies)) if kind == "`" else code, heredoc_bodies), depth + 1)
            if not sub.parsed:
                raise _Unparsed(sub.why)
            inner.append(sub)
        if _hides_words(body, kind, in_dq):
            chars = chars or list(norm)
            chars[head:end] = SUB_FILL * (end - head)
    return inner, norm if chars is None else "".join(chars)


def _runs_code(body: str, kind: SpanKind) -> bool:
    """置換の中身 body が、コマンドを走らせうるか(${ } は、中に $( ) か `…` を持つときだけ)。"""
    return kind != "{" or "$(" in body or "`" in body


def _beyond_reading(body: str, kind: SpanKind, in_dq: bool, depth: int) -> bool:
    """depth 段目の、コマンドを走らせる置換の中身 body が、別のコマンドとして読めない物か。"""
    if kind == "(" and not in_dq:
        # 引用の外の ( の物は、SUB_DEPTH 段でも中を語に割って読むが、割った語の二重引用の中の置換は読めない
        return depth >= SUB_DEPTH and '"' in body and ("$(" in body or "`" in body)
    # 二重引用の中の ${ } の ' は引用でなく字で、`"${X:-'$(gh …)'}"` の gh も走る。: の語にすると(_sub_code)' が中身を隠す
    return depth >= SUB_DEPTH or (kind == "{" and in_dq and "'" in body)


def _hides_words(body: str, kind: SpanKind, in_dq: bool) -> bool:
    """中身 body の引用符が、外の語の切れ目を bash と違う所に見せうるか(read_substitutions が埋め草に替える物)。"""
    if kind == "{":
        return in_dq and '"' in body
    return '"' in body or (kind == "`" and "'" in body)


def _sub_code(text: str, start: int, end: int, kind: SpanKind, in_dq: bool) -> str:
    """text の start から end までの置換 1 つ(種類は kind)の中身を、別のコマンドとして読む字。`…` は bash と同じく \\$ \\` \\\\(二重引用の
    中なら \\" も)の \\ を外す。${ } は、中の $( )・`…` が走るかは値しだいなので、走る物として、名前を外した残り(:-$(…) など)を : の
    引数の語にする(前は読めない物として止め、`B=${B:-$(git branch --show-current)}; gh pr list` のような読むだけのコマンドまで
    止めていた)。"""
    if kind == "`":
        return re.sub(r'\\([$`\\%s])' % ('"' if in_dq else ""), r"\1", text[start + 1:end])
    body = text[start + 2:end]
    return ": " + _PARAM_NAME_RE.sub("", body, count=1) if kind == "{" else body
