"""dispatch の判断の筋を本物の git を起動せずに試すための、git の偽物（ports.git や、g を受け取るノードに渡す。gitx と同じ名前の口を持つ）。

commit・ブランチ・origin・worktree・部署の属性を辞書で持つ。持つのは --land（landing.py・nodes/land.py）と、部署の流れ（--ask・--deliver・
--task・--move・--retire など）が判断に使う口だけ。答えが本物の git（gitx）と同じことは、同じ操作を両方に打って比べる試験
（test_git_contract.py）が確かめる。ここの振る舞いを変えたら、その操作をそちらに足す。git の出す字の形（diff -U0・blame・config --show-origin
など）は、本物の git だけの試験（test_land の GitBoundary・test_ports の GitWorktree・test_company_attrs の Attrs など）が確かめる。
読み方の決まり（写しの属性を空と読む・前の版の寿命の読み替え）は gitx.shape_attrs をそのまま使う。
場所（元の clone と worktree）は本物のフォルダを作る（受信箱など、製品のコードがファイルとして書く物を置く）。共通の .git と worktree の
管理の場所（.git/worktrees/<id>）もフォルダだけ作り、git の中身は置かない。
偽物で書かない試験: ぶつかりはファイルの単位で決める（本物の git は同じファイルの別の hunk ならマージする）ので、同じファイルの
別の行を両側で変える試験。commit とリベースは作業ツリーのファイルを書き換えない（--land が作業ツリーから読む CI の定義や
CHANGELOG は materialize で置く）ので、リベースで作業ツリーのファイルが替わることに頼る試験。どちらも本物の git の試験で書く。
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import subprocess
import traceback
import typing
import unittest
from unittest import mock

from kit import cmdrun
import gitattrs
import gitx
from gitcore import GitDir
import placeattrs
import roleopen
import roleseat
import roleshape
from . import scratch
from .portstubs import GitStub
from .typed import given

if typing.TYPE_CHECKING:
    from depttypes import FollowStatus
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from types import ModuleType
    from typing import Any
    from gittypes import DeleteEnd, Git
    from porttypes import Worktree


Files = dict[str, str]   # 名前 → 中身
Changes = typing.Mapping[str, "str | None"]   # commit に足す名前 → 中身（None は消す）


class Commit(typing.TypedDict):
    """偽物の commit 1 つ。"""

    parent: str | None
    files: Files
    subject: str


Change = tuple[tuple[str, "str | None", "str | None"], ...]   # commit 1 つの差分: (名前, 親の中身, この commit の中身) の並び（無いファイルは None）


class Stopped(typing.NamedTuple):
    """ぶつかって途中で止まったリベース。"""

    branch: str | None   # リベースしているブランチ（ブランチに居なければ None）
    head: str   # 始める前の先頭
    files: list[str]   # 解けていないファイル


def _applied(files: Files, changes: Changes) -> Files:
    """files に changes（None は消す）を当てた中身。"""
    return {k: v for k, v in {**files, **changes}.items() if v is not None}


class FakeGit(GitStub):
    GitError = gitx.GitError
    AttrError = gitx.AttrError
    OWN_ID = gitx.OWN_ID
    MAIN_ID = gitx.MAIN_ID
    PERSISTENT, EPHEMERAL = gitx.PERSISTENT, gitx.EPHEMERAL
    CONFIG_TRIES, CONFIG_PAUSE = gitx.CONFIG_TRIES, gitx.CONFIG_PAUSE
    # git を起動しない関数はそのまま使う
    root_of = staticmethod(gitx.root_of)
    former_names = staticmethod(gitx.former_names)
    INHERITED = gitx.INHERITED
    inherited = staticmethod(gitx.inherited)
    inherited_since = staticmethod(gitx.inherited_since)
    inherited_names = staticmethod(gitx.inherited_names)
    inherited_desk = staticmethod(gitx.inherited_desk)
    ASK_BRANCHES = gitx.ASK_BRANCHES
    clash = staticmethod(gitx.clash)
    ask_branch = staticmethod(gitx.ask_branch)

    def __init__(self, source: str, files: Files, url: str | None = None, branches: Iterable[str] = ()) -> None:
        """source は元の clone の場所、files は最初の commit の中身、url は origin の URL（origin_repo の元。既定は <source の親>/o/r.git、空なら origin が無い）、
        branches は origin に最初の commit で置くほかのブランチの名前。"""
        self.source = os.path.realpath(source)
        os.makedirs(os.path.join(self.source, ".git"), exist_ok=True)
        self.url = os.path.join(os.path.dirname(self.source), "o", "r.git") if url is None else url
        self.commits: dict[str, Commit] = {}   # id → {"parent", "files", "subject"}
        root = self._new(None, dict(files), "init")
        self.objects = {root}   # ローカルに在る commit（作った物と取った物。どのブランチからも辿れなくなっても、id で引ける）
        self.origin = {"main": root, **{b: root for b in branches}}      # origin のブランチ
        self.tracking = dict(self.origin)    # ローカルの refs/remotes/origin/*
        self.local = {"main": root}       # ローカルの refs/heads/*（worktree の間で共有）
        self.heads: dict[str, str | None] = {self.source: "main"}   # worktree の場所 → 開いているブランチ（ブランチに居なければ None）
        self.detached: dict[str, str] = {}   # ブランチに居ない worktree の場所 → 先頭の commit
        self.ids = {self.source: gitx.MAIN_ID}   # worktree の場所 → worktree の id（管理の場所 .git/worktrees/<id> の <id>）
        self.locks: dict[str, str] = {}      # worktree の場所 → 鍵の訳
        self.attrs: dict[str, dict[str, str]] = {}      # worktree の場所 → 部署の属性 company.*（書いた worktree の id OWN_ID も、読む前の形で持つ）
        self.worktree_config = False   # 元の clone に extensions.worktreeConfig が入っているか
        self.stashes: list[str] = []    # stash の記録（「WIP on <ブランチ>: …」の形の字）
        self.ignored: dict[str, list[str]] = {}    # 場所 → .gitignore に当たるファイルの並び
        self.has_origin_head = True    # ローカルの origin/HEAD が在るか
        self.excludes: set[str] = set()
        self.dirty: set[str] = set()   # 未コミットの変更が有る場所
        self.rebases: dict[str, Stopped] = {}    # リベースの途中の場所 → 止まったリベース
        self.visits: dict[str, dict[str, int]] = {}     # worktree の場所 → {居たことのあるブランチ: 最後に居た時刻}（HEAD の reflog のブランチを替えた行から読む物）
        self.upstreams: dict[str, str] = {}  # ローカルのブランチ → upstream の ref（git の設定 branch.<名前>.merge。例 refs/heads/main）

        self.kept: dict[str, str] = {}   # 残す commit の ref（refs/company/…）→ commit（keep_commit）

    # 試験が世界を作る口

    def _new(self, parent: str | None, files: Files, subject: str) -> str:
        sha = hashlib.sha1(f"{len(self.commits)} {parent} {subject}".encode()).hexdigest()
        self.commits[sha] = {"parent": parent, "files": files, "subject": subject}
        return sha

    def add_worktree(self, path: str, branch: str, start: str | None = None, creator: str | None = None) -> str:
        """git -C <creator> worktree add [-b branch] path start の形。branch がローカルに在れば start は要らない。作った場所を返す。
        本物の git と同じく、extensions.worktreeConfig が入っていれば、作った元の worktree（creator。既定は元の clone）の属性を写す
        （読む側は、書いた worktree の id が違うので写しと見て空と読む）。"""
        path = os.path.realpath(path)
        self._open_branch(self.source, branch, start)
        if path in self.heads:   # git は場所を見る前にブランチを作るので、場所が在って断っても、作ったブランチは残る
            raise gitx.GitError(f"fatal: '{path}' already exists")
        self.heads[path] = branch
        self._admin(path)
        os.makedirs(path, exist_ok=True)
        if self.worktree_config:
            got = self.attrs.get(os.path.realpath(creator or self.source))
            if got:
                self.attrs[path] = dict(got)
        return path

    def _open_branch(self, cwd: str, branch: str, start: str | None) -> None:
        """worktree で開くブランチを用意する（無ければ start から作る。start を省けば、git と同じく同じ名前の origin のブランチから）。ほかの worktree が使っている・作る名前が在るブランチと
        ref の名前でぶつかるなら GitError。"""
        if self._in_use(branch):
            raise gitx.GitError(f"fatal: '{branch}' is already used by worktree")
        if branch in self.local:
            return
        if gitx.clash(self.local, branch):
            raise gitx.GitError(f"fatal: cannot lock ref 'refs/heads/{branch}'")
        base = (start or f"origin/{branch}").removeprefix("refs/remotes/")
        self.local[branch] = self._commit_id(cwd, base)
        if base.startswith("origin/"):   # branch.autoSetupMerge の既定（true）: origin のブランチから作ると upstream が付く
            self.upstreams[branch] = f"refs/heads/{base[len('origin/'):]}"

    def _in_use(self, branch: str) -> bool:
        """どこかの worktree がそのブランチを開いているか（リベースの途中の worktree は、HEAD がブランチを離れていてもブランチを使っている）。"""
        return branch in self.heads.values() or any(branch == r.branch for r in self.rebases.values())

    def checkout(self, path: str, branch: str, at: int, start: str | None = None) -> None:
        """git -C path checkout [-b] branch の形（branch がローカルに無ければ start から作る）。HEAD の reflog に、移る前と移った先を時刻 at で残す。"""
        path = os.path.realpath(path)
        self._open_branch(path, branch, start)
        seen = self.visits.setdefault(path, {})
        for name in (self.heads.get(path), branch):
            if name:
                seen[name] = at
        self.heads[path] = branch
        self.detached.pop(path, None)

    def _admin(self, path: str) -> None:
        """linked の worktree の id を決め、管理の場所のフォルダと、場所の .git のファイルを作る（同じ名前が在れば本物の git と同じく数字を足す）。"""
        base, n = os.path.basename(path), 0
        taken = set(self.ids.values())
        wid = base
        while wid in taken:
            n += 1
            wid = f"{base}{n}"
        self.ids[path] = wid
        os.makedirs(os.path.join(self.source, ".git", "worktrees", wid), exist_ok=True)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, ".git"), "w", encoding="utf-8") as f:   # 本物と同じく場所の .git のファイル（git を呼ばずに場所のルートを決める windows.place_of が見る）
            f.write(f"gitdir: {os.path.join(self.source, '.git', 'worktrees', wid)}\n")

    def drop_worktree(self, path: str, force: bool = False) -> None:
        """git worktree remove [--force]。鍵が掛かっているか、書きかけが有れば（force でなければ）断る。場所のフォルダも消す。"""
        path = os.path.realpath(path)
        if path in self.locks:
            raise gitx.GitError("fatal: cannot remove a locked working tree")
        if not force and path in self.heads and not self.is_clean(path):
            raise gitx.GitError(f"fatal: '{path}' contains modified or untracked files, use --force to delete it")
        self._remove(path)

    def _remove(self, path: str) -> None:
        """linked の worktree の記録と場所のフォルダを消す。"""
        if path not in self.heads or path == self.source:
            raise gitx.GitError(f"fatal: '{path}' is not a working tree")
        wid = self.ids.pop(path, None)
        for table in (self.heads, self.detached, self.locks, self.attrs, self.visits, self.rebases):
            table.pop(path, None)
        self.dirty.discard(path)
        if wid:
            shutil.rmtree(os.path.join(self.source, ".git", "worktrees", wid), ignore_errors=True)
        shutil.rmtree(path, ignore_errors=True)

    def commit(self, path: str, changes: Changes, subject: str) -> str:
        """場所 path の先頭に、changes（名前 → 中身。None は消す）を足した commit を作る。"""
        parent = self._commit_id(path, "HEAD")
        sha = self._made(parent, _applied(self.commits[parent]["files"], changes), subject)
        self._advance(path, sha)
        return sha

    def _made(self, parent: str, files: Files, subject: str) -> str:
        """ローカルで作った commit。"""
        sha = self._new(parent, files, subject)
        self.objects.add(sha)
        return sha

    def _advance(self, cwd: str, sha: str) -> None:
        """cwd を含む worktree の先頭を sha にする（ブランチに居ればブランチを、居なければ出してある commit を動かす）。"""
        place = self._attr_place(cwd)
        branch = self.heads[place]
        if branch is None:
            self.detached[place] = sha
        else:
            self.local[branch] = sha

    def push_origin(self, branch: str, changes: Changes, subject: str) -> str:
        """ほかの clone が origin の branch に commit を足した形（ローカルの ref は動かさない）。"""
        parent = self.origin[branch]
        self.origin[branch] = self._new(parent, _applied(self.commits[parent]["files"], changes), subject)
        return self.origin[branch]

    def files(self, ref: str, cwd: str | None = None) -> Files:
        return dict(self.commits[self._commit_id(cwd or self.source, ref)]["files"])

    def snapshot(self) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str | None], dict[str, dict[str, str]]]:
        return (dict(self.origin), dict(self.tracking), dict(self.local), dict(self.heads),
                {k: dict(v) for k, v in self.attrs.items()})

    # 読む口

    def _resolve(self, cwd: str, ref: str) -> str | None:
        place = self._place(cwd)
        if place is None:
            return None
        if ref == "HEAD":
            return self._tip(place)
        for prefix, table in (("refs/heads/", self.local), ("refs/remotes/origin/", self.tracking), ("origin/", self.tracking)):
            if ref.startswith(prefix):
                return table.get(ref[len(prefix):])
        if ref in self.commits:   # まだ fetch していない commit の id は、本物の rev-parse と同じく引けない
            return ref if ref in self.objects or ref in self._reachable() else None
        return self.local.get(ref)

    def _commit_id(self, cwd: str, ref: str | None) -> str:
        """在るはずの ref の commit。無ければ本物の git と同じく GitError。"""
        sha = self._resolve(cwd, ref) if ref else None
        if sha is None:
            raise gitx.GitError(f"fatal: invalid reference: {ref}")
        return sha

    def _tip(self, place: str) -> str | None:
        """worktree の場所の先頭の commit（ブランチに居なければ、出してある commit）。"""
        branch = self.heads.get(place)
        return self.detached.get(place) or (self.local.get(branch) if branch else None)

    def _reachable(self) -> set[str]:
        return {s for sha in (*self.local.values(), *self.tracking.values()) for s in self._line(sha)}

    def _line(self, sha: str | None) -> list[str]:
        out = []
        while sha:
            out.append(sha)
            sha = self.commits[sha]["parent"]
        return out

    def _beyond(self, a: str, b: str) -> list[str]:
        """b から辿れて a から辿れない commit（a..b）の並び（新しい順）。"""
        seen = set(self._line(a))
        return [s for s in self._line(b) if s not in seen]

    def _change(self, sha: str) -> Change:
        """commit の差分（何も変えない commit は空）。"""
        parent = self.commits[sha]["parent"]
        old, new = self.commits[parent]["files"] if parent else {}, self.commits[sha]["files"]
        return tuple((f, old.get(f), new.get(f)) for f in sorted({*old, *new}) if old.get(f) != new.get(f))

    def _new_to(self, upstream: str, sha: str) -> list[str]:
        """sha の側にだけ在る commit のうち、同じ差分の commit が upstream の側に無い物の並び（新しい順）。何も変えない commit は、同じ物と見ない。"""
        theirs = {self._change(s) for s in self._beyond(sha, upstream)} - {()}
        return [s for s in self._beyond(upstream, sha) if self._change(s) not in theirs]

    def rev(self, cwd: str, ref: str) -> str | None:
        return self._resolve(cwd, ref)

    def tree_bytes(self, cwd: str, ref: str = "HEAD", paths: Sequence[str] = ()) -> int | None:
        sha = self._resolve(cwd, ref)
        if sha is None:
            return None
        return sum(len(v.encode("utf-8")) for f, v in self.commits[sha]["files"].items()
                   if not paths or any(f == p or f.startswith(f"{p}/") for p in paths))

    def is_ancestor(self, cwd: str, a: str, b: str) -> bool:
        old, new = self._resolve(cwd, a), self._resolve(cwd, b)
        return bool(old and new) and old in self._line(new)

    def applied_in(self, cwd: str, sha: str, upstream: str) -> bool:
        own, base = self._resolve(cwd, sha), self._resolve(cwd, upstream)
        return bool(own and base) and not self._new_to(given(base), given(own))

    def holding_branches(self, cwd: str, sha: str, own: str | None = None) -> list[str]:
        return sorted(b for b, tip in self.local.items() if b != own and tip and sha and sha in self._line(tip))

    def remote_rev(self, cwd: str, branch: str) -> str | None:
        return self.remote_heads(cwd).get(branch)

    def remote_heads(self, cwd: str) -> dict[str, str]:
        self._attr_place(cwd)
        return dict(self.origin)

    def local_branches(self, cwd: str) -> dict[str, str] | None:
        return dict(self.local) if self._place(cwd) else None

    def branch_names(self, cwd: str) -> set[str]:
        return {*self.local, *self.tracking} if self._place(cwd) else set()

    def fetch_heads(self, cwd: str, branches: Sequence[str]) -> None:
        missing = [b for b in branches if b not in self.origin]
        if missing:   # 1 つでも無ければ、どれも取らない
            raise gitx.GitError(f"fatal: couldn't find remote ref {missing[0]}")
        for b in branches:
            self.fetch(cwd, b)

    def subjects(self, cwd: str, a: str, b: str) -> list[str]:
        return [f"{s[:7]} {self.commits[s]['subject']}" for s in self._beyond(self._commit_id(cwd, a), self._commit_id(cwd, b))]

    def forked_paths(self, cwd: str, base: str, branch: str) -> list[str]:
        b, h = self._resolve(cwd, base), self._resolve(cwd, branch)
        if not (b and h):
            raise gitx.GitError(f"{base}...{branch} を引けない")
        seen = set(self._line(b))
        fork = next((s for s in self._line(h) if s in seen), None)
        old, new = (self.commits[fork]["files"] if fork else {}), self.commits[h]["files"]
        return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))

    def origin_head(self, cwd: str) -> str | None:
        return "origin/main" if self.has_origin_head and self._place(cwd) else None

    def default_branch(self, cwd: str) -> str:
        if self._place(cwd) and (self.has_origin_head or "main" in self.origin):
            return "main"
        raise gitx.GitError(f"{cwd}: origin の既定のブランチを決められない")

    def file_at(self, cwd: str, commit: str, path: str) -> str | None:
        sha = self._resolve(cwd, commit)
        text = self.commits[sha]["files"].get(path) if sha else None
        return None if text is None else text.strip()   # gitx の読む口は、git の出力の前後の空白と改行を外して返す

    def _place(self, cwd: str | None) -> str | None:
        """cwd を含む worktree の場所（一番深い物）。どの worktree にも入っていなければ None（git でない場所）。"""
        if not cwd:
            return None
        cwd = os.path.realpath(cwd)
        best = None
        for p in self.heads:
            if (cwd == p or cwd.startswith(p.rstrip(os.sep) + os.sep)) and (best is None or len(p) > len(best)):
                best = p
        return best

    def common_dir(self, cwd: str) -> str | None:
        if self._place(cwd) is None:
            return None
        d = os.path.join(self.source, ".git")
        os.makedirs(d, exist_ok=True)
        return d

    def git_dir(self, cwd: str) -> GitDir | None:
        place = self._place(cwd)
        if place is None:
            return None
        if place == self.source:
            return GitDir(given(self.common_dir(cwd)))
        d = os.path.join(self.source, ".git", "worktrees", self.ids[place])
        os.makedirs(d, exist_ok=True)
        return GitDir(d)

    def admin_dir(self, cwd: str) -> GitDir:
        """在るはずの worktree の管理の場所（git_dir。無ければ試験を赤にする）。"""
        return given(self.git_dir(cwd))

    def toplevel(self, cwd: str) -> str | None:
        return self._place(cwd)

    def is_main_worktree(self, cwd: str) -> bool | None:
        place = self._place(cwd)
        return None if place is None else place == self.source

    def branch(self, cwd: str) -> str | None:
        place = self._place(cwd)
        return self.heads.get(place) if place else None

    def head_sha(self, cwd: str) -> str | None:
        return self._resolve(cwd, "HEAD")

    def origin_url(self, cwd: str) -> str | None:
        return self.url if self._place(cwd) and self.url else None

    def origin_repo(self, cwd: str) -> str | None:
        url = self.origin_url(cwd)
        m = gitx._REPO.search(url) if url else None
        return f"{m.group(1)}/{m.group(2)}" if m else None

    def untracked(self, cwd: str) -> set[str]:
        return set()

    def ignored_files(self, cwd: str) -> list[str]:
        return sorted(self.ignored.get(self._place(cwd) or "", []))

    def is_clean(self, cwd: str) -> bool:
        place = self._place(cwd)
        return place is not None and place not in self.dirty and place not in self.rebases   # ぶつかったファイルは書きかけに見える

    def stashed(self, cwd: str, branch: str | None) -> bool:
        branch = branch or "(no branch)"
        return self._place(cwd) is None or any(x.startswith((f"WIP on {branch}: ", f"On {branch}: ")) for x in self.stashes)

    def unpushed(self, cwd: str, landed: Callable[[], object] | None = None) -> bool:
        """HEAD の上に、どの origin のブランチ（ローカルの控え）にも入っていない commit が有るか、今のブランチの stash が有るか。"""
        head = self.head_sha(cwd)
        if head is None:
            return True
        remote = {s for sha in self.tracking.values() for s in self._line(sha)}
        if head not in remote and not (landed and landed()):
            return True
        return self.stashed(cwd, self.branch(cwd))

    def is_merged(self, cwd: str, target: str) -> bool:
        return self.is_ancestor(cwd, "HEAD", target)

    def worktree_attrs(self, cwd: str, copies: bool = False) -> dict[str, str]:
        place = self._place(cwd)
        if place is None:
            return {}
        return gitx.shape_attrs(self.attrs.get(place, {}), self.ids.get(place) if self.attrs.get(place) else None,
                                copies=copies)

    def visited_branches(self, cwd: str) -> dict[str, int]:
        return dict(self.visits.get(self._place(cwd) or "", {}))

    def worktree_id(self, cwd: str) -> str | None:
        place = self._place(cwd)
        return self.ids.get(place) if place else None

    def listed_worktrees(self, source: str) -> list[Worktree]:
        out: list[Worktree] = []
        if self._place(source) is None:
            return out
        for p in sorted(self.heads, key=lambda p: (p != self.source, p)):
            out.append({"path": p, "head": self.head_sha(p), "branch": self.heads[p], "locked": self.locks.get(p)})
        return out

    # 書く口

    def remove_worktree(self, source: str, path: str) -> None:
        self.drop_worktree(path)

    def exclude(self, source: str, pattern: str) -> str:
        self._attr_place(source)
        if pattern in self.excludes:
            return "already"
        self.excludes.add(pattern)
        return "added"

    def enable_worktree_config(self, source: str) -> str:
        if self.worktree_config:
            return "already"
        self.worktree_config = True
        return "enabled"

    def _attr_place(self, cwd: str) -> str:
        """在るはずの worktree の場所。無ければ GitError。"""
        place = self._place(cwd)
        if place is None:
            raise gitx.GitError(f"fatal: not in a git directory: {cwd}")
        return place

    def _own_attrs(self, cwd: str) -> dict[str, str]:
        """書き換える worktree の属性の表。"""
        place = self._attr_place(cwd)
        if not self.worktree_config and len(self.heads) > 1:
            raise gitx.GitError("fatal: --worktree cannot be used with multiple working trees unless the config extension worktreeConfig is enabled")
        return self.attrs.setdefault(place, {})

    def drop_copied_attrs(self, cwd: str) -> bool:
        place = self._attr_place(cwd)
        got = self.attrs.get(place) or {}
        if not gitattrs.copy_of(got, self.ids[place] if got else None):
            return False
        self.attrs.pop(place, None)
        return True

    def set_worktree_attr(self, cwd: str, name: str, value: str) -> None:
        self._own_attrs(cwd)[name.lower()] = value

    def unset_worktree_attr(self, cwd: str, name: str) -> None:
        self._own_attrs(cwd).pop(name.lower(), None)

    def fetch(self, cwd: str, branch: str) -> None:
        if branch not in self.origin:
            raise gitx.GitError(f"fatal: couldn't find remote ref {branch}")
        self.tracking[branch] = self.origin[branch]
        self.objects.update(self._line(self.origin[branch]))

    def _publish(self, ref: str, sha: str) -> None:
        """origin のブランチ ref を sha にする。git の push はローカルの origin/<ref> も書き換える。"""
        if ref not in self.origin and gitx.clash(self.origin, ref):
            raise gitx.GitError(f"! [remote rejected] {ref} (failed to update ref)")
        self.origin[ref] = self.tracking[ref] = sha

    def push(self, cwd: str, sha: str, ref: str, force: bool = False) -> None:
        sha = self._commit_id(cwd, sha)
        if not force and ref in self.origin and self.origin[ref] not in self._line(sha):
            raise gitx.GitError(f"! [rejected] {ref} (non-fast-forward)")
        self._publish(ref, sha)

    def push_rebased(self, cwd: str, branch: str, old: str, new: str) -> None:
        now, sha = self.origin.get(branch), self._commit_id(cwd, new)
        if now != sha and (now or "") != old:   # もう new に在れば、前提の old が違っても git は断らない（する事が無い）
            raise gitx.GitError(f"! [rejected] {branch} (stale info)")
        self._publish(branch, sha)

    def drop_remote(self, cwd: str, ref: str, expect: str | None = None) -> str:
        if ref not in self.origin:
            return "absent"
        if expect and self.origin[ref] != expect:
            raise gitx.GitError(f"! [rejected] {ref} (stale info)")
        del self.origin[ref]
        self.tracking.pop(ref, None)
        return "deleted"

    def advance_branch(self, source: str, branch: str, sha: str) -> str:
        old = self.local.get(branch)
        if old is None:
            return "absent"
        if old == sha:
            return "current"
        if not self.is_ancestor(source, old, sha):   # ローカルに無い sha も、進めてよいと分からないので動かさない
            return "local_only"
        # 書きかけとぶつかる「dirty」は返さない（代表の clone の書きかけは本物の git の試験で確かめる）
        self.local[branch] = sha
        return "updated"

    def fast_forward_to(self, cwd: str, ref: str) -> FollowStatus:
        """今のブランチを ref の先頭まで fast-forward だけする（current・updated・local_only）。未コミットの変更と重なって git が断る形は
        持たない（本物の git の試験で確かめる）。"""
        target, head = self._resolve(cwd, ref), self._resolve(cwd, "HEAD")
        if target is None:
            raise gitx.GitError(f"{cwd}: {ref} が無い")
        if target in self._line(head):
            return "current"
        if head not in self._line(target):
            return "local_only"
        self._advance(cwd, target)
        return "updated"

    def fast_forward(self, cwd: str, branch: str) -> FollowStatus:
        """ローカルのブランチが origin/<branch> の祖先なら fast-forward だけする（current・updated・local_only）。"""
        target, head = self.tracking.get(branch), self._resolve(cwd, "HEAD")
        if head == target:
            return "current"
        if target is None or head not in self._line(target):   # ローカルのブランチが先に進んでいる・分かれた・origin/<branch> が読めない
            return "local_only"
        self._advance(cwd, target)
        return "updated"

    def reset_keep(self, cwd: str, branch: str) -> None:
        """origin/<branch> へ `git reset --keep` で揃える。未コミットの変更と重なって git が断る形は持たない（本物の git の試験で確かめる）。"""
        if branch not in self.tracking:
            raise gitx.GitError(f"{cwd}: origin/{branch} が無い")
        self._advance(cwd, self.tracking[branch])

    def changed_paths(self, cwd: str, since: str, path: str) -> list[str]:
        """since から HEAD までに中身の替わったファイル（path の下。cwd はリポジトリのルートと見る）。"""
        a, b = (self.files(r, cwd) for r in (since, "HEAD"))
        under = path.rstrip("/")
        return sorted(k for k in {*a, *b} if a.get(k) != b.get(k) and (under in ("", ".", k) or k.startswith(f"{under}/")))

    def rebase(self, cwd: str, onto: str) -> tuple[bool, list[str]]:
        """git の 3 方向のマージと同じ決め方で、今のブランチの commit を 1 つずつ onto の上へリベースする。ぶつかれば途中のまま返す。
        onto に同じ差分の commit が在る物と、写すと何も変えなくなる物は落とす。書きかけが有る・途中のリベースが有る・onto が無いなら始めない。"""
        place, cur = self._attr_place(cwd), self._resolve(cwd, onto)
        if cur is None or not self.is_clean(place):
            return False, self.conflicted(cwd)
        head = self._commit_id(cwd, "HEAD")
        for sha in reversed(self._new_to(cur, head)):
            if self.commits[sha]["parent"] == cur:   # もう上に乗っている commit は写し直さない
                cur = sha
                continue
            change, now = self._change(sha), self.commits[cur]["files"]
            clash = [f for f, old, new in change if now.get(f) not in (old, new)]
            if clash:
                self.rebases[place] = Stopped(self.heads[place], head, clash)
                self.heads[place], self.detached[place] = None, cur   # 途中の HEAD は、写し終えた所に居てブランチを離れている
                return False, clash
            if not change or any(now.get(f) != new for f, _, new in change):
                cur = self._made(cur, _applied(now, {f: new for f, _, new in change}), self.commits[sha]["subject"])
        self._advance(cwd, cur)
        return True, []

    def rebase_continue(self, cwd: str) -> tuple[bool, list[str]]:
        raise gitx.GitError("偽物の git はぶつかりを解いた後のリベースを続けない（本物の git の試験で確かめる）")

    def rebase_abort(self, cwd: str) -> None:
        place = self._attr_place(cwd)
        if place not in self.rebases:
            raise gitx.GitError("fatal: No rebase in progress?")
        stopped = self.rebases.pop(place)
        self.heads[place] = stopped.branch
        if stopped.branch is None:
            self.detached[place] = stopped.head
        else:   # リベースは終わるまでブランチを動かさないので、戻すのは HEAD だけ
            del self.detached[place]

    def rebasing(self, cwd: str) -> bool:
        return self._place(cwd) in self.rebases

    def conflicted(self, cwd: str) -> list[str]:
        stopped = self.rebases.get(self._place(cwd) or "")
        return list(stopped.files) if stopped else []

    def add_path(self, cwd: str, path: str) -> None:
        pass

    def add_detached(self, source: str, path: str, sha: str, lock: str | None = None, paths: Sequence[str] = ()) -> None:
        """ブランチに乗らない一時の worktree。commit の中身を本物のファイルとして出す（ツールの台本を走らせる場所）。gitx.add_detached は
        git が元の worktree から写した属性を消すので、属性は持たせない。"""
        path = os.path.realpath(path)
        sha = self._commit_id(source, sha)
        if path in self.heads:
            raise gitx.GitError(f"fatal: '{path}' already exists")
        self.heads[path] = None
        self.detached[path] = sha
        self._admin(path)
        if lock:
            self.locks[path] = lock
        os.makedirs(path, exist_ok=True)
        # git sparse-checkout の cone と同じく、paths の下の全部と、そこまでの途中のフォルダ（ルートも）の直下のファイルを出す
        materialize(path, {f: v for f, v in self.commits[sha]["files"].items()
                           if not paths or any(f.startswith(f"{p}/") or f"{p}/".startswith(f[:f.rfind("/") + 1]) for p in paths)})

    def remove_detached(self, source: str, path: str) -> None:
        self._remove(os.path.realpath(path))

    def keep_commit(self, source: str, ref: str, sha: str) -> None:
        self.kept[ref] = self._commit_id(source, sha)

    def on_some_ref(self, source: str, sha: str, prefixes: Sequence[str] = ("refs/heads", "refs/remotes", "refs/company")) -> bool:
        refs = {**{f"refs/heads/{b}": tip for b, tip in self.local.items()},
                **{f"refs/remotes/origin/{b}": tip for b, tip in self.tracking.items()}, **self.kept}
        return any(sha in self._line(tip) for ref, tip in refs.items() if any(ref == p or ref.startswith(f"{p}/") for p in prefixes))

    def drop_stray_upstreams(self, source: str, branches: Iterable[str | None]) -> list[tuple[str, str]]:
        """upstream が別の名前のブランチを指す物だけ外し、[(ブランチ, 外す前の ref)] を返す。"""
        dropped = []
        for b in dict.fromkeys(x for x in branches if x):
            ref = self.upstreams.get(b)
            if ref and ref != f"refs/heads/{b}":
                del self.upstreams[b]
                dropped.append((b, ref))
        return dropped

    def delete_branch(self, source: str, branch: str, expected_sha: str) -> DeleteEnd:
        now = self.local.get(branch)
        if not now:
            return "absent"
        if now != expected_sha:
            return "moved"
        if self._in_use(branch):
            raise gitx.GitError(f"error: cannot delete branch '{branch}' used by worktree")
        del self.local[branch]
        self.upstreams.pop(branch, None)   # git は、消したブランチの設定（branch.<名前>.*）も消す
        return "deleted"


class Repos:
    """いくつかのリポジトリの偽物（FakeGit）を 1 つの口にまとめる。場所を取る口は、その場所を持つリポジトリの偽物へ渡す
    （どれも持たなければ最初の物。git でない場所の答えを返す）。"""

    def __init__(self, *gits: FakeGit) -> None:
        self.gits = list(gits)

    def of(self, cwd: str) -> FakeGit:
        return next((g for g in self.gits if g._place(cwd) is not None), self.gits[0])

    def __getattr__(self, name: str) -> Any:
        got = getattr(self.gits[0], name)
        if not callable(got) or isinstance(got, type) or name in ("root_of", "former_names", "inherited", "inherited_since",
                                                                         "inherited_names", "inherited_desk", "clash",
                                                                         "ask_branch"):
            return got
        return lambda cwd, *a, **k: getattr(self.of(cwd), name)(cwd, *a, **k)


def materialize(path: str | os.PathLike[str], files: Mapping[str, str]) -> None:
    """場所 path に files の中身を書く（--land がファイルとして読む物。ゲートの CI の定義〔land.ci_on〕など）。"""
    for rel, text in files.items():
        p = pathlib.Path(path, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


BRANCHES = [f"feat/{n}" for n in range(1, 10)]


def world() -> tuple[FakeGit, str, str]:
    """gitworld.make_world と同じ形の世界を偽物の git の上に作る。(git の偽物, 元の clone のパス, worktree の置き場)。
    origin には main と feat/1〜feat/9 が在る（どれも最初の commit。.gitignore を持つ）。元の clone は main に居て、.gitignore に
    当たるファイル frontend/.env.local が本物のファイルとして在る（写すファイルの試験が読む）。"""
    t = pathlib.Path(scratch(prefix="dispatch-fake-")).resolve()
    src = t / "src"
    g = FakeGit(str(src), {".gitignore": "frontend/.env.local\n"}, url=str(t / "o" / "r.git"), branches=BRANCHES)
    materialize(g.source, {".gitignore": "frontend/.env.local\n", "frontend/.env.local": "SECRET=1\n"})
    g.ignored[g.source] = ["frontend/.env.local"]
    root = t / "worktrees"
    root.mkdir()
    return g, g.source, str(root)


class _NoGit:
    """外のコマンドの既定の起動（cmdrun.py。gitx の起動もここを通る）の subprocess の代わり。git を起動しようとしたら試験を赤にする
    （偽物の git の世界で、製品のコードが ports.git を通らずに gitx を直に呼んだ所を見つける）。git でないコマンドは本物の subprocess に渡す。"""

    def __init__(self, real: ModuleType) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def run(self, argv: Sequence[str], *args: Any, **kwargs: Any) -> Any:
        if argv and os.path.basename(str(argv[0])) == "git":
            caller = next((f for f in reversed(traceback.extract_stack()[:-1]) if not f.filename.endswith(("gitx.py", "gitcore.py", "gitattrs.py", "gitland.py", "cmdrun.py", "fakegit.py"))), None)
            where = f"（{os.path.basename(caller.filename)}:{caller.lineno} {caller.name}）" if caller else ""
            raise AssertionError(f"偽物の git の世界で本物の git を起動した{where}: {' '.join(map(str, argv[:6]))}")
        return self._real.run(argv, *args, **kwargs)


def forbid_real_git(case: unittest.TestCase) -> None:
    """試験（unittest.TestCase）の間、gitx が git を起動したら赤にする（gitx の起動は cmdrun.run を通るので、cmdrun の subprocess を替える）。"""
    patcher = mock.patch.object(cmdrun, "subprocess", _NoGit(subprocess))
    patcher.start()
    case.addCleanup(patcher.stop)


def wire(case: unittest.TestCase, g: Git, *modules: ModuleType) -> None:
    """試験（unittest.TestCase）の間、modules（フックなど単独の入口のモジュール。ports.git を持たず、モジュールの gitx を git の口に使う）
    の gitx を git の偽物 g に替え、本物の git の起動を赤にする（forbid_real_git）。フックが既定の引数で場所の部署の属性を読む口
    （placeattrs.read）と、role_hook から分けた部品（roleopen・roleseat・roleshape。待ち受けの部品も読む）の gitx も、いつも一緒に替える
    （フックの _attrs を placeattrs に寄せる前は、各フックの gitx を引いていた）。"""
    forbid_real_git(case)
    for m in (placeattrs, roleopen, roleseat, roleshape, *modules):
        patcher = mock.patch.object(m, "gitx", g)
        patcher.start()
        case.addCleanup(patcher.stop)
