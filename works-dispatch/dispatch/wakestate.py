"""待ち受けの控え（受信箱の wake/ の下の印でないファイル）の読み書き: keepalive・compact の判断・裏の処理を残したターン・ログを
読んだ所・読めない行を知らせた所・窓口の席が空いた本社で席に付いていない会話に張る待ち受け。印と錠は wakemark、順番待ちは wakequeue が持ち、ここは持たない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import time
import typing

from kit import filex
import deptattrs
import wakenames

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, SessionId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from talktypes import TalkRow
    from porttypes import Payload
    from waketypes import CompactKept, IdleWait, LongWait, VacantState, WaitNote, WakePlan, WarmKept


@dataclasses.dataclass(frozen=True)
class Turn:
    """待ち受けが見る、会話のターンの終わりか始まり: got は待ち受けの席（wake_hook.plan の返しの dict。場所・受信箱・宛先・会話の id など）、payload は
    待ち受けを起動したフックの入力（どの出来事か・残した裏の処理・会話の記録の場所）。属性は待つ間に替わるので持たない。"""

    got: WakePlan
    payload: Payload


def warm_path(inbox: InboxDir, place: GitDir) -> str:
    """keepalive の控え（{session, tasks, sent, stopped, spent}。同じ会話が同じ物〔裏の処理とタスク〕を待つ間に続けて送った本数と、
    止めたかと、送った分の費用の累計〔ドル。借りるか買うかの部品の rent の和〕）。"""
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".warm.json")


@dataclasses.dataclass(frozen=True)
class WarmNote:
    """同じ会話が同じ物を待つ間の keepalive の控え: 続けて送った本数 sent・止めたか stopped・送った分の費用の累計 spent（ドル）。"""

    sent: int = 0
    stopped: bool = False
    spent: float = 0


def warm_state(inbox: InboxDir, place: GitDir, session: SessionId | None, tasks: list[str]) -> WarmNote:
    """同じ会話（session）が同じ物（tasks。裏の処理の id か数と、ask:・child:・parked: のタスク。wake_warm.warm_for）を待つ間の keepalive の
    控え（WarmNote）。控えが無い・読めない・会話か待つ物が替わっていれば、0 本の控え（新しい待ちの始まり）。"""
    # 控えが無いか壊れていれば {} を読み、下の判定が 0 本の控えと同じ値を返す（新しい待ちとして数え直す。多く数えても、送る本数の上限に早く着くだけ）
    got = typing.cast("WarmKept", filex.read_dict(warm_path(inbox, place)) or {})
    if got.get("session") != session or got.get("tasks") != tasks:
        return WarmNote()
    spent = got.get("spent")   # 控えはこの待ち受けだけが書く。壊れた spent は、壊れた控えと同じく新しい待ちとして 0 から数える
    sent = got.get("sent")
    return WarmNote(sent=sent if isinstance(sent, int) else 0, stopped=got.get("stopped") is True,
                    spent=spent if isinstance(spent, (int, float)) and not isinstance(spent, bool) and spent >= 0 else 0)


def warm_note(inbox: InboxDir, place: GitDir, session: SessionId | None, tasks: list[str], note: WarmNote) -> None:
    """会話 session が tasks を待つ間の keepalive の控え note（WarmNote）を書く。"""
    os.makedirs(wakenames.wake_dir(inbox), exist_ok=True)
    kept: WarmKept = {"session": session, "tasks": tasks, "sent": note.sent, "stopped": note.stopped, "spent": note.spent}
    filex.write_json(warm_path(inbox, place), kept)


def compact_path(inbox: InboxDir, place: GitDir) -> str:
    """keepalive の時刻の compact の判断の控え（{session, asked, deferred, ending, judged}。wake_warm.Warm が会話に compact の焦点を
    問うたか・会話が keepalive の時刻の問いに skip と答えて延ばした回数・終わり際と答えた〔skip: end〕待ちか・判断で compact の印を
    付けたか）。"""
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".compact.json")


@dataclasses.dataclass(frozen=True)
class CompactNote:
    """会話の compact の判断の控え。asked は会話に焦点を問うたか、deferred は会話が skip と答えて延ばした回数、judged は判断で compact の印を
    付けたか、ending は会話が終わり際と答えた（skip: end）待ちか、forced は判断で付けた印（judged）が強制の線の物か（ログの compact の行の
    mouth を forced にする）。"""

    asked: bool = False
    deferred: int = 0
    judged: bool = False
    ending: bool = False
    forced: bool = False

    def kept(self) -> CompactNote:
        """問いと判断の済んだ後にも残す分（延ばした回数と終わり際）だけの控え。"""
        return CompactNote(deferred=self.deferred, ending=self.ending)


def _count(v: object) -> int:
    """控えに書いた 0 以上の整数。ほかの値は 0。"""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def compact_state(inbox: InboxDir, place: GitDir, session: SessionId | None) -> CompactNote:
    """同じ会話（session）の compact の判断の控え（CompactNote）。控えが無い・読めない・会話が替わっていれば、既定の値の控え。
    前の版の控えの turned（ターンの終わりの問いに延ばした回数）は読まない。"""
    # 控えが無いか壊れていれば {} を読み、下の判定が既定の値の控えと同じ値を返す（問うていない・延ばしていないと見る。延ばす回数が上限から数え直しになるだけ）
    got = typing.cast("CompactKept", filex.read_dict(compact_path(inbox, place)) or {})
    if got.get("session") != session:
        return CompactNote()

    return CompactNote(asked=got.get("asked") is True, judged=got.get("judged") is True, ending=got.get("ending") is True,
                       forced=got.get("forced") is True, deferred=_count(got.get("deferred")))


def compact_note(inbox: InboxDir, place: GitDir, session: SessionId | None, note: CompactNote) -> None:
    """会話 session の compact の判断の控え note（CompactNote）を書く。"""
    os.makedirs(wakenames.wake_dir(inbox), exist_ok=True)
    kept: CompactKept = {"session": session, "asked": note.asked, "deferred": note.deferred, "ending": note.ending, "judged": note.judged,
                         "forced": note.forced}
    filex.write_json(compact_path(inbox, place), kept)


def compact_forget(inbox: InboxDir, place: GitDir) -> None:
    """compact の判断の控えを消す（compact が完了した・会話が --compact を打った。次の回は延ばした回数を 0 から数える）。"""
    with contextlib.suppress(FileNotFoundError):
        os.remove(compact_path(inbox, place))


LONG_WAIT = 3600   # --tree が「裏の処理を待ったまま動きが無い」と出す、裏の処理を残したターンの終わりからの秒
STOP_GRACE = 600   # 会話が裏の処理を残してターンを終えたとき、その会話を止める（畳む・ほかのアカウントへ移す）のを待つ秒。過ぎたら裏の処理ごと
                   # 止める。畳むのは wake_check の _retire（--tree は、その倍を過ぎても終わりの印が残る部署を出す。finish_stuck）、移すのは
                   # wake_check の _move と movestop の _held（idle_wait）。裏の処理は会話の処理の子で、新しい会話へ引き継げない
TURN_ROWS = ("user", "assistant")   # 会話の記録の行のうち、ターンが動いた印の type（人の文・知らせ・ツールの結果と、答え）


def turn_row(line: str | bytes) -> bool:
    """会話の記録（transcript_path の JSONL）の 1 行がターンの行（type が TURN_ROWS）か。読めない行はターンの行と見ない。
    ターンの行でない行（ターンの終わりのフックの要約・手が空いた会話の要約 away_summary など）は、会話が止まっていても足される。
    サブエージェントの行（isSidechain）は本体の会話のターンでないので数えない。終えたターンの答えの行は Stop のフックより前に
    書かれる（2026-10-24 に my_notes の調べものの記録の 17 回のターンの終わりで、答えの行が stop_hook_summary より前に在るのを見た）。"""
    try:
        row = json.loads(line)
    except ValueError:
        return False
    if not isinstance(row, dict):
        return False
    talk = typing.cast("TalkRow", row)
    return talk.get("type") in TURN_ROWS and not talk.get("isSidechain")


def turned(path: str | None, pos: int) -> tuple[bool, int]:
    """会話の記録の pos バイト目より後に、ターンの行が足されたか。(足されたか, 次に読む位置)。書きかけの行（改行の無い終わり）は
    次に回す。記録が読めなければ足されていないと見る。記録が縮んだ（作り直された）なら足されたと見る。"""
    if path is None:   # 記録の場所が分からない（EndedTurn の transcript）
        return False, pos
    try:
        size = os.path.getsize(path)
        if size < pos:
            return True, size
        with open(path, "rb") as f:
            f.seek(pos)
            for line in iter(f.readline, b""):   # 行ごとに読み、ターンの行が見つかった所で打ち切る
                if not line.endswith(b"\n"):
                    break
                pos += len(line)
                if turn_row(line):
                    return True, pos
    except (OSError, TypeError, ValueError):
        return False, pos
    return False, pos


def waiting_path(inbox: InboxDir, place: GitDir) -> str:
    """裏の処理を残して終えたターンの控え（{session, ask, tasks, at, transcript, pos}。--tree の long_wait が読む）。"""
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".waiting.json")


def waiting_of(inbox: InboxDir, place: GitDir) -> WaitNote:
    """裏の処理を残して終えたターンの控え（waiting_path）の中身。無いか読めなければ空の dict。"""
    return typing.cast("WaitNote", filex.read_dict(waiting_path(inbox, place)) or {})


def _quiet_since(got: WaitNote) -> bool:
    """控え got のターンの終わりの後に、会話の記録にターンの行が足されていないか。記録の場所が控えに無ければ、分からないので偽。"""
    path, pos = got.get("transcript"), got.get("pos")
    return isinstance(path, str) and isinstance(pos, int) and pos >= 0 and not turned(path, pos)[0]


@dataclasses.dataclass(frozen=True)
class EndedTurn:
    """終えたターンと、そのとき残した物: 会話の id session・受けたタスク ask・残した裏の処理 tasks（id か数の並び。
    残さなければ空）・終えた時刻 at・会話の記録の場所 transcript（分からなければ None）。"""

    session: SessionId | None
    ask: AskId | None
    tasks: list[str]
    at: float
    transcript: str | None = None


def waiting_note(inbox: InboxDir, place: GitDir, turn: EndedTurn) -> None:
    """ターンの終わり（Stop。turn は EndedTurn）に、裏の処理を残したなら控えに書き、残さなかったなら控えを消す。控えには、その時の
    会話の記録（transcript）の大きさを pos に書く（long_wait が、その後にターンの行が足されたかで会話が動いたかを見る）。
    keepalive のターン（waiting_kept の印の有る控えの後のターン）の終わりで、会話・タスク・待つ処理が前の控えと同じなら、at は前の値を
    残す（keepalive は会話を動かしていない。残さないと、送るたびに long_wait の時計が戻り、止まった部署が --tree に出ない）。"""
    path = waiting_path(inbox, place)
    if not turn.tasks:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        return
    try:
        pos = os.path.getsize(turn.transcript) if turn.transcript else None
    except OSError:
        pos = None
    at, before = turn.at, waiting_of(inbox, place)
    before_at = before.get("at")
    if (before.get("kept") is True and isinstance(before_at, (int, float))
            and (before.get("session"), before.get("ask"), before.get("tasks")) == (turn.session, turn.ask, turn.tasks)):
        at = before_at
    os.makedirs(wakenames.wake_dir(inbox), exist_ok=True)
    note: WaitNote = {"session": turn.session, "ask": turn.ask, "tasks": turn.tasks, "at": at, "transcript": turn.transcript, "pos": pos}
    filex.write_json(path, note)


def idle_wait(inbox: InboxDir, place: GitDir, session: SessionId | None) -> IdleWait | None:
    """会話 session が裏の処理を残してターンを終え、その後にターンが動いていなければ {at: 裏の処理を残して待ち始めた時刻, tasks: 裏の処理の数}。
    ほかは None（控えが無い・別の会話の控え・その後に会話の記録にターンの行が足された・記録の場所が控えに無い）。herdr は裏の処理が
    動く間、ターンを終えた会話も working と出すので、ターンの途中かをこれで見分ける（movestop の _held）。at は keepalive のターンでは
    進まない（waiting_note）ので、猶予（STOP_GRACE）は keepalive を挟んでも裏の処理を残した最初のターンの終わりから測る。"""
    got = waiting_of(inbox, place)
    at = got.get("at")
    if not session or got.get("session") != session or not isinstance(at, (int, float)) or not _quiet_since(got):
        return None
    return {"at": at, "tasks": _task_count(got)}


def waiting_kept(inbox: InboxDir, place: GitDir) -> None:
    """keepalive を送った印を控えに付ける（次のターンの終わりの waiting_note が、そのターンを会話の動きと数えない）。"""
    got = waiting_of(inbox, place)
    if got:
        note: WaitNote = {**got, "kept": True}
        filex.write_json(waiting_path(inbox, place), note)


def long_wait(inbox: InboxDir, place: GitDir, attrs: deptattrs.Attrs, now: float | None = None) -> LongWait | None:
    """部署が、結果報告していない同じタスクを受けたまま、裏の処理を残したターンの終わりから LONG_WAIT 秒を超えて会話が動いていなければ
    {since: そのターンの終わりの時刻, tasks: 待つ裏の処理の数}。ほかは None（控えが無い・会話かタスクが替わった・結果報告した・その後に
    会話の記録にターンの行が足された・記録の場所が控えに無い）。裏の処理の終わりを待つ形の誤り（待ちのループが互いに当たって
    終わらないなど）で、人が気づくまで止まった部署を --tree に出す（2026-10-23 に my_notes の調べものが約 11 時間止まった。
    my_notes のタスク f55a1b）。"""
    got = waiting_of(inbox, place)
    at, ask = got.get("at"), attrs.ask
    if not isinstance(at, (int, float)) or not ask or attrs.delivered == ask or got.get("ask") != ask or got.get("session") != attrs.session:
        return None
    if (time.time() if now is None else now) - at < LONG_WAIT or not _quiet_since(got):   # 読むのは控えの後だけ
        return None
    return {"since": at, "tasks": _task_count(got)}


def _task_count(got: WaitNote) -> int | None:
    """控え（waiting_note）の待つ裏の処理の数。id の分からない裏の処理は数だけ（warm_for の count:N）。分からなければ None。"""
    kept = got.get("tasks")
    tasks = kept if isinstance(kept, list) else []
    if len(tasks) == 1 and str(tasks[0]).startswith("count:"):
        return int(tasks[0][6:]) if tasks[0][6:].isdigit() else None
    return len(tasks) or None


def finish_stuck(inbox: InboxDir, place: GitDir, attrs: deptattrs.Attrs, now: float | None = None) -> LongWait | None:
    """部署が終わりの印（--done。属性 company.finished）を持ったまま、その会話が裏の処理を残して終えたターンの終わりから
    STOP_GRACE の倍の秒を超えても畳まれていなければ {since: そのターンの終わりの時刻, tasks: 待つ裏の処理の数}。ほかは None。
    待ち受けは STOP_GRACE 秒で畳むので、ここに当たるのは、待ち受けが居なくなったなどで畳む者が居ない部署（2026-11-11 に my_notes の
    調べものが、終わらない裏の処理を残して約 1 日畳まれず、持ち主が --tree で見つけた。タスク番号 471732）。裏の処理を残さなかった
    ターンの終わりは、待ち受けがその場で --retire を走らせ、走らせた後の失敗は retires/ の終わりの値で出る（health.py）。"""
    if not attrs.finished:
        return None
    got = waiting_of(inbox, place)
    at, path, pos = got.get("at"), got.get("transcript"), got.get("pos")
    if not isinstance(at, (int, float)) or got.get("session") != attrs.finished:
        return None
    if (time.time() if now is None else now) - at < 2 * STOP_GRACE:
        return None
    if isinstance(path, str) and isinstance(pos, int) and turned(path, pos)[0]:
        return None   # その後に会話が動いた（裏の処理の終わりの知らせのターンなど）。そのターンの終わりの待ち受けが畳む
    return {"since": at, "tasks": _task_count(got)}


def pos_path(inbox: InboxDir, place: GitDir) -> str:
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".pos")


def bad_path(inbox: InboxDir, place: GitDir) -> str:
    """待ち受けが会話に知らせた、ログの読めない行の頭（バイト）を覚えるファイル（同じ行を 2 度知らせない）。"""
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".bad")


def vacant_path(inbox: InboxDir, place: GitDir) -> str:
    """席の空いた本社で、席に付いていない会話の待ち受け（wake_vacant.watch_vacant）の控え。{token, session, owner, pid, since, pos, told}。
    名前が印（MARK_NAME）に当たらないので、送る側が待ち受けを探すとき（listening）に、渡す待ち受けと数えない（この待ち受けは渡さない）。"""
    return os.path.join(wakenames.wake_dir(inbox), wakenames.key(place) + ".vacant.json")


def read_vacant(inbox: InboxDir, place: GitDir) -> VacantState:
    return typing.cast("VacantState", filex.read_dict(vacant_path(inbox, place)) or {})


def write_vacant(inbox: InboxDir, place: GitDir, state: VacantState) -> None:
    filex.write_json(vacant_path(inbox, place), state)


def has_history(inbox: InboxDir, place: GitDir) -> bool:
    """その場所に待ち受けが居た跡（読んだ所のファイル）が在るか。無ければフックの無い古い版の会話で、順番待ちを渡す者が居ない。"""
    return os.path.isfile(pos_path(inbox, place))


def size_of(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def read_pos(inbox: InboxDir, place: GitDir) -> int | None:
    """その場所の待ち受けがログを読んだ所（バイト）。無いか読めなければ None。"""
    try:
        with open(pos_path(inbox, place), encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def start_pos(inbox: InboxDir, place: GitDir, pos: int) -> None:
    """その場所に読んだ所が無ければ pos を書く（初めての待ち受けがログの終わりから読み始めて、その前に置いた行を取りこぼさない）。"""
    if read_pos(inbox, place) is None:
        filex.replace(pos_path(inbox, place), str(pos))


def start_at_end(inbox: InboxDir, place: GitDir) -> None:
    """その場所に読んだ所が無ければ、今のログの終わりを書く（start_pos）。知らせを足す前に呼ぶと、初めての待ち受けもその知らせから読む。"""
    start_pos(inbox, place, size_of(os.path.join(inbox, wakenames.LOG)))
