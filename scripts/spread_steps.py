"""配るツール（scripts/spread-plugins.py）の部品が分け合う形: 外のコマンドの起動と、1 つの手の結果の行。"""

import subprocess
import typing
from collections.abc import Mapping

__all__ = ["Runner", "Step", "run", "step"]


class Runner(typing.Protocol):
    """run と同じ形の起動の口（部品に runner として渡す物）。"""

    def __call__(self, argv: list[str], env: Mapping[str, str] | None = None) -> tuple[int, str]: ...


class Step(typing.TypedDict):
    """1 つの手の結果（作るのは step）。"""
    account: str | None          # アカウントの名前（どのアカウントの物でもなければ None）
    kind: str
    text: str
    failed: bool
    id: typing.NotRequired[str]  # kind が left の行だけが持つ


def run(argv: list[str], env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """外のコマンドを起動して待つ。(終了の値, 標準出力と標準エラーを繋いだ字)。部品には runner として渡し、試験は偽物に替える。"""
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def step(account: str | None, kind: str, text: str, failed: bool) -> Step:
    """1 つの手の結果。成否と種類はフィールドで持ち、text は人に見せるだけ（後で text を読んで分岐しない）。
    kind は marketplace-update・mend・list・offered・left・install・update・version・main・talk・reload・prune のどれか。
    left（入っているが clone の一覧に無いので update しなかった物）だけは、その id を id のフィールドに持つ。"""
    return {"account": account, "kind": kind, "text": text, "failed": failed}
