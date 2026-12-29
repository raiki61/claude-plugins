"""--move の試験が共に使う場（MoveWorld。試験を持たない）と、起動の 1 行の引用符（Q・q）。"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import typing

from .portstubs import swap_start
from .worlds import FlowWorld
import movehold
import wakenames
from nodes import deliver, launch, provision, role, wake
from taskcore.ids import SessionId

if typing.TYPE_CHECKING:
    from porttypes import AgentStatus
    import argparse
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from asktypes import StartDept
    from rounds import Round
    from vendor.multi_account_lib.usage import Snapshot


class Started(typing.TypedDict):
    """部署を立て直す道（deptstart._task）に渡された物 1 回分。"""

    ns: argparse.Namespace
    extra: Mapping[str, str | None] | None
    tail: Callable[[str], str] | None
    brief: str
    attrs: dict[str, str]


Q = "'" if os.name != "nt" else '"'   # 起動の 1 行で文を囲む引用符（launch._quote の形。Windows のシェルは二重引用符）


def q(text: str) -> str:
    return re.escape(launch._quote(text, os.name != "nt"))


class MoveWorld(FlowWorld):
    """--move の試験の場（試験を持たない。test_move*.py の試験が継ぐ）。アカウントは a1（今）と a2（移る先）。"""

    def setUp(self) -> None:
        super().setUp()
        text = pathlib.Path(self.cfg).read_text(encoding="utf-8")
        d = pathlib.Path(self.cfg).parent
        pathlib.Path(self.cfg).write_text(text.replace(
            "accounts = [", f"accounts = [{{ name = \"a2\", command = \"claude-a2\", config_dir = '{d}/c2' }}, "), encoding="utf-8")
        self.stopped: list[tuple[str, str]] = []
        self.ports.stop_session = self.stop_talk
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys = h.send_keys

        def keys(pane: str, *k: str) -> None:   # 起動の確認の画面は、Esc でシェルに戻る
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)
        h.send_keys = keys

    def stop_talk(self, config_dir: str | None, job: str) -> tuple[bool, str]:
        """会話を止める口の偽物。止めた (設定のフォルダの名前, 会話) を stopped に残す。"""
        self.stopped.append((os.path.basename(config_dir or ""), job))
        self.ports.term.end_attach(job)
        return True, ""

    def fake_task(self, rc: int = 0) -> tuple[list[Started], StartDept]:
        seen: list[Started] = []

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            ns = rnd.a
            seen.append({"ns": ns, "extra": extra_attrs, "tail": tail,
                         "brief": pathlib.Path(ns.brief).read_text(encoding="utf-8"), "attrs": self.g.worktree_attrs(self.place)})
            return rc
        return seen, task

    @contextlib.contextmanager
    def starts(self, rc: int = 0) -> Iterator[list[Started]]:
        """部署を立て直す道（deptstart._task）を、rc を返す偽物に替える。渡された物の並び（fake_task）。"""
        seen, task = self.fake_task(rc)
        with swap_start(task):
            yield seen

    def type_move(self, code: int, *argv: str, cwd: str | None = None) -> str:
        """cwd（省けば本社）で --move 調べ <argv> を打ち、終わりの値が code なのを確かめる。出力。"""
        return self.expect(code, cwd or self.src, "--move", "調べ", *argv)

    def window_says(self, status: AgentStatus) -> None:
        """部署の窓の会話の様子（herdr の agent_status）を status にする。"""
        self.ports.term.agent = lambda target: {"agent": "claude", "agent_status": status}

    READY = f"{'─' * 20}\n❯ \n{'─' * 20}\n"   # 手の空いた窓（入力フィールドが空）

    def typed_lines(self) -> list[str]:
        return [w[2] for w in self.ports.term.writes if w[0] == "prompt" and w[1] == self.window]

    def go_on_notices(self) -> list[str | None]:
        """ログに置いた続きの知らせ（kind say）の文。続きは窓に打たず、知らせで渡す。"""
        return [r["text"] for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]

    def attach_comes_back(self, fails: int = 0) -> list[int]:
        """attach を打つと窓に会話が戻る形（裏で止めた会話を起動し直す unstick.restart_quiet が通る）。初めの fails 回は戻らない。
        戻らない回は、attach の画面が終わって前にシェルが戻るのに加え、画面の終わりに「Session … has exited.」を出す。Windows では
        convos.live_window と、convos.revive の戻ったかの見直しが前のシェルを見ず、画面の終わりで見分けるので、シェルだけでは
        戻ったと読まれる（タスク 03acf2）。"""
        h, real_run, real_read = self.ports.term, self.ports.term.run, self.ports.term.read
        tries: list[int] = []
        gone: set[str] = set()

        def run(pane: str, command: str) -> None:
            real_run(pane, command)
            if " attach " in command:
                tries.append(1)
                if len(tries) > fails:
                    gone.discard(pane)
                else:
                    h.end_attach(command.split()[-1])
                    gone.add(pane)

        def read(pane: str, lines: int, *, ansi: bool = False) -> str:
            screen = real_read(pane, lines, ansi=ansi)
            return f"{screen}\nSession x has exited.\n" if pane in gone else screen
        h.run, h.read = run, read
        return tries

    def ends_well_after(self, seen: Sequence[object], starts: int = 1) -> Callable[[float], None]:
        """--if-limited が起動し直した後の見直しの待ちに、新しい会話のターンが誤りなく終わる（wake_hook.ended_well が待ちの印を外す）
        のを差し込む。starts 回起動した後の待ちから効く。外す前の印を self.held に残す。"""
        self.held: list[str | None] = []

        def on_sleep(_s: float) -> None:
            if len(seen) >= starts:
                self.held.append(self.g.worktree_attrs(self.place).get(wakenames.LIMIT_HOLD))
                provision.mark(self.place, self.src, {wakenames.LIMIT_HOLD: None}, self.g)
        return on_sleep

    def gone_while_waiting(self, gone: Callable[[], object]) -> str | None:
        """--if-limited が待ち始めた後、1 度目の待ちの間に gone で部署を消し、見直さずにログへ訳を残して終わるのを確かめる。ログの
        moved の行の detail を返す。"""
        full: Snapshot = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
        self.ports.limits_seq = [{"a1": full, "a2": full}]
        self.ports.on_sleep = lambda _s: gone()
        rc, out = self.main(self.src, "--move", "調べ", "--if-limited")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.ports.slept), 1)   # 消えた後は見直さない
        self.assertIn("消えた", out)
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") == "moved"]
        self.assertEqual([r["status"] for r in rows], [movehold.WAITING, "skipped"])
        self.assertEqual((rows[-1]["why"], rows[-1]["path"]), (movehold.GONE, self.place))
        return rows[-1]["detail"]

    def changed_world(self, launched: str) -> None:
        # new の部署。会社の形の model は opus、起動したときは launched
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\nmodel = "opus"\n')
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "fresh": role.FRESH, "ask": "q1", "delivered": "q1",
                                              "boss": "desk", "boss-inbox": self.inbox, "job": "d", "launched": launched,
                                              wakenames.RESTARTING: "s-dept"}, self.g)

    def desk_world(self, **more: str | None) -> None:
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1", **more}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = SessionId("s-desk")
        self.ports.term.talking.add(self.desk)
