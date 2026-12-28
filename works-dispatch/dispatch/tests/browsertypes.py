"""偽のブラウザー（board_page.js。node で動く）と受け渡す JSON の形。頼む側は board_cases.browse、答える側は board_page.js の out。

形はここにだけ書く。JS の側の型 browser-data.d.ts は、ここから scripts/js-types.sh が作る（直し方と、型の部品を TYPE_CHECKING の下に置かない訳は
taskcore/pagetypes の頭と同じ）。各フィールドの意味は board_page.js の頭のコメントに在る。
"""

from __future__ import annotations

import typing

Permission = typing.Literal["granted", "denied", "default"]   # ブラウザーの通知の許し


class Scenario(typing.TypedDict):
    """ページに見せる物と、する操作。data・updates・texts の中身は、偽のブラウザーは見ずにページへ渡す。"""

    data: object
    updates: list[object]
    permission: Permission
    storage: dict[str, str]
    texts: dict[str, object]
    click: str | None
    key: str


class Write(typing.TypedDict):
    """ページが書いた字 1 つ。"""

    step: int
    kind: typing.Literal["html", "text"]
    value: str


class Notified(typing.TypedDict):
    """ページが出したブラウザーの通知 1 つ。"""

    title: str
    body: str


class Request(typing.TypedDict):
    """ページの要求 1 つ。"""

    url: str
    method: str


class BodyMarks(typing.TypedDict):
    """終わりの時の body の属性（選んだ表示と絞り込み）。"""

    view: str | None
    owner: str | None


class Browsed(typing.TypedDict):
    """偽のブラウザーで見た結果。notificationsAfter は、読み込みと更新ごとの、その時までの通知の数。"""

    writes: list[Write]
    notifications: list[Notified]
    notificationsAfter: list[int]
    requests: list[Request]
    navigations: list[str]
    errors: list[str]
    storage: dict[str, str]
    body: BodyMarks
    eventSources: int


class Run(typing.TypedDict):
    """1 回の受け渡し（渡す物と返る物）。JS の側の型を、この 1 つから作る。"""

    scenario: Scenario
    browsed: Browsed
