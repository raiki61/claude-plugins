"""test_company.py に在った試験の、複数のファイルで共有する物（claude の偽の実行・会社の形を公開する部品・作業場の並びを持つ herdr の偽物 CompanyHerdr）。試験は持たない（test_ で始まらない名前にして、import しても試験が二重に回らない）。"""

from __future__ import annotations

import os
import subprocess
import typing
from .dispatch_cases import FakeHerdr
from .gitworld import git
from . import scratch, write
from .typed import workspace

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from porttypes import Workspace
    from . import fakegit


class FakeRunner:
    """外のコマンドの起動の口（cmdrun.Runner）の偽物。いつも同じ答えを返し、打たれたコマンドを calls に残す。"""

    def __init__(self, out: str = "", rc: int = 0) -> None:
        self.out, self.rc = out, rc
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, self.rc, self.out, "")


def publish(src: str, text: str) -> None:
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

    def __init__(self, source: str, g: fakegit.FakeGit | None = None) -> None:
        super().__init__(g=g)
        self.source = source

    def workspaces(self) -> list[Workspace]:
        seen = {p["workspace_id"] for p in self._panes}
        return [workspace(w or "", label=w, repo_root=self.source if w in self._wt.values() else None) for w in sorted(seen, key=str)]
