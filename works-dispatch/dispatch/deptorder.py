"""部署を立てた後に、会社の作業場を仕事の流れの順へ並べ直す段（部署を立てる `deptstart.py` が呼ぶ）。並べる順の決まりは持たない（nodes/sync.py の flow_order）。

deptstart.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5）。
"""

from __future__ import annotations

import os
import typing

from nodes import role, sync
from ports import term

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from companytypes import Shape, Skill
    from porttypes import Workspace
    from wiring import Ports


def order_company(source: str, skills: Sequence[Skill], shape: Shape, ports: Ports) -> list[str]:
    """立てた部署の会社の作業場を、仕事の流れの順に並べ直す（sync.flow_order。herdr は新しい作業場を後ろに足すので、always の部署を
    立てたときは前へ動かす）。ほかの会社の作業場は、会社の印を外して渡し、動かさない。並べ直せなかった訳の注記の並び。"""
    root = os.path.realpath(source)
    try:
        listed: list[Workspace] = [w if (r := w.get("repo_root")) and os.path.realpath(r) == root else {**w, "repo_root": None}
                  for w in ports.term.workspaces()]
    except term.Error as e:
        return [f"作業場を流れの順に並べられなかった（{term.NAME} を読めない: {e}）"]
    def seat_of(path: str) -> tuple[str | None, str | None]:
        attrs = ports.attrs(path)
        return role.seat(attrs, skills, shape), attrs.name
    done = sync.apply_order(sync.flow_order(listed, seat_of, lambda r: skills), ports.term)
    return [f"作業場を流れの順に並べられなかった（{x['detail']}）" for x in done if x["status"] == "failed"]
