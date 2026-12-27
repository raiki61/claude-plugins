"""落ちた部署の付け直しと nudge を入口から。"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import typing
import unittest

from .portstubs import swap
from .worlds import FlowWorld
import claudex_talk
import convos
import roster
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision, wake
from taskcore import ledger
import treelines
from . import scratch
from .typed import department, dept_pane, given

if typing.TYPE_CHECKING:
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Mapping
    from companytypes import Department
    from movetypes import SeenDept
    from porttypes import Session, Sessions


class Evidence(typing.TypedDict, total=False):
    """roster.talk_id に渡す材料。"""

    env: Mapping[str, str]
    sessions: Sessions
    short: bool


class FlowFallen(FlowWorld):
    """落ちた部署（窓に会話が居ない部署）への --ask の付け直しと、nudge（待ち受けの促し）。場の作りは tests/worlds.py の FlowWorld。"""

    def test_fallen_department_is_attached_again_and_the_ask_goes_through(self) -> None:
        self.fall()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        runs = [w for w in self.ports.term.writes if w[0] == "run"]
        self.assertEqual(runs, [("run", self.window, "claude-a1 attach d")])   # 会話の一覧の短い id で打つ（長い id は断られる）
        self.assertIn("部署の窓に会話が居なかったので", out)
        self.assertEqual(self.prompts(), [])   # タスクは窓に打たず順番待ちに積む。戻った会話の始まりの待ち受けが渡す（タスク番号 d70b23）
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見る口が当てにならないので見ず、画面の exited の行で見分ける"
                                      "（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_fallen_department_missing_from_the_list_is_attached_by_its_job_id(self) -> None:
        # /clear で会話の id が変わっても、裏の会話の短い id（company.job）は変わらない。一覧に見えないときは job で打つ
        # （会話の id の頭の字は /clear の後の id では短い id と合わない）
        provision.mark(self.place, self.src, {"session": "a5b0bc07-new", "job": "8c4a1102"}, self.g)
        self.ports.list_sessions = lambda config_dir, include_done=False: []
        self.fall()
        self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertIn(("run", self.window, "claude-a1 attach 8c4a1102"), self.ports.term.writes)

    def test_fallen_department_without_its_talk_id_is_attached_by_the_talk_at_its_place(self) -> None:
        # 属性に会話の id が無い落ちた部署は、会話の一覧の、部署の場所の裏の会話で戻し、戻ったら属性を書き戻す（roster.talk_id）
        self.g.unset_worktree_attr(self.place, "session")
        self.fall()
        self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs["job"]), ("s-dept", "d"))
        self.ports.list_sessions = lambda config_dir, include_done=False: []   # 一覧にも無ければ、今までどおり立て直しを頼む
        pane, said = convos.revive(department(self.place), convos.Talks([], self.ports, {}))
        self.assertIsNone(pane)
        self.assertIn("company.session", said)   # 戻せない訳は、無い属性の名前で言う

    def test_talk_id_reads_only_the_given_evidence_in_a_fixed_order(self) -> None:
        # 部署の会話の id は roster.talk_id だけが決める。見る順は 属性の id → 打った会話（短い id が company.job と同じときだけ）→
        # 属性の短い id（short）→ 会話の一覧の部署の場所の裏の会話。渡さない材料は見ない。2 つ目の値は属性へ書き戻せる物
        old: Session = {"kind": "background", "sessionId": "s-old", "id": "o", "cwd": self.place, "name": "調べ", "state": "done", "startedAt": 9}
        talk: Session = {"kind": "background", "sessionId": "s-now", "id": "n", "cwd": self.place, "name": "調べ", "state": "working", "startedAt": 1}
        listed = {"a1": [old, talk]}
        own = {"CLAUDE_CODE_SESSION_ID": "s-own", "CLAUDE_JOB_DIR": "/c/jobs/j"}
        other = {"CLAUDE_CODE_SESSION_ID": "s-other", "CLAUDE_JOB_DIR": "/c/jobs/x"}
        table: tuple[tuple[dict[str, str], Evidence, tuple[str | None, dict[str, str]]], ...] = (
                 ({"session": "s-a", "job": "j"}, dict(env=own, sessions=listed, short=True), ("s-a", {})),
                 ({"job": "j"}, dict(env=own, sessions=listed, short=True), ("s-own", {"session": "s-own"})),
                 ({"job": "j"}, dict(env=other, sessions=listed, short=True), ("j", {})),   # ほかの会話の id は使わない
                 ({"job": "j"}, dict(env=other), (None, {})),
                 ({"job": "j", "name": "調べ"}, dict(env=other, sessions=listed),   # 動いている物を先に
                  ("s-now", {"session": "s-now", "job": "n", "account": "a1"})),
                 ({"name": "調べ"}, dict(env=own, short=True), (None, {})),   # 一覧を渡さなければ場所では引かない
                 ({"name": "調べ", "account": "a2"}, dict(sessions=listed), (None, {})),   # 属性のアカウントの一覧だけを見る
                 ({}, {}, (None, {})))
        for attrs, given, want in table:
            with self.subTest(attrs=attrs, given=sorted(given)):
                self.assertEqual(roster.talk_id(department(self.place, attrs=dict(attrs)), **given), want)
        self.assertEqual(roster.talk_id(department(self.place, head_office=True), sessions=listed), (None, {}))   # 本社は場所で選ばない

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見る口が当てにならないので見ず、画面の exited の行で見分ける"
                                      "（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_window_back_at_the_shell_counts_as_fallen_even_if_herdr_keeps_the_mark(self) -> None:
        # attach の画面が終わってシェルに戻っても、herdr はペインの会話の印を残す。前に居るのがシェルなら落ちたと見て戻す
        self.fall(keep_mark=True)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)

    def test_stopped_session_behind_a_stuck_attach_is_ended_and_attached_again(self) -> None:
        # Linux: 裏の処理が止まると、窓の attach は「Waking session …」のまま前に残る。会話の一覧が stopped と言えば落ちたと見て、
        # 残った attach を Ctrl-C で終わらせ、シェルに戻ってから短い id で打ち直す
        real_list = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "state": "stopped"} if x.get("sessionId") == "s-dept" else x for x in real_list(config_dir, include_done)]
        self.ports.term.front[self.window] = ["claude attach d"]
        self.fall(keep_mark=True)
        self.ports.term.talking.add(self.window)   # 止まった attach が前に居る（シェルでない）
        real_keys = self.ports.term.send_keys

        def keys(pane: str, *k: str) -> None:
            real_keys(pane, *k)
            if "ctrl+z" in k:
                self.ports.term.talking.discard(pane)
                self.ports.term.front.pop(pane, None)
                self.ports.list_sessions = real_list   # 打ち直すと会話が起きる
        self.ports.term.send_keys = keys
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        writes = [w for w in self.ports.term.writes if w[0] in ("send_keys", "run")]
        self.assertEqual(writes[:2], [("send_keys", self.window, "ctrl+z"), ("run", self.window, "claude-a1 attach d")])

    def test_department_whose_pane_was_closed_is_reopened_and_attached(self) -> None:
        # ペインを閉じると部署の作業場も閉じる（skills/dispatch/references/clean.md の「部署の会話を止める」の止め方）。作業場を開き直し、その新しいペインで
        # 短い id の attach を打って戻す（まっさらな環境での 8 回目の試しの 2）
        h = self.ports.term
        ws = next(p["workspace_id"] for p in h._panes if p["pane_id"] == self.window)
        h.close_workspace(given(ws))
        real_run = h.run

        def run(pane: str, command: str) -> None:
            real_run(pane, command)
            if " attach " in command:
                h.talking.add(pane)
                for p in h._panes:
                    if p["pane_id"] == pane:
                        p["agent"] = "claude"
        h.run = run
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        opened = [w for w in h.writes if w[0] == "open_worktree"]
        self.assertEqual(len(opened), 1)
        [attach] = [w for w in h.writes if w[0] == "run"]
        self.assertEqual(attach[2], "claude-a1 attach d")
        self.assertNotEqual(attach[1], self.window, "閉じたペインでなく、開き直した作業場の新しいペインに打つ")
        self.assertIn(("rename_pane", attach[1], "調べ"), h.writes)   # 開き直したペインにも --sync と同じ名前を付ける
        # 開き直した作業場は新しいので、寿命の印（company.lifecycle）も付け直す
        self.assertTrue([w for w in h.writes if w[0] == "report_workspace_metadata" and w[2].get("kind")], h.writes)

    def test_talks_are_the_records_of_the_folder(self) -> None:
        home = scratch()
        cwd = "/w/a.b"
        # Windows では abspath がドライブを付ける（D:\w\a.b → D--w-a-b）
        d = pathlib.Path(home, "projects", "-w-a-b" if os.name != "nt" else re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))
        d.mkdir(parents=True)
        self.assertEqual(claudex_talk.talks(home, cwd), [])
        for name, t in (("x.jsonl", 10), ("y.jsonl", 20), ("z.txt", 30)):
            (d / name).write_text("{}", encoding="utf-8")
            os.utime(d / name, (t, t))
        self.assertEqual(sorted(given(claudex_talk.talks(home, cwd))), [(10, "x.jsonl"), (20, "y.jsonl")])
        self.assertIsNone(claudex_talk.talks(home, "/w/none"), "置き場が無ければ None")

    def test_nudge_lines_differ_by_time(self) -> None:
        # 促しの 1 行は時刻で前の促しと字を分ける
        import convos
        self.assertNotEqual(convos.nudge_line("X", "desk", 1_000_000)[:20], convos.nudge_line("X", "desk", 1_000_007)[:20])

    def test_exited_line_on_the_screen_counts_as_fallen(self) -> None:
        # Windows では前のプロセスを見る口が当てにならないので、画面の「Session … has exited.」でも見分ける
        askflow = __import__("askflow")
        self.ports.term.screen = "Session d has exited.\nPS C:\\w> "
        dept: SeenDept = {"panes": [dept_pane(self.window, agent="claude")]}
        self.assertIsNone(convos.live_window(dept, self.ports))
        self.ports.term.screen = "> 作業中"
        self.assertEqual(convos.live_window(dept, self.ports), self.window)

    def test_tree_says_a_fallen_department_has_no_talk_in_its_window(self) -> None:
        # PC の再起動で窓がシェルだけになった結果報告済みの部署が「終わった … 窓 あり」と出続けた（2026-11-01、example-app。タスク番号 29b389）
        # 「窓 あり」に添える字は treelines.away_note が --nudge と同じ見分けで組む。ここでは --tree --json の talk_away と、その字が
        # --tree に出ることと、結果報告済みなら --nudge を勧めず、結果報告していなければタスク番号と --nudge <部署> を出すことを見る
        def tree() -> tuple[Department, str]:
            rc, out = self.main(self.src, "--tree", "--json")
            self.assertEqual(rc, 0, out)
            dept = next(d for d in json.loads(out)["companies"][0]["departments"] if not d["head_office"])
            rc, out = self.main(self.src, "--tree")
            self.assertEqual(rc, 0, out)
            return dept, out
        dept, out = tree()
        self.assertFalse(dept["talk_away"])
        self.assertEqual(treelines.away_note(dept), "")   # 会話が居れば何も添えない
        self.assertNotIn("・会話が居ない", out)
        self.fall()
        dept, out = tree()
        self.assertTrue(dept["talk_away"])
        self.assertIn("窓 あり" + treelines.away_note(dept), out)
        self.assertNotIn("--nudge", treelines.away_note(dept))   # 受けたタスクは結果報告済みなので戻さなくてよい
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        dept, out = tree()
        self.assertIn("窓 あり" + treelines.away_note(dept), out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", treelines.away_note(dept))
        self.assertIn("--nudge 調べ", treelines.away_note(dept))
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [], "--tree が窓に打った")
        dept = {**dept, "panes": []}
        self.assertFalse(convos.talk_away(dept, self.ports))                          # 窓の無い部署は「窓 なし」のまま
        office: Department = {**dept, "head_office": True, "panes": [dept_pane(self.window)]}
        self.assertFalse(convos.talk_away(office, self.ports))  # 本社

    @unittest.skipIf(os.name == "nt", "Windows では前に居るプロセスを見ない（test_exited_line_on_the_screen_counts_as_fallen）")
    def test_tree_says_no_talk_even_if_herdr_keeps_the_mark(self) -> None:
        # 再起動の後の実際の形: herdr がペインの会話の印を残し、前に居るのはシェル
        self.fall(keep_mark=True)
        rc, out = self.main(self.src, "--tree")
        self.assertIn("窓 あり・会話が居ない", out)

    def test_nudge_with_an_empty_queue_revives_a_fallen_department_holding_an_ask(self) -> None:
        # 順番待ちが空でも、結果報告していないタスクを持つ部署の会話が落ちていれば戻して結果報告を促す（タスク番号 29b389）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])   # 試しは何も置かない
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "run"], [("run", self.window, "claude-a1 attach d")])
        self.assertEqual(self.prompts(), [])   # 戻した窓には打たない（タスク番号 9dccfe・d70b23）
        [said] = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertEqual((said["id"], said["to"]), ("20261016-000000-aaaaaa", wakenames.address("src", "調べ")))
        self.assertIn("タスク番号 20261016-000000-aaaaaa", given(said["text"]))
        self.assertIn("--deliver", given(said["text"]))
        # 初めての待ち受けも取りこぼさないように、知らせを置く前に読んだ所をログの終わりに書く
        self.assertTrue(os.path.exists(wakestate.pos_path(self.inbox, self.g.admin_dir(self.place))))
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("20261016-000000-aaaaaa", "revived")])

    def test_nudge_that_cannot_revive_says_so_and_fails(self) -> None:
        # 戻せない（属性にも一覧にも会話の id が無い）なら、ログに failed を書いて終了の値 1
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        self.g.unset_worktree_attr(self.place, "session")
        self.ports.list_sessions = lambda config_dir, include_done=False: []
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("窓に会話が居ないが、戻せなかった", out)
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("20261016-000000-aaaaaa", "failed")])
        # 促す 1 行はログに残る（会話が戻れば、その始まりの待ち受けが渡す）
        self.assertIn("促す 1 行はログに残り", out)
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY], ["20261016-000000-aaaaaa"])

    def test_nudge_does_not_revive_a_fallen_department_that_delivered(self) -> None:
        # 結果報告し終えた部署は戻さない（する事が無く、次の --ask が戻してから頼む）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "delivered": "20261016-000000-aaaaaa"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("src/調べ", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("run", "prompt")], [])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])   # 促す 1 行も置かない

    HELD = "20261016-000000-aaaaaa"   # 部署が受けたままのタスク

    def fallen_while_waiting(self) -> None:
        """回答待ち（--wait）のタスク HELD を持つ部署の窓から、会話が落ちた形。"""
        provision.mark(self.place, self.src, {"ask": self.HELD, "boss": "desk", "waiting": self.HELD, "waiting-why": "11-07 まで測らない"}, self.g)
        self.fall()

    def tree_of_the_fallen(self) -> tuple[Department, str]:
        """落ちた部署を --tree で見た、(--json の部署の行, 人が読む出力)。"""
        found = json.loads(self.expect(0, self.src, "--tree", "--json"))["companies"][0]["departments"]
        dept = next(d for d in found if not d["head_office"])
        out = self.expect(0, self.src, "--tree")
        self.assertTrue(dept["talk_away"])
        self.assertIn(treelines.away_note(dept), out)   # 「窓 あり」に添える字は --nudge と同じ見分け（treelines.away_note）
        return dept, out

    # 回答待ちのタスクを持つ部署の窓に会話が居ないとき、--tree は「--nudge で戻して結果報告を促す」と出し、--nudge は順番待ちが在ると
    # 「止まっていない」で何もしなかった（2026-11-03、my_notes の業務改革。タスク番号 481ed4）。どちらも同じ見分けで言い、する
    def test_tree_and_nudge_leave_a_fallen_department_alone_while_its_ask_waits_for_an_answer(self) -> None:
        # 順番待ちが空: 回答待ちのタスクは急かさない。--tree は --nudge を勧めず、--nudge は戻さずログに何も置かない
        self.fallen_while_waiting()
        dept, _ = self.tree_of_the_fallen()
        self.assertEqual(dept["dept_state"][0], "away_waiting")   # 止まっていない（wait_blocks でない）
        self.assertIn(f"タスク番号 {self.HELD}", treelines.away_note(dept))
        self.assertNotIn("--nudge", treelines.away_note(dept))
        out = self.expect(0, self.src, "--nudge", "調べ")
        self.assertIn("11-07 まで測らない", out)   # 回答待ちの訳（--wait に渡した文）が届く
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.logged(wake.SAY, "nudged"), [])

    def test_tree_and_nudge_revive_a_fallen_department_whose_waiting_ask_blocks_the_queue(self) -> None:
        # 順番待ちが在る: --tree は止まっていると出して --nudge を勧め、--nudge は戻す（戻った会話の待ち受けが保留にして渡す）。結果報告は促さない
        self.fallen_while_waiting()
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place),
                          {"id": "q1", "line": "タスクです（タスク番号 q1）", "marks": {"ask": "q1", "boss": "desk"}})
        dept, out = self.tree_of_the_fallen()
        kind, x = dept["dept_state"]
        self.assertEqual(kind, "wait_blocks")
        self.assertIn(treelines.WAIT_BLOCKS.format(*x["blocks"]), out)
        self.assertIn(self.HELD, treelines.WAIT_BLOCKS.format(*x["blocks"]))
        self.assertIn("--nudge 調べ", treelines.away_note(dept))
        self.assertIn(self.HELD, self.expect(0, self.src, "--nudge", "調べ", "--dry-run"))
        self.assertEqual(self.typed(), [])
        self.expect(0, self.src, "--nudge", "調べ")
        self.assertEqual(self.typed(), [("run", self.window, "claude-a1 attach d")])   # 戻すだけで、結果報告を促す 1 行は打たない
        self.assertEqual([(r["id"], r["status"]) for r in self.logged("nudged")], [("q1", "revived")])

    def test_a_fallen_department_with_a_queue_and_an_ask_not_waiting_is_nudged_to_deliver(self) -> None:
        # 回答待ちでないタスクを持つ部署は、順番待ちが在っても、--tree の言うとおり戻して結果報告を促す
        held = "20261016-000000-aaaaaa"
        provision.mark(self.place, self.src, {"ask": held, "boss": "desk"}, self.g)
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": "q1", "line": "タスクです（タスク番号 q1）", "marks": {"ask": "q1"}})
        self.fall()
        rc, out = self.main(self.src, "--tree")
        self.assertIn("--nudge 調べ で戻して結果報告を促す", out)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"タスク番号 {held} の結果報告を促す 1 行をログに置いた", out)
        self.assertEqual(self.prompts(), [])

    def test_fallen_department_with_a_pending_ask_is_nudged_to_deliver(self) -> None:
        # 落ちる前のタスクを結果報告していない部署: 新しいタスクは順番待ちに積み、結果報告を促す 1 行をログに置いてから戻す（待っても来ない、で
        # 止めない）。どちらも窓には打たず、戻った会話の始まりの待ち受けが渡す（タスク番号 9dccfe・d70b23）
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        self.assertIn("タスク番号 20261016-000000-aaaaaa の結果報告を促す 1 行をログに置いた", out)
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)
        self.assertEqual(self.prompts(), [])
        [said] = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertIn("タスク番号 20261016-000000-aaaaaa", given(said["text"]))
        self.assertIn("--deliver", given(said["text"]))
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)

    def test_an_ask_taken_while_the_department_is_being_revived_stays_in_progress(self) -> None:
        # --ask が会話を戻し終える前に、部署がタスクを受けた: 一覧の状態は、最後に起きた「受けた」のまま
        self.fall()
        revive, taken = self.ports.term.run, []

        def run(pane: str, command: str) -> None:
            revive(pane, command)
            if " attach " in command:
                taken.append(self.take_queued()["id"])
        self.ports.term.run = run
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        [i] = taken
        task = ledger.build(ledger.merge(deliver.records(self.inbox)))["tasks"][i]
        self.assertEqual((task["state"], task["to"]["name"]), ("working", "調べ"))

    def test_an_ask_can_be_taken_or_moved_only_after_its_row_is_in_the_log(self) -> None:
        # 件が順番待ちに見えた時には、頼んだ行がもうログに在る（待ち受けも --handover も、件を見つけてから自分の行を書く）
        seen: list[tuple[str, list[tuple[str | None, str | None]]]] = []
        real = wakequeue.enqueue

        def enqueue(inbox: InboxDir, place: GitDir, item: wakequeue.Item) -> str:
            path = real(inbox, place, item)
            seen.append((item["id"], [(r["id"], r["status"]) for r in self.logged("ask")]))
            return path
        with swap(wakequeue, "enqueue", wakequeue.enqueue)(enqueue):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        [(i, rows)] = seen
        self.assertEqual(rows, [(i, "queued")])

    def test_ask_to_a_fallen_department_that_cannot_be_revived_queues_and_records_why(self) -> None:
        # 戻せない（属性にも一覧にも会話の id が無い）部署へもタスクは積む（届いている）。戻せなかった訳はログの nudged の行と出力に残す
        self.fall()
        self.g.unset_worktree_attr(self.place, "session")
        self.ports.list_sessions = lambda config_dir, include_done=False: []
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)
        [row] = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        self.assertEqual(row["status"], "queued")
        [nudged] = self.logged("nudged")
        self.assertEqual((nudged["id"], nudged["status"]), (row["id"], "failed"))
        self.assertIn("company.session", given(nudged["detail"]))
        self.assertIn("部署の会話を戻せなかった", out)

    def test_nudge_notice_without_a_department_name_is_not_logged(self) -> None:
        # 部署の名前（company.name）が無ければ待ち受けの宛先が作れないので、促しの 1 行を「会社/None」宛てに置かない
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "boss": "desk"}, self.g)
        dept = department(self.place, attrs=self.g.worktree_attrs(self.place))
        said = convos.nudge_notice(dept, None, self.inbox, self.ports)
        self.assertIn("部署の名前（company.name）が無い", said[0])
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY], [])


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
