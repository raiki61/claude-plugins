"""searchgate が 1 つのコマンドの検査で読む量の上限と、読んだ量(SPENT)。上限を超えたら読み切れないとして止める(時間切れは通すため)。

SPENT は部品の間で同じ 1 つの Spent を共有する。入れ替えずに中身だけを替える(入口の check_command の頭で 0 に戻す)。
"""
from __future__ import annotations

import dataclasses


PLACES_MAX = 32   # 1 つのコマンドが走りうる cwd を覚える数の上限(cwds_here)

PARALLEL_MAX = 64   # parallel の ::: の値の組を、組ごとに入れて見る数の上限(parallel_lines)

# 1 つのコマンドで、繰り返しの回の中身をたどったコマンドの数(_heads)と、cd の行き先を場所ごとに引く数(_walk)の上限。超えたら読み切れないと
# して止める(入れ子の繰り返しの cd で場所が増え続けると掛け算で増え、時間切れは通す。5 重の `for …; do cd d; done` で 38 万・1.3 秒。
# 上限で止めるまで 1.5 秒ほど)
WALKS_MAX = 400000

DESTS_MAX = 200000

# 1 つのコマンドの検査で、$( )・bash -c・eval などの中身を読み直した字の数(1 回ごとに READ_COST を足す。reads)と、_walk が
# たどったコマンドの数(cd では場所 1 つごとに STEP_COST を足す。steps)の上限。超えたら読み切れないとして止める。中身は外の
# コマンドの走りうる cwd ごとに読み直すので、入れ子の $( ) ごとに掛け算で増える(7 段の `[ -d a ] && cd a; … echo $(…)` で 2 分。
# 時間切れは通す)。集めたコマンド(3 万 4 千本)で最も多いのは reads が 2 千 3 百・steps が 1 千 7 百ほど。上限で止めるまで
# reads は 1 秒・steps は 5 秒ほど(steps は、cd の無い 7 千ほどのコマンドを並べた 1 本で上限に当たる)
READS_MAX = 3000000

# 閉じない置換の後ろで、中身の終わりの候補として切る " の数(この先は ) の後ろの次の " だけで切る)
CUT_QUOTES = 16

READ_COST = 200

STEPS_MAX = 25000000

STEP_COST = 20

# 読んだ数(reads・steps と、回の中身をたどった数 walks〔_heads で、上の WALKS_MAX まで〕)。中身を読み直すたびに Scope が新しく
# 作られるので、1 つのコマンドの検査の全体で数える(前は walks を Scope ごとに数え、入れ子の $( ) ごとに上限が新しくなっていた)。
# 外の検査(check_command の depth 0)の頭で 0 に戻す


@dataclasses.dataclass
class Spent:
    """1 つのコマンドの検査で読んだ量。"""

    reads: int = 0
    walks: int = 0
    steps: int = 0

    def reset(self) -> None:
        self.reads = self.walks = self.steps = 0


SPENT = Spent()


def _shallow(places: list[str | None]) -> list[str | None]:
    """場所の列を PLACES_MAX 個までにする。走るとは限らない cd が続くと場所は倍々に増える(20 個で時間切れになり、時間切れは
    通す)。広い場所は浅いので、浅い物から残す。"""
    if len(places) <= PLACES_MAX:
        return places
    return sorted(places, key=lambda p: len(p or ""))[:PLACES_MAX]
