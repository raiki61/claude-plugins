"""provision ノード: ブランチごとの作業場（元の clone の git worktree と herdr の作業場）を、無ければ作り、有れば使い直す（設計書のセクション 3）。

git は本物を使う。一時のフォルダに、GitHub に見立てた裸のリポジトリ `<tmp>/o/r.git` と、それを origin にした元の clone を作る。
herdr だけ偽物にする。偽物の worktree の口は、本物の `git worktree` で作り・並べ・消し、herdr アダプタと同じ形（場所の言葉）で返す
（herdr アダプタが herdr の実物の JSON をその形に読むことは、test_ports の試験が実物の写しで縛る）。
"""

import os
import pathlib
import re
import shutil
import subprocess
import unittest

from . import DISPATCH  # noqa: F401
from . import schemacheck
import gitattrs
import gitx
import herdr as real_herdr
from config import Repo
from nodes import provision
from . import scratch
from .fakegit import BRANCHES   # 偽の git の作り置き（fakegit.world）と同じブランチを本物の git の作り置きにも積む


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout.strip()



_TEMPLATE = []


def _template():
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
    (src / ".gitignore").write_text("frontend/.env.local\n")
    git("-C", str(src), "add", ".gitignore")
    git("-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    git("-C", str(src), "push", "-q", "origin", "HEAD:refs/heads/main", *[f"HEAD:refs/heads/{b}" for b in BRANCHES])
    git("-C", str(src), "fetch", "-q", "origin")
    git("-C", str(src), "remote", "set-head", "origin", "main")   # git の版によらず origin/HEAD を持たせる
    (src / "frontend").mkdir()
    (src / "frontend" / ".env.local").write_text("SECRET=1\n")
    _TEMPLATE.append(t)
    return t


def make_world():
    """(元の clone のパス, worktree の置き場) を返す。origin には main と feat/1〜feat/9 が在る（どれも最初の commit。.gitignore を持つ）。
    元の clone は main に居て、追跡しないファイル frontend/.env.local がある。"""
    t = pathlib.Path(scratch(prefix="dispatch-prov-")).resolve()
    shutil.copytree(_template(), t, dirs_exist_ok=True, symlinks=True)
    src = t / "src"
    git("-C", str(src), "remote", "set-url", "origin", str(t / "o" / "r.git"))
    root = t / "worktrees"
    root.mkdir()
    return str(src), str(root)


def advance(src, branch):
    """origin のブランチに、ローカルに無い commit を 1 つ積む（ほかの人が push した形）。積んだ commit を返す。"""
    git("-C", src, "fetch", "-q", "origin", branch)
    sha = git("-C", src, "-c", "user.name=o", "-c", "user.email=o@o", "commit-tree", f"origin/{branch}^{{tree}}",
              "-p", f"origin/{branch}", "-m", "theirs")
    git("-C", src, "push", "-q", "origin", f"{sha}:refs/heads/{branch}")
    return sha


def _same(a, b):
    return os.path.realpath(a or "") == os.path.realpath(b or "")


class WorktreeHerdr:
    """herdr アダプタの場所の口と作業場の口の偽物。worktree は本物の git worktree で作り（g に git の偽物〔fakegit.FakeGit〕を渡せば
    その偽物の worktree で作り）、作業場とペインはローカルの表で持つ。"""
    Error = real_herdr.Error

    def __init__(self, root=None, g=None):
        self.root = root or str(pathlib.Path(scratch(prefix="dispatch-wt-")).resolve())
        self.g = g
        self._panes = []
        self._n = 0
        self._wt = {}   # 場所の実際のパス → その worktree の作業場（herdr の open_workspace_id）
        self.writes = []

    # 作業場とペイン
    def panes(self):
        return list(self._panes)

    def open_at(self, path, agent=None, worktree=True):
        """試験の下ごしらえ: 作業場を 1 つ開き、そのペインの作業フォルダを path にする（herdr の口ではない。writes に残さない）。
        worktree が真なら、それを path の worktree の作業場とする。偽なら、持ち主の別の作業場のペインがそこへ cd した形。"""
        ws = f"W{self._n}"
        pane = {"pane_id": f"P{self._n}", "workspace_id": ws, "cwd": path, "agent": agent}
        self._n += 1
        self._panes.append(pane)
        if worktree:
            self._wt[os.path.realpath(path)] = ws
        return pane

    def add_pane(self, workspace_id, cwd, agent=None):
        """試験の下ごしらえ: 在る作業場にペインを 1 つ足す。"""
        pane = {"pane_id": f"P{self._n}", "workspace_id": workspace_id, "cwd": cwd, "agent": agent}
        self._n += 1
        self._panes.append(pane)
        return pane

    def _ws(self, path):
        ws = self._wt.get(os.path.realpath(path))
        return next((p for p in self._panes if p["workspace_id"] == ws), None) if ws else None

    def close_workspace(self, workspace_id):
        self.writes.append(("close_workspace", workspace_id))
        self._panes = [p for p in self._panes if p["workspace_id"] != workspace_id]
        self._wt = {k: v for k, v in self._wt.items() if v != workspace_id}

    # 場所（git worktree）
    def worktrees(self, source):
        if self.g is not None:
            out = []
            for w in self.g.listed_worktrees(source):
                ws = self._ws(w["path"])
                out.append({"path": os.path.normpath(w["path"]), "branch": w["branch"], "prunable": False, "linked": bool(out),
                            "workspace": ws["workspace_id"] if ws else None})
            return out
        out, cur = [], None
        for line in git("-C", source, "worktree", "list", "--porcelain").splitlines() + [""]:
            if line.startswith("worktree "):
                # herdr アダプタと同じく、外（git）から受け取ったパスを入口で 1 回だけ normpath にそろえる
                cur = {"path": os.path.normpath(line[len("worktree "):]), "branch": None, "prunable": False}
            elif line.startswith("branch refs/heads/") and cur:
                cur["branch"] = line[len("branch refs/heads/"):]
            elif line.startswith("prunable") and cur:
                cur["prunable"] = True
            elif not line and cur:
                cur["linked"] = bool(out)
                ws = self._ws(cur["path"])
                cur["workspace"] = ws["workspace_id"] if ws else None
                out.append(cur)
                cur = None
        return out

    def _open(self, path):
        ws = self._ws(path) or self.open_at(path)
        return {"path": path, "branch": (self.g or gitx).branch(path), "workspace_id": ws["workspace_id"], "pane_id": ws["pane_id"]}

    def create_worktree(self, source, branch, base, label):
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

    def open_worktree(self, source, path, label):
        self.writes.append(("open_worktree", path, label))
        if not any(_same(w["path"], path) for w in self.worktrees(source)):
            raise real_herdr.Error(["herdr", "worktree", "open"], "worktree_not_found")
        return self._open(path)

    def remove_worktree(self, source, path, label):
        self.writes.append(("remove_worktree", path))
        ws = self._open(path)["workspace_id"]
        if self.g is not None:
            try:
                self.g.remove_worktree(path)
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


class Prepare(unittest.TestCase):
    def setUp(self):
        self.src, self.root = make_world()
        self.repo = Repo("o/r", "second", self.src, ("frontend/.env.local", "deploy/missing.yaml"))
        self.row = {"number": 7, "head": "feat/7"}

    def test_label_starts_with_the_repo_name(self):
        # herdr は数字で始まる表示名を受け付けなかった、という報告がある（設計書のセクション 3）。issue の番号で始まるブランチでも数字で始めない
        self.assertEqual(provision.label(self.repo, "12-fix-login"), "r/12-fix-login")

    def test_creates_a_worktree_of_the_branch_copies_files_and_opens_it(self):
        h = WorktreeHerdr(self.root)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertTrue(got["created"])
        path = got["path"]
        self.assertEqual(gitx.branch(path), "feat/7")
        self.assertEqual(gitx.origin_repo(path), "o/r")
        self.assertEqual((pathlib.Path(path) / "frontend" / ".env.local").read_text(), "SECRET=1\n")
        self.assertEqual(h.writes, [("create_worktree", "feat/7", "r/feat/7")])
        self.assertEqual(got["pane"], "P0")
        self.assertIn("deploy/missing.yaml", got["detail"])
        self.assertEqual(gitx.branch(self.src), "main")  # 元の clone のブランチは替えない

    def test_copy_from_takes_files_from_that_folder_not_the_source(self):
        keep = pathlib.Path(self.root).parent / "keep"
        (keep / "frontend").mkdir(parents=True)
        (keep / "frontend" / ".env.local").write_text("KEPT=1\n")
        repo = self.repo._replace(copy_from=str(keep))
        got = provision.prepare(self.row, repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual((pathlib.Path(got["path"]) / "frontend" / ".env.local").read_text(), "KEPT=1\n")

    def test_second_time_reuses_the_place_and_its_open_workspace(self):
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual((got["status"], got["created"], got["path"], got["pane"]), ("ready", False, first["path"], "P0"))
        self.assertEqual([w[0] for w in h.writes], ["create_worktree", "open_worktree"])

    def test_closed_workspace_is_opened_again_on_the_same_place(self):
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        h.close_workspace(first["workspace"])
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual((got["status"], got["created"], got["path"]), ("ready", False, first["path"]))
        self.assertNotEqual(got["pane"], first["pane"])

    def test_the_place_is_found_by_branch_not_by_folder_name(self):
        # 置き場は herdr の既定に任せ、こちらは名前で探さない。持ち主が別の場所に作った worktree でも、そのブランチの場所として使う
        elsewhere = str(pathlib.Path(self.root).parent / "hand-made")
        git("-C", self.src, "worktree", "add", "-q", "-b", "feat/7", elsewhere, "origin/feat/7")
        got = provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual((got["status"], got["created"]), ("ready", False))
        self.assertTrue(_same(got["path"], elsewhere))

    def test_reused_place_is_fast_forwarded_to_origin(self):
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        theirs = advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(first["path"]), theirs)

    def test_existing_local_branch_behind_origin_is_fast_forwarded_when_created(self):
        # 前の片付けで場所は消えたがローカルのブランチが残っている形。herdr はローカルのブランチを開くので、その後で origin に揃える
        git("-C", self.src, "branch", "-q", "feat/7", "origin/feat/7")
        theirs = advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(got["path"]), theirs)

    def test_local_only_commits_are_not_moved_and_are_noted(self):
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        git("-C", first["path"], "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "mine")
        mine = gitx.head_sha(first["path"])
        advance(self.src, "feat/7")
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertEqual(gitx.head_sha(first["path"]), mine)
        self.assertIn("ローカルにしか無い commit", got["detail"])

    def test_force_pushed_branch_is_reset_only_when_head_is_what_was_sent(self):
        h = WorktreeHerdr(self.root)
        first = provision.prepare(self.row, self.repo, h, gitx)
        old = gitx.head_sha(first["path"])
        rewritten = git("-C", self.src, "-c", "user.name=o", "-c", "user.email=o@o", "commit-tree", f"{old}^{{tree}}",
                        "-m", "rewritten")
        git("-C", self.src, "push", "-q", "--force", "origin", f"{rewritten}:refs/heads/feat/7")
        got = provision.prepare({**self.row, "sent_head": "f" * 40}, self.repo, h, gitx)   # 送った時の head と違う
        self.assertEqual(gitx.head_sha(first["path"]), old)
        self.assertIn("ローカルにしか無い commit", got["detail"])
        pathlib.Path(first["path"], "draft.py").write_text("x\n")                         # 場所がきれいでない
        provision.prepare({**self.row, "sent_head": old}, self.repo, h, gitx)
        self.assertEqual(gitx.head_sha(first["path"]), old)
        os.remove(os.path.join(first["path"], "draft.py"))
        got = provision.prepare({**self.row, "sent_head": old}, self.repo, h, gitx)
        self.assertEqual(gitx.head_sha(first["path"]), rewritten)
        self.assertIn("force-push", got["detail"])

    def test_branch_open_in_the_source_clone_is_branch_busy(self):
        git("-C", self.src, "checkout", "-q", "-b", "feat/7", "origin/feat/7")
        h = WorktreeHerdr(self.root)
        got = provision.prepare(self.row, self.repo, h, gitx)
        self.assertEqual(got["status"], "branch_busy")
        self.assertEqual(h.writes, [])
        self.assertEqual(gitx.branch(self.src), "feat/7")

    def test_fork_pr_is_not_provisioned(self):
        h = WorktreeHerdr(self.root)
        got = provision.prepare({**self.row, "fork": True}, self.repo, h, gitx)
        self.assertEqual(got["status"], "provision_failed")
        self.assertIn("fork", got["detail"])
        self.assertEqual(h.writes, [])

    def test_branch_missing_on_origin_is_provision_failed(self):
        got = provision.prepare({"number": 7, "head": "nowhere"}, self.repo, WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "provision_failed")
        self.assertIn("fetch", got["detail"])

    def test_output_matches_schema(self):
        out = {"schema": 1, "provision": provision.prepare(self.row, self.repo, WorktreeHerdr(self.root), gitx)}
        self.assertEqual(schemacheck.check(out, schemacheck.schema("provision")), [])


def merge_of(src, branch):
    """ローカルのブランチの upstream（git の設定 branch.<名前>.merge）。無ければ None。"""
    p = subprocess.run(["git", "-C", src, "config", "--get", f"branch.{branch}.merge"], capture_output=True, text=True,
                       encoding="utf-8")
    return p.stdout.strip() if p.returncode == 0 else None


class Upstream(unittest.TestCase):
    """部署の作業場のブランチが upstream に origin/main を持たない（タスク 83ef4d）。本物の git の branch.autoSetupMerge の既定（true）は、
    origin/main を元に作ったブランチの upstream を origin/main にする。引数なしの git push がメインブランチに入らないよう、場所を用意するときに外す。"""

    def setUp(self):
        self.src, self.root = make_world()
        self.repo = Repo("o/r", "second", self.src, ())

    def test_new_task_branch_made_from_the_default_branch_has_no_upstream(self):
        got = provision.prepare_task({"head": "task/new", "label": "x"}, self.repo, "main", WorktreeHerdr(self.root), gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertIsNone(merge_of(self.src, "task/new"))

    def test_other_places_lose_a_stray_upstream_when_another_place_is_prepared(self):
        h = WorktreeHerdr(self.root)
        # 直す前の部署の形（herdr が origin/main を元に作り、git の既定で upstream が付いた）。--track で、試験を回す機械の git の設定によらず付ける
        git("-C", self.src, "worktree", "add", "-q", "--track", "-b", "work/old", str(pathlib.Path(self.root) / "old"), "origin/main")
        self.assertEqual(merge_of(self.src, "work/old"), "refs/heads/main")
        got = provision.prepare({"number": 7, "head": "feat/7"}, self.repo, h, gitx)
        self.assertEqual(got["status"], "ready", got)
        self.assertIsNone(merge_of(self.src, "work/old"))

    def test_drop_stray_upstreams_returns_what_it_dropped_and_skips_unknown_branches(self):
        git("-C", self.src, "branch", "--track", "work/a", "origin/main")
        git("-C", self.src, "branch", "--no-track", "work/b", "origin/main")
        git("-C", self.src, "branch", "--track", "feat/2", "origin/feat/2")   # 同じ名前のブランチを指す upstream（PR の場所の形）は残す
        got = gitx.drop_stray_upstreams(self.src, ["work/a", "work/b", "feat/2", "nowhere", None, "work/a"])
        self.assertEqual(got, [("work/a", "refs/heads/main")])
        self.assertIsNone(merge_of(self.src, "work/a"))
        self.assertEqual(merge_of(self.src, "feat/2"), "refs/heads/feat/2")


class Would(unittest.TestCase):
    def test_dry_run_says_create_reuse_or_branch_busy(self):
        places = [{"path": "/s", "branch": "main", "linked": False},
                  {"path": "/w/feat-8", "branch": "feat/8", "linked": True}]
        self.assertEqual(provision.would({"head": "feat/7"}, places), "create")
        self.assertEqual(provision.would({"head": "feat/8"}, places), "reuse")
        self.assertEqual(provision.would({"head": "main"}, places), "branch_busy")
        self.assertEqual(provision.would({"head": "feat/8", "fork": True}, places), "provision_failed")
        self.assertEqual(provision.would({"head": None, "kind": "issue"}, places), "create")


class LinkBranch(unittest.TestCase):
    def test_links_then_reads_the_branches_back(self):
        calls = []

        class Gh:
            def issue_develop(self, repo, number, base, env=None):
                calls.append(("develop", repo, number, base, env))

            def issue_branches(self, repo, number, env=None):
                calls.append(("list", repo, number, env))
                return ["12-fix-login"]

        got = provision.link_branch(Repo("o/r", "s", "/s"), 12, "main", Gh(), {"GH_TOKEN": "t"})
        self.assertEqual(got, ["12-fix-login"])
        self.assertEqual(calls, [("develop", "o/r", 12, "main", {"GH_TOKEN": "t"}), ("list", "o/r", 12, {"GH_TOKEN": "t"})])


class ConfigLock(unittest.TestCase):
    """部署の属性を書く git config が、ほかの処理の鍵（config.worktree.lock）で断ったら打ち直す（2026-10-20、部署を立てた直後に会話の
    フックの書き込みとぶつかり、company.session が書かれなかった）。"""

    def runner(self, fails, code=255, err="error: could not lock config file x/config.worktree: File exists"):
        calls = []

        def run(argv, env=None):
            calls.append(argv)
            bad = len(calls) <= fails
            return subprocess.CompletedProcess(argv, code if bad else 0, "", err if bad else "")
        return run, calls

    def test_a_locked_config_is_written_again(self):
        run, calls = self.runner(3)
        real = gitattrs.CONFIG_PAUSE
        gitattrs.CONFIG_PAUSE = 0
        self.addCleanup(setattr, gitattrs, "CONFIG_PAUSE", real)
        gitx.set_worktree_attr("/w", "session", "s", runner=run)
        self.assertEqual(len(calls), 4)

    def test_other_errors_and_a_lock_that_stays_are_errors(self):
        real = gitattrs.CONFIG_PAUSE
        gitattrs.CONFIG_PAUSE = 0
        self.addCleanup(setattr, gitattrs, "CONFIG_PAUSE", real)
        run, calls = self.runner(1, err="error: invalid key")
        with self.assertRaises(gitx.GitError):
            gitx.set_worktree_attr("/w", "session", "s", runner=run)
        self.assertEqual(len(calls), 1)
        run, calls = self.runner(99)
        with self.assertRaises(gitx.GitError):
            gitx.unset_worktree_attr("/w", "session", runner=run)
        self.assertEqual(len(calls), gitx.CONFIG_TRIES)


if __name__ == "__main__":
    unittest.main()
