"""待ち受けの印（受信箱の wake/<場所の鍵>.json）とタスクの錠: 印を書く・消す・生きた会話の印を探す・待ち受けが動いているか。
控えは wakestate、順番待ちは wakequeue が持ち、ここは持たない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import time
import typing
import uuid

from ports import chat_proc
from kit import filex, procx
import wakenames
import wakestate

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Iterator, Mapping
    from contextlib import AbstractContextManager
    from waketypes import WakeMark

FRESH = 15.0        # 送る側が待ち受けを居ると見る、印の更新からの秒
SLACK = 2.0         # 処理の起きた時刻（ps の etime は秒の刻み）と印を書いた時刻の比べの遊び
MARK_NAME = re.compile(r"[0-9a-f]{16}\.json")   # 印のファイルの名前（key の 16 字と .json）


def mark_path(inbox: InboxDir, place: GitDir) -> str:
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".json")


def _mark_lock(path: str) -> AbstractContextManager[bool]:
    """印のファイルの錠。印を書く道（claim）と、token を読み直して消す道（release・_drop_dead）を並べないために持つ（読み直してから
    消すまでの間に新しい待ち受けが印を書くと、新しい方の印が消え、待ち受けが黙って終わる）。錠のファイルは場所ごとに 1 つで、消さない。"""
    return filex.lock(path + ".lock")


def vacant_watcher(inbox: InboxDir, place: GitDir, posix: bool = os.name != "nt") -> str | None:
    """席の空いた本社で、席に付いていない会話を再開させる待ち受け（wake_vacant.watch_vacant）が動いていれば、その会話の id。ほかは None
    （止めた〔token が paused〕・待ち受けの処理が居ない・Windows〔処理を見る口が無い〕）。"""
    got = wakestate.read_vacant(inbox, place)
    if not posix or not got or got.get("token") == "paused":
        return None
    return got.get("session") if alive({"owner": got.get("pid"), "since": got.get("since")}, None, posix, chat_proc.start_times()) else None


def read_mark(inbox: InboxDir, place: GitDir) -> WakeMark | None:
    return typing.cast("WakeMark | None", filex.read_dict(mark_path(inbox, place)) or None)


def touch_mark(inbox: InboxDir, place: GitDir) -> None:
    """待ち受けが生きている合図に、印の更新の時刻を進める。"""
    try:
        os.utime(mark_path(inbox, place))
    except OSError:  # noqa: S110
        pass   # 印が消えたか触れない（消えていれば次の周の read_mark が見て抜ける）


def new_token() -> str:
    return f"{os.getpid()}-{uuid.uuid4().hex[:8]}"


# 待ち受けの印の鍵: 回答待ちのタスクを持つ部署に順番待ちが来たら保留にして渡す版の待ち受け（wake_handoff.park_waiting）が書いた印。
# 前の版の待ち受けは回答待ちの間は渡さないので、この鍵の無い印の待ち受けが動いていても、wait_blocks は止まっていると見る
PARKS: typing.Final = "parks"


@dataclasses.dataclass(frozen=True)
class Seat:
    """待ち受けの席: どの場所（受信箱 inbox と、部署の worktree の git の置き場 place）で、どの会話が、どの宛先を待つか。names は待つ宛先、session は
    待つ会話の id、owner は待ち受けを起動した会話の処理の番号、since は --handover で継いだ宛先の {宛先: ログの位置}（その位置より後の行だけを
    自分宛てと見る。無ければ None）。印（claim）と待ち受けの本体（nodes/wake.py の watch）が、同じ席を受ける。"""

    inbox: InboxDir
    place: GitDir
    names: list[str]
    session: SessionId | None
    owner: int
    since: dict[str, int] | None = None


def claim(seat: Seat, token: str, now: float) -> None:
    """席 seat の待ち受けの印を書く（前の待ち受けの印を上書きして、前の物を終わらせる）。読んだ所が無ければログの終わりを書く
    （待ち受けが居た跡。順番待ちに積んでよい印になる）。"""
    inbox, place = seat.inbox, seat.place
    with _mark_lock(mark_path(inbox, place)):
        mark: WakeMark = {"names": seat.names, "session": seat.session, "owner": seat.owner, "pid": os.getpid(), "token": token,
                          "place": place, "since": now, PARKS: True}
        filex.write_json(mark_path(inbox, place), mark)
    if wakestate.read_pos(inbox, place) is None:
        filex.replace(wakestate.pos_path(inbox, place), str(wakestate.size_of(os.path.join(inbox, wakenames.LOG))))


@contextlib.contextmanager
def ask_lock(inbox: InboxDir | None, place: GitDir | None, pause: Callable[[float], object] = time.sleep) -> Iterator[None]:
    """その場所のタスクの錠を取って持つ（ほかが持っていれば放すまで待つ）。部署の受けているタスクは属性の 1 組なので、読んでから書くまでの
    間にほかの道が別のタスクを書くと、前のタスクの依頼元が消え、結果報告が後のタスクの依頼元へ届く（2026-10-17 に my_notes の調べもので、
    待ち受けがタスク番号 73d574 を渡した 11 秒後に、その前に部署を読んでいた --ask がタスク番号 df9c5b を窓に打って属性を書き換えた）。
    錠は開いたファイルに掛けるので、持つ処理が落ちれば OS が外す。inbox か place が無ければ何もしない。"""
    if not (inbox and place):
        yield
        return
    with filex.lock(os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".lock"), pause=pause):
        yield


def alive(mark: WakeMark, now: float | None = None, posix: bool = os.name != "nt", starts: Mapping[int, float] | None = None) -> bool:
    """印の会話が生きているか。POSIX は印を書いた待ち受けの親（会話の処理）が在るか、Windows は印の更新が FRESH 秒以内か
    （Windows の os.kill は 0 を渡しても処理を止めるので使わない）。starts（処理の番号 → 起きた時刻。claudex_proc.start_times）を
    渡せば、その番号の処理が印を書いた時（since）より SLACK 秒より後に起きていれば、番号を使い回した別の処理と見て死んだとする
    （会話が終わった後に同じ番号の処理が起きると、os.kill だけでは生きて見えた）。since の無い・0 の印（前の版の印と試験）は見ない。"""
    if posix:
        owner = mark.get("owner")
        if not isinstance(owner, int) or owner <= 1 or not procx.alive(owner, posix):
            return False
        since = mark.get("since")
        born = (starts or {}).get(owner)
        return not (born is not None and isinstance(since, (int, float)) and since > 0 and born > since + SLACK)
    now = time.time() if now is None else now
    return now - float(mark.get("_mtime") or 0) <= FRESH


def watching(inbox: InboxDir, place: GitDir, now: float | None = None, posix: bool = os.name != "nt") -> bool:
    """その場所の待ち受けの台本そのものが動いているか（alive は印の会話を見る。待ち受けが会話を再開させて終わった後も、会話が生きて
    いれば alive は真のまま）。POSIX は印を書いた待ち受けの処理（pid）が在るか、Windows は印の更新が FRESH 秒以内か。"""
    try:
        mtime = os.stat(mark_path(inbox, place)).st_mtime
    except OSError:
        return False
    got = read_mark(inbox, place)
    if not got:
        return False
    if not posix:
        return alive({**got, "_mtime": mtime}, now, posix)
    return alive({"owner": got.get("pid"), "since": got.get("since")}, now, posix, chat_proc.start_times())


def release(inbox: InboxDir, place: GitDir, token: str) -> None:
    """印がまだ自分の物なら消す（送る側がすぐに待ち受けの居ないときの道〔会話を戻すか起動し直す〕へ回れるように）。"""
    with _mark_lock(mark_path(inbox, place)):
        got = read_mark(inbox, place)
        if got and got.get("token") == token:
            try:
                os.unlink(mark_path(inbox, place))
            except OSError:  # noqa: S110
                pass   # 残った印は、会話が終われば送る側が待ち受けを探すとき（listening）の _drop_dead が消し、会話が生きていれば次の待ち受けが書き直す（claim）


def _mark_at(path: str) -> tuple[WakeMark, float] | None:
    """待ち受けの印のファイル path の (中身, 更新の時刻)。消えた・読めない・印の形でなければ None。"""
    try:
        mtime = os.stat(path).st_mtime
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except FileNotFoundError:
        return None   # 並べた後に消えた（印は差し替えで書く filex.write_json なので、書きかけは無い）
    except (OSError, ValueError) as e:
        filex.warn(f"注記: 待ち受けの印 {path} が読めない（{e}）。居ない待ち受けとした。直すか、要らなければ消す")
        return None
    return (typing.cast("WakeMark", got), mtime) if isinstance(got, dict) else None


def _mark_paths(inbox: InboxDir) -> list[str] | None:
    """受信箱の会話の印のファイルのパスの並び（ファイルの名前の順）。置き場を読めなければ None。"""
    try:
        names = sorted(os.listdir(wakenames.wake_dir(inbox)))
    except OSError:
        return None
    # 同じ置き場の控え（<鍵>.warm.json など）は印でない。印と読むと持ち主の無い印として消していた
    return [os.path.join(wakenames.wake_dir(inbox), n) for n in names if MARK_NAME.fullmatch(n)]


def _living(inbox: InboxDir, now: float | None, posix: bool, starts: Mapping[int, float] | None = None) -> Iterator[WakeMark]:
    """受信箱の、生きた会話の印の並び（ファイルの名前の順）。POSIX では、会話の死んだ印を見つけたら消す（読んだ所の .pos は残す。
    待ち受けが居た跡として順番待ちが使う）。消す直前に読み直し、token が替わっていれば（新しい待ち受けが書いた）消さない。
    Windows は更新の時刻で見るので、ターンの間の会話の印も古く見える。消さない。"""
    now = time.time() if now is None else now
    paths = _mark_paths(inbox)
    if paths is None:
        return
    if posix and starts is None:
        starts = chat_proc.start_times()
    for path in paths:
        mark = _mark_at(path)
        if mark is None:
            continue
        got, mtime = mark
        if alive({**got, "_mtime": mtime}, now, posix, starts):
            yield got
        elif posix:
            _drop_dead(path, got.get("token"))


def _drop_dead(path: str, token: str | None) -> None:
    """死んだ会話の印を消す。読み直した token が同じときだけ（読んでから消すまでに新しい待ち受けが書いた印は残す）。"""
    try:
        with _mark_lock(path):
            with open(path, encoding="utf-8") as f:
                again = json.load(f)
            if isinstance(again, dict) and again.get("token") == token:
                os.unlink(path)   # 閉じてから消す（Windows は開いたファイルを消せない）
    except (OSError, ValueError):  # noqa: S110
        pass   # 先に消えたか消せない。死んだ会話の印は alive が死んだとし続けるので、次の掃除でまた消す


def listening(inbox: InboxDir, to: str | None, now: float | None = None, posix: bool = os.name != "nt") -> WakeMark | None:
    """宛先 to を受ける、生きた会話の印が在れば、その印。無ければ None。now は印の更新の時刻と比べる今（既定は時計）。"""
    return next((got for got in _living(inbox, now, posix) if to in (got.get("names") or [])), None)


def listening_session(inbox: InboxDir, session: SessionId | None, now: float | None = None, posix: bool = os.name != "nt") -> WakeMark | None:
    """会話の id が session の、宛先を持つ生きた会話の印が在れば、その印。無ければ None（名前で引けない依頼元を会話の id で引く）。"""
    return next((got for got in _living(inbox, now, posix) if session and got.get("session") == session and got.get("names")),
                None)
