"""タスク・結果報告の宛先と、--ask の流れが持ち回る値の形。宛先を作るのは deliver_target.py（find_target）、結び忘れの規則は goals.py（for_ask）、
タスクの行の結び付きと依頼元の属性は askflow.py・askboss.py で、読むのは askflow.py・delivers.py・queues.py などの流れ。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Mapping

    from companytypes import Company, Department
    from rounds import Round

    Marks = dict[str, str | None]   # 部署の属性に書く物（`-` の名前 → 値。None は消す）。名前で 1 つ読むときは deptattrs.Attrs.of で直す


class Target(typing.TypedDict):
    """宛先を引いた結果。department は届ける部署（None なら新しく立てる）、role は役で宛てたときの役か部署の属性の役。"""

    company: Company
    department: Department | None
    role: str | None
    asked: typing.NotRequired[str]      # 頼まれたときだけ立てる受け持ちの名前
    per_ask: typing.NotRequired[bool]   # タスクごとに別の部署を立てる受け持ちか
    via: typing.NotRequired[str]        # ほかの会社の窓口へ回したときの、その訳


class GoalRule(typing.TypedDict):
    """入口の --ask の結び忘れの規則（goals.for_ask）。goal は --under の目標、area は --area の領域で、inbox と area_inbox は結びの行を書く受信箱。"""

    required: bool
    goal: str | None
    title: str | None
    inbox: InboxDir | None
    single: bool
    area_required: bool
    area: str | None
    area_title: str | None
    area_inbox: InboxDir | None


class StartDept(typing.Protocol):
    """部署を立てる道（deptstart._task）。返すのは終了の値。extra_attrs の ask（タスク番号）は、立てた部署にタスクが届いた（か、届いていないと言い切れない）ときだけ、その作業場の
    属性 company.ask に残る。届いたかは終了の値でなくこの属性で見る。"""

    def __call__(self, rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = ..., tail: Callable[[str], str] | None = ...,
                 refreshed: bool = ...) -> int: ...
