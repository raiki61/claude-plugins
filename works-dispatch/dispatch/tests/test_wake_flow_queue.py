"""--ask・--deliver・--take・--withdraw・--note・--say・--forward が待ち受けに知らせる道（下）: 順番待ちと結果報告。"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import sys
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, PaneId, SessionId
from gitcore import GitDir
from deptattrs import Attrs
import askflow
import asknew
import askqueue
import queues
import relays
import stops
import convos
import deliver_find
import unstick
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision, role, wake
from taskcore import ledger, remind
from .portstubs import swap
from .wake_cases import dead_pid, FlowBase
from .deliver_cases import GOOD
from .worlds import summary_file
from .typed import given, party

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    import argparse
    from asktypes import GoalRule, StartDept
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager
    from typing import Any
    from movetypes import SeenDept
    from wiring import Ports
    from taskcore.viewtypes import LogRow


class WakeFlowQueue(FlowBase):
    """順番待ち（--take・--withdraw・--first）と知らせ（--note・--say・--forward）と結果報告（--deliver）が、待ち受けへログの知らせで届く。"""

    def test_the_same_ask_twice_returns_the_first_number(self) -> None:
        self.listen("調べ", self.dept_place())
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "これを調べて")[0], 0)
        first = wakequeue.queued(self.inbox, self.dept_place())[0]["id"]
        asks = len([r for r in deliver.records(self.inbox) if r.get("kind") == "ask"])
        self.ports.now = lambda: 99
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "  これを調べて  ")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"タスク {first} → ", out)
        self.assertEqual(len([r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]), asks)   # タスクの行を足さない
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 1)

    def test_an_ask_records_its_reply_deadline_and_who_waits_for_it(self) -> None:
        self.listen("調べ", self.dept_place())
        self.ports.now = time.time
        for on in ("来週", "2001-01-02"):   # 読めない期限と、もう過ぎた期限では頼まない
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて", "--on", on)
            self.assertEqual((rc, wakequeue.queued(self.inbox, self.dept_place())), (2, []), out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて", "--on", "2099-01-02")
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        self.assertEqual(row["on"], remind.parse_on("2099-01-02"))
        self.assertEqual(row["boss"]["inbox"], self.inbox)

    def test_a_department_busy_with_an_ask_gets_the_next_one_queued(self) -> None:
        # 待ち受けの跡は在るが今は会話の処理が見えない。前のタスクを結果報告していない
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        self.listen("調べ", self.dept_place(), owner=dead_pid())
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "次のタスク")
        self.assertEqual(rc, 0, out)
        rec = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"][-1]
        self.assertEqual(rec["status"], "queued")
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 1)
        self.assertIn(rec["detail"], out)   # ログに残した訳と同じ物を出す
        self.assertEqual(self.prompts(), [])

    def test_an_idle_department_without_a_living_waiter_gets_the_ask_queued_not_typed(self) -> None:
        # 待ち受けが居なくても窓には打たない（タスク番号 9dccfe・d70b23）。順番待ちに積み、止まった順番待ちと同じに起動し直して渡させる
        self.listen("調べ", self.dept_place(), owner=dead_pid())   # 7 日の持ち時間が尽きた・待ち受けの誤りなど
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 1)
        self.assertIn(unstick.STALLED, out)

    def test_an_ask_handed_meanwhile_keeps_its_asker_and_the_new_one_queues(self) -> None:
        # 部署を読んだ時はタスクが無く待ち受けも見えなかったが、積む前に待ち受けが順番待ちのタスク a1 を渡した。新しいタスクは順番待ちに
        # 積み、部署の属性の a1 の依頼元を上書きしない（2026-10-17 に my_notes の調べもので、窓に打った後のタスクが前のタスクの依頼元を
        # 上書きした。タスク番号 20261017-082903-87f45f。今は窓に打たず、属性は渡すときに待ち受けが書く）
        provision.mark(self.place, self.src, {"ask": "a0", "delivered": "a0", "boss": "desk"}, self.g)
        self.listen("調べ", self.dept_place(), owner=dead_pid())
        real = convos.live_window

        def handed_meanwhile(dept: SeenDept, ports: Ports) -> PaneId | None:
            provision.mark(self.place, self.src, {"ask": "a1", "boss": "段取り"}, self.g)
            return real(dept, ports)
        with swap(convos, "live_window", convos.live_window)(handed_meanwhile):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "これを調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"]), ("a1", "段取り"))
        (item,) = wakequeue.queued(self.inbox, self.dept_place())
        [rec] = self.logged("ask")
        self.assertEqual((item["marks"]["boss"], rec["status"]), ("desk", "queued"))
        self.assertIn(rec["detail"], out)   # ログに残した訳と同じ物を出す

    def test_ask_dry_run_names_the_queue(self) -> None:
        self.listen("調べ", self.dept_place())
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn(wakequeue.queue_dir(self.inbox, self.dept_place()), out)   # 積む順番待ちの置き場
        self.assertIn("調べて", out)   # 渡す 1 行
        self.assertEqual((deliver.records(self.inbox), wakequeue.queued(self.inbox, self.dept_place())), ([], []))

    def queue_two(self) -> list[wakequeue.Found]:
        """順番待ちに 2 件積み、(先の件, 後の件) を返す。"""
        self.listen("調べ", self.dept_place())
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "先のタスク")[0], 0)
        self.ports.now = lambda: 99
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "急ぎのタスク")[0], 0)
        return wakequeue.queued(self.inbox, self.dept_place())

    def test_take_pulls_a_later_ask_ahead_and_the_department_receives_it_now(self) -> None:
        # 積んだ順を飛ばして、急ぎのタスクを今受ける（2d707e。順番待ちのファイルを手で動かさない）
        first, urgent = self.queue_two()
        rc, out = self.main(self.place, "--take", urgent["id"])
        self.assertEqual(rc, 0, out)
        self.assertIn(urgent["line"], out)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())], [first["id"]])
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["boss"]), (urgent["id"], "desk"))   # 待ち受けが渡すときと同じ属性
        taken = [r for r in deliver.records(self.inbox) if r.get("kind") == "taken"]
        self.assertEqual([(r["id"], r["skipped"], party(r["to"])["name"]) for r in taken], [(urgent["id"], [first["id"]], attrs["name"])])
        # 記録の行で、受けた部署の会話を知らせと取り違えて起動しない（to が字の行だけが知らせ。設計の 3.1）
        me = wakenames.address(convos.inbox_company(self.inbox, os.path.dirname(self.cfg), self.g), attrs["name"])
        self.assertFalse([r for r in taken if wake.mine(r, {me})])

    def test_take_waits_until_the_current_ask_is_delivered_and_only_takes_its_own_queue(self) -> None:
        first, urgent = self.queue_two()
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        rc, out = self.main(self.place, "--take", urgent["id"])
        self.assertEqual(rc, 2, out)
        self.assertIn("a0", out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 2)   # 取らない
        provision.mark(self.place, self.src, {"delivered": "a0"}, self.g)
        rc, out = self.main(self.src, "--take", urgent["id"])   # 本社（窓口）の順番待ちには無い
        self.assertEqual(rc, 2, out)
        self.assertEqual(len(wakequeue.queued(self.inbox, self.dept_place())), 2)

    def hand_on(self, code: int, item: wakequeue.Found, task: str, branch: str, *more: str) -> tuple[argparse.Namespace, str]:
        """順番待ちの item を --take … --ask 作業 で回す。頼む道（askflow.send）は code を返す偽物（0 なら届いた）。頼まれた引数。"""
        got = asknew.Asked(code) if code else asknew.Asked(0, item["id"], {"company": "co", "name": task, "role": "作業"})
        with mock.patch.object(askflow, "send", return_value=got) as ask:
            out = self.expect(code, self.place, "--take", item["id"], "--ask", "作業", "--task", task, "--branch", branch, *more)
        ask.assert_called_once()
        return ask.call_args.args[0], out

    # 担当が手一杯のとき、受け持ちの名前の付いた作業へ回す。結果報告は元の依頼元に返るよう、タスク番号と依頼元を渡す
    def test_take_with_ask_puts_it_back_where_it_was_when_the_hand_on_fails(self) -> None:
        first, urgent = self.queue_two()
        _, out = self.hand_on(1, urgent, "調べ：急ぎ", "b/x")
        self.assertIn(urgent["id"], out)
        self.assertEqual([q["id"] for q in self.queued()], [first["id"], urgent["id"]])
        self.assertEqual(self.logged("taken"), [])

    def test_take_with_ask_hands_it_on_with_the_same_number_and_asker(self) -> None:
        first, urgent = self.queue_two()
        a, _ = self.hand_on(0, urgent, "調べ：急ぎ", "b/x")
        self.assertEqual((a.ask_id, a.brief, a.text, a.task), (urgent["id"], urgent["file"], None, "調べ：急ぎ"))
        self.assertEqual(a.from_boss["boss"], "desk")
        self.assertNotIn("ask", a.from_boss)
        a, _ = self.hand_on(0, first, "調べ：先", "b/y", "--text", "割り振りが回した")   # 回す側の添え書きは、元の本文の前に置く
        self.assertEqual(a.text, None)
        self.assertRegex(pathlib.Path(a.brief).read_text(encoding="utf-8"), r"^割り振りが回した\n\n---\n\n.*先のタスク")
        self.assertEqual(self.queued(), [])
        self.assertEqual([(r["id"], r["to"], r["name"]) for r in self.logged("taken")],
                         [(urgent["id"], {"ask": "作業"}, "調べ：急ぎ"), (first["id"], {"ask": "作業"}, "調べ：先")])

    def test_take_with_ask_and_text_keeps_the_original_body_when_the_hand_on_fails(self) -> None:
        # 添え書きを足した本文は元のタスクと同じファイルに書く。頼み直しが断られて順番待ちに戻すときは、元の本文に戻す
        first, _ = self.queue_two()
        before = pathlib.Path(given(first["file"])).read_text(encoding="utf-8")
        with swap(askflow, "send", askflow.send)(lambda *a: asknew.Asked(2)):
            for _ in range(2):
                rc, out = self.main(self.place, "--take", first["id"], "--ask", "作業", "--task", "調べ：先", "--branch", "b/y",
                                    "--text", "割り振りが回した")
                self.assertEqual(rc, 2, out)
        self.assertEqual(pathlib.Path(given(first["file"])).read_text(encoding="utf-8"), before)

    def test_withdraw_waits_for_a_hand_on_to_settle_instead_of_closing_the_ask_under_it(self) -> None:
        # 頼み直す間（部署を立てる数十秒）、件はどの順番待ちにも無い。そこで中止と閉じると、閉じたタスクが頼み直した先で動くか、順番待ちに戻る
        first, _ = self.queue_two()

        def hand_on(asked: asknew.Asked) -> int | None:
            def send(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, goal: GoalRule | None = None) -> asknew.Asked:
                rc, out = self.main(self.src, "--withdraw", first["id"])
                self.assertEqual(rc, 2, out)
                self.assertIn("頼み直している", out)
                return asked
            with swap(askflow, "send", askflow.send)(send):
                return self.main(self.place, "--take", first["id"], "--ask", "作業", "--task", "調べ：先", "--branch", "b/y")[0]

        def withdrawn() -> list[str | None]:
            return [r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]
        self.assertEqual(hand_on(asknew.Asked(2)), 2)   # 頼み直せずに戻した。終わった後の中止は、戻した件を消す
        self.assertIsNotNone(wakequeue.find(self.inbox, first["id"]))
        self.assertEqual(withdrawn(), [])
        self.assertEqual(hand_on(asknew.Asked(0, first["id"], {"company": "co", "name": "調べ：先", "role": "作業"})), 0)
        self.assertEqual(withdrawn(), [])
        self.assertIsNone(wakequeue.find(self.inbox, first["id"]))

    def meanwhile(self, change: Callable[[wakequeue.Found], object]) -> AbstractContextManager[object]:
        """順番待ちの件を番号で見つけた直後に、ほかの道が change（見つけた件を受ける）をした形にする（with で使う）。"""
        real = queues.find_queued

        def find(*a: Any, **kw: Any) -> tuple[wakequeue.Found | None, list[str]]:
            item, notes = real(*a, **kw)
            change(given(item))
            return item, notes
        return swap(queues, "find_queued", queues.find_queued)(find)

    def test_a_note_added_between_finding_an_ask_and_changing_it_survives_every_command(self) -> None:
        def note(item: wakequeue.Found) -> None:
            wakequeue.edit(item, lambda now: {**now, "added": [*(now.get("added") or []), "間の足し"]})
        first, _ = self.queue_two()
        for typed, added in ((("--first",), 1), (("--note",), 3)):   # --note は、間の足し 2 つと自分の足し
            with self.meanwhile(note):
                rc, out = self.main(self.src, *typed, first["id"], *(["--text", "自分の足し"] if typed == ("--note",) else []))
            self.assertEqual(rc, 0, out)
            item = wakequeue.find(self.inbox, first["id"])
            self.assertIn("front", given(item))
            self.assertEqual(len(given(item)["added"]), added)
        with self.meanwhile(note), swap(askflow, "send", askflow.send)(lambda *a: asknew.Asked(2)):   # 頼み直せずに戻す
            rc, out = self.main(self.place, "--take", first["id"], "--ask", "作業", "--task", "調べ：先", "--branch", "b/y")
        self.assertEqual(rc, 2, out)
        self.assertEqual(len(given(wakequeue.find(self.inbox, first["id"]))["added"]), 4)

    def test_a_note_on_a_queued_ask_reaches_the_department_it_is_handed_on_to(self) -> None:
        first, _ = self.queue_two()
        before = pathlib.Path(given(first["file"])).read_text(encoding="utf-8")
        self.expect(0, self.src, "--note", first["id"], "--text", "範囲に B も足す")
        for more in ([], ["--text", "割り振りが回した"]):   # 頼み直せずに戻したら、足しは件に残り、本文は元のまま
            self.hand_on(1, first, "調べ：先", "b/y", *more)
            self.assertEqual(pathlib.Path(given(first["file"])).read_text(encoding="utf-8"), before)
            self.assertEqual(len(given(wakequeue.find(self.inbox, first["id"]))["added"]), 1)
        a, _ = self.hand_on(0, first, "調べ：先", "b/y", "--text", "割り振りが回した")
        body = pathlib.Path(a.brief).read_text(encoding="utf-8")
        self.assertEqual([body.count(x) for x in ("割り振りが回した", "先のタスク", "範囲に B も足す")], [1, 1, 1])

    def test_an_ask_withdrawn_between_finding_it_and_changing_it_does_not_come_back(self) -> None:
        for typed in (["--first"], ["--note"]):
            first, _ = self.queue_two()
            with self.meanwhile(wakequeue.pull):
                rc, out = self.main(self.src, *typed, first["id"], *(["--text", "足し"] if typed == ["--note"] else []))
            self.assertEqual(rc, 2, out)
            self.assertIsNone(wakequeue.find(self.inbox, first["id"]))
            for q in wakequeue.queued(self.inbox, self.dept_place()):
                wakequeue.pull(q)

    def test_take_with_ask_does_not_put_back_an_ask_that_reached_the_new_department(self) -> None:
        # 部署の会話は起動してタスクが届いたが、窓につなげずに立てる道が 0 以外を返した。前は順番待ちに戻し、同じタスクが 2 度渡った
        first, _ = self.queue_two()

        def fake_send(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, goal: GoalRule | None = None) -> asknew.Asked:
            return asknew.Asked(1, a.ask_id, {"company": "co", "name": "調べ：先", "role": "作業"})
        note = "割り振りが回した"
        with swap(askflow, "send", askflow.send)(fake_send):
            rc, out = self.main(self.place, "--take", first["id"], "--ask", "作業", "--task", "調べ：先", "--branch", "b/y",
                                "--text", note)
        self.assertEqual(rc, 1, out)
        self.assertNotIn(first["id"], [q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())])
        self.assertTrue(pathlib.Path(given(first["file"])).read_text(encoding="utf-8").startswith(note), "届いた部署が読む本文を戻さない")
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "taken"], [first["id"]])

    def test_an_ask_handed_on_to_a_queue_can_be_received_at_once_and_stays_only_there_when_the_rest_fails(self) -> None:
        # 積んだ後に部署を動かす段は数十秒かかる。その間も積んだ先は件を取れ、その段が例外で終わっても、件は元の順番待ちに戻らない
        first, urgent = self.queue_two()
        received: list[bool] = []
        inbox = self.inbox

        def wake_dept(self: askqueue._QueueAsk) -> str | None:
            with wakequeue.hold(given(wakequeue.find(inbox, first["id"]))) as got:
                received.append(got is not None)
            raise OSError("端末の口が落ちた")
        with swap(askqueue._QueueAsk, "wake_dept", askqueue._QueueAsk.wake_dept)(wake_dept), contextlib.suppress(OSError):
            self.main(self.src, "--take", first["id"], "--ask", "調べ")
        self.assertEqual(received, [True])
        self.assertEqual([q["id"] for q in self.queued()], [first["id"], urgent["id"]])
        self.assertEqual(os.listdir(os.path.join(self.inbox, wakequeue.HELD_DIR)), [])

    def test_withdraw_drops_an_ask_and_leaves_it_in_the_ledger(self) -> None:
        first, urgent = self.queue_two()
        rc, out = self.main(self.place, "--withdraw", first["id"], "--dry-run")
        self.assertEqual((rc, len(wakequeue.queued(self.inbox, self.dept_place()))), (0, 2), out)
        rc, out = self.main(self.place, "--withdraw", first["id"])
        self.assertEqual(rc, 0, out)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())], [urgent["id"]])
        self.assertEqual([r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"], [first["id"]])
        rc, out = self.main(self.place, "--withdraw", first["id"])
        self.assertEqual(rc, 2, out)
        self.assertIn(first["id"], out)
        self.assertIn(ledger.STATES["dropped"][0], out)   # ログの閉じ方の字
        self.assertEqual(len([r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]), 1)

    def test_withdraw_closes_an_ask_the_ledger_shows_open_with_nothing_behind_it(self) -> None:
        # 2026-10-17 の朝、--withdraw の無かった頃に段取りが順番待ちの件を手で動かし、ログには順番待ちのまま残った（my_notes の 5b3433 など）
        first, _ = self.queue_two()
        os.unlink(first["path"])
        rc, out = self.main(self.place, "--withdraw", first["id"], "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertFalse([r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"])
        rc, out = self.main(self.place, "--withdraw", first["id"])
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]
        self.assertIn(row["why"], out)   # ログに残した訳を出す
        self.assertEqual((row["id"], row["was"], row["why"]), (first["id"], "queued", "順番待ちの置き場に無い"))
        self.assertEqual(self.main(self.place, "--withdraw", first["id"])[0], 2)

    def test_withdraw_does_not_close_an_ask_queued_while_it_waits_for_the_department(self) -> None:
        # --ask は、頼んだ行をログに書いてから件を積む。その間に打った --withdraw は、部署の錠を待つ間に積まれた件を見て止まる
        first, _ = self.queue_two()
        os.unlink(first["path"])
        real = wakemark.ask_lock

        @contextlib.contextmanager
        def ask_lock(inbox: InboxDir | None, place: GitDir | None, pause: Callable[[float], object] = time.sleep) -> Iterator[None]:
            wakequeue.enqueue(self.inbox, self.dept_place(), first)
            with real(inbox, place, pause):
                yield
        with swap(wakemark, "ask_lock", real)(ask_lock):
            rc, out = self.main(self.src, "--withdraw", first["id"])
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.logged("withdrawn"), [])
        self.assertIsNotNone(wakequeue.find(self.inbox, first["id"]))

    def test_withdraw_does_not_close_an_ask_the_department_still_holds(self) -> None:
        self.ask_taken("調べ", "--text", "これを調べて")
        held = self.g.worktree_attrs(self.place)["ask"]
        rc, out = self.main(self.src, "--withdraw", held)
        self.assertEqual(rc, 2, out)
        self.assertIn(self.place, out)
        self.assertIn(f"--note {held}", out)   # 中止を伝えるコマンド
        self.assertFalse([r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"])
        # 部署の属性がほかのタスクに替わった（10-16 の 75aeee は、69 秒後に同じ本文のタスクが別の部署へ出た）なら閉じる
        provision.mark(self.place, self.src, {"ask": "20261019-000000-ffffff"}, self.g)
        rc, out = self.main(self.src, "--withdraw", held)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]
        self.assertEqual((row["was"], row["why"]), ("working", f"受けた作業場 {self.place} の部署は、今はこのタスクを受けていない"))

    def test_withdraw_closes_an_ask_whose_worktree_is_gone_and_stops_on_an_unknown_one(self) -> None:
        # 10-16 の 75aeee: 宛先の作業場が結果報告せずに消えた
        gone = str(pathlib.Path(self.root) / "gone")
        i = AskId("20261016-103911-aaaaaa")
        deliver.log(self.inbox, {"id": i, "kind": "ask", "at": 1, "status": "sent", "file": None,
                                 "from": {"name": "desk", "place": self.src}, "to": {"name": "点検", "path": gone}})
        rc, out = self.main(self.src, "--withdraw", i)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]
        self.assertEqual((row["was"], row["why"]), ("working", f"受けた作業場 {gone} がもう無い"))
        rc, out = self.main(self.src, "--withdraw", "20261016-103911-bbbbbb")
        self.assertEqual(rc, 2, out)
        self.assertIn("20261016-103911-bbbbbb", out)
        self.assertEqual(len([r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"]), 1)

    def test_an_ask_taken_here_is_working_and_not_closed_by_withdraw(self) -> None:
        # --take をその場で受けたタスクは taken の行だけを残す。ログで順番待ちのままに見えると、--todo が置き場に無いと注記した
        first, _ = self.queue_two()
        self.assertEqual(self.main(self.place, "--take", first["id"])[0], 0)
        rc, out = self.main(self.src, "--withdraw", first["id"])
        self.assertEqual(rc, 2, out)
        self.assertIn(f"--note {first['id']}", out)   # 中止を伝えるコマンド
        self.assertFalse([r for r in deliver.records(self.inbox) if r.get("kind") == "withdrawn"])

    def test_first_moves_a_queued_ask_to_the_head_and_leaves_it_in_the_ledger(self) -> None:
        first, urgent = self.queue_two()
        rc, out = self.main(self.src, "--first", urgent["id"], "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())], [first["id"], urgent["id"]])
        rc, out = self.main(self.src, "--first", urgent["id"])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 件", out)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())], [urgent["id"], first["id"]])
        self.assertEqual(given(wakequeue.pull(wakequeue.queued(self.inbox, self.dept_place())[0]))["id"], urgent["id"])   # 待ち受けが渡すのも先頭から
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "reordered"]
        self.assertEqual((moved["id"], moved["passed"]), (urgent["id"], [first["id"]]))
        rc, out = self.main(self.src, "--first", urgent["id"])
        self.assertEqual(rc, 2, out)

    def test_note_on_a_queued_ask_rides_on_the_line_it_is_handed_with(self) -> None:
        first, urgent = self.queue_two()
        rc, out = self.main(self.src, "--note", first["id"], "--text", "範囲に B も足す")
        self.assertEqual(rc, 0, out)
        self.assertEqual([q["id"] for q in wakequeue.queued(self.inbox, self.dept_place())], [first["id"], urgent["id"]])   # 順は替えない
        text = deliver.queued_text(given(wakequeue.pull(wakequeue.queued(self.inbox, self.dept_place())[0])), "<受け手>", wake.wake_text)
        self.assertIn(first["line"], text)
        self.assertRegex(text, rf"<受け手> --deliver .*\nタスクの足しです（タスク番号 {first['id']} への、desk から。足しの番号 \S+）: 範囲に B も足す")
        (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "note"]
        self.assertEqual((rec["ask"], rec["status"]), (first["id"], "queued"))
        self.assertEqual(self.prompts(), [])

    def test_note_on_a_held_ask_goes_through_the_ledger_and_not_the_window(self) -> None:
        # ターンの途中の部署（待ち受けは居ないが跡は在る）にも、窓に打たずにログで届く。ターンの終わりの待ち受けが渡す
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        to = self.listen("調べ", self.dept_place(), owner=dead_pid())
        rc, out = self.main(self.src, "--note", "a0", "--text", "中止する。止めて、どこまで済んだかを返す")
        self.assertEqual(rc, 0, out)
        self.assertIn("a0", out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("prompt", "run")], [])
        notice = next(r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str))
        self.assertEqual((notice["to"], notice["kind"]), (to, wake.NOTE))
        for part in ("a0", "desk", notice["id"], "中止する。止めて、どこまで済んだかを返す"):   # タスク番号・足した者・足しの番号・本文
            self.assertIn(part, given(notice["text"]))
        (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "note" and not isinstance(r.get("to"), str)]
        self.assertEqual((rec["ask"], rec["status"], party(rec["to"])["wake"]), ("a0", "noticed", to))
        self.assertIn(rec["detail"], out)   # ログに残した渡り方と同じ物を出す

    def test_note_without_a_waiter_goes_through_the_ledger_and_stops_once_delivered(self) -> None:
        # 待ち受けの跡の無い部署にも窓には打たず、ログの知らせで置く（タスク番号 9dccfe・d70b23）。初めての待ち受けが取りこぼさないように、
        # 読んだ所をログの終わりに書いてから置く
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        rc, out = self.main(self.src, "--note", "a0", "--text", "B も見る")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        notice = next(r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str))
        self.assertEqual(notice["kind"], wake.NOTE)
        for part in ("a0", "desk", notice["id"], "B も見る"):   # タスク番号・足した者・足しの番号・本文
            self.assertIn(part, given(notice["text"]))
        self.assertTrue(os.path.exists(wakestate.pos_path(self.inbox, self.dept_place())))
        provision.mark(self.place, self.src, {"delivered": "a0"}, self.g)
        before = deliver.records(self.inbox)
        rc, out = self.main(self.src, "--note", "a0", "--text", "B も見る")
        self.assertEqual(rc, 2, out)
        self.assertIn("a0", out)
        self.assertIn("--ask", out)   # 足すなら新しいタスクとして打つコマンド
        rc, out = self.main(self.src, "--note", "nope", "--text", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("nope", out)
        self.assertEqual(deliver.records(self.inbox), before)   # 止めた足しは置かない
        rc, out = self.main(self.src, "--note", "a0")
        self.assertEqual(rc, 2, out)

    def test_note_runs_the_note_check_of_the_company_and_stops_when_it_fails(self) -> None:
        # 会社の足しの決まり（my_notes の見出しの印）を、その会社のフックが見えない所から打った足しにも効かせる。ゲートは会社の
        # origin の既定のブランチの中身で走り、足しを JSON で受ける（タスク 6b548f）
        script = pathlib.Path(self.src, "note_gate.py")
        script.write_text("import json,sys\nd=json.load(sys.stdin)\n"
                          "ok = d['body'].startswith('## 持ち主の言葉') and (d['side'], d['ask'], d['to']) == ('to', 'a0', '調べ') "
                          "and 'version' in d\nprint('見出しの印が無い。')\nsys.exit(0 if ok else 1)\n", encoding="utf-8")
        self.shape(f'note_check = {json.dumps(pathlib.Path(sys.executable).as_posix() + " note_gate.py")}\n'
                   '[[roles]]\nname = "調べ役"\n')
        self.g.push(self.src, self.g.commit(self.src, {"note_gate.py": script.read_text(encoding="utf-8")}, "gate"), "main")
        self.g.fetch(self.src, "main")
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        rc, out = self.main(self.src, "--note", "a0", "--text", "B も見る", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("note_check", out)   # 止めたゲートの設定の名前
        self.assertIn("見出しの印が無い。", out)
        rc, out = self.main(self.src, "--note", "a0", "--text", "B も見る")
        self.assertEqual(rc, 2, out)
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "note"], [])   # 止めた足しは置かない
        rc, out = self.main(self.src, "--note", "a0", "--text", "## 持ち主の言葉\n「B も見て」")
        self.assertEqual(rc, 0, out)
        # 通した足しは 1 件。ログには、部署への知らせ（to が字）と足しの記録（to が宛先の表）の 2 行が同じ足しの番号で入る
        notes = [r for r in deliver.records(self.inbox) if r.get("kind") == "note"]
        self.assertEqual(len({r["id"] for r in notes}), 1, notes)
        self.assertEqual(sorted(type(r.get("to")).__name__ for r in notes), ["dict", "str"], notes)

    def test_note_to_a_fallen_department_revives_it_and_leaves_the_line_to_its_listener(self) -> None:
        # 窓に会話が居ない部署への足し: ログに置いてから attach で戻す。戻した窓にも打たない（--say と同じ渡し方。タスク番号 d70b23）
        provision.mark(self.place, self.src, {"ask": "a0", "boss": "desk"}, self.g)
        self.fall()
        rc, out = self.main(self.src, "--note", "a0", "--text", "C も見る")
        self.assertEqual(rc, 0, out)
        self.assertIn(("run", self.window, "claude-a1 attach d"), self.ports.term.writes)
        self.assertEqual(self.prompts(), [])
        notice = next(r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str))
        self.assertEqual(notice["kind"], wake.NOTE)

    EMPTY_BOX = f"{'─' * 20}\n❯ \n{'─' * 20}\n"   # 手の空いた窓（入力フィールドが空）

    def test_say_to_a_listening_department_goes_through_the_ledger(self) -> None:
        # タスクに結び付かない知らせも、待ち受けの居る部署には窓に打たずにログで届く（herdr で直に打たない。タスク番号 23101c）
        to = self.listen("調べ", self.dept_place())
        rc, out = self.main(self.src, "--say", "調べ", "--text", "main が進んだので取り込んでから続ける")
        self.assertEqual(rc, 0, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] in ("prompt", "run")], [])
        notice = next(r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str))
        self.assertEqual((notice["to"], notice["kind"]), (to, wake.SAY))
        self.assertTrue(wake.mine(notice, [to]))
        self.assertIn("知らせです（desk から。タスク番号", given(notice["text"]))
        self.assertIn("main が進んだので取り込んでから続ける 返事は要らない", given(notice["text"]))
        (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and not isinstance(r.get("to"), str)]
        self.assertEqual((rec["status"], party(rec["to"])["wake"], party(rec["to"])["name"]), ("noticed", to, "調べ"))
        self.assertIsNone(ledger.subject(rec))   # タスクを指さない行

    def test_say_to_a_pr_department_goes_through_the_ledger_and_a_role_less_place_refuses(self) -> None:
        # dispatch が開いた PR の会話は、組み込みの役「PR」の部署（名前 #<番号>）。--say はほかの部署と同じく窓に打たず、部署の
        # 宛先でログに置き、部署の待ち受けが渡す（どのアカウントの会話にも渡る。タスク 957fdb）。PR の番号でもブランチの名前でも引ける。
        # 役の無い場所（前の版が開いた会話の作業場）には知らせを置かずに止める（待ち受けが張られず、知らせが届かない）
        place = str(pathlib.Path(self.root) / "pr7")
        self.g.add_worktree(place, "feat/7", "origin/main")
        pane = self.ports.term.open_at(place, agent="claude")["pane_id"]
        self.ports.term.talking.add(pane)
        self.ports.term.screen = self.EMPTY_BOX
        rc, out = self.main(self.src, "--say", "#7", "--text", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の無い場所", out)
        self.assertEqual([r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str)], [])
        # --nudge も同じ引き方で場所に当たり、役の無い場所には促す物が無いと訳を出して止める（会社が開いていないとは言わない）
        company = os.path.basename(os.path.normpath(self.src))
        rc, out = self.main(self.src, "--nudge", f"{company}/feat/7")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の無い場所", out)
        self.assertNotIn("開いていない", out)
        provision.mark(place, self.src, {"role": role.PR, "name": "#7", "account": "a1"}, self.g)
        to = self.listen("#7", self.g.admin_dir(place))
        for target in ("#7", "feat/7", f"{company}/feat/7"):
            with self.subTest(target):
                rc, out = self.main(self.src, "--say", target, "--text", f"レビューの指摘を見てから push する（{target}）")
                self.assertEqual((rc, self.prompts()), (0, []), out)
                notice = [r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str)][-1]
                self.assertEqual((notice["to"], notice["kind"]), (to, wake.SAY))
                self.assertIn(f"レビューの指摘を見てから push する（{target}）", given(notice["text"]))

    def test_say_to_a_department_without_a_name_refuses_and_leaves_no_notice(self) -> None:
        # 役は有るが名前（company.name）の無い作業場は、待ち受けの宛先を作れない。届いたと残さずに止める（--dry-run でも同じ）
        self.g.unset_worktree_attr(self.place, "name")
        for more in (("--dry-run",), ()):
            with self.subTest(more=more):
                rc, out = self.main(self.src, "--say", given(self.g.branch(self.place)), "--text", "x", *more)
                self.assertEqual(rc, 1, out)
                self.assertIn("名前（company.name）が無く", out)
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "say"], [])
        self.assertEqual(self.prompts(), [])

    def test_say_to_a_department_without_a_listener_restarts_an_idle_talk_but_not_a_busy_one(self) -> None:
        # 待ち受けの居ない部署: 窓には打たずログに置く。ターンの途中なら、ターンの終わりの待ち受けが渡す。手が空いていれば、
        # 裏の会話を起動し直して attach で開き、戻った会話の始まりの待ち受けが渡す（タスク番号 9dccfe）
        to = self.listen("調べ", self.dept_place(), owner=dead_pid())
        self.ports.term.screen = self.EMPTY_BOX
        self.restartable()
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        rc, out = self.main(self.src, "--say", "調べ", "--text", "main が進んだ")
        self.assertEqual((rc, self.prompts(), self.stopped), (0, [], []), out)
        (busy,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and isinstance(r.get("to"), dict)]
        self.assertIn(busy["detail"], out)   # ログに残した渡り方と同じ物を出す
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
        rc, out = self.main(self.src, "--say", "調べ", "--text", "もう 1 つ")
        self.assertEqual((rc, self.prompts(), self.stopped), (0, [], ["d"]), out)
        idle = [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and isinstance(r.get("to"), dict)][-1]
        self.assertIn("部署の裏の会話 d を起動し直して", given(idle["detail"]))   # 起動し直した会話
        self.assertNotEqual(idle["detail"], busy["detail"])
        self.assertIn(idle["detail"], out)
        notices = [r for r in deliver.records(self.inbox) if isinstance(r.get("to"), str)]
        self.assertEqual([(n["to"], n["kind"]) for n in notices], [(to, wake.SAY)] * 2)

    def test_say_to_a_fork_pr_refuses_instead_of_matching_a_same_named_branch(self) -> None:
        # fork の PR のブランチの名前（main など）は、この会社の同じ名前の作業場と取り違える
        self.ports.pr_info = lambda repo, number: {"number": number, "title": "t", "head": "main", "url": None, "state": "OPEN", "fork": True}
        rc, out = self.main(self.src, "--say", "#9", "--text", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("#9", out)
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "say"], [])
        self.assertEqual(self.prompts(), [])

    def test_say_refuses_slash_text_and_unknown_targets_and_never_types_over_a_draft(self) -> None:
        with self.subTest('コマンドの字・知らない宛先・本文の無い知らせは断る'):
            rc, out = self.main(self.src, "--say", "調べ", "--text", "/model opus")
            self.assertEqual(rc, 2, out)
            self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "say"], [])
            rc, out = self.main(self.src, "--say", "調べ", "--text", "/Users/x/a.md を読んだ", "--dry-run")   # パスで始まる文は通す
            self.assertEqual(rc, 0, out)
            rc, out = self.main(self.src, "--say", "nope", "--text", "x")
            self.assertEqual(rc, 2, out)
            self.assertIn("nope", out)
            self.assertIn("--tree", out)   # 宛先を見るコマンド
            rc, out = self.main(self.src, "--say", "調べ")
            self.assertEqual(rc, 2, out)
        # 待ち受けの居ない部署の窓に打ちかけの字が在っても、窓には打たず、起動し直しもしない（知らせはログに置く）
        with self.subTest('待ち受けの居ない部署の窓に打ちかけの字が在っても、窓には打たず、起動し直しもしな'):
            self.restartable()
            self.ports.term.screen = f"{'─' * 20}\n❯ 打ちかけ\n{'─' * 20}\n"
            rc, out = self.main(self.src, "--say", "調べ", "--text", "x")
            self.assertEqual((rc, self.prompts(), self.stopped), (0, [], []), out)
            (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and isinstance(r.get("to"), dict)]
            self.assertIn(rec["detail"], out)   # 起動し直さなかった訳と渡る道をログに残し、同じ物を出す
            self.assertIn(self.window, given(rec["detail"]))
            self.assertIn("--nudge 調べ", given(rec["detail"]))   # 字を送るか消してから打ち直すコマンド
            self.assertEqual(self.ports.term.read(self.window, 40), f"{'─' * 20}\n❯ 打ちかけ\n{'─' * 20}\n")

    # 窓口が受けたタスクを部署へ回しただけなら、依頼元（社長室）の会話を再開させない。回した先はログにだけ結ぶ
    def desk_holding(self, **more: str | None) -> str:
        """本社の窓口 desk が、社長室から受けたタスク a0 を持つ形。部署の待ち受けの宛先。"""
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "ask": "a0", "boss": "社長室", "boss-inbox": self.inbox, **more},
                       self.g)
        return self.listen("調べ", self.dept_place())

    def forward(self, code: int = 0, *more: str) -> str:
        """本社で --ask 調べ … --forward を打つ。出力。"""
        return self.expect(code, self.src, "--ask", "調べ", "--text", "回すタスク", "--forward", *more)

    def test_forward_needs_a_held_ask_and_the_dry_run_names_it_without_closing_it(self) -> None:
        self.assertIn("--forward", self.forward(2))   # 回す元のタスクが無い
        self.assertEqual(self.queued(), [])
        self.desk_holding()
        out = self.forward(0, "--dry-run")
        self.assertIn("a0", out)
        self.assertIn("社長室", out)   # 起動しない依頼元
        self.assertEqual((deliver.records(self.inbox), self.g.worktree_attrs(self.src).get("delivered")), ([], None))

    def test_forward_closes_the_held_ask_without_waking_its_asker_and_links_it_in_the_ledger(self) -> None:
        to = self.desk_holding()
        self.assertIn("a0", self.forward())
        (item,) = self.queued()
        self.assertEqual(item["marks"]["boss"], "desk")   # 回した先の結果報告は、回した側（窓口）に返る
        (row,) = self.logged("ask")
        self.assertEqual((row["id"], row["cause"]), (item["id"], "a0"))   # タスクの行の親は、打った場所が受けていたタスク
        (link,) = self.logged("forwarded")   # 同じ受信箱には 1 行だけ
        self.assertEqual((link["id"], link["child"], party(link["to"])["name"], link["boss"]["name"]), ("a0", item["id"], "調べ", "社長室"))
        self.assertEqual([r["to"] for r in deliver.records(self.inbox) if isinstance(r.get("to"), str)], [to])   # 社長室への知らせは無い
        self.assertEqual(self.g.worktree_attrs(self.src)["delivered"], "a0")
        self.expect(2, self.src, "--ask", "調べ", "--text", "別のタスク", "--forward")   # 閉じた後は、もう回す元のタスクが無い
        self.assertEqual(len(self.queued()), 1)

    def test_a_note_to_a_forwarded_ask_reaches_the_ask_it_became_until_that_closes(self) -> None:
        # 回して閉じたタスクへの足しは、回した先のタスクに届く（「もう結果報告した」で止めない）。回した先も閉じたら止める
        self.desk_holding()
        self.forward()
        (item,) = self.queued()
        self.assertIn(item["id"], self.expect(0, self.src, "--note", "a0", "--text", "範囲に B も足す"))
        self.assertEqual([r["ask"] for r in self.logged("note")], [item["id"]])
        deliver.log(self.inbox, {"id": AskId("f"), "kind": "deliver", "ask": item["id"], "at": 9e9, "status": "sent"})
        self.assertIn("a0", self.expect(2, self.src, "--note", "a0", "--text", "まだ足す"))
        self.assertEqual(len(self.logged("note")), 1)   # 止めた足しは置かない

    def test_forward_from_another_place_closes_the_callers_own_ask(self) -> None:
        # 部署の会話が本社へ移って --forward を打っても、本社の部署（段取り）のタスクでなく、打った会話の部署のタスクを閉じ、回した先の
        # タスクの親と依頼元もその部署にする（タスク番号 7d7f41）
        other = str(pathlib.Path(self.root) / "boss")
        self.g.add_worktree(other, "dept/b", "origin/main")
        provision.mark(other, self.src, {"role": "相談", "name": "社長室", "session": "s-boss", "ask": "q1", "boss": "段取り"}, self.g)
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "ask": "a0", "boss": "持ち主"}, self.g)
        self.listen("調べ", self.dept_place())
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-boss"}   # 会話の一覧に見えない会話
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "回すタスク", "--forward")
        self.assertEqual(rc, 0, out)
        self.assertIn("q1", out)
        self.assertEqual(self.g.worktree_attrs(other)["delivered"], "q1")
        self.assertNotIn("delivered", self.g.worktree_attrs(self.src))
        (item,) = wakequeue.queued(self.inbox, self.dept_place())
        self.assertEqual(item["marks"]["boss"], "社長室")
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        self.assertEqual(row["cause"], "q1")

    def test_forward_to_a_department_without_a_waiter_closes_the_held_ask_once_queued(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "ask": "a0", "boss": "社長室"}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "回すタスク", "--forward")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        (link,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "forwarded"]
        self.assertEqual(link["child"], wakequeue.queued(self.inbox, self.dept_place())[0]["id"])
        self.assertEqual(self.g.worktree_attrs(self.src)["delivered"], "a0")

    def test_forward_does_not_close_the_held_ask_when_the_ask_did_not_reach(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "ask": "a0", "boss": "社長室"}, self.g)
        # 読んでから積むまでの間に宛先が畳まれた（--handover）: 順番待ちに積まずに止まる
        with swap(askqueue, "moved_away", askqueue.moved_away)(lambda seen, now: True):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "回すタスク", "--forward")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("delivered", self.g.worktree_attrs(self.src))
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "forwarded"], [])
        rc, out = self.main(self.src, "--take", "x", "--ask", "調べ", "--forward")
        self.assertEqual(rc, 2, out)
        for part in ("--forward", "--ask"):
            self.assertIn(part, out)

    def forwarded_by_the_desk(self) -> tuple[str, str]:
        """窓口が社長室（会話 s-boss）のタスク a0 を部署へ回して閉じた形。(回した先のタスク番号, 要約のファイル)。"""
        self.desk_holding(**{"session": "s-desk", "boss-session": "s-boss"})
        self.assertIn("--for a0", self.forward())   # 回した時に返し方を出す
        (link,) = self.logged("forwarded")
        self.assertIs(link[relays.RELAY], True)
        return link["child"], summary_file(self.root, GOOD)

    def returned_to_the_boss(self, summary: str, *keys: str) -> None:
        """窓口が今のタスク a1 を受けたまま --for <keys の各番号> で返すと、a0 の依頼元（社長室）へ届き、a1 はそのまま。"""
        provision.mark(self.src, self.src, {"ask": "a1", "boss": "持ち主", "boss-session": "s-owner"}, self.g)
        boss = self.listen("社長室", GitDir("/elsewhere/.git"))
        for key in keys:
            with self.subTest(key=key):
                self.expect(0, self.src, "--deliver", summary, "--for", key)
                notice, rec = deliver.records(self.inbox)[-2:]
                self.assertEqual((notice["to"], notice["id"]), (boss, "a0"))
                self.assertEqual((rec["ask"], rec["for"], party(rec["to"])["name"], party(rec["to"])["session"]), ("a0", key, "社長室", "s-boss"))
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual((attrs["ask"], attrs["delivered"], attrs["boss"]), ("a1", "a0", "持ち主"))

    def refused_for(self, summary: str, key: str, *given: str) -> str:
        """--for key の結果報告が断られ、訳に given が出る。出力。"""
        out = self.expect(2, self.src, "--deliver", summary, "--for", key)
        for x in given:
            self.assertIn(x, out)
        return out

    def test_deliver_for_returns_a_forwarded_ask_to_its_asker_without_closing_the_one_held_now(self) -> None:
        # 窓口が回して閉じたタスク（a0）の結果を返すとき、その後に受けたタスク（a1）は閉じない。回した元の番号でも、回した先の番号でも引ける
        child, summary = self.forwarded_by_the_desk()
        self.assertIn("--for a0", self.expect(2, self.src, "--deliver", summary))   # --for を付けずに返そうとした。打ち直すコマンドを出す
        self.returned_to_the_boss(summary, "a0", child)
        out = self.expect(2, self.src, "--for", "a0")
        for part in ("--for", "--deliver"):
            self.assertIn(part, out)

    def test_deliver_for_refuses_a_number_another_department_forwarded_and_an_unknown_one(self) -> None:
        # ほかの部署が回した行の番号は渡せない（その部署の依頼元へ届く。タスク番号 b54685）
        _, summary = self.forwarded_by_the_desk()
        deliver.log(self.inbox, {"id": AskId("f0"), "kind": "forwarded", "child": AskId("f1"), "from": {"name": "窓口2", "place": "/elsewhere"},
                                 "boss": {"name": "社長室", "session": SessionId("s-boss"), "inbox": self.inbox}})
        self.refused_for(summary, "f1", "f1", "desk", "窓口2")   # 渡したタスク番号・この部署・回した部署
        self.refused_for(summary, "nope", "nope")

    # 回した先の結果報告は回した側に届き、依頼元へは回した側が --for で返すまで何も届かない。返す務めは、回した先の結果報告が
    # 届いてから --for で返すまで残り、その間は Stop フックが差し戻す（2026-12-12 のタスク 421719 と 2026-12-14 のタスク a840d0 は、
    # 届いた結果報告が回した側で止まった。タスク 0e4a5d）
    def owed(self) -> list[str | None]:
        """窓口が依頼元へ返す務めの残る、回して閉じたタスクの番号。"""
        return [r["id"] for r in relays.relays_owed(self.inbox, Attrs.of(self.g.worktree_attrs(self.src)), self.src)]

    def relay_reason(self, session: str = "s-desk") -> str | None:
        """本社の会話 session のターンの終わりに、返す務めで差し戻す訳（差し戻さなければ None）。"""
        return stops.relay_reason({"session_id": SessionId(session)}, self.src, Attrs.of(self.g.worktree_attrs(self.src)), os.path.join(self.root, "stop-tmp"))

    def report_of(self, child: str) -> None:
        deliver.log(self.inbox, {"id": AskId("d1"), "kind": "deliver", "ask": AskId(child), "at": 9e9, "status": "sent", "from": {"name": "調べ"}})

    def test_a_forwarders_relay_is_not_owed_until_the_child_reports_and_the_report_says_how_to_return_it(self) -> None:
        child, _ = self.forwarded_by_the_desk()
        self.assertEqual((self.owed(), self.relay_reason()), ([], None))
        hint = relays.relay_hint(self.inbox, AskId(child))   # 回した先の結果報告の 1 行に付く、回した元と依頼元と返し方
        for part in ("a0", "社長室", "--for a0"):
            self.assertIn(part, hint)
        self.assertEqual(relays.relay_hint(self.inbox, AskId("a0")), "")   # 回した先でないタスクには付けない

    def test_a_forwarders_relay_is_owed_from_the_childs_report_until_it_is_returned_with_for(self) -> None:
        child, summary = self.forwarded_by_the_desk()
        self.report_of(child)
        self.assertEqual(self.owed(), ["a0"])
        self.assertIsNone(self.relay_reason(session="s-other"))   # 同じ作業場の別の会話
        reasons = [self.relay_reason() for _ in range(deliver.STOP_LIMIT + 1)]   # 返すまで上限の回数だけ差し戻す
        self.assertIn("--for a0", given(reasons[0]))
        self.assertEqual(reasons[-1], None)
        self.listen("社長室", GitDir("/elsewhere/.git"))
        self.expect(0, self.src, "--deliver", summary, "--for", child)
        self.assertEqual(self.owed(), [])

    def test_deliver_for_returns_a_child_asks_answer_to_the_asker_of_the_ask_it_came_from(self) -> None:
        # 受けたタスク（a0）を閉じずに cause 付きの --ask で回した子のタスクの答えを、a0 の依頼元へ返す。a0 を結果報告し、次のタスク（a1）を
        # 受けた後でも、子の行に残した依頼元（cause_boss）へ届く（my_notes のタスク 20261019-005554-1f3389）。元の番号でも、子の番号でも引ける
        self.desk_holding(**{"boss-session": "s-boss"})
        # a0 はこの部署が受けたタスク（ログのタスクの行の宛先がこの部署）。受けたタスクでも、子を回した元の番号は --for に渡せる
        deliver.log(self.inbox, {"id": AskId("a0"), "kind": "ask", "cause": None, "from": {"name": "社長室", "place": "/elsewhere"},
                                 "to": {"name": "desk"}})
        self.expect(0, self.src, "--ask", "調べ", "--text", "未解決の質問を調べて")
        (row,) = [r for r in self.logged("ask") if r.get("cause") == "a0"]
        self.assertEqual((row["cause_boss"]["name"], row["cause_boss"]["session"]), ("社長室", "s-boss"))
        summary = summary_file(self.root, GOOD)
        self.listen("社長室", GitDir("/elsewhere/.git"))
        self.refused_for(summary, given(row["id"]), given(row["id"]), "a0")   # a0 をまだ結果報告していない: 渡したタスク番号と、元の番号を出す
        self.expect(0, self.src, "--deliver", summary)   # a0 の結果報告
        self.returned_to_the_boss(summary, "a0", given(row["id"]))

    def test_deliver_for_refuses_a_child_ask_another_department_sent_to_this_one(self) -> None:
        # ほかの部署（点検）が回してこの部署が受けた子のタスク c9 は、子の番号でも元の番号でも渡せない（点検の依頼元へ届く。タスク番号 b54685
        # の 481db2 は、届け先が割り振り自身に決まった）。誰が閉じたかも出す
        self.desk_holding(**{"ask": "a1", "delivered": "a0", "boss": "持ち主", "boss-session": "s-owner"})
        summary = summary_file(self.root, GOOD)
        deliver.log(self.inbox, {"id": AskId("c9"), "kind": "ask", "cause": AskId("a9"), "from": {"name": "点検", "place": "/elsewhere"},
                                 "to": {"name": "desk"}, "cause_boss": {"name": "desk", "session": SessionId("s-desk"), "inbox": self.inbox}})
        deliver.log(self.inbox, {"id": AskId("d9"), "kind": "deliver", "ask": AskId("c9"), "status": "sent", "from": {"name": "desk：c9"}})
        self.refused_for(summary, "c9", "c9", "desk", "点検", "desk：c9", "d9")   # 渡した番号・この部署・回した部署・閉じた部署とその結果報告
        out = self.refused_for(summary, "a9", "a9", "desk", "点検")
        self.assertNotIn("desk：c9", out)   # a9 には結果報告の行が無い（閉じた部署を出さない）

    def test_a_child_ask_without_cause_boss_finds_the_asker_in_the_original_asks_row(self) -> None:
        # cause_boss を書く前の版の行: 元のタスクの行（依頼元の受信箱のログに在る）の from と本文の置き場から依頼元を組み立てる
        theirs = os.path.join("/x", "other", ".git", "company", "inbox")
        rows: list[LogRow] = [{"kind": "ask", "id": AskId("a0"), "file": os.path.join(theirs, "a0-ask.md"), "cause": None,
                 "from": {"name": "fc", "session": SessionId("s-fc"), "account": "p1", "place": "/x/other"}},
                {"kind": "ask", "id": AskId("c1"), "cause": AskId("a0"), "file": "/y/.git/company/inbox/c1-ask.md", "from": {"name": "調べもの"}}]
        for key in ("a0", "c1"):
            got = deliver_find.caused_ask(rows, AskId(key))
            self.assertEqual((given(got)["id"], given(got)["boss"]["name"], given(got)["boss"]["session"], given(got)["boss"]["inbox"]), ("a0", "fc", "s-fc", theirs))
        self.assertIsNone(deliver_find.caused_ask(rows, AskId("nope")))
        # 子が回した孫の行（cause が子）と、--take で回し直した子の行（cause が回し直した部署のタスク）が後に在っても、子の最初の行で引く
        later: list[LogRow] = rows + [{"kind": "ask", "id": AskId("g1"), "cause": AskId("c1"), "cause_boss": {"name": "調べもの"}},
                        {"kind": "ask", "id": AskId("c1"), "cause": AskId("b9"), "cause_boss": {"name": "ほか"}}]
        self.assertEqual(given(deliver_find.caused_ask(later, AskId("c1")))["id"], "a0")
        self.assertIsNone(deliver_find.caused_ask(rows[1:], AskId("c1")))   # 元のタスクの行が読めなければ引けない

    def test_a_machine_role_cannot_be_asked(self) -> None:
        self.shape('[[roles]]\nname = "配布"\nmachine = true\n')
        rc, out = self.main(self.src, "--ask", "配布", "--text", "配って", "--task", "x", "--branch", "b/x")
        self.assertEqual(rc, 2, out)
        self.assertIn("配布", out)
        self.assertIn("--call", out)   # 代わりに打つコマンド
        self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "ask"], [])

    def test_deliver_to_a_listening_asker_needs_no_window(self) -> None:
        summary = self.ask_then_summary(GOOD)
        to = self.listen("desk", self.g.admin_dir(self.src))
        self.ports.term._panes = [p for p in self.ports.term._panes if p["pane_id"] != self.desk]   # 依頼元の窓が無くても届く
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        notice, rec = deliver.records(self.inbox)[-2:]
        self.assertEqual((notice["to"], notice["kind"], notice["file"]), (to, "deliver", rec["file"]))
        self.assertIn("【結論】直した。", given(notice["text"]))
        self.assertEqual((rec["status"], party(rec["to"])["wake"]), ("sent", to))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])

    def test_deliver_hands_notes_not_yet_told_and_sends_on_the_next_try(self) -> None:
        # ターンの途中に届いた足しはターンの終わりに渡るので、同じターンで結果報告すると読まないまま閉じた（2026-12-18、my_notes で
        # 7 件。タスク 229441）。--deliver は渡っていない足しを出して送らずに止まり、渡した印を書くので、打ち直せば送る
        summary = self.ask_then_summary(GOOD)
        ask = self.g.worktree_attrs(self.place)["ask"]
        self.listen("desk", self.g.admin_dir(self.src))
        self.listen("調べ", self.dept_place(), owner=dead_pid())   # 部署はターンの途中（待ち受けは居ないが跡は在る）
        rc, out = self.main(self.src, "--note", ask, "--text", "B も見る")
        self.assertEqual(rc, 0, out)
        (sent,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "note" and isinstance(r.get("to"), dict)]
        deliver.log(self.inbox, {"id": AskId("n-other"), "kind": "note", "ask": AskId("other"), "status": "noticed", "to": {"wake": "co/x"}})
        deliver.log(self.inbox, wake.notice("co/x", wake.NOTE, wake.Letter(AskId("n-other"), None, "ほかのタスクへの足し"), 1))
        for dry in (["--dry-run"], []):
            rc, out = self.main(self.place, "--deliver", summary, *dry)
            self.assertEqual(rc, 2, out)
            self.assertIn("B も見る", out)   # 足しの本文を会話に渡す
            self.assertNotIn("ほかのタスクへの足し", out)
            self.assertEqual(self.deliver_notices(), [])
            told = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.TOLD]
            self.assertEqual([r["ids"] for r in told], [[sent["id"]]] if not dry else [])   # --dry-run は印を書かない
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.deliver_notices()), 1)

    def test_deliver_finds_the_asker_by_its_talk_when_the_name_misses(self) -> None:
        # 前の版が会話の一覧の名前（my-notes-d7）を依頼元に書いた部署: 名前では待ち受けが引けないので、頼んだ会話の id で引く
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"boss": "my-notes-d7"}, self.g)
        to = wakenames.address(convos.inbox_company(self.inbox, os.path.dirname(self.cfg), self.g), "段取り")
        wakemark.claim(wakemark.Seat(self.inbox, self.g.admin_dir(self.src), [to], SessionId("s-desk"), os.getpid()), "t", time.time())
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        notice, rec = deliver.records(self.inbox)[-2:]
        self.assertEqual((notice["to"], party(rec["to"])["wake"]), (to, to))

    def test_deliver_to_an_asker_mid_turn_goes_to_the_ledger_not_the_window(self) -> None:
        # 依頼元の会話は生きているが、人の文で始まったターンの途中で待ち受けが止まっている（生きた印は無く、読んだ所のファイルは残る）:
        # 窓に打ち込まずログに置き、ターンの終わりに張り直した待ち受けに渡させる（2026-10-20 に works-factory-co の工場窓口で、結果報告が
        # 持ち主の入力として窓に打ち込まれた）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "session": "s-desk"}, self.g)
        to = self.listen("desk", self.g.admin_dir(self.src))
        wakemark.release(self.inbox, self.g.admin_dir(self.src), "t")
        self.assertIsNone(wakemark.listening(self.inbox, to))
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**s, "status": "busy"} if s["sessionId"] == "s-desk" else s for s in listed(config_dir, include_done)]
        company = convos.inbox_company(self.inbox, os.path.dirname(self.cfg), self.g)
        talk = self.ports.list_sessions(None)[0]
        self.assertEqual(convos.resting_listener(self.inbox, company, {**talk, "status": "idle"}, self.ports), [])   # 手が空いている
        # 確かめの画面で人の答えを待つ（waiting）のもターンの途中。窓に打たずログに置く（打つと確かめの画面が受ける）
        self.assertEqual(convos.resting_listener(self.inbox, company, {**talk, "status": "waiting"}, self.ports),
                         convos.resting_listener(self.inbox, company, talk, self.ports))
        self.assertNotEqual(convos.resting_listener(self.inbox, company, talk, self.ports), [])
        provision.mark(self.src, self.src, {"session": "s-other"}, self.g)   # 属性の会話が依頼元でない場所（本社のほかの会話のタスク）
        self.assertEqual(convos.resting_listener(self.inbox, company, talk, self.ports), [])
        provision.mark(self.src, self.src, {"session": "s-desk"}, self.g)
        self.ports.env = {**self.ports.env, "CLAUDE_CODE_SESSION_ID": "s-dept"}   # 結果報告は部署の会話が打つ（convos.own_place）
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        notice, rec = deliver.records(self.inbox)[-2:]
        self.assertEqual((notice["to"], notice["kind"], notice["file"]), (to, "deliver", rec["file"]))
        self.assertEqual((rec["status"], party(rec["to"])["wake"]), ("sent", to))
        self.assertIn("ターンの終わりに渡す", given(rec["detail"]))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])

    def test_deliver_to_an_asker_without_a_listener_trace_posts_and_never_types(self) -> None:
        # 待ち受けの居た跡の無い依頼元（フックの無い前の版の会話）にも窓に打たず、依頼元の宛先へログの知らせを置く（タスク 7714db）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "session": "s-desk"}, self.g)
        self.ports.env = {**self.ports.env, "CLAUDE_CODE_SESSION_ID": "s-dept"}   # 結果報告は部署の会話が打つ（convos.own_place）
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        to = wakenames.address(convos.inbox_company(self.inbox, os.path.dirname(self.cfg), self.g), "desk")
        self.assertTrue([r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and r.get("to") == to and "text" in r], out)


if __name__ == "__main__":
    unittest.main()
