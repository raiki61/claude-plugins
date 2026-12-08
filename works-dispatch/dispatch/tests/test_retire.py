"""終わりの印（--done。endings.finish_here）と、畳む部署を止めて畳む --retire（retire.py）と、結果報告し終えた部署がターンを終えて残る訳
（endings.leftover・stop_after）。git（tests/fakegit.py）・gh・herdr・claude は偽物で回す。"""

import io
import json
import os
import sys
import tempfile
import unittest

from unittest import mock

from .worlds import FlowWorld
import dispatch
import deptstart
import claudex_talk
import cleans
import ghx
import gitx
import stops
import says
import endings
import retire
import wakenames
import wakequeue
from nodes import deliver, provision
from . import rmtree, scratch


class RetireWorld(FlowWorld):
    """--retire・--done の場（試験でない mixin。Retire・RetireStaleMain・FoldFromListing が継ぐ）。場の作りは --ask・--deliver の試験と同じ
    tests/worlds.py の FlowWorld に、止められる会話を足す。部署「調べ」は origin/main から切った畳む部署。"""

    DEPT = "調べ"   # 場の部署の名前（一覧の行を引くのに使う）

    def setUp(self):
        super().setUp()
        self.state, self.pid = "working", 4242   # 動く処理の有る会話は、一覧に処理の番号（pid）が有る
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"id": "d", "sessionId": "s-dept", "name": "調べ", "cwd": self.place, "kind": "background", "state": self.state,
             **({"pid": self.pid} if self.pid else {})}]
        self.stopped = []

        def stop(cdir, job):
            self.stopped.append(job)
            self.state = "stopped"
            return True, ""
        self.ports.stop_session = stop
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys = h.send_keys

        def keys(pane, *k):   # attach の画面は Ctrl+Z と Esc でシェルに戻る
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)
        h.send_keys = keys
        self.removed = []
        for name, fake in (("remove_session", lambda cdir, sid, **kw: self.removed.append(sid) or (True, "removed")),
                           ("job_tmp", lambda cdir, sid, env=None: "/nowhere")):
            patcher = mock.patch.object(retire.chat, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def retired(self):
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "retired"]

    def clean_row(self):
        """--clean の一覧の部署「調べ」の 1 行（無ければ空の字）。"""
        rc, out = self.main(self.src, "--clean")
        head = f"部署 {self.DEPT} "
        return next((x for x in out.splitlines() if x.startswith(head)), "")

    def kind(self):
        """endings.leftover の種類（結果報告し終えた部署が残る訳。None なら残る訳が無い）。"""
        got = endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh)
        return got and got[0]

    def squash_into_another_branch(self):
        """積み重ねた PR が squash でほかのブランチ（feat/x）に入り、head のブランチも手元の控えも消えた形（2026-11-01、guided-resolver の
        #2280。タスク番号 bc8c0b）。部署の先頭はどのブランチの祖先にもならず、GitHub だけが PR #2280 のマージ先を知っている。先頭を返す。"""
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        self.g.origin["feat/x"] = self.g._new(self.g.origin["main"], {}, "squashed")   # squash の commit は部署の先頭を持たない
        del self.g.origin["dept/a"], self.g.tracking["dept/a"]
        self.g.url = "https://github.com/o/r.git"
        self.ports.gh.merged_into[head] = [(2280, "feat/x")]
        return head


class Retire(RetireWorld, unittest.TestCase):
    def test_done_refuses_until_the_department_has_delivered_and_landed(self):
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("結果報告していないタスク", out)
        provision.mark(self.place, self.src, {"delivered": "q1"}, self.g)
        self.g.dirty.add(self.place)   # 書きかけのファイル
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("未コミットの変更", out)
        self.g.dirty.discard(self.place)
        self.g.commit(self.place, {"note.txt": ""}, "note")
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("手元にしか無い commit", out)
        self.g.push(self.place, "HEAD", "dept/a")
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("メインブランチ", out)
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))
        self.g.push(self.place, "HEAD", "main")
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.FINISHED], "s-dept")

    def test_done_refuses_while_an_ask_this_department_made_has_no_answer(self):
        # 業務改革が社長室に問いを回して答えを待つ間に畳むと、答えを受ける会話が居ない（813bb8 の見直しの指摘）
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "社長室"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)
        deliver.log(self.inbox, {"kind": "deliver", "id": "d1", "ask": "c1", "status": "sent"})
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_counts_an_ask_made_from_a_folder_under_the_workspace(self):
        # タスクの行の場所は --ask を打った所。作業場の下のフォルダ（cd works-dispatch など）から出したタスクも、回答待ちに数える
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}, "to": {"company": "co", "name": "点検"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)

    def test_done_passes_when_the_unanswered_ask_is_a_holder_of_the_delivery(self):
        # 測りのタスクを未解決の質問の担当者に書いて結果報告した部署は、返事を待たずに畳める（--todo がその番号で追う。タスク番号 20261020-054702-182900）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "業務改革"}})
        deliver.log(self.inbox, {"kind": "ask", "id": "c2", "status": "queued", "at": 2,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d0", "ask": "q0", "status": "sent", "at": 3,   # 順番待ちから受けた前のタスクの結果報告も数える
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}, "holders": [{"holder": "c1", "ask": "c1"}]})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d1", "ask": "q1", "status": "failed", "at": 4,   # 届かなかった結果報告は数えない
                                 "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c2", "ask": "c2"}]})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d9", "ask": "x1", "status": "sent", "at": 4,   # ほかの部署の結果報告は数えない
                                 "from": {"name": "見直し", "place": self.place}, "holders": [{"holder": "c2", "ask": "c2"}]})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c2）", out)
        self.assertEqual(endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh), ("waiting", ["c2"]))
        deliver.log(self.inbox, {"kind": "deliver", "id": "d2", "ask": "q1", "status": "sent", "at": 5,   # --again で c2 も担当者にした
                                 "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c2", "ask": "c2"}]})
        self.assertEqual(endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh)[0], "finish")
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_counts_holders_of_a_delivery_returned_to_another_company(self):
        # ほかの会社から受けた前のタスクの結果報告の行は、その会社の受信箱にだけ在る。待ち受けが渡した行（handed）からその受信箱をたどり、
        # 担当者に書いたタスクを返事待ちに数えない（2026-12-06、部署「仕組み」が my_notes へ返した 3d08a5 の担当者 5e268b で断られた。タスク番号 10c396）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        other = os.path.join(self.root, "other", ".git", "company", "inbox")
        os.makedirs(other)
        deliver.log(self.inbox, {"kind": "ask", "id": "q0", "status": "queued", "at": 1, "file": os.path.join(other, "q0-ask.md"),
                                 "to": {"name": "調べ"}})
        deliver.log(self.inbox, {"id": "q0", "kind": "handed", "at": 2, "place": self.place})
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 3,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "見渡し"}})
        deliver.log(self.inbox, {"kind": "ask", "id": "x0", "status": "queued", "at": 4,   # この部署が受けていないタスクの依頼元の受信箱は見ない
                                 "file": os.path.join(self.root, "stray", ".git", "company", "inbox", "x0-ask.md"), "to": {"name": "見直し"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)
        deliver.log(other, {"kind": "deliver", "id": "d0", "ask": "q0", "status": "sent", "at": 5,
                            "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c1", "ask": "c1"}]})
        self.assertEqual(endings.received_inboxes(deliver.records(self.inbox), self.place), [other])
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_passes_a_department_without_commits_and_refuses_desks_and_residents(self):
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)   # commit の無い部署はメインブランチに入っているとみなす
        self.assertEqual(self.main(self.src, "--done")[0], 2)   # 部署でない所
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk"}, self.g)
        rc, out = self.main(self.src, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("窓口は畳まない", out)
        provision.mark(self.place, self.src, {"lifecycle": "persistent", wakenames.FINISHED: None}, self.g)
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("always の部署は畳まない", out)

    def test_retire_stops_the_talk_then_removes_the_room_like_clean(self):
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("を畳んだ", out)
        self.assertEqual(self.stopped, ["d"])   # 一覧の短い id で止める
        self.assertIn(("send_keys", self.window, "ctrl+z"), self.ports.term.writes)   # 止める前に attach の画面をシェルに戻す
        self.assertEqual(self.removed, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["done"])

    def test_retire_stops_nothing_while_work_would_be_lost_and_says_why_in_clean(self):
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("手元にしか無い commit", out)
        self.assertEqual((self.stopped, self.removed), ([], []))
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["kept"])
        self.assertIn("手元にしか無い commit", self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])

    def test_retire_folds_an_unpushed_department_whose_head_a_backup_branch_holds(self):
        # PR の無い試作の部署の commit を push せず、持ち主が手元に控えのブランチを作ってから --retire を打った（2026-11-01、
        # guided-resolver の policy-bot-ci。タスク番号 bc8c0b・d70b23）。控えが先頭を持てば、部署のブランチだけを消して畳む
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "x")
        self.g.stashes.append("WIP on dept/a: 1234567 y")
        rc, out = self.main(self.src, "--retire", "調べ")   # 部署のブランチの stash は控えのブランチに残らない
        self.assertEqual(rc, 2, out)
        self.assertEqual((self.stopped, self.retired()[-1]["status"]), ([], "kept"))
        self.assertIn(cleans.DEPT_REASONS["unpushed"], self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])
        self.g.stashes.clear()
        self.g.local["backup/dept-a"] = head
        row = self.clean_row()   # 一覧は今までどおり残す（控えを作ったと決めた人が --retire で畳む）
        self.assertIn(cleans.DEPT_REASONS["unpushed"], row)
        self.assertNotIn("消せる", row)
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        done = self.retired()[-1]
        self.assertEqual(done["status"], "done", out)
        for got in (out, done["detail"]):   # 先頭の sha と、先頭を持つ控えのブランチと、消した部署のブランチを出す
            self.assertIn(head[:9], got)
            self.assertIn("backup/dept-a", got)
            self.assertIn("dept/a", got)
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertNotIn("dept/a", self.g.local)
        self.assertEqual(self.g.local["backup/dept-a"], head)

    def test_retire_keeps_a_department_when_the_backup_branch_goes_while_the_talk_stops(self):
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.local["backup/dept-a"] = self.g.commit(self.place, {}, "x")
        real = self.ports.stop_session

        def stop(cdir, job):
            del self.g.local["backup/dept-a"]   # 止める間に控えを消された
            return real(cdir, job)
        self.ports.stop_session = stop
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("会話を止めたが、手元にしか無い commit", out)
        self.assertTrue(os.path.exists(self.place))

    def test_retire_refuses_an_open_ask(self):
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("結果報告していないタスク", out)
        self.assertEqual(self.stopped, [])

    def test_done_and_retire_refuse_while_an_ask_waits_in_the_queue(self):
        wakequeue.enqueue(self.inbox, self.g.git_dir(self.place), {"id": "q2", "line": "タスクです（タスク番号 q2）", "marks": {"ask": "q2"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("順番待ちにタスクが在る", out)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, [])

    def test_retire_of_a_stray_per_ask_department_hands_its_queue_to_departments_of_their_own(self):
        # per-ask の受け持ち「調べ」の素の名前で立った部署を畳むと、順番待ちのタスクを先にタスクごとの部署へ回す（タスク番号 36ea2a の足し）
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\nlifetime = "per-ask"\n')
        brief = os.path.join(self.root, "q2-ask.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("積まれていたタスク\n")
        wakequeue.enqueue(self.inbox, self.g.git_dir(self.place), {"id": "20261111-000000-abc123", "line": "タスクです", "file": brief,
                                                             "title": "積まれていたタスク", "marks": {"ask": "20261111-000000-abc123"}})
        made = []

        def fail(cfg, repo, ns, ports, **kw):
            made.append(ns.task)
            return 1
        with mock.patch.object(deptstart, "_task", fail):   # 立てられなければ元の順番待ちに戻り、畳まない
            rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertEqual(made, ["調べ：abc123"])
        self.assertIn("順番待ちの 1 件をタスクごとの部署へ回す", out)
        self.assertIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, [])
        place_dir = self.g.git_dir(self.place)
        self.assertEqual(len(wakequeue.queued(self.inbox, place_dir)), 1)

        def ok(cfg, repo, ns, ports, **kw):
            path = os.path.join(self.root, "per-ask")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**(kw.get("extra_attrs") or {}), "role": ns.role, "session": "s-new"}, self.g)
            return 0
        with mock.patch.object(deptstart, "_task", ok):   # 回せたら順番待ちが空になり、そのまま畳む
            rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(wakequeue.queued(self.inbox, place_dir), [], out)
        self.assertNotIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, ["d"], out)
        self.assertEqual(self.retired()[-1]["status"], "done", out)

    def test_done_clears_the_reason_a_former_retire_left(self):
        provision.mark(self.place, self.src, {wakenames.RETIRE_KEPT: "前の訳"}, self.g)
        self.assertEqual(self.main(self.place, "--done")[0], 0)
        self.assertNotIn(wakenames.RETIRE_KEPT, self.g.worktree_attrs(self.place))

    def test_done_refuses_a_department_without_its_talk_id(self):
        provision.mark(self.place, self.src, {"session": None}, self.g)
        self.ports.env = {}   # Claude Code の外から打った（この会話の id も読めない）
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("会話の id", out)

    def test_done_fills_a_missing_talk_id_with_its_own(self):
        # 2026-10-20 に、部署を立てた直後に会話のフックと書き込みがぶつかり（config.worktree の鍵）、company.session が書かれなかった
        provision.mark(self.place, self.src, {"session": None, "job": "d"}, self.g)
        # 部署の裏の会話でない会話（短い id が company.job と違う）が部署の場所で打っても、その id は書かない
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-other", "CLAUDE_JOB_DIR": "/c/jobs/x"}
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertNotIn("session", self.g.worktree_attrs(self.place))
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept", "CLAUDE_JOB_DIR": "/c/jobs/d"}
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs[wakenames.FINISHED]), ("s-dept", "s-dept"))

    def test_retire_finds_the_talk_by_its_short_id_when_the_long_id_is_missing(self):
        provision.mark(self.place, self.src, {"session": None, "job": "d"}, self.g)
        rc, out = self.main(self.src, "--clean")
        self.assertIn("会話がまだ動いている", out)   # 会話が動いている部署は、id が短い物しか無くても畳まない
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))

    def test_a_short_id_left_from_a_former_talk_does_not_hide_a_live_one(self):
        # company.job は前の裏の会話のまま残りうる。部署の場所でほかの会話が動いていれば、動いているとみなす
        self.state = "done"
        provision.mark(self.place, self.src, {"session": None, "job": "d"}, self.g)
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"id": "d", "sessionId": "s-dept", "cwd": self.place, "kind": "background", "state": "done"},
            {"id": "e", "sessionId": "s-new", "cwd": self.place, "kind": "background", "state": "working", "pid": 1}]
        rc, out = self.main(self.src, "--clean")
        self.assertIn("会話がまだ動いている", out)
        # 短い id の会話が一覧に無ければ、止まったと決められないので並べない
        provision.mark(self.place, self.src, {"job": "zz"}, self.g)
        self.ports.list_sessions = lambda cdir, include_done=False: []
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertTrue(os.path.exists(self.place))

    def test_retire_leaves_a_department_without_any_talk_id(self):
        provision.mark(self.place, self.src, {"session": None, "job": None}, self.g)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("company.job も無い", out)
        self.assertTrue(os.path.exists(self.place))

    def test_a_talk_already_stopped_is_not_stopped_again(self):
        self.state = "stopped"
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [])
        self.assertFalse(os.path.exists(self.place))

    def test_a_talk_still_running_after_stop_is_left(self):
        self.ports.stop_session = lambda cdir, job: (True, "")   # 止めたと答えるが、一覧では動いたまま
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("会話を止めたが、会話がまだ動いている", out)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.removed, [])

    def test_a_record_left_working_without_a_process_is_retired_after_stop(self):
        # 2026-10-19 に works-factory で、予約した繰り返しの仕事を残して終わった会話が、claude stop の後も一覧で working のまま
        # （処理の番号は無い）出続け、--retire が 7 回残した
        self.pid = None
        self.ports.stop_session = lambda cdir, job: self.stopped.append(job) or (True, "stopped d")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["done"])

    def test_a_branch_landed_by_a_squashed_pr_is_done_and_retired(self):
        # 2026-10-19 に works-factory で、squash でマージした PR（#776・#789・#790）のブランチが main の祖先にならず、--done・--retire・
        # --clean が「メインブランチに入っていない」で止まった。マージの後に head のブランチが消え、手元の控えも消えた形でも畳める
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "gh-user": "someone"}, self.g)
        head = self.g.commit(self.place, {}, "x")
        self.g.push(self.place, "HEAD", "dept/a")
        del self.g.tracking["dept/a"]   # マージの後に head のブランチが消え、手元の控えも消えた
        self.g.url, asked = "https://github.com/o/r.git", []
        self.ports.gh.merged_pr_of = lambda repo, sha, base, env=None: asked.append((repo, sha, base, env["GH_TOKEN"])) or (
            7 if (repo, sha, base) == ("o/r", head, "main") else None)
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)
        self.assertIn(("o/r", head, "main", "token-of-someone"), asked)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.place))

    def detach(self, sha):
        """部署の場所をブランチから外して sha に置く（git checkout --detach の形）。"""
        self.g.heads[os.path.realpath(self.place)] = None
        self.g.detached[os.path.realpath(self.place)] = sha

    def test_retire_folds_a_withdrawn_department_whose_branch_is_on_origin(self):
        # 2026-10-20 に、タスクを中止されて入れずにブランチを origin に push した部署が、--retire に「メインブランチに入っていない」で
        # 残された（タスク番号 d28a74）。origin に同じ先頭が在れば畳み、ブランチは origin に残す
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.push(self.place, self.g.commit(self.place, {}, "x"), "dept/a")
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "other")
        del self.g.origin["other"]   # 先頭を持つ origin のブランチは消え、手元の origin/other の控えにだけ残る
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        for got in (out, self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT]):   # どの先頭が origin に無いかと、残す手（push）を出す
            self.assertIn(head[:9], got)
            self.assertIn("git push origin dept/a", got)
        self.assertEqual((self.stopped, self.removed), ([], []))
        rc, out = self.main(self.place, "--done")   # 部署が自分で畳むのは、入れてからだけ
        self.assertEqual(rc, 2, out)
        self.assertIn("origin/main", out)
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))
        self.g.push(self.place, head, "dept/a")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("dept/a", out)
        self.assertIn("dept/a", self.retired()[-1]["detail"])   # origin に残したブランチ
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.g.origin["dept/a"], head)
        self.assertNotIn("dept/a", self.g.local)   # 手元のブランチは消す
        self.assertEqual([r["status"] for r in self.retired()], ["kept", "done"])

    def test_retire_folds_a_department_whose_head_is_in_another_branch_on_origin(self):
        # 積み重ねた PR: 部署の PR が main でなくほかの部署のブランチに入り、GitHub が head のブランチを消した。先頭がそのブランチから
        # 辿れれば成果は origin に残るので、push を求めずに畳み、どのブランチに残ったかを出す（2026-10-29、guided-resolver の #2240。タスク番号 5f175e）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        self.g.push(self.place, head, "feat/x")
        self.g.origin["feat/x"] = self.g._new(head, {}, "z")   # 入れ先のブランチは先へ進み、その先頭はまだ手元に無い
        del self.g.origin["dept/a"]   # head のブランチは消えた
        self.assertEqual(self.kind(), "unlanded")
        row = self.clean_row()   # 先頭を持つ origin のブランチと、畳む手を出す（入れ先は部署のブランチでないので --land は勧めない）
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("feat/x", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("--land 調べ", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("feat/x", out)
        self.assertIn("feat/x", self.retired()[-1]["detail"])
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))

    def test_retire_folds_a_department_squashed_into_another_branch(self):
        head = self.squash_into_another_branch()
        merged_into = self.ports.gh.merged_into.pop(head)
        rc, out = self.main(self.src, "--retire", "調べ")   # GitHub がマージを知らなければ、前と同じく手元の作業として残す
        self.assertEqual(rc, 2, out)
        self.assertEqual((self.stopped, self.retired()[-1]["status"]), ([], "kept"))
        self.assertIn(cleans.DEPT_REASONS["unpushed"], self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])
        self.ports.gh.merged_into[head] = merged_into
        provision.mark(self.place, self.src, {wakenames.RETIRE_KEPT: None}, self.g)   # 残した訳が --clean の行に先に出る
        row = self.clean_row()
        self.assertIn("feat/x", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("--land 調べ", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("feat/x", out)
        self.assertIn("feat/x", self.retired()[-1]["detail"])
        self.assertFalse(os.path.exists(self.place))

    def test_retire_of_a_department_another_run_already_folded_ends_quietly(self):
        # 同じ部署を畳む回が 2 つ重なり、先の回が作業場を消した後に、後の回が順番待ちを読む（2026-10-30、guided-resolver の
        # 「不具合のissue起こし」の裏の --retire が git_dir の None で落ちた。タスク番号 bc8c0b）
        rows, calls = cleans._department_rows, []

        def then_gone(*args):   # 止める前と止めた後の見立て（2 回）を読んだ後に、先の回が作業場を消す
            got = rows(*args)
            calls.append(1)
            if len(calls) == 2:
                self.g.remove_worktree(self.place)
            return got
        with mock.patch.object(cleans, "_department_rows", then_gone):
            rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("部署 src/調べ はもう無い（作業場", out)
        self.assertEqual(self.retired(), [])   # 先の回がログに書く。後の回は書かない

    def test_retire_names_main_last_when_the_local_copy_of_main_is_stale(self):
        # 手元の origin/main の控えが古いと、main に入った部署も入れ損ねに見える。ほかのブランチに在ればそれを出し、main にだけ在れば
        # 「控えが古い」と出す（main へはまだ、と事実と違う文を出さない）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "work/b")
        stale = self.g.tracking["main"]
        self.g.origin["main"] = self.g._new(head, {}, "z")   # origin の main には入ったが、手元の控えはまだ古い
        row = self.clean_row()   # ほかのブランチに在ればそれを出し、控えを揃える手は出さない
        self.assertIn("work/b", row)
        self.assertNotIn("git fetch origin", row)
        del self.g.origin["work/b"]
        self.g.tracking["main"] = stale   # --clean は手元に無い先頭を取るので、控えを古いまま戻す
        row = self.clean_row()   # main にだけ在れば、控えを揃える手（git fetch origin）を出す
        self.assertNotIn("work/b", row)
        self.assertIn("origin/main", row)
        self.assertIn("git fetch origin", row)
        self.assertIn("--retire 調べ", row)
        self.g.tracking["main"] = stale
        self.g.origin["main"] = self.g._new(self.g.origin["main"], {}, "w")   # 先頭がまた手元に無い
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        # 確かめるときに取った先頭で控えが揃い、止めた後の見立てでは main に入っている（入れずに origin に残した、とは出さない）
        self.assertEqual(self.retired()[-1]["status"], "done", out)
        self.assertFalse(os.path.exists(self.place))

    def test_retire_keeps_a_department_whose_head_was_squashed_into_another_branch(self):
        # squash で入った形（先頭が origin のどこからも辿れない）は、今までどおり push を求める
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        del self.g.origin["dept/a"]   # head のブランチは消え、手元の origin/dept/a の控えにだけ残る
        self.g.origin["feat/x"] = self.g._new(self.g.origin["main"], {}, "squashed")
        self.assertEqual(self.kind(), "unlanded")
        row = self.clean_row()   # 先頭を持つ origin のブランチが無いので、入れる手と畳む手を両方出し、ほかのブランチの名前は出さない
        self.assertIn("origin/main", row)
        self.assertIn("--land 調べ", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("feat/x", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn(head[:9], out)
        self.assertIn("git push origin dept/a", out)
        self.assertEqual((self.stopped, self.removed), ([], []))

    def test_retire_folds_a_detached_department_whose_head_is_in_main(self):
        # 2026-10-19 に claude-plugins の見渡しが、読むために main の commit を開いたまま（ブランチに乗らずに）残り、--retire が
        # 「ブランチに乗っていない」で残した。先頭がメインブランチに入っていれば失う物は無い
        self.detach(self.g.tracking["main"])
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.place))
        self.assertIn("dept/a", self.g.local)   # 乗っていないブランチには触らない

    def test_retire_keeps_a_detached_department_with_its_own_commit(self):
        here = self.g.head_sha(self.place)
        self.detach(self.g._new(here, self.g.files(here), "x"))   # git checkout --detach して commit した形
        self.g.push(self.place, "HEAD", "elsewhere")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("ブランチに乗っていない", out)
        self.assertTrue(os.path.exists(self.place))

    def test_a_talk_that_does_not_stop_is_left_and_clean_lists_the_reason(self):
        self.ports.stop_session = lambda cdir, job: (False, "No job matching")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.retired()[-1]["status"], "kept")
        self.assertIn("No job matching", self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])
        row = self.clean_row()   # 残した訳（止められなかった会話の id と、止める手の答え）を一覧の行に出す
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn(self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT], row)
        self.assertIn("No job matching", row)

    def test_clean_points_to_retire_for_a_delivered_talk_without_the_mark(self):
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.assertEqual(self.kind(), "finish")
        row = self.clean_row()
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("--done", row)
        self.assertIn("--retire 調べ", row)

    def test_clean_keeps_an_idle_talk_and_lists_only_ended_ones(self):
        # 手が空いただけの会話（state done で処理の番号が有る）は生きているので残す。前は「消せる」と出していた（タスク番号 e7bbd1・d70b23）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.state = "done"
        row = self.clean_row()
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("--done", row)
        self.assertNotIn("消せる", row)
        self.pid = None   # 処理が無くなった会話は終わり
        row = self.clean_row()
        self.assertIn("消せる", row)
        self.assertNotIn(cleans.DEPT_REASONS["running"], row)

    def test_clean_keeps_a_stopped_department_that_has_not_delivered_or_waits_for_a_reply(self):
        self.state = "stopped"
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        rc, out = self.main(self.src, "--clean")
        self.assertIn("残す（受けたタスクをまだ結果報告していない", out)
        provision.mark(self.place, self.src, {"delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertIn("残す（この部署が頼んだ返事がまだ来ていない", out)
        self.assertIn("タスク番号 c1", out)
        self.assertTrue(os.path.exists(self.place))   # --apply も消さない
        self.assertEqual(self.main(self.place, "--done")[0], 2)   # --done も同じく断る

    def test_retire_folds_a_department_that_only_waits_for_a_reply_and_names_the_ask(self):
        # 窓口が返事を待たないと決めて打つ --retire は畳む。返事は受信箱に届き、--todo がタスク番号で追う（タスク番号 d70b23）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        self.state = "done"
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])   # 手が空いただけの会話は止めてから畳む
        self.assertIn("この部署が頼んだ返事（タスク番号 c1）は待たずに畳んだ", out)
        self.assertFalse(os.path.exists(self.place))

    LAND = '[land]\nmode = "ff-after-ci"\ncheck = "true"\n'

    def after(self, count=0):
        return endings.stop_after({"session_id": "s-dept"}, self.place, self.g.worktree_attrs(self.place), count, os.path.dirname(self.cfg),
                                 self.g, gh=self.ports.gh)

    def test_a_delivered_but_unlanded_department_is_sent_back_and_clean_tells_it_from_waiting(self):
        # 2026-10-17 に my_notes で、--land が止まった部署が未解決の質問に「担当者: 段取り」と書いただけで 1 日残った
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        self.g.push(self.place, "HEAD", "dept/a")
        self.assertEqual(self.kind(), "unlanded")
        got = self.after()
        self.assertIn("origin/main", got)
        self.assertIn("--land '調べ'", got)
        self.assertIn("--ask src", got)   # 打てなければ窓口（会社の名前）に頼む
        self.assertNotIn("--done", got)
        row = self.clean_row()
        # origin の部署のブランチに先頭が在るので、入れ損ね（origin/main に入っていない、の行）でなく、入れる手・畳む手を出す
        self.assertNotIn("origin/main", row)
        self.assertIn("--land 調べ", row)
        self.assertIn("--retire 調べ", row)
        # 入れてほしいと頼んだら、返事を待つ間は差し戻さず、--clean は回答待ちと出す
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "sent", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "src", "name": "desk"}})
        self.assertIsNone(self.after())
        self.assertEqual(endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh), ("waiting", ["c1"]))
        row = self.clean_row()
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("タスク番号 c1", row)
        self.assertNotIn("--land 調べ", row)

    def test_a_department_that_handed_the_landing_to_an_open_ask_is_not_sent_back(self):
        # 2026-10-19 に my_notes で、--land が CI の赤で止まった部署が段取りに入れるのをタスク（c1）、段取りが持ち主への問い（c2）を
        # 担当者に書いて返した後も、3 回差し戻された（タスク番号 2a2001）。c2 が閉じても入っていなければ、また差し戻す
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        dept = {"name": "調べ", "place": self.place}
        deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "sent", "at": 1, "cause": "q1", "from": dept, "to": {"name": "段取り"}})
        deliver.log(self.inbox, {"kind": "ask", "id": "c2", "status": "sent", "at": 2, "from": {"name": "段取り"}, "to": {"name": "社長室"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d1", "ask": "c1", "status": "sent", "at": 3, "holders": [{"holder": "c2", "ask": "c2"}]})
        self.assertIsNone(self.after())
        self.assertEqual(endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh), ("handed", ["c1"]))
        row = self.clean_row()   # 預けたタスク番号と、追う手（--todo）と、入れる手を出す
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("タスク番号 c1", row)
        self.assertIn("--todo", row)
        self.assertIn("--land 調べ", row)
        deliver.log(self.inbox, {"kind": "deliver", "id": "d2", "ask": "c2", "status": "sent", "at": 4})
        self.assertIn("--land '調べ'", self.after())
        # 預け先として数えるのは、今のタスク（q1）を受けてから出したタスクだけ（前のタスクの子や、ほかの部署のタスクを担当者に書いても外れない）
        deliver.log(self.inbox, {"kind": "ask", "id": "c3", "status": "sent", "at": 5, "cause": "q0", "from": dept, "to": {"name": "段取り"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d3", "ask": "c3", "status": "sent", "at": 6, "holders": [{"holder": "c4", "ask": "c4"}]})
        deliver.log(self.inbox, {"kind": "ask", "id": "c4", "status": "sent", "at": 5, "from": {"name": "段取り"}, "to": {"name": "社長室"}})
        self.assertIn("--land '調べ'", self.after())

    def test_an_ask_sent_after_delivery_without_a_cause_counts_as_handed_and_rearms_the_limit(self):
        # 差し戻しの文が勧める形: 結果報告の後に --ask で入れるのを頼む（--ask は結果報告の後には cause を書かない）
        self.shape(self.LAND)
        # 今のタスクの結果報告の行は依頼元の受信箱（ここでは別の会社の物）に在る
        boss = scratch()
        self.addCleanup(rmtree, boss)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "config": self.cfg, "boss-inbox": boss}, self.g)
        self.g.commit(self.place, {}, "x")
        dept = {"name": "調べ", "place": self.place}
        deliver.log(self.inbox, {"kind": "ask", "id": "c0", "status": "sent", "at": 1, "cause": None, "from": dept, "to": {"name": "段取り"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": "d0", "ask": "c0", "status": "sent", "at": 2})
        deliver.log(boss, {"kind": "deliver", "id": "dq", "ask": "q1", "status": "sent", "at": 3, "to": {"name": "依頼元"}})
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        with tempfile.TemporaryDirectory() as tmp:
            def stop():
                out = io.StringIO()
                stops.stop_hook(io.StringIO(payload), out, tmp_dir=tmp)
                return json.loads(out.getvalue())["reason"] if out.getvalue() else None
            got = [stop() for _ in range(deliver.STOP_LIMIT + 1)]
            self.assertEqual([x is not None for x in got], [True] * deliver.STOP_LIMIT + [False], got)   # 結果報告の前に出した c0 は数えない
            self.assertIn("--land '調べ'", got[0])
            deliver.log(self.inbox, {"kind": "ask", "id": "c1", "status": "sent", "at": 4, "cause": None, "from": dept, "to": {"name": "段取り"}})
            deliver.log(self.inbox, {"kind": "ask", "id": "c2", "status": "sent", "at": 5, "from": {"name": "段取り"}, "to": {"name": "社長室"}})
            deliver.log(self.inbox, {"kind": "deliver", "id": "d1", "ask": "c1", "status": "sent", "at": 6, "holders": [{"holder": "c2", "ask": "c2"}]})
            self.assertIsNone(stop())
            deliver.log(self.inbox, {"kind": "deliver", "id": "d2", "ask": "c2", "status": "sent", "at": 7})
            self.assertIn("--land '調べ'", stop())   # 上限まで差し戻した後でも、預けた先の答えが出れば、また差し戻す
            for _ in range(deliver.STOP_LIMIT):
                stop()
            # 返事を待つ間（waiting）も回数を 0 に戻す。担当者の無い返事が来れば、また差し戻す
            deliver.log(self.inbox, {"kind": "ask", "id": "c5", "status": "sent", "at": 8, "cause": None, "from": dept, "to": {"name": "段取り"}})
            self.assertIsNone(stop())
            deliver.log(self.inbox, {"kind": "deliver", "id": "d5", "ask": "c5", "status": "sent", "at": 9})
            self.assertIn("--land '調べ'", stop())

    def test_a_resident_department_is_sent_back_only_for_an_unlanded_branch(self):
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "lifecycle": "persistent"}, self.g)
        self.assertIsNone(self.after())
        self.g.commit(self.place, {}, "x")
        self.assertEqual(self.kind(), "unlanded")
        got = self.after()
        self.assertIn("--land '調べ'", got)
        self.assertIn("origin/main", got)
        self.assertNotIn("--done", got)

    def test_an_unlanded_branch_is_not_sent_back_where_the_company_lands_by_pr(self):
        self.shape('[land]\nmode = "pr"\n')
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        self.assertIsNone(self.after())
        self.assertEqual(endings.leftover(self.place, self.g.worktree_attrs(self.place), self.g, self.ports.gh)[0], "unlanded")

    def test_a_landed_one_time_department_is_sent_back_to_mark_done(self):
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        self.assertIsNone(self.after())   # 結果報告していないタスクは deliver.stop_verdict が差し戻す
        provision.mark(self.place, self.src, {"delivered": "q1"}, self.g)
        self.assertEqual(self.kind(), "finish")
        got = self.after()
        self.assertIn("--done", got)
        self.assertIn("q1", got)
        self.assertNotIn("--land", got)
        self.assertIsNone(self.after(count=deliver.STOP_LIMIT))
        self.assertIsNone(endings.stop_after({"session_id": "other"}, self.place, self.g.worktree_attrs(self.place), 0,
                                            os.path.dirname(self.cfg), self.g))   # 同じ作業場の別の会話
        wakequeue.enqueue(self.inbox, self.g.git_dir(self.place), {"id": "q2", "line": "タスクです（タスク番号 q2）", "marks": {"ask": "q2"}})
        self.assertIsNone(self.after())   # 順番待ちは待ち受けが渡す
        wakequeue.take(self.inbox, self.g.git_dir(self.place))
        provision.mark(self.place, self.src, {wakenames.FINISHED: "s-dept"}, self.g)
        self.assertIsNone(self.after())
        provision.mark(self.place, self.src, {wakenames.FINISHED: None, "lifecycle": "persistent"}, self.g)
        self.assertIsNone(self.after())   # always の部署は畳まない
        self.assertIsNone(endings.stop_after({"session_id": "s-desk"}, self.src, {"role": "窓口", "name": "desk", "ask": "q1",
                                                                                "delivered": "q1"}, 0, os.path.dirname(self.cfg), self.g))

    def test_the_stop_hook_sends_back_after_delivery_up_to_the_limit(self):
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        got = []
        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(deliver.STOP_LIMIT + 1):
                out = io.StringIO()
                stops.stop_hook(io.StringIO(payload), out, tmp_dir=tmp)
                got.append(json.loads(out.getvalue())["reason"] if out.getvalue() else None)
        self.assertTrue(all("--done" in x for x in got[:-1]), got)
        self.assertIsNone(got[-1])

    def test_the_stop_hook_reads_the_land_mode_and_sends_back_an_unlanded_branch(self):
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "config": self.cfg}, self.g)
        self.g.commit(self.place, {}, "x")
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            stops.stop_hook(io.StringIO(payload), out, tmp_dir=tmp)
        self.assertIn("--land '調べ'", json.loads(out.getvalue())["reason"])


class Landed(unittest.TestCase):
    """endings.landed（祖先か、マージ済みの PR に入ったか）と ghx.merged_pr_of。git と gh は偽物。"""

    class G:
        GitError = gitx.GitError

        def __init__(self, ancestor, repo="o/r"):
            self.ancestor, self.repo = ancestor, repo

        def is_merged(self, cwd, target):
            return self.ancestor

        def origin_repo(self, cwd):
            return self.repo

        def head_sha(self, cwd):
            return "h" * 40

    class Gh:
        GhError = ghx.GhError

        def __init__(self, got):
            self.got, self.asked = got, []

        def env_for(self, user, base_env):
            return {"GH_TOKEN": user}

        def merged_pr_of(self, repo, sha, base, env=None):
            self.asked.append((repo, sha, base, env))
            if isinstance(self.got, Exception):
                raise self.got
            return self.got

    def test_an_ancestor_is_landed_without_asking_github(self):
        gh = self.Gh(None)
        self.assertTrue(endings.landed("/w", "main", {}, self.G(True), gh))
        self.assertEqual(gh.asked, [])

    def test_a_merged_pr_counts_and_anything_unreadable_does_not(self):
        gh = self.Gh(7)
        self.assertTrue(endings.landed("/w", "main", {"gh-user": "u"}, self.G(False), gh))
        self.assertEqual(gh.asked, [("o/r", "h" * 40, "main", {"GH_TOKEN": "u"})])
        self.assertFalse(endings.landed("/w", "main", {}, self.G(False), self.Gh(None)))
        self.assertFalse(endings.landed("/w", "main", {}, self.G(False), self.Gh(ghx.GhError("no"))))
        self.assertFalse(endings.landed("/w", "main", {}, self.G(False, repo=None), self.Gh(7)))   # origin が GitHub でない

    def test_merged_pr_of_reads_only_prs_merged_into_the_base(self):
        class P:
            def __init__(self, stdout, returncode=0):
                self.stdout, self.returncode, self.stderr = stdout, returncode, ""
        rows = [{"number": 5, "merged_at": None, "base": {"ref": "main"}},
                {"number": 6, "merged_at": "2026-10-19T05:22:25Z", "base": {"ref": "wf/bundle"}},
                {"number": 7, "merged_at": "2026-10-19T05:22:25Z", "base": {"ref": "main"}}]
        argv = []
        got = ghx.merged_pr_of("o/r", "abc", "main", runner=lambda a, env=None: argv.append(a) or P(json.dumps(rows)))
        self.assertEqual(got, 7)
        self.assertEqual(argv, [["gh", "api", "repos/o/r/commits/abc/pulls"]])
        self.assertIsNone(ghx.merged_pr_of("o/r", "abc", "main", runner=lambda a, env=None: P(json.dumps(rows[:2]))))
        with self.assertRaises(ghx.GhError):
            ghx.merged_pr_of("o/r", "abc", "main", runner=lambda a, env=None: P("Not Found", 1))


class RetireStaleMain(RetireWorld, unittest.TestCase):
    def test_retire_says_the_local_copy_of_main_was_stale_after_the_room_is_removed(self):
        # メインブランチの名前を、片付けで消した作業場で問うていた。本物の git は消えた場所では答えないので、「手元の控えが古かった」が出なかった
        real, refused = self.g.default_branch, []

        def default_branch(cwd):
            if self.g._place(cwd) is None:
                refused.append(cwd)
                raise gitx.GitError(f"{cwd}: git でない")
            return real(cwd)
        self.g.default_branch = default_branch
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "work/b")
        del self.g.origin["work/b"]   # 入れた後に消えた head のブランチ（手元の origin/work/b の控えにだけ残る）
        self.g.origin["main"] = head   # origin の main には入ったが、手元の origin/main の控えは古いまま
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(refused, [], out)   # メインブランチの名前は、作業場を消す前に問う
        done = self.retired()[-1]
        self.assertEqual(done["status"], "done", out)
        self.assertIn("main", done["detail"])   # 先頭が在った origin のブランチ（main）
        self.assertNotIn("work/b", done["detail"])
        self.assertFalse(os.path.exists(self.place))


class FoldFromListing(RetireWorld, unittest.TestCase):
    """引数なしの dispatch（一覧の回）が、結果報告し終えてブランチが main に入ったのに終わりの印の無い部署を、会話を再開させずに畳むか、
    合図を 1 行送る（catchup_depts.fold_departments。タスク番号 0d6927）。場は Retire の物（部署「調べ」。commit の無いブランチは main に入っている）。"""

    def setUp(self):
        super().setUp()
        self.state = "idle"
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"id": "d", "sessionId": "s-dept", "name": "調べ", "cwd": self.place, "kind": "background", "status": "idle",
             "state": self.state}]
        self.ports.term.screen = "─" * 20 + "\n❯\n" + "─" * 20   # 部署の窓の attach の画面の、空の入力フィールド
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "deliver", "id": "d1", "ask": "q1", "status": "sent", "at": 1000,
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}})
        self.talks = scratch()
        self.addCleanup(rmtree, self.talks)
        patcher = mock.patch.object(claudex_talk, "talk_dir", lambda cdir, cwd, env=None: self.talks)
        patcher.start()
        self.addCleanup(patcher.stop)

    def transcript(self, *rows):
        with open(os.path.join(self.talks, "s-dept.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def said(self):
        """部署に渡す知らせの行（宛先が字の kind say。--say は記録の行も同じログに足す）。"""
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and isinstance(r.get("to"), str)]

    def line(self, out):
        """一覧の回の出力のうち、部署「調べ」の番号 q1 の行（無ければ空の字）。"""
        return next((x for x in out.splitlines() if self.DEPT in x and "q1" in x), "")

    @staticmethod
    def user(kind, at):
        return {"type": "user", "timestamp": at, "origin": {"kind": kind}, "message": {"role": "user", "content": "x"}}

    def test_a_department_nobody_typed_to_after_delivering_is_folded_without_waking_it(self):
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"),            # 結果報告（at 1000）より前に人が打った
                        self.user("task-notification", "1970-01-01T00:30:00Z"))  # 結果報告の後は待ち受けの知らせだけ
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)   # 部署の名前とタスク番号の行を出す
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.retired()[-1]["status"], "done")   # --retire と同じ手で畳んだ
        self.assertEqual(self.said(), [])
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "prompt"], [])   # 会話に字を送らない

    def test_a_department_whose_window_fell_to_the_shell_is_still_folded(self):
        # PC の再起動で窓がシェルだけになり、裏の会話も一覧で done のまま（2026-11-01、guided-resolver。タスク番号 29b389）: 入力フィールドを
        # 見る窓が無いだけなので、会話を戻さずに畳む（戻してから畳まなくてよい）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        self.state = "done"
        h = self.ports.term
        h.front[self.window] = ["-bash"]
        h.talking.discard(self.window)
        h.screen = "$ "
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        self.assertEqual([w for w in h.writes if w[0] in ("run", "prompt")], [])   # attach を打たない

    def test_dry_run_names_the_fold_and_touches_nothing(self):
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        rc, out = self.main(self.src, "--dry-run")
        self.assertIn("会話を再開させずに畳む（--retire と同じ手）", out)
        self.assertTrue(os.path.exists(self.place))

    def test_a_department_the_owner_typed_to_after_delivering_gets_one_short_signal_once(self):
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)
        self.assertTrue(os.path.exists(self.place))
        said = self.said()
        self.assertEqual(len(said), 1)
        self.assertIn(f": {endings.fold_line('q1')} ", said[0]["text"])   # 本文を指すファイルでなく、1 行に本文ごと載る
        self.assertEqual(self.g.worktree_attrs(self.place)[endings.FOLD_TOLD], "q1")
        rc, out = self.main(self.src)   # 次の回は 2 度送らない。畳む手を示す
        self.assertIn("--retire '調べ'", self.line(out))
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(len(self.said()), 1)

    def test_a_transcript_without_origin_or_missing_is_signaled_not_folded(self):
        for case in ("no_origin", "missing"):
            with self.subTest(case):
                self.setUp()
                if case == "no_origin":
                    self.transcript({"type": "user", "timestamp": "1970-01-01T00:30:00Z", "message": {"role": "user", "content": "x"}})
                rc, out = self.main(self.src)
                self.assertEqual(rc, 0, out)
                self.assertTrue(self.line(out), out)
                self.assertTrue(os.path.exists(self.place))   # 畳まずに、合図を 1 行送って印す
                self.assertEqual(len(self.said()), 1, out)
                self.assertEqual(self.g.worktree_attrs(self.place)[endings.FOLD_TOLD], "q1")

    def test_departments_with_work_left_are_neither_folded_nor_signaled(self):
        for case, why in (("busy", "会話が作業中か回答待ち"), ("dirty", "未コミットの変更が有る"),
                          ("typing", "の入力フィールドに打ちかけの字が在る"), ("no_box", "の入力フィールドが見えない"),
                          ("other_talk", "同じ場所に部署の会話のほかの会話（s-mine）が開いている"), ("not_finished", None)):
            with self.subTest(case):
                self.setUp()
                self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
                if case == "busy":
                    self.ports.list_sessions = lambda cdir, include_done=False: [
                        {"id": "d", "sessionId": "s-dept", "cwd": self.place, "kind": "background", "status": "busy"}]
                if case == "dirty":
                    self.g.dirty.add(self.place)
                if case == "typing":
                    self.ports.term.screen = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
                if case == "no_box":   # 確かめの画面などで入力フィールドが出ていない。打ちかけが無いと言い切れない
                    self.ports.term.screen = "Do you want to proceed?\n❯ 1. Yes"
                if case == "other_talk":
                    self.ports.list_sessions = lambda cdir, include_done=False: [
                        {"id": "d", "sessionId": "s-dept", "cwd": self.place, "kind": "background", "status": "idle"},
                        {"sessionId": "s-mine", "cwd": self.place, "kind": "interactive", "status": "idle"}]
                if case == "not_finished":
                    provision.mark(self.place, self.src, {wakenames.FINISHED: "s-dept"}, self.g)
                rc, out = self.main(self.src)
                self.assertTrue(os.path.exists(self.place), out)
                self.assertEqual(self.said(), [])
                if why:
                    self.assertIn("部署「調べ」（タスク番号 q1）: 結果報告済みで main に入ったが、", out)
                    self.assertIn(f"{why}ので今回は畳まない", out)
                else:
                    self.assertNotIn("部署「調べ」（タスク番号 q1）", out)

    def test_a_squash_merged_department_whose_branch_is_gone_from_origin_is_still_folded(self):
        # マージの後に head のブランチが消え、手元の commit が remote のどのブランチにも無い形（--done と同じく手元の作業と数えない）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        self.g.commit(self.place, {"note.txt": "x"}, "note")
        self.assertTrue(self.g.unpushed(self.place))
        self.ports.gh.merged_pr_of = lambda repo, sha, base, env=None: 7
        rc, out = self.main(self.src)
        self.assertIn("会話を再開させずに畳んだ", out)

    def test_a_department_squashed_into_another_branch_is_folded(self):
        # 積み重ねた PR がほかの部署のブランチへ squash で入った部署（main には入らない。タスク番号 bc8c0b）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        head = self.squash_into_another_branch()
        rc, out = self.main(self.src)
        got = self.line(out)   # マージした PR の番号とマージ先を出す
        self.assertIn("#2280", got)
        self.assertIn("feat/x", got)
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        del head

    def test_a_squashed_department_the_owner_talked_to_is_named_not_signaled(self):
        # 部署の --done は main に入っていないブランチを断るので、合図は送らずに --retire を示す
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        self.squash_into_another_branch()
        rc, out = self.main(self.src)
        got = self.line(out)
        self.assertIn("#2280", got)
        self.assertIn("feat/x", got)
        self.assertIn("--retire '調べ'", got)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        self.assertNotIn(endings.FOLD_TOLD, self.g.worktree_attrs(self.place))

    def test_an_unlanded_department_without_a_merged_pr_says_nothing(self):
        # PR のレビューか --land を待つ部署（PR で入れる会社のふつうの形）。回ごとに行を出さない
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        head = self.squash_into_another_branch()
        del self.ports.gh.merged_into[head]
        rc, out = self.main(self.src)
        self.assertNotIn("部署「調べ」", out)
        self.assertTrue(os.path.exists(self.place))

    def test_already_signaled_department_is_folded_once_the_transcript_says_nobody_typed(self):
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        provision.mark(self.place, self.src, {endings.FOLD_TOLD: "q1"}, self.g)
        rc, out = self.main(self.src)
        self.assertIn("会話を再開させずに畳んだ", out)

    def test_a_refused_retire_is_tried_once_per_ask(self):
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        calls = []

        def refuse(*args):
            calls.append(args)
            print("部署 co/調べ は残した（訳）")
            return 2
        with mock.patch.object(retire, "retire", refuse):
            rc, out = self.main(self.src)
            self.assertIn("部署 co/調べ は残した（訳）", self.line(out))   # --retire の手の最後の行をそのまま添える
            self.assertTrue(os.path.exists(self.place))
            self.assertEqual(self.g.worktree_attrs(self.place)[endings.FOLD_TRIED], "q1")
            rc, out = self.main(self.src)
            got = self.line(out)
            self.assertIn("--retire '調べ'", got)
            self.assertNotIn("部署 co/調べ は残した（訳）", got)
        self.assertEqual(len(calls), 1)

    def test_a_failed_signal_is_not_marked_and_errors_do_not_stop_the_listing(self):
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        with mock.patch.object(says, "say", lambda *args: print("止めた: 訳") or 1):
            rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertIn("止めた: 訳", self.line(out))   # --say の手の最後の行をそのまま添える
        self.assertTrue(os.path.exists(self.place))
        self.assertNotIn(endings.FOLD_TOLD, self.g.worktree_attrs(self.place))

        why = "書けない"

        def broken(*args):
            raise OSError(why)
        with mock.patch.object(says, "say", broken):
            rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(any(self.DEPT in x and why in x for x in out.splitlines()), out)   # 部署の名前と、止めた訳を 1 行に出す
        self.assertTrue(os.path.exists(self.place))
        self.assertNotIn(endings.FOLD_TOLD, self.g.worktree_attrs(self.place))


class DeliveredAndTalked(unittest.TestCase):
    """endings.delivered_at と endings.talked_since（引数なしの dispatch が、部署の会話を再開させずに畳めるかを決める材料）。"""

    def setUp(self):
        self.dir = scratch()
        self.addCleanup(rmtree, self.dir)
        self.inbox = os.path.join(self.dir, "inbox")
        os.makedirs(self.inbox)

    def test_delivered_at_takes_the_first_delivery_of_the_ask_from_the_place(self):
        place = os.path.join(self.dir, "dept")
        for r in ({"kind": "deliver", "ask": "q1", "at": 30, "from": {"place": place}},             # --again の分
                  {"kind": "deliver", "ask": "q1", "at": 20, "from": {"place": os.path.join(place, "sub")}},
                  {"kind": "deliver", "ask": "q1", "at": 5, "from": {"place": os.path.join(self.dir, "other")}},  # ほかの部署
                  {"kind": "deliver", "ask": "q2", "at": 1, "from": {"place": place}},             # ほかのタスク
                  {"kind": "ask", "id": "q1", "at": 2, "from": {"place": place}}):
            deliver.log(self.inbox, r)
        self.assertEqual(endings.delivered_at([None, self.inbox, os.path.join(self.dir, "none")], "q1", place), 20)
        self.assertIsNone(endings.delivered_at([self.inbox], "q9", place))

    def test_talked_since_reads_only_human_rows_after_the_time(self):
        path = os.path.join(self.dir, "t.jsonl")

        def write(*rows):
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")
        human = {"type": "user", "timestamp": "1970-01-01T00:00:50Z", "origin": {"kind": "human"}}
        note = {"type": "user", "timestamp": "1970-01-01T00:01:40Z", "origin": {"kind": "task-notification"}}
        side = {"type": "user", "timestamp": "1970-01-01T00:01:40Z", "origin": {"kind": "human"}, "isSidechain": True}
        write(human, note, side, {"type": "assistant", "timestamp": "1970-01-01T00:01:40Z"})
        self.assertIs(endings.talked_since(path, 10 + 40), False)   # 人の文は 50 秒。since と同じ時刻は数えない
        self.assertIs(endings.talked_since(path, 49), True)
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"type": "user", "timestamp": "1970-01-01T00:01:4')   # 改行の無い書きかけの最後の行は読まない
        self.assertIs(endings.talked_since(path, 50), False)
        write({"type": "user", "timestamp": "1970-01-01T00:01:40Z"})   # origin を書かない Claude Code
        self.assertIsNone(endings.talked_since(path, 0))
        write(human, "{broken")   # 読めない行は人の文かもしれない
        self.assertIsNone(endings.talked_since(path, 100))
        write({**human, "timestamp": "not a time"})
        self.assertIsNone(endings.talked_since(path, 0))
        self.assertIsNone(endings.talked_since(os.path.join(self.dir, "missing.jsonl"), 0))


if __name__ == "__main__":
    # 試験の偽物が日本語を print するので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
