"""起動し直し（--move）・畳む回（--retire）・部署の会話を窓へ戻す所（convos.py）が持ち回る値の形。待ちの答えを作るのは movehold.py で、読むのは
move.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

    from typing_extensions import ReadOnly

    from companytypes import DeptPane


class CompanyRoot(typing.TypedDict):
    """会社の代表の clone だけを読む所が受ける形（companytypes.Company はこれより多くのフィールドを持つ）。"""

    root: ReadOnly[str]


class MovedCompany(CompanyRoot):
    """会話を入れ替える部署か窓口の会社のうち、--move が読むフィールド。"""

    name: ReadOnly[str]


class SeenDept(typing.TypedDict):
    """部署の窓に会話が居るかを見る所（deliver_target.window・convos.live_window）が読むフィールド。会社の木の部署（companytypes.Department）のほか、
    木に載らない PR の作業場（catchup_depts.py）も渡す。"""

    panes: ReadOnly[Sequence[DeptPane]]
    state: typing.NotRequired[ReadOnly[str]]
    head_office: typing.NotRequired[ReadOnly[bool]]


class StoppedPlace(typing.TypedDict):
    """会話を止める PR の部署の場所（movestop.stop_talk）。herdr に見えていない場所は path だけを持つ。"""

    path: ReadOnly[str]
    branch: typing.NotRequired[ReadOnly[str | None]]
    workspace: typing.NotRequired[ReadOnly[str | None]]


class Watched(typing.TypedDict):
    """待つ部署か窓口の、待った後に消えたかを見る値（movehold.watched）。"""

    place: str
    root: str
    name: str | None


class WaitAgain(typing.TypedDict):
    """移さずに待つという答え。until は次に見直す Unix 時刻、token は待ちの印（company.limit-hold）の字。held の無い答えは、前の held のまま待つ。"""

    until: float
    token: str | None
    held: typing.NotRequired[Watched]


class Launched(typing.TypedDict, total=False):
    """部署を立てたときの起動の値（属性 company.launched の JSON。書くのは rolelaunch.launch_key）のうち、convos.py が読むフィールド。"""

    model: str | None
    effort: str | None
