"""VM のディスク（/）を部署の作業場と一時の置き場で埋めないための部品（タスク 96620c）。部署の会話の Bash の TMPDIR（role_hook.put_tmpdir）・
部署を立てる前の空きの確かめ（provision.room_need・room_short と --task）・サブエージェントの作業場の片付け（agentplaces.rows・remove）・
一時の置き場の写しで写さない物（cleankeep.keep_tmp）・置き場が大きくなりすぎた会話への知らせ（tmproom・wake_room。タスク 917e0a）。"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
from taskcore.ids import JobId, SessionId
import wake_wait
from deptattrs import Attrs
import shlex
import subprocess
import time
import typing
import unittest
from unittest import mock

from . import DISPATCH, fakegit  # noqa: F401
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, run_main
from .gitworld import git
from . import scratch
from .portstubs import GitStub
import cleankeep
import config
import gitx
import placeattrs
import role_hook
import tmproom
import wake_hook
import wake_room
import wakemark
import wakenames
import wakestate
import wiring
from nodes import agentplaces, provision, wake
from .typed import given, scratch_inbox, scratch_place, wake_plan

if typing.TYPE_CHECKING:
    from gittypes import DeleteEnd
    from typing import Unpack
    from collections.abc import Collection, Mapping, Sequence
    from depttypes import AgentPlace
    from porttypes import Payload, Worktree

GIB = 1024 ** 3


class TmpDir(unittest.TestCase):
    def setUp(self) -> None:
        self.job = scratch()
        self.env_file = os.path.join(scratch(), "env.sh")
        self.env = {"CLAUDE_ENV_FILE": self.env_file, "CLAUDE_JOB_DIR": self.job}

    def lines(self) -> list[str]:
        return pathlib.Path(self.env_file).read_text(encoding="utf-8").splitlines()

    def test_department_bash_gets_tmpdir_under_the_job_folder_once(self) -> None:
        where = role_hook.put_tmpdir(Attrs.of({"role": "担当"}), self.env, posix=True)
        self.assertEqual(where, os.path.join(self.job, "tmp", cleankeep.TMPDIR_NAME))
        self.assertTrue(os.path.isdir(given(where)))
        role_hook.put_tmpdir(Attrs.of({"role": "担当"}), self.env, posix=True)   # やり直しの SessionStart でも 1 行のまま
        # 1 行のまま、シェルが読み戻すと置き場のパスになる（Windows の runner のパスは \ と : を含むので引用で包まれる）
        self.assertEqual([shlex.split(line) for line in self.lines()], [["export", f"TMPDIR={where}"]])

    def test_nothing_is_added_outside_a_background_department(self) -> None:
        self.assertIsNone(role_hook.put_tmpdir(Attrs.of({}), self.env, posix=True))   # 部署でない
        self.assertIsNone(role_hook.put_tmpdir(Attrs.of({"role": "担当"}), {"CLAUDE_ENV_FILE": self.env_file}, posix=True))   # 裏の会話でない
        self.assertIsNone(role_hook.put_tmpdir(Attrs.of({"role": "担当"}), self.env, posix=False))   # Windows
        self.assertFalse(os.path.exists(self.env_file))

    def test_a_path_with_a_space_is_quoted_for_the_shell(self) -> None:
        job = os.path.join(scratch(), "a b")
        where = role_hook.put_tmpdir(Attrs.of({"role": "担当"}), {**self.env, "CLAUDE_JOB_DIR": job}, posix=True)
        self.assertEqual(self.lines(), [f"export TMPDIR='{where}'"])


class Swollen(unittest.TestCase):
    """会話の一時の置き場が大きくなりすぎたら、その会話にだけ知らせる。"""

    def setUp(self) -> None:
        self.job, self.clock, self.attrs, self.size = scratch(), [1000.0], {"role": "担当"}, 0
        self.tmp = os.path.join(self.job, "tmp")
        self.got = wake_plan(scratch(), scratch_inbox(), scratch_place(), session=None)

    def room(self) -> wake_room.Room:
        return wake_room.Room(self.got, self.job, placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]),
                              measure=lambda root: {root: self.size, os.path.join(root, "old"): self.size}, free=lambda path: 5 * GIB)

    def look(self, gib: float) -> str | None:
        """大きさを gib GB にして、新しい待ち受け（次のターンの終わり）が最初の周に返す字。"""
        self.size = int(gib * GIB)
        return self.room()()

    def test_it_tells_at_the_line_then_only_when_the_size_doubles(self) -> None:
        self.assertIsNone(self.look(1.9))
        said = given(self.look(2))
        self.assertTrue(said.startswith(tmproom.HEAD), said)
        self.assertIn("2.0 GB  " + os.path.join(self.tmp, "old"), said)
        self.assertIn("5.0 GB free", said)
        self.assertEqual([bool(self.look(x)) for x in (2, 3.9, 4, 7, 14)], [False, False, True, False, True])

    def test_after_a_cleanup_it_tells_again_but_not_at_every_cycle(self) -> None:
        # 大きい版を 1 つずつ取り出しては消す仕事で、版ごとに知らせない。片づけた後にまた膨らんだままなら、間を空けて知らせる
        self.assertTrue(self.look(3))
        for gib in (0.1, 3, 0.1, 3):
            self.clock[0] += wake_room.EVERY
            self.assertIsNone(self.look(gib))
        self.assertTrue(self.look(6), "前に知らせた大きさの倍なら、間を待たない")
        self.assertIsNone(self.look(0.1))
        self.clock[0] += tmproom.QUIET
        self.assertTrue(self.look(2))

    def test_it_looks_again_while_the_conversation_waits(self) -> None:
        # 会話が裏の処理を待つ間も同じ待ち受けが見る。間の周では測らない
        room = self.room()
        self.assertIsNone(room())
        self.size = 3 * GIB
        self.clock[0] += wake_room.EVERY - 1
        self.assertIsNone(room())
        self.clock[0] += 1
        self.assertTrue(room())

    def test_a_slow_scan_is_repeated_less_often(self) -> None:
        def slow(root: str) -> dict[str, int]:
            self.clock[0] += 30
            return {root: self.size}
        room = wake_room.Room(self.got, self.job, placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]),
                              measure=slow)
        self.assertIsNone(room())
        self.assertEqual(room.due, self.clock[0] + 30 * wake_room.SHARE)

    def test_only_a_conversation_about_to_end_or_compact_is_not_told(self) -> None:
        for mark in (wakenames.FINISHED, wakenames.RESTARTING, wakenames.COMPACT):
            self.attrs = {"role": "担当", mark: "s1"}
            self.assertIsNone(self.look(3), mark)
        self.attrs = {"role": "担当", wakenames.REST: "s1"}   # 裏の処理が残って空にできずに待つ会話は、まだ使い続けている
        self.assertTrue(self.look(3))

    def test_it_stays_silent_when_it_cannot_remember_or_measure(self) -> None:
        # 覚えられないまま知らせると、知らせで始まったターンの終わりにまた同じ文を送り続ける
        os.mkdir(os.path.join(self.job, wake_room.MARK))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(self.look(3))
        self.assertIn("知らせられない", err.getvalue())

    def test_the_watcher_wakes_the_conversation_only_over_the_line(self) -> None:
        for gib, code in ((3, 2), (1, 0)):
            with self.subTest(gib=gib):
                self.size, err = gib * GIB, io.StringIO()
                rounds: list[float] = []
                got = wake.watch(wakemark.Seat(self.got["inbox"], self.got["place"], ["c/d"], SessionId("s1"), 7), f"t{gib}", err,
                                 wake.Asks(idle=self.room()),
                                 wake.Clock(now=lambda: self.clock[0], pause=rounds.append, parent=lambda: 7 if len(rounds) < 4 else 8))
                self.assertEqual((got, err.getvalue().startswith(tmproom.HEAD)), (code, code == 2))

    def test_a_turn_started_by_the_notice_keeps_the_waiting_mark(self) -> None:
        # 人の文で始まったターンだけが回答待ちの印を外す
        cwd = self.got["cwd"]
        notice = "Stop hook blocking error from command: " + given(self.look(2))
        for prompt, wiped in ((notice, 0), ("どう？", 1)):
            with self.subTest(prompt), mock.patch.object(gitx, "common_dir", lambda cwd: os.path.join(cwd, ".git")), \
                    mock.patch.object(provision, "mark") as mark:
                wake_hook.resume_from_wait({"cwd": cwd, "prompt": prompt}, attrs_of=lambda cwd: Attrs.of({"role": "担当", "waiting": "q1"}))
                self.assertEqual(mark.call_count, wiped)

    def test_the_hook_watches_the_area_of_a_background_conversation(self) -> None:
        # 待ち受けの入口が、keepalive も遅れた差し戻しも無い会話（SessionStart）でも、置き場を見る口を渡す
        pathlib.Path(self.tmp).mkdir()
        pathlib.Path(self.tmp, "x").write_bytes(b"x" * 100_000)
        payload: Payload = {"hook_event_name": "SessionStart", "cwd": self.got["cwd"]}
        with mock.patch.object(tmproom, "LINE", 50_000), mock.patch.dict(os.environ, {"CLAUDE_JOB_DIR": self.job}):
            self.assertTrue(given(given(wake_wait._idle_for(wakestate.Turn(self.got, payload), None, io.StringIO()))()).startswith(tmproom.HEAD))
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_JOB_DIR", None)
            self.assertIsNone(wake_wait._idle_for(wakestate.Turn(self.got, payload), None, io.StringIO()))   # 裏の会話でない

    def test_the_largest_areas_are_listed_with_the_names_of_their_conversations(self) -> None:
        home = scratch()
        for job, size in (("aaaa1111", 100_000), ("bbbb2222", 400_000)):
            place = pathlib.Path(home, "jobs", job, "tmp")
            place.mkdir(parents=True)
            (place / "x").write_bytes(b"x" * size)
        pathlib.Path(home, "jobs", "cccc3333").mkdir()   # 一時の置き場の無い会話
        rows = wiring.Ports(env={}, login_config_dir=lambda: None).big_tmps([config.Account("p1", "claude-p1", home, None, True), config.Account("none", "c", scratch(), None, True)],
                                             {"p1": [{"id": JobId("aaaa1111"), "name": "調べもの"}]})
        self.assertEqual([name for name, _ in rows], ["会話 bbbb2222", "調べもの"])
        self.assertGreaterEqual(rows[0][1], 400_000)

    def test_measure_counts_what_is_on_the_disk_and_names_the_folders_to_delete(self) -> None:
        for name in ("a", "b"):
            place = pathlib.Path(self.tmp, "tmpdir", "old", name)
            place.mkdir(parents=True)
            (place / "x").write_bytes(b"x" * 300_000)
        os.link(os.path.join(self.tmp, "tmpdir", "old", "a", "x"), os.path.join(self.tmp, "tmpdir", "old", "a", "y"))   # 同じ中身は 1 度だけ
        pathlib.Path(self.tmp, "note.md").write_bytes(b"n" * 1000)
        sizes = tmproom.measure(self.tmp)
        self.assertGreaterEqual(sizes[self.tmp], 600_000)
        self.assertLess(sizes[self.tmp], 700_000)
        self.assertEqual([p for p, _ in tmproom.biggest(self.tmp, sizes)], [os.path.join(self.tmp, "tmpdir", "old", x) for x in "ab"])
        self.assertEqual(tmproom.measure(os.path.join(self.tmp, "none")), {})


class Room(unittest.TestCase):
    def test_need_is_the_reserve_and_the_checkout(self) -> None:
        self.assertEqual(provision.room_need(GIB), provision.ROOM_RESERVE + GIB)
        self.assertEqual(provision.room_need(None), provision.ROOM_RESERVE + provision.ROOM_FALLBACK)

    def test_short_only_when_free_is_known_and_below_the_need(self) -> None:
        self.assertIsNone(provision.room_short(None, GIB))   # 読めないときは止めない
        self.assertIsNone(provision.room_short(2 * GIB, 2 * GIB))
        said = provision.room_short(GIB, 6 * GIB)
        self.assertIn("ディスクの空きが足りない（空き 1.0 GB・要る空き 6.0 GB）", given(said))
        self.assertIn("--clean --apply", given(said))

    def test_tree_bytes_sums_the_size_column_and_skips_submodules(self) -> None:
        out = ("100644 blob aaa      12\ta.txt\n"
               "160000 commit bbb       -\tsub\n"
               "100644 blob ccc       30\tdir/b b.txt\n")
        def listed(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 0, out, "")

        def failed(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 128, "", "bad")
        got = gitx.tree_bytes("/x", runner=listed)
        self.assertEqual(got, 42)
        self.assertIsNone(gitx.tree_bytes("/x", runner=failed))


class TaskRoom(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.brief = str(pathlib.Path(self.root).parent / "brief.md")
        pathlib.Path(self.brief).write_text("タスク", encoding="utf-8")

    def run_task(self, ports: FakePorts, *extra: str) -> tuple[int | None, str]:
        ports._cwd = gitx_source(self.cfg)   # 本社（代表の clone）から打つ
        return run_main(["--config", self.cfg, "--task", "直し", "--branch", "task/fix", "--brief", self.brief, *extra], ports)

    def test_a_new_department_is_refused_before_the_place_is_made_when_the_disk_is_short(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.free = GIB
        rc, out = self.run_task(ports)
        self.assertEqual(rc, 1, out)
        self.assertIn("止めた: ディスクの空きが足りない", out)
        self.assertNotIn("一時の置き場の大きい順", out)
        ports.tmps = (("移し替え", 14 * GIB), ("調べもの", GIB), ("小さい", 1000))
        rc, out = self.run_task(ports)
        self.assertIn("大きい順: 「移し替え」14.0 GB・「調べもの」1.0 GB（", out)   # 何が食っているかを、止めた文で分かるようにする
        self.assertNotIn("task/fix", self.g.heads.values())   # 作業場を作っていない

    def test_dry_run_tells_the_free_and_needed_room(self) -> None:
        ports = FakePorts([], git=self.g)
        ports.free = GIB
        rc, out = self.run_task(ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("- ディスクの空き: 空き 1.0 GB", out)
        self.assertIn("足りないので、実際の回は止める", out)


class Changed(typing.TypedDict, total=False):
    """作業場の 1 件のうち、既定と違えるフィールド。"""

    branch: str | None
    head: str | None
    locked: str | None


class Looks(typing.TypedDict, total=False):
    """AgentPlaces.rows に渡す、作業場の見え方。"""

    open_cwds: Collection[str | None]
    clean_: bool
    stashed: bool
    in_main: bool
    touched: float | None


class AgentPlaces(unittest.TestCase):
    def setUp(self) -> None:
        self.source = scratch()
        self.base = os.path.join(self.source, ".claude", "worktrees")
        os.makedirs(self.base)
        self.now = time.time()

    def entry(self, name: str, **kw: Unpack[Changed]) -> Worktree:
        path = os.path.join(self.base, name)
        os.makedirs(path, exist_ok=True)
        return {"path": path, "branch": f"worktree-{name}", "head": "a" * 40, "locked": None, **kw}

    def rows(self, entries: list[Worktree], open_cwds: Collection[str | None] = (), clean_: bool = True, stashed: bool = False, in_main: bool = True,
             touched: float | None = None) -> list[AgentPlace]:
        last = self.now - 2 * agentplaces.IDLE_MIN * 60 if touched is None else touched
        work = agentplaces.Work(lambda p: clean_, lambda p, b: stashed, lambda p, sha: in_main, lambda p: last)
        return agentplaces.rows(entries, self.source, open_cwds, work, self.now)

    def reason(self, entries: list[Worktree], **kw: Unpack[Looks]) -> str | None:
        [row] = self.rows(entries, **kw)
        return row["reason"]

    def test_only_agent_worktrees_under_the_source_are_listed(self) -> None:
        other: Worktree = {"path": os.path.join(self.source, "elsewhere", "agent-x"), "branch": "b", "head": "a" * 40, "locked": None}
        os.makedirs(other["path"])
        named = self.entry("not-agent")
        rows = self.rows([self.entry("agent-a1"), other, named])
        self.assertEqual([r["path"] for r in rows], [os.path.join(self.base, "agent-a1")])
        self.assertTrue(rows[0]["removable"])

    def test_reasons_to_keep(self) -> None:
        self.assertEqual(self.reason([self.entry("agent-a", locked="claude agent")]), "locked")
        self.assertEqual(self.reason([self.entry("agent-a")], open_cwds=[os.path.join(self.base, "agent-a", "sub")]), "session")
        self.assertEqual(self.reason([self.entry("agent-a")], clean_=False), "dirty")
        self.assertEqual(self.reason([self.entry("agent-a")], in_main=False), "unpushed")
        self.assertEqual(self.reason([self.entry("agent-a")], stashed=True), "unpushed")
        self.assertEqual(self.reason([self.entry("agent-a", head=None)]), "unpushed")
        self.assertEqual(self.reason([self.entry("agent-a")], touched=self.now - 60), "recent")

    def test_a_stash_is_looked_for_on_a_detached_place_too(self) -> None:
        # ブランチに乗っていない作業場も、stash の有無を口に聞く（ブランチは None のまま渡す）
        self.assertEqual(self.reason([self.entry("agent-a", branch=None)], stashed=True), "unpushed")
        self.assertIsNone(self.reason([self.entry("agent-b", branch=None)]))

    def test_a_missing_folder_is_not_listed(self) -> None:
        e: Worktree = {"path": os.path.join(self.base, "agent-gone"), "branch": "b", "head": "a" * 40, "locked": None}
        self.assertEqual(self.rows([e]), [])

    def test_remove_runs_worktree_remove_without_force_and_deletes_the_branch(self) -> None:
        row: AgentPlace = {"path": os.path.join(self.base, "agent-a"), "branch": "worktree-agent-a", "head": "a" * 40, "removable": True, "reason": None}
        os.makedirs(row["path"])
        calls: list[tuple[str, str, str]] = []

        class G(GitStub):
            def remove_worktree(self, source: str, path: str) -> None:
                calls.append(("remove", source, path))
                os.rmdir(path)

            def delete_branch(self, source: str, branch: str, expected_sha: str) -> DeleteEnd:
                calls.append(("branch", branch, expected_sha))
                return "deleted"

        out = agentplaces.remove(row, self.source, G())
        self.assertEqual(out, {"path": row["path"], "removed": True, "branch_deleted": True, "detail": None})
        self.assertEqual(calls, [("remove", self.source, row["path"]), ("branch", "worktree-agent-a", "a" * 40)])

    def test_remove_keeps_the_branch_when_git_refuses(self) -> None:
        row: AgentPlace = {"path": os.path.join(self.base, "agent-a"), "branch": "worktree-agent-a", "head": "a" * 40, "removable": True, "reason": None}
        os.makedirs(row["path"])

        class G(GitStub):
            def remove_worktree(self, source: str, path: str) -> None:
                raise gitx.GitError("contains modified or untracked files")

            def delete_branch(self, source: str, branch: str, expected_sha: str) -> DeleteEnd:
                raise AssertionError("場所を消せなかったらブランチを消さない")

        out = agentplaces.remove(row, self.source, G())
        self.assertFalse(out["removed"])
        self.assertIn("modified or untracked", given(out["detail"]))


class AppliedIn(unittest.TestCase):
    """gitx.applied_in: rebase・cherry-pick でメインブランチに入ったサブエージェントのブランチは、先頭が祖先でなくても入ったとみなす
    （my_notes で 2026-11-28 に、18 個中 10 個がこれで残った。タスク 3c8c5d）。merge の commit を含むブランチは git cherry が見ないので残す。"""

    def setUp(self) -> None:
        self.repo = scratch()
        self.git("init", "-q", "-b", "main")
        self.commit("init", "a.txt", "a\n")

    def git(self, *args: str) -> str:
        return git("-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", *args)

    def commit(self, msg: str, name: str, text: str) -> str:
        pathlib.Path(self.repo, name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def branch(self, name: str, *files: str) -> list[str]:
        self.git("switch", "-q", "-c", name, "main")
        heads = [self.commit(f"{name} {f}", f, f"{name} {f}\n") for f in files]
        self.git("switch", "-q", "main")
        return heads

    def test_ancestor_counts(self) -> None:
        [head] = self.branch("worktree-agent-a", "b.txt")
        self.git("merge", "-q", "--ff-only", "worktree-agent-a")
        self.assertTrue(gitx.applied_in(self.repo, head, "main"))

    def test_cherry_picked_commits_count(self) -> None:
        heads = self.branch("worktree-agent-a", "b.txt", "c.txt")
        self.commit("main moves", "m.txt", "m\n")   # 先頭を祖先でなくする
        self.git("cherry-pick", *heads)
        self.assertFalse(gitx.is_ancestor(self.repo, heads[-1], "main"))
        self.assertTrue(gitx.applied_in(self.repo, heads[-1], "main"))

    def test_one_commit_not_in_main_keeps_it(self) -> None:
        heads = self.branch("worktree-agent-a", "b.txt", "c.txt")
        self.commit("main moves", "m.txt", "m\n")
        self.git("cherry-pick", heads[0])
        self.assertFalse(gitx.applied_in(self.repo, heads[-1], "main"))

    def test_a_merge_commit_keeps_it(self) -> None:
        [side] = self.branch("side", "s.txt")
        self.git("switch", "-q", "-c", "worktree-agent-a", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge side", "side")
        head = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.commit("main moves", "m.txt", "m\n")
        self.git("cherry-pick", side)
        self.assertFalse(gitx.applied_in(self.repo, head, "main"))

    def test_unreadable_upstream_keeps_it(self) -> None:
        [head] = self.branch("worktree-agent-a", "b.txt")
        self.assertFalse(gitx.applied_in(self.repo, head, "origin/no-such"))


class KeptTmpSkips(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(scratch())
        self.common = common = scratch()

        class G(GitStub):
            def common_dir(self, cwd: str) -> str | None:
                return common

        self.g = G()

    def test_tmpdir_rebuilt_folders_and_big_files_are_not_copied(self) -> None:
        (self.tmp / cleankeep.TMPDIR_NAME / "x").mkdir(parents=True)
        (self.tmp / cleankeep.TMPDIR_NAME / "x" / "f").write_text("tmp", encoding="utf-8")
        (self.tmp / "work" / ".venv" / "lib").mkdir(parents=True)
        (self.tmp / "work" / ".venv" / "lib" / "m.py").write_text("x", encoding="utf-8")
        (self.tmp / "work" / "note.md").write_text("keep", encoding="utf-8")
        with open(self.tmp / "big.bin", "wb") as f:
            f.truncate(cleankeep.KEPT_FILE_LIMIT + 1)
        n, dest = cleankeep.keep_tmp(str(self.tmp), "/src", JobId("s1"), self.g)
        self.assertEqual(n, 2)   # work と big.bin（tmpdir は数えない）
        self.assertEqual(pathlib.Path(given(dest), "work", "note.md").read_text(encoding="utf-8"), "keep")
        self.assertFalse(os.path.exists(os.path.join(given(dest), cleankeep.TMPDIR_NAME)))
        self.assertFalse(os.path.exists(os.path.join(given(dest), "work", ".venv")))
        self.assertFalse(os.path.exists(os.path.join(given(dest), "big.bin")))
        listed = pathlib.Path(given(dest), cleankeep.SKIPPED).read_text(encoding="utf-8")
        self.assertIn(f"work{os.sep}.venv/\t-", listed)
        self.assertIn(f"big.bin\t{cleankeep.KEPT_FILE_LIMIT + 1}", listed)
        self.assertIn(f"{cleankeep.TMPDIR_NAME}/\t-", listed)

    def test_only_tmpdir_means_nothing_to_copy(self) -> None:
        (self.tmp / cleankeep.TMPDIR_NAME).mkdir()
        (self.tmp / cleankeep.TMPDIR_NAME / "f").write_text("tmp", encoding="utf-8")
        self.assertEqual(cleankeep.keep_tmp(str(self.tmp), "/src", JobId("s2"), self.g), (0, None))


if __name__ == "__main__":
    unittest.main()
