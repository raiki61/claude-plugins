"""外への口（porttypes の Term・Gh と gittypes の Git）の、どの手も答えない土台と、本体の関数を偽物に差し替える口 swap。試験の偽物は土台を継ぎ、
その試験が使う手だけを書く。

本体の口に手が増えるか引数が変わると、型の検査（scripts/typecheck.sh）が、ここか、継いだ偽物の古いままの手を止める。偽物が答えを持たない手を
本体が呼べば、その場で試験が赤になる（黙って None を返さない）。
"""

from __future__ import annotations

import typing
from unittest import mock

import config
import deptstart
import ghx
import gittypes
import gitx
import herdr
import porttypes
import wiring

if typing.TYPE_CHECKING:
    from gitcore import GitDir
    from gittypes import DeleteEnd
    from depttypes import FollowStatus
    from collections.abc import Callable, Container, Iterable, Mapping, Sequence

    from accounttypes import AccountPlace, Probed
    from asktypes import StartDept
    from nodes.cost import History
    from porttypes import AgentStatus, PromptEnd, Worktree
    from smalltypes import TierResult
    from talktypes import StoppedShells

F = typing.TypeVar("F", bound="Callable[..., object]")


def swap(place: object, name: str, real: F) -> Callable[[F], mock._patch[F]]:
    """place（モジュールか口）の関数 name を、続けて渡す偽物に替える mock.patch.object。real は place から引いた本体の関数を渡し、偽物をその型と
    比べる（mock.patch.object は名前を字で受けるので、本体の引数が変わって偽物が古いままになっても、型の検査は何も言わない）:

        with swap(askflow, "send", askflow.send)(fake_send):
    """
    if getattr(place, name) != real:
        raise ValueError(f"{name} は、差し替える先の関数でない: {real!r}")

    def with_fake(fake: F) -> mock._patch[F]:
        return mock.patch.object(place, name, fake)
    return with_fake


def swap_start(fake: StartDept) -> mock._patch[StartDept]:
    """部署を立てる道 deptstart._task を偽物に替える。本体の側の口は asktypes.StartDept（本体がこの道を渡すときの形）。"""
    real: StartDept = deptstart._task
    return swap(deptstart, "_task", real)(fake)


def unanswered(what: str) -> typing.NoReturn:
    """試験が答えを用意していない手を、本体が呼んだ。"""
    raise AssertionError(f"この試験の偽物は {what} の答えを持たない")


class TermStub(porttypes.Term):
    """端末の口。"""

    Error = herdr.Error
    PaneFace = herdr.PaneFace

    def agent(self, target: str) -> porttypes.PaneAgent:
        unanswered("term.agent")

    def close_workspace(self, workspace_id: str) -> None:
        unanswered("term.close_workspace")

    def create_worktree(self, source: str, branch: str, base: str, label: str) -> porttypes.Opened:
        unanswered("term.create_worktree")

    def foreground(self, pane: str) -> list[str]:
        unanswered("term.foreground")

    def front_processes(self, pane: str) -> list[porttypes.Proc]:
        unanswered("term.front_processes")

    def move_workspace(self, workspace_id: str, insert_index: int) -> None:
        unanswered("term.move_workspace")

    def open_worktree(self, source: str, path: str, label: str) -> porttypes.Opened:
        unanswered("term.open_worktree")

    def panes(self) -> list[porttypes.Pane]:
        unanswered("term.panes")

    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ()) -> PromptEnd:
        unanswered("term.prompt")

    def read(self, pane: str, lines: int, *, ansi: bool = False) -> str:
        unanswered("term.read")

    def remove_worktree(self, source: str, path: str, label: str) -> porttypes.RemovedPlace:
        unanswered("term.remove_worktree")

    def rename_pane(self, pane: str, label: str) -> None:
        unanswered("term.rename_pane")

    def rename_workspace(self, workspace: str, label: str) -> None:
        unanswered("term.rename_workspace")

    def report_pane_metadata(self, pane: str, source: str, face: herdr.PaneFace) -> None:
        unanswered("term.report_pane_metadata")

    def report_workspace_metadata(self, workspace: str, source: str, tokens: Mapping[str, str], clear_tokens: Iterable[str] = ()) -> None:
        unanswered("term.report_workspace_metadata")

    def run(self, pane: str, command: str) -> None:
        unanswered("term.run")

    def send_keys(self, pane: str, *keys: str) -> None:
        unanswered("term.send_keys")

    def shell_in_front(self, pane: str) -> bool:
        unanswered("term.shell_in_front")

    def wait_ready(self, pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
        unanswered("term.wait_ready")

    def workspaces(self) -> list[porttypes.Workspace]:
        unanswered("term.workspaces")

    def worktrees(self, source: str) -> list[porttypes.Place]:
        unanswered("term.worktrees")


class GhStub(porttypes.Gh):
    """GitHub の口。"""

    GhError = ghx.GhError

    def create_pr(self, repo: str, branch: str, base: str, *, env: Mapping[str, str] | None = None) -> str:
        unanswered("gh.create_pr")

    def env_for(self, user: str, base_env: Mapping[str, str]) -> dict[str, str]:
        unanswered("gh.env_for")

    def issue_branches(self, repo: str, number: int, *, env: Mapping[str, str] | None = None) -> list[str]:
        unanswered("gh.issue_branches")

    def issue_develop(self, repo: str, number: int, base: str, *, env: Mapping[str, str] | None = None) -> None:
        unanswered("gh.issue_develop")

    def login(self, *, env: Mapping[str, str] | None = None) -> str:
        unanswered("gh.login")

    def merged_pr_of(self, repo: str, sha: str, base: str, *, env: Mapping[str, str] | None = None) -> int | None:
        unanswered("gh.merged_pr_of")

    def merged_prs_of(self, repo: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[tuple[int, str]]:
        unanswered("gh.merged_prs_of")

    def open_prs_onto(self, repo: str, base: str, *, env: Mapping[str, str] | None = None) -> list[int]:
        unanswered("gh.open_prs_onto")

    def pr_for_branch(self, repo: str, branch: str, *, env: Mapping[str, str] | None = None, base: str | None = None) -> porttypes.BranchPr | None:
        unanswered("gh.pr_for_branch")

    def pr_tip(self, repo: str, target: str | int, *, env: Mapping[str, str] | None = None) -> tuple[str, str]:
        unanswered("gh.pr_tip")

    def run_failure(self, repo: str, run_id: int, lines: int = 40, *, env: Mapping[str, str] | None = None) -> list[str]:
        unanswered("gh.run_failure")

    def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[porttypes.Run]:
        unanswered("gh.runs_for")

    def watch_run(self, repo: str, run_id: int, *, env: Mapping[str, str] | None = None) -> porttypes.Run:
        unanswered("gh.watch_run")


class GitStub(gittypes.Git):
    """git の口。"""

    GitError = gitx.GitError
    OWN_ID = gitx.OWN_ID

    def add_detached(self, source: str, path: str, sha: str, lock: str | None = None, paths: Sequence[str] = ()) -> None:
        unanswered("git.add_detached")

    def add_path(self, cwd: str, path: str) -> None:
        unanswered("git.add_path")

    def advance_branch(self, source: str, branch: str, sha: str) -> str:
        unanswered("git.advance_branch")

    def applied_in(self, cwd: str, sha: str, upstream: str) -> bool:
        unanswered("git.applied_in")

    def blame_line(self, cwd: str, rev: str, path: str, line: int) -> tuple[str, str] | None:
        unanswered("git.blame_line")

    def branch(self, cwd: str) -> str | None:
        unanswered("git.branch")

    def branch_names(self, cwd: str) -> set[str]:
        unanswered("git.branch_names")

    def changed_paths(self, cwd: str, since: str, path: str) -> list[str]:
        unanswered("git.changed_paths")

    def common_dir(self, cwd: str) -> str | None:
        unanswered("git.common_dir")

    def default_branch(self, cwd: str) -> str:
        unanswered("git.default_branch")

    def delete_branch(self, source: str, branch: str, expected_sha: str) -> DeleteEnd:
        unanswered("git.delete_branch")

    def detach(self, cwd: str, sha: str) -> None:
        unanswered("git.detach")

    def diff_zero(self, cwd: str, a: str, b: str) -> str:
        unanswered("git.diff_zero")

    def drop_copied_attrs(self, cwd: str) -> bool:
        unanswered("git.drop_copied_attrs")

    def drop_remote(self, cwd: str, ref: str, expect: str | None = None) -> str:
        unanswered("git.drop_remote")

    def drop_stray_upstreams(self, source: str, branches: Iterable[str | None]) -> list[tuple[str, str]]:
        unanswered("git.drop_stray_upstreams")

    def enable_worktree_config(self, source: str) -> str:
        unanswered("git.enable_worktree_config")

    def exclude(self, source: str, pattern: str) -> str:
        unanswered("git.exclude")

    def fast_forward(self, cwd: str, branch: str) -> FollowStatus:
        unanswered("git.fast_forward")

    def fast_forward_to(self, cwd: str, ref: str) -> FollowStatus:
        unanswered("git.fast_forward_to")

    def fetch(self, cwd: str, branch: str) -> None:
        unanswered("git.fetch")

    def fetch_heads(self, cwd: str, branches: Sequence[str]) -> None:
        unanswered("git.fetch_heads")

    def file_at(self, cwd: str, commit: str, path: str) -> str | None:
        unanswered("git.file_at")

    def forked_paths(self, cwd: str, base: str, branch: str) -> list[str]:
        unanswered("git.forked_paths")

    def git_dir(self, cwd: str) -> GitDir | None:
        unanswered("git.git_dir")

    def head_sha(self, cwd: str) -> str | None:
        unanswered("git.head_sha")

    def holding_branches(self, cwd: str, sha: str, own: str | None = None) -> list[str]:
        unanswered("git.holding_branches")

    def ignored_files(self, cwd: str) -> list[str]:
        unanswered("git.ignored_files")

    def is_ancestor(self, cwd: str, a: str, b: str) -> bool:
        unanswered("git.is_ancestor")

    def is_clean(self, cwd: str) -> bool:
        unanswered("git.is_clean")

    def is_main_worktree(self, cwd: str) -> bool | None:
        unanswered("git.is_main_worktree")

    def is_merged(self, cwd: str, target: str) -> bool:
        unanswered("git.is_merged")

    def keep_commit(self, source: str, ref: str, sha: str) -> None:
        unanswered("git.keep_commit")

    def listed_worktrees(self, source: str) -> list[Worktree]:
        unanswered("git.listed_worktrees")

    def local_branches(self, cwd: str) -> dict[str, str] | None:
        unanswered("git.local_branches")

    def merge_base(self, cwd: str, a: str, b: str) -> str | None:
        unanswered("git.merge_base")

    def merges_clean(self, cwd: str, a: str, b: str) -> bool | None:
        unanswered("git.merges_clean")

    def on_some_ref(self, source: str, sha: str, prefixes: Sequence[str] = ("refs/heads", "refs/remotes", "refs/company")) -> bool:
        unanswered("git.on_some_ref")

    def origin_head(self, cwd: str) -> str | None:
        unanswered("git.origin_head")

    def origin_repo(self, cwd: str) -> str | None:
        unanswered("git.origin_repo")

    def origin_url(self, cwd: str) -> str | None:
        unanswered("git.origin_url")

    def push(self, cwd: str, sha: str, ref: str, force: bool = False) -> None:
        unanswered("git.push")

    def push_rebased(self, cwd: str, branch: str, old: str, new: str) -> None:
        unanswered("git.push_rebased")

    def rebase(self, cwd: str, onto: str) -> tuple[bool, list[str]]:
        unanswered("git.rebase")

    def rebase_abort(self, cwd: str) -> None:
        unanswered("git.rebase_abort")

    def rebase_continue(self, cwd: str) -> tuple[bool, list[str]]:
        unanswered("git.rebase_continue")

    def rebase_onto(self, cwd: str, onto: str, upstream: str, tip: str | None = None) -> tuple[bool, list[str]]:
        unanswered("git.rebase_onto")

    def rebasing(self, cwd: str) -> bool:
        unanswered("git.rebasing")

    def remote_heads(self, cwd: str) -> dict[str, str]:
        unanswered("git.remote_heads")

    def remote_rev(self, cwd: str, branch: str) -> str | None:
        unanswered("git.remote_rev")

    def remove_detached(self, source: str, path: str) -> None:
        unanswered("git.remove_detached")

    def remove_worktree(self, source: str, path: str) -> None:
        unanswered("git.remove_worktree")

    def reset_keep(self, cwd: str, branch: str) -> None:
        unanswered("git.reset_keep")

    def reset_to(self, cwd: str, sha: str) -> None:
        unanswered("git.reset_to")

    def rev(self, cwd: str, ref: str) -> str | None:
        unanswered("git.rev")

    def root_of(self, common: str) -> str:
        unanswered("git.root_of")

    def save_changes(self, cwd: str, message: str) -> str:
        unanswered("git.save_changes")

    def set_worktree_attr(self, cwd: str, name: str, value: str) -> None:
        unanswered("git.set_worktree_attr")

    def stashed(self, cwd: str, branch: str | None) -> bool:
        unanswered("git.stashed")

    def subjects(self, cwd: str, a: str, b: str) -> list[str]:
        unanswered("git.subjects")

    def toplevel(self, cwd: str) -> str | None:
        unanswered("git.toplevel")

    def tree_bytes(self, cwd: str, ref: str = "HEAD", *, paths: Sequence[str] = ()) -> int | None:
        unanswered("git.tree_bytes")

    def unpushed(self, cwd: str, *, landed: Callable[[], object] | None = None) -> bool:
        unanswered("git.unpushed")

    def unset_worktree_attr(self, cwd: str, name: str) -> None:
        unanswered("git.unset_worktree_attr")

    def untracked(self, cwd: str) -> set[str]:
        unanswered("git.untracked")

    def visited_branches(self, cwd: str) -> dict[str, int]:
        unanswered("git.visited_branches")

    def worktree_attrs(self, cwd: str, *, copies: bool = False) -> dict[str, str]:
        unanswered("git.worktree_attrs")

    def worktree_id(self, cwd: str) -> str | None:
        unanswered("git.worktree_id")


class BarePorts(wiring.Ports):
    """外への口の束のうち、渡した物だけが答える束。git・端末・GitHub は、渡さなければどの手も答えない。環境は空で、時刻は now。
    ローカルを読むだけの手（使用率の控え・処理の一覧・ディスクの空きなど）と待つ手は、本物のまま動く。"""

    def __init__(self, git: gittypes.Git | None = None, term: porttypes.Term | None = None, gh: porttypes.Gh | None = None,
                 env: Mapping[str, str] | None = None, now: float = 0) -> None:
        super().__init__(env=env or {}, gh_env=lambda repo: None, login_config_dir=lambda: None)
        self.git = git or GitStub()
        self.term = term or TermStub()
        self.gh = gh or GhStub()
        self.time = now

    def now(self) -> float:
        return self.time

    # 会話のツールと GitHub に直に聞く手は、渡した口を通らないので、ここで止める

    def list_sessions(self, config_dir: str | None, include_done: bool = False) -> list[porttypes.Session]:
        unanswered("ports.list_sessions")

    def stop_session(self, config_dir: str | None, job: str) -> tuple[bool, str]:
        unanswered("ports.stop_session")

    def stop_shells(self, job: str) -> StoppedShells | None:
        unanswered("ports.stop_shells")

    def spawn(self, argv: Sequence[str], cwd: str, log: str, env: Mapping[str, str]) -> None:
        unanswered("ports.spawn")

    def fetch_prs(self, repo: config.Repo) -> tuple[list[porttypes.MinePr], set[int]]:
        unanswered("ports.fetch_prs")

    def pr_roles(self, repo: config.Repo, numbers: Sequence[int]) -> dict[int, str]:
        unanswered("ports.pr_roles")

    def pr_info(self, repo: config.Repo, number: int) -> porttypes.PrInfo:
        unanswered("ports.pr_info")

    def pr_for_branch(self, repo: config.Repo, branch: str) -> porttypes.BranchPr | None:
        unanswered("ports.pr_for_branch")

    def issue_info(self, repo: config.Repo, number: int) -> porttypes.IssueInfo:
        unanswered("ports.issue_info")

    def issue_branches(self, repo: config.Repo, number: int) -> list[str]:
        unanswered("ports.issue_branches")

    def activity(self, repo: config.Repo, number: int) -> porttypes.PrActivity:
        unanswered("ports.activity")

    # 外のツールを起動するか、このアカウントのファイルに書く手

    def preflight(self, cfg: config.Config, task: bool = False) -> tuple[list[str], list[str]]:
        unanswered("ports.preflight")

    def tiers(self, launchers: Iterable[str]) -> TierResult:
        unanswered("ports.tiers")

    def open_pages(self, repo: config.Repo, numbers: Iterable[int]) -> str | None:
        unanswered("ports.open_pages")

    def trust(self, account: AccountPlace, source: str, clone: str, others: Iterable[config.Account] = ()) -> str:
        unanswered("ports.trust")

    def save_cost(self, limits_dir: str, samples: History) -> None:
        unanswered("ports.save_cost")

    def save_then(self, limits_dir: str, key: str, record: object) -> None:
        unanswered("ports.save_then")

    def refresh_limits(self, cfg: config.Config, names: Container[str], force: bool = True, budget: float | None = None) -> dict[str, Probed]:
        unanswered("ports.refresh_limits")
