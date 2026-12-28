"""試験の場の作り（試験でない helper）。いくつもの試験のファイルが同じ場で回る所を、試験のクラスから借りずにここの 1 か所に置く。

- FlowWorld: --ask と --deliver を入口から回す場（test_deliver_*・test_retire などが継ぐ）。git は偽物（tests/fakegit.py。self.g）
- RealFlowWorld: 同じ場の、git が一時のフォルダの本物の物（git との境目を確かめる組が継ぐ）
- AskWorld: --ask が部署を立てる道を回す場（test_deliver_ask.FlowAsk・test_setup.AskWithoutRepos が継ぐ）
- TaskWorld: 入口の --task を回す場（test_task.Task・test_role.TaskWithRole が継ぐ）

どれも unittest.TestCase を継ぎ、自分の試験を持たない（継いでも試験は二度走らない）。
"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import re
import shlex
import typing
import unittest
from unittest import mock

from taskcore.ids import JobId, SessionId
from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import fakegit
from .company_cases import CompanyHerdr
from .deliver_cases import duty_shape
from .dispatch_cases import FakeHerdr, FakePorts, fake_cfg, gitx_source, make_cfg, run_main
from .gitworld import git
from .typed import given
import dispatch
import gitx
import askflow
import asknew
import askboss
import queuecmds
import stops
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
import role_hook
import roster
import limit_hook
import refresh_hook
import shape_hook
import wakequeue
from nodes import deliver, provision, wake

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping
    from asktypes import StartDept
    from companytypes import Company, Department
    from gittypes import Git
    from porttypes import Session
    from taskcore.viewtypes import LogRow
    from .gitworld import Write


BG = re.compile(r"^(claude-a\d) --bg --name ")


def summary_file(root: str, text: str) -> str:
    """部署が書いた要約のファイル（一時の場所の summary.md）。そのパス。"""
    path = pathlib.Path(root).parent / "summary.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


class Steps(unittest.TestCase):
    """入口から打って確かめる試験の短い手。継ぐ側が main（打つ。(終わりの値, 出力) を返す）と inbox（受信箱の置き場）を持つ。"""

    inbox: InboxDir

    def main(self, cwd: str, *argv: str) -> tuple[int | None, str]:
        raise NotImplementedError

    def expect(self, code: int, cwd: str, *argv: str) -> str:
        """cwd で argv を打ち、終わりの値が code なのを確かめる。出力。"""
        rc, out = self.main(cwd, *argv)
        self.assertEqual(rc, code, out)
        return out

    def logged(self, *kinds: str) -> list[LogRow]:
        """受信箱のログの行のうち、種類（kind）が kinds のどれかの物。"""
        return [r for r in deliver.records(self.inbox) if r.get("kind") in kinds]

    def reports(self) -> list[LogRow]:
        """受信箱のログの、結果報告の行（知らせの行は status を持たない）。"""
        return [r for r in self.logged("deliver") if "status" in r]


def show_agent(term: FakeHerdr, pane: str, agent: str | None) -> None:
    """偽物の herdr がペインに付ける会話の印（agent）を替える。None はシェルだけのペイン。"""
    for p in term._panes:
        if p["pane_id"] == pane:
            p["agent"] = agent


class FlowStage(Steps):
    """--ask と --deliver を入口から回す場の、git の作り方に依らない所。依頼元（窓口）は元の clone のペイン P0、部署は worktree の窓 P1。
    継ぐ側（FlowWorld・RealFlowWorld）が setUp で設定と部署の worktree を作り、seat で会話を座らせる。"""

    cfg: str        # dispatch の設定のファイル
    root: str       # worktree の置き場
    src: str        # 元の clone
    place: str      # 部署「調べ」の worktree
    ports: FakePorts
    desk: str       # 窓口のペイン
    window: str     # 部署のペイン

    def seat(self, git: Git, fake: fakegit.FakeGit | None) -> None:
        """部署の属性を git に書き、窓口と部署の会話をペインに座らせる。fake は git の偽物（本物の git の場では None）。"""
        provision.mark(self.place, self.src, {"role": "調べ役", "account": "a1", "name": "調べ", "session": "s-dept"}, git)
        self.ports = FakePorts([], git=fake)
        self.ports.term = CompanyHerdr(self.src, fake)
        patcher = mock.patch.object(stops, "_gh", lambda: self.ports.gh)   # フック（stops.stop_hook）が使う gh の口も偽物にする
        patcher.start()
        self.addCleanup(patcher.stop)
        self.desk = self.ports.term.open_at(self.src, agent="claude")["pane_id"]
        self.window = self.ports.term.open_at(self.place, agent="claude")["pane_id"]
        self.ports.term.talking.add(self.window)   # 部署の窓の前には attach の画面（会話）が居る
        # タスクを取る錠（taskclaim。XDG_STATE_HOME の下の works-dispatch/claims/）を一時の場所に置く（本物の HOME に書かない）
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk", "HERDR_PANE_ID": self.desk, "XDG_STATE_HOME": os.path.join(self.root, "state")}
        self.ports.list_sessions = self.listed_talks
        self.inbox = InboxDir(os.path.join(self.src, ".git", "company", "inbox"))

    def listed_talks(self, config_dir: str | None, include_done: bool = False) -> list[Session]:
        """会話の一覧。部署の会話は、窓に 1 行が送られると動き出す（status が busy になる）。--ask は送った後にそれを見て、届いたと確かめる。
        herdr の偽物が working と言う会話も busy（本物のターンの途中と同じく、2 つの見立てがそろう。食い違う形は試験が一覧を替えて作る）。"""
        def works(pane: str) -> bool:
            return self.ports.term.agent(pane).get("agent_status") == "working"
        sent = any(w[0] == "prompt" and w[1] != self.desk for w in self.ports.term.writes)
        return [{"sessionId": SessionId("s-desk"), "name": "desk", "cwd": self.src, "kind": "interactive", "status": "busy" if works(self.desk) else "idle"},
                {"id": JobId("d"), "sessionId": SessionId("s-dept"), "name": "調べ", "cwd": self.place, "kind": "background", "state": "working",
                 "status": "busy" if sent or works(self.window) else "idle"}]

    def main(self, cwd: str, *argv: str) -> tuple[int | None, str]:
        self.ports._cwd = cwd   # 打った場所（部署の回が会社を決める ports.cwd も、chdir した先と同じ場所）
        with contextlib.chdir(cwd):
            return run_main(["--config", self.cfg, *argv], self.ports)

    def typed(self) -> list[Write]:
        """部署や窓口のペインに打ったコマンドと文（run と prompt）。"""
        return [w for w in self.ports.term.writes if w[0] in ("run", "prompt")]

    def prompts(self) -> list[Write]:
        return [w for w in self.ports.term.writes if w[0] == "prompt"]

    def deliver_notices(self) -> list[LogRow]:
        """ログに置いた結果報告の知らせ（kind deliver の wake.notice。宛先 to と会話に渡す文 text を持つ）。結果報告は窓に打たない。"""
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "to" in r and "text" in r]

    def take_queued(self, place: str | None = None) -> wakequeue.Found:
        """部署の待ち受けが順番待ちの先頭を渡したところまで進める（--take。待ち受けと同じに依頼元の属性を書く）。立っている部署への
        --ask は部署の窓に打たずに順番待ちに積むので（タスク番号 d70b23）、結果報告などの試験はこれで部署がタスクを受けた形にする。渡した件。"""
        place = place or self.place
        [first, *_] = wakequeue.queued(self.inbox, given(self.ports.git.git_dir(place)))
        rc, out = self.main(place, "--take", first["id"])
        self.assertEqual(rc, 0, out)
        return first

    def ask_taken(self, *argv: str, cwd: str | None = None) -> tuple[int | None, str]:
        """--ask <argv> を打ち、部署の待ち受けが受け取ったところまで進める（take_queued）。(終了の値, 出力)。"""
        rc, out = self.main(cwd or self.src, "--ask", *argv)
        self.assertEqual(rc, 0, out)
        self.take_queued()
        return rc, out

    def fall(self, keep_mark: bool = False) -> None:
        """部署の窓の会話が落ちた形（PC の再起動などで attach の画面が終わり、ペインにはシェルだけが居る）。keep_mark なら、
        herdr がペインの会話の印を残したままの形（まっさらな環境での 6 回目の試しの 1）。"""
        self.ports.term.talking.discard(self.window)
        if not keep_mark:
            show_agent(self.ports.term, self.window, None)
        real_run = self.ports.term.run

        def run(pane: str, command: str) -> None:   # attach を打つと、窓に会話が戻る
            real_run(pane, command)
            if " attach " in command:
                self.ports.term.talking.add(pane)
                show_agent(self.ports.term, pane, "claude")
        self.ports.term.run = run

    def ask_args(self, **given: object) -> argparse.Namespace:
        """askflow.ask・queuecmds.take・retire.spread に直に渡す引数。本物の dispatch の引数の定義（dispatch._parser）の既定に given を重ねて
        作るので、dispatch に引数が増えても試験の側で引数の写しを直さない。"""
        a = dispatch._parser().parse_args(["--config", self.cfg])
        vars(a).update(given)
        return a

    def shape(self, text: str) -> None:
        # 会社の形は本社（元の clone）のものを読む（--tree と頼む側と同じ。部署のブランチの中の写しではない）
        shape = pathlib.Path(self.src) / ".claude" / "company.toml"
        shape.parent.mkdir(exist_ok=True)
        shape.write_text(text, encoding="utf-8")

    def ask_then_summary(self, text: str) -> str:
        # 同じタスクを打ち直すと、部署が受けたままのタスク（同じ中身）のタスク番号が返り、順番待ちには積まない。受けていなければ受けさせる
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "調べて")[0], 0)
        if not wake.pending(Attrs.of(self.ports.git.worktree_attrs(self.place))):
            self.take_queued()
        self.ports.term.writes.clear()
        return summary_file(self.root, text)


class FlowWorld(FlowStage):
    """git が偽物（tests/fakegit.py。self.g）の場。"""

    g: fakegit.FakeGit

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.wire(self, self.g, askflow, asknew, askboss, queuecmds, stops, wake_hook, wake_wait, wake_vacant, wake_handoff, wake_move, wake_check, wake_warm, wake_window, wake_compact,
                     wake_knot, wake_spawn, role_hook, limit_hook, refresh_hook, shape_hook)
        self.src = gitx_source(self.cfg)
        self.place = self.g.add_worktree(str(pathlib.Path(self.root) / "dept"), "dept/a", "origin/main")
        self.seat(self.g, self.g)

    def other_clone(self, path: str) -> fakegit.FakeGit:
        """ほかのリポジトリの clone（git init しただけ。origin が無い）を path に作り、ports.git が場所で振り分けるようにする。"""
        other = fakegit.FakeGit(path, {}, url="")
        self.ports.git = fakegit.Repos(self.g, other)
        return other

    def push_from_the_department(self, files: dict[str, str]) -> str:
        """部署が --land を通さずに、部署の作業場から手でメインブランチへ push した形（git push origin HEAD:main）。入れた commit を返す。"""
        fakegit.materialize(self.place, files)
        head = self.g.commit(self.place, files, "部署の作業")
        self.g.push(self.place, head, "main")
        return head


class RealFlowWorld(FlowStage):
    """git が一時のフォルダの本物の場。"""

    def setUp(self) -> None:
        self.cfg, self.root = make_cfg()
        self.src = gitx_source(self.cfg)
        self.place = str(pathlib.Path(self.root) / "dept")
        git("-C", self.src, "worktree", "add", "-q", "-b", "dept/a", self.place, "origin/main")
        self.seat(gitx, None)


class AskWorld(FlowWorld):
    """--ask が部署を立てる道を回す場。test_deliver_ask.FlowAsk と、その本の一部を [[repos]] の無い設定で回し直す test_setup.AskWithoutRepos が継ぐ。"""

    def ask_directly(self, task: StartDept, **given: object) -> str:
        """本社から askflow.ask を、部署の立て方を task に替えて直に呼ぶ。出力。"""
        with contextlib.chdir(self.src), contextlib.redirect_stdout(io.StringIO()) as buf:
            askflow.ask(self.ask_args(**given), self.ports, self.src, task)
        return buf.getvalue()

    def held_by_the_bare_department(self, *texts: str) -> list[wakequeue.Found]:
        """受け持ち「調べ」が until-idle の間に素の名前の部署「調べ」に積まれたタスク（texts）を残して、受け持ちを per-ask に替えた形。
        積まれたタスクの並び。"""
        self.shape(duty_shape("調べ", "調べ役", "until-idle"))
        for text in texts:
            self.expect(0, self.src, "--ask", "調べ", "--text", text)
        held = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        self.assertEqual(len(held), len(texts))
        self.shape(duty_shape("調べ", "調べ役", "per-ask"))
        return held

    def bare_department(self) -> tuple[Company, Department]:
        """--tree と同じ読みで引いた、(会社 src の行, 素の名前の部署「調べ」の行)。"""
        companies = roster.survey(self.cfg, self.ports).companies
        company = next(c for c in companies if c["name"] == "src")
        return company, next(d for d in company["departments"] if os.path.realpath(d["path"]) == os.path.realpath(self.place))


class TaskWorld(unittest.TestCase):
    """入口の --task を回す場。呼んだ会話の識別子は s-caller。"""

    def setUp(self) -> None:
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.brief = str(pathlib.Path(self.root).parent / "brief.md")
        pathlib.Path(self.brief).write_text("タスク", encoding="utf-8")

    def ports(self, sessions: Mapping[str, list[Session]] | None = None, starts: bool = True) -> FakePorts:
        """sessions: 設定のフォルダ → そのアカウントの会話の並び。呼んだ会話の識別子は s-caller。
        starts が真なら、ペインに打ち込んだ `<アカウントのコマンド> --bg --name <名前>` の後に、そのアカウントの一覧に裏の会話が出る。"""
        ports = FakePorts([], git=self.g)
        ports._cwd = gitx_source(self.cfg)   # 窓口が本社（代表の clone）から打つ
        ports.fetch_prs = lambda repo: self.fail("--task では whose-turn を呼ばない")
        ports.env = {"CLAUDE_CODE_SESSION_ID": "s-caller"}
        d = pathlib.Path(self.cfg).parent
        dirs = {"claude-a1": f"{d}/c1", "claude-a2": f"{d}/c2"}

        def listed(config_dir: str | None, include_done: bool = False) -> list[Session]:
            got = list((sessions or {}).get(config_dir or "", []))
            starting = [(w, m) for w in ports.term.writes if w[0] == "run" and (m := BG.match(w[2]))]
            for i, (w, hit) in enumerate(starting):
                if starts and dirs[hit.group(1)] == config_dir:
                    cwd = next(p["cwd"] for p in ports.term.panes() if p["pane_id"] == w[1]) or ""
                    got.append({"id": JobId(f"bg{i}"), "sessionId": SessionId(f"bg{i}-full"), "name": shlex.split(w[2])[3], "cwd": cwd,
                                "kind": "background", "state": "working", "startedAt": i})
            return got

        ports.list_sessions = listed
        return ports

    def run_task(self, ports: FakePorts, *extra: str, name: str = "直し", branch: str = "task/fix") -> tuple[int | None, str]:
        return run_main(["--config", self.cfg, "--task", name, "--branch", branch, "--brief", self.brief, *extra], ports)

    def sent(self, ports: FakePorts) -> list[str]:
        """裏の会話を起動した打ち込み（最初の文はその最後の語）。"""
        return [w[2] for w in ports.term.writes if w[0] == "run" and BG.match(w[2])]

    def place(self, ports: FakePorts, branch: str = "task/fix") -> str:
        return next(w["path"] for w in ports.term.worktrees(gitx_source(self.cfg)) if w["branch"] == branch)
