"""PR ごとの場所の一生を 1 つのコマンドで回す（設計書のセクション 2 の 3・セクション 3 の片付け）。
- 自分が作者でレビュアーの付いていない PR は、一覧からは開かない（--pr で指せば開く）
- PR は、組み込みの役「PR」の部署（名前 #<番号>）として開く
- 部署の会話の開いている PR は、自分以外の動きが前に送った時より後に有り、会話が手すきでローカルの作業も無ければ、会話を --move と同じ
  手で止めてペインを畳み、同じ場所（checkout）に新しい部署の会話を立てて /catchup から送り直す
- 自分の番でなくなった開いている PR の部署は、会話が手すきでローカルの作業も無ければ窓だけを閉じる（会話と worktree は残す）
- 閉じた PR の部署は --retire と同じ手で畳む。部署でない閉じた PR の場所は、会話が居なければ消し、居れば残して名指す。元の clone の
  linked worktree だけを見る
- 1 ターン目の終わりは Claude Code 自身の状態で見る（herdr の画面の見立てだけに頼らない）
"""

import json
import os
import pathlib
import subprocess
import unittest

from deptattrs import Attrs
from .test_launch_turn import CATCHUP, SECOND
from .test_launch_turn import FakeHerdr as TurnHerdr
import catchup_sent
from kit import filex
import ghx
from nodes import fresh, turn
from . import scratch
from .lifecycle_cases import session


class Decide(unittest.TestCase):
    def test_news_after_the_last_send_refreshes(self):
        self.assertEqual(fresh.decide(session(), {"last_other": 300.0}, fresh.Sent(200.0), fresh.Local(True, False)), "refresh")

    def test_no_news_since_the_later_of_send_and_start_keeps_the_session(self):
        self.assertEqual(fresh.decide(session(started=400.0), {"last_other": 300.0}, fresh.Sent(200.0), fresh.Local(True, False)), "no_news")
        self.assertEqual(fresh.decide(session(), {"last_other": 150.0}, fresh.Sent(200.0), fresh.Local(True, False)), "no_news")
        self.assertEqual(fresh.decide(session(), {"last_other": None}, fresh.Sent(None), fresh.Local(True, False)), "no_news")

    def test_a_moved_head_is_news_even_without_newer_activity(self):
        # 作者の push（force-push で古い時刻の commit が来ても）。会話の無い PR の判断（quiet_since_sent）と同じ見方
        moved = {"last_other": 150.0, "head_sha": "b" * 40}
        self.assertEqual(fresh.decide(session(), moved, fresh.Sent(200.0, "a" * 40), fresh.Local(True, False)), "refresh")
        self.assertEqual(fresh.decide(session(), moved, fresh.Sent(200.0, "b" * 40), fresh.Local(True, False)), "no_news")
        self.assertEqual(fresh.decide(session(), moved, fresh.Sent(200.0), fresh.Local(True, False)), "no_news")   # 古い控え（head 無し）
        self.assertEqual(fresh.decide(session("busy"), moved, fresh.Sent(200.0, "a" * 40), fresh.Local(True, False)), "busy")

    def test_a_named_pr_is_refreshed_without_news_but_never_over_work(self):
        # --pr で名指した PR は、相手の新しい返事が無くても立て直す（タスク 2d6839）。作業中とローカルの作業は名指しでも守る
        self.assertEqual(fresh.decide(session(), {}, fresh.Sent(200.0), fresh.Local(True, False), named=True), "refresh")
        self.assertEqual(fresh.decide(session("busy"), {}, fresh.Sent(200.0), fresh.Local(True, False), named=True), "busy")
        self.assertEqual(fresh.decide(session(), {}, fresh.Sent(200.0), fresh.Local(False, False), named=True), "dirty")
        self.assertEqual(fresh.decide(session(), {}, fresh.Sent(200.0), fresh.Local(True, True), named=True), "unpushed")

    def test_busy_or_local_work_is_never_refreshed(self):
        news = {"last_other": 999.0}
        self.assertEqual(fresh.decide(session("busy"), news, fresh.Sent(None), fresh.Local(True, False)), "busy")
        self.assertEqual(fresh.decide(session(), news, fresh.Sent(None), fresh.Local(False, False)), "dirty")
        self.assertEqual(fresh.decide(session(), news, fresh.Sent(None), fresh.Local(True, True)), "unpushed")

    def test_inside_follows_symlinks_like_clean(self):
        import os
        real = pathlib.Path(scratch()).resolve()
        (real / "feat-1").mkdir()
        link = pathlib.Path(scratch()) / "w"
        os.symlink(real, link)
        self.assertTrue(filex.inside(str(real / "feat-1" / "sub"), str(link / "feat-1")))
        self.assertFalse(filex.inside(str(real / "feat-10"), str(link / "feat-1")))

    def test_own_pr_without_reviewers_is_held(self):
        self.assertTrue(fresh.own_unreviewed({"role": "implementer"}, {"reviewers": False}))
        self.assertFalse(fresh.own_unreviewed({"role": "implementer"}, {"reviewers": True}))
        self.assertFalse(fresh.own_unreviewed({"role": "reviewer"}, {"reviewers": False}))


class Activity(unittest.TestCase):
    def run_with(self, pull):
        def runner(argv, env=None):
            return subprocess.CompletedProcess(argv, 0, json.dumps({"data": {"repository": {"pullRequest": pull}}}), "")
        return ghx.pr_activity("o/r", 1, "me", runner=runner)

    def test_bots_are_neither_reviewers_nor_news(self):
        got = self.run_with({
            "author": {"login": "me"},
            "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "Bot"}}]},
            "reviews": {"nodes": [{"author": {"__typename": "Bot", "login": "copilot-pull-request-reviewer"},
                                   "submittedAt": "2026-10-15T01:00:00Z"}]},
            "comments": {"nodes": [{"author": {"__typename": "Bot", "login": "ci"}, "createdAt": "2026-10-15T02:00:00Z"}]},
            "commits": {"nodes": []}})
        self.assertEqual(got, {"reviewers": False, "last_other": None, "head_sha": None})

    def test_people_count_and_my_own_moves_do_not(self):
        got = self.run_with({
            "author": {"login": "me"},
            "reviewRequests": {"nodes": []},
            "reviews": {"nodes": [{"author": {"__typename": "User", "login": "ann"}, "submittedAt": "2026-10-15T01:00:00Z"},
                                  {"author": {"__typename": "User", "login": "me"}, "submittedAt": "2026-10-15T05:00:00Z"}]},
            "comments": {"nodes": []},
            "commits": {"nodes": [{"commit": {"committedDate": "2026-10-15T06:00:00Z",
                                              "authors": {"nodes": [{"user": {"login": "me"}}]}}}]}})
        self.assertTrue(got["reviewers"])
        self.assertEqual(got["last_other"], 1792026000.0)

    def test_head_of_the_pr_is_read(self):
        got = self.run_with({"author": {"login": "me"}, "headRefOid": "c" * 40, "reviewRequests": {"nodes": []},
                             "reviews": {"nodes": []}, "comments": {"nodes": []}, "commits": {"nodes": []}})
        self.assertEqual(got["head_sha"], "c" * 40)

    def test_a_pending_request_to_a_person_is_a_reviewer(self):
        got = self.run_with({"author": {"login": "me"},
                             "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User"}}]},
                             "reviews": {"nodes": []}, "comments": {"nodes": []}, "commits": {"nodes": []}})
        self.assertTrue(got["reviewers"])


class TurnEnd(unittest.TestCase):
    def test_turn_end_comes_from_claude_not_from_the_herdr_screen(self):
        # herdr は「動き出した」だけを返し、終わりは Claude Code が idle を返した所（herdr が作業中と見続けても進む）
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})
        states = iter(["busy", "busy", "idle"])
        got = turn.catchup_then_second(turn.Talk("p", h, state=lambda: next(states), pause=lambda: None), 7, SECOND, catchup=CATCHUP)
        self.assertEqual(got, "sent")
        prompts = [c for c in h.calls if c[0] == "prompt"]
        self.assertEqual([c[2] for c in prompts], [f"{CATCHUP} 7", turn.with_carry(SECOND, CATCHUP)])

    def test_blocked_on_screen_stops_before_the_second_turn(self):
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "blocked"})
        got = turn.catchup_then_second(turn.Talk("p", h, state=lambda: "busy", pause=lambda: None), 7, SECOND, catchup=CATCHUP)
        self.assertEqual(got, "blocked")
        self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), 1)

    def test_waiting_from_claude_stops_before_the_second_turn(self):
        # Claude Code が waiting（確かめの画面で人の答えを待つ）を返せば、herdr が作業中と見ていても blocked で止める
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})
        got = turn.catchup_then_second(turn.Talk("p", h, state=lambda: "waiting", pause=lambda: None), 7, SECOND, catchup=CATCHUP)
        self.assertEqual(got, "blocked")
        self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), 1)

    def test_a_pane_that_goes_away_during_the_first_turn_is_send_failed(self):
        # 1 ターン目の間に窓が閉じると herdr が Error を投げる。dispatch の全体を traceback で止めず、その PR を send_failed にする
        h = TurnHerdr(prompts=["working"], agent={"agent": "claude", "agent_status": "working"})

        def gone(pane):
            raise TurnHerdr.Error(["herdr", "agent"], "pane_not_found")
        h.agent = gone
        got = turn.catchup_then_second(turn.Talk("p", h, state=lambda: "busy", pause=lambda: None), 7, SECOND, catchup=CATCHUP)
        self.assertEqual(got, "send_failed")


class SentRecord(unittest.TestCase):
    """PR の部署に /catchup を送った控え（部署の属性。catchup_sent.sent_marks で書き、sent_of で読む）。"""

    def test_marks_round_trip_through_the_departments_attrs(self):
        for via, listed, open_only in ((catchup_sent.LISTING, True, False), (catchup_sent.OPEN_ONLY, False, True), (None, False, False)):
            with self.subTest(via=via):
                marks = catchup_sent.sent_marks(12.5, "h1", via)
                attrs = {k: v for k, v in marks.items() if v is not None}   # provision.mark は値が None の属性を消す
                self.assertEqual(catchup_sent.sent_of(Attrs.of(attrs)), {"at": 12.5, "head": "h1", "listed": listed, "open_only": open_only})
        self.assertEqual(catchup_sent.sent_of(Attrs.of({})), {"at": None, "head": None, "listed": False, "open_only": False})
        self.assertIsNone(catchup_sent.sent_of(Attrs.of({catchup_sent.SENT_AT: "壊れた"}))["at"])   # 読めない時刻は送っていない扱い（開く側に倒す）


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
