"""組み直し（入口の --reorg・--desk）と、前の名前で部署を引くこと（--ask の宛先・--land）。git（tests/fakegit.py）・
herdr・claude の会話の一覧は偽物で回す。"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import typing
import unittest

from taskcore.ids import JobId, SessionId
from deptattrs import Attrs
from . import DISPATCH, fakegit  # noqa: F401
from .company_cases import CompanyHerdr
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, run_main
import gitx
import landplace
import rolelaunch
import deliver_target
import wakenames
from nodes import deliver, launch, provision, role
from .typed import company, department, given, party, place, role as role_of, skill

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from companytypes import Department
    from porttypes import Session


def q(text: str) -> str:
    return launch._quote(text, os.name != "nt")   # 起動の 1 行の 1 語の形（Windows のシェルは二重引用符）


class ReorgStage(unittest.TestCase):
    """Reorg と AutoDesk の土台（test_ の method は持たない）。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)
        self.place = self.g.add_worktree(str(pathlib.Path(self.root) / "dept"), "work/dispatch", "origin/main")
        provision.mark(self.place, self.src, {"role": "担当", "lifecycle": "persistent", "account": "a1", "name": "振り分け",
                                              "session": "s-a", "boss": "窓口", "boss-session": "s-desk", "boss-pane": "P9"}, self.g)
        self.ports = FakePorts([], git=self.g)
        self.ports.term = CompanyHerdr(self.src, self.g)
        self.office_pane = self.ports.term.open_at(self.src, agent="claude")["pane_id"]
        self.pane = self.ports.term.open_at(self.place, agent="claude")["pane_id"]
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-a"}
        self.sessions: list[Session] = [{"id": JobId("a"), "sessionId": SessionId("s-a"), "name": "振り分け", "cwd": self.place, "kind": "background",
                          "state": "working"},
                         {"id": JobId("d"), "sessionId": SessionId("s-desk"), "name": "my-notes-31", "cwd": self.src, "kind": "interactive",
                          "status": "busy"}]
        self.ports.list_sessions = lambda config_dir, include_done=False: list(self.sessions)
        self.ports._cwd = self.place

    def main(self, *argv: str) -> tuple[int | None, str]:
        return run_main(["--config", self.cfg, *argv], self.ports)

    def ws(self, pane: str) -> str | None:
        return next(p["workspace_id"] for p in self.ports.term.panes() if p["pane_id"] == pane)


class Reorg(ReorgStage):
    def test_rename_keeps_the_old_name_and_renames_the_pane_and_workspace(self) -> None:
        rc, out = self.main("--reorg", "--name", "割り振り")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["name"], gitx.former_names(Attrs.of(attrs))), ("割り振り", ["振り分け"]))
        self.assertEqual(self.ports.term.writes, [
            ("rename_workspace", self.ws(self.pane), "割り振り"),
            ("report_workspace_metadata", self.ws(self.pane), {"kind": "always · carry", "seat": "always.carry"}, []),
            ("rename_pane", self.pane, "割り振り"),
            ("report_pane_metadata", self.pane, "担当", "割り振り", {"role": "担当", "account": "a1", "boss": "窓口"}, [])])
        self.assertIn("company.name: 振り分け → 割り振り", out)   # 書き替えた属性の行（前の値 → 今の値）
        self.assertIn("/rename 割り振り", out)   # 会話の中で打つコマンド（会話の名前は外から替えられない）
        # もう一度替えると前の名前が積まれ、戻した名前は前の名前から外れる
        rc, out = self.main("--reorg", "--name", "振り分け")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["name"], gitx.former_names(Attrs.of(attrs))), ("振り分け", ["割り振り"]))

    def test_role_lifecycle_and_boss_are_replaced(self) -> None:
        push = pathlib.Path(self.src, ".claude")
        push.mkdir()
        (push / "company.toml").write_text('[[roles]]\nname = "担当"\nlifetime = "always"\n[[roles]]\nname = "作業"\n',
                                           encoding="utf-8")
        rc, out = self.main("--reorg", "--role", "作業", "--ephemeral", "--boss", "割り振り", "--boss-account", "a1")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["role"], attrs["lifecycle"], attrs["boss"], attrs["boss-account"]),
                         ("作業", "ephemeral", "割り振り", "a1"))
        # 前の依頼元の会話の id とペインは消す（結果報告は新しい依頼元を名前で引く）
        self.assertNotIn("boss-session", attrs)
        self.assertNotIn("boss-pane", attrs)
        # 役の名前の書き損じは止める
        rc, out = self.main("--reorg", "--role", "作業や")
        self.assertEqual(rc, 2)
        self.assertIn("在る役: 担当, 作業", out)

    def test_dry_run_and_nothing_to_change_write_nothing(self) -> None:
        rc, out = self.main("--reorg", "--name", "割り振り", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("空打ち", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["name"], "振り分け")
        rc, out = self.main("--reorg", "--name", "振り分け")
        self.assertEqual(rc, 0, out)
        self.assertIn("付け替える物は無い", out)
        self.assertEqual(self.ports.term.writes, [])

    def test_wrong_uses_stop(self) -> None:
        for argv, said in ((["--reorg"], "替える物"), (["--reorg", "--persistent", "--ephemeral"], "一緒に使えない"),
                           (["--name", "x"], "--reorg と一緒にだけ"), (["--seat"], "--reorg と一緒にだけ"),
                           (["--reorg", "--desk"], "一緒に使えない")):
            with self.subTest(argv=argv):
                rc, out = self.main(*argv)
                self.assertEqual(rc, 2, out)
                self.assertIn(said, out)
        self.ports._cwd = self.src   # 本社は部署でない
        rc, out = self.main("--reorg", "--name", "x")
        self.assertEqual(rc, 2)
        self.assertIn("部署でない", out)

    # 決まり: --reorg --seat は、打った会話（手で起動した物）を部署の会話の席に付け、会話の始まりの取り直しと同じ値を書く
    # （roleseat.hand_seat: 会話の id・裏の短い id・この会話のアカウントを書き、起動した値は機械が知らないので消す。部署だけの値は残す）。
    # 席は 1 つなので、前の部署の会話が動いている間は止め、終え方を出す
    def test_seat_puts_the_talk_started_by_hand_in_the_seat_once_the_old_talk_has_ended(self) -> None:
        provision.mark(self.place, self.src, {"job": "a", "launched": "k1", "restart-kept": "k2", "model": "fable", "move-to": "a1"}, self.g)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-hand"}
        self.sessions.append({"id": JobId("h"), "sessionId": SessionId("s-hand"), "cwd": self.place, "kind": "interactive", "status": "idle", "pid": 42})
        rc, out = self.main("--reorg", "--seat")
        self.assertEqual(rc, 2, out)
        self.assertIn("部署の会話（会話 s-a）がまだ動いている", out)
        self.assertIn("claude-a1 stop a", out)   # 裏の会話の終え方は、その会話のアカウントのコマンドで
        self.assertEqual(self.g.worktree_attrs(self.place)["session"], "s-a")
        self.sessions[0]["state"] = "stopped"
        rc, out = self.main("--reorg", "--seat")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs.get("job"), attrs["account"]), ("s-hand", None, "a1"))
        self.assertEqual((attrs.get("launched"), attrs.get(wakenames.RESTART_KEPT)), (None, None))
        self.assertEqual((attrs["model"], attrs["move-to"]), ("fable", "a1"))
        self.assertIn("起動し直す", out)
        rc, out = self.main("--reorg", "--seat")   # もう席に居る
        self.assertEqual(rc, 0, out)
        self.assertIn("付け替える物は無い", out)

    def test_seat_stops_when_the_typing_talk_is_not_in_the_list(self) -> None:
        self.ports.env = {}
        rc, out = self.main("--reorg", "--seat")
        self.assertEqual(rc, 2, out)
        self.assertIn("会話の一覧に見えない", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["session"], "s-a")

    def test_reorg_and_desk_typed_from_a_folder_under_the_place_find_their_own_row(self) -> None:
        # 作業場の下のフォルダから打つと、打った場所を作業場のルートと比べられず、自分の名前をぶつかりと見て止め、表示も付け直さなかった
        sub = os.path.join(self.place, "sub")
        os.makedirs(sub)
        self.ports._cwd = sub
        rc, out = self.main("--reorg", "--name", "振り分け", "--role", "担当")
        self.assertEqual(rc, 0, out)   # 自分の今の名前はぶつからない
        rc, out = self.main("--reorg", "--name", "割り振り")
        self.assertEqual(rc, 0, out)
        self.assertIn(("rename_pane", self.pane, "割り振り"), self.ports.term.writes)
        self.ports.term.writes.clear()
        office = os.path.join(self.src, "sub")
        os.makedirs(office)
        self.ports._cwd = office
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        for p in self.ports.term._panes:
            if p["pane_id"] == self.office_pane:
                p["agent_session"] = SessionId("s-desk")
        for _ in range(2):   # 2 度目は、本社が今持つ名前と同じ名前を名乗る
            rc, out = self.main("--desk")
            self.assertEqual(rc, 0, out)
        self.assertIn(("rename_pane", self.office_pane, "窓口"), self.ports.term.writes)

    def test_a_name_another_department_has_stops(self) -> None:
        other = str(pathlib.Path(self.root) / "other")
        self.g.add_worktree(other, "work/other", "origin/main")
        provision.mark(other, self.src, {"role": "担当", "name": "点検"}, self.g)
        self.ports.term.open_at(other, agent="claude")
        rc, out = self.main("--reorg", "--name", "点検")
        self.assertEqual(rc, 2, out)
        self.assertIn("「点検」という名前の部署がもう在る", out)

    def test_desk_names_the_head_office_and_its_own_pane_with_the_company_on_the_workspace(self) -> None:
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        # 本社には持ち主のほかの会話も居る。窓口の会話の印のペインだけに付ける
        for p in self.ports.term._panes:
            if p["pane_id"] == self.office_pane:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.add_pane(self.ws(self.office_pane), self.src, agent="claude")
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual({k: attrs.get(k) for k in ("role", "lifecycle", "name", "account", "session")},
                         {"role": "窓口", "lifecycle": "persistent", "name": "窓口", "account": "a1", "session": "s-desk"})
        self.assertEqual(self.ports.term.writes, [
            ("rename_workspace", self.ws(self.office_pane), os.path.basename(self.src)),
            ("report_workspace_metadata", self.ws(self.office_pane), {"kind": "always · carry", "seat": "always.carry"}, []),
            ("rename_pane", self.office_pane, "窓口"),
            ("report_pane_metadata", self.office_pane, "窓口", "窓口", {"role": "窓口", "account": "a1"}, ["boss"])])
        # 部署の場所で打つと、部署の名前を窓口にせず止める
        self.ports._cwd = self.place
        rc, out = self.main("--desk", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("--reorg で付け替える", out)

    def test_desk_writes_the_gh_user_of_the_repo_and_falls_back_to_the_shape(self) -> None:
        # 本社の会話の gh のアカウント（role_hook が GH_TOKEN に入れる）。設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user
        # （--task と同じ決め方）。抜けていると、本社の会話の gh が今のアカウントで動いた（2026-11-05、example-app。タスク 4a8deb）
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('gh_user = "company-user"\n', encoding="utf-8")
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["gh-user"], "company-user")
        self.assertIn("company.gh-user: - → company-user", out)
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('gh_user = "me-at-work"\n')
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["gh-user"], "me-at-work")
        self.assertIn("company.gh-user: company-user → me-at-work", out)

    def test_desk_keeps_a_hand_written_gh_user_when_none_is_configured(self) -> None:
        provision.mark(self.src, self.src, {"gh-user": "by-hand"}, self.g)
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["gh-user"], "by-hand")
        self.assertNotIn("gh のアカウント", out)

    def test_desk_does_not_ask_for_rename_when_the_conversation_already_has_the_name(self) -> None:
        # claude --name 窓口 で起動した窓口: 会話の名前がもう 窓口 なので /rename を勧めない
        self.sessions[1]["name"] = "窓口"
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("/rename", out)

    def test_desk_takes_the_role_from_the_shape_keeps_its_name_and_writes_the_process(self) -> None:
        # 役の名前を替えた会社: --role を省いても、会社の形の desk_role を書く（role.DESK の 窓口 を書かない）
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('desk_role = "段取り"\n[[roles]]\nname = "段取り"\nformer_names = ["窓口"]\n[[roles]]\nname = "担当"\n',
                         encoding="utf-8")
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り"}, self.g)
        self.sessions[1]["pid"] = 4242
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual({k: attrs.get(k) for k in ("role", "name", "session", "pid")},
                         {"role": "段取り", "name": "段取り", "session": "s-desk", "pid": "4242"})
        self.assertNotIn("former-names", attrs)
        # 前の役の名前で宛てても、今の役の keep の場所（本社の段取り）に当たる
        self.ports._cwd = self.place
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}   # 頼むのは部署の会話（窓口の会話が自分に頼むのは止まる）
        with contextlib.chdir(self.place):   # --ask は打った場所（作業ディレクトリ）の会社の受信箱を使う
            rc, out = self.main("--ask", f"{os.path.basename(self.src)}/窓口", "--text", "形を見て", "--dry-run")
        # 窓に会話が見えなければ止めた行の、見えれば（Windows は前のプロセスを見ない）頼む先の行の宛先に出る
        self.assertRegex(out, rf"(宛先の部署|頼む先:) {re.escape(os.path.basename(self.src))}/段取り[（ ]")

    def test_desk_writes_the_settings_of_its_role_and_shows_the_command_to_start_with_them(self) -> None:
        # 持ち主が手で起動する窓口に [roles.settings] を届ける口: --desk が設定のファイルを書き、起動するコマンドを出す
        shape = pathlib.Path(self.src, ".claude", "company.toml")
        shape.parent.mkdir(exist_ok=True)
        shape.write_text('[[roles]]\nname = "窓口"\n[[roles]]\nname = "担当"\n', encoding="utf-8")
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        path = os.path.join(self.g.admin_dir(self.src), rolelaunch.SETTINGS_FILE)
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("--settings", out)   # 役に設定が無ければ出さない
        self.assertFalse(os.path.exists(path))
        shape.write_text('[[roles]]\nname = "窓口"\n[roles.settings]\nenabledPlugins = { "works@m" = false }\n'
                         '[[roles]]\nname = "担当"\n', encoding="utf-8")
        rc, out = self.main("--desk", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("空打ちなので書いていない", out)
        self.assertFalse(os.path.exists(path))
        rc, out = self.main("--desk")   # 属性は替わらなくても、コマンドは出す
        self.assertEqual(rc, 0, out)
        self.assertIn("付け替える物は無い", out)
        self.assertIn(f"claude-a1 --name {q('窓口')} --settings {q(str(path))}", out)
        self.assertEqual(json.loads(pathlib.Path(path).read_text(encoding="utf-8")), {"enabledPlugins": {"works@m": False}})
        # 役の model・effort は、--move と同じく旗で付ける（effort の inherit は窓口に引き継ぐ会話が無いので付けない）
        shape.write_text('[[roles]]\nname = "窓口"\nmodel = "opus"\neffort = "inherit"\n[roles.settings]\neffortLevel = "low"\n'
                         '[[roles]]\nname = "担当"\n', encoding="utf-8")
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"claude-a1 --name {q('窓口')} --model {q('opus')} --settings {q(str(path))}", out)

    def test_desk_does_not_take_the_seat_while_the_desk_talk_runs(self) -> None:
        # 窓口の会話が動いている間に、ほかの会話（試しの claude -p など）が --desk で席を取ると、結果報告がそちらに届く（53d5d1・6be241）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-old", "pid": "777"}, self.g)
        self.sessions[1]["pid"] = 4242
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        self.ports.running_chat = lambda pid: pid == "777"
        rc, out = self.main("--desk")
        self.assertEqual(rc, 2, out)
        for given in ("777", "s-old"):   # 席に居る会話の処理の番号と会話の id を名指す
            self.assertIn(given, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-old")
        self.assertNotIn("ttys", out)
        self.ports.paused_chat = lambda pid: "ttys023" if pid == "777" else None   # 一時停止の会話は /exit を受けない（タスク番号 d46e09）
        rc, out = self.main("--desk")
        self.assertEqual(rc, 2, out)
        for given in ("777", "s-old", "ttys023", "kill -CONT 777"):   # 止まった会話の端末と、戻せないときに打つコマンド
            self.assertIn(given, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-old")
        self.ports.running_chat = lambda pid: False   # 前の窓口を終えた（アカウントを移すときなど）
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-desk")

    def test_desk_is_not_taken_in_a_branch_place(self) -> None:
        # PR の作業場に座った窓口は、そのブランチへ部署を立てられず、タスクが届かずに終わった（3d3ccc）
        pr_place = str(pathlib.Path(self.root) / "pr")
        self.g.add_worktree(pr_place, "feat/1", "origin/main")
        provision.mark(pr_place, self.src, {"role": "窓口", "name": "窓口", "session": "s-old", "pid": "777"}, self.g)   # 本社から写った
        self.ports._cwd = pr_place
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 2, out)
        self.assertIn("窓口は本社（代表の clone", out)
        self.assertEqual(self.g.worktree_attrs(pr_place)["session"], "s-old")

    def test_desk_keeps_what_move_launched_and_forgets_it_for_a_talk_started_by_hand(self) -> None:
        # --move が起動した会話（company.launching）は起動した値を残す。手で起動した会話は、起動した値を知らないので消す
        # （区切りのターンの終わりに、待ち受けが会社の形の設定で起動し直す）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-old", "launched": "k1",
                                            wakenames.LAUNCHING: "1"}, self.g)
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual((attrs.get("launched"), attrs.get(wakenames.LAUNCHING)), ("k1", None))
        rc, out = self.main("--desk")   # 同じ会話が打ち直しても残す
        self.assertEqual(self.g.worktree_attrs(self.src).get("launched"), "k1")
        self.sessions[1]["sessionId"] = SessionId("s-hand")   # 持ち主が手で起動した会話
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-hand"}
        rc, out = self.main("--desk")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("launched", self.g.worktree_attrs(self.src))

    def test_desk_replaces_a_hand_written_role_and_keeps_the_old_name(self) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "my_notesの窓口"}, self.g)
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main("--desk", "窓口")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual((attrs["name"], gitx.former_names(Attrs.of(attrs))), ("窓口", ["my_notesの窓口"]))


class AutoDesk(ReorgStage):
    """会社の形に desk_role が在る会社の本社の会話は、初めて頼むとき（--ask）に窓口に名付く（タスク ee7368）。土台は Reorg と同じ。"""

    def setUp(self) -> None:
        super().setUp()
        self.shape = pathlib.Path(self.src, ".claude", "company.toml")
        self.shape.parent.mkdir(exist_ok=True)
        self.shape.write_text('desk_role = "相談"\n[[roles]]\nname = "相談"\n[[roles]]\nname = "担当"\n', encoding="utf-8")
        self.sessions[1]["pid"] = 4242
        self.ports._cwd = self.src
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}

    def ask(self, *more: str) -> tuple[int | None, str]:
        with contextlib.chdir(self.src):   # --ask は打った場所（作業ディレクトリ）の会社の受信箱を使う
            return self.main("--ask", "振り分け", "--text", "形を見て", *more)

    def asked_from(self) -> list[str | None]:
        inbox = deliver.inbox_of(given(self.g.common_dir(self.src)))
        return [party(r["from"])["name"] for r in deliver.records(inbox) if r.get("kind") == "ask"]

    def test_the_first_ask_names_the_head_office_talk_with_the_desk_role(self) -> None:
        rc, out = self.ask()
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.src)
        self.assertEqual({k: attrs.get(k) for k in ("role", "name", "lifecycle", "account", "session", "pid")},
                         {"role": "相談", "name": "相談", "lifecycle": "persistent", "account": "a1", "session": "s-desk",
                          "pid": "4242"})
        self.assertTrue([line for line in out.splitlines() if "相談" in line and "desk_role" in line], out)   # 名付けた窓口と、その元の会社の形の鍵
        self.assertEqual(self.asked_from(), ["相談"])   # 依頼元は会話の一覧の名前 my-notes-31 でなく窓口の名前
        rc, out = self.ask()   # 名付いた後は place_name が名前を返し、名付け直さない
        self.assertEqual(rc, 0, out)
        seat = ("role", "name", "lifecycle", "account", "session", "pid", "former-names")
        self.assertEqual({k: self.g.worktree_attrs(self.src).get(k) for k in seat}, {k: attrs.get(k) for k in seat})
        self.assertNotIn("desk_role", out)

    def test_asks_made_under_the_list_name_before_naming_still_reach_the_desk(self) -> None:
        self.shape.write_text('[[roles]]\nname = "相談"\n[[roles]]\nname = "担当"\n', encoding="utf-8")   # desk_role の無い会社
        rc, out = self.ask()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("role", self.g.worktree_attrs(self.src))   # 名付けない（今までどおり）
        self.assertNotIn("desk_role", out)
        self.assertEqual(self.asked_from(), ["my-notes-31"])
        self.shape.write_text('desk_role = "相談"\n[[roles]]\nname = "相談"\n[[roles]]\nname = "担当"\n', encoding="utf-8")
        rc, out = self.ask()
        self.assertEqual(rc, 0, out)
        attrs = Attrs.of(self.g.worktree_attrs(self.src))
        self.assertEqual((attrs.name, gitx.former_names(attrs)), ("相談", ["my-notes-31"]))
        self.assertIn("my-notes-31", out)   # 前に頼んだときの名前を名指す（その結果報告も窓口に届く: former-names）

    def test_desk_by_hand_also_keeps_the_list_name_of_earlier_asks(self) -> None:
        self.shape.write_text('[[roles]]\nname = "相談"\n[[roles]]\nname = "担当"\n', encoding="utf-8")
        self.assertEqual(self.ask()[0], 0)
        rc, out = self.main("--desk", "相談", "--role", "相談")
        self.assertEqual(rc, 0, out)
        self.assertEqual(gitx.former_names(Attrs.of(self.g.worktree_attrs(self.src))), ["my-notes-31"])

    def test_other_talks_are_not_taken_for_the_desk(self) -> None:
        def running_desk() -> None:
            provision.mark(self.src, self.src, {"role": "相談", "name": "相談", "session": "s-old", "pid": "777"}, self.g)
            self.ports.running_chat = lambda pid: pid == "777"

        cases: tuple[tuple[str, Callable[[], object], str, bool], ...] = (("試しや裏の処理（kind が interactive でない）", lambda: self.sessions[1].update({"kind": "background"}), "持ち主と話す会話でない", False),
                 ("ほかの持ち主の会話も本社に居る",
                  lambda: self.sessions.append({"id": JobId("o"), "sessionId": SessionId("s-other"), "name": "my-notes-9f", "cwd": self.src,
                                                "kind": "interactive", "status": "idle"}), "my-notes-9f", True),
                 ("前の窓口の会話が動いている", running_desk, "窓口 相談 の会話（処理 777）が動いている", False))
        for what, arrange, said, hint in cases:
            with self.subTest(what):
                self.setUp()
                arrange()
                before = self.g.worktree_attrs(self.src)
                rc, out = self.ask()
                self.assertEqual(rc, 0, out)
                self.assertIn("本社のこの会話を窓口に名付けなかった", out)
                self.assertIn(said, out)
                # 試しが読んで席を取らないよう、選べないときだけ勧める
                (self.assertIn if hint else self.assertNotIn)("（この会話が窓口なら --desk を打つ）", out)
                self.assertEqual(self.g.worktree_attrs(self.src), before)
                self.assertEqual(self.asked_from(), ["my-notes-31"])

    def test_dry_run_and_branch_places_write_nothing(self) -> None:
        rc, out = self.ask("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("名付ける（空打ちなので書かない）", out)
        self.assertNotIn("role", self.g.worktree_attrs(self.src))
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-a"}   # 部署の会話（ブランチの作業場）は名付けの外
        with contextlib.chdir(self.place):
            rc, out = self.main("--ask", "相談", "--text", "見て", "--dry-run")
        self.assertNotIn("名付け", out)
        self.assertNotIn("role", self.g.worktree_attrs(self.src))


class FormerNames(unittest.TestCase):
    def test_ask_target_finds_a_department_by_its_former_name_after_the_current_names(self) -> None:
        def row(name: str, former: Sequence[str] = (), path: str = "/r/w") -> Department:
            attrs = {"name": name, "role": "担当", "lifecycle": "persistent"}
            if former:
                attrs["former-names"] = json.dumps(list(former), ensure_ascii=False)
            return department(path, attrs=Attrs.of(attrs))
        companies = [company("c", "/r", row("割り振り", ["振り分け"]), row("振り分け", path="/r/x"))]
        self.assertEqual(given(given(deliver_target.find_target(deliver_target.Book(companies, "/r"), "振り分け"))["department"])["path"], "/r/x")   # 今の名前が先
        companies[0]["departments"].pop()
        self.assertEqual(given(given(deliver_target.find_target(deliver_target.Book(companies, "/r"), "振り分け"))["department"])["path"], "/r/w")

    def test_role_with_a_task_name_goes_to_that_department_not_to_another_resident(self) -> None:
        # --ask 会社/担当 --task 点検: 名前違いの always の担当（割り振り）が 1 つだけ居ても、そこへは届けず、点検を新しく立てる
        def row(name: str, path: str) -> Department:
            return department(path, attrs=Attrs.of({"name": name, "role": "担当", "lifecycle": "persistent"}))
        companies = [company("c", "/r", row("割り振り", "/r/w"))]
        got = deliver_target.find_target(deliver_target.Book(companies, "/r"), "c/担当", "点検")
        self.assertEqual((got["department"], got["role"]), (None, "担当"))
        self.assertEqual(given(given(deliver_target.find_target(deliver_target.Book(companies, "/r"), "c/担当"))["department"])["path"], "/r/w")   # 名前を渡さなければ今までどおり
        companies[0]["departments"].append(row("点検", "/r/x"))
        self.assertEqual(given(given(deliver_target.find_target(deliver_target.Book(companies, "/r"), "c/担当", "点検"))["department"])["path"], "/r/x")

    def test_land_finds_a_department_by_its_former_name(self) -> None:
        found = [place("/w", "work/a"), place("/s", "main", linked=False)]
        attrs = {"/w": {"name": "割り振り", "former-names": '["総務部の管理者"]'}}
        hits = landplace.find(found, "総務部の管理者", lambda p: Attrs.of(attrs.get(p, {})))
        self.assertEqual([h[0]["path"] for h in hits], ["/w"])
        self.assertEqual(landplace.find(found, "無い", lambda p: Attrs.of(attrs.get(p, {}))), [])

    def test_broken_former_names_read_as_none(self) -> None:
        for raw in ("{", '"x"', "[1, null]"):
            self.assertEqual(gitx.former_names(Attrs.of({"former-names": raw})), [])


class Duty(unittest.TestCase):
    def test_the_hook_adds_the_duty_whose_name_is_the_department_name(self) -> None:
        text = role.context("担当", role_of("担当", instructions="預かる。"),
                            role.Membership("c", skill("割り振り", description="works-dispatch の直し")))
        self.assertEqual(text, "この会話は会社「c」の部署で、役は「担当」。受け持ちは「割り振り」（works-dispatch の直し）。"
                               "この受け持ちの寿命は until-idle（頼まれたときに立て、手が空いたら畳む）。\n預かる。")
        self.assertEqual(role.context("作業", None, role.Membership("c")), "この会話は会社「c」の部署で、役は「作業」。")


if __name__ == "__main__":
    unittest.main()
