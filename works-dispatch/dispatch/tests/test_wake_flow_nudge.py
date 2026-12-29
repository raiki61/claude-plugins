"""--ask・--deliver・--nudge が、宛先の待ち受けの居る部署にログの知らせで届ける道（上）: 待ち受けへの依頼・--nudge。"""

from __future__ import annotations

import io
import json
import os
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, PaneId, SessionId
from gitcore import GitDir
from taskcore.logs import InboxDir
import nudges
import posts
import convos
import wake_window
import unstick
from deptattrs import Attrs
from ports import chat_talk
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision, wake
from . import scratch
from .portstubs import BarePorts, swap
from .wake_cases import dead_pid, busy_reason, FlowBase
from .typed import given, department, party

if typing.TYPE_CHECKING:
    from typing import Any
    from porttypes import TalkState, TalkStatus


class WakeFlowNudge(FlowBase):
    """--ask と --nudge が、宛先の待ち受けの居る部署には窓に打たずにログの知らせで届ける。"""

    def test_ask_to_a_listening_department_queues_and_says_so(self) -> None:
        to = self.listen("調べ", self.dept_place())
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("prompt", "run")], [])
        rec, notice = deliver.records(self.inbox)   # 頼んだ行は、件を積む前に書く
        self.assertEqual((notice["to"], notice["kind"], notice["id"]), (to, wake.QUEUED, rec["id"]))
        self.assertEqual((rec["status"], party(rec["to"])["wake"]), ("queued", to))
        (item,) = wakequeue.queued(self.inbox, self.dept_place())
        for part in (rec["id"], "desk", "これを調べて"):   # タスク番号・依頼元・本文が渡す 1 行に出る
            self.assertIn(part, item["line"])
        self.assertEqual((item["marks"]["ask"], item["marks"]["boss"]), (rec["id"], "desk"))
        self.assertNotIn("ask", self.g.worktree_attrs(self.place))   # 属性は待ち受けが渡すときに書く
        self.assertIn(rec["id"], out)
        self.assertIn(rec["detail"], out)   # ログに残した訳と同じ物を出す

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_ask_to_a_stopped_department_without_a_running_waiter_says_so(self) -> None:
        self.listen("調べ", self.dept_place())
        mark = given(wakemark.read_mark(self.inbox, self.dept_place()))
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)   # 会話は生きているが、待ち受けの台本が居ない
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"   # 手の空いた窓（入力フィールドが空）
        self.restartable()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn(unstick.STALLED, out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 1)
        # 持ち主に打たせず、窓にも打たずに、裏の会話を止めて attach で起動し直す（戻った会話の始まりの待ち受けが渡す。タスク番号 9dccfe）
        self.assertEqual((self.prompts(), self.stopped, self.attaches()), ([], ["d"], ["claude-a1 attach d"]))
        self.assertIn("部署の裏の会話 d を起動し直して", out)
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["why"], r["id"], r["status"]) for r in nudged],
                         [(unstick.STALLED, wakequeue.queued(self.inbox, self.dept_place())[0]["id"], "restarted")])

    def nudge(self, code: int, *argv: str) -> str:
        """--nudge 調べ を打ち、終わりの値が code で、窓に字を打っていないのを確かめる。出力。"""
        out = self.expect(code, self.src, "--nudge", "調べ", *argv)
        self.assertEqual(self.prompts(), [], out)
        return out

    def listening_department(self) -> None:
        """前のタスク a0 を結果報告し終え、待ち受けが居て、止めて attach で戻せる部署。"""
        self.listen("調べ", self.dept_place())
        provision.mark(self.place, self.src, {"ask": "a0", "delivered": "a0"}, self.g)
        self.restartable()

    def held_for(self, detail: str) -> None:
        """待ち受けが順番待ちのタスク a1 を、訳 detail で渡さずに待っている形。"""
        if not self.queued():
            wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "held", "place": self.place, "session": SessionId("s"), "detail": detail})

    def test_nudge_leaves_a_department_that_is_not_stuck_or_waits_for_a_passing_reason(self) -> None:
        self.listening_department()
        self.nudge(0)
        self.assertEqual((self.stopped, self.logged("nudged")), ([], []))   # 止まっていないので動かした記録も無い
        passing = busy_reason(self.place)   # すぐ替わる訳なら動かさない（待ち受けの /clear とぶつけない）
        self.held_for(f"前の会話を空にできないので渡さずに待つ（{passing}）")
        self.assertIn(passing, self.nudge(1))   # ログの held の訳を出す
        self.assertEqual((self.stopped, self.logged("nudged")), ([], []))

    def test_nudge_restarts_a_department_held_for_a_reason_that_does_not_pass(self) -> None:
        # 子の回答待ち・裏の処理で止めるのは古い版の待ち受けだけなので、起動し直して今の版で数え直させる（2026-10-18 の割り振り）
        self.listening_department()
        self.input_holds()
        provision.mark(self.place, self.src, {"rest": "s"}, self.g)
        for detail in ("子のタスクの返事を待っている（タスク番号 c1）", wake_window.NOT_CLEARED_BACKGROUND, "窓を確かめられない"):
            with self.subTest(detail=detail):
                self.held_for(detail)
                self.assertIn(detail, self.nudge(0))   # ログの held の訳を出す
                self.assertEqual(self.stopped, ["d"])
                self.assertEqual(self.g.worktree_attrs(self.place).get("rest"), "s")   # 字を打たないので区切りの印は外れない
                self.stopped.clear()

    def test_nudge_does_not_restart_over_a_persons_draft(self) -> None:
        # 人の打ちかけの字を消さない（attach の画面を閉じると消える）
        self.listening_department()
        self.held_for("窓を確かめられない")
        self.input_holds("打ちかけ")
        out = self.nudge(1)
        self.assertEqual(self.stopped, [])
        self.assertIn(self.window, out)
        self.assertIn("--nudge 調べ", out)   # 字を送るか消してから打ち直すコマンド
        self.assertEqual([r["status"] for r in self.logged("nudged")], ["failed"])

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_nudge_restarts_over_a_clear_the_gone_watcher_left_unsent_but_not_over_other_text(self) -> None:
        # 渡す待ち受けが居ないまま、待ち受けが打った /clear が入力フィールドに残った（送り直す者が居ない）: attach の画面を閉じると
        # 消えるので、そのまま起動し直す。前の会話で打った物（人の字かもしれない）が残るときは起動し直さない
        self.listen("調べ", self.dept_place())
        mark = given(wakemark.read_mark(self.inbox, self.dept_place()))
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)
        provision.mark(self.place, self.src, {"ask": "a0", "delivered": "a0", "session": "s-dept",
                                              wakenames.TYPED: wakenames.typed_mark(SessionId("s0"), "/clear")}, self.g)
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        self.restartable()
        self.ports.term.screen = f"{'─' * 20}\n❯ /clear [name]\n{'─' * 20}\n"
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)
        self.assertFalse([w for w in self.ports.term.writes if w[0] == "send_keys"])
        provision.mark(self.place, self.src, {wakenames.TYPED: wakenames.typed_mark(SessionId("s-dept"), "/clear")}, self.g)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped), (0, [], ["d"]), out)

    # 受けたままのタスクを持つ会話（company.session）が会話の一覧から消えると、待ち受けを張る者が居ないので、止まっていると見分ける
    # （2026-10-31 の example-app の本社。タスク 8908ab）
    def holder_with_a_queue(self, gone: bool, window_talk: SessionId | None = None) -> None:
        """部署がタスク a0 を受けたままで、順番待ちに a1 が在り、窓の入力フィールドが空の形。gone なら部署の会話が一覧に無い。
        window_talk は窓の会話の印（None は herdr が落とした形）。"""
        provision.mark(self.place, self.src, {"ask": "a0", "job": "d"}, self.g)   # 受けたまま、結果報告していない
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        for p in self.ports.term._panes:
            if p["pane_id"] == self.window:
                p["agent_session"] = window_talk
        if gone:
            living = self.ports.list_sessions
            self.ports.list_sessions = lambda config_dir, include_done=False: [s for s in living(config_dir, include_done) if s["sessionId"] != "s-dept"]
        self.restartable()
        self.input_holds()

    def test_a_gone_talk_holding_an_ask_is_stalled_and_nudge_says_how_to_move_it(self) -> None:
        # 窓には別の会話が居る: 起動し直しても別の会話には待ち受けが張られないので動かさず、動かす手を出す
        self.holder_with_a_queue(gone=True, window_talk=SessionId("s-other"))
        _, out = self.main(self.src, "--tree")
        self.assertIn(unstick.STALLED, out)
        self.assertIn("--nudge 調べ --dry-run", out)
        out = self.nudge(0, "--dry-run")
        for part in (unstick.STALLED, "a0", "s-dept", self.window, "s-other"):   # 受けたままのタスク・居ない会話・窓とその会話
            self.assertIn(part, out)
        self.assertIn("s-other", self.nudge(1))
        self.assertEqual(self.stopped, [])
        self.assertEqual([(r["id"], r["status"]) for r in self.logged("nudged")], [("a1", "failed")])

    def test_a_gone_talk_whose_window_has_no_talk_mark_is_restarted(self) -> None:
        self.holder_with_a_queue(gone=True)
        _, out = self.main(self.src, "--nudge", "調べ")   # 動き出したかは偽の一覧が s-dept でしか見せないので見ない
        self.assertEqual(self.prompts(), [], out)
        # 会話の一覧から消えているので、同じ会話を裏で続けさせ、その会話を窓に開く
        self.assertTrue([w for w in self.ports.term.writes if w[0] == "run" and "claude-a1 --bg --resume" in w[2] and "s-dept" in w[2]], out)
        self.assertEqual(self.attaches(), ["claude-a1 attach s-dept"], out)

    def test_a_queue_behind_a_living_talk_holding_an_ask_is_not_stalled(self) -> None:
        # 会話が一覧に居れば、受けたままのタスクの間はターンの終わりに張られるので、順番待ちは止まっていない。手の空いた会話には、
        # 受けたままのタスクの結果報告を促す（部署の形 idle_holder。unstick.dept_state）
        self.holder_with_a_queue(gone=False)
        out = self.nudge(0, "--dry-run")
        self.assertNotIn(unstick.STALLED, out)
        # 部署を名指し、受けたままのタスクの結果報告を促す 1 行をログに置くと見せる（--dry-run なので置かない）
        self.assertIn("src/調べ の会話は手が空いていて、タスク番号 a0 をまだ結果報告していない", out)
        self.assertIn("結果報告を促す 1 行をログに置き", out)
        self.assertEqual(self.logged(wake.SAY, "nudged"), [])

    def idle_holder(self, state: TalkState = "blocked", status: TalkStatus = "idle", said: str = "この 1 コマンドを打ってください: git checkout tools/hook.py") -> None:
        """部署がタスク番号 a0 を結果報告しないまま手を空けた形（会話の一覧の state・status を替える）。会話の記録の終わりに said の答えを置く。"""
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "state": state, "status": status} if x.get("sessionId") == "s-dept" else x for x in listed(config_dir, include_done)]
        talks = scratch()
        with open(os.path.join(talks, "s-dept.jsonl"), "w", encoding="utf-8") as f:
            for row in ({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}},
                        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        patcher = swap(chat_talk, "talk_dir", chat_talk.talk_dir)(lambda config_dir, cwd, env=None: talks)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nudge_prompts_an_idle_department_that_holds_an_ask_through_its_waiter(self) -> None:
        # 窓に会話が居て、受けたタスクを結果報告しないまま手を空けた部署: 順番待ちが空でも「止まっていない」で終えず、結果報告を促す 1 行をログに
        # 置いて待ち受けに渡させ、会話の問いも出す（2026-11-21、my_notes の部署が窓で 1 コマンドを頼んだまま 5 日止まった。タスク番号 ba1e73）
        self.listen("調べ", self.dept_place())
        self.idle_holder()
        self.restartable()
        rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("a0", out)
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("この 1 コマンドを打ってください: git checkout tools/hook.py", out)   # 会話の最後の答え（問い）を出す
        self.assertEqual((self.prompts(), self.stopped, self.attaches()), ([], [], []))   # 窓に打たず、起動し直さない
        [said] = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertEqual((said["id"], said["to"]), ("a0", wakenames.address("src", "調べ")))
        self.assertIn("--deliver", given(said["text"]))
        # 落ちていない会話への促し（fell が偽）の文で、落ちて戻った会話への促しの文でない（頭の時刻は比べない）
        self.assertTrue(given(said["text"]).endswith(convos.nudge_line("a0", "desk", fell=False).split(": ", 1)[1]), said["text"])
        self.assertFalse(given(said["text"]).endswith(convos.nudge_line("a0", "desk", fell=True).split(": ", 1)[1]), said["text"])
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a0", "noticed")])

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_nudge_restarts_an_idle_department_that_holds_an_ask_without_a_waiter(self) -> None:
        # 待ち受けが居なければ、促しの 1 行をログに置いてから、窓に字を打たずに裏の会話を起動し直す（戻った会話の始まりの待ち受けが渡す）
        self.listen("調べ", self.dept_place())
        mark = given(wakemark.read_mark(self.inbox, self.dept_place()))
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)
        self.idle_holder(state="done")
        self.restartable()
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("この 1 コマンドを打ってください", out)   # 人の返事を待っていない（state が done）なら問いは出さない
        self.assertEqual((self.prompts(), self.stopped, self.attaches()), ([], ["d"], ["claude-a1 attach d"]))
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY], ["a0"])
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a0", "restarted")])
        # 起動し直せない（入力フィールドに人の打ちかけの字が在る）なら 1 で終わり、促しの 1 行はログに残る
        self.stopped.clear()
        self.ports.term.screen = f"{'─' * 20}\n❯ 打ちかけ\n{'─' * 20}\n"
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.stopped), (1, []), out)
        self.assertIn(self.window, out)
        self.assertIn("--nudge 調べ", out)   # 字を送るか消してから打ち直すコマンド
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([r["status"] for r in nudged], ["restarted", "failed"])

    def test_nudge_leaves_a_holder_mid_turn_or_waiting_for_an_answer_alone(self) -> None:
        # ターンの途中の会話・確かめの画面で人の答えを待つ会話と、回答待ち（--wait）のタスクは促さない
        self.listen("調べ", self.dept_place())
        self.idle_holder(state="working", status="busy")
        self.restartable()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("a0", out)
        mid_turn = out
        self.idle_holder(state="blocked", status="waiting")   # 確かめの画面: blocked でも問いの頭は出さない（答えるのは部署の窓）
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("a0", out)
        self.assertNotEqual(out, mid_turn)   # 確かめの画面の訳は、ターンの途中と分けて出す
        self.assertNotIn("この 1 コマンドを打ってください", out)
        self.idle_holder(state="blocked", status="idle")   # 回答待ちは、手が空いていても促さない
        provision.mark(self.place, self.src, {"waiting": "a0", "waiting-why": "持ち主の答え"}, self.g)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("a0", out)
        self.assertIn("持ち主の答え", out)   # 回答待ちの訳（company.waiting-why）を出す
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") in (wake.SAY, "nudged")], [])
        self.assertEqual((self.prompts(), self.stopped), ([], []))

    def test_nudge_idle_stops_for_a_department_without_a_name_even_in_a_dry_run(self) -> None:
        # 部署の名前（company.name）が無いと待ち受けの宛先が作れない: --dry-run でも「ログに置く」と言わずに 1 で止める
        dept = department(self.dept_place(), attrs=Attrs.of({"ask": "a0"}))
        n = nudges._Nudge(dept, "調べ", None, wakequeue.Spot(self.inbox, self.dept_place()), convos.Talks([], self.ports, {}, self.src),
                          "idle_holder", {"task": None, "waiting": False, "waiting_why": None, "away": False, "queue": 0}, [], dry_run=True)
        with mock.patch.object(convos, "busy_check", return_value=lambda: False):
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                rc = nudges.nudge_idle(n)
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("company.name", out.getvalue())   # 欠けた属性の名前
        self.assertIn("a0", out.getvalue())

    def test_nudge_does_not_restart_a_talk_opened_by_hand_in_front(self) -> None:
        # 窓の前に居るのが attach の画面でなく、人が --resume で開いた会話なら、起動し直しても前の会話が残り、同じ会話が 2 つ動く
        self.listening_department()
        self.input_holds()
        self.held_for("窓を確かめられない")
        self.ports.term.front[self.window] = ["claude-a1", "--resume", "s-dept"]
        self.nudge(1)
        self.assertEqual(self.stopped, [])
        self.assertEqual([r["status"] for r in self.logged("nudged")], ["failed"])

    def test_nudge_leaves_the_window_as_it_is_when_the_talk_cannot_be_restarted(self) -> None:
        # claude が起動し直すのを断れば、窓の画面には触らず、動かせなかったとログに残す
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "held", "place": self.place, "session": SessionId("s"), "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable(ok=False)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.attaches()), (1, [], []), out)
        self.assertIn(self.window, self.ports.term.talking)
        self.assertIn("respawn failed", out)   # claude の答え
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a1", "failed")])

    def test_nudge_does_not_restart_a_talk_whose_turn_the_list_says_is_running(self) -> None:
        # 窓の画面が手すきに見えても、会話の一覧がターンの途中（busy）と言えば起動し直さない
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "held", "place": self.place, "session": SessionId("s"), "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "status": "busy"} if x.get("sessionId") == "s-dept" else x
            for x in listed(config_dir, include_done)]
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped, self.attaches()), (1, [], [], []), out)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])

    def test_nudge_says_so_when_the_window_does_not_return_to_the_shell(self) -> None:
        # 起動し直しても窓にシェルが戻らなければ、attach を打たず、前に居る物を訳に出して failed で残す
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "held", "place": self.place, "session": SessionId("s"), "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        self.ports.term.end_attach = lambda job: None
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped, self.attaches()), (1, [], ["d"], []), out)
        self.assertIn(self.window, out)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])

    def test_say_to_the_front_desk_without_a_listener_never_revives_or_restarts_it(self) -> None:
        # 窓口は手前の会話なので、窓に会話が居なくても attach を打たず、裏で起動し直しもしない
        ports = BarePorts()   # 窓にも一覧にも触れば落ちる
        said = posts.handoff(department("/x", attrs=Attrs.of({"role": "窓口"}), head_office=True), None, None,
                             wakequeue.Spot(InboxDir("/i"), GitDir("/g")), convos.Talks([], ports, {}))
        self.assertTrue(said)

    def test_nudge_does_not_restart_a_talk_that_left_background_tasks(self) -> None:
        # 前のターンが裏の処理を残した会話は、止めるとその処理が消えるので起動し直さない（処理が終われば知らせでターンが回る）
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": AskId("a1"), "line": "a1"})
        deliver.log(self.inbox, {"id": AskId("a1"), "kind": "held", "place": self.place, "session": SessionId("s"), "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        wakestate.waiting_note(self.inbox, self.dept_place(), wakestate.EndedTurn(SessionId("s-dept"), AskId("a0"), ["t1"], time.time()))
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped, self.attaches()), (1, [], [], []), out)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])


if __name__ == "__main__":
    unittest.main()
