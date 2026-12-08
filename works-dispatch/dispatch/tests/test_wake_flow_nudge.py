"""--ask・--deliver・--nudge が、宛先の待ち受けの居る部署にログの知らせで届ける道（上）: 待ち受けへの依頼・--nudge。"""

import io
import json
import os
import time
import types
import unittest
from unittest import mock

import nudges
import says
import convos
import wake_window
import unstick
from ports import chat_talk
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, wake
from . import scratch
from .wake_cases import dead_pid, busy_reason, FlowBase


class WakeFlowNudge(FlowBase):
    """--ask と --nudge が、宛先の待ち受けの居る部署には窓に打たずにログの知らせで届ける。"""

    def test_ask_to_a_listening_department_queues_and_says_so(self):
        to = self.listen("調べ", self.dept_place())
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("prompt", "run")], [])
        notice, rec = deliver.records(self.inbox)
        self.assertEqual((notice["to"], notice["kind"], notice["id"]), (to, wake.QUEUED, rec["id"]))
        self.assertEqual((rec["status"], rec["to"]["wake"]), ("queued", to))
        (item,) = wakequeue.queued(self.inbox, self.dept_place())
        for given in (rec["id"], "desk", "これを調べて"):   # タスク番号・依頼元・本文が渡す 1 行に出る
            self.assertIn(given, item["line"])
        self.assertEqual((item["marks"]["ask"], item["marks"]["boss"]), (rec["id"], "desk"))
        self.assertNotIn("ask", self.g.worktree_attrs(self.place))   # 属性は待ち受けが渡すときに書く
        self.assertIn(rec["id"], out)
        self.assertIn(rec["detail"], out)   # ログに残した訳と同じ物を出す

    def restartable(self, stop_ok=True):
        """部署の裏の会話を止めて attach で戻せる形。窓は attach の画面で、Ctrl+Z の後の Esc でシェルに戻り、attach を打つと会話が戻る。
        止めた会話の id は self.stopped に残り、会話の一覧ではその会話が stopped に替わる。"""
        h = self.ports.term
        self.stopped = []
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys, real_run, listed = h.send_keys, h.run, self.ports.list_sessions

        def keys(pane, *k):
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)

        def run(pane, command):
            real_run(pane, command)
            if " attach " in command:
                h.talking.add(pane)
                h.front[pane] = command.split()

        def stop(cdir, job):
            if not stop_ok:
                return False, "No job matching"
            self.stopped.append(job)
            return True, ""
        h.send_keys, h.run, self.ports.stop_session = keys, run, stop
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {**x, "state": "stopped"} if x.get("sessionId") in self.stopped else x for x in listed(cdir, include_done)]

    def attaches(self):
        return [w[2] for w in self.ports.term.writes if w[0] == "run" and " attach " in w[2]]

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_ask_to_a_stopped_department_without_a_running_waiter_says_so(self):
        self.listen("調べ", self.dept_place())
        mark = wakemark.read_mark(self.inbox, self.dept_place())
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)   # 会話は生きているが、待ち受けの台本が居ない
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"   # 手の空いた窓（入力フィールドが空）
        self.restartable()
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn(unstick.STALLED, out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 1)
        # 持ち主に打たせず、窓にも打たずに、裏の会話を止めて attach で起動し直す（戻った会話の始まりの待ち受けが渡す。タスク番号 9dccfe）
        self.assertEqual((self.prompts(), self.stopped, self.attaches()), ([], ["s-dept"], ["claude-a1 attach d"]))
        self.assertIn("s-dept", out)
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["why"], r["id"], r["status"]) for r in nudged],
                         [(unstick.STALLED, wakequeue.queued(self.inbox, self.dept_place())[0]["id"], "restarted")])

    def test_nudge_moves_a_held_department_and_leaves_a_typing_window_alone(self):
        with self.subTest('止まっていない部署と、すぐ替わる訳で待つ部署は動かさない'):
            self.listen("調べ", self.dept_place())
            provision.mark(self.place, self.src, {"ask": "a0", "delivered": "a0"}, self.g)
            self.restartable()
            rc, out = self.main(self.src, "--nudge", "調べ")
            self.assertEqual((rc, self.prompts(), self.stopped), (0, [], []), out)
            self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], [], out)   # 止まっていないので動かした記録も無い
            wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
            deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s",
                                     "detail": f"前の会話を空にできないので渡さずに待つ（{busy_reason(self.place)}）"})
            rc, out = self.main(self.src, "--nudge", "調べ")
            self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)   # すぐ替わる訳なら動かさない（待ち受けの /clear とぶつけない）
            self.assertIn(busy_reason(self.place), out)   # ログの held の訳を出す
            self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], [], out)   # すぐ替わる訳では動かした記録も残さない
        # 子の回答待ち・裏の処理で止めるのは古い版の待ち受けだけなので、起動し直して今の版で数え直させる（2026-10-18 の割り振り）
        with self.subTest('子の回答待ち・裏の処理で止めるのは古い版の待ち受けだけなので、起動し直して今の版'):
            self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
            for detail in ("子のタスクの返事を待っている（タスク番号 c1）", wake_window.NOT_CLEARED_BACKGROUND):
                deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": detail})
                rc, out = self.main(self.src, "--nudge", "調べ")
                self.assertEqual((rc, self.prompts(), self.stopped), (0, [], ["s-dept"]), out)
                self.stopped.clear()
            deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": "窓を確かめられない"})
            provision.mark(self.place, self.src, {"rest": "s"}, self.g)
            self.ports.term.screen = f"{'─' * 20}\n❯ 打ちかけ\n{'─' * 20}\n"
            rc, out = self.main(self.src, "--nudge", "調べ")
            self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)   # 人の打ちかけの字を消さない（attach の画面を閉じると消える）
            self.assertIn(self.window, out)
            self.assertIn("--nudge 調べ", out)   # 字を送るか消してから打ち直すコマンド
            self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"][-1], "failed")
            self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
            rc, out = self.main(self.src, "--nudge", "調べ")
            self.assertEqual(rc, 0, out)
            self.assertIn("窓を確かめられない", out)   # ログの held の訳を出す
            self.assertEqual((self.prompts(), self.stopped), ([], ["s-dept"]))
            self.assertEqual(self.g.worktree_attrs(self.place).get("rest"), "s")   # 字を打たないので区切りの印は外れない

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_nudge_restarts_over_a_clear_the_gone_watcher_left_unsent_but_not_over_other_text(self):
        # 渡す待ち受けが居ないまま、待ち受けが打った /clear が入力フィールドに残った（送り直す者が居ない）: attach の画面を閉じると
        # 消えるので、そのまま起動し直す。前の会話で打った物（人の字かもしれない）が残るときは起動し直さない
        self.listen("調べ", self.dept_place())
        mark = wakemark.read_mark(self.inbox, self.dept_place())
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)
        provision.mark(self.place, self.src, {"ask": "a0", "delivered": "a0", "session": "s-dept", wakenames.CLEAR_TYPED: "s0"}, self.g)
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
        self.restartable()
        self.ports.term.screen = f"{'─' * 20}\n❯ /clear [name]\n{'─' * 20}\n"
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)
        self.assertFalse([w for w in self.ports.term.writes if w[0] == "send_keys"])
        provision.mark(self.place, self.src, {wakenames.CLEAR_TYPED: "s-dept"}, self.g)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped), (0, [], ["s-dept"]), out)

    def test_a_gone_talk_holding_an_ask_is_stalled_and_nudge_says_how_to_move_it(self):
        # 受けたままのタスクを持つ会話（company.session）が会話の一覧から消え、窓には別の会話が居る: 待ち受けを張る者が居ないので
        # 止まっていると見分ける。起動し直しても別の会話には待ち受けが張られないので動かさず、動かす手を出す（2026-10-31 の
        # guided-resolver の本社。タスク 8908ab）
        with self.subTest('受けたままのタスクを持つ会話が消え、窓に別の会話が居れば動かさない'):
            provision.mark(self.place, self.src, {"ask": "a0"}, self.g)   # 受けたまま、結果報告していない
            wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
            for p in self.ports.term._panes:
                if p["pane_id"] == self.window:
                    p["agent_session"] = "s-other"
            living = self.ports.list_sessions
            self.ports.list_sessions = lambda cdir, include_done=False: [s for s in living(cdir, include_done) if s["sessionId"] != "s-dept"]
            self.restartable()
            self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
            rc, out = self.main(self.src, "--tree")
            self.assertIn(unstick.STALLED, out)
            self.assertIn("--nudge 調べ --dry-run", out)
            rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
            self.assertEqual((rc, self.prompts()), (0, []), out)
            for given in (unstick.STALLED, "a0", "s-dept", self.window, "s-other"):   # 受けたままのタスク・居ない会話・窓とその会話
                self.assertIn(given, out)
            rc, out = self.main(self.src, "--nudge", "調べ")
            self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)
            self.assertIn("s-other", out)
            nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
            self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a1", "failed")])
        # 窓の会話の印が無い（herdr が落とした）形は、部署の会話を止めて attach で起動し直す
        with self.subTest('窓の会話の印が無い'):
            for p in self.ports.term._panes:
                if p["pane_id"] == self.window:
                    p["agent_session"] = None
            rc, out = self.main(self.src, "--nudge", "調べ")   # 動き出したかは偽の一覧が s-dept でしか見せないので見ない
            self.assertEqual((self.prompts(), self.stopped), ([], ["s-dept"]), out)
        # 会話が一覧に居れば、受けたままのタスクの間はターンの終わりに張られるので、順番待ちは止まっていない。手の空いた会話には、
        # 受けたままのタスクの結果報告を促す（nudge_idle。タスク番号 ba1e73）
        with self.subTest('会話が一覧に居れば、受けたままのタスクの間はターンの終わりに張られるので、順番待ち'):
            self.ports.list_sessions = living
            with mock.patch.object(nudges, "nudge_idle", wraps=nudges.nudge_idle) as idle:
                rc, out = self.main(self.src, "--nudge", "調べ", "--dry-run")
            self.assertEqual((rc, idle.call_count), (0, 1), out)
            self.assertNotIn(unstick.STALLED, out)
            self.assertIn("a0", out)

    def idle_holder(self, state="blocked", status="idle", said="この 1 コマンドを打ってください: git checkout tools/hook.py"):
        """部署がタスク番号 a0 を結果報告しないまま手を空けた形（会話の一覧の state・status を替える）。会話の記録の終わりに said の答えを置く。"""
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {**x, "state": state, "status": status} if x.get("sessionId") == "s-dept" else x for x in listed(cdir, include_done)]
        talks = scratch()
        with open(os.path.join(talks, "s-dept.jsonl"), "w", encoding="utf-8") as f:
            for row in ({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}},
                        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        patcher = mock.patch.object(chat_talk, "talk_dir", lambda cdir, cwd, env=None: talks)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nudge_prompts_an_idle_department_that_holds_an_ask_through_its_waiter(self):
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
        self.assertIn("--deliver", said["text"])
        # 落ちていない会話への促し（fell が偽）の文で、落ちて戻った会話への促しの文でない（頭の時刻は比べない）
        self.assertTrue(said["text"].endswith(convos.nudge_line("a0", "desk", fell=False).split(": ", 1)[1]), said["text"])
        self.assertFalse(said["text"].endswith(convos.nudge_line("a0", "desk", fell=True).split(": ", 1)[1]), said["text"])
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a0", "noticed")])

    @unittest.skipIf(os.name == "nt", "Windows は会話と待ち受けを同じ印の更新の新しさで見るので、会話だけ生きている形を作れない")
    def test_nudge_restarts_an_idle_department_that_holds_an_ask_without_a_waiter(self):
        # 待ち受けが居なければ、促しの 1 行をログに置いてから、窓に字を打たずに裏の会話を起動し直す（戻った会話の始まりの待ち受けが渡す）
        self.listen("調べ", self.dept_place())
        mark = wakemark.read_mark(self.inbox, self.dept_place())
        with open(wakemark.mark_path(self.inbox, self.dept_place()), "w", encoding="utf-8") as f:
            json.dump({**mark, "pid": dead_pid()}, f)
        self.idle_holder(state="done")
        self.restartable()
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("この 1 コマンドを打ってください", out)   # 人の返事を待っていない（state が done）なら問いは出さない
        self.assertEqual((self.prompts(), self.stopped, self.attaches()), ([], ["s-dept"], ["claude-a1 attach d"]))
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

    def test_nudge_leaves_a_holder_mid_turn_or_waiting_for_an_answer_alone(self):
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

    def test_nudge_idle_stops_for_a_department_without_a_name_even_in_a_dry_run(self):
        # 部署の名前（company.name）が無いと待ち受けの宛先が作れない: --dry-run でも「ログに置く」と言わずに 1 で止める
        a = types.SimpleNamespace(dry_run=True)
        dept = {"path": self.dept_place(), "attrs": {"ask": "a0"}}
        with mock.patch.object(convos, "busy_check", lambda *x: (lambda: False)):
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                rc = nudges.nudge_idle(a, dept, "調べ", self.inbox, self.dept_place(), [], self.ports, {}, self.src, [], None)
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("company.name", out.getvalue())   # 欠けた属性の名前
        self.assertIn("a0", out.getvalue())

    def test_nudge_puts_the_window_back_when_the_talk_cannot_be_stopped(self):
        # 裏の会話を止められなければ、シェルに戻した窓を attach で戻し、動かせなかったとログに残す
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
        deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable(stop_ok=False)
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.attaches()), (1, [], ["claude-a1 attach d"]), out)
        self.assertIn("s-dept", out)
        self.assertIn("No job matching", out)   # 止める口の答え
        nudged = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual([(r["id"], r["status"]) for r in nudged], [("a1", "failed")])

    def test_nudge_does_not_stop_a_talk_whose_turn_starts_while_the_window_is_detached(self):
        # 窓を見てから attach の画面を外す間にターンが始まれば（会話の一覧の busy）、止めずに窓を attach で戻す
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
        deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        h, listed = self.ports.term, self.ports.list_sessions
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {**x, "status": "busy"} if x.get("sessionId") == "s-dept" and self.window not in h.talking else x
            for x in listed(cdir, include_done)]
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped, self.attaches()), (1, [], [], ["claude-a1 attach d"]), out)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])

    def test_nudge_puts_the_window_back_when_the_window_does_not_return_to_the_shell(self):
        # attach の画面を外してもシェルが前に出なければ、止めずに終え、窓を attach で戻そうとする（会話もシェルも居ない窓を残さない）
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
        deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        h, keys = self.ports.term, self.ports.term.send_keys
        h.send_keys = lambda pane, *k: (keys(pane, *k), h.talking.add(pane))   # 会話の一覧の画面が残り、シェルが前に出ない
        backs, real = [], convos.revive

        def revive(*args, **kw):
            backs.append(real(*args, **kw))
            return backs[-1]
        with mock.patch.object(convos, "revive", revive):
            rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped), (1, [], []), out)
        self.assertIn(self.window, out)
        self.assertEqual([b[0] for b in backs], [None])   # 窓を attach で戻そうとして、戻せなかった
        self.assertIn(backs[0][1], out)   # 戻せなかった訳を出す
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])

    def test_say_to_the_front_desk_without_a_listener_never_revives_or_restarts_it(self):
        # 窓口は手前の会話なので、窓に会話が居なくても attach を打たず、裏で起動し直しもしない
        ports = types.SimpleNamespace(term=None)   # 窓にも一覧にも触れば落ちる
        said = says._say_handoff({"head_office": True, "attrs": {"role": "窓口"}, "path": "/x"}, False, None, False,
                                   "/i", "/g", [], ports, {}, None)
        self.assertTrue(said)
        plain = says._say_handoff({"head_office": True, "attrs": {}, "path": "/x"}, False, None, True, "/i", "/g", [], ports, {}, None)
        self.assertNotEqual(said, plain)   # 役の無い会話の渡り方と取り違えない

    def test_nudge_does_not_restart_a_talk_that_left_background_tasks(self):
        # 前のターンが裏の処理を残した会話は、止めるとその処理が消えるので起動し直さない（処理が終われば知らせでターンが回る）
        self.listen("調べ", self.dept_place())
        wakequeue.enqueue(self.inbox, self.dept_place(), {"id": "a1", "line": "a1"})
        deliver.log(self.inbox, {"id": "a1", "kind": "held", "place": self.place, "session": "s", "detail": "子のタスクの返事を待っている（タスク番号 c1）"})
        wakestate.waiting_note(self.inbox, self.dept_place(), "s-dept", "a0", ["t1"], time.time())
        self.ports.term.screen = f"{'─' * 20}\n❯ \n{'─' * 20}\n"
        self.restartable()
        rc, out = self.main(self.src, "--nudge", "調べ")
        self.assertEqual((rc, self.prompts(), self.stopped, self.attaches()), (1, [], [], []), out)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "nudged"], ["failed"])


if __name__ == "__main__":
    unittest.main()
