"""launch ノード（作業場でアカウントの Claude Code を起動し、読み戻す）と turn ノード（ターンを送る）。偽物の herdr で回す。"""

from __future__ import annotations

import json
import os
import pathlib
import typing
import unittest

from taskcore.ids import JobId, PaneId
from . import DISPATCH  # noqa: F401
from . import schemacheck
import herdr as real_herdr
from nodes import launch, turn
from . import scratch
from .portstubs import TermStub
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from depttypes import CommandRef, LaunchRow
    from porttypes import AgentStatus, PaneAgent, PromptEnd, TalkStatus
    from typing import Any


def labelled(label: str) -> _Row:
    """ペインの名前を足した ROW。"""
    return {**ROW, "label": label}


class FakeHerdr(TermStub):
    def __init__(self, agent: PaneAgent | None = None, run_error: str | None = None, prompts: Sequence[PromptEnd] | None = None, prompt_error: str | None = None,
                 shell: bool | list[bool] = True, ready: AgentStatus = "idle", rename_error: str | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self._rename_error = rename_error
        self._shell = shell
        self._ready = ready
        self._agent: PaneAgent = agent if agent is not None else {"agent": "claude", "agent_status": "idle"}
        self._run_error = run_error
        self._prompts = list(prompts or [])
        self._prompt_error = prompt_error

    def run(self, pane: str, command: str) -> None:
        self.calls.append(("run", pane, command))
        if self._run_error:
            raise real_herdr.Error(["herdr", "pane", "run"], self._run_error)

    def shell_in_front(self, pane: str) -> bool:
        """shell が並びなら、呼ばれるたびに頭から 1 つずつ返す（最後の 1 つは返し続ける）。"""
        self.calls.append(("shell_in_front", pane))
        if isinstance(self._shell, list):
            return self._shell.pop(0) if len(self._shell) > 1 else self._shell[0]
        return self._shell

    def wait_ready(self, pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
        self.calls.append(("wait_ready", pane) + ((tuple(until),) if until else ()))
        return self._ready

    def agent(self, target: str) -> PaneAgent:
        self.calls.append(("agent", target))
        return self._agent

    def rename_pane(self, pane: str, label: str) -> None:
        self.calls.append(("rename_pane", pane, label))
        if self._rename_error:
            raise real_herdr.Error(["herdr", "pane", "rename"], self._rename_error)

    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ()) -> PromptEnd:
        self.calls.append(("prompt", target, text, wait) + ((tuple(until),) if until else ()))
        if self._prompt_error:
            raise real_herdr.Error(["herdr", "agent", "prompt"], self._prompt_error)
        return self._prompts.pop(0) if self._prompts else ("idle" if wait else "sent")


if typing.TYPE_CHECKING:
    T = typing.TypeVar("T")

    class _Account(CommandRef):
        name: str

    class _Row(LaunchRow):
        number: int
        clone_path: str


ACCOUNT: _Account = {"name": "p1", "command": "claude-x"}
ROW: _Row = {"number": 7, "clone_path": "/c/r-pr-7", "account": ACCOUNT}
CATCHUP = "/attention:catchup"
SECOND = "1. 深掘り\n2. 世の中の解 'x' $y"


class StartInFront(unittest.TestCase):
    """窓の前で会話を起動する・戻す口（start_named・bring_back）は、会話が始まったのを見たら返り、会話の手が空くのは待たない。"""

    def test_a_talk_that_is_already_working_has_started(self) -> None:
        cases: tuple[tuple[str, Callable[[FakeHerdr], str | None], str | None], ...] = (
            ("start_named", lambda h: launch.start_named("claude-x", PaneId("w:p1"), launch.Talk("窓口", text="続き"), h, launch.Shell(posix=True))["status"], "ready"),
            ("bring_back", lambda h: launch.bring_back(PaneId("w:p1"), "claude-x --resume s", h), None))
        for what, call, good in cases:
            with self.subTest(what=what):
                h = FakeHerdr(ready="working", agent={"agent": "claude", "agent_status": "working"})
                self.assertEqual(call(h), good)
                (waited,) = [c for c in h.calls if c[0] == "wait_ready"]
                self.assertIn("working", waited[2])

    def test_a_confirmation_screen_is_not_a_start(self) -> None:
        h = FakeHerdr(ready="blocked", agent={"agent": "claude", "agent_status": "blocked"})
        self.assertEqual(launch.start_named("claude-x", PaneId("w:p1"), launch.Talk("窓口", text="続き"), h, launch.Shell(posix=True))["status"], "blocked")
        self.assertIsNotNone(launch.bring_back(PaneId("w:p1"), "claude-x --resume s", h))


class StartBackground(unittest.TestCase):
    """部署（入口の --task）の起動方法: ペインに名前を付け、裏の会話（--bg）を名前と設定と最初の文を付けて打ち込み、シェルが戻るのを待つ。"""

    def test_names_the_pane_then_types_the_background_start_and_waits_for_the_shell(self) -> None:
        h = FakeHerdr(shell=[True, False, True])
        got = launch.start_background(labelled("直し p2"), PaneId("w:p1"), launch.Talk("直し 'a'", "/s/set.json", "タスク「x」"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "sent")
        self.assertEqual([c for c in h.calls if c[0] in ("rename_pane", "run")],
                         [("rename_pane", "w:p1", "直し p2"),
                          ("run", "w:p1", "claude-x --bg --name '直し '\"'\"'a'\"'\"'' --settings /s/set.json 'タスク「x」'")])

    def test_without_a_posix_shell_words_are_double_quoted(self) -> None:
        h = FakeHerdr()
        launch.start_background(ROW, PaneId("w:p1"), launch.Talk("直し", "C:\\s\\set.json", "タスク"), h, launch.Shell(posix=False, pause=lambda: None))
        self.assertEqual([c for c in h.calls if c[0] == "run"],
                         [("run", "w:p1", 'claude-x --bg --name "直し" --settings "C:\\s\\set.json" "タスク"')])

    def test_a_confirmation_screen_is_blocked_not_a_hang(self) -> None:
        h = FakeHerdr(shell=[True, False], agent={"agent": "claude", "agent_status": "blocked"})
        got = launch.start_background(ROW, PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "blocked")

    def test_a_pane_name_that_cannot_be_set_does_not_stop_the_start(self) -> None:
        h = FakeHerdr(rename_error="pane_not_found")
        got = launch.start_background(labelled("x"), PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "sent")
        self.assertIn("ペインに名前を付けられなかった", given(got["detail"]))

    def test_busy_pane_is_neither_named_nor_typed_into(self) -> None:
        h = FakeHerdr(shell=False)
        got = launch.start_background(labelled("x"), PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "pane_busy")
        self.assertFalse([c for c in h.calls if c[0] in ("rename_pane", "run")])

    def test_a_conversation_herdr_has_not_found_yet_is_looked_at_again(self) -> None:
        # 打ち込んだ直後は herdr がまだ会話を見つけておらず、agent get が agent_not_found で落ちる。会話はそのまま始まるので、
        # launch_failed にせず（持ち主の居ない会話が残る）、待って見直す
        h = FakeHerdr(shell=[True, False, False, True])
        answers: list[PaneAgent | real_herdr.Error] = [real_herdr.Error(["herdr", "agent", "get"], "agent_not_found"), {"agent": "claude", "agent_status": "working"}]

        def agent(target: str) -> PaneAgent:
            h.calls.append(("agent", target))
            got = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(got, Exception):
                raise got
            return got
        h.agent = agent
        got = launch.start_background(ROW, PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "sent")
        self.assertEqual(len([c for c in h.calls if c[0] == "agent"]), 2)

    def test_other_herdr_errors_after_typing_leave_it_to_the_list_of_talks(self) -> None:
        # 打ち込んだ後にペインを読めなくなっても、会話は始まっていることがある。起動できなかったとは言わず、会話の一覧で確かめさせる
        h = FakeHerdr(shell=[True, False, True])

        def agent(target: str) -> PaneAgent:
            raise real_herdr.Error(["herdr", "agent", "get"], "pane_not_found")
        h.agent = agent
        got = launch.start_background(ROW, PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), h, launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "sent")
        self.assertIn("pane_not_found", given(got["detail"]))

    def test_herdr_error_is_launch_failed(self) -> None:
        got = launch.start_background(ROW, PaneId("w:p1"), launch.Talk("直し", "/s", "タスク"), FakeHerdr(run_error="pane_not_found"), launch.Shell(posix=True, pause=lambda: None))
        self.assertEqual(got["status"], "launch_failed")

    def test_attach_types_the_account_command_with_the_id(self) -> None:
        h = FakeHerdr()
        self.assertEqual(launch.attach(ROW, PaneId("w:p1"), JobId("82fbd328"), h)["status"], "attached")
        self.assertEqual(h.calls, [("run", "w:p1", "claude-x attach 82fbd328")])
        self.assertEqual(launch.attach(ROW, PaneId("w:p1"), JobId("x"), FakeHerdr(run_error="boom"))["status"], "launch_failed")


def said(text: str | list[dict[str, str]], **fields: object) -> dict[str, object]:
    """会話の記録の、人かツールが会話に渡した 1 行。"""
    return {"type": "user", "message": {"role": "user", "content": text}, **fields}


def text(t: str) -> dict[str, object]:
    return {"type": "text", "text": t}


def answer(*content: dict[str, object], **fields: object) -> dict[str, object]:
    """会話の記録の、答えの 1 行（content は text() かツールの呼び）。"""
    return {"type": "assistant", "message": {"role": "assistant", "content": list(content)}, **fields}


class KeepReport(unittest.TestCase):
    """turn.keep_report: 会話の記録から、最初の /catchup の後のターンごとの最後の答えを書き残す。"""

    TYPED = said(f"<command-message>attention:catchup</command-message>\n<command-name>{CATCHUP}</command-name>\n<command-args>7</command-args>")

    def setUp(self) -> None:
        self.d = scratch()
        self.folder = os.path.join(self.d, "reports")

    def talk(self, name: str, *rows: Mapping[str, object]) -> str:
        path = os.path.join(self.d, name)
        pathlib.Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        return path

    def kept(self, talk: str, catchup: str | None = CATCHUP) -> str:
        """書き残した報告の本文。"""
        return pathlib.Path(given(turn.keep_report(talk, self.folder, catchup))).read_text(encoding="utf-8")

    def test_writes_the_last_answer_of_each_turn_after_catchup(self) -> None:
        first = self.talk("s1.jsonl",
                          self.TYPED, answer(text("PR の今")),
                          said("<task-notification>\n<task-id>b1</task-id>\n</task-notification>"), answer(text("catchup の続き")),
                          said(f"/attention:my-turn この会話の前のターン（{CATCHUP}）で調べた物は…"),
                          answer({"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}),
                          said([{"type": "tool_result", "tool_use_id": "t1", "content": "out"}]),
                          answer(text("途中の字")), answer(text("報告: helm test に寄せれば写しも守りも消える")),
                          said("Caveat: …", isMeta=True), answer(text("サブエージェントの答え"), isSidechain=True),
                          said("<command-name>/exit</command-name>"),
                          said("続けて"), answer(text("追加の発見")),
                          said("<local-command-stdout>done</local-command-stdout>"), answer(text("続きの答え")),
                          said(f"{CATCHUP} 7"), answer(text("後から打った catchup の答え")))
        self.assertEqual(turn.keep_report(first, self.folder, CATCHUP), os.path.join(self.folder, "s1.md"))
        body = self.kept(first)
        self.assertIn(f"会話の記録: {first}", body)
        self.assertIn("## /attention:my-turn", body)
        self.assertLess(body.index("報告: helm test"), body.index("## 続けて"))
        self.assertLess(body.index("## 続けて"), body.index("続きの答え"))
        self.assertNotIn("追加の発見", body, "スラッシュコマンドの出力の行は前のターンの続きで、その答えが最後の答えになる")
        self.assertIn("後から打った catchup の答え", body, "落とすのは最初の /catchup のターンだけ")
        for gone in ("PR の今", "catchup の続き", "task-notification", "途中の字", "サブエージェントの答え", "/exit"):
            self.assertNotIn(gone, body)
        self.assertIn("catchup の続き", self.kept(first, None), "コマンドの名前が分からなければ見分けずに残す")

    def test_a_talk_without_a_report_leaves_no_file(self) -> None:
        only = self.talk("s2.jsonl", self.TYPED, answer(text("PR の今")))
        self.assertIsNone(turn.keep_report(only, self.folder, CATCHUP), "/catchup だけで終えた会話には報告が無い")
        self.assertIsNone(turn.keep_report(os.path.join(self.d, "none.jsonl"), self.folder, CATCHUP))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "s2.md")))

    def test_a_catchup_typed_as_plain_text_is_told_from_other_commands(self) -> None:
        body = self.kept(self.talk("s3.jsonl", said("<task-notification>x</task-notification>"), answer(text("先頭の知らせ")),
                                   said(f"{CATCHUP} 7"), answer(text("PR の今")),
                                   said(f"{CATCHUP}-foo"), answer(text("別のコマンド"))))
        self.assertNotIn("PR の今", body, "打った字のままの /catchup も見分ける")
        self.assertIn("別のコマンド", body, "名前が /catchup で始まるだけの別のコマンドは残す")
        self.assertNotIn("先頭の知らせ", body, "続ける前のターンの無い知らせの行は捨てる")
        self.assertEqual(os.listdir(self.folder), ["s3.md"])


class Turn(unittest.TestCase):
    def test_idle_after_catchup_sends_second_without_waiting(self) -> None:
        h = FakeHerdr(prompts=["idle", "sent"])
        self.assertEqual(turn.catchup_then_second(turn.Talk(PaneId("wB:p1"), h), 7, SECOND, catchup=CATCHUP), "sent")
        self.assertEqual(h.calls, [("prompt", "wB:p1", "/attention:catchup 7", True),
                                   ("prompt", "wB:p1", turn.with_carry(SECOND, CATCHUP), False)])

    def test_second_ends_with_the_carry_line_on_the_same_line(self) -> None:
        # 2 ターン目の文はそのまま先に置き、後ろに引き継ぎの一言を空白 1 つでつなぐ（改行を足すとペインで途中送信になる）。一言の言い回しは
        # 会話だけが読むので見ず、2 ターン目の文が先に来ること・同じ行につなぐこと・1 ターン目のコマンドの名前が届くことを見る
        got = turn.with_carry("/attention:my-turn\n", "/watch:catchup")
        self.assertTrue(got.startswith("/attention:my-turn "), got)
        self.assertNotIn("\n", got)
        carry = got[len("/attention:my-turn "):]
        self.assertIn("/watch:catchup", carry)
        self.assertNotEqual(carry.strip(), "/watch:catchup")   # 名前だけでなく一言が足されている
        self.assertNotIn("my-turn", turn.CARRY)

    def test_the_earlier_report_line_follows_on_the_same_line_only_when_there_is_one(self) -> None:
        base = turn.with_carry("/attention:my-turn", "/watch:catchup")
        self.assertEqual(turn.with_carry("/attention:my-turn\n", "/watch:catchup", None), base)   # 報告が無ければ足さない
        self.assertNotIn("/g/works-dispatch/reports/s1.md", base)
        got = turn.with_carry("/attention:my-turn\n", "/watch:catchup", "/g/works-dispatch/reports/s1.md")
        self.assertTrue(got.startswith(base + " "), got)   # 引き継ぎの一言の後ろに、同じ行で続ける
        self.assertIn("/g/works-dispatch/reports/s1.md", got[len(base):])
        self.assertNotIn("\n", got)
        self.assertNotIn("my-turn", turn.EARLIER)
        h = FakeHerdr(prompts=["idle", "sent"])
        self.assertEqual(turn.catchup_then_second(turn.Talk(PaneId("wB:p1"), h), 7, SECOND, catchup=CATCHUP, earlier="/r.md"), "sent")
        self.assertEqual(h.calls[1][2], turn.with_carry(SECOND, CATCHUP, "/r.md"))
        self.assertIn("/r.md", h.calls[1][2])

    def test_without_second_sends_only_catchup_and_does_not_wait(self) -> None:
        h = FakeHerdr(prompts=["sent"])
        self.assertEqual(turn.catchup_then_second(turn.Talk(PaneId("wB:p1"), h), 7, None, catchup=CATCHUP), "sent")
        self.assertEqual(h.calls, [("prompt", "wB:p1", "/attention:catchup 7", False)])

    def test_sends_the_catchup_command_it_is_given(self) -> None:
        h = FakeHerdr(prompts=["sent"])
        turn.catchup_then_second(turn.Talk(PaneId("p"), h), 7, None, catchup="/watch:catchup")
        self.assertEqual(h.calls, [("prompt", "p", "/watch:catchup 7", False)])

    def test_the_second_goes_only_after_a_first_turn_that_ends(self) -> None:
        # 1 ターン目の結末の表。終わった（idle・done）なら 2 ターン目を送り、確かめの画面（blocked）か止まった（stalled）なら送らずに返す
        ends: tuple[tuple[PromptEnd, str, int], ...] = (("idle", "sent", 2), ("done", "sent", 2), ("blocked", "blocked", 1), ("stalled", "stalled", 1))
        for first, want, sends in ends:
            with self.subTest(first=first):
                h = FakeHerdr(prompts=[first, "sent"])
                self.assertEqual(turn.catchup_then_second(turn.Talk(PaneId("p"), h), 7, SECOND, catchup=CATCHUP), want)
                self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), sends)

    def test_herdr_error_is_send_failed(self) -> None:
        self.assertEqual(turn.catchup_then_second(turn.Talk(PaneId("p"), FakeHerdr(prompt_error="boom")), 7, SECOND, catchup=CATCHUP), "send_failed")

    BOX = "─" * 20 + "\n❯ \n" + "─" * 20

    def boxed(self, screens: list[str], statuses: list[AgentStatus] | None = None, prompts: list[PromptEnd] | None = None) -> FakeHerdr:
        """入力フィールドの画面（read）と herdr の見立て（agent）を、呼ばれるたびに頭から 1 つずつ返す偽物（最後の 1 つは返し続ける）。"""
        h = FakeHerdr(prompts=prompts)
        reads = list(screens)
        default: list[AgentStatus] = ["idle"]
        agents: list[PaneAgent] = [{"agent": "claude", "agent_status": x} for x in statuses or default]

        def take(kind: str, got: list[T], pane: str) -> T:
            h.calls.append((kind, pane))
            return got.pop(0) if len(got) > 1 else got[0]

        def read(pane: str, lines: int, *, ansi: bool = False) -> str:
            return take("read", reads, pane)
        h.read = read
        h.agent = lambda target: take("agent", agents, target)
        return h

    def test_in_order_types_the_next_command_only_after_the_turn_ends(self) -> None:
        # タスク 96bf89。1 本目のターンが終わる（Claude Code が idle を返す）まで、2 本目を打たない
        h = self.boxed([self.BOX], prompts=["working", "sent"])
        seen: list[int] = []

        def state() -> TalkStatus:
            seen.append(len([c for c in h.calls if c[0] == "prompt"]))
            return "busy" if len(seen) < 3 else "idle"
        self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h, state=state, pause=lambda: None), ["/a", "/b"]), ("sent", 2))
        prompts = [c for c in h.calls if c[0] == "prompt"]
        self.assertEqual(prompts, [("prompt", "p", "/a", True, ("working", "blocked")), ("prompt", "p", "/b", False)])
        self.assertEqual(seen, [1, 1, 1])   # 2 本目を打つ前に、1 本目の終わりを 3 回問うた

    def test_in_order_trusts_claude_code_idle_over_a_herdr_working_left_by_a_background_wait(self) -> None:
        # 会話が裏に待ちのコマンドを残すと、herdr はターンが終わっても working と見続ける（#2003）。Claude Code が idle を返したら 2 本目を打つ
        h = self.boxed([self.BOX], statuses=["idle", "working"], prompts=["working", "sent"])
        self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h, state=lambda: "idle", pause=lambda: None), ["/a", "/b"]), ("sent", 2))

    def test_in_order_stops_before_a_command_when_text_is_typed_or_the_box_is_not_seen(self) -> None:
        typed = "─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20
        for screens, want in (([self.BOX, typed], ("typing", 1)), ([typed], ("typing", 0)), ([""], ("typing", 0))):
            with self.subTest(screens=screens):
                h = self.boxed(screens)
                self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h, state=lambda: "idle", pause=lambda: None), ["/a", "/b"]), want)
                self.assertEqual(len([c for c in h.calls if c[0] == "prompt"]), want[1])

    def test_in_order_does_not_type_into_a_working_conversation(self) -> None:
        h = self.boxed([self.BOX], statuses=["working"])
        self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h), ["/a"]), ("busy", 0))
        self.assertNotIn("prompt", [c[0] for c in h.calls])

    def test_in_order_stops_after_a_blocked_or_stalled_command(self) -> None:
        for word in ("blocked", "stalled"):
            with self.subTest(word):
                h = self.boxed([self.BOX], prompts=[word])
                self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h, state=lambda: "idle", pause=lambda: None), ["/a", "/b"]), (word, 1))

    def test_in_order_herdr_error_is_send_failed_with_what_was_typed(self) -> None:
        h = self.boxed([self.BOX])
        h._prompt_error = "boom"
        self.assertEqual(turn.in_order(turn.Talk(PaneId("p"), h), ["/a", "/b"]), ("send_failed", 0))

    def test_send_returns_schema_shaped_result(self) -> None:
        sent = turn.send(PaneId("p"), "x", True, FakeHerdr(prompts=["blocked"]))
        out = {"schema": 1, "turn": sent}
        self.assertEqual(sent["status"], "blocked")
        self.assertEqual(schemacheck.check(out, schemacheck.schema("turn")), [])


if __name__ == "__main__":
    unittest.main()
