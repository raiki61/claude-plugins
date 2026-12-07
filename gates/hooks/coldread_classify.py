"""coldread-gate.py の部品: コマンドの見分け。前に付く env・sudo などを外したコマンドの頭・gh の呼び出しと、本文を運ぶ旗・
works-dispatch の口・gist と api の本文の見分け。投稿の判定(classify)の正本。"""
import json
import os
import re
import urllib.parse

from coldread_shell import (
    ANSI_C_MARK, Expands, HEREDOC_MARK, HEREDOC_MARK_RE, LIVE_DOLLAR, LIVE_TICK, LONG_TEXT_FLAGS, Word,
)


NON_POSTING = {("secret", "set"), ("variable", "set")}
HELP_FLAGS = {"--help", "-h", "--version"}
# 長い旗でも本文でない 1 例: gh pr review の --comment はレビュー種別を選ぶ真偽旗で値を取らない
LONG_FLAG_NOT_BODY = {("--comment", ("pr", "review"))}
# 短縮形は同じ綴りが別の意味に割り当てられていて、綴りだけでは判定できない(同じ走査で確認):
# pr checkout -b=--branch / repo sync・view -b=--branch / issue develop -b=--base -c=--checkout
# -n=--name / pr・issue・discussion view -c=--comments / pr status -c=--conflict-status /
# discussion create・edit -c=--category / run download -n=--name / workflow run -F=--field /
# pr review -c=--comment(レビュー種別を選ぶ真偽旗で値を取らない)。
# そこで短縮形は「その綴りが本文を意味するサブコマンド」の中でだけ本文と見る。長い旗の側は
# 一般のままなので、gh が投稿サブコマンドを増やしても --body 等で書かれていればゲートに掛かる。
SHORT_TEXT_FLAGS = {
    "-b": ("text", {("issue", "comment"), ("issue", "create"), ("issue", "edit"),
                    ("pr", "comment"), ("pr", "create"), ("pr", "edit"),
                    ("pr", "merge"), ("pr", "revert"), ("pr", "review"),
                    ("discussion", "comment"), ("discussion", "create"), ("discussion", "edit")}),
    "-c": ("text", {("issue", "close"), ("issue", "reopen"),
                    ("pr", "close"), ("pr", "reopen")}),
    "-n": ("text", {("release", "create"), ("release", "edit")}),
    "-F": ("file", {("issue", "comment"), ("issue", "create"), ("issue", "edit"),
                    ("pr", "comment"), ("pr", "create"), ("pr", "edit"),
                    ("pr", "merge"), ("pr", "revert"), ("pr", "review"),
                    ("discussion", "comment"), ("discussion", "create"), ("discussion", "edit"),
                    ("release", "create"), ("release", "edit")}),
}
# gh に組み込みのサブコマンドの別名 → 本当の名前(gh 2.102.0 の `gh <グループ> <サブコマンド> --help` の ALIASES)。ゲートが本当の
# 名前で知っているサブコマンドの物だけを置く。subcommand が本当の名前に直して返すので、旗の表(SHORT_TEXT_FLAGS)・FED_READ_SUBS・
# 宛先のゲート(destgate)の dest_of も本当の名前で引ける。前は別名をそのまま返し、`gh pr new -b …`・`gh release new v1 -n …`・
# `gh gist new a.md` の本文を読まず、宛先のゲートも投稿と見ずに通していた。`gh alias set` で足した別名は見ない
SUB_ALIASES = {
    ("pr", "new"): ("pr", "create"), ("pr", "ls"): ("pr", "list"), ("pr", "co"): ("pr", "checkout"),
    ("issue", "new"): ("issue", "create"), ("issue", "ls"): ("issue", "list"),
    ("release", "new"): ("release", "create"), ("release", "ls"): ("release", "list"),
    ("gist", "new"): ("gist", "create"), ("gist", "ls"): ("gist", "list"),
    ("repo", "new"): ("repo", "create"), ("repo", "ls"): ("repo", "list"),
    ("run", "ls"): ("run", "list"), ("workflow", "ls"): ("workflow", "list"), ("cache", "ls"): ("cache", "list"),
    # gh agent-task のグループの別名(gh 2.102.0 の `gh agent-task --help` の ALIASES。タスク 76475f)
    ("agent-tasks", "create"): ("agent-task", "create"), ("agent", "create"): ("agent-task", "create"),
    ("agents", "create"): ("agent-task", "create"),
}
# 値を取る global 旗(サブコマンド語の特定でだけ読み飛ばす)。-H/-X は api の前置で挟まりうる。
GLOBAL_VALUE_FLAGS = {"-R", "--repo", "-H", "--header", "-X", "--method"}
# `gh api` は自分の旗を endpoint の前にも置ける(gh 2.102.0 の `gh api --help` の FLAGS)。知らない旗として None に倒すと、
# 読むだけの `gh api --allow-escape-sequences <endpoint>` まで「検査できない」で止まった(2026-10-15 に実測)。
# 値を取る旗は値ごと読み飛ばす。ここに無い旗は今までどおり None(検査できない側)に倒す
API_VALUE_FLAGS = {"--cache", "-F", "--field", "-H", "--header", "--hostname", "--input", "-q", "--jq",
                   "-X", "--method", "-p", "--preview", "-f", "--raw-field", "-t", "--template"}
API_BOOL_FLAGS = {"--allow-escape-sequences", "-i", "--include", "--paginate", "--silent", "--slurp", "--verbose"}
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
# 本文の旗の重ね書きを gh が拒む(--body・--body-file・--editor・--web のうち 2 つで止まる。cli/cli の
# pkg/cmd/pr/shared/commentable.go の CommentablePreRun)サブコマンド。差し込む語が語の頭に在っても、後ろに本文の旗が見えて
# いれば、差し込む語が本文の旗になっても、見えている本文が勝つ(同じ旗は後ろが勝つ)か gh が止まる
FED_COMMENT_SUBS = {("pr", "comment"), ("issue", "comment")}
# parallel の旗のうち、-I の印を 1 語の中に差し込むままにする物(ほかの旗は {} を何語にもしうるので、FED_MARK の側に倒す)
FED_PLAIN_PARALLEL = {"-I", "-i", "--replace", "-j", "--jobs", "-k", "--keep-order"}
# 足す語に何が来ても投稿しない gh のサブコマンド(旗を足しても、本文を運ぶ旗を持たない)。xargs で番号ごとに読む形を止めない。
# gist・run・workflow・cache・pr checkout の物は、gh 2.102.0 の `--help` の FLAGS に本文・コメント・メッセージの旗が無いことを
# 確かめて足した(前は `gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw`・`… | xargs -n1 gh run cancel` まで止めていた)
FED_READ_SUBS = {("pr", "view"), ("pr", "list"), ("pr", "diff"), ("pr", "checks"), ("pr", "status"), ("issue", "view"),
                 ("issue", "list"), ("issue", "status"), ("repo", "view"), ("repo", "list"), ("run", "view"),
                 ("run", "list"), ("release", "view"), ("release", "list"), ("gist", "view"), ("gist", "list"),
                 ("run", "rerun"), ("run", "cancel"), ("run", "watch"), ("run", "download"), ("workflow", "view"),
                 ("workflow", "list"), ("cache", "list"), ("cache", "delete"), ("pr", "checkout")}
WRAPPER_POSITIONALS = {"timeout": 1, "gtimeout": 1}
# 値を省ける短い旗(値は融合形だけ)。束ねた短い旗(`-ti{}`)の中でこれが来たら、残りの字はその値で、次の語は取らない
WRAPPER_OPTIONAL_OPTS = {"xargs": {"-e", "-i", "-l"}, "sudo": {"-h"}}
# 1 つの - で始まる長い旗を持ち、短い旗を束ねない前置(`arch -arm64e`)。束ねた旗として 1 字ずつ読まない
WRAPPER_NO_BUNDLE = {"arch"}


def wrapper_flag_width(wrapper, tok):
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


VAR_RE = re.compile(r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?\Z")
# 環境変数の前置(NAME=値)。単純コマンドの先頭で読み飛ばす範囲を決める
ENV_PREFIX_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# 前段の粗選別。部分文字列だと highlight・through 等の語で解析に入ってしまう
GH_WORD_RE = re.compile(r"\bgh\b")
# 短縮形(-b/-c/-n/-F)は入れない。git checkout -b 等と綴りが衝突して誤検知が増え、計器が濁るため。
# 当てるのはヒアドキュメントを印に置き換え、行継続を畳んだ後の語なので、本文の中の綴りは数えない。
# 短縮形を数えないことが、この計器が下限しか出さないことの内訳で、押し出しの量は「これ以上」としてしか読めない。


# works-dispatch(このリポジトリのプラグイン。部署にタスクを配り、部署が結果報告を返す)の送るコマンドのうち、--deliver(結果報告を
# 依頼元へ返す)だけを送る前に見る。読むのは要約のうち持ち主に向けた問いだけで(owner_view)、無ければ読まずに通す。--text・--brief
# (--ask・--note・--task のタスクの文)は AI の会話どうしの文なので見ない(タスク d8829b)。送った要約のファイルは覚え、手元の文書の
# 読み(docs-check)がターンの終わり、つまり送った後に読み直して直せない指摘を出さないようにする(2026-10-19、タスク 5bb988)。
# 旗の綴りは works-dispatch/dispatch/dispatch.py の argparse。argparse は長い旗の頭だけの綴り(--deli)も受けるので、
# ここに在る旗の頭もその旗と見る(ほかの旗にも合う頭は argparse が「あいまい」で止めるので、どちらに倒しても送られない)。
DISPATCH_BODY_FLAGS = {"--deliver": "file"}
DISPATCH_SCRIPT = "dispatch.py"
DISPATCH_SUB = "works-dispatch"   # Analysis.calls のサブコマンドの頭(gh のサブコマンドと分ける。destgate は宛先を問わない)


# dispatch.py を引数に取って走らせるコマンド名(`git add …/dispatch.py` のような、名前を書くだけのコマンドと分ける)。
# この名前で始まるコマンドは、間に旗(python3 -X utf8・run-python.sh --min 3.11)が在っても dispatch.py の語まで探す
INTERPRETER_RE = re.compile(r"(?:python[0-9.]*|py|bash|sh|run-python\.sh)(?:\.exe)?\Z")
DRY_RUN = "--dry-run"   # dispatch.py の送らない試し(頭だけの綴り --dr も argparse は受ける。--d・--du は別の旗と分けられない)


def own_heredocs(args, heredoc_bodies):
    """この単純コマンドに付いたヒアドキュメント本文だけを返す。"""
    return [heredoc_bodies[i] for i in range(len(heredoc_bodies))
            if (HEREDOC_MARK % i) in args]


def word_tail(tok, start):
    """語の start から後ろ(-f の key= の後・--body= の後)。語に印が有れば、印も同じ所で切って付ける。"""
    w = Word(tok[start:])
    marked = getattr(tok, "marked", None)
    if marked is not None:
        w.marked = marked[start:]
    return w


# 展開だけで書いた語(`$X`・`${X}`・`$@`・`$(…)`・`` `…` ``。引用は字句解析で落ちている)の、$( ) を除く 1 つ分。コマンド名の位置に
# 在ると、何語に開くか(空にも、代入にも、env -C にも)字面で決まらない。どの位置でも当たる形は 1 つで、当たる長さも 1 つに決まる
# (`$ab` の \w* を短く切っても、後ろの b は次の展開の頭にならない)
_SIMPLE_EXPANSION_RE = re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*]|\{[^{}]*\})|`[^`]*`")


def _expansion_text(s):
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
            tail[j] = bool(m) and tail[m.end()]
    if tail[0]:
        return True
    p = 0
    while p < n:
        m = _SIMPLE_EXPANSION_RE.match(s, p)
        if not m:
            break
        p = m.end()
    return s.startswith("$(", p) and any(s[r] == ")" and tail[r + 1] for r in range(p + 2, n))


def expansion_only(tok):
    """語 tok が展開だけでできているか(引用の外の置換だけの語〔Word.subs が有り、残りが空〕も)。"""
    return bool(getattr(tok, "subs", ()) and getattr(tok, "rest", None) == "") or _expansion_text(tok)


class OpaqueHead(Word):
    """command_start がコマンド名の位置で越えた、展開だけの語(gh_calls が gh より前の語に置く)。moves_dir は走る場所を読めない
    物と見る(`$X gh …` の X は env -C にも、`env $(cat .env) gh …` の .env は GH_REPO= にも開きうる)。"""


def command_start(tokens, feeders=False, skipped=None):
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
    i, wrapper, need = 0, None, 0
    while i < len(tokens):
        tok = tokens[i]
        if HEREDOC_MARK_RE.fullmatch(tok):
            i += 1
            continue
        if wrapper == "coproc":
            wrapper = None
            if tok == "{" or tokens[i + 1:i + 2] == ["{"]:
                i += 1 if tok == "{" else 2
                continue
        if wrapper and tok.startswith("-") and tok != "-":
            # 値を取る旗は値ごと飛ばす(--signal=KILL・-sKILL の融合形は 1 語。束ねた旗は wrapper_flag_width)
            i += wrapper_flag_width(wrapper, tok)
            continue
        if need:
            need -= 1   # 前置が取る位置引数(timeout の時間)
            i += 1
            continue
        if ENV_PREFIX_RE.match(tok):
            i += 1
            continue
        # 前置(env・sudo など)の後ろの、引用の外の置換だけの語は、代入と同じに越える(どの呼び元でも。`env $(cat .env | xargs) find /`
        # の find を探しのゲートが見る)。前は置換を語に留めた後、その語をコマンド名と読み、後ろのコマンドを見ずに通していた
        if (skipped is not None and expansion_only(tok)) or (wrapper and getattr(tok, "subs", ()) and getattr(tok, "rest", None) == ""):
            if skipped is not None:
                skipped.append(i)
            i += 1
            continue
        base = re.split(r"[\\/]", tok)[-1]
        if base in WRAPPERS or (feeders and base in FEEDERS):
            wrapper, need = base, WRAPPER_POSITIONALS.get(base, 0)
            i += 1
            continue
        return i
    return i


def _opaque_heads(tokens, skipped):
    """tokens の skipped の位置の語を OpaqueHead に替えた写し(無ければ tokens のまま)。"""
    if not skipped:
        return tokens
    out = list(tokens)
    for n in skipped:
        w = OpaqueHead(out[n])
        w.marked, w.subs, w.rest = getattr(out[n], "marked", None), getattr(out[n], "subs", ()), getattr(out[n], "rest", None)
        out[n] = w
    return out


def _is_gh(tok):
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


def moves_dir(tok):
    """gh より前の語 tok が、gh の走る場所を変えうるか。1 つの - で始まる束は、C か D の字を持てば変えうると見る(env -C・
    sudo -D・`sudo -ED /x`。ほかの意味の -C・-D も数えるが、多めに見る分には本文ファイルを読まずに止める側に倒れるだけ)。
    command_start が越えた展開だけのコマンド名(OpaqueHead)も変えうると見る。"""
    return isinstance(tok, OpaqueHead) or tok.startswith(CHDIR_FLAGS) or (tok.startswith("-") and not tok.startswith("--")
                                                                          and ("C" in tok[1:] or "D" in tok[1:]))


def _base(tok):
    return re.split(r"[\\/]", tok)[-1]


def replace_string(name, words):
    """xargs・parallel(name)の後ろの語の列 words から、差し込む語の印(-I の値)。(印, 何語になるか分からないか, 旗の後ろの位置)。
    印が無ければ印は None。印の旗が 2 つ以上なら、どれが効くか言い切らず、何語になるか分からない側に倒す。

    xargs は -I R・-IR・-i[R](R を省けば {})・--replace[=R]・-J R(BSD。何語にもなる)、parallel は -I R・-i[R]・--replace[=R]。
    束ねた短い旗(`-0I{}`)も 1 字ずつ読む(wrapper_flag_width と同じ)。xargs の -n・-L・-l(GNU は -I を打ち消して末尾に足す
    版が有る)と、parallel の FED_PLAIN_PARALLEL でない旗(-m・-X・-N は {} を何語にもする)が在れば、何語になるか分からない側に倒す。"""
    opts, optional = WRAPPER_VALUE_OPTS.get(name, ()), WRAPPER_OPTIONAL_OPTS.get(name, ())
    found, seen, k = [], [], 0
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
        k += 1
    if not found:
        return None, False, k
    loose = (name == "xargs" and any(o in seen for o in ("-n", "-L", "-l", "--max-args", "--max-lines"))
             or name == "parallel" and any(o not in FED_PLAIN_PARALLEL for o in seen))
    return found[-1][0], found[-1][1] or len(found) > 1 or loose, k


def _gh_call(tokens, i):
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


def gh_calls(tokens):
    """単純コマンド 1 件が走らせる gh の呼び出しの列。1 件ごとに (gh より前の語, gh の引数列)。gh を走らせなければ空。

    xargs・parallel の後ろの gh と、find の -exec・-execdir・-ok・-okdir の後ろの gh も呼び出しと見る(前は見えず素通しだった)。
    足す語の所には印(FED_MARK)を置く: xargs・parallel は後ろに足す語の印を末尾に、find は {} の所に。find は -exec ごとに
    1 件で、全部の -exec を見る(前は最初の gh で返し、`-exec gh pr view 1 {} + -exec gh pr comment …` の後ろの gh を見落とした)。
    find の引数は、式の \\( \\) と -exec の閉じの \\; で割れた後ろのコマンドを繋ぎ直した物(glued_find)を渡す。
    gh より前の語には、find より前の前置・-exec の語・-exec の後ろの前置を並べる(moves_dir が走る場所を見る)。
    コマンド名の位置の展開だけの語(`$(true) gh …`)は越え、gh より前の語に OpaqueHead として置く(command_start)。"""
    skipped = []
    i = command_start(tokens, feeders=True, skipped=skipped)
    tokens = _opaque_heads(tokens, skipped)
    if i >= len(tokens):
        return []
    if _is_gh(tokens[i]):
        return [_gh_call(tokens, i)]
    if _base(tokens[i]) not in FIND_NAMES:
        return []
    fed = any(_base(t) in FEEDERS for t in tokens[:i])   # xargs が find に足す語は、別の -exec にもなりうる
    marks = [t for t in tokens if HEREDOC_MARK_RE.fullmatch(t)]
    calls, k, n = [], i + 1, len(tokens)
    while k < n:   # 1 度の走査で読む(-exec の後ろの語を -exec ごとに読み直さない)
        if tokens[k] not in FIND_EXEC:
            k += 1
            continue
        # -exec の後ろのコマンドは ; か、`{} +` の + で閉じる。閉じが無ければ終わりまで
        start = m = k + 1
        while m < n and tokens[m] != ";" and not (tokens[m] == "+" and m > start and tokens[m - 1] == "{}"):
            m += 1
        skipped = []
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


def glued_find(cmds, k):
    r"""k 番目のコマンド(find)の引数と、繋ぎ切れたか。式の \( \) と -exec の後ろの \; はトークン化で区切りと読まれ、後ろが別の
    コマンドに割れるので、括弧と、開いた -exec の後の ; だけで続くコマンドを繋ぎ直す。区切りは 1 つずつ読む(`\; \)`・`\; \(`
    のように閉じの ; と括弧が並んでも繋ぐ)。-name などの値の所の区切りの字と -exec の中の括弧は語として繋ぐ。閉じる括弧が開いた数を
    超えたら、find がサブシェルの中に在れば(本物のサブシェルの閉じ)そこで止め、無ければ(引用した ) の語)繋ぐ。前は割れた後ろを
    見ず、`find . -exec true \; -exec gh …`・`find . \( -name a \) -exec gh …` の gh を見落とし、その直しの後も、閉じの ; と括弧の
    並ぶ `find . \( -exec true \; \) -exec gh …`・`find . -exec true \; \( -exec gh … \; \)` の gh を見落とした。式の括弧か
    -exec が開いたまま、ほかの区切りで止まったら(読み切れない)、後ろに gh の語が在れば繋ぎ切れなかったと返す(呼び元は止める)。
    探す範囲のゲート(search-gate.py の glued_find_args)と同じ読み方。本物の区切りを繋いでも、繋いだ後ろのコマンドは別にも読むので、
    見落としは増えない。"""
    args, open_, closed, value = [], 0, True, False

    def add(words):
        nonlocal closed, value
        for w in words:   # 足した語だけを見る(繋ぐたびに全体を読み直さない)
            if value:
                value = False   # -name などの値の語(`-name -exec` の -exec も値)
            elif w in FIND_EXEC:
                closed = False
            elif w == ";" or (w == "+" and args[-1:] == ["{}"]):   # find は `{} +` の + でだけ閉じる(`-exec echo + \;`)
                closed = True
            elif closed and FIND_VALUE_RE.fullmatch(w):
                value = True
            args.append(w)

    add(cmds[k].args)
    for m in range(k + 1, len(cmds)):
        for op, _ in cmds[m].ops:
            # 字句解析は引用した区切りの字(`')'`・`';'`)を本物の区切りと同じ語にするので、find が語として読む所の区切りは語として
            # 繋ぐ: -name などの値の所と、-exec の中の括弧(find は読まず、走らせるコマンドの引数になる)。前は
            # `find d -name ')' -exec gh …`・`find d -exec grep -q ')' {} \; -exec gh …` の ) をサブシェルの閉じと読んで繋ぎを止め、gh を
            # 見落とした
            if value or (not closed and op in ("(", ")")):
                add([op])
            elif op == ";" and not closed:
                add([";"])
            elif op in ("(", ")"):
                open_ += 1 if op == "(" else -1
                if open_ < 0:
                    if cmds[k].depth > 0:
                        return args, True
                    # 深さが 0 より上でない find の後ろには閉じるサブシェルが無いので、引用した ) の語として繋ぐ
                    open_ = 0
                args.append(op)
            else:
                stuck = open_ > 0 or not closed
                return args, not (stuck and any(GH_WORD_RE.search(" ".join(c.args)) for c in cmds[m:]))
        if not cmds[m].ops:
            break
        add(cmds[m].args)
    return args, True


def dispatch_args(tokens):
    """単純コマンド 1 件が works-dispatch の dispatch.py を走らせるなら (dispatch.py より前の語, 後の語)、違えば None。

    走らせ方は `python3 <パス>/dispatch.py …` と、スキルが書く `bash <パス>/run-python.sh <パス>/dispatch.py …` の 2 つ。
    """
    skipped = []
    i = command_start(tokens, skipped=skipped)
    tokens = _opaque_heads(tokens, skipped)
    base = [re.split(r"[\\/]", t)[-1] for t in tokens[i:]]
    if not base or not (base[0] == DISPATCH_SCRIPT or INTERPRETER_RE.match(base[0])):
        return None
    for j, name in enumerate(base):
        if name == DISPATCH_SCRIPT:
            return tokens[:i + j], tokens[i + j + 1:]
    return None


def global_flag_width(tok):
    """tok が値を取る gh の全体の旗なら、旗と値で飛ばす語の数(値が次の語なら 2・融合形なら 1)。違えば 0。
    -R o/r・--repo=o/r・-Ro/r のどれでも来る(gh は pflag の融合形を受ける)。"""
    if tok in GLOBAL_VALUE_FLAGS:
        return 2
    return int(any(tok.startswith(f + "=") or (not f.startswith("--") and tok.startswith(f)) for f in GLOBAL_VALUE_FLAGS))


def subcommand(args):
    """引数列の先頭の位置引数(最大 2 語)。旗の意味が api 系かどうかで変わるため先に確定する。

    先頭に知らない旗があってサブコマンドを特定できないときは None を返す。空タプルと
    区別するのは、「投稿でないと分かった」と「投稿かどうか判らなかった」を混ぜないため——
    混ぜると後者が黙って allow に落ちる。gh に組み込みの別名(`pr new`・`gist ls` など)は本当の名前に直して返す(SUB_ALIASES)。
    """
    words, i = [], 0
    while i < len(args) and len(words) < 2:
        tok = args[i]
        width = global_flag_width(tok)
        if width:
            i += width
            continue
        if words == ["api"] and tok.startswith("-") and tok != "-":
            name = tok.split("=", 1)[0]
            if name in API_BOOL_FLAGS:
                i += 1
                continue
            if name in API_VALUE_FLAGS:
                i += 1 if "=" in tok else 2
                continue
            if not tok.startswith("--") and tok[:2] in API_VALUE_FLAGS:   # -XPOST・-fbody=… の融合形
                i += 1
                continue
        if tok.startswith("-") and tok != "-":
            return None
        words.append(tok)
        i += 1
    return SUB_ALIASES.get(tuple(words), tuple(words))


class BodySink:
    """本文旗の値を判定して積む口。積んだ物は candidates(読ませる本文候補)と blocked(検査できない本文の説明)。

    gh の引数列(classify)と works-dispatch の送るコマンド(classify_dispatch)が同じ口で積む——ファイル・変数・
    標準入力の倒れ方を 2 か所に書くと、片方だけ外れる。引数の意味は classify と同じ。
    """

    def __init__(self, heredoc_bodies, live_substitution, ctx, live_variable):
        self.heredoc_bodies, self.live_substitution, self.ctx, self.live_variable = (
            heredoc_bodies, live_substitution, ctx, live_variable)
        self.candidates, self.blocked = [], []
        # live_substitution は真偽か、展開される置換の頭の並び(live_substitutions)。並びなら、値の途中の置換も見分ける
        self.heads = live_substitution if isinstance(live_substitution, list) else []

    def _file_failed(self, why):
        """本文ファイルを読まなかった理由を blocked へ積む(理由ごとに直し方が違うので語を分ける)。"""
        blocked = self.blocked
        if why == "path":
            blocked.append("本文ファイルのパスが決まらない")
        elif why == "writer":
            blocked.append("本文ファイルを同じコマンドの中で書き換えうる")
        elif why == "notreg":
            blocked.append("本文ファイルが通常のファイルでない")
        elif why == "large":
            blocked.append("本文ファイルが上限より大きい")
        elif why == "utf8":
            blocked.append("本文ファイルが UTF-8 でない")
        elif why == "unreadable":
            blocked.append("本文ファイルを読めない")
        elif why == "expand":
            blocked.append("区切りを引用しないヒアドキュメントの展開")
        else:   # ctx の無い呼び手(destgate)
            blocked.append("実ファイル指定")

    def _read_file(self, value):
        """本文ファイルの中身。読めなければ理由を blocked へ積んで None。"""
        text, why = self.ctx.read(value) if self.ctx else (None, "noctx")
        if text is None:
            self._file_failed(why)
        return text

    def add(self, kind, value):
        """本文旗 1 つ分を判定し、candidates(読ませる)か blocked(止める)へ必ず積む。

        積まないのは「本文でないと確かめた」ときだけで、それは not_body で明示する。
        main() は候補も blocked も無い状態を「投稿でない」と読んで allow するので、
        積み忘れは取り損ねを黙って素通しにする——`--input -` でヒアドキュメントを
        取り損ねた投稿が実際にこの形で allow に落ちていた(回帰テストは tests/run.sh)。
        """
        candidates, blocked = self.candidates, self.blocked
        mark = len(candidates) + len(blocked)
        not_body = False
        if ANSI_C_MARK in value:
            # $'…' の中身を開けなかった(\c・UTF-8 にならない字。shield_heredocs の _ansi_c)。字のままでは出る本文と違う
            blocked.append("$'…' の引用を読めない")
        elif kind == "json":
            not_body = self._add_json(value)
        elif kind == "text":
            self._add_text(value)
        elif kind == "file":
            self._add_file(value)
        if not not_body and len(candidates) + len(blocked) == mark:
            # 引き金は 2 つ: 表に知らない種別が足された・分岐が倒れ先を書き忘れた。
            blocked.append("本文旗の値を判定できない")

    def _add_json(self, value):
        """gh api --input の値。本文らしい長さの文字列を持たない JSON だった(本文でないと確かめた)なら真。"""
        candidates, blocked = self.candidates, self.blocked
        not_body = False
        # gh api --input の中身は本文とは限らない(secrets の暗号値・設定の JSON 等)。
        # 本文の位置(.body と review の comments[].body)の中身だけを読ませる。
        if value in ("-", ""):
            raws = self.heredoc_bodies
            if any(isinstance(b, Expands) for b in raws):
                self._file_failed("expand")
                raws = []
            elif not raws:
                # パイプ・別プロセスからの stdin と、ヒアドキュメントを取り損ねた形は
                # ここでは区別できない。兄弟の file 分岐と同じ向きに倒す。
                blocked.append("別プロセスからの stdin 渡し")
        else:
            raws = [t for t in (self._read_file(value),) if t is not None]
        for raw in raws:
            body, why = json_bodies(raw)
            if why == "json":
                blocked.append("JSON として読めない --input")
            elif why == "pos":
                # 本文の位置の外に長い文字列がある。投稿本文なのか設定値なのか
                # 判らないので、読み役へ送らず「検査できない」として止める。
                blocked.append("JSON の本文の位置を特定できない")
            elif body is not None:
                candidates.append(body)
            else:
                not_body = True  # 本文らしい長さの文字列を持たない JSON
        return not_body

    def _add_text(self, value):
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

    def _add_file(self, value):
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

    def field(self, typed, value):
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


def dispatch_flag(tok):
    """dispatch.py の引数の語 1 つ → (本文を運ぶ旗の正しい綴り, = の後の値か None)。本文の旗でなければ (None, None)。"""
    if not tok.startswith("--") or tok == "--":
        return None, None
    name, val = tok.split("=", 1) if "=" in tok else (tok, None)
    hits = [f for f in DISPATCH_BODY_FLAGS if f.startswith(name)]
    return (hits[0], val) if len(hits) == 1 else (None, None)


def dispatch_mode(args):
    """dispatch.py の引数列から、何を送るか("deliver"・"ask"・"note"・"task" と宛先)。log と前の回の記録の鍵に使う。"""
    for i, tok in enumerate(args):
        name, val = tok.split("=", 1) if "=" in tok else (tok, None)
        for mode in ("--deliver", "--ask", "--note", "--task"):
            if len(name) > 3 and mode.startswith(name):
                where = val if val is not None else (args[i + 1] if i + 1 < len(args) else "")
                return (DISPATCH_SUB, mode[2:], os.path.basename(where) if mode == "--deliver" else where)
    return (DISPATCH_SUB,)


def classify_dispatch(args, heredoc_bodies, live_substitution=False, ctx=None, live_variable=True):
    """works-dispatch の dispatch.py の引数列から (本文候補, 検査できない本文の説明) を返す。引数の意味は classify と同じ。"""
    heredoc_bodies = own_heredocs(args, heredoc_bodies)
    sink = BodySink(heredoc_bodies, live_substitution, ctx, live_variable)
    candidates, blocked, add = sink.candidates, sink.blocked, sink.add
    if "--" in args:
        args = args[:args.index("--")]   # argparse は -- より後を旗と読まない
    if any(t in ("--help", "-h") or (len(t) > 3 and DRY_RUN.startswith(t)) for t in args):
        return candidates, blocked   # argparse が案内を出して終わるか、送らずに並べるだけ
    i = 0
    while i < len(args):
        flag, val = dispatch_flag(args[i])
        if flag:
            if val is None and i + 1 < len(args):
                i += 1
                val = args[i]
            add(DISPATCH_BODY_FLAGS[flag], val or "")
        i += 1
    return candidates, blocked


def _body_flag(tok):
    """tok が gh の本文の旗(--body・-b・--body-file・-F。値の融合形も)か。"""
    return (tok in ("--body", "-b", "--body-file", "-F") or tok.startswith(("--body=", "--body-file="))
            or (not tok.startswith("--") and tok[:2] in ("-b", "-F")))


def fed_word_risk(args, sub):
    """1 語の中に差し込む語(FED_WORD)が、投稿の中身か宛先を変えうる所に在るか。

    変えうるのは: サブコマンドの語(`xargs -I view gh pr view …` は gh pr comment にもなる。api は先頭の api だけ。宛先のパスは
    位置引数)・旗の語の中(`--body={}`)・旗の直後の語(旗の値。-R の値・-f body={} も)・-- の前の語の頭(差し込む語が - で
    始まれば旗になる。FED_COMMENT_SUBS で、後ろに本文の旗が見えているときは除く)。語の途中(`repos/o/r/pulls/{}/comments`)と
    -- の後ろの位置引数は、旗にならないので通す。"""
    if not any(FED_WORD in a for a in args):
        return False
    is_api = sub[:1] == ("api",)
    if any(FED_WORD in w for w in (sub[:1] if is_api else sub)):
        return True
    ddash, prev_flag = False, False
    for i, t in enumerate(args):
        if t == "--" and not ddash:
            ddash, prev_flag = True, False
            continue
        flag = not ddash and t.startswith("-") and t != "-"
        if FED_WORD in t:
            if flag or prev_flag:
                return True
            if not ddash and t.startswith(FED_WORD):
                later = args[i + 1:]
                later = later[:later.index("--")] if "--" in later else later
                if not (sub in FED_COMMENT_SUBS and any(_body_flag(w) for w in later)):
                    return True
        prev_flag = flag and "=" not in t and not (is_api and t in API_BOOL_FLAGS)
    return False


# 案内の旗(-h など)の直前に在っても、値を取らない旗(gh の --help で確かめた)。ここに無い旗の直後の -h は旗の値と見る
HELP_BOOL_FLAGS = {"--web", "--draft", "--public", "--fill", "--dry-run", "--yes", "--paginate", "--silent", "--verbose"}
HELP_BOOL_FLAGS_BY_SUB = {("gist", "create"): {"-p", "-w"}}
_BARE_FLAG_RE = re.compile(r"-[A-Za-z0-9]+|--[A-Za-z0-9][\w-]*")


def help_requested(args, sub):
    """gh が案内(--help・-h・--version)を出して終わり、投稿しないか。-- より後ろは見ない。

    値を取る旗の直後の語は、- で始まっても旗の値(gh の旗の読み方〔pflag〕は次の語を値に取る)なので、案内と見ない。
    値を取る旗の表は gh の版ごとに増えて追いつかないので、逆に、直前の語が = の無い旗(`-x`・`--xx`)なら、値を取らないと
    確かめた旗(HELP_BOOL_FLAGS)でない限り旗の値と見る(`--draft -h` のような値を取らない旗で止めすぎるのは許す)。
    前は値を取る旗の表で引き、表に無い `gh release create v1 --target -h --notes …`・`gh pr edit 1 --add-label -h --body-file a.md`
    の -h を案内と見て、本文を読まずに通していた"""
    bools = HELP_BOOL_FLAGS | HELP_BOOL_FLAGS_BY_SUB.get(sub, set())
    prev = None
    for t in args[:args.index("--")] if "--" in args else args:
        if t in HELP_FLAGS and (prev is None or prev in bools or not _BARE_FLAG_RE.fullmatch(prev)):
            return True
        prev = t
    return False


def classify(args, heredoc_bodies, live_substitution=False, ctx=None, live_variable=True):
    """gh の引数列から (本文候補, 検査できない本文の説明) を返す。

    ctx(BodyFiles)が有れば、本文ファイル・変数で書いた値を同じコマンドの中で静的に解いて読む。無ければ
    (destgate のように投稿かどうかだけを見る呼び手)、ファイルと変数は今までどおり検査できない側に倒す。
    live_variable はコマンドの中に展開される $名前 が在るか(無ければ本文の中の $ は字のまま)。
    """
    heredoc_bodies = own_heredocs(args, heredoc_bodies)
    # 倒れ先はすべて blocked.append に集める。テスト側が理由の一覧を実装から機械で読み、
    # 一つずつ実際に発火させて突合するため、ここだけは別経路(return の直書き)を作らない。
    # 縛れるのは倒れ先だけで、候補(candidates)側の網羅は機械では言えない——抽出した文字列が
    # 本文かどうかは判定できないので、候補を足す経路は人が読んで守る。
    # 試験は `blocked.append("…")` の形の字だけを集めるので、メソッドの中でも blocked の名前で積む(self.… で積まない)。
    sink = BodySink(heredoc_bodies, live_substitution, ctx, live_variable)
    _GhArgs(args, sink).read()
    return sink.candidates, sink.blocked


class _GhArgs:
    """classify の 1 回の読み。gh の引数列・サブコマンド・gh api の宛先の種類を持ち、本文の旗の値を sink(BodySink)に積む。
    段の順は、読みに進むかの判定(_posting)・旗(_flags)・位置引数が本文のサブコマンド(_positionals)・graphql(_graphql)。"""

    def __init__(self, args, sink):
        self.args, self.sink = args, sink
        self.n = len(args)
        self.sub = subcommand(args)
        self.is_api = self.is_graphql = self.is_gist = self.fed_path = False   # _posting が決める
        self.gql_fields = {}   # graphql の -f/-F のフィールド(名前 → (型付きか, 値))。query と変数を後でまとめて見る

    def read(self):
        """段を順に読み、本文の旗の値を sink に積む。"""
        if not self._posting():
            return
        self._flags()
        self._positionals()
        if self.is_graphql:
            self._graphql()

    def _posting(self):
        """本文を読みに進むか。進まないとき、検査できない物は blocked へ積む。gh api の宛先の種類もここで決める。"""
        args, sub, blocked = self.args, self.sub, self.sink.blocked
        if help_requested(args, sub):
            # --help・-h・--version は旗がどこに在っても gh が案内を出して終わる(投稿しない)。短いコマンドを解析の前に
            # 通していた頃は `gh --version` も通っていたので、ここで止めると逆戻りになる
            return False
        if sub is None:
            # サブコマンドが読めない以上、本文を運ぶ旗があるかも判らない。素通しにすると
            # 「読めなかった」が「投稿でない」に化けるので、検査できない側に倒す。
            blocked.append("サブコマンドを特定できない")
            return False
        if sub in NON_POSTING:
            return False  # 投稿でないので本文検出も検査もしない
        if sub not in FED_READ_SUBS and (any(FED_MARK in a for a in args) or fed_word_risk(args, sub)):
            # xargs・parallel・find -exec が足す語(gh_calls の FED_MARK・FED_WORD)は、本文の旗にも本文ファイルの名前にもなりうる
            blocked.append("xargs・find -exec などが足す引数")
            return False
        self.is_api = sub[:1] == ("api",)
        self.is_graphql = self.is_api and len(sub) > 1 and api_is_graphql(sub[1])
        # gist の作成・書き換え(POST gists・PATCH gists/<id>)は、ファイルの中身(files[<名前>][content])が本文。前は body の
        # フィールドだけを見て、`gh api gists -f 'files[notes.md][content]=…' -F public=true` を読まずに通していた(gh gist create の
        # ファイルは読んでいる)。GitHub Enterprise Server の REST の頭(https://<host>/api/v3/)は落として見る(api_is_graphql と同じ。
        # 前は `gh api https://ghe.example.com/api/v3/gists -f 'files[a.md][content]=…'` を gist と見ず、中身を読まずに通していた)
        self.is_gist = self.is_api and len(sub) > 1 and api_is_gist(sub[1])
        # xargs -I・find -exec の {} などが宛先のパス(? より前)に差し込む語(FED_WORD)は、`graphql`・`gists` にも `../../graphql` にも
        # なり、宛先の種類(REST・graphql・gist)を変えうる。種類は埋める前のパスで決めているので、埋めた後に種類を変えると本文になる
        # 物(graphql の query・gist のファイルの中身)を運ぶときと、埋める前のパスで graphql か gist と決めたときは止める。前は
        # `echo graphql | xargs -I{} gh api /{} -f query='mutation{…}'` を REST と見て、mutation の本文を読まずに通していた。
        # 語の途中の {} の読むだけの宛先(`repos/o/r/pulls/{}/comments`)と、REST の body のフィールドは今までどおり読む。
        # 埋める前のパスが gist のときは止めずに読む: ファイルの中身は下のフィールドの読みで止め、body のフィールドは gist でも読むので、
        # 埋めた後に REST の投稿になっても本文は読める。前はここで一律に止め、読むだけの `… | xargs -I{} gh api gists/{}` と、
        # 本文を読めていた `xargs -I{} gh api gists/{}/comments -f body=…` まで止めていた。graphql は変数のフィールドを本文と読まない
        # (`graphql/{}/.. -f body=…` は埋めた後に REST の投稿になりうる)ので、今までどおり止める
        self.fed_path = self.is_api and len(sub) > 1 and FED_WORD in re.split(r"[?#]", sub[1], maxsplit=1)[0]
        if self.fed_path and self.is_graphql:
            blocked.append("xargs・find -exec などが足す引数")
            return False
        return True

    def _flags(self):
        """旗を左から読み(-- より後ろは位置引数)、本文の旗の値を積む。gh api の旗は _api_flag、ほかは _gh_flag。"""
        args, n = self.args, self.n
        i, seen_ddash = 0, False
        while i < n:
            tok = args[i]
            if tok == "--":
                seen_ddash = True
            elif not seen_ddash and tok.startswith("-") and tok != "-":
                name, val = tok, None
                if tok.startswith("--") and "=" in tok:
                    name = tok.split("=", 1)[0]
                    val = word_tail(tok, len(name) + 1)   # 値の側に語の印(mark_words)を残す
                elif not tok.startswith("--") and len(tok) > 2:
                    name, val = tok[:2], word_tail(tok, 2)  # -b本文 の密着形
                if self.is_api:
                    i = self._api_flag(i, name, val)
                else:
                    i = self._gh_flag(i, name, val)
            i += 1

    def _api_flag(self, i, name, val):
        """gh api の旗 1 つ。-f・-F のフィールドのうち本文の物と、--input の中身を積む。graphql のフィールドは積まずに gql_fields に
        溜める(_graphql が後でまとめて読む)。値に次の語を取ったら、その位置を返す。"""
        args, n, add = self.args, self.n, self.sink.add
        blocked, fed_path, is_graphql, is_gist = self.sink.blocked, self.fed_path, self.is_graphql, self.is_gist
        if name in ("-f", "-F", "--field", "--raw-field"):
            if val is None and i + 1 < n:
                i += 1
                val = args[i]
            if val and "=" in val:
                key = val.split("=", 1)[0]
                fval = word_tail(val, len(key) + 1)
                typed = name in ("-F", "--field")
                if fed_path and (key == "query" or GIST_CONTENT_RE.fullmatch(key)):
                    blocked.append("xargs・find -exec などが足す引数")
                elif is_graphql:
                    self.gql_fields[key] = (typed, fval)
                elif key == "body" or key.endswith("[body]") or (is_gist and GIST_CONTENT_RE.fullmatch(key)):
                    # comments[][body] は review の行コメント(gh api の配列のフィールドの書き方)
                    if typed and fval.startswith("@"):
                        add("file", "@-" if fval == "@-" else fval[1:])
                    else:
                        add("text", fval)
        elif name == "--input":
            if val is None and i + 1 < n:
                i += 1
                val = args[i]
            add("json", val or "")
        return i

    def _gh_flag(self, i, name, val):
        """gh api でないサブコマンドの旗 1 つ。本文の旗(LONG_TEXT_FLAGS・SHORT_TEXT_FLAGS)なら値を積む。値に次の語を取ったら、
        その位置を返す。"""
        args, n, sub, add = self.args, self.n, self.sub, self.sink.add
        kind = LONG_TEXT_FLAGS.get(name)
        if (name, sub) in LONG_FLAG_NOT_BODY:
            kind = None
        if kind is None and name in SHORT_TEXT_FLAGS:
            short_kind, posting = SHORT_TEXT_FLAGS[name]
            kind = short_kind if sub in posting else None
        if kind:
            if val is None and i + 1 < n:
                i += 1
                val = args[i]
            add(kind, val or "")
        return i

    def _positionals(self):
        """位置引数が本文かファイルの名前になるサブコマンド(gh gist create・edit と gh agent-task create)の本文を積む。"""
        args, sub, add = self.args, self.sub, self.sink.add
        # gist は本文旗を持たず、位置引数(- は stdin)が本文そのもの。
        # -d/--desc・-f/--filename は値を取るので、その値を位置引数と数えない。
        # ファイルの名前が 1 つも無ければ、gh は - と同じに標準入力を読む(`cat a.md | gh gist create`。cli/cli の
        # pkg/cmd/gist/create/create.go)。名前が在れば、- の無い限り標準入力を読まないので、ヒアドキュメントは名前の代わりに読まない。
        # 前は名前の無い形を本文と見ず、標準入力の中身を読まずに通し、`gh gist create a.md <<'E' 短い字 E` はヒアドキュメントだけを読んでいた。
        # 名前のファイルは、--body-file のファイルと同じ読み方(BodySink._read_file。読めない・glob のまま・同じコマンドの中で書き換えうるなら
        # 止める)で 1 つずつ読む。前は手元のファイルを読まずに一律に止め、gh の help の例の `gh gist create hello.py -d …` まで止めていた
        if sub == ("gist", "create"):
            files = gist_positionals(args, GIST_VALUE_FLAGS[sub])[0]
            if not files or "-" in files:
                add("file", "-")
            for name in dict.fromkeys(t for t in files if t != "-"):
                add("file", name)
        # gh gist edit は、id の後ろの位置引数(- は stdin)の中身で -f のファイル(無ければ gist の唯一のファイル)を置き換え、-a は
        # そのファイルを足す(位置引数が無ければ -a の名前の手元のファイルを読む。cli/cli の pkg/cmd/gist/edit/edit.go)。中身は
        # gist create の位置引数と同じに読む(- はヒアドキュメント、手元のファイルは --body-file と同じに読む)。前はどちらも読まず、
        # `gh gist edit <id> -f a.md x.md` で gist の中身を読まずに通していた。位置引数も -a も無い形(エディタで直す)と、
        # -d(説明)・-r(ファイルを消す)だけの形は、gist create の -d と同じく本文と見ない
        if sub == ("gist", "edit"):
            pos, flags = gist_positionals(args, GIST_VALUE_FLAGS[sub])
            # -a の値は、位置引数が無ければ手元のファイルの名前(- でも標準入力でなく、- という名前のファイル)。位置引数は 2 つまでで、
            # 3 つ目からは gh が止まるが、在れば読む(止める側に倒す)
            if len(pos) > 1:
                for name in dict.fromkeys(pos[1:]):
                    add("file", name)
            elif "-a" in flags:
                add("file", "./-" if flags["-a"] == "-" else flags["-a"])

        # gh agent-task create(GitHub Copilot のエージェントに仕事を渡す。本文は GitHub へ出る)は、位置引数の 1 つ目が仕事の説明の本文で、
        # -F・--from-file のファイル(- は標準入力)からも読む(gh 2.102.0 の `gh agent-task create --help`)。-b は --base(ブランチ)で
        # 本文でない。前はどちらも読まず、未検査の説明を外へ出していた(持ち主 2026-11-01、タスク 76475f)。説明もファイルも無い形は
        # エディタで書くので、gh pr create --fill と同じく本文と見ない
        if sub == AGENT_TASK_CREATE:
            pos, flags = agent_task_parts(args)
            for text in pos[:1]:
                add("text", text)
            if "-F" in flags:
                add("file", flags["-F"])

    def _graphql(self):
        """gh api graphql。query を読み、mutation なら本文のフィールドの値だけを候補に積む。"""
        candidates, blocked = self.sink.candidates, self.sink.blocked
        gql_fields, field = self.gql_fields, self.sink.field
        query = None
        if "query" in gql_fields:
            # query も本文の旗と同じ決まりで読む(変数・置換・ファイル・@-)。読めなければ mutation かも分からないので止める
            query = field(*gql_fields.pop("query"))
            if query is None:
                blocked.append("graphql の query を読めない")
        if query and re.search(r"\bmutation\b", query):
            # mutation が本文を運ぶのは body(と readme)のフィールドだけ。フィールドの値だけを抜き、ほかのフィールド(ID・トークン・
            # 設定値)は読み役へ送らない。フィールドを持たない mutation(resolveReviewThread など)は投稿でない——
            # 一律で止めていた頃は、これが往復の 57 件を生んでいた。
            texts = graphql_bodies(query, gql_fields, field)
            if texts is None:
                blocked.append("graphql mutation の本文を取り出せない")
            elif texts:
                candidates.append("\n\n".join(texts))


# gh gist create・edit の旗のうち値を取る物(gh 2.102.0 の `gh gist create --help`・`gh gist edit --help`)。長い形 → 短い形。
# 値を位置引数と数えない
GIST_VALUE_FLAGS = {
    ("gist", "create"): {"-d": "-d", "--desc": "-d", "-f": "-f", "--filename": "-f"},
    ("gist", "edit"): {"-a": "-a", "--add": "-a", "-d": "-d", "--desc": "-d", "-f": "-f", "--filename": "-f",
                       "-r": "-r", "--remove": "-r"},
}


# gh agent-task create の旗のうち値を取る物(gh 2.102.0 の `gh agent-task create --help`)。長い形 → 短い形。--follow は値を取らない。
# -R はサブコマンドの後ろにも書けるので、ここで値ごと読み飛ばす(位置引数と数えない)
AGENT_TASK_CREATE = ("agent-task", "create")
AGENT_TASK_VALUE_FLAGS = {"-b": "-b", "--base": "-b", "-a": "-a", "--custom-agent": "-a", "-F": "-F", "--from-file": "-F",
                          "-R": "-R", "--repo": "-R"}


def agent_task_parts(args):
    """gh agent-task create の (位置引数の列, 値を取る旗の値)。1 つ目の位置引数が仕事の説明の本文。"""
    return gist_positionals(args, AGENT_TASK_VALUE_FLAGS)


def gist_positionals(args, value_flags):
    """gh gist のサブコマンド語より後ろの (位置引数の列〔ヒアドキュメントの印を除く〕, 値を取る旗の値〔短い形 → 最後の値〕)。

    値を取る旗は、離れた形(`-f a.md`)・融合形(`-fa.md`・`-f=a.md`・`--filename=a.md`)のどちらも読む。-- の後ろは全部位置引数。
    短い旗は、gh の旗の読み方(pflag)と同じく束ねた形(`-pf a.md`・`-wd 説明`)を 1 字ずつ読む。値を取らない字(-p・-w など)は
    飛ばし、値を取る字はそこで語の残りか次の語を値に取る。前は語の頭の 2 字だけを見て、`cat long.md | gh gist create -pf short.md`
    の short.md を位置引数(読むファイル)と読み、gh が出す標準入力を読まずに通していた"""
    pos, flags, seen, i, ddash = [], {}, 0, 0, False
    while i < len(args):
        tok = args[i]
        if seen < 2:
            width = global_flag_width(tok)
            if width:
                i += width
                continue
            seen += 1
        elif tok == "--" and not ddash:
            ddash = True
        elif not ddash and tok.startswith("--"):
            name = tok.split("=", 1)[0]
            if name in value_flags:
                if tok != name:
                    flags[value_flags[name]] = tok[len(name) + 1:]
                elif i + 1 < len(args):
                    i += 1
                    flags[value_flags[name]] = args[i]
        elif not ddash and tok.startswith("-") and tok != "-":
            for k in range(1, len(tok)):
                name, rest = "-" + tok[k], tok[k + 1:]
                if name in value_flags:
                    if rest:
                        flags[value_flags[name]] = rest[1:] if rest.startswith("=") else rest
                    elif i + 1 < len(args):
                        i += 1
                        flags[value_flags[name]] = args[i]
                    break
                if rest.startswith("="):
                    break   # `-p=true` の = の後ろは -p の値
        elif not tok.startswith("__HEREDOC"):
            pos.append(tok)
        i += 1
    return pos, flags


# gh api の gist のファイルの中身のフィールド(files[<名前>][content]。https://docs.github.com/rest/gists/gists#create-a-gist)
GIST_CONTENT_RE = re.compile(r"files\[[^\]]*\]\[content\]")


def api_endpoint_path(endpoint):
    """gh api の宛先が送る先の URL のパスの語の列(ホストと ? 以降を落とし、%xx を解き、. と .. を畳んだ物)と、. か .. を畳んだか。"""
    # maxsplit は名前で渡す(位置で渡すと Python 3.13 から DeprecationWarning が出る)
    path = re.split(r"[?#]", re.sub(r"(?i)^[a-z][a-z0-9+.-]*://[^/]*", "", endpoint), maxsplit=1)[0]
    segs, dotted = [], False
    for seg in urllib.parse.unquote(path).split("/"):
        if seg in (".", ".."):
            dotted = True
            if seg == ".." and segs:
                segs.pop()
        elif seg:
            segs.append(seg)
    return segs, dotted


def api_is_gist(endpoint):
    """gh api の宛先が gist(`gists`・`gists/<id>`。GitHub Enterprise Server の `api/v3/gists` も)か。大文字・小文字は分けない"""
    segs = [seg.lower() for seg in api_endpoint_path(endpoint)[0]]
    return (segs[2:] if segs[:2] == ["api", "v3"] else segs)[:1] == ["gists"]


def api_is_graphql(endpoint):
    """gh api の宛先が GitHub の GraphQL か。gh は `graphql` の 1 語だけを GraphQL と見て変数をまとめるが、ほかの綴り(`/graphql`・
    `https://api.github.com/graphql`・`x/../graphql`)も、REST の頭(https://api.github.com/。GitHub Enterprise Server は
    https://<host>/api/v3/)に付けるか、そのまま送るので、同じ GraphQL へ届く(cli/cli の pkg/cmd/api/http.go の httpRequest)。
    前は `graphql` の 1 語だけを見て、ほかの綴りの mutation の本文を REST の投稿と読み、読まずに通していた。大文字・小文字は分けない"""
    segs = [seg.lower() for seg in api_endpoint_path(endpoint)[0]]
    return segs in (["graphql"], ["api", "graphql"], ["api", "v3", "graphql"])


# graphql の mutation で本文を運ぶフィールド。`$body:`(変数の宣言)はフィールドではないので、直前の $ と語の字を除く
GQL_BODY_FIELD_RE = re.compile(r"""(?<![\w$])(?:body|readme)\s*:\s*""")
GQL_STRING_RE = re.compile(r'"""(.*?)"""|"((?:[^"\\]|\\.)*)"|\$([A-Za-z_]\w*)', re.S)


def graphql_bodies(query, fields, field):
    """mutation の本文のフィールドの値の列。値が決まらないフィールドが 1 つでも在れば None(止める)。

    値はブロック文字列・文字列・変数($名前 は -f/-F の同じ名前のフィールド)。変数として使われなかった
    body・…[body] のフィールド(input[body]= のように入れ物ごと渡す形)も本文として読む。フィールドの値は
    field(BodySink.field。型付きか, 値)で、本文の旗と同じ決まりで読む。
    """
    texts, used = [], set()
    for m in GQL_BODY_FIELD_RE.finditer(query):
        v = GQL_STRING_RE.match(query, m.end())
        if v is None:
            return None   # 入れ物の変数・列挙など、文字列でない値
        if v.group(1) is not None:
            texts.append(v.group(1))
        elif v.group(2) is not None:
            try:
                texts.append(json.loads('"%s"' % v.group(2)))
            except ValueError:
                texts.append(v.group(2))
        else:
            name = v.group(3)
            if name not in fields:
                return None
            used.add(name)
            texts.append(field(*fields[name]))
    for key, value in fields.items():
        if key not in used and (key == "body" or key.endswith("[body]")):
            texts.append(field(*value))
    if any(t is None for t in texts):
        return None
    return texts


def json_bodies(raw):
    """--input の JSON → (本文, 理由)。本文を持たないと確かめたら (None, None)。理由は json・pos。

    本文の位置は .body と、review の行コメント comments[].body。.body だけを見ていた頃は、行コメントが
    読まれずに出ていた(27 件。.body が空の review も在った)。読ませるのは 1 本にまとめた全部——
    最長の 1 本だけを読ませる決まり(main)で行コメントが落ちないように。位置の外に長い文字列が残れば、
    本文なのか設定値なのか判らないので止める。
    """
    try:
        obj = json.loads(raw)
    except ValueError:
        return None, "json"
    texts, rest = [], obj
    if isinstance(obj, dict):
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
    if json_has_long_text(rest):
        return None, "pos"
    if not texts:
        return None, None
    return "\n\n".join(t for t in texts if t.strip()), None


def json_has_long_text(obj, limit=200):
    """JSON のどこかに本文らしい長さの文字列があるか(位置は問わない)。"""
    if isinstance(obj, str):
        return len(obj.strip()) >= limit
    if isinstance(obj, dict):
        return any(json_has_long_text(v, limit) for v in obj.values())
    if isinstance(obj, list):
        return any(json_has_long_text(v, limit) for v in obj)
    return False
