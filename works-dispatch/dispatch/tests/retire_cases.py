"""--retire・--done の試験が共に使う場（RetireWorld。試験を持たない）。git（tests/fakegit.py）・gh・herdr・claude は偽物。"""

from unittest import mock

from deptattrs import Attrs
from .worlds import FlowWorld
import endings
import leftovers
import retire
from nodes import deliver, provision


class RetireWorld(FlowWorld):
    """--retire・--done の場（試験でない mixin。test_retire.py・test_retire_fold.py・test_retire_clean.py の試験が継ぐ）。場の作りは --ask・--deliver の試験と同じ
    tests/worlds.py の FlowWorld に、止められる会話を足す。部署「調べ」は origin/main から切った畳む部署。"""

    DEPT = "調べ"   # 場の部署の名前（一覧の行を引くのに使う）

    def setUp(self):
        super().setUp()
        self.state, self.pid = "working", 4242   # 動く処理の有る会話は、一覧に処理の番号（pid）が有る
        self.ports.list_sessions = lambda cdir, include_done=False: [
            {"id": "d", "sessionId": "s-dept", "name": "調べ", "cwd": self.place, "kind": "background", "state": self.state,
             **({"pid": self.pid} if self.pid else {})}]
        self.stopped = []

        def stop(cdir, job):
            self.stopped.append(job)
            self.state = "stopped"
            return True, ""
        self.ports.stop_session = stop
        h = self.ports.term
        h.front[self.window] = ["claude-a1", "attach", "d"]
        real_keys = h.send_keys

        def keys(pane, *k):   # attach の画面は Ctrl+Z と Esc でシェルに戻る
            real_keys(pane, *k)
            if k == ("escape",):
                h.talking.discard(pane)
                h.front.pop(pane, None)
        h.send_keys = keys
        self.removed = []
        for name, fake in (("remove_session", lambda cdir, sid, **kw: self.removed.append(sid) or (True, "removed")),
                           ("job_tmp", lambda cdir, sid, env=None: "/nowhere")):
            patcher = mock.patch.object(retire.chat, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def retired(self):
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "retired"]

    def clean_row(self):
        """--clean の一覧の部署「調べ」の 1 行（無ければ空の字）。"""
        rc, out = self.main(self.src, "--clean")
        head = f"部署 {self.DEPT} "
        return next((x for x in out.splitlines() if x.startswith(head)), "")

    def kind(self):
        """leftovers.leftover の種類（結果報告し終えた部署が残る訳。None なら残る訳が無い）。"""
        got = leftovers.leftover(self.place, Attrs.of(self.g.worktree_attrs(self.place)), self.g, self.ports.gh)
        return got and got[0]

    def squash_into_another_branch(self):
        """積み重ねた PR が squash でほかのブランチ（feat/x）に入り、head のブランチもローカルの控えも消えた形（2026-11-01、example-app の
        #2280。タスク番号 bc8c0b）。部署の先頭はどのブランチの祖先にもならず、GitHub だけが PR #2280 のマージ先を知っている。先頭を返す。"""
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        self.g.origin["feat/x"] = self.g._new(self.g.origin["main"], {}, "squashed")   # squash の commit は部署の先頭を持たない
        del self.g.origin["dept/a"], self.g.tracking["dept/a"]
        self.g.url = "https://github.com/o/r.git"
        self.ports.gh.merged_into[head] = [(2280, "feat/x")]
        return head
