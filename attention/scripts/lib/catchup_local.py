"""/catchup の、PR も番号もない今のブランチの報告（render_no_target）と、PR・issue の報告の末尾にも付くローカルのブランチの
セクション（render_local）。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import os
from typing import Literal, Optional

import changemap
from kit import extcmd, localgit
import catchup_map
from changemap import ChangeTree


def ahead_of_default(cwd: extcmd.Where = None) -> list[str]:
    """PR のないブランチで、既定ブランチ（origin/HEAD）より先の commit の変更を、ツリーとコードブロックで。ブランチに戻った人が
    見たいのはブランチ全体の差で、未コミットや tip の 1 commit ではない（読み役の実測。仕様のセクション 11 で決めた）。
    既定ブランチに居る・先の commit がない・origin がないときは []。続きの口は git diff -W。"""
    base = localgit.default_branch_ref(cwd)
    if not base:
        return []
    count = (localgit.git("rev-list", "--count", f"{base}..HEAD", cwd=cwd) or "0").strip()
    if not count.isdigit() or int(count) == 0:
        return []
    mb = (localgit.git("merge-base", base, "HEAD", cwd=cwd) or "").strip()
    if not mb:
        return []
    rev = f"{mb}..HEAD"
    tree = changemap.commit_tree(rev, cwd)
    out = ["", f"## {base} より先の commit {count} 件の変更（入力データ。ブランチ全体の差。未コミットは含まない）",
           catchup_map.TREE_NOTE]
    if tree is None:
        return out + ["  読めない（git diff が失敗した）"]
    if not tree.paths:
        return out + ["  変更なし"]
    out += tree.rows
    out += changemap.frames_section(cwd, tree.paths, rev=rev, new_from_file=False,
                                    rest=changemap.by_git(f"{mb[:7]}..HEAD"),
                                    jump_note="各コードブロックの前の『ジャンプ先 path:行』は HEAD（ローカルの commit）の行番号。"
                                              "AI は箇所の見出しとコードブロックの上の注釈に写す")
    return out


def render_no_target(cwd: extcmd.Where = None) -> str:
    """PR も番号もない this の出力。GitHub には何も聞かず、ローカルのブランチのセクションと、未コミットの変更の
    中身（コードブロックと飛び先）を出す。見出しで「GitHub 側は見ていない」と断る——断らないと、読む人は
    「PR に動きがない」と読む。中身まで出すのは、PR がないときこそツリーだけでは何をしていたか分からない
    ため（file の一覧は「どこ」しか言わない）。"""
    # 新規 file の先頭は path（ルートからの相対）を cwd に繋いで読むので、ルートを渡す。渡さないと未追跡の
    # 新規 file が 1 つでも有れば Path(None) で落ちて報告が一切出ない（実測）
    cwd = cwd or localgit.repo_top() or os.getcwd()
    branch = localgit.current_branch(cwd) or ""
    wt = changemap.working_tree(cwd)
    frames = changemap.frames_section(cwd, wt.paths, rest=changemap.by_git("HEAD")) if wt and wt.paths else []
    ahead = ahead_of_default(cwd)
    return "\n".join([
        f"# 今のブランチ {branch or '（detached）'}（PR も、名前の番号もない）",
        "  GitHub 側は見ていない——この呼び方で出るのはローカルの git だけ",
        "",
        render_local(wt, why="this で呼んだので出す", cwd=cwd),
        *frames,
        *ahead,
        "",
        "見ていないもの:",
        "  - GitHub の PR / issue（今のブランチに PR がなく、名前にも番号がない。"
        "番号か URL を渡せば出る）",
        "  - 他のブランチ・他の worktree の状態",
    ])


def render_local(tree: Optional[ChangeTree], why: str, derived: Optional[int] = None, pr_head: Optional[localgit.Oid] = None,
                 cwd: extcmd.Where = None, derived_kind: Literal["PR", "issue"] = "issue") -> str:
    """今のブランチに居るときに出すローカルの状態（this で呼んだ、または --switch で切り替えた・既に居た。why は
    その理由）。GitHub にないものはここにしか出ない。derived は、PR がなくブランチ名の番号を issue と見た
    ときのその番号（申告用）。pr_head は PR の head の commit——ローカルがそれより後ろなら数えて出す（push して
    いない commit だけ数えると、別の機械から push した後の古いローカルのブランチが「同期済み」に読める）。tree は
    working_tree の戻り値。"""
    branch = localgit.current_branch(cwd) or ""
    out = [f"## ローカルのブランチ {branch or '（detached）'}（{why}）"]
    if derived:
        out.append(f"  今のブランチに PR がないので、ブランチ名の番号から #{derived} を引いた（{derived_kind} だった。"
                   "違えば番号を渡す）")
    out += _unpushed_lines(branch, cwd)
    if pr_head:
        out += _behind_lines(pr_head, cwd)
    return "\n".join(out + _dirty_lines(tree))


def _unpushed_lines(branch: str, cwd: extcmd.Where) -> list[str]:
    """push していない commit の行。"""
    # 「push していない」は origin の同名ブランチとの差で数える。@{upstream} だと、origin/main から
    # 切って -u なしで push したブランチは追跡先が origin/main のままで、push 済みの commit まで
    # 「push していない」に数える（実測）
    base, label = f"origin/{branch}", "push していない commit"
    if not branch or localgit.git("rev-parse", "--verify", "--quiet", base, cwd=cwd) is None:
        upstream = (localgit.git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=cwd) or "").strip()
        base = "@{upstream}" if upstream else ""
        label = f"origin に {branch or 'このブランチ'} がない（未 push）。{upstream} より先の commit"
    log = localgit.git("log", "--oneline", f"{base}..HEAD", cwd=cwd) if base else None
    if log is None:
        return ["  push していない commit: 分からない（origin に同名のブランチも、追跡先もない）"]
    commits = log.strip().splitlines()
    if not commits:
        return [f"  {label}: なし"]
    return [f"  {label} {len(commits)} 件:", *("    " + ln for ln in commits[:10])]


def _behind_lines(pr_head: localgit.Oid, cwd: extcmd.Where) -> list[str]:
    """ローカルが PR の head より後ろなら、その数の行。"""
    # 持っていない commit を範囲に書くと rev-list が落ちる（None）。それで「持っていない」が分かる
    behind = localgit.git("rev-list", "--count", f"HEAD..{pr_head}", cwd=cwd)
    if behind is None:
        return [f"  PR の head {pr_head[:7]} をローカルに持っていない（fetch していない）"]
    if behind.strip() == "0":
        return []
    return [f"  PR の head {pr_head[:7]} より {behind.strip()} commit 後ろ（fetch / pull していない）"]


def _dirty_lines(tree: Optional[ChangeTree]) -> list[str]:
    """未コミットの変更のツリー。引数は working_tree の戻り値。"""
    if tree is None:
        return ["  未コミットの変更: 読めなかった（git status が失敗した）"]
    if not tree.paths:
        return ["  未コミットの変更なし"]
    return [f"  未コミット {len(tree.paths)} 件。ツリー（行頭 + が新規・~ が変更・- が削除。"
            "そのまま diff のコードブロックに貼る）:", *tree.rows]
