"""閉じた PR の場所と PR の部署の片付けと、自分の番でなくなった PR の部署の窓の閉じ方を入口から。"""

from __future__ import annotations

import os
import pathlib
import typing
import unittest

from taskcore.ids import SessionId
from .portstubs import swap
from . import fakegit
from .dispatch_cases import FakePorts, pr
import catchup_busy
import claudex
import config
from nodes import prs
import retire
from .lifecycle_cases import LifecycleWorld, run_main, line
from .typed import branch_pr, given, noted

if typing.TYPE_CHECKING:
    from porttypes import Session, TalkStatus

NOT_DEPT = "部署でない会話が開いているので残した（会話を閉じれば、次の回に片付ける）"
CLOSED = ("#3 部署「#3」: 自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。続きは --say '#3' で知らせるか、"
          "次の一覧の回が開き直す）")


class LifecycleTidy(LifecycleWorld):

    def test_closed_pr_with_a_conversation_that_is_not_a_department_is_kept_and_named(self) -> None:
        # 前の版が開いた役の無い会話・持ち主が自分で開いた会話・herdr の外の会話は、止めてよいかを決められないので終えない（タスク 957fdb）
        for case in ("idle", "busy", "local_commit", "two_talks", "outside_herdr"):
            with self.subTest(case):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if case == "outside_herdr":
                    ports.term.open_at(path)   # herdr にはシェルだけ
                    ports.agents = [{"cwd": path, "status": "idle"}]
                else:
                    self.talking_in(ports, path, status="busy" if case == "busy" else "idle")
                if case == "two_talks":
                    ports.agents = list(ports.agents) + [{"cwd": path + "/backend", "status": "idle"}]
                self.merged(ports, 5, path)
                if case == "local_commit":
                    self.g.commit(path, {}, "x")
                rc, out = run_main(self.cfg, ports)
                self.assertIn(f"#5 feat/5: 閉じた PR だが、{NOT_DEPT}", out)
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual((ports.term.writes, ports.stopped), ([], ()))

    def test_closed_pr_without_a_conversation_is_removed_unless_it_has_local_work(self) -> None:
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())
        self.assertEqual(self.g.local.get("feat/5"), None)
        self.assertEqual(ports.term.writes, [("remove_worktree", path)])
        self.setUp()
        path = self.place(5)
        pathlib.Path(path, "draft.py").write_text("x\n")
        self.g.dirty.add(path)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、ローカルの作業が有るので残した", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_place_is_only_behind_the_pr_head_is_removed(self) -> None:
        # 2026-10-20: ローカルが origin のブランチより遅れているだけ（ローカルの先頭が PR の head の祖先）なら、ローカルの作業ではない。
        # 片付け、ローカルのブランチも消す
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        tip = self.advance("feat/5")
        ports.branch_prs = {"feat/5": branch_pr(5, "MERGED", tip)}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())
        self.assertEqual(self.g.local.get("feat/5"), None)

    def test_closed_pr_whose_head_commit_is_not_in_the_clone_is_kept(self) -> None:
        # PR の head の commit がローカルに無ければ、ローカルの先頭がその祖先かを確かめられないので残す
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        ports.branch_prs = {"feat/5": branch_pr(5, "MERGED", "f" * 40)}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、ローカルの作業が有るので残した", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_closed_pr_whose_place_has_its_own_commit_behind_the_pr_head_is_kept(self) -> None:
        # PR の head が先に進んでいても、ローカルにしか無い commit が有れば（ローカルの先頭が PR の head の祖先でない）残す
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        tip = self.advance("feat/5")
        self.g.commit(path, {}, "mine")
        ports.branch_prs = {"feat/5": branch_pr(5, "MERGED", tip)}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、ローカルの作業が有るので残した", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_with_a_changed_copied_file_is_kept_and_named(self) -> None:
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("CHANGED=1\n")
        pathlib.Path(path, "node_modules").mkdir()   # 依存や生成物は捨ててよい（理由にならない）
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、写したファイルが写し元と違うので残した: frontend/.env.local", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_ignored_dependencies_alone_do_not_keep_the_place(self) -> None:
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("SECRET=1\n")   # 写し元と同じ
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())

    def test_unreadable_conversations_skip_tidying_with_a_note(self) -> None:
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        calls = []

        def flaky(config_dir: str | None, include_done: bool = False) -> list[Session]:
            calls.append(1)
            if len(calls) > 1:   # 1 回目（流れの始め）は読めて、片付けの時に読めない
                raise claudex.Error("claude agents --json（x）: boom")
            return []
        ports.list_sessions = flaky
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0)
        self.assertIn("片付けを飛ばした（開いている会話を読めない: claude agents --json（x）: boom）", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_branch_without_a_pr_is_never_tidied(self) -> None:
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("feat/5", out)

    def test_other_repos_and_the_previous_versions_clones_are_never_touched(self) -> None:
        # 持ち主の注意（2026-10-15「関係ないリポジトリの Clone を巻き込まないように」）: 見るのは元の clone の linked worktree だけ。
        # 同じ置き場に在る別のリポジトリの worktree も、前の版が作った <名前>-pr-<番号> の clone も並びに入らない
        other_git, _, _ = fakegit.world()
        other = other_git.add_worktree(str(pathlib.Path(self.root, "feat-6")), "feat/6", "origin/feat/6")
        old_clone = fakegit.FakeGit(str(pathlib.Path(self.root).parent / "r-pr-6"), {}).source   # 前の版が作った clone
        ports = FakePorts([], git=fakegit.Repos(self.g, other_git))
        ports.branch_prs = {"feat/6": branch_pr(6, "MERGED", other_git.head_sha(other))}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(other).exists())
        self.assertTrue(pathlib.Path(old_clone).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("#6", out)

    def test_closed_pr_department_is_folded_like_retire(self) -> None:
        # PR が閉じた・マージされた PR の部署は、--retire と同じ手で「<会社のフォルダ名>/#<番号>」宛てに畳む（会話を止め、作業場を消す）
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                self.pr_department(ports, path, 5)
                ports.term.screen = self.BOX   # 窓の入力フィールドは空（見えない・打ちかけの字が在る窓の部署は畳まない）
                self.merged(ports, 5, path, state)
                asked: list[str] = []
                with swap(retire, "retire", retire.retire)(lambda a, *rest: noted(asked, a.retire, 0)):
                    rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                self.assertEqual(asked, [f"{os.path.basename(self.src)}/#5"])
                self.assertIn("#5 部署「#5」: 閉じた PR なので、部署を畳んだ", out)
                self.assertNotIn("#5 feat/5", out)   # 部署でない場所の片付けには並べない

    def test_closed_pr_department_with_work_left_is_kept_and_named(self) -> None:
        company = os.path.basename(self.src)
        for case, why in (("busy", "会話が作業中か回答待ち"), ("dirty", "未コミットの変更が有る"),
                          ("typing", "入力フィールド"), ("other", "部署の会話のほかの会話"),
                          ("no_ids", "部署の会話のほかの会話（?）")):   # 属性にも会話にも id が無ければ、部署の会話と言い切れない
            with self.subTest(case):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                self.pr_department(ports, path, 5, status="busy" if case == "busy" else "idle")
                ports.term.screen = self.BOX
                if case == "dirty":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                if case == "typing":
                    ports.term.screen = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
                if case == "other":
                    ports.agents = list(ports.agents) + [{"sessionId": SessionId("s-other"), "cwd": path, "status": "idle"}]
                if case == "no_ids":
                    self.mark_pr(path, 5)
                    ports.agents = [{"cwd": path, "status": "idle"}]
                self.merged(ports, 5, path)
                with swap(retire, "retire", retire.retire)(lambda *a: self.fail("畳まない")):
                    rc, out = run_main(self.cfg, ports)
                [got] = [x for x in out.splitlines() if "--retire" in x]
                self.assertIn(why, got)
                self.assertIn(f"--retire '{company}/#5'", got)
                self.assertTrue(pathlib.Path(path).exists())

    def test_dry_run_names_the_department_it_would_fold(self) -> None:
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.pr_department(ports, path, 5)
        ports.term.screen = self.BOX
        self.merged(ports, 5, path)
        with swap(retire, "retire", retire.retire)(lambda *a: self.fail("--dry-run では畳まない")):
            rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#5 部署「#5」: 閉じた PR なので、部署を畳む（--retire と同じ手）", out)
        self.assertEqual(ports.term.writes, [])

    def test_dry_run_names_what_it_would_tidy_and_removes_nothing(self) -> None:
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path, "CLOSED")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#5 feat/5: 閉じた PR なので片付ける", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_pr_department_with_an_idle_clean_conversation_gets_its_window_closed(self) -> None:
        # 窓の attach を閉じて作業場を閉じるだけで、会話は止めず、worktree も残す（持ち主「部署も同じ扱いにして」）。前の版のように /exit は打たない
        for via in ("listing", "open_only", None):
            with self.subTest(via=via):
                self.setUp()
                path, ports, pane = self.off_turn(via=via)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                self.assertIn(CLOSED, out)
                self.assertEqual(ports.term.writes, [("send_keys", pane["pane_id"], "ctrl+z"),
                                                      ("close_workspace", pane["workspace_id"])])
                self.assertEqual(ports.stopped, ())
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual(self.g.worktree_attrs(path)["session"], "s-pr3")

    def test_off_turn_pr_with_a_busy_session_or_local_work_is_kept_and_named(self) -> None:
        cases: tuple[tuple[TalkStatus, str | None], ...] = (("busy", None), ("idle", "commit"), ("idle", "file"))
        for status, local in cases:
            with self.subTest(status=status, local=local):
                self.setUp()
                path, ports, _ = self.off_turn()
                ports.agents = [{**x, "status": status} for x in ports.agents]
                if local == "commit":
                    self.g.commit(path, {}, "x")
                if local == "file":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                rc, out = run_main(self.cfg, ports)
                self.assertIn("#3 部署「#3」: 自分の番でない PR だが、", out)
                self.assertIn("ので窓を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_place_that_is_not_a_department_is_left_alone(self) -> None:
        # 役の無い場所（前の版が開いた会話の作業場など）は、自分の番でなくても触らない（閉じた PR になれば片付けが名指す）
        path = self.place(3)
        ports = FakePorts([], git=self.g)
        self.talking_in(ports, path)
        ports.branch_prs = {"feat/3": branch_pr(3, "OPEN", self.g.head_sha(path))}
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("#3", out)

    def test_off_turn_pr_whose_materials_hit_the_scan_limit_is_kept_and_named(self) -> None:
        # whose-turn の limited に入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                self.setUp()
                path, ports, _ = self.off_turn()
                ports._limited = {3}
                rc, out = run_main(self.cfg, ports, *(["--dry-run"] if dry_run else []))
                self.assertEqual(rc, 0, out)
                self.assertIn("#3 部署「#3」: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので窓を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_pr_is_closed_when_only_another_pr_hit_the_scan_limit(self) -> None:
        path, ports, pane = self.off_turn()
        ports._limited = {4}
        rc, out = run_main(self.cfg, ports)
        self.assertIn(CLOSED, out)
        self.assertIn(("close_workspace", pane["workspace_id"]), ports.term.writes)

    def test_on_turn_pr_is_not_closed_as_off_turn(self) -> None:
        path, ports, _ = self.off_turn()
        ports._prs = [pr(3)]   # 自分の番に居る（相手の新しい返事は無い）
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 3).endswith("no_news"), out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_conversations_are_not_closed_without_the_full_list(self) -> None:
        # whose-turn を読めなければ止まり、--pr・--issue の回は一覧を読まないので、自分の番でない会話を閉じない
        path, ports, _ = self.off_turn()

        def boom(repo: config.Repo) -> typing.NoReturn:
            raise prs.PrsError("whose-turn --json（o/r）が読めない: boom")
        ports.fetch_prs = boom
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 1)
        self.assertEqual(ports.term.writes, [])
        path, ports, _ = self.off_turn(n=4)
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertNotIn("#4", out)
        self.assertFalse([w for w in ports.term.writes if w[0] == "close_workspace"])

    def test_dry_run_names_the_off_turn_conversation_and_closes_nothing(self) -> None:
        path, ports, _ = self.off_turn()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3 部署「#3」: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）", out)
        self.assertEqual(ports.term.writes, [])

    def test_only_a_listing_send_is_marked_in_the_departments_record(self) -> None:
        ports = FakePorts([pr(1)], git=self.g)
        run_main(self.cfg, ports)
        ports = FakePorts([], git=self.g)
        run_main(self.cfg, ports, "--pr", "2")
        places = {w["branch"]: w["path"] for w in self.linked(ports)}
        self.assertTrue(self.sent_record(places["feat/1"])["listed"])
        self.assertFalse(self.sent_record(places["feat/2"])["listed"])
        self.assertIsNotNone(self.sent_record(places["feat/2"])["at"])

    def test_off_turn_stash_on_the_branch_keeps_the_conversation(self) -> None:
        # HEAD が送った時の head のままでも、そのブランチの stash はローカルの作業
        path, ports, _ = self.off_turn()
        self.g.stashes.append("On feat/3: wip")   # 書きかけのファイルを stash に入れた（git stash push -u -m wip）
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 部署「#3」: 自分の番でない PR だが、ローカルにしか無い commit か stash が有るので窓を残した", out)
        self.assertEqual(ports.term.writes, [])

    def test_a_stash_on_a_detached_head_is_local_work(self) -> None:
        # HEAD が送った時の commit のままブランチを離れた作業場でも、その上で作った stash はローカルの作業
        path, ports, _ = self.off_turn()
        place = os.path.realpath(path)
        self.g.detached[place] = given(self.g.head_sha(path))
        self.g.heads[place] = None
        self.assertIsNone(catchup_busy.busy(ports, path, []))
        self.g.stashes.append("WIP on (no branch): 1234567 y")
        self.assertEqual(catchup_busy.busy(ports, path, []), "ローカルにしか無い commit か stash が有る")

    def test_off_turn_branch_force_pushed_by_the_author_is_not_local_work(self) -> None:
        # 作者の force-push で、ローカルの HEAD（送った時の head）が origin に無くなった。送り直しと同じく、ローカルで積んだ commit とは見分ける
        self.advance("feat/3")
        path, ports, pane = self.off_turn()
        self.force_pushed("feat/3", given(self.g.head_sha(path)))
        rc, out = run_main(self.cfg, ports)
        self.assertIn(CLOSED, out)

    def test_off_turn_workspace_with_another_busy_pane_is_named(self) -> None:
        path, ports, pane = self.off_turn()
        extra = ports.term.add_pane(pane["workspace_id"], path)
        ports.term.busy.add(extra["pane_id"])
        rc, out = run_main(self.cfg, ports)
        self.assertIn(f"#3 部署「#3」: 自分の番でない PR だが、窓のペイン {extra['pane_id']} の前で attach の画面でない物が動いているので残した", out)
        self.assertNotIn(("close_workspace", pane["workspace_id"]), ports.term.writes)
        self.assertTrue(pathlib.Path(path).exists())


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
