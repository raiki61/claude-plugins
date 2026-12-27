"""--land の部品: 知らせ・unstage・scratch の片付け・ルールの読み・ゲートの待ち・落ちる所・CI の run の見張り（test_land.py の続き。共通の物は land_cases.py）。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import stat
import subprocess
import typing
import unittest
from unittest import mock

from . import DISPATCH  # noqa: F401
import ghx
import gitx
import landgate
import landplace
from kit import filex
from nodes import land

from . import rmtree, scratch, write
from .portstubs import BarePorts, GhStub, swap

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence

    from companytypes import LandRules
    from porttypes import Run
    from wiring import Ports


class Tell(unittest.TestCase):
    """landplace.tell は --say と同じ口（says.say）に、部署の名前と文を渡し、出した行を返す。"""

    def test_tell_hands_the_text_to_say(self) -> None:
        import says
        seen: list[tuple[str, str | None, str | None, str | None, str]] = []

        def say(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
            seen.append((a.say, a.text, a.from_name, a.config, cwd))
            print("ログに置いた")
            return 0
        with swap(says, "say", says.say)(say):
            self.assertEqual(landplace.tell("a", "直して", "/c.toml", BarePorts(), "/w"), (0, "ログに置いた"))
        self.assertEqual(seen, [("a", "直して", "--land", "/c.toml", "/w")])


class Unstage(unittest.TestCase):
    """--land の一時の場所（OS の一時の置き場の下の dispatch-land-*）は、消せれば黙って消し、消えずに残れば注記を出す。"""

    def run_unstage(self, rmtree: Callable[[str], bool] | None = None) -> tuple[str, str]:
        stage = scratch(prefix="dispatch-land-")
        out = io.StringIO()
        with mock.patch.object(land, "unstage"), contextlib.redirect_stdout(out), \
                mock.patch.object(filex, "rmtree", rmtree or filex.rmtree):
            landgate.unstage("/src", stage, gitx)
        return stage, out.getvalue()

    def test_removes_the_stage(self) -> None:
        stage, out = self.run_unstage()
        self.assertFalse(os.path.exists(stage))
        self.assertEqual(out, "")

    def test_says_when_the_stage_stays(self) -> None:
        stage, out = self.run_unstage(rmtree=lambda path: False)
        self.assertTrue(os.path.exists(stage))
        self.assertIn(f"一時のフォルダ {stage} が消えずに残った", out)


class ScratchRemoval(unittest.TestCase):
    """フォルダを木ごと消す部品（filex.rmtree。試験の一時のフォルダもこれで消す）は、読み取り専用のファイル（Windows の git の objects。ignore_errors では消えずに残った）も消し、無い物では止まらない。"""

    def test_removes_read_only_files_and_skips_missing(self) -> None:
        d = scratch(prefix="dispatch-ro-")
        obj = pathlib.Path(d, "objects", "08", "41c2")
        obj.parent.mkdir(parents=True)
        obj.write_text("x", encoding="utf-8")
        obj.chmod(0o444)
        unlink = os.unlink

        def like_windows(path: str, *a: typing.Any, dir_fd: int | None = None, **kw: typing.Any) -> None:   # Windows と同じく、読み取り専用のファイルは消せない（POSIX の OS でも Windows の道を通す）
            if not os.stat(path, dir_fd=dir_fd).st_mode & stat.S_IWRITE:
                raise PermissionError(13, "Access is denied", path)
            unlink(path, *a, **({"dir_fd": dir_fd} if dir_fd is not None else {}), **kw)
        with mock.patch.object(os, "unlink", like_windows), mock.patch.object(os, "name", "nt"):
            rmtree(d)
        self.assertFalse(os.path.exists(d))
        rmtree(d)   # もう無い


class Rules(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = scratch(prefix="dispatch-rules-")

    def read(self, text: str, role: str | None = None) -> LandRules:
        path = os.path.join(self.dir, "company.toml")
        write(path, text)
        return land.read_rules(path, role)

    def test_missing_file_or_table_is_none(self) -> None:
        self.assertEqual(land.read_rules(os.path.join(self.dir, "nope.toml"))["mode"], "none")
        self.assertEqual(self.read('name = "x"\n')["mode"], "none")

    def test_doc_examples_read_clean(self) -> None:
        doc = (pathlib.Path(DISPATCH).parent / "docs" / "land.md").read_text(encoding="utf-8")
        blocks = [b.split("```", 1)[0] for b in doc.split("```toml\n")[1:]]
        lands = [b for b in blocks if "[land]" in b]
        self.assertGreaterEqual(len(lands), 2, "docs/land.md に [land] の例が 2 つ無い")
        for b in lands:
            got = self.read(b)
            self.assertEqual(got["problems"], [], b)
            self.assertEqual(got["mode"], "ff-after-ci")

    def test_problems(self) -> None:
        # 悪い設定と、問題の文が名指すべき鍵の表。どれも問題は 1 件だけで、狙いの鍵で止まる（別の理由で止まって緑にならない）。
        # 境目の良い形（release/* と、check にローカルの検証のコマンドを添えた形）は問題を出さない
        cases = (
            ('[land]\nmode = "merge"\n', "land.mode"),
            ('[land]\nmode = "ff-after-ci"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "check"\n', "land.check"),
            ('[land]\nmode = "ff-after-ci"\ngate = "release"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "*"\n', "land.gate"),
            ('[land]\nmode = "ff-after-ci"\ngate = "release-*"\n', "land.gate"),
            ('[land]\nmode = "pr"\nbump = "marketplace"\n', "外した鍵 bump"),
            ('[land]\nmode = 3\n', "land の mode"),
            ('[land]\nmode = "pr"\npr_check = false\n', "land の pr_check"),
            ('[land]\nmode = "pr"\npr_check = " "\n', "land の pr_check"),
            ('[land]\nmode = "pr"\npr_chek = "x"\n', "知らない鍵 pr_chek"),
            ('[land\n', "TOML"),
        )
        for text, key in cases:
            with self.subTest(text=text):
                problems = self.read(text)["problems"]
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(key, problems[0])
        for text in ('[land]\nmode = "ff-after-ci"\ngate = "release/*"\n', '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n'):
            with self.subTest(text=text):
                self.assertEqual(self.read(text)["problems"], [])

    def test_the_check_before_people_is_the_company_own_and_a_role_can_replace_it(self) -> None:
        base = '[land]\nmode = "pr"\n'
        both = base + 'pr_check = "a"\n[land.roles.PR]\npr_check = "b"\n'
        for text, role, want in ((base, None, None), (both, None, "a"), (both, "作業", "a"), (both, "PR", "b")):
            with self.subTest(text=text, role=role):
                self.assertEqual(self.read(text, role)["pr_check"], want)

    def test_a_shape_that_is_not_utf8_is_a_problem(self) -> None:
        path = os.path.join(self.dir, "company.toml")
        pathlib.Path(path).write_bytes(b'[land]\nmode = "\xff"\n')
        self.assertEqual(len(land.read_rules(path)["problems"]), 1)

    def test_gate_branch(self) -> None:
        self.assertEqual(land.gate_branch("release/*", "land", "feat/company-land"), "release/land")
        self.assertEqual(land.gate_branch("release/*", "取り込み", "feat/company-land"), "release/feat-company-land")


class WaitGate(unittest.TestCase):
    def test_a_red_run_of_another_workflow_on_the_same_push_is_red(self) -> None:
        # ゲートのブランチを書いたワークフローが 2 つ在ると、1 つの push で run も 2 つ起きる。前は一番新しい 1 つだけを見て、
        # もう 1 つが赤でも緑と見て入れていた
        class Gh(GhStub):
            watched: list[int] = []

            def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[Run]:
                return [{"id": 2, "status": "in_progress", "conclusion": None, "url": "u2"},
                        {"id": 1, "status": "in_progress", "conclusion": None, "url": "u1"}]

            def watch_run(self, repo: str, run_id: int, *, env: Mapping[str, str] | None = None) -> Run:
                self.watched.append(run_id)
                return {"id": run_id, "status": "completed", "conclusion": "failure" if run_id == 1 else "success", "url": f"u{run_id}"}
        gh = Gh()
        got = land.wait_gate(land.Hub("o/r", gh), "release/a", "abc")
        self.assertEqual((got["result"], got["run"]["id"], gh.watched), ("red", 1, [2, 1]))

    def test_a_run_of_another_workflow_that_shows_up_later_is_waited_for(self) -> None:
        # 2 つ目のワークフローの run は、1 つ目より数秒遅れて並びに載ることがある。最初に見えた並びだけで決めると、遅れた赤を見ずに入れる
        class Gh(GhStub):
            def __init__(self) -> None:
                self.lists: list[list[Run]] = [[{"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}],
                              [{"id": 2, "status": "in_progress", "conclusion": None, "url": "u2"},
                               {"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}]]

            def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[Run]:
                return self.lists.pop(0) if len(self.lists) > 1 else self.lists[0]

            def watch_run(self, repo: str, run_id: int, *, env: Mapping[str, str] | None = None) -> Run:
                return {"id": run_id, "status": "completed", "conclusion": "failure", "url": f"u{run_id}"}
        got = land.wait_gate(land.Hub("o/r", Gh()), "release/a", "abc")
        self.assertEqual((got["result"], got["run"]["id"]), ("red", 2))

    def test_a_workflow_whose_jobs_all_skip_is_not_red(self) -> None:
        # ゲートのブランチでは job が全部飛ぶワークフローの run は skipped で終わる。GitHub は飛んだ job を成功と数える
        class Gh(GhStub):
            def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[Run]:
                return [{"id": 2, "status": "completed", "conclusion": "skipped", "url": "u2"},
                        {"id": 1, "status": "completed", "conclusion": "success", "url": "u1"}]
        got = land.wait_gate(land.Hub("o/r", Gh()), "release/a", "abc")
        self.assertEqual((got["result"], got["run"]["id"]), ("green", 1))

    def test_only_skipped_runs_are_not_green(self) -> None:
        class Gh(GhStub):
            def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[Run]:
                return [{"id": 1, "status": "completed", "conclusion": "skipped", "url": "u1"}]
        self.assertEqual(land.wait_gate(land.Hub("o/r", Gh()), "release/a", "abc")["result"], "red")


class FailurePoints(unittest.TestCase):
    def test_run_failure_keeps_the_body_of_the_failed_log(self) -> None:
        def runner(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            if "--log-failed" in argv:
                return subprocess.CompletedProcess(argv, 0, "test\trun\t2026-10-16T00:00:00Z AssertionError: x\n", "")
            jobs = {"jobs": [{"name": "test", "conclusion": "failure", "steps": [{"name": "run", "conclusion": "failure"}]},
                             {"name": "lint", "conclusion": "success", "steps": []}]}
            return subprocess.CompletedProcess(argv, 0, json.dumps(jobs), "")
        self.assertEqual(ghx.run_failure("o/r", 1, runner=runner),
                         ["落ちた job: test（step: run）", "2026-10-16T00:00:00Z AssertionError: x"])


class WatchRun(unittest.TestCase):
    def test_a_watch_that_returns_early_is_not_read_as_red(self) -> None:
        def runner(argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            body = {"databaseId": 1, "status": "in_progress", "conclusion": "", "url": "u"}
            return subprocess.CompletedProcess(argv, 0 if "view" in argv else 1, json.dumps(body), "")
        with self.assertRaises(ghx.GhError):
            ghx.watch_run("o/r", 1, runner=runner)
