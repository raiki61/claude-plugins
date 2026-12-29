"""--move（move.py）の基本の移し・名指しの移し・止めない場合と、起動の最初の文（FirstText）と、上限で止まったときのフック（limit_hook.py）。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import SessionId
from deptattrs import Attrs
import limit_hook
import movelaunch
import movestop
import movetext
import rolelaunch
import config
import deliver_target
from kit import filex
import wakenames
import wakestate
from nodes import accounts, deliver, provision, role, wake
from .portstubs import swap_start
from . import scratch
from .deliver_cases import dept_row
from .move_cases import MoveWorld
from .worlds import FlowWorld
from .typed import company, department, given, noted, scratch_inbox

if typing.TYPE_CHECKING:
    from .move_cases import Started
    from collections.abc import Container, Sequence
    from accounttypes import Probed
    from porttypes import Payload
    from talktypes import StoppedShells
    from vendor.multi_account_lib.usage import Snapshot


class Move(MoveWorld):
    def test_a_department_is_stopped_and_started_again_on_the_other_account_keeping_its_asker(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "ask": "q1", "boss": "desk", "boss-inbox": self.inbox,
                                              "job": "d"}, self.g)
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [("c1", "d")])   # 前の会話を前のアカウントで止めてから
        self.assertFalse([w for w in self.ports.term.writes if w[0] == "send_keys"])   # 会話を止めれば attach の画面も終わるので、窓にキーを送らない
        (got,) = seen
        self.assertEqual((got["ns"].task, got["ns"].branch, got["ns"].only_account, got["ns"].role), ("調べ", "dept/a", "a2", "調べ役"))
        # 止めた会話の長い id と短い id を渡す（--task の道が、一覧に残る止めた会話を別の会話と数えない。場の部署は worlds.FlowWorld の s-dept と d）
        self.assertEqual(got["ns"].replaces, ("s-dept", "d"))
        self.assertTrue(got["ns"].persistent)
        self.assertEqual(given(got["extra"])["boss"], "desk")   # 依頼元はそのまま（結果報告は元の依頼元へ）
        self.assertIn("タスク番号 q1", got["brief"])
        self.assertIn("アカウント a1", got["brief"])
        self.assertIn("<受け手> --deliver", given(got["tail"])("<受け手>"))   # 返し方は起動するアカウントの置き場で組む
        self.assertNotIn("session", got["attrs"])   # 新しい会話の待ち受けが前の id を見ないよう、起動する前に消す
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual((moved["from"], moved["to"], moved["status"]), ("a1", "a2", "done"))

    def test_an_ask_handed_to_the_old_talk_just_before_it_stopped_is_handed_again_in_the_first_text(self) -> None:
        # 読んだ後、止めるまでの間に前の会話の待ち受けが順番待ちのタスクを渡した（属性を書き替えた）。渡した字は止めた会話と消えるので、
        # 最初の文でそのタスクを渡し、依頼元も今の物を残す（my_notes のタスク 4bae53 と同じ重なりの、--move の側）
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "ask": "q0", "delivered": "q0", "boss": "desk",
                                              "boss-inbox": self.inbox, "job": "d"}, self.g)
        stop = self.ports.stop_session

        def handed_then_stopped(config_dir: str | None, job: str) -> tuple[bool, str]:
            provision.mark(self.place, self.src, {"ask": "q1", "boss": "段取り"}, self.g)
            return stop(config_dir, job)
        self.ports.stop_session = handed_then_stopped
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 0, out)
        (got,) = seen
        self.assertIn("タスク番号 q1", got["brief"])
        self.assertEqual(given(got["extra"])["boss"], "段取り")
        self.assertIn("<受け手> --deliver", given(got["tail"])("<受け手>"))   # 返し方は起動するアカウントの置き場で組む

    def test_the_first_text_points_to_the_handoff_the_old_talk_wrote(self) -> None:
        # 前の会話が作業場の git の場所に書いた引継ぎ（handoff.md）に、最初の文が触れず、移った先の会話が読み落としえた（タスク番号 f39d00）
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "ask": "q1", "boss-inbox": self.inbox, "job": "d"}, self.g)
        seen, task = self.fake_task()
        with swap_start(task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertNotIn(wakenames.HANDOFF, seen[0]["brief"])   # 書いていなければ触れない
        handoff = os.path.join(self.g.admin_dir(self.place), wakenames.HANDOFF)
        pathlib.Path(handoff).write_text("# 引継ぎ\n", encoding="utf-8")
        provision.mark(self.place, self.src, {"job": "d"}, self.g)
        with swap_start(task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        kept = [n for n in os.listdir(self.g.admin_dir(self.place)) if n.startswith("handoff-")]
        self.assertEqual(len(kept), 1, kept)   # 指した引継ぎは時刻の名前に退ける
        self.assertIn(f"前の会話が書いた引継ぎ {os.path.join(self.g.admin_dir(self.place), kept[0])}（", seen[1]["brief"])
        self.assertFalse(os.path.exists(handoff))
        with swap_start(task):
            self.assertEqual(self.main(self.src, "--move", "調べ")[0], 0)
        self.assertNotIn("前の会話が書いた引継ぎ", seen[2]["brief"])   # 後の --move は、前のタスクの引継ぎを指さない

    def test_a_move_after_one_that_did_not_start_still_points_to_the_handoff(self) -> None:
        # 起動できなかった --move は失敗としてログに残し、引継ぎを元の名前のまま残す。打ち直した --move の最初の文も引継ぎを指す
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "ask": "q1", "boss-inbox": self.inbox, "job": "d"}, self.g)
        handoff = os.path.join(self.g.admin_dir(self.place), wakenames.HANDOFF)
        pathlib.Path(handoff).write_text("# 引継ぎ\n", encoding="utf-8")
        briefs = []
        for rc_task, status in ((1, "failed"), (0, "done")):
            seen, task = self.fake_task(rc=rc_task)
            with swap_start(task):
                rc, out = self.main(self.src, "--move", "調べ")
            self.assertEqual(rc, rc_task, out)
            self.assertEqual([r for r in deliver.records(self.inbox) if r.get("kind") == "moved"][-1]["status"], status)
            self.assertEqual(os.path.exists(handoff), rc_task != 0)
            briefs.append(seen[0]["brief"])
        (kept,) = [n for n in os.listdir(self.g.admin_dir(self.place)) if n.startswith("handoff-")]
        for brief in briefs:
            self.assertIn(f"前の会話が書いた引継ぎ {os.path.join(self.g.admin_dir(self.place), kept)}（", brief)

    def test_the_desk_keeps_the_handoff_when_it_does_not_start_again_now(self) -> None:
        # 窓口の --move は、ターンの途中で今は起動し直さないと決める前に引継ぎを時刻の名前へ退けていて、次の起動し直しが引継ぎを指さなかった
        self.desk_world()
        handoff = os.path.join(self.g.admin_dir(self.src), wakenames.HANDOFF)
        pathlib.Path(handoff).write_text("# 引継ぎ\n", encoding="utf-8")
        h = self.ports.term
        h.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertTrue(os.path.exists(handoff))   # 起動し直さなければ退けない
        h.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(handoff))
        (run,) = [w[2] for w in h.writes if w[1] == self.desk and w[0] == "run"]
        self.assertIn("前の会話が書いた引継ぎ", run)

    def test_a_department_that_does_not_start_again_is_attached_back_only_when_no_new_talk_rose(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)
        seen, task = self.fake_task(rc=1)
        listed = self.ports.list_sessions
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")   # 移る先に同じ名前の会話が見える（窓につなぐ所だけ落ちた）
        self.assertEqual(rc, 1, out)
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "run"], [])   # 2 つ立てない
        self.ports.term.writes.clear()
        provision.mark(self.place, self.src, {"job": "d", "session": "s-dept", "account": "a1"}, self.g)
        self.ports.list_sessions = lambda config_dir, include_done=False: [] if config_dir and config_dir.endswith("c2") else listed(config_dir, include_done)
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertEqual([w[2] for w in self.ports.term.writes if w[0] == "run"], ["claude-a1 attach d"])
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs["job"], attrs["account"]), ("s-dept", "d", "a1"))   # 前の会話の値に戻す
        self.assertIn("前の会話を attach で戻した", given([r for r in deliver.records(self.inbox) if r.get("kind") == "moved"][-1]["detail"]))

    def test_from_leaves_a_talk_that_has_already_left_the_account_when_its_turn_comes(self) -> None:
        # 1 つずつ移す間に、待ち受けの自動の移しでもうほかのアカウントへ移った会話を、もう一度移さない・予約も付けない
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "boss-inbox": self.inbox, "job": "d", "account": "a1"}, self.g)
        def refresh(cfg: config.Config, names: Container[str], force: bool = True, budget: float | None = None) -> dict[str, Probed]:
            provision.mark(self.place, self.src, {"account": "a2"}, self.g)   # 並べた後に移った
            return {}
        self.ports.refresh_limits = refresh
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "--from", "a1")
        self.assertEqual(rc, 0, out)
        self.assertIn("もうほかのアカウントに居るので触らなかった: ", out)
        self.assertEqual((seen, self.stopped), ([], []))
        self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))

    def test_from_moves_every_talk_on_the_account_now_or_reserves_it_for_the_turn_end(self) -> None:
        # アカウントを空ける 1 つの口（タスク 1abaa4）。手の空いた会話は今移し、ターンの途中の会話は断らずに予約する（そのターンの終わりに
        # 待ち受けが移す）。2026-12-08 に窓口が会社ごと・会話ごとに --move を打ち、ターンの途中で断られては打ち直した
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "ask": "q1", "boss-inbox": self.inbox, "job": "d", "account": "a1"}, self.g)
        self.ports.agents = [{"name": "調べ", "status": "idle"}]
        seen, task = self.fake_task()
        with swap_start(task):
            self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "working"}
            rc, out = self.main(self.src, "--move", "--from", "a1")
            self.assertEqual(rc, 0, out)
            self.assertIn("ターンの終わりに移すよう予約した: ", out)
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], accounts.ANY)
            self.assertEqual(seen, [])
            self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
            rc, out = self.main(self.src, "--move", "--from", "a1")
            self.assertEqual(rc, 0, out)
            self.assertIn("今移した: ", out)
            self.assertEqual([x["ns"].only_account for x in seen], ["a2"])
        table = {  # 場合: (引数, 終了の値, 出力に在る字)
            "動いている会話の無いアカウント": (["--move", "--from", "a2"], 0, "動いている部署も窓口も無い"),
            "設定に無いアカウント": (["--move", "--from", "a9"], 2, "設定の accounts に無い"),
            "部署の名前と一緒": (["--move", "調べ", "--from", "a1"], 2, "一緒に使わない"),
            "名前も --from も無い": (["--move"], 2, "部署か窓口の名前か、--from <アカウント> が要る"),
            "--move の無い --from": (["--from", "a1"], 2, "--move と一緒にだけ使う"),
        }
        for case, (argv, code, said) in table.items():
            with self.subTest(case):
                rc, out = self.main(self.src, *argv)
                self.assertEqual(rc, code, out)
                self.assertIn(said, out)

    def test_no_other_account_with_room_stops(self) -> None:
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}]
        rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("移れるアカウントが無い", out)
        rc, out = self.main(self.src, "--move", "調べ", "--account", "a9")
        self.assertEqual(rc, 2, out)
        self.assertIn("accounts に無い", out)

    def test_naming_the_present_account_starts_the_department_again_on_it(self) -> None:
        # 区切りを印さない会話を引き継ぐ部署（my_notes の社長室）を、持ち主が起動し直してよいと答えたとき（タスク番号 93d98b）
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "account": "a1"}, self.g)
        rc, out = self.main(self.src, "--move", "調べ", "--account", "a1", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("アカウント a1 のまま起動し直す", out)
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a1")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [("c1", "d")])
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a1")
        self.assertIn("同じアカウント a1 のまま", got["brief"])
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual((moved["from"], moved["to"], moved["why"]), ("a1", "a1", movetext.SAME))
        rc, out = self.main(self.src, "--move", "調べ", "--account", "a1", "--if-limited")
        self.assertEqual(rc, 2, out)   # 使用上限で移すのに、今のアカウントでは起動し直さない

    def test_model_and_effort_given_to_move_stay_on_the_department_and_it_starts_again_on_the_same_account(self) -> None:
        # 部署だけのモデルと effort（my_notes のタスク bd043e。題目の部署を opus・medium へ替える道）。--move で渡すと属性に書き、
        # アカウントを名指さなくても、ほかへ移さずに同じアカウントのまま起動し直す。値は --task の道が属性から読む
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "account": "a1"}, self.g)
        rc, out = self.main(self.src, "--move", "調べ", "--model", "opus", "--effort", "medium", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("アカウント a1 のまま起動し直す", out)
        self.assertNotIn(rolelaunch.OWN_MODEL, self.g.worktree_attrs(self.place))   # --dry-run では書かない
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--model", "opus", "--effort", "medium")
            self.assertEqual(rc, 0, out)
            (got,) = seen
            self.assertEqual(got["ns"].only_account, "a1")
            self.assertEqual((got["ns"].model, got["ns"].effort), (None, None))
            self.assertEqual((got["attrs"][rolelaunch.OWN_MODEL], got["attrs"][rolelaunch.OWN_EFFORT]), ("opus", "medium"))
            self.assertIn("部署だけのモデル・effort を替えた", got["brief"])
            (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
            self.assertEqual((moved["from"], moved["to"], moved["why"]), ("a1", "a1", movetext.OWN))
            # - で外すと、会社の形の値に戻す（渡さなかった effort は残る）
            rc, out = self.main(self.src, "--move", "調べ", "--model", rolelaunch.OWN_CLEAR)
            self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn(rolelaunch.OWN_MODEL, attrs)
        self.assertEqual(attrs[rolelaunch.OWN_EFFORT], "medium")
        # 形の違う値・待ち受けの口との組み合わせは止める
        for bad in (["--effort", "huge"], ["--model", "opus", "--if-changed"], ["--effort", "low", "--if-limited"]):
            with self.subTest(bad=bad):
                rc, out = self.main(self.src, "--move", "調べ", *bad)
                self.assertEqual(rc, 2, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[rolelaunch.OWN_EFFORT], "medium")

    # 部署の窓で持ち主と話す会話も、窓口と同じくターンの途中と打ちかけの字の上からは止めない。会話の外から打った --move なら、
    # 止めた訳をその会話にログの知らせで渡す（入力フィールドには打たない）
    def department_with_a_draft(self, listened: bool = True) -> None:
        """部署の窓の入力フィールドに、人の打ちかけの字が在る形。listened なら、部署の待ち受けがログを読んだ跡も在る。"""
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "account": "a1"}, self.g)
        self.ports.term.screen = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
        if listened:
            filex.replace(wakestate.pos_path(self.inbox, self.g.admin_dir(self.place)), "0")

    def not_stopped(self, seen: Sequence[Started]) -> None:
        """会話を止めず、窓に字も打たず、起動し直しもしていない。"""
        self.assertEqual((seen, self.stopped), ([], []))
        self.assertFalse([w for w in self.ports.term.writes if w[0] == "send_keys"])

    def test_a_department_talking_in_its_window_is_not_stopped_and_is_told_why(self) -> None:
        self.department_with_a_draft(listened=False)
        with self.starts() as seen:
            out = self.type_move(movelaunch.NOT_NOW, "--account", "a1")   # 待ち受けの跡が無ければ知らせない（届かない）
            self.assertIn("待ち受けの跡が無い", out)
            self.assertEqual(self.logged(wake.NOTE), [])
            self.department_with_a_draft()
            out = self.type_move(movelaunch.NOT_NOW, "--account", "a1")
        self.assertIn("入力フィールドに字（「打ちかけ」）が在るので止めない", out)
        (told,) = self.logged(wake.NOTE)
        self.assertTrue(str(told["to"]).endswith("/調べ"), told)
        self.assertIn("打ちかけ", given(told["text"]))
        self.assertIn("--rest", given(told["text"]))
        self.not_stopped(seen)

    def test_a_move_whose_typist_reads_the_output_sends_no_notice_to_the_talk(self) -> None:
        self.department_with_a_draft()
        with self.starts() as seen:
            # 会社の形の起動の設定で起動し直す待ち受けの --if-changed は、出力で訳を見る
            self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\nmodel = "opus"\n')
            provision.mark(self.place, self.src, {wakenames.REST: "1"}, self.g)
            self.type_move(movelaunch.NOT_NOW, "--if-changed")
            provision.mark(self.place, self.src, {wakenames.REST: None}, self.g)
            # その会話の中から打った --move も、出力で訳を見る
            self.ports.term.screen = ""
            self.window_says("working")
            self.assertIn("ターンの途中", self.type_move(movelaunch.NOT_NOW, "--account", "a1", cwd=self.place))
        self.assertEqual(self.logged(wake.NOTE), [])
        self.not_stopped(seen)

    def test_a_talk_stopped_by_the_usage_limit_is_moved_even_mid_turn(self) -> None:
        # 使用上限で止まった会話は、待っても動かないので移す
        self.department_with_a_draft()
        self.ports.term.screen = ""
        self.window_says("working")
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": {"five_hour": {"used_percentage": 1}, "seven_day": {"used_percentage": 1}}}]
        with self.starts() as seen:
            self.ports.on_sleep = self.ends_well_after(seen)
            self.type_move(0, "--if-limited")
        self.assertEqual(self.stopped, [("c1", "d")])

    # herdr は裏の処理が動く間、ターンを終えた会話も working と出す。裏の処理を残したターンの終わりの控え（waiting_note）が在り、
    # その後に会話が動いていなければ、ターンの途中と見ない。裏の処理は会話と一緒に止まるので、猶予（STOP_GRACE）の間は止めずに
    # 予約し、過ぎたら止めて移し、止めた裏の処理の数を最初の文に書く（2026-12-11 の my_notes の部署 1 つは、予約のまま移らなかった）
    def turn_ended_with_background_work(self, ago: float) -> str:
        """部署の会話が、裏の処理 2 本を残して ago 秒前にターンを終えた形（窓は working のまま）。会話の記録のパス。"""
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)
        self.ports.term.screen = self.READY
        self.window_says("working")
        log = os.path.join(scratch(), "talk.jsonl")
        pathlib.Path(log).write_text(json.dumps({"type": "assistant"}) + "\n", encoding="utf-8")
        wakestate.waiting_note(self.inbox, self.g.admin_dir(self.place),
                               wakestate.EndedTurn(SessionId("s-dept"), None, ["b1", "b2"], self.ports.now() - ago, log))
        return log

    def test_a_turn_ended_with_background_work_is_reserved_in_the_grace_and_stopped_after_it(self) -> None:
        self.turn_ended_with_background_work(ago=wakestate.STOP_GRACE - 1)
        with self.starts() as seen:
            self.assertIn("裏の処理", self.type_move(movelaunch.NOT_NOW, "--account", "a2"))
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a2")   # 予約し、待ち受けが猶予の後に移す
            self.assertEqual((seen, self.stopped), ([], []))
            self.turn_ended_with_background_work(ago=wakestate.STOP_GRACE)
            self.type_move(0, "--account", "a2")
        self.assertEqual(self.stopped, [("c1", "d")])
        self.assertIn("裏の処理 2 本", seen[0]["brief"])

    def test_a_talk_that_moved_after_the_background_note_is_mid_turn(self) -> None:
        log = self.turn_ended_with_background_work(ago=wakestate.STOP_GRACE)
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user"}) + "\n")
        with self.starts() as seen:
            self.assertIn("ターンの途中", self.type_move(movelaunch.NOT_NOW, "--account", "a2"))
        self.assertEqual((seen, self.stopped), ([], []))

    def test_a_window_shown_working_after_the_turn_ended_does_not_hold_the_move(self) -> None:
        # herdr の working は画面の見立てで、裏の処理を残さずにターンを終えた会話にも出続けることがある（2026-12-23 の my_notes の部署「業務改革」は、
        # 予約した移しが 4 時間止まった）。Claude Code 自身の一覧がターンは終わったと言えば移す。確かめの画面（blocked）は一覧によらず止めない
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)
        self.ports.term.screen = self.READY
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "status": "idle"} for x in self.listed_talks(config_dir, include_done)]
        with self.starts() as seen:
            self.window_says("blocked")
            self.assertIn("ターンの途中", self.type_move(movelaunch.NOT_NOW, "--account", "a2"))
            self.assertEqual((seen, self.stopped), ([], []))
            self.window_says("working")
            self.type_move(0, "--account", "a2")
        self.assertEqual((len(seen), self.stopped), (1, [("c1", "d")]))

    def test_a_pr_talk_whose_shells_would_not_stop_is_not_replaced(self) -> None:
        # 送り直す PR の部署（stop_talk）は、裏の処理が止まらなければ訳を返し、同じ作業場に新しい会話を立てさせない。会話の id は残し、
        # 人が終わったのを確かめてから打ち直せる。止まれば（読めないだけなら注記して）続ける
        cases: tuple[tuple[StoppedShells | None, bool], ...] = (({"stopped": 0, "left": [4321]}, True), ({"stopped": 1, "left": []}, False), (None, False))
        for shells, stays in cases:
            with self.subTest(shells=shells):
                provision.mark(self.place, self.src, {"job": "d", "session": "s-dept", "account": "a1"}, self.g)
                def stop_shells(job: str, got: StoppedShells | None = shells) -> StoppedShells | None:
                    return got
                self.ports.stop_shells = stop_shells
                with contextlib.redirect_stdout(io.StringIO()):
                    why = movestop.stop_talk(config.Config(0, "", (), ()), self.src, {"path": self.place}, self.ports)
                self.assertEqual("4321" in (why or ""), stays)
                self.assertEqual("session" in self.g.worktree_attrs(self.place), stays)

    def test_the_first_text_and_the_log_say_what_became_of_the_old_talks_shells(self) -> None:
        # 会話を止めた後に、残った裏の Bash を止め、読み戻した結果のとおりに、出力・最初の文・ログに書く。止まらなかった物と、
        # 確かめられなかったことは、止めたと書かずに、重ねて走らせないよう新しい会話へ渡す。控え（waiting_note）の無い移しでも同じ
        cases: tuple[tuple[StoppedShells | None, str | None, str], ...] = (({"stopped": 0, "left": []}, None, "Bash"),
                                    ({"stopped": 2, "left": []}, "Bash 2 本を止めた", "止められず"),
                                    ({"stopped": 0, "left": [4321]}, "4321", "本を止めた"),
                                    (None, "確かめていない", "止めた。"))
        for shells, says, never in cases:
            with self.subTest(shells=shells):
                provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "session": "s-dept", "account": "a1"}, self.g)
                self.ports.term.screen = self.READY
                self.ports.term.front[self.window] = ["claude-a1", "attach", "d"]
                order: list[tuple[str, str]] = []

                def noted_stop(config_dir: str | None, job: str) -> tuple[bool, str]:
                    self.ports.term.end_attach(job)
                    return noted(order, ("talk", job), (True, ""))
                self.ports.stop_session = noted_stop

                def noted_shells(job: str, got: StoppedShells | None = shells) -> StoppedShells | None:
                    return noted(order, ("shells", job), got)
                self.ports.stop_shells = noted_shells
                seen, task = self.fake_task()
                with swap_start(task):
                    rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
                self.assertEqual(rc, 0, out)
                self.assertEqual(order, [("talk", "d"), ("shells", "d")])
                moved = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"][-1]
                for text in (out, seen[0]["brief"], moved["detail"] or ""):
                    if says:
                        self.assertIn(says, text)
                    if never:
                        self.assertNotIn(never, text)


class FirstText(unittest.TestCase):
    """起動し直した会話への最初の文（movetext.first_text）を、訳（why）× 受けているタスクの有無 × 窓口か の表で見る。文の言い回しは見ず、
    差し込む値（アカウント・タスク番号・本文のファイル・ブランチ・窓口の名前）と、訳ごとに文が分かれることを見る。"""

    WHYS = (movetext.LIMITED, movetext.CLOSED, movetext.CHANGED, movetext.SAME, movetext.OWN, movetext.EARLY, None)   # None は名指しの --move（訳の無い移し）

    def text(self, why: str | None, pending: bool, head: bool, inbox: str = "") -> str:
        attrs = {"name": "窓口" if head else "調べ", "ask": "q7", "delivered": None if pending else "q7", "boss-inbox": inbox}
        # 名指しの --move は why に None を渡す（first_text の型は str だけ）
        return movetext.first_text(Attrs.of(attrs), department(branch="work/q7", head_office=head), "a1", "a2", typing.cast("str", why))

    def test_each_reason_and_the_ask_state_shape_the_first_text(self) -> None:
        inbox = scratch_inbox()
        pathlib.Path(inbox, "q7-ask.md").write_text("本文\n", encoding="utf-8")
        for why in self.WHYS:
            for pending in (True, False):
                for head in (True, False):
                    with self.subTest(why=why, pending=pending, head=head):
                        got = self.text(why, pending, head, inbox)
                        self.assertIn("a2", got)   # 起動し直した先は、どの訳でも名指す
                        if why not in (movetext.CHANGED, movetext.SAME, movetext.OWN):
                            self.assertIn("a1", got)   # 移したときは前のアカウントも名指す
                        if why == movetext.CHANGED:
                            self.assertIn(movetext.CHANGED, got)
                        self.assertEqual("q7" in got, pending)   # 結果報告していないタスクだけを渡す
                        self.assertEqual("work/q7" in got, pending)   # 続きの手がかりのブランチも、渡すタスクが在るときだけ
                        self.assertEqual(os.path.join(inbox, "q7-ask.md") in got, pending)   # 本文のファイルが在れば、そのパスを指す
                        self.assertEqual("--desk 窓口" in got, head)   # 窓口は、まず席を移すコマンドを打つ
        # 訳ごとに文が分かれる（どの 2 つの訳も同じ文にならない）。CLOSED は --if-limited の時間帯の分かれ
        for pending in (True, False):
            texts = [self.text(why, pending, False) for why in self.WHYS]
            self.assertEqual(len(set(texts)), len(self.WHYS), texts)
        # 本文のファイルが無ければ、受信箱の中の名前で指す
        empty = scratch()
        got = self.text(movetext.LIMITED, True, False, empty)
        self.assertIn("q7-ask.md", got)
        self.assertNotIn(os.path.join(empty, "q7-ask.md"), got)


class LimitHook(FlowWorld):
    def test_only_resident_departments_and_the_desk_move_on_a_rate_limit(self) -> None:
        base: Payload = {"cwd": self.place, "session_id": SessionId("s-dept"), "error": "rate_limit"}
        self.assertIsNone(limit_hook.plan(base))   # タスクを受けていない畳む部署
        provision.mark(self.place, self.src, {"ask": "q1"}, self.g)   # タスクの途中の畳む部署（until-idle の受け持ち）は移す
        self.assertEqual(given(limit_hook.plan(base))[0][2:4], ["--move", "src/調べ"])
        provision.mark(self.place, self.src, {"ask": None, "lifecycle": "persistent"}, self.g)
        argv, cwd, out = given(limit_hook.plan(base))
        self.assertEqual(argv[2:5], ["--move", "src/調べ", "--if-limited"])
        self.assertEqual(cwd, self.place)
        self.assertIsNone(limit_hook.plan({**base, "error": "overloaded"}))
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk"}, self.g)
        self.assertIsNone(limit_hook.plan({"cwd": self.src, "session_id": SessionId("s-other"), "error": "rate_limit"}))
        self.assertEqual(given(limit_hook.plan({"cwd": self.src, "session_id": SessionId("s-desk"), "error": "rate_limit"}))[0][3], "src/窓口")

    def test_a_pr_department_moves_on_a_rate_limit_without_an_ask(self) -> None:
        # dispatch が開いた PR の部署（役 PR）はタスクを受けないが、使用上限で止まれば移す（タスク 957fdb の足し
        # 44439f: 週の上限で止まった PR の会話が、ほかのアカウントへ移らずに止まったまま残った）
        base: Payload = {"cwd": self.place, "session_id": SessionId("s-dept"), "error": "rate_limit"}
        self.assertIsNone(limit_hook.plan(base))
        provision.mark(self.place, self.src, {"opened": "pr"}, self.g)   # 前の版の開いた印だけでは PR の部署と見ない
        self.assertIsNone(limit_hook.plan(base))
        provision.mark(self.place, self.src, {"role": role.PR}, self.g)
        self.assertEqual(given(limit_hook.plan(base))[0][2:5], ["--move", "src/調べ", "--if-limited"])

    def test_other_errors_move_only_when_the_account_is_outside_its_hours(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        base: Payload = {"cwd": self.place, "session_id": SessionId("s-dept"), "error": "unknown"}
        self.assertIsNone(limit_hook.plan(base, closed_of=lambda attrs: False))
        self.assertEqual(given(limit_hook.plan(base, closed_of=lambda attrs: True))[0][2:5], ["--move", "src/調べ", "--if-limited"])
        self.assertIsNone(limit_hook.plan(typing.cast("Payload", {**base, "error": None}), closed_of=lambda attrs: True))
        cfg = pathlib.Path(self.src) / "hours.toml"
        cfg.write_text('accounts = [{ name = "cheap", command = "c", limits = false, hours = "08:00-16:00 UTC" }]\n', encoding="utf-8")
        attrs = {"account": "cheap", "config": str(cfg)}
        self.assertTrue(limit_hook.closed(Attrs.of(attrs), now=lambda: 1792454400))    # UTC 00:00（枠の外）
        self.assertFalse(limit_hook.closed(Attrs.of(attrs), now=lambda: 1792497600))   # UTC 12:00（枠の中）
        self.assertFalse(limit_hook.closed(Attrs.of({**attrs, "account": "p1"}), now=lambda: 1792454400))

    def test_main_spawns_once_within_the_quiet_time(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        spawned: list[Sequence[str]] = []
        payload = json.dumps({"cwd": self.place, "session_id": "s-dept", "error": "rate_limit"})
        for _ in range(2):
            limit_hook.main(io.StringIO(payload), spawn=mock.Mock(side_effect=lambda argv, **kw: spawned.append(argv)), now=lambda: time.time())
        self.assertEqual(len(spawned), 1)
        self.assertTrue(os.listdir(os.path.join(self.inbox, limit_hook.MOVES)))

    def test_a_restart_for_a_changed_shape_in_the_same_folder_does_not_hold_back_the_move(self) -> None:
        # 会社の形の model・effort が変わって起動し直した --move（wake_spawn の restart_first）も moves/ に <名前>-<秒>.log を残す。
        # それを上限の --move の跡と読んで、10 分の間の上限の --move を走らせていなかった
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        moves = os.path.join(self.inbox, limit_hook.MOVES)
        os.makedirs(moves, exist_ok=True)
        pathlib.Path(moves, f"調べ-{int(time.time()) - 60}.log").write_text("", encoding="utf-8")
        spawned: list[Sequence[str]] = []
        payload = json.dumps({"cwd": self.place, "session_id": "s-dept", "error": "rate_limit"})
        limit_hook.main(io.StringIO(payload), spawn=mock.Mock(side_effect=lambda argv, **kw: spawned.append(argv)), now=lambda: time.time())
        self.assertEqual(len(spawned), 1)

    def test_the_move_names_the_company_so_a_same_named_department_elsewhere_is_not_hit(self) -> None:
        # ほかの会社にも同じ名前の部署が在ると、名前だけの --move は「2 つ以上ある」で止まる。会社を添えて宛てる
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        argv, _, _ = given(limit_hook.plan({"cwd": self.place, "session_id": SessionId("s-dept"), "error": "rate_limit"}))
        mine = dept_row(name="調べ", role="調べ役", path=self.place)
        companies = [company("src", self.src, mine),
                     company("other", "/r/other", dept_row(name="調べ", role="調べ役", path="/r/other-w"))]
        with self.assertRaises(deliver_target.DeliverError):
            deliver_target.find_target(deliver_target.Book(companies, self.src), "調べ")
        self.assertIs(deliver_target.find_target(deliver_target.Book(companies, self.src), argv[3])["department"], mine)


if __name__ == "__main__":
    unittest.main()
