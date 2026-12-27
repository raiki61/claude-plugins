"""部署の今の形（順番待ちが止まっているか・窓に会話が居るか・結果報告していないタスクが在るか）の見立ての形。作るのは unstick.py で、読むのは
nudges.py・treeasks.py・treelines.py・catchup_depts.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from typing_extensions import ReadOnly

    from deptattrs import Attrs


# 部署の今の形（unstick.dept_state の 1 つ目。意味はその説明）
StuckForm = typing.Literal["stalled", "wait_blocks", "held"]
DeptForm = StuckForm | typing.Literal["away_done", "away_waiting", "away", "idle_waiting", "idle_holder", "fine"]
SeatForm = typing.Literal["desk_other", "dept_other", "desk_no_window", "desk_unknown"]   # 席の会話が居ない部署の窓（unstick.seat_state）


class DeptLook(typing.TypedDict, total=False):
    """部署の行のうち、今の形を決めるのに読むフィールド。読むだけなので、部署の行（companytypes.Department）も、属性だけの物も渡せる。"""

    attrs: ReadOnly[Attrs]
    talk_gone: ReadOnly[bool]
    head_office: ReadOnly[bool]


class DeptSeen(typing.TypedDict, total=False):
    """unstick.dept_state に渡す見立て。順番待ちの止まり方（unstick.stuck_facts。wait_blocks は (タスク番号, 回答待ちの訳)、held は待ち受けが
    渡さない訳）に、窓は在るのに会話が居ないか（talk_away）と順番待ちの件数を足した物。"""

    stalled: bool
    wait_blocks: tuple[str, str] | None
    held: str | None
    talk_away: bool | None
    queue: int | None


class DeptState(typing.TypedDict):
    """部署の今の形の値（unstick.dept_state の 2 つ目）。種類ごとに足す物は、種類が分かった所でだけ読む。"""

    task: str | None
    waiting: bool
    waiting_why: str | None
    away: bool
    queue: int
    holder_gone: typing.NotRequired[bool]        # ここから 3 つは stalled だけ
    seat_vacant: typing.NotRequired[bool]
    session: typing.NotRequired[SessionId | None]
    blocks: typing.NotRequired[list[str]]        # wait_blocks だけ
    why: typing.NotRequired[str]                 # held だけ
