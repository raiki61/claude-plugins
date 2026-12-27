"""部署を立てる・起動する・表示をそろえる段が持ち回る値の形。場所の値を作るのは nodes/provision.py、ペインに打った結末は
nodes/launch.py と nodes/turn.py、表示に付ける物は nodes/sync.py で、読むのは deptstart.py・catchups.py・shapes.py・reorg.py などの流れ。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing_extensions import ReadOnly


class BranchRow(typing.TypedDict):
    """場所を作るか使い直すかの見立て（provision.would）が読む、割り振りの行のフィールド。"""

    head: str | None
    fork: bool


class PlaceRow(BranchRow):
    """PR か issue の場所を用意する（provision.prepare）ときに読む、割り振りの行のフィールド。sent_head は前に送った時の head。"""

    number: int
    sent_head: typing.NotRequired[str | None]


class AssignedRow(PlaceRow):
    """割り振りの控え（plan の JSON）の行のうち、provision を単独で打ったときに 1 件を選ぶのに読むフィールド。"""

    outcome: str


class TaskPlaceRow(typing.TypedDict):
    """部署の場所を用意する（provision.prepare_task）ときに読むフィールド。label は作業の名前。"""

    head: str | None
    label: str


class Prepared(typing.TypedDict):
    """用意した場所（provision.prepare・prepare_task）。status は ready・branch_busy・provision_failed のどれかで、path・pane・workspace は ready の
    ときだけ在る。number は部署の場所では None。"""

    number: int | None
    branch: str | None
    path: str | None
    pane: str | None
    workspace: str | None
    created: bool
    status: str
    detail: str | None


class MovedSpot(typing.TypedDict):
    """起動し直せるかの見立て（provision.task_blockers）が読む、部署のフィールド。"""

    head_office: bool
    branch: str | None


class MainLag(typing.TypedDict):
    """作業場のブランチと origin のメインブランチの差（provision.lag）。ahead はメインブランチに無い commit の数、behind は足りない commit の数。"""

    main: str
    ahead: int
    behind: int


class MainFollowed(MainLag):
    """メインブランチの先頭へ進めた結末（provision.follow_main）。startup は、替わったファイルのうち会話が起動するときにしか読まない物
    （比べられなければ None）。"""

    status: str
    startup: list[str] | None


class CommandRef(typing.TypedDict):
    """会話を起動するときに読む、アカウントの起動のコマンド。"""

    command: str


class LaunchRow(typing.TypedDict):
    """会話を起動する（launch.start_background・attach）ときに読むフィールド。label はペインの名前。"""

    account: ReadOnly[CommandRef]
    label: typing.NotRequired[str]


class PaneResult(typing.TypedDict):
    """ペイン 1 つに打った・書いた結末（launch・turn.send・sync.apply）。"""

    pane: str
    status: str
    detail: str | None


class WorkspaceResult(typing.TypedDict):
    """作業場 1 つに書いた結末（sync.apply_workspaces・apply_order）。"""

    workspace: str
    status: str
    detail: str | None


class PaneOp(typing.TypedDict):
    """ペイン 1 つに付ける物（sync.op）。label は付け直さないなら None。"""

    pane: str
    label: str | None
    display_agent: str | None
    title: str | None
    tokens: dict[str, str]
    clear_tokens: list[str]


class WorkspaceOp(typing.TypedDict):
    """作業場 1 つに付ける物（sync.workspace_ops・kind_op）。seat は席のキー。付け直さない物は None。"""

    workspace: str
    label: str | None
    seat: str | None


class WorkspaceMove(typing.TypedDict):
    """作業場 1 つの動かし方（sync.flow_order）。index は動かした後の並びの位置。"""

    workspace: str
    index: int
    label: str | None


class TalkRef(typing.TypedDict):
    """部署を頼んだ会話（依頼元）のアカウントと名前。分からなければ None。"""

    account: str | None
    name: str | None


class BossRef(typing.TypedDict, total=False):
    """後継を引く（nodes/handover.successor）ときに渡す、属性に在る依頼元。"""

    name: typing.Required[str | None]
    session: str | None
    account: str | None
    pane: str | None


class AgentPlace(typing.TypedDict):
    """サブエージェントの作業場の片付けの 1 行（nodes/agentplaces.py の rows）。reason は残す訳（消してよければ None）。"""

    path: str
    branch: str | None
    head: str | None
    removable: bool
    reason: str | None


class AgentRemoved(typing.TypedDict):
    """サブエージェントの作業場を消した結末（nodes/agentplaces.py の remove）。"""

    path: str
    removed: bool
    branch_deleted: bool
    detail: str | None
