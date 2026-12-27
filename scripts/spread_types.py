"""配るツール（scripts/spread-plugins.py）の部品が返す行の形（TypedDict）。型だけを置く（使われないコードの検査 vulture は、辞書の鍵を
使う所を見ないので、ルートの vulture.toml がこのファイルを外す）。"""

import typing

__all__ = ["PruneStep", "Step", "Talk"]


class Step(typing.TypedDict):
    """1 つの手の結果（作るのは spread_steps.step。種類 kind の一覧もそこに在る）。"""
    account: str | None          # アカウントの名前（どのアカウントの物でもなければ None）
    kind: str
    text: str
    failed: bool
    id: typing.NotRequired[str]  # kind が left の行だけが持つ


class PruneStep(Step, total=False):
    """片付けの行。まとめの行と飛ばした行だけが、下のフィールドも持つ（spread_prune.py の頭の「返す行」）。"""
    removed: int
    freed: int
    kept: dict[str, int]
    skipped: bool


class Talk(typing.TypedDict):
    """1 つの会話の行（作るのは spread_talks.talk）。"""
    kind: str
    text: str
    failed: bool
