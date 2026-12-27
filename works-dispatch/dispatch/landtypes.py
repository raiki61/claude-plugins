"""部署の成果をメインブランチに入れる流れ（--land）と、機械窓口のツールを走らせる場所の値の形。作るのは nodes/land.py（ゲートの結末）・
nodes/landcheck.py（消す行）・nodes/tools.py（場所の扱い）で、読むのは landing.py とそこから分けた land*.py・toolplace.py。

実行時には普通の dict か組で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from companytypes import AfterCall
    from deptattrs import Attrs
    from porttypes import Run

Hunk = tuple[int, int, int, int, list[str]]   # 差分の 1 か所（古い側の始まり・数・新しい側の始まり・数・行の並び）
LandStep = typing.Literal["offer-pr", "landed", "rebase", "gate"]   # --land がすること（landing.decide）
OfferEnd = typing.Literal["made", "reused", "stacked"]              # PR を出した結末（nodes/land.py の offer_pr）
MoveStep = typing.Literal["reset", "onto"]                          # 束の写しを部署の場所で受け取る git の手（nodes/landrebase.py の adopt）
AdoptStep = MoveStep | typing.Literal["dirty"]                      # 受け取る物が在るときの手（nodes/batch.py の adopt_step）


class GateVerdict(typing.TypedDict):
    """ゲートの結末。result は green か red。run は CI のゲートだけが持つ。"""

    result: typing.Literal["green", "red"]
    run: typing.NotRequired[Run]


class TakenLine(typing.TypedDict):
    """部署のブランチが消す、ほかの部署の入れた行（landcheck.taken）。line は main での行番号。"""

    path: str
    line: int
    text: str
    commit: str | None
    subject: str | None


class ToolSpot(typing.TypedDict):
    """ツールを走らせる場所。git の worktree の 1 行（porttypes.Worktree）も、この形として渡せる。"""

    path: str
    head: str | None


class ToolLeft(typing.TypedDict):
    """場所 1 つの扱い（tools.judge・settle）。keep は残す commit、dirty は未コミットの変更か git に足していないファイルが在るか。"""

    path: str
    keep: str | None
    dirty: bool
    saved: bool   # 前の settle が中身を残し終えているか


class Checker(typing.Protocol):
    """ローカルの検証のコマンドを回す関数。(終わりの値, 出力)。"""

    def __call__(self, command: str, cwd: str, env: Mapping[str, str] | None = ..., /) -> tuple[int, str]: ...


class AfterLand(typing.Protocol):
    """push し終えた後に合図のツールを呼ぶ関数。members は束に乗った部署の属性。出す行の並びを返す。"""

    def __call__(self, rules: Sequence[AfterCall], source: str, attrs: Attrs, members: Sequence[Attrs] = ...) -> list[str]: ...
