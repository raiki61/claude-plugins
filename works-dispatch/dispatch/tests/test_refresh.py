"""古い版のプラグインで動いている会話を、ターンの終わりの手の空いた時に新しい版へ替える（refresh_hook.py と nodes/refresh.py）。"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import subprocess
import sys
import typing
import unittest
from unittest import mock

from taskcore.ids import PaneId, SessionId
from deptattrs import Attrs
from . import DISPATCH
from . import fakegit
from .wake_cases import Window, dead_pid
import claudex_hook
import claudex_proc
import refresh_hook
import wakenames
from kit import winproc
from nodes import keys, provision, refresh, role
from . import scratch
from .typed import pane

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from porttypes import Pane

T0 = 1_792_200_000.0   # 会話の処理が起きた時刻


def typer(w: Window, typed: list[str]) -> Callable[[str], object]:
    """refresh_hook と同じ打つ口（keys.type_command）。控えは typed に足す。"""
    return lambda text: keys.type_command(PaneId("p1"), w, text, typed.append)


def iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class Node(unittest.TestCase):
    def test_installed_file_is_beside_the_cache_the_plugin_was_read_from(self) -> None:
        root = os.path.join("/c", "plugins", "cache", "m", "works-dispatch", "0.34.0")
        self.assertEqual(refresh.installed_file(root), os.path.normpath(os.path.join("/c", "plugins", "installed_plugins.json")))
        self.assertIsNone(refresh.installed_file("/src/claude-plugins/works-dispatch"))   # リポジトリの checkout から読んだ物

    def test_newest_update_counts_user_plugins_and_projects_containing_the_place(self) -> None:
        d = scratch()
        path = os.path.join(d, "installed_plugins.json")
        here = os.path.join(d, "repo", "sub")
        os.makedirs(here)
        pathlib.Path(path).write_text(json.dumps({"plugins": {
            "a@m": [{"scope": "user", "lastUpdated": iso(T0 - 10)}],
            "b@m": [{"scope": "project", "projectPath": os.path.join(d, "repo"), "lastUpdated": iso(T0 + 5)},
                    {"scope": "project", "projectPath": os.path.join(d, "other"), "lastUpdated": iso(T0 + 99)}],
        }}), encoding="utf-8")
        self.assertEqual(refresh.newest_update(path, here), T0 + 5)   # ほかのプロジェクトの物は数えない
        self.assertIsNone(refresh.newest_update(os.path.join(d, "none.json"), here))

    def test_stale_only_when_something_was_updated_after_the_last_load(self) -> None:
        self.assertTrue(refresh.stale(T0 + 1, T0))
        self.assertFalse(refresh.stale(T0 - 1, T0))              # 起きた後に更新が無い
        self.assertFalse(refresh.stale(T0 + 1, T0, T0 + 2))      # 更新の後に打った
        self.assertTrue(refresh.stale(T0 + 3, T0, T0 + 2))       # 打った後にまた更新された
        self.assertFalse(refresh.stale(None, T0))
        self.assertFalse(refresh.stale(T0 + 1, None))            # 起きた時刻が分からなければ打たない

    def test_the_mark_belongs_to_one_process(self) -> None:
        self.assertEqual(refresh.reloaded_at(refresh.mark_value(42, T0), 42), int(T0))
        self.assertIsNone(refresh.reloaded_at(refresh.mark_value(41, T0), 42))   # 起動し直す前の会話の控え
        self.assertIsNone(refresh.reloaded_at(None, 42))

    def test_types_only_when_free_and_the_box_is_empty(self) -> None:
        w = Window("/x", status="idle")
        typed: list[str] = []
        self.assertEqual(refresh.reload_when_free(PaneId("p1"), w, lambda: None, typer(w, typed)), "sent")
        self.assertEqual(w.writes, [refresh.RELOAD])
        self.assertEqual(typed, [refresh.RELOAD])   # 打つ前に打った字を控える
        for window, status in ((Window("/x", status="working"), "busy"), (Window("/x", box="打ちかけ"), "typing")):
            self.assertEqual(refresh.reload_when_free(PaneId("p1"), window, lambda: None, typer(window, [])), status)
            self.assertEqual(window.writes, [])   # ターンの途中と、人が書いている途中は打たない

    def test_waits_for_the_end_of_the_turn_to_show(self) -> None:
        w = Window("/x", status="working")
        seen: list[int] = []

        def pause() -> None:
            seen.append(1)
            if len(seen) == 3:
                w.status = "done"
        self.assertEqual(refresh.reload_when_free(PaneId("p1"), w, pause, typer(w, [])), "sent")
        self.assertEqual(len(seen), 3)


    def test_waits_for_the_clear_typed_by_the_other_hook(self) -> None:
        # 待ち受けのフックが同じターンの終わりに /clear を打つ会話では、その後に打つ（2 つの打ち込みを重ねない）
        attrs = {"role": "担当", "ask": "a1", "delivered": "a1", "fresh": role.FRESH}
        self.assertTrue(refresh.clearing(Attrs.of(attrs)))
        self.assertTrue(refresh.clearing(Attrs.of({"rest": "s1"})))
        self.assertFalse(refresh.clearing(Attrs.of({**attrs, "cleared": "a1"})))
        self.assertFalse(refresh.clearing(Attrs.of({**attrs, "delivered": "a0"})))   # 結果報告前は空にしない
        w = Window("/x", status="idle")
        looks: list[int] = []

        def pause() -> None:
            looks.append(1)
            if len(looks) == 4:
                attrs["cleared"] = "a1"
        self.assertEqual(refresh.reload_when_free(PaneId("p1"), w, pause, typer(w, []), lambda: refresh.clearing(Attrs.of(attrs))), "sent")
        self.assertEqual(len(looks), 4)
        never = Window("/x", status="idle")
        self.assertEqual(refresh.reload_when_free(PaneId("p1"), never, lambda: None, typer(never, []), lambda: True), "clearing")
        self.assertEqual(never.writes, [])


class Elapsed(unittest.TestCase):
    def test_reads_ps_etime(self) -> None:
        self.assertEqual(claudex_proc.elapsed("05:07"), 307)
        self.assertEqual(claudex_proc.elapsed("01:00:00"), 3600)
        self.assertEqual(claudex_proc.elapsed("2-00:00:01"), 2 * 86400 + 1)
        self.assertIsNone(claudex_proc.elapsed("?"))

    def test_host_is_the_claude_process_above_the_hook(self) -> None:
        class P:
            returncode = 0
            stdout = "10 1 01:00 /bin/zsh\n20 10 00:30 claude --model x\n30 20 00:01 bash -c hook\n40 30 00:01 python3 h.py\n"

        def ps(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, P.returncode, P.stdout, "")
        self.assertEqual(claudex_proc.host(ps, me=40, now=T0), (20, T0 - 30))
        P.stdout = "40 1 00:01 python3 h.py\n"
        self.assertEqual(claudex_proc.host(ps, me=40, now=T0), (None, None))

    def test_on_windows_the_talk_is_the_claude_above_or_the_one_claude_code_names(self) -> None:
        # Bash のツールで打ったコマンドの親の鎖は途中の Git Bash の処理で切れるので、CLAUDE_PID の処理から続ける
        me = os.getpid()
        talk = {20: winproc.Proc(10, "Claude.exe"), 10: winproc.Proc(4, "powershell.exe")}
        hook = {**talk, me: winproc.Proc(31, "python3.exe"), 31: winproc.Proc(20, "bash.exe")}
        tool = {**talk, me: winproc.Proc(99, "python3.exe")}   # 99 はもう終わっている
        reused = {**tool, 20: winproc.Proc(10, "notepad.exe")}   # 番号を使い回した別の処理
        for procs, told, want in ((hook, "", ([me, 31, 20, 10], 20)), (tool, "20", ([me, 20, 10], 20)), (tool, "", ([me], None)),
                                  (reused, "20", ([me], None))):
            with mock.patch.object(winproc, "table", lambda procs=procs: procs), mock.patch.object(winproc, "started", lambda pid: None), \
                    mock.patch.dict(os.environ, {claudex_hook.PID_ENV: told}):
                self.assertEqual(claudex_proc._winproc_chain(None), want)

    def test_the_hook_parent_tells_that_the_talk_ended_on_windows(self) -> None:
        # Windows では、フックの親は会話の処理でなく Git Bash のシェルなので、会話の処理の番号を返す。ほかの OS では親の番号のまま返す
        talk = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            with mock.patch.object(claudex_proc, "_host_at_first", lambda at=(talk.pid, winproc.started(talk.pid)): at):
                self.assertEqual(claudex_proc.hook_parent(), talk.pid if os.name == "nt" else os.getppid())
                talk.communicate(b"\n")
                self.assertEqual(claudex_proc.hook_parent(), 0 if os.name == "nt" else os.getppid())
        finally:
            talk.kill()

    @unittest.skipUnless(os.name == "nt", "会話の処理を見つけられないのは Windows だけ")
    def test_the_hook_parent_without_a_talk_above_is_itself_unless_the_named_one_ended(self) -> None:
        with mock.patch.object(claudex_proc, "_host_at_first", lambda: (None, None)):
            for told, want in (("", os.getpid()), (str(os.getpid()), os.getpid()), (str(dead_pid()), 0)):
                with mock.patch.dict(os.environ, {claudex_hook.PID_ENV: told}):
                    self.assertEqual(claudex_proc.hook_parent(), want)


class Elsewhere(Window):
    """この会話の窓が見つからない herdr（ペインの場所が違う）。"""

    def panes(self) -> list[Pane]:
        return [pane("p9", cwd="/somewhere/else", agent="claude")]


class Hook(unittest.TestCase):
    def setUp(self) -> None:
        # git は偽物（tests/fakegit.py）。会社 co は origin の無い clone で、部署「dept」はメインブランチから切った worktree
        d = pathlib.Path(scratch())
        self.g = fakegit.FakeGit(str(d / "co"), {}, url="")
        self.g.origin.clear()
        self.g.tracking.clear()
        self.g.has_origin_head = False
        self.src = self.g.source
        self.place = self.g.add_worktree(str(d / "dept"), "dept/a", "main")
        fakegit.wire(self, self.g, refresh_hook)
        self.cfg = d / "cfg" / "plugins"
        self.root = str(self.cfg / "cache" / "m" / "works-dispatch" / "0.34.0")
        os.makedirs(self.root)
        self.updated(T0 + 60)
        self.env: dict[str, str] = {}

    def updated(self, t: float) -> None:
        (self.cfg / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"works-dispatch@m": [{"scope": "user", "lastUpdated": iso(t)}]}}), encoding="utf-8")

    def run_hook(self, cwd: str | None = None, window: Window | None = None, pid: int = 20,
                 same: Callable[[int | str | None], bool] = lambda pid: False, now: float = T0 + 100) -> tuple[str | None, list[str | tuple[str, ...]]]:
        w = window or Window(cwd or self.place, status="done", front=[{"pid": pid, "argv": ["claude"]}])   # 窓の前にこの会話の処理
        got = refresh_hook.run({"cwd": cwd or self.place, "session_id": SessionId("s1")}, self.env,
                               refresh_hook.Running(lambda: (pid, T0), same, self.root), keys.Hands(w, pause=lambda: None), now=lambda: now)
        return got, w.writes

    def test_reloads_a_department_running_plugins_older_than_the_installed_ones_once(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        self.assertEqual(self.run_hook(), ("sent", [refresh.RELOAD]))
        self.assertEqual(self.g.worktree_attrs(self.place)[refresh.ATTR], refresh.mark_value(20, T0 + 100))
        # 打つ前に、打った字と会話の控えを書く（送られずに残れば、待ち受けと --move が機械の物と見分ける。wakenames.own_typed）
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.TYPED], wakenames.typed_mark(SessionId("s1"), refresh.RELOAD))
        self.assertEqual(self.run_hook(), (None, []))              # 同じ更新では打ち直さない
        self.updated(T0 + 200)
        self.assertEqual(self.run_hook(now=T0 + 300), ("sent", [refresh.RELOAD]))   # 次の更新では打つ
        self.assertEqual(self.run_hook(pid=21, now=T0 + 400), ("sent", [refresh.RELOAD]))   # 控えはほかの処理の物

    def test_leaves_fresh_conversations_and_busy_or_typed_windows(self) -> None:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        self.updated(T0 - 1)
        self.assertEqual(self.run_hook(), (None, []))              # 起きた後に更新が無い
        self.updated(T0 + 60)
        self.assertEqual(self.run_hook(window=Window(self.place, status="working", front=[{"pid": 20, "argv": ["claude"]}])), ("busy", []))
        self.assertEqual(self.run_hook(window=Window(self.place, box="打ちかけ", front=[{"pid": 20, "argv": ["claude"]}])), ("typing", []))
        self.assertNotIn(refresh.ATTR, self.g.worktree_attrs(self.place))   # 打てなければ控えず、次のターンの終わりに見直す

    def test_does_nothing_outside_a_department_herdr_or_the_plugin_cache(self) -> None:
        self.assertEqual(self.run_hook(), (None, []))              # 部署でない（持ち主の作業の会話）
        provision.mark(self.place, self.src, {"role": "担当"}, self.g)
        self.assertEqual(self.run_hook(window=Elsewhere(self.place)), (None, []))   # herdr の外（窓が決まらない）
        got = refresh_hook.run({"cwd": self.place}, self.env,
                               refresh_hook.Running(host=lambda: (20, T0), plugin_root="/src/claude-plugins/works-dispatch"),
                               keys.Hands(Window(self.place), pause=lambda: None))
        self.assertIsNone(got)                                     # リポジトリの checkout から読んだ物

    def test_a_window_where_another_talk_is_in_front_is_not_reloaded(self) -> None:
        # 打ち先は、窓の前のプロセスにこの会話が居ると確かめた窓だけ（/clear と同じ確かめ方。c52730 の 5）
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ"}, self.g)
        other = Window(self.place, status="done", front=[{"pid": 99, "argv": ["claude"]}])
        self.assertEqual(self.run_hook(window=other), (None, []))
        attached = Window(self.place, status="done", front=[{"pid": 99, "argv": ["claude", "attach", "s1"]}])
        self.assertEqual(self.run_hook(window=attached), ("sent", [refresh.RELOAD]))   # この会話へ attach した窓

    def test_the_desk_reloads_only_its_own_conversation(self) -> None:
        provision.mark(self.src, self.src, {"role": "段取り", "pid": "20"}, self.g)
        self.assertEqual(self.run_hook(cwd=self.src), (None, []))  # 代表の clone の、持ち主のほかの会話
        self.assertEqual(self.run_hook(cwd=self.src, same=lambda pid: pid == "20"), ("sent", [refresh.RELOAD]))

    def test_plugin_declares_the_refresh_hook_in_the_background_at_stop(self) -> None:
        hooks = json.loads((pathlib.Path(DISPATCH).parent / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        [h] = [h for grp in hooks["Stop"] for h in grp["hooks"] if "refresh_hook.py" in h["command"]]
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/dispatch/refresh_hook.py"', h["command"])
        self.assertTrue(h.get("async"))   # ターンの終わりを待たせない

    def test_main_never_stops_the_conversation(self) -> None:
        p = subprocess.run(["python3", str(pathlib.Path(DISPATCH) / "refresh_hook.py")], input="not json",
                           capture_output=True, text=True, encoding="utf-8", cwd=scratch())
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
