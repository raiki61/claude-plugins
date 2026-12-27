"""--ask の積み方・依頼元の名前・部署の起動の仕方を入口から。"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import sys
import typing
import unittest

from taskcore.ids import AskId, JobId, SessionId
from .worlds import AskWorld
import installed
import gitx
import askflow
import asknew
import queuecmds
import retire
import deliver_target
import wakequeue
from nodes import deliver, provision
from porttypes import Session
from .deliver_cases import dept_row, duty_shape, recording_task
from .typed import company as company_of, department, given, party, skill

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping
    from companytypes import Company, Department
    from rounds import Round
    from taskcore.viewtypes import LogRow


class Listed(Session, total=False):
    """会話の一覧の 1 件に、claude agents が足す待ちの種類を添えた物。"""

    waitingFor: str


class FlowAsk(AskWorld):
    """--ask を入口から: 窓に打たず順番待ちに積む・依頼元の名前の引き方・役と部署の起動の仕方。場の作りは tests/worlds.py の AskWorld。"""

    def test_ask_queues_the_ask_without_typing_into_the_department_window(self) -> None:
        # 立っている部署の窓（herdr のペイン）には、部署がどの状態でも打たず、順番待ちに積む。部署の待ち受けが裏で渡し、渡すときに
        # 依頼元の属性を書く（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・d70b23）。
        # 状態の表: 待っている部署（idle）・タスクごとに空にする役（fresh）のターンの途中（busy。待ち受けが止まっている。ターンの
        # 終わりの待ち受けが空にしてから渡す）・確かめの画面（許可など）で人の答えを待つ部署（waiting。打った字と Enter を確かめの
        # 画面が受ける。fresh でない役）。待ち受けの跡の有無は効かない。状態ごとに場を作り直す（前の状態の属性を持ち越さない）
        for state, arrange, text in (("idle", None, "これを調べて"), ("fresh_busy", self._fresh_mid_turn, "次"),
                                     ("waiting_permission", self._waiting_on_permission, "調べて")):
            with self.subTest(state=state):
                if arrange:
                    self.setUp()
                    arrange()
                rc, out = self.main(self.src, "--ask", "調べ", "--text", text)
                self.assertEqual(rc, 0, out)
                if state == "idle":
                    self.assertEqual(self.prompts(), [])
                else:   # 窓口（desk）のペインへの書き込みは見ない（元の 2 本と同じ）
                    self.assertEqual([w for w in self.prompts() if w[1] != self.desk], [])
                self.assertEqual(len(wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), 1)
                (rec,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
                self.assertEqual((rec["status"], party(rec["to"])["name"]), ("queued", "調べ"))
                if state == "idle":
                    self._check_the_idle_ask_is_handed_over_later(rec)

    def _session_rows(self, **dept: typing.Unpack[Listed]) -> None:
        def listed(config_dir: str | None, include_done: bool = False) -> list[Session]:
            row: Listed = {"id": JobId("s"), "sessionId": SessionId("s-dept"), "name": "調べ", "cwd": self.place, "kind": "background", **dept}
            return [{"sessionId": SessionId("s-desk"), "name": "desk", "cwd": self.src, "kind": "interactive", "status": "idle"}, row]
        self.ports.list_sessions = listed

    def _fresh_mid_turn(self) -> None:
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\n')
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "name": "調べ", "ask": "20261016-000000-aaaaaa",
                                              "delivered": "20261016-000000-aaaaaa"}, self.g)
        self._session_rows(state="working", status="busy")

    def _waiting_on_permission(self) -> None:
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\n')
        self._session_rows(state="blocked", status="waiting", waitingFor="permission prompt")

    def _check_the_idle_ask_is_handed_over_later(self, rec: LogRow) -> None:
        self.assertNotIn("ask", self.g.worktree_attrs(self.place))   # 受けるのは渡したとき
        item = self.take_queued()
        self.assertIn("タスクです（タスク番号 ", item["line"])
        # 返し方のコマンドの字は積む側でなく渡す側の置き場で組む（別のアカウントの部署に、積んだ会話の置き場のパスを渡さない。タスク 0e4a5d）
        self.assertNotIn("--deliver", item["line"])
        self.assertIn("desk から）: これを調べて 終わったら、要約を 結論・決め手・未解決の質問・ブランチ の項目で書いたファイルにして、"
                      "<受け手> --deliver", deliver.queued_text(item, "<受け手>", lambda items: ""))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual({k: attrs.get(k) for k in ("boss", "boss-account", "boss-session", "boss-pane")},
                         {"boss": "desk", "boss-account": "a1", "boss-session": "s-desk", "boss-pane": self.desk})
        self.assertEqual(os.path.realpath(attrs["boss-inbox"]), os.path.realpath(self.inbox))
        self.assertEqual(rec["id"], attrs["ask"])
        self.assertEqual(pathlib.Path(given(rec["file"])).read_text(encoding="utf-8"), "これを調べて\n")
        # 受信箱は commit されない（共通の .git の中。作業ツリーには何も書かない）
        self.assertTrue(os.path.realpath(self.inbox).startswith(
            os.path.realpath(given(self.g.common_dir(self.src))) + os.sep))
        self.assertEqual(sorted(p.name for p in pathlib.Path(self.src).iterdir()), [".git", ".gitignore", "frontend"])


    def test_ask_names_the_asker_from_the_current_process_of_a_resumed_session(self) -> None:
        # 窓口を一時停止したまま --resume で開き直し、/rename した。一覧には古い処理（desk）と今の処理（窓口）が並ぶ
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"pid": 10**9, "startedAt": 100, **listed(config_dir)[0]},   # 試験を走らせる処理の親に当たらない pid
            {"pid": 10**9 + 1, "startedAt": 200, **listed(config_dir)[0], "name": "窓口"}, *listed(config_dir)[1:]]
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x")
        self.assertEqual(rc, 0, out)
        item = self.take_queued()
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "窓口")
        self.assertIn("窓口 から）", item["line"])

    def test_ask_takes_the_askers_name_and_account_from_the_flags(self) -> None:
        self.ask_taken("調べ", "--text", "x", "--from-name", "窓口", "--from-account", "a2")
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs.get("boss"), attrs.get("boss-account")), ("窓口", "a2"))

    def test_ask_from_a_named_place_names_the_asker_by_the_place_not_the_talk(self) -> None:
        # 窓口の待ち受けは場所の名前（company.name）で受ける。会話の一覧の名前（desk）は替わりうるので、依頼元には場所の名前を書く
        # （段取りが会話の名前 my-notes-d7 で依頼し、結果報告が待ち受けに届かなかった。my_notes のタスク 20261017-032608-18b5f5）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-desk"}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x")
        self.assertEqual(rc, 0, out)
        item = self.take_queued()
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "段取り")
        self.assertIn("段取り から）", item["line"])

    def test_ask_from_the_desk_right_after_clear_names_the_asker_by_the_place(self) -> None:
        # 窓口が /clear で会話を空にした直後は、会話の id が company.session と合わない。--desk が書いた処理（company.pid）の中から
        # 頼んだなら、場所の名前を書く（会話の一覧の名前 my-notes-d7 で依頼元を書き続けた。my_notes のタスク 20261017-054115-5bc0b0）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-before-clear", "pid": "4242"}, self.g)
        self.ports.same_process = lambda pid: pid == "4242"
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "段取り")

    def test_ask_typed_in_another_clone_returns_to_the_askers_own_inbox(self) -> None:
        # 窓口が別の会社の clone でコマンドを打っても、結果報告の受信箱は窓口の居る場所の会社の物（段取りが claude-plugins の clone で打ち、
        # 返り先が claude-plugins の受信箱になった。my_notes のタスク 20261017-054115-5bc0b0）
        other = str(pathlib.Path(self.root) / "other")
        self.other_clone(other)
        self.ask_taken("調べ", "--text", "x", cwd=other)
        self.assertEqual(os.path.realpath(given(self.g.worktree_attrs(self.place).get("boss-inbox"))), os.path.realpath(self.inbox))
        # タスクの行も依頼元の受信箱に書く（--done・Stop フック・待ち受けは自分の受信箱だけを読み、回答待ちのタスクを見落とした）
        ask_id = self.g.worktree_attrs(self.place).get("ask")
        self.assertIn(ask_id, [r["id"] for r in deliver.records(self.inbox) if r.get("kind") == "ask"])

    def test_ask_from_another_talk_in_the_head_office_keeps_the_talks_name(self) -> None:
        # 本社にはほかの会話も居る。--desk が書いた会話（company.session）でなければ、窓口の名前を名乗らない
        provision.mark(self.src, self.src, {"role": "窓口", "name": "段取り", "session": "s-other"}, self.g)
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss"), "desk")

    def test_the_command_handed_to_the_department_is_quoted_with_forward_slashes(self) -> None:
        self.assertNotIn("\\", installed.RUN)
        self.assertTrue(installed.RUN.endswith("/dispatch.py") or installed.RUN.endswith("/dispatch.py'"))

    def test_a_second_ask_waits_in_the_queue_until_the_first_is_delivered(self) -> None:
        self.ask_taken("調べ", "--text", "一つ目")
        held = self.g.worktree_attrs(self.place)["ask"]
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "二つ目")
        self.assertEqual(rc, 0, out)
        self.assertIn("順番待ちに積んだ（1 件目", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["ask"], held)   # 前の依頼元の属性を上書きしない
        self.assertEqual(self.prompts(), [])

    def test_the_askers_window_is_where_the_asking_talk_is_not_the_inherited_env(self) -> None:
        # 裏の会話（claude --bg）は控えの処理の HERDR_PANE_ID を継ぎ、別のペインを指すことがある（2026-10-17 に見た）
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk", "HERDR_PANE_ID": self.window}
        self.ask_taken("調べ", "--text", "x")
        self.assertEqual(self.g.worktree_attrs(self.place).get("boss-pane"), self.desk)

    def test_a_new_ask_does_not_keep_the_previous_askers_values(self) -> None:
        provision.mark(self.place, self.src, {"boss": "前の窓口", "boss-account": "zz", "boss-session": "s-old",
                                              "boss-pane": "P-old"}, self.g)
        self.ports.env = {}   # Claude Code の外から頼んだ（頼む会話が分からない）
        self.ask_taken("調べ", "--text", "x")
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual({k: attrs.get(k) for k in ("boss", "boss-account", "boss-session", "boss-pane")},
                         {"boss": None, "boss-account": None, "boss-session": None, "boss-pane": None})

    def test_ask_dry_run_writes_nothing(self) -> None:
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "x", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("窓には打たない", out)
        self.assertIn("会話に渡す 1 行: タスクです", out)
        self.assertEqual(self.prompts(), [])
        self.assertNotIn("ask", self.g.worktree_attrs(self.place))
        self.assertFalse(os.path.exists(self.inbox))

    def test_ask_to_a_duty_raised_only_when_asked_starts_its_department_with_a_branch_of_its_own(self) -> None:
        # until-idle の受け持ち（lifetime = "until-idle"）: --task・--branch を渡さなくても、受け持ちの名前の部署を立てる（813bb8）
        self.shape(duty_shape("見渡し", "担当", "until-idle"))
        seen: list[tuple[str | None, str | None, str | None]] = []
        out = self.ask_directly(recording_task(seen), ask="見渡し", text="見て")
        [(name, branch, role_name)] = seen
        self.assertEqual((name, role_name), ("見渡し", "担当"), out)
        self.assertRegex(given(branch), r"^work/ask-[0-9a-f]{6}$")
        self.assertIn("until-idle の受け持ち", out)
        companies = [company_of("co", self.src, skills=[skill("見渡し", role="担当", lifetime="until-idle")])]
        self.assertEqual(deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し")["asked"], "見渡し")
        companies[0]["departments"] = [dept_row(name="見渡し", role="担当", path="/r/w")]   # 立っている間は、その部署に届ける
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し")["department"])["path"], "/r/w")

    def test_ask_to_a_duty_raised_only_when_asked_moves_off_a_branch_name_that_clashes_with_one_in_the_repo(self) -> None:
        # ブランチ work が在ると work/ask-… を作れない（git が ref の名前のぶつかりで断る）ので、既定の名前を次の候補にする（my_notes のタスク e77306）
        self.shape(duty_shape("見渡し", "担当", "until-idle"))
        self.g.local["work"] = self.g.local["main"]
        seen: list[tuple[str | None, str | None, str | None]] = []
        out = self.ask_directly(recording_task(seen), ask="見渡し", text="見て")
        self.assertRegex(given(seen[0][1]), r"^work-ask-[0-9a-f]{6}$", out)
        self.assertIn("在るブランチ work とぶつかる", out)

    def test_ask_to_a_duty_taken_per_ask_starts_a_department_of_its_own_for_each_ask(self) -> None:
        # lifetime = "per-ask"（タスクごとの部署）: 受け持ちの名前の部署が立っていても積まず、タスクごとに「<受け持ち>：<タスク番号の終わり 6 字>」を立てる
        self.shape(duty_shape("見渡し", "担当", "per-ask"))
        seen: list[tuple[str | None, str | None, str | None]] = []
        out = "".join(self.ask_directly(recording_task(seen), ask="見渡し", text="見て") for _ in range(2))
        self.assertEqual(len(seen), 2, out)
        for name, branch, role_name in seen:
            self.assertRegex(given(name), r"^見渡し：[0-9a-f]{6}$")
            self.assertEqual((branch, role_name), (f"work/ask-{given(name)[-6:]}", "担当"))
        self.assertNotEqual(seen[0][0], seen[1][0])
        self.assertIn("タスクごとに別の部署で受ける", out)

    def per_ask_company(self, *departments: Department) -> list[Company]:
        """per-ask の受け持ち「見渡し」を持ち、departments が立っている会社 co の並び。"""
        return [company_of("co", self.src, *departments, skills=[skill("見渡し", role="担当", lifetime="per-ask")])]

    def test_the_departments_of_a_per_ask_duty_do_not_take_the_next_ask(self) -> None:
        own = dept_row(name="見渡し：abc123", role="担当", path="/r/a")
        got = deliver_target.find_target(deliver_target.Book(self.per_ask_company(own), self.src), "co/見渡し")   # タスクごとの部署が立っていても、次のタスクは別の部署
        self.assertEqual((got["department"], got["asked"], got["per_ask"]), (None, "見渡し", True))
        self.assertEqual(asknew.asked_name(got, AskId("20261026-092520-d14822")), "見渡し：d14822")
        bare = dept_row(name="見渡し", role="担当", path="/r/w")   # 受け持ちの名前の部署（移す前の always）へは届く
        got = deliver_target.find_target(deliver_target.Book(self.per_ask_company(own, bare), self.src), "co/見渡し")
        self.assertEqual(given(got["department"])["path"], "/r/w")

    def test_an_ask_to_a_per_ask_duty_reaches_a_department_of_the_bare_name_only_when_it_is_always(self) -> None:
        # タスク（ask）は、受け持ちと同じ素の名前で立った always でない部署（前の周期の起動の誤り。タスク番号 36ea2a）に積まず、タスクごとの部署を立てる。
        # always の部署へは今までどおり届き、名前で畳む（ask でない）ときはその部署に当たる
        bare = dept_row(name="見渡し", role="担当", path="/r/w")
        companies = self.per_ask_company(dept_row(name="見渡し：abc123", role="担当", path="/r/a"), bare)
        got = deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し", ask=True)
        self.assertEqual((got["department"], got["asked"], got["per_ask"], got["role"]), (None, "見渡し", True, "担当"))
        got = deliver_target.find_target(deliver_target.Book(companies, self.src), "見渡し", "見渡し：24ace8", ask=True)   # --take … --task 見渡し：24ace8 の形
        self.assertEqual((got["department"], got["role"]), (None, "担当"))
        bare["attrs"] = bare["attrs"].over({"name": "見渡しの残り", "former-names": '["見渡し"]'})   # --reorg で替えても前の名前で当たらない
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し")["department"])["path"], "/r/w")
        self.assertIsNone(deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し", ask=True)["department"])
        bare["attrs"] = bare["attrs"].over({"name": "見渡し", "lifecycle": gitx.PERSISTENT})
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book(companies, self.src), "co/見渡し", ask=True)["department"])["path"], "/r/w")

    def test_an_ask_to_a_per_ask_duty_skips_a_stray_department_of_the_bare_name(self) -> None:
        # 前の版の周期の起動は、per-ask の受け持ち「調べ」の部署を素の名前「調べ」（always でない）で立て、後のタスクがみなその順番待ちに
        # 積まれた（タスク番号 36ea2a）。今はタスクごとの部署を立て、積まれていたタスクも --take … --ask でタスクごとの部署へ回せる
        [held] = self.held_by_the_bare_department("前に積まれたタスク")
        name, branch = f"調べ：{held['id'][-6:]}", f"work/ask-{held['id'][-6:]}"
        seen: list[tuple[str | None, str | None, str | None]] = []
        task = recording_task(seen)
        out = self.ask_directly(task, ask="調べ", text="新しいタスク")
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()) as buf:
            queuecmds.take(self.ask_args(task=name, branch=branch, ask="src/調べ", take=held["id"]), self.ports, self.src, task)
        self.assertEqual(len(seen), 2, out + buf.getvalue())
        self.assertRegex(given(seen[0][0]), r"^調べ：[0-9a-f]{6}$")
        self.assertEqual(seen[1], (name, branch, "調べ役"))
        # 素の名前の部署には積まず、どちらも新しく立てる部署へ頼む（偽の立て方が 1 を返すので、回し直したタスクは元の順番待ちに戻る）
        self.assertIn(f"タスク {held['id']} → src/{name}（新しく立てた部署）", buf.getvalue())
        self.assertNotIn("順番待ちに積", out + buf.getvalue())

    def test_retire_spreads_the_queue_of_a_stray_department_into_departments_of_their_own(self) -> None:
        # 素の名前の部署「調べ」に積まれたタスクは、--retire が 1 件ずつ受け持ちへ頼み直し、タスクごとの部署に分かれる（タスク番号 36ea2a の
        # 足し。my_notes の『調べもの』に 7 件が積まれ、1 本ずつしか流れず、--retire も順番待ちを理由に断った）
        held = self.held_by_the_bare_department("一つ目", "二つ目")
        seen: list[tuple[str | None, str | None, str | None]] = []

        def start(ns: argparse.Namespace, extra_attrs: Mapping[str, str | None] | None) -> int:
            path = str(pathlib.Path(self.root) / ns.branch.replace("/", "-"))
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**given(extra_attrs), "role": ns.role, "session": f"s-{len(seen)}"}, self.g)
            return 0
        company, dept = self.bare_department()
        self.assertEqual(deliver_target.stray_duty(company, dept), "調べ")
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()) as buf:
            moved = retire.spread(self.ask_args(retire="調べ"), self.ports, retire.Duty(company, "調べ"), held, recording_task(seen, start))
        self.assertEqual(moved, 2, buf.getvalue())
        self.assertEqual(seen, [(f"調べ：{h['id'][-6:]}", f"work/ask-{h['id'][-6:]}", "調べ役") for h in held])
        self.assertEqual(wakequeue.queued(self.inbox, self.g.admin_dir(self.place)), [])   # 順番待ちは空になり、--retire が畳める
        self.assertIn("順番待ちの 2 件をタスクごとの部署へ回す", buf.getvalue())

    def test_only_a_department_that_has_or_had_the_bare_name_and_is_not_always_is_stray(self) -> None:
        # always の部署・タスクごとの名前の部署は、素の名前の部署と見ない
        self.shape(duty_shape("調べ", "調べ役", "per-ask"))
        company, _ = self.bare_department()
        self.assertIsNone(deliver_target.stray_duty(company, department(attrs={"name": "調べ", "lifecycle": gitx.PERSISTENT})))
        self.assertIsNone(deliver_target.stray_duty(company, department(attrs={"name": "調べ：24ace8"})))
        self.assertEqual(deliver_target.stray_duty(company, department(attrs={"name": "改名", "former-names": '["調べ"]'})), "調べ")

    def test_ask_to_a_role_without_a_resident_department_starts_one_through_the_task_path(self) -> None:
        seen: dict[str, typing.Any] = {}

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            ns = rnd.a
            seen.update(name=ns.task, branch=ns.branch, role=ns.role, brief=ns.brief, attrs=extra_attrs, tail=tail,
                        source=rnd.repo.source, refreshed=refreshed)
            path = str(pathlib.Path(self.root) / "new")
            self.g.add_worktree(path, ns.branch, "origin/main")
            provision.mark(path, self.src, {**given(extra_attrs), "role": ns.role, "session": "s-new"}, self.g)
            return 0

        with contextlib.chdir(self.src):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                a = self.ask_args(ask="出荷役", task="出荷", branch="ship/1")
                brief = pathlib.Path(self.root).parent / "b.md"
                brief.write_text('+++\ntitle = "出荷する"\n+++\n長いタスク\n二行目', encoding="utf-8")
                a.brief = str(brief)
                rc = askflow.ask(a, self.ports, self.src, task)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual((seen["name"], seen["branch"], seen["role"]), ("出荷", "ship/1", "出荷役"))
        self.assertEqual(os.path.realpath(seen["source"]), os.path.realpath(self.src))
        self.assertEqual(pathlib.Path(seen["brief"]).read_text(encoding="utf-8"), '+++\ntitle = "出荷する"\n+++\n長いタスク\n二行目\n')
        self.assertIn("<受け手> --deliver <要約のファイル>", seen["tail"]("<受け手>"))   # 返し方は起動するアカウントの置き場で組む
        self.assertTrue(seen["refreshed"])
        self.assertEqual(seen["attrs"]["boss"], "desk")
        self.assertEqual(deliver.records(self.inbox)[0]["status"], "sent")
        self.assertIsNone(deliver.records(self.inbox)[0]["detail"])   # 会話の id を書けた
        self.assertEqual(deliver.records(self.inbox)[0]["title"], "出荷する")   # 題はログの行のフィールドに残す（--todo は文から拾わない）

    def test_ask_that_starts_a_department_is_delivered_by_its_ask_attr_alone(self) -> None:
        # 新しく立てた部署に届いたか（sent）は、部署の属性にこのタスク（company.ask）が在るかだけで決まる（終了の値と会話の id では決めない。
        # 起動が確認の画面で止まった部署は、会話の id が無く rc も 1 だが、タスクを持つ）。会話の id が無ければ、立てる道の訳を detail に
        # 残す。--forward で受けたタスクを閉じるのは、届いて終了の値が 0 のときだけ。
        # 表: (タスクの属性, 会話の id, 立てる道の rc) → (届いたか, detail に訳, 終了の値)
        said = "部署 出荷  ship/1  p1  立てる道が書いた訳"
        table = (((True, True, 0), ("sent", False, 0)), ((True, False, 0), ("sent", True, 0)),
                 ((True, True, 1), ("sent", False, 1)), ((True, False, 1), ("sent", True, 1)),
                 ((False, False, 1), ("failed", True, 1)),
                 ((False, True, 0), ("failed", True, 1)))
        for (has_ask, has_talk, start_rc), (status, why, code) in table:
            with self.subTest(ask=has_ask, session=has_talk, rc=start_rc):
                self.setUp()   # 表の行ごとに場を作り直す（前の行の部署とログを持ち越さない）

                def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False,
                         has_ask: bool = has_ask, has_talk: bool = has_talk, start_rc: int = start_rc) -> int:
                    path = str(pathlib.Path(self.root) / "new")
                    self.g.add_worktree(path, rnd.a.branch, "origin/main")
                    attrs = {k: v for k, v in given(extra_attrs).items() if has_ask or k != "ask"}
                    provision.mark(path, self.src, {**attrs, "role": rnd.a.role, **({"session": "s-new"} if has_talk else {})}, self.g)
                    print(said)
                    return start_rc

                provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "ask": "a-held"}, self.g)
                with contextlib.chdir(self.src):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        a = self.ask_args(ask="出荷役", text="x", task="出荷", branch="ship/1", forward=True)
                        rc = askflow.ask(a, self.ports, self.src, task)
                self.assertEqual(rc, code, buf.getvalue())
                sent = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
                self.assertEqual([r["status"] for r in sent], [status])
                if why:
                    self.assertIn(said, given(sent[-1]["detail"]))
                else:
                    self.assertIsNone(sent[-1]["detail"])
                closed = "a-held" in [r["id"] for r in deliver.records(self.inbox) if r["kind"] == "forwarded"]
                self.assertEqual(closed, status == "sent" and code == 0)

    def test_ask_that_starts_a_department_reads_the_items_from_the_fetched_shape(self) -> None:
        seen: dict[str, typing.Any] = {}

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            seen.update(tail=tail)
            return 1

        sha = self.g.push_origin("main", {".claude/company.toml": '[[roles]]\nname = "出荷役"\ndeliver = ["結論", "差分"]\n'}, "shape")
        a = self.ask_args(ask="出荷役", text="x", task="出荷", branch="ship/1")
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()):
            askflow.ask(a, self.ports, self.src, task)
        self.assertEqual(self.g.rev(self.src, "origin/main"), sha)
        self.assertIn("結論・差分", seen["tail"]("<受け手>"))

    def test_ask_to_a_missing_role_needs_a_name_and_a_branch(self) -> None:
        rc, out = self.main(self.src, "--ask", "出荷役", "--text", "x")
        self.assertEqual(rc, 2, out)
        self.assertIn("--task <名前>、ブランチを --branch <ブランチ>", out)

    def test_text_needs_ask_and_ask_needs_one_body(self) -> None:
        self.assertEqual(self.main(self.src, "--text", "x")[0], 2)
        self.assertEqual(self.main(self.src, "--ask", "調べ")[0], 2)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
