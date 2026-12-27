"""待ち受け（wake_hook.py）の compact と keepalive の判断（借りるか買うかの部品 rent-or-buy に聞く口）と、compact の区切りのターンの終わりに打つ回。

- 判断: compact を打つか（compact_judge・mark_judge。--compact の印のコマンド compacts.py も使う）と、keepalive を送る時刻（keepalive_plan）。
- 焦点の問い: keepalive の時刻に会話へ焦点を問い（CONSULT_TEXT）、その答えを読む（reply_answer・consult_answer）。
- 打つ回: 印の在るターンの終わりと compact の後の会話の始まりに check が返す物（compact_turn）。窓に打つのは wake_window.compact_now。
- 記録: 受信箱のログの compact の行と、watch.jsonl の keepalive の行（compact_log・warm_log）。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
import typing
import unicodedata

from kit import filex, timex
import deptattrs
import gitx
import rentx
import roleshape
import rolelaunch
import tmproom
import wakenames
import wakestate
from nodes import deliver, keys, provision
from ports import chat, chat_talk
from wake_window import MOVED, compact_now, still_since

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from talktypes import TalkRow
    from companytypes import Keepalive
    from delivertypes import CompactJudged
    from porttypes import Payload
    from renttypes import KeepPlan, RentAnswer, RentAsk
    from taskcore.viewtypes import ConsultReply, LogRow, WatchRow
    from wakestate import Turn
    from waketypes import Verdict, WakeHere, WakePlan, WakeTalk, WarmExtra

    _Size = tuple[int | None, str | None]                                # トークンの数か、分からない訳
    WindowOf = Callable[[str, deptattrs.Attrs], _Size]                   # 場所の会話の自動の compact の線（roleshape.auto_compact_of）
    LineOf = Callable[[WakeHere, deptattrs.Attrs], _Size]                # 場所の会話の強制の線（forced_line）
    TtlOf = Callable[[str, deptattrs.Attrs], int | None]                 # 場所の会話のキャッシュの寿命（roleshape.cache_ttl_of）


def context_of(path: str | None, tail: int = 2_000_000) -> int | None:
    """会話の記録（transcript_path）の最後の応答が読んだ文脈のトークン（input + cache_read + cache_creation）。読めなければ None。
    数が全部 0 の行（Claude Code が書く <synthetic> の応答。エラーや割り込みの行）は飛ばす。"""
    if path is None:
        return None
    try:
        lines = filex.tail(path, tail).splitlines()
    except (OSError, TypeError):
        return None
    for line in reversed(lines):
        if b'"usage"' not in line:
            continue
        try:
            row: TalkRow = json.loads(line)
            usage = (row.get("message") or {}).get("usage") or {}
        except ValueError:  # noqa: S112 書きかけの行は飛ばし、前の応答の数を使う
            continue
        size = ((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                + (usage.get("cache_creation_input_tokens") or 0))
        if size:
            return size
    return None


RENT: RentAsk = rentx.ask   # 借りるか買うかの部品（rent-or-buy）に聞く口（rentx.ask。試験が差し替える）
# keepalive の時刻の compact で、会話の skip（今は困る）を受けて延ばす回数の上限。越えたら聞かずに焦点なしで打つ（設計書
# docs/specs/2026-10-24-rent-or-buy-design.md の 6 の compact の指針 3）。延ばすたびに最悪の費用の倍率が悪くなる（同じ設計書の 2.3）ので、
# 区切りの悪い時を 2 回まで避けるだけにする。記録（keepalive の行〔watch.jsonl〕の compact）で skip の数を見てから詰める
DEFER_LIMIT = 2
# compact の焦点を問う文（keepalive の文の代わりに送る。設計書の 6 の compact の指針 2。英語なのは keepalive の文と同じく書く分を減らすため）。
# 仕事の終わり際の会話は skip: end と答え、延期の数に数えずにその待ちでは問い直さない（計画 works-dispatch/docs/specs/
# 2026-10-25-compact-restart-plan.md の 4.2。数えると、終わり際だと答えた会話を延期の上限で縮める）
CONSULT_TEXT = ("keepalive ping, and a good time to compact. Use no tools. Reply with one line naming what the summary must keep, "
                "or with skip: and the reason if compacting now would hurt. If your work is about to end, reply skip: end.")


def sent(text: str | None) -> bool:
    """文が、待ち受けの送る文（keepalive・compact の焦点の問い・一時の置き場の大きさの知らせ）のどれかを含むか。人の文で始まったターンと
    分けるのに使う（asyncRewake の文は「Stop hook blocking error from command ...: 」などで包まれて届くので、含むかで見る）。"""
    return any(t in (text or "") for t in (rolelaunch.KEEPALIVE_TEXT, CONSULT_TEXT, tmproom.HEAD))


END_SKIP = "end"   # 終わり際の skip の訳（CONSULT_TEXT の skip: end）
# 問いで増える出力のトークン（計画の 4.2 の Q_k ≈ (300 − 5)·p_o。300 は問いの答え、5 は差し替わる keepalive の答え。どちらも 2.1 で
# 測った数）。額にするのは部品で、単価は写さない（consult_output_tokens）
CONSULT_OUTPUT_TOKENS = 300 - 5
# 問いで焦点が返らない割合（計画の 4.2 の w_k。ログの consult の行で役ごとに数えるまでは 0 と置く）
CONSULT_MISS = 0
FOCUS_CHARS = 300   # 会話の答えから焦点に採る字の上限（窓に打つ 1 行）


def decision_key(payload: Payload) -> dict[str, str]:
    """部品の判断の記録に残す鍵（{"key": "<会話の id>/<8 桁の hex>"}。会話の id が無ければ空の表）。後で --rent-effect（rentfx）が、
    判断の時刻を含む待ちの実際の費用を、この鍵に結果の行として足す（docs/rent-effect.md）。"""
    sid = payload.get("session_id")
    return {"key": f"{sid}/{os.urandom(4).hex()}"} if isinstance(sid, str) and sid and len(sid) <= 180 else {}


def forced_line(got: WakeHere, attrs: deptattrs.Attrs, window_of: WindowOf = roleshape.auto_compact_of) -> _Size:
    """その場所の会話の強制の線（rolelaunch.forced_line。Claude Code の自動の compact の線の手前）。(トークン, None) か、無ければ (None, 訳)。"""
    window, why = window_of(got["cwd"], attrs)
    return (rolelaunch.forced_line(window), None) if window else (None, why)


def forced_buy(payload: Payload, line: int | None) -> RentAnswer | None:
    """会話の文脈が強制の線 line（forced_line。無ければ None）に着いていれば、部品に聞かずに打つ答え（reason は forced）。着いていない・
    文脈を読めないなら None。"""
    size = context_of(chat_talk.transcript(payload)) if line else None
    if line is None or size is None or size < line:
        return None
    return {"action": "buy", "reason": "forced", "consult": False, "prep": None,
            "why": f"文脈が {size} トークンで、強制の線 {line} トークンに着いた", "context": size}


@dataclasses.dataclass(frozen=True)
class Consult:
    """会話への焦点の問いの進み具合: ask は打つ前に会話に焦点を問うか、deferred は会話が skip と答えて延ばした回数、answer は問いへの会話の答え
    （reply_answer。問う前の判断なら None）。"""

    ask: bool
    deferred: int = 0
    answer: ConsultReply | None = None


def compact_judge(payload: Payload, ttl: int | None, consult: Consult, line: int | None = None) -> tuple[RentAnswer | None, str | None]:
    """compact を打つかを部品に聞く（rent-or-buy compact。文脈の大きさ・モデル・前の compact からの余分な読みの累計は部品が会話の記録から
    読む）。(部品の答え, None) か、聞けなければ (None, 訳)。consult は会話への焦点の問いの進み具合（Consult。answer が在れば 2 回目の判断）。
    line は強制の線（forced_line。無ければ None）で、会話の文脈がそこに着いていれば forced を真にして渡す（部品は聞かずに buy と答える。
    設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 2.3）。部品が答えない・buy でない（forced を知らない古い版）ときも、着いて
    いれば buy（reason は forced）を返す（部品が無い会社でも、自動の compact の線を上げた後に会話が伸び続けない）。
    問う前の判断（ask が真で answer が無い）には、問いで増える費用（CONSULT_OUTPUT_TOKENS と CONSULT_MISS）を足す（計画の 6 の足す 4）。
    その入力を知らない古い部品が断ったら（訳にその鍵の名が出る）、足さずに聞き直す。"""
    forced = forced_buy(payload, line)
    if ttl:
        facts: dict[str, object] = {
            "lifetime": ttl, "ask": consult.ask, "deferred": consult.deferred, "defer_limit": DEFER_LIMIT if consult.ask else 0,
            "forced": forced is not None, **decision_key(payload), **({} if consult.answer is None else {"answer": consult.answer})}
        cost = ({"consult_output_tokens": CONSULT_OUTPUT_TOKENS, "consult_miss": CONSULT_MISS}
                if consult.ask and consult.answer is None else {})
        found, why = RENT("compact", {**facts, **cost}, chat_talk.transcript(payload))
        if found is None and cost and "consult_" in (why or ""):   # 古い部品は知らない鍵の名を添えて断る（unknown keys）
            found, why = RENT("compact", facts, chat_talk.transcript(payload))
    else:
        found, why = None, "キャッシュの寿命が分からない"
    if forced and (found is None or found.get("action") != "buy"):
        heard = f"部品に聞けない: {why}" if found is None else f"部品の答えは {found.get('action')!r}"
        said: RentAnswer = {**forced, "why": f"{forced['why']}（{heard}）"}
        return said, None
    return found, why


def reply_answer(reply: str | None) -> ConsultReply:
    """焦点の問い（CONSULT_TEXT）への会話の答えを部品の answer の形にする。最初の空でない行が skip: で始まれば延ばす（訳はその後ろ。
    skip の後ろに : の無い字〔Skip list…〕は焦点と読む）、ほかの字なら進めて、その行を焦点にする。答えが無ければ延ばす。"""
    line = next((x.strip() for x in (reply or "").splitlines() if x.strip()), "")
    if not line:
        return {"go": False, "why": "no reply"}
    flat = unicodedata.normalize("NFKC", line)   # 全角のコロンも : と読む
    if flat[:4].lower() == "skip" and flat[4:].lstrip(" ").startswith(":"):
        return {"go": False, "why": flat[4:].lstrip(" :").strip() or "skip"}
    return {"go": True, "prep": {"focus": line[:FOCUS_CHARS]}}


def ending(answer: ConsultReply) -> bool:
    """問いへの答え（reply_answer）が終わり際の skip（skip: end。訳の頭の語が end で、その後が行末か記号）か。"""
    why = "" if answer.get("go") else str(answer.get("why") or "")
    return re.match(rf"{END_SKIP}\s*(?:$|[^\w\s])", why.strip().lower()) is not None   # end の後が語なら（end user ...）当てない


def reply_kind(answer: ConsultReply) -> str:
    """ログの consult の行に書く答えの種類（focus・end・skip・none。読めない答えは consult_answer が unreadable と書く）。"""
    if answer.get("go"):
        return "focus"
    return "end" if ending(answer) else "none" if answer.get("why") == "no reply" else "skip"


def compact_log(got: WakeTalk, attrs: deptattrs.Attrs, now: Callable[[], float] = time.time, **extra: typing.Unpack[LogRow]) -> None:
    """受信箱のログに compact の行を残す（印のコマンドの判断と、compact を打った口。計画の 6 の足す 7 と 8 の測り。to が無いので知らせ
    としては読まれない）。書けなくても止めない。"""
    row: LogRow = {"kind": "compact", "at": now(), "place": got["cwd"], "session": got["session"], "ask": attrs.ask, **extra}
    try:
        deliver.log(got["inbox"], row)
    except OSError as e:
        filex.warn(f"注記: compact の行をログに書けない（{e}）")


def consult_answer(turn: Turn, attrs: deptattrs.Attrs, ttl_of: TtlOf = roleshape.cache_ttl_of, line_of: LineOf = forced_line) -> deptattrs.Attrs:
    """keepalive の時刻に compact の焦点を問うた（Warm が CONSULT_TEXT を送った）ターンの終わり（Stop）に、
    会話の最後の答えを読んで部品に 2 回目の判断を聞く。打つなら compact の印（company.compact・company.compact-focus）を付けて、
    印を足した属性を返す。打たないなら延ばした回数を 1 足し、attrs をそのまま返す。問うていない・そのターンが問いで始まっていない（間に人の文などが入った）なら何もしない。
    終わり際の skip（skip: end。ending）は延ばした回数に数えず、控えの ending を立てて、その待ちでは問い直さない（Warm._compact。
    次の、待ち受けの送った文で始まっていないターンの終わりに warm_for が下ろす）。keepalive の行（watch.jsonl）の reply に、答えの種類
    （reply_kind か unreadable・interrupted）を書く（計画の 6 の足す 7）。"""
    got, payload = turn.got, turn.payload
    inbox, place, session = got["inbox"], got["place"], got["session"]
    mine = wakestate.compact_state(inbox, place, session)
    if not mine.asked:
        return attrs
    kept = mine.kept()
    got_reply = chat_talk.last_reply(payload)
    if got_reply is None or CONSULT_TEXT not in got_reply[1]:
        wakestate.compact_note(inbox, place, session, kept)   # 延ばした回数は足さない（次の keepalive の時刻にまた問う）
        warm_log(got, attrs, [], status="skipped", reply="unreadable" if got_reply is None else "interrupted",
                 detail="会話の記録を読めず、焦点の問いへの答えを読めない" if got_reply is None
                 else "そのターンが焦点の問いで始まっていない（間に人の文か知らせが入った）ので、答えを読まない")
        return attrs
    reply = got_reply[0]
    answer = reply_answer(reply)
    found, why = compact_judge(payload, ttl_of(got["cwd"], attrs), Consult(True, kept.deferred, answer), line_of(got, attrs)[0])
    row: WarmExtra = {"status": "answered", "answer": answer, "reply": reply_kind(answer)}
    if found and found["action"] == "buy":
        prep = found.get("prep") if isinstance(found.get("prep"), dict) else answer.get("prep")   # 強制の buy は prep を返さない
        focus = (prep or {}).get("focus")
        marks = {wakenames.COMPACT: session, wakenames.COMPACT_FOCUS: " ".join(str(focus).split()) if focus else None}
        provision.mark(got["cwd"], got["root"], marks, gitx)
        wakestate.compact_note(inbox, place, session, dataclasses.replace(kept, judged=True, forced=found.get("reason") == "forced"))
        row["compact"] = found.get("reason")
        warm_log(got, attrs, [], **row)
        return attrs.over(marks)
    wakestate.compact_note(inbox, place, session, dataclasses.replace(kept, ending=True) if ending(answer)
                           else dataclasses.replace(kept, deferred=kept.deferred + (1 if found else 0)))
    row["compact"] = found.get("reason") if found else why
    warm_log(got, attrs, [], **row)
    return attrs


def mark_judge(cwd: str, attrs: deptattrs.Attrs, transcript: str | None, ttl_of: TtlOf = roleshape.cache_ttl_of, line_of: LineOf = forced_line) -> CompactJudged:
    """--compact の印を打った時に、compact の費用の元が取れるか（計画の 4.2。compacts.compact_here が呼ぶ）。transcript はその会話の
    記録（無ければ None）。{worth, why, context, reason, spent, compact_cost} を返す。worth は、取れるなら真、取れないなら偽、記録を
    読めず決められないなら None（呼ぶ側は印を書く）。部品が答えれば、その action で決める（問いの費用は入れない。印のコマンドの要求は
    判断より前に払い終わっている）。答えなければ、文脈が強制の線に着いたか wakenames.COMPACT_FLOOR 以上かで決める。"""
    size = context_of(transcript) if transcript else None
    if size is None:   # 部品も同じ記録から読むので、聞かない
        return {"worth": None, "context": None, "reason": None, "spent": None, "compact_cost": None,
                "why": "会話の記録が見つからない" if not transcript else "会話の記録から文脈の大きさを読めない"}
    payload = chat_talk.payload_of(attrs.session, transcript)
    found, heard = compact_judge(payload, ttl_of(cwd, attrs), Consult(False), line=line_of({"cwd": cwd}, attrs)[0])
    row: CompactJudged = {"worth": None, "context": size, "reason": None, "spent": None, "compact_cost": None, "why": None}
    if found:
        row["reason"], row["spent"], row["compact_cost"] = found.get("reason"), found.get("spent"), found.get("compact_cost")
        if found["action"] == "buy":
            return {**row, "worth": True, "why": found.get("why")}
        return {**row, "worth": False, "why": f"借りるか買うかの部品が、まだ compact の費用の元が取れないと答えた（{found.get('why')}）"}
    if size < wakenames.COMPACT_FLOOR:
        return {**row, "worth": False, "reason": "floor",
                "why": f"文脈が {size} トークンで、{wakenames.COMPACT_FLOOR} トークンより小さく、compact の費用の元が取れない（{heard}）"}
    return {**row, "worth": True, "reason": "floor", "why": f"文脈が {size} トークンで、{wakenames.COMPACT_FLOOR} トークン以上（{heard}）"}


def _resumed(focus: str | None, judged: bool) -> str:
    """compact の後に始まった会話に渡す文。judged は、会話の頼みでなく費用の判断で打ったか。"""
    said = f"。焦点: {focus}" if focus else ""
    if judged:
        return (f"（待ちの間に、費用の判断で会話を compact した{said}。compact の前に受けていたタスクと待っていた物を要約から読む。"
                "待つ物がまだ届いていなければ、そのままターンを終える。裏の処理の終わりの知らせは compact の後にも届く）")
    return (f"（区切り〔--compact〕で会話を compact した{said}。compact の前に受けていたタスクと"
            "次の手を要約から読み、続ける。続きが回答待ちなどで今は無ければ、そのままターンを終える。裏の処理の終わりの知らせは"
            " compact の後にも届く）")


def _judged_failed(got: WakePlan, attrs: deptattrs.Attrs, why: str) -> None:
    """費用の判断で付けた印の compact を打てなかった（訳 why）ことを、控えとログに残す。"""
    mine = wakestate.compact_state(got["inbox"], got["place"], got["session"])
    wakestate.compact_note(got["inbox"], got["place"], got["session"], mine.kept())
    warm_log(got, attrs, [], status="compact-failed", detail=why)


def compact_turn(turn: Turn, attrs: deptattrs.Attrs, hands: keys.Hands = keys.Hands(), ttl_of: TtlOf = roleshape.cache_ttl_of, line_of: LineOf = forced_line) -> Verdict | None:
    """会話が compact の区切りと印した（--compact）か、keepalive の時刻の判断で印を付けた（consult_answer）ターンの終わり（Stop）か、
    compact の後の会話の始まり（SessionStart の compact）に、check が返す物。印がこの会話の物でなければ None。費用の判断は
    印を付けた時に完了している（--compact は compacts.compact_here が mark_judge で、keepalive の時刻は consult_answer で。印からターンの
    終わりまでに、前の compact から余分に読んだ額は減らない）ので、ここでは判断し直さずに打つ。判断で付けた印
    （wakestate.compact_state の judged）は、打てなければ会話を起動せずに印を外す（会話は待ちを続ける）。打てたら、ログの compact の行に
    打った口（mark か keepalive。keepalive の時刻の判断が強制の線で付けた印なら forced）を書く。hands は窓に打つ口の束（keys.Hands）。"""
    got, payload = turn.got, turn.payload
    if chat.event(payload) == "Stop" and not attrs.rest and not attrs.finished:
        attrs = consult_answer(turn, attrs, ttl_of, line_of)
    if not attrs.value(wakenames.COMPACT) or attrs.value(wakenames.COMPACT) != got["session"]:
        return None
    clear = {wakenames.COMPACT: None, wakenames.COMPACT_FOCUS: None}
    state = wakestate.compact_state(got["inbox"], got["place"], got["session"])
    judged = state.judged
    mouth = "forced" if state.forced else "keepalive" if judged else "mark"
    focus = attrs.compact_focus
    if chat.event(payload) == chat.START and payload.get("source") == "compact":
        provision.mark(got["cwd"], got["root"], clear, gitx)
        wakestate.compact_forget(got["inbox"], got["place"])
        return "wake", _resumed(focus, judged)
    if chat.event(payload) != "Stop" or attrs.rest or attrs.finished:
        return None
    still = still_since(chat_talk.transcript(payload))   # 裏の処理が残るときに、窓の会話の状態の代わりに見る（compact_now）
    why = compact_now(turn, attrs, hands, still)
    if why is None:
        compact_log(got, attrs, status="compacted", mouth=mouth, focus=bool(focus))
        return "end", None   # compact の後の会話の始まりの待ち受けが、続きをさせる
    return _not_compacted(got, attrs, why, judged, clear)


def _not_compacted(got: WakePlan, attrs: deptattrs.Attrs, why: str, judged: bool, clear: Mapping[str, str | None]) -> Verdict | None:
    """/compact を打てなかった（訳 why）ときに compact_turn が返す物。"""
    if why == MOVED and not judged:
        return None   # 会話は裏の処理の知らせで動いている。起動せずに印を残し、そのターンの終わりにまた試す
    provision.mark(got["cwd"], got["root"], clear, gitx)
    if judged:
        _judged_failed(got, attrs, why)
        return None   # 判断で付けた印は会話が頼んだ物でないので、起動せずに待ちを続ける（次の keepalive の時刻にまた判断する）
    return "wake", (f"（区切り〔--compact〕で compact できなかった: {why}。この会話のまま続ける。続きが今は無ければ、そのままターンを"
                    "終える）")


def warm_log(got: WakeTalk, attrs: deptattrs.Attrs, tasks: list[str], now: Callable[[], float] = time.time, /,
             **extra: typing.Unpack[WatchRow]) -> None:
    """受信箱の watch.jsonl（待ち受けの動きの記録。inboxio.log が種類で分ける）に keepalive の行を残す（送った・上限で止めた・送らなかった。to が無いので知らせとしては読まれない）。"""
    row: WatchRow = {"kind": "keepalive", "at": now(), "place": got["cwd"], "session": got["session"], "ask": attrs.ask,
           "tasks": tasks, **extra}
    try:
        deliver.log(got["inbox"], row)
    except OSError as e:
        filex.warn(f"注記: keepalive の行を書けない（{e}）")   # 書けなくても送る・止める（控えの本数で上限は効く）


def keepalive_plan(payload: Payload, conf: Keepalive, spent: float, now: Callable[[], float] = time.time) -> tuple[KeepPlan | None, str | None]:
    """この待ちで keepalive を送るか（action が rent なら送る、buy なら止める）と送る時刻（due。秒）を、借りるか買うかの部品に聞く
    （rent-or-buy keepalive。設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 6）。spent はこの待ちで送った分の費用の累計（ドル。
    wakestate.warm_state）。({action, due, rent, reason, why}, None) か、聞けなければ (None, 訳)（Warm は conf の every と limit で動く）。
    due は部品の next_at（会話の記録の最後の要求の始まり + 寿命 − 部品の余裕 margin_s）。rent か next_at が読めない答えは、聞けなかったのと同じに扱う。"""
    got, why = RENT("keepalive", {"lifetime": conf["ttl"], "spent": spent, "certain": True, "turn_end_at": timex.utc(now()),
                                  **decision_key(payload)}, chat_talk.transcript(payload))
    if got is None:
        return None, why
    rent = got.get("rent")
    if isinstance(rent, bool) or not isinstance(rent, (int, float)) or not rent >= 0:
        return None, f"借りるか買うかの部品の答えの rent が 0 以上の数でない（{rent!r}）"   # 費用が数えられないと止め時が来ない
    due = timex.epoch(got.get("next_at"))
    if due is None:
        return None, f"借りるか買うかの部品の答えの next_at を読めない（{got.get('next_at')!r}）"
    return {"action": got["action"], "due": due, "rent": rent, "reason": got.get("reason"), "why": got.get("why")}, None
