"""coldread-gate.py の部品: gh の引数列の表と読み。本文の旗の表・サブコマンドの読み(subcommand)・案内の旗・xargs などが足す語の危うさ・
gist と agent-task の位置引数・gh api の宛先のパスの見分け。"""
from __future__ import annotations

import re
import urllib.parse

from coldread_lex import BodyKind
from coldread_heads import FED_WORD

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
SHORT_TEXT_FLAGS: dict[str, tuple[BodyKind, set[tuple[str, ...]]]] = {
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
SUB_ALIASES: dict[tuple[str, ...], tuple[str, ...]] = {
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


# 本文の旗の重ね書きを gh が拒む(--body・--body-file・--editor・--web のうち 2 つで止まる。cli/cli の
# pkg/cmd/pr/shared/commentable.go の CommentablePreRun)サブコマンド。差し込む語が語の頭に在っても、後ろに本文の旗が見えて
# いれば、差し込む語が本文の旗になっても、見えている本文が勝つ(同じ旗は後ろが勝つ)か gh が止まる
FED_COMMENT_SUBS = {("pr", "comment"), ("issue", "comment")}


# 足す語に何が来ても投稿しない gh のサブコマンド(旗を足しても、本文を運ぶ旗を持たない)。xargs で番号ごとに読む形を止めない。
# gist・run・workflow・cache・pr checkout の物は、gh 2.102.0 の `--help` の FLAGS に本文・コメント・メッセージの旗が無いことを
# 確かめて足した(前は `gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw`・`… | xargs -n1 gh run cancel` まで止めていた)
FED_READ_SUBS = {("pr", "view"), ("pr", "list"), ("pr", "diff"), ("pr", "checks"), ("pr", "status"), ("issue", "view"),
                 ("issue", "list"), ("issue", "status"), ("repo", "view"), ("repo", "list"), ("run", "view"),
                 ("run", "list"), ("release", "view"), ("release", "list"), ("gist", "view"), ("gist", "list"),
                 ("run", "rerun"), ("run", "cancel"), ("run", "watch"), ("run", "download"), ("workflow", "view"),
                 ("workflow", "list"), ("cache", "list"), ("cache", "delete"), ("pr", "checkout")}


def global_flag_width(tok: str) -> int:
    """tok が値を取る gh の全体の旗なら、旗と値で飛ばす語の数(値が次の語なら 2・融合形なら 1)。違えば 0。
    -R o/r・--repo=o/r・-Ro/r のどれでも来る(gh は pflag の融合形を受ける)。"""
    if tok in GLOBAL_VALUE_FLAGS:
        return 2
    return int(any(tok.startswith(f + "=") or (not f.startswith("--") and tok.startswith(f)) for f in GLOBAL_VALUE_FLAGS))


def after_words(args: list[str], count: int) -> int:
    """先頭の位置引数 count 語(サブコマンドの語)を越えた位置。前と間の gh の全体の旗は値ごと越える。語の綴りでなく位置で数えるので、
    別名(`gh pr new`)でも同じ所を指す。"""
    i = 0
    while i < len(args) and count:
        width = global_flag_width(args[i])
        i += width or 1
        count -= 0 if width else 1
    return i


def before_ddash(args: list[str]) -> list[str]:
    """旗を読むのを終える印 -- より前の引数。-- が無ければ全部。"""
    return args[:args.index("--")] if "--" in args else args


def _api_flag_width(tok: str) -> int:
    """tok が、gh api が endpoint の前に取る旗なら、旗と値で飛ばす語の数。旗でないか、知らない旗なら 0。"""
    name, eq, _ = tok.partition("=")
    if name in API_BOOL_FLAGS:
        return 1
    if name in API_VALUE_FLAGS:
        return 1 if eq else 2
    return int(not tok.startswith("--") and tok[:2] in API_VALUE_FLAGS)   # -XPOST・-fbody=… の融合形


def subcommand(args: list[str]) -> tuple[str, ...] | None:
    """引数列の先頭の位置引数(最大 2 語)。旗の意味が api 系かどうかで変わるため先に確定する。

    先頭に知らない旗があってサブコマンドを特定できないときは None を返す。空タプルと
    区別するのは、「投稿でないと分かった」と「投稿かどうか判らなかった」を混ぜないため——
    混ぜると後者が黙って allow に落ちる。gh に組み込みの別名(`pr new`・`gist ls` など)は本当の名前に直して返す(SUB_ALIASES)。
    """
    words: list[str] = []
    i = 0
    while i < len(args) and len(words) < 2:
        tok = args[i]
        width = global_flag_width(tok) or (_api_flag_width(tok) if words == ["api"] else 0)
        if width:
            i += width
            continue
        if tok.startswith("-") and tok != "-":
            return None
        words.append(tok)
        i += 1
    return SUB_ALIASES.get(tuple(words), tuple(words))


def _body_flag(tok: str) -> bool:
    """tok が gh の本文の旗(--body・-b・--body-file・-F。値の融合形も)か。"""
    return (tok in ("--body", "-b", "--body-file", "-F") or tok.startswith(("--body=", "--body-file="))
            or (not tok.startswith("--") and tok[:2] in ("-b", "-F")))


def fed_word_risk(args: list[str], sub: tuple[str, ...]) -> bool:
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
    shown, prev_flag = before_ddash(args), False
    for i, t in enumerate(shown):
        flag = t.startswith("-") and t != "-"
        if FED_WORD in t and (flag or prev_flag or t.startswith(FED_WORD) and not _outranked(sub, shown[i + 1:])):
            return True
        prev_flag = flag and "=" not in t and not (is_api and t in API_BOOL_FLAGS)
    return False


def _outranked(sub: tuple[str, ...], later: list[str]) -> bool:
    """差し込む語が本文の旗になっても、後ろの引数 later に見えている本文の旗が勝つ(か gh が止まる)か(FED_COMMENT_SUBS)。"""
    return sub in FED_COMMENT_SUBS and any(_body_flag(w) for w in later)


# 案内の旗(-h など)の直前に在っても、値を取らない旗(gh の --help で確かめた)。ここに無い旗の直後の -h は旗の値と見る
HELP_BOOL_FLAGS = {"--web", "--draft", "--public", "--fill", "--dry-run", "--yes", "--paginate", "--silent", "--verbose"}

HELP_BOOL_FLAGS_BY_SUB: dict[tuple[str, ...] | None, set[str]] = {("gist", "create"): {"-p", "-w"}}

_BARE_FLAG_RE = re.compile(r"-[A-Za-z0-9]+|--[A-Za-z0-9][\w-]*")


def help_requested(args: list[str], sub: tuple[str, ...] | None) -> bool:
    """gh が案内(--help・-h・--version)を出して終わり、投稿しないか。-- より後ろは見ない。

    値を取る旗の直後の語は、- で始まっても旗の値(gh の旗の読み方〔pflag〕は次の語を値に取る)なので、案内と見ない。
    値を取る旗の表は gh の版ごとに増えて追いつかないので、逆に、直前の語が = の無い旗(`-x`・`--xx`)なら、値を取らないと
    確かめた旗(HELP_BOOL_FLAGS)でない限り旗の値と見る(`--draft -h` のような値を取らない旗で止めすぎるのは許す)。
    前は値を取る旗の表で引き、表に無い `gh release create v1 --target -h --notes …`・`gh pr edit 1 --add-label -h --body-file a.md`
    の -h を案内と見て、本文を読まずに通していた"""
    bools = HELP_BOOL_FLAGS | HELP_BOOL_FLAGS_BY_SUB.get(sub, set())
    prev = None
    for t in before_ddash(args):
        if t in HELP_FLAGS and (prev is None or prev in bools or not _BARE_FLAG_RE.fullmatch(prev)):
            return True
        prev = t
    return False


# gh gist create・edit の旗のうち値を取る物(gh 2.102.0 の `gh gist create --help`・`gh gist edit --help`)。長い形 → 短い形。
# 値を位置引数と数えない
GIST_VALUE_FLAGS: dict[tuple[str, ...], dict[str, str]] = {
    ("gist", "create"): {"-d": "-d", "--desc": "-d", "-f": "-f", "--filename": "-f"},
    ("gist", "edit"): {"-a": "-a", "--add": "-a", "-d": "-d", "--desc": "-d", "-f": "-f", "--filename": "-f",
                       "-r": "-r", "--remove": "-r"},
}


# gh agent-task create の旗のうち値を取る物(gh 2.102.0 の `gh agent-task create --help`)。長い形 → 短い形。--follow は値を取らない。
# -R はサブコマンドの後ろにも書けるので、ここで値ごと読み飛ばす(位置引数と数えない)
AGENT_TASK_CREATE = ("agent-task", "create")

AGENT_TASK_VALUE_FLAGS = {"-b": "-b", "--base": "-b", "-a": "-a", "--custom-agent": "-a", "-F": "-F", "--from-file": "-F",
                          "-R": "-R", "--repo": "-R"}


def agent_task_parts(args: list[str]) -> tuple[list[str], dict[str, str]]:
    """gh agent-task create の (位置引数の列, 値を取る旗の値)。1 つ目の位置引数が仕事の説明の本文。"""
    return gist_positionals(args, AGENT_TASK_VALUE_FLAGS)


def gist_positionals(args: list[str], value_flags: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """gh gist のサブコマンド語より後ろの (位置引数の列〔ヒアドキュメントの印を除く〕, 値を取る旗の値〔短い形 → 最後の値〕)。

    値を取る旗は、離れた形(`-f a.md`)・融合形(`-fa.md`・`-f=a.md`・`--filename=a.md`)のどちらも読む。-- の後ろは全部位置引数。
    短い旗は、gh の旗の読み方(pflag)と同じく束ねた形(`-pf a.md`・`-wd 説明`)を 1 字ずつ読む。値を取らない字(-p・-w など)は
    飛ばし、値を取る字はそこで語の残りか次の語を値に取る。前は語の頭の 2 字だけを見て、`cat long.md | gh gist create -pf short.md`
    の short.md を位置引数(読むファイル)と読み、gh が出す標準入力を読まずに通していた"""
    pos: list[str] = []
    flags: dict[str, str] = {}
    i = after_words(args, 2)
    while i < len(args):
        tok = args[i]
        if tok == "--":
            pos += args[i + 1:]
            break
        if tok.startswith("--"):
            i = _long_value_flag(args, i, tok, value_flags, flags)
        elif tok.startswith("-") and tok != "-":
            i = _short_value_flags(args, i, tok, value_flags, flags)
        else:
            pos.append(tok)
        i += 1
    return [tok for tok in pos if not tok.startswith("__HEREDOC")], flags


def _long_value_flag(args: list[str], i: int, tok: str, value_flags: dict[str, str], flags: dict[str, str]) -> int:
    """args[i] の長い旗 tok が値を取る旗なら、その値(= の後ろか次の語)を flags に入れる。次の語を値に取ったらその位置を、
    取らなければ i を返す。"""
    name = tok.split("=", 1)[0]
    if name in value_flags:
        if tok != name:
            flags[value_flags[name]] = tok[len(name) + 1:]
        elif i + 1 < len(args):
            i += 1
            flags[value_flags[name]] = args[i]
    return i


def _short_value_flags(args: list[str], i: int, tok: str, value_flags: dict[str, str], flags: dict[str, str]) -> int:
    """args[i] の短い旗の語 tok(束ねた形も)を 1 字ずつ読み、値を取る字の値(語の残りか次の語)を flags に入れる。次の語を値に
    取ったらその位置を、取らなければ i を返す。"""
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
    return i


# gh api の gist のファイルの中身のフィールド(files[<名前>][content]。https://docs.github.com/rest/gists/gists#create-a-gist)
GIST_CONTENT_RE = re.compile(r"files\[[^\]]*\]\[content\]")


def api_endpoint_path(endpoint: str) -> tuple[list[str], bool]:
    """gh api の宛先が送る先の URL のパスの語の列(ホストと ? 以降を落とし、%xx を解き、. と .. を畳んだ物)と、. か .. を畳んだか。"""
    # maxsplit は名前で渡す(位置で渡すと Python 3.13 から DeprecationWarning が出る)
    path = re.split(r"[?#]", re.sub(r"(?i)^[a-z][a-z0-9+.-]*://[^/]*", "", endpoint), maxsplit=1)[0]
    segs: list[str] = []
    dotted = False
    for seg in urllib.parse.unquote(path).split("/"):
        if seg in (".", ".."):
            dotted = True
            if seg == ".." and segs:
                segs.pop()
        elif seg:
            segs.append(seg)
    return segs, dotted


def api_is_gist(endpoint: str) -> bool:
    """gh api の宛先が gist(`gists`・`gists/<id>`。GitHub Enterprise Server の `api/v3/gists` も)か。大文字・小文字は分けない"""
    segs = [seg.lower() for seg in api_endpoint_path(endpoint)[0]]
    return (segs[2:] if segs[:2] == ["api", "v3"] else segs)[:1] == ["gists"]


def api_is_graphql(endpoint: str) -> bool:
    """gh api の宛先が GitHub の GraphQL か。gh は `graphql` の 1 語だけを GraphQL と見て変数をまとめるが、ほかの綴り(`/graphql`・
    `https://api.github.com/graphql`・`x/../graphql`)も、REST の頭(https://api.github.com/。GitHub Enterprise Server は
    https://<host>/api/v3/)に付けるか、そのまま送るので、同じ GraphQL へ届く(cli/cli の pkg/cmd/api/http.go の httpRequest)。
    前は `graphql` の 1 語だけを見て、ほかの綴りの mutation の本文を REST の投稿と読み、読まずに通していた。大文字・小文字は分けない"""
    segs = [seg.lower() for seg in api_endpoint_path(endpoint)[0]]
    return segs in (["graphql"], ["api", "graphql"], ["api", "v3", "graphql"])
