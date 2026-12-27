"""片付け（clean ノードと dispatch.py --clean）。消してよいのは、元の clone の linked worktree のうち、ブランチの PR が閉じていて、会話が無く、
ローカルの作業も無く、ローカルのブランチの先頭が PR の head と同じかその祖先の場所だけ。"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import typing
import unittest

from . import DISPATCH, fakegit  # noqa: F401
from .dispatch_cases import FakeHerdr, FakePorts, fake_cfg, gitx_source
from .gitworld import git, make_world
import dispatch
import gitx
from nodes import clean
from . import scratch
from .typed import branch_pr, given

if typing.TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from typing import Literal
    from cleantypes import CleanRow, PrRow
    from porttypes import BranchPr, Place, PrState


def place(path: str, branch: str | None, linked: bool = True) -> Place:
    return {"path": path, "branch": branch, "linked": linked, "workspace": None, "prunable": False}


SHA = "a" * 40


if typing.TYPE_CHECKING:
    class _Cond(typing.TypedDict, total=False):
        """残す訳を立てる条件（keep_row が重ねる）。"""

        branch: str | None
        prs: dict[str, PrState | Literal["unknown"]]
        open_cwds: Collection[str]
        dirty: Collection[str]
        stashed: Collection[str]
        changed: list[str]


class Candidates(unittest.TestCase):
    def rows(self, places: list[Place], prs: Mapping[str, BranchPr | Literal["unknown"]], open_cwds: Collection[str] = (), dirty: Collection[str] = (), stashed: Collection[str] = (),
             heads: Mapping[str, str] | None = None, changed: Collection[str] = ()) -> list[PrRow]:
        def pr_for(branch: str) -> BranchPr | None:
            got = prs.get(branch)
            if got == "unknown":
                raise clean.Unknown("x")
            return got
        work = clean.PlaceWork(lambda p: p not in dirty, lambda p, b: p in stashed, lambda p: (heads or {}).get(p, SHA),
                               changed=lambda p: list(changed))
        return clean.candidates(places, pr_for, set(open_cwds), work)

    def merged(self, n: int = 1, state: PrState = "MERGED") -> BranchPr:
        return branch_pr(n, state, SHA)

    def test_only_linked_worktrees_are_looked_at(self) -> None:
        rows = self.rows([place("/s", "main", linked=False), place("/w/a", "a")], {"a": self.merged(), "main": self.merged()})
        self.assertEqual([r["path"] for r in rows], ["/w/a"])

    def test_closed_or_merged_without_session_or_local_work_is_removable(self) -> None:
        rows = self.rows([place("/w/a", "a"), place("/w/b", "b")], {"a": self.merged(1), "b": self.merged(2, "CLOSED")})
        self.assertEqual([(r["number"], r["removable"]) for r in rows], [(1, True), (2, True)])

    # 残す訳と、その訳を立てるローカルの条件。並びは訳の強さの順（2 つ重なれば前の訳が出る）。PR の状態の 3 つは 1 つの PR の答えなので重ならない
    KEEP: tuple[tuple[str, _Cond], ...] = (("no_branch", {"branch": None}),                         # ブランチに乗っていない（detached）
            ("pr_state_unknown", {"prs": {"a": "unknown"}}),         # PR の状態を GitHub から読めない
            ("no_pr", {"prs": {}}),                                  # issue から始めて PR をまだ作っていない
            ("pr_open", {"prs": {"a": "OPEN"}}),                     # PR が開いている
            ("session", {"open_cwds": ["/w/a/backend"]}),            # 中のフォルダで会話が動いている
            ("dirty", {"dirty": ["/w/a"]}),                          # 未コミットの変更
            ("unpushed", {"stashed": ["/w/a"]}),                     # このブランチの stash
            ("local_files", {"changed": [".env.local"]}))            # 写したファイルをローカルで書き換えた
    PR_ANSWERS = {"pr_state_unknown", "no_pr", "pr_open"}

    def keep_row(self, *conds: _Cond) -> PrRow:
        """条件を重ねた 1 か所の行。PR の答えは状態の字（MERGED・OPEN）か unknown（読めない）。"""
        got: _Cond = {"branch": "a", "prs": {"a": "MERGED"}, "open_cwds": (), "dirty": (), "stashed": (), "changed": []}
        for c in conds:
            got.update(c)
        prs: dict[str, BranchPr | Literal["unknown"]] = {b: "unknown" if v == "unknown" else self.merged(state=v) for b, v in got["prs"].items()}
        rows = self.rows([place("/w/a", got["branch"])], prs, open_cwds=got["open_cwds"], dirty=got["dirty"], stashed=got["stashed"],
                         changed=got["changed"])
        return rows[0]

    def test_each_reason_keeps_the_place_and_the_stronger_of_two_wins(self) -> None:
        for reason, cond in self.KEEP:
            with self.subTest(reason=reason):
                row = self.keep_row(cond)
                self.assertEqual((row["removable"], row["reason"]), (False, reason))
        for i, (first, a) in enumerate(self.KEEP):
            for second, b in self.KEEP[i + 1:]:
                if {first, second} <= self.PR_ANSWERS:
                    continue
                with self.subTest(both=(first, second)):
                    row = self.keep_row(a, b)
                    self.assertEqual((row["removable"], row["reason"]), (False, first))
        # 何も立てなければ消せる（表の条件のどれかが残す訳を立てていることの裏）
        self.assertEqual((self.keep_row()["removable"], self.keep_row()["reason"]), (True, None))

    def test_a_branch_tip_moved_off_the_pr_head_is_unpushed_work(self) -> None:
        row = self.rows([place("/w/a", "a")], {"a": self.merged()}, heads={"/w/a": "b" * 40})[0]
        self.assertEqual((row["removable"], row["reason"]), (False, "unpushed"))

    def test_conversation_behind_a_symlink_still_keeps_the_place(self) -> None:
        real = pathlib.Path(scratch()).resolve()
        (real / "a").mkdir()
        link = pathlib.Path(scratch()) / "w"
        os.symlink(real, link)
        rows = self.rows([place(str(link / "a"), "a")], {"a": self.merged()}, open_cwds=[str(real / "a")])
        self.assertEqual(rows[0]["reason"], "session")


class LocalWork(unittest.TestCase):
    """worktree はブランチと stash を元の clone と共有する。判定はその場所の HEAD とそのブランチに絞る。"""

    def world(self) -> tuple[str, str]:
        src, root = make_world()
        path = str(pathlib.Path(root, "feat-1"))
        git("-C", src, "worktree", "add", "-q", "-b", "feat/1", path, "origin/feat/1")
        return src, path

    def commit(self, cwd: str, msg: str = "local") -> None:
        git("-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", msg)

    def test_commit_only_here_counts(self) -> None:
        src, path = self.world()
        self.assertFalse(gitx.unpushed(path))
        self.commit(path)
        self.assertTrue(gitx.unpushed(path))

    def test_local_commits_in_the_source_clone_do_not_count_here(self) -> None:
        src, path = self.world()
        self.commit(src)   # 元の clone の main にだけローカルの commit
        self.assertFalse(gitx.unpushed(path))

    def test_new_file_not_yet_added_is_not_clean(self) -> None:
        src, path = self.world()
        self.assertTrue(gitx.is_clean(path))
        pathlib.Path(path, "new.py").write_text("x = 1\n")
        self.assertFalse(gitx.is_clean(path))

    def test_ignored_file_alone_stays_clean(self) -> None:
        src, path = self.world()
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("A=1\n")
        self.assertTrue(gitx.is_clean(path))

    def test_stash_counts_only_on_its_own_branch(self) -> None:
        src, path = self.world()
        pathlib.Path(path, "draft.py").write_text("x = 1\n")
        git("-C", path, "-c", "user.name=t", "-c", "user.email=t@t", "stash", "push", "-q", "--include-untracked")
        self.assertTrue(gitx.is_clean(path))
        self.assertTrue(gitx.unpushed(path))
        self.assertTrue(gitx.stashed(path, "feat/1"))
        self.assertFalse(gitx.stashed(src, "main"))   # stash は共有だが、別のブランチの物は数えない
        self.assertFalse(gitx.unpushed(src))

    def test_stash_on_a_detached_head_counts_only_there(self) -> None:
        src, path = self.world()
        git("-C", path, "checkout", "-q", "--detach")
        self.assertFalse(gitx.stashed(path, gitx.branch(path)))
        for message in ((), ("-m", "wip")):   # git の書く題は「WIP on (no branch): …」と「On (no branch): wip」
            with self.subTest(message=message):
                pathlib.Path(path, "draft.py").write_text("x = 1\n")
                git("-C", path, "-c", "user.name=t", "-c", "user.email=t@t", "stash", "push", "-q", "--include-untracked", *message)
                self.assertTrue(gitx.stashed(path, gitx.branch(path)))
                self.assertTrue(gitx.unpushed(path))
                self.assertFalse(gitx.stashed(src, gitx.branch(src)))   # ブランチの上の worktree の物とは数えない
                git("-C", path, "stash", "drop", "-q")

    def test_stale_branches_removes_only_unopened_branches_that_main_has(self) -> None:
        # どの worktree も開いておらず、先頭がメインブランチに入ったブランチだけを消す。部署の記録に無いブランチも拾う（タスク番号 9536d9）
        src, path = self.world()   # feat/1 は worktree が開いている（先頭はメインブランチと同じ）
        git("-C", src, "branch", "-q", "--no-track", "done/1", "origin/main")
        git("-C", path, "switch", "-q", "-c", "feat/2")   # 部署が作業の初めに移った形。feat/1 はどこも開いていない
        pathlib.Path(path, "w.txt").write_text("w\n")
        git("-C", path, "add", "w.txt")
        self.commit(path, "まだ入れていない")
        git("-C", src, "branch", "-q", "--no-track", "wip/1", "feat/2")
        names = ("done/1", "feat/1", "feat/2", "wip/1", "main")
        got = {r["branch"]: r["status"] for r in clean.stale_branches(src, False)}
        self.assertEqual({b: got.get(b) for b in names},
                         {"done/1": "would", "feat/1": "would", "feat/2": None, "wip/1": None, "main": None})
        self.assertLessEqual(set(names), set(given(gitx.local_branches(src))), "見立てだけで消した")
        clean.stale_branches(src, True)
        self.assertEqual(set(given(gitx.local_branches(src))) & set(names), {"feat/2", "wip/1", "main"})

    def test_stale_branches_sees_cherry_picked_branches_but_not_merges_that_bring_new_content(self) -> None:
        # 入ったかは git cherry の同じ差分で見る（rebase・cherry-pick で入ったブランチは消す）。merge の commit は git cherry が見ないので、
        # merge で中身を足したブランチは入っていないとみなして残す（gitx.applied_in）
        src, path = self.world()
        who = ["-c", "user.name=t", "-c", "user.email=t@t"]
        git("-C", path, "switch", "-q", "-c", "picked")
        pathlib.Path(path, "p.txt").write_text("p\n")
        git("-C", path, "add", "p.txt")
        git("-C", path, *who, "commit", "-q", "-m", "p")
        git("-C", path, "switch", "-q", "--detach", "origin/main")
        git("-C", path, *who, "cherry-pick", "picked")   # 同じ差分の別の commit をメインブランチに入れる
        git("-C", path, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", src, "fetch", "-q", "origin")
        git("-C", path, "switch", "-q", "-c", "side", "origin/main")
        pathlib.Path(path, "s.txt").write_text("s\n")
        git("-C", path, "add", "s.txt")
        git("-C", path, *who, "commit", "-q", "-m", "s")
        git("-C", path, "switch", "-q", "-c", "merged", "origin/main")
        git("-C", path, *who, "merge", "-q", "--no-ff", "--no-edit", "side")   # merge の commit で、メインブランチに無い中身を足す
        git("-C", path, "switch", "-q", "--detach")
        git("-C", src, "branch", "-q", "-D", "side")
        got = {r["branch"]: r["status"] for r in clean.stale_branches(src, False)}
        self.assertEqual((got.get("picked"), got.get("merged")), ("would", None))

    def test_visited_branches_reads_only_this_worktrees_head_reflog(self) -> None:
        # 部署が同じ作業場でブランチを替えても、前に居たブランチを HEAD の reflog（worktree ごと）から読む（タスク 759276）
        src, path = self.world()
        git("-C", path, "checkout", "-q", "-b", "feat/2")
        git("-C", path, "switch", "-q", "-c", "feat/3")
        self.assertEqual(set(gitx.visited_branches(path)), {"feat/1", "feat/2", "feat/3"})
        self.assertTrue(all(isinstance(t, int) and t > 0 for t in gitx.visited_branches(path).values()))
        self.assertNotIn("feat/2", gitx.visited_branches(src))   # 元の clone の HEAD の reflog には混ざらない
        self.assertEqual(gitx.visited_branches(str(pathlib.Path(path).parent / "none")), {})

    def test_commit_on_a_detached_head_counts_as_unpushed(self) -> None:
        src, path = self.world()
        git("-C", path, "checkout", "-q", "--detach")
        self.commit(path, "loose")
        self.assertTrue(gitx.unpushed(path))


class Remove(unittest.TestCase):
    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.h = FakeHerdr(root=self.root)
        self.path = self.h.create_worktree(self.src, "feat/1", "origin/feat/1", "r/feat/1")["path"]
        self.h.writes.clear()

    def row(self, head: str | None = None) -> CleanRow:
        return {"path": self.path, "branch": "feat/1", "pr_head": head or gitx.head_sha(self.path), "removable": True, "reason": None}

    def test_removes_the_place_its_workspace_and_the_local_branch(self) -> None:
        got = clean.remove(self.row(), self.src, "r/feat/1", self.h, gitx)
        self.assertEqual((got["removed"], got["branch_deleted"], got["detail"]), (True, True, None))
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.h.panes(), [])
        self.assertEqual(git("-C", self.src, "branch", "--list", "feat/1"), "")

    def test_branch_whose_tip_moved_is_kept(self) -> None:
        got = clean.remove(self.row("b" * 40), self.src, "r/feat/1", self.h, gitx)
        self.assertTrue(got["removed"])
        self.assertFalse(got["branch_deleted"])
        self.assertIn("feat/1", git("-C", self.src, "branch", "--list", "feat/1"))

    def test_dirty_place_is_not_forced(self) -> None:
        pathlib.Path(self.path, "new.py").write_text("x\n")
        got = clean.remove(self.row(), self.src, "r/feat/1", self.h, gitx)
        self.assertFalse(got["removed"])
        self.assertIn("dirty_worktree_requires_force", given(got["detail"]))
        self.assertTrue(os.path.exists(self.path))
        self.assertIn("feat/1", git("-C", self.src, "branch", "--list", "feat/1"))

    def test_release_closes_only_the_worktrees_own_workspace(self) -> None:
        # 持ち主の別の作業場のペインが、その場所に cd しているだけなら、その作業場は閉じない
        other = self.h.open_at(self.path, worktree=False)
        self.h.open_at(os.path.join(self.path, "sub"), worktree=False)
        got = clean.release(self.src, self.path, self.h)
        self.assertEqual((got["status"], got["workspace"]), ("closed", "W0"))
        self.assertEqual(self.h.writes, [("close_workspace", "W0")])
        self.assertIn(other, self.h.panes())

    def test_release_keeps_a_workspace_with_any_pane_that_is_not_a_shell(self) -> None:
        # 1 つの作業場に複数のペイン。どれか 1 つでも前がシェルでなければ（dev server など）、作業場を閉じない
        extra = self.h.add_pane("W0", self.path)
        self.h.busy.add(extra["pane_id"])
        got = clean.release(self.src, self.path, self.h)
        self.assertEqual(got["status"], "close_failed")
        self.assertIn(extra["pane_id"], given(got["detail"]))
        self.assertEqual(self.h.writes, [])

    def test_release_of_a_place_without_an_open_workspace_closes_nothing(self) -> None:
        self.h.close_workspace("W0")
        self.h.writes.clear()
        self.h.open_at(self.path, worktree=False)   # cd しただけのペインはその場所の作業場ではない
        self.assertEqual(clean.release(self.src, self.path, self.h)["status"], "none")
        self.assertEqual(self.h.writes, [])


class Copies(unittest.TestCase):
    def test_copied_files_changed_here_or_missing_at_the_source_are_named(self) -> None:
        here, there = pathlib.Path(scratch()), pathlib.Path(scratch())
        for d in (here, there):
            (d / "a").mkdir()
        (here / "a" / ".env.local").write_text("A=2\n")
        (there / "a" / ".env.local").write_text("A=1\n")
        (here / "same.yaml").write_text("x\n")
        (there / "same.yaml").write_text("x\n")
        (here / "only-here.yaml").write_text("y\n")
        got = clean.changed_copies(str(here), str(there), ("a/.env.local", "same.yaml", "only-here.yaml", "absent.yaml"))
        self.assertEqual(got, ["a/.env.local", "only-here.yaml"])

    def test_place_with_changed_copies_is_kept(self) -> None:
        rows = clean.candidates([place("/w/a", "a")], lambda b: branch_pr(1, "MERGED", SHA), set(),
                                clean.PlaceWork(lambda p: True, lambda p, b: False, lambda p: SHA, changed=lambda p: [".env.local"]))
        self.assertEqual((rows[0]["removable"], rows[0]["reason"], rows[0]["files"]), (False, "local_files", [".env.local"]))

    def test_place_behind_the_pr_head_is_removable_and_one_with_its_own_commit_is_kept(self) -> None:
        # ローカルの先頭が PR の head の祖先（origin より遅れているだけ）ならローカルの作業は無い。祖先でなければローカルにしか無い commit が有る
        old = "b" * 40
        for ancestor, removable, reason, head in ((True, True, None, old), (False, False, "unpushed", None)):
            with self.subTest(ancestor=ancestor):
                rows = clean.candidates([place("/w/a", "a")], lambda b: branch_pr(1, "MERGED", SHA), set(),
                                        clean.PlaceWork(lambda p: True, lambda p, b: False, lambda p: old,
                                                        is_ancestor=lambda p, a, b: ancestor and (a, b) == (old, SHA)))
                self.assertEqual((rows[0]["removable"], rows[0]["reason"], rows[0]["head"]), (removable, reason, head))

    def test_place_behind_the_pr_head_with_a_stash_is_kept(self) -> None:
        rows = clean.candidates([place("/w/a", "a")], lambda b: branch_pr(1, "MERGED", SHA), set(),
                                clean.PlaceWork(lambda p: True, lambda p, b: True, lambda p: "b" * 40, is_ancestor=lambda p, a, b: True))
        self.assertEqual((rows[0]["removable"], rows[0]["reason"]), (False, "unpushed"))

    def test_the_source_clone_is_never_a_candidate_even_if_listed_as_linked(self) -> None:
        rows = clean.candidates([place("/s/repo", "a"), place("/w/a", "b")], lambda b: None, set(),
                                clean.PlaceWork(lambda p: True, lambda p, b: False, lambda p: SHA), source="/s/repo")
        self.assertEqual([r["path"] for r in rows], ["/w/a"])


class Main(unittest.TestCase):
    """git（tests/fakegit.py）・herdr・claude・gh は偽物で回す。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)
        self.h = FakeHerdr(root=self.root, g=self.g)
        self.paths = {n: self.h.create_worktree(self.src, f"feat/{n}", f"origin/feat/{n}", f"r/feat/{n}")["path"]
                      for n in (1, 2, 3)}
        self.h.close_workspace("W0")
        self.h.writes.clear()

    def run_clean(self, argv: list[str], ports: FakePorts) -> tuple[int | None, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dispatch.main(["--config", self.cfg, *argv], ports=ports)
        return rc, buf.getvalue()

    def ports(self) -> FakePorts:
        p = FakePorts([], herdr=self.h, git=self.g)
        p._cwd = self.src   # 本社（代表の clone）から打つ
        p.branch_prs = {"feat/1": branch_pr(1, "MERGED", self.g.head_sha(self.paths[1])),
                        "feat/2": branch_pr(2, "OPEN", self.g.head_sha(self.paths[2]))}
        return p

    def test_clean_without_apply_removes_nothing(self) -> None:
        rc, out = self.run_clean(["--clean"], self.ports())
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.paths[1]))
        self.assertIn("#1 feat/1  MERGED  消せる", out)
        self.assertIn("#2 feat/2  OPEN  残す（pr_open）", out)
        self.assertIn("- feat/3  -  残す（no_pr）", out)
        self.assertIn("--apply", out)
        self.assertEqual(self.h.writes, [])

    def test_apply_removes_only_candidates_opening_a_closed_workspace_first(self) -> None:
        rc, out = self.run_clean(["--clean", "--apply"], self.ports())
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.paths[1]))
        self.assertTrue(os.path.exists(self.paths[2]))
        self.assertTrue(os.path.exists(self.paths[3]))
        self.assertEqual(self.h.writes, [("remove_worktree", self.paths[1])])
        self.assertTrue(os.path.exists(self.src))

    def test_apply_returns_1_when_a_place_could_not_be_removed(self) -> None:
        pathlib.Path(self.paths[1], "new.py").write_text("x\n")
        self.g.dirty.add(self.paths[1])
        ports = self.ports()
        ports.is_clean = lambda cwd: True   # 候補の判定の後にローカルの作業が増えた形
        rc, out = self.run_clean(["--clean", "--apply"], ports)
        self.assertEqual(rc, 1)
        self.assertIn("消せなかった", out)
        self.assertTrue(os.path.exists(self.paths[1]))

    def test_copied_file_changed_in_the_place_is_kept_and_named(self) -> None:
        pathlib.Path(self.paths[1], "frontend").mkdir()
        pathlib.Path(self.paths[1], "frontend", ".env.local").write_text("CHANGED=1\n")
        rc, out = self.run_clean(["--clean", "--apply"], self.ports())
        self.assertIn("残す（local_files: frontend/.env.local）", out)
        self.assertTrue(os.path.exists(self.paths[1]))

    def test_unreadable_conversations_stop_without_a_traceback(self) -> None:
        import claudex
        ports = self.ports()

        def broken(config_dir: str | None, include_done: bool = False) -> typing.NoReturn:
            raise claudex.Error("claude agents --json（x）: boom")
        ports.list_sessions = broken
        rc, out = self.run_clean(["--clean", "--apply"], ports)
        self.assertEqual(rc, 1)
        self.assertIn("止めた: claude agents --json（x）: boom", out)
        self.assertEqual(self.h.writes, [])

    def test_place_with_a_conversation_is_not_removed(self) -> None:
        ports = self.ports()
        ports.agents = [{"cwd": self.paths[1], "status": "idle"}]
        rc, out = self.run_clean(["--clean", "--apply"], ports)
        self.assertIn("残す（session）", out)
        self.assertEqual(self.h.writes, [])


if __name__ == "__main__":
    unittest.main()
