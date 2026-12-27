"""外への口（端末の herdr・会話の Claude Code・GitHub の gh・whose-turn・フックの入力）が返す値の形。口は、外の JSON を読んだ入口でここの形に
組み直し、口の外は形のフィールドだけを見る。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持ち、値を作る所は持たない
（読む側は `if typing.TYPE_CHECKING:` の中で import する）。total=False の形は、外の版や会話の種類で無いことのあるフィールドを持ち、.get で読む。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId, SessionId
    from ports import chat
    from collections.abc import Callable, Iterable, Mapping

    from ports import term


# 端末が見立てる会話の状態（herdr agent get・wait の agent_status）。見つけていない窓は字が無い
AgentStatus = typing.Literal["idle", "working", "blocked", "done", "unknown"]
PromptEnd = AgentStatus | typing.Literal["sent", "stalled"]   # 会話に文を送った結末: 待った状態・待たずに送った・動き出さなかった
PrState = typing.Literal["OPEN", "CLOSED", "MERGED"]          # GitHub の PullRequestState
IssueState = typing.Literal["OPEN", "CLOSED"]                 # GitHub の IssueState
OpenKind = typing.Literal["pr", "issue"]                      # 開く物の種類


class Pane(typing.TypedDict):
    """端末の口の、ペイン 1 つ（herdr.panes）。"""

    pane_id: PaneId
    workspace_id: str | None
    cwd: str | None
    label: str | None
    agent: str | None          # ペインで動く会話のツールの名前（会話の口の AGENT と比べる）
    agent_status: AgentStatus | None
    agent_session: SessionId | None  # ペインに居る会話の id


class PaneAgent(typing.TypedDict):
    """1 つのペインの会話の情報（herdr.agent）。"""

    agent: str | None
    agent_status: AgentStatus | None


class Proc(typing.TypedDict):
    """ペインの前で動くプロセス（herdr.front_processes）。"""

    pid: int | None
    argv: list[str]


class Workspace(typing.TypedDict):
    """端末の作業場（herdr.workspaces）。"""

    workspace_id: str
    label: str | None
    repo_root: str | None
    path: str | None
    linked: bool
    tokens: dict[str, str]


class Place(typing.TypedDict):
    """ブランチの場所（worktree）1 つ（herdr.worktrees）。"""

    path: str
    branch: str | None
    linked: bool
    workspace: str | None
    prunable: bool


class Opened(typing.TypedDict):
    """開いた場所と、その作業場とペイン（herdr.create_worktree・open_worktree）。"""

    path: str
    branch: str | None
    workspace_id: str | None
    pane_id: PaneId | None


class RemovedPlace(typing.TypedDict):
    """消した場所（herdr.remove_worktree）。"""

    path: str | None
    workspace_id: str | None


# 会話の一覧の 1 件の決まった字。知らない字が来たら --tree などの注記が知らせる（claudex.unknown_values。値の出典もその上）
TalkKind = typing.Literal["interactive", "background"]
TalkState = typing.Literal["working", "blocked", "done", "failed", "stopped"]   # 裏の会話
TalkStatus = typing.Literal["busy", "waiting", "idle"]                          # ターン


class Session(typing.TypedDict, total=False):
    """会話の一覧（claudex.sessions。claude agents --json）の 1 件。手前の会話には id と state が無く、終わった裏の会話には status が無い。"""

    id: JobId        # 裏の会話の短い id
    sessionId: SessionId
    name: str
    kind: TalkKind
    state: TalkState
    status: TalkStatus
    cwd: str
    pid: int
    startedAt: float
    account: str     # 一覧のアカウントの名前（nodes/tree.py が足す）


Sessions = typing.Mapping[str, typing.Sequence[Session]]   # アカウントの名前 → 会話の一覧


class ToolInput(typing.TypedDict, total=False):
    """フックの入力の tool_input（Bash のツール）。"""

    command: str


class Payload(typing.TypedDict, total=False):
    """フックが標準入力で受ける JSON（https://code.claude.com/docs/en/hooks ）。出来事ごとに在るフィールドが違う。"""

    session_id: SessionId
    cwd: str
    hook_event_name: chat.HookEvent
    source: chat.StartSource
    prompt: str
    session_title: str
    transcript_path: str
    agent_id: str
    tool_name: str
    tool_input: ToolInput
    background_tasks: list[dict[str, typing.Any]]
    error: str
    summary: str


class PrInfo(typing.TypedDict):
    """PR 1 件（ghx.pr_info）。"""

    number: int
    title: str
    head: str
    url: str | None
    state: PrState | None
    fork: bool


class NamedPr(PrInfo):
    """--pr で名指した PR 1 件（catchup_open.named_items）。PR の中身（PrInfo）に、自分の役割（whose-turn の role）を足した物。"""

    role: str
    kind: typing.NotRequired[OpenKind]   # この 3 つは名指しの PR には無い（一覧の PR・issue の項目と同じ並びで読む。plantypes.OpenItem）。kind が無ければ pr
    owed_threads: typing.NotRequired[int]
    closed: typing.NotRequired[bool]


class BranchPr(typing.TypedDict):
    """ブランチの PR（ghx.pr_for_branch）。"""

    number: int
    state: PrState
    head_sha: str | None
    base: str | None
    url: str | None


class IssueInfo(typing.TypedDict):
    """issue 1 件（ghx.issue_info）。prs は、その issue を閉じる PR の番号。"""

    number: int
    title: str
    url: str | None
    state: IssueState | None
    prs: list[int]


class PrActivity(typing.TypedDict):
    """PR の動き（ghx.pr_activity）。"""

    reviewers: bool
    last_other: float | None
    head_sha: str | None


class Run(typing.TypedDict):
    """GitHub Actions の run（ghx.runs_for・watch_run）。"""

    id: int
    status: str | None
    conclusion: str | None
    url: str | None


class MinePr(typing.TypedDict):
    """whose-turn --json の prs の 1 件（自分の番の PR。nodes/prs.py が読む）。"""

    number: int
    url: str
    title: str
    head: str
    role: str
    days: float | None
    owed_threads: int
    kind: typing.NotRequired[OpenKind]    # この 2 つは一覧の PR には無い（assign.plan が、issue の項目と同じ並びで読む。無ければ pr で、
    fork: typing.NotRequired[bool]   # fork かは開く時に問う）
    closed: typing.NotRequired[bool]   # issue だけ（plantypes.OpenItem）


class Worktree(typing.TypedDict):
    """git の worktree 1 つ（gitx.listed_worktrees）。locked は鍵の訳（鍵が無ければ None、訳の無い鍵は空の字）。"""

    path: str
    head: str | None
    branch: str | None
    locked: str | None


# from は Python の予約語で、クラスの形では書けない
_InheritedFrom = typing.TypedDict("_InheritedFrom", {"from": "str"}, total=False)


class Inherited(_InheritedFrom, total=False):
    """部署が --handover で継いだ物の 1 件（属性 company.inherited。gitattrs.inherited）。names は宛先の並び、since はログの位置、from は
    前の部署の今の名前。"""

    id: str
    names: typing.Required[list[str]]
    place: str | None
    session: SessionId | None
    since: typing.Required[int]
    desk: bool


class Room(typing.TypedDict):
    """部署を立てる前の空き（wiring.Ports.room）。バイト。読めなければ None。"""

    free: int | None
    checkout: int | None


class Term(typing.Protocol):
    """端末の口（ports.term）のうち、口を束（wiring.Ports.term）か引数（h）で受ける部品が使う物。関数の説明は herdr.py に在る。起動の口（runner）は
    端末の口の中と試験だけが渡すので、載せない。"""

    @property
    def Error(self) -> type[Exception]: ...
    @property
    def PaneFace(self) -> type[term.PaneFace]: ...
    def agent(self, target: str) -> PaneAgent: ...
    def close_workspace(self, workspace_id: str) -> None: ...
    def create_worktree(self, source: str, branch: str, base: str, label: str) -> Opened: ...
    def foreground(self, pane: PaneId) -> list[str]: ...
    def front_processes(self, pane: PaneId) -> list[Proc]: ...
    def move_workspace(self, workspace_id: str, insert_index: int) -> None: ...
    def open_worktree(self, source: str, path: str, label: str) -> Opened: ...
    def panes(self) -> list[Pane]: ...
    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ...) -> PromptEnd: ...
    def read(self, pane: PaneId, lines: int, *, ansi: bool = ...) -> str: ...
    def remove_worktree(self, source: str, path: str, label: str) -> RemovedPlace: ...
    def rename_pane(self, pane: PaneId, label: str) -> None: ...
    def rename_workspace(self, workspace: str, label: str) -> None: ...
    def report_pane_metadata(self, pane: PaneId, source: str, face: term.PaneFace) -> None: ...
    def report_workspace_metadata(self, workspace: str, source: str, tokens: Mapping[str, str], clear_tokens: Iterable[str] = ...) -> None: ...
    def run(self, pane: PaneId, command: str) -> None: ...
    def send_keys(self, pane: PaneId, *keys: str) -> None: ...
    def shell_in_front(self, pane: PaneId) -> bool: ...
    def wait_ready(self, pane: PaneId, *, pause: Callable[[], object] = ..., until: Iterable[AgentStatus] = ...) -> AgentStatus: ...
    def workspaces(self) -> list[Workspace]: ...
    def worktrees(self, source: str) -> list[Place]: ...


class Gh(typing.Protocol):
    """gh の口（ghx.py）のうち、口を束（wiring.Ports.gh）か引数（gh）で受ける部品が使う物。関数の説明は ghx.py に在る。"""

    @property
    def GhError(self) -> type[Exception]: ...
    def create_pr(self, repo: str, branch: str, base: str, *, env: Mapping[str, str] | None = ...) -> str: ...
    def env_for(self, user: str, base_env: Mapping[str, str]) -> dict[str, str]: ...
    def issue_branches(self, repo: str, number: int, *, env: Mapping[str, str] | None = ...) -> list[str]: ...
    def issue_develop(self, repo: str, number: int, base: str, *, env: Mapping[str, str] | None = ...) -> None: ...
    def login(self, *, env: Mapping[str, str] | None = ...) -> str: ...
    def merged_pr_of(self, repo: str, sha: str, base: str, *, env: Mapping[str, str] | None = ...) -> int | None: ...
    def merged_prs_of(self, repo: str, sha: str, *, env: Mapping[str, str] | None = ...) -> list[tuple[int, str]]: ...
    def open_prs_onto(self, repo: str, base: str, *, env: Mapping[str, str] | None = ...) -> list[int]: ...
    def pr_for_branch(self, repo: str, branch: str, *, env: Mapping[str, str] | None = ..., base: str | None = ...) -> BranchPr | None: ...
    def pr_tip(self, repo: str, target: str | int, *, env: Mapping[str, str] | None = ...) -> tuple[str, str]: ...
    def run_failure(self, repo: str, run_id: int, lines: int = ..., *, env: Mapping[str, str] | None = ...) -> list[str]: ...
    def runs_for(self, repo: str, branch: str, sha: str, *, env: Mapping[str, str] | None = ...) -> list[Run]: ...
    def watch_run(self, repo: str, run_id: int, *, env: Mapping[str, str] | None = ...) -> Run: ...
