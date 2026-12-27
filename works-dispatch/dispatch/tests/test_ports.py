"""外への口（herdr・git・Claude Code）。本物のツールは呼ばず、偽物の runner が受けた argv と環境を見る。

herdr の出力の形は 2026-10-14 にローカルの herdr 0.9.3 で読んだ実物（`pane list`・`workspace list`・`agent get`・`api schema --json`）と、
2026-10-15 に同じ版で一時の git リポジトリに打って読んだ `worktree list`・`create`・`open`・`remove` の実物に合わせた。
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import stat
import subprocess
import typing
import unittest
import unittest.mock

from taskcore.ids import JobId, PaneId, SessionId
from . import DISPATCH  # noqa: F401
import claudex
import claudex_proc
import claudex_trust
import ghx
import gitx
import herdr
import herdr_argv
from . import scratch
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from porttypes import Session


class Fake:
    """呼ばれた argv と env を控え、決めた出力を返す runner。"""

    def __init__(self, *outs: tuple[int, str, str]) -> None:
        self.outs = list(outs)
        self.calls: list[tuple[list[str], Mapping[str, str] | None]] = []

    def __call__(self, argv: Sequence[str], env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(argv), env))
        rc, out, err = self.outs.pop(0) if self.outs else (0, "", "")
        return subprocess.CompletedProcess(argv, rc, out, err)


def ok(obj: object) -> tuple[int, str, str]:
    return (0, json.dumps(obj), "")


PANES = {"id": "cli:pane:list", "result": {"type": "pane_list", "panes": [
    {"pane_id": "wW:p1", "workspace_id": "wW", "cwd": "/r/work0", "agent": "claude", "agent_status": "working"},
    {"pane_id": "wB:p1", "workspace_id": "wB", "cwd": "/r/work8", "agent_status": "unknown"},
]}}
WORKSPACES = {"id": "cli:workspace:list", "result": {"type": "workspace_list", "workspaces": [
    {"workspace_id": "wW", "label": "work0"}, {"workspace_id": "wB", "label": "work8"}]}}


class Herdr(unittest.TestCase):
    def test_panes_fills_missing_agent_with_none(self) -> None:
        got = herdr.panes(runner=Fake(ok(PANES)))
        self.assertEqual(got[1]["agent"], None)
        self.assertEqual(got[0]["agent"], "claude")

    def test_panes_hand_the_ports_shape_not_herdrs_json(self) -> None:
        # 口の外は herdr の JSON の形を知らない。ほかのフィールドは渡さず、会話の id の入れ子 {value: …} は字にする
        raw = {"pane_id": "w1:p1", "workspace_id": "w1", "cwd": "/a", "label": "直し", "agent": "claude", "agent_status": "idle",
               "agent_session": {"value": "s1"}, "focused": True, "tab_id": "w1:t1", "terminal_id": "term_1"}
        got = herdr.panes(runner=Fake(ok({"id": "x", "result": {"type": "pane_list", "panes": [raw, {"pane_id": "w2:p1"}]}})))
        self.assertEqual(got, [
            {"pane_id": "w1:p1", "workspace_id": "w1", "cwd": "/a", "label": "直し", "agent": "claude", "agent_status": "idle",
             "agent_session": "s1"},
            {"pane_id": "w2:p1", "workspace_id": None, "cwd": None, "label": None, "agent": None, "agent_status": None,
             "agent_session": None}])

    def test_agent_and_front_processes_hand_the_ports_shape(self) -> None:
        f = Fake(ok({"id": "x", "result": {"type": "agent_info", "agent": {"agent": "claude", "agent_status": "idle", "pane_id": "p"}}}))
        self.assertEqual(herdr.agent("p", runner=f), {"agent": "claude", "agent_status": "idle"})
        f = Fake(ok({"id": "x", "result": {"type": "pane_process_info", "process_info": {"foreground_processes": [
            {"pid": 21, "argv0": "claude", "argv": ["claude", "attach", "ab"], "cmdline": "claude attach ab"}, {"pid": 22}]}}}))
        self.assertEqual(herdr.front_processes(PaneId("p"), runner=f, read_argv=lambda pid: []),
                         [{"pid": 21, "argv": ["claude", "attach", "ab"]}, {"pid": 22, "argv": []}])

    def test_front_processes_read_the_argv_herdr_left_out(self) -> None:
        # 2026-11-11 に WSL の herdr 0.9.5 で読んだ形: 会話のツールの処理は argv も cmdline も無く、pid・name・cwd だけ（タスク番号 36ea2a）
        info = ok({"id": "x", "result": {"type": "pane_process_info", "process_info": {
            "pane_id": "p", "shell_pid": 10, "foreground_process_group_id": 21,
            "foreground_processes": [{"cwd": "/a", "name": "claude", "pid": 21}]}}})
        asked: list[int | str | None] = []
        def read(pid: int | str | None) -> list[str]:
            asked.append(pid)
            return ["claude", "attach", "3c558ee2"]
        self.assertEqual(herdr.front_processes(PaneId("p"), runner=Fake(info), read_argv=read), [{"pid": 21, "argv": ["claude", "attach", "3c558ee2"]}])
        self.assertEqual(herdr.foreground(PaneId("p"), runner=Fake(info), read_argv=read), ["claude attach 3c558ee2"])
        self.assertEqual(asked, [21, 21])
        # herdr が返した物はそのまま使い、読みに行かない（cmdline だけの物は空白で分ける）
        given = ok({"id": "x", "result": {"type": "pane_process_info", "process_info": {"foreground_processes": [
            {"pid": 31, "cmdline": "claude attach ab"}, {"pid": 32, "argv": ["bash"]}]}}})
        self.assertEqual(herdr.front_processes(PaneId("p"), runner=Fake(given), read_argv=read),
                         [{"pid": 31, "argv": ["claude", "attach", "ab"]}, {"pid": 32, "argv": ["bash"]}])
        self.assertEqual(asked, [21, 21])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "/proc の在る所（Linux）だけ")
    def test_proc_argv_reads_a_live_process_and_gives_up_safely(self) -> None:
        with subprocess.Popen(["sleep", "30"]) as child:
            try:
                self.assertEqual(herdr_argv.proc_argv(child.pid), ["sleep", "30"])
            finally:
                child.kill()
        self.assertEqual(herdr_argv.proc_argv(None), [])
        self.assertEqual(herdr_argv.proc_argv("x1"), [])
        # 読み手の処理が回数のうちに終わらなければ、止めて [] を返す（待たずに離れる）
        class Stuck:
            killed = False
            returncode: int | None = None
            def __init__(self, *a: object, **k: object) -> None:
                self.stdout = io.BytesIO()
            def poll(self) -> None:
                return None
            def kill(self) -> None:
                Stuck.killed = True
        waits: list[int] = []
        with unittest.mock.patch.object(subprocess, "Popen", Stuck):
            self.assertEqual(herdr_argv.proc_argv(os.getpid(), tries=3, pause=lambda: waits.append(1)), [])
        self.assertTrue(Stuck.killed)   # 止めて口を閉じ、待たない
        self.assertEqual(len(waits), 3)
        # 止まりかけの状態（D・Z・X）の処理は読みに行かない
        with unittest.mock.patch("builtins.open", unittest.mock.mock_open(read_data=b"9 (claude x) Z 1 2")), \
                unittest.mock.patch.object(subprocess, "Popen", side_effect=AssertionError("読んだ")):
            self.assertEqual(herdr_argv.proc_argv(9), [])

    def test_workspace_labels(self) -> None:
        self.assertEqual(herdr.workspace_labels(runner=Fake(ok(WORKSPACES))), {"wW": "work0", "wB": "work8"})

    def test_prompt_passes_text_as_one_argv_untouched(self) -> None:
        text = "a 'b' \"c\"\n2. $HOME `x`"
        f = Fake(ok({"id": "x", "result": {"type": "agent_prompted", "agent": {"agent_status": "working"}}}))
        self.assertEqual(herdr.prompt("wB:p1", text, wait=False, runner=f), "sent")
        argv = f.calls[0][0]
        self.assertEqual(argv[:4], ["herdr", "agent", "prompt", "wB:p1"])
        self.assertEqual(argv[4], text)
        self.assertNotIn("--wait", argv)

    def test_prompt_wait_returns_final_status(self) -> None:
        f = Fake(ok({"id": "x", "result": {"type": "agent_prompted", "agent": {"agent_status": "idle"}}}))
        self.assertEqual(herdr.prompt("wB:p1", "/attention:catchup 7", wait=True, runner=f), "idle")
        self.assertIn("--wait", f.calls[0][0])

    def test_prompt_stalled_is_a_status_not_an_error(self) -> None:
        err = json.dumps({"id": "x", "error": {"code": "agent_prompt_stalled", "message": "no working state"}})
        for out, stderr in ((err, ""), ("", err)):
            with self.subTest(stream="stdout" if out else "stderr"):
                self.assertEqual(herdr.prompt("p", "t", wait=True, runner=Fake((1, out, stderr))), "stalled")

    def test_other_errors_raise(self) -> None:
        err = json.dumps({"id": "x", "error": {"code": "pane_not_found", "message": "gone"}})
        with self.assertRaises(herdr.Error) as e:
            herdr.prompt("p", "t", wait=True, runner=Fake((1, err, "")))
        self.assertIn("pane_not_found", str(e.exception))

    def test_rename_pane_passes_the_name_as_one_argv(self) -> None:
        f = Fake(ok({"id": "cli:pane:rename", "result": {"type": "pane_info", "pane": {"pane_id": "w1:p1", "label": "直し p2"}}}))
        herdr.rename_pane(PaneId("w1:p1"), "直し p2", runner=f)
        self.assertEqual(f.calls[0][0], ["herdr", "pane", "rename", "w1:p1", "直し p2"])

    def test_rename_pane_error_raises(self) -> None:
        with self.assertRaises(herdr.Error):
            herdr.rename_pane(PaneId("w1:p1"), "x", runner=Fake((1, '{"error": {"code": "pane_not_found"}}', "")))

    def test_run_sends_command_line(self) -> None:
        f = Fake(ok({"id": "x", "result": {}}))
        herdr.run(PaneId("wB:p1"), "claude-x", runner=f)
        self.assertEqual(f.calls[0][0], ["herdr", "pane", "run", "wB:p1", "claude-x"])

    def test_write_commands_accept_empty_output(self) -> None:
        # 2026-10-14 にローカルの herdr 0.9.3 で見た実物: pane run と workspace close は、成功しても何も出さない
        f = Fake((0, "", ""), (0, "", ""))
        herdr.run(PaneId("wB:p1"), "claude-x", runner=f)
        herdr.close_workspace("wB", runner=f)
        # 閉じるのは渡した作業場（取り違えると別の作業場の会話が消える）
        self.assertEqual([c[0] for c in f.calls], [["herdr", "pane", "run", "wB:p1", "claude-x"],
                                                   ["herdr", "workspace", "close", "wB"]])

    NOT_FOUND = (1, json.dumps({"id": "x", "error": {"code": "agent_not_found", "message": "agent target p not found"}}), "")

    @staticmethod
    def procs(shell_in_front: bool) -> tuple[int, str, str]:
        # 2026-10-14 にローカルの herdr 0.9.3 で読んだ pane process-info の形。シェルが前に居れば前の組はシェルの pid
        return ok({"id": "x", "result": {"type": "pane_process_info", "process_info": {
            "pane_id": "p", "shell_pid": 10, "foreground_process_group_id": 10 if shell_in_front else 20,
            "foreground_processes": [{"pid": 10, "argv0": "bash"}] if shell_in_front else [{"pid": 21, "argv0": "claude"}]}}})

    IDLE = ok({"id": "x", "result": {"type": "agent_status", "agent": {"agent_status": "idle"}}})

    def test_wait_ready_waits_through_not_found_while_the_command_runs(self) -> None:
        # 起動した直後は herdr がまだ会話を見つけておらず、agent wait は待たずに agent_not_found を返す
        f = Fake(self.NOT_FOUND, self.procs(False), self.NOT_FOUND, self.procs(False), self.IDLE)
        self.assertEqual(herdr.wait_ready(PaneId("p"), runner=f, pause=lambda: None), "idle")
        self.assertEqual(f.calls[1][0], ["herdr", "pane", "process-info", "--pane", "p"])

    def test_wait_ready_also_waits_before_the_command_has_started(self) -> None:
        f = Fake(self.NOT_FOUND, self.procs(True), self.NOT_FOUND, self.procs(False), self.IDLE)
        self.assertEqual(herdr.wait_ready(PaneId("p"), runner=f, pause=lambda: None), "idle")

    def test_wait_ready_stops_when_the_command_ended_without_a_conversation(self) -> None:
        f = Fake(self.NOT_FOUND, self.procs(False), self.NOT_FOUND, self.procs(True))
        with self.assertRaises(herdr.Error) as e:
            herdr.wait_ready(PaneId("p"), runner=f, pause=lambda: None)
        self.assertIn("会話が始まらなかった", str(e.exception))

    def test_agent_reads_one_pane(self) -> None:
        f = Fake(ok({"id": "x", "result": {"type": "agent_info", "agent": {"agent": "claude", "agent_status": "idle"}}}))
        self.assertEqual(herdr.agent("wB:p1", runner=f)["agent"], "claude")
        self.assertEqual(f.calls[0][0], ["herdr", "agent", "get", "wB:p1"])

    def test_claude_integration_reads_the_claude_line_in_the_accounts_folder(self) -> None:
        # 2026-10-14 の herdr 0.9.3 の実物。CLAUDE_CONFIG_DIR に従って <cfg>/hooks/herdr-agent-state.sh を見る
        out = ("pi: not installed (/h/.pi/agent/extensions/herdr-agent-state.ts)\n"
               "claude: current (v10) (/h/.claude-w/hooks/herdr-agent-state.sh)\n"
               "codex: not installed (/h/.codex/herdr-agent-state.sh)\n")
        f = Fake((0, out, ""))
        self.assertEqual(herdr.claude_integration("/h/.claude-w", {"PATH": "/bin"}, runner=f), "current (v10)")
        argv, env = f.calls[0]
        self.assertEqual(argv, ["herdr", "integration", "status"])
        self.assertEqual(env, {"PATH": "/bin", "CLAUDE_CONFIG_DIR": "/h/.claude-w"})
        f = Fake((0, "claude: not installed (/h/.claude/hooks/herdr-agent-state.sh)\n", ""))
        self.assertEqual(herdr.claude_integration("/h/.claude", {}, runner=f), "not installed")
        with self.assertRaises(herdr.Error):
            herdr.claude_integration("/h/.claude", {}, runner=Fake((0, "pi: current\n", "")))

    def test_report_activity_hands_off_the_sidebar_token(self) -> None:
        seen: list[Sequence[str]] = []
        herdr.report_activity(PaneId("w1:p1"), "Read b.py", 3600000, spawn=seen.append)
        self.assertEqual(seen, [["herdr", "pane", "report-metadata", "w1:p1", "--source", "claude-activity",
                                 "--ttl-ms", "3600000", "--token", "act=Read b.py"]])

    def test_wait_ready_also_ends_on_a_confirmation_screen(self) -> None:
        # --until を付けない agent wait は idle・done・blocked のどれでも返る（herdr agent wait --help）
        f = Fake(ok({"id": "x", "result": {"type": "agent_waited", "agent": {"agent_status": "blocked"}}}))
        self.assertEqual(herdr.wait_ready(PaneId("wB:p1"), runner=f, pause=lambda: None), "blocked")
        self.assertEqual(f.calls[0][0], ["herdr", "agent", "wait", "wB:p1"])

    def test_wait_ready_ends_on_any_of_the_named_states(self) -> None:
        f = Fake(ok({"id": "x", "result": {"type": "agent_waited", "agent": {"agent_status": "working"}}}))
        self.assertEqual(herdr.wait_ready(PaneId("p"), runner=f, pause=lambda: None, until=("working", "idle")), "working")
        self.assertEqual(f.calls[0][0], ["herdr", "agent", "wait", "p", "--until", "working", "--until", "idle"])

    def test_methods_from_schema(self) -> None:
        schema = {"schemas": {"request": {"oneOf": [
            {"properties": {"method": {"const": "agent.prompt"}}},
            {"properties": {"method": {"const": "pane.run"}}}]}}}
        self.assertEqual(herdr.methods(runner=Fake(ok(schema))), {"agent.prompt", "pane.run"})


# 2026-10-15 に herdr 0.9.3 で読んだ実物の写し（パスとリポジトリの鍵だけを短くした。scroll と tab は中身を略した）
WT_CREATE: dict[str, typing.Any] = {"id": "cli:worktree:create", "result": {
    "root_pane": {"agent_status": "unknown", "cwd": "/h/.herdr/worktrees/repo/feat-a", "focused": False,
                  "foreground_cwd": "/h/.herdr/worktrees/repo/feat-a", "pane_id": "w1B:p1", "revision": 0, "scroll": {},
                  "tab_id": "w1B:t1", "terminal_id": "term_1", "workspace_id": "w1B"},
    "tab": {}, "type": "worktree_created",
    "workspace": {"active_tab_id": "w1B:t1", "agent_status": "unknown", "focused": False, "label": "repo/feat-a", "number": 20,
                  "pane_count": 1, "tab_count": 1, "workspace_id": "w1B",
                  "worktree": {"checkout_path": "/h/.herdr/worktrees/repo/feat-a", "is_linked_worktree": True,
                               "repo_key": "/s/repo/.git", "repo_name": "repo", "repo_root": "/s/repo"}},
    "worktree": {"branch": "feat-a", "is_bare": False, "is_detached": False, "is_linked_worktree": True, "is_prunable": False,
                 "label": "repo", "open_workspace_id": "w1B", "path": "/h/.herdr/worktrees/repo/feat-a"}}}
WT_OPEN: dict[str, typing.Any] = {"id": "cli:worktree:open", "result": {
    "already_open": False,
    "root_pane": {"agent_status": "unknown", "cwd": "/h/.herdr/worktrees/repo/feat-a", "pane_id": "w1F:p1", "workspace_id": "w1F"},
    "tab": {}, "type": "worktree_opened",
    "workspace": {"label": "repo/feat-a", "workspace_id": "w1F"},
    "worktree": {"branch": "feat-a", "is_bare": False, "is_detached": False, "is_linked_worktree": True, "is_prunable": False,
                 "label": "repo", "open_workspace_id": "w1F", "path": "/h/.herdr/worktrees/repo/feat-a"}}}
WT_LIST: dict[str, typing.Any] = {"id": "cli:worktree:list", "result": {
    "source": {"repo_key": "/s/repo/.git", "repo_name": "repo", "repo_root": "/s/repo", "source_checkout_path": "/s/repo",
               "source_workspace_id": "w1"},
    "type": "worktree_list",
    "worktrees": [
        {"branch": "main", "is_bare": False, "is_detached": False, "is_linked_worktree": False, "is_prunable": False,
         "label": "repo", "open_workspace_id": "w1", "path": "/s/repo"},
        {"branch": "feat-a", "is_bare": False, "is_detached": False, "is_linked_worktree": True, "is_prunable": False,
         "label": "repo", "path": "/h/.herdr/worktrees/repo/feat-a"}]}}
WT_REMOVE: dict[str, typing.Any] = {"id": "cli:worktree:remove", "result": {"forced": False, "path": "/h/.herdr/worktrees/repo/feat-a",
                                                     "type": "worktree_removed", "workspace_id": "w1F"}}
WT_DIRTY = (1, "", json.dumps({"error": {"code": "dirty_worktree_requires_force",
                                         "message": "fatal: '/h/.herdr/worktrees/repo/feat-a' contains modified or untracked files, "
                                                    "use --force to delete it"}, "id": "cli:worktree:remove"}))


class HerdrWorktree(unittest.TestCase):
    def test_list_reads_places_in_branch_words(self) -> None:
        f = Fake(ok(WT_LIST))
        self.assertEqual(herdr.worktrees("/s/repo", runner=f), [
            {"path": os.path.normpath("/s/repo"), "branch": "main", "linked": False, "workspace": "w1", "prunable": False},
            {"path": os.path.normpath("/h/.herdr/worktrees/repo/feat-a"), "branch": "feat-a", "linked": True, "workspace": None,
             "prunable": False}])
        self.assertEqual(f.calls[0][0], ["herdr", "worktree", "list", "--cwd", "/s/repo"])

    def test_paths_from_herdr_are_normalized_once_at_the_entry(self) -> None:
        # herdr は git と同じく `/` 区切りで返す。Windows では os.path.join のパスと字が食い違うので、入口で normpath にそろえる
        raw = "/h/.herdr/worktrees/repo/./feat-a/"
        got = {**WT_LIST, "result": {**WT_LIST["result"], "worktrees": [{**WT_LIST["result"]["worktrees"][1], "path": raw}]}}
        self.assertEqual(herdr.worktrees("/s/repo", runner=Fake(ok(got)))[0]["path"], os.path.normpath(raw))
        made = {**WT_CREATE, "result": {**WT_CREATE["result"], "worktree": {**WT_CREATE["result"]["worktree"], "path": raw}}}
        self.assertEqual(herdr.create_worktree("/s/repo", "feat-a", "origin/feat-a", "repo/feat-a", runner=Fake(ok(made)))["path"],
                         os.path.normpath(raw))
        gone = {**WT_REMOVE, "result": {**WT_REMOVE["result"], "path": raw}}
        self.assertEqual(herdr.remove_worktree("/s/repo", "/p", "repo/x", runner=Fake(ok(WT_OPEN), ok(gone)))["path"],
                         os.path.normpath(raw))

    def test_detached_checkout_has_no_branch(self) -> None:
        got = {**WT_LIST, "result": {**WT_LIST["result"], "worktrees": [
            {**WT_LIST["result"]["worktrees"][1], "branch": None, "is_detached": True}]}}
        self.assertIsNone(herdr.worktrees("/s/repo", runner=Fake(ok(got)))[0]["branch"])

    def test_create_passes_branch_base_label_without_focus_or_trust(self) -> None:
        f = Fake(ok(WT_CREATE))
        got = herdr.create_worktree("/s/repo", "feat-a", "origin/feat-a", "repo/feat-a", runner=f)
        # 場所のパスは入口で normpath にそろう（Windows では `\\` 区切りになる）
        self.assertEqual(got, {"path": os.path.normpath("/h/.herdr/worktrees/repo/feat-a"), "branch": "feat-a", "workspace_id": "w1B",
                               "pane_id": "w1B:p1"})
        self.assertEqual(f.calls[0][0], ["herdr", "worktree", "create", "--cwd", "/s/repo", "--branch", "feat-a",
                                         "--base", "origin/feat-a", "--label", "repo/feat-a", "--no-focus"])

    def test_open_names_the_source_and_the_path(self) -> None:
        # --path だけでは worktree_not_found になり、元の clone を --cwd で渡すと通った（2026-10-15 に 0.9.3 で見た）
        f = Fake(ok(WT_OPEN))
        got = herdr.open_worktree("/s/repo", "/h/.herdr/worktrees/repo/feat-a", "repo/feat-a", runner=f)
        self.assertEqual((got["workspace_id"], got["pane_id"]), ("w1F", "w1F:p1"))
        self.assertEqual(f.calls[0][0], ["herdr", "worktree", "open", "--cwd", "/s/repo", "--path",
                                         "/h/.herdr/worktrees/repo/feat-a", "--label", "repo/feat-a", "--no-focus"])

    def test_remove_opens_then_removes_by_workspace_without_force(self) -> None:
        f = Fake(ok(WT_OPEN), ok(WT_REMOVE))
        got = herdr.remove_worktree("/s/repo", "/h/.herdr/worktrees/repo/feat-a", "repo/feat-a", runner=f)
        self.assertEqual(got, {"path": os.path.normpath("/h/.herdr/worktrees/repo/feat-a"), "workspace_id": "w1F"})
        self.assertEqual(f.calls[1][0], ["herdr", "worktree", "remove", "--workspace", "w1F"])
        self.assertNotIn("--force", f.calls[1][0])

    def test_remove_of_a_dirty_place_raises_with_herdrs_code(self) -> None:
        with self.assertRaises(herdr.Error) as e:
            herdr.remove_worktree("/s/repo", "/p", "repo/x", runner=Fake(ok(WT_OPEN), WT_DIRTY))
        self.assertEqual(e.exception.detail, "dirty_worktree_requires_force")

    def test_a_failed_create_tells_the_reason_herdr_gave_beside_its_code(self) -> None:
        # 作業場を作れなかった訳（git の断りの文）を、code に添えて画面とログの detail に出す。字で比べる detail は code のまま
        # （形は 2026-11-28 に herdr 0.9.5 と git 2.43.0 で見た。my_notes のタスク e77306）
        clash = (1, json.dumps({"error": {"code": "worktree_create_failed", "message":
                                          "Preparing worktree (new branch 'work/ask-abcdef')\nfatal: cannot lock ref "
                                          "'refs/heads/work/ask-abcdef': 'refs/heads/work' exists; cannot create "
                                          "'refs/heads/work/ask-abcdef'"}, "id": "cli:worktree:create"}), "")
        with self.assertRaises(herdr.Error) as e:
            herdr.create_worktree("/s/repo", "work/ask-abcdef", "origin/main", "repo/x", runner=Fake(clash))
        self.assertEqual(e.exception.detail, "worktree_create_failed")
        self.assertIn("'refs/heads/work' exists", str(e.exception))
        self.assertNotIn("\n", str(e.exception))   # ログの detail は 1 行

    def test_workspace_close_now_answers_ok(self) -> None:
        # 2026-10-15 の 0.9.3 では workspace close は {"result": {"type": "ok"}} を返した（10-14 は何も出さなかった）
        f = Fake(ok({"id": "cli:workspace:close", "result": {"type": "ok"}}))
        herdr.close_workspace("w1D", runner=f)
        self.assertEqual(f.calls[0][0], ["herdr", "workspace", "close", "w1D"])


class Git(unittest.TestCase):
    def test_branch_and_detached(self) -> None:
        self.assertEqual(gitx.branch("/r", runner=Fake((0, "feat/7\n", ""))), "feat/7")
        self.assertIsNone(gitx.branch("/r", runner=Fake((0, "\n", ""))))
        self.assertIsNone(gitx.branch("/r", runner=Fake((128, "", "not a git repository"))))

    def test_is_clean_reads_porcelain_status(self) -> None:
        self.assertTrue(gitx.is_clean("/r", runner=Fake((0, "", ""))))
        self.assertFalse(gitx.is_clean("/r", runner=Fake((0, " M a.py\n", ""))))
        self.assertFalse(gitx.is_clean("/r", runner=Fake((0, "?? new.py\n", ""))))
        self.assertFalse(gitx.is_clean("/r", runner=Fake((128, "", "not a git repository"))))

    def test_origin_repo_forms(self) -> None:
        for url in ("git@github.com:o/r.git", "https://github.com/o/r", "https://github.com/o/r.git",
                    "ssh://git@github.com/o/r.git", "git@github.com-alias:o/r.git", "/tmp/o/r.git", "C:\\tmp\\o\\r.git"):
            with self.subTest(url=url):
                self.assertEqual(gitx.origin_repo("/r", runner=Fake((0, url + "\n", ""))), "o/r")
        self.assertIsNone(gitx.origin_repo("/r", runner=Fake((2, "", "no remote"))))


class AskBranch(unittest.TestCase):
    """タスクの部署の既定のブランチ名が、在るブランチと ref の名前でぶつからない物を選ぶ（my_notes のタスク e77306）。"""

    def test_a_branch_named_like_a_folder_of_the_default_moves_it_to_the_next_name(self) -> None:
        self.assertEqual(gitx.ask_branch("abcdef", {"main"}), "work/ask-abcdef")
        self.assertEqual(gitx.ask_branch("abcdef", {"main", "work/ask-abcdef"}), "work/ask-abcdef")   # 同じ名前は開き直す
        for names in ({"main", "work"}, {"Work"}, {"work/ask-abcdef/x"}):
            with self.subTest(names=names):
                self.assertEqual(gitx.ask_branch("abcdef", names), "work-ask-abcdef")
        self.assertEqual(gitx.ask_branch("abcdef", {"work", "work-ask-abcdef/x"}), "work/ask-abcdef")   # どれもぶつかれば最初の物
        self.assertEqual(gitx.clash({"main", "work"}, "work/ask-abcdef"), "work")
        self.assertIsNone(gitx.clash({"worker"}, "work/ask-abcdef"))

    def test_branch_names_reads_local_and_remote_tracking_branches(self) -> None:
        out = "refs/heads/main\nrefs/heads/feat/1\nrefs/remotes/origin/HEAD\nrefs/remotes/origin/work\n"
        self.assertEqual(gitx.branch_names("/r", runner=Fake((0, out, ""))), {"main", "feat/1", "work"})
        self.assertEqual(gitx.branch_names("/r", runner=Fake((128, "", "not a git repository"))), set())


class Gh(unittest.TestCase):
    def test_env_for_user_puts_that_accounts_token_in_a_copy(self) -> None:
        base = {"PATH": "/bin", "GH_TOKEN": "personal"}
        f = Fake((0, "work-token\n", ""))
        env = ghx.env_for("me-at-work", base, runner=f)
        self.assertEqual(f.calls[0][0], ["gh", "auth", "token", "--user", "me-at-work"])
        self.assertEqual(env["GH_TOKEN"], "work-token")
        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(base["GH_TOKEN"], "personal")

    def test_env_for_unknown_user_raises(self) -> None:
        with self.assertRaises(ghx.GhError) as e:
            ghx.env_for("nobody", {}, runner=Fake((1, "", "no account found for nobody")))
        self.assertIn("nobody", str(e.exception))

    def test_pr_info_reads_one_pr_in_the_shape_whose_turn_gives(self) -> None:
        f = Fake(ok({"number": 7, "title": "直す", "headRefName": "feat/7", "url": "u7", "state": "OPEN", "isCrossRepository": True}))
        got = ghx.pr_info("o/r", 7, runner=f, env={"GH_TOKEN": "t"})
        self.assertEqual(got, {"number": 7, "title": "直す", "head": "feat/7", "url": "u7", "state": "OPEN", "fork": True})
        self.assertEqual(f.calls[0][0], ["gh", "pr", "view", "7", "--repo", "o/r", "--json",
                                         "number,title,headRefName,url,state,isCrossRepository"])
        self.assertEqual(f.calls[0][1], {"GH_TOKEN": "t"})

    def test_pr_info_unreadable_raises(self) -> None:
        with self.assertRaises(ghx.GhError) as e:
            ghx.pr_info("o/r", 99999, runner=Fake((1, "", "no pull requests found")))
        self.assertIn("#99999", str(e.exception))

    def test_pr_for_branch_prefers_the_open_pr_of_this_repo(self) -> None:
        # 2026-10-15 に gh 2.102.0 で読んだ gh pr list --json の形（fork の PR は isCrossRepository が true）
        listed = [{"number": 9, "state": "OPEN", "headRefOid": "f" * 40, "isCrossRepository": True},
                  {"number": 8, "state": "MERGED", "headRefOid": "b" * 40, "isCrossRepository": False},
                  {"number": 7, "state": "OPEN", "headRefOid": "a" * 40, "isCrossRepository": False,
                   "baseRefName": "main", "url": "https://github.com/o/r/pull/7"}]
        f = Fake(ok(listed))
        self.assertEqual(ghx.pr_for_branch("o/r", "feat/7", runner=f, env={"GH_TOKEN": "t"}),
                         {"number": 7, "state": "OPEN", "head_sha": "a" * 40, "base": "main",
                          "url": "https://github.com/o/r/pull/7"})
        self.assertEqual(f.calls[0][0][:7], ["gh", "pr", "list", "--repo", "o/r", "--head", "feat/7"])
        self.assertEqual(f.calls[0][1], {"GH_TOKEN": "t"})
        self.assertEqual(given(ghx.pr_for_branch("o/r", "x", runner=Fake(ok(listed[:2]))))["number"], 8)
        self.assertIsNone(ghx.pr_for_branch("o/r", "x", runner=Fake(ok([]))))
        f = Fake(ok([]))
        ghx.pr_for_branch("o/r", "x", runner=f, base="main")
        self.assertEqual(f.calls[0][0][7:13], ["--state", "all", "--limit", "20", "--base", "main"])
        with self.assertRaises(ghx.GhError):
            ghx.pr_for_branch("o/r", "x", runner=Fake((1, "", "HTTP 502")))

    def test_issue_branches_reads_the_linked_branches_as_json(self) -> None:
        def answer(*names: str | None) -> str:
            nodes = [{"ref": {"name": n} if n else None} for n in names]
            return json.dumps({"data": {"repository": {"issue": {"linkedBranches": {"nodes": nodes}}}}})
        f = Fake((0, answer("12-fix-login", None, "more"), ""))   # 消えたブランチ（ref が null）は並べない
        self.assertEqual(ghx.issue_branches("o/r", 12, runner=f), ["12-fix-login", "more"])
        argv = f.calls[0][0]
        self.assertEqual(argv[:3], ["gh", "api", "graphql"])
        self.assertIn("owner=o", argv)
        self.assertIn("name=r", argv)
        self.assertIn("number=12", argv)
        self.assertEqual(ghx.issue_branches("o/r", 12, runner=Fake((0, answer(), ""))), [])
        for broken in ("", "BRANCH  URL\nx  u\n", json.dumps({"data": {"repository": {"issue": None}}})):
            with self.assertRaises(ghx.GhError):   # 人向けの表や、issue の無い答えを空として読まない
                ghx.issue_branches("o/r", 12, runner=Fake((0, broken, "")))

    def test_pr_activity_passes_the_owner_and_the_name_as_strings(self) -> None:
        # -F は値の形を読む（2048 は数、true は真偽）ので、GraphQL の String! に渡す owner・name は -f で渡す
        f = Fake((0, json.dumps({"data": {"repository": {"pullRequest": {}}}}), ""))
        ghx.pr_activity("someone/2048", 5, "me", runner=f)
        argv = f.calls[0][0]
        self.assertEqual(argv[:3], ["gh", "api", "graphql"])
        self.assertEqual(argv[argv.index("owner=someone") - 1], "-f")
        self.assertEqual(argv[argv.index("name=2048") - 1], "-f")
        self.assertEqual(argv[argv.index("number=5") - 1], "-F")

    def test_issue_develop_makes_the_branch_from_the_base_with_the_given_env(self) -> None:
        f = Fake((0, "github.com/o/r/tree/12-fix-login\n", ""))
        ghx.issue_develop("o/r", 12, "main", runner=f, env={"GH_TOKEN": "t"})
        self.assertEqual(f.calls[0], (["gh", "issue", "develop", "12", "--repo", "o/r", "--base", "main"], {"GH_TOKEN": "t"}))
        with self.assertRaises(ghx.GhError):
            ghx.issue_develop("o/r", 12, "main", runner=Fake((1, "", "not permitted")))

    def test_issue_info_keeps_only_closing_prs_of_this_repo(self) -> None:
        # 2026-10-15 に gh 2.102.0 で cli/cli の issue を読んだ closedByPullRequestsReferences の形

        def ref(n: int, owner: str, name: str) -> dict[str, object]:
            return {"id": "PR_x", "number": n, "url": f"u{n}",
                    "repository": {"id": "R", "name": name, "owner": {"id": "O", "login": owner}}}
        f = Fake(ok({"number": 12, "title": "直す", "url": "i12", "state": "OPEN",
                     "closedByPullRequestsReferences": [ref(3, "o", "r"), ref(4, "x", "r")]}))
        self.assertEqual(ghx.issue_info("o/r", 12, runner=f),
                         {"number": 12, "title": "直す", "url": "i12", "state": "OPEN", "prs": [3]})

    def test_can_read(self) -> None:
        self.assertTrue(ghx.can_read("o/r", runner=Fake((0, '{"name": "r"}', ""))))
        self.assertFalse(ghx.can_read("o/r", runner=Fake((1, "", "Could not resolve to a Repository"))))

        def no_gh(argv: Sequence[str], env: Mapping[str, str] | None = None) -> typing.NoReturn:
            raise FileNotFoundError("gh")
        self.assertFalse(ghx.can_read("o/r", runner=no_gh))


class GitWorktree(unittest.TestCase):
    """fetch・fast-forward・ローカルのブランチを消す、を本物の git で。"""

    def setUp(self) -> None:
        from .gitworld import git, make_world
        self.git = git
        self.src, root = make_world()
        self.path = os.path.join(root, "feat-1")
        git("-C", self.src, "worktree", "add", "-q", "-b", "feat/1", self.path, "origin/feat/1")

    def test_fetch_of_a_branch_missing_on_origin_raises(self) -> None:
        with self.assertRaises(gitx.GitError):
            gitx.fetch(self.src, "nowhere")

    def test_fast_forward_moves_only_when_behind(self) -> None:
        from .gitworld import advance
        self.assertEqual(gitx.fast_forward(self.path, "feat/1"), "current")
        theirs = advance(self.src, "feat/1")
        self.assertEqual(gitx.fast_forward(self.path, "feat/1"), "updated")
        self.assertEqual(gitx.head_sha(self.path), theirs)
        self.git("-C", self.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "mine")
        mine = gitx.head_sha(self.path)
        advance(self.src, "feat/1")
        self.assertEqual(gitx.fast_forward(self.path, "feat/1"), "local_only")
        self.assertEqual(gitx.head_sha(self.path), mine)

    def test_reset_keep_follows_a_force_push_but_keeps_uncommitted_changes(self) -> None:
        old = gitx.head_sha(self.path)
        rewritten = self.git("-C", self.src, "-c", "user.name=o", "-c", "user.email=o@o", "commit-tree", f"{old}^{{tree}}",
                             "-m", "rewritten")
        self.git("-C", self.src, "push", "-q", "--force", "origin", f"{rewritten}:refs/heads/feat/1")
        gitx.fetch(self.src, "feat/1")
        self.assertEqual(gitx.fast_forward(self.path, "feat/1"), "local_only")
        gitx.reset_keep(self.path, "feat/1")
        self.assertEqual(gitx.head_sha(self.path), rewritten)

    def test_is_main_worktree(self) -> None:
        self.assertTrue(gitx.is_main_worktree(self.src))
        self.assertFalse(gitx.is_main_worktree(self.path))
        self.assertIsNone(gitx.is_main_worktree(scratch()))

    def test_delete_branch_only_when_the_tip_is_the_expected_one(self) -> None:
        sha = gitx.head_sha(self.path)
        with self.assertRaises(gitx.GitError):   # どこかの worktree が開いているブランチは git が断る
            gitx.delete_branch(self.src, "feat/1", given(sha))
        self.git("-C", self.src, "worktree", "remove", self.path)
        self.assertEqual(gitx.delete_branch(self.src, "feat/1", "b" * 40), "moved")
        self.assertEqual(gitx.delete_branch(self.src, "feat/1", given(sha)), "deleted")
        self.assertEqual(gitx.delete_branch(self.src, "feat/1", given(sha)), "absent")


class GitIgnored(unittest.TestCase):
    def test_ignored_files_lists_files_and_skips_whole_ignored_folders(self) -> None:
        from .gitworld import make_world
        src, _ = make_world()
        (pathlib.Path(src) / "node_modules" / "x").mkdir(parents=True)
        (pathlib.Path(src) / "node_modules" / "x" / "a.js").write_text("")
        (pathlib.Path(src) / ".gitignore").write_text("frontend/.env.local\nnode_modules/\n")
        self.assertEqual(gitx.ignored_files(src), ["frontend/.env.local"])


class Claude(unittest.TestCase):
    LISTED = [{"pid": 1, "cwd": "/r/work0", "kind": "interactive", "sessionId": "s1", "name": "n", "status": "idle"}]

    def test_sessions_sets_config_dir_expanded(self) -> None:
        f = Fake(ok(self.LISTED))
        self.assertEqual(claudex.sessions("~/acct", runner=f), self.LISTED)
        argv, env = f.calls[0]
        self.assertEqual(argv, ["claude", "agents", "--json"])
        self.assertEqual(given(env)["CLAUDE_CONFIG_DIR"], os.path.expanduser("~/acct"))

    def test_sessions_without_config_dir_keeps_the_users_own_setting(self) -> None:
        # アカウントを切り替えない人: 設定に config_dir を書かない。その人の CLAUDE_CONFIG_DIR（有れば）をそのまま使う
        f = Fake(ok([]))
        claudex.sessions(None, runner=f, base_env={"CLAUDE_CONFIG_DIR": "/x", "PATH": "/bin"})
        self.assertEqual(given(f.calls[0][1])["CLAUDE_CONFIG_DIR"], "/x")
        f = Fake(ok([]))
        claudex.sessions(None, runner=f, base_env={"PATH": "/bin"})
        self.assertNotIn("CLAUDE_CONFIG_DIR", given(f.calls[0][1]))

    def test_trust_file_follows_where_claude_code_keeps_its_global_config(self) -> None:
        # 2026-10-14 にローカルの 4 アカウントで見た実物: CLAUDE_CONFIG_DIR を入れて起動するアカウントは <そのフォルダ>/.claude.json、
        # 入れずに起動するアカウントは ~/.claude.json に、信頼したフォルダを記録している
        self.assertEqual(claudex_trust.trust_file("/c/p2", {"HOME": "/h"}), os.path.join("/c/p2", ".claude.json"))
        self.assertEqual(claudex_trust.trust_file(None, {"HOME": "/h", "CLAUDE_CONFIG_DIR": "/x"}), os.path.join("/x", ".claude.json"))
        self.assertEqual(claudex_trust.trust_file(None, {"HOME": "/h"}), os.path.join("/h", ".claude.json"))

    def trust_world(self, projects: dict[str, dict[str, object]]) -> str:
        d = scratch()
        f = os.path.join(d, ".claude.json")
        with open(f, "w") as fh:
            json.dump({"numStartups": 3, "projects": projects}, fh)
        os.chmod(f, 0o600)
        return f

    def test_clone_inherits_trust_from_a_trusted_source(self) -> None:
        f = self.trust_world({"/src/r": {"hasTrustDialogAccepted": True, "allowedTools": []},
                              "/src/r-pr-7": {"lastCost": 1}})
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7"), "inherited")
        got = json.load(open(f))
        self.assertEqual(got["projects"]["/src/r-pr-7"], {"lastCost": 1, "hasTrustDialogAccepted": True})
        self.assertEqual(got["numStartups"], 3)
        if os.name != "nt":  # Windows のファイルには POSIX の権限のビットが無い（読み取り専用かどうかだけ）
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)

    def test_untrusted_source_writes_nothing(self) -> None:
        f = self.trust_world({"/src/r": {"hasTrustDialogAccepted": False}})
        before = open(f).read()
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7"), "source_untrusted")
        self.assertEqual(open(f).read(), before)

    def test_source_trusted_only_by_another_account_is_carried_over(self) -> None:
        # 持ち主がどれかのアカウントで信頼した元の clone は、このアカウントにも元と作業場の両方の印を付ける
        f = self.trust_world({"/src/r-pr-7": {"lastCost": 1}})
        other = self.trust_world({"/src/r": {"hasTrustDialogAccepted": True}})
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7", [other]), "inherited")
        got = json.load(open(f))["projects"]
        # 鍵の区切りは、在った鍵（/src/r-pr-7）に揃う（Windows では realpath がドライブを付けるので D:/src/r）
        self.assertTrue(got[claudex_trust.key_like("/src/r-pr-7", os.path.realpath("/src/r"))]["hasTrustDialogAccepted"])
        self.assertEqual(got["/src/r-pr-7"], {"lastCost": 1, "hasTrustDialogAccepted": True})

    def test_source_trusted_by_no_account_writes_nothing(self) -> None:
        f = self.trust_world({"/src/r": {"hasTrustDialogAccepted": False}})
        other = self.trust_world({"/src/x": {"hasTrustDialogAccepted": True}})
        before = open(f).read()
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7", [other, os.path.join(scratch(), "none")]),
                         "source_untrusted")
        self.assertEqual(open(f).read(), before)

    def test_already_trusted_clone_still_gets_the_source_mark_from_another_account(self) -> None:
        f = self.trust_world({"/src/r-pr-7": {"hasTrustDialogAccepted": True}})
        other = self.trust_world({"/src/r": {"hasTrustDialogAccepted": True}})
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7", [other]), "inherited")
        self.assertTrue(claudex_trust.is_trusted(f, "/src/r"))

    def test_already_trusted_clone_writes_nothing(self) -> None:
        f = self.trust_world({"/src/r": {"hasTrustDialogAccepted": True},
                              "/src/r-pr-7": {"hasTrustDialogAccepted": True}})
        # 時刻は粗い刻みで付くので、書き直しを見逃さないよう中身の字で比べる（隣の test_untrusted_source_writes_nothing と同じ）
        before = open(f).read()
        self.assertEqual(claudex_trust.inherit_trust(f, "/src/r", "/src/r-pr-7"), "already")
        self.assertEqual(open(f).read(), before)

    @unittest.skipIf(os.name == "nt", "記号のリンクは Windows の外で作る")
    def test_trust_is_found_through_a_different_spelling_of_the_same_folder(self) -> None:
        # Claude Code は信頼をフォルダの字で書く。macOS の /tmp と /private/tmp（記号のリンク）、Windows の C:/… と C:\\… のように、
        # dispatch の持つ字と違うことがある。同じフォルダを指していれば信頼済みと見る
        real = os.path.join(os.path.realpath(scratch()), "r")   # 隣に作る real + "-w" も、消える一時のフォルダの中に置く
        os.makedirs(real)
        link = os.path.join(scratch(), "via-link")
        os.symlink(real, link)
        f = self.trust_world({link: {"hasTrustDialogAccepted": True}})
        self.assertTrue(claudex_trust.is_trusted(f, real))
        # 部署の作業場の印は、記号のリンクを解いた形で書く（Claude Code は解いた形で引く。/tmp/… の鍵は効かなかった）
        os.makedirs(real + "-w")
        os.symlink(real + "-w", link + "-w")
        self.assertEqual(claudex_trust.inherit_trust(f, link, link + "-w"), "inherited")
        self.assertIn(real + "-w", json.load(open(f))["projects"])

    def test_new_key_follows_the_separator_claude_code_wrote(self) -> None:
        self.assertEqual(claudex_trust.key_like("C:/Users/dev/demo", "C:\\Users\\dev\\demo-w"), "C:/Users/dev/demo-w")
        self.assertEqual(claudex_trust.key_like("/src/r", "/src/r-w"), "/src/r-w")

    def test_missing_or_broken_file_writes_nothing(self) -> None:
        d = scratch()
        self.assertEqual(claudex_trust.inherit_trust(os.path.join(d, ".claude.json"), "/s", "/p"), "no_file")
        broken = os.path.join(d, "b.json")
        open(broken, "w").write("{not json")
        self.assertEqual(claudex_trust.inherit_trust(broken, "/s", "/p"), "no_file")
        self.assertEqual(open(broken).read(), "{not json")

    @staticmethod
    def plugins(entries: Sequence[tuple[str, str, str, bool | str]]) -> str:
        """entries: [(キー, scope, plugin.json の名前, catchup を持つか)]。アカウントの設定のフォルダを返す。
        持つかは True（コマンドの commands/catchup.md）か "skill"（スキルの skills/catchup/SKILL.md）。"""
        d = pathlib.Path(scratch())
        record: dict[str, list[dict[str, str]]] = {}
        for key, scope, name, has in entries:
            path = d / "plugins" / "cache" / key / "1.0.0"
            (path / ".claude-plugin").mkdir(parents=True)
            (path / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name}))
            if has == "skill":
                (path / "skills" / "catchup").mkdir(parents=True)
                (path / "skills" / "catchup" / "SKILL.md").write_text("---\n---\n")
            elif has:
                (path / "commands").mkdir()
                (path / "commands" / "catchup.md").write_text("---\n---\n")
            record.setdefault(key, []).append({"scope": scope, "installPath": str(path)})
        (d / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": record}))
        return str(d)

    def test_catchup_command_is_named_after_the_plugin_that_ships_it(self) -> None:
        d = self.plugins([("attention@m", "user", "attention", True), ("works@m", "user", "works", False)])
        self.assertEqual(claudex.catchup_commands(d), ["/attention:catchup"])
        # 名前は記録の鍵（<名前>@<マーケットプレイス>）でなく plugin.json の name から取る
        d = self.plugins([("attention@m", "user", "notice", True)])
        self.assertEqual(claudex.catchup_commands(d), ["/notice:catchup"])

    def test_catchup_shipped_as_a_skill_is_found(self) -> None:
        # attention は 2026-10-18 に /catchup を commands/ から skills/ へ移した。呼び名は同じ /attention:catchup
        d = self.plugins([("attention@m", "user", "attention", "skill"), ("works@m", "user", "works", False)])
        self.assertEqual(claudex.catchup_commands(d), ["/attention:catchup"])

    def test_catchup_command_follows_a_renamed_plugin(self) -> None:
        # 名を替えたプラグインは、記録の鍵が古い名のまま残り、plugin.json の名前だけが新しい名になる
        self.assertEqual(claudex.catchup_commands(self.plugins([("attention@m", "user", "watch", True)])), ["/watch:catchup"])

    def test_catchup_command_expands_home(self) -> None:
        d = self.plugins([("attention@m", "user", "attention", True)])
        home, rest = os.path.split(d)
        # ~ を広げる元は、Windows では USERPROFILE、ほかでは HOME
        with unittest.mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            self.assertEqual(claudex.catchup_commands(f"~/{rest}"), ["/attention:catchup"])

    def test_project_scoped_plugins_do_not_count(self) -> None:
        # project の入れ方は、その projectPath の中で起動した会話にしか効かない
        self.assertEqual(claudex.catchup_commands(self.plugins([("attention@m", "project", "attention", True)])), [])

    def test_no_plugins_record_means_no_command(self) -> None:
        self.assertEqual(claudex.catchup_commands(scratch()), [])

    def test_non_json_is_an_error(self) -> None:
        with self.assertRaises(claudex.Error):
            claudex.sessions(None, runner=Fake((0, "Failed to authenticate", "")))


if __name__ == "__main__":
    unittest.main()


class ClaudeName(unittest.TestCase):
    def test_missing_flags_are_read_from_help(self) -> None:
        f = Fake((0, "  --bg, --background   Start in the background\n  -n, --name <name>\n", ""))
        self.assertEqual(claudex.missing_flags(runner=f), ["--settings"])
        self.assertEqual(f.calls[0][0], ["claude", "--help"])
        self.assertEqual(claudex.missing_flags(runner=Fake((1, "--name --bg --settings", ""))), list(claudex.TASK_FLAGS))

    def test_all_flags_are_missing_when_claude_cannot_start(self) -> None:
        def missing(argv: Sequence[str], env: Mapping[str, str] | None = None) -> typing.NoReturn:
            raise FileNotFoundError(argv[0])
        self.assertEqual(claudex.missing_flags(runner=missing), list(claudex.TASK_FLAGS))

    def test_sessions_with_done_ones_add_all(self) -> None:
        f = Fake((0, "[]", ""))
        claudex.sessions("/c1", runner=f, base_env={}, include_done=True)
        self.assertEqual(f.calls[0][0], ["claude", "agents", "--json", "--all"])
        self.assertEqual(given(f.calls[0][1])["CLAUDE_CONFIG_DIR"], "/c1")

    def test_remove_session_runs_rm_in_the_account_folder_and_says_why_it_kept(self) -> None:
        f = Fake((1, "kept 82fbd328 — its worktree is still at x\n", ""))
        self.assertEqual(claudex.remove_session("/c1", JobId("82fbd328"), runner=f, base_env={}),
                         (False, "kept 82fbd328 — its worktree is still at x"))
        self.assertEqual(f.calls[0][0], ["claude", "rm", "82fbd328"])
        self.assertEqual(given(f.calls[0][1])["CLAUDE_CONFIG_DIR"], "/c1")
        self.assertTrue(claudex.remove_session(None, JobId("x"), runner=Fake((0, "removed x", "")), base_env={})[0])
        # その id の会話が無ければ、消す物がもう無いので消えたとみなす（2026-10-20 の claude-plugins の --retire）
        self.assertEqual(claudex.remove_session(None, JobId("6f9684a7"), runner=Fake((1, "", "No job matching '6f9684a7'\n")), base_env={}),
                         (True, "No job matching '6f9684a7'"))

    def test_job_tmp_is_under_the_account_folder_by_the_short_id(self) -> None:
        self.assertEqual(claudex.job_tmp("/c/p1", JobId("35f0e1c2")), os.path.join("/c/p1", "jobs", "35f0e1c2", "tmp"))
        self.assertEqual(claudex.job_tmp(None, SessionId("35f0e1c2-aaaa-bbbb"), {"HOME": "/h"}), os.path.join("/h", ".claude", "jobs", "35f0e1c2", "tmp"))
        self.assertEqual(claudex.job_tmp(None, JobId("35f0e1c2"), {"HOME": "/h", "CLAUDE_CONFIG_DIR": "/x"}), os.path.join("/x", "jobs", "35f0e1c2", "tmp"))

    def test_caller_is_the_account_whose_listing_has_the_session(self) -> None:
        listed: dict[str, list[Session]] = {"a1": [{"sessionId": SessionId("s1"), "name": "x"}], "a2": [{"sessionId": SessionId("s2"), "name": "窓口"}]}
        self.assertEqual(claudex.caller(listed, SessionId("s2")), ("a2", "窓口"))
        self.assertEqual(claudex.caller(listed, SessionId("s9")), (None, None))
        self.assertEqual(claudex.caller(listed, None), (None, None))

    def test_caller_takes_the_current_process_when_a_resumed_session_is_listed_twice(self) -> None:
        # 一時停止したまま --resume で開き直すと、同じ sessionId で古い処理（古い名前）と今の処理が並ぶ（2026-10-16 に 2.1.301 で見た）
        old: Session = {"pid": 19749, "startedAt": 100, "sessionId": SessionId("s1"), "name": "desk"}
        new: Session = {"pid": 35433, "startedAt": 200, "sessionId": SessionId("s1"), "name": "窓口"}
        self.assertEqual(claudex.caller({"a1": [old, new]}, SessionId("s1")), ("a1", "窓口"))
        self.assertEqual(claudex.caller({"a1": [new, old]}, SessionId("s1")), ("a1", "窓口"))
        # 親をたどって当たる処理があれば、そちらを取る
        self.assertEqual(claudex.caller({"a1": [new, old]}, SessionId("s1"), [500, 19749, 1]), ("a1", "desk"))

    def test_ancestors_walks_the_parents_from_the_pid(self) -> None:
        f = Fake((0, "  1     0\n 10     1\n 20    10\n 30    20\n 99     1\n", ""))
        self.assertEqual(claudex_proc.ancestors(runner=f, pid=30), [30, 20, 10, 1])
        self.assertEqual(f.calls[0][0], ["ps", "-A", "-o", "pid=,ppid="])
        self.assertEqual(claudex_proc.ancestors(runner=Fake((1, "", "no ps")), pid=30), [30])

        def missing(argv: Sequence[str], env: Mapping[str, str] | None = None) -> typing.NoReturn:
            raise OSError("ps が無い")
        self.assertEqual(claudex_proc.ancestors(runner=missing, pid=30), [])
