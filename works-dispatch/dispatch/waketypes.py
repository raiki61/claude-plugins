"""待ち受け（wake_*.py）と順番待ちが持ち回る値の形: フックが張る待ち受けの席（wake_hook.plan・wake_vacant.vacant_plan）、受信箱の wake/ に書く印
（wakemark.claim）と控え（wakestate・wake_vacant）、順番待ちの件に足した控え。

どれも実行時は普通の dict で、フィールドの名前と値の型は型の検査（scripts/typecheck.sh）が見る。ここは型だけを持つ。印と控えはファイルの JSON で、
前の版が書いた物はフィールドが無いことがあるので、読む側は .get で読む。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, JobId, SessionId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    import subprocess
    from collections.abc import Callable
    from taskcore.viewtypes import ConsultReply
    from taskcore.wordtypes import CompactStatus, WarmStatus


class WakeHere(typing.TypedDict):
    """場所だけを読む所が受ける形（会社の形を引く wake_compact.forced_line など）。"""

    cwd: str


class WakeTalk(WakeHere):
    """会話の居る場所: 作業場・会社の受信箱・会話の id。"""

    inbox: InboxDir
    session: SessionId | None


class WakePlan(WakeTalk):
    """待ち受けの席（wake_hook.plan の返し。席の空いた本社の待ち受けは wake_vacant.vacant_plan）。owner は待ち受けを起動した会話の処理の番号。"""

    root: str
    place: GitDir                                             # 部署の worktree の git の置き場
    names: list[str]                                       # 待つ宛先
    owner: int
    company: str
    adopt: typing.NotRequired[bool]                        # 会話が替わったので属性の会話の id を書き直す
    job: typing.NotRequired[JobId | None]
    bare: typing.NotRequired[bool]
    since: typing.NotRequired[dict[str, int] | None]       # 継いだ宛先 → ログの位置
    desk: typing.NotRequired[str | None]                   # ここから下は席の空いた本社だけ
    seat: typing.NotRequired[str | None]
    vacant: typing.NotRequired[bool]


class WakeMark(typing.TypedDict, total=False):
    """待ち受けの印（wake/<場所の鍵>.json）。_mtime は印の更新の時刻で、読む側が足す（ファイルには無い）。"""

    names: list[str]
    session: SessionId | None
    owner: int | None      # 印を書いた待ち受けの親（会話の処理）の番号
    pid: int
    token: str
    place: GitDir
    since: float | None
    parks: bool
    _mtime: float | None


class WaitNote(typing.TypedDict, total=False):
    """裏の処理を残して終えたターンの控え（wakestate.waiting_note）。kept は keepalive を送った印。"""

    session: SessionId | None
    ask: AskId | None
    tasks: list[str]
    at: float
    transcript: str | None
    pos: int | None
    kept: bool


class WarmKept(typing.TypedDict, total=False):
    """keepalive の控え（wakestate.warm_note）。"""

    session: SessionId | None
    tasks: list[str]
    sent: int
    stopped: bool
    spent: float


class CompactKept(typing.TypedDict, total=False):
    """compact の判断の控え（wakestate.compact_note）。"""

    session: SessionId | None
    asked: bool
    deferred: int
    ending: bool
    judged: bool
    forced: bool


class IdleWait(typing.TypedDict):
    """裏の処理を残したまま動いていない会話の、待ち始めた時刻と裏の処理の数（wakestate.idle_wait）。"""

    at: float
    tasks: int | None


class LongWait(typing.TypedDict):
    """長い待ちか、畳まれずに残った部署の、ターンの終わりの時刻と裏の処理の数（wakestate.long_wait・finish_stuck）。"""

    since: float
    tasks: int | None


class VacantState(typing.TypedDict, total=False):
    """席の空いた本社の待ち受けの控え（wake_vacant）。"""

    token: str
    session: SessionId | None
    owner: int
    pid: int
    since: float
    pos: int
    told: list[str]


# from は Python の予約語で、クラスの形では書けない
_NoteFrom = typing.TypedDict("_NoteFrom", {"from": "str"})


class ItemNote(_NoteFrom):
    """順番待ちの件に後から打った足し 1 つの控え（--note。says.py が足す）。"""

    id: AskId
    file: str
    at: float


Verdict = tuple[typing.Literal["wake"], str] | tuple[typing.Literal["end", "hold"], None]   # ターンの終わりの確かめの答え: ("wake", 会話に渡す字)・("end", None)・("hold", None)（nodes/wake.py の Asks）
WakeEdge = tuple["AskId", str, str, str]   # 回答待ちの輪の線: (タスク番号, 頼んだ部署の名前, 積まれた部署の名前, 積まれた部署の場所)



class TurnMark(typing.TypedDict, total=False):
    """ターンの終わりの判断を、送る時刻の判断と分けるログの印。"""

    when: str


class WarmExtra(TurnMark, total=False):
    """keepalive の行（watch.jsonl）に、送った・止めた・送らなかったの別で足すフィールド（wake_compact.warm_log）。"""

    status: WarmStatus
    detail: str | None
    reply: str
    answer: ConsultReply
    compact: str | None
    sent: int
    spent: float
    limit: int
    reason: str | None
    fixed: str | None
    unpriced: str


class CompactExtra(TurnMark, total=False):
    """compact の行（受信箱のログ）に、印のコマンドの判断か、打った口の別で足すフィールド（wake_compact.compact_log）。"""

    status: CompactStatus
    mouth: str
    focus: bool
    worth: bool | None
    why: str | None
    context: int | None
    reason: str | None
    spent: float | None
    compact_cost: float | None


class WakeOut(typing.Protocol):
    """会話を再開させる字の書き先（標準エラーと wake_wait.WithRole）。"""

    def write(self, text: str, /) -> object: ...

    def flush(self) -> object: ...


class Ending(typing.Protocol):
    """切り離して走らせたコマンドの終わりを見る口（Popen と wake_spawn の _DoneFile）。終わっていなければ None。"""

    def poll(self) -> int | None: ...


if typing.TYPE_CHECKING:
    Spawn = Callable[..., subprocess.Popen[typing.Any]]   # 処理を起動する口（subprocess.Popen と同じ引数で呼ぶ）


class Restart(typing.Protocol):
    """会話を起動し直す口（wake_spawn.restart_first）。起動し直したら真。"""

    def __call__(self, got: WakePlan, key: str, /, light: bool = ...) -> bool: ...
