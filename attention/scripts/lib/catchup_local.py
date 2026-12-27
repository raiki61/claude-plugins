"""/catchup の PR でない対象の報告。commit 1 つ（render_commit）・commit の範囲（render_range）・ローカルのブランチ
（render_local）と、対象がないとき（render_no_target）。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from typing import Literal, NamedTuple, Optional

import changeframe
import changemap
import filelang
from kit import extcmd, localgit
import catchup_body
import catchup_map
from changemap import ChangeTree


# 「見ていないもの」。端末の報告と HTML の入力データが同じ文を使う
COMMIT_UNSEEN = (
    "GitHub の PR / issue（この commit を含む PR があっても見ていない。番号か URL を渡せば出る）",
    "この commit の前後の commit（範囲は親との差 1 つだけ。merge は第 1 親との差）",
    "この commit を誰かが取り込んだか、ローカルと origin のどちらが先か",
)


def range_unseen(sa: str, sb: str) -> list[str]:
    return ["GitHub の PR / issue（この範囲を含む PR があっても見ていない。番号か URL を渡せば出る）",
            f"範囲の外の commit（{sa} より前と {sb} より後）と、各 commit の本文（タイトルだけ出した）",
            "この範囲を誰かが取り込んだか、ローカルと origin のどちらが先か"]


def commit_jump(sha: str) -> str:
    # 飛び先の行番号は commit の版のもの——ローカルの file は先へ進んでいて別の行（実走で実測）
    return (f"各コードブロックの前の『ジャンプ先 path:行』は commit {sha} の版の行番号（git show {sha}:path で開く）。"
            "AI は箇所の見出しとコードブロックの上の注釈に写す")


def frame_only(rev: localgit.Range, frame: str, jump: str, what: str, cwd: extcmd.Where = None) -> str:
    """--frame: その 1 file だけを上限なしのコードブロックで。what は「この commit の変更」など。"""
    text = changemap.frame_diff(cwd=cwd, rev=rev, paths=(frame,))
    if text is None:
        sys.exit("git diff が失敗した（コードブロックは出せない）")
    info = changeframe.framed_diff(text).get(frame)
    if not info:
        sys.exit(f"{frame} は{what}にない（path はリポジトリのルートからの相対）")
    return f"    === {frame} （{jump}）{filelang.lang_tag(frame)}\n" + "\n".join(
        changeframe.frame_lines(frame, info, cap=None))


def rev_map(out: list[str], rev: localgit.Range, tree: Optional[ChangeTree], cwd: extcmd.Where, frame_cmd: str, jump: str,
            empty: str, unseen: Iterable[str]) -> str:
    """commit・範囲の報告の後半（変更の地図と見ていないもの）。変更がなければ empty の 1 行で終える。
    tree が None は git が読めなかった（「変更なし」と断定しない）。"""
    if tree is None:
        return "\n".join(out + ["", "  変更の地図: 出せない（git diff が失敗した。git show で見る）"])
    if not tree.paths:
        return "\n".join(out + ["", empty])
    out += ["", "## 変更の地図（入力データ）", catchup_map.TREE_NOTE, *tree.rows]
    # 見出しは frames_section が自分で出す（上限の案内をこの呼び方のコマンドで書くため）
    out += changemap.frames_section(cwd, tree.paths, rev=rev, frame_cmd=frame_cmd, new_from_file=False,
                                    jump_note=jump)
    return "\n".join(out + ["", "見ていないもの:"] + ["  - " + s for s in unseen])


def render_commit(oid: localgit.Oid, cwd: extcmd.Where = None, frame: Optional[str] = None, full: bool = False) -> str:
    """ローカルの commit（push 済みでも）の報告。GitHub には何も聞かない——この repo のように PR を
    立てずに main へ直接 commit する運用では、変更を読み直す口が他にない。出す形は PR の地図と
    同じ（ツリー → 変更の中身のコードブロックと飛び先）——読む人が commit と PR で読み方を変えなくていい。
    frame を渡すとその 1 file だけを上限なしで出す。"""
    rev = localgit.commit_range(oid, cwd)
    head = localgit.git("show", "-s", "--format=%h%n%an%n%ad%n%s%n%b", "--date=short", oid,
                         cwd=cwd) or ""
    short, author, date, subject, *body = head.split("\n")
    jump = commit_jump(short)
    if frame:
        return frame_only(rev, frame, jump, "この commit の変更", cwd)
    tree = changemap.commit_tree(rev, cwd)
    out = [f"# {short} {subject}",
           f"  {author} · {date} · {'分からない' if tree is None else len(tree.paths)} ファイル",
           "  GitHub 側は見ていない——ローカルの git の commit として出す"]
    lines = [ln.rstrip() for ln in body]
    while lines and not lines[-1]:
        lines.pop()
    shown = lines if full else lines[:catchup_body.BODY_CAP]
    if shown:
        out += ["", "## 本文（入力データ。作者の言葉。1 文字も変えていない）"] + ["  | " + ln for ln in shown]
    if len(lines) > len(shown):
        out.append(f"  （本文はあと {len(lines) - len(shown)} 行。--full か git show {short} で見る）")
    return rev_map(out, rev, tree, cwd, f"catchup.py {short} --frame", jump,
                   "  変更なし（空の commit か、mode だけの変更）", COMMIT_UNSEEN)


def render_range(rev: localgit.Range, cwd: extcmd.Where = None, frame: Optional[str] = None, full: bool = False) -> str:
    """commit の範囲 A..B の報告。1 commit と同じ形（commit の一覧 → ツリー → 変更の中身のコードブロックと飛び先）で、差は
    A の版と B の版の間。会話の話題がこのセッションの commit 数件に結び付いているとき（「今の修正」）の口——
    話題の形（型とローカルだけ）では、全部 push 済みだと何も出ない（実測）。frame はその 1 file だけを上限なしで。"""
    a, b = rev.split("..", 1)
    sa, sb = a[:7], b[:7]
    jump = commit_jump(sb)
    if frame:
        return frame_only(rev, frame, jump, "この範囲の変更", cwd)
    log = localgit.git("log", "--format=%h%x09%ad%x09%an%x09%s", "--date=short", rev, cwd=cwd) or ""
    commits = [ln for ln in log.splitlines() if ln.strip()]
    tree = changemap.commit_tree(rev, cwd)
    ends = ""
    if commits:
        first, last = commits[-1].split("\t", 1)[0], commits[0].split("\t", 1)[0]
        ends = f"（{first} → {last}。{sa} は範囲の外）" if len(commits) > 1 else f"（{first}。{sa} は範囲の外）"
    out = [f"# {sa}..{sb} commit {len(commits)} 件{ends}",
           f"  {'分からない' if tree is None else len(tree.paths)} ファイル · 差は {sa} の版と {sb} の版の間",
           "  GitHub 側は見ていない——ローカルの git の commit の範囲として出す"]
    shown = commits if full else commits[:catchup_body.BODY_CAP]
    out += ["", "## 範囲の commit（入力データ。古い順に sha・日付・作者・タイトル。本文は git show <sha>）"]
    for ln in reversed(shown):
        h, d, an, s = (ln.split("\t", 3) + ["", "", ""])[:4]
        out.append(f"  | {h}  {d}  {an}  {s}")
    if len(commits) > len(shown):
        out.append(f"  （commit はあと {len(commits) - len(shown)} 件。--full か git log {rev} で見る）")
    return rev_map(out, rev, tree, cwd, f"catchup.py {sa}..{sb} --frame", jump,
                   "  変更なし（範囲が空か、mode だけの変更）", range_unseen(sa, sb))


def ahead_of_default(cwd: extcmd.Where = None) -> list[str]:
    """PR のないブランチで、既定ブランチ（origin/HEAD）より先の commit の変更を、ツリーとコードブロックで。ブランチ名で来た人が
    期待するのはブランチ全体の差で、未コミットや tip の 1 commit ではない（読み役の実測。仕様のセクション 11 で決めた）。
    既定ブランチに居る・先の commit がない・origin がないときは []。続きの口は git diff -W（この経路の
    --frame はない）。"""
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
                                    frame_cmd=f"git diff -W {mb[:7]}..HEAD --",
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
    frames = changemap.frames_section(cwd, wt.paths, frame_cmd="what-am-i-doing.py --frame") if wt and wt.paths else []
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
        "  - このセッションで何をしたか（what-am-i-doing.py で出る）",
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


class _Ahead(NamedTuple):
    """比べる先より前に進んだ commit。"""

    log: str    # git log の字
    label: str  # 何より先かの呼び名


def _unpushed(branch: str, cwd: extcmd.Where) -> Optional[_Ahead]:
    """push していない commit。比べる先がないか、読めなければ None。"""
    # 「push していない」は origin の同名ブランチとの差で数える。@{upstream} だと、origin/main から
    # 切って -u なしで push したブランチは追跡先が origin/main のままで、push 済みの commit まで
    # 「push していない」に数える（実測）
    remote = f"origin/{branch}" if branch else ""
    if remote and localgit.git("rev-parse", "--verify", "--quiet", remote, cwd=cwd) is not None:
        return _ahead(remote, "push していない commit", cwd)
    upstream = (localgit.git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=cwd) or "").strip()
    if not upstream:
        return None
    return _ahead("@{upstream}", f"origin に {branch or 'このブランチ'} がない（未 push）。{upstream} より先の commit", cwd)


def _ahead(base: str, label: str, cwd: extcmd.Where) -> Optional[_Ahead]:
    log = localgit.git("log", "--oneline", f"{base}..HEAD", cwd=cwd)
    return None if log is None else _Ahead(log, label)


def _unpushed_lines(branch: str, cwd: extcmd.Where) -> list[str]:
    ahead = _unpushed(branch, cwd)
    if ahead is None:
        return ["  push していない commit: 分からない（origin に同名のブランチも、追跡先もない）"]
    commits = ahead.log.strip().splitlines()
    if not commits:
        return [f"  {ahead.label}: なし"]
    return [f"  {ahead.label} {len(commits)} 件:", *("    " + ln for ln in commits[:10])]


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
