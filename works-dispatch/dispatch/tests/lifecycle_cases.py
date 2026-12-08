"""test_lifecycle*.py が分けて使う、場所の一生の試験の場と部品。試験は持たない。"""

import contextlib
import io
import json
import pathlib

from . import fakegit
from .dispatch_cases import FakePorts, fake_cfg, gitx_source, pr
import dispatch
import wiring


def session(status="idle", started=100.0):
    return {"status": status, "started": started}


def run_main(cfg, ports, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dispatch.main(["--config", cfg, *argv], ports=ports)
    return rc, buf.getvalue()


def line(out, n):
    return next(l for l in out.splitlines() if l.startswith(f"#{n} "))


class LifecycleWorld:
    """git（tests/fakegit.py）・herdr・claude・gh は偽物で回す。test_lifecycle_open・test_lifecycle_tidy・test_lifecycle_departments が unittest.TestCase と一緒に継ぐ場（自分の試験を持たない）。"""

    def setUp(self):
        self.cfg, self.root, self.g = fake_cfg()
        fakegit.forbid_real_git(self)
        self.src = gitx_source(self.cfg)

    def place(self, n):
        """そのブランチの場所（元の clone の worktree）を作っておく（前の回が作った形）。"""
        return self.g.add_worktree(str(pathlib.Path(self.root, f"feat-{n}")), f"feat/{n}", f"origin/feat/{n}")

    def advance(self, branch):
        """origin のブランチに、ローカルに無い commit を 1 つ積む（ほかの人が push した形。ローカルの origin/<branch> も取った後）。積んだ commit を返す。"""
        sha = self.g.push_origin(branch, {}, "theirs")
        self.g.tracking[branch] = sha
        return sha

    def force_pushed(self, branch, old):
        """作者が old を書き直して origin の branch に force-push し、持ち主が取った後の形。書き直した commit を返す。"""
        rewritten = self.g._new(self.g.commits[old]["parent"], self.g.files(old), "rewritten")
        self.g.origin[branch] = self.g.tracking[branch] = rewritten
        return rewritten

    def talking_in(self, ports, path, status="idle", started=100.0):
        """その場所で会話が開いている形を作る（herdr のペインと claude agents の行）。"""
        pane = ports.term.open_at(path, agent="claude")
        ports.term.talking.add(pane["pane_id"])
        ports.agents = list(ports.agents) + [{"cwd": path, "status": status, "startedAt": started * 1000,
                                              "pane": pane["pane_id"]}]
        return pane

    def linked(self, ports):
        return [w for w in ports.term.worktrees(self.src) if w["linked"]]

    BOX = "─" * 20 + "\n❯ \n" + "─" * 20   # 入力フィールドが空の画面

    def then_record(self):
        return json.loads(pathlib.Path(self.root).parent.joinpath("limits", wiring.THEN_FILE).read_text())

    def sent(self, record):
        limits = pathlib.Path(self.root).parent / "limits"
        limits.mkdir(exist_ok=True)
        (limits / wiring.SENT_FILE).write_text(json.dumps(record))

    def merged(self, ports, n, path, state="MERGED"):
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": state, "head_sha": self.g.head_sha(path)}}


    def off_turn(self, n=3, started=100.0, record=None):
        """自分の番でない開いている PR（一覧に無い）の場所に、dispatch が前に送った会話が開いている形。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.talking_in(ports, path, started=started)
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": "OPEN", "head_sha": self.g.head_sha(path)}}
        self.sent({f"o/r#{n}": record or {"at": 200.0, "head": self.g.head_sha(path), "via": "listing"}})
        return path, ports, pane


    def department(self, path, name="部署の作業"):
        self.g.set_worktree_attr(path, "role", "作業")
        self.g.set_worktree_attr(path, "name", name)

    def dept_line(self, out, n=3, name="部署の作業"):
        """出力のうち、部署 name の PR #n を開かない訳の行（1 行だけ在る）。"""
        got = [x for x in out.splitlines() if f"#{n}: 部署「{name}」" in x]
        self.assertEqual(len(got), 1, out)
        return got[0]

    def owed_department(self):
        """返していない人のスレッドが 2 本残る部署の PR（#3）の形。(場所, ports)"""
        path = self.place(3)
        ports = FakePorts([{**pr(3), "owed_threads": 2}], git=self.g)
        self.talking_in(ports, path)
        ports.acts = {3: {"reviewers": True, "last_other": None}}
        self.department(path)
        return path, ports

    def switched_department(self, owed=0):
        """部署が作業場 feat-3 で #3（feat/3）を出した後、同じ作業場で feat/9 に替えた形（タスク 759276）。(場所, ports)"""
        path = self.place(3)
        self.department(path)
        self.g.checkout(path, "feat/9", 100, start="origin/main")
        ports = FakePorts([{**pr(3), "owed_threads": owed}] if owed else [pr(3)], git=self.g)
        ports.acts = {3: {"reviewers": True, "last_other": None}}
        return path, ports

    def off_turn_department(self, n=3):
        """自分の番でない開いている PR の部署の作業場で、部署の窓に attach の画面が開き、裏の会話が手すきの形。Ctrl+Z で attach が終わる。"""
        path = self.place(n)
        ports = FakePorts([], git=self.g)
        pane = self.talking_in(ports, path)
        ports.term.front = {pane["pane_id"]: ["claude attach abc12345"]}

        def keys(target, *k):
            ports.term.writes.append(("send_keys", target, *k))
            if "ctrl+z" in k:
                ports.term.talking.discard(target)
        ports.term.send_keys = keys
        ports.branch_prs = {f"feat/{n}": {"number": n, "state": "OPEN", "head_sha": self.g.head_sha(path)}}
        self.department(path)
        return path, ports, pane
