#!/usr/bin/env python3
"""ツールを使う前のフック（Bash。会社の形を持つ部署の会話だけ）: 部署が PR を人に渡す gh のコマンド（draft を外す `gh pr ready`・
draft でない `gh pr create`・レビュアーを頼む `gh pr edit --add-reviewer` と API の requested_reviewers への書き込み）の前に、会社の形の
[land] の pr_check（コマンド）を走らせ、通らなければ止めて出力を見せる（prcheck.py）。--land の取り込み方 pr（landing.py）と同じ決まりを、
--land を通らない部署（組み込みの役「PR」の部署など）にも当てる。pr_check を書いていない会社では何も求めない。

止めるのは役の在る場所（部署の作業場と窓口の代表の clone。git の設定 company.role が在る）で打ったコマンドだけで、役の無い場所で持ち主が
自分で開いた会話は止めない。フックの設定の if（Bash(gh pr *)・Bash(gh api *)）で、gh の外のコマンドではこの台本を起動しない。コマンドは打つ前の字で読む。
1 つずつのコマンドに分ける読み方と見ない形（変数に入れたコマンドや引数〔$GH pr ready〕・eval など）は shellread.py の頭。[land] を読めない
（鍵の書き間違いも）ときと、pr_check が在るのに PR が読めないときは、止めて訳を出す（確かめられないまま渡さない。--land も [land] の誤りで止まる）。
フック自身の誤りは会話を止めずに stderr に 1 行出す。
"""

from __future__ import annotations

import os
import pathlib
import re
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import deptattrs  # noqa: E402
import gitx  # noqa: E402
import shellread  # noqa: E402
from ports import chat  # noqa: E402

if typing.TYPE_CHECKING:
    import prcheck
    from collections.abc import Sequence
    from companytypes import LandRules
    from delivertypes import HandedCall
    from gittypes import Git
    from porttypes import Gh, Payload

# gh pr ready・gh pr edit のオプションのうち値を取らない物（ほかは次の語を値に取る。PR を指す位置の引数と見分けるため）
FLAGS = {"--undo", "--remove-milestone", "-h", "--help"}
API_PR = re.compile(r"/pulls/(\d+)/requested_reviewers")
WRITE_FIELDS = ("-f", "-F", "--field", "--raw-field", "--input")


def _positional(args: Sequence[str]) -> str | None:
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


def _calls_of_gh(words: Sequence[str]) -> list[HandedCall]:
    """1 つのコマンドの語の並びから、PR を人に渡す gh の呼び出しの並び（handed の 1 件の形）。"""
    at = shellread.command_at(words)
    if at is None or shellread.name_of(words[at]) != "gh":
        return []
    sub = words[at + 1:]
    repo = shellread.value(sub, "-R", "--repo")
    if sub[:2] == ["pr", "ready"] and "--undo" not in sub:
        return [{"kind": "ready", "target": _positional(sub[2:]), "repo": repo, "base": None, "head": None}]
    if sub[:2] == ["pr", "create"] and not {"-d", "--draft"} & set(sub):
        return [{"kind": "create", "target": None, "repo": repo, "base": shellread.value(sub, "-B", "--base"),
                 "head": shellread.value(sub, "-H", "--head")}]
    if sub[:2] == ["pr", "edit"] and any(w == "--add-reviewer" or w.startswith("--add-reviewer=") for w in sub):
        return [{"kind": "reviewer", "target": _positional(sub[2:]), "repo": repo, "base": None, "head": None}]
    if sub[:1] == ["api"]:
        hit = next((API_PR.search(w) for w in sub if API_PR.search(w)), None)
        method = (shellread.value(sub, "-X", "--method") or ("POST" if set(WRITE_FIELDS) & set(sub) else "GET")).upper()
        if hit and method not in ("GET", "DELETE"):
            return [{"kind": "reviewer", "target": hit.group(1), "repo": None, "base": None, "head": None}]
    return []


def handed(command: str) -> list[HandedCall]:
    """コマンドの字のうち、PR を人に渡す gh の呼び出しの並び。1 件は {"kind": ready・create・reviewer, "target": PR の番号・URL・
    ブランチの名前（無ければ今のブランチ）, "repo": --repo の値, "base": gh pr create のマージ先, "head": gh pr create の --head}。"""
    return [c for words in shellread.commands(command) for c in _calls_of_gh(words)]


def _tip(place: str, call: HandedCall, g: Git, gh: Gh) -> tuple[str, str]:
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


def _rules(place: str, attrs: deptattrs.Attrs, g: Git) -> LandRules:
    """place の会社の形の [land] の決まりを、部署の役で読む（land.read_rules の形。--land が読むのと同じ会社の形と役）。"""
    import config
    from nodes import land, tree
    common = g.common_dir(place)
    assert common is not None   # 役の属性が在る場所は git の作業場
    info = tree.read_info(gitx.root_of(common), config.folder_of(attrs.config, os.environ), g)
    return land.read_rules(info.get("path"), attrs.role, info.get("text"))


def verdict(payload: Payload, g: Git = gitx, gh: Gh | None = None, checker: prcheck.Checker | None = None) -> str | None:
    """止める訳（会話に見せる文）。止めなければ None。"""
    calls = handed(chat.tool_command(payload))
    place = payload.get("cwd") or os.getcwd()
    attrs = deptattrs.Attrs.of(g.worktree_attrs(place) if calls else {})
    if not attrs.role:
        return None
    place = g.toplevel(place) or place
    rules = _rules(place, attrs, g)
    if rules["problems"]:
        return "\n".join(["works-dispatch: 会社の形の [land] を読めず、PR を人に渡す前の確かめ（pr_check）が要るか分からないので止めた"]
                         + [f"- {p}" for p in rules["problems"]])
    check = rules["pr_check"]
    if not check:
        return None
    import ghx   # pr_check の在る会社だけが使う
    import landgate
    import prcheck
    for call in calls:
        try:
            head, base = _tip(place, call, g, gh or ghx)
        except ValueError as e:
            return f"works-dispatch: PR を人に渡す前の確かめ（会社の形の [land] の pr_check）にかける commit が分からないので止めた: {e}"
        ok, said = prcheck.result(check, place, base, head, checker or landgate.run_check)
        if not ok:
            return f"works-dispatch: 部署が PR を人に渡す前の確かめが通らないので止めた（--land の取り込み方 pr と同じ決まり）\n{said}"
    return None


def main(stdin: typing.IO[str] = sys.stdin) -> int:
    return chat.pre_tool_hook(verdict, "PR を人に渡す前の確かめのフック", stdin)


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main())
