"""test_git_contract.py が、同じ操作を git の偽物（fakegit）と本物の git（gitx）の両方に打つための 2 つの世界と、答えを比べられる形に揃える部品。

Side は、git の口（git）と、口の外で世界を動かす手（部署の commit・ほかの clone の push など）を、偽物と本物で同じ名前にした物。始まりの形は、
ほかの試験が使う偽物の世界 fakegit.world と本物の世界 gitworld.make_world をそのまま使う（その 2 つが同じ形であることも、ここで確かめたい事の 1 つ）。
"""

from __future__ import annotations

import abc
import collections
import hashlib
import os
import pathlib
import re
import typing

import gitcore
import gitx

from . import fakegit, gitworld
from .typed import given

if typing.TYPE_CHECKING:
    from gittypes import Git


class Facts(typing.NamedTuple):
    """commit 1 つの中身。"""

    parent: str | None
    subject: str
    blobs: dict[str, str]   # ファイルの名前 → 中身の id（git の blob の id）


def _blob(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Side(abc.ABC):
    """片方の世界。場所は worktree の置き場の下の名前（at）で指し、試験が後で使う commit の id は kept に名前を付けて取っておく。"""

    def __init__(self, git: Git, source: str, root: str) -> None:
        self.git, self.source, self.root = git, source, root
        self.kept: dict[str, str] = {}

    def at(self, name: str) -> str:
        return os.path.join(self.root, name)

    def keep(self, name: str, sha: str | None) -> str:
        """commit の id sha を name で取っておく。"""
        self.kept[name] = given(sha)
        return self.kept[name]

    def outside(self) -> str:
        """git でない場所。"""
        return os.path.dirname(self.source)

    def on_disk(self, name: str) -> list[str]:
        """場所 name に在るファイル（.git を除く）。"""
        top = pathlib.Path(self.at(name))
        return sorted(p.relative_to(top).as_posix() for p in top.rglob("*") if p.is_file() and p.name != ".git")

    @abc.abstractmethod
    def open(self, name: str, branch: str, start: str | None = None) -> None:
        """git worktree add（ブランチが無ければ start から作る。start を省けば元の clone の HEAD から）。"""

    @abc.abstractmethod
    def checkout(self, name: str, branch: str, start: str | None = None) -> None:
        """git checkout（ブランチが無ければ start から作る）。"""

    @abc.abstractmethod
    def commit(self, name: str, changes: fakegit.Changes, subject: str) -> str:
        """場所 name に commit を 1 つ積む。その id。"""

    @abc.abstractmethod
    def others_push(self, branch: str, changes: fakegit.Changes, subject: str) -> str:
        """ほかの clone が origin の branch に commit を 1 つ足す。その id（ローカルにはまだ無い）。"""

    @abc.abstractmethod
    def scribble(self, name: str) -> None:
        """git が追うファイルを、commit せずに書き換える。"""

    @abc.abstractmethod
    def undo(self, name: str) -> None:
        """scribble の書きかけを捨てる。"""

    @abc.abstractmethod
    def stash(self, name: str) -> None:
        """書きかけを stash に入れる。"""

    @abc.abstractmethod
    def forget_origin_head(self) -> None:
        """ローカルの origin/HEAD を消す。"""

    @abc.abstractmethod
    def tracking(self) -> dict[str, str]:
        """ローカルの refs/remotes/origin/* の {ブランチ: commit}（origin/HEAD は除く）。"""

    @abc.abstractmethod
    def facts(self, sha: str) -> Facts:
        """commit の中身。ローカルにまだ無い、origin にだけ在る commit も読む。"""

    @abc.abstractmethod
    def whole(self, short: str) -> str:
        """省いた commit の id の、省かない形。"""


class FakeSide(Side):
    def __init__(self) -> None:
        self.g, source, root = fakegit.world()
        super().__init__(self.g, source, root)

    def open(self, name: str, branch: str, start: str | None = None) -> None:
        self.g.add_worktree(self.at(name), branch, start)

    def checkout(self, name: str, branch: str, start: str | None = None) -> None:
        self.g.checkout(self.at(name), branch, 1, start)

    def commit(self, name: str, changes: fakegit.Changes, subject: str) -> str:
        return self.g.commit(self.at(name), changes, subject)

    def others_push(self, branch: str, changes: fakegit.Changes, subject: str) -> str:
        return self.g.push_origin(branch, changes, subject)

    def scribble(self, name: str) -> None:
        self.g.dirty.add(os.path.realpath(self.at(name)))

    def undo(self, name: str) -> None:
        self.g.dirty.discard(os.path.realpath(self.at(name)))

    def stash(self, name: str) -> None:
        self.undo(name)
        self.g.stashes.append(f"WIP on {self.g.branch(self.at(name)) or '(no branch)'}: 1234567 x")

    def forget_origin_head(self) -> None:
        self.g.has_origin_head = False

    def tracking(self) -> dict[str, str]:
        return dict(self.g.tracking)

    def facts(self, sha: str) -> Facts:
        c = self.g.commits[sha]
        return Facts(c["parent"], c["subject"], {f: _blob(text) for f, text in c["files"].items()})

    def whole(self, short: str) -> str:
        return next(s for s in self.g.commits if s.startswith(short))


def _git(cwd: str, *args: str) -> str:
    """本物の git を打つ。断られれば GitError。"""
    return gitcore.must(["git", "-C", cwd, *args], gitcore.default_runner)


class RealSide(Side):
    def __init__(self) -> None:
        source, root = gitworld.make_world()
        super().__init__(gitx, source, root)
        self.remote = given(gitx.origin_url(source))
        self.other = os.path.join(self.outside(), "other")   # ほかの人の clone

    def open(self, name: str, branch: str, start: str | None = None) -> None:
        has = gitx.rev(self.source, f"refs/heads/{branch}")
        _git(self.source, "worktree", "add", "-q", *([self.at(name), branch] if has else ["-b", branch, self.at(name), start or "HEAD"]))

    def checkout(self, name: str, branch: str, start: str | None = None) -> None:
        has = gitx.rev(self.source, f"refs/heads/{branch}")
        _git(self.at(name), "checkout", "-q", *([branch] if has else ["-b", branch, start or "HEAD"]))

    def commit(self, name: str, changes: fakegit.Changes, subject: str) -> str:
        return self._commit_in(self.at(name), changes, subject)

    def _commit_in(self, cwd: str, changes: fakegit.Changes, subject: str) -> str:
        for rel, text in changes.items():
            p = pathlib.Path(cwd, rel)
            if text is None:
                p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8", newline="\n")
        _git(cwd, "add", "--all")
        _git(cwd, "commit", "-q", "--allow-empty", "-m", subject)
        return given(gitx.head_sha(cwd))

    def others_push(self, branch: str, changes: fakegit.Changes, subject: str) -> str:
        if not os.path.isdir(self.other):
            _git(self.source, "clone", "-q", self.remote, self.other)
        _git(self.other, "fetch", "-q", "origin")
        _git(self.other, "checkout", "-q", "--detach", f"refs/remotes/origin/{branch}")
        sha = self._commit_in(self.other, changes, subject)
        _git(self.other, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        return sha

    def scribble(self, name: str) -> None:
        with open(os.path.join(self.at(name), ".gitignore"), "a", encoding="utf-8", newline="\n") as f:
            f.write("# 書きかけ\n")

    def undo(self, name: str) -> None:
        _git(self.at(name), "checkout", "-q", "--", ".gitignore")

    def stash(self, name: str) -> None:
        _git(self.at(name), "stash", "push", "-q")

    def forget_origin_head(self) -> None:
        _git(self.source, "remote", "set-head", "origin", "--delete")

    def tracking(self) -> dict[str, str]:
        rows = _git(self.source, "for-each-ref", "--format=%(refname:lstrip=3) %(objectname)", "refs/remotes/origin").splitlines()
        return {name: sha for name, sha in (row.split() for row in rows) if name != "HEAD"}

    def facts(self, sha: str) -> Facts:
        cwd = self.source if gitx.rev(self.source, sha) else self.remote
        parent, _, subject = _git(cwd, "show", "-s", "--format=%P:%s", sha).partition(":")
        rows = (row.split("\t", 1) for row in _git(cwd, "ls-tree", "-r", sha).splitlines())
        return Facts(parent or None, subject, {name: about.split()[2] for about, name in rows})

    def whole(self, short: str) -> str:
        return given(gitx.rev(self.source, short))


class Plain:
    """片方の世界の答えを、もう片方と比べられる形にする。場所は世界の親からの相対パスに、commit の id は「件名・中身から決まる字・同じ中身の何個目か」
    の名前にする（id そのものは両方の世界で違う。同じ中身でも作り直した commit は別の名前になるので、作り直したかも比べられる）。"""

    IDS = re.compile(r"\b[0-9a-f]{7,40}\b")

    def __init__(self, side: Side) -> None:
        self.side = side
        self.names: dict[str, str] = {}   # commit の id → 名前
        self.seen: collections.Counter[str] = collections.Counter()   # 中身から決まる字 → 見た数

    def commit(self, sha: str) -> str:
        if sha not in self.names:
            facts = self.side.facts(sha)
            about = repr((facts.parent and self.commit(facts.parent), facts.subject, sorted(facts.blobs.items())))
            key = hashlib.sha1(about.encode("utf-8")).hexdigest()[:6]
            self.names[sha] = f"<{facts.subject} {key} {self.seen[key]}>"
            self.seen[key] += 1
        return self.names[sha]

    def text(self, value: str) -> str:
        if os.path.isabs(value):
            return pathlib.Path(os.path.relpath(os.path.realpath(value), self.side.outside())).as_posix()
        return self.IDS.sub(lambda m: self.commit(m[0] if len(m[0]) == 40 else self.side.whole(m[0])), value)

    def of(self, value: object) -> object:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.of(k): self.of(v) for k, v in sorted(value.items())}
        if isinstance(value, (set, frozenset)):
            return [self.of(x) for x in sorted(value)]
        if isinstance(value, (list, tuple)):
            return [self.of(x) for x in value]
        return value

    def state(self) -> object:
        """世界の今の形: ローカルのブランチ・origin の控え・origin のブランチ・worktree（ブランチ・先頭・鍵・書きかけの有無）。"""
        s = self.side
        trees = s.git.listed_worktrees(s.source)
        return self.of({"local": s.git.local_branches(s.source), "tracking": s.tracking(), "origin": s.git.remote_heads(s.source),
                        "worktrees": trees, "clean": [s.git.is_clean(w["path"]) for w in trees]})
