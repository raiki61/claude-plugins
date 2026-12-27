"""coldread-gate.py の部品: 書いた文書の見分け。Bash のコマンドの字と、Write・Edit・MCP のツールの入力から、
どの文書を書いたか(中身が字面に在る書き込み先か、ほかから来た写しか)を読む。ファイルも git も見ない。"""
from __future__ import annotations

import os
import re

from coldread_normalize import prepare
from coldread_shell import Simple, split_commands, tokenize
from gate_chars import find_or_end
from coldread_shield import shield_heredocs
from coldread_heads import command_start
from coldread_bodyenv import WRITE_OPS
from coldread_bodyfiles import BodyFiles
from coldread_doc_state import DOC_EXTS
from hook_input import HookInput


# 名前で推すのは、フックの入力に MCP のツールの注記(readOnlyHint など)が載らないから。外れた名前の書くツールは拾い漏れる
# (書いた文書を読まないだけで、投稿のゲートには関わらない)
MCP_WRITE_RE = re.compile(r"write|edit|create|update|save|put|append|move|copy|rename|replace|insert", re.I)
PATH_KEYS = ("file_path", "path", "filePath", "notebook_path", "filename", "destination", "target")
# git が作業ツリーに書く下位のコマンド。これを走らせた Bash では、変更一覧の差を git の持ち込みと見る(coldread_doc_record の OWN_COMMIT_MSGS の注)
GIT_TREE_CMDS = ("checkout", "restore", "reset", "rebase", "merge", "pull", "cherry-pick", "revert", "am", "apply", "stash")
GIT_VALUE_OPTS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env")   # 値を次の語に取る git の旗


def _git_subcommand(args: list[str]) -> str:
    """git の単純コマンドの引数(コマンド名の後)から、下位のコマンドの名前。無ければ ""。"""
    i = 0
    while i < len(args):
        a = args[i]
        if a in GIT_VALUE_OPTS:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return a
    return ""


DOC_NAME_RE = re.compile(r"[^\s'\"`<>|;&()=,]+")


def _named(command: str) -> list[str]:
    """コマンドの字面に現れた文書の名前(小文字)。"""
    return sorted({os.path.basename(w).lower() for w in DOC_NAME_RE.findall(command) if w.lower().endswith(DOC_EXTS)})


# Bash の書き込み先のうち、人(書いた役)が書いた文書と見るのは、中身がコマンドの字面に在るものだけにする:
# ヒアドキュメント・ヒア文字列を受けたコマンドの書き込み先、echo・printf の書き込み先、それらをパイプで受けた tee・cat の行き先、
# sed -i の書き換え。ほかのコマンドの出力をリダイレクトした先(`sed -n … ci.log > x.txt`・`git log > x.txt`)と cp・mv・install の
# 行き先は、中身がコマンドの外から来る写しなので読まない。git の作業ツリーの中でも、変更一覧の差から外す。
# 前(0.14.0)は書き込み先を全部拾い、CI のログの抜粋を一時の置き場に書いた .txt を読み手が文書として読んで、詰まりを返した
# (2026-10-16 に窓口の会話で実測)。字面に書き込み先が現れない書き方(python の中で書く)は、git の中の差でだけ拾う
AUTHOR_CMDS = ("echo", "printf")   # 引数が中身
PASS_CMDS = ("cat", "tee")         # 受けた中身をそのまま書く
CLOSE_WORDS = ("}", "done", "fi", "esac")   # 複合コマンドを閉じる語(リダイレクトは中のコマンド全部の出力に掛かる)


def _drop_comments(text: str) -> str:
    """語の頭(行の頭・空白・; & | ( ) の後)の # から行末までを落とす。引用の中と \\ の後の # は残す。改行は残す。
    注釈を落とす前処理(normalize_shell)が読めない形と見たコマンドの書き込み先を、記録を足す側に拾い直すためだけに使う。"""
    out: list[str] = []
    quote: str | None = None
    i = start = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif c == quote:
            quote = None
        elif quote is None and c in "'\"":
            quote = c
        elif quote is None and c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            out.append(text[start:i])
            start = i = find_or_end(text, "\n", i)
            continue
        i += 1
    out.append(text[start:])
    return "".join(out)


def _parsed(command: str) -> tuple[str, list[str], list[str], bool] | None:
    """書き込み先を読むための (前処理した字, ヒアドキュメントの中身, トークン, 読めない形を寛く読んだか)。字句解析が止まれば None。"""
    norm, heredoc_bodies = prepare(command)
    # 注釈を落とす前処理が読めない形と見たコマンド(`case $x in a)# c` の後の `echo a > x.md`・`$[1+1]` を含む物)も、
    # 書き込み先は拾う(前は何も拾わず、一時の置き場に書いた文書が検査から漏れた)。ここは記録を足す側にだけ倒し、
    # 読み違いで拾い損ねないよう、ヒアドキュメントを抜いただけの写しを注釈を落とさずに読む。外から来た中身の写しと
    # git の作業ツリーを書くコマンドは、読み違えると変更一覧の差から文書を外してしまうので、読めないときは返さない
    lenient = norm is None
    if norm is None:
        norm = shield_heredocs(command)[0] or command
    # 置換(`$(…)`・`<(…)`)の中の書き込みも拾うよう、置換の中も単純コマンドに割る(前の割り方。tokenize の words)
    tokens = tokenize(norm, words=False)
    if tokens is None and lenient:
        # 注釈の中の引用符(`a)# don't`)で字句解析が止まる形は、語の頭の # から行末を落として読み直す(前は何も拾わなかった)
        norm = _drop_comments(norm)
        tokens = tokenize(norm, words=False)
    if tokens is None:
        return None
    return norm, heredoc_bodies, tokens, lenient


def _split_dests(c: Simple, at: int, name: str, rest: list[str], authored: bool) -> tuple[list[str], list[str]]:
    """単純コマンド c の書き込み先を (書いた物, 外から来た中身の写し) に分ける。at はコマンドの名前の位置、name はその名前、
    rest は名前の後ろの旗でない語、authored は c が中身を字面に持つ(書いた物を出す)か。"""
    mine: list[str] = []
    theirs: list[str] = []
    dests = [d for op, d in c.redirects if op in WRITE_OPS]
    if name == "tee":
        dests += [a for a in rest if "__HEREDOC" not in a]
    if name in CLOSE_WORDS:
        # `{ echo …; } > x.md`・`for …; done > x.md` の書き込み先は、中の複数のコマンドの出力をまとめた物で、
        # 書いた物か写しかを 1 つに決められない。写しに分けると変更一覧の差からも外れて読まれないので、
        # どちらにも入れず、git の作業ツリーの差で拾わせる
        dests = []
    (mine if authored else theirs).extend(dests)
    if name in ("sed", "gsed") and any(a.startswith(("-i", "--in-place")) for a in c.args[at + 1:]):
        mine += [a for a in rest if a.lower().endswith(DOC_EXTS)]
    elif name in ("cp", "mv", "install") and len(rest) >= 2:
        theirs += [rest[-1]] + [os.path.join(rest[-1], os.path.basename(s)) for s in rest[:-1]]
    return mine, theirs


def _written_by_command(command: str, cwd: str | None) -> tuple[list[str], list[str], bool]:
    """コマンドの書き込み先の文書の実パスを、(書いた文書, 外から来た中身の写し, git が作業ツリーを書くコマンドが在るか) に分ける。

    書いた文書は在るものだけ。
    """
    parsed = _parsed(command)
    if parsed is None:
        return [], [], False
    norm, heredoc_bodies, tokens, lenient = parsed
    cmds = split_commands(tokens)
    files = BodyFiles(cmds, cwd, heredoc_bodies, norm, tokens)
    wrote, copied, git_tree = list[str](), list[str](), False
    authored_prev = False   # パイプの前のコマンドが、中身を字面に持つコマンドだったか
    for k, c in enumerate(cmds):
        at = command_start(c.args)
        f = files.at(k, c.args[:at])
        name = os.path.basename(c.args[at]) if at < len(c.args) else ""
        rest = [a for a in c.args[at + 1:] if not a.startswith("-")]
        piped = bool(c.ops) and c.ops[-1][0] == "|"
        git_tree = git_tree or (name == "git" and _git_subcommand(c.args[at + 1:]) in GIT_TREE_CMDS)
        # ヒアドキュメントを受けても、python・sh などはそれを台本として走らせるので、出力は台本の書いた中身ではない
        fed = (any("__HEREDOC" in a for a in c.args) or any(op == "<<<" for op, _ in c.redirects)
               or (piped and authored_prev))
        authored = name in AUTHOR_CMDS or (name in PASS_CMDS and fed)
        mine, theirs = _split_dests(c, at, name, rest, authored)
        for d in mine:
            p = f.path(d)
            if p and p.lower().endswith(DOC_EXTS) and os.path.isfile(p):
                wrote.append(p)
        for d in theirs:
            p = f.path(d)
            if p and p.lower().endswith(DOC_EXTS):
                copied.append(os.path.realpath(p))
        authored_prev = authored
    return (wrote, [], False) if lenient else (wrote, copied, git_tree)


def _tool_docs(hook: HookInput) -> list[str]:
    """Write・Edit・NotebookEdit と MCP の書くツールの入力の path のフィールド。"""
    tool = hook.tool_name
    if tool.startswith("mcp__") and not MCP_WRITE_RE.search(tool.rsplit("__", 1)[-1]):
        return []
    if tool.startswith("mcp__"):
        return [os.path.realpath(v) for v in hook.texts(*PATH_KEYS)]
    return [os.path.abspath(v) for v in hook.texts("file_path", "notebook_path")]
