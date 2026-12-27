"""電話への通知が持ち回る値の形。作るのは notify.py で、読むのは notify.py と boardsnap.py・boardhttp.py。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing


class NotifyConfig(typing.TypedDict):
    """notify.toml と NTFY_BASE から作った通知の設定。"""

    base: str
    topic: str
    token: str | None
    click_base: str | None


class NoticeEvent(typing.TypedDict):
    """知らせる出来事 1 つ。まとめの 1 通は key・task・short が無い値（None）。"""

    key: str | None
    kind: str
    priority: int
    task: str | None
    short: str | None
    title: str
    text: str


class NtfyAction(typing.TypedDict):
    """通知に付けるボタン（https://docs.ntfy.sh/publish/#action-buttons ）。"""

    action: str
    label: str
    url: str


class NtfyBody(typing.TypedDict):
    """ntfy に POST する 1 通の JSON（https://docs.ntfy.sh/publish/#publish-as-json ）。click と actions は click_base を書いたときだけ。"""

    topic: str
    title: str
    message: str
    priority: int
    click: typing.NotRequired[str]
    actions: typing.NotRequired[list[NtfyAction]]
