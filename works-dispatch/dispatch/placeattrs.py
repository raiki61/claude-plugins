"""フックが打たれた場所（cwd）の、部署の属性（`git config --worktree` の `company.*`）を読む既定の口（共有の部品）。

単独の入口のフック（wake_hook.py・limit_hook.py・refresh_hook.py）は ports.git を持たず、モジュールの gitx を git の口に使う。
3 本はどれも、属性を読む関数を既定の引数（attrs_of）に渡すために、同じ 2 行の `_attrs(cwd)` を持っていた（Stop フックの判定 stops.py も
同じ読みを `attrs_of or gitx.worktree_attrs` の形で持っていた）。タスク a1e13d でここに寄せた。

git の口（gitx）は、既定の引数に結ばずに、呼ぶ時にこのモジュールの gitx を引く。試験は git の偽物をここにも差す
（tests/fakegit.wire が、渡されたモジュールと一緒にこのモジュールの gitx を替える）。

場所の属性の会話（company.session）がフックの会話かの決まり（own_talk）もここに置く。同じ作業場では、部署の会話のほかに、部署の会話が
Bash から起動した入れ子の `claude -p`（takt の子など）や人が開いたほかの会話も動き、同じ属性を読む。部署の会話として振る舞う
フック（差し戻し・待ち受け・使用上限での移し・プラグインの読み直し・役の文の足し直し）は、この決まりで決めた会話にだけ働く
（2026-12-17、example-app の PR の部署で、takt の子が Stop フックに差し戻され続けた。タスク 94f04f）。
"""

from __future__ import annotations

import dataclasses
import time
import typing

import deptattrs
import gitx

if typing.TYPE_CHECKING:
    from porttypes import Payload


def read(cwd: str) -> deptattrs.Attrs:
    """場所 cwd の部署の属性（deptattrs.Attrs）。部署でない場所なら何も無い（偽の）物。"""
    return deptattrs.Attrs.of(gitx.worktree_attrs(cwd))


@dataclasses.dataclass(frozen=True)
class Sight:
    """待つ間に見直す、場所の今: 場所の部署の属性を読む口 attrs_of（read）と、今の時刻 now。待ち受けの部品は、どちらも決める直前に読む
    （待つ間に会話かほかのコマンドが属性を書き直す）。"""

    attrs_of: deptattrs.Reader = read
    now: typing.Callable[[], float] = time.time


def own_talk(attrs: deptattrs.Attrs, payload: Payload) -> bool:
    """フックの会話（payload の session_id）が、場所の属性の会話（company.session）か。属性に id が無ければ、どの会話も真
    （id を書く前の部署の会話を外さない）。id が有るなら同じ id の会話だけ。id の書き直し（/clear・compact・resume）は会話の始まりの
    フックが先に済ませるので（roleseat.renews）、ターンの途中と終わりのフックはこの決まりだけで足りる。"""
    return not attrs.session or attrs.session == payload.get("session_id")
