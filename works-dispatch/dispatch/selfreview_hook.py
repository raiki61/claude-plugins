#!/usr/bin/env python3
"""ツールを使う前のフック（Bash。会社の形を持つ部署の会話だけ）: 部署が PR を人に渡す gh のコマンド（draft を外す `gh pr ready`・
draft でない `gh pr create`・レビュアーを頼む `gh pr edit --add-reviewer` と API の requested_reviewers への書き込み）を、PR の先頭に
つながる deep-review の実行が arsenal の記録に無ければ止める（selfreview.py）。--land の取り込み方 pr（landing.py）と同じ決まりを、
--land を通らない部署（組み込みの役「PR」の部署など）にも当てる。

2026-12-15、guided-resolver の PR #3233 で、部署が見直しをかけずに PR を人に渡し、人のレビューで最後の commit に 4 件の指摘が出た
（タスク d51014）。決まりを文書に書くだけでは、CI が通れば出せる流れが残る。

止めるのは役の在る場所（部署の作業場と窓口の代表の clone。git の設定 company.role が在る）で打ったコマンドだけで、役の無い場所で持ち主が
自分で開いた会話は止めない。フックの設定の if（Bash(gh pr *)・Bash(gh api *)）で、gh の外のコマンドではこの台本を起動しない。コマンドは打つ前の字で読む
（シェルが解く前なので、変数に入れた引数は見ない）。PR が読めない・arsenal が読めないときは止めて訳を出す（確かめられないまま渡さない）。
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
TARGET = re.compile(r"^(?:\d+|https?://\S+/pull/\d+\S*)$")   # PR を指す位置の引数（番号か URL）。ブランチの名前は見分けず、今のブランチと見る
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


def handed(command):
    """コマンドの字のうち、PR を人に渡す gh の呼び出しの並び。1 件は {"kind": ready・create・reviewer, "target": PR の番号か URL
    （無ければ今のブランチ）, "repo": --repo の値, "base": gh pr create のマージ先}。"""
    out = []
    for words in _segments(command):
        at = next((i for i, w in enumerate(words) if w == "gh" or w.endswith("/gh")), None)
        if at is None or any("=" not in w for w in words[:at]):   # gh の前に置けるのは環境変数の代入だけ
            continue
        sub = words[at + 1:]
        repo = _value(sub, "-R", "--repo")
        target = next((w for w in sub[2:] if TARGET.match(w)), None)
        if sub[:2] == ["pr", "ready"] and "--undo" not in sub:
            out.append({"kind": "ready", "target": target, "repo": repo, "base": None})
        elif sub[:2] == ["pr", "create"] and not {"-d", "--draft"} & set(sub):
            out.append({"kind": "create", "target": None, "repo": repo, "base": _value(sub, "-B", "--base")})
        elif sub[:2] == ["pr", "edit"] and any(w == "--add-reviewer" or w.startswith("--add-reviewer=") for w in sub):
            out.append({"kind": "reviewer", "target": target, "repo": repo, "base": None})
        elif sub[:1] == ["api"]:
            hit = next((API_PR.search(w) for w in sub if API_PR.search(w)), None)
            method = (_value(sub, "-X", "--method") or ("POST" if set(WRITE_FIELDS) & set(sub) else "GET")).upper()
            if hit and method not in ("GET", "DELETE"):
                out.append({"kind": "reviewer", "target": hit.group(1), "repo": None, "base": None})
    return out


def _tip(place, call, g=gitx, gh=ghx):
    """渡す PR の (先頭の commit, メインブランチの ref)。gh pr create は作業場の先頭と --base（無ければ origin の既定のブランチ）、
    ほかは PR を gh で読む。読めなければ ValueError（訳）。"""
    if call["kind"] == "create":
        head = g.rev(place, "HEAD")
        try:
            base = call["base"] or g.default_branch(place)
        except g.GitError as e:
            raise ValueError(str(e)) from e
        if not head:
            raise ValueError("作業場の先頭の commit を読めない")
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
