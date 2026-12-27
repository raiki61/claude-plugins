"""止められない会話と --clean の一覧の行と、結果報告し終えた部署がターンを終えて残る訳（leftovers.leftover・stops.stop_after・Stop のフック）。
git（tests/fakegit.py）・gh・herdr・claude は偽物で回す。"""

from __future__ import annotations

from taskcore.ids import AskId, SessionId
from deptattrs import Attrs
from .retire_cases import RetireWorld
import io
import json
import os
import tempfile
import typing


import cleans
import leftovers
import stops
import wakenames
import wakequeue
from nodes import deliver, provision
from . import scratch
from .typed import given, scratch_inbox

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import RowParty


class RetireClean(RetireWorld):
    def test_a_talk_that_does_not_stop_is_left_and_clean_lists_the_reason(self) -> None:
        self.ports.stop_session = lambda config_dir, job: (False, "No job matching")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.retired()[-1]["status"], "kept")
        self.assertIn("No job matching", self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])
        row = self.clean_row()   # 残した訳（止められなかった会話の id と、止める手の答え）を一覧の行に出す
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn(self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT], row)
        self.assertIn("No job matching", row)

    def test_clean_points_to_retire_for_a_delivered_talk_without_the_mark(self) -> None:
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.assertEqual(self.kind(), "finish")
        row = self.clean_row()
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("--done", row)
        self.assertIn("--retire 調べ", row)

    def test_clean_keeps_an_idle_talk_and_lists_only_ended_ones(self) -> None:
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

    def test_clean_keeps_a_stopped_department_that_has_not_delivered_or_waits_for_a_reply(self) -> None:
        self.state = "stopped"
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        rc, out = self.main(self.src, "--clean")
        self.assertIn("残す（受けたタスクをまだ結果報告していない", out)
        provision.mark(self.place, self.src, {"delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertIn("残す（この部署が頼んだ返事がまだ来ていない", out)
        self.assertIn("タスク番号 c1", out)
        self.assertTrue(os.path.exists(self.place))   # --apply も消さない
        self.assertEqual(self.main(self.place, "--done")[0], 2)   # --done も同じく断る

    def test_retire_folds_a_department_that_only_waits_for_a_reply_and_names_the_ask(self) -> None:
        # 窓口が返事を待たないと決めて打つ --retire は畳む。返事は受信箱に届き、--todo がタスク番号で追う（タスク番号 d70b23）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "queued", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "co", "name": "点検"}})
        self.state = "done"
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, ["d"])   # 手が空いただけの会話は止めてから畳む
        self.assertIn("この部署が頼んだ返事（タスク番号 c1）は待たずに畳んだ", out)
        self.assertFalse(os.path.exists(self.place))

    LAND = '[land]\nmode = "ff-after-ci"\ncheck = "true"\n'

    def after(self, count: int = 0) -> str | None:
        return stops.stop_after({"session_id": SessionId("s-dept")},
                                stops.Site(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.ports.gh, self.g),
                                stops.SentBack(count), os.path.dirname(self.cfg))

    def test_a_delivered_but_unlanded_department_is_sent_back_and_clean_tells_it_from_waiting(self) -> None:
        # 2026-10-17 に my_notes で、--land が止まった部署が未解決の質問に「担当者: 段取り」と書いただけで 1 日残った
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        self.g.push(self.place, "HEAD", "dept/a")
        self.assertEqual(self.kind(), "unlanded")
        got = self.after()
        self.assertIn("origin/main", given(got))
        self.assertIn("--land '調べ'", given(got))
        self.assertIn("--ask src", given(got))   # 打てなければ窓口（会社の名前）に頼む
        self.assertNotIn("--done", given(got))
        row = self.clean_row()
        # origin の部署のブランチに先頭が在るので、入れ損ね（origin/main に入っていない、の行）でなく、入れる手・畳む手を出す
        self.assertNotIn("origin/main", row)
        self.assertIn("--land 調べ", row)
        self.assertIn("--retire 調べ", row)
        # 入れてほしいと頼んだら、返事を待つ間は差し戻さず、--clean は回答待ちと出す
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "sent", "at": 1,
                                 "from": {"name": "調べ", "place": self.place}, "to": {"company": "src", "name": "desk"}})
        self.assertIsNone(self.after())
        self.assertEqual(leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh), ("waiting", ["c1"]))
        row = self.clean_row()
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("タスク番号 c1", row)
        self.assertNotIn("--land 調べ", row)

    def test_a_department_without_a_name_is_sent_back_too(self) -> None:
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "name": None}, self.g)
        self.g.commit(self.place, {}, "x")
        self.assertIn("--land '<department>'", given(self.after()))

    def test_a_department_that_handed_the_landing_to_an_open_ask_is_not_sent_back(self) -> None:
        # 2026-10-19 に my_notes で、--land が CI の赤で止まった部署が段取りに入れるのをタスク（c1）、段取りが持ち主への問い（c2）を
        # 担当者に書いて返した後も、3 回差し戻された（タスク番号 2a2001）。c2 が閉じても入っていなければ、また差し戻す
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        dept: RowParty = {"name": "調べ", "place": self.place}
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c1"), "status": "sent", "at": 1, "cause": AskId("q1"), "from": dept, "to": {"name": "段取り"}})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c2"), "status": "sent", "at": 2, "from": {"name": "段取り"}, "to": {"name": "社長室"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d1"), "ask": AskId("c1"), "status": "sent", "at": 3, "holders": [{"holder": "c2", "ask": AskId("c2")}]})
        self.assertIsNone(self.after())
        self.assertEqual(leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh), ("handed", ["c1"]))
        row = self.clean_row()   # 預けたタスク番号と、追う手（--todo）と、入れる手を出す
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("タスク番号 c1", row)
        self.assertIn("--todo", row)
        self.assertIn("--land 調べ", row)
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d2"), "ask": AskId("c2"), "status": "sent", "at": 4})
        self.assertIn("--land '調べ'", given(self.after()))
        # 預け先として数えるのは、今のタスク（q1）を受けてから出したタスクだけ（前のタスクの子や、ほかの部署のタスクを担当者に書いても外れない）
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c3"), "status": "sent", "at": 5, "cause": AskId("q0"), "from": dept, "to": {"name": "段取り"}})
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d3"), "ask": AskId("c3"), "status": "sent", "at": 6, "holders": [{"holder": "c4", "ask": AskId("c4")}]})
        deliver.log(self.inbox, {"kind": "ask", "id": AskId("c4"), "status": "sent", "at": 5, "from": {"name": "段取り"}, "to": {"name": "社長室"}})
        self.assertIn("--land '調べ'", given(self.after()))

    def asked(self, ask_id: str, at: float, by: str | None = None, to: str = "段取り") -> None:
        """by（省けばこの場の部署）が to に頼んだタスクの行をログに置く（結果報告の後の --ask と同じく、親のタスク cause は書かない）。"""
        deliver.log(self.inbox, {"kind": "ask", "id": AskId(ask_id), "status": "sent", "at": at, "cause": None,
                                 "from": {"name": by} if by else {"name": self.DEPT, "place": self.place}, "to": {"name": to}})

    def answered(self, ask_id: str, at: float, *holders: str) -> None:
        """タスク ask_id の結果報告の行をログに置く。holders は、未解決の質問の担当者に書いたタスク番号。"""
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId(f"d-{ask_id}"), "ask": AskId(ask_id), "status": "sent", "at": at,
                                 **({"holders": [{"holder": x, "ask": AskId(x)} for x in holders]} if holders else {})})

    def sent_back(self) -> str | None:
        """部署のターンの終わりに、Stop のフックが差し戻す文（差し戻さなければ None）。"""
        out = io.StringIO()
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        stops.stop_hook(io.StringIO(payload), out, tmp_dir=self.stop_counts)
        return json.loads(out.getvalue())["reason"] if out.getvalue() else None

    def sent_back_to_the_limit(self) -> None:
        """結果報告し終えたが main に入れていない部署を、差し戻しの回数の上限まで差し戻した形。"""
        self.shape(self.LAND)
        # 今のタスクの結果報告の行は依頼元の受信箱（ここでは別の会社の物）に在る
        boss, self.stop_counts = scratch_inbox(), scratch()
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "config": self.cfg, "boss-inbox": boss}, self.g)
        self.g.commit(self.place, {}, "x")
        self.asked("c0", 1)   # 結果報告の前に出したタスクは、入れるのを頼んだ物と数えない
        self.answered("c0", 2)
        deliver.log(boss, {"kind": "deliver", "id": AskId("dq"), "ask": AskId("q1"), "status": "sent", "at": 3, "to": {"name": "依頼元"}})
        got = [self.sent_back() for _ in range(deliver.STOP_LIMIT + 1)]
        self.assertEqual([x is not None for x in got], [True] * deliver.STOP_LIMIT + [False], got)
        self.assertIn("--land '調べ'", given(got[0]))

    def test_an_ask_sent_after_delivery_without_a_cause_counts_as_handed_and_rearms_the_limit(self) -> None:
        # 差し戻しの文が勧める形: 結果報告の後に --ask で入れるのを頼む
        self.sent_back_to_the_limit()
        self.asked("c1", 4)
        self.asked("c2", 5, by="段取り", to="社長室")
        self.answered("c1", 6, "c2")
        self.assertIsNone(self.sent_back())
        self.answered("c2", 7)
        self.assertIn("--land '調べ'", self.sent_back() or "")   # 上限まで差し戻した後でも、預けた先の答えが出れば、また差し戻す

    def test_waiting_for_an_answer_rearms_the_limit_too(self) -> None:
        # 返事を待つ間（waiting）も回数を 0 に戻す。担当者の無い返事が来れば、また差し戻す
        self.sent_back_to_the_limit()
        self.asked("c5", 8)
        self.assertIsNone(self.sent_back())
        self.answered("c5", 9)
        self.assertIn("--land '調べ'", self.sent_back() or "")

    def test_a_resident_department_is_sent_back_only_for_an_unlanded_branch(self) -> None:
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "lifecycle": "persistent"}, self.g)
        self.assertIsNone(self.after())
        self.g.commit(self.place, {}, "x")
        self.assertEqual(self.kind(), "unlanded")
        got = self.after()
        self.assertIn("--land '調べ'", given(got))
        self.assertIn("origin/main", given(got))
        self.assertNotIn("--done", given(got))

    def test_an_unlanded_branch_is_not_sent_back_where_the_company_lands_by_pr(self) -> None:
        self.shape('[land]\nmode = "pr"\n')
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.commit(self.place, {}, "x")
        self.assertIsNone(self.after())
        self.assertEqual(given(leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh))[0], "unlanded")

    def test_a_landed_one_time_department_is_sent_back_to_mark_done(self) -> None:
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)
        self.assertIsNone(self.after())   # 結果報告していないタスクは deliver.stop_verdict が差し戻す
        provision.mark(self.place, self.src, {"delivered": "q1"}, self.g)
        self.assertEqual(self.kind(), "finish")
        got = self.after()
        self.assertIn("--done", given(got))
        self.assertIn("q1", given(got))
        self.assertNotIn("--land", given(got))
        self.assertIsNone(self.after(count=deliver.STOP_LIMIT))
        self.assertIsNone(stops.stop_after({"session_id": SessionId("other")}, stops.Site(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.ports.gh, self.g),
                                           stops.SentBack(0), os.path.dirname(self.cfg)))   # 同じ作業場の別の会話
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId("q2"), "line": "タスクです（タスク番号 q2）", "marks": {"ask": "q2"}})
        self.assertIsNone(self.after())   # 順番待ちは待ち受けが渡す
        wakequeue.pull(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))[0])
        provision.mark(self.place, self.src, {wakenames.FINISHED: "s-dept"}, self.g)
        self.assertIsNone(self.after())
        provision.mark(self.place, self.src, {wakenames.FINISHED: None, "lifecycle": "persistent"}, self.g)
        self.assertIsNone(self.after())   # always の部署は畳まない
        self.assertIsNone(stops.stop_after({"session_id": SessionId("s-desk")}, stops.Site(self.src, Attrs.of({"role": "窓口", "name": "desk", "ask": "q1",
                                                                                "delivered": "q1"}), self.ports.gh, self.g), stops.SentBack(0),
                                           os.path.dirname(self.cfg)))

    def test_the_stop_hook_sends_back_after_delivery_up_to_the_limit(self) -> None:
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        got = []
        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(deliver.STOP_LIMIT + 1):
                out = io.StringIO()
                stops.stop_hook(io.StringIO(payload), out, tmp_dir=tmp)
                got.append(json.loads(out.getvalue())["reason"] if out.getvalue() else None)
        self.assertTrue(all("--done" in given(x) for x in got[:-1]), got)
        self.assertIsNone(got[-1])

    def test_the_stop_hook_reads_the_land_mode_and_sends_back_an_unlanded_branch(self) -> None:
        self.shape(self.LAND)
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1", "config": self.cfg}, self.g)
        self.g.commit(self.place, {}, "x")
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place, "background_tasks": []})
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            stops.stop_hook(io.StringIO(payload), out, tmp_dir=tmp)
        self.assertIn("--land '調べ'", json.loads(out.getvalue())["reason"])
