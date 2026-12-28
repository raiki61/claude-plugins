"""本物の git を使う試験の世界: 一時のフォルダに作る裸の origin と元の clone（make_world）と、worktree を実際に作る herdr の偽物（WorktreeHerdr）。
試験は持たない。git を起動せずに済む試験は fakegit.py の世界を使う。
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import typing

import gitx
import herdr as real_herdr
from . import scratch
from .fakegit import BRANCHES   # 偽の git の作り置き（fakegit.world）と同じブランチを本物の git の作り置きにも積む
from .portstubs import TermStub
from .typed import pane

if typing.TYPE_CHECKING:
    from porttypes import Opened, Pane, Place, RemovedPlace
    from .fakegit import FakeGit, Repos

Write = tuple[typing.Any, ...]   # herdr の偽物に打たれた書く手 1 つ（手の名前と引数）


class ListedTree(typing.TypedDict):
    """git worktree list の 1 件のうち、herdr の口が使う物。"""

    path: str
    branch: str | None
    prunable: bool


def git(*args: str, cwd: str | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout.strip()



_TEMPLATE: list[pathlib.Path] = []


def _template() -> pathlib.Path:
    """make_world の元の形を 1 度だけ作る（git を何度も起動しないため。各試験はこれを写して使う）。"""
    if _TEMPLATE and _TEMPLATE[0].exists():   # 作り置きは、作った試験のモジュールが終わると消える（scratch）。消えていれば作り直す
        return _TEMPLATE[0]
    _TEMPLATE.clear()
    t = pathlib.Path(scratch(prefix="dispatch-tmpl-")).resolve()
    remote = t / "o" / "r.git"
    remote.parent.mkdir()
    git("init", "--bare", "-q", "-b", "main", str(remote))
    src = t / "src"
    git("clone", "-q", str(remote), str(src))
    git("-C", str(src), "symbolic-ref", "HEAD", "refs/heads/main")
    (src / ".gitignore").write_text("frontend/.env.local\n", newline="\n")   # 偽物の git の世界（fakegit.world）と、どの OS でも同じ中身にする
    git("-C", str(src), "add", ".gitignore")
    git("-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    git("-C", str(src), "push", "-q", "origin", "HEAD:refs/heads/main", *[f"HEAD:refs/heads/{b}" for b in BRANCHES])
    git("-C", str(src), "fetch", "-q", "origin")
    git("-C", str(src), "remote", "set-head", "origin", "main")   # git の版によらず origin/HEAD を持たせる
    (src / "frontend").mkdir()
    (src / "frontend" / ".env.local").write_text("SECRET=1\n")
    _TEMPLATE.append(t)
    return t


def make_world() -> tuple[str, str]:
    """(元の clone のパス, worktree の置き場) を返す。origin には main と feat/1〜feat/9 が在る（どれも最初の commit。.gitignore を持つ）。
    元の clone は main に居て、追跡しないファイル frontend/.env.local がある。"""
    t = pathlib.Path(scratch(prefix="dispatch-prov-")).resolve()
    shutil.copytree(_template(), t, dirs_exist_ok=True, symlinks=True)
    src = t / "src"
    git("-C", str(src), "remote", "set-url", "origin", str(t / "o" / "r.git"))
    root = t / "worktrees"
    root.mkdir()
    return str(src), str(root)


def advance(src: str, branch: str) -> str:
    """origin のブランチに、ローカルに無い commit を 1 つ積む（ほかの人が push した形）。積んだ commit を返す。"""
    git("-C", src, "fetch", "-q", "origin", branch)
    sha = git("-C", src, "-c", "user.name=o", "-c", "user.email=o@o", "commit-tree", f"origin/{branch}^{{tree}}",
              "-p", f"origin/{branch}", "-m", "theirs")
    git("-C", src, "push", "-q", "origin", f"{sha}:refs/heads/{branch}")
    return sha


def _same(a: str | None, b: str | None) -> bool:
    return os.path.realpath(a or "") == os.path.realpath(b or "")


def porcelain_worktrees(source: str) -> list[ListedTree]:
    """本物の git worktree list を読んだ、場所ごとの {path, branch, prunable}。herdr アダプタと同じく、git から受け取ったパスを入口で
    1 回だけ normpath にそろえる。"""
    out: list[ListedTree] = []
    for block in git("-C", source, "worktree", "list", "--porcelain").split("\n\n"):
        lines = dict(line.partition(" ")[::2] for line in block.splitlines())
        if "worktree" in lines:
            out.append({"path": os.path.normpath(lines["worktree"]), "branch": lines.get("branch", "").removeprefix("refs/heads/") or None,
                        "prunable": "prunable" in lines})
    return out


class WorktreeHerdr(TermStub):
    """herdr アダプタの場所の口と作業場の口の偽物。worktree は本物の git worktree で作り（g に git の偽物〔fakegit.FakeGit〕を渡せば
    その偽物の worktree で作り）、作業場とペインはローカルの表で持つ。"""

    def __init__(self, root: str | None = None, g: FakeGit | Repos | None = None) -> None:
        self.root = root or str(pathlib.Path(scratch(prefix="dispatch-wt-")).resolve())
        self.g = g
        self._panes: list[Pane] = []
        self._n = 0
        self._wt: dict[str, str] = {}   # 場所の実際のパス → その worktree の作業場（herdr の open_workspace_id）
        self.writes: list[Write] = []

    # 作業場とペイン
    def panes(self) -> list[Pane]:
        return list(self._panes)

    def open_at(self, path: str, agent: str | None = None, worktree: bool = True) -> Pane:
        """試験の下ごしらえ: 作業場を 1 つ開き、そのペインの作業フォルダを path にする（herdr の口ではない。writes に残さない）。
        worktree が真なら、それを path の worktree の作業場とする。偽なら、持ち主の別の作業場のペインがそこへ cd した形。"""
        ws = f"W{self._n}"
        opened = self.add_pane(ws, path, agent)
        if worktree:
            self._wt[os.path.realpath(path)] = ws
        return opened

    def add_pane(self, workspace_id: str | None, cwd: str, agent: str | None = None) -> Pane:
        """試験の下ごしらえ: 在る作業場にペインを 1 つ足す。"""
        added = pane(f"P{self._n}", workspace_id=workspace_id, cwd=cwd, agent=agent)
        self._n += 1
        self._panes.append(added)
        return added

    def _ws(self, path: str) -> Pane | None:
        ws = self._wt.get(os.path.realpath(path))
        return next((p for p in self._panes if p["workspace_id"] == ws), None) if ws else None

    def close_workspace(self, workspace_id: str) -> None:
        self.writes.append(("close_workspace", workspace_id))
        self._panes = [p for p in self._panes if p["workspace_id"] != workspace_id]
        self._wt = {k: v for k, v in self._wt.items() if v != workspace_id}

    # 場所（git worktree）
    def worktrees(self, source: str) -> list[Place]:
        listed: list[ListedTree] = porcelain_worktrees(source) if self.g is None else [
            {"path": os.path.normpath(w["path"]), "branch": w["branch"], "prunable": False} for w in self.g.listed_worktrees(source)]
        spaces = [self._ws(w["path"]) for w in listed]
        return [{**w, "linked": n > 0, "workspace": ws["workspace_id"] if ws else None} for n, (w, ws) in enumerate(zip(listed, spaces))]

    def _open(self, path: str) -> Opened:
        ws = self._ws(path) or self.open_at(path)
        return {"path": path, "branch": self.g.branch(path) if self.g else gitx.branch(path), "workspace_id": ws["workspace_id"], "pane_id": ws["pane_id"]}

    def create_worktree(self, source: str, branch: str, base: str, label: str) -> Opened:
        self.writes.append(("create_worktree", branch, label))
        path = os.path.normpath(os.path.join(self.root, re.sub(r"[^A-Za-z0-9._-]", "-", branch)))
        if self.g is not None:
            try:
                self.g.add_worktree(path, branch, base)
            except self.g.GitError:
                raise real_herdr.Error(["herdr", "worktree", "create"], "worktree_create_failed")
            return self._open(path)
        has = subprocess.run(["git", "-C", source, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
                             capture_output=True).returncode == 0
        p = subprocess.run(["git", "-C", source, "worktree", "add", "-q", *([path, branch] if has else ["-b", branch, path, base])],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if p.returncode != 0:
            raise real_herdr.Error(["herdr", "worktree", "create"], "worktree_create_failed")
        return self._open(path)

    def open_worktree(self, source: str, path: str, label: str) -> Opened:
        self.writes.append(("open_worktree", path, label))
        if not any(_same(w["path"], path) for w in self.worktrees(source)):
            raise real_herdr.Error(["herdr", "worktree", "open"], "worktree_not_found")
        return self._open(path)

    def remove_worktree(self, source: str, path: str, label: str) -> RemovedPlace:
        self.writes.append(("remove_worktree", path))
        ws = self._open(path)["workspace_id"]
        if self.g is not None:
            try:
                self.g.drop_worktree(path)
            except self.g.GitError:
                raise real_herdr.Error(["herdr", "worktree", "remove"], "dirty_worktree_requires_force")
        else:
            p = subprocess.run(["git", "-C", source, "worktree", "remove", path], capture_output=True, text=True, encoding="utf-8",
                               errors="replace")
            if p.returncode != 0:
                raise real_herdr.Error(["herdr", "worktree", "remove"], "dirty_worktree_requires_force")
        self._panes = [x for x in self._panes if x["workspace_id"] != ws]
        self._wt = {k: v for k, v in self._wt.items() if v != ws}
        return {"path": path, "workspace_id": ws}
