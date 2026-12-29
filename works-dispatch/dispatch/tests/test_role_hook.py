"""役の本文と GH_TOKEN の行を足す SessionStart のフック（role_hook）。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import re
from taskcore.ids import JobId, SessionId
import installed
from deptattrs import Attrs
import shlex
import typing
import unittest
import urllib.parse
from unittest import mock

from .portstubs import swap
from . import DISPATCH, fakegit
import claudex
import claudex_proc
import dispatch
import health
import askflow
import asknew
import askboss
import queuecmds
import placeattrs
import roleload
import roleseat
import shaperole
import stops
import role_hook
import wake_hook
import wake_wait
import wake_move
import wake_compact
import wake_window
import wake_check
import wake_handoff
import wake_knot
import wake_vacant
import wake_warm
import wake_spawn
from nodes import deliver, provision, role
from . import rmtree, scratch, write
from .role_cases import SHAPE, OTHER
from .typed import given

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Mapping, Sequence
    from typing import Any
    import subprocess
    from porttypes import Payload, Session
    from kit.cmdrun import Runner


class Hook(unittest.TestCase):
    def setUp(self) -> None:
        self.g, self.src, root = fakegit.world()
        fakegit.wire(self, self.g, role_hook, askflow, asknew, askboss, queuecmds, stops, wake_hook, wake_wait, wake_vacant, wake_handoff, wake_move, wake_check, wake_warm, wake_window, wake_compact,
                     wake_knot, wake_spawn)
        self.place = self.g.add_worktree(str(pathlib.Path(root) / "dept"), "dept/a", "origin/main")
        self.env = {"WORKS_DISPATCH_CONFIG": str(pathlib.Path(root).parent / "conf" / "dispatch.toml"),
                    "TMPDIR": scratch()}   # 会話に足した文の控えの置き場

    def want(self, role_name: str, shape: str = SHAPE, head_office: bool = False) -> str:
        """role_hook.text_for が名前の無い部署と窓口に足すはずの文。頭の文と本文は role.context が組み（文そのものは Shape が見る）、
        末尾は OTHER。会社の名前は SHAPE の name。"""
        got = roleload.load(write(f"{scratch()}/c.toml", shape))
        return role.context(role_name, got["roles"].get(role_name), role.Membership("試しの会社", head_office=head_office), shared=got["shared"]) + OTHER

    def test_a_second_background_talk_in_a_department_whose_talk_is_alive_is_told_from_the_first(self) -> None:
        # 起動のコマンドがもう一度打たれた物。部署の会話が動いていれば 2 本目で、止まっていれば席の取り直し（renews）に任せる
        provision.mark(self.place, self.src, {"role": "作業", "session": "s-live", "job": "aaaa1111"}, self.g)
        live: Session = {"id": JobId("aaaa1111"), "sessionId": SessionId("s-live"), "kind": "background", "state": "working"}
        payload: Payload = {"session_id": SessionId("s-new"), "source": "startup"}
        for listed, job, want in (([live], "bbbb2222", live), ([], "bbbb2222", None), ([live], "aaaa1111", None)):
            with self.subTest(listed=len(listed), job=job), mock.patch.object(claudex, "sessions", return_value=listed):
                self.assertEqual(roleseat.second_talk(payload, self.place, placeattrs.read(self.place), {claudex.JOB_ENV: f"/jobs/{job}"}), want)

    def test_clear_compact_and_resume_rewrite_the_department_session_and_keep_the_job(self) -> None:
        # /clear で会話の id が変わる。古い id のままだと --ask が動き出しを見られず、Stop フックが部署の会話を見分けなかった。
        # 裏の会話の短い id（attach に渡す）は /clear の後も変わらないので、前の版の部署は古い id の頭を job に残す
        provision.mark(self.place, self.src, {"role": "担当", "session": "8c4a1102-aaaa", "ask": "X", "boss": "窓口"}, self.g)
        role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "a5b0bc07-bbbb", "source": "clear"})), self.env)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["session"], attrs["job"]), ("a5b0bc07-bbbb", "8c4a1102"))
        # 書き直した後は、Stop フックがこの会話を部署の会話と見て、結果報告していないタスクを差し戻す
        self.assertIsNotNone(deliver.stop_verdict({"session_id": SessionId("a5b0bc07-bbbb")}, Attrs.of(attrs), 0, "run"))
        for source in ("compact", "resume"):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": f"s-{source}", "source": source})), self.env)
            attrs = self.g.worktree_attrs(self.place)
            self.assertEqual((attrs["session"], attrs["job"]), (f"s-{source}", "8c4a1102"))

    def test_a_subagent_compacting_gets_no_role_text_and_keeps_the_department_session(self) -> None:
        # サブエージェントの compact の SessionStart も、会話の id は本体の物で届く。役の本文を足すとサブエージェントが部署を名乗る
        write(pathlib.Path(self.src) / ".claude" / "company.toml", SHAPE)
        provision.mark(self.place, self.src, {"role": "調べ役", "session": "s-dept", "job": "j-dept"}, self.g)

        def start(**extra: str) -> str:
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s-dept", "source": "compact", **extra})),
                               self.env)
            return out.getvalue()
        self.assertEqual(start(agent_id="a9de"), "")
        self.assertIn("役は「調べ役」", start())   # 本体の compact には足す
        provision.mark(self.place, self.src, {"session": "s-dept"}, self.g)
        start(agent_id="a9de")
        self.assertEqual(self.g.worktree_attrs(self.place)["session"], "s-dept")

    def test_new_talks_and_the_head_office_keep_the_department_session(self) -> None:
        # 部署の場所で人が別の会話を起動しても（startup）、本社で持ち主の会話が /clear しても、部署の会話の id は替えない
        provision.mark(self.place, self.src, {"role": "担当", "session": "s-dept"}, self.g)
        role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s-other", "source": "startup"})), self.env)
        self.assertEqual(self.g.worktree_attrs(self.place)["session"], "s-dept")
        provision.mark(self.src, self.src, {"role": "窓口", "session": "s-desk"}, self.g)
        role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "session_id": "s-mine", "source": "clear"})), self.env)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-desk")

    def test_department_gets_its_role_text_and_other_places_get_nothing(self) -> None:
        write(pathlib.Path(self.src) / ".claude" / "company.toml", SHAPE)
        self.assertIsNone(role_hook.text_for(self.place, self.env))   # 役の属性が無い
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        # 名前の無い部署・窓口にも、ほかの会社のリポジトリに直に書かない 1 文を足す（タスク 9ba857）
        text = role_hook.text_for(self.place, self.env)
        self.assertEqual(text, self.want("調べ役"))
        for mark in ("試しの会社", "調べ役", "結論と原典の一句を返す。"):   # 会社の名前・役の名前・役の本文が届く
            self.assertIn(mark, given(text))
        self.assertIsNone(role_hook.text_for(self.src, self.env))      # 本社
        provision.mark(self.src, self.src, {"role": "窓口"}, self.g)     # --desk で名付けた本社の窓口は、部署と書かない
        self.assertEqual(role_hook.text_for(self.src, self.env), self.want("窓口", head_office=True))
        self.assertNotEqual(self.want("窓口", head_office=True), self.want("窓口"))
        self.assertNotIn("{", OTHER)   # 書式の字が漏れない
        self.assertIsNone(role_hook.text_for(scratch(), self.env))   # git でない

    def test_a_named_department_gets_the_commands_it_runs_so_it_need_not_read_the_skill(self) -> None:
        write(pathlib.Path(self.src) / ".claude" / "company.toml", SHAPE)
        provision.mark(self.place, self.src, {"role": "調べ役", "name": "見渡し：d1", "lifecycle": "ephemeral"}, self.g)
        text = role_hook.text_for(self.place, self.env)
        real = {o for act in dispatch._parser()._actions for o in act.option_strings}

        def commands(got: str) -> set[str]:
            """文のうち dispatch のコマンドの行（installed.RUN を含む行の RUN から後ろ）に出るフラグの集まり。"""
            return {f for line in got.splitlines() if installed.RUN in line
                    for f in re.findall(r"--[a-z][a-z-]*", line[line.index(installed.RUN):])}
        flags = commands(given(text))
        # 文に出るフラグは、どれも dispatch が受ける（引数の名前が替わって文が古くなれば、部署が打って断られる前にここで止まる）
        self.assertEqual(flags - real, set(), flags)
        self.assertLessEqual({"--deliver", "--land", "--ask", "--text", "--done", "--say", "--note"}, flags)
        self.assertIn(f"{installed.RUN} --land {shlex.quote('見渡し：d1')}", given(text))   # 部署の名前を引用して差し込む
        self.assertIn(f"{installed.RUN} --done", given(text))
        # always の部署は --done を断られるので書かない。本社の窓口には足さない
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        self.assertNotIn("--done", given(role_hook.text_for(self.place, self.env)))
        # 本社の窓口には、結果報告・main に入れる・終わりの印を足さず、頼む・足す・知らせるだけを足す（ほかの会話のペインに直に打たせない。タスク番号 23101c）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口"}, self.g)
        desk = role_hook.text_for(self.src, self.env)
        desk_flags = commands(given(desk))
        self.assertEqual(desk_flags - real, set(), desk_flags)
        self.assertLessEqual({"--ask", "--text", "--say", "--note"}, desk_flags)
        self.assertNotIn("--deliver", given(desk))
        self.assertNotIn("--land", given(desk))
        # 窓口にも部署にも、ほかの会社のリポジトリに直に書かず --ask で頼む 1 文を足す（works-factory の窓口が my_notes の日記に直に書いた。タスク 9ba857）
        for got in (text, desk):
            self.assertIn(role_hook.OTHER_REPO.format(run=installed.RUN), given(got))

    # 上限（1 万字）を超えた文は、会話に頭の 2,000 字しか入らない。頭に置き場を読めという 1 行を足し、--tree・--todo の注記に出す
    OVER = role_hook.OVER_HEAD.split("{", 1)[0]

    def role_text_length(self, over: bool) -> None:
        """会社の形の役の本文を、フックの上限を超える長さ（over）か、ふつうの長さにする。"""
        write(pathlib.Path(self.src) / ".claude" / "company.toml",
              SHAPE.replace("結論と原典の一句を返す。", "長い。" * (claudex.CONTEXT_LIMIT // 3)) if over else SHAPE)

    def hooked(self, hook: Callable[[io.StringIO, dict[str, str]], object], **payload: str) -> str:
        """部署の会話 s-dept でフック hook を走らせて、会話に足す文。"""
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            hook(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s-dept", **payload})), self.env)
        said: str = json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]
        return said

    def department_over_the_limit(self) -> tuple[InboxDir, str]:
        """役の本文がフックの上限を超えたまま会話が始まった部署。(受信箱, 会話に足した文)。"""
        inbox = deliver.inbox_of(given(self.g.common_dir(self.place)))
        os.makedirs(inbox, exist_ok=True)
        provision.mark(self.place, self.src, {"role": "調べ役", "name": "見渡し：d1", "session": "s-dept"}, self.g)
        self.role_text_length(over=True)
        return inbox, self.hooked(role_hook.main, source="startup")

    def sizes(self, inbox: InboxDir) -> list[dict[str, Any]]:
        """上限を超えた文の控え。"""
        folder = os.path.join(inbox, health.SIZES_DIR)
        return [json.loads(pathlib.Path(folder, n).read_text(encoding="utf-8")) for n in sorted(os.listdir(folder))]

    def test_a_role_text_over_the_hook_limit_is_flagged_in_the_notes_and_at_its_head(self) -> None:
        inbox, text = self.department_over_the_limit()
        self.assertTrue(text.startswith(self.OVER))
        self.assertLess(len(role_hook.OVER_HEAD), claudex.CONTEXT_PREVIEW)   # 頭の 1 行は会話に入る字の内に収まる
        [got] = self.sizes(inbox)
        self.assertEqual((got["name"], got["chars"]), ("見渡し：d1", len(text) - len(text.split("\n", 1)[0]) - 1))
        self.assertGreater(got["chars"], claudex.CONTEXT_LIMIT)
        self.assertEqual(len(health.oversize(inbox)), 1)
        self.assertIn(health.oversize(inbox)[0], health.inbox_notes(inbox, 0))

    def test_the_flag_goes_when_the_text_is_shortened_and_follows_a_change_mid_talk(self) -> None:
        # 縮めれば控えが消え、注記も頭の 1 行も出ない
        inbox, _ = self.department_over_the_limit()
        self.role_text_length(over=False)
        self.assertFalse(self.hooked(role_hook.main, source="startup").startswith(self.OVER))
        self.assertEqual((self.sizes(inbox), health.oversize(inbox)), ([], []))
        # 動いている会話のターンの始まり（prompt）と、待ち受けが再開させる字（changed）で文が替わったときも、控えを今の文にそろえる
        self.role_text_length(over=True)
        self.assertTrue(self.hooked(role_hook.prompt).startswith(self.OVER))
        self.assertEqual(len(self.sizes(inbox)), 1)
        self.role_text_length(over=False)
        self.assertIsNotNone(role_hook.changed({"cwd": self.place, "session_id": SessionId("s-dept")}, self.env))
        self.assertEqual(self.sizes(inbox), [])

    def test_the_flag_of_a_folded_department_is_dropped_when_read(self) -> None:
        inbox, _ = self.department_over_the_limit()
        self.g.drop_worktree(self.place, force=True)
        self.assertEqual((health.oversize(inbox), self.sizes(inbox)), ([], []))

    def test_a_department_per_ask_gets_the_lifetime_line_of_its_duty(self) -> None:
        # タスクごとの部署（lifetime = "per-ask"）は名前が「<受け持ち>：…」でも、受け持ちの説明と寿命の文が足される。until-idle の
        # 受け持ちの「<受け持ち>：…」の部署には足さない
        write(pathlib.Path(self.src) / ".claude" / "company.toml",
              SHAPE + '[[skills]]\nname = "見渡し"\ndescription = "調べる"\nrole = "調べ役"\nlifetime = "per-ask"\n'
                      '[[skills]]\nname = "直し"\ndescription = "直す"\nrole = "調べ役"\nlifetime = "until-idle"\n')
        provision.mark(self.place, self.src, {"role": "調べ役", "name": "見渡し：d14822", "lifecycle": "ephemeral"}, self.g)
        text = role_hook.text_for(self.place, self.env)
        self.assertIn("受け持ちは「見渡し」（調べる）。この受け持ちの寿命は per-ask", given(text))
        provision.mark(self.place, self.src, {"name": "直し：題"}, self.g)
        self.assertNotIn("受け持ちは", given(role_hook.text_for(self.place, self.env)))

    def test_shared_text_reaches_departments_but_not_the_head_office_desk(self) -> None:
        shape = 'shared_instructions = "試験は触った所だけ。"\n' + SHAPE
        write(pathlib.Path(self.src) / ".claude" / "company.toml", shape)
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        text = role_hook.text_for(self.place, self.env)
        self.assertEqual(text, self.want("調べ役", shape))
        self.assertIn("試験は触った所だけ。", given(text))
        provision.mark(self.src, self.src, {"role": "窓口"}, self.g)
        desk = role_hook.text_for(self.src, self.env)
        self.assertEqual(desk, self.want("窓口", shape, head_office=True))
        self.assertNotIn("試験は触った所だけ。", given(desk))

    def test_role_text_comes_from_the_default_branch_when_the_head_office_is_on_an_old_branch(self) -> None:
        self.g.push_origin("main", {".claude/company.toml": SHAPE}, "company")   # 会社の形はメインブランチに在る
        self.g.fetch(self.src, "main")
        self.g.local["old"] = self.g.local["main"]
        self.g.heads[self.src] = "old"   # 元の clone はほかの会話が古いブランチで使っている（会社の形を持たない）
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        self.assertEqual(role_hook.text_for(self.place, self.env), self.want("調べ役"))
        # --ask・--deliver の読み方（shaperole.shape_role）も同じ物を読む
        got, problems = shaperole.shape_role(self.src, None, "調べ役", self.g)
        self.assertEqual((given(got)["instructions"], problems), ("結論と原典の一句を返す。", []))

    def test_shape_outside_the_repo_is_read_and_a_missing_role_gets_only_the_head_line(self) -> None:
        conf = pathlib.Path(self.env["WORKS_DISPATCH_CONFIG"]).parent
        write(conf / "companies" / (urllib.parse.quote(os.path.realpath(self.src), safe="") + ".toml"), SHAPE)
        provision.mark(self.place, self.src, {"role": "出荷役"}, self.g)
        self.assertEqual(role_hook.text_for(self.place, self.env), self.want("出荷役"))
        provision.mark(self.place, self.src, {"role": "無い役"}, self.g)   # 会社の形に無い役は、頭の文だけ
        self.assertEqual(role_hook.text_for(self.place, self.env), self.want("無い役"))
        self.assertEqual(self.want("無い役"), role.context("無い役", None, role.Membership("試しの会社")) + OTHER)

    def test_shape_beside_the_departments_own_config_is_read(self) -> None:
        other = pathlib.Path(scratch()) / "mine.toml"
        write(other.parent / "companies" / (urllib.parse.quote(os.path.realpath(self.src), safe="") + ".toml"), SHAPE)
        provision.mark(self.place, self.src, {"role": "調べ役", "config": str(other)}, self.g)
        self.assertIn("結論と原典の一句", given(role_hook.text_for(self.place, self.env)))

    def test_gh_user_is_put_into_the_env_file_once_without_the_key(self) -> None:
        provision.mark(self.place, self.src, {"role": "調べ役", "gh-user": "gh-co"}, self.g)
        envfile = pathlib.Path(scratch()) / "env.sh"
        envfile.write_bytes(b"export A=1\n")   # write_text は Windows で \r\n にする
        env = {**self.env, "CLAUDE_ENV_FILE": str(envfile)}
        for _ in range(2):   # resume で 2 度走っても 1 行
            with contextlib.redirect_stdout(io.StringIO()):
                role_hook.main(io.StringIO(json.dumps({"cwd": self.place})), env)
        self.assertEqual(envfile.read_bytes().decode("utf-8"), "export A=1\n" + role.env_line("gh-co") + "\n")   # Windows でも \r 無し
        # 属性が無い・ファイルの場所が無いなら書かない
        role_hook.put_env(Attrs.of({"role": "x"}), env)
        role_hook.put_env(Attrs.of({"gh-user": "gh-co"}), self.env)
        self.assertEqual(len(envfile.read_text(encoding="utf-8").splitlines()), 2)

    def test_broken_shape_does_not_stop_the_conversation(self) -> None:
        write(pathlib.Path(self.src) / ".claude" / "company.toml", "[[roles]")
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        self.assertIn("読めない所がある", given(role_hook.text_for(self.place, self.env)))

    def test_main_prints_the_hook_output_only_for_a_department(self) -> None:
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "hook_event_name": "SessionStart"})), self.env)
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(got["hookEventName"], "SessionStart")
        self.assertIn("調べ役", got["additionalContext"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.src})), self.env)
        self.assertEqual(out.getvalue(), "")

    def test_the_head_office_desk_session_follows_a_clear_in_the_same_process_only(self) -> None:
        # 段取り（--desk の会話）は区切りで /clear する。--desk が書いた会話の処理の番号の処理なら、新しい id に書き直す
        provision.mark(self.src, self.src, {"role": "窓口", "session": "s-desk", "pid": "999999999"}, self.g)
        role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "session_id": "s-other", "source": "clear"})), self.env)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-desk")   # 持ち主のほかの会話の /clear
        provision.mark(self.src, self.src, {"pid": str(os.getpid())}, self.g)   # フックは会話の処理の子で走る（ここではこの処理）
        write(pathlib.Path(self.src) / ".claude" / "company.toml", '[[roles]]\nname = "窓口"\ninstructions = "タスクを配る。"\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "session_id": "s-new", "source": "clear"})), self.env)
        self.assertEqual(self.g.worktree_attrs(self.src)["session"], "s-new")
        self.assertIn("席はこの会話に引き継いだ", out.getvalue())   # 窓口は空にした後に --desk を打ち直して確かめなくてよい
        self.assertIsNone(role_hook.changed({"cwd": self.src, "session_id": SessionId("s-new")}, self.env))   # 次の発言で役の本文を足し直さない

    def test_only_the_desk_seat_gets_the_head_office_role(self) -> None:
        # 代表の clone で起きた試しの claude -p（名前が無い）や、窓口が動いている間に起きた会話は、窓口として振る舞わない（53d5d1・6be241）
        write(pathlib.Path(self.src) / ".claude" / "company.toml", '[[roles]]\nname = "段取り"\ninstructions = "タスクを配る。"\n')
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "pid": "999999999"}, self.g)

        def told(payload: dict[str, str], running: bool) -> bool:
            out = io.StringIO()
            with swap(claudex_proc, "running", claudex_proc.running)(lambda pid, *rest: running), contextlib.redirect_stdout(out):
                role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "source": "startup", **payload})), self.env)
            return "タスクを配る。" in out.getvalue()
        self.assertTrue(told({"session_id": "s-desk"}, True))                                  # 窓口の会話
        self.assertFalse(told({"session_id": "s-probe"}, True))                                # 試しの claude -p
        self.assertFalse(told({"session_id": "s-two", "session_title": "段取り"}, True))       # 窓口が動いている間の 2 つ目
        self.assertTrue(told({"session_id": "s-next", "session_title": "段取り"}, False))      # 窓口を終えて起動し直した会話
        self.assertFalse(told({"session_id": "s-probe"}, False))                               # 名前の無い会話は席に座らない
        out = io.StringIO()
        with contextlib.redirect_stdout(out):   # 部署の worktree は今までどおり
            provision.mark(self.place, self.src, {"role": "段取り"}, self.g)
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s-x", "source": "startup"})), self.env)
        self.assertIn("タスクを配る。", out.getvalue())

    def test_a_work_place_with_the_desk_attrs_copied_from_the_head_office_does_not_make_its_talk_the_desk(self) -> None:
        # git worktree add が本社の窓口の属性（--desk だけが書く company.pid を含む）を PR の作業場に写した。そこで起動した PR の会話が
        # 窓口の本文を受け、自分の居るブランチに部署を立てようとした（3d3ccc）。属性を書いた worktree の id を書く前の版の本社から写った
        # 物（id が無い）も写しと見る。処理の番号が使い回されて、そこで起きた会話が --desk の会話と同じ処理に見えても、席に座らない
        # （example-app の本社でない worktree 2 か所に残っていた。my_notes のタスク 20261019-210027-55dd62）
        write(pathlib.Path(self.src) / ".claude" / "company.toml", '[[roles]]\nname = "窓口"\ninstructions = "タスクを配る。"\n')
        self.g.enable_worktree_config(self.src)
        for k, v in (("role", "窓口"), ("name", "窓口"), ("session", "s-desk"), ("pid", str(os.getpid()))):
            self.g.set_worktree_attr(self.src, k, v)   # id を書く前の版の --desk（company.worktree-id を書かない）
        copy = os.path.join(os.path.realpath(scratch(prefix="works-dispatch-pr-")), "pr")
        self.addCleanup(rmtree, os.path.dirname(copy))
        self.g.add_worktree(copy, "feat/1", "origin/feat/1")
        self.assertEqual(self.g.worktree_attrs(copy, copies=True)["pid"], str(os.getpid()))   # git が写した
        self.assertEqual(self.g.worktree_attrs(copy), {})
        out = io.StringIO()
        with swap(claudex_proc, "running", claudex_proc.running)(lambda pid, *rest: True), contextlib.redirect_stdout(out):
            role_hook.main(io.StringIO(json.dumps({"cwd": copy, "session_id": "s-pr", "source": "startup"})), self.env)
            role_hook.main(io.StringIO(json.dumps({"cwd": copy, "session_id": "s-pr2", "source": "clear"})), self.env)
            self.assertIsNone(wake_hook.plan({"cwd": copy, "session_id": SessionId("s-pr2")}))   # 窓口あてのタスクを待ち受けない
        self.assertNotIn("タスクを配る。", out.getvalue())
        self.assertEqual(self.g.worktree_attrs(copy, copies=True)["session"], "s-desk")   # PR の会話の /clear で席を取らない
        out = io.StringIO()
        with contextlib.redirect_stdout(out):   # 本社の窓口の会話は今までどおり
            role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "session_id": "s-desk", "source": "startup"})), self.env)
        self.assertIn("タスクを配る。", out.getvalue())
        # 前の版で立てた部署に、本社から写った company.pid だけが残った物は、部署の属性を書いた id を持つので部署のまま読む
        provision.mark(self.place, self.src, {"role": "担当", "name": "直し", "session": "s-dept", "pid": "999999999"}, self.g)
        self.assertEqual(self.g.worktree_attrs(self.place)["name"], "直し")

    def test_running_reads_the_command_of_the_process(self) -> None:
        import subprocess
        def runner(out: str, rc: int = 0) -> Runner:
            def run(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(argv, rc, out, "")
            return run
        self.assertTrue(claudex_proc.running("12", runner("/Users/x/.local/share/claude/versions/2.1.302 --name 段取り\n")))
        self.assertFalse(claudex_proc.running("12", runner("/usr/bin/python3 x.py\n")))   # 番号が使い回された別の処理
        self.assertFalse(claudex_proc.running("12", runner("", rc=1)))                     # もう居ない
        self.assertFalse(claudex_proc.running(None, runner("claude")))

    def test_paused_reads_the_state_and_the_terminal_of_the_process(self) -> None:
        # 一時停止の前の窓口の会話は /exit を受けないので、--desk が端末と戻し方を添える（タスク番号 d46e09）
        import subprocess
        def runner(out: str, rc: int = 0) -> Runner:
            def run(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(argv, rc, out, "")
            return run
        self.assertEqual(claudex_proc.paused("12", runner("T    s023\n")), "ttys023")   # macOS の ps の tty
        self.assertEqual(claudex_proc.paused("12", runner("T+ pts/3\n")), "pts/3")
        self.assertEqual(claudex_proc.paused("12", runner("T ??\n")), "-")
        self.assertIsNone(claudex_proc.paused("12", runner("S+ s023\n")))   # 動いている（眠って待つ）
        self.assertIsNone(claudex_proc.paused("12", runner("", rc=1)))       # もう居ない
        self.assertIsNone(claudex_proc.paused(None, runner("T s023")))

    def test_a_former_role_name_reads_as_the_current_role_and_is_rewritten(self) -> None:
        write(pathlib.Path(self.src) / ".claude" / "company.toml",
              'name = "co"\ndesk_role = "窓口"\n[[roles]]\nname = "段取り"\nformer_names = ["窓口"]\ninstructions = "タスクを配る。"\n')
        provision.mark(self.src, self.src, {"role": "窓口", "session": "s-desk"}, self.g)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.src, "session_id": "s-desk", "source": "startup"})), self.env)
        self.assertIn("役は「段取り」。\nタスクを配る。", json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.g.worktree_attrs(self.src)["role"], "段取り")
        shape = roleload.load("x", (pathlib.Path(self.src) / ".claude" / "company.toml").read_text(encoding="utf-8"))
        self.assertEqual((shape["desk_role"], role.current(shape, "窓口"), role.current(shape, "作業")), ("段取り", "段取り", "作業"))

    def test_default_role_and_tool_fallback_by_a_former_name_read_as_the_current_role(self) -> None:
        # 役の名前を替えて前の名前を former_names に書けば、default_role と ツールの fallback_role の前の名前も今の役に引く
        # （前は default_role が外れて --role を省いた --task が止まり、回す先の前の名前のツールが外れた）
        text = ('default_role = "作業"\n[[roles]]\nname = "手"\nformer_names = ["作業"]\n'
                '[[roles]]\nname = "配布"\nmachine = true\n[[roles.tools]]\nname = "spread"\ntitle = "配る"\ncommand = "true"\n'
                'inputSchema = { type = "object", properties = {}, additionalProperties = false }\nfallback_role = "作業"\n')
        shape = roleload.load("/c.toml", text)
        self.assertEqual((shape["problems"], shape["default_role"]), ([], "手"))
        self.assertEqual([t["name"] for t in shape["roles"]["配布"]["tools"]], ["spread"])
        self.assertEqual(role.default(shape, "作業"), ("手", None))
        self.assertEqual(role.default({**shape, "default_role": None}, "作業"), ("手", None))   # 既定の役（builtin）の前の名前も引く

    def test_a_running_talk_gets_the_new_role_text_once_on_its_next_prompt(self) -> None:
        shape = pathlib.Path(self.src) / ".claude" / "company.toml"
        write(shape, '[[roles]]\nname = "相談"\ninstructions = "持ち主と話す。"\n')
        provision.mark(self.place, self.src, {"role": "相談", "session": "s1"}, self.g)
        with contextlib.redirect_stdout(io.StringIO()):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s1", "source": "startup"})), self.env)

        def prompt(sid: str = "s1") -> str | None:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                role_hook.prompt(io.StringIO(json.dumps({"cwd": self.place, "session_id": sid})), self.env)
            return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] if out.getvalue() else None
        self.assertIsNone(prompt())   # 会話の始まりに足した物のまま
        write(shape, '[[roles]]\nname = "相談"\ninstructions = "持ち主と話し、タスクは段取りに渡す。"\n')
        got = given(prompt())
        self.assertTrue(got.startswith(role_hook.CHANGED_HEAD), got)
        self.assertIn("タスクは段取りに渡す。", got)
        self.assertIsNone(prompt())   # 足すのは替わった後の 1 度だけ
        self.assertIsNone(prompt("s-other"))   # 場所の属性の会話でない会話には足さない

    def test_a_new_plugin_version_does_not_send_the_role_text_again(self) -> None:
        # 役の文のうち版で替わるのはコマンドのパスだけで、前の版のパスは置き場が在る間は今の版に乗り換えて動く。置き場が消えたら今のパスを渡す
        write(pathlib.Path(self.src) / ".claude" / "company.toml", '[[roles]]\nname = "相談"\ninstructions = "持ち主と話す。"\n')
        provision.mark(self.place, self.src, {"role": "相談", "name": "相談", "session": "s1"}, self.g)
        payload: Payload = {"cwd": self.place, "session_id": SessionId("s1")}

        def version(name: str) -> tuple[pathlib.Path, contextlib.AbstractContextManager[object]]:
            script = pathlib.Path(self.src) / "cache" / name / "dispatch" / "dispatch.py"
            write(script, "")
            return script, mock.patch.multiple(installed, DISPATCH_PY=str(script), RUN=f"python3 {script}")
        (old, as_old), (new, as_new) = version("aaaa"), version("bbbb")
        with as_old:
            self.assertIn(str(old), given(role_hook.changed(payload, self.env)))
        with as_new:
            self.assertIsNone(role_hook.changed(payload, self.env))
            old.unlink()
            self.assertIn(str(new), given(role_hook.changed(payload, self.env)))
            self.assertIsNone(role_hook.changed(payload, self.env))

    def test_parking_or_answering_an_ask_does_not_send_the_role_text_again(self) -> None:
        # 保留のタスク（--wait --park）の行は役の本文の後ろに足すが、保留が増えた・減っただけで役の本文を足し直していた
        shape = pathlib.Path(self.src) / ".claude" / "company.toml"
        write(shape, '[[roles]]\nname = "相談"\ninstructions = "持ち主と話す。"\n')
        provision.mark(self.place, self.src, {"role": "相談", "session": "s1"}, self.g)
        with contextlib.redirect_stdout(io.StringIO()):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s1", "source": "startup"})), self.env)
        parked = json.dumps([{"id": "c1", "boss": "窓口", "why": "持ち主の答え"}], ensure_ascii=False)
        provision.mark(self.place, self.src, {deliver.PARKED: parked}, self.g)
        self.assertIn("タスク番号 c1", given(role_hook.text_for(self.place, self.env)))
        self.assertIsNone(role_hook.changed({"cwd": self.place, "session_id": SessionId("s1")}, self.env))
        provision.mark(self.place, self.src, {deliver.PARKED: None}, self.g)
        self.assertIsNone(role_hook.changed({"cwd": self.place, "session_id": SessionId("s1")}, self.env))
        provision.mark(self.place, self.src, {deliver.PARKED: parked}, self.g)
        write(shape, '[[roles]]\nname = "相談"\ninstructions = "持ち主と話し、タスクは段取りに渡す。"\n')
        got = role_hook.changed({"cwd": self.place, "session_id": SessionId("s1")}, self.env)
        self.assertTrue(given(got).startswith(role_hook.CHANGED_HEAD), got)   # 役の本文が替われば、保留の行も添えて足し直す
        self.assertIn("タスク番号 c1", given(got))
        self.assertIsNone(role_hook.changed({"cwd": self.place, "session_id": SessionId("s1")}, self.env))

    def test_a_talk_outside_the_departments_of_a_company_gets_how_to_ask_other_companies(self) -> None:
        # 部署でない会話（PR のブランチの会話など）が SendMessage で依頼し、タスク番号のログに依頼元が残らなかった（2026-10-17 の example-app）
        def started(cwd: str, sid: str, title: str | None = None) -> str | None:
            out = io.StringIO()
            with swap(claudex_proc, "running", claudex_proc.running)(lambda pid, *rest: True), contextlib.redirect_stdout(out):
                role_hook.main(io.StringIO(json.dumps({"cwd": cwd, "session_id": sid, "source": "startup", "session_title": title})), self.env)
            return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] if out.getvalue() else None
        self.assertIsNone(started(self.place, "s-a"))   # 会社でないリポジトリには何も足さない
        write(pathlib.Path(self.src) / ".claude" / "company.toml", 'name = "co"\n' + SHAPE.replace('name = "試しの会社"\n', ""))
        got = given(started(self.place, "s-b"))
        self.assertIn("会社「co」", got)
        self.assertIn(f"{installed.RUN} --ask <会社の名前> --text <タスク>", got)
        self.assertEqual(len(got.splitlines()), 1)   # 毎回の起動の量に入るので 1 行
        self.assertIn(role_hook.OTHER_REPO.format(run=installed.RUN), got)   # 部署でない会話にも、ほかの会社に直に書かない 1 文を足す（タスク 9ba857）
        provision.mark(self.src, self.src, {"role": "調べ役", "name": "調べ", "session": "s-desk", "pid": "999999999"}, self.g)
        desk = given(started(self.src, "s-c", "調べ"))   # 本社で窓口の名前を名乗った、窓口でない会話には、席を取り直す道も足す（タスク番号 d46e09、タスク 2827a8）
        self.assertEqual(desk.splitlines()[0], got)
        self.assertIn(f"窓口「調べ」の会話（会話 s-desk）が持つ。前の窓口の会話を継ぐなら `{installed.RUN} --desk` で席を取り直す", desk)
        self.assertEqual(started(self.src, "s-e"), got)   # 名前の無い試し（claude -p）には席の道を足さない（読んで --desk を打ちうる）
        self.assertEqual(started(self.src, "s-f", "別"), got)
        self.assertEqual(started(self.src, "s-desk"), role_hook.text_for(self.src, self.env))   # 窓口と部署は役の本文だけ（今までどおり）
        provision.mark(self.place, self.src, {"role": "調べ役"}, self.g)
        self.assertEqual(started(self.place, "s-d"), role_hook.text_for(self.place, self.env))
        self.assertEqual(role_hook.hint_for(self.place, self.env), got)   # ブランチの作業場では、役の属性が在っても席の道を足さない

    def test_a_talk_running_before_the_repo_became_a_company_gets_the_hint_once_on_its_next_prompt(self) -> None:
        def prompt(sid: str = "s1", cwd: str | None = None) -> str | None:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                role_hook.prompt(io.StringIO(json.dumps({"cwd": cwd or self.place, "session_id": sid})), self.env)
            return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] if out.getvalue() else None
        with contextlib.redirect_stdout(io.StringIO()):
            role_hook.main(io.StringIO(json.dumps({"cwd": self.place, "session_id": "s1", "source": "startup"})), self.env)
        self.assertIsNone(prompt())   # まだ会社でない
        conf = pathlib.Path(self.env["WORKS_DISPATCH_CONFIG"]).parent   # 会社の形を設定の置き場に書いて会社にした
        write(conf / "companies" / (urllib.parse.quote(os.path.realpath(self.src), safe="") + ".toml"), SHAPE)
        self.assertIn("会社「試しの会社」", given(prompt()))
        self.assertIsNone(prompt())   # 足すのは 1 度だけ
        provision.mark(self.place, self.src, {"role": "調べ役", "session": "s2"}, self.g)
        self.assertIsNone(prompt("s9"))   # 部署の場所のほかの会話には、役の本文を足した会話と同じく足さない
        provision.mark(self.src, self.src, {"role": "調べ役", "name": "調べ", "session": "s-desk", "pid": "999999999"}, self.g)
        with swap(claudex_proc, "running", claudex_proc.running)(lambda pid, *rest: True):
            self.assertIn("会社「試しの会社」", given(prompt("s-head", self.src)))   # 本社の、窓口でない会話
            got = given(prompt("s-desk", self.src))   # 窓口の会話には、頼み方でなく役の本文（changed。控えが無いので今足す）
            self.assertTrue(got.startswith(role_hook.CHANGED_HEAD) and "SendMessage" not in got, got)

    def test_plugin_declares_the_prompt_hook_in_sync(self) -> None:
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        [h] = [h for grp in hooks["UserPromptSubmit"] for h in grp["hooks"] if "role_hook.py" in h["command"]]
        self.assertTrue(h["command"].endswith('role_hook.py" --prompt'))
        self.assertFalse(h.get("async"))   # 裏で走るフックの返す文は会話に入らない

    def test_plugin_declares_the_hook_on_the_existing_script(self) -> None:
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        [command] = [h["command"] for grp in hooks["SessionStart"] for h in grp["hooks"] if not h.get("asyncRewake")]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/dispatch/role_hook.py", command)
        self.assertTrue((pathlib.Path(DISPATCH) / "role_hook.py").is_file())
