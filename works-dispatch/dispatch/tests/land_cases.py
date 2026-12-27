"""test_land*.py の試験が共に使う物: 本物の git の世界（World・Ports）、偽物の git の世界（FakeWorld・FakePorts）、
試験の土台のクラス LandCase（test_ の method は持たない）、会社の形の [land] の例。"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from . import DISPATCH  # noqa: F401
import config
import gitx
import landgate
import landing
import landplace
import landtidy
import wiring
from config import Repo

from . import fakegit
from . import scratch, write
from .gitworld import porcelain_worktrees
from .portstubs import BarePorts, GhStub, TermStub, swap
from .typed import pane, place

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import Any
    from cleantypes import DeptRow
    from landtypes import Checker
    from porttypes import AgentStatus, BranchPr, Pane, Place, PromptEnd, Run


AnyWorld = typing.Union["World", "FakeWorld"]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout.strip()


def commit(cwd: str, msg: str = "x") -> str:
    git("-C", cwd, "add", "--all")
    git("-C", cwd, "commit", "-q", "-m", msg)
    return git("-C", cwd, "rev-parse", "HEAD")


# git の持ち主の設定（署名・フックなど）に左右されないよう、全体の設定を空のファイルにし、名前とメールを環境で渡す
def isolated_git(tmp: str) -> mock._patch_dict:
    empty = os.path.join(tmp, "gitconfig")
    write(empty, "")
    return mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": empty, "GIT_CONFIG_NOSYSTEM": "1",
                                        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


class World:
    """裸の origin・元の clone・部署の worktree（ブランチ feat/a）。元の clone は main に居る。"""

    def __init__(self, tmp: str, files: Mapping[str, str] | None = None) -> None:
        self.tmp = tmp
        self.remote = os.path.join(tmp, "o", "r.git")
        self.source = os.path.join(tmp, "src")
        git("init", "--bare", "-q", "-b", "main", self.remote)
        git("clone", "-q", self.remote, self.source)
        git("-C", self.source, "symbolic-ref", "HEAD", "refs/heads/main")
        for rel, text in (files or {"README.md": "r\n"}).items():
            write(os.path.join(self.source, rel), text)
        commit(self.source, "init")
        git("-C", self.source, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", self.source, "fetch", "-q", "origin")
        git("-C", self.source, "remote", "set-head", "origin", "main")   # git の版によらず origin/HEAD を持たせる
        self.dept = os.path.join(tmp, "wt", "a")
        git("-C", self.source, "worktree", "add", "-q", "-b", "feat/a", self.dept, "origin/main")

    def work(self, rel: str = "a.txt", text: str = "a\n") -> str:
        write(os.path.join(self.dept, rel), text)
        return commit(self.dept, "部署の作業")

    def move_main(self) -> None:
        """ほかの部署が先にメインブランチに入れた形: origin の main を 1 つ進める。"""
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", self.remote, other)
        write(os.path.join(other, "b.txt"), "b\n")
        commit(other, "ほかの部署")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")

    def origin(self, ref: str) -> str:
        return git("--git-dir", self.remote, "rev-parse", f"refs/heads/{ref}")

    def has(self, ref: str) -> bool:
        return subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"],
                              capture_output=True).returncode == 0


class FakeHerdr(TermStub):
    """端末の口。部署のペイン 1 つだけを持ち、worktree は本物の git から並べる。"""

    def __init__(self, world: AnyWorld) -> None:
        self.world = world
        self.prompts: list[tuple[str, str]] = []
        self._panes = [pane("P1", workspace_id="W1", cwd=world.dept, agent="claude")]

    def panes(self) -> list[Pane]:
        return list(self._panes)

    def worktrees(self, source: str) -> list[Place]:
        return [place(w["path"], w["branch"], linked=os.path.realpath(w["path"]) != os.path.realpath(source),
                      workspace="W1" if os.path.realpath(w["path"]) == os.path.realpath(self.world.dept) else None)
                for w in porcelain_worktrees(source)]

    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ()) -> PromptEnd:
        self.prompts.append((target, text))
        return "sent"


class FakeGh(GhStub):
    """ゲートの CI。conclusion を試験が決める。on_run は run を返す前に呼ぶ（その間にメインブランチが進む形を作る）。"""

    def __init__(self, conclusion: str = "success", appear: int = 0, on_run: Callable[[], object] | None = None, open_pr: BranchPr | None = None,
                 pulls: list[BranchPr] | None = None) -> None:
        self.conclusion, self.appear, self.on_run = conclusion, appear, on_run
        # pulls: そのブランチを head にする既存の PR の並び（open_pr は 1 件だけのとき）。pr_for_branch が ghx と同じ選び方で返す
        self.asked = 0
        self.prs: list[tuple[str, str]] = []
        self.asked_bases: list[str | None] = []
        self.seen: tuple[str, str] | None = None   # 最後に run を問われたブランチと commit
        self.pulls = pulls if pulls is not None else ([open_pr] if open_pr else [])

    def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[Run]:
        self.asked += 1
        self.seen = (branch, sha)
        if self.asked <= self.appear:
            return []
        if self.on_run:
            self.on_run()
        return [{"id": 7, "status": "in_progress", "conclusion": None, "url": "https://ci/7"}]

    def watch_run(self, repo: str, run_id: int, *, env: Mapping[str, str] | None = None) -> Run:
        return {"id": run_id, "status": "completed", "conclusion": self.conclusion, "url": "https://ci/7"}

    def run_failure(self, repo: str, run_id: int, lines: int = 20, *, env: Mapping[str, str] | None = None) -> list[str]:
        return ["落ちた job: test（step: run）", "AssertionError: 版が据え置き"]

    def pr_for_branch(self, repo: str, branch: str, *, env: Mapping[str, str] | None = None, base: str | None = None) -> BranchPr | None:
        self.asked_bases.append(base)
        mine = [x for x in self.pulls if base is None or x["base"] == base]   # gh pr list --base で絞るのと同じ
        return next((x for x in mine if x["state"] == "OPEN"), mine[0] if mine else None)

    def open_prs_onto(self, repo: str, base: str, *, env: Mapping[str, str] | None = None) -> list[int]:
        return [x["number"] for x in self.pulls if x["base"] == base and x["state"] == "OPEN"]

    def create_pr(self, repo: str, branch: str, base: str, *, env: Mapping[str, str] | None = None) -> str:
        self.prs.append((branch, base))
        return "https://pr/1"


class Ports(BarePorts):
    """--land に渡す外への口の束。git は本物で、部署の属性は attrs（既定は worker の a）。"""

    term: FakeHerdr

    def __init__(self, world: AnyWorld, gh: FakeGh | None = None, attrs: Mapping[str, str] | None = None) -> None:
        super().__init__(git=gitx, term=FakeHerdr(world), gh=gh or FakeGh())
        self.world = world
        self._attrs = attrs or {"name": "a", "session": "s1", "role": "worker"}

    def attrs(self, path: str) -> Attrs:
        return Attrs.of(self._attrs if os.path.realpath(path) == os.path.realpath(self.world.dept) else {})

    def default_branch(self, repo: Repo) -> str:
        return "main"


class FakeWorld:
    """World と同じ形の世界を、偽物の git の上に作る。部署の場所には、--land がファイルとして読む物（CI の定義など）だけを書く。"""

    def __init__(self, tmp: str, files: dict[str, str] | None = None) -> None:
        self.tmp = tmp
        files = files or {"README.md": "r\n"}
        self.g = fakegit.FakeGit(os.path.join(tmp, "src"), files)
        self.source = self.g.source
        self.dept = self.g.add_worktree(os.path.join(tmp, "wt", "a"), "feat/a", "origin/main")
        fakegit.materialize(self.dept, files)

    def work(self, rel: str = "a.txt", text: str = "a\n") -> str:
        return self.g.commit(self.dept, {rel: text}, "部署の作業")

    def move_main(self, rel: str = "b.txt", text: str = "b\n") -> str:
        return self.g.push_origin("main", {rel: text}, "ほかの部署")

    def origin(self, ref: str) -> str:
        return self.g.origin[ref]

    def has(self, ref: str) -> bool:
        return ref in self.g.origin

    def log(self, n: int) -> list[str]:
        """origin の main の新しい方から n 件の件名。"""
        return [self.g.commits[s]["subject"] for s in self.g._line(self.g.origin["main"])[:n]]


class FakePorts(Ports):
    """偽物の git を口に持つ Ports。worktree の並びも偽物の git から読む。"""

    def __init__(self, world: FakeWorld, gh: FakeGh | None = None, attrs: Mapping[str, str] | None = None) -> None:
        super().__init__(world, gh, attrs)
        self.fake = world.g
        self.git = world.g

    def places(self, repo: Repo) -> list[Place]:
        return [place(p, b, linked=p != self.fake.source, workspace="W1" if p == self.world.dept else None)
                for p, b in self.fake.heads.items()]


NO_CONFIG = config.Config(100, "", (), ())   # アカウントも [[repos]] も書いていない設定


def no_rows(cfg: config.Config, repo: Repo, ports: wiring.Ports, found: Sequence[Place]) -> tuple[list[DeptRow], list[str]]:
    """部署の行を読む関数（cleans._department_rows）の代わり。(部署の行の並び, 注記の並び)。"""
    return [], []


def no_fold() -> landtidy.Fold:
    """片付けの候補が無い回の、片付けの決め手。"""
    return landtidy.Fold(NO_CONFIG, no_rows, {"running": "-", "persistent": "-"})


class StuckLocalMain:
    """本物の git（gitx）の口のうち、ローカルのブランチを進める advance_branch だけが誤りを返す。"""

    def __getattr__(self, name: str) -> Any:
        return getattr(gitx, name)

    def advance_branch(self, source: str, branch: str, sha: str) -> str:
        raise gitx.GitError("進められない")


class LandCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = os.path.realpath(scratch(prefix="dispatch-land-"))
        self.env = isolated_git(self.tmp)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.config = os.path.join(self.tmp, "conf", "dispatch.toml")   # 無いファイル（設定の置き場を一時のフォルダに向ける）
        # 部署へのタスクは窓に打たず、--say と同じ口（landplace.tell）でログに知らせを置く。ここでは置いた (部署の名前, 文) を控える
        self.told: list[tuple[str, str]] = []
        self.tell_code = 0
        tell = swap(landplace, "tell", landplace.tell)(self.fake_tell)
        tell.start()
        self.addCleanup(tell.stop)

    def fake_tell(self, name: str, text: str, config_path: str | None, ports: wiring.Ports, cwd: str) -> tuple[int, str]:
        if self.tell_code:
            return self.tell_code, "置けない"
        self.told.append((name, text))
        return 0, ""

    def land(self, world: AnyWorld, ports: Ports, rows: Callable[..., list[DeptRow]] | None = None, checker: Checker = landgate.run_check, name: str = "a", dry_run: bool = False, keep_removal: bool = False) -> tuple[int, str]:
        """rows は部署の行の並びを返す関数（省けば行は無い）。"""
        repo = Repo("o/r", "", world.source, (), None, None)
        def read(cfg: config.Config, repo: Repo, ports: wiring.Ports, found: Sequence[Place]) -> tuple[list[DeptRow], list[str]]:
            return rows(cfg, repo, ports, found) if rows else [], []
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fold = landtidy.Fold(NO_CONFIG, read, {"running": "会話がまだ動いている", "persistent": "always の部署は畳まない"})
            code = landing.main(landing.Request(repo, name, fold, self.config, keep_removal),
                                landgate.Outer(ports, pause=lambda: None, checker=checker), dry_run=dry_run)
        return code, out.getvalue()


CI_RULES = '[land]\nmode = "ff-after-ci"\ngate = "release/*"\n'
FLOW = ".github/workflows/t.yml"
CI_FILES = {".claude/company.toml": CI_RULES, FLOW: "on:\n  push:\n    branches: ['release/**']\n"}


QUEUE_RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\nqueue = "land-queue"\n'
