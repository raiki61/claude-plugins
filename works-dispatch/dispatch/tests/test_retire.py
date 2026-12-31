"""終わりの印（--done。endings.finish_here）と、畳む部署を止めて畳む --retire（retire.py）の止め方と、leftovers.landed・leftovers.delivered_at・leftovers.talked_since。
git（tests/fakegit.py）・gh・herdr・claude は偽物で回す。"""

from __future__ import annotations

from taskcore.ids import AskId, JobId, SessionId
from taskcore.logs import InboxDir
from deptattrs import Attrs
from .retire_cases import RetireWorld
from .deliver_cases import duty_shape, recording_task
import json
import os
import subprocess
import sys
import typing
import unittest


import askedwork
import cleans
import ghx
import gitx
import leftovers
import wakenames
import wakequeue
from nodes import deliver, provision
from . import rmtree, scratch
from .portstubs import GhStub, GitStub, swap_start
from .typed import given, noted

if typing.TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Mapping, Sequence
    from taskcore.viewtypes import LogRow


class Retire(RetireWorld):
    def test_done_refuses_until_the_department_has_delivered_and_landed(self) -> None:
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
        self.assertIn("ローカルにしか無い commit", out)
        self.g.push(self.place, "HEAD", "dept/a")
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("メインブランチ", out)
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))
        self.g.push(self.place, "HEAD", "main")
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.FINISHED], "s-dept")

    def test_done_refuses_while_an_ask_this_department_made_has_no_answer(self) -> None:
        # 業務改革が社長室に問いを回して答えを待つ間に畳むと、答えを受ける会話が居ない（813bb8 の見直しの指摘）
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "社長室"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d1"), "ask": AskId("c1"), "status": "sent"})
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_counts_an_ask_made_from_a_folder_under_the_workspace(self) -> None:
        # タスクの行の場所は --ask を打った所。作業場の下のフォルダ（cd works-dispatch など）から出したタスクも、回答待ちに数える
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}, "to": {"company": "co", "name": "点検"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)

    def test_done_passes_when_the_unanswered_ask_is_a_holder_of_the_delivery(self) -> None:
        # 測りのタスクを未解決の質問の担当者に書いて結果報告した部署は、返事を待たずに畳める（--todo がその番号で追う。タスク番号 20261020-054702-182900）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "業務改革"}})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c2"), "status": "queued", "at": 2,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d0"), "ask": AskId("q0"), "status": "sent", "at": 3,   # 順番待ちから受けた前のタスクの結果報告も数える
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}, "holders": [{"holder": "c1", "ask": AskId("c1")}]})
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d1"), "ask": AskId("q1"), "status": "failed", "at": 4,   # 届かなかった結果報告は数えない
                                 "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c2", "ask": AskId("c2")}]})
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d9"), "ask": AskId("x1"), "status": "sent", "at": 4,   # ほかの部署の結果報告は数えない
                                 "from": {"name": "見直し", "place": self.place}, "holders": [{"holder": "c2", "ask": AskId("c2")}]})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c2）", out)
        self.assertEqual(leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh), ("waiting", ["c2"]))
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d2"), "ask": AskId("q1"), "status": "sent", "at": 5,   # --again で c2 も担当者にした
                                 "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c2", "ask": AskId("c2")}]})
        self.assertEqual(given(leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh))[0], "finish")
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_counts_holders_of_a_delivery_returned_to_another_company(self) -> None:
        # ほかの会社から受けた前のタスクの結果報告の行は、その会社の受信箱にだけ在る。待ち受けが渡した行（handed）からその受信箱をたどり、
        # 担当者に書いたタスクを返事待ちに数えない（2026-12-06、部署「仕組み」が my_notes へ返した 3d08a5 の担当者 5e268b で断られた。タスク番号 10c396）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        other = InboxDir(os.path.join(self.root, "other", ".git", "company", "inbox"))
        os.makedirs(other)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("q0"), "status": "queued", "at": 1, "file": os.path.join(other, "q0-ask.md"),
                                 "to": {"name": "調べ"}})
        deliver.log(self.inbox, {"id": AskId("q0"), "kind": "handed", "at": 2, "place": self.place})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 3,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "見渡し"}})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("x0"), "status": "queued", "at": 4,   # この部署が受けていないタスクの依頼元の受信箱は見ない
                                 "file": os.path.join(self.root, "stray", ".git", "company", "inbox", "x0-ask.md"), "to": {"name": "見直し"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("返事の来ていないタスクが在る（タスク番号 c1）", out)
        deliver.log(other, {"kind": "deliver", "id": AskId("d0"), "ask": AskId("q0"), "status": "sent", "at": 5,
                            "from": {"name": "調べ", "place": self.place}, "holders": [{"holder": "c1", "ask": AskId("c1")}]})
        self.assertEqual(askedwork.received_inboxes(deliver.records(self.inbox), self.place), [other])
        self.assertEqual(self.main(self.place, "--done")[0], 0)

    def test_done_passes_a_department_without_commits_and_refuses_desks_and_residents(self) -> None:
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

    def test_retire_stops_the_talk_then_removes_the_room_like_clean(self) -> None:
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("を畳んだ", out)
        self.assertEqual(self.stopped, ["d"])   # 一覧の短い id で止める
        self.assertEqual(self.removed, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["done"])

    def test_retire_removes_the_ended_former_talks_at_the_room_but_not_a_live_one(self) -> None:
        # --move は前のアカウントの会話を止めて残す。畳むときに今の会話だけを消すと、前の会話とその一時の置き場が残り続けた（タスク番号 7acbb6）
        now = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: now(config_dir, include_done) + [
            {"id": JobId("m"), "sessionId": SessionId("s-moved"), "cwd": self.place, "state": "stopped"},   # --move が止めて残した前の会話
            {"id": JobId("n"), "sessionId": SessionId("s-sub"), "cwd": os.path.join(self.place, "sub"), "state": "done"},   # 作業場の下のフォルダで終わった会話
            {"id": JobId("x"), "sessionId": SessionId("s-idle"), "cwd": self.place, "state": "done", "pid": 77},   # 手が空いただけで処理の生きた会話
            {"id": JobId("o"), "sessionId": SessionId("s-other"), "cwd": self.place + "-other", "state": "done"}]   # 名前の頭が同じほかの場所
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.removed, ["m", "n", "d"])
        self.assertFalse(os.path.exists(self.place))

    def test_retire_dry_run_stops_writes_and_removes_nothing(self) -> None:
        # 2026-12-12 に --retire が --dry-run を見ずに部署を畳んだ（タスク番号 7acbb6）
        rc, out = self.main(self.src, "--retire", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("を畳む見立て", out)
        self.assertEqual((self.stopped, self.removed, self.retired()), ([], [], []))
        self.assertTrue(os.path.exists(self.place))
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        rc, out = self.main(self.src, "--retire", "調べ", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("ローカルにしか無い commit", out)
        self.assertEqual(self.retired(), [])   # 残す訳もログと属性に書かない
        self.assertNotIn(wakenames.RETIRE_KEPT, self.g.worktree_attrs(self.place))

    def test_retire_stops_nothing_while_work_would_be_lost_and_says_why_in_clean(self) -> None:
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("ローカルにしか無い commit", out)
        self.assertEqual((self.stopped, self.removed), ([], []))
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["kept"])
        self.assertIn("ローカルにしか無い commit", self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])

    def test_retire_folds_an_unpushed_department_whose_head_a_backup_branch_holds(self) -> None:
        # PR の無い試作の部署の commit を push せず、持ち主がローカルに控えのブランチを作ってから --retire を打った（2026-11-01、
        # タスク番号 bc8c0b・d70b23）。控えが先頭を持てば、部署のブランチだけを消して畳む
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
            self.assertIn(head[:9], given(got))
            self.assertIn("backup/dept-a", given(got))
            self.assertIn("dept/a", given(got))
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertNotIn("dept/a", self.g.local)
        self.assertEqual(self.g.local["backup/dept-a"], head)

    def test_retire_keeps_a_department_when_the_backup_branch_goes_while_the_talk_stops(self) -> None:
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.local["backup/dept-a"] = self.g.commit(self.place, {}, "x")
        real = self.ports.stop_session

        def stop(config_dir: str | None, job: str) -> tuple[bool, str]:
            del self.g.local["backup/dept-a"]   # 止める間に控えを消された
            return real(config_dir, job)
        self.ports.stop_session = stop
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("会話を止めたが、ローカルにしか無い commit", out)
        self.assertTrue(os.path.exists(self.place))

    def test_retire_refuses_an_open_ask(self) -> None:
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("結果報告していないタスク", out)
        self.assertEqual(self.stopped, [])

    def test_done_and_retire_refuse_while_an_ask_waits_in_the_queue(self) -> None:
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId("q2"), "line": "タスクです（タスク番号 q2）", "marks": {"ask": "q2"}})
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("順番待ちにタスクが在る", out)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, [])

    # per-ask の受け持ち「調べ」の素の名前で立った部署を畳むと、順番待ちのタスクを先にタスクごとの部署へ回す（タスク番号 36ea2a の足し）
    def stray_with_a_queue(self) -> None:
        """per-ask の受け持ち「調べ」の素の名前で立ち、順番待ちにタスク 1 件（番号の終わりが abc123）が在る部署。"""
        self.shape(duty_shape("調べ", "調べ役", "per-ask"))
        brief = os.path.join(self.root, "q2-ask.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("積まれていたタスク\n")
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId("20261111-000000-abc123"), "line": "タスクです", "file": brief,
                                                             "title": "積まれていたタスク", "marks": {"ask": "20261111-000000-abc123"}})

    def test_retire_of_a_stray_per_ask_department_stops_when_its_queue_cannot_be_handed_on(self) -> None:
        # 立てられなければ元の順番待ちに戻り、畳まない
        self.stray_with_a_queue()
        made: list[tuple[str | None, str | None, str | None]] = []
        with swap_start(recording_task(made)):
            out = self.expect(2, self.src, "--retire", "調べ")
        self.assertEqual([name for name, _, _ in made], ["調べ：abc123"])
        self.assertIn("順番待ちの 1 件をタスクごとの部署へ回す", out)
        self.assertIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, [])
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)

    def test_retire_of_a_stray_per_ask_department_hands_its_queue_to_departments_of_their_own(self) -> None:
        self.stray_with_a_queue()

        def start(ns: Namespace, extra_attrs: Mapping[str, str | None] | None) -> int:
            path = os.path.join(self.root, "per-ask")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**(extra_attrs or {}), "role": ns.role, "session": "s-new"}, self.g)
            return 0
        place_dir = self.g.admin_dir(self.place)
        with swap_start(recording_task([], start)):   # 回せたら順番待ちが空になり、そのまま畳む
            rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(wakequeue.queued(self.inbox, place_dir), [], out)
        self.assertNotIn("順番待ちにタスクが在る", out)
        self.assertEqual(self.stopped, ["d"], out)
        self.assertEqual(self.retired()[-1]["status"], "done", out)

    def test_done_clears_the_reason_a_former_retire_left(self) -> None:
        provision.mark(self.place, self.src, {wakenames.RETIRE_KEPT: "前の訳"}, self.g)
        self.assertEqual(self.main(self.place, "--done")[0], 0)
        self.assertNotIn(wakenames.RETIRE_KEPT, self.g.worktree_attrs(self.place))

    def test_done_refuses_a_department_without_its_talk_id(self) -> None:
        provision.mark(self.place, self.src, {"session": None}, self.g)
        self.ports.env = {}   # Claude Code の外から打った（この会話の id も読めない）
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 2, out)
        self.assertIn("会話の id", out)

    def test_done_fills_a_missing_talk_id_with_its_own(self) -> None:
        # 属性に会話の id が無い部署で --done を打つと、打った会話が部署の裏の会話（短い id が company.job と同じ）のときだけ、その id を書く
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

    def test_retire_finds_the_talk_by_its_short_id_when_the_long_id_is_missing(self) -> None:
        provision.mark(self.place, self.src, {"session": None, "job": "d"}, self.g)
        rc, out = self.main(self.src, "--clean")
        self.assertIn("会話がまだ動いている", out)   # 会話が動いている部署は、id が短い物しか無くても畳まない
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))

    def test_a_short_id_left_from_a_former_talk_does_not_hide_a_live_one(self) -> None:
        # company.job は前の裏の会話のまま残りうる。部署の場所でほかの会話が動いていれば、動いているとみなす
        self.state = "done"
        provision.mark(self.place, self.src, {"session": None, "job": "d"}, self.g)
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"id": JobId("d"), "sessionId": SessionId("s-dept"), "cwd": self.place, "kind": "background", "state": "done"},
            {"id": JobId("e"), "sessionId": SessionId("s-new"), "cwd": self.place, "kind": "background", "state": "working", "pid": 1}]
        rc, out = self.main(self.src, "--clean")
        self.assertIn("会話がまだ動いている", out)
        # 短い id の会話が一覧に無ければ、止まったと決められないので並べない
        provision.mark(self.place, self.src, {"job": "zz"}, self.g)
        self.ports.list_sessions = lambda config_dir, include_done=False: []
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertTrue(os.path.exists(self.place))

    def test_retire_leaves_a_department_without_any_talk_id(self) -> None:
        provision.mark(self.place, self.src, {"session": None, "job": None}, self.g)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("company.job も無い", out)
        self.assertTrue(os.path.exists(self.place))

    def test_a_talk_already_stopped_is_not_stopped_again(self) -> None:
        self.state = "stopped"
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [])
        self.assertFalse(os.path.exists(self.place))

    def test_a_talk_still_running_after_stop_is_left(self) -> None:
        self.ports.stop_session = lambda config_dir, job: (True, "")   # 止めたと答えるが、一覧では動いたまま
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("会話を止めたが、会話がまだ動いている", out)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.removed, [])

    def test_a_record_left_working_without_a_process_is_retired_after_stop(self) -> None:
        # 2026-10-19 に works-factory で、予約した繰り返しの仕事を残して終わった会話が、claude stop の後も一覧で working のまま
        # （処理の番号は無い）出続け、--retire が 7 回残した
        self.pid = None
        self.ports.stop_session = lambda config_dir, job: noted(self.stopped, job, (True, "stopped d"))
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual([r["status"] for r in self.retired()], ["done"])

    def test_a_branch_landed_by_a_squashed_pr_is_done_and_retired(self) -> None:
        # 2026-10-19 に works-factory で、squash でマージした PR（#776・#789・#790）のブランチが main の祖先にならず、--done・--retire・
        # --clean が「メインブランチに入っていない」で止まった。マージの後に head のブランチが消え、ローカルの控えも消えた形でも畳める
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "gh-user": "someone"}, self.g)
        head = self.g.commit(self.place, {}, "x")
        self.g.push(self.place, "HEAD", "dept/a")
        del self.g.tracking["dept/a"]   # マージの後に head のブランチが消え、ローカルの控えも消えた
        self.g.url = "https://github.com/o/r.git"
        asked: list[tuple[str, str, str, str]] = []

        def merged_pr_of(repo: str, sha: str, base: str, *, env: Mapping[str, str] | None = None) -> int | None:
            return noted(asked, (repo, sha, base, given(env)["GH_TOKEN"]), 7 if (repo, sha, base) == ("o/r", head, "main") else None)
        self.ports.gh.merged_pr_of = merged_pr_of
        rc, out = self.main(self.place, "--done")
        self.assertEqual(rc, 0, out)
        self.assertIn(("o/r", head, "main", "token-of-someone"), asked)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.place))


class Landed(unittest.TestCase):
    """leftovers.landed（祖先か、マージ済みの PR に入ったか）と ghx.merged_pr_of。git と gh は偽物。"""

    class G(GitStub):
        def __init__(self, ancestor: bool, repo: str | None = "o/r") -> None:
            self.ancestor, self.repo = ancestor, repo

        def is_merged(self, cwd: str, target: str) -> bool:
            return self.ancestor

        def origin_repo(self, cwd: str) -> str | None:
            return self.repo

        def head_sha(self, cwd: str) -> str | None:
            return "h" * 40

    class Gh(GhStub):
        def __init__(self, got: int | Exception | None) -> None:
            self.got = got
            self.asked: list[tuple[str, str, str, Mapping[str, str] | None]] = []

        def env_for(self, user: str, base_env: Mapping[str, str]) -> dict[str, str]:
            return {"GH_TOKEN": user}

        def merged_pr_of(self, repo: str, sha: str, base: str, env: Mapping[str, str] | None = None) -> int | None:
            self.asked.append((repo, sha, base, env))
            if isinstance(self.got, Exception):
                raise self.got
            return self.got

    def test_an_ancestor_is_landed_without_asking_github(self) -> None:
        gh = self.Gh(None)
        self.assertTrue(leftovers.landed("/w", "main", Attrs.of({}), self.G(True), gh))
        self.assertEqual(gh.asked, [])

    def test_a_merged_pr_counts_and_anything_unreadable_does_not(self) -> None:
        gh = self.Gh(7)
        self.assertTrue(leftovers.landed("/w", "main", Attrs.of({"gh-user": "u"}), self.G(False), gh))
        self.assertEqual(gh.asked, [("o/r", "h" * 40, "main", {"GH_TOKEN": "u"})])
        self.assertFalse(leftovers.landed("/w", "main", Attrs.of({}), self.G(False), self.Gh(None)))
        self.assertFalse(leftovers.landed("/w", "main", Attrs.of({}), self.G(False), self.Gh(ghx.GhError("no"))))
        self.assertFalse(leftovers.landed("/w", "main", Attrs.of({}), self.G(False, repo=None), self.Gh(7)))   # origin が GitHub でない

    def test_merged_pr_of_reads_only_prs_merged_into_the_base(self) -> None:
        def P(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], returncode, stdout, "")
        rows = [{"number": 5, "merged_at": None, "base": {"ref": "main"}},
                {"number": 6, "merged_at": "2026-10-19T05:22:25Z", "base": {"ref": "wf/bundle"}},
                {"number": 7, "merged_at": "2026-10-19T05:22:25Z", "base": {"ref": "main"}}]
        argv: list[Sequence[str]] = []
        def listed(argv_: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return noted(argv, argv_, P(json.dumps(rows)))
        got = ghx.merged_pr_of("o/r", "abc", "main", runner=listed)
        self.assertEqual(got, 7)
        self.assertEqual(argv, [["gh", "api", "repos/o/r/commits/abc/pulls"]])
        self.assertIsNone(ghx.merged_pr_of("o/r", "abc", "main", runner=lambda argv_, env=None: P(json.dumps(rows[:2]))))
        with self.assertRaises(ghx.GhError):
            ghx.merged_pr_of("o/r", "abc", "main", runner=lambda argv_, env=None: P("Not Found", 1))


class RetireStaleMain(RetireWorld):
    def test_retire_says_the_local_copy_of_main_was_stale_after_the_room_is_removed(self) -> None:
        # メインブランチの名前を、片付けで消した作業場で問うていた。本物の git は消えた場所では答えないので、「ローカルの控えが古かった」が出なかった
        real, refused = self.g.default_branch, []

        def default_branch(cwd: str) -> str:
            if self.g._place(cwd) is None:
                refused.append(cwd)
                raise gitx.GitError(f"{cwd}: git でない")
            return real(cwd)
        self.g.default_branch = default_branch
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "work/b")
        del self.g.origin["work/b"]   # 入れた後に消えた head のブランチ（ローカルの origin/work/b の控えにだけ残る）
        self.g.origin["main"] = head   # origin の main には入ったが、ローカルの origin/main の控えは古いまま
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(refused, [], out)   # メインブランチの名前は、作業場を消す前に問う
        done = self.retired()[-1]
        self.assertEqual(done["status"], "done", out)
        self.assertIn("main", given(done["detail"]))   # 先頭が在った origin のブランチ（main）
        self.assertNotIn("work/b", given(done["detail"]))
        self.assertFalse(os.path.exists(self.place))


class DeliveredAndTalked(unittest.TestCase):
    """leftovers.delivered_at と leftovers.talked_since（引数なしの dispatch が、部署の会話を再開させずに畳めるかを決める材料）。"""

    def setUp(self) -> None:
        self.dir = scratch()
        self.addCleanup(rmtree, self.dir)
        self.inbox = InboxDir(os.path.join(self.dir, "inbox"))
        os.makedirs(self.inbox)

    def test_delivered_at_takes_the_first_delivery_of_the_ask_from_the_place(self) -> None:
        place = os.path.join(self.dir, "dept")
        rows: tuple[LogRow, ...] = ({"kind": "deliver", "ask": AskId("q1"), "at": 30, "from": {"place": place}},             # --again の分
                  {"kind": "deliver", "ask": AskId("q1"), "at": 20, "from": {"place": os.path.join(place, "sub")}},
                  {"kind": "deliver", "ask": AskId("q1"), "at": 5, "from": {"place": os.path.join(self.dir, "other")}},  # ほかの部署
                  {"kind": "deliver", "ask": AskId("q2"), "at": 1, "from": {"place": place}},             # ほかのタスク
                  {"kind": "ask", "id": AskId("q1"), "at": 2, "from": {"place": place}})
        for r in rows:
            deliver.log(self.inbox, r)
        self.assertEqual(leftovers.delivered_at([None, self.inbox, InboxDir(os.path.join(self.dir, "none"))], AskId("q1"), place), 20)
        self.assertIsNone(leftovers.delivered_at([self.inbox], AskId("q9"), place))

    def test_talked_since_reads_only_human_rows_after_the_time(self) -> None:
        path = os.path.join(self.dir, "t.jsonl")

        def write(*rows: object) -> None:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")
        human = {"type": "user", "timestamp": "1970-01-01T00:00:50Z", "origin": {"kind": "human"}}
        note = {"type": "user", "timestamp": "1970-01-01T00:01:40Z", "origin": {"kind": "task-notification"}}
        side = {"type": "user", "timestamp": "1970-01-01T00:01:40Z", "origin": {"kind": "human"}, "isSidechain": True}
        write(human, note, side, {"type": "assistant", "timestamp": "1970-01-01T00:01:40Z"})
        self.assertIs(leftovers.talked_since(path, 10 + 40), False)   # 人の文は 50 秒。since と同じ時刻は数えない
        self.assertIs(leftovers.talked_since(path, 49), True)
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"type": "user", "timestamp": "1970-01-01T00:01:4')   # 改行の無い書きかけの最後の行は読まない
        self.assertIs(leftovers.talked_since(path, 50), False)
        write(human, {"type": "attachment", "timestamp": "1970-01-01T00:01:40Z", "attachment": {"type": "queued_command", "origin": {"kind": "human"}}})
        self.assertIs(leftovers.talked_since(path, 50), True)   # ターンの途中に打った文
        write({"type": "user", "timestamp": "1970-01-01T00:01:40Z"})   # origin を書かない Claude Code
        self.assertIsNone(leftovers.talked_since(path, 0))
        write(human, "{broken")   # 読めない行は人の文かもしれない
        self.assertIsNone(leftovers.talked_since(path, 100))
        write({**human, "timestamp": "not a time"})
        self.assertIsNone(leftovers.talked_since(path, 0))
        self.assertIsNone(leftovers.talked_since(os.path.join(self.dir, "missing.jsonl"), 0))


if __name__ == "__main__":
    # 試験の偽物が日本語を print するので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
