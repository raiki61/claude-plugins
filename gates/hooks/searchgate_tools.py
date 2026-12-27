"""searchgate の探すツールごとの引数の読み: find・bfs・fd・rg・grep -r の起点、前置(nice・sudo・xargs・parallel など)を
越えた走るコマンド、殻(bash -c・標準入力)に渡す中身。前段の粗選別の has_search_word もここに在る。
"""
import itertools
import math
import os
import posixpath
import re
import shlex

from searchgate_limits import PARALLEL_MAX


FIND = {"find", "bfs", "gfind"}

GREP = {"grep", "egrep", "fgrep", "ggrep", "rgrep"}

FD = {"fd", "fdfind"}

RG = {"rg"}

SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}

# 後ろに走らせるコマンドを取る前置。coldread の command_start が飛ばす物(env・timeout など)のほかに、ここで越える
# 前置の旗のうち値を取る物(値ごと飛ばす)。旗と数(chrt の優先度・nice -19)を飛ばした次の語を、走るコマンドと見る
HOPS = {"nice": {"-n"}, "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}, "doas": {"-u", "-C"},
        # xargs は GNU と BSD の値を取る旗(GNU の長い形も)。-e・-i・-l と --eof・--replace・--max-lines の値は
        # = か語に付けてだけ渡る
        "xargs": {"-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "-J", "-R", "-S", "--arg-file", "--delimiter",
                  "--max-args", "--max-procs", "--max-chars", "--process-slot-var"},
        "caffeinate": {"-t", "-w"},
        # GNU parallel。後ろのコマンドの引数は ::: の後ろの値を足した物(parallel_words)。旗は parallel の
        # options_completion_hash の =s・=i の物と、:s の -i・-e・--replace・--eof(Getopt::Long は次の語を値に取る)。
        # :f の -l・--max-lines は数のときだけ次の語を取る(数は after_hop が飛ばす)ので入れない
        "parallel": {"-a", "-B", "-C", "-D", "-d", "-E", "-e", "-H", "-I", "-i", "-J", "-j", "-L", "-N", "-n", "-P",
                      "-S", "-s", "-U", "-W", "--arg-file", "--arg-file-sep", "--arg-sep", "--argfile", "--argfilesep",
                      "--argsep", "--basefile", "--basenameextensionreplace", "--basenamereplace", "--bf", "--bin",
                      "--block", "--block-size", "--block-timeout", "--blocksize", "--blocktimeout", "--bner", "--bnr",
                      "--bt", "--col-sep", "--colsep", "--combine-exec", "--combine-executable", "--combineexec",
                      "--combineexecutable", "--compressprogram", "--ctag-string", "--ctagstring", "--debug",
                      "--decompressprogram", "--delay", "--delimiter", "--dirnamereplace", "--dnr", "--env", "--eof",
                      "--er", "--extensionreplace", "--filter", "--group-by", "--groupby", "--halt", "--halt-on-error",
                      "--haltonerror", "--header", "--id", "--jl", "--joblog", "--jobs", "--limit",
                      "--linkinputsource", "--load", "--match", "--max-args", "--max-chars", "--max-procs",
                      "--max-replace-args", "--maxargs", "--maxchars", "--maxprocs", "--maxreplaceargs", "--memfree",
                      "--memsuspend", "--milestone", "--min-version", "--minversion", "--ms", "--nice", "--parens",
                      "--process-slot-var", "--processslotvar", "--profile", "--recend", "--recstart", "--replace",
                      "--res", "--result", "--results", "--retries", "--return", "--rpl", "--rsync-opts",
                      "--rsyncopts", "--semaphore-name", "--semaphore-timeout", "--semaphorename",
                      "--semaphoretimeout", "--seqreplace", "--shard", "--shell-completion", "--shellcompletion",
                      "--slf", "--slotreplace", "--sql", "--sql-and-worker", "--sql-master", "--sql-worker",
                      "--sqlandworker", "--sqlmaster", "--sqlworker", "--ssh", "--ssh-delay", "--sshdelay",
                      "--sshlogin", "--sshloginfile", "--st", "--tag-string", "--tagstring", "--tempdir", "--template",
                      "--term-seq", "--termseq", "--tf", "--timeout", "--tmpdir", "--tmpl", "--total", "--total-jobs",
                      "--totaljobs", "--transfer-file", "--transfer-files", "--transferfile", "--transferfiles",
                      "--trc", "--trim", "--usecompressprogram", "--usedecompressprogram", "--wd", "--work-dir",
                      "--workdir", "--xapplyinputsource"},
        "stdbuf": {"-i", "-o", "-e"}, "ionice": {"-c", "-n", "-p"}, "taskpolicy": {"-c", "-t", "-l", "-p"},
        "arch": set(), "chrt": set(), "builtin": set()}


# 前段の粗選別: 探すツールの語もシェルの入れ子も無いコマンドは、解析部を読み込まずに通す(Bash のたびに走るので)
# grep は再帰の旗の在るときだけ読む(`| grep foo` のたびに解析部を読み込まない)。Claude Code の grep は ugrep で走り、
# -NUM(-5・-5r)と --depth も下をたどるので、数の旗も読む。旗を引用符で囲んでも('-r')シェルは同じに渡す
WORD_RE = re.compile(r"(?<![\w.-])(?:find|bfs|gfind|fd|fdfind|rg|rgrep)(?![\w.-])"
                     r"|(?<![\w.-])(?:e?grep|fgrep|ggrep)(?![\w.-]).*?(?:\s['\"]?-[A-Za-z0-9]*[rRd0-9]|--recursive"
                     r"|--dereference-recursive|--directories|--depth)", re.S)


def has_search_word(text):
    """text に探すツールの語が在るか。bash -c・eval・$( ) の中も、字としては同じ文字列に在る。`printf 'cd /\\nfind .' | sh` の \\n は
    改行と見る。"""
    return bool(WORD_RE.search(text.replace("\\n", "\n").replace("\\t", "\t")))


def scan(args, short_val, long_val):
    """旗と位置引数を分ける → (旗の (名前, 値) の列, 位置引数の列)。-abc の束ね・--x=v・-- の後を読む。"""
    opts, pos, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos += args[i + 1:]
            break
        if a == "-" or not a.startswith("-"):
            pos.append(a)
        elif a.startswith("--"):
            name, eq, val = a.partition("=")
            if not eq and name in long_val:
                i, val = _next_word(args, i)
            opts.append((name, val))
        else:
            i = _scan_short(args, i, short_val, opts)
        i += 1
    return opts, pos


def _next_word(args, i):
    """旗が値に取る、args[i] の次の語 → (その位置, 語。無ければ空の字)。"""
    return i + 1, args[i + 1] if i + 1 < len(args) else ""


def _scan_short(args, i, short_val, opts):
    """scan の、束ねた短い旗の語 args[i]。旗を opts に足し、読み終えた語の位置(次の語を値に取ったなら、その位置)を返す。"""
    a = args[i]
    for j in range(1, len(a)):
        if a[j] in short_val:
            i, val = (i, a[j + 1:]) if a[j + 1:] else _next_word(args, i)
            opts.append(("-" + a[j], val))
            break
        opts.append(("-" + a[j], ""))
    return i


# find の式のうち値を取る物(値は起点でない)。-newerXY は FIND_NEWER_RE で見る。-fprintf は値を 2 つ取る
FIND_VALUE = {"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-lname", "-ilname", "-type", "-xtype",
              "-newer", "-anewer", "-cnewer", "-mnewer", "-Bnewer", "-maxdepth", "-mindepth", "-perm", "-size", "-user",
              "-group", "-uid", "-gid", "-regex", "-iregex", "-regextype", "-printf", "-fprint", "-fprint0", "-fls",
              "-samefile", "-inum", "-links", "-atime", "-ctime", "-mtime", "-Btime", "-amin", "-cmin", "-mmin", "-Bmin",
              "-used", "-context", "-files0-from", "-fstype", "-flags", "-xattrname", "-limit"}


FIND_NEWER_RE = re.compile(r"-newer[aBcmt][aBcmt]")

FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}


def find_starts(args):
    """find・bfs・gfind の起点。前の旗(-H -L -P -E -X -d -s -x -O3 -j8・値を取る -D -S・BSD の -f <起点>)の後、
    式(- か ( か ! で始まる語)の前までの語。起点が無ければ . (GNU と bfs の既定)。

    式の後ろの語も起点と読む: Claude Code は find を bfs で走らせ、bfs はどこに書いた起点もたどる(`find . -name x /`)。
    式の中では、値を取る旗の値(FIND_VALUE。`-path "/Users/me/*"` の型は起点でない)と、-exec などの後ろの ; か + までを飛ばす。"""
    starts = []
    i = _find_flags_end(args, starts)
    while i < len(args):
        a = args[i]
        if a in FIND_EXEC:
            i = exec_end(args, i)
        elif a in FIND_VALUE or FIND_NEWER_RE.fullmatch(a):
            i += 1
        elif a == "-fprintf":
            i += 2
        elif not a.startswith(("-", "(", "!", ")")) and a != ",":
            starts.append(a)
        i += 1
    return starts or ["."]


def _find_flags_end(args, starts):
    """find_starts の、式の前の旗(値を取る旗は値ごと)を読み終えた位置。BSD の -f <起点> の起点は starts に足す。"""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        a = args[i]
        if a == "--":   # 旗の終わり(BSD・GNU・bfs の find)。後ろは起点
            i += 1
            break
        if a in ("-D", "-S", "-f"):
            if a == "-f" and i + 1 < len(args):
                starts.append(args[i + 1])
            i += 2
        elif re.fullmatch(r"-[HLPEXdsx]+|-O\d*|-j\d+", a):
            i += 1
        else:
            break
    return i


def exec_end(args, i):
    r"""args[i] の -exec などを閉じる語(; か、{} の直後の +)の位置。閉じが無ければ len(args)。+ は {} の直後でだけ閉じる
    (前は + の語で閉じたと見て、`find . -exec rg + -newer / \;` の / を見落とした。glued_find_args と同じ読み方)。"""
    j = i + 1
    while j < len(args) and not (args[j] == ";" or (args[j] == "+" and args[j - 1] == "{}")):
        j += 1
    return j


def find_execs(args):
    """find の -exec・-ok(cwd で走る)と -execdir・-okdir(見つけた物の所で走る)の後ろのコマンド → (語の列, 所で走るか) の列。"""
    out, i = [], 0
    while i < len(args):
        if args[i] in FIND_EXEC:
            j = exec_end(args, i)
            out.append((args[i + 1:j], args[i].endswith("dir")))
            i = j
        i += 1
    return out


FD_SHORT = set("etEdjSocxX")

FD_LONG = {"--extension", "--type", "--exclude", "--max-depth", "--min-depth", "--exact-depth", "--threads", "--size",
           "--owner", "--color", "--changed-within", "--changed-before", "--max-results", "--ignore-file",
           "--path-separator", "--batch-size", "--format", "--search-path", "--base-directory", "--exec", "--exec-batch"}


RG_SHORT = set("ABCefgtTmjMEdr")

RG_LONG = {"--after-context", "--before-context", "--context", "--regexp", "--file", "--glob", "--iglob", "--type",
           "--type-not", "--type-add", "--type-clear", "--max-count", "--threads", "--max-columns", "--encoding",
           "--max-depth", "--replace", "--sort", "--sortr", "--pre", "--pre-glob", "--context-separator",
           "--field-context-separator", "--field-match-separator", "--path-separator", "--max-filesize",
           "--dfa-size-limit", "--regex-size-limit", "--engine", "--colors", "--color", "--ignore-file",
           "--hyperlink-format", "--hostname-bin"}


GREP_SHORT = set("efmABCdD")

GREP_LONG = {"--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context", "--directories",
             "--devices", "--include", "--exclude", "--exclude-dir", "--exclude-from", "--label", "--binary-files", "--depth"}


# fd の -x・-X の後ろのコマンドの、見つけた物に置き換える印(fd の README の「Placeholder syntax」)
FD_PLACEHOLDER_RE = re.compile(r"\{(?:/|//|\.|/\.)?\}")


def fd_split(args):
    """fd の引数 → (fd そのものの引数, -x・-X・--exec・--exec-batch の後ろの走らせるコマンドの語の列の列)。走らせるコマンドは、
    ; の語か fd の引数の終わりまで(fd は ; の後ろをまた fd の引数と読む)。"""
    own, runs, i = [], [], 0
    while i < len(args):
        a, start = args[i], None
        if a == "--":
            own += args[i:]
            break
        if a.startswith("--"):
            i, start = _fd_long(args, i, a, own)
        elif a.startswith("-") and a != "-":
            i, start = _fd_short(args, i, a, own)
        else:
            own.append(a)
        i += 1
        if start is not None:
            j = args.index(";", i) if ";" in args[i:] else len(args)
            runs.append(start + args[i:j])
            i = j + 1
    return own, runs


def _fd_long(args, i, a, own):
    """fd_split の、-- で始まる長い旗の語 a(args[i])。答えは _fd_short と同じ。"""
    name, eq, val = a.partition("=")
    if name in ("--exec", "--exec-batch"):
        return i, [val] if eq else []
    own.append(a)
    if not eq and name in FD_LONG and i + 1 < len(args):
        i += 1
        own.append(args[i])
    return i, None


def _fd_short(args, i, a, own):
    """fd_split の、- で始まる短い旗の語 a(args[i])。fd そのものの引数を own に足す。→ (読み終えた語の位置,
    -x・-X の後ろの走らせるコマンドの頭の語の列か、-x・-X でなければ None)。"""
    start = None
    for j in range(1, len(a)):
        if a[j] in "xX":
            start = [a[j + 1:]] if a[j + 1:] else []
            if j > 1:
                own.append(a[:j])
            break
        if a[j] in FD_SHORT:
            own.append(a)
            if j + 1 == len(a) and i + 1 < len(args):
                i += 1
                own.append(args[i])
            break
    else:
        own.append(a)
    return i, start


def starts_of(name, args, piped, xargs=False):
    """ツール name の引数 args から起点を返す。探さない形(grep の再帰でない・stdin を読む)なら []。

    piped は前がパイプのとき(rg は起点の無いとき stdin を読み、cwd を探さない。grep -r は前がパイプでも cwd を探す
    〔GNU grep の -r の説明と macOS の grep で確かめた〕)。xargs は xargs の後ろのとき(起点は標準入力から足されるので、
    起点の無い grep -r も cwd を探さない)。"""
    if "--help" in args or "--version" in args or (name in FD | RG and {"-h", "-V"} & set(args)):
        return []   # 使い方と版を出すだけ
    if name in FIND:
        return find_starts(args)
    if name in FD:
        args, _ = fd_split(args)   # -x・-X の後ろは fd が走らせるコマンド
        opts, pos = scan(args, FD_SHORT, FD_LONG)
        base = next((v for o, v in opts if o == "--base-directory"), None)
        paths = pos[1:] + [v for o, v in opts if o == "--search-path"]
        paths = paths or ["."]
        return [posixpath.join(base, p) for p in paths] if base else paths
    if name in RG:
        opts, pos = scan(args, RG_SHORT, RG_LONG)
        given = any(o in ("-e", "--regexp", "-f", "--file", "--files", "--type-list") for o, _ in opts)
        paths = pos if given else pos[1:]
        return paths or ([] if piped else ["."])
    if name in GREP:
        opts, pos = scan(args, GREP_SHORT, GREP_LONG)
        # Claude Code の grep は ugrep で走り、-NUM(-5・-5r・-i5)は下をたどる深さ、--depth も同じ。rgrep は grep -r
        recursive = name == "rgrep" or any(
            o in ("-r", "-R", "--recursive", "--dereference-recursive", "--depth") or re.fullmatch(r"-\d", o)
            for o, _ in opts) or any(o in ("-d", "--directories") and v == "recurse" for o, v in opts)
        if not recursive:
            return []
        given = any(o in ("-e", "--regexp", "-f", "--file") for o, _ in opts)
        paths = pos if given else pos[1:]
        return paths or ([] if xargs else ["."])
    return []


def command_words(cr, words):
    """前置を越えた語の列と、xargs・parallel の後ろか(parallel の後ろなら "parallel")。前置(nice -n 19 find …・xargs -0 rg …)の
    後の env・timeout なども越える(nice -n 19 timeout 300 find …)。パスで書いた前置(/usr/bin/time・/usr/bin/env)も名前で越える。
    語の列は元の語の列の後ろの部分のまま返す(find の引数を元の語の列から取り直すので)。コマンド名の位置の展開だけの語
    (`$(true) find …`・`$SUDO rg …`・`` `true` rg …``)も越える: 展開は空にも前置にもなりうるので、後ろの語をコマンドと見て読む
    (前はその語をコマンド名と読み、後ろの find・rg を見ずに通していた)。"""
    hops = False
    words = words[cr.command_start(words, skipped=[]):]
    while words:
        base = os.path.basename(words[0])
        if base in HOPS:
            hops = "parallel" if base == "parallel" else hops or base == "xargs"
            words = after_hop(words)
        elif base in cr.WRAPPERS and base != words[0]:
            words = [base] + words[1:]
        else:
            break
        words = words[cr.command_start(words, skipped=[]):]
    return words, hops


def glued_find_args(cmds, k):
    r"""find の引数。式の \( \) と -exec の後ろの \; はトークン化で区切りと読まれ、後ろが別のコマンドに割れるので、
    括弧と、開いた -exec の後の ; だけで続くコマンドを繋ぎ直す。区切りは 1 つずつ読む(`\; \)`・`\; \(` のように閉じの ; と
    括弧が並んでも繋ぐ。前は区切りの組で見て、`find . \( -name a -exec true \; \) -exec rg x / \;`・
    `find . -exec true \; \( -exec rg x / \; \)` の rg を見落とした)。-exec は `{} +` の + か ; でだけ閉じる(前は + の語で閉じたと見て、
    `find . -exec echo + \; -exec rg x / \;` の rg を見落とした)。閉じる括弧が開いた数を超えたら、find を囲むサブシェルが在れば
    (本物のサブシェルの閉じ)そこで止め、無ければ引用符で囲んだ字と見て繋ぐ(前はどちらも止め、`find fd -name ')' -exec rg x / \;`
    の rg を見落とした)。式の括弧か -exec が開いたまま、ほかの区切りで止まったら(読み切れない)、後ろに探すツールの語が在れば止める
    (投稿の前のゲート〔coldread-gate.py の glued_find〕と同じ読み方)。"""
    glue = _FindArgs(cmds[k].depth > 0)
    glue.add(cmds[k].args)
    for m in range(k + 1, len(cmds)):
        if not all(glue.take_op(op) for op, _ in cmds[m].ops):
            if glue.stuck and any(WORD_RE.search(" ".join(c.args)) for c in cmds[m:]):
                raise ValueError("find の式の括弧か -exec が開いたまま区切りが来て、find の引数を読み切れない")
            break
        if not cmds[m].ops:
            break
        glue.add(cmds[m].args)
    return glue.args


class _FindArgs:
    """glued_find_args の 1 回の読み。繋いだ引数(args)・開いた式の括弧の数(open_)・-exec が閉じたか(closed)・式の途中で
    止まったか(stuck)を持つ。in_subshell は、find を囲むサブシェルが在るか。"""

    def __init__(self, in_subshell):
        self.args, self.open_, self.closed, self.stuck = [], 0, True, False
        self.in_subshell = in_subshell

    def add(self, words):
        """語を繋ぐ。足した語だけを見る(繋ぐたびに全体を読み直さない)。"""
        for w in words:
            if w in FIND_EXEC:
                self.closed = False
            elif w == ";" or (w == "+" and self.args[-1:] == ["{}"]):
                self.closed = True
            self.args.append(w)

    def take_op(self, op):
        """後ろのコマンドの前の区切り op を、式の語として繋ぐ。find の引数がそこで終わるなら偽。"""
        if op == ";" and not self.closed:
            self.add([";"])
            return True
        if op not in ("(", ")"):
            self.stuck = self.open_ > 0 or not self.closed
            return False
        self.open_ += 1 if op == "(" else -1
        if self.open_ < 0 and self.in_subshell:
            return False
        self.open_ = max(self.open_, 0)   # 囲むサブシェルの無い所の閉じ括弧は、引用符で囲んだ字(`-name ')'`・`\)`)
        self.args.append(op)
        return True


def shell_stdin(args):
    """bash・sh などが標準入力のスクリプトを走らせるか(-c が無く、スクリプトのファイルを取らないか、-s が在る)。"""
    args = [a for a in args if not re.fullmatch(r"__HEREDOC\d+__", a)]
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return i + 1 == len(args)
        if not a.startswith(("-", "+")):
            return False   # スクリプトのファイル
        letters = "" if a.startswith("--") else a[1:]
        if "c" in letters or "s" in letters:
            return "c" not in letters   # -s より -c が勝つ
        i += 2 if letters[-1:] in ("o", "O") else 1   # -o・-O は次の語を値に取る(-o pipefail)
    return True


def stdin_scripts(cr, cmds, k, c, bodies):
    """k 番目のコマンド(標準入力を読むシェル)が読むスクリプト: 自分のヒアドキュメント・<<< の文字列・前の echo・printf からの
    パイプの中身。"""
    out = list(cr.own_heredocs(c.args, bodies)) + [t for op, t in c.redirects if op == "<<<"]
    if k and any(op == "|" for op, _ in c.ops):
        words, _ = command_words(cr, cmds[k - 1].args[cr.command_start(cmds[k - 1].args):])
        if words[:1] in (["echo"], ["printf"]):
            rest = [w for w in words[1:] if not re.fullmatch(r"-[neE]+", w)]
            out.append(" ".join(rest).replace("\\n", "\n"))
    return out


# GNU parallel の、後ろの語が入力の値になる印。: が 4 つの物の後ろは、値を読むファイル
_PARALLEL_MARKS = (":::", ":::+", "::::", "::::+")


def _parallel_inputs(words):
    """parallel の後ろの語を (コマンドの語の列, 印ごとの値の列) に分ける。値を読むファイルの印の値は、決まらない値の印 {} 1 つ。"""
    cut = next((i for i, w in enumerate(words) if w in _PARALLEL_MARKS), len(words))
    groups, files = [], False
    for w in words[cut:]:
        if w in _PARALLEL_MARKS:
            files = w.startswith("::::")
            groups.append(["{}"] if files else [])
        elif not files:
            groups[-1].append(w)
    return words[:cut], groups


def parallel_words(words):
    """GNU parallel の後ろのコマンドの語。::: の後ろの値は、コマンドに {} が在ればそこに、無ければ後ろに足して走らせるので、
    ::: の印を除いて後ろに並べる(`parallel rg foo ::: / ~` は rg foo / と rg foo ~ を走らせる)。:::: の後ろは値を読むファイル
    なので、決まらない値の印 {} に替える。"""
    cmd, groups = _parallel_inputs(words)
    return cmd + [w for g in groups for w in g]


def parallel_lines(words):
    """GNU parallel が、後ろのコマンドを 1 語の文字列で渡されたとき(`parallel "rg foo {}" ::: /`)・シェルか eval に渡すとき
    (`parallel bash -c 'find {} -name x' ::: /`)・コマンドを持たないとき(`parallel ::: "find / -name x"`。値そのものを走らせる)に、
    シェルが走らせるコマンドの文字列の列(でなければ None)。parallel は ::: の後ろの値を {} に入れるか後ろに足し、シェルに
    渡して走らせる(前は 1 語のコマンドを名前と読み、どれも通していた)。:::: の後ろ(値を読むファイル)と標準入力の値は
    決まらないので {} のまま残す。値の組は PARALLEL_MAX 個までにし、超えたら値を 1 つずつ入れる。"""
    cmd, groups = _parallel_inputs(words)
    if not (not cmd or len(cmd) == 1 and re.search(r"\s", cmd[0]) or os.path.basename(cmd[0]) in SHELLS | {"eval"}):
        return None
    template = cmd[0] if len(cmd) == 1 else shlex.join(cmd)
    groups = [g for g in groups if g]
    if not groups:
        return [template] if template else []
    small = math.prod(map(len, groups)) <= PARALLEL_MAX
    combos = itertools.product(*groups) if small else [(v,) for g in groups for v in g]
    return [_filled_template(template, " ".join(combo)) for combo in combos]


def _filled_template(template, values):
    """parallel が走らせる 1 行。値は {} の所に、{} が無ければ終わりに足す。"""
    return template.replace("{}", values) if "{}" in template else (template + " " + values).strip()


def after_hop(words):
    """前置(words[0])の旗と、値を取る旗の値と、数を飛ばした残り。1 字の旗を束ねた語(`-0n 2`・`-kS host`)は、値を取る旗が
    語の終わりに在れば次の語を値に取る(語の途中に在れば残りの字が値)。"""
    values, i = HOPS[os.path.basename(words[0])], 1
    while i < len(words):
        w = words[i]
        if w in values:
            i += 2
        elif re.fullmatch(r"-[A-Za-z0-9]{2,}", w) and next(
                (k for k, c in enumerate(w[1:], 1) if "-" + c in values), None) == len(w) - 1:
            i += 2
        elif w.startswith("-") or w.isdigit() or re.match(r"[A-Za-z_][A-Za-z0-9_]*=", w):
            i += 1
        else:
            break
    return words[i:]


def shell_script(args):
    """bash・sh などの引数から -c の文字列を返す。-c が無ければ None(ファイルか stdin を走らせる)。"""
    i, has_c = 0, False
    while i < len(args):
        a = args[i]
        if not a.startswith(("-", "+")):
            return a if has_c else None
        if not a.startswith("--"):
            has_c = has_c or "c" in a[1:]
            if a[-1] in "oO":
                i += 1   # 値を取る旗(-o pipefail・-euo pipefail)
        i += 1
    return None
