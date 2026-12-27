"""herdr が返す JSON の形（herdr 0.9.3・0.9.5 の実物で読んだ。どのフィールドを読むかは herdr.py）。herdr.py だけが読み、口の形
（porttypes の Pane・Place など）に組み直す。口の外は、この形を知らない。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from porttypes import AgentStatus


class RawAgentSession(typing.TypedDict, total=False):
    value: SessionId


class RawPane(typing.TypedDict, total=False):
    pane_id: typing.Required[PaneId]
    workspace_id: str
    cwd: str
    label: str
    agent: str
    agent_status: AgentStatus
    agent_session: RawAgentSession


class PaneList(typing.TypedDict, total=False):
    """pane list"""

    panes: list[RawPane]


class RawWorkspaceTree(typing.TypedDict, total=False):
    repo_root: str
    checkout_path: str
    is_linked_worktree: bool


class RawWorkspace(typing.TypedDict, total=False):
    workspace_id: typing.Required[str]
    label: str
    worktree: RawWorkspaceTree
    tokens: dict[str, str]


class WorkspaceList(typing.TypedDict, total=False):
    """workspace list"""

    workspaces: list[RawWorkspace]


class RawAgent(typing.TypedDict, total=False):
    agent: str
    agent_status: AgentStatus


class AgentAnswer(typing.TypedDict, total=False):
    """agent get・agent wait・agent prompt"""

    agent: RawAgent


class RawProcess(typing.TypedDict, total=False):
    pid: int
    argv: list[str]
    cmdline: str


class ProcessInfo(typing.TypedDict, total=False):
    foreground_processes: list[RawProcess]
    foreground_process_group_id: int
    shell_pid: int


class ProcessAnswer(typing.TypedDict, total=False):
    """pane process-info"""

    process_info: ProcessInfo


class RawWorktree(typing.TypedDict, total=False):
    path: typing.Required[str]
    branch: str
    is_detached: bool
    is_linked_worktree: bool
    is_prunable: bool
    open_workspace_id: str


class WorktreeList(typing.TypedDict, total=False):
    """worktree list"""

    worktrees: list[RawWorktree]


class RawRootPane(typing.TypedDict):
    pane_id: PaneId


class OpenedAnswer(typing.TypedDict, total=False):
    """worktree create・worktree open"""

    worktree: typing.Required[RawWorktree]
    workspace: RawWorkspace
    root_pane: RawRootPane


class RemovedAnswer(typing.TypedDict, total=False):
    """worktree remove"""

    path: str
    workspace_id: str
