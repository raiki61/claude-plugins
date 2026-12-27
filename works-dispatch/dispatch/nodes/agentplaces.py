#!/usr/bin/env python3
"""サブエージェントの作業場の片付け（入口の --clean）: Claude Code が isolation: worktree のサブエージェントに切る worktree のうち、
消してよい物を選び（rows）、消す（remove）。外に書く。受け持つのは、その作業場がどこに在り、いつ使い終わったと見るか。PR の場所と部署の
片付けは clean.py が持つ。clean.py から分けた（タスク 2a3479）。"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
import typing
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from kit import filex  # noqa: E402
import gitx  # noqa: E402
from ports import chat  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from depttypes import AgentPlace, AgentRemoved
    from gittypes import Git
    from porttypes import Worktree

# サブエージェントの作業場: Claude Code が isolation: worktree のサブエージェントに切る worktree（<元の clone>/.claude/worktrees/agent-<字>）。
# Claude Code はサブエージェントが変更か commit を残すと作業場を残し、cleanupPeriodDays（既定 30 日）たつまで消さない
# （https://code.claude.com/docs/en/worktrees ）。2026-11-28 に my_notes に 12 個・example-app に 15 個、計 11.7 GB 溜まり、VM の / が
# 満杯になった（タスク 96620c）。--clean は前の版では PR の無い場所（no_pr）として残し続けた
DIR = chat.AGENT_WORKTREES
PREFIX = "agent-"
# 最後に触ってからこの分数たつまでは消さない。Claude Code はサブエージェントの最初の走りの間は作業場に鍵（git worktree lock）を掛けるが、
# 続きから再開したサブエージェントには掛けない（同じ文書の "Worktree locks and manual removal"）。消すのは変更が無く、commit がメインブランチに入った物だけなので
# 失う物は無いが、再開した直後のサブエージェントの作業場を消してコマンドを落とさない
IDLE_MIN = 60


def is_place(path: str | None, source: str | None) -> bool:
    """path が元の clone source の下の、Claude Code のサブエージェントの作業場（.claude/worktrees/agent-*）か。"""
    return (os.path.basename(path or "").startswith(PREFIX)
            and filex.same(os.path.dirname(path or ""), os.path.join(source or "", *DIR)))


@dataclasses.dataclass(frozen=True)
class Work:
    """サブエージェントの作業場に、消すと失う作業が残っているかと、触って間もないかを見る口。is_clean(場所)・stashed(場所, ブランチ)・
    in_main(場所, commit)（その commit がメインブランチ〔origin の既定のブランチのローカルの控え〕に入っているか。祖先か、rebase・cherry-pick で
    同じ差分が全部入っている。gitx.applied_in）・touched(場所)（場所と git の置き場〔HEAD・HEAD の reflog〕の更新の時刻のいちばん新しい物。
    読めなければ None。touched_at）。"""
    is_clean: Callable[[str], bool]
    stashed: Callable[[str, str | None], bool]
    in_main: Callable[[str, str], bool]
    touched: Callable[[str], float | None]


def _kept(e: Worktree, open_cwds: Iterable[str | None], work: Work, now: float) -> str | None:
    """サブエージェントの作業場 e（listed_worktrees の 1 件）を残す訳。消してよければ None。"""
    path, branch, head = e.get("path"), e.get("branch"), e.get("head")
    last = work.touched(path)   # 最後に触った時刻
    if e.get("locked") is not None:
        return "locked"
    if any(filex.inside(c, path) for c in open_cwds if c):
        return "session"
    if not work.is_clean(path):
        return "dirty"
    if not head or not work.in_main(path, head) or work.stashed(path, branch):
        return "unpushed"
    if last is None or now - last < IDLE_MIN * 60:
        return "recent"
    return None


def rows(entries: Iterable[Worktree], source: str, open_cwds: Collection[str | None], work: Work, now: float) -> list[AgentPlace]:
    """サブエージェントの作業場ごとに、消してよいか。entries は gitx.listed_worktrees、work は Work。
    返す 1 行は {path, branch, head, removable, reason}。reason は locked（鍵が掛かっている。Claude Code が最初の走りの間に掛ける・人が
    掛けた）・session（会話の作業フォルダがその中）・dirty（未コミットの変更か git に足していないファイル）・unpushed（メインブランチに
    入っていない commit・merge の commit か、そのブランチの上〔ブランチに乗っていなければ、ブランチに乗っていない HEAD の上〕の stash）・recent（IDLE_MIN 分の内に触った）。消してよい物は、どれにも当たらない物だけ。
    場所のフォルダがもう無い物は並べない（git worktree prune の受け持ち）。"""
    out: list[AgentPlace] = []
    for e in sorted(entries, key=lambda e: e.get("path") or ""):
        path, branch, head = e.get("path"), e.get("branch"), e.get("head")
        if not is_place(path, source) or not os.path.isdir(path):
            continue
        row: AgentPlace = {"path": path, "branch": branch, "head": head, "removable": False, "reason": None}
        out.append(row)
        row["reason"] = _kept(e, open_cwds, work, now)
        row["removable"] = row["reason"] is None
    return out


def touched_at(path: str, g: Git = gitx) -> float | None:
    """場所 path と、その git の置き場の HEAD・HEAD の reflog の更新の時刻のいちばん新しい物（unix 秒）。どれも読めなければ None。
    index は見ない（--clean の下見の git status が index を書き直して時刻を今にし、続く --apply で「触って間もない」になるので）。"""
    here = g.git_dir(path)
    got = []
    for p in [path] + ([os.path.join(here, n) for n in ("HEAD", os.path.join("logs", "HEAD"))] if here else []):
        try:
            got.append(os.stat(p).st_mtime)
        except OSError:  # noqa: S112
            continue   # 無い物（index の無い作業場など）は時刻に数えない。どれも読めなければ None を返し、呼ぶ側が消さない側に倒す
    return max(got) if got else None


def remove(row: AgentPlace, source: str, g: Git = gitx) -> AgentRemoved:
    """サブエージェントの作業場の 1 行を消す: git worktree remove（--force を付けない。消すまでの間に変更か鍵が付いたら git が断る）で
    消し、ローカルのブランチも消す（先頭が行の head と同じときだけ）。{path, removed, branch_deleted, detail}。書く口。"""
    out: AgentRemoved = {"path": row["path"], "removed": False, "branch_deleted": False, "detail": None}
    try:
        g.remove_worktree(source, row["path"])
    except gitx.GitError as e:
        out["detail"] = str(e)
        return out
    out["removed"] = not os.path.exists(row["path"])
    if not out["removed"]:
        out["detail"] = "消した後の読み戻しで、場所がまだ在る"
        return out
    assert row["head"] is not None   # 先頭の読めない場所は、rows が消してよい物に入れない
    try:
        out["branch_deleted"] = not row["branch"] or g.delete_branch(source, row["branch"], row["head"]) in ("deleted", "absent")
    except gitx.GitError as e:
        out["detail"] = f"場所は消したが、ローカルのブランチ {row['branch']} を消せなかった（{e}）"
    if not out["branch_deleted"] and not out["detail"]:
        out["detail"] = f"場所は消したが、ローカルのブランチ {row['branch']} の先頭が片付けを決めた時と違うので残した"
    return out
