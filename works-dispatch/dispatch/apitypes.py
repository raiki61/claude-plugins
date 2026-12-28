"""受け口の層（api_core.py）が持ち回る値の形: 外（API・MCP）から来る要求の本文・値を返す入口（apicmds.api_entries）への頼みと答え・予約のファイル
（api_reserve.py）・答えの辞書・トークンの項目（api_tokens.py）。

どれも実行時は普通の dict で、ここは型だけを持つ。ボードのページの JS が読む答えの型 templates/board/api-answer.d.ts は、ApiAnswer から
scripts/js-types.sh が作る（直し方と、型の部品を TYPE_CHECKING の下に置かない訳は taskcore/pagetypes の頭と同じ）。
"""

from __future__ import annotations

import typing

from taskcore.ids import AskId
from taskcore.viewtypes import Lease, PublicTask
from taskcore.wordtypes import ToldStatus


class TaskBody(typing.TypedDict, total=False):
    """タスクを足す要求の本文。送る側が何を入れてもよいので、値は api_core._bad_task が見る。"""

    to: object
    title: object
    text: object
    under: object
    area: object
    single: object
    assignee: object
    id: object


class NoteBody(typing.TypedDict, total=False):
    """足しの要求の本文。値は api_core._note_bad_request が見る。"""

    text: object
    id: object


class SettleBody(typing.TypedDict, total=False):
    """問いを閉じる要求の本文。値は api_core.Core.settle が見る。"""

    why: object
    answer: object


class AskFields(typing.TypedDict):
    """形を見た後の、足すタスクの中身（同じ要求かの要約値を作る物）。"""

    to: str
    title: str
    text: str
    under: str | None
    area: str | None
    single: bool | None
    assignee: str | None


class AskRequest(AskFields):
    """入口 ask への頼み。boss は頼んだ者（トークンの名前か local）。"""

    id: str
    boss: str
    via: str


class NoteRequest(typing.TypedDict):
    """入口 note への頼み。"""

    task: str
    text: str
    boss: str
    via: str
    id: str


class SettleRequest(typing.TypedDict):
    """入口 settle への頼み。"""

    question: str
    why: str | None
    answer: str | None
    boss: str
    via: str


class EntryOut(typing.TypedDict, total=False):
    """入口の答え。rc と said（打った dispatch.py の終了の値と出力）のほかは、そのコマンドが --result に書いた値。"""

    rc: int
    said: str
    id: AskId
    status: str
    closed: int
    already: bool
    answer_to: str
    answer_status: ToldStatus


class ApiAnswer(typing.TypedDict, total=False):
    """書く口（タスク・足し・問い・取り）の答え。reason は通らなかった訳の種類、said はその文。"""

    id: str
    state: str | None
    held: str
    reason: str
    said: str | None
    retry_after: int
    task: str
    lease: Lease | None
    question: str
    already: bool
    closed: int
    answer_to: str | None
    answer_status: ToldStatus | None


class TaskAnswer(typing.TypedDict, total=False):
    """タスク 1 件を読む口の答え。requested は、ほかのタスクへ寄せた番号で引かれたときの、その番号。"""

    requested: str
    task: PublicTask
    children: list[PublicTask]
    reason: str


class TaskTree(typing.TypedDict):
    """タスクの木を読む口の答え。"""

    schema: int
    roots: list[str]
    tasks: dict[str, PublicTask]


class Reserved(typing.TypedDict, total=False):
    """予約のファイル 1 つ。kind は ask（無ければ ask と読む）か note。state から done_at は ask だけ、task・code・answer は note だけ。"""

    kind: str
    id: str
    digest: str
    token: str
    at: float
    state: str
    pid: int
    held: AskId | None
    said: str | None
    done_at: float
    task: str
    code: int
    answer: ApiAnswer


class TokenEntry(typing.TypedDict):
    """API のトークン 1 つ（tokens.toml の [[token]]。sha256 は値の要約値）。"""

    name: str
    scope: str
    sha256: str
    created: typing.NotRequired[str | None]


class ClaimStamp(typing.TypedDict):
    """部署の属性 company.claim の値（JSON）。部署が取ったタスク・取り手の名前の全体・fence・期限（taskclaim.py が書いて読む）。"""

    ask: AskId
    claimant: str
    fence: int
    until: float
