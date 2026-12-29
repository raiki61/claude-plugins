"""--move の窓口（desk）の起動し直しの試験。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import json
import os
import pathlib
import typing
from unittest import mock

from taskcore.ids import JobId, PaneId, SessionId
import claudex
import movehold
import movelaunch
import rolelaunch
import roleload
from kit import filex
import wakenames
import wakestate
from nodes import deliver, keys, launch, provision, wake
from .portstubs import swap, swap_start
from .move_cases import MoveWorld, Q, q
from .typed import given

if typing.TYPE_CHECKING:
    from depttypes import LaunchStatus, PaneResult
    from .dispatch_cases import FakeHerdr
    from porttypes import Session
    from vendor.multi_account_lib.usage import Snapshot


class MoveDesk(MoveWorld):
    def test_the_desk_exits_and_starts_again_named_in_the_same_pane(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1"}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.talking.add(self.desk)
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        writes = [w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run")]
        self.assertEqual(writes[0][:3], ("prompt", self.desk, "/exit"))
        self.assertEqual(writes[1][0], "run")
        self.assertRegex(writes[1][2], rf"^claude-a2 --name {q('窓口')} {Q}.*--move.*--desk 窓口")

    def test_the_desk_in_an_attach_window_is_not_exited(self) -> None:
        # 窓口の窓の前が裏の会話の attach なら /exit を打たない（打つと attach だけが閉じ、裏の会話が残って窓に会話の一覧の画面が残る）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1"}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.talking.add(self.desk)
        self.ports.term.front = {self.desk: ["claude attach 1a2b3c4d"]}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertIn("attach の窓なので /exit を打たない", out)
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run", "send_keys")])

    def attached_desk(self, stops: tuple[bool, str] = (True, "")) -> None:
        """窓口が裏の会話（kind background）で、窓はその attach の画面。company.pid は裏の処理の番号なので、窓の前の処理とは違う。"""
        self.desk_world(pid="4242", job="old-job")
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = None
        self.ports.term.front[self.desk] = ["claude-a1", "attach", "dk"]
        alive: list[Session] = [{"id": JobId("dk"), "sessionId": SessionId("s-desk"), "name": "窓口", "cwd": self.src, "kind": "background", "state": "working", "pid": 4242}]
        self.ports.list_sessions = lambda config_dir, include_done=False: list(alive) if config_dir and config_dir.endswith("c1") else []

        def stop(config_dir: str | None, job: str) -> tuple[bool, str]:
            self.stopped.append((os.path.basename(config_dir or ""), job))
            if stops[0]:
                alive.clear()
                self.ports.term.end_attach(job)
            return stops
        self.ports.stop_session = stop

    def desk_runs(self) -> list[str]:
        return [w[2] for w in self.ports.term.writes if w[1] == self.desk and w[0] == "run"]

    def test_a_desk_shown_by_attach_is_stopped_like_a_department_and_started_in_the_same_pane(self) -> None:
        self.attached_desk()
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [("c1", "dk")])   # 一覧の短い id。前の値のまま残った company.job は使わない
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] == "prompt"])   # /exit は attach だけを閉じる
        (run,) = self.desk_runs()
        self.assertTrue(run.startswith("claude-a2 --name "), run)

    def test_a_desk_shown_by_attach_that_cannot_be_moved_is_attached_back(self) -> None:
        failed: PaneResult[LaunchStatus] = {"pane": PaneId(self.desk), "status": "launch_failed", "detail": "起動できない"}
        cases: tuple[tuple[str, tuple[bool, str], str, list[str]], ...] = (
                 ("止められない", (False, "断り"), "窓口の会話を終えられない", []),   # 会話も窓の画面もそのまま
                 ("起動できない", (True, ""), "前の会話を attach で戻した", ["claude-a1 attach dk"]))
        for what, stops, detail, runs in cases:
            with self.subTest(what=what):
                self.ports.term.writes.clear()
                self.attached_desk(stops)
                with swap(launch, "start_named", launch.start_named)(lambda *a, **k: failed):
                    rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
                self.assertEqual(rc, 1, out)
                self.assertIn(detail, out)
                self.assertEqual(self.desk_runs(), runs)

    def front_desk(self) -> None:
        """窓口が手前の会話で、窓の前に会話の処理（company.pid）が居て、会話の一覧にもその番号で出る。"""
        self.desk_world(pid="4242")
        self.ports.term.front_pid = {self.desk: 4242}
        talk: Session = {"sessionId": SessionId("s-desk"), "name": "窓口", "cwd": self.src, "kind": "interactive", "status": "idle", "pid": 4242}
        self.ports.list_sessions = lambda config_dir, include_done=False: [talk] if config_dir and config_dir.endswith("c1") else []

    def test_a_desk_without_a_session_id_comes_back_by_the_id_of_its_process(self) -> None:
        # 属性の会話の id が空でも、会話の処理（company.pid）の会話を一覧から引いて戻す（手前の会話は --resume、裏の会話は attach）
        for make, back in (("front_desk", "claude-a1 --resume s-desk"), ("attached_desk", "claude-a1 attach dk")):
            with self.subTest(make):
                self.setUp()
                getattr(self, make)()
                provision.mark(self.src, self.src, {"session": None}, self.g)
                failed: PaneResult[LaunchStatus] = {"pane": PaneId(self.desk), "status": "launch_failed", "detail": "起動できない"}
                with mock.patch.object(launch, "start_named", return_value=failed):
                    rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
                self.assertEqual(rc, 1, out)
                self.assertEqual(self.desk_runs(), [back])

    def test_a_desk_whose_session_id_cannot_be_known_is_not_ended(self) -> None:
        # 戻り先の分からない会話を終えない（新しい会話が起動しなければ、窓口が消えたままになる）
        self.desk_world(pid="4242", session=None)
        self.ports.term.front_pid = {self.desk: 4242}
        self.ports.list_sessions = lambda config_dir, include_done=False: [{"id": JobId("zz"), "name": "ほか", "cwd": self.src, "kind": "background", "status": "idle"}]
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertIn("窓口の会話の id が分からない", out)
        self.assertEqual(self.stopped, [])
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run", "send_keys")])

    def test_the_desk_is_not_ended_when_the_git_dir_of_the_office_is_unreadable(self) -> None:
        # 引継ぎと起動の設定の置き場が分からないまま会話を終えると、新しい会話を起動できずに窓口が消える
        self.desk_world()
        real = self.g.git_dir
        with swap(self.g, "git_dir", self.g.git_dir)(lambda cwd: None if filex.same(cwd, self.src) else real(cwd)):
            rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertIn("git ディレクトリを読めない", out)
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run", "send_keys")])

    def test_another_talk_in_a_window_with_the_mark_of_a_background_desk_is_not_ended(self) -> None:
        # 窓口は裏の会話で、どの窓にも映っていない。会話の印だけが残った窓では、ほかの会話が動いている
        self.attached_desk()
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.front[self.desk] = ["claude", "--name", "ほか"]
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertIn("ペインが分からない", out)
        self.assertEqual(self.stopped, [])
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run", "send_keys")])

    def test_the_account_the_desk_moves_to_trusts_the_office_before_the_old_talk_ends(self) -> None:
        self.desk_world()
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        kinds = [w[:2] for w in self.ports.term.writes if w[0] in ("trust", "prompt")]
        self.assertEqual(kinds, [("trust", "c2"), ("prompt", self.desk)])

    def test_a_desk_stopped_by_a_confirmation_screen_cancels_it_and_resumes_its_former_talk(self) -> None:
        self.desk_world()
        h = self.ports.term

        def blocked(*_a: object, **_k: object) -> PaneResult[LaunchStatus]:
            h.talking.add(self.desk)   # 確認の画面が窓の前に居る。Esc でシェルに戻る（MoveWorld の send_keys）
            return {"pane": PaneId(self.desk), "status": "blocked", "detail": "確認の画面で止まっている"}
        with swap(launch, "start_named", launch.start_named)(blocked):
            rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        self.assertIn(("send_keys", self.desk, "escape"), h.writes)
        self.assertEqual(self.desk_runs(), ["claude-a1 --resume s-desk"])
        self.assertIn("前の会話を --resume で戻した", out)

    def test_the_desk_that_does_not_start_again_resumes_its_former_talk(self) -> None:
        # 新しい会話が立たなければ、前の会話を同じペインに --resume で戻し、訳をログに残す（窓口を消したままにしない）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1"}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.talking.add(self.desk)
        failed: PaneResult[LaunchStatus] = {"pane": PaneId(self.desk), "status": "launch_failed", "detail": "起動できない"}
        with swap(launch, "start_named", launch.start_named)(lambda *a, **k: failed):
            rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 1, out)
        runs = [w[2] for w in self.ports.term.writes if w[1] == self.desk and w[0] == "run"]
        self.assertEqual(runs, ["claude-a1 --resume s-desk"])   # 前のアカウントで前の会話へ
        (moved,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual(moved["status"], "failed")
        self.assertIn("前の会話を --resume で戻した", given(moved["detail"]))
        self.assertIn(wakenames.RESTART_KEPT, self.g.worktree_attrs(self.src))   # 同じ値では起動し直しと戻しを繰り返さない

    def test_the_desk_starts_again_with_the_settings_of_its_role(self) -> None:
        # 窓口の役の [roles.settings] は、--task の部署と同じく --settings で渡す（部署だけの鍵 worktree.bgIsolation は重ねない）
        self.shape('[[roles]]\nname = "窓口"\n[roles.settings]\nenabledPlugins = { "works@m" = false }\n')
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1"}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.talking.add(self.desk)
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, 0, out)
        (run,) = [w for w in self.ports.term.writes if w[1] == self.desk and w[0] == "run"]
        path = os.path.join(self.g.admin_dir(self.src), "company-settings.json")
        self.assertRegex(run[2], rf"^claude-a2 --name {q('窓口')} --settings {q(os.path.join(self.g.admin_dir(self.src), 'company-settings.json'))} {Q}.*--desk 窓口")
        self.assertEqual(json.loads(pathlib.Path(path).read_text(encoding="utf-8")), {"enabledPlugins": {"works@m": False}})


    def test_if_changed_restarts_the_desk_at_its_rest_with_the_settings_model_and_effort_of_its_role(self) -> None:
        # 窓口の役の起動の設定を替えたら、区切り（--rest）のターンの終わりに、同じアカウントで起動し直す（持ち主の手で起動し直さない）
        self.shape('[[roles]]\nname = "窓口"\nmodel = "opus"\neffort = "high"\n'
                                      '[roles.settings]\nenabledPlugins = { "works@m" = false }\n')
        self.desk_world(**{wakenames.RESTARTING: "s-desk"})
        rc, out = self.main(self.src, "--move", "窓口", "--if-changed")
        self.assertEqual(rc, 2, out)   # 区切りの印が無い間は起動し直さない（持ち主と話している途中の会話を切らない）
        self.assertIn("区切りの印（--rest）も無い", out)
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk])
        provision.mark(self.src, self.src, {wakenames.REST: "s-desk"}, self.g)
        rc, out = self.main(self.src, "--move", "窓口", "--if-changed")
        self.assertEqual(rc, 0, out)
        writes = [w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run")]
        self.assertEqual(writes[0][:3], ("prompt", self.desk, "/exit"))
        self.assertRegex(writes[1][2], rf"^claude-a1 --name {q('窓口')} --model {q('opus')} --effort {q('high')} --settings {q(os.path.join(self.g.admin_dir(self.src), 'company-settings.json'))} {Q}.*--desk 窓口")
        attrs = self.g.worktree_attrs(self.src)
        shape = roleload.load(os.path.join(self.src, ".claude", "company.toml"),
                          pathlib.Path(self.src, ".claude", "company.toml").read_text(encoding="utf-8"))
        self.assertEqual(attrs.get("launched"), rolelaunch.launch_key(shape["roles"]["窓口"]))
        self.assertEqual(attrs.get(wakenames.LAUNCHING), "1")   # 起きた会話の --desk が外す
        for k in (wakenames.REST, wakenames.RESTARTING):
            self.assertNotIn(k, attrs)
        # 起動した値と同じなら、区切りでも起動し直さない（待ち受けは /clear で空にする）
        provision.mark(self.src, self.src, {wakenames.REST: "s-desk"}, self.g)
        rc, out = self.main(self.src, "--move", "窓口", "--if-changed")
        self.assertEqual(rc, 0, out)
        self.assertIn("起動し直さない", out)

    def test_the_desk_is_not_exited_in_the_middle_of_its_turn_or_over_typed_text(self) -> None:
        # ターンの途中に打った /exit はターンの終わりまで待ちの列に回り、起動し直さずに止まった後で効いて、窓口が消えたままになりうる
        self.desk_world()
        h = self.ports.term
        h.agent = lambda target: {"agent": "claude", "agent_status": "working"}
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)   # 訳がすぐ替わる（待ち受けは起動し直さなかった値を残さない）
        self.assertIn("ターンの途中", out)
        h.agent = lambda target: {"agent": "claude", "agent_status": "idle"}
        h.screen = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertIn("入力フィールドに字（「打ちかけ」）が在る", out)
        self.assertFalse([w for w in h.writes if w[1] == self.desk and w[0] in ("prompt", "run")])
        # 窓口でも、会話の外（部署の作業場）から打った --move なら、訳を窓口の会話に知らせで渡す
        filex.replace(wakestate.pos_path(self.inbox, self.g.admin_dir(self.src)), "0")
        rc, out = self.main(self.place, "--move", "窓口", "--account", "a2")
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        (told,) = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.NOTE]
        self.assertTrue(str(told["to"]).endswith("/窓口"), told)
        self.assertIn("アカウント a2 へ移して", given(told["text"]))

    def wipes_on_ctrl_u(self, h: FakeHerdr) -> None:
        """Ctrl+U で入力フィールドが空になる窓にする。"""
        send = h.send_keys

        def wipe(pane: str, *k: str) -> None:
            send(pane, *k)
            if k == ("ctrl+u",):
                h.screen = "─" * 20 + "\n❯ \n" + "─" * 20
        h.send_keys = wipe

    def test_a_clear_the_watcher_left_unsent_does_not_hold_the_move(self) -> None:
        # 機械が打って送られずに残った字（控え company.typed と合う物）は、持ち主の打ちかけと見ない。部署は会話を止めれば字も消える。
        # 窓口は /exit をその後ろに続けて打たないよう、字を消してから打つ。人の字（前の会話の控えも）は今までどおり止める
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "job": "d", "account": "a1", "session": "s1",
                                              wakenames.TYPED: wakenames.typed_mark(SessionId("s0"), keys.CLEAR)}, self.g)
        h = self.ports.term
        h.screen = "─" * 20 + "\n❯ /clear [name]\n" + "─" * 20
        seen, task = self.fake_task()
        with swap_start(task):
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a1")
            self.assertEqual(rc, movelaunch.NOT_NOW, out)   # 前の会話で打った物は、人の字と同じに見る
            provision.mark(self.place, self.src, {wakenames.TYPED: wakenames.typed_mark(SessionId("s1"), keys.CLEAR)}, self.g)
            rc, out = self.main(self.src, "--move", "調べ", "--account", "a1")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [("c1", "d")])
        self.desk_world(**{wakenames.TYPED: wakenames.typed_mark(SessionId("s-desk"), keys.CLEAR)})
        rc, out = self.main(self.src, "--move", "窓口", "--account", "a2")   # Ctrl+U で消えないと、/exit を続けて打たない
        self.assertEqual(rc, movelaunch.NOT_NOW, out)
        self.assertIn("入力フィールドに字（「/clear [name]」）が在る", out)
        writes = [w[:3] for w in h.writes if w[1] == self.desk and w[0] in ("prompt", "send_keys")]
        self.assertEqual(writes, [("send_keys", self.desk, "ctrl+u")])
        self.wipes_on_ctrl_u(h)
        self.main(self.src, "--move", "窓口", "--account", "a2")
        writes = [w[:3] for w in h.writes if w[1] == self.desk and w[0] in ("prompt", "send_keys")]
        self.assertEqual(writes[1:3], [("send_keys", self.desk, "ctrl+u"), ("prompt", self.desk, keys.EXIT)])
        # /exit を打つ前に、打った字と会話の控えを書く（打った /exit が残れば、次の --move が機械の物と見分ける）
        self.assertEqual(self.g.worktree_attrs(self.src)[wakenames.TYPED], wakenames.typed_mark(SessionId("s-desk"), keys.EXIT))

    def test_an_exit_the_move_left_unsent_is_wiped_and_typed_again(self) -> None:
        # 前の --move が打った /exit が送られずに残った窓口: 持ち主の打ちかけと見ず、Ctrl+U で消してから /exit を打ち直す
        self.desk_world(**{wakenames.TYPED: wakenames.typed_mark(SessionId("s-desk"), keys.EXIT)})
        h = self.ports.term
        h.screen = "─" * 20 + f"\n❯ {keys.EXIT}\n" + "─" * 20
        self.wipes_on_ctrl_u(h)
        self.main(self.src, "--move", "窓口", "--account", "a2")
        writes = [w[:3] for w in h.writes if w[1] == self.desk and w[0] in ("prompt", "send_keys")]
        self.assertEqual(writes[:2], [("send_keys", self.desk, "ctrl+u"), ("prompt", self.desk, keys.EXIT)])

    def test_the_desk_is_exited_over_a_faint_prompt_suggestion(self) -> None:
        # 入力フィールドの薄字（SGR 2）は Claude Code の次の文の候補で、打てば消える。2026-10-18 に my_notes の段取りで、候補「消していいよ」を
        # 打ちかけと見て、区切りの起動し直しを 1 時間打たなかった
        self.desk_world()
        h = self.ports.term
        h.screen = "\x1b[38;2;136;136;136m" + "─" * 20 + " 窓口 ─\x1b[0m\n❯\xa0\x1b[0m\x1b[2m消していいよ\x1b[0m\n" + "─" * 20
        self.assertEqual(claudex.typed(h.screen), "")
        self.assertEqual(claudex.typed(h.screen.replace("\x1b[2m", "")), "消していいよ")   # 人が打った字は薄字でない
        self.main(self.src, "--move", "窓口", "--account", "a2")
        self.assertIn(("prompt", self.desk, keys.EXIT), [w[:3] for w in h.writes])

    def test_if_limited_goes_on_at_the_desk_with_a_notice_only(self) -> None:
        # 窓口は手前の会話で裏で起動し直せないので、続きの知らせをログに置くだけにし、窓には打たない・止めない（タスク番号 7714db）
        self.desk_world()
        under: dict[str, Snapshot | None] = {"a1": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}, "a2": None}
        self.ports.limits_seq = [under, under]
        self.ports.term.screen = self.READY
        rc, out = self.main(self.src, "--move", "窓口", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.stopped, [])
        self.assertFalse([w for w in self.ports.term.writes if w[1] == self.desk and w[0] in ("prompt", "run", "send_keys")])
        (say,) = [r for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]
        self.assertEqual((say["to"], say["text"]), ("src/窓口", movehold.GO_ON.format(account="a1")))
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "nudged"]
        self.assertEqual(row["status"], "noticed")
        self.assertIn("次のターンの終わり", given(row["detail"]))
        self.assertNotIn(wakenames.LIMIT_HOLD, self.g.worktree_attrs(self.src))
