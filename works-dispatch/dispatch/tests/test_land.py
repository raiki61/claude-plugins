"""部署の成果をメインブランチに入れる（入口の --land。landing.py と nodes/land.py・nodes/bump.py）。

判断の筋（ゲートの結果・push の断り・メインブランチが先に進んだ・部署に頼む文など）は、git の偽物（fakegit.FakeGit を ports.git に渡す。
FakeWorld・FakePorts）で試す。本物の git は、git との境目を確かめる試験（World・Ports）だけで使う: リベースとぶつかりの解き方・
代表の clone の書きかけとフック・属性の書き読み・片付け・版上げの一時の worktree・diff と blame の字の読み方。境目の試験は、一時の
フォルダに、GitHub に見立てた裸のリポジトリと、それを origin にした元の clone と、部署の worktree を作る。
本物の GitHub と本物の main には触らない。herdr と gh は偽物にする（gh の偽物は、ゲートの CI の結果を試験が決める）。
"""

import contextlib
import io
import json
import os
import pathlib
import signal
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from . import DISPATCH  # noqa: F401
import dispatch
import shapes
import ghx
import gitx
import herdr as real_herdr
import landing
import landorder
import queuerun
from config import Repo
from nodes import bump, land, landqueue

from . import fakegit
from . import rmtree, scratch, write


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


MARKET = """{
  "name": "m",
  "metadata": {
    "description": "d",
    "version": "0.9.0"
  },
  "plugins": [
    {"name": "one", "source": "./one"},
    {"name": "two", "source": "./two"}
  ]
}
"""

CHANGELOG = """# 変更の記録

## [Unreleased]

## [0.1.0] - 2026-01-01

### Added

- 始め
"""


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


class LandCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(scratch(prefix="dispatch-land-"))
        self.env = isolated_git(self.tmp)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.config = os.path.join(self.tmp, "conf", "dispatch.toml")   # 無いファイル（設定の置き場を一時のフォルダに向ける）
        # 部署へのタスクは窓に打たず、--say と同じ口（landing.tell）でログに知らせを置く。ここでは置いた (部署の名前, 文) を控える
        self.told, self.tell_code = [], 0
        tell = mock.patch.object(landing, "tell", self.fake_tell)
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


class FastForwardAfterCi(LandCase):
    def test_green_and_main_is_ancestor_fast_forwards_main_and_drops_the_gate_branch(self):
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertEqual(ports.gh.seen, ("release/a", head))
        self.assertFalse(w.has("release/a"), "入れた後もゲートのブランチが origin に残っている")
        self.assertEqual(w.g.local["main"], head, "手元のメインブランチが fast-forward されていない")
        self.assertEqual(self.told, [])
        self.assertEqual(w.g.attrs[w.dept]["base"], head, "入れた後のメインブランチを、次の書き換えのゲートの位置にする")

    def test_waits_until_the_run_appears(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(appear=3))
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertEqual(ports.gh.asked, 5)   # 現れるまでの 4 回と、待ち終えた後に遅れて載る run が無いかを見る 1 回

    def test_gate_without_ci_for_its_branch_stops_before_pushing(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": CI_RULES})
        before = w.origin("main")
        w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertIn("CI が起きない", out)
        self.assertFalse(w.has("release/a"))
        self.assertEqual(w.origin("main"), before)
        self.assertEqual(ports.gh.asked, 0)

    def test_gate_branch_that_names_the_department_branch_stops(self):
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "feat/*"\n'})
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 1)
        self.assertIn("部署のブランチと同じ名前", out)
        self.assertEqual(w.origin("feat/a"), head)

    def test_refused_push_without_main_moving_stops_without_asking(self):
        w = FakeWorld(self.tmp, CI_FILES)
        before = w.origin("main")
        w.work()
        ports = FakePorts(w)
        real = w.g.push

        def push(cwd, sha, ref, force=False):
            if ref == "main":
                raise gitx.GitError("protected branch")
            return real(cwd, sha, ref, force)
        with mock.patch.object(w.g, "push", push):
            code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertIn("push が断られた", out)
        self.assertEqual(self.told, [])
        self.assertEqual(w.origin("main"), before)

    def test_refused_push_because_main_moved_rebases_and_runs_the_gate_again(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w)
        real, refused = w.g.push, []

        def push(cwd, sha, ref, force=False):
            if ref == "main" and not refused:
                refused.append(1)
                w.move_main()   # ほかの処理が先に push した
                raise gitx.GitError("rejected (fetch first)")
            return real(cwd, sha, ref, force)
        with mock.patch.object(w.g, "push", push):
            code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("リベースしたブランチで、ゲートから回し直す", out)
        self.assertEqual(w.log(2), ["部署の作業", "ほかの部署"])
        self.assertEqual(self.told, [])

    def test_the_after_signal_is_called_once_after_the_push_with_the_department_attrs(self):
        rules = CI_RULES + '[[land.after]]\nrole = "r"\ntool = "t"\n'
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": rules})
        head = w.work()
        calls = []

        def after(items, source, attrs, **kw):
            calls.append((items, source, attrs.get("name"), w.origin("main"), kw))
            return ["合図の行"]
        repo = Repo("o/r", "", w.source, (), None, None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = landing.main(None, repo, "a", FakePorts(w), no_rows, {"persistent": "-"}, self.config, pause=lambda: None,
                                after=after)
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(calls, [([{"role": "r", "tool": "t", "input": {}}], w.source, "a", head, {})])
        self.assertIn("合図の行", out.getvalue())

    def test_failure_after_the_push_still_finishes_the_landing(self):
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        seen = []

        def broken(*a, **k):
            raise gitx.GitError("lock")
        with mock.patch.object(w.g, "advance_branch", broken):
            code, out = self.land(w, FakePorts(w), rows=lambda *a: seen.append(1) or [])
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("そろえられなかった", out)
        self.assertFalse(w.has("release/a"))
        self.assertEqual(seen, [1])

    def test_main_moved_before_the_gate_is_rebased_by_git_and_lands(self):
        # メインブランチが先に進んでも、git が機械でリベースできれば --land が自分でリベースしてゲートに出す（部署の会話に頼まない）
        w = World(self.tmp, CI_FILES)
        w.work()
        w.move_main()
        ports = Ports(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("git でメインブランチの上にリベースした", out)
        self.assertEqual(self.told, [])
        self.assertEqual(git("--git-dir", w.remote, "log", "-2", "--format=%s", "main").splitlines(), ["部署の作業", "ほかの部署"])
        self.assertEqual(w.origin("feat/a"), w.origin("main"))   # origin の部署のブランチもリベースした物

    def test_main_moved_with_a_conflict_git_cannot_solve_asks_the_department_and_restores_the_branch(self):
        # 本物の git のぶつかりとやめ方は GitRebase（境目の試験）が確かめる
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work(rel="b.txt", text="部署の b\n")   # ほかの部署も b.txt を書く
        w.move_main()
        moved = w.origin("main")
        ports = FakePorts(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), moved)
        self.assertFalse(w.has("release/a"), "リベースが要るのにゲートに出した")
        self.assertEqual(w.g.rev(w.dept, "HEAD"), head, "リベースを元に戻していない")
        self.assertFalse(w.g.rebasing(w.dept), "リベースを途中のまま残した")
        self.assertEqual(len(self.told), 1)
        self.assertIn("リベースし", self.told[0][1])
        self.assertIn("版を上げ直して", self.told[0][1])
        self.assertIn("ぶつかるファイル: b.txt", self.told[0][1])

    def test_a_changelog_conflict_at_the_top_of_unreleased_is_solved_with_the_department_lines_first(self):
        log = "# 記録\n\n## [Unreleased]\n\n## [0.1.0] - 2026-10-01\n\n- 初め\n"
        w = World(self.tmp, {**CI_FILES, "CHANGELOG.md": log})
        w.work(rel="CHANGELOG.md", text=log.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 部署の直し\n"))
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "CHANGELOG.md"), log.replace("## [Unreleased]\n", "## [Unreleased]\n\n## [0.1.1] - 2026-10-02\n\n- ほかの直し\n"))
        commit(other, "ほかの部署")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        ports = Ports(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        got = git("--git-dir", w.remote, "show", "main:CHANGELOG.md")
        self.assertNotIn("<<<<<<<", got)
        self.assertLess(got.index("- 部署の直し"), got.index("## [0.1.1]"))   # 部署の書き足しは Unreleased のすぐ下に
        self.assertLess(got.index("## [Unreleased]"), got.index("- 部署の直し"))
        self.assertIn("- ほかの直し", got)

    def test_main_moved_while_the_gate_ran_is_rebased_and_the_gate_runs_again(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        moved = []

        def once():
            if not moved:
                moved.append(1)
                w.move_main()
        ports = FakePorts(w, FakeGh(on_run=once))
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("リベースしたブランチで、ゲートから回し直す", out)
        self.assertEqual(w.log(2), ["部署の作業", "ほかの部署"])
        self.assertEqual(w.origin("feat/a"), w.origin("main"))   # origin の部署のブランチもリベースした物
        self.assertEqual(self.told, [])

    def test_resolve_changelog_leaves_other_conflicts_alone(self):
        d = scratch()
        path = os.path.join(d, "CHANGELOG.md")
        write(path, "# 記録\n\n## [0.1.0]\n<<<<<<< HEAD\nあ\n=======\nい\n>>>>>>> c\n")
        self.assertFalse(land.resolve_changelog(path))   # Unreleased の頭でないぶつかり
        other = os.path.join(d, "README.md")
        write(other, "## [Unreleased]\n<<<<<<< HEAD\nあ\n=======\nい\n>>>>>>> c\n")
        self.assertFalse(land.resolve_changelog(other))   # 変更の記録でないファイル

    def test_the_main_clone_with_unrelated_drafts_is_fast_forwarded_and_old_pre_push_checks_there_do_not_run(self):
        # 代表の clone の書きかけ（持ち主の日記）がメインブランチの変更に触れなければ、fast-forward で進める。push は部署の作業場から打つので、代表の
        # clone の古い push 前のゲート（.githooks）は走らない（2026-10-17 の my_notes。5d75df）
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "diary.md"), "書きかけ\n")   # 追跡していないファイル
        git("-C", w.source, "config", "core.hooksPath", ".githooks")
        write(os.path.join(w.source, ".githooks", "pre-push"), "#!/bin/sh\nexit 1\n")   # 代表の clone の作業ツリーにだけ在る古いゲート
        os.chmod(os.path.join(w.source, ".githooks", "pre-push"), 0o755)
        head = w.work()
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("手元の main: updated", out)
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), head)
        self.assertEqual(pathlib.Path(w.source, "diary.md").read_text(encoding="utf-8"), "書きかけ\n")

    def test_the_main_clone_whose_draft_touches_the_landed_file_is_left_and_the_desk_is_told(self):
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "a.txt"), "持ち主の書きかけ\n")   # 部署が足すのと同じファイル
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        w.work()
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 0, out)
        self.assertIn("手元の main: dirty", out)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", out)
        info = {"name": None, "desk": None}
        again = landing._tell_desk(w.source, info, "main", w.origin("main"), "dirty", gitx)
        self.assertIn("同じ形は前に窓口へ知らせたので、知らせ直さない", again)   # 進められない間、--land のたびに窓口を起動しない
        self.assertEqual(pathlib.Path(w.source, "a.txt").read_text(encoding="utf-8"), "持ち主の書きかけ\n")   # 書きかけは触らない
        inbox = os.path.join(w.source, ".git", "company", "inbox", "log.jsonl")
        self.assertIn("進められなかった", pathlib.Path(inbox).read_text(encoding="utf-8"))

    def test_the_desk_is_told_when_git_fails_to_follow(self):
        # 代表の clone をそろえる git が誤りを返しても、黙らずに窓口に知らせる（今までは「そろえられなかった」を出すだけだった）
        w = World(self.tmp, CI_FILES)
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        w.work()
        ports = Ports(w)
        ports.git = StuckLocalMain()   # 本物の git のうち、代表の clone のメインブランチを進める所だけが誤りを返す
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("手元の main: そろえられなかった: 進められない", out)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", out)

    def test_land_follows_the_pushed_commit_even_when_fetch_fails_after_the_push(self):
        # push の後の取り直しが一時に落ちても、push した commit は手元に在るので、窓口を起動せずに代表の clone を進める
        # 偽物の git に「origin のメインブランチへ push した後の取り直し（fetch）は落ちる」を持たせる（取り直しを呼ぶ回数に頼らない）
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        real_push, real_fetch, pushed = w.g.push, w.g.fetch, []

        def push(cwd, sha, ref, force=False):
            real_push(cwd, sha, ref, force=force)
            if ref == "main":
                pushed.append(sha)

        def fetch(cwd, branch):
            if pushed:
                raise gitx.GitError("ネットワークが無い")
            return real_fetch(cwd, branch)
        w.g.push, w.g.fetch = push, fetch
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)   # push は通った
        self.assertTrue(pushed)
        self.assertIn("ネットワークが無い", out)   # 取り直せなかった訳を添える
        self.assertIn("手元の main: updated", out)
        self.assertEqual(w.g.local["main"], head)

    def test_catch_up_brings_the_main_clone_up_to_a_push_that_skipped_land(self):
        # 部署が --land を通さずに手で push した形（push が手元の origin/main も書き換える）。--deliver の後のそろえ（タスク番号 d3f166）
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "diary.md"), "書きかけ\n")
        head = w.work()
        git("-C", w.dept, "push", "-q", "origin", "HEAD:refs/heads/main")
        out = landing.catch_up(w.source, {"name": None, "desk": None}, "main", gitx)
        self.assertEqual(out, [f"代表の clone の main をメインブランチ {head[:7]} へ進めた"])
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), head)
        self.assertEqual(pathlib.Path(w.source, "diary.md").read_text(encoding="utf-8"), "書きかけ\n")
        self.assertEqual(landing.catch_up(w.source, {"name": None, "desk": None}, "main", gitx), [])   # そろっていれば何も出さない

    def test_catch_up_tells_the_desk_when_the_main_clone_cannot_follow(self):
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "a.txt"), "持ち主の書きかけ\n")   # 部署が足すのと同じファイル
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        before = git("-C", w.source, "rev-parse", "main")
        w.work()
        git("-C", w.dept, "push", "-q", "origin", "HEAD:refs/heads/main")
        (line,) = landing.catch_up(w.source, {"name": None, "desk": None}, "main", gitx)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", line)
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), before)
        self.assertEqual(pathlib.Path(w.source, "a.txt").read_text(encoding="utf-8"), "持ち主の書きかけ\n")

    def test_catch_up_without_the_network_follows_the_local_origin_ref(self):
        # 取り直せなくても、部署の push が書き換えた手元の origin/main まではそろえる
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "main")
        with mock.patch.object(land, "refresh", side_effect=gitx.GitError("ネットワークが無い")):
            out = landing.catch_up(w.source, {"name": None, "desk": None}, "main", w.g)
        self.assertIn("ネットワークが無い", out[0])
        self.assertEqual(out[1], f"代表の clone の main をメインブランチ {head[:7]} へ進めた")

    def test_red_hands_the_failure_to_the_department(self):
        w = FakeWorld(self.tmp, CI_FILES)
        before = w.origin("main")
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), before)
        self.assertEqual(self.told[0][0], "a")
        self.assertIn("AssertionError: 版が据え置き", self.told[0][1])
        self.assertNotIn("\n", self.told[0][1])

    def test_a_notice_that_cannot_be_put_prints_the_request_for_the_caller(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        self.tell_code = 1
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertIn("部署 a に知らせを置けなかった（置けない）", out)
        self.assertIn("次の文を部署に渡す", out)
        self.assertEqual(ports.term.prompts, [])   # 窓には打たない

    def test_the_department_itself_reads_the_request_without_a_notice(self):
        # --land を打ったのが部署の会話そのもの（属性 company.session と同じ会話）なら、知らせを置かず文を出すだけ
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        ports.env = {landing.chat.SESSION_ENV: "s1"}
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual((self.told, ports.term.prompts), ([], []))
        self.assertIn("この部署の会話が直す: ゲート", out)

    def test_the_request_goes_as_a_notice_not_typed_into_the_pane(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(ports.term.prompts, [])
        self.assertIn("部署 a に知らせを置いた（窓には打たない）", out)

    def test_already_landed_goes_straight_to_tidy(self):
        w = FakeWorld(self.tmp, CI_FILES)
        seen = []
        code, out = self.land(w, FakePorts(w), rows=lambda *a: seen.append(1) or [])
        self.assertEqual(code, 0, out)
        self.assertIn("もうメインブランチ", out)
        self.assertEqual(seen, [1])

    def test_dirty_department_stops(self):
        # 書きかけを git が見分けるかは GitBoundary（境目の試験）が確かめる
        w = FakeWorld(self.tmp, CI_FILES)
        w.g.dirty.add(w.dept)
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 1)
        self.assertIn("未コミット", out)


class GitBoundary(LandCase):
    """偽物の git（fakegit.FakeGit）が前提にする、本物の git の振る舞い（gitx の口の返し）。偽物の振る舞いを変えたら、ここも合わせる。"""

    def test_forked_paths_lists_only_what_the_branch_changed_since_it_forked(self):
        w = World(self.tmp)
        w.work("a.txt")
        w.move_main()   # 分かれた後（b.txt）にメインブランチが変えたファイルは数えない
        subprocess.run(["git", "-C", w.source, "fetch", "-q", "origin"], check=True)
        self.assertEqual(gitx.forked_paths(w.source, "origin/main", "feat/a"), ["a.txt"])

    def test_a_file_not_added_makes_the_place_unclean(self):
        w = World(self.tmp)
        self.assertTrue(gitx.is_clean(w.dept))
        write(os.path.join(w.dept, "x.txt"), "x")
        self.assertFalse(gitx.is_clean(w.dept))

    def test_a_conflicting_rebase_stops_midway_and_abort_restores_the_branch(self):
        w = World(self.tmp)
        head = w.work(rel="b.txt", text="部署の b\n")
        w.move_main()
        gitx.fetch(w.dept, "main")
        self.assertEqual(gitx.rebase(w.dept, "refs/remotes/origin/main"), (False, ["b.txt"]))
        self.assertTrue(gitx.rebasing(w.dept))
        gitx.rebase_abort(w.dept)
        self.assertFalse(gitx.rebasing(w.dept))
        self.assertEqual(gitx.rev(w.dept, "HEAD"), head)
        self.assertEqual(git("-C", w.dept, "status", "--porcelain"), "")

    def test_push_lease_drop_and_advance(self):
        w = World(self.tmp)
        base = w.origin("main")
        head = w.work()
        gitx.push(w.dept, head, "release/a")
        self.assertEqual(gitx.rev(w.source, "refs/remotes/origin/release/a"), head, "push が手元の origin/<ブランチ> を書き換えない")
        with self.assertRaises(gitx.GitError):
            gitx.push(w.dept, base, "release/a")   # 戻す push は fast-forward でないので断る
        gitx.push(w.dept, base, "release/a", force=True)
        with self.assertRaises(gitx.GitError):
            gitx.push_rebased(w.dept, "release/a", head, head)   # origin は base なので、head を前提にした上書きは断る
        self.assertEqual(gitx.drop_remote(w.dept, "release/a"), "deleted")
        self.assertEqual(gitx.drop_remote(w.dept, "release/a"), "absent")
        self.assertEqual(gitx.advance_branch(w.source, "nope", head), "absent")
        self.assertEqual(gitx.advance_branch(w.source, "main", base), "current")
        self.assertEqual(gitx.advance_branch(w.source, "main", head), "updated")
        self.assertEqual(gitx.rev(w.source, "refs/heads/main"), head)
        self.assertEqual(gitx.advance_branch(w.source, "main", base), "local_only")


class Tidy(LandCase):
    def test_landed_department_is_kept_when_rows_say_so(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        row = {"path": w.dept, "branch": "feat/a", "removable": False, "reason": "persistent"}
        code, out = self.land(w, FakePorts(w), rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        self.assertIn("always の部署は畳まない", out)

    def test_resident_department_gets_no_mark(self):
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        row = {"path": w.dept, "branch": "feat/a", "name": "a", "removable": False, "reason": "persistent", "session": None,
               "pr_head": head}
        code, out = self.land(w, FakePorts(w), rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        attrs = w.g.worktree_attrs(w.dept)
        self.assertNotIn("landed", attrs)
        self.assertNotIn("次の --land", out)
        # always の部署は作業場を残す。入れたブランチと commit を書き、部署が次のブランチに移った後の --land か --clean --apply が消す
        self.assertEqual(json.loads(attrs["landed-branches"]), {"feat/a": head})
        self.assertIn("入れたブランチは、部署が次のブランチに移った後", out)

    def test_resident_department_that_committed_while_the_gate_ran_does_not_mark_its_branch_landed(self):
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        row = {"path": w.dept, "branch": "feat/a", "name": "a", "removable": False, "reason": "persistent", "session": None,
               "pr_head": head}

        def rows(*a):
            w.work("c.txt", "c\n")   # ゲートを待つ間に部署が足した commit（入れた物に含まれない）
            return [row]
        code, out = self.land(w, FakePorts(w), rows=rows)
        self.assertEqual(code, 0, out)
        self.assertNotIn("landed-branches", w.g.worktree_attrs(w.dept), "書くと、入っていない commit ごとブランチが消える")
        self.assertIn("入れた後の commit が在る", out)

    def test_landed_department_is_retired_with_the_clean_parts(self):
        w = World(self.tmp, CI_FILES)
        head = w.work()
        ports = Ports(w)
        removed = []

        def remove_worktree(source, path, label):
            removed.append(path)
            git("-C", source, "worktree", "remove", path)
        ports.term.remove_worktree = remove_worktree
        row = {"path": w.dept, "branch": "feat/a", "removable": True, "reason": None, "session": None, "pr_head": head}
        code, out = self.land(w, ports, rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        self.assertIn("部署を片付けた", out)
        self.assertEqual(removed, [w.dept])
        self.assertEqual(git("-C", w.source, "branch", "--list", "feat/a"), "")


class Leftover(LandCase):
    """入れたが会話がまだ動いていて残した部署は、入れた印を書いて残し、次の --land（ほかの部署）が片付ける。"""

    def setUp(self):
        super().setUp()
        self.w = World(self.tmp, CI_FILES)
        self.b = os.path.join(self.tmp, "wt", "b")
        self.ports = Ports(self.w)
        removed = self.removed = []

        def remove_worktree(source, path, label):
            removed.append(path)
            git("-C", source, "worktree", "remove", path)
        self.ports.term.remove_worktree = remove_worktree
        # 部署 a の属性は試験の表に、入れた印だけ本物の git から足す。部署 b は名前と会話だけ
        self.ports.attrs = lambda path: (
            {**self.ports._attrs, **{k: v for k, v in gitx.worktree_attrs(path).items() if k == "landed"}}
            if os.path.realpath(path) == os.path.realpath(self.w.dept) else
            {"name": "b", "session": "s2", "role": "worker"} if os.path.realpath(path) == os.path.realpath(self.b) else {})

    def row(self, path, branch, removable, reason=None):
        return {"path": path, "branch": branch, "name": os.path.basename(path), "removable": removable, "reason": reason,
                "session": None, "pr_head": git("-C", path, "rev-parse", "HEAD")}

    def test_left_department_is_marked_and_the_next_land_retires_it(self):
        head = self.w.work()
        code, out = self.land(self.w, self.ports, rows=lambda *a: [self.row(self.w.dept, "feat/a", False, "running")])
        self.assertEqual(code, 0, out)
        self.assertIn("部署は残した（会話がまだ動いている）。片付けられる形になれば（会話が止まった後など）、次の --land", out)
        self.assertEqual(gitx.worktree_attrs(self.w.dept).get("landed"), head)
        self.assertEqual(self.removed, [])
        # 会話が止まった後に、ほかの部署 b を入れる
        git("-C", self.w.source, "fetch", "-q", "origin")
        git("-C", self.w.source, "worktree", "add", "-q", "-b", "feat/b", self.b, "origin/main")
        write(os.path.join(self.b, "b.txt"), "b\n")
        commit(self.b, "部署 b の作業")
        code, out = self.land(self.w, self.ports, name="b", rows=lambda *a: [self.row(self.w.dept, "feat/a", True),
                                                                             self.row(self.b, "feat/b", True)])
        self.assertEqual(code, 0, out)
        self.assertIn("部署を片付けた", out)
        self.assertIn("前の --land で残した部署 a を片付けた", out)
        self.assertEqual(sorted(self.removed), sorted([self.b, self.w.dept]))

    def test_other_departments_without_the_mark_are_not_touched(self):
        self.w.work()
        git("-C", self.w.source, "worktree", "add", "-q", "-b", "feat/b", self.b, "origin/main")
        code, out = self.land(self.w, self.ports, rows=lambda *a: [self.row(self.w.dept, "feat/a", True),
                                                                   self.row(self.b, "feat/b", True)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.removed, [self.w.dept])
        self.assertNotIn("前の --land", out)


class OverwriteGate(LandCase):
    """書き換えの取り合いのゲート: 部署がメインブランチを知った後にほかの部署がメインブランチへ入れた行を、部署のブランチが消していれば止める。"""

    RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\n'

    def world(self):
        w = World(self.tmp, {".claude/company.toml": self.RULES, "calc.py": "def add():\n    pass\n"})
        self.base = w.origin("main")   # この部署がメインブランチを知った位置
        other = os.path.join(self.tmp, "other")   # 作業の部署が div をメインブランチに入れる
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "calc.py"), "def add():\n    pass\ndef div():\n    pass\n")
        self.div = commit(other, "div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")   # 担当がメインブランチの先頭からブランチを切った
        return w

    def ports(self, w, base=True):
        attrs = {"name": "a", "session": "s1", "role": "worker", **({"base": self.base} if base else {})}
        return Ports(w, attrs=attrs)

    def test_removing_lines_another_department_added_stops_and_says_which(self):
        w = self.world()
        before = w.origin("main")
        w.work("calc.py", "def add():\n    pass\ndef sub():\n    pass\n")   # 前に読んだ中身で書き直し、div を消した
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("calc.py:3「def div():」", text)
        self.assertIn(self.div[:7], text)
        self.assertIn("div を足す", text)
        self.assertIn("--keep-removal", text)

    def test_keep_removal_lands_on_purpose(self):
        w = self.world()
        head = w.work("calc.py", "def add():\n    pass\n")
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""), keep_removal=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("--keep-removal で通す", out)

    def test_keeping_the_lines_passes_and_moves_the_known_position(self):
        w = self.world()
        head = w.work("calc.py", "def add():\n    pass\ndef div():\n    pass\ndef sub():\n    pass\n")
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertIn("書き換えの取り合いのゲート: 通った", out)
        self.assertEqual(gitx.worktree_attrs(w.dept).get("base"), head, "入れた後のメインブランチを、次のゲートの位置にする")

    def test_department_without_the_known_position_is_noted_and_not_checked(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": self.RULES, "calc.py": "def add():\n    pass\n"})
        w.move_main("calc.py", "def add():\n    pass\ndef div():\n    pass\n")
        w.g.fetch(w.dept, "main")
        w.g.local["feat/a"] = w.g.rev(w.dept, "origin/main")   # 担当がメインブランチの先頭からブランチを切った
        head = w.work("calc.py", "def add():\n    pass\n")
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("メインブランチを知った位置（company.base）の記録が無い", out)

    def test_dry_run_reports_the_stop_without_typing(self):
        w = self.world()
        w.work("calc.py", "def add():\n    pass\n")
        ports = self.ports(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 1, out)
        self.assertIn("止まる見立て", out)
        self.assertEqual(self.told, [])


class OverwriteGateRenames(LandCase):
    """書き換えの取り合いのゲートと、ファイルの名前の付け替え: 名前を替えて新しい名前へ運んだ行は消したと数えず、本当に消した行では止める。"""

    RULES = OverwriteGate.RULES
    BODY = "".join(f"def f{i}():\n    return {i}\n" for i in range(10))   # 名前の付け替えと見なされるだけの、変えない行

    def world(self):
        w = World(self.tmp, {".claude/company.toml": self.RULES, "calc.py": self.BODY})
        self.base = w.origin("main")   # この部署がメインブランチを知った位置
        return w

    def add_div_on_main(self, w):
        """作業の部署が、古い名前の calc.py へ div をメインブランチに入れる。"""
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "calc.py"), self.BODY + "def div():\n    pass\n")
        self.div = commit(other, "div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")

    def ports(self, w):
        return Ports(w, attrs={"name": "a", "session": "s1", "role": "worker", "base": self.base})

    def test_renamed_branch_carries_lines_main_added_to_the_old_name(self):
        w = self.world()
        git("-C", w.dept, "mv", "calc.py", "math.py")   # 部署がブランチで名前を替えた
        commit(w.dept, "calc.py を math.py にする")
        self.add_div_on_main(w)   # その間に、ほかの部署が古い名前へ行を入れた
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertIn("書き換えの取り合いのゲート: 通った", out)
        landed = git("--git-dir", w.remote, "show", "refs/heads/main:math.py")
        self.assertIn("def div():", landed, "リベースで新しい名前へ運んだ行を残して入れる")

    def test_renaming_and_really_removing_the_lines_stops(self):
        w = self.world()
        self.add_div_on_main(w)
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")   # 担当がメインブランチの先頭からブランチを切った
        git("-C", w.dept, "mv", "calc.py", "math.py")
        before = w.origin("main")
        w.work("math.py", self.BODY)   # 名前を替え、前に読んだ中身で書き直して div を消した
        self.assertIn("rename from calc.py", gitx.diff_zero(w.dept, before, "HEAD"), "名前の付け替えとして読む形で試す")
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("calc.py:21「def div():」", text)   # main での古い名前と行番号で示す
        self.assertIn(self.div[:7], text)
        self.assertIn("div を足す", text)

    def test_removing_lines_main_added_while_renaming_stops(self):
        w = self.world()
        other = os.path.join(self.tmp, "other")   # 作業の部署が、名前を math.py に替えて div を足し、メインブランチに入れた
        git("clone", "-q", w.remote, other)
        git("-C", other, "mv", "calc.py", "math.py")
        write(os.path.join(other, "math.py"), self.BODY + "def div():\n    pass\n")
        self.div = commit(other, "math.py にして div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")
        before = w.origin("main")
        w.work("math.py", self.BODY.replace("def f0():", "def g0():"))   # f0 を書き換え、前に読んだ中身で div を消した
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("math.py:21「def div():」", text)
        self.assertNotIn("math.py:1「", text, "名前の付け替えで運んだだけの行は、ほかの部署が入れた行と数えない")

    def test_lines_that_look_like_headers_inside_a_hunk_are_contents(self):
        text = ("diff --git a/q.sql b/q.sql\nindex 1..2 100644\n--- a/q.sql\n+++ b/q.sql\n"
                "@@ -2,1 +1,0 @@\n--- a/x\n@@ -5,0 +5,1 @@\n+++ b/y\n")
        self.assertEqual(land._hunks(text, side="old"), {"q.sql": [(2, 1, 1, 0, ["--- a/x"]), (5, 0, 5, 1, ["+++ b/y"])]})
        self.assertEqual(list(land._hunks(text)), ["q.sql"])


class OtherModes(LandCase):
    def test_no_rules_does_nothing(self):
        w = FakeWorld(self.tmp)
        before = w.origin("main")
        w.work()
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0)
        self.assertIn("何もしない", out)
        self.assertEqual(w.origin("main"), before)

    def test_pr_mode_pushes_the_branch_and_opens_a_pr(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertEqual(ports.gh.prs, [("feat/a", "main")])
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("https://pr/1", out)

    def test_pr_mode_second_land_pushes_and_reuses_the_open_pr(self):
        # 2 回目の --land: 開いた PR が在れば gh pr create を呼ばず（already exists で断られる）、push だけして成功で返す
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        gh = FakeGh(open_pr={"number": 5, "state": "OPEN", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"})
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [])
        self.assertEqual(gh.asked_bases, ["main"])   # ほかのマージ先の開いた PR を拾わないよう、マージ先で絞って問う
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("push しただけ: https://pr/5", out)

    def test_pr_mode_opens_a_new_pr_when_the_old_ones_are_closed(self):
        for old in ({"number": 5, "state": "MERGED", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"},
                    {"number": 6, "state": "CLOSED", "head_sha": "0" * 40, "base": "release/1", "url": "https://pr/6"}):
            with self.subTest(old=old["number"]):
                w = FakeWorld(scratch(dir=self.tmp), {".claude/company.toml": '[land]\nmode = "pr"\n'})
                w.work()
                gh = FakeGh(open_pr=old)
                code, out = self.land(w, FakePorts(w, gh=gh))
                self.assertEqual(code, 0, out)
                self.assertEqual(gh.prs, [("feat/a", "main")])
                self.assertIn("PR を出した: https://pr/1", out)

    def test_pr_mode_stops_without_a_new_pr_when_the_open_pr_is_stacked_on_another_branch(self):
        # 2026-11-28、guided-resolver: ブランチの開いた PR #3098 のマージ先が #3096 のブランチだったのに、--land が main への #3112 を
        # 新しく立てた（タスク a82db6）。push だけして PR は出さず、止めて、待つかマージ先を替えるかを示す
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        gh = FakeGh(pulls=[{"number": 3112, "state": "CLOSED", "head_sha": "0" * 40, "base": "main", "url": "https://pr/3112"},
                           {"number": 3098, "state": "OPEN", "head_sha": "0" * 40, "base": "fix/parent", "url": "https://pr/3098"}])
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 1, out)
        self.assertEqual(gh.prs, [])
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("止めた", out)
        self.assertIn("https://pr/3098", out)
        self.assertIn("fix/parent", out)
        self.assertIn("gh pr edit https://pr/3098 --base main", out)

    def test_pr_mode_reuses_the_open_pr_to_main_even_beside_a_stacked_one(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        w.work()
        gh = FakeGh(pulls=[{"number": 6, "state": "OPEN", "head_sha": "0" * 40, "base": "release/1", "url": "https://pr/6"},
                           {"number": 5, "state": "OPEN", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"}])
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [])
        self.assertIn("push しただけ: https://pr/5", out)

    def test_role_override(self):
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": CI_RULES + '[land.roles.research]\nmode = "none"\n'})
        w.work()
        code, out = self.land(w, FakePorts(w, attrs={"name": "a", "role": "research"}))
        self.assertEqual(code, 0)
        self.assertIn("何もしない", out)

    def test_local_check_gate(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        head = w.work()
        ran = []
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: ran.append((cmd, cwd, env)) or (0, "ok"))
        self.assertEqual(code, 0, out)
        self.assertEqual(ran, [("tools/check", w.dept, landing.land_env(head, "feat/a", "feat/a"))])
        self.assertEqual(w.origin("main"), head)

    def test_run_check_adds_the_given_variables_to_the_environment(self):
        command = f'"{sys.executable}" -c "import os; print(os.environ[\'WORKS_LAND_KEY\'], os.environ[\'PYTHONIOENCODING\'], end=\'\')"'
        self.assertEqual(landing.run_check(command, self.tmp, {"WORKS_LAND_KEY": "k"}), (0, "k utf-8"))

    def test_local_check_red(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        before = w.origin("main")
        w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (1, "line1\n壊れた\n"))
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), before)
        self.assertIn("壊れた", self.told[0][1])

    def test_local_check_red_shows_the_error_before_a_pile_of_warnings(self):
        # 警告の行が上限の字数を超え、エラーの行が後ろ（終わりの行の外の前も）に在っても、要点にエラーの行が出る（タスク e7c495）
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        w.work()
        warns = [f"WARN  reference/{'x' * 120}-{i}.md: 古い" for i in range(40)]
        said = "\n".join(["ERROR 先の誤り", *warns, "ERROR 後ろの誤り", "check: all / 2 errors / 40 warnings"])
        self.assertGreater(len("".join(warns)), land.ASK_CHARS)
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (1, said))
        self.assertEqual(code, 1)
        told = self.told[0][1]
        self.assertIn("失敗の要点: ERROR 先の誤り / ERROR 後ろの誤り / check: all / 2 errors / 40 warnings / 警告の行 40 本は省いた", told)
        self.assertNotIn("WARN", told)

    def test_red_text_keeps_the_warnings_when_no_line_is_an_error(self):
        # 警告を誤りとして止めるゲートでは、警告の行が赤の訳なので残す
        self.assertIn("失敗の要点: WARN a / WARN b", land.red_text("b", "w", ["WARN a", "WARN b"]))

    def test_red_text_reads_a_warning_that_names_an_error_as_a_warning(self):
        text = land.red_text("b", "w", ["WARN link error in x", "壊れた", "FAILED test_a", "AssertionError: 版が据え置き"])
        self.assertIn("失敗の要点: FAILED test_a / AssertionError: 版が据え置き / 警告の行 1 本は省いた / 壊れた", text)

    def test_python_cache_the_department_made_does_not_stop_the_landing(self):
        # .gitignore の無いリポジトリで、部署が試しに import して作った __pycache__ は、手元だけの無視の決まりで数えない
        w = World(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\n'})
        head = w.work()
        cache = pathlib.Path(w.dept, "src", "__pycache__")
        cache.mkdir(parents=True)
        (cache / "calc.cpython-314.pyc").write_bytes(b"x")
        code, out = self.land(w, Ports(w), checker=lambda cmd, cwd, env=None: (0, "ok"))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)

    def test_bad_rules_stop(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\n'})
        w.work()
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 2)
        self.assertIn("land.gate", out)


def marketplace_files():
    return {".claude-plugin/marketplace.json": MARKET,
            "one/.claude-plugin/plugin.json": '{\n  "name": "one",\n  "version": "0.1.0"\n}\n',
            "one/CHANGELOG.md": CHANGELOG, "one/x.py": "1\n",
            "two/.claude-plugin/plugin.json": '{\n  "name": "two",\n  "version": "0.2.3"\n}\n',
            "two/CHANGELOG.md": CHANGELOG.replace("0.1.0", "0.2.3"), "two/y.py": "1\n"}


class BumpAtLand(LandCase):
    def test_bumps_on_a_scratch_place_and_lands_the_bump_commit(self):
        files = marketplace_files()
        files[".claude/company.toml"] = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\nbump = "marketplace"\n'
        w = World(self.tmp, files)
        write(os.path.join(w.dept, "one", "x.py"), "2\n")
        write(os.path.join(w.dept, "one", "CHANGELOG.md"), CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Added\n\n- 新しい口\n"))
        head = commit(w.dept, "one を直す")
        seen = []

        def checker(cmd, cwd, env=None):
            seen.append(json.loads(pathlib.Path(cwd, "one/.claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"])
            seen.append(env)
            return 0, ""
        code, out = self.land(w, Ports(w), checker=checker)
        self.assertEqual(code, 0, out)
        self.assertEqual(seen[0], "0.2.0", "ゲートが版を上げた後の木を見ていない")
        # 初見の読み手のゲートが文書を読むのは版上げの前の部署の先頭（束の設計 5.3）
        self.assertEqual(seen[1], {"WORKS_LAND_TIP": head, "WORKS_LAND_KEY": "feat/a", "WORKS_LAND_BRANCH": "feat/a"})
        landed = w.origin("main")
        self.assertEqual(git("--git-dir", w.remote, "rev-parse", f"{landed}^"), head)
        self.assertEqual(git("--git-dir", w.remote, "log", "-1", "--format=%s", landed),
                         "chore(one): 版を上げる（one 0.2.0 / marketplace 0.10.0）")
        self.assertEqual(git("-C", w.dept, "rev-parse", "HEAD"), head, "部署のブランチを動かした")
        self.assertEqual(git("-C", w.source, "worktree", "list", "--porcelain").count("worktree "), 2, "一時の場所が残った")

    def test_bump_plan_and_files(self):
        w = World(self.tmp, marketplace_files())
        src = w.source
        self.assertEqual(bump.plan(src, gitx), ([], None))
        write(os.path.join(src, "two", "y.py"), "2\n")
        write(os.path.join(src, "two", "CHANGELOG.md"),
              CHANGELOG.replace("0.1.0", "0.2.3").replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 直した\n"))
        commit(src, "two を直す")
        got = bump.make(src, "2026-10-16", gitx)
        self.assertEqual([(r["name"], r["new"]) for r in got["rows"]], [("two", "0.2.4")])
        self.assertEqual(got["marketplace"], "0.9.1")
        text = pathlib.Path(src, "two/CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [Unreleased]\n\n## [0.2.4] - 2026-10-16\n\n### Fixed\n\n- 直した\n\n## [0.2.3] - 2026-01-01", text)
        self.assertEqual(pathlib.Path(src, "one/.claude-plugin/plugin.json").read_text(encoding="utf-8"),
                         marketplace_files()["one/.claude-plugin/plugin.json"])
        mk = pathlib.Path(src, ".claude-plugin/marketplace.json").read_text(encoding="utf-8")
        self.assertEqual(mk, MARKET.replace('"version": "0.9.0"', '"version": "0.9.1"'))
        self.assertEqual(bump.plan(src, gitx), ([], None), "版を上げた後も据え置きと数える")


    def test_a_plugin_json_without_a_version_stops_with_a_reason(self):
        # 版の無い plugin.json は据え置きと数えられ、版を読むところで KeyError で落ち、--land が訳を出さずに死んでいた
        files = marketplace_files()
        files["one/.claude-plugin/plugin.json"] = '{\n  "name": "one"\n}\n'
        w = World(self.tmp, files)
        src = w.source
        write(os.path.join(src, "one", "x.py"), "2\n")
        write(os.path.join(src, "one", "CHANGELOG.md"), CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 直した\n"))
        commit(src, "one を直す")
        with self.assertRaises(bump.BumpError) as e:
            bump.plan(src, gitx)
        self.assertIn("one/.claude-plugin/plugin.json に version が無い", str(e.exception))

    def test_tests_and_docs_only_are_a_patch_even_under_changed(self):
        # 記録が Changed のセクションでも、版を最後に上げた後に変えたのが試験と文書だけなら patch。利用者が動かす物を変えたら minor
        w = World(self.tmp, marketplace_files())
        src = w.source
        changed = CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Changed\n\n- 同梱の試験を直した\n")
        write(os.path.join(src, "one", "tests", "test_x.py"), "assert True\n")
        write(os.path.join(src, "one", "docs", "a.md"), "直した\n")
        write(os.path.join(src, "one", "CHANGELOG.md"), changed)
        write(os.path.join(src, "two", "y.py"), "2\n")
        write(os.path.join(src, "two", "CHANGELOG.md"), changed.replace("0.1.0", "0.2.3"))
        commit(src, "one は試験と文書、two は中身")
        rows, market = bump.plan(src, gitx)
        self.assertEqual([(r["name"], r["new"], r["level"], bool(r["why"])) for r in rows],
                         [("one", "0.1.1", "patch", True), ("two", "0.3.0", "minor", False)])
        self.assertEqual(market, ("0.9.0", "0.10.0"))
        self.assertTrue(bump.quiet("one/README.md", "one"))
        self.assertFalse(bump.quiet("one/skills/x/SKILL.md", "one"), "SKILL.md は Claude Code が読んで動く物")

    def test_a_manifest_description_only_edit_is_a_patch_but_other_keys_are_not(self):
        # tiers 0.5.0: plugin.json の説明の言い回しだけを直して Changed に書き、minor に上がった。説明の字は文書と同じに数える
        w = World(self.tmp, marketplace_files())
        src = w.source
        changed = CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Changed\n\n- 説明を直した\n")
        pj = pathlib.Path(src, "one/.claude-plugin/plugin.json")
        manifest = json.loads(pj.read_text(encoding="utf-8"))
        pj.write_text(json.dumps({**manifest, "description": "言い回しを直した"}, ensure_ascii=False), encoding="utf-8")
        write(os.path.join(src, "one", "CHANGELOG.md"), changed)
        commit(src, "one の説明を直す")
        rows, _ = bump.plan(src, gitx)
        self.assertEqual([(r["name"], r["level"]) for r in rows], [("one", "patch")])
        pj.write_text(json.dumps({**manifest, "description": "言い回しを直した", "dependencies": ["two"]}, ensure_ascii=False),
                      encoding="utf-8")
        commit(src, "one に依存を足す")
        rows, _ = bump.plan(src, gitx)
        self.assertEqual([(r["name"], r["level"]) for r in rows], [("one", "minor")])

    def test_empty_unreleased_stops_without_a_version(self):
        """中身の無い版は作らない: 置き場を変えたのに `## [Unreleased]` が空なら、版を上げずに止め、メインブランチに入れない。"""
        files = marketplace_files()
        files[".claude/company.toml"] = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\nbump = "marketplace"\n'
        w = World(self.tmp, files)
        before = w.origin("main")
        write(os.path.join(w.dept, "one", "x.py"), "2\n")
        write(os.path.join(w.dept, "one", "CHANGELOG.md"), CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n"))
        commit(w.dept, "one を直す（記録は見出しだけ）")
        ran = []
        code, out = self.land(w, Ports(w), checker=lambda cmd, cwd, env=None: ran.append(cmd) or (0, ""))
        self.assertEqual(code, 1, out)
        self.assertIn("one（one/CHANGELOG.md）", out)
        self.assertEqual(ran, [], "版を上げられないのにゲートを回した")
        self.assertEqual(w.origin("main"), before)
        self.assertEqual(git("-C", w.source, "worktree", "list", "--porcelain").count("worktree "), 2, "一時の場所が残った")

    def test_has_entries(self):
        self.assertFalse(bump.has_entries(CHANGELOG))
        self.assertFalse(bump.has_entries(CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n")))
        self.assertTrue(bump.has_entries(CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 直した\n")))


class DryRun(LandCase):
    """--land --dry-run は決まりと見立てを出すだけで、origin・手元の ref・部署の窓・ゲートのどれにも書かない。"""

    def snapshot(self, w):
        return (git("--git-dir", w.remote, "for-each-ref"), git("-C", w.source, "for-each-ref"),
                git("-C", w.source, "worktree", "list", "--porcelain"))

    def test_ci_gate_with_bump_reports_the_plan_and_writes_nothing(self):
        files = {**marketplace_files(), **CI_FILES}
        files[".claude/company.toml"] = CI_RULES + 'bump = "marketplace"\n'
        w = World(self.tmp, files)
        write(os.path.join(w.dept, "one", "x.py"), "2\n")
        write(os.path.join(w.dept, "one", "CHANGELOG.md"), CHANGELOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 直した\n"))
        head = commit(w.dept, "one を直す")
        before = self.snapshot(w)
        ports = Ports(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("取り込み方 ff-after-ci、ゲート release/*、版上げ marketplace", out)
        self.assertIn(f"- {head[:7]} one を直す", out)
        self.assertIn("one 0.1.0 → 0.1.1（patch） / marketplace 0.9.0 → 0.9.1", out)
        self.assertIn("release/a", out)
        self.assertEqual(self.snapshot(w), before, "空打ちなのに ref か worktree を書いた")
        self.assertEqual(git("-C", w.dept, "status", "--porcelain"), "", "空打ちなのに部署の場所のファイルを書き換えた")
        self.assertEqual((ports.gh.asked, ports.gh.prs, self.told, ports.term.prompts), (0, [], [], []))

    def test_main_moved_reports_the_rebase_without_fetching_or_asking(self):
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        w.move_main()
        before = w.g.snapshot()
        ports = FakePorts(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 1, out)
        self.assertIn("リベースし", out)
        self.assertEqual(w.g.snapshot(), before, "空打ちなのにメインブランチを取り直した")
        self.assertEqual(self.told, [])

    def test_empty_unreleased_is_reported(self):
        files = marketplace_files()
        files[".claude/company.toml"] = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\nbump = "marketplace"\n'
        w = World(self.tmp, files)
        write(os.path.join(w.dept, "two", "y.py"), "2\n")
        commit(w.dept, "two を直す")
        code, out = self.land(w, Ports(w), dry_run=True)
        self.assertEqual(code, 1, out)
        self.assertIn("two（two/CHANGELOG.md）", out)

    def test_local_check_is_not_run(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        w.work()
        before = w.g.snapshot()
        ran = []
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: ran.append(cmd) or (0, ""), dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(ran, [])
        self.assertIn("手元の検証 tools/check", out)
        self.assertEqual(w.g.snapshot(), before)

    def test_pr_mode_neither_pushes_nor_opens_a_pr(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(ports.gh.prs, [])
        self.assertFalse(w.has("feat/a"))

    def test_already_landed_reports_the_tidy_without_retiring(self):
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "main")
        retired = []
        rows = lambda cfg, repo, ports, found, notes: [{"path": w.dept, "removable": True, "branch": "feat/a"}]  # noqa: E731
        with mock.patch.object(landing.clean, "retire", lambda *a, **k: retired.append(a)):
            code, out = self.land(w, FakePorts(w), rows=rows, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("もうメインブランチ main に入っている", out)
        self.assertIn("部署を片付ける", out)
        self.assertEqual(retired, [])

    def test_the_entry_passes_dry_run_to_land(self):
        got = {}
        with mock.patch.object(dispatch.config, "load", lambda *a, **k: None), \
                mock.patch.object(shapes, "_department_repo", lambda cfg, r, ports, cwd: "repo"), \
                mock.patch.object(dispatch.landing, "main", lambda *a, **k: got.update(k) or 0):
            self.assertEqual(dispatch.main(["--land", "a", "--dry-run"], ports=type("P", (), {"cwd": lambda self: "/"})()), 0)
        self.assertTrue(got.get("dry_run"))


class Tell(unittest.TestCase):
    """landing.tell は --say と同じ口（says.say）に、部署の名前と文を渡し、出した行を返す。"""

    def test_tell_hands_the_text_to_say(self):
        import says
        seen = []

        def say(a, ports, cwd):
            seen.append((a.say, a.text, a.from_name, a.config, cwd))
            print("ログに置いた")
            return 0
        with mock.patch.object(says, "say", say):
            self.assertEqual(landing.tell("a", "直して", "/c.toml", object(), "/w"), (0, "ログに置いた"))
        self.assertEqual(seen, [("a", "直して", "--land", "/c.toml", "/w")])


class Unstage(unittest.TestCase):
    """--land の一時の場所（OS の一時の置き場の下の dispatch-land-*）は、消せれば黙って消し、消えずに残れば注記を出す。"""

    def run_unstage(self, rmtree=None):
        stage = scratch(prefix="dispatch-land-")
        run = mock.Mock(source="/src")
        out = io.StringIO()
        with mock.patch.object(land, "unstage"), contextlib.redirect_stdout(out), \
                mock.patch.object(landing.shutil, "rmtree", rmtree or landing.shutil.rmtree):
            landing._unstage(run, stage)
        return stage, out.getvalue()

    def test_removes_the_stage(self):
        stage, out = self.run_unstage()
        self.assertFalse(os.path.exists(stage))
        self.assertEqual(out, "")

    def test_says_when_the_stage_stays(self):
        stage, out = self.run_unstage(rmtree=lambda *a, **kw: None)
        self.assertTrue(os.path.exists(stage))
        self.assertIn(f"一時のフォルダ {stage} が消えずに残った", out)


class ScratchRemoval(unittest.TestCase):
    """試験の一時のフォルダを消す tests.rmtree は、読み取り専用のファイル（Windows の git の objects。ignore_errors では消えずに残った）も消し、無い物では止まらない。"""

    def test_removes_read_only_files_and_skips_missing(self):
        d = scratch(prefix="dispatch-ro-")
        obj = pathlib.Path(d, "objects", "08", "41c2")
        obj.parent.mkdir(parents=True)
        obj.write_text("x", encoding="utf-8")
        obj.chmod(0o444)
        unlink = os.unlink

        def like_windows(path, *a, dir_fd=None, **kw):   # Windows と同じく、読み取り専用のファイルは消せない（POSIX の OS でも Windows の道を通す）
            if not os.stat(path, dir_fd=dir_fd).st_mode & stat.S_IWRITE:
                raise PermissionError(13, "Access is denied", path)
            return unlink(path, *a, **({"dir_fd": dir_fd} if dir_fd is not None else {}), **kw)
        with mock.patch.object(os, "unlink", like_windows), mock.patch.object(os, "name", "nt"):
            rmtree(d)
        self.assertFalse(os.path.exists(d))
        rmtree(d)   # もう無い


class Rules(unittest.TestCase):
    def setUp(self):
        self.dir = scratch(prefix="dispatch-rules-")

    def read(self, text, role=None):
        path = os.path.join(self.dir, "company.toml")
        write(path, text)
        return land.read_rules(path, role)

    def test_missing_file_or_table_is_none(self):
        self.assertEqual(land.read_rules(os.path.join(self.dir, "nope.toml"))["mode"], "none")
        self.assertEqual(self.read('name = "x"\n')["mode"], "none")

    def test_doc_examples_read_clean(self):
        doc = (pathlib.Path(DISPATCH).parent / "docs" / "land.md").read_text(encoding="utf-8")
        blocks = [b.split("```", 1)[0] for b in doc.split("```toml\n")[1:]]
        lands = [b for b in blocks if "[land]" in b]
        self.assertGreaterEqual(len(lands), 2, "docs/land.md に [land] の例が 2 つ無い")
        for b in lands:
            got = self.read(b)
            self.assertEqual(got["problems"], [], b)
            self.assertEqual(got["mode"], "ff-after-ci")

    def test_problems(self):
        # 悪い設定と、問題の文が名指すべき鍵の表。どれも問題は 1 件だけで、狙いの鍵で止まる（別の理由で止まって緑にならない）。
        # 境目の良い形（release/* と、check に手元の検証のコマンドを添えた形）は問題を出さない
        cases = (
            ('[land]\nmode = "merge"\n', "land.mode"),
            ('[land]\nmode = "ff-after-ci"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "check"\n', "land.check"),
            ('[land]\nmode = "ff-after-ci"\ngate = "release"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "*"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "release-*"\n', "land.gate"),
            ('[land]\nmode = "pr"\nbump = "npm"\n', "land.bump"),
            ('[land]\nmode = 3\n', "land の mode"),
            ('[land\n', "TOML"),
        )
        for text, key in cases:
            with self.subTest(text=text):
                problems = self.read(text)["problems"]
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(key, problems[0])
        for text in ('[land]\nmode = "ff-after-ci"\ngate = "release/*"\n', '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n',
                     '[land]\nmode = "pr"\nbump = "marketplace"\n'):
            with self.subTest(text=text):
                self.assertEqual(self.read(text)["problems"], [])

    def test_gate_branch(self):
        self.assertEqual(land.gate_branch("release/*", "land", "feat/company-land"), "release/land")
        self.assertEqual(land.gate_branch("release/*", "取り込み", "feat/company-land"), "release/feat-company-land")


class WaitGate(unittest.TestCase):
    def test_a_red_run_of_another_workflow_on_the_same_push_is_red(self):
        # ゲートのブランチを書いたワークフローが 2 つ在ると、1 つの push で run も 2 つ起きる。前は一番新しい 1 つだけを見て、
        # もう 1 つが赤でも緑と見て入れていた
        class Gh:
            watched = []

            def runs_for(self, repo, branch, sha, env=None):
                return [{"id": 2, "status": "in_progress", "conclusion": None, "url": "u2"},
                        {"id": 1, "status": "in_progress", "conclusion": None, "url": "u1"}]

            def watch_run(self, repo, run_id, env=None):
                self.watched.append(run_id)
                return {"id": run_id, "status": "completed", "conclusion": "failure" if run_id == 1 else "success", "url": f"u{run_id}"}
        gh = Gh()
        got = land.wait_gate("o/r", "release/a", "abc", gh)
        self.assertEqual((got["result"], got["run"]["id"], gh.watched), ("red", 1, [2, 1]))

    def test_a_run_of_another_workflow_that_shows_up_later_is_waited_for(self):
        # 2 つ目のワークフローの run は、1 つ目より数秒遅れて並びに載ることがある。最初に見えた並びだけで決めると、遅れた赤を見ずに入れる
        class Gh:
            def __init__(self):
                self.lists = [[{"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}],
                              [{"id": 2, "status": "in_progress", "conclusion": None, "url": "u2"},
                               {"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}]]

            def runs_for(self, repo, branch, sha, env=None):
                return self.lists.pop(0) if len(self.lists) > 1 else self.lists[0]

            def watch_run(self, repo, run_id, env=None):
                return {"id": run_id, "status": "completed", "conclusion": "failure", "url": f"u{run_id}"}
        got = land.wait_gate("o/r", "release/a", "abc", Gh())
        self.assertEqual((got["result"], got["run"]["id"]), ("red", 2))

    def test_a_workflow_whose_jobs_all_skip_is_not_red(self):
        # ゲートのブランチでは job が全部飛ぶワークフローの run は skipped で終わる。GitHub は飛んだ job を成功と数える
        class Gh:
            def runs_for(self, repo, branch, sha, env=None):
                return [{"id": 2, "status": "completed", "conclusion": "skipped", "url": "u2"},
                        {"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}]
        got = land.wait_gate("o/r", "release/a", "abc", Gh())
        self.assertEqual((got["result"], got["run"]["id"]), ("green", 1))

    def test_only_skipped_runs_are_not_green(self):
        class Gh:
            def runs_for(self, repo, branch, sha, env=None):
                return [{"id": 1, "status": "completed", "conclusion": "skipped", "url": "u1"}]
        self.assertEqual(land.wait_gate("o/r", "release/a", "abc", Gh())["result"], "red")


class FailurePoints(unittest.TestCase):
    def test_run_failure_keeps_the_body_of_the_failed_log(self):
        def runner(argv, env=None):
            if "--log-failed" in argv:
                return subprocess.CompletedProcess(argv, 0, "test\trun\t2026-10-16T00:00:00Z AssertionError: x\n", "")
            jobs = {"jobs": [{"name": "test", "conclusion": "failure", "steps": [{"name": "run", "conclusion": "failure"}]},
                             {"name": "lint", "conclusion": "success", "steps": []}]}
            return subprocess.CompletedProcess(argv, 0, json.dumps(jobs), "")
        self.assertEqual(ghx.run_failure("o/r", 1, runner=runner),
                         ["落ちた job: test（step: run）", "2026-10-16T00:00:00Z AssertionError: x"])


class WatchRun(unittest.TestCase):
    def test_a_watch_that_returns_early_is_not_read_as_red(self):
        def runner(argv, env=None):
            body = {"databaseId": 1, "status": "in_progress", "conclusion": "", "url": "u"}
            return subprocess.CompletedProcess(argv, 0 if "view" in argv else 1, json.dumps(body), "")
        with self.assertRaises(ghx.GhError):
            ghx.watch_run("o/r", 1, runner=runner)


QUEUE_RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\nqueue = "land-queue"\n'


def recorder(events, lock):
    """起きた事を (スレッドの名前, 何) で events に足す関数を返す。"""
    def note(what):
        with lock:
            events.append((threading.current_thread().name, what))
    return note


def watch_git(g, note):
    """偽物の git g の上で、origin のメインブランチ（main）の取り直し（fetch）を "refresh"、push を "push"（push が通った後）と記録する。
    land の中の関数の名前に頼らず、git に届いた操作で順を見る。"""
    real_fetch, real_push = g.fetch, g.push

    def fetch(cwd, branch):
        if branch == "main":
            note("refresh")
        return real_fetch(cwd, branch)

    def push(cwd, sha, ref, force=False):
        real_push(cwd, sha, ref, force=force)
        if ref == "main":
            note("push")
    g.fetch, g.push = fetch, push


class StuckLocalMain:
    """本物の git（gitx）の口のうち、手元のブランチを進める advance_branch だけが誤りを返す。"""

    def __getattr__(self, name):
        return getattr(gitx, name)

    def advance_branch(self, *args, **kwargs):
        raise gitx.GitError("進められない")


class TwoPorts(FakePorts):
    """部署 a（feat/a）と部署 b（feat/b）の 2 つを持つ。"""

    def __init__(self, world, second):
        super().__init__(world)
        self.second = second

    def attrs(self, path):
        if os.path.realpath(path) == os.path.realpath(self.second):
            return {"name": "b", "session": "s2", "role": "worker"}
        return super().attrs(path)


class Queue(LandCase):
    """同じ clone で同時に打った 2 つの --land（会社の形の [land] の queue。nodes/landqueue.py）。"""

    def setUp(self):
        super().setUp()
        poll = mock.patch.object(landqueue, "POLL", 0.01)
        poll.start()
        self.addCleanup(poll.stop)

    def race(self, rules, until):
        """部署 a のゲートを止めている間に部署 b の --land を打ち、b に until（"wait": 列で待ち始めた・"refresh": メインブランチを取り直した）が
        起きてから a を放し、b がメインブランチを取り直したのが a の push の前か後かを返す。"""
        w = FakeWorld(self.tmp, {".claude/company.toml": rules})
        w.work()
        second = w.g.add_worktree(os.path.join(self.tmp, "wt", "b"), "feat/b", "origin/main")
        w.g.commit(second, {"c.txt": "c\n"}, "部署 b の作業")
        ports = TwoPorts(w, second)
        repo = Repo("o/r", "", w.source, (), None, None)
        events, lock = [], threading.Lock()
        gate_a = threading.Event()
        note = recorder(events, lock)
        watch_git(w.g, note)
        real_wait = landqueue._wait

        def wait(queue, name, gate, say, sleep):
            def nap(seconds):
                note("wait")   # 待つ行を出した後に眠る
                sleep(seconds)
            return real_wait(queue, name, gate, say, nap)

        def checker(command, cwd, env=None):
            if threading.current_thread().name == "a":
                note("gate")
                gate_a.wait()
            return 0, ""
        codes = {}

        def run(name):
            codes[name] = landing.main(None, repo, name, ports, no_rows, {"running": "-", "persistent": "-"}, self.config,
                                       pause=lambda: None, checker=checker)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(landqueue, "_wait", wait):
            a = threading.Thread(target=run, args=("a",), name="a")
            a.start()
            while ("a", "gate") not in events:   # a が列の先頭を持ってゲートに入るまで
                time.sleep(0.01)
            b = threading.Thread(target=run, args=("b",), name="b")
            b.start()
            # b に until が起きてから a を放す。時計（0.5 秒）で放すと、遅い runner では b がその間に取り直しにも列の待ちにも届かなかった。
            # 起きないまま b が終わるか期限が来たら放し、順の照合で赤にする（列が壊れて b が待たない・列が無いのに b が待つ）
            deadline = time.monotonic() + 30
            while ("b", until) not in events and b.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            gate_a.set()
            a.join()
            b.join()
        return codes, events, out.getvalue()

    def test_the_later_land_waits_in_the_queue_until_the_earlier_push(self):
        codes, events, out = self.race(QUEUE_RULES, "wait")
        self.assertEqual(codes, {"a": 0, "b": 0}, out)
        first_b = events.index(("b", "refresh"))
        self.assertLess(events.index(("a", "push")), first_b, f"b が a の push の前にメインブランチを取り直した: {events}")
        self.assertIn("メインブランチへ入れる列", out)
        self.assertNotIn("リベースしたブランチで、ゲートから回し直す", out)   # どちらも「先に進んだ」でやり直さない
        self.assertEqual(os.listdir(os.path.join(self.tmp, "src", ".git", "land-queue")), ["lock"])   # 札は残らない

    def test_without_the_queue_the_later_land_does_not_wait(self):
        codes, events, out = self.race(CI_RULES.replace('gate = "release/*"', 'gate = "check"\ncheck = "true"'), "refresh")
        self.assertLess(events.index(("b", "refresh")), events.index(("a", "push")), events)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "src", ".git", "land-queue")))

    def test_a_ticket_whose_holder_died_is_dropped_and_a_live_one_waits(self):
        queue = pathlib.Path(self.tmp, "q")
        queue.mkdir()
        dead = queue / f"{time.time_ns() - 60 * 10**9:020d}-1.ticket"
        dead.write_bytes(b"")
        self.assertEqual(landqueue.alive(queue), [])
        self.assertFalse(dead.exists())
        young = queue / f"{time.time_ns():020d}-2.ticket"   # 作ったばかりでロックの前かもしれない札は消さない
        young.write_bytes(b"")
        self.assertEqual(landqueue.alive(queue), [young.name])

    def test_own_ticket_is_locked_even_if_another_alive_holds_it_for_a_moment(self):
        """ほかの処理の alive() が札のロックを一瞬取っていても、掛け直して持つ（掛けずに進むと札を消されて割り込む）。"""
        real, calls = landqueue._try_lock, []

        def flaky(handle):
            calls.append(handle.name)
            return False if len(calls) == 1 else real(handle)
        queue = pathlib.Path(self.tmp, "q")
        with mock.patch.object(landqueue, "_try_lock", flaky):
            with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None):
                mine = calls[0]
        self.assertTrue(mine.endswith(".ticket"))
        self.assertEqual(calls[1], mine)   # 同じ札に掛け直した

    def test_a_queue_folder_that_cannot_be_made_stops_with_a_message(self):
        w = World(self.tmp, {".claude/company.toml": QUEUE_RULES})
        w.work()
        write(os.path.join(w.source, ".git", "land-queue"), "")   # 置き場の名前のファイルが在って、フォルダを作れない
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 1, out)
        self.assertIn("メインブランチへ入れる列", out)
        self.assertIn("に入れない", out)

    def ticket(self, queue, age_s, pid, who=None):
        name = f"{time.time_ns() - int(age_s * 10**9):020d}-{pid}.ticket"
        (queue / name).write_bytes(b"")
        if who:
            (queue / (name + landqueue.WHO)).write_text("\n".join(who) + "\n", encoding="utf-8")
        return name

    def test_the_judges_order_puts_named_tickets_first_and_the_rest_in_offer_order(self):
        queue = pathlib.Path(self.tmp, "q")
        queue.mkdir()
        a = self.ticket(queue, 3, 1, ("部署 a", "feat/a"))
        other = self.ticket(queue, 2, 2)   # 名乗らない札（my_notes の collect など）
        b = self.ticket(queue, 1, 3, ("部署 b", "feat/b"))
        self.assertEqual(landqueue.alive(queue), [a, other, b])   # order が無ければ申し出た順
        landorder.write(str(queue), ["feat/b", "居ない部署"])     # ブランチでも引ける。当たらない名前は飛ばす
        self.assertEqual(landqueue.alive(queue), [b, a, other])
        landorder.write(str(queue), [])
        self.assertEqual(landqueue.alive(queue), [a, other, b])

    def test_a_land_names_itself_beside_its_ticket_and_takes_the_name_away(self):
        queue = pathlib.Path(self.tmp, "q")
        with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None, name=("部署 a", "feat/a")):
            (mine,) = landqueue.alive(queue)
            self.assertEqual(landqueue.who(queue, mine), ("部署 a", "feat/a"))
        self.assertEqual(sorted(os.listdir(queue)), ["lock"])
        dead = self.ticket(queue, 60, 9, ("部署 z", "feat/z"))   # 落ちた処理の札は、名乗りも一緒に消す
        self.assertEqual(landqueue.alive(queue), [])
        self.assertFalse((queue / (dead + landqueue.WHO)).exists())

    def test_land_order_shows_the_queue_with_the_files_each_land_changes_and_writes_the_order(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": QUEUE_RULES})
        w.work("shared.txt")
        second = w.g.add_worktree(os.path.join(self.tmp, "wt", "b"), "feat/b", "origin/main")
        w.g.commit(second, {"shared.txt": "b\n", "c.txt": "c\n"}, "部署 b の作業")
        queue = pathlib.Path(w.g.common_dir(w.source), "land-queue")
        queue.mkdir()
        grace = mock.patch.object(landqueue, "GRACE", 10**6)   # 札のロックを持つ処理の代わり（古い札でも消さない）
        grace.start()
        self.addCleanup(grace.stop)
        self.ticket(queue, 120, 1, ("部署 a", "feat/a"))
        self.ticket(queue, 60, 2, ("部署 b", "feat/b"))
        repo = Repo("o/r", "", w.source, (), None, None)

        def run(names):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = landorder.main(repo, names, FakePorts(w), self.config)
            return code, out.getvalue()
        code, out = run([])
        self.assertEqual(code, 0, out)
        self.assertIn("1. 部署 部署 a（ブランチ feat/a）: 待って 2 分、変えたファイル 1 件、ほかの待ちと重なる 1 件（shared.txt）", out)
        self.assertIn("2. 部署 部署 b（ブランチ feat/b）: 待って 1 分、変えたファイル 2 件", out)
        code, out = run(["部署 b"])
        self.assertLess(out.index("部署 部署 b"), out.index("部署 部署 a"), out)
        self.assertIn("入れる順の指定: 部署 b", out)
        code, out = run(["-"])
        self.assertIn("申し出た順", out)
        self.assertFalse((queue / landqueue.ORDER).exists())

    def test_a_land_that_leaves_the_queue_takes_its_name_out_of_the_order(self):
        queue = pathlib.Path(self.tmp, "q")
        landorder.write(str(queue), ["部署 a", "部署 b"])
        with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None, name=("部署 a", "feat/a")):
            pass
        self.assertEqual(landqueue.order(queue), ["部署 b"])   # 同じ名前で後に申し出た --land を、前の指定で前に出さない

    def test_land_order_refuses_a_dash_mixed_with_names_and_other_entries(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(landorder.main(None, ["-", "部署 a"], None), 2)
        self.assertIn("- は指定を消すとき", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(dispatch.config, "load", lambda *a, **k: None), \
                mock.patch.object(shapes, "_department_repo", lambda cfg, r, ports, cwd: "repo"):
            self.assertEqual(dispatch.main(["--land-order", "--land", "a"], ports=type("P", (), {"cwd": lambda self: "/"})()), 2)
        self.assertIn("--land-order はほかの入口", out.getvalue())

    def test_land_order_without_a_queue_stops_with_a_message(self):
        w = FakeWorld(self.tmp, {".claude/company.toml": CI_RULES})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = landorder.main(Repo("o/r", "", w.source, (), None, None), [], FakePorts(w), self.config)
        self.assertEqual(code, 1)
        self.assertIn("queue が無い", out.getvalue())

    def test_queue_is_read_only_on_the_top_land_table(self):
        self.assertEqual(land.read_rules("c.toml", None, QUEUE_RULES)["queue"], "land-queue")
        for bad in ('"/tmp/q"', '"../q"', '""', "3"):
            self.assertTrue(land.read_rules("c.toml", None, QUEUE_RULES.replace('"land-queue"', bad))["problems"], bad)
        on_role = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n[land.roles.worker]\nqueue = "q"\n'
        self.assertTrue(land.read_rules("c.toml", "worker", on_role)["problems"])


class QueueRun(LandCase):
    """外のツールが --queue-run（queuerun.py）で --land と同じ列に並ぶ。"""

    def setUp(self):
        super().setUp()
        poll = mock.patch.object(landqueue, "POLL", 0.01)
        poll.start()
        self.addCleanup(poll.stop)
        self.w = FakeWorld(self.tmp, {".claude/company.toml": QUEUE_RULES})
        self.w.work()
        self.repo = Repo("o/r", "", self.w.source, (), None, None)
        self.queue = os.path.join(self.tmp, "src", ".git", "land-queue")

    def race(self, first):
        """first（"land" か "queue-run"）を先に申し出させて止めている間に、もう片方を申し出させ、起きた事の並びを返す。"""
        events, lock, hold = [], threading.Lock(), threading.Event()
        note = recorder(events, lock)
        watch_git(self.w.g, note)
        real_wait = landqueue._wait

        def checker(command, cwd, env=None):
            note("gate")
            if first == "land":
                hold.wait()
            return 0, ""

        def wait(queue, name, gate, say, sleep):
            def nap(seconds):
                note("wait")   # 待つ行を出した後に眠る
                sleep(seconds)
            return real_wait(queue, name, gate, say, nap)

        def command(argv):
            note("start")
            if first == "queue-run":
                hold.wait()
            note("end")
            return 0
        codes = {}

        def run_land():
            codes["land"] = landing.main(None, self.repo, "a", FakePorts(self.w), no_rows, {"running": "-", "persistent": "-"},
                                         self.config, pause=lambda: None, checker=checker)

        def run_queue():
            codes["queue-run"] = queuerun.main(self.repo, ["collect"], FakePorts(self.w), self.config, run=command)
        threads = {"land": threading.Thread(target=run_land, name="land"),
                   "queue-run": threading.Thread(target=run_queue, name="queue-run")}
        second = "queue-run" if first == "land" else "land"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(landqueue, "_wait", wait):
            threads[first].start()
            while (first, "gate" if first == "land" else "start") not in events:   # 先のほうが列の先頭を持つまで
                time.sleep(0.01)
            threads[second].start()
            # 後のほうが列で待ち始めてから先のほうを放す。時計で放すと、遅い runner では後のほうが待つ行を出す前に先のほうが
            # 終わった（2026-10-29 の main の CI の windows。タスク 89e17d）
            while (second, "wait") not in events:
                time.sleep(0.01)
            hold.set()
            for t in threads.values():
                t.join()
        self.assertEqual(codes, {"land": 0, "queue-run": 0}, out.getvalue() + err.getvalue())
        self.assertEqual(os.listdir(self.queue), ["lock"])   # 札は残らない
        return events, err.getvalue()

    def test_a_land_waits_until_the_command_run_through_the_queue_ends(self):
        events, err = self.race("queue-run")
        self.assertLess(events.index(("queue-run", "end")), events.index(("land", "refresh")), events)

    def test_a_command_run_through_the_queue_waits_until_the_earlier_land_pushes(self):
        events, err = self.race("land")
        self.assertLess(events.index(("land", "push")), events.index(("queue-run", "start")), events)
        self.assertIn("メインブランチへ入れる列", err)   # 待つ間の行は標準エラーに出す（標準出力はコマンドの物）

    @unittest.skipIf(os.name == "nt", "札のロックを子の処理から flock で確かめる")
    def test_dispatch_runs_the_command_holding_the_queue_and_returns_its_code(self):
        probe = ("import fcntl, sys\nf = open(sys.argv[1], 'a+b')\ntry:\n    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                 "except OSError:\n    sys.exit(3)\nsys.exit(10)\n")   # 列の lock が掛かっていれば 3、掛かっていなければ 10
        argv = ["--repo", self.w.source, "--queue-run", "--", sys.executable, "-c", probe, os.path.join(self.queue, "lock")]
        ports = FakePorts(self.w)
        ports.cwd = lambda: self.w.source
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(dispatch.config, "load", lambda *a, **k: None), \
                mock.patch.object(shapes, "_department_repo", lambda cfg, r, ports, cwd: self.repo):
            self.assertEqual(dispatch.main(argv, ports=ports), 3)
        self.assertEqual(os.listdir(self.queue), ["lock"])

    def test_codes_when_the_command_does_not_run_or_dies(self):
        def run(code=None, error=None):
            def fake(argv):
                if error:
                    raise error
                return code
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = queuerun.main(self.repo, ["tool"], FakePorts(self.w), self.config, run=fake)
            return got, err.getvalue()
        self.assertEqual(run(-9)[0], 137)                                         # シグナルで落ちたら 128 + 番号
        self.assertEqual(run(error=FileNotFoundError(2, "no such file"))[0], 127)  # 見つからない
        self.assertEqual(run(error=PermissionError(13, "denied"))[0], 126)         # 在るが起動できない
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(queuerun.main(self.repo, [], FakePorts(self.w), self.config), 2)
        self.assertIn("-- と走らせるコマンド", err.getvalue())

    def test_without_a_queue_the_command_does_not_run(self):
        w = FakeWorld(os.path.join(self.tmp, "other"), {".claude/company.toml": CI_RULES})
        ran, err = [], io.StringIO()
        with contextlib.redirect_stderr(err):
            code = queuerun.main(Repo("o/r", "", w.source, (), None, None), ["tool"], FakePorts(w), self.config, run=ran.append)
        self.assertEqual((code, ran), (queuerun.QUEUE_FAILED, []))
        self.assertIn("queue が無い", err.getvalue())

    def test_queue_run_takes_its_command_after_the_double_dash_and_refuses_other_entries(self):
        self.assertEqual(dispatch._split_queue_run(["--repo", "r", "--queue-run", "--", "git", "--version"]),
                         (["--repo", "r", "--queue-run"], ["git", "--version"]))
        self.assertEqual(dispatch._split_queue_run(["--queue-run", "git"]), (["--queue-run"], []))   # -- が無ければコマンド無し
        for mixed in (["--land", "a"], ["--call", "c/r", "t"], ["--deliver", "s.md"], ["--tree"]):   # 先に読む入口に黙って飲ませない
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(dispatch.main([*mixed, "--repo", "r", "--queue-run", "--", "true"], ports=object()), 2, mixed)
            self.assertIn(f"--queue-run と一緒に使えるのは --repo と --config だけ（{mixed[0]}", err.getvalue())

    @unittest.skipIf(os.name == "nt", "SIGTERM を送り直す形は POSIX だけ")
    def test_a_terminated_queue_run_keeps_the_queue_until_its_command_ends(self):
        marker = os.path.join(self.tmp, "child-ended")
        child = (f"import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: (time.sleep(0.3), open({marker!r}, 'w').close(), sys.exit(7)))\n"
                 "print('ready', flush=True)\ntime.sleep(30)\n")   # SIGTERM を受けてから 0.3 秒かけて片付けて終わるコマンド
        script = (f"import sys\nsys.path.insert(0, {os.path.dirname(os.path.abspath(queuerun.__file__))!r})\nimport queuerun\n"
                  f"sys.exit(queuerun._run([sys.executable, '-c', {child!r}]))\n")
        p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.assertEqual(p.stdout.readline().strip(), "ready")
        p.terminate()   # 親（--queue-run）に SIGTERM。コマンドに送り直し、コマンドが終わるまで抜けない
        self.assertEqual(p.wait(timeout=10), 7)
        self.assertTrue(os.path.exists(marker), "コマンドが終わる前に --queue-run が抜けた")

    @unittest.skipIf(os.name == "nt", "SIGTERM を送り直す形は POSIX だけ")
    def test_a_sigterm_while_the_command_starts_is_sent_to_it_once_it_runs(self):
        # 起動の途中（Popen が返る前）に届いた SIGTERM を、起動してから送り直す。受け手を起動の後に据えていた頃は、ここで届くと
        # --queue-run だけが既定の受け手で落ち（列を抜け）、コマンドは走り続けた（main の CI の run 41200963309 の赤の筋）
        script = (f"import os, signal, subprocess, sys\nsys.path.insert(0, {os.path.dirname(os.path.abspath(queuerun.__file__))!r})\n"
                  "import queuerun\nreal = subprocess.Popen\n"
                  "def starting(*a, **k):\n    os.kill(os.getpid(), signal.SIGTERM)\n    return real(*a, **k)\n"
                  "subprocess.Popen = starting\n"
                  "print(queuerun._run([sys.executable, '-c', 'import time; time.sleep(10)']), flush=True)\n")
        p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, encoding="utf-8", timeout=5)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, str(-signal.SIGTERM)), p.stderr)   # コマンドが SIGTERM で落ち、それを待って抜けた
