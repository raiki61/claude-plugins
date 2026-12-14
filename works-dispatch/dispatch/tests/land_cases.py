"""test_land*.py の試験が共に使う物: 本物の git の世界（World・Ports）、偽物の git の世界（FakeWorld・FakePorts）、
試験の土台のクラス LandCase（test_ の method は持たない）、会社の形の [land] の例。"""

import contextlib
import io
import os
import subprocess
import unittest
from unittest import mock

from . import DISPATCH  # noqa: F401
import gitx
import herdr as real_herdr
import landing
import landplace
import selfreview
from config import Repo

from . import fakegit
from . import scratch, write


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout.strip()


def commit(cwd, msg="x"):
    git("-C", cwd, "add", "--all")
    git("-C", cwd, "commit", "-q", "-m", msg)
    return git("-C", cwd, "rev-parse", "HEAD")


# git の持ち主の設定（署名・フックなど）に左右されないよう、全体の設定を空のファイルにし、名前とメールを環境で渡す
def isolated_git(tmp):
    empty = os.path.join(tmp, "gitconfig")
    write(empty, "")
    return mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": empty, "GIT_CONFIG_NOSYSTEM": "1",
                                        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


class World:
    """裸の origin・元の clone・部署の worktree（ブランチ feat/a）。元の clone は main に居る。"""

    def __init__(self, tmp, files=None):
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

    def work(self, rel="a.txt", text="a\n"):
        write(os.path.join(self.dept, rel), text)
        return commit(self.dept, "部署の作業")

    def move_main(self):
        """ほかの部署が先にメインブランチに入れた形: origin の main を 1 つ進める。"""
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", self.remote, other)
        write(os.path.join(other, "b.txt"), "b\n")
        commit(other, "ほかの部署")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")

    def origin(self, ref):
        return git("--git-dir", self.remote, "rev-parse", f"refs/heads/{ref}")

    def has(self, ref):
        return subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"],
                              capture_output=True).returncode == 0


class FakeHerdr:
    Error = real_herdr.Error

    def __init__(self, world):
        self.world = world
        self.prompts = []
        self._panes = [{"pane_id": "P1", "workspace_id": "W1", "cwd": world.dept, "agent": "claude"}]

    def panes(self):
        return list(self._panes)

    def worktrees(self, source):
        out = []
        for block in git("-C", source, "worktree", "list", "--porcelain").split("\n\n"):
            lines = dict(line.split(" ", 1) if " " in line else (line, "") for line in block.splitlines())
            if "worktree" in lines:
                path = os.path.normpath(lines["worktree"])
                out.append({"path": path, "branch": lines.get("branch", "").replace("refs/heads/", "") or None,
                            "linked": os.path.realpath(path) != os.path.realpath(source), "prunable": False,
                            "workspace": "W1" if os.path.realpath(path) == os.path.realpath(self.world.dept) else None})
        return out

    def prompt(self, target, text, wait):
        self.prompts.append((target, text))
        return "sent"


class FakeGh:
    """ゲートの CI。conclusion を試験が決める。on_run は run を返す前に呼ぶ（その間にメインブランチが進む形を作る）。"""

    def __init__(self, conclusion="success", appear=0, on_run=None, open_pr=None, pulls=None):
        self.conclusion, self.appear, self.on_run = conclusion, appear, on_run
        # pulls: そのブランチを head にする既存の PR の並び（open_pr は 1 件だけのとき）。pr_for_branch が ghx と同じ選び方で返す
        self.asked, self.prs, self.asked_bases = 0, [], []
        self.pulls = pulls if pulls is not None else ([open_pr] if open_pr else [])

    def runs_for(self, repo, branch, sha, env=None):
        self.asked += 1
        self.seen = (branch, sha)
        if self.asked <= self.appear:
            return []
        if self.on_run:
            self.on_run()
        return [{"id": 7, "status": "in_progress", "conclusion": None, "url": "https://ci/7"}]

    def watch_run(self, repo, run_id, env=None):
        return {"id": run_id, "status": "completed", "conclusion": self.conclusion, "url": "https://ci/7"}

    def run_failure(self, repo, run_id, lines=20, env=None):
        return ["落ちた job: test（step: run）", "AssertionError: 版が据え置き"]

    def pr_for_branch(self, repo, branch, env=None, base=None):
        self.asked_bases.append(base)
        mine = [x for x in self.pulls if base is None or x["base"] == base]   # gh pr list --base で絞るのと同じ
        return next((x for x in mine if x["state"] == "OPEN"), mine[0] if mine else None)

    def open_prs_onto(self, repo, base, env=None):
        return [x["number"] for x in self.pulls if x["base"] == base and x["state"] == "OPEN"]

    def create_pr(self, repo, branch, base, env=None):
        self.prs.append((branch, base))
        return "https://pr/1"


class Ports:
    def __init__(self, world, gh=None, attrs=None):
        self.world = world
        self.term = FakeHerdr(world)
        self.gh = gh or FakeGh()
        self.git = gitx
        self._attrs = attrs or {"name": "a", "session": "s1", "role": "worker"}
        self.account_env = {}   # claude を呼ぶ環境（本物は Ports.account_env）
        self.missing, self.reviewed_asks = None, []   # self_review の答え（訳を入れると無い）と、問われた (場所, メインブランチ, 先頭)

    def places(self, repo):
        return self.term.worktrees(repo.source)

    def attrs(self, path):
        return dict(self._attrs) if os.path.realpath(path) == os.path.realpath(self.world.dept) else {}

    def is_clean(self, path):
        return gitx.is_clean(path)

    def default_branch(self, repo):
        return "main"

    def gh_env(self, repo):
        return None

    def self_review(self, path, base, head):
        """人にレビューを頼む前の見直しの実行（本物は wiring.Ports.self_review）。既定は先頭そのものを見た実行が在る。
        missing に訳を入れると無い（selfreview.Missing）。"""
        self.reviewed_asks.append((path, base, head))
        if self.missing:
            raise selfreview.Missing(self.missing)
        return {"run": "run-1", "reviewed": head, "after": []}


class FakeWorld:
    """World と同じ形の世界を、偽物の git の上に作る。部署の場所には、--land がファイルとして読む物（CI の定義など）だけを書く。"""

    def __init__(self, tmp, files=None):
        self.tmp = tmp
        files = files or {"README.md": "r\n"}
        self.g = fakegit.FakeGit(os.path.join(tmp, "src"), files)
        self.source = self.g.source
        self.dept = self.g.add_worktree(os.path.join(tmp, "wt", "a"), "feat/a", "origin/main")
        fakegit.materialize(self.dept, files)

    def work(self, rel="a.txt", text="a\n"):
        return self.g.commit(self.dept, {rel: text}, "部署の作業")

    def move_main(self, rel="b.txt", text="b\n"):
        return self.g.push_origin("main", {rel: text}, "ほかの部署")

    def origin(self, ref):
        return self.g.origin[ref]

    def has(self, ref):
        return ref in self.g.origin

    def log(self, n):
        """origin の main の新しい方から n 件の件名。"""
        return [self.g.commits[s]["subject"] for s in self.g._line(self.g.origin["main"])[:n]]


class FakePorts(Ports):
    """偽物の git を口に持つ Ports。worktree の並びと場所のきれいさも偽物の git から読む。"""

    def __init__(self, world, gh=None, attrs=None):
        super().__init__(world, gh, attrs)
        self.git = world.g

    def places(self, repo):
        g = self.world.g
        return [{"path": p, "branch": b, "linked": p != g.source, "prunable": False,
                 "workspace": "W1" if p == self.world.dept else None} for p, b in g.heads.items()]

    def is_clean(self, path):
        return self.git.is_clean(path)


def no_rows(cfg, repo, ports, found, notes):
    return []


class StuckLocalMain:
    """本物の git（gitx）の口のうち、ローカルのブランチを進める advance_branch だけが誤りを返す。"""

    def __getattr__(self, name):
        return getattr(gitx, name)

    def advance_branch(self, *args, **kwargs):
        raise gitx.GitError("進められない")


class LandCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(scratch(prefix="dispatch-land-"))
        self.env = isolated_git(self.tmp)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.config = os.path.join(self.tmp, "conf", "dispatch.toml")   # 無いファイル（設定の置き場を一時のフォルダに向ける）
        # 部署へのタスクは窓に打たず、--say と同じ口（landplace.tell）でログに知らせを置く。ここでは置いた (部署の名前, 文) を控える
        self.told, self.tell_code = [], 0
        tell = mock.patch.object(landplace, "tell", self.fake_tell)
        tell.start()
        self.addCleanup(tell.stop)

    def fake_tell(self, name, text, config_path, ports, cwd):
        if self.tell_code:
            return self.tell_code, "置けない"
        self.told.append((name, text))
        return 0, ""

    def land(self, world, ports, rows=no_rows, checker=None, today="2026-10-16", name="a", dry_run=False, keep_removal=False):
        repo = Repo("o/r", "", world.source, (), None, None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = landing.main(None, repo, name, ports, rows, {"running": "会話がまだ動いている", "persistent": "always の部署は畳まない"},
                                self.config, pause=lambda: None, today=today, dry_run=dry_run, keep_removal=keep_removal,
                                **({"checker": checker} if checker else {}))
        return code, out.getvalue()


CI_RULES = '[land]\nmode = "ff-after-ci"\ngate = "release/*"\n'
FLOW = ".github/workflows/t.yml"
CI_FILES = {".claude/company.toml": CI_RULES, FLOW: "on:\n  push:\n    branches: ['release/**']\n"}


QUEUE_RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\nqueue = "land-queue"\n'
