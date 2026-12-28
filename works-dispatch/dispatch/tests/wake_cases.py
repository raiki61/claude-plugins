"""wake の試験の置き場の共通（試験は置かない）: ログ・部署の 1 行・窓の偽物・Hook 系と WakeFlow 系の場の作り。test_wake_*.py が読む。"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import subprocess
import sys
import time
import typing

from taskcore.ids import AskId, SessionId
from gitcore import GitDir
from taskcore.logs import InboxDir
from kit.outcome import Refused
from deptattrs import Attrs
from . import fakegit
from .worlds import FlowWorld, Steps
import askflow
import asknew
import askboss
import queuecmds
import stops
import convos
import placeattrs
import role_hook
import wake_check
import wake_handoff
import wake_hook
import wake_wait
import wake_move
import wake_vacant
import wake_warm
import wake_compact
import wake_window
import wake_knot
import wake_spawn
import treelines
import unstick
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, role
from ports import chat
from . import scratch
from .portstubs import TermStub, swap
from .typed import company, department, given, pane

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from contextlib import AbstractContextManager
    from typing import Any, Unpack
    from porttypes import AgentStatus, Pane, PaneAgent, Payload, Proc, PromptEnd
    from porttypes import Session
    from stucktypes import DeptSeen
    from waketypes import LongWait, Verdict, WakePlan


def write_line(log: str, record: Mapping[str, object]) -> None:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


class Extra(typing.TypedDict, total=False):
    """dept_line に足せる、部署の行のフィールド。"""

    attrs: Attrs
    talk_gone: bool
    queue: int
    queue_dir: str | None
    no_talk_id: bool
    long_wait: LongWait | None
    finish_stuck: LongWait | None


def dept_line(head_office: bool = False, name: str | None = "調べ", branch: str | None = "b", state: str = "done", facts: DeptSeen | None = None, **extra: Unpack[Extra]) -> str:
    """--tree の部署の 1 行（treelines.lines）。警告の句は人が読むだけなので、試験は差し込む値（名前・/q・コマンドの旗）と、ほかの形との違いで見る。
    facts（unstick.stuck_facts の見立てと talk_away）を渡せば、treeasks.annotate と同じく部署の形を unstick.dept_state で決めて置く。"""
    d = department("/x", branch, head_office=head_office, state=state, sessions=1, name=name)
    typing.cast("dict[str, Any]", d).update(extra)
    if facts is not None:
        d["dept_state"] = unstick.dept_state(d, {**facts, "queue": d.get("queue")})
    return "\n".join(treelines.lines([company("co", "/co", d)]))


def stuck_of(line: str) -> str:
    """dept_line の順番待ちの警告のうち、止まった訳の所（「! 」から動かす手の「（--nudge」の前まで）。訳の形ごとに違うかを見るのに使う。"""
    head = line.index("! ") + 2
    return line[head:line.index("（--nudge", head)]


def dead_pid() -> int:
    """生きていない処理の番号（試験の中で 1 つ起動して終わらせた物）。"""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def posix_kill() -> AbstractContextManager[object]:
    """posix=True の分岐を回す間の os.kill。Windows では、この試験の処理だけを生きていると見る偽物にする。Windows の os.kill は 0 を
    渡しても処理を止め、番号の使い回しも早いので、dead_pid() の番号が別の処理に当たると生きて見えたうえ、その処理を止めかねない
    （2026-10-29 の main の CI の windows で、test_listening… と test_stalled… が揺れた。タスク 89e17d）。POSIX は本物を打つ。"""
    if os.name != "nt":
        return contextlib.nullcontext()

    def kill(pid: int, sig: int) -> None:
        if pid != os.getpid():
            raise ProcessLookupError(pid)
    return swap(os, "kill", os.kill)(kill)


ME = 4242   # 試験の中の、この会話の処理（Claude Code）の番号


def busy_reason(cwd: str) -> str | None:
    """会話がまだ動いている窓を空にしない訳（wake_window.clear_now が出し、待ち受けがログの held の detail に書く字）。試験に字を写さず、
    出す側から引く（--nudge は unstick.PASSING の字でこの訳を読み分けるので、出す側と読む側がずれたら赤にする）。"""
    here: WakePlan = {"cwd": cwd, "root": cwd, "inbox": InboxDir(""), "place": GitDir(cwd), "names": [], "session": SessionId("s"), "owner": ME, "company": "co"}
    return wake_window.clear_now(wakestate.Turn(here, {}), Attrs.of({}),
                                 keys.Hands(Window(cwd, status="working"), lambda: ME, listed=list))


class Window(TermStub):
    """部署の窓の偽物（herdr の口）。"""

    def __init__(self, cwd: str, status: AgentStatus = "done", box: str = "", front: list[Proc] | None = None, on_clear: Callable[[], object] | None = None) -> None:
        self.cwd, self.status, self.box, self.on_clear = cwd, status, box, on_clear
        self.writes: list[str | tuple[str, ...]] = []   # 打った文と、押したキーの並び
        # 窓の前のプロセス。既定はこの会話の処理（checker が clear_now に渡す me の番号）が居る窓
        self.front: list[Proc] = [{"pid": ME, "argv": ["claude"]}] if front is None else front

    def panes(self) -> list[Pane]:
        return [pane("p1", cwd=self.cwd, agent="claude")]

    def front_processes(self, pane: str) -> list[Proc]:
        return self.front

    def agent(self, target: str) -> PaneAgent:
        return {"agent": "claude", "agent_status": self.status}

    def read(self, pane: str, lines: int, *, ansi: bool = False) -> str:
        return f"{'─' * 20}\n❯ {self.box}\n{'─' * 20}\n"

    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ()) -> PromptEnd:
        self.writes.append(text)
        if text == keys.CLEAR and self.on_clear:
            self.on_clear()   # 会話が空になり、空にした後の会話の始まりの待ち受けが印を書いた
        return "sent"

    def send_keys(self, pane: str, *keys: str) -> None:
        self.writes.append(keys)


def accounts_config(used: Mapping[str, object], named_only: Iterable[str] = ()) -> str:
    """dispatch の設定のファイルを、使用率の控えと一緒に一時の場所に書く。used は {アカウント: 使用率の控えの中身}、named_only は
    名指しのときだけ使うアカウント。設定のファイルのパス。"""
    d = scratch()
    rows = ", ".join(f'{{ name = "{n}", command = "c-{n}"{", named_only = true" if n in named_only else ""} }}' for n in used)
    for n, raw in used.items():
        pathlib.Path(d, f"{n}.json").write_text(json.dumps(raw), encoding="utf-8")
    path = os.path.join(d, "c.toml")
    pathlib.Path(path).write_text(f"limits_dir = '{d}'\naccounts = [{rows}]\n", encoding="utf-8")
    return path


class HookBase(Steps):
    """Hook の各試験の場の作り（部署の worktree・偽物の git・受信箱）と、場から引く部品。この中に試験は置かない（置くと、継いだ試験の組ごとに走る）。"""

    def setUp(self) -> None:
        # git は偽物（tests/fakegit.py）。会社 co は origin の無い clone で、部署「dept」はメインブランチから切った worktree
        d = pathlib.Path(scratch())
        self.g = fakegit.FakeGit(str(d / "co"), {}, url="")
        self.g.origin.clear()
        self.g.tracking.clear()
        self.g.has_origin_head = False
        self.src = self.g.source
        self.place = self.g.add_worktree(str(d / "dept"), "dept/a", "main")
        self.repos = fakegit.Repos(self.g)   # フックの git の口（ほかの会社の clone を足せる）
        fakegit.wire(self, self.repos, wake_hook, wake_wait, wake_vacant, wake_handoff, wake_move, wake_check, wake_warm, wake_window, wake_compact, wake_knot, wake_spawn,
                     role_hook, askflow, asknew, askboss, queuecmds, stops)
        self.inbox = deliver.inbox_of(given(self.g.common_dir(self.src)))
        self.env = {"WORKS_DISPATCH_CONFIG": "/none/c.toml", "TMPDIR": scratch()}   # 会話に足した役の文の控え（role_hook.seen_path）の置き場
        quiet = swap(wake_compact, "RENT", wake_compact.RENT)(lambda scene, facts, transcript: Refused("試験では部品に聞かない"))   # 決まった数で動く
        quiet.start()
        self.addCleanup(quiet.stop)

        def sessions(*a: object, **k: object) -> list[Session]:   # 会話の一覧は読めない（本物の claude を呼ばない。一覧の要る試験は差し替える）
            raise chat.Error("試験の場には会話の一覧が無い")
        unlisted = swap(chat, "sessions", chat.sessions)(sessions)
        unlisted.start()
        self.addCleanup(unlisted.stop)

    def seat(self, sid: str = "s1", parent: Callable[[], int] = lambda: 7, cwd: str | None = None,
             same: Callable[[str | None], bool] = lambda pid: False) -> WakePlan | None:
        """待ち受けの席（wake_hook.plan）。待ち受けを張らない会話なら None。"""
        return wake_hook.plan({"cwd": cwd or self.place, "session_id": SessionId(sid)}, env=self.env, parent=parent, same=same)

    def plan(self, sid: str = "s1", parent: Callable[[], int] = lambda: 7, cwd: str | None = None,
             same: Callable[[str | None], bool] = lambda pid: False) -> WakePlan:
        """在るはずの、待ち受けの席。"""
        return given(self.seat(sid, parent, cwd, same))

    def checker(self, payload: Payload | None = None, window: Window | None = None) -> Callable[[], Verdict | None]:
        return wake_check.checker(wakestate.Turn(self.plan(), payload or {"hook_event_name": "Stop"}),
                                  keys.Hands(window or Window(self.place), lambda: ME), sight=placeattrs.Sight(now=lambda: 5))

    def emptied(self) -> Window:
        """/clear を受けて空になる窓（空にした後の会話の始まりの待ち受けが、新しい会話の id で印を書く）。"""
        return Window(self.place, on_clear=lambda: wakemark.claim(wakemark.Seat(self.inbox, self.g.admin_dir(self.place), ["co/調べ"], SessionId("s-new"), 7),
                                                                  "t2", 0))

    def put(self, ask_id: str, **marks: str | None) -> None:
        wakequeue.enqueue(self.inbox, self.g.admin_dir(self.place), {"id": AskId(ask_id), "line": f"タスクです（タスク番号 {ask_id}）",
                                                             "marks": {"ask": ask_id, "boss": "窓口", **marks}})

    def with_origin(self) -> Callable[..., None]:
        """self.src に origin を付け、メインブランチを push する。origin に（ほかの clone から）commit を足す関数を返す。"""
        self.g.url = str(pathlib.Path(self.src).parent / "origin.git")
        self.g.origin["main"] = self.g.tracking["main"] = self.g.local["main"]
        self.g.has_origin_head = True

        def land(rel: str, text: str = "x") -> None:
            self.g.push_origin("main", {rel: text}, rel)
        return land

    def fresh_dept(self, **more: str | None) -> dict[str, str]:
        provision.mark(self.place, self.src, {"role": "担当", "name": "調べ", "ask": "a0", "delivered": "a0", "cleared": "a0",
                                              "fresh": role.FRESH, "job": "j1", **more}, self.g)
        return self.g.worktree_attrs(self.place)


class FlowBase(FlowWorld):
    """--ask・--deliver の待ち受けへの道の試験の場。窓を止めて attach で戻す形（restartable・attaches）は、知らせと順番待ちの両方の組が使う。この中に試験は置かない。"""

    def listen(self, name: str, place: GitDir, owner: int | None = None) -> str:
        to = wakenames.address(convos.inbox_company(self.inbox, os.path.dirname(self.cfg), self.g), name)
        wakemark.claim(wakemark.Seat(self.inbox, place, [to], SessionId("s"), owner or os.getpid()), "t", time.time())
        if owner:   # 居ない会話の印は古くもする（Windows は処理の番号でなく印の更新の新しさで居るかを見る）
            old = time.time() - wakemark.FRESH - 60
            os.utime(wakemark.mark_path(self.inbox, place), (old, old))
        return to

    def dept_place(self) -> GitDir:
        return self.g.admin_dir(self.place)

    def queued(self) -> list[wakequeue.Found]:
        """部署の順番待ちのタスクの並び。"""
        return wakequeue.queued(self.inbox, self.dept_place())

    def input_holds(self, text: str = "") -> None:
        """部署の窓の入力フィールドに text が在る画面にする（空なら、手の空いた窓）。"""
        self.ports.term.screen = f"{'─' * 20}\n❯ {text}\n{'─' * 20}\n"

    def restartable(self, stop_ok: bool = True) -> None:
        """部署の裏の会話を止めて attach で戻せる形。窓は attach の画面で、Ctrl+Z の後の Esc でシェルに戻り、attach を打つと会話が戻る。
        止めた会話の id は self.stopped に残り、会話の一覧ではその会話が stopped に替わる。"""
        h = self.ports.term
        self.stopped: list[str] = []
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys, real_run, listed = h.send_keys, h.run, self.ports.list_sessions

        def keys(pane: str, *k: str) -> None:
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)

        def run(pane: str, command: str) -> None:
            real_run(pane, command)
            if " attach " in command:
                h.talking.add(pane)
                h.front[pane] = command.split()

        h.send_keys, h.run = keys, run
        self.ports.stop_session = lambda config_dir, job: self.stop_listed(job, listed(config_dir, True)) if stop_ok else (False, "No job matching")
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {**x, "state": "stopped"} if x.get("id") in self.stopped else x for x in listed(config_dir, include_done)]

    def stop_listed(self, job: str, listed: Iterable[Session]) -> tuple[bool, str]:
        """会話を止める口の偽物。claude は一覧の短い id だけを受け、ほかの字は無いと断る（口はその答えを、もう止まっていると読む）。"""
        if job not in {x.get("id") for x in listed}:
            return True, f"No session matching '{job}'"
        self.stopped.append(job)
        return True, ""

    def attaches(self) -> list[str]:
        return [w[2] for w in self.ports.term.writes if w[0] == "run" and " attach " in w[2]]
