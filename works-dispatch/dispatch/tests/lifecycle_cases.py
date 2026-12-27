"""test_lifecycle*.py が分けて使う、場所の一生の試験の場と部品。試験は持たない。"""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import typing
import unittest

from taskcore.ids import JobId, SessionId
from deptattrs import Attrs
from . import fakegit
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, pr
from .typed import acted, branch_pr
import catchup_sent
import dispatch
import wiring
from nodes import provision, role

if typing.TYPE_CHECKING:
    from typing import Any
    from porttypes import Pane, Place, PrState, TalkStatus
    from smalltypes import SentRecord


def session(status: str | None = "idle", started: float | None = 100.0) -> dict[str, Any]:
    return {"status": status, "started": started}


def run_main(cfg: str, ports: FakePorts, *argv: str) -> tuple[int | None, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dispatch.main(["--config", cfg, *argv], ports=ports)
    return rc, buf.getvalue()


def line(out: str, n: int) -> str:
    return next(l for l in out.splitlines() if l.startswith(f"#{n} "))


class LifecycleWorld(unittest.TestCase):
    """git（tests/fakegit.py）・herdr・claude・gh は偽物で回す。test_lifecycle_open・test_lifecycle_tidy・test_lifecycle_departments が 継ぐ場（自分の試験を持たない）。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)

    def place(self, n: int) -> str:
        """そのブランチの場所（元の clone の worktree）を作っておく（前の回が作った形）。"""
        return self.g.add_worktree(str(pathlib.Path(self.root, f"feat-{n}")), f"feat/{n}", f"origin/feat/{n}")

    def advance(self, branch: str) -> str:
        """origin のブランチに、ローカルに無い commit を 1 つ積む（ほかの人が push した形。ローカルの origin/<branch> も取った後）。積んだ commit を返す。"""
        sha = self.g.push_origin(branch, {}, "theirs")
        self.g.tracking[branch] = sha
        return sha

    def force_pushed(self, branch: str, old: str) -> str:
        """作者が old を書き直して origin の branch に force-push し、持ち主が取った後の形。書き直した commit を返す。"""
        rewritten = self.g._new(self.g.commits[old]["parent"], self.g.files(old), "rewritten")
        self.g.origin[branch] = self.g.tracking[branch] = rewritten
        return rewritten

    def talking_in(self, ports: FakePorts, path: str, status: TalkStatus = "idle", started: float = 100.0) -> Pane:
        """その場所で会話が開いている形を作る（herdr のペインと claude agents の行）。"""
        pane = ports.term.open_at(path, agent="claude")
        ports.term.talking.add(pane["pane_id"])
        ports.agents = list(ports.agents) + [{"cwd": path, "status": status, "startedAt": started * 1000,
                                              "pane": pane["pane_id"]}]
        return pane

    def linked(self, ports: FakePorts) -> list[Place]:
        return [w for w in ports.term.worktrees(self.src) if w["linked"]]

    BOX = "─" * 20 + "\n❯ \n" + "─" * 20   # 入力フィールドが空の画面

    def then_record(self) -> dict[str, Any]:
        got: dict[str, Any] = json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.THEN_FILE).read_text())
        return got

    def sent(self, path: str, at: float = 200.0, head: str | None = None, via: str | None = catchup_sent.LISTING) -> None:
        """PR の部署の属性に、前に /catchup を送った控えを書く（catchup_sent.sent_marks。head を省けば今の場所の head）。"""
        provision.mark(path, self.src, catchup_sent.sent_marks(at, head or self.g.head_sha(path), via), self.g)

    def sent_record(self, path: str) -> SentRecord:
        """PR の部署の属性から読んだ、送った控え（catchup_sent.sent_of の形）。"""
        return catchup_sent.sent_of(Attrs.of(self.g.worktree_attrs(path)))

    def mark_pr(self, path: str, n: int, session: str | None = None) -> None:
        """その場所に PR の部署の属性を書く（会話の居ない形。session を渡せば、その会話の id も）。"""
        provision.mark(path, self.src, {"role": role.PR, "name": f"#{n}", "account": "a1",
                                        "lifecycle": "ephemeral", "session": session, "job": session and session[:8]}, self.g)

    def pr_department(self, ports: FakePorts, path: str, n: int, status: TalkStatus = "idle", started: float = 100.0, session: str | None = None) -> Pane:
        """その場所に、dispatch が前に立てた PR の部署（組み込みの役「PR」・名前 #n）が居る形を作る。部署の窓の前には裏の会話を
        開いた attach の画面が居て（Ctrl+Z でシェルに戻る）、会話はアカウント a1 の一覧に出る。窓のペインを返す。"""
        session = session or f"s-pr{n}"
        self.mark_pr(path, n, session)
        pane = ports.term.open_at(path, agent="claude")
        ports.term.talking.add(pane["pane_id"])
        ports.term.attached.add(pane["pane_id"])
        ports.term.front[pane["pane_id"]] = ["claude-a1", "attach", session[:8]]
        ports.agents = list(ports.agents) + [{"id": JobId(session[:8]), "sessionId": SessionId(session), "name": f"#{n}", "cwd": path, "kind": "background",
                                              "status": status, "startedAt": started * 1000, "pane": pane["pane_id"]}]
        return pane

    def merged(self, ports: FakePorts, n: int, path: str, state: PrState = "MERGED") -> None:
        ports.branch_prs = {f"feat/{n}": branch_pr(n, state, self.g.head_sha(path))}


    def off_turn(self, n: int = 3, started: float = 100.0, via: str | None = catchup_sent.LISTING) -> tuple[str, FakePorts, Pane]:
        """自分の番でない開いている PR（一覧に無い）の場所に、dispatch が前に立てた PR の部署が居る形。(場所, ports, 窓のペイン)。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.pr_department(ports, path, n, started=started)
        ports.branch_prs = {f"feat/{n}": branch_pr(n, "OPEN", self.g.head_sha(path))}
        self.sent(path, via=via)
        return path, ports, pane


    def department(self, path: str, name: str = "部署の作業") -> None:
        self.g.set_worktree_attr(path, "role", "作業")
        self.g.set_worktree_attr(path, "name", name)

    def dept_line(self, out: str, n: int = 3, name: str = "部署の作業") -> str:
        """出力のうち、部署 name の PR #n を開かない訳の行（1 行だけ在る）。"""
        got = [x for x in out.splitlines() if f"#{n}: 部署「{name}」" in x]
        self.assertEqual(len(got), 1, out)
        return got[0]

    def owed_department(self) -> tuple[str, FakePorts]:
        """返していない人のスレッドが 2 本残る部署の PR（#3）の形。(場所, ports)"""
        path = self.place(3)
        ports = FakePorts([{**pr(3), "owed_threads": 2}], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {3: acted()}
        self.department(path)
        return path, ports

    def switched_department(self, owed: int = 0) -> tuple[str, FakePorts]:
        """部署が作業場 feat-3 で #3（feat/3）を出した後、同じ作業場で feat/9 に替えた形（タスク 759276）。(場所, ports)"""
        path = self.place(3)
        self.department(path)
        self.g.checkout(path, "feat/9", 100, start="origin/main")
        ports = FakePorts([{**pr(3), "owed_threads": owed}] if owed else [pr(3)], git=self.g)
        ports.acts = {3: acted()}
        return path, ports

    def off_turn_department(self, n: int = 3) -> tuple[str, FakePorts, Pane]:
        """自分の番でない開いている PR の部署の作業場で、部署の窓に attach の画面が開き、裏の会話が手すきの形。Ctrl+Z で attach が終わる。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.talking_in(ports, path)
        ports.term.front = {pane["pane_id"]: ["claude attach abc12345"]}

        def keys(pane: str, *keys: str) -> None:
            ports.term.writes.append(("send_keys", pane, *keys))
            if "ctrl+z" in keys:
                ports.term.talking.discard(pane)
        ports.term.send_keys = keys
        ports.branch_prs = {f"feat/{n}": branch_pr(n, "OPEN", self.g.head_sha(path))}
        self.department(path)
        return path, ports, pane
