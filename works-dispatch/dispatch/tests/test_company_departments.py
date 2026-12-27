"""会社の形（会社の形の設計 4.2・4.4・9.1）のうち、部署の片付け（clean.departments・retire と --clean。Departments）の試験。git（tests/fakegit.py）・herdr・claude は偽物。"""

from __future__ import annotations

import os
import pathlib
import shutil
import stat
import typing
import unittest
from taskcore.ids import JobId, SessionId
from deptattrs import Attrs
from . import fakegit
from .portstubs import GitStub
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, run_main
import cleankeep
import cleans
from nodes import clean, provision
from ports import chat
from . import scratch
from .typed import given, noted

if typing.TYPE_CHECKING:
    from gitcore import GitDir
    from collections.abc import Mapping
    from cleantypes import DeptRow
    from porttypes import TalkState


def finished_row(path: str) -> DeptRow:
    """retire に渡す、終わった会話 a（置き場 /c）の部署 dept/a の行。"""
    return {"path": path, "branch": "dept/a", "session": JobId("a"), "config_dir": "/c", "pr_head": None, "removable": True, "reason": None,
            "name": None, "account": None, "state": "done", "pid": None, "waiting": [], "former": []}


class Departments(unittest.TestCase):
    """部署の片付け: 会話が終わり、ローカルの作業が無く、ブランチがメインブランチに入った部署だけを、claude rm と一緒に消す。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)
        self.ports = FakePorts([], git=self.g)
        self.ports._cwd = self.src   # 本社（代表の clone）から打つ
        self.place = self.dept("dept/a", "s-a")
        self.state: dict[str, TalkState] = {"s-a": "done"}
        self.removed: list[tuple[str | None, str]] = []
        self.rm_env: list[Mapping[str, str] | None] = []
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"id": JobId(sid[-1]), "sessionId": SessionId(sid), "state": st} for sid, st in self.state.items()] if include_done else []

    def dept(self, branch: str, session: str) -> str:
        path = self.ports.term.create_worktree(self.src, branch, "origin/main", branch)["path"]
        self.ports.term.writes.clear()
        provision.mark(path, self.src, {"name": branch, "session": session}, self.g)
        return path

    def clean(self, *extra: str) -> tuple[int | None, str]:
        import shapes
        import cleans
        real = chat.remove_session
        chat.remove_session = lambda cdir, sid, **kw: (noted(self.removed, (cdir, sid), noted(self.rm_env, kw.get("base_env"), (True, "removed"))))
        try:
            return run_main(["--config", self.cfg, "--clean", *extra], self.ports)
        finally:
            chat.remove_session = real

    def test_finished_merged_department_is_listed_then_removed_with_its_session(self) -> None:
        rc, out = self.clean()
        self.assertEqual(rc, 0, out)
        self.assertIn("部署 dept/a dept/a  done  消せる", out)
        self.assertNotIn("no_pr", out)   # 部署は PR の片付けの並びに出さない
        self.assertIn("消すには --clean --apply を付けて打ち直す", out)
        rc, out = self.clean("--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn("部署 dept/a 消した", out)
        self.assertEqual(self.removed, [(f"{pathlib.Path(self.cfg).parent}/c1", "a")])
        self.assertFalse(os.path.exists(self.place))

    def test_rm_looks_in_the_login_shell_folder_not_the_calling_session(self) -> None:
        # 2026-10-17: p2 の会話から打った --clean --apply が、config_dir の無い main の会話を p2 の置き場で探して断られた
        self.ports.env = {**os.environ, "CLAUDE_CONFIG_DIR": "/h/.claude-p2"}
        self.ports._account_env = None
        rc, out = self.clean("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.rm_env), 1)
        self.assertNotIn("CLAUDE_CONFIG_DIR", given(self.rm_env[0]))   # ペインのログインのシェル（ここでは値無し）に倣う

    def test_running_unpushed_and_unmerged_departments_are_kept(self) -> None:
        self.state["s-a"] = "working"
        self.g.commit(self.dept("dept/b", "s-b"), {}, "x")
        self.state["s-b"] = "done"
        rc, out = self.clean("--apply")
        # 残す訳は cleans.DEPT_REASONS の 1 か所の定義から引く（訳の文を直しても、どの部署をどの訳で残したかの照合は替わらない）
        self.assertIn(f"部署 dept/a dept/a  working  残す（{cleans.DEPT_REASONS['running']}）", out)
        self.assertIn(f"部署 dept/b dept/b  done  残す（{cleans.DEPT_REASONS['unpushed']}）", out)
        self.assertEqual(self.removed, [])

    def test_resident_department_is_never_removed(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        rc, out = self.clean("--apply")
        self.assertIn(f"部署 dept/a dept/a  done  残す（{cleans.DEPT_REASONS['persistent']}）", out)
        self.assertEqual(self.removed, [])
        self.assertTrue(os.path.exists(self.place))

    def test_clean_works_without_a_config_file_and_does_not_ask_github(self) -> None:
        # 設定のファイルが無くても、--repo のパスの代表の clone の部署を片付ける。[[repos]] に無いので PR の作業場（GitHub）は見ない
        self.ports.pr_for_branch = lambda repo, branch: self.fail("設定の無い --clean が PR を GitHub に問うた")
        none = str(pathlib.Path(self.cfg).parent / "none.toml")
        rc, out = run_main(["--config", none, "--clean", "--repo", self.src], self.ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("部署 dept/a dept/a  done  消せる", out)
        self.assertIn("消すには --clean --apply を付けて打ち直す", out)

    def test_branches_no_worktree_opens_are_removed_once_main_has_them(self) -> None:
        # ローカルのブランチは、部署の記録でなくブランチの並びで片付ける。部署が git switch -c で移る前のブランチや、作業場が先に消えた部署の
        # ブランチが、記録に無いので残り続けた（2026-12-12 に claude-plugins で 31 本。タスク番号 9536d9）
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        main = given(self.g.head_sha(self.place))
        self.g.local["work/ask-1"] = main   # 部署が移る前のブランチ（中身はメインブランチに在る）
        self.g.local["work/ask-2"] = self.g._new(main, self.g.files(given(main)), "入れていない")   # メインブランチに無い commit を持つ
        rc, out = self.clean()
        self.assertIn("作業場の無いローカルのブランチ work/ask-1（中身はメインブランチに在る）: 消せる", out)
        self.assertIn("消すには --clean --apply を付けて打ち直す", out)
        self.assertIn("work/ask-1", self.g.local, "見立てだけで消した")
        rc, out = self.clean("--apply")
        self.assertIn("作業場の無いローカルのブランチ work/ask-1（中身はメインブランチに在る）: 消した", out)
        self.assertNotIn("work/ask-1", self.g.local)
        # メインブランチに無い commit を持つブランチと、worktree が開いているブランチ（always の部署の今のブランチ・本社のメインブランチ）は残す
        self.assertLessEqual({"work/ask-2", "dept/a", "main"}, set(self.g.local))
        self.assertNotIn("work/ask-2", out)

    def test_retired_department_notes_the_branches_it_left_that_main_lacks(self) -> None:
        # 部署が乗ったブランチ（HEAD の reflog）のうち、メインブランチに入っていない物は消さず、畳んだ記録に書く
        main = self.g.head_sha(self.place)
        self.g.local["work/ask-2"] = self.g._new(main, self.g.files(given(main)), "入れていない")
        self.g.visits[os.path.realpath(self.place)] = {"work/ask-2": 1, "dept/a": 2}
        rc, out = self.clean("--apply")
        self.assertIn("部署 dept/a 消した", out)
        self.assertIn("部署が乗ったブランチ work/ask-2 はメインブランチに入っていないので残した", out)
        self.assertIn("work/ask-2", self.g.local)
        self.assertNotIn("dept/a", self.g.local)

    def test_retire_stops_when_rm_refuses(self) -> None:
        class C:
            @staticmethod
            def remove_session(cdir: str | None, sid: str, /, *, base_env: Mapping[str, str] | None = None) -> tuple[bool, str]:
                return False, "kept a — its worktree has unpushed commits"

            @staticmethod
            def job_tmp(cdir: str | None, sid: str, env: Mapping[str, str] | None = None, /) -> str:
                return "/nowhere"
        got = clean.retire(finished_row(self.place), self.src, "x", clean.Removers(self.ports.term, self.g, C))
        self.assertFalse(got["removed"])
        self.assertIn("claude rm が断った", given(got["detail"]))
        self.assertTrue(os.path.exists(self.place))

    def test_job_tmp_is_copied_into_the_common_git_before_rm(self) -> None:
        # claude rm は会話の一時の置き場も消す。部署がそこに残した物（2026-10-17 の測りのツール）を、消す前に写して残す
        tmp = pathlib.Path(scratch()) / "jobs" / "a" / "tmp"
        (tmp / "tools").mkdir(parents=True)
        (tmp / "tools" / "measure.py").write_text("x\n", encoding="utf-8")
        real = chat.job_tmp
        chat.job_tmp = lambda config_dir, session_id, env=None: str(tmp)
        self.addCleanup(setattr, chat, "job_tmp", real)
        rc, out = self.clean()
        self.assertIn("消せる（会話の一時の置き場の 1 件は、共通の .git の company/kept-tmp/ に写してから消す）", out)
        rc, out = self.clean("--apply")
        self.assertEqual(rc, 0, out)
        kept = pathlib.Path(given(self.g.common_dir(self.src)), "company", "kept-tmp", "a")
        self.assertIn(f"会話の一時の置き場の 1 件を {kept} に写した", out)
        self.assertEqual((kept / "tools" / "measure.py").read_text(encoding="utf-8"), "x\n")
        self.assertEqual(len(self.removed), 1)

    def test_job_tmp_copy_overwrites_a_read_only_file_and_a_folder_turned_into_a_file(self) -> None:
        # 下の試験の、Windows でも起きる部分（読み取り専用の git の objects の上書き・フォルダからファイルへの入れ替え）
        tmp = pathlib.Path(scratch())
        (tmp / "repo" / "objects").mkdir(parents=True)
        obj = tmp / "repo" / "objects" / "ab"
        obj.write_text("blob\n", encoding="utf-8")
        obj.chmod(0o444)
        n, dest = cleankeep.keep_tmp(str(tmp), self.src, JobId("ro"), self.g)
        obj.chmod(0o644)
        obj.write_text("blob2\n", encoding="utf-8")
        obj.chmod(0o444)
        cleankeep.keep_tmp(str(tmp), self.src, JobId("ro"), self.g)
        self.assertEqual(pathlib.Path(given(dest), "repo", "objects", "ab").read_text(encoding="utf-8"), "blob2\n")
        obj.chmod(0o644)
        shutil.rmtree(tmp / "repo")
        (tmp / "repo").write_text("now a file\n", encoding="utf-8")
        cleankeep.keep_tmp(str(tmp), self.src, JobId("ro"), self.g)
        self.assertEqual(pathlib.Path(given(dest), "repo").read_text(encoding="utf-8"), "now a file\n")
        # 逆の向き: 写し先に読み取り専用で写ったファイルが、写し元でフォルダに替わった
        (tmp / "repo").chmod(0o444)
        cleankeep.keep_tmp(str(tmp), self.src, JobId("ro"), self.g)
        (tmp / "repo").chmod(0o644)
        (tmp / "repo").unlink()
        (tmp / "repo").mkdir()
        (tmp / "repo" / "in").write_text("in\n", encoding="utf-8")
        cleankeep.keep_tmp(str(tmp), self.src, JobId("ro"), self.g)
        self.assertEqual(pathlib.Path(given(dest), "repo", "in").read_text(encoding="utf-8"), "in\n")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "名前付きパイプ（mkfifo）は Windows に無い（Windows でも起きる部分は上の試験で見る）")
    def test_job_tmp_copy_finishes_when_a_former_copy_stopped_halfway(self) -> None:
        # 前の回の写しが読み取り専用のファイル（git の objects）とリンクを残しても、打ち直せば写し終える（2026-10-17 の
        # --retire 点検は Errno 13 と 17 で止まり続けた）
        tmp = pathlib.Path(scratch())
        (tmp / "repo" / "objects").mkdir(parents=True)
        obj = tmp / "repo" / "objects" / "ab"
        obj.write_text("blob\n", encoding="utf-8")
        obj.chmod(0o444)
        (tmp / "link").symlink_to("repo")
        os.mkfifo(tmp / "pipe")
        cleankeep.keep_tmp(str(tmp), self.src, JobId("half"), self.g)
        (tmp / "new").write_text("later\n", encoding="utf-8")
        n, dest = cleankeep.keep_tmp(str(tmp), self.src, JobId("half"), self.g)
        self.assertEqual(n, 4)
        self.assertEqual(pathlib.Path(given(dest), "repo", "objects", "ab").read_text(encoding="utf-8"), "blob\n")
        self.assertEqual(os.readlink(os.path.join(given(dest), "link")), "repo")
        self.assertEqual(pathlib.Path(given(dest), "new").read_text(encoding="utf-8"), "later\n")
        self.assertTrue(stat.S_ISFIFO(os.lstat(os.path.join(given(dest), "pipe")).st_mode))
        # 写し元で種類が替わった物（リンク→フォルダ・フォルダ→ファイル）も、写し先の前の物を消して写し直す
        (tmp / "link").unlink()
        (tmp / "link").mkdir()
        (tmp / "link" / "in").write_text("in\n", encoding="utf-8")
        shutil.rmtree(tmp / "repo")
        (tmp / "repo").write_text("now a file\n", encoding="utf-8")
        cleankeep.keep_tmp(str(tmp), self.src, JobId("half"), self.g)
        self.assertFalse(os.path.islink(os.path.join(given(dest), "link")))
        self.assertEqual(pathlib.Path(given(dest), "link", "in").read_text(encoding="utf-8"), "in\n")
        self.assertEqual(pathlib.Path(given(dest), "repo").read_text(encoding="utf-8"), "now a file\n")

    @unittest.skipIf(os.name == "nt", "Windows の chmod は読み取りの権限を外せない（書き込みの可否だけを切り替える）")
    def test_job_tmp_copy_stops_on_a_folder_it_cannot_read(self) -> None:
        # 読めないフォルダを飛ばして「写した」とすると、claude rm が中身ごと消す
        tmp = pathlib.Path(scratch())
        (tmp / "locked").mkdir()
        (tmp / "locked" / "note").write_text("x", encoding="utf-8")
        (tmp / "locked").chmod(0o300)
        self.addCleanup((tmp / "locked").chmod, 0o700)
        with self.assertRaises(OSError):
            cleankeep.keep_tmp(str(tmp), self.src, JobId("locked"), self.g)

    def test_retire_keeps_everything_when_job_tmp_cannot_be_copied(self) -> None:
        tmp = pathlib.Path(scratch())
        (tmp / "note").write_text("x", encoding="utf-8")
        asked: list[str] = []

        class C:
            @staticmethod
            def remove_session(cdir: str | None, sid: str, /, *, base_env: Mapping[str, str] | None = None) -> tuple[bool, str]:
                asked.append(sid)
                return True, ""

            @staticmethod
            def job_tmp(cdir: str | None, sid: str, env: Mapping[str, str] | None = None, /) -> str:
                return str(tmp)

        class G(GitStub):
            def common_dir(self, cwd: str) -> str | None:
                return None

            def git_dir(self, cwd: str) -> GitDir | None:
                return None
        got = clean.retire(finished_row(self.place), self.src, "x", clean.Removers(self.ports.term, G(), C))
        self.assertFalse(got["removed"])
        self.assertIn("会話の一時の置き場を写せないので消さない", given(got["detail"]))
        self.assertEqual(asked, [])
        self.assertTrue(os.path.exists(self.place))

    def test_department_whose_session_is_gone_is_still_judged_by_git(self) -> None:
        work = clean.DeptWork(self.g.is_clean, self.g.unpushed, lambda p: True, self.g.head_sha)
        rows = clean.departments(self.ports.term.worktrees(self.src), lambda cwd: Attrs.of(self.g.worktree_attrs(cwd)), work, clean.InFlight(lambda attrs, path: None),
                                 source=self.src)
        self.assertEqual([(r["state"], r["removable"], r["session"]) for r in rows], [("gone", True, None)])
        # 順番待ちにタスクが残る部署は畳まない（畳むとタスクが誰にも渡らない。2026-10-18 のタスク b1109e・526db7）
        rows = clean.departments(self.ports.term.worktrees(self.src), lambda cwd: Attrs.of(self.g.worktree_attrs(cwd)), work,
                                 clean.InFlight(lambda attrs, path: None, queued=lambda p: True), source=self.src)
        self.assertEqual([(r["removable"], r["reason"]) for r in rows], [(False, "queued")])


if __name__ == "__main__":
    unittest.main()
