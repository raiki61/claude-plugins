"""--move --if-changed と早めの移し（形が変わった部署の起動し直し）の試験。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import os
import pathlib
import typing

import movehold
import movelaunch
import movetext
import rolelaunch
import wakenames
import wakestate
from nodes import accounts, deliver, provision, wake
from .portstubs import swap, swap_start
from .move_cases import MoveWorld
from .typed import given
from .typed import role as role_of

if typing.TYPE_CHECKING:
    from porttypes import AgentStatus
    from vendor.multi_account_lib.usage import Snapshot


class MoveIfChanged(MoveWorld):
    def test_if_changed_restarts_a_fresh_department_on_the_same_account_when_the_model_changed(self) -> None:
        self.changed_world(rolelaunch.launch_key(None))
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [("c1", "d")])
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a1")   # 空きがあれば同じアカウントで
        self.assertIn(movetext.CHANGED, got["brief"])
        self.assertNotIn("q1", got["brief"])   # 結果報告したタスク（delivered = ask）は渡さない
        self.assertIsNone(got["tail"])
        # 前の会話を止めたら待ち受けの印を外す。起動し直した会話は空なので、空にした印も書く
        self.assertNotIn(wakenames.RESTARTING, got["attrs"])
        self.assertEqual(got["attrs"]["cleared"], "q1")
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual((moved["from"], moved["to"], moved["why"]), ("a1", "a1", movetext.CHANGED))

    def test_a_department_on_a_named_only_account_stays_on_it(self) -> None:
        # 名指しのときだけ使うアカウント（named_only）で動く部署は、名指しで移せて、区切りの起動し直しでもそのアカウントに残る
        p = pathlib.Path(self.cfg)
        text = p.read_text(encoding="utf-8")
        self.assertIn('name = "a1", command = "claude-a1",', text)
        p.write_text(text.replace('name = "a1", command = "claude-a1",', 'name = "a1", command = "claude-a1", named_only = true,'),
                     encoding="utf-8")
        self.changed_world(rolelaunch.launch_key(None))
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 0, out)
            self.assertEqual(seen[-1]["ns"].only_account, "a1")
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a1")
            self.assertEqual(rc, 0, out)
            self.assertEqual(seen[-1]["ns"].only_account, "a1")
            # 名指さなければ、自動の候補（a2）へ移す
            rc, out = self.main(self.src, "--move", "調べ")
            self.assertEqual(rc, 0, out)
            self.assertEqual(seen[-1]["ns"].only_account, "a2")
            # 上限の a1 は名指しても使わず、前の会話を止めない
            self.stopped.clear()
            full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
            self.ports.limits_seq = [{"a1": full, "a2": None}]
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a1")
            self.assertEqual(rc, 2, out)
            self.assertIn("止めた: アカウント a1 は、five_hour が 100% で上限", out)
            self.assertEqual(self.stopped, [])

    def test_if_limited_goes_on_in_the_same_talk_on_a_named_only_account(self) -> None:
        p = pathlib.Path(self.cfg)
        p.write_text(p.read_text(encoding="utf-8").replace('name = "a1", command = "claude-a1",',
                                                           'name = "a1", command = "claude-a1", named_only = true,'), encoding="utf-8")
        under: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}
        self.ports.limits_seq = [under, under]
        self.ports.term.screen = self.READY
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "ask": "q1", "rest": "s-dept"}, self.g)
        self.attach_comes_back()
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual((seen, self.stopped), ([], []))   # 移さず、止めもせず、同じアカウントのまま起動し直して attach で戻す
        self.assertIn(("run", self.window, "claude-a1 respawn d"), self.ports.term.writes)
        self.assertEqual((self.typed_lines(), self.go_on_notices()), ([], [movehold.GO_ON.format(account="a1")]))

    def test_if_changed_keeps_the_talk_when_the_values_are_the_same_or_it_carries_its_talk(self) -> None:
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 0, out)
            self.assertIn("起動し直さない", out)
            # 印は待ち受けが外す（止めなかったと見て、前の会話にタスクを渡す）
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.RESTARTING], "s-dept")
            # 空いたアカウントが無ければ起動し直さない（上限のアカウントで起動すると、前の会話だけが止まる）
            full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
            self.ports.limits_seq = [{"a1": full, "a2": full}]
            provision.mark(self.place, self.src, {"launched": rolelaunch.launch_key(None)}, self.g)
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 0, out)
            self.assertIn("使用率が上限に届かず、使える時間帯の中のアカウントが無い", out)
            provision.mark(self.place, self.src, {"fresh": None}, self.g)
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 2, out)
            self.assertIn("区切りの印（--rest）も無い", out)
        self.assertEqual((seen, self.stopped), ([], []))

    def test_if_changed_moves_early_at_the_break_when_the_account_nears_its_limit(self) -> None:
        # 起動の設定は同じでも、今のアカウントの枠が早めに移す目安（既定 93%）に達し、すぐ戻らなければ、空いているアカウントへ移す
        # （上限に当たってから移ると、ターンの途中で切られて作業が消える。タスク番号 215886）
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1"}, self.g)
        far = 10 * 3600
        self.ports.limits_seq = [{"a1": {"five_hour": {"used_percentage": 94, "resets_at": far}, "seven_day": {"used_percentage": 50}},
                                  "a2": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 40}}}]
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
        self.assertEqual(rc, 0, out)
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a2")
        for account in ("a1", "a2"):
            self.assertIn(account, got["brief"])
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual((moved["from"], moved["to"], moved["why"], moved["status"]), ("a1", "a2", movetext.EARLY, "done"))
        self.assertIn("5 時間の枠 94%", given(moved["detail"]))

    def test_an_early_move_that_cannot_start_is_not_tried_again_on_the_same_account(self) -> None:
        # 起動できずに前の会話へ戻したら、その先を覚えたまま足し（前に起動できなかった先も残す。1 つだけ覚えると 2 つの先を交互に選び直す）、
        # 同じ先へは区切りのたびに止めて戻すのを繰り返さない
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1", wakenames.MOVE_KEPT: "a3"}, self.g)
        hot: Snapshot = {"five_hour": {"used_percentage": 94, "resets_at": 10 * 3600}, "seven_day": {"used_percentage": 50}}
        cool: Snapshot = {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 40}}
        self.ports.limits_seq = [{"a1": hot, "a2": cool}, {"a1": hot, "a2": cool}]
        seen, task = self.fake_task(rc=1)
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 1, out)
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_KEPT], "a2,a3")
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
        self.assertEqual(rc, 0, out)
        self.assertIn("移さない", out)
        self.assertEqual(len(seen), 1)

    # --task と同じ道で起動し直せない部署（作業場がブランチに居ない・元の clone がそのブランチを開いている）は、どの口でも前の会話を止めずに断る
    # （止めてから断ると、attach で戻した会話の始まりの待ち受けがまた移そうとし、止めて戻すのを繰り返す）
    COOL: Snapshot = {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 40}}

    def department_on_a(self, used: float) -> None:
        """アカウント a1（5 時間の枠を used % 使った）で動く部署。a2 には空きが在る。"""
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1"}, self.g)
        self.ports.limits_seq = [{"a1": {"five_hour": {"used_percentage": used, "resets_at": 10 * 3600}, "seven_day": {"used_percentage": 50}},
                                  "a2": self.COOL}] * 3   # 読むたびに 1 つ使う

    def test_a_department_off_any_branch_is_refused_before_its_talk_is_stopped(self) -> None:
        self.department_on_a(94)
        self.g.heads[os.path.realpath(self.place)] = None
        with self.starts() as seen:
            self.assertIn(provision.NO_BRANCH, self.type_move(0, "--if-changed"))
            self.assertIn(provision.NO_BRANCH, self.type_move(2, "--account", "a2"))
            self.department_on_a(100)
            out = self.type_move(0, "--if-limited", "--dry-run")
            self.assertIn(f"待つ: {provision.NO_BRANCH}", out)   # 使用上限で止まったら、移さずに待つ（使えるようになれば続きの知らせを渡す）
            out = self.type_move(2, "--if-limited", "--account", "a2")   # 名指しは --if-limited でも断る（前の会話を止めない）
            self.assertIn(provision.NO_BRANCH, out)
        self.assertEqual((seen, self.stopped, self.logged("moved")), ([], [], []))

    def test_a_department_whose_branch_the_source_clone_has_open_is_refused_before_its_talk_is_stopped(self) -> None:
        self.department_on_a(100)
        branch = self.g.heads[os.path.realpath(self.place)]
        real = self.ports.term.worktrees
        opened = swap(self.ports.term, "worktrees", self.ports.term.worktrees)(lambda source: [{**p, "branch": branch} if not p["linked"] else p for p in real(source)])
        with opened, self.starts() as seen:
            for argv in (["--if-changed"], ["--account", "a2"], ["--if-limited", "--account", "a2"]):
                with self.subTest(argv=argv):
                    rc, out = self.main(self.src, "--move", "調べ", *argv)
                    self.assertIn(rc, (0, 2), out)
                    self.assertIn(f"がブランチ {branch} を開いている", out)
        self.assertEqual((seen, self.stopped, self.logged("moved")), ([], [], []))

    def test_if_changed_does_not_move_early_without_a_roomy_account_or_when_the_window_resets_soon(self) -> None:
        # 移る先が目安に届く・達した枠がすぐ戻るときは移さず、訳をログに status skipped で残す
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1"}, self.g)
        hot: Snapshot = {"five_hour": {"used_percentage": 94, "resets_at": 10 * 3600}, "seven_day": {"used_percentage": 50}}
        soon: Snapshot = {"five_hour": {"used_percentage": 94, "resets_at": 1800}, "seven_day": {"used_percentage": 50}}
        cool: Snapshot = {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 40}}
        self.ports.limits_seq = [{"a1": hot, "a2": {"five_hour": {"used_percentage": 93}, "seven_day": {"used_percentage": 1}}},
                                 {"a1": soon, "a2": cool}]
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 0, out)
            self.assertIn("ほかのアカウントが無いので移さない", out)
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
            self.assertEqual(rc, 0, out)
            self.assertIn("1 時間以内に戻るので移さない", out)
        self.assertEqual((seen, self.stopped), ([], []))
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual([(r["status"], r["to"], r["why"]) for r in rows], [("skipped", None, movetext.EARLY)] * 2)

    def test_a_move_stopped_mid_turn_is_reserved_and_the_turn_end_moves_there(self) -> None:
        # 手で打った --move がターンの途中で止まったら、断らずに予約し、そのターンの終わりの --if-changed が移す。名指さなければ、移す時に
        # 空いている物を選ぶ（accounts.ANY）
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1", wakenames.MOVE_FAILED: "a1/a2/-/前の予約の訳"}, self.g)
        h = self.ports.term
        h.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        rc, out = self.main(self.src, "--move", "調べ")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertIn("そのターンの終わりに移すよう予約した", out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], accounts.ANY)
        self.assertNotIn(wakenames.MOVE_FAILED, self.g.worktree_attrs(self.place))   # 新しい予約の訳は、前と同じでもまた出す
        rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertIn("そのターンの終わりに移すよう予約した", out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a2")
        h.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")   # 使用率は分からなくても、名指しで移す
        self.assertEqual(rc, 0, out)
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a2")
        self.assertNotIn(wakenames.MOVE_TO, got["attrs"])
        moved = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual([(r["to"], r["why"], r["status"]) for r in moved],
                         [("a2", "持ち主か窓口が移した", "failed")] * 2 + [("a2", movetext.EARLY, "done")])

    def test_naming_an_account_again_forgets_that_an_early_move_there_failed(self) -> None:
        # 区切りで移せなかった先は覚えて機械は選び直さないが、持ち主か窓口が --account で名指し直した --move は、その覚えに止められない。
        # ターンの途中で予約になっても、ターンの終わりの --if-changed がその先へ移す（覚えたほかの先は残す）
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1", wakenames.MOVE_KEPT: "a2,a3", wakenames.MOVE_SKIPPED: "a1/bad"}, self.g)
        h = self.ports.term
        h.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        rc, out = self.main(self.src, "--move", "調べ", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs[wakenames.MOVE_TO], attrs[wakenames.MOVE_KEPT]), ("a2", "a3"))
        self.assertNotIn(wakenames.MOVE_SKIPPED, attrs)
        h.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--if-changed")
        self.assertEqual(rc, 0, out)
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a2")

    def on_opus(self) -> None:
        """会社の形と同じ起動の設定（モデル opus）で、アカウント a1 で起動した部署。"""
        self.changed_world(rolelaunch.launch_key(role_of("調べ役", model="opus")))
        provision.mark(self.place, self.src, {"account": "a1"}, self.g)

    def test_the_retries_of_a_reserved_move_log_the_same_reason_once(self) -> None:
        # 予約の在る間、待ち受けは --if-changed で数秒ごとに試し直す。今は止めない訳が同じ間は行を重ねず、訳が替われば足し、移れば残す
        # （2026-12-23 に my_notes のログに同じ行が 1,515 行並んだ。タスク d87ac6）
        self.on_opus()
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: "a2"}, self.g)
        said: tuple[AgentStatus, ...] = ("working", "blocked")
        for status in said:
            self.window_says(status)
            for _ in range(3):
                self.assertIn("ターンの途中", self.type_move(movelaunch.NOT_NOW, "--if-changed"))   # 試し直しと、その出力は続く
        self.window_says("idle")
        with self.starts() as seen:
            self.type_move(0, "--if-changed")
        rows = self.logged("moved")
        self.assertEqual([(r["to"], r["status"]) for r in rows], [("a2", "failed"), ("a2", "failed"), ("a2", "done")])
        self.assertEqual([s in given(r["detail"]) for s, r in zip(said, rows, strict=False)], [True, True])
        self.assertNotIn(wakenames.MOVE_FAILED, seen[0]["attrs"])   # 移れば覚えた訳も外れ、次の移しの訳はまた残る

    def test_the_reason_not_to_move_and_the_reason_a_restart_failed_are_each_logged_once(self) -> None:
        # 移さないと決めた訳（skipped）と、同じアカウントで起動し直せなかった訳（failed）が同じ回に続けて出ても、互いの覚えを消さない
        self.changed_world(rolelaunch.launch_key(None))   # 会社の形の model が替わったので、同じアカウントのまま起動し直そうとする
        provision.mark(self.place, self.src, {"account": "a1"}, self.g)
        hot: Snapshot = {"five_hour": {"used_percentage": 94, "resets_at": 10 * 3600}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": hot, "a2": hot}] * 3   # 目安に届いたが、移る先が無い
        self.window_says("working")
        for _ in range(3):
            self.type_move(movelaunch.NOT_NOW, "--if-changed")
        self.assertEqual([(r["to"], r["status"]) for r in self.logged("moved")], [(None, "skipped"), ("a1", "failed")])

    def test_a_same_account_move_stopped_mid_turn_is_kept_and_the_break_starts_again_on_it(self) -> None:
        # 部署が自分の会話から同じアカウントのまま起動し直そうとして、ターンの途中で止まった（2026-10-20、タスク番号 c149fa）。印を残し、
        # 起動の設定が同じでも、次のタスクを渡す前の --if-changed が同じアカウントのまま起動し直す
        self.on_opus()
        self.window_says("working")
        self.assertIn("起動し直すよう印した", self.type_move(movelaunch.NOT_NOW, "--account", "a1", cwd=self.place))
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.MOVE_TO], "a1")
        self.window_says("idle")
        self.assertIn(movetext.SAME, self.type_move(0, "--if-changed", "--dry-run"))
        with self.starts() as seen:
            self.type_move(0, "--if-changed")
        (got,) = seen
        self.assertEqual(got["ns"].only_account, "a1")
        self.assertIn("同じアカウント a1 のまま", got["brief"])
        self.assertNotIn(wakenames.MOVE_TO, got["attrs"])
        self.assertEqual([(r["to"], r["why"], r["status"]) for r in self.logged("moved")],
                         [("a1", movetext.SAME, "failed"), ("a1", movetext.SAME, "done")])

    def test_a_department_on_the_shape_settings_without_the_mark_is_not_started_again(self) -> None:
        # 印が無く、起動の設定も同じなら起動し直さない
        self.on_opus()
        with self.starts() as seen:
            self.assertIn("起動し直さない", self.type_move(0, "--if-changed"))
        self.assertEqual(seen, [])

    def test_a_same_account_move_onto_a_full_account_is_given_up_when_no_other_is_free(self) -> None:
        # 名指した今のアカウントが上限に達し、移る先も無ければ、同じアカウントで起動し直さず、印を外す（区切りのたびに試し直さない）。
        # 移る先が在れば、選ばない線の腕（accounts.early の limit）がそこへ移す（上の「早めに移す」の試験と同じ道）
        self.on_opus()
        full: Snapshot = {"five_hour": {"used_percentage": 100, "resets_at": 1800}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}]
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: "a1"}, self.g)
        with self.starts() as seen:
            self.assertIn("同じアカウントのまま起動し直さない", self.type_move(0, "--if-changed"))
        self.assertEqual(seen, [])
        self.assertNotIn(wakenames.MOVE_TO, self.g.worktree_attrs(self.place))
