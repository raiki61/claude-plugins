"""--move の試験が共に使う場（MoveWorld。試験を持たない）と、起動の 1 行の引用符（Q・q）。"""

import contextlib
import os
import pathlib
import re
from unittest import mock

from . import test_deliver
from .worlds import Steps
import deptstart
import move
import movehold
import wakenames
from nodes import deliver, keys, launch, provision, role, wake


Q = "'" if os.name != "nt" else '"'   # 起動の 1 行で文を囲む引用符（launch._quote の形。Windows のシェルは二重引用符）


def q(text):
    return re.escape(launch._quote(text, os.name != "nt"))


class MoveWorld(Steps):
    """--move の試験の場（試験を持たない。test_move*.py の試験が継ぐ）。場の作りは test_deliver.Flow の物を借りる（継ぐと、その試験が二度走る）。アカウントは a1（今）と a2（移る先）。"""

    Flow = test_deliver.Flow
    main = Flow.main
    del Flow

    def setUp(self):
        test_deliver.Flow.setUp(self)
        text = pathlib.Path(self.cfg).read_text(encoding="utf-8")
        d = pathlib.Path(self.cfg).parent
        pathlib.Path(self.cfg).write_text(text.replace(
            "accounts = [", f"accounts = [{{ name = \"a2\", command = \"claude-a2\", config_dir = '{d}/c2' }}, "), encoding="utf-8")
        self.stopped = []
        self.ports.stop_session = lambda cdir, job: self.stopped.append((os.path.basename(cdir or ""), job)) or (True, "")
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys = h.send_keys

        def keys(pane, *k):   # 2.1.302: Ctrl+Z は会話の一覧の画面を出し、Esc でシェルに戻る
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)
        h.send_keys = keys

    def fake_task(self, rc=0):
        seen = []

        def task(rnd, extra_attrs=None, tail=None, refreshed=False):
            ns = rnd.a
            seen.append({"ns": ns, "extra": extra_attrs, "tail": tail,
                         "brief": pathlib.Path(ns.brief).read_text(encoding="utf-8"), "attrs": self.g.worktree_attrs(self.place)})
            return rc
        return seen, task

    @contextlib.contextmanager
    def starts(self, rc=0):
        """部署を立て直す道（deptstart._task）を、rc を返す偽物に替える。渡された物の並び（fake_task）。"""
        seen, task = self.fake_task(rc)
        with mock.patch.object(deptstart, "_task", task):
            yield seen

    def type_move(self, code, *argv, cwd=None):
        """cwd（省けば本社）で --move 調べ <argv> を打ち、終わりの値が code なのを確かめる。出力。"""
        return self.expect(code, cwd or self.src, "--move", "調べ", *argv)

    def window_says(self, status):
        """部署の窓の会話の様子（herdr の agent_status）を status にする。"""
        self.ports.term.agent = lambda pane: {"agent": "claude", "agent_status": status}

    READY = f"{'─' * 20}\n❯ \n{'─' * 20}\n"   # 手の空いた窓（入力フィールドが空）

    def typed_lines(self):
        return [w[2] for w in self.ports.term.writes if w[0] == "prompt" and w[1] == self.window]

    def go_on_notices(self):
        """ログに置いた続きの知らせ（kind say）の文。続きは窓に打たず、知らせで渡す。"""
        return [r["text"] for r in deliver.records(self.inbox) if r.get("kind") == wake.SAY]

    def attach_comes_back(self, fails=0):
        """attach を打つと窓に会話が戻る形（裏で止めた会話を起動し直す unstick.restart_quiet が通る）。初めの fails 回は戻らない。
        戻らない回は、前にシェルが居る（talking に足さない）のに加え、画面の終わりに「Session … has exited.」を出す。Windows では
        convos.live_window と、convos.revive の戻ったかの見直しが前のシェルを見ず、画面の終わりで見分けるので、シェルだけでは
        戻ったと読まれる（タスク 03acf2）。"""
        h, real_run, real_read, tries, gone = self.ports.term, self.ports.term.run, self.ports.term.read, [], set()

        def run(pane, command):
            real_run(pane, command)
            if " attach " in command:
                tries.append(1)
                if len(tries) > fails:
                    h.talking.add(pane)
                    gone.discard(pane)
                else:
                    gone.add(pane)

        def read(pane, lines, ansi=False):
            screen = real_read(pane, lines, ansi)
            return f"{screen}\nSession x has exited.\n" if pane in gone else screen
        h.run, h.read = run, read
        return tries

    def ends_well_after(self, seen, starts=1):
        """--if-limited が起動し直した後の見直しの待ちに、新しい会話のターンが誤りなく終わる（wake_hook.ended_well が待ちの印を外す）
        のを差し込む。starts 回起動した後の待ちから効く。外す前の印を self.held に残す。"""
        self.held = []

        def on_sleep(_s):
            if len(seen) >= starts:
                self.held.append(self.g.worktree_attrs(self.place).get(wakenames.LIMIT_HOLD))
                provision.mark(self.place, self.src, {wakenames.LIMIT_HOLD: None}, self.g)
        return on_sleep

    def gone_while_waiting(self, gone):
        """--if-limited が待ち始めた後、1 度目の待ちの間に gone で部署を消し、見直さずにログへ訳を残して終わるのを確かめる。ログの
        moved の行の detail を返す。"""
        full = {"five_hour": {"used_percentage": 100}, "seven_day": {"used_percentage": 50}}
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

    def changed_world(self, launched):
        # new の部署。会社の形の model は opus、起動したときは launched
        test_deliver.Flow.shape(self, '[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\nmodel = "opus"\n')
        provision.mark(self.place, self.src, {"lifecycle": "persistent", "fresh": role.FRESH, "ask": "q1", "delivered": "q1",
                                              "boss": "desk", "boss-inbox": self.inbox, "job": "d", "launched": launched,
                                              wakenames.RESTARTING: "s-dept"}, self.g)

    def desk_world(self, **more):
        provision.mark(self.src, self.src, {"role": "窓口", "name": "窓口", "session": "s-desk", "account": "a1", **more}, self.g)
        for p in self.ports.term._panes:
            if p["pane_id"] == self.desk:
                p["agent_session"] = "s-desk"
        self.ports.term.talking.add(self.desk)
