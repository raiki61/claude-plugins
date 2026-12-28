"""順番待ちの渡し方: 輪になった待ちを解く・次の依頼を渡す条件・保留・メインブランチに追いつく・空にする前の確かめ（wake_hook・wake_check・wake_knot・wake_handoff）。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, SessionId
from taskcore.logs import InboxDir
from kit.outcome import Refused
import wake_wait
from deptattrs import Attrs
from depttypes import MainFollowed
from . import fakegit
import gitx
import placeattrs
import roleshape
import wake_check
import wake_handoff
import wake_hook
import wake_knot
import wake_spawn
import rolelaunch
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, handover, keys, provision, role, wake
from .wake_cases import ME, accounts_config, Window, HookBase
from .typed import given, noted

if typing.TYPE_CHECKING:
    from depttypes import MainLag
    from collections.abc import Sequence
    from typing import Any
    from porttypes import Payload
    from waketypes import WakeEdge, WakePlan
    from wakequeue import Found


class HookRing(HookBase):
    """互いに待つ部署の輪（wake_knot）。"""

    def dept(self, branch: str, **attrs: str | None) -> str:
        """同じ会社にもう 1 つ部署を立てる（場所を返す）。"""
        path = os.path.join(os.path.dirname(self.place), branch.replace("/", "-"))
        self.g.add_worktree(path, branch, "main")
        provision.mark(path, self.src, attrs, self.g)
        return path

    def asked(self, ask_id: str, frm: str, frm_place: str, dest: str, at: int = 2) -> None:
        """frm（場所 frm_place）が dest の部署へタスク、dest の順番待ちに積まれたまま。"""
        deliver.log(self.inbox, {"kind": "ask", "id": AskId(ask_id), "status": "queued", "at": at, "from": {"name": frm, "place": frm_place},
                                 "to": {"company": "co", "path": dest}})
        wakequeue.enqueue(self.inbox, self.repos.git_dir(dest), {"id": AskId(ask_id), "line": f"タスクです（タスク番号 {ask_id}）", "marks": {"ask": ask_id}})

    def listens(self, path: str, name: str) -> None:
        wakemark.claim(wakemark.Seat(self.inbox, self.g.admin_dir(path), [f"co/{name}"], SessionId(f"s-{name}"), 7), f"t-{name}", 0)

    @staticmethod
    def ring(edges: Sequence[WakeEdge] | None) -> list[tuple[str, str, str]]:
        """knot の返りから、場所を除いた (タスク番号, 頼んだ部署, 積まれた部署) の並び。"""
        return [e[:3] for e in given(edges)]

    def test_two_held_departments_waiting_on_each_other_untie_the_oldest_ask_of_the_ring(self) -> None:
        # 調べは点検への c1 の返事を、点検は調べへの q1 の返事を、どちらも今のタスクを結果報告せずに待ち、順番待ちを渡さない（2026-10-18 の my_notes）
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other = self.dept("dept/b", **held, name="点検", ask="b0")
        self.asked(AskId("20261018-000001-c00001"), "調べ", self.place, other)
        self.asked(AskId("20261018-000002-q00002"), "点検", other, self.place)
        tied: list[Sequence[WakeEdge]] = []
        done = os.path.join(self.inbox, "take.done")
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(unknot=lambda got, edges: noted(tied, edges, (edges[0][0], wake_spawn._DoneFile(done)))),
                                   sight=placeattrs.Sight(now=lambda: 5))
        self.assertIsNone(check())
        self.assertEqual(tied, [], "点検の待ち受けが居ない間は、点検は止まっていると見ない")
        self.listens(other, "点検")
        self.assertIsNone(check())   # 輪をほどいても、結果報告していないタスクが在る間は次を渡さない
        self.assertEqual([self.ring(e) for e in tied], [[(AskId("20261018-000001-c00001"), "調べ", "点検"), (AskId("20261018-000002-q00002"), "点検", "調べ")]])
        self.assertEqual(tied[0][0][3], os.path.realpath(other))   # 回すタスクが積まれた部署の場所
        check()
        self.assertEqual(len(tied), 1, "回した --take が終わらない間・0 で終わった後は、同じタスクを回し直さない")
        pathlib.Path(done).write_text("0\n")
        check()
        self.assertEqual(len(tied), 1)
        pathlib.Path(done).write_text("2\n")   # ほかの待ち受けと取り合って負けた・頼み直せずに戻した
        for _ in range(5):
            check()
        self.assertEqual(len(tied), wake_check.UNTIE_TRIES, "0 以外で終わったら、上限まで回し直す")

    def test_a_failure_while_looking_for_a_ring_does_not_stop_the_listener(self) -> None:
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other = self.dept("dept/b", **held, name="点検", ask="b0")
        self.asked("c1", "調べ", self.place, other)
        self.asked("q1", "点検", other, self.place)
        self.listens(other, "点検")

        calls: list[Sequence[WakeEdge]] = []

        def broken(got: WakePlan, edges: Sequence[WakeEdge]) -> None:
            calls.append(edges)
            raise OSError("ログに書けない")
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(unknot=broken), sight=placeattrs.Sight(now=lambda: 5))
        for _ in range(5):
            self.assertIsNone(check())
        self.assertEqual(len(calls), wake_check.UNTIE_TRIES, "落ちた回も数え、上限で止める")
        with mock.patch.object(deliver, "records", side_effect=UnicodeDecodeError("utf-8", b"", 0, 1, "切れた")):
            self.assertIsNone(check())

    def test_a_department_that_only_leads_into_the_ring_is_not_where_the_ring_is_untied(self) -> None:
        # 調べ ⇄ 点検 の輪に加え、点検 → 見直し（見直しは調べへ戻らない）。見直しへのタスクが一番古くても、輪の外なので回さない
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other = self.dept("dept/b", **held, name="点検", ask="b0")
        review = self.dept("dept/c", **held, name="見直し", ask="c0")
        self.asked("20261018-000003-aaaaaa", "調べ", self.place, other)
        self.asked(AskId("20261018-000002-bbbbbb"), "点検", other, self.place)
        self.asked(AskId("20261018-000001-cccccc"), "点検", other, review)
        for path, name in ((other, "点検"), (review, "見直し")):
            self.listens(path, name)
        edges = wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("20261018-000003-aaaaaa")])
        self.assertEqual(self.ring(edges), [(AskId("20261018-000002-bbbbbb"), "点検", "調べ"), ("20261018-000003-aaaaaa", "調べ", "点検")])

    def test_overlapping_rings_pick_the_same_ask_from_every_department(self) -> None:
        # 割り振り ⇄ 点検 の輪と、点検 → 見直し → 割り振り の輪が重なる。どの部署から見ても、重なった輪の全体の一番古いタスクを回す
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "割り振り", "ask": "a0"}, self.g)
        check_ = self.dept("dept/b", **held, name="点検", ask="b0")
        review = self.dept("dept/c", **held, name="見直し", ask="c0")
        self.asked("20261018-000005-aaaaaa", "割り振り", self.place, check_)
        self.asked("20261018-000004-bbbbbb", "点検", check_, self.place)
        self.asked(AskId("20261018-000001-cccccc"), "点検", check_, review)
        self.asked("20261018-000003-dddddd", "見直し", review, self.place)
        for path, name in ((self.place, "割り振り"), (check_, "点検"), (review, "見直し")):
            self.listens(path, name)
        here = wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("20261018-000005-aaaaaa")])
        got = wake_hook.plan({"cwd": review, "session_id": SessionId("s-見直し")}, env=self.env, parent=lambda: 7, same=lambda pid: False)
        there = wake_knot.knot(given(got), Attrs.of(self.g.worktree_attrs(review)), [AskId("20261018-000003-dddddd")])
        self.assertEqual(self.ring(here)[0], (AskId("20261018-000001-cccccc"), "点検", "見直し"))
        self.assertEqual(self.ring(there)[0], (AskId("20261018-000001-cccccc"), "点検", "見直し"))
        self.assertEqual([e[0] for e in given(here)], ["20261018-000001-cccccc", "20261018-000003-dddddd", "20261018-000005-aaaaaa"])

    def test_no_ring_when_a_department_on_the_way_carries_its_conversation_over(self) -> None:
        # 会話を引き継ぐ部署は、結果報告し終えれば順番待ちを渡すので、止まっていると見ない
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other = self.dept("dept/b", role="担当", name="点検", ask="b0", delivered="b0")
        self.asked("c1", "調べ", self.place, other)
        self.asked("q1", "点検", other, self.place)
        self.listens(other, "点検")
        self.assertIsNone(wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("c1")]))

    def test_a_ring_through_three_departments_with_an_undelivered_one_in_the_middle_is_found_from_each(self) -> None:
        # 割り振りは今のタスクを結果報告せずに点検への c1 の返事を待ち、点検は見直しへの c2 を、見直しは割り振りへの c3 を待つ（10-18 の
        # claude-plugins。輪の途中に、結果報告していない always の担当が入る）
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "割り振り", "ask": "a0"}, self.g)   # 結果報告していない
        check_ = self.dept("dept/b", **held, name="点検", ask="b0")
        review = self.dept("dept/c", **held, name="見直し", ask="c0")
        self.asked("20261018-000003-c00001", "割り振り", self.place, check_)
        self.asked(AskId("20261018-000001-c00002"), "点検", check_, review)
        self.asked("20261018-000002-c00003", "見直し", review, self.place)
        for path, name in ((check_, "点検"), (review, "見直し")):
            self.listens(path, name)
        tied = []
        stop: Payload = {"hook_event_name": "Stop"}
        check = wake_check.checker(wakestate.Turn(self.plan(), stop), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(unknot=lambda got, edges: tied.append(edges)), sight=placeattrs.Sight(now=lambda: 5))
        self.assertIsNone(check())   # 結果報告していない部署は渡さないが、輪は見る
        # 先頭が回すタスク（どこから見ても、輪の一番古いタスク）。その後に輪を順にたどる
        self.assertEqual([e[0] for e in tied[0]], ["20261018-000001-c00002", "20261018-000002-c00003", "20261018-000003-c00001"])
        self.listens(self.place, "割り振り")
        got = wake_hook.plan({"cwd": review, "session_id": SessionId("s-見直し")}, env=self.env, parent=lambda: 7, same=lambda pid: False)
        seen: list[Sequence[WakeEdge]] = []
        wake_check.checker(wakestate.Turn(given(got), stop), keys.Hands(Window(review), lambda: ME),
                           wake_spawn.Runs(unknot=lambda got, edges: seen.append(edges)), sight=placeattrs.Sight(now=lambda: 5))()
        self.assertEqual(seen[0][0][0], "20261018-000001-c00002")
        tied.clear()
        wake_check.checker(wakestate.Turn(self.plan(), {**stop, "background_tasks": [{"id": "x"}]}),
                           keys.Hands(Window(self.place), lambda: ME), wake_spawn.Runs(unknot=lambda got, edges: tied.append(edges)),
                           sight=placeattrs.Sight(now=lambda: 5))()
        self.assertEqual(tied, [], "裏の処理を待つだけの部署は、輪に入って止まっていると見ない")

    def test_a_ring_stays_found_after_a_resend_of_its_ask_is_refused(self) -> None:
        # --take で見直しに頼み直して断られた c1 は、点検の順番待ちに戻っているので、輪はそのまま
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other, review = self.dept("dept/b", **held, name="点検", ask="b0"), self.dept("dept/c", **held, name="見直し", ask="c0")
        self.asked("c1", "調べ", self.place, other)
        self.asked("q1", "点検", other, self.place)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "failed", "at": 3, "from": {"name": "調べ", "place": self.place},
                                 "to": {"company": "co", "path": review}})
        self.listens(other, "点検")
        edges = wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("c1")])
        self.assertEqual(self.ring(edges), [("c1", "調べ", "点検"), ("q1", "点検", "調べ")])

    def test_a_ring_stays_found_after_its_ask_moves_to_a_successor(self) -> None:
        # 点検の順番待ちの c1 が、--handover で見直しへ移った。輪は、前の部署でなく見直しとの間に在る
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        old, heir = self.dept("dept/b", role="担当", name="点検"), self.dept("dept/c", **held, name="見直し", ask="c0")
        self.asked("c1", "調べ", self.place, old)
        self.asked("q1", "見直し", heir, self.place)
        deliver.log(self.inbox, handover.inherited(AskId("c1"), {"company": "co", "name": "見直し", "path": heir}, "h1", 3))
        wakequeue.move(given(wakequeue.find(self.inbox, AskId("c1"))), self.inbox, self.g.admin_dir(heir), lambda now: now)
        self.listens(heir, "見直し")
        edges = wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("c1")])
        self.assertEqual(self.ring(edges), [("c1", "調べ", "見直し"), ("q1", "見直し", "調べ")])

    def test_a_ring_across_two_companies_is_followed_through_each_inbox(self) -> None:
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "割り振り", "ask": "a0"}, self.g)
        src2 = os.path.join(os.path.dirname(self.place), "co2")
        g2 = fakegit.FakeGit(src2, {}, url="")
        self.repos.gits.append(g2)
        other = g2.add_worktree(os.path.join(os.path.dirname(self.place), "notes"), "dept/n", "main")
        provision.mark(other, src2, {**held, "name": "調べもの", "ask": "n0"}, g2)
        inbox2 = deliver.inbox_of(given(g2.common_dir(src2)))
        # タスクの行は頼んだ側の会社の受信箱に、順番待ちは受ける側の会社の受信箱に在る
        self.asked("c1", "割り振り", self.place, other)
        os.unlink(given(wakequeue.find(self.inbox, AskId("c1")))["path"])
        wakequeue.enqueue(inbox2, given(g2.git_dir(other)), {"id": AskId("c1"), "marks": {"ask": "c1"}})
        deliver.log(inbox2, {"kind": "ask", "id": AskId("q1"), "status": "queued", "at": 2, "from": {"name": "調べもの", "place": other},
                             "to": {"company": "co", "path": self.place}})
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId("q1"), "marks": {"ask": "q1"}})
        wakemark.claim(wakemark.Seat(inbox2, given(g2.git_dir(other)), ["co2/調べもの"], SessionId("s2"), 7), "t2", 0)
        edges = wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("c1")])
        self.assertEqual(self.ring(edges), [("c1", "割り振り", "調べもの"), ("q1", "調べもの", "割り振り")])
        runs: list[tuple[list[str], str]] = []
        wake_spawn.untie(self.plan(), given(edges),
                         wake_spawn.Spawner(lambda argv, **kw: noted(runs, (argv, kw["cwd"]), mock.Mock(spec=subprocess.Popen)), now=lambda: 9, detach=False))
        argv, cwd = runs[0]
        # 作業の部署は、タスクが積まれていた部署の会社（co2）に立てる。--take もその会社の代表の clone で打つ
        self.assertEqual(argv[argv.index("--ask") + 1], f"{os.path.basename(src2)}/作業")
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(src2))

    def test_no_ring_once_the_ask_has_been_handed(self) -> None:
        held = {"role": "担当", "fresh": role.FRESH}
        provision.mark(self.place, self.src, {**held, "name": "調べ", "ask": "a0"}, self.g)
        other = self.dept("dept/b", **held, name="点検", ask="b0")
        self.asked("c1", "調べ", self.place, other)
        self.asked("q1", "点検", other, self.place)
        self.listens(other, "点検")
        wakequeue.pull(wakequeue.queued(self.inbox, self.g.admin_dir(other))[0])   # 点検が c1 を受けた（動いている）
        self.assertIsNone(wake_knot.knot(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)), [AskId("c1")]))

    def test_untie_takes_the_ask_to_a_task_named_after_its_owner_and_logs_the_ring(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        runs: list[tuple[list[str], str]] = []

        def spawn(argv: list[str], **kw: Any) -> subprocess.Popen[Any]:
            runs.append((argv, kw["cwd"]))
            return mock.Mock(spec=subprocess.Popen)
        edges = [(AskId("20261018-000001-bbbbbb"), "点検", "調べ", self.place), (AskId("20261018-000002-aaaaaa"), "調べ", "点検", "/x/点検")]
        got = self.plan()
        self.assertEqual(given(wake_spawn.untie(got, edges, wake_spawn.Spawner(spawn, now=lambda: 9, detach=False)))[0], "20261018-000001-bbbbbb")
        argv, cwd = runs[0]
        self.assertEqual(argv[argv.index("--take") + 1], "20261018-000001-bbbbbb")
        self.assertEqual(argv[argv.index("--ask") + 1], "co/作業")   # 会社の形に default_role が無ければ既定の役
        self.assertEqual(argv[argv.index("--task") + 1], "調べ：bbbbbb")   # 積まれていた部署の受け持ちの名前
        self.assertEqual(argv[argv.index("--branch") + 1], "work/ask-bbbbbb")
        self.assertIn("点検 → 調べ → 点検", argv[argv.index("--text") + 1])
        self.assertEqual(cwd, got["root"])
        line = deliver.records(self.inbox)[-1]
        self.assertEqual((line["kind"], line["id"], line["chain"]), (wake_spawn.KNOT, "20261018-000001-bbbbbb", ["点検", "調べ", "点検"]))

    def test_untie_without_the_detached_shell_watches_the_take_itself(self) -> None:
        # Windows（殻で切り離さない）では .done が書かれない。前は .done だけを見て、落ちた --take を「まだ走っている」と見て回し直さなかった
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)

        run = mock.Mock(spec=subprocess.Popen, **{"poll.return_value": 2})
        edges = [(AskId("20261018-000001-bbbbbb"), "点検", "調べ", self.place), (AskId("20261018-000002-aaaaaa"), "調べ", "点検", "/x/点検")]
        ask_id, waiter = given(wake_spawn.untie(self.plan(), edges, wake_spawn.Spawner(lambda argv, **kw: run, now=lambda: 9, detach=False)))
        self.assertEqual(waiter.poll(), 2)

    def test_untie_stops_when_the_default_role_is_not_in_the_shape(self) -> None:
        # 前は既定の役（作業）に倒して回し、役の名前を英語で書いた会社では役の無い部署を立てえた
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        edges = [(AskId("20261018-000001-bbbbbb"), "点検", "調べ", self.place)]
        runs: list[object] = []
        with mock.patch.object(role, "default", return_value=(None, "既定の役 作業 が会社の形に無い")):
            with self.assertRaises(wake_spawn.UntieError) as got:
                wake_spawn.untie(self.plan(), edges, wake_spawn.Spawner(lambda argv, **kw: noted(runs, argv, mock.Mock(spec=subprocess.Popen)), now=lambda: 9, detach=False))
        self.assertIn("会社の形に無い", str(got.exception))
        self.assertEqual(runs, [])


class HookHand(HookBase):
    """順番待ちの次の依頼を渡す条件（wake_handoff・wake_check）。"""

    def test_a_fresh_department_woken_by_a_notice_is_cleared_at_the_end_of_that_turn(self) -> None:
        # タスクを受けていないターン（結果報告の知らせで起きた）の後も、次のタスクを空の会話で受ける（6a9337）
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0", "cleared": "a0",
                                              "fresh": role.FRESH}, self.g)
        stop: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1")}
        self.assertFalse(wake_handoff.must_clear(stop, Attrs.of(self.g.worktree_attrs(self.place))))   # 空にした後
        err = io.StringIO()
        out = wake_wait.WithRole(err, {"session_id": SessionId("s1")}, changed=lambda payload: None, woke=lambda: wake_wait.woken(self.plan()))
        out.write("結果報告です（タスク番号 d1）\n")
        self.assertNotIn("cleared", self.g.worktree_attrs(self.place))
        self.assertTrue(wake_handoff.must_clear(stop, Attrs.of(self.g.worktree_attrs(self.place))))   # 起動されたターンの終わりに空にする
        provision.mark(self.place, self.src, {"cleared": "a0", "fresh": None}, self.g)   # 会話を引き継ぐ役では外さない
        wake_wait.woken(self.plan())
        self.assertEqual(self.g.worktree_attrs(self.place)["cleared"], "a0")

    def test_the_wake_text_starts_with_the_new_role_text_when_it_changed(self) -> None:
        err = io.StringIO()
        out = wake_wait.WithRole(err, {"session_id": SessionId("s1")}, changed=lambda payload: "役が替わった")
        out.write("結果報告です\n")
        out.write("続き\n")
        self.assertEqual(err.getvalue(), "役が替わった\n\n結果報告です\n続き\n")
        err = io.StringIO()
        wake_wait.WithRole(err, {}, changed=lambda payload: None).write("結果報告です\n")
        self.assertEqual(err.getvalue(), "結果報告です\n")

    def test_hands_the_next_ask_only_after_the_last_one_was_delivered(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0"}, self.g)
        self.put("a1", **{"ask-digest": "d1"})
        self.assertIsNone(self.checker()())   # a0 を結果報告していない
        provision.mark(self.place, self.src, {"delivered": "a0"}, self.g)
        self.assertEqual(self.checker()(), ("wake", "タスクです（タスク番号 a1）"))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"], attrs["ask-digest"]), ("a1", "窓口", "d1"))
        self.assertEqual(deliver.records(self.inbox)[-1]["kind"], "handed")
        self.assertIsNone(self.checker()())   # 渡した物は順番待ちから消える

    def test_an_ask_another_department_holds_is_not_handed_until_the_claim_lets_it(self) -> None:
        # 同じタスクに会話を 2 本立てない（my_notes のタスク f0e56a）: ほかの部署が生きた lease を持つタスクは、順番待ちに置いたまま待ち、
        # 訳はログに 1 度だけ残す。取り直すのは CLAIM_RETRY 秒ごと。取れたら渡し、取りの印を属性に書く
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0", "claim": "前のタスクの物"}, self.g)
        self.put("a1")
        answers: list[str | Refused] = [Refused("ほかの取り手 local/dept-x が取っている")]
        clock = [5.0]
        asked: list[str] = []

        def claim(got: WakePlan, item: Found) -> str | Refused:
            asked.append(item["id"])
            return answers[-1]

        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   handoff=wake_handoff.Handoff(claim=claim), sight=placeattrs.Sight(now=lambda: clock[0]))
        self.assertEqual(check(), wake.HOLD)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.g.admin_dir(self.place))], ["a1"])   # 順番待ちに在るまま
        clock[0] += 1
        self.assertEqual(check(), wake.HOLD)
        self.assertEqual(asked, ["a1"], "取り直すのは CLAIM_RETRY 秒ごと")
        clock[0] += wake_handoff.CLAIM_RETRY
        self.assertEqual(check(), wake.HOLD)
        held = [r for r in deliver.records(self.inbox) if r.get("kind") == "held"]
        self.assertEqual(len(held), 1, "訳はタスクごとに 1 度だけ")
        self.assertIn("local/dept-x", given(held[0]["detail"]))
        answers.append('{"ask": "a1"}')
        clock[0] += wake_handoff.CLAIM_RETRY
        self.assertEqual(check(), ("wake", "タスクです（タスク番号 a1）"))
        self.assertEqual(self.g.worktree_attrs(self.place)["claim"], '{"ask": "a1"}')

    def test_an_ask_withdrawn_while_the_waiter_claims_it_is_not_handed_and_the_claim_is_released(self) -> None:
        # 待ち受けが先頭を見てから取るまでの間（取り〔claim〕を付けている間）に中止されたら、渡さず、付けた取りを外し、次の先頭を渡す
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0"}, self.g)
        self.put("a1")
        self.put("a2")
        released = []

        def claim(got: WakePlan, item: Found) -> str | Refused:
            if item["id"] == "a1":
                wakequeue.pull(given(wakequeue.find(self.inbox, AskId("a1"))))
            return f"{item['id']} の取り"

        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   handoff=wake_handoff.Handoff(claim=claim, release=lambda got, item, stamp: released.append((item["id"], stamp))),
                                   sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(check(), wake.HOLD)
        self.assertEqual(released, [("a1", "a1 の取り")])
        self.assertEqual(check(), ("wake", "タスクです（タスク番号 a2）"))
        self.assertEqual(len(released), 1)

    def test_an_ask_that_came_back_after_it_was_handed_is_dropped_and_not_handed_again(self) -> None:
        # 前の待ち受けが、受けた印（属性）を書いてから件を手元から消すまでの間に落ちると、受けたタスクの件が順番待ちに戻る。保留にした
        # タスクの件も同じ。--first で先に回った件が在っても、結果報告したタスクを 2 度は渡さない
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "parked": json.dumps([{"id": "p0", "why": "答え", "at": 1}])}, self.g)
        for ask_id in ("a0", "a1", "p0"):
            self.put(ask_id)
        self.assertEqual(self.checker()(), ("wake", "タスクです（タスク番号 a1）"))
        self.assertEqual(wakequeue.queued(self.inbox, self.g.admin_dir(self.place)), [])

    def test_an_ask_is_back_in_the_queue_when_the_attributes_cannot_be_written(self) -> None:
        # 前は、順番待ちから消してから属性を書いていたので、書けないと件が無くなった
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0"}, self.g)
        self.put("a1")
        check = self.checker()
        with mock.patch.object(provision, "mark", side_effect=gitx.GitError("設定のファイルに錠が掛かっている")):
            with contextlib.suppress(gitx.GitError):
                check()
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.g.admin_dir(self.place))], ["a1"])
        self.assertEqual(check(), ("wake", "タスクです（タスク番号 a1）"))

    def test_a_handed_ask_without_a_claim_clears_the_last_claim_mark(self) -> None:
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0", "claim": "前のタスクの物"}, self.g)
        self.put("a1")
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   handoff=wake_handoff.Handoff(claim=lambda got, item: None),
                                   sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(check(), ("wake", "タスクです（タスク番号 a1）"))
        self.assertNotIn("claim", self.g.worktree_attrs(self.place))

    def test_an_ask_waiting_for_an_answer_is_parked_when_the_next_ask_is_queued(self) -> None:
        # 回答待ち（--wait）のタスクを持つ部署に順番待ちが来たら、--park と同じに保留にして次を渡す（2026-10-31 から 4 日、my_notes の
        # 業務改革に 2 件が積まれたまま渡らなかった。タスク番号 481ed4）。保留の間は会話を空にしない（答えを返す会話の中身を残す）
        boss_inbox = InboxDir(os.path.join(self.src, "boss-inbox"))
        os.makedirs(boss_inbox)
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "boss": "司令塔", "boss-inbox": boss_inbox,
                                              "waiting": "a0", "waiting-why": "11-07 まで測らない", "fresh": role.FRESH}, self.g)
        self.assertIsNone(self.checker()())   # 順番待ちが空なら待つ
        place = self.g.admin_dir(self.place)
        self.assertIsNone(wake.wait_blocks(wakequeue.Spot(self.inbox, place), Attrs.of(self.g.worktree_attrs(self.place))))
        self.put("a1")
        self.assertEqual(wake.wait_blocks(wakequeue.Spot(self.inbox, place), Attrs.of(self.g.worktree_attrs(self.place))), ("a0", "11-07 まで測らない"))
        w = Window(self.place)
        verdict, text = given(self.checker(window=w)())
        self.assertEqual(verdict, "wake")
        # 1 行目が保留にしたタスクの返し方（タスク番号・訳・依頼元）、2 行目が渡したタスクの字
        head, line = given(text).split("\n")
        for part in ("a0", "11-07", "--deliver <要約> --for a0", "司令塔"):
            self.assertIn(part, head)
        self.assertIn("a1", line)
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "handed"], ["a1"])
        self.assertNotIn(keys.CLEAR, w.writes)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"], attrs.get("waiting")), ("a1", "窓口", None))
        [p] = deliver.parked_of(Attrs.of(attrs))
        self.assertEqual((p["id"], p["why"], p["boss"]), ("a0", "11-07 まで測らない", "司令塔"))
        for inbox in (self.inbox, boss_inbox):
            [row] = [r for r in deliver.records(inbox) if r.get("kind") == "waiting"]
            self.assertEqual((row["id"], row["parked"], row["auto"]), ("a0", True, wake_handoff.AUTO_PARK))

    def test_a_waiting_ask_that_cannot_be_parked_is_retried_and_not_handed_over(self) -> None:
        # 保留にできなければ（属性を書けない）、次のタスクを渡さず HOLD を返して間を置いて試し直す（一度しくじって黙って待ち続けない）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "waiting": "a0", "fresh": role.FRESH}, self.g)
        self.put("a1")
        with mock.patch.object(deliver, "park_marks", side_effect=OSError("書けない")):
            self.assertIs(self.checker(window=Window(self.place))(), wake.HOLD)
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "handed"], [])
        self.assertEqual(self.g.worktree_attrs(self.place)["ask"], "a0")
        verdict, _ = given(self.checker(window=Window(self.place))())   # 書けるようになれば保留にして渡す
        self.assertEqual(verdict, "wake")
        self.assertEqual(self.g.worktree_attrs(self.place)["ask"], "a1")

    def test_a_waiting_ask_blocks_the_queue_only_without_a_watcher_that_parks(self) -> None:
        # 今の版の待ち受け（印に PARKS）が動いていれば、知らせを見て保留にするので止まっていない。前の版の待ち受けか居なければ止まっている
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "waiting": "a0"}, self.g)
        self.put("a1")
        place = self.g.admin_dir(self.place)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(wake.wait_blocks(wakequeue.Spot(self.inbox, place), Attrs.of(attrs)), ("a0", "回答待ち"))
        wakemark.claim(wakemark.Seat(self.inbox, place, ["co/調べ"], SessionId("s1"), os.getpid()), "t1", time.time())
        self.assertIsNone(wake.wait_blocks(wakequeue.Spot(self.inbox, place), Attrs.of(attrs), posix=True))
        mark = given(wakemark.read_mark(self.inbox, place))
        del mark[wakemark.PARKS]
        pathlib.Path(wakemark.mark_path(self.inbox, place)).write_text(json.dumps(mark), encoding="utf-8")
        self.assertEqual(wake.wait_blocks(wakequeue.Spot(self.inbox, place), Attrs.of(attrs), posix=True), ("a0", "回答待ち"))

    def test_a_persistent_department_follows_the_main_branch_before_the_next_ask_and_restarts_for_its_agents(self) -> None:
        # always の部署の作業場はタスクのたびに作り直さないので、渡す前にメインブランチの先頭へ進める。役の定義が替われば、
        # 同じアカウントのまま起動し直す名指しを印す（2026-10-20、my_notes の調べものが 20 commit 遅れた。タスク番号 72f7e4）
        land = self.with_origin()
        land("notes.md")
        same = rolelaunch.launch_key(None)
        self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1", launched=same)
        stop: Payload = {"hook_event_name": "Stop"}
        # 裏の処理が動いている間は、その足元のファイルを替えない。黙らず、進めていないことと遅れを渡す字とログに添える
        # （2026-10-21 に my_notes の調べものが、裏の処理が残ったまま遅れた作業場でタスクを受け、followed の行も無かった。タスク番号 35aa1b）
        self.put("a0b")
        busy: Payload = {**stop, "background_tasks": [{"id": "b"}]}
        seen: list[int] = []
        check = wake_check.checker(wakestate.Turn(self.plan(), busy), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: False),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: same, follow=lambda got_, attrs: seen.append(1)),
                                   placeattrs.Sight(now=lambda: 5))
        head = self.g.head_sha(self.place)
        verdict, text = given(check())
        self.assertEqual(verdict, "wake")
        self.assertEqual(seen, [])
        self.assertEqual(self.g.head_sha(self.place), head)
        row = deliver.records(self.inbox)[-1]
        self.assertIn("進めていない（main に有って作業場のブランチに無い commit が 1 個）", row["followed"])
        self.assertTrue(given(text).startswith(f"（{row['followed']}）\n"), text)
        self.assertIn("git merge --ff-only origin/main", row["followed"])
        self.assertEqual([r["next"] for r in deliver.records(self.inbox) if r.get("kind") == "followed"], ["a0b"])

    def test_a_persistent_department_follows_the_main_branch_before_the_next_ask_and_restarts_for_its_agents_follow(self) -> None:
        land = self.with_origin()
        land("notes.md")
        same = rolelaunch.launch_key(None)
        self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1", launched=same)
        stop: Payload = {"hook_event_name": "Stop"}
        # a0b を受けて結果報告し終え、空にした部署（受けたタスク company.ask も a0b。結果報告していないタスクを持つ間は次を渡さない）
        provision.mark(self.place, self.src, {"ask": "a0b", "delivered": "a0b", "cleared": "a0b"}, self.g)
        self.put("a1")
        check = wake_check.checker(wakestate.Turn(self.plan(), stop), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: False), wake_handoff.Handoff(key_of=lambda cwd, a: same),
                                   placeattrs.Sight(now=lambda: 5))
        verdict, text = given(check())
        self.assertEqual(verdict, "wake")
        followed = deliver.records(self.inbox)[-1]["followed"]   # 進めたことを、渡す字の頭とログの handed の行に添える
        self.assertTrue(given(text).startswith(f"（{followed}）\n"), text)
        self.assertIn("1 個の commit を取り込んだ", followed)
        self.assertEqual(self.g.head_sha(self.place), self.g.rev(self.src, "origin/main"))
        self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))   # 起動するときに読むファイルは替わっていない

    def test_a_persistent_department_follows_the_main_branch_before_the_next_ask_and_restarts_for_its_agents_restart(self) -> None:
        land = self.with_origin()
        land("notes.md")
        same = rolelaunch.launch_key(None)
        self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1", launched=same)
        provision.mark(self.place, self.src, {"delivered": "a1", "cleared": "a1"}, self.g)
        self.put("a1")
        wake_handoff.follow_main(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)))   # 前の試験の続き（notes.md まで進めておく）
        # 役の定義が替われば、今のアカウントの名指しを印す（区切りの --move --if-changed が同じアカウントのまま起動し直す）
        land(".claude/agents/調べ.md")
        provision.mark(self.place, self.src, {"delivered": "a1", "cleared": "a1"}, self.g)
        self.put("a2")
        got = wake_handoff.follow_main(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)))
        self.assertIn(".claude/agents/調べ.md", given(got))
        self.assertIn("同じアカウントのまま起動し直してから渡す", given(got))
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a1")
        self.assertIsNone(wake_handoff.follow_main(self.plan(), Attrs.of(self.g.worktree_attrs(self.place))))   # もう先頭を含む
        # 会社の形だけの替わりは、起動の設定と役の文が別に見るので名指ししない
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: None}, self.g)
        land(".claude/company.toml")
        self.assertNotIn("起動し直", given(wake_handoff.follow_main(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)))))
        self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))
        # ほかのアカウントへ移す名指しは書き替えない
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: "a2"}, self.g)
        land(".claude/settings.json")
        wake_handoff.follow_main(self.plan(), Attrs.of(self.g.worktree_attrs(self.place)))
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a2")

    def test_a_persistent_department_restarts_on_the_same_account_when_following_changed_its_agents(self) -> None:
        # 進めて役の定義が替わったら、待ち受けは渡す前に、同じアカウントのまま起動し直す（--move の名指しの道。タスク番号 c149fa と 72f7e4）
        land = self.with_origin()
        land(".claude/agents/調べ.md")
        cfg = accounts_config({"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 10}}})
        same = rolelaunch.launch_key(None)
        self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1", launched=same, config=cfg)
        self.put("a1")
        tried: list[str] = []
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: noted(tried, key, True)),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: same), placeattrs.Sight(now=lambda: 5))
        self.assertEqual(check(), ("end", None))   # 起動し直した会話の待ち受けが渡す
        self.assertEqual(tried, [same])
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a1")
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "followed"]   # 渡す行が無くても、進めたことは残す
        self.assertIn(".claude/agents/調べ.md", given(row["detail"]))
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)

    def department_with_unlanded_work(self, **more: str | None) -> tuple[dict[str, str], str | None]:
        """メインブランチが先へ進み、作業場に書きかけの作業（メインブランチに無い commit）が 1 個在る always の部署。(属性, 作業場の先頭)。"""
        self.with_origin()(".claude/agents/調べ.md")
        self.g.commit(self.place, {}, "wip")
        return self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1", **more), self.g.head_sha(self.place)

    def test_a_persistent_department_with_commits_not_on_the_main_branch_is_not_moved(self) -> None:
        # 書きかけの作業は書き換えず、受けた会話に訳を渡す
        attrs, head = self.department_with_unlanded_work()
        got = wake_handoff.follow_main(self.plan(), Attrs.of(attrs))
        self.assertIn("main に無い commit が 1 個在るので", given(got))
        self.assertEqual(self.g.head_sha(self.place), head)
        self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))
        # 読めなくてもタスクは渡す（訳を添える）
        def unread(cwd: str) -> MainFollowed:
            raise ZeroDivisionError("division by zero")
        self.assertIn("進められなかった", given(wake_handoff.follow_main(self.plan(), Attrs.of(attrs), catch_up=unread)))
        # 畳む部署（タスクごとにメインブランチから切る）と窓口は進めない
        self.assertIsNone(wake_handoff.follow_main(self.plan(), Attrs.of({**attrs, "lifecycle": gitx.EPHEMERAL})))

    def test_the_lag_note_tells_unlanded_work_from_a_place_that_can_fast_forward(self) -> None:
        # 裏の処理が動いていて進めないときの文（lag_note）も、作業場を動かさず、同じ場所では添えない
        attrs, head = self.department_with_unlanded_work()
        got = wake_handoff.lag_note(self.plan(), Attrs.of(attrs))
        self.assertIn("commit が 1 個）", given(got))
        self.assertIn("main に無い commit が 1 個在るので、fast-forward では進められない", given(got))   # 書きかけなら進めると書かない
        self.assertNotIn("merge --ff-only", given(got))
        self.assertEqual(self.g.head_sha(self.place), head)

        def uncounted(cwd: str) -> MainLag:
            raise ZeroDivisionError("division by zero")
        self.assertIn("確かめられなかった", given(wake_handoff.lag_note(self.plan(), Attrs.of(attrs), count=uncounted)))
        self.assertIsNone(wake_handoff.lag_note(self.plan(), Attrs.of(attrs), count=lambda cwd: {"main": "main", "ahead": 1, "behind": 0}))
        self.assertIsNone(wake_handoff.lag_note(self.plan(), Attrs.of({**attrs, "lifecycle": gitx.EPHEMERAL})))

    def test_a_department_waiting_to_be_cleared_follows_the_main_branch_once_per_queued_ask(self) -> None:
        # 空にできずに待つ間（5 秒ごとに見直す）も、進めるのとログの行は順番待ちの先頭のタスクごとに 1 度
        self.department_with_unlanded_work(cleared=None)   # 前のタスクの後をまだ空にしていない
        self.put("a1")
        seen: list[int] = []
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}),
                                   keys.Hands(Window(self.place, status="working"), lambda: ME),
                                   wake_spawn.Runs(restart=lambda got_, key, light=True: False),
                                   wake_handoff.Handoff(key_of=lambda cwd, a: None, follow=lambda got_, a: noted(seen, 1, "訳")),
                                   placeattrs.Sight(now=lambda: 5))
        self.assertEqual((check(), check()), (wake.HOLD, wake.HOLD))
        self.assertEqual(seen, [1])
        self.assertEqual([r["next"] for r in self.logged("followed")], ["a1"])

    def test_a_persistent_department_restarts_when_it_cannot_tell_what_following_changed(self) -> None:
        # 進めた後に替わったファイルを比べられなければ、起動し直す側に倒す（進めたのに進められなかったとは書かない）
        land = self.with_origin()
        land("notes.md")
        attrs = self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1")

        real = self.g

        class G:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def changed_paths(self, *a: object) -> list[str]:
                raise gitx.GitError("読めない")
        got = wake_handoff.follow_main(self.plan(), Attrs.of(attrs), catch_up=lambda cwd: provision.follow_main(cwd, G()))
        self.assertIn("比べられなかった", given(got))
        self.assertEqual(self.g.head_sha(self.place), self.g.rev(self.src, "origin/main"))
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a1")

    def test_adopting_a_batch_then_following_still_restarts_for_changed_agents(self) -> None:
        # 束の写しを受け取って（adopt_batch）から進めた回も、起動するときにしか読まないファイルが替われば起動し直す（受け取りの後で道を分けない）
        attrs = self.fresh_dept(lifecycle=gitx.PERSISTENT, account="a1")
        local: MainFollowed = {"status": "local_only", "main": "main", "ahead": 1, "behind": 1, "startup": None}
        rows = iter([local, MainFollowed(status="updated", main="main", ahead=0, behind=2, startup=[".claude/agents/x.md"])])
        got = wake_handoff.follow_main(self.plan(), Attrs.of(attrs), catch_up=lambda cwd: next(rows), adopt=lambda *a: "took")
        self.assertEqual(given(got).split("。")[0], "took", got)
        self.assertIn("作業場のブランチを main の先頭へ進めた", given(got))
        self.assertIn("（.claude/agents/x.md）が替わった", given(got))
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a1")
        rows = iter([local, MainFollowed(status="current", main="main", ahead=0, behind=0, startup=None)])
        self.assertEqual(wake_handoff.follow_main(self.plan(), Attrs.of(attrs), catch_up=lambda cwd: next(rows), adopt=lambda *a: "took"), "took")

    def test_does_not_hand_the_next_ask_when_one_arrived_after_it_looked(self) -> None:
        # 上で属性を読んだ後に、--ask が窓に別のタスクを打って属性を書いた。錠の中で読み直し、渡さずに順番待ちに残す（渡すと、
        # 後に書いた依頼元が前のタスクの依頼元を上書きする。my_notes のタスク 20261017-082903-87f45f）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "ask": "a0", "delivered": "a0"}, self.g)
        self.put("a1")
        reads = []

        def attrs_of(cwd: str) -> dict[str, str]:
            reads.append(cwd)
            if len(reads) == 2:   # 錠の中の読み直しの前に、ほかの道がタスクを書いた
                provision.mark(self.place, self.src, {"ask": "b1", "boss": "段取り"}, self.g)
            return self.g.worktree_attrs(cwd)
        check = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "Stop"}), keys.Hands(Window(self.place), lambda: ME),
                                   sight=placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs_of(cwd)), now=lambda: 5))
        self.assertIsNone(check())
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"]), ("b1", "段取り"))
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.g.admin_dir(self.place))], ["a1"])

    def test_fresh_department_is_cleared_when_it_stops_after_delivering(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        self.put("a1")
        w = self.emptied()
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker(window=w)(), ("end", None))   # 渡すのは空にした後の会話の始まりの待ち受け
        self.assertEqual(w.writes[0], keys.CLEAR)
        self.assertEqual(self.g.worktree_attrs(self.place)["cleared"], "a0")
        self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)
        # 空にした後（SessionStart）は渡す
        got = wake_check.checker(wakestate.Turn(self.plan(), {"hook_event_name": "SessionStart"}), keys.Hands(Window(self.place)),
                                 sight=placeattrs.Sight(now=lambda: 5))
        self.assertEqual(got(), ("wake", "タスクです（タスク番号 a1）"))

    def test_a_clear_not_seen_to_empty_the_talk_keeps_this_watcher_holding(self) -> None:
        # /clear を打っても空になったのを見られなければ、空にした印を書かず、この待ち受けが続いて空にするのを試し直す（空にした
        # つもりで終わると、次の待ち受けが張られず順番待ちが止まる。2026-10-17 に my_notes のノートの手入れで約 70 分止まった）
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH}, self.g)
        self.put("a1")
        w = Window(self.place)
        check = self.checker(window=w)
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(check(), wake.HOLD)   # 終わらない（"end" なら、この待ち受けの後を継ぐ者が居ない）
        self.assertEqual(w.writes[0], keys.CLEAR)
        self.assertNotIn("cleared", self.g.worktree_attrs(self.place))
        # 打つ前に、打った字と会話の控えを書く（own_typed）
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.TYPED], wakenames.typed_mark(SessionId("s1"), keys.CLEAR))
        held = [r for r in deliver.records(self.inbox) if r["kind"] == "held"]
        self.assertIn("空になったのを見られない", given(held[0]["detail"]))
        w.on_clear = self.emptied().on_clear   # 試し直しで空になった
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(check(), ("end", None))
        self.assertEqual(self.g.worktree_attrs(self.place)["cleared"], "a0")
        self.assertNotIn(wakenames.TYPED, self.g.worktree_attrs(self.place))

    def test_own_typed_tells_the_machines_leftover_from_a_humans_text(self) -> None:
        # 仕様: 入力フィールドの字（box）が、控え（属性 company.typed。打った字とその時の会話の id）の字だけ（後ろに引数の候補 [..] が
        # 付いてもよい。候補は薄字で描かれない）で、控えの会話がその会話のときだけ、機械の物と見て打った字を返す。ほかは人の打ちかけ（None）
        compact = "/compact 次の手"
        for box, mark, want in (
                ("/clear", ("s1", keys.CLEAR), keys.CLEAR),
                ("/clear [name]", ("s1", keys.CLEAR), keys.CLEAR),
                (compact, ("s1", compact), compact),
                ("/compact 次の 手", ("s1", "/compact 次の  手"), "/compact 次の 手"),   # 入力フィールドの読みと同じく空白を詰めて比べる
                (keys.EXIT, ("s1", keys.EXIT), keys.EXIT),
                ("/reload-plugins", ("s1", "/reload-plugins"), "/reload-plugins"),
                ("/clear [name]", None, None),                 # 控えが無い（人が打った）
                ("/clear [name]", ("s0", keys.CLEAR), None),   # 前の会話の控え
                ("/clear 覚え書き", ("s1", keys.CLEAR), None),   # 人が後ろに打ち足した
                ("/clear [a] 覚え書き [b]", ("s1", keys.CLEAR), None),
                ("/clearx", ("s1", keys.CLEAR), None),
                ("/compact", ("s1", compact), None),            # 控えの字の頭だけ
                (keys.CLEAR, ("s1", compact), None),            # 控えと違う字
                (keys.EXIT, ("s1", keys.CLEAR), None),
                ("", ("s1", keys.CLEAR), None),
                (None, ("s1", keys.CLEAR), None)):
            attrs = {"session": "s1", **({wakenames.TYPED: wakenames.typed_mark(SessionId(mark[0]), mark[1])} if mark else {})}
            self.assertEqual(wakenames.own_typed(box, Attrs.of(attrs)), want, (box, mark))
        # 会話を名指せば属性の会話の代わりに比べる。読めない控えは無いのと同じ
        self.assertEqual(wakenames.own_typed("/clear [name]", Attrs.of({wakenames.TYPED: wakenames.typed_mark(SessionId("s2"), keys.CLEAR)}), SessionId("s2")), keys.CLEAR)
        self.assertIsNone(wakenames.own_typed(keys.CLEAR, Attrs.of({"session": "s1", wakenames.TYPED: "s1"})))

    def test_a_clear_the_watcher_typed_but_left_unsent_is_sent_and_not_held_as_typed_text(self) -> None:
        # 待ち受けが打った /clear が送られずに残っていれば、控えと字が合うときだけ Enter で送り、打ち足さない。人の字なら止まる
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH, "session": "s1"}, self.g)
        self.put("a1")
        for box, mark in (("/clear [name]", None), ("/clear [name]", "s0"), ("/clear 覚え書き", "s1"),
                          ("/clear [a] 覚え書き [b]", "s1"), ("/clearx", "s1")):
            provision.mark(self.place, self.src, {wakenames.TYPED: mark and wakenames.typed_mark(SessionId(mark), keys.CLEAR)}, self.g)
            w = Window(self.place, box=box)
            self.assertEqual(self.checker(window=w)(), wake.HOLD, box)
            self.assertEqual(w.writes, [], box)
        provision.mark(self.place, self.src, {wakenames.TYPED: wakenames.typed_mark(SessionId("s1"), keys.CLEAR)}, self.g)
        w = Window(self.place, box="/clear [name]")
        empty = self.emptied().on_clear

        def send_keys(pane: str, *keys: str) -> None:
            w.writes.append(keys)
            if keys == ("enter",):
                given(empty)()
        w.send_keys = send_keys
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker(window=w)(), ("end", None))
        self.assertEqual(w.writes, [("enter",)])   # /clear を打ち足さない（打ち足すと /clear/clear になる）
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["cleared"], "a0")
        self.assertNotIn(wakenames.TYPED, attrs)

    def test_another_command_the_machine_left_unsent_is_wiped_before_the_clear(self) -> None:
        # 機械が打って残ったほかのコマンド（/compact・/exit など）は送り直さず、Ctrl+U で消して空になったのを見てから /clear を打つ。
        # 消えなければ（人が打ち足したなど）打たない
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0",
                                              "fresh": role.FRESH, "session": "s1"}, self.g)
        self.put("a1")
        for left in ("/compact 次の手", keys.EXIT):
            provision.mark(self.place, self.src, {wakenames.TYPED: wakenames.typed_mark(SessionId("s1"), left)}, self.g)
            stays = Window(self.place, box=left)
            self.assertEqual(self.checker(window=stays)(), wake.HOLD, left)
            self.assertEqual(stays.writes, [("ctrl+u",)], left)
        # 消えれば打つ。控えは残った字と同じ物（控えと違う字は人の打ちかけと見て、消さずに止まる。test_own_typed_tells_the_machines_leftover_from_a_humans_text）
        provision.mark(self.place, self.src, {wakenames.TYPED: wakenames.typed_mark(SessionId("s1"), "/compact 次の手")}, self.g)
        w = self.emptied()
        w.box = "/compact 次の手"

        def send_keys(pane: str, *k: str) -> None:
            w.writes.append(k)
            w.box = ""
        w.send_keys = send_keys
        with mock.patch.object(keys, "CONFIRM_LOOKS", 1):
            self.assertEqual(self.checker(window=w)(), ("end", None))
        self.assertEqual(w.writes, [("ctrl+u",), keys.CLEAR])
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["cleared"], "a0")
        self.assertNotIn(wakenames.TYPED, attrs)

    def test_keepalive_is_read_from_the_shape_for_a_department_and_the_desk(self) -> None:
        os.makedirs(os.path.join(self.src, ".claude"), exist_ok=True)
        toml = ('[[roles]]\nname = "担当"\n[roles.settings]\npromptCacheTtl = "5m"\n\n'
                '[[skills]]\nname = "調べ"\nrole = "担当"\n{more}')
        shape = os.path.join(self.src, ".claude", "company.toml")
        pathlib.Path(shape).write_text(toml.format(more=""), encoding="utf-8")
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        got = roleshape.keepalive_of(self.place, Attrs.of(self.g.worktree_attrs(self.place)), env=self.env)
        # 会社の形に何も書かなくても送る。間はキャッシュの寿命から余裕を引いた秒
        self.assertEqual((given(got)["every"], given(got)["ttl"], given(got)["limit"]), (300 - rolelaunch.KEEPALIVE_MARGIN, 300, 13))
        # 上限は会話のモデルのキャッシュの読みの値段で決める（Opus 5.5 は 0.05 倍で 25 本）
        self.assertEqual(given(roleshape.keepalive_of(self.place, Attrs.of(self.g.worktree_attrs(self.place)), env=self.env, read=0.05))["limit"], 25)
        # 窓口も読む（タスクは受けないが、出したタスクの返事を待つ間に送る）。窓口は部署でないので受け持ちを引かず、役の値で決める
        self.assertEqual(given(roleshape.keepalive_of(self.src, Attrs.of({"role": "担当", "name": "調べ"}), env=self.env))["every"], 300 - rolelaunch.KEEPALIVE_MARGIN)
        # 寿命の値を読めなければ、黙って 1 時間と見ずに送らず、訳を注記に出す
        pathlib.Path(shape).write_text(toml.format(more='settings = { promptCacheTtl = "10m" }\n'), encoding="utf-8")
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertIsNone(roleshape.keepalive_of(self.place, Attrs.of(self.g.worktree_attrs(self.place)), env=self.env))
        self.assertIn("'10m'", err.getvalue())
        # rent_or_buy = false の受け持ちの部署には送らない（窓口は受け持ちを引かないので、役の値で送る）
        pathlib.Path(shape).write_text(toml.format(more="rent_or_buy = false\n"), encoding="utf-8")
        self.assertIsNone(roleshape.keepalive_of(self.place, Attrs.of(self.g.worktree_attrs(self.place)), env=self.env))
        self.assertIsNotNone(roleshape.keepalive_of(self.src, Attrs.of({"role": "担当", "name": "調べ"}), env=self.env))


if __name__ == "__main__":
    unittest.main()
