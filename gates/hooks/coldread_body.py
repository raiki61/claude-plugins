"""coldread-gate.py の部品: 本文の取り出し。コマンド文字列を解析し(analyze)、gh と works-dispatch の呼び出しごとの本文候補・止めた理由・
走る場所・取りこぼしの疑いを Analysis にまとめる。置換の中も読む(read_substitutions)。"""
import os
import re

from coldread_lex import BODY_FLAG_RE, OP_CHARS, REDIRECT_OPS
from coldread_normalize import normalize_shell, prepare
from coldread_shell import mark_words, _OP_RE, Simple, split_commands, tokenize
from coldread_subst import has_live_variable, live_substitutions, substitution_spans
from coldread_classify import classify, classify_dispatch, dispatch_flag, dispatch_mode
from coldread_ghargs import NON_POSTING, subcommand
from coldread_heads import (
    _base, command_start, dispatch_args, DISPATCH_SCRIPT, ENV_PREFIX_RE, FIND_NAMES, FIND_OPEN_WHY, gh_calls, GH_WORD_RE, glued_find,
)
from coldread_screen import destination, target_label
from coldread_bodyenv import changes_dir
from coldread_bodyfiles import BodyFiles


class Analysis:
    """コマンド 1 本の解析の結果。calls は gh と works-dispatch の dispatch.py の呼び出しごとの
    (サブコマンド, 引数列, 本文候補, 止めた理由, cwd)。dispatch.py のサブコマンドは dispatch_mode の形(頭が DISPATCH_SUB)。
    cwd はその呼び出しが走る場所(前の cd を読んだもの。決まらなければ None)。why は解析できなかった訳(分かるときだけ。
    無ければ止める文は引用の閉じ忘れなどと書く)。"""

    def __init__(self, parsed, candidates=(), blocked=(), calls=(), misses=(), why=None):
        self.parsed, self.candidates, self.blocked, self.why = parsed, list(candidates), list(blocked), why
        self.calls, self.misses = list(calls), list(misses)
        self.lost = []   # calls と同じ順。前の cd・-C で走る場所が読めなくなった呼び出しは True
        self.runs = []   # 走る単純コマンド (引数列, リダイレクト) の全部(置換の中の物も)。外の BodyFiles が書き手を探す
        # calls と同じ順。その呼び出しの語(Word)の $名前 を、同じコマンドの中の代入で解く関数(解けなければ None)。
        # destgate が投稿先を選ぶ語(`gh pr comment "$u"`)の URL を読むのに使う
        self.resolvers = []

    def run_place(self, body, cwd):
        """body を運んだ gh が走る場所。前の cd・-C で読めなくなったら None(フックの場所 cwd で代えない)。
        cd の無い呼び出しで cwd も無ければ "" (フックの場所)。"""
        for (_, _, cands, _, here), lost in zip(self.calls, self.lost):
            if body in cands:
                return None if lost else (here or cwd or "")
        return cwd or ""

    def call_of(self, body=None):
        """body を運んだ呼び出し(無ければ止めた呼び出し)の (サブコマンド, 引数列, cwd)。無ければ (None, [], None)。"""
        for sub, args, cands, blk, cwd in self.calls:
            if (body is not None and body in cands) or (body is None and (blk or cands)):
                return sub, args, cwd
        return None, [], None

    def target_of(self, body=None):
        """log に残す投稿先と、画面を取る投稿先 (ラベル, dest)。"""
        sub, args, _ = self.call_of(body)
        if sub is None and not args:
            return "-", None
        dest = destination(args, sub) if sub else None
        return target_label(sub, dest), dest


def _head_word(args):
    """misses.log に添える、単純コマンドの先頭の語(環境変数の前置は値を残さないので飛ばす)。"""
    for t in args:
        if not ENV_PREFIX_RE.match(t):
            return re.sub(r"\s", "_", os.path.basename(t))[:40] or "-"
    return "-"


def analyze(command, cwd=None, prepared=None, depth=0):
    """コマンド文字列を解析する(Analysis)。解析できなければ parsed=False。

    prepared は呼び元が先に通した prepare(command) の結果(渡せば prepare を 2 度回さない)。depth は置換の中を読む入れ子の段。"""
    norm, heredoc_bodies = prepared or prepare(command)
    spans = None if norm is None else substitution_spans(norm)
    if spans is None:
        return Analysis(False)
    inner, rest = read_substitutions(norm, spans, heredoc_bodies, depth)
    if inner is None:
        return Analysis(False, why=rest)
    norm = rest
    tokens = tokenize(norm)
    if tokens is None:
        return Analysis(False)
    # 字句解析と同じ 1 本を見る。生の側を見ていると `--body "$\<改行>(cat x)"` が
    # 置換渡しと判定されず、実行時まで中身の無い文字列が本文候補として読み役へ回る
    live = live_substitutions(norm)   # 空でなければ、展開される $( か ` が在る
    live_var = has_live_variable(norm)
    if live or live_var:
        tokens = mark_words(norm, tokens)   # 展開される $・` が無ければ印は要らない(100KB の本文で字句解析を 2 度回さない)
    cmds, inner_tokens = with_substitutions(split_commands(tokens), depth)
    hidden = [run for sub in inner for run in sub.runs]
    files = BodyFiles(cmds, cwd, heredoc_bodies, norm, tokens + inner_tokens, hidden, blind=depth > 0)
    out = Analysis(True)
    out.runs = [(c.args, c.redirects) for c in cmds] + hidden
    for k, c in enumerate(cmds):
        got = _calls_in(cmds, k)
        if got is None:
            # find の式を読み切れず、後ろの gh が -exec の中かも決まらない。引用は閉じているので、止める文に訳を書く(前は
            # `find . -exec cat {} && gh …` を「引用が閉じていない等」で止め、どこを直せばよいか分からなかった)
            return Analysis(False, why=FIND_OPEN_WHY)
        found, sent = got
        cands, blk, sub = _read_calls(out, files, k, found, sent, heredoc_bodies, live, live_var)
        # 素通しの理由が「投稿でない」なのか「ゲートから漏れた」なのかを後から数える。本文旗の綴りが単純コマンドに
        # 在るのに、その単純コマンドが候補も止めた理由も出さなかったら、解析の取りこぼしの疑いがある。
        if not cands and not blk and sub not in NON_POSTING:
            _note_miss(out, c, sent)
    _add_inner(out, cmds, inner)
    return out


def _calls_in(cmds, k):
    """k 番目の単純コマンドの gh の呼び出し (前の語, 引数列) の並びと、works-dispatch の送るコマンドなら dispatch_args の値
    (でなければ None)。find の式を読み切れなければ None。"""
    c = cmds[k]
    at = command_start(c.args, feeders=True, skipped=[])   # gh_calls と同じ所をコマンド名と見る
    if at < len(c.args) and _base(c.args[at]) in FIND_NAMES:
        glued, whole = glued_find(cmds, k)
        if not whole:
            return None
        found = gh_calls(glued)
    else:
        found = gh_calls(c.args)
    sent = dispatch_args(c.args) if not found else None
    if sent is not None:
        found = [(sent[0], sent[1])]
    return found, sent


def _read_calls(out, files, k, found, sent, heredoc_bodies, live, live_var):
    """k 番目の単純コマンドの呼び出しごとに本文を読み(classify・classify_dispatch)、out に積む。
    → (この単純コマンドの本文候補, 止めた理由, 最後の呼び出しのサブコマンド。呼び出しが無ければ None)。"""
    cands, blk, sub = [], [], None
    for before, args in found:
        # 走る場所(files.at が覚える)は呼び出しごとに変わるので、classify と cwd_here を続けて読む
        here = files.at(k, before)
        if sent is None:
            got, stop = classify(args, heredoc_bodies, live, here, live_var)
            sub = subcommand(args)
        else:
            got, stop = classify_dispatch(args, heredoc_bodies, live, here, live_var)
            sub = dispatch_mode(args)
        run = here.cwd_here()
        out.calls.append((sub, args, got, stop, run))
        out.lost.append(run is None and files.place_lost())
        # 解くのは destgate が後で呼ぶときで、files.at は呼び出しごとに k を替えるので、この呼び出しの k と前の語を留めて
        # 呼ぶたびに置き直す(前は here を留めただけで、最後の gh の k で代入の届き方を見ていた。`u=…; gh pr comment "$u" …; gh pr
        # checks 1` の $u を後ろの gh には届かないと見て解かず、走る場所の repo を宛先にして通した)
        out.resolvers.append(lambda word, k=k, before=before: files.at(k, before).var(word, getattr(word, "marked", None)))
        out.candidates.extend(got)
        out.blocked.extend(stop)
        cands, blk = cands + got, blk + stop
    return cands, blk, sub


def _note_miss(out, c, sent):
    """候補も止めた理由も出さなかった単純コマンド c に、本文旗の綴りが在れば out.misses に残す(解析の取りこぼしの疑い)。
    見るのはヒアドキュメントを印に置き換えた後の語(本文の中の綴りは数えない)。gh の語を含む単純コマンドに
    限り、当たった旗と先頭の語(sh・python3・echo …)を残す——誤検知(別のツールの旗・文書の中の綴り)を後から分ける"""
    joined = " ".join(c.args)
    hit = BODY_FLAG_RE.search(joined)
    if hit and GH_WORD_RE.search(joined):
        out.misses.append((hit.group(0), _head_word(c.args)))
    # dispatch.py の語と本文の旗が在るのに、走らせる形と読めなかった(python3 "$D" --deliver …・sh -c "…")
    if sent is None and DISPATCH_SCRIPT in joined:
        flag = next((dispatch_flag(t)[0] for t in c.args if dispatch_flag(t)[0]), None)
        if flag:
            out.misses.append((flag, _head_word(c.args)))


def _add_inner(out, cmds, inner):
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


def with_substitutions(cmds, depth):
    """単純コマンドの列に、語に留めた引用の外の $( )・<( ) など(Word.subs)の中のコマンドを差し込んだ列 → (列, 中の語の列)。

    中のコマンドは、置換を持つコマンドの直前に、サブシェル(深さを 1 つ下げ、( と ) の区切りで囲む)として置く。置換は
    コマンドより先に走り、中の cd・代入は外へ届かないが、外の前のコマンドの cd・代入・書き込みは中に届くので、中の gh の
    本文ファイルと変数を、外のコマンドの列と同じ見方で読める(前は shlex が置換を語に割っていたので、中の gh は外の列に並んで
    いた)。外のコマンドの前の区切り(&& など)は、中の頭と外のコマンドの両方に残す。入れ子は SUB_DEPTH 段まで語に留め、
    その先は前の割り方(中の置換も単純コマンドに割る)で読む。"""
    out, extra = [], []
    for c in cmds:
        subs = [x for a in list(c.args) + [d for _, d in c.redirects] for x in getattr(a, "subs", ())]
        plain = [(op, dep) for op, dep in c.ops if op not in "()"]
        ops = c.ops
        for code in subs:
            toks = tokenize(code, words=depth + 1 < SUB_DEPTH)
            if not toks:
                continue
            if live_substitutions(code) or has_live_variable(code):
                toks = mark_words(code, toks)
            extra += toks
            got, more = with_substitutions(split_commands(toks), depth + 1)
            extra += more
            down = c.depth + 1
            for m, g in enumerate(got):
                inner_ops = [(op, dep + down) for op, dep in g.ops]
                out.append(Simple(g.args, g.redirects, (ops + [("(", c.depth)] if m == 0 else []) + inner_ops, g.depth + down))
            # 中の末尾の区切り(後ろにコマンドが無いので split_commands が落とす)も残す。`$(find . -exec basename {} \;)` の \; は
            # find の -exec を閉じる語で、落とすと glued_find が -exec を開いたままと読む
            tail = []
            for t in reversed(toks):
                if not t or t in REDIRECT_OPS or not all(ch in OP_CHARS for ch in t):
                    break
                tail[:0] = [(op, down) for op in _OP_RE.findall(t)]
            ops = tail + [(")", c.depth)] + plain
        out.append(c if ops is c.ops else Simple(c.args, c.redirects, ops, c.depth))
    return out, extra


# 二重引用の中の置換を、中身を別のコマンドとして読む入れ子の深さの上限。深い入れ子は段ごとに全体を読み直すので、
# 100KB に 100 段で 1 分かかり、フックの timeout(275s)を過ぎるとコマンドは素通しになる(2026-10-30 に実測。タスク cae1e2)
SUB_DEPTH = 4


# 中に引用符を持つ置換の中身を替える埋め草。変数の名前に使えない字にする(_ だと `${x:-"…"}` が `${____}` という名前の
# 変数に見え、前の `____=…` の代入の値を本文と読んでいた)
SUB_FILL = "."


# ${ } の中身の頭の、変数の名前(長さの # と間接の !)。配列の添字は外さない(添字の中の $( ) も走るので、`"${a[$(gh …)]}"` の
# gh を落としていた)
_PARAM_NAME_RE = re.compile(r"^[#!]?(?:\w+|[@*#?$!-])")


def read_substitutions(norm, spans, heredoc_bodies, depth):
    """substitution_spans の置換の中身を、別のコマンドとして読む → (中の Analysis の並び, 語に割る写し)。読めなければ
    (None, 読めなかった訳か None)。

    中の gh は、外のコマンドの cd・代入・ファイルへの書き込みの後で走るが、中を読むときにはそれが見えないので、走る場所を
    知らない物として読む(本文ファイルと変数の本文は止まる側に倒れる)。`…` の中身は、bash と同じく \\$ \\` \\\\
    (二重引用の中なら \\" も)の \\ を外し、注釈を落としてから読む。${ } の中の $( )・`…` は走るかが値しだいなので
    走る物として読む。中に " を持つ置換と、引用符を持つ `…` は、語の切れ目を bash に合わせるため、写しの中身を埋め草に
    替える(頭の $( ・` と閉じる字は残すので、本文に在れば置換渡しとして止まる)。引用の外の $( )・<( ) などは替えない
    (tokenize が中身ごと 1 語にする)。"""
    inner, chars = [], None
    for start, end, kind, in_dq in spans:
        head = start + (1 if kind == "`" else 2)
        body = norm[head:end]
        if kind == "{":
            if "$(" in body or "`" in body:
                # 中の $( )・`…` は走るかが値しだいなので、走る物として読む(前は読めない物として止め、`B=${B:-$(git branch
                # --show-current)}; gh pr list` のような読むだけのコマンドまで止めていた)。名前を外した残り(:-$(…) など)を
                # : の引数の語にして読む
                # 二重引用の中の ${ } の ' は引用でなく字で、`"${X:-'$(gh …)'}"` の gh も走る。: の語にすると ' が中身を隠すので、
                # 前と同じく読めない物とする
                if depth >= SUB_DEPTH or (in_dq and "'" in body):
                    return None, None
                sub = analyze(None, None, (": " + _PARAM_NAME_RE.sub("", body, count=1), heredoc_bodies), depth + 1)
                if not sub.parsed:
                    return None, sub.why
                inner.append(sub)
            blank = in_dq and '"' in body
        elif kind == "(" and not in_dq:
            continue   # 引用の外の ( の物は、tokenize が中身ごと 1 語に留め、中のコマンドは with_substitutions が外の列に差し込む
        else:
            if depth >= SUB_DEPTH:
                return None, None
            code = _inner_code(body, kind, in_dq, heredoc_bodies)
            sub = analyze(None, None, (code, heredoc_bodies), depth + 1)
            if not sub.parsed:
                return None, sub.why
            inner.append(sub)
            blank = '"' in body or (kind == "`" and "'" in body)
        if blank:
            chars = chars or list(norm)
            chars[head:end] = SUB_FILL * (end - head)
    return inner, norm if chars is None else "".join(chars)


def _inner_code(body, kind, in_dq, heredoc_bodies):
    """read_substitutions の、$( )・`…` の中身 body を別のコマンドとして読む字。`…` は bash と同じく \\$ \\` \\\\(二重引用の中なら
    \\" も)の \\ を外し、注釈を落とす(読めなければ None)。"""
    code = body
    if kind == "`":
        code = normalize_shell(re.sub(r'\\([$`\\%s])' % ('"' if in_dq else ""), r"\1", body), len(heredoc_bodies))
    return code


def posting_bodies(command, cwd=None):
    """コマンド文字列から (本文候補, 検査できない本文の説明, 解析成否) を返す。"""
    a = analyze(command, cwd)
    return a.candidates, a.blocked, a.parsed
