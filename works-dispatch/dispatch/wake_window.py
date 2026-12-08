"""待ち受け（wake_hook.py）が、止まった会話の自分の窓に /clear と /compact を打つ部品。

打つ前の窓の確かめ（自分の会話の居る窓か・手が空いているか・入力フィールドが空か）を、/clear（clear_now）と /compact（compact_now）が
同じ形で持つ。wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

import os
import time

import gitx
import windows
import wakemark
import wakenames
import wakestate
from nodes import keys, provision
from ports import chat, chat_proc, term


# herdr が会話の手が空いたと見る状態（done はターンを終えたまま見られていない物）
IDLE = ("idle", "done")


def talk_window(cwd, h=term, pids=(), jobs=()):
    """会話を消す打ち込み（/clear）の打ち先（windows.talk_window。tomllib の無い Python でも読めるよう windows に置く）。"""
    return windows.talk_window(cwd, h, pids, jobs)


NOT_CLEARED_BACKGROUND = "裏の処理が残っている"   # clear_now が空にしない訳のうち、checker が前の会話のまま次を渡す物


def _refuse(why, reason):
    """空にしなかった訳 reason を why に足し（why が None なら足さず）、False を返す。"""
    if why is not None:
        why.append(reason)
    return False


def _session_changed(got):
    """/clear の後の会話の始まりで張った待ち受けが、新しい会話の id で印を書いたか。"""
    held = wakemark.read_mark(got["inbox"], got["place"]) or {}
    return bool(held.get("session")) and held.get("session") != got["session"]


def _clear_pane(got, payload, attrs, h, me):
    """/clear を打つ窓の確かめ。打てるなら (窓, 打ちかけの /clear が残っているか, None)、打てないなら (None, False, 訳)。"""
    try:
        jobs = (attrs.get("job"), got.get("job"), chat.attach_id(None, payload.get("session_id")))
        pane = talk_window(got["cwd"], h, [me()], jobs)
        if pane is None:
            return None, False, "この会話の居る窓を 1 つに確かめられない（部署の窓で attach を開けば続く）"
        if (h.agent(pane) or {}).get("agent_status") not in IDLE:
            return None, False, "会話がまだ動いている"   # ほかの止まる前のフックがターンを続けさせたなど
        box = chat.typed(h.read(pane, 40, ansi=True))
        if box is None:
            return None, False, "窓の入力フィールドが見えない"
        left = bool(box) and wakenames.own_clear(box, attrs, got["session"])   # 前に打って送られずに残った /clear は送り直す
        if box and not left:
            return None, False, f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」。薄字の候補は数えない）"
    except h.Error as e:
        return None, False, f"{term.NAME} を読めない（{e}）"
    return pane, left, None


def clear_now(got, payload, attrs, h=term, pause=lambda: time.sleep(1), marks=None, me=lambda: chat_proc.host()[0], why=None):
    """止まった会話を、自分の窓に /clear を打って空にする。空になった（空にした後の会話の始まりの待ち受けが印を書いた）のを見たら
    True（属性に marks を書く。省けば、結果報告し終えた fresh の部署の company.cleared）。裏の処理が残る・会話がまだ動いている・窓の
    入力フィールドに字が在る・自分の会話の居る窓だと確かめられない（talk_window。me はこのフックを起動した Claude Code の処理の番号を返す）・
    herdr が受け付けない・打ったが空になったのを見られないときは False（印も書かない）。入力フィールドの字が、前に打って送られずに
    残った /clear（wakenames.own_clear。打つ直前に属性 company.clear-typed を書く）なら、打ちかけと見ずに Enter で送り直す。見られないまま True を返すと、この待ち受けは
    終わるのに次の待ち受けが張られず、順番待ちを渡す者が居なくなる（2026-10-17 に my_notes のノートの手入れで、別の窓に /clear を
    打った後に約 70 分止まった）。why に並びを渡せば、空にしなかった訳を 1 つ足す。"""
    if payload.get("background_tasks"):
        return _refuse(why, NOT_CLEARED_BACKGROUND)
    pane, left, reason = _clear_pane(got, payload, attrs, h, me)
    if reason:
        return _refuse(why, reason)
    if not left:
        # 打った /clear が送られずに残ったとき（打った直後に会話がまた動き出したなど）、次の試しと --move・--nudge が人の字と見分ける
        provision.mark(got["cwd"], got["root"], {wakenames.CLEAR_TYPED: got["session"]}, gitx)
    status, detail = keys.clear_talk(pane, h, pause, lambda: _session_changed(got), left)
    if status == "failed":
        return _refuse(why, f"{chat.CLEAR} を打てない（{detail}）")
    if status != "cleared":
        return _refuse(why, f"{chat.CLEAR} を打ったが、会話が空になったのを見られない")   # この待ち受けが続く（次の待ち受けが張られたかが分からない）
    provision.mark(got["cwd"], got["root"], {**(marks or {"cleared": attrs["ask"]}), wakenames.CLEAR_TYPED: None}, gitx)
    return True


COMPACT_LOOKS = 120   # /compact を打ってから、完了した（compact の後の会話の始まりの待ち受けが印を外した）のを見る回数（5 秒ごと。10 分）
IDLE_LOOKS = 6   # ターンの終わりの直後に会話がまだ動いていると見えたとき、手が空くのを見直す回数（5 秒ごと。--rest は次の拍で見直す）
MOVED = "会話が動いた（会話の記録にターンの行が足された）"   # compact_now が still で打たなかった訳


def still_since(path):
    """今の会話の記録の終わりから、ターンの行が足されていなければ真を返す口（compact_now の still。wakestate.turned）。記録の場所が
    分からなければ None（会話が動いたかを見られない）。"""
    if not path:
        return None
    try:
        start = os.path.getsize(path)
    except OSError:
        start = 0   # 記録がまだ無い・読めない（読めるようになった後の行は、全部を足された行と見る）
    return lambda: not wakestate.turned(path, start)[0]


def _idle_or_why(pane, h, pause):
    """Stop の直後は herdr の会話の状態がまだ動いているのままのことがあるので、手が空くのを IDLE_LOOKS 回まで見直す。空かなければ訳。"""
    for n in range(IDLE_LOOKS):
        if (h.agent(pane) or {}).get("agent_status") in IDLE:
            return None
        if n == IDLE_LOOKS - 1:
            return "会話がまだ動いている"
        pause()
    return None


def _compact_pane(got, payload, attrs, h, pause, me, busy, still):
    """/compact を打つ窓の確かめ。打てるなら (窓, None)、打てないなら (None, 訳)。"""
    try:
        jobs = (attrs.get("job"), got.get("job"), chat.attach_id(None, payload.get("session_id")))
        pane = talk_window(got["cwd"], h, [me()], jobs)
        if pane is None:
            return None, "この会話の居る窓を 1 つに確かめられない"
        if busy:
            pause()   # Stop の直後は、窓に入力フィールドがまだ戻っていないことがある
            if not still():
                return None, MOVED
        reason = None if busy else _idle_or_why(pane, h, pause)
        if reason:
            return None, reason
        box = chat.typed(h.read(pane, 40, ansi=True))
        if box is None:
            return None, "窓の入力フィールドが見えない"
        if box:
            return None, f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」）"
    except h.Error as e:
        return None, f"{term.NAME} を読めない（{e}）"
    return pane, None


def compact_now(got, payload, attrs, h=term, pause=lambda: time.sleep(5), me=lambda: chat_proc.host()[0], looks=None, still=None):
    """止まった会話の窓に /compact <焦点> を打ち、完了した（compact の後の会話の始まりの待ち受けが印 company.compact を外した）のを見たら
    None。打たなかった・完了したのを見られなかった訳を返す（印は外さない）。窓の確かめは clear_now と同じ（自分の会話の居る窓・手が空いて
    いる・入力フィールドが空）。裏の処理（background_tasks）が残る会話は、herdr がターンを終えていても working と出すので、窓の会話の
    状態の代わりに still（呼ぶ側が見始めた所から、会話の記録にターンの行が足されていなければ真。still_since）で手が空いたと見る。
    still が無ければ打たない。裏の処理が残ったまま打ってよいのは、compact の後も裏の処理が動き続け、終わりの知らせが縮めた後の
    会話に届くため（2026-10-25 に手元の全アカウントの会話の記録で、裏の処理の起動と終わりの間に compact が挟まった 325 件は、どれも知らせが
    compact の後に届いた。compact の後の会話には Claude Code が動いている処理を task_status の行で添える。my_notes のタスク 807aee）。"""
    busy = payload.get("background_tasks")
    if busy and still is None:
        return NOT_CLEARED_BACKGROUND
    pane, reason = _compact_pane(got, payload, attrs, h, pause, me, busy, still)
    if reason:
        return reason
    focus = attrs.get(wakenames.COMPACT_FOCUS)
    why = keys.compact_talk(pane, h, pause, lambda: not gitx.worktree_attrs(got["cwd"]).get(wakenames.COMPACT),
                            f"{chat.COMPACT} {focus}" if focus else chat.COMPACT, COMPACT_LOOKS if looks is None else looks)
    return why and f"{chat.COMPACT} を{why}"
