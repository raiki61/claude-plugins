"""閉じた PR の場所の片付けと、自分の番でなくなった PR の会話の閉じ方を入口から。"""

import json
import pathlib
import unittest

from . import fakegit
from .dispatch_cases import FakePorts, pr
import claudex
import catchups
import wiring
from .lifecycle_cases import LifecycleWorld, run_main, line


class LifecycleTidy(LifecycleWorld, unittest.TestCase):

    def test_closed_pr_with_an_idle_clean_session_is_closed_and_removed(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        old = self.talking_in(ports, path)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())
        self.assertEqual(self.g.local.get("feat/5"), None)
        self.assertEqual(ports.term.writes, [("prompt", old["pane_id"], "/exit", False), ("remove_worktree", path)])

    def test_closed_pr_with_a_busy_session_or_local_work_is_kept_and_named(self):
        for status, local, want in (("busy", None, "会話が作業中かローカルの作業が有るので残した"),
                                    ("idle", "commit", "会話が作業中かローカルの作業が有るので残した"),
                                    (None, "file", "ローカルの作業が有るので残した")):
            with self.subTest(status=status, local=local):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if status:
                    self.talking_in(ports, path, status=status)
                self.merged(ports, 5, path)
                if local == "commit":
                    self.g.commit(path, {}, "x")
                if local == "file":
                    pathlib.Path(path, "draft.py").write_text("x\n")
                    self.g.dirty.add(path)
                rc, out = run_main(self.cfg, ports)
                self.assertIn(f"#5 feat/5: 閉じた PR だが、{want}", out)
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_place_is_only_behind_the_pr_head_is_removed(self):
        # 2026-10-20: ローカルが origin のブランチより遅れているだけ（ローカルの先頭が PR の head の祖先）なら、ローカルの作業ではない。
        # 会話が無くても、手すきの会話が 1 つ開いていても片付け、ローカルのブランチも消す
        for talking in (False, True):
            with self.subTest(talking=talking):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if talking:
                    self.talking_in(ports, path)
                tip = self.advance("feat/5")
                ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": tip}}
                rc, out = run_main(self.cfg, ports)
                self.assertIn("#5 feat/5: 片付けた", out)
                self.assertFalse(pathlib.Path(path).exists())
                self.assertEqual(self.g.local.get("feat/5"), None)

    def test_closed_pr_whose_head_commit_is_not_in_the_clone_is_kept(self):
        # PR の head の commit がローカルに無ければ、ローカルの先頭がその祖先かを確かめられないので残す
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": "f" * 40}}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、ローカルの作業が有るので残した", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_closed_pr_whose_place_has_its_own_commit_behind_the_pr_head_is_kept(self):
        # PR の head が先に進んでいても、ローカルにしか無い commit が有れば（ローカルの先頭が PR の head の祖先でない）残す
        for talking, want in ((False, "ローカルの作業が有るので残した"), (True, "会話が作業中かローカルの作業が有るので残した")):
            with self.subTest(talking=talking):
                self.setUp()
                path = self.place(5)
                ports = FakePorts([], git=self.g)
                if talking:
                    self.talking_in(ports, path)
                tip = self.advance("feat/5")
                self.g.commit(path, {}, "mine")
                ports.branch_prs = {"feat/5": {"number": 5, "state": "MERGED", "head_sha": tip}}
                rc, out = run_main(self.cfg, ports)
                self.assertIn(f"#5 feat/5: 閉じた PR だが、{want}", out)
                self.assertTrue(pathlib.Path(path).exists())
                self.assertEqual(ports.term.writes, [])

    def test_closed_pr_with_two_conversations_is_kept(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.talking_in(ports, path)
        ports.agents = list(ports.agents) + [{"cwd": path + "/backend", "status": "idle"}]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、会話が 2 つ開いているので残した", out)
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_conversation_is_outside_herdr_is_kept(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        ports.term.open_at(path)   # herdr にはシェルだけ
        ports.agents = [{"cwd": path, "status": "idle"}]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR の会話を終えられなかったので残した", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_closed_pr_whose_conversation_is_still_listed_after_exit_is_kept(self):
        # /exit の後に会話の一覧を取り直し、その場所にまだ会話が見えれば消さない
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.talking_in(ports, path)
        ports.agents = [{k: v for k, v in x.items() if k != "pane"} for x in ports.agents]
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 会話を終えた後も、その場所に会話が見えるので残した", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_closed_pr_with_a_changed_copied_file_is_kept_and_named(self):
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("CHANGED=1\n")
        pathlib.Path(path, "node_modules").mkdir()   # 依存や生成物は捨ててよい（理由にならない）
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 閉じた PR だが、写したファイルが写し元と違うので残した: frontend/.env.local", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_ignored_dependencies_alone_do_not_keep_the_place(self):
        path = self.place(5)
        pathlib.Path(path, "frontend").mkdir()
        pathlib.Path(path, "frontend", ".env.local").write_text("SECRET=1\n")   # 写し元と同じ
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#5 feat/5: 片付けた", out)
        self.assertFalse(pathlib.Path(path).exists())

    def test_unreadable_conversations_skip_tidying_with_a_note(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path)
        calls = []

        def flaky(config_dir):
            calls.append(1)
            if len(calls) > 1:   # 1 回目（流れの始め）は読めて、片付けの時に読めない
                raise claudex.Error("claude agents --json（x）: boom")
            return []
        ports.list_sessions = flaky
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0)
        self.assertIn("片付けを飛ばした（開いている会話を読めない: claude agents --json（x）: boom）", out)
        self.assertTrue(pathlib.Path(path).exists())

    def test_branch_without_a_pr_is_never_tidied(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("feat/5", out)

    def test_other_repos_and_the_previous_versions_clones_are_never_touched(self):
        # 持ち主の注意（2026-10-15「関係ないリポジトリの Clone を巻き込まないように」）: 見るのは元の clone の linked worktree だけ。
        # 同じ置き場に在る別のリポジトリの worktree も、前の版が作った <名前>-pr-<番号> の clone も並びに入らない
        other_git, _, _ = fakegit.world()
        other = other_git.add_worktree(str(pathlib.Path(self.root, "feat-6")), "feat/6", "origin/feat/6")
        old_clone = fakegit.FakeGit(str(pathlib.Path(self.root).parent / "r-pr-6"), {}).source   # 前の版が作った clone
        ports = FakePorts([], git=fakegit.Repos(self.g, other_git))
        ports.branch_prs = {"feat/6": {"number": 6, "state": "MERGED", "head_sha": other_git.head_sha(other)}}
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(pathlib.Path(other).exists())
        self.assertTrue(pathlib.Path(old_clone).exists())
        self.assertEqual(ports.term.writes, [])
        self.assertNotIn("#6", out)

    def test_dry_run_names_what_it_would_tidy_and_removes_nothing(self):
        path = self.place(5)
        ports = FakePorts([], git=self.g)
        self.merged(ports, 5, path, "CLOSED")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#5 feat/5: 閉じた PR なので片付ける", out)
        self.assertTrue(pathlib.Path(path).exists())
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_pr_with_an_idle_clean_session_is_closed_and_the_worktree_kept(self):
        path, ports, pane = self.off_turn()
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)
        self.assertEqual(ports.term.writes, [("prompt", pane["pane_id"], "/exit", False),
                                              ("close_workspace", pane["workspace_id"])])
        self.assertTrue(pathlib.Path(path).exists())
        self.assertIn("feat/3", self.g.local)

    def test_off_turn_pr_with_a_busy_session_or_local_work_is_kept_and_named(self):
        for status, local in (("busy", None), ("idle", "commit"), ("idle", "file")):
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
                self.assertIn("#3 feat/3: 自分の番でない PR だが、会話が作業中かローカルの作業が有るので会話を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_conversations_dispatch_did_not_open_are_left_alone_and_named(self):
        # 控えが無い・一覧の回の印が無い（--pr で送った物か前の版の物）・送った後に起動した（持ち主が自分で開いた）・起動の時刻が
        # 分からない・会話が 2 つ、のどれも触らず、触らない訳を 1 行に出す（2026-10-20 に、前の版で送った会話が何も出さずに残った）
        for started, record, extra, why in ((100.0, {}, False, "送った記録が無い"),
                                            (100.0, {"at": 200.0}, False, "送った記録に一覧の回の印 via: listing が無い"),
                                            (300.0, None, False, "記録より後に起動された会話"),
                                            (None, None, False, "会話の起動の時刻が分からない"),
                                            (100.0, None, True, "同じローカルに会話が 2 つ開いている")):
            with self.subTest(started=started, record=record, extra=extra):
                self.setUp()
                path, ports, _ = self.off_turn(started=started or 100.0, record=record)
                if started is None:
                    ports.agents = [{k: v for k, v in x.items() if k != "startedAt"} for x in ports.agents]
                if record == {}:
                    self.sent({})
                if extra:
                    ports.agents = list(ports.agents) + [{"cwd": path, "status": "idle", "startedAt": 100000}]
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(ports.term.writes, [])
                self.assertIn("#3 feat/3: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（" + why, out)

    def test_off_turn_pr_whose_materials_hit_the_scan_limit_is_kept_and_named(self):
        # whose-turn の limited に入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                self.setUp()
                path, ports, _ = self.off_turn()
                ports._limited = {3}
                rc, out = run_main(self.cfg, ports, *(["--dry-run"] if dry_run else []))
                self.assertEqual(rc, 0, out)
                self.assertIn("#3 feat/3: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので会話を残した", out)
                self.assertEqual(ports.term.writes, [])

    def test_off_turn_pr_is_closed_when_only_another_pr_hit_the_scan_limit(self):
        path, ports, pane = self.off_turn()
        ports._limited = {4}
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)
        self.assertIn(("close_workspace", pane["workspace_id"]), ports.term.writes)

    def test_on_turn_pr_is_not_closed_as_off_turn(self):
        path, ports, _ = self.off_turn()
        ports._prs = [pr(3)]   # 自分の番に居る（相手の新しい返事は無い）
        rc, out = run_main(self.cfg, ports)
        self.assertTrue(line(out, 3).endswith("no_news"), out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_conversations_are_not_closed_without_the_full_list(self):
        # whose-turn を読めなければ止まり、--pr・--issue の回は一覧を読まないので、自分の番でない会話を閉じない
        path, ports, _ = self.off_turn()

        def boom(repo):
            raise catchups.prs.PrsError("whose-turn --json（o/r）が読めない: boom")
        ports.fetch_prs = boom
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 1)
        self.assertEqual(ports.term.writes, [])
        path, ports, _ = self.off_turn(n=4)
        ports.pr_info = lambda repo, n: {**pr(n), "state": "OPEN", "fork": False}
        rc, out = run_main(self.cfg, ports, "--pr", "1")
        self.assertNotIn("#4", out)
        self.assertFalse([w for w in ports.term.writes if w[0] == "close_workspace"])

    def test_dry_run_names_the_off_turn_conversation_and_closes_nothing(self):
        path, ports, _ = self.off_turn()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じる（worktree は残す）", out)
        self.assertEqual(ports.term.writes, [])

    def test_only_a_listing_send_is_marked_as_closable_later(self):
        ports = FakePorts([pr(1)], git=self.g)
        run_main(self.cfg, ports)
        ports = FakePorts([], git=self.g)
        ports.pr_info = lambda repo, n: {**pr(n), "state": "OPEN", "fork": False}
        run_main(self.cfg, ports, "--pr", "2")
        sent = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.SENT_FILE).read_text())
        self.assertEqual(sent["o/r#1"].get("via"), "listing")
        self.assertNotIn("via", sent["o/r#2"])

    def test_off_turn_stash_on_the_branch_keeps_the_conversation(self):
        # HEAD が送った時の head のままでも、そのブランチの stash はローカルの作業
        path, ports, _ = self.off_turn()
        self.g.stashes.append("On feat/3: wip")   # 書きかけのファイルを stash に入れた（git stash push -u -m wip）
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR だが、会話が作業中かローカルの作業が有るので会話を残した", out)
        self.assertEqual(ports.term.writes, [])

    def test_off_turn_branch_force_pushed_by_the_author_is_not_local_work(self):
        # 作者の force-push で、ローカルの HEAD（送った時の head）が origin に無くなった。送り直しと同じく、ローカルで積んだ commit とは見分ける
        self.advance("feat/3")
        path, ports, pane = self.off_turn()
        self.force_pushed("feat/3", self.g.head_sha(path))
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）", out)

    def test_off_turn_workspace_with_another_busy_pane_is_named(self):
        path, ports, pane = self.off_turn()
        extra = ports.term.add_pane(pane["workspace_id"], path)
        ports.term.busy.add(extra["pane_id"])
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3 feat/3: 自分の番でない PR の会話を終えたが、作業場を閉じられなかった", out)
        self.assertNotIn(("close_workspace", pane["workspace_id"]), ports.term.writes)
        self.assertTrue(pathlib.Path(path).exists())


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
