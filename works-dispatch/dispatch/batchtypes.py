"""束（1 回のゲートでまとめて入れる部署のブランチの組）の値の形。札の事実を作るのは landbatch.py、束の控えを書くのは nodes/landqueue.py で、
読むのは nodes/batch.py と landbatch.py・wake_handoff.py・landafter.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from deptattrs import Attrs
    from porttypes import Place


class TicketFacts(typing.TypedDict, total=False):
    """束ね役の後ろに待つ札 1 つの事実。部署の場所が分からない札は branch から下を持たない。original と stacked は重ねた後に足す。"""

    ticket: typing.Required[str]
    who: tuple[str, str] | None
    alive: bool
    name: str
    path: str | None
    branch: str
    place: Place
    attrs: Attrs
    head: str
    landed: bool
    unadopted: bool
    same: bool
    clean: bool
    suspect: bool
    original: str
    stacked: str


class BatchRow(typing.TypedDict, total=False):
    """束の控えの顔ぶれ 1 つ。original は重ねる前の先頭、stacked は写し。"""

    ticket: str
    name: str
    branch: str
    original: str
    stacked: str


class BatchRecord(typing.TypedDict, total=False):
    """緑の束の控え（batches/<札の名>.json）。"""

    leader: str
    main_before: str
    candidate: str
    members: list[BatchRow]
