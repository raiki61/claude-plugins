"""--move --if-limited（上限で止まったときの待ち・移し）の試験。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import shutil
import typing

import limit_hook
import movehold
import movetext
import roster
import deliver_target
from ports import term
import wakenames
from nodes import deliver, provision, wake
from .portstubs import swap, swap_start
from .move_cases import MoveWorld
from .typed import given

if typing.TYPE_CHECKING:
    from typing import Any
    from asktypes import Target
    from vendor.multi_account_lib.usage import Snapshot


class MoveIfLimited(MoveWorld):
    def test_if_limited_waits_while_the_account_is_under_its_limit_then_goes_on_in_the_same_talk(self) -> None:
        # 一時の混み合い（同時の要求の超過など）では移さないが、止まった会話を放っておかず、待ってから同じ会話に続きの知らせを渡す
        # （前は「移さない」で終わり、部署が止まったまま残った。タスク番号 e33748 の穴）。窓には打たず、ログに知らせを置いて、止まった会話を
        # 裏で起動し直し（attach で戻す）、始まりの待ち受けに渡させる（タスク番号 7714db）
        self.attach_comes_back()
        under: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}
        self.ports.limits_seq = [under, under]
        self.ports.term.screen = self.READY
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "ask": "q1", "rest": "s-dept"}, self.g)
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual((seen, self.stopped), ([], []))   # 移さず、止めもせず、同じアカウントのまま起動し直して attach で戻す
        self.assertIn(("run", self.window, "claude-a1 respawn d"), self.ports.term.writes)
        self.assertEqual(self.ports.slept, [movehold.WAIT])
        self.assertEqual((self.typed_lines(), self.go_on_notices()), ([], [movehold.GO_ON.format(account="a1")]))
        (say,) = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertEqual(say["to"], "src/調べ")
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") in ("moved", "nudged")]
        self.assertEqual([(r["kind"], r["status"]) for r in rows], [("moved", movehold.WAITING), ("nudged", "restarted")])
        self.assertEqual((rows[0]["why"], rows[1]["id"]), (movetext.LIMITED, "q1"))
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(wakenames.LIMIT_HOLD, attrs)
        self.assertIn("窓には打たない", out)

    def test_if_limited_dry_run_only_says_it_would_wait(self) -> None:
        self.ports.limits_seq = [{"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}]
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("移さない", out)
        self.assertFalse(self.ports.slept)

    def test_if_limited_does_not_move_on_an_old_snapshot_under_the_limit(self) -> None:
        # 取り直しが止まって控えが古くても、最後の値が上限の下なら一時の混み合いと見る（古いと「分からない」になり、移っていた）
        old: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10, "updated_at": 1},
                      "seven_day": {"used_percentage": 20, "updated_at": 1}}, "a2": None}
        self.ports.limits_seq = [old, old]
        self.ports.now = lambda: 1_800_000_000
        self.ports.term.screen = self.READY
        self.attach_comes_back()
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("一時の混み合いと見る", out)
        self.assertEqual((seen, self.typed_lines(), self.go_on_notices()), ([], [], [movehold.GO_ON.format(account="a1")]))

    def test_if_limited_with_no_other_account_waits_and_moves_once_one_has_room(self) -> None:
        # 移る先が無くても止めたままにせず、ほかのアカウントが空く時刻（ここでは a2 の 5 時間の枠の切り替わり）まで待って移す
        full: Snapshot = {"five_hour": {"used_percentage": 100, "resets_at": 1_800_007_200}, "seven_day": {"used_percentage": 50}}
        now = 1_800_000_000
        self.ports.now = lambda: now
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": full, "a2": {"five_hour": {"used_percentage": 0}}}]
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d"}, self.g)
        seen, task = self.fake_task()
        self.ports.on_sleep = self.ends_well_after(seen)
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("移れるアカウントが無い", out)
        # 空く時刻が最長の間より先なら、最長の間で見直す。移した後も、新しい会話の初めのターンが断られないかを 1 度見る
        self.assertEqual(self.ports.slept, [movehold.LONGEST, movehold.WAIT])
        self.assertTrue(self.held[0])
        self.assertIn("待つのをやめた", out)
        self.assertEqual([x["ns"].only_account for x in seen], ["a2"])
        for account in ("a1", "a2"):   # 前のアカウントと移った先を名指す（文の分かれは FirstText が見る）
            self.assertIn(account, seen[0]["brief"])
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual([(r["status"], r["to"]) for r in rows], [(movehold.WAITING, None), ("done", "a2")])
        self.assertEqual(rows[-1]["why"], movetext.LIMITED)
        self.assertNotIn(wakenames.LIMIT_HOLD, self.g.worktree_attrs(self.place))

    def test_if_limited_stops_waiting_when_the_wait_mark_changes(self) -> None:
        # 待つ間に、会話のターンが誤りなく終わった（印が外れる）か、後から止まった回の --move が待ちを引き継いだ（印を書き替える）ら、
        # 打たずにやめる
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        for after in (None, "1-1"):
            with self.subTest(after=after):
                self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": None, "a2": full}]
                self.ports.slept = []
                self.ports.term.screen = self.READY
                self.ports.on_sleep = lambda _s, after=after: provision.mark(self.place, self.src, {wakenames.LIMIT_HOLD: after}, self.g)
                rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
                self.assertEqual(rc, 0, out)
                self.assertIn("待つのをやめた", out)
                self.assertEqual(self.typed_lines(), [])

    def test_if_limited_stops_waiting_once_the_department_place_is_gone_and_leaves_why_in_the_ledger(self) -> None:
        # 待つ間に部署が畳まれて作業場が消えたら、宛先を引けない誤りを一時の誤りと見て待ち続けない
        # （works-factory で、畳まれた部署を 10 分ごとに約 2254 分見直し続けた。タスク番号 5b5019）
        self.assertIn("作業場が無い", given(self.gone_while_waiting(lambda: shutil.rmtree(self.place))))

    def test_if_limited_stops_waiting_once_the_department_attrs_are_gone(self) -> None:
        self.assertIn("company.role", given(self.gone_while_waiting(
            lambda: provision.mark(self.place, self.src, {"role": None}, self.g))))

    def test_if_limited_stops_on_a_changed_wait_mark_even_while_the_department_cannot_be_found(self) -> None:
        # 宛先を引けない間も、待ちの印が替われば（同じ場所に別の部署が立った・ターンが誤りなく終わった）herdr を通さずにやめる
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}]
        find = deliver_target.find_target
        waited: list[int] = []

        def mark_other(_s: float) -> None:
            waited.append(1)
            provision.mark(self.place, self.src, {wakenames.LIMIT_HOLD: "other"}, self.g)
        self.ports.on_sleep = mark_other

        def missing(*args: Any, **kw: Any) -> Target:
            if waited:
                raise deliver_target.DeliverError("「調べ」という部署が無い")
            return find(*args, **kw)
        with swap(deliver_target, "find_target", deliver_target.find_target)(missing):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("待ちの印", out)
        self.assertEqual(len(self.ports.slept), 1)
        self.assertEqual([r["status"] for r in deliver.records(self.inbox) if r.get("kind") == "moved"], [movehold.WAITING])

    def test_if_limited_keeps_waiting_while_the_department_is_there_but_cannot_be_found(self) -> None:
        # 作業場と属性が在るのに宛先を引けない（herdr の一覧の一時の抜けなど）間は、今までどおり待ち直す
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": full, "a2": full}]
        find = deliver_target.find_target
        calls: list[int] = []

        def missing(*args: Any, **kw: Any) -> Target:
            calls.append(1)
            if len(calls) == 2:
                raise deliver_target.DeliverError("「調べ」という部署が無い")
            return find(*args, **kw)

        def unmark_on_second(_s: float) -> None:
            if len(self.ports.slept) == 2:
                provision.mark(self.place, self.src, {wakenames.LIMIT_HOLD: None}, self.g)
        self.ports.on_sleep = unmark_on_second
        with swap(deliver_target, "find_target", deliver_target.find_target)(missing):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("見直せなかった（DeliverError", out)
        self.assertNotIn("消えた", out)
        self.assertEqual(len(self.ports.slept), 2)

    def test_if_limited_waits_again_over_a_typing_window_and_stops_when_the_talk_already_runs(self) -> None:
        # 持ち主の打ちかけの字に 1 行を足さない（待ち直す）。会話がもう動いていれば打たずにやめる
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": None, "a2": full}, {"a1": None, "a2": full}]
        self.ports.term.screen = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
        h = self.ports.term
        busy: list[int] = []
        h.agent = lambda target: {"agent": "claude", "agent_status": "working" if busy else "idle"}
        self.ports.on_sleep = lambda _s: busy.append(1) if len(self.ports.slept) == 2 else None
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ports.slept, [movehold.WAIT, movehold.WAIT])
        self.assertIn("入力フィールドに字（「打ちかけ」）が在る", out)
        self.assertIn("もう動いている", out)
        self.assertEqual(self.typed_lines(), [])

    def test_if_limited_goes_on_with_a_stopped_talk_whose_window_is_still_shown_working(self) -> None:
        # 画面の working がターンの後も残っているだけなら（会話の一覧は idle）、もう動いていると読んで待つのをやめず、止まった会話を続けさせる
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": full, "a2": {"five_hour": {"used_percentage": 0}}}]
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "status": "idle"} for x in self.listed_talks(config_dir, include_done)]
        self.ports.term.screen = self.READY
        self.window_says("working")
        with self.starts() as seen:
            self.ports.on_sleep = self.ends_well_after(seen)
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("もう動いている", out)
        self.assertEqual([x["ns"].only_account for x in seen], ["a2"])

    def test_if_limited_waits_longer_while_the_lines_it_typed_keep_being_refused(self) -> None:
        # 続きの知らせで続けたターンがまた断られ続ける（使用率の控えに出ない上限など）なら、渡す間を 2 倍ずつ延ばす（10 分ごとに渡し続けない）
        now = 1_800_000_000
        self.ports.now = lambda: now
        under: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}
        self.ports.limits_seq = [under, under]
        self.ports.term.screen = self.READY
        for at in (now - 1200, now - 600):
            deliver.log(self.inbox, {"id": None, "kind": "nudged", "at": at, "place": self.place, "why": movehold.GONE_ON, "status": "sent"})
        self.attach_comes_back()
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ports.slept, [movehold.WAIT * 4])
        self.assertEqual((self.typed_lines(), self.go_on_notices()), ([], [movehold.GO_ON.format(account="a1")]))

    def test_if_limited_does_not_start_again_over_a_talk_that_runs_again_after_the_wait(self) -> None:
        # 待つ間に持ち主が続きを打って会話が動き出したら、ほかのアカウントが空いても止めて起動し直さない
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": full, "a2": {"five_hour": {"used_percentage": 0}}}]
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "working" if self.ports.slept else "idle"}
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("もう動いている", out)
        self.assertEqual((seen, self.stopped), ([], []))
        self.assertNotIn(wakenames.LIMIT_HOLD, self.g.worktree_attrs(self.place))

    def test_if_limited_keeps_waiting_over_a_passing_error_and_a_failed_start(self) -> None:
        # 待つ間の一時の誤り（herdr に届かない）と、移す先で起動できなかったときは、待つのをやめずに待ち直す
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        free: Snapshot = {"five_hour": {"used_percentage": 0}}
        self.ports.limits_seq = [{"a1": full, "a2": full}, {"a1": full, "a2": free}, {"a1": full, "a2": free}]
        survey = roster.survey
        calls: list[int] = []

        def flaky(*args: Any) -> roster.Survey:
            calls.append(1)
            if len(calls) == 2:
                raise term.Error(["herdr"], "届かない")
            return survey(*args)
        seen, first = self.fake_task(rc=1)

        def task(*args: Any, **kw: Any) -> int:
            return first(*args, **kw) if len(seen) == 0 else first(*args, **kw) and 0   # 初めの起動だけ落ちる
        self.ports.on_sleep = self.ends_well_after(seen, 2)
        with swap(roster, "survey", roster.survey)(lambda *a: flaky(*a)), swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("見直せなかった", out)
        self.assertIn("待つ: アカウント a2 で起動し直せなかった", out)
        self.assertEqual(len(self.ports.slept), 4)
        self.assertEqual([x["ns"].only_account for x in seen], ["a2", "a2"])   # 起動できなかった後、待ち直して起動した
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual([r["status"] for r in rows][-1], "done")
        self.assertEqual(sum(r["status"] == movehold.WAITING for r in rows), 2)

    def test_if_limited_waits_again_when_the_line_does_not_reach_the_talk(self) -> None:
        # 止まった会話を起動し直せず続きの知らせを渡せなかった（herdr の一時の誤りなど）ら、待ちの印を残して待ち直す（止まったまま残さない）。
        # 知らせは 1 度だけ置き、待ち直した回は置き直さない
        under: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}
        self.ports.limits_seq = [under, under, under]
        self.ports.term.screen = self.READY
        tries = self.attach_comes_back(fails=1)
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertIn("続きの知らせを渡せなかった", out)
        self.assertEqual(len(tries), 2)
        self.assertEqual(self.ports.slept[0], movehold.WAIT)
        self.assertGreater(self.ports.slept[1], movehold.WAIT)   # 試した回に数えるので、待つ間が延びる
        self.assertEqual((self.typed_lines(), self.go_on_notices()), ([], [movehold.GO_ON.format(account="a1")]))
        self.assertNotIn(wakenames.LIMIT_HOLD, self.g.worktree_attrs(self.place))

    def test_if_limited_dry_run_with_no_other_account_says_it_would_wait(self) -> None:
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}]
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("待つ: 移れるアカウントが無い", out)
        self.assertFalse(self.ports.slept)

    def test_the_wait_is_not_shorter_than_the_hook_guard(self) -> None:
        # 待った後に打った 1 行がまた断られたら、フックがまた走って待ち直す（フックは同じ場所で AGAIN 秒の間は走らない）
        self.assertGreaterEqual(movehold.WAIT, limit_hook.AGAIN)
