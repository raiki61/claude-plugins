#!/usr/bin/env python3
"""ツールを使う前のフック（Bash。会社の形を持つ部署の会話だけ）: 部署が PR を人に渡す gh のコマンド（draft を外す `gh pr ready`・
draft でない `gh pr create`・レビュアーを頼む `gh pr edit --add-reviewer` と API の requested_reviewers への書き込み）を、PR の先頭に
つながる deep-review の実行が arsenal の記録に無ければ止める（selfreview.py）。--land の取り込み方 pr（landing.py）と同じ決まりを、
--land を通らない部署（組み込みの役「PR」の部署など）にも当てる。

2026-12-15、guided-resolver の PR #3233 で、部署が見直しをかけずに PR を人に渡し、人のレビューで最後の commit に 4 件の指摘が出た
（タスク d51014）。決まりを文書に書くだけでは、CI が通れば出せる流れが残る。

止めるのは役の在る場所（部署の作業場と窓口の代表の clone。git の設定 company.role が在る）で打ったコマンドだけで、役の無い場所で持ち主が
自分で開いた会話は止めない。フックの設定の if（Bash(gh pr *)・Bash(gh api *)）で、gh の外のコマンドではこの台本を起動しない。コマンドは打つ前の字で読む。
読むのは、行と ; && || | & で分けた 1 つずつのコマンドで、頭の環境変数の代入と前置き（env・command・exec・time・nohup・sudo）を読み飛ばし、
sh・bash・zsh の -c の字は 1 段だけ中を読む。見ない形: 変数に入れたコマンドや引数（$GH pr ready）・eval・2 段より深い -c・別の台本の中・値を取る前置きのオプション（env -u X・sudo -u root）の後ろ・{ } や if … then の中。PR が読めない・arsenal が読めないときは止めて訳を出す（確かめられないまま渡さない）。
フック自身の誤りは会話を止めずに stderr に 1 行出す。
"""

import json
import os
import pathlib
import re
import shlex
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ghx  # noqa: E402
import gitx  # noqa: E402
import selfreview  # noqa: E402
import wiring  # noqa: E402
from ports import chat  # noqa: E402

SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
# gh の前に置ける語: 環境変数の代入（X=v）と、次の語をコマンドとして起動する前置き（と、その前置きのオプション）
WRAPPERS = {"env", "command", "exec", "time", "nohup", "sudo"}
SHELLS = {"sh", "bash", "zsh"}   # `<シェル> -c '<字>'` は、字の中を 1 段だけ同じに読む
# gh pr ready・gh pr edit のオプションのうち値を取らない物（ほかは次の語を値に取る。PR を指す位置の引数と見分けるため）
FLAGS = {"--undo", "--remove-milestone", "-h", "--help"}
API_PR = re.compile(r"/pulls/(\d+)/requested_reviewers")
WRITE_FIELDS = ("-f", "-F", "--field", "--raw-field", "--input")


def _segments(command):
    """コマンドの字を、シェルの区切り（行・; && || | & と括弧）で分けた語の並びの並び。読めない字（閉じない引用符など）は空。"""
    out = []
    for line in command.splitlines():
        cur = []
        for w in _words(line):
            if w in SEPARATORS:
                out.append(cur)
                cur = []
            else:
                cur.append(w)
        out.append(cur)
    return [s for s in out if s]


def _words(line):
    """1 行をシェルの語と区切りの記号に分けた並び。読めない行（閉じない引用符など）は空（その行は見ない）。"""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError:
        return []


def _value(words, *names):
    """words のうち、names のオプションの値（`--x v` と `--x=v`）。無ければ None。"""
    for i, w in enumerate(words):
        for n in names:
            if w == n and i + 1 < len(words):
                return words[i + 1]
            if n.startswith("--") and w.startswith(n + "="):
                return w[len(n) + 1:]
    return None


def _command_at(words):
    """words の中で起動されるコマンドの頭の位置（環境変数の代入と WRAPPERS の前置き・そのオプションを読み飛ばす）。無ければ None。"""
    i, wrapped = 0, False
    while i < len(words):
        w = words[i]
        if "=" in w and not w.startswith("-") or (wrapped and w.startswith("-")):
            i += 1
        elif w.rsplit("/", 1)[-1] in WRAPPERS:
            i, wrapped = i + 1, True
        else:
            return i
    return None


def _positional(args):
    """args（gh pr <サブコマンド> の後ろ）の最初の位置の引数（PR の番号・URL・ブランチの名前）。値を取るオプションの値は飛ばす。無ければ None。"""
    skip = False
    for i, w in enumerate(args):
        after = args[i + 1] if i + 1 < len(args) else ""
        # リダイレクト（>out・2>&1）から後ろは gh の引数でない。語に分けると 2>&1 は 2・>&・1 になるので、1 字の fd も見る
        # （1〜9 番の PR の後ろに空白を挟んでリダイレクトを書いた形は、PR を指さないと読む）
        if w[:1] in "<>" or w.startswith("&>") or (len(w) == 1 and w.isdigit() and after[:1] in ("<", ">")):
            return None
        if skip:
            skip = False
        elif w.startswith("-"):
            skip = "=" not in w and w not in FLAGS
        else:
            return w
    return None


def _calls(words):
    """1 つのコマンドの語の並びから、PR を人に渡す gh の呼び出しの並び（handed の 1 件の形）。"""
    at = _command_at(words)
    if at is None:
        return []
    name, rest = words[at].rsplit("/", 1)[-1], words[at + 1:]
    if name in SHELLS:   # sh -c '…' の中を 1 段だけ読む（中の sh -c はもう掘らない）
        flag = next((i for i, w in enumerate(rest) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", w)), None)   # -c・-lc・-ec
        body = rest[flag + 1] if flag is not None and flag + 1 < len(rest) else None
        return [c for seg in _segments(body or "") for c in _calls_of_gh(seg)]
    return _calls_of_gh(words)


def _calls_of_gh(words):
    at = _command_at(words)
    if at is None or words[at].rsplit("/", 1)[-1] != "gh":
        return []
    sub = words[at + 1:]
    repo = _value(sub, "-R", "--repo")
    if sub[:2] == ["pr", "ready"] and "--undo" not in sub:
        return [{"kind": "ready", "target": _positional(sub[2:]), "repo": repo, "base": None, "head": None}]
    if sub[:2] == ["pr", "create"] and not {"-d", "--draft"} & set(sub):
        return [{"kind": "create", "target": None, "repo": repo, "base": _value(sub, "-B", "--base"),
                 "head": _value(sub, "-H", "--head")}]
    if sub[:2] == ["pr", "edit"] and any(w == "--add-reviewer" or w.startswith("--add-reviewer=") for w in sub):
        return [{"kind": "reviewer", "target": _positional(sub[2:]), "repo": repo, "base": None, "head": None}]
    if sub[:1] == ["api"]:
        hit = next((API_PR.search(w) for w in sub if API_PR.search(w)), None)
        method = (_value(sub, "-X", "--method") or ("POST" if set(WRITE_FIELDS) & set(sub) else "GET")).upper()
        if hit and method not in ("GET", "DELETE"):
            return [{"kind": "reviewer", "target": hit.group(1), "repo": None, "base": None, "head": None}]
    return []


def handed(command):
    """コマンドの字のうち、PR を人に渡す gh の呼び出しの並び。1 件は {"kind": ready・create・reviewer, "target": PR の番号・URL・
    ブランチの名前（無ければ今のブランチ）, "repo": --repo の値, "base": gh pr create のマージ先, "head": gh pr create の --head}。"""
    return [c for words in _segments(command) for c in _calls(words)]


def _tip(place, call, g=gitx, gh=ghx):
    """渡す PR の (先頭の commit, メインブランチの ref)。gh pr create は作業場の先頭と --base（無ければ origin の既定のブランチ）、
    ほかは PR を gh で読む。読めなければ ValueError（訳）。"""
    if call["kind"] == "create":
        head = g.rev(place, call["head"] or "HEAD")
        try:
            base = call["base"] or g.default_branch(place)
        except g.GitError as e:
            raise ValueError(str(e)) from e
        if not head:
            raise ValueError(f"PR に出す {call['head'] or '作業場の先頭'} の commit をこの clone で読めない")
        return head, f"origin/{base}"
    repo = call["repo"] or g.origin_repo(place)
    target = call["target"] or g.branch(place)
    if not (repo and target):
        raise ValueError("どの PR か決められない（origin のリポジトリか今のブランチが無い）")
    try:
        head, base = gh.pr_tip(repo, target)
    except gh.GhError as e:
        raise ValueError(str(e)) from e
    if not g.rev(place, head):
        raise ValueError(f"PR の先頭 {head[:12]} がこの clone に無い（git fetch origin で取ってから打ち直す）")
    return head, f"origin/{base}"


def verdict(payload, ports=None, g=gitx, gh=ghx):
    """止める訳（会話に見せる文）。止めなければ None。"""
    calls = handed(chat.tool_command(payload))
    place = payload.get("cwd") or os.getcwd()
    if not calls or not g.worktree_attrs(place).get("role"):
        return None
    place = g.toplevel(place) or place
    ports = ports or wiring.Ports()
    for call in calls:
        try:
            head, base = _tip(place, call, g, gh)
            ports.self_review(place, base, head)
        except (ValueError, selfreview.Missing) as e:
            return "\n".join(["works-dispatch: 部署が PR を人に渡す前の見直し（deep-review）の記録が無いので止めた"
                              "（--land の取り込み方 pr と同じ決まり。works-dispatch の skills/dispatch/references/land.md）"]
                             + selfreview.missing_text(str(e)))
    return None


def main(stdin=sys.stdin):
    try:
        payload = json.loads(stdin.read() or "{}") or {}
        why = verdict(payload if isinstance(payload, dict) else {})
    except Exception as e:  # フックの誤りで会話を止めない
        print(f"works-dispatch: 人に渡す前の見直しのフックが誤りで止まった（{e}）。このコマンドは止めていない", file=sys.stderr)
        return 0
    if why:
        print(chat.denied(chat.PRE_TOOL, why))
    return 0


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main())
