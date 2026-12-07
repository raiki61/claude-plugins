"""フックが打たれた場所（cwd）の、部署の属性（`git config --worktree` の `company.*`）を読む既定の口（共有の部品）。

単独の入口のフック（wake_hook.py・limit_hook.py・refresh_hook.py）は ports.git を持たず、モジュールの gitx を git の口に使う。
3 本はどれも、属性を読む関数を既定の引数（attrs_of）に渡すために、同じ 2 行の `_attrs(cwd)` を持っていた（Stop フックの判定 stops.py も
同じ読みを `attrs_of or gitx.worktree_attrs` の形で持っていた）。タスク a1e13d でここに寄せた。

git の口（gitx）は、既定の引数に結ばずに、呼ぶ時にこのモジュールの gitx を引く。試験は git の偽物をここにも差す
（tests/fakegit.wire が、渡されたモジュールと一緒にこのモジュールの gitx を替える）。
"""

import gitx


def read(cwd):
    """場所 cwd の部署の属性（gitx.worktree_attrs の返し）。部署でない場所なら空の dict。"""
    return gitx.worktree_attrs(cwd)
