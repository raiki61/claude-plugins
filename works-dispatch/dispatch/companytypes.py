"""会社の形（.claude/company.toml）を読んだ物と、それに今の部署を合わせた会社の木の形。作るのは roleload.load（Shape）・nodes/tree.py（Info・Company）・
nodes/land.py（LandRules）で、ほかはフィールドだけを読む。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId, SessionId
    from porttypes import AgentStatus
    from deptattrs import Attrs
    from taskcore.logs import InboxDir
    from stucktypes import DeptForm, DeptState
    from waketypes import LongWait

Settings = dict[str, typing.Any]   # Claude Code の設定（--settings）の表。中身の形は Claude Code が決める


class PropertySchema(typing.TypedDict, total=False):
    """ツールの入力の鍵 1 つの JSON Schema（nodes/tools.py の PROPERTY_KEYS）。"""

    type: str | list[str]
    title: str
    description: str


class ToolSchema(typing.TypedDict, total=False):
    """ツールの入力の JSON Schema のうち、入力の検査（nodes/tools.py の check_input）が読む鍵。形は同じファイルの schema_problems が確かめる。"""

    type: str
    title: str
    description: str
    properties: dict[str, PropertySchema]
    required: list[str]
    additionalProperties: bool


class Tool(typing.TypedDict):
    """役のツール（[[roles.tools]]）。"""

    name: str
    title: str | None
    description: str | None
    inputSchema: ToolSchema
    command: str
    paths: list[str]
    fallback_role: str


Lifetime = typing.Literal["per-ask", "until-idle", "always"]   # 部署の寿命（nodes/role.py の LIFETIMES）


class Role(typing.TypedDict):
    """役 1 つ（[[roles]]）。書いていないフィールドは None。"""

    name: str
    instructions: str | None
    model: str | None
    effort: str | None
    account: str | None
    settings: Settings | None
    deliver: list[str] | None
    deliver_check: str | None
    ask_check: str | None
    lifetime: Lifetime | None
    context: str | None
    rent_or_buy: bool | None
    machine: bool
    tools: list[Tool]
    holders: list[str] | None
    ask_holders: list[str] | None
    odd: list[str]


class Shape(typing.TypedDict):
    """会社の形の役の側（roleload.load）。former は前の役の名前 → 今の役の名前。"""

    roles: dict[str, Role]
    builtin: dict[str, Role]
    gh_user: str | None
    shared: str | None
    default_role: str | None
    desk_role: str | None
    note_check: str | None
    note_check_bad: str | None
    former: dict[str, str]
    problems: list[str]


class Start(typing.TypedDict):
    """受け持ちの起動方法（[skills.start]。nodes/start.py）。"""

    report_to: str
    brief: str | None
    text: str | None
    every: str | None
    by: list[str] | None


class Skill(typing.TypedDict):
    """受け持ち 1 つ（[[skills]]）。"""

    id: str | None
    name: str
    description: str | None
    role: str | None
    model: str | None
    effort: str | None
    settings: Settings | None
    account: str | None
    rent_or_buy: bool | None
    paths: list[str] | None
    start: Start | None
    lifetime: Lifetime
    account_wish: typing.NotRequired[str | None]    # ここから下は --tree が足す
    ask: typing.NotRequired[str | None]
    last_started: typing.NotRequired[float | None]
    next_start: typing.NotRequired[float | None]


class Info(typing.TypedDict):
    """会社の情報（nodes/tree.py の read_info）。source は origin・repo・settings のどれか（会社の形が無ければ None）、text は読んだ中身。"""

    source: str | None
    path: str | None
    text: str | None
    name: str | None
    description: str | None
    desk: str | None
    skills: list[Skill]
    problems: list[str]
    notes: list[str]
    keys: list[str]


class DeptPane(typing.TypedDict):
    """部署のペイン。"""

    pane_id: PaneId
    label: str | None
    agent: str | None
    agent_status: AgentStatus | None
    agent_session: SessionId | None


class DeptSession(typing.TypedDict):
    """部署の会話（会話の一覧の 1 件から写した物）。"""

    id: JobId | None
    sessionId: SessionId | None
    name: str | None
    account: str | None
    kind: str | None
    state: str | None
    status: str | None
    cwd: str | None


class Department(typing.TypedDict):
    """部署（git worktree）1 つ。本社は head_office が真。"""

    path: str
    branch: str | None
    head_office: bool
    workspace: str | None
    state: str
    session: DeptSession | None
    sessions: int
    talk_gone: bool
    panes: list[DeptPane]
    attrs: Attrs
    role: str | None
    seat: str | None
    account: str | None
    name: str | None
    boss: str | None
    tool_place: typing.NotRequired[bool]            # ツールの一時の場所（nodes/tree.py が付ける）
    talk_away: typing.NotRequired[bool | None]      # 窓は在るのに会話が居ない（shapes.py が足す）。ここから下は --tree だけで、残りは treeasks.annotate が足す
    queue: typing.NotRequired[int]
    queue_dir: typing.NotRequired[str | None]
    dept_state: typing.NotRequired[tuple[DeptForm, DeptState]]
    no_talk_id: typing.NotRequired[bool]
    long_wait: typing.NotRequired[LongWait | None]
    finish_stuck: typing.NotRequired[LongWait | None]


class ToolRow(typing.TypedDict):
    """--tree に出す、役のツール 1 件（treeasks.annotate）。misses は片づかなかった回数、account は片づかないときに先に使うアカウント。"""

    role: str
    name: str
    title: str | None
    fallback_role: str
    machine: bool
    misses: int
    account: str | None


# from は Python の予約語で、クラスの形では書けない
_AskFrom = typing.TypedDict("_AskFrom", {"from": "str | None"})


class AskRow(_AskFrom):
    """--tree に出す、まだ閉じていないタスク 1 件（treeasks.asks_of）。"""

    id: str
    at: float | None
    to: str | None
    state: str
    title: str | None


class Desk(typing.TypedDict):
    """会社の窓口（nodes/tree.py の contacts）。"""

    name: str
    role: str | None
    ask: str
    model: typing.NotRequired[str | None]
    effort: typing.NotRequired[str | None]


class Company(typing.TypedDict):
    """会社（リポジトリ）1 つと、その部署。"""

    root: str
    name: str
    info_source: str | None
    info_path: str | None
    description: str | None
    skills: list[Skill]
    desk_of: str | None
    problems: list[str]
    departments: list[Department]
    desk: typing.NotRequired[Desk | None]
    tools: typing.NotRequired[list[ToolRow]]        # ここから下は --tree だけ（treeasks.annotate が足す）
    inbox: typing.NotRequired[InboxDir | None]
    health: typing.NotRequired[list[str]]
    asks: typing.NotRequired[list[AskRow]]


class AfterCall(typing.TypedDict):
    """メインブランチに入れた後に呼ぶツール（[[land.after]]）。"""

    role: str
    tool: str
    input: dict[str, typing.Any]


LandField = typing.Literal["mode", "gate", "check", "main", "pr_check", "verify"]   # [land] の、役ごとに替えられる文字列の項目（nodes/land.py の FIELDS）


LandMode = typing.Literal["ff-after-ci", "pr", "none"]   # 取り込み方（[land] の mode）


class LandRules(typing.TypedDict):
    """メインブランチに入れる決まり（[land]。nodes/land.py の read_rules）。"""

    mode: LandMode
    gate: str | None
    check: str | None
    main: str | None
    pr_check: str | None
    verify: str | None
    queue: str | None
    batch: int
    after: list[AfterCall]
    baselines: list[str]
    problems: list[str]


class Own(typing.TypedDict):
    """部署だけのモデルと effort（rolelaunch.own_of が属性から読む。会社の形の値より先に効く）。"""

    model: str | None
    effort: str | None


class Keepalive(typing.TypedDict):
    """部署か窓口の keepalive（rolelaunch.keepalive_for）。every は間隔、ttl はキャッシュの寿命（どちらも秒）、limit は続けて送る本数の上限。"""

    every: int
    text: str
    ttl: int
    limit: int
