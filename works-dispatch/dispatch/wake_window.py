"""待ち受け（wake_hook.py）が、止まった会話の自分の窓に /clear と /compact を打つ部品。

打つ前の窓の確かめ（自分の会話の居る窓か・手が空いているか・入力フィールドが空か）を、/clear（clear_now）と /compact（compact_now）が
同じ形で持つ。wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import os
import typing

from kit.outcome import Refused
import deptattrs
import gitx
import placeattrs
import windows
import wakemark
import wakenames
import wakestate
from nodes import keys, provision
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from collections.abc import Callable, Iterable, Mapping
    from porttypes import Term
    from wakestate import Turn
    from waketypes import WakePlan


# herdr が会話の手が空いたと見る状態（done はターンを終えたまま見られていない物）
IDLE: tuple[str | None, ...] = ("idle", "done")


def talk_window(cwd: str, h: Term = term, pids: Iterable[int | None] = (), jobs: Iterable[str | None] = ()) -> PaneId | None:
    """会話を消す打ち込み（/clear）の打ち先（windows.talk_window。tomllib の無い Python でも読めるよう windows に置く）。"""
    return windows.talk_window(cwd, h, pids, jobs)


NOT_CLEARED_BACKGROUND = "裏の処理が残っている"   # clear_now が空にしない訳のうち、checker が前の会話のまま次を渡す物



def _session_changed(got: WakePlan) -> bool:
    """/clear の後の会話の始まりで張った待ち受けが、新しい会話の id で印を書いたか。"""
    held = wakemark.read_mark(got["inbox"], got["place"]) or {}
    return bool(held.get("session")) and held.get("session") != got["session"]


def _recorder(got: WakePlan) -> Callable[[str], None]:
    """打った字の控えを、この会話の属性 company.typed に書く口（keys.type_command の record）。"""
    return lambda text: provision.mark(got["cwd"], got["root"], {wakenames.TYPED: wakenames.typed_mark(got["session"], text)}, gitx)


def _own_window(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands) -> PaneId | None:
    """この会話の居る窓（talk_window）。1 つに確かめられなければ None。"""
    jobs = (attrs.job, turn.got.get("job"), chat.attach_id(None, turn.payload.get("session_id")))
    return talk_window(turn.got["cwd"], hands.h, [hands.me()], jobs)


def _free(pane: PaneId, hands: keys.Hands, session: SessionId | None) -> bool:
    """窓 pane の会話 session の手が空いているか。herdr の状態が idle・done か、working でも Claude Code 自身の一覧がターンは終わったと言う
    （chat.turn_over。herdr の working は画面の見立てなので、ターンが終わった後も出続けることがある）。"""
    status = hands.h.agent(pane).get("agent_status")
    return status in IDLE or status == "working" and chat.turn_over(hands.listed, session)


def _clear_pane(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands) -> tuple[PaneId, bool] | Refused:
    """/clear を打つ窓の確かめ。打てるなら (窓, 打ちかけの /clear が残っているか)、打てないなら訳。
    入力フィールドに機械が打って残った字（wakenames.own_typed）は人の打ちかけと見ない。/clear なら Enter で送り直し（left）、
    ほかのコマンドは送り直さずに Ctrl+U で消して（keys.wipe_box）、空になったのを読み直してから /clear を打つ。"""
    h, pause = hands.h, hands.pause
    assert pause is not None   # clear_now が paced で埋めた束を渡す
    try:
        pane = _own_window(turn, attrs, hands)
        if pane is None:
            return Refused("この会話の居る窓を 1 つに確かめられない（部署の窓で attach を開けば続く）")
        if not _free(pane, hands, turn.got["session"]):
            return Refused("会話がまだ動いている")   # ほかの止まる前のフックがターンを続けさせたなど
        box = chat.typed(h.read(pane, 40, ansi=True))
        own = wakenames.own_typed(box, attrs, turn.got["session"])
        if own and own != chat.CLEAR:
            box, own = keys.wipe_box(pane, h, pause), None
        if box is None:
            return Refused("窓の入力フィールドが見えない")
        if box and not own:
            return Refused(f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」。薄字の候補は数えない）")
    except h.Error as e:
        return Refused(f"{term.NAME} を読めない（{e}）")
    return pane, bool(own)


def clear_now(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands = keys.Hands(), marks: Mapping[str, str | None] | None = None) -> str | None:
    """止まった会話を、自分の窓に /clear を打って空にする。空になった（空にした後の会話の始まりの待ち受けが印を書いた）のを見たら
    None（属性に marks を書く。省けば、結果報告し終えた fresh の部署の company.cleared）。空にしなかった訳を返すのは、裏の処理が残る・会話が
    まだ動いている・窓の入力フィールドに字が在る・自分の会話の居る窓だと確かめられない（talk_window）・herdr が受け付けない・打ったが空に
    なったのを見られないとき（印も書かない）。入力フィールドに機械が打って送られずに残った字
    （wakenames.own_typed。打つ直前に属性 company.typed に控える）は打ちかけと見ない（扱いは _clear_pane）。見られないまま None を返すと、
    この待ち受けは終わるのに次の待ち受けが張られず、順番待ちを渡す者が居なくなる。hands は窓に打つ口の束（keys.Hands。間は 1 秒ごと）。"""
    got = turn.got
    if turn.payload.get("background_tasks"):
        return NOT_CLEARED_BACKGROUND
    hands = hands.paced(1)
    window = _clear_pane(turn, attrs, hands)
    if isinstance(window, Refused):
        return window.why
    pane, left = window
    status, detail = keys.clear_talk(pane, hands, lambda: _session_changed(got), _recorder(got), left)
    if status == "failed":
        return f"{chat.CLEAR} を打てない（{detail}）"
    if status != "cleared":
        return f"{chat.CLEAR} を打ったが、会話が空になったのを見られない"   # この待ち受けが続く（次の待ち受けが張られたかが分からない）
    provision.mark(got["cwd"], got["root"], {**(marks or {"cleared": attrs.ask}), wakenames.TYPED: None}, gitx)
    return None


COMPACT_LOOKS = 120   # /compact を打ってから、完了した（compact の後の会話の始まりの待ち受けが印を外した）のを見る回数（5 秒ごと。10 分）
IDLE_LOOKS = 6   # ターンの終わりの直後に会話がまだ動いていると見えたとき、手が空くのを見直す回数（5 秒ごと。--rest は次の拍で見直す）
MOVED = "会話が動いた（会話の記録にターンの行が足された）"   # compact_now が still で打たなかった訳


def still_since(path: str | None) -> Callable[[], bool] | None:
    """今の会話の記録の終わりから、ターンの行が足されていなければ真を返す口（compact_now の still。wakestate.turned）。記録の場所が
    分からなければ None（会話が動いたかを見られない）。"""
    if not path:
        return None
    try:
        start = os.path.getsize(path)
    except OSError:
        start = 0   # 記録がまだ無い・読めない（読めるようになった後の行は、全部を足された行と見る）
    return lambda: not wakestate.turned(path, start)[0]


def _idle_or_why(pane: PaneId, hands: keys.Hands, session: SessionId | None) -> str | None:
    """Stop の直後は herdr の会話の状態がまだ動いているのままのことがあるので、手が空くのを IDLE_LOOKS 回まで見直す。空かなければ訳。"""
    assert hands.pause is not None   # compact_now が paced で埋めた束を渡す
    for n in range(IDLE_LOOKS):
        if _free(pane, hands, session):
            return None
        if n == IDLE_LOOKS - 1:
            return "会話がまだ動いている"
        hands.pause()
    return None


def _box_or_why(pane: PaneId, h: Term) -> str | None:
    """窓の入力フィールドが見えて空なら None。そうでなければ、その訳。"""
    box = chat.typed(h.read(pane, 40, ansi=True))
    if box is None:
        return "窓の入力フィールドが見えない"
    return f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」）" if box else None


def _compact_pane(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands, still: Callable[[], bool] | None) -> PaneId | Refused:
    """/compact を打つ窓の確かめ。打てるなら窓、打てないなら訳。"""
    busy, h, pause = turn.payload.get("background_tasks"), hands.h, hands.pause
    assert pause is not None   # compact_now が paced で埋めた束を渡す
    try:
        pane = _own_window(turn, attrs, hands)
        if pane is None:
            return Refused("この会話の居る窓を 1 つに確かめられない")
        if busy:
            pause()   # Stop の直後は、窓に入力フィールドがまだ戻っていないことがある
            assert still is not None   # 裏の処理が残るのに still が無い回は、compact_now が先に返す
            if not still():
                return Refused(MOVED)
        reason = None if busy else _idle_or_why(pane, hands, turn.got["session"])
        if reason:
            return Refused(reason)
        why = _box_or_why(pane, h)
        if why:
            return Refused(why)
    except h.Error as e:
        return Refused(f"{term.NAME} を読めない（{e}）")
    return pane


def compact_now(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands = keys.Hands(), still: Callable[[], bool] | None = None) -> str | None:
    """止まった会話の窓に /compact <焦点> を打ち、完了した（compact の後の会話の始まりの待ち受けが印 company.compact を外した）のを見たら
    None。打たなかった・完了したのを見られなかった訳を返す（印は外さない）。窓の確かめは clear_now と同じ（自分の会話の居る窓・手が空いて
    いる・入力フィールドが空）。裏の処理（background_tasks）が残る会話は、herdr がターンを終えていても working と出すので、窓の会話の
    状態の代わりに still（呼ぶ側が見始めた所から、会話の記録にターンの行が足されていなければ真。still_since）で手が空いたと見る。
    still が無ければ打たない。裏の処理が残ったまま打ってよいのは、compact の後も裏の処理が動き続け、終わりの知らせが縮めた後の
    会話に届くため（2026-10-25 にローカルの全アカウントの会話の記録で、裏の処理の起動と終わりの間に compact が挟まった 325 件は、どれも知らせが
    compact の後に届いた。compact の後の会話には Claude Code が動いている処理を task_status の行で添える。my_notes のタスク 807aee）。
    hands は窓に打つ口の束（keys.Hands。間は 5 秒ごと、完了を見る回数は COMPACT_LOOKS）。"""
    got = turn.got
    if turn.payload.get("background_tasks") and still is None:
        return NOT_CLEARED_BACKGROUND
    hands = hands.paced(5, COMPACT_LOOKS)
    pane = _compact_pane(turn, attrs, hands, still)
    if isinstance(pane, Refused):
        return pane.why
    focus = attrs.compact_focus
    why = keys.compact_talk(pane, hands, lambda: not placeattrs.read(got["cwd"]).value(wakenames.COMPACT),
                            f"{chat.COMPACT} {focus}" if focus else chat.COMPACT, _recorder(got))
    if why is None:   # 送られて効いた。compact では会話の id が替わらないので、控えを外す（残すと、後に人が同じ字を打てば機械の物と見る）
        provision.mark(got["cwd"], got["root"], {wakenames.TYPED: None}, gitx)
    return why and f"{chat.COMPACT} を{why}"
