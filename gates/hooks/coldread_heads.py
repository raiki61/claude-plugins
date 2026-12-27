"""coldread-gate.py の部品: コマンドの頭の見分けと gh の呼び出しの見つけ方。前に付く env・sudo・xargs などを越えたコマンドの名前(command_start)・
gh と works-dispatch の送るコマンドの呼び出し(gh_calls・dispatch_args)・find の式の閉じ忘れ(find_left_open)・引用した区切りの後ろのコマンド(rejoined)・cd の見分け。"""
from __future__ import annotations

import re
from collections.abc import Callable

from coldread_lex import HEREDOC_MARK_RE
from coldread_shell import Operator, ops_only, Simple, split_commands, Word


# 後ろの語を走らせるコマンドとして取る前置。名前はパスの最後(/usr/bin/env)で見る。nice・sudo などを入れていなかった頃は、
# `nice -n 19 gh pr comment …`・`sudo -u $USER gh …` の gh が見えず素通しだった(探す範囲のゲートは自分の表で越えていた)
WRAPPERS = {"env", "command", "exec", "nohup", "time", "timeout", "gtimeout", "nice", "sudo", "doas", "stdbuf",
            "caffeinate", "ionice", "arch", "chronic", "unbuffer", "builtin", "coproc"}


# 標準入力から読んだ語を足して後ろのコマンドを走らせる前置。gh_calls だけが越える(command_start の feeders)。探す範囲の
# ゲートは xargs の後ろかを自分で見る(起点が標準入力から来る)ので、共有する command_start の既定では越えない
FEEDERS = {"xargs", "parallel"}


# 前置の旗のうち値を取るもの(値ごと読み飛ばす)と、前置が取る位置引数の数(timeout の時間)。
# timeout を前置に入れていなかった頃は `timeout 180 gh pr create …` の gh が見えず素通しだった。値を取らない旗を
# ここに入れると、後ろの gh を旗の値と見て見落とすので、値を省ける旗(sudo -h・xargs -i・-e・-l。値は融合形だけ)は入れない
WRAPPER_VALUE_OPTS = {
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "gtimeout": {"-s", "--signal", "-k", "--kill-after"},
    "env": {"-u", "--unset", "-C", "--chdir"},
    "exec": {"-a"},
    "time": {"-o", "--output", "-f", "--format"},
    "nice": {"-n", "--adjustment"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir", "-p", "--prompt", "-r", "--role",
             "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-R", "--chroot", "--host"},
    "doas": {"-u", "-C"},
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "caffeinate": {"-t", "-w"},
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
    "arch": {"-arch", "-d", "-e"},
    "xargs": {"-I", "-J", "-n", "--max-args", "-P", "--max-procs", "-L", "--max-lines", "-s", "--max-chars", "-d",
              "--delimiter", "-E", "-a", "--arg-file", "-R", "-S", "--process-slot-var"},
    "parallel": {"-j", "--jobs", "-P", "-S", "--sshlogin", "--slf", "--sshloginfile", "-N", "-n", "--max-args", "-L",
                 "--max-lines", "-I", "-C", "--colsep", "-d", "--delimiter", "-E", "-a", "--arg-file", "--delay",
                 "--timeout", "--joblog", "--results", "--res", "--tmpdir", "--tagstring", "--basefile", "--bf",
                 "--workdir", "--wd", "--env", "--memfree", "--load", "--retries", "--halt"},
}


# xargs・parallel・find -exec が後ろの gh に足す語(標準入力の語・見つけたファイル)の印。FED_MARK は何語になるか分からない語
# (末尾に足す語・`{} +`・xargs -J)の所に置き、旗にもなりうるので、印の在る投稿は止める(classify。FED_READ_SUBS は除く)。
# FED_WORD は 1 語の中に差し込む語(xargs -I・-i、parallel -I、find の `{} ;` の {})の所に置き、旗・旗の値・サブコマンドの語の
# 位置に在るときだけ止める(fed_word_risk)。前は差し込む語も一律に止め、`xargs -I{} gh api repos/o/r/pulls/{}/comments` も止めた
FED_MARK = "__FED_ARGS__"

FED_WORD = "__FED_WORD__"


# parallel の旗のうち、-I の印を 1 語の中に差し込むままにする物(ほかの旗は {} を何語にもしうるので、FED_MARK の側に倒す)
FED_PLAIN_PARALLEL = {"-I", "-i", "--replace", "-j", "--jobs", "-k", "--keep-order"}

WRAPPER_POSITIONALS = {"timeout": 1, "gtimeout": 1}


# 値を省ける短い旗(値は融合形だけ)。束ねた短い旗(`-ti{}`)の中でこれが来たら、残りの字はその値で、次の語は取らない
WRAPPER_OPTIONAL_OPTS = {"xargs": {"-e", "-i", "-l"}, "sudo": {"-h"}}


# 1 つの - で始まる長い旗を持ち、短い旗を束ねない前置(`arch -arm64e`)。束ねた旗として 1 字ずつ読まない
WRAPPER_NO_BUNDLE = {"arch"}


def wrapper_flag_width(wrapper: str, tok: str) -> int:
    """前置の旗 tok と、その値で飛ばす語の数(値が次の語なら 2、無いか融合形なら 1)。

    1 つの - の後に短い旗を束ねた語(`sudo -Eu me`・`xargs -0n 1`)は、1 字ずつ読み、値を取る旗の字が最後なら次の語を値に取る
    (途中なら残りの字が値で、`-un1` は次の語を取らない)。前は語ごとにしか見ず、`-Eu` の後ろの me をコマンド名と読んで、
    後ろの gh を見落とした。"""
    opts = WRAPPER_VALUE_OPTS.get(wrapper, ())
    if tok in opts:
        return 2
    if tok.startswith("--") or len(tok) <= 2 or wrapper in WRAPPER_NO_BUNDLE:
        return 1
    for k in range(1, len(tok)):
        flag = "-" + tok[k]
        if flag in WRAPPER_OPTIONAL_OPTS.get(wrapper, ()):
            return 1
        if flag in opts:
            return 2 if k == len(tok) - 1 else 1
    return 1


# 環境変数の前置(NAME=値)。単純コマンドの先頭で読み飛ばす範囲を決める
ENV_PREFIX_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


# 前段の粗選別。部分文字列だと highlight・through 等の語で解析に入ってしまう
GH_WORD_RE = re.compile(r"\bgh\b")

DISPATCH_SCRIPT = "dispatch.py"


# dispatch.py を引数に取って走らせるコマンド名(`git add …/dispatch.py` のような、名前を書くだけのコマンドと分ける)。
# この名前で始まるコマンドは、間に旗(python3 -X utf8・run-python.sh --min 3.11)が在っても dispatch.py の語まで探す
INTERPRETER_RE = re.compile(r"(?:python[0-9.]*|py|bash|sh|run-python\.sh)(?:\.exe)?\Z")


# 展開だけで書いた語(`$X`・`${X}`・`$@`・`$(…)`・`` `…` ``。引用は字句解析で落ちている)の、$( ) を除く 1 つ分。コマンド名の位置に
# 在ると、何語に開くか(空にも、代入にも、env -C にも)字面で決まらない。どの位置でも当たる形は 1 つで、当たる長さも 1 つに決まる
# (`$ab` の \w* を短く切っても、後ろの b は次の展開の頭にならない)
_SIMPLE_EXPANSION_RE = re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*]|\{[^{}]*\})|`[^`]*`")


def _expansion_text(s: str) -> bool:
    """字 s が、展開(_SIMPLE_EXPANSION_RE の 1 つ分か、`$(` から任意の字を挟んだ `)` まで)を 1 つ以上並べただけの字か。

    前は 1 本の正規表現(`(?:…|\\$\\(.*\\))+`)で見ていて、`$()$()…$()x` のように最後で外れる語で .* の割り方を全部試し、
    語の長さに対して指数の時間がかかった(28 個で 30 秒。フックの時間切れで、コマンドがゲートを通らずに走る)。受ける字の集まりは
    同じまま、線形の時間で見る: $( を含まなければ単純な展開の列で、含めば「単純な展開の列 + `$(` + 任意の字 + `)` + 単純な展開の列」
    (中の .* は後ろの $( … ) も呑むので、最初の $( と、後ろが単純な展開だけで続く最後の ) で割れば足りる)。"""
    n = len(s)
    if not n or s[0] not in "$`":
        return False
    tail = [False] * (n + 1)   # tail[j]: s[j:] が単純な展開の列(空も)
    tail[n] = True
    for j in range(n - 1, -1, -1):
        if s[j] in "$`":
            m = _SIMPLE_EXPANSION_RE.match(s, j)
            tail[j] = m is not None and tail[m.end()]
    if tail[0]:
        return True
    p = 0
    while p < n:
        m = _SIMPLE_EXPANSION_RE.match(s, p)
        if not m:
            break
        p = m.end()
    return s.startswith("$(", p) and any(s[r] == ")" and tail[r + 1] for r in range(p + 2, n))


def expansion_only(tok: str) -> bool:
    """語 tok が展開だけでできているか(引用の外の置換だけの語〔Word.subs が有り、残りが空〕も)。"""
    return bool(getattr(tok, "subs", ()) and getattr(tok, "rest", None) == "") or _expansion_text(tok)


class OpaqueHead(Word):
    """command_start がコマンド名の位置で越えた、展開だけの語(gh_calls が gh より前の語に置く)。moves_dir は走る場所を読めない
    物と見る(`$X gh …` の X は env -C にも、`env $(cat .env) gh …` の .env は GH_REPO= にも開きうる)。"""


def command_start(tokens: list[str], feeders: bool = False, skipped: list[int] | None = None) -> int:
    """単純コマンドのコマンド名の位置。前置(環境変数の代入・env/timeout 等とその旗と値)を読み飛ばす。無ければ len(tokens)。
    feeders なら xargs・parallel(FEEDERS)も前置として越える。skipped が list なら、コマンド名の位置に在る展開だけの語
    (expansion_only。`env $(cat .env | xargs) gh …`・`$(true) gh …`・`$SUDO gh …`)も越え、その位置を skipped に積む。展開は空にも
    代入にもなりうるので、後ろの gh を探す呼び元(gh_calls など)は越える。前はその語をコマンド名と読み、後ろの gh を引数と見て通していた。
    ほかの呼び元(読むだけのコマンドか・cd の行き先か)は、前置の後ろの引用の外の置換だけの語(代入と同じに越える)のほかは越えない:
    展開をコマンド名と見たまま、知らないコマンドとして止める側に倒す。

    gh_calls と wants_skip の両方がここを通る——読み飛ばす範囲を 2 か所に書くと、片方だけ外れる。
    コマンド名の前に書いたヒアドキュメント(`<<'EOF' gh …`。盾の印が残る)も読み飛ばす。前は印をコマンド名と読み、後ろの
    gh を引数と見て通していた(ほかのリダイレクトは split_commands が先に除く)。`coproc 名前 { gh …; }` の名前と { も越える。
    """
    i: int = 0
    wrapper: str | None = None
    need: int = 0   # wrapper は直前の前置、need はそれがまだ取る位置引数の数
    while i < len(tokens):
        tok = tokens[i]
        width, wrapper, need = _wrapper_args(tokens, i, wrapper, need)
        if width or ENV_PREFIX_RE.match(tok) or _passes_expansion(tok, i, wrapper, skipped):
            i += width or 1
            continue
        base = _base(tok)
        if base not in WRAPPERS and not (feeders and base in FEEDERS):
            break
        i, wrapper, need = i + 1, base, WRAPPER_POSITIONALS.get(base, 0)
    return i


def _wrapper_args(tokens: list[str], i: int, wrapper: str | None, need: int) -> tuple[int, str | None, int]:
    """command_start の、i から前置 wrapper の物として越える語の数と、越えた後の wrapper と need。ヒアドキュメントの印・coproc の名前と
    {・旗と値(--signal=KILL・-sKILL の融合形は 1 語。束ねた旗は wrapper_flag_width)・位置引数(timeout の時間)を越える。"""
    tok = tokens[i]
    if HEREDOC_MARK_RE.fullmatch(tok):
        return 1, wrapper, need
    if wrapper == "coproc":
        return (1 if tok == "{" else 2 if tokens[i + 1:i + 2] == ["{"] else 0), None, need
    if wrapper and tok.startswith("-") and tok != "-":
        return wrapper_flag_width(wrapper, tok), wrapper, need
    return (1, wrapper, need - 1) if need else (0, wrapper, need)


def _passes_expansion(tok: str, i: int, wrapper: str | None, skipped: list[int] | None) -> bool:
    """command_start が、i の語 tok を展開だけの語として越えるか。越える語は、skipped が list ならその位置を skipped に積む。"""
    # 前置(env・sudo など)の後ろの、引用の外の置換だけの語は、代入と同じに越える(どの呼び元でも。`env $(cat .env | xargs) find /`
    # の find を探しのゲートが見る)。前は置換を語に留めた後、その語をコマンド名と読み、後ろのコマンドを見ずに通していた
    if (skipped is not None and expansion_only(tok)) or (wrapper and getattr(tok, "subs", None) and getattr(tok, "rest", None) == ""):
        if skipped is not None:
            skipped.append(i)
        return True
    return False


def _opaque_heads(tokens: list[str], skipped: list[int]) -> list[str]:
    """tokens の skipped の位置の語を OpaqueHead に替えた写し(無ければ tokens のまま)。"""
    if not skipped:
        return tokens
    out = list(tokens)
    for n in skipped:
        w = OpaqueHead(out[n]).with_subs_of(out[n])
        w.marked = getattr(out[n], "marked", None)
        out[n] = w
    return out


def _is_gh(tok: str) -> bool:
    return tok == "gh" or tok.endswith("/gh")

FIND_NAMES = ("find", "gfind", "bfs")

FIND_EXEC = ("-exec", "-execdir", "-ok", "-okdir")


# find の式のうち、次の 1 語を値に取る物(GNU と BSD の find)。値の語は区切りの字(`-name ')'`・`-name ';'`)でも式でない
FIND_VALUE_RE = re.compile(r"-(?:i?name|i?path|i?wholename|i?regex|i?lname|x?type|[abcB]?newer|newer[aBcmt][aBcmt]|user|group|perm"
                           r"|size|[acmB](?:time|min)|(?:max|min)depth|inum|links|uid|gid|samefile|fstype|f?printf|fprint0?|fls|used"
                           r"|regextype|context|flags|xattrname)")


# 後ろのコマンドの走る場所を変える前置の旗と find の式(BodyFiles.at)。gh が別の所で走るので、本文ファイルの相対のパスを
# フックの場所で読むと別のファイルを読む。前は env -C・--chdir だけを見て、`sudo -D /x gh …`・`find d -execdir gh … --body-file n.md`
# の n.md を、gh が走らないフックの場所で読んでいた
CHDIR_FLAGS = ("--chdir", "--workdir", "--wd", "-execdir", "-okdir")


def moves_dir(tok: str) -> bool:
    """gh より前の語 tok が、gh の走る場所を変えうるか。1 つの - で始まる束は、C か D の字を持てば変えうると見る(env -C・
    sudo -D・`sudo -ED /x`。ほかの意味の -C・-D も数えるが、多めに見る分には本文ファイルを読まずに止める側に倒れるだけ)。
    command_start が越えた展開だけのコマンド名(OpaqueHead)も変えうると見る。"""
    return isinstance(tok, OpaqueHead) or tok.startswith(CHDIR_FLAGS) or (tok.startswith("-") and not tok.startswith("--")
                                                                          and ("C" in tok[1:] or "D" in tok[1:]))


def _base(tok: str) -> str:
    return re.split(r"[\\/]", tok)[-1]


def replace_string(name: str, words: list[str]) -> tuple[str | None, bool, int]:
    """xargs・parallel(name)の後ろの語の列 words から、差し込む語の印(-I の値)。(印, 何語になるか分からないか, 旗の後ろの位置)。
    印が無ければ印は None。印の旗が 2 つ以上なら、どれが効くか言い切らず、何語になるか分からない側に倒す。

    xargs は -I R・-IR・-i[R](R を省けば {})・--replace[=R]・-J R(BSD。何語にもなる)、parallel は -I R・-i[R]・--replace[=R]。
    束ねた短い旗(`-0I{}`)も 1 字ずつ読む(wrapper_flag_width と同じ)。xargs の -n・-L・-l(GNU は -I を打ち消して末尾に足す
    版が有る)と、parallel の FED_PLAIN_PARALLEL でない旗(-m・-X・-N は {} を何語にもする)が在れば、何語になるか分からない側に倒す。"""
    opts, optional = WRAPPER_VALUE_OPTS.get(name, ()), WRAPPER_OPTIONAL_OPTS.get(name, ())
    found: list[tuple[str, bool]] = []
    seen: list[str] = []
    k = 0
    while k < len(words):
        t = words[k]
        if not t.startswith("-") or t in ("-", "--"):
            break
        if t.startswith("--"):
            key, eq, val = t.partition("=")
            seen.append(key)
            if key == "--replace":
                found.append((val if eq else "{}", False))
            k += 2 if t in opts else 1
            continue
        k = _short_flags(name, words, k, t, opts, optional, found, seen)
        k += 1
    if not found:
        return None, False, k
    loose = (name == "xargs" and any(o in seen for o in ("-n", "-L", "-l", "--max-args", "--max-lines"))
             or name == "parallel" and any(o not in FED_PLAIN_PARALLEL for o in seen))
    return found[-1][0], found[-1][1] or len(found) > 1 or loose, k


def _short_flags(name: str, words: list[str], k: int, t: str, opts: set[str] | tuple[()], optional: set[str] | tuple[()],
                 found: list[tuple[str, bool]], seen: list[str]) -> int:
    """replace_string の、k 番目の語 t(1 つの - で始まる短い旗の束)を 1 字ずつ読む。旗を seen に、印を found に積み、値を次の語に
    取ったならその語の位置(でなければ k)を返す。"""
    for j in range(1, len(t)):
        ch, rest = t[j], t[j + 1:]
        seen.append("-" + ch)
        if ch == "i":
            found.append((rest or "{}", False))
            break
        if ch == "I" or (ch == "J" and name == "xargs"):
            found.append((rest or (words[k + 1] if k + 1 < len(words) else ""), ch == "J"))
            k += 0 if rest else 1
            break
        if "-" + ch in optional:
            break
        if "-" + ch in opts:
            k += 0 if rest else 1
            break
    return k


def _gh_call(tokens: list[str], i: int) -> tuple[list[str], list[str]]:
    """tokens[i] が gh のとき (gh より前の語, gh の引数列)。xargs・parallel の後ろなら、足す語の印を置く。

    差し込む語の印(-I の値)が有れば、その所だけを FED_WORD に替える(xargs は印の無い所には足さない)。印が無ければ(末尾に
    足す)・-J・xargs と parallel が 2 つ以上・印が gh より前の前置の語に在る・parallel の {} などの別の置き換えの印が残る、の
    どれかなら、何語になるか分からないので FED_MARK を末尾(-J は印の所)に置く。"""
    args = tokens[i + 1:]
    fed = [k for k, t in enumerate(tokens[:i]) if _base(t) in FEEDERS]
    if fed:
        name = _base(tokens[fed[0]])
        if name == "parallel":
            # ::: の後ろは parallel が読む入力の語(gh の引数ではない)
            args = args[:next((k for k, t in enumerate(args) if t in (":::", "::::", ":::+", "::::+")), len(args))]
        # 印より後ろの前置の語(`xargs -I{} env {} gh …`)に差し込む語は、gh の前の語を変えるので、何が走るか分からない
        repl, multi, end = replace_string(name, tokens[fed[0] + 1:i])
        after = tokens[fed[0] + 1 + end:i]
        if repl and multi and len(fed) == 1:
            # 語の中の印も替える(xargs -I は語の途中にも差し込む。前は語の全体が印のときだけ替え、`xargs -n1 -I v gh pr view …` を
            # 読むだけの pr view と見て通していたが、走るのは標準入力の語で替えた gh pr <語>iew)
            args = [t.replace(repl, FED_MARK) for t in args]
            if FED_MARK not in args:
                args.append(FED_MARK)
        elif (repl and len(fed) == 1 and not any(repl in t for t in after)
              and not (name == "parallel" and re.search(r"\{[^{}]*\}", "".join(t.replace(repl, "") for t in args)))):
            args = [t.replace(repl, FED_WORD) for t in args]
            if name == "parallel" and not any(FED_WORD in t for t in args):
                args.append(FED_MARK)   # parallel は印が無ければ末尾に足す
        else:
            args = args + [FED_MARK]
    # コマンド名の前のヒアドキュメントの印は、後ろに書いたのと同じに引数の末尾へ回す(own_heredocs が gh の本文と見る)
    return tokens[:i], args + [t for t in tokens[:i] if HEREDOC_MARK_RE.fullmatch(t)]


def gh_calls(tokens: list[str]) -> list[tuple[list[str], list[str]]]:
    """単純コマンド 1 件が走らせる gh の呼び出しの列。1 件ごとに (gh より前の語, gh の引数列)。gh を走らせなければ空。

    xargs・parallel の後ろの gh と、find の -exec・-execdir・-ok・-okdir の後ろの gh も呼び出しと見る(前は見えず素通しだった)。
    足す語の所には印(FED_MARK)を置く: xargs・parallel は後ろに足す語の印を末尾に、find は {} の所に。find は -exec ごとに
    1 件で、全部の -exec を見る(前は最初の gh で返し、`-exec gh pr view 1 {} + -exec gh pr comment …` の後ろの gh を見落とした)。
    gh より前の語には、find より前の前置・-exec の語・-exec の後ろの前置を並べる(moves_dir が走る場所を見る)。
    コマンド名の位置の展開だけの語(`$(true) gh …`)は越え、gh より前の語に OpaqueHead として置く(command_start)。"""
    skipped: list[int] = []
    i = command_start(tokens, feeders=True, skipped=skipped)
    tokens = _opaque_heads(tokens, skipped)
    if i >= len(tokens):
        return []
    if _is_gh(tokens[i]):
        return [_gh_call(tokens, i)]
    return _find_exec_calls(tokens, i) if _base(tokens[i]) in FIND_NAMES else []


def _find_exec_calls(tokens: list[str], i: int) -> list[tuple[list[str], list[str]]]:
    """gh_calls の、i 番目の語が find のコマンドの、-exec などの後ろの gh の呼び出しの列。"""
    fed = any(_base(t) in FEEDERS for t in tokens[:i])   # xargs が find に足す語は、別の -exec にもなりうる
    marks = [t for t in tokens if HEREDOC_MARK_RE.fullmatch(t)]
    calls: list[tuple[list[str], list[str]]] = []
    k, n = i + 1, len(tokens)
    while k < n:   # 1 度の走査で読む(-exec の後ろの語を -exec ごとに読み直さない)
        if tokens[k] not in FIND_EXEC:
            k += 1
            continue
        # -exec の後ろのコマンドは ; か、`{} +` の + で閉じる。閉じが無ければ終わりまで
        start = m = k + 1
        while m < n and tokens[m] != ";" and not (tokens[m] == "+" and m > start and tokens[m - 1] == "{}"):
            m += 1
        skipped: list[int] = []
        j = command_start(tokens[start:m], feeders=True, skipped=skipped)
        seg = _opaque_heads(tokens[start:m], skipped)
        if j < len(seg) and _is_gh(seg[j]):
            before, args = _gh_call(seg, j)
            # `{} ;` の {} は見つけた物 1 つ(1 語の中に差し込む)、`{} +` の {} は見つけた物の全部(何語にもなる)
            mark = FED_MARK if tokens[m:m + 1] == ["+"] else FED_WORD
            args = [t.replace("{}", mark) for t in args] + ([FED_MARK] if fed else [])
            calls.append((tokens[:i] + [tokens[k]] + before, args + [t for t in marks if t not in args]))
        k = m + 1
    return calls


# 式の括弧か -exec が開いたまま区切りが来た find の後ろに gh の語が在って、解析できないときの訳(フックの止める文に出す)
FIND_OPEN_WHY = "find の -exec か括弧が閉じていない"


def find_left_open(cmds: list[Simple], k: int) -> bool:
    """k 番目のコマンド(find)が、式の括弧か -exec を開いたまま、後ろのコマンドとの区切りで終わるか。find は構文の誤りで止まるので、
    書いた人は区切りの後ろまでを find の引数のつもりで書いた見込みがある。呼び元は、後ろに見張る語(gh・探すツール)が在れば止める。
    区切りが ; なら、-exec は閉じたつもりと見る(`\\;` の \\ の書き忘れ。後ろは別のコマンドとして読む)。"""
    if k + 1 == len(cmds):
        return False
    args = cmds[k].args
    opened, in_exec, value = 0, False, False   # value は、次の語が -name などの値か(`-name -exec` の -exec も値)
    for i, w in enumerate(args):
        if value:
            value = False
        elif w in FIND_EXEC:
            in_exec = True
        elif w == ";" or (w == "+" and args[i - 1] == "{}"):   # find は `{} +` の + でだけ閉じる(`-exec echo + \\;`)
            in_exec = False
        elif not in_exec:   # -exec の中の括弧は、走らせるコマンドの引数
            value = bool(FIND_VALUE_RE.fullmatch(w))
            opened = max(opened + (w == "(") - (w == ")"), 0)
    sep = next((op for op, _ in cmds[k + 1].ops if op not in "()"), "")
    return opened > 0 or (in_exec and sep != ";")


def shell_separator(word: str) -> bool:
    """引数の語 word が、コマンドを区切る字(;・&&・||・|・&・改行・括弧)だけでできているか。区切りは引数に残らないので、引用した語と
    分かる。"""
    return ops_only(word) and not set(word) & set("<>")


def _sends(args: list[str]) -> bool:
    """単純コマンド 1 件(語の列)が、gh か works-dispatch の送るコマンドを走らせるか。"""
    return bool(gh_calls(args)) or dispatch_args(args) is not None


def rejoined(cmds: list[Simple], watched: Callable[[list[str]], bool] = _sends) -> list[Simple]:
    """単純コマンドの列に、引数の中の引用した区切りの後ろのコマンドを足した列。

    引用した区切りは字のままの引数だが、受け取ったコマンドが引数をつないでシェルに渡せば(`parallel cd {} '&&' gh …`・`ssh host cd /x '&&'
    gh …`・`eval`・`watch`)、そのシェルでは区切りになる。渡すコマンドは数え切れない(`sshpass … ssh`・`xargs ssh`・`find -exec ssh`・
    `gh codespace ssh`)ので、名前では見分けず、後ろに見張るコマンド(watched が真)が始まるなら走りうると見て、割った列を足す。無ければ
    字のままの引数とする。"""
    out: list[Simple] = []
    for c in cmds:
        cuts = [i for i, a in enumerate(c.args) if shell_separator(a)]
        words = [Operator(a) if shell_separator(a) else a for a in c.args]
        # 終わりの区切り(`ssh h '(' cd /x ')'` の ')')は後ろに語が無いと落ちるので、何もしない : を置き、括弧の閉じを残す
        parts = split_commands(words + ([":"] if shell_separator(c.args[-1]) else []))[1:] if cuts else []
        if not any(watched(part.args) for part in parts):
            out.append(c)
            continue
        # 自分でも gh を走らせうるコマンド(gh・find の -exec・xargs)は引数を残し、ほかは初めの区切りの前までにする
        keeps = any(_base(w) in FIND_NAMES for w in c.args[command_start(c.args, skipped=[]):][:1]) or bool(gh_calls(c.args))
        out.append(c if keeps else Simple(c.args[:cuts[0]], c.redirects, c.ops, c.depth))
        for part in parts:   # 相手の無い ) で、囲む本物のサブシェルを閉じたと読まないよう、深さは 0 で止める
            ops = [(op, max(dep, 0) + c.depth) for op, dep in part.ops]
            out.append(Simple(part.args, [], ops, max(part.depth, 0) + c.depth))
    return out


def dispatch_args(tokens: list[str]) -> tuple[list[str], list[str]] | None:
    """単純コマンド 1 件が works-dispatch の dispatch.py を走らせるなら (dispatch.py より前の語, 後の語)、違えば None。

    走らせ方は `python3 <パス>/dispatch.py …` と、スキルが書く `bash <パス>/run-python.sh <パス>/dispatch.py …` の 2 つ。
    """
    skipped: list[int] = []
    i = command_start(tokens, skipped=skipped)
    tokens = _opaque_heads(tokens, skipped)
    base = [re.split(r"[\\/]", t)[-1] for t in tokens[i:]]
    if not base or not (base[0] == DISPATCH_SCRIPT or INTERPRETER_RE.match(base[0])):
        return None
    for j, name in enumerate(base):
        if name == DISPATCH_SCRIPT:
            return tokens[:i + j], tokens[i + j + 1:]
    return None
