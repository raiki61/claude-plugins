"""アカウントを読む側が要るフィールドと、入れたプラグインの控えの項目と、使用率の取り直し・アカウントの選びの答えの形。アカウントを作るのは
config.py（Account）と limits_store.py（Snap）、控えを書くのは Claude Code で、読むのは termsettings.py・limits_store.py・limits_tabbar.py・
limits_entry.py・installed.py。答えを作るのは limits_probe.py・limits.py・nodes/accounts.py（選ぶ順の行は ranking.Row）。

ここは型だけを持つ。
"""

from __future__ import annotations

import typing


class AccountLike(typing.Protocol):
    """使用率の表示と写しが読むアカウントのフィールド（設定の Account と、写しの Snap の両方が持つ）。"""

    @property
    def name(self) -> str: ...

    @property
    def command(self) -> str | None: ...

    @property
    def config_dir(self) -> str | None: ...

    @property
    def keychain_service(self) -> str | None: ...

    @property
    def limits(self) -> bool: ...

    @property
    def plan(self) -> str | None: ...

    @property
    def token_file(self) -> str | None: ...


class InstallEntry(typing.TypedDict, total=False):
    """入れたプラグインの控え（installed_plugins.json）の項目のうち、読む側が installPath の在ることを確かめた物。"""

    installPath: typing.Required[str]
    scope: str


class Probed(typing.TypedDict):
    """アカウント 1 つの使用率の取り直しの結果（limits_probe.probe_all）。result は ok・fresh・failed・over_budget のどれか。"""

    result: typing.Literal["ok", "fresh", "failed", "over_budget"]
    reason: str | None


class AccountPlace(typing.TypedDict):
    """アカウントの設定のフォルダの在りかだけを読む所が受ける形（割り当ての行はこれより多くのフィールドを持つ）。"""

    config_dir: str | None


class NamedPlace(AccountPlace):
    """設定のフォルダに名前を添えた形（--move が窓口の移る先を渡す。movelaunch._desk_ready）。"""

    name: str


class FailNote(typing.TypedDict, total=False):
    """使用率の取り直し（probe-failed-<名前>.json。limits_probe.py）かタブバーの表示（limits_entry.py）の失敗の控え。"""

    at: float
    reason: str


class Unchecked(typing.TypedDict):
    """使用率を確かめられなかったアカウント（nodes/accounts.py の unchecked）。since は使った控えの Unix 時刻。"""

    name: str
    reason: str | None
    since: int | None


class Pick(typing.TypedDict):
    """nodes/accounts.py --pick の選んだ 1 件。"""

    name: str
    command: str
    config_dir: str | None
    why: str


class MoveChoice(typing.TypedDict):
    """ほかのアカウントへ移すかの答え（nodes/accounts.py の early）。to は移る先で、移さないなら None。"""

    to: str | None
    why: str
    kind: typing.Literal["wish", "hours", "limit", "move", "soon", "heavy", "none", "bad", "hours_none"]


class Overview(typing.TypedDict):
    """アカウントの一覧の 1 件（nodes/accounts.py の overview）。models はモデルの別名 → 読み替え先。"""

    name: str
    named_only: bool
    max_open: int
    limits: bool
    hours: str | None
    models: dict[str, str]


class PlanInfo(typing.TypedDict):
    """アカウントのプラン（limits.plan_of）。tier が None なら reason に訳が入る。source は tier の出どころ（record か told）。"""

    name: str
    tier: str | None
    type: str | None
    fetched_at: str | None
    source: typing.Literal["record", "told"] | None
    told: str | None
    record: str
    reason: str | None


class LoginRecord(typing.TypedDict, total=False):
    """Claude Code のログインの記録（.claude.json の oauthAccount）のうち、プランを読む所が見るフィールド。
    プランと時刻は、読む側が形を確かめてから使う。"""

    organizationRateLimitTier: object
    organizationType: str | None
    profileFetchedAt: object   # ミリ秒
