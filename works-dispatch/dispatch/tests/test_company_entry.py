"""会社の形（会社の形の設計 4.2・4.4・9.1）のうち、入口（dispatch.py の --tree・--sync・--clean などの会社の形の呼び出し。Entry）の試験。git（tests/fakegit.py）・herdr・claude は偽物。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import typing
import unittest
from unittest import mock
from taskcore.ids import JobId, SessionId
from . import DISPATCH  # noqa: F401
from . import fakegit, schemacheck
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, run_main
import shapes
import claudex
import herdr as real_herdr
import askflow
import shape_hook
from nodes import provision
from . import scratch
from .company_cases import CompanyHerdr

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from porttypes import Pane, Session


class Entry(unittest.TestCase):
    """入口の --tree・--json・--sync。dispatch の設定のアカウントの会話の一覧も偽物で渡す。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.wire(self, self.g, shape_hook, askflow)
        self.src = gitx_source(self.cfg)
        self.place = self.g.add_worktree(str(pathlib.Path(self.root) / "dept"), "dept/a", "origin/main")
        provision.mark(self.place, self.src, {"role": "調べ役", "account": "a1", "name": "調べ", "session": "s-a"}, self.g)
        self.ports = FakePorts([], git=self.g)
        self.ports.term = CompanyHerdr(self.src, self.g)
        self.ports.term.open_at(self.src)
        self.pane = self.ports.term.open_at(self.place, agent="claude")["pane_id"]
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"id": JobId("a"), "sessionId": SessionId("s-a"), "name": "調べ", "cwd": self.place, "kind": "background", "state": "working"}]

    def main(self, *argv: str) -> tuple[int | None, str]:
        return run_main(["--config", self.cfg, *argv], self.ports)

    def test_a_missing_outside_command_stops_the_run_with_one_line(self) -> None:
        # 会話の一覧（claude）か端末の一覧（herdr）を読むコマンドは、そのコマンドが PATH に無ければ、名前を 1 行で言って失敗で終わり、何も書かない
        def sessions(config_dir: str | None, include_done: bool = False) -> list[Session]:
            return claudex.sessions(config_dir, include_done=include_done)
        gone: tuple[tuple[str, object, str, object], ...] = (("herdr", self.ports.term, "panes", real_herdr.panes),
                                                             ("claude", self.ports, "list_sessions", sessions))
        self.ports._cwd = self.src   # --desk は打った場所をここから、--ask は os.getcwd() から読む
        before = self.g.worktree_attrs(self.src)
        for command, port, name, real in gone:
            for argv in (["--tree"], ["--sync"], ["--ask", "調べ", "--text", "x", "--dry-run"], ["--desk", "窓口"]):
                err = io.StringIO()
                with self.subTest(command=command, argv=argv), mock.patch.object(port, name, real), contextlib.chdir(self.src), \
                        mock.patch.dict(os.environ, {"PATH": scratch()}), contextlib.redirect_stderr(err):
                    rc, out = self.main(*argv)
                    said = (out + err.getvalue()).strip().splitlines()
                    self.assertEqual((rc, len(said)), (1, 1), said)
                    self.assertIn(f"コマンド {command} が PATH に見つからない", said[0])
                    self.assertEqual(self.g.worktree_attrs(self.src), before)

    def test_sync_copies_the_roles_fresh_to_every_department(self) -> None:
        # 会社の形の役の fresh を変えたら、--sync 1 回で今いる部署の属性 company.fresh と herdr の表示に行き渡る（--ask・
        # --reorg --role を待たない。ノートの手入れの結果報告で見つかった）
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\n', encoding="utf-8")
        rc, out = self.main("--sync", "--dry-run")
        self.assertIn("company.fresh - → true（役 調べ役 の context を写す）", out)
        self.assertIn("印 always · new", out)   # 席の見え方は作業場の印に出す
        self.assertIn("表示名 調べ役  ", out)   # ペインの表示名は役だけ
        self.assertNotIn("fresh", self.g.worktree_attrs(self.place), "--dry-run が書いた")
        rc, out = self.main("--sync")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)["fresh"], "true")
        shape.write_text('[[roles]]\nname = "調べ役"\nlifetime = "always"\n', encoding="utf-8")   # 引き継ぎに戻す
        rc, out = self.main("--sync")
        self.assertIn("company.fresh true → （消す）", out)
        self.assertNotIn("fresh", self.g.worktree_attrs(self.place))

    def test_sync_writes_the_gh_user_to_pr_places_the_head_office_and_departments(self) -> None:
        # PR を開く回と --desk が gh のアカウントを書く前の版で開いた場所は、抜けたまま残る。--sync 1 回で設定の [[repos]] の gh_user を
        # 書く（2026-11-05、example-app の 10 か所を手で書いた。タスク 4a8deb）。本社の属性の写し（id の無い前の版）は消してから書く
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('gh_user = "me-at-work"\n')
        pr_place = self.g.add_worktree(str(pathlib.Path(self.root) / "pr"), "feat/1", "origin/main")
        copy = self.g.add_worktree(str(pathlib.Path(self.root) / "copy"), "feat/2", "origin/main")
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口"}, self.g)
        for k, v in {"role": "窓口", "name": "窓口"}.items():   # id を書く前の版の本社から写った属性
            self.g.set_worktree_attr(copy, k, v)
        for place in (self.src, copy):   # この版の知らない名前の属性も、本社と同じ値なら写し
            self.g.set_worktree_attr(place, "unknown-here", "1")
        provision.mark(pr_place, self.src, {"opened": "pr"}, self.g)   # 前の版が PR を開いた場所の印
        self.ports.term.open_at(pr_place, agent="claude")
        self.ports.term.open_at(copy, agent="claude")
        rc, out = self.main("--sync", "--dry-run")
        self.assertIn("company.gh-user - → me-at-work（会話の gh のアカウント）", out)
        self.assertNotIn("gh-user", self.g.worktree_attrs(pr_place), "--dry-run が書いた")
        rc, out = self.main("--sync")
        self.assertEqual(rc, 0, out)
        for place in (self.src, self.place, pr_place):
            self.assertEqual(self.g.worktree_attrs(place)["gh-user"], "me-at-work", place)
        self.assertEqual(self.g.worktree_attrs(copy, copies=True), {"gh-user": "me-at-work"})
        self.assertIn("本社から写った属性 company.role, company.name, company.unknown-here を消す", out)
        self.assertEqual(self.g.worktree_attrs(self.src)["role"], "窓口")
        rc, out = self.main("--sync")   # 揃った後は書かない
        self.assertNotIn("company.gh-user", out)

    def test_sync_drops_the_copied_attributes_in_the_run_that_renames_the_role_of_the_head_office(self) -> None:
        # 本社の役の名前も同じ回で書き換わる。写しかどうかは、書き換える前の本社の属性と比べる
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('gh_user = "me-at-work"\n')
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "受付"\nformer_names = ["窓口"]\n[[roles]]\nname = "調べ役"\n', encoding="utf-8")
        copy = self.g.add_worktree(str(pathlib.Path(self.root) / "copy"), "feat/2", "origin/main")
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口"}, self.g)
        for k, v in {"role": "窓口", "name": "窓口"}.items():   # id を書く前の版の本社から写った属性
            self.g.set_worktree_attr(copy, k, v)
        rc, out = self.main("--sync")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["role"], "受付")
        self.assertEqual(self.g.worktree_attrs(copy, copies=True), {"gh-user": "me-at-work"})

    def test_sync_renames_a_former_role_name_to_the_current_one(self) -> None:
        # 会社の形で役の名前を替え、前の名前を former_names に書けば、--sync が前の名前を持つ場所の属性を今の名前に書き直す
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "調べもの"\nformer_names = ["調べ役"]\n', encoding="utf-8")
        rc, out = self.main("--sync")
        self.assertEqual(rc, 0, out)
        self.assertIn("company.role 調べ役 → 調べもの（役の前の名前を今の名前に）", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["role"], "調べもの")
        self.assertIn("表示名 調べもの  ", out)

    def test_tree_prints_the_company_and_its_departments(self) -> None:
        rc, out = self.main("--tree")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"{os.path.basename(self.src)}  {self.src}  （会社の情報なし）", out)
        self.assertIn("  本社 main  会話なし", out)
        self.assertIn("  └ dept/a  作業中  会話 調べ  役 調べ役（per-ask）  アカウント a1  依頼元 -  窓 あり", out)

    def test_tree_json_matches_the_schema(self) -> None:
        rc, out = self.main("--tree", "--json")
        self.assertEqual(rc, 0, out)
        got = json.loads(out)
        self.assertEqual(schemacheck.check(got, schemacheck.schema("tree")), [])
        self.assertEqual(got["companies"][0]["departments"][1]["attrs"]["session"], "s-a")

    def test_tree_works_without_a_config(self) -> None:
        rc, out = run_main(["--config", str(pathlib.Path(self.root).parent / "none.toml"), "--tree"], self.ports)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("設定を読めない", out)
        self.assertIn("dept/a", out)

    def test_sync_tags_the_department_pane_and_dry_run_writes_nothing(self) -> None:
        rc, out = self.main("--sync", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ports.term.writes, [])
        self.assertIn(f"ペイン {self.pane}: 名前 調べ  表示名 調べ役  題名 調べ  札 role=調べ役、account=a1", out)
        ws = next(p["workspace_id"] for p in self.ports.term.panes() if p["pane_id"] == self.pane)
        self.assertIn(f"作業場 {ws}: 名前 調べ  印 per-ask", out)
        rc, out = self.main("--sync")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ports.term.writes, [
            ("rename_workspace", ws, "調べ"),
            ("report_workspace_metadata", ws, {"kind": "per-ask", "seat": "per-ask"}, []),
            ("rename_pane", self.pane, "調べ"),
            ("report_pane_metadata", self.pane, "調べ役", "調べ", {"role": "調べ役", "account": "a1"}, ["boss"])])

    def test_flags_go_together(self) -> None:
        for argv in (["--tree", "--sync"], ["--json"], ["--sync", "--json"], ["--tree", "--dry-run"]):
            with self.subTest(argv=argv):
                rc, out = self.main(*argv)
                self.assertEqual(rc, 2, out)

    def test_herdr_that_cannot_be_read_stops_with_one_line(self) -> None:
        def broken() -> list[Pane]:
            raise real_herdr.Error(["herdr", "pane", "list"], "no socket")
        self.ports.term.panes = broken
        rc, out = self.main("--tree")
        self.assertEqual(rc, 1)
        self.assertIn("止めた: herdr を読めない", out)

    def hook(self, sync_: Callable[[str | None, str], tuple[list[str], int]] | None = None) -> tuple[bool, list[str]]:
        env = {"WORKS_DISPATCH_CONFIG": self.cfg}
        return shape_hook.run({"cwd": self.place}, env,
                              sync_ or (lambda config_path, root: shapes.sync_companies(self.cfg, self.ports, only=root)))

    def test_shape_hook_syncs_the_company_once_per_change_of_the_shape(self) -> None:
        # 会社の形を替えたら、どの会話のターンの終わりでも、その会社の部署の属性と herdr の表示が揃う（手で --sync を打たない。
        # my_notes で役の名前を替えたとき、表示の替え残しを持ち主が herdr の上で見つけた）
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "調べ役"\n', encoding="utf-8")
        self.assertEqual(self.hook(), (True, []))   # 控えが無ければ 1 度揃える
        self.assertTrue(pathlib.Path(shape_hook.mark_path(os.path.join(self.src, ".git"))).is_file())
        self.ports.term.writes.clear()
        self.assertEqual(self.hook(), (False, []))   # 替わっていなければ何もしない
        self.assertEqual(self.ports.term.writes, [])
        shape.write_text('[[roles]]\nname = "調べもの"\nformer_names = ["調べ役"]\nlifetime = "always"\ncontext = "new"\n', encoding="utf-8")
        self.assertEqual(self.hook(), (True, []))
        self.assertEqual(self.g.worktree_attrs(self.place)["role"], "調べもの")
        self.assertEqual(self.g.worktree_attrs(self.place)["fresh"], "true")
        self.assertIn(("report_pane_metadata", self.pane, "調べもの", "調べ", {"role": "調べもの", "account": "a1"}, ["boss"]),
                      self.ports.term.writes)

    def test_shape_hook_retries_until_everything_is_tagged(self) -> None:
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "調べ役"\n', encoding="utf-8")
        called: list[str] = []

        def failing(config_path: str | None, root: str) -> tuple[list[str], int]:
            called.append(root)
            return ["ペイン w1-1: …  failed（pane_not_found）"], 1
        self.assertEqual(self.hook(failing), (True, ["ペイン w1-1: …  failed（pane_not_found）"]))
        self.assertEqual(self.hook(failing)[0], True)   # 控えを書かないので、次のターンの終わりにもう一度揃える
        self.assertEqual(len(called), 2)

    def test_shape_hook_does_nothing_without_a_shape_or_outside_git(self) -> None:
        def never(config_path: str | None, root: str) -> tuple[list[str], int]:
            raise AssertionError("揃え直した")
        self.assertEqual(self.hook(never), (False, []))   # 会社の形の無いリポジトリ
        self.assertEqual(shape_hook.run({"cwd": scratch()}, {}, never), (False, []))

    def test_sync_of_one_company_leaves_the_others(self) -> None:
        lines, rc = shapes.sync_companies(self.cfg, self.ports, only=scratch())
        self.assertEqual((rc, lines), (0, ["付け直す部署は無い（属性を持つ部署が無い）"]))
        self.assertEqual(self.ports.term.writes, [])

    def test_plugin_declares_the_shape_hook_in_the_background_at_stop(self) -> None:
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        [h] = [h for grp in hooks["Stop"] for h in grp["hooks"] if "shape_hook.py" in h["command"]]
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/dispatch/shape_hook.py"', h["command"])
        self.assertTrue(h.get("async"))   # ターンの終わりを待たせない


if __name__ == "__main__":
    unittest.main()
