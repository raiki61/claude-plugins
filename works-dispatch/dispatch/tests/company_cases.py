"""test_company.py に在った試験の、複数のファイルで共有する物（claude の偽の実行・会社の形を公開する部品・作業場の並びを持つ herdr の偽物 CompanyHerdr）。試験は持たない（test_ で始まらない名前にして、import しても試験が二重に回らない）。"""

import os
import subprocess
from .dispatch_cases import FakeHerdr
from .test_provision import git
from . import scratch, write


def fake_runner(out="", rc=0):
    calls = []

    def run(argv, env=None):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, rc, out, "")
    run.calls = calls
    return run


def publish(src, text):
    """origin の main に .claude/company.toml を commit して push し（元の clone の作業ツリーは動かさない）、origin/HEAD を main に向ける。"""
    side = scratch(prefix="company-pub-") + "/w"
    git("-C", src, "fetch", "-q", "origin", "main")
    git("-C", src, "worktree", "add", "-q", "--detach", side, "origin/main")
    write(os.path.join(side, ".claude", "company.toml"), text)
    git("-C", side, "add", ".claude/company.toml")
    git("-C", side, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "company")
    git("-C", side, "push", "-q", "origin", "HEAD:refs/heads/main")
    git("-C", src, "worktree", "remove", "--force", side)
    git("-C", src, "fetch", "-q", "origin", "main")
    git("-C", src, "remote", "set-head", "origin", "main")


class CompanyHerdr(FakeHerdr):
    """FakeHerdr に、作業場の並び（元の clone の作業場と、git の印の無いノートの作業場）を足す。g は FakeHerdr と同じ（git の偽物）。"""

    def __init__(self, source, g=None):
        super().__init__(g=g)
        self.source = source

    def workspaces(self):
        seen = {p["workspace_id"] for p in self._panes}
        return [{"workspace_id": w, "label": w, "repo_root": self.source if w in self._wt.values() else None} for w in sorted(seen)]
