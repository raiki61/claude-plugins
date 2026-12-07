"""coldread-gate.py の部品: 本文の取り出し。--body-file などの本文ファイルをフックが自分で読み、gh へ渡る本文の全部を集める(analyze)。"""
import os
import re
import stat
import subprocess

from coldread_common import MAX_LEN
from coldread_shell import (
    _DOLLAR_JOIN_RE, _OP_RE, _SEQUENTIAL, BODY_FLAG_RE, Expands, has_live_variable, HELD_DOLLAR, LIVE_DOLLAR,
    live_substitutions, mark_words, normalize_shell, OP_CHARS, prepare, REDIRECT_OPS, Simple, split_commands,
    substitution_spans, tokenize,
)
from coldread_classify import (
    _base, classify, classify_dispatch, command_start, dispatch_args, dispatch_flag, dispatch_mode, DISPATCH_SCRIPT,
    ENV_PREFIX_RE, FIND_NAMES, FIND_OPEN_WHY, gh_calls, GH_WORD_RE, glued_find, moves_dir, NON_POSTING, own_heredocs,
    subcommand,
)
from coldread_screen import destination, target_label


# ---- 本文ファイル(フックが自分で読む) ----------------------------------------
# 本文がファイルに在る形(--body-file f・-F f・-F body=@f・--input f)を「取り出せない」で止めて書き直させて
# いた頃は、往復が 124 回あり、うち 22 回は逃げ道で未検査のまま出た。フックが自分で読めば往復は要らない。
# 読むのは gh がそのファイルを読むときに同じ中身だと静的に言えるときだけで、言えなければ止める:
#   - パスは字のまま・同じコマンドの中で代入した変数・フックと同じ値の環境変数(SHARED_ENV)・cwd(フックの入力)からの
#     相対・`cd <絶対パス> &&` の先の相対まで解く。それ以外(解けない変数・~・グロブ・`;` で続く cd の後の相対)は止める
#   - 同じコマンドの中で本文ファイルを書く単純コマンドが在れば、`cat > f <<EOF` 1 本だけならそのヒアドキュメントを
#     読む(フックの時点のファイルは古い中身)。それ以外の書き手(cp・mv・sed・tee・>…)が在れば止める
#   - 開くのは O_NONBLOCK で、開いた後に fstat で通常のファイルかを見る(FIFO が書き手を待ってフックを止めると、
#     フックの timeout で無検査で通る)。上限(COLDREAD_MAX_LEN 字)を超える・UTF-8 でないものは止める
# 残る穴: フックが読んだ後、gh が読むまでの間に別のプロセスが書き換える余地(チェックと実行の間。gates/README.md)。
WRITE_OPS = {">", ">>", ">|", "&>", "&>>"}
# 本文ファイルの名前を引数に持っていても、ファイルを書き換えないコマンド(書くリダイレクトは別に見る)
READ_ONLY_CMDS = {"cat", "wc", "head", "tail", "ls", "test", "[", "stat", "file", "grep", "diff", "less",
                  "jq", "echo", "printf", "cd"}
# 最後の引数を書き込み先に取るコマンド。書き込み先が解けない $ を持つ(`cp a "$F"`)と、本文ファイルを書きうる物と見る
DEST_CMDS = {"cp", "mv", "install", "ln", "rsync", "scp", "gcp", "gmv", "ginstall", "gln"}
_RUNS_BEFORE = ("", ";", "\n")     # 直前の区切りがこれなら、そのコマンドは前の成否に関わらず必ず走る
CD_WORDS = {"cd", "pushd", "popd", "chdir"}
CONDITIONAL_WORDS = {"if", "then", "else", "elif", "fi", "case", "esac", "while", "until", "for", "do", "done", "select"}
# 変数を入れ直しうるコマンド(引数に名前を取る)。この名前は同じコマンドの中の代入から解かない
REASSIGN_CMDS = {"read", "printf", "declare", "typeset", "local", "readonly", "mapfile", "readarray", "for",
                 "select", "unset", "let", "getopts"}
_APPEND_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+=")
_VAR_REF_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def _dollar_names(norm):
    """コマンドの $名前・${名前} を (字のままの所の名前, 展開される所の名前) に分ける。字のままの所は単一引用の中と \\$ の後。
    字のままの $ が後ろの字と $名前 の語を作りうる(_DOLLAR_JOIN_RE)なら None(名前では見分けられない)。"""
    if _DOLLAR_JOIN_RE.search(norm):
        return None
    literal, live = set(), set()
    i, quote = 0, None
    while i < len(norm):
        c = norm[i]
        if quote == "'":
            if c == "'":
                quote = None
            elif c == "$":
                m = _VAR_REF_RE.match(norm, i)
                if m:
                    literal.add(m.group(1) or m.group(2))
        elif c == "\\":
            m = _VAR_REF_RE.match(norm, i + 1)
            if m:
                literal.add(m.group(1) or m.group(2))
            i += 1
        elif c == '"' and quote == '"':
            quote = None
        elif c in "'\"" and quote is None:
            quote = c
        elif c == "$":
            m = _VAR_REF_RE.match(norm, i)
            if m:
                live.add(m.group(1) or m.group(2))
        i += 1
    return literal, live


# コマンドの中で代入していなければ、フックの環境の値で解く変数。どれも Claude Code が Bash のツールとフックの両方に同じ値で渡す
# (HOME は同じ利用者、CLAUDE_JOB_DIR は裏の会話の一時の置き場。works-dispatch の待ち受けもフックが継ぐ CLAUDE_JOB_DIR で窓を
# 確かめる)。裏の会話の指示が一時のファイルを $CLAUDE_JOB_DIR/tmp に置けと言うので、
# 結果報告をそこに書いて --deliver $CLAUDE_JOB_DIR/tmp/… と打つ部署が多く、解けなかった頃は「パスが決まらない」で止めていた
# (2026-10-20〜27 の dispatch.py の止めた回 419 回のうち 231 回。my_notes のタスク 8cac6e)。TMPDIR は Bash のツールが替え、
# CLAUDE_CONFIG_DIR はアカウントを切り替える人が shell の設定ファイル(Bash のツールは読み、フックは読まない)で別の値を
# export しうるので入れない
SHARED_ENV = ("HOME", "CLAUDE_JOB_DIR")


_MSYS_DRIVE_RE = re.compile(r"/([A-Za-z])(?=/|$)")
_native_cache = {}


def native_path(p):
    """コマンドに書かれたパスを、フックの Python が開ける形にする。直せなければ None(止める側)。

    Windows の Claude Code は Bash のツールを Git Bash(MSYS2)で走らせるので、コマンドの中のパスは `/c/Users/…`・
    `/tmp/…` の POSIX 形で書かれうる。フックの Python はネイティブの Windows で動き、その形を開けない(`/tmp/x` は
    `C:\\tmp\\x` と読まれる)。MSYS2 が同梱する cygpath(`-w` で Windows の形を出す)で直し、cygpath が無ければ
    ドライブの形(`/c/…` → `C:\\…`)だけを直す。`/tmp` などの割り当ては Git の入れ場所で変わるので推し量らない。
    Windows 以外と、`/` で始まらないパス(`C:/…`・相対パス)はそのまま返す。
    """
    if os.name != "nt" or not p.startswith("/") or p.startswith("//"):
        return p
    if p not in _native_cache:
        out = None
        try:
            r = subprocess.run(["cygpath", "-w", p], capture_output=True, timeout=5,   # 掛かれば止める側に倒す
                               env=dict(os.environ, LC_ALL="C.UTF-8"))
            if r.returncode == 0:
                out = r.stdout.decode("utf-8").strip() or None
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            pass   # cygpath が無い・答えない: 元の綴りのまま返す(下の out が None)。読めないパスは後の open で止まる
        if out is None:
            m = _MSYS_DRIVE_RE.match(p)
            out = m.group(1).upper() + ":\\" + p[3:].replace("/", "\\") if m else None
        _native_cache[p] = out
    return _native_cache[p]


def _dest_unresolved(args, at, resolve):
    """args[at] が最後の引数を書き込み先に取るコマンド(DEST_CMDS)で、その書き込み先が resolve で解けないか。"""
    if at >= len(args) or os.path.basename(args[at]) not in DEST_CMDS:
        return False
    operands = [a for a in args[at + 1:] if not a.startswith("-")]
    return bool(operands) and "$" in operands[-1] and resolve(operands[-1]) is None


# eval・source・. の引数の字の中の cd などの語(`eval "cd /x"`・`eval "x=1; cd $d"`)。語の前後は空白・区切り・引用か字の端で、
# `./cd.sh`・`$cd`・`--cd` は語に数えない
_TEXT_CD_RE = re.compile(r"(?:^|(?<=[\s;&|(){}'\"`!\\]))(?:%s)(?=$|[\s;&|()<>{}'\"`])" % "|".join(sorted(CD_WORDS)))


def changes_dir(args):
    """単純コマンドの引数列が cwd を変えうるか。cd・pushd・popd を語のどこかに持つ(`if cd x`・`builtin cd x` も)か、eval・source・.
    で、引数の字に cd などの語を持つ(`eval "cd /x"`。前は引用の中の cd を見ず、`eval "cd /o"; gh … --body-file x.md` の gh の本文
    ファイルと -R の無い宛先を、cd の前の場所で読んでいた)。行き先は読まない(cd_dest は eval の形を解かないので、決まらない物になる)。
    eval の引数の置換の出力(`eval "$(ssh-agent -s)"`)と、source が読むファイルの中は見ない。"""
    if any(t in CD_WORDS for t in args):
        return True
    words = args[command_start(args):]   # command・builtin も前置(WRAPPERS)として越えた後
    return words[:1] in (["eval"], ["source"], ["."]) and any(_TEXT_CD_RE.search(t) for t in words[1:])


def defines_function(cmds):
    """単純コマンドの列(split_commands)が関数の定義を持つか。`function 名前` で始まるコマンドか、1 語のコマンドの直後の空の `()`
    (`f() { …; }`・`f ( ) …`)が在れば持つ。本体が `{ }` でない定義(`f() ( gh …; )`・`f() if …; fi`)も同じに見る。
    空の `()` の前が代入の語(`a=()` の空の配列)なら定義に数えない。"""
    for m, c in enumerate(cmds):
        if c.args[:1] == ["function"]:
            return True
        ops = c.ops
        if m and len(cmds[m - 1].args) == 1 and "=" not in cmds[m - 1].args[0] and any(
                ops[i][0] == "(" and ops[i + 1] == (")", ops[i][1]) for i in range(len(ops) - 1)):
            return True
    return False


class BodyFiles:
    """1 つのコマンド文字列の中で、k 番目の単純コマンド(gh)が読む本文ファイルと変数を静的に解く。

    解くのは、前のコマンドが必ず走って効果が gh まで届くと字面で言えるときだけ。言えなければ None(止める側)。
    """

    def __init__(self, cmds, cwd, heredoc_bodies, norm, tokens=(), hidden=(), blind=False):
        self.cmds, self.heredocs, self.norm = cmds, heredoc_bodies, norm
        # hidden は二重引用の中の置換で走るコマンドの (引数列, リダイレクト)。blind は置換の中を読むときで、外のコマンドの
        # cd・代入・書き込みが見えないので、ファイルもフックの環境の値も読まない
        self.hidden, self.blind = hidden, blind
        # if・case・繰り返しの中のコマンドは、区切りが ; でも走るとは限らない(予約語は単純コマンドから落ちるので、語の列で見る)
        self.conditional = any(t in CONDITIONAL_WORDS for t in tokens)
        self._branchy = self.conditional   # 探しのゲート(search-gate.py の Scope)は conditional を落とすので、cwd_here 用に別に持つ
        self._plain_parens, self._tokens = None, tokens
        self.cwd = cwd if cwd and os.path.isabs(cwd) else None
        self.k, self.moved = 0, False
        self._assigned = None
        self._sq = None
        # 繰り返し・関数の中では、gh の後に書いたコマンドも次の gh の前に走る。繰り返しは閉じの `done` か頭の `for`・`select`
        # (本体を `{ }` で書く `for x in a b; { …; }` も)で、関数は本体の形(`{ }`・`( )`・`if`)に依らず定義で見る(前は閉じの `done`・`}`
        # だけを見て、`f() ( gh …; ); cd /x && f` の gh の本文ファイルを cd の前の場所で読み、関数でも繰り返しでもない `{ gh …; cd /x; } | tee
        # log` の gh の本文ファイルと宛先を決まらない物として止めていた)
        self.looped = any(c.args[:1] in (["done"], ["for"], ["select"]) for c in cmds) or defines_function(cmds)

    def at(self, k, prefix):
        """k 番目の gh 呼び出しを見る。prefix は gh より前の語(env -C・sudo -D・--chdir・find -execdir などは cwd を変える。moves_dir)。"""
        self.k = k
        self.moved = any(moves_dir(t) for t in prefix)
        return self

    def _flows(self, j, k=None):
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

    def _runs(self, j, also):
        """j 番目のコマンドが前の成否に関わらず走るか(直前の区切りのうち括弧でないものが ; 改行 か also だけ)。"""
        return all(op in _RUNS_BEFORE + also for op, _ in self.cmds[j].ops if op not in "()")

    def _between(self, j, k, allowed, below_ok):
        """j の後から k までの区切りのうち、j の深さ以下に現れた演算子がどれも allowed か(None なら演算子は問わない)。

        j より深いところ(後の `$( … )` の中)の演算子は、j の効果(代入・cd・書き込み)の届き方に関わらないので見ない。
        below_ok が偽なら、j を囲むサブシェルが k より前に閉じる(深さが j より浅くなる)ことも許さない
        (`( S=x ); gh` の S は gh に届かない)。ファイルへの書き込みは届くので、書き手の順を見るときは真にする。
        """
        d = self.cmds[j].depth
        if not all(self._op_ok(m, d, allowed, below_ok) for m in range(j + 1, k + 1)):
            return False
        return below_ok or self.cmds[k].depth >= d

    def _op_ok(self, m, d, allowed, below_ok):
        """m 番目のコマンドの前の区切りが、深さ d のコマンドの効果を通すか(_between の 1 本ぶん)。"""
        for op, dep in self.cmds[m].ops:
            if op in "()":
                if not below_ok and op == ")" and dep < d:
                    return False
                continue
            if allowed is not None and dep <= d and op not in allowed:
                return False
        return True

    def _reach(self, j, allowed):
        """_between(j, m, allowed, below_ok=True) が真になる m の上の端(この番号より前の m だけが真)。

        below_ok が真なら、_between は m までの区切りがどれも _op_ok かだけで決まり、m を伸ばすと一度偽になった後は
        真に戻らない。なので j の後ろを 1 度だけ走って端を求められる(前は書き手の候補ごとに _between を打ち、
        `find . -exec true \\; …` を 7000 回連ねた 98054 字の find で CPU 6〜10 秒かかった。tests/coldread-fix-case.py の 47)。
        """
        d = self.cmds[j].depth
        m = j + 1
        while m < len(self.cmds) and self._op_ok(m, d, allowed, True):
            m += 1
        return m

    def assigned(self):
        """変数名 → (値, 位置)。値が 1 つに決まらない名前は None(代入せずに入れ直すだけの名前も None で載せ、eval などで
        どの名前でも入れ直しうれば "*" を載せる)。

        決まらないのは: 2 度代入された・`+=` で書き足された・read・printf -v・declare・local・mapfile・for・unset などで
        入れ直されうる(`B=x; read -r B < f` の B は f の中身)。
        """
        if self._assigned is None:
            table, spoiled = {}, set()
            for j, c in enumerate(self.cmds):
                spoiled.update(m.group(1) for m in (_APPEND_RE.match(a) for a in c.args) if m)
                if c.args and c.args[0] in ("eval", "source", "."):
                    spoiled.update(n for a in (cc.args for cc in self.cmds) for t in a for n in [t.split("=", 1)[0]])
                    spoiled.add("*")   # どの名前でも入れ直しうる
                if c.args and c.args[0] in REASSIGN_CMDS:
                    spoiled.update(a.split("=", 1)[0] for a in c.args[1:])
                args = c.args[1:] if c.args[:1] == ["export"] else c.args
                if args and not c.redirects and all(ENV_PREFIX_RE.match(a) for a in args):
                    for a in args:
                        name, value = a.split("=", 1)
                        if name in table:
                            spoiled.add(name)
                        table[name] = (value, j)
            self._assigned = {n: (None if n in spoiled or "*" in spoiled else v) for n, v in table.items()}
            self._assigned.update((n, None) for n in spoiled if n not in table)
        return self._assigned

    def inherited(self, name):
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

    def var(self, value, marked=None):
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

    def _var(self, value, live_here):
        """var の本体。live_here なら value に残る $名前 は全部展開される所(語の印で確かめた)で、字のままの名前と見ない。"""
        if self._sq is None:
            self._sq = _dollar_names(self.norm) or ()
        if not self._sq:
            return None   # $ の後に引用・\\ が続き、字のままの $名前 を作りうる('$'S・"$"S)
        literal, live = self._sq
        table = self.assigned()
        failed, kept = [], []

        def plain(m):
            """字のままの所にだけ在る名前は印に替えて残す(最後に戻す)。両方に在る名前は解かない。"""
            if (m.group(1) or m.group(2)) in live:
                failed.append(m.group(0))
                return ""
            kept.append(m.group(0))
            return "\0%d\0" % (len(kept) - 1)

        def shared(m, top=False):
            if (m.group(1) or m.group(2)) in literal and not top:
                return plain(m)
            got = self.inherited(m.group(1) or m.group(2))
            if got is None:
                failed.append(m.group(0))
            return got or ""

        def sub(m):
            name = m.group(1) or m.group(2)
            if name in literal and not live_here:
                return plain(m)
            if name not in table:
                return shared(m, live_here)
            entry = table[name]
            if not entry or not self._flows(entry[1]) or "`" in entry[0]:
                failed.append(m.group(0))
                return ""
            return _VAR_REF_RE.sub(shared, entry[0])   # F=$CLAUDE_JOB_DIR/tmp/a.md の右辺も、フックの環境の値でだけ解く

        out = _VAR_REF_RE.sub(sub, value)
        if failed or "$" in out:
            return None
        return re.sub(r"\0(\d+)\0", lambda m: kept[int(m.group(1))], out) if kept else out

    def cwd_here(self, k=None):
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

    def _closed_before(self, j, k):
        """j 番目のコマンドを囲むサブシェル・置換(`x=$(cd /a && pwd)`・`(cd /a && make)`)が、k より前に閉じるか。閉じれば j の cd は
        k に届かない(前は届き方を読めない cd と見て、`root=$(cd /a && pwd); gh pr comment 1 --body-file x.md` の本文ファイルの
        パスと -R の無い宛先を決まらない物として止めた)。

        括弧の区切りが本物と言い切れるときだけ閉じたと見る: 字句解析は引用・\\ の後の ( ) だけの語も区切りと同じ語にし(`echo ")"`)、
        case の型の ) も閉じに数えるので、そういう語(tokenize が Word.quoted_op の印を付ける)が在るコマンドと、if・case・繰り返しの
        在るコマンドでは、今までどおり届き方を読めない cd と見る(止める側に倒す)。語の一部の引用の中の ( )(`--title "feat(x): y"`)は
        区切りにならないので見ない(前はコマンドのどこかに 1 つでも在れば止めていた)。"""
        d = self.cmds[j].depth
        if self._branchy or d <= 0:
            return False
        if not any(op == ")" and dep < d for m in range(j + 1, k + 1) for op, dep in self.cmds[m].ops):
            return False
        if self._plain_parens is None:
            self._plain_parens = not any(getattr(t, "quoted_op", False) for t in self._tokens)
        return self._plain_parens

    def place_lost(self, k=None):
        """k 番目(既定は gh)が走る場所を、前の cd・-C が読めなくしたか(フックの入力に cwd が無いだけなら False)。"""
        if self.cwd is not None:
            return self.cwd_here(k) is None
        self.cwd = os.sep   # 仮の場所を置き、それでも決まらなければ cd・-C のせい
        try:
            return self.cwd_here(k) is None
        finally:
            self.cwd = None

    def cd_dest(self, args):
        """`cd <行き先>` の行き先(変数を解いた字)。cd でないか読めなければ None。"""
        return self.var(args[1]) if args[:1] == ["cd"] and len(args) == 2 else None

    def path(self, value, k=None):
        """本文ファイルの実パス(k 番目のコマンドの cwd で解く)。字のまま決まらなければ None。"""
        if self.blind:
            return None
        v = self.var(value)
        home = self.inherited("HOME") if v and v.startswith("~/") else None
        if home:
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

    def _writes_first(self, j):
        """j 番目のコマンドが、gh が走るなら必ずその前に走り終えるか(ファイルへの書き込みの順だけを見る)。

        区切りは ; && 改行と、サブシェルの括弧(`URL=$(gh …)` の gh も cat の後に走る)まで許す。パイプ・& は同時に走り、
        `||`・条件・繰り返しの中は走らないことがある。`a && cat > f && gh` は && で gh まで続くときだけ。
        """
        if not (j < self.k) or self.conditional:
            return False
        if self._runs(j, ()):
            return self._between(j, self.k, _SEQUENTIAL, below_ok=True)
        return self._runs(j, ("&&",)) and self._between(j, self.k, ("&&",), below_ok=True)

    def _writes_first_or_creates(self, j, target):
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

    def writer(self, target):
        """同じコマンドの中で target を書く単純コマンド。無ければ None、`cat > f <<EOF` 1 本ならその本文、ほかは "writer"。"""
        base = os.path.basename(target)
        named = re.compile(r"(?<![\w.-])%s(?![\w.-])" % re.escape(base))   # 名前を字として持つ所(ヒアドキュメントの本文・置換の中)
        found = self._writers_in_commands(target, base, named) + self._writers_in_substitutions(base, named)
        if not found:
            return None
        if len(found) > 1 or found[0] == "writer":
            return "writer"
        return self.heredocs[found[0]]

    def _writers_in_commands(self, target, base, named):
        """writer の、外から見える単純コマンドの書き手(リダイレクト・引数の名前・ヒアドキュメントの中の名前)。
        `cat > f <<EOF` 1 本で書く物はヒアドキュメントの番号、ほかは "writer" を並べて返す。"""
        found = []
        after = self.k if self.looped else self._reach(self.k, _SEQUENTIAL + ("||",))
        for j, c in enumerate(self.cmds):
            if self.k < j < after:
                continue   # gh が終わった後に走るコマンド(`gh … --body-file f && rm f` の後片付け)は gh の読む中身を変えない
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
            at = command_start(c.args)
            if j != self.k and at < len(c.args) and os.path.basename(c.args[at]) not in READ_ONLY_CMDS:
                for t in c.args[1:]:
                    tv = self.var(t) or t
                    if os.path.basename(tv.rstrip("/")) == base:
                        found.append("writer")
                # 書き込み先が解けない $ を持つ(`cp /etc/hosts "$F"` の F が外で決まる)と、本文ファイルを書くかを決められない。
                # 前は字のままの "$F" の名前を照合して書き手に数えず、gh の前に書き換わる古いファイルを読んでいた
                if _dest_unresolved(c.args, at, self.var):
                    found.append("writer")
                # 名前をヒアドキュメントの中に持つ書き手(`python3 - <<'EOF'` の中で open(p, 'w'))も数える。数えないと、フックは
                # 書き換える前のファイルを読み、直した後の本文に消した文の指摘を出し続けた(2026-10-29 の PR の本文の更新で 4 回。タスク 6d61ca)。
                # 名前を字として持つだけで数える(読むだけの台本も止める)のは承知の上で、止めても書き換えと投稿を分ければ通る
                if any(named.search(body) for body in own_heredocs(c.args, self.heredocs)):
                    found.append("writer")
        return found

    def _writers_in_substitutions(self, base, named):
        """writer の、二重引用の中の置換で走るコマンド(self.hidden)の書き手。"writer" を並べて返す。"""
        found = []
        # 二重引用の中の置換で走るコマンド(`x="$(cp a f)"; gh … --body-file f`)。走る順は読まずに書き手に数える。
        # 置換の中の代入(`"$(f=note.md; cp evil $f)"`)は外から見えないので、置換の中で代入した名前を使う語は同じファイルかもしれない物と見る
        assigned = {t.split("=", 1)[0] for args, _ in self.hidden for t in args[:command_start(args)] if ENV_PREFIX_RE.match(t)}
        assigned.update(re.match(r"[A-Za-z_]\w*", t).group() for args, _ in self.hidden
                        if args[command_start(args):][:1] and args[command_start(args)] in REASSIGN_CMDS | {"export"}
                        for t in args if re.match(r"[A-Za-z_]\w*(?:\+?=|$)", t))
        assigned.update(m.group(1) for args, redirects in self.hidden for t in list(args) + [d for _, d in redirects]
                        for m in re.finditer(r"\$\{([A-Za-z_]\w*):?=", t))

        def hidden_target(t):
            if any((m.group(1) or m.group(2)) in assigned for m in _VAR_REF_RE.finditer(t)):
                return None
            return self.var(t) or t

        for args, redirects in self.hidden:
            at = command_start(args)
            writes = [hidden_target(d) for op, d in redirects if op in WRITE_OPS]
            if any(d is None or os.path.basename(d) in ("", base) or "$" in d for d in writes):
                found.append("writer")
            elif at < len(args) and os.path.basename(args[at]) not in READ_ONLY_CMDS:
                if any(tv is None or os.path.basename(tv.rstrip("/")) == base
                       for tv in map(hidden_target, args[1:])) or _dest_unresolved(args, at, self.var):
                    found.append("writer")
                elif any(named.search(body) for body in own_heredocs(args, self.heredocs)):
                    found.append("writer")
        return found

    def read(self, value):
        """本文ファイルの中身 → (本文, None) か (None, 理由)。"""
        target = self.path(value)
        if target is None:
            return None, "path"
        w = self.writer(target)
        if w == "writer":
            return None, "writer"
        if isinstance(w, Expands):
            return None, "expand"
        if w is not None:
            return w, None
        return read_body_file(target)


def read_body_file(path):
    """通常のファイルを UTF-8 で読む → (本文, None) か (None, 理由)。理由は unreadable・notreg・large・utf8。

    開いてから fstat で確かめる(stat と open の間に差し替えられても FIFO を掴まない)。O_NONBLOCK で
    開くのは、FIFO が書き手を待ってフックを止めないため。大きさの食い違い(読む間の書き換え)も止める。
    """
    limit = MAX_LEN * 4   # UTF-8 の 1 字は 4 バイトまで
    flags = os.O_RDONLY
    for name in ("O_NONBLOCK", "O_NOCTTY", "O_BINARY"):
        flags |= getattr(os, name, 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None, ("notreg" if os.path.isdir(path) else "unreadable")   # Windows はディレクトリを開けない
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "notreg"
        if st.st_size > limit:
            return None, "large"
        chunks, got = [], 0
        while got <= limit:
            chunk = os.read(fd, limit + 1 - got)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
    except OSError:
        return None, "unreadable"
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) != st.st_size:
        return None, "unreadable"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "utf8"
    return (text, None) if len(text) <= MAX_LEN else (None, "large")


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
            code = body
            if kind == "`":
                code = normalize_shell(re.sub(r'\\([$`\\%s])' % ('"' if in_dq else ""), r"\1", body), len(heredoc_bodies))
            sub = analyze(None, None, (code, heredoc_bodies), depth + 1)
            if not sub.parsed:
                return None, sub.why
            inner.append(sub)
            blank = '"' in body or (kind == "`" and "'" in body)
        if blank:
            chars = chars or list(norm)
            chars[head:end] = SUB_FILL * (end - head)
    return inner, norm if chars is None else "".join(chars)


def posting_bodies(command, cwd=None):
    """コマンド文字列から (本文候補, 検査できない本文の説明, 解析成否) を返す。"""
    a = analyze(command, cwd)
    return a.candidates, a.blocked, a.parsed
