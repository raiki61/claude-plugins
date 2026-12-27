"""待ち受け（wake_hook.py）の keepalive の時計と遅れた差し戻し: keepalive の時計 Warm（warm_for が作る）と、止まる前の差し戻しを遅れて送る口
Late（late_for が作る）。どちらも wake.watch の idle に渡す。送るかの判断の元になる仕事の並び（work_of など）もここに置く。
ターンの終わりの確かめ（wake_check.py）は持たない。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import typing

from kit import filex
from kit.outcome import Refused
import deptattrs
import gitx
import placeattrs
import roleshape
from ports import chat, chat_price, chat_proc, chat_talk
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision
from wake_compact import (CONSULT_TEXT, Consult, compact_judge, compact_log, forced_buy, forced_line, keepalive_plan,
                          sent, warm_log)
from wake_knot import open_children
import installed
from wake_window import MOVED, compact_now, still_since

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from companytypes import Keepalive
    from porttypes import Payload
    from renttypes import KeepPlan
    from taskcore.viewtypes import LogRow
    from wakestate import Turn
    from wake_compact import LineOf
    from waketypes import TurnMark, WakePlan, WarmExtra

    Nudge = Callable[[Payload, str, deptattrs.Attrs], str | None]   # 差し戻しの文を決める口（stops.stop_reason）

    class CompactWith(typing.Protocol):
        """窓に /compact を打つ口（compact_now）。打てたら None、打てなければ訳。"""

        def __call__(self, turn: Turn, attrs: deptattrs.Attrs, /, *, still: Callable[[], bool]) -> str | None: ...

    class KeepaliveOf(typing.Protocol):
        """場所の keepalive の設定を読む口（roleshape.keepalive_of）。read は読みの倍率。"""

        def __call__(self, cwd: str, attrs: deptattrs.Attrs, /, *, read: float) -> Keepalive | None: ...


def asking(attrs: deptattrs.Attrs) -> bool:
    """受けたタスクがまだ閉じていない（company.ask が在り、company.delivered でない）か。--done・--rest の印は warm_marked が見る。"""
    return bool(attrs.ask) and attrs.delivered != attrs.ask


def warm_marked(attrs: deptattrs.Attrs) -> str | None:
    """区切り・終わり・起動し直しの印が在れば、その訳。無ければ None。"""
    marks = {wakenames.REST: "区切りの印（--rest）", wakenames.COMPACT: "区切りの印（--compact）", wakenames.FINISHED: "終わりの印（--done）",
             wakenames.RESTARTING: "起動し直しの印（--move --if-changed）"}
    return next((f"{v}が在る" for k, v in marks.items() if attrs.value(k)), None)


def awaited(got: WakePlan, attrs: deptattrs.Attrs, records: list[LogRow] | None = None) -> list[str]:
    """この会話が返事か答えを待つタスクの並び（keepalive の控えの鍵の一部）。出したタスクのうち閉じていない物（open_children）を
    "child:<タスク番号>" で、回答待ちのまま保留にしたタスク（--wait --park）を "parked:<タスク番号>" で並べる。どちらも、返事の結果報告の知らせか
    答えでこの会話のターンが始まる（保留の間は、会話が --rest を打たない限り空にしない。references/rest.md）。"""
    return ([f"child:{c}" for c in open_children(got, attrs, records)]
            + sorted(f"parked:{p['id']}" for p in deliver.parked_of(attrs)))


def work_of(got: WakePlan, attrs: deptattrs.Attrs) -> list[str]:
    """keepalive の控えの鍵にする、この会話の終わっていない仕事のうちタスクの分の並び（受けたタスクが閉じていなければ "ask:<タスク番号>" と、
    awaited）。空なら、仕事は終わっている。"""
    return ([f"ask:{attrs.ask}"] if asking(attrs) else []) + awaited(got, attrs)


def work_unwanted(got: WakePlan, attrs: deptattrs.Attrs) -> str | None:
    """keepalive を送らない場所の属性なら、その訳（keepalive の skipped の行〔watch.jsonl〕の detail）。送ってよければ None。送るのは、
    区切り（--rest・--compact）・終わり（--done）・起動し直し（--move --if-changed）の印が無く、仕事が終わっていない（work_of が
    空でない）ときだけ（タスク番号の設計の 3.4）。"""
    why = warm_marked(attrs)
    if why or work_of(got, attrs):
        return why
    head = "今のタスクを結果報告し" if attrs.ask else "タスクを受けておらず"
    return f"{head}、閉じていない出したタスクも保留のタスクも無い"


@dataclasses.dataclass(frozen=True)
class Wait:
    """仕事が終わらないまま終えたターンの後の待ち: tasks は待つ物（裏の処理の id と work_of）の並びで、keepalive の控えの鍵。running はターンの終わりに
    裏で動いていた処理の数（chat_talk.running_tasks。分からなければ None）、ended は、会話が自分で終えたターンの終わりか（待ち受けの送った文で
    始まったターンと、前の版の待ち受けから替わった後では偽）。"""

    tasks: list[str]
    running: int | None = None
    ended: bool = False


@dataclasses.dataclass(frozen=True)
class Terms:
    """この待ちで keepalive を続けるか compact するかを決める値段の側: conf は会社の形の keepalive の設定（every・text・ttl・limit）、plan は借りるか買うかの
    部品の答えか、聞けなかった訳（keepalive_plan。訳はログの行に添える。聞いていなければ None）、line は強制の線（トークン。forced_line。分からなければ
    None）、unpriced は読みの倍率の分からないモデルの名前（上限で止める待ちの行に足し、health.unpriced が注記に出す）。"""

    conf: Keepalive
    plan: KeepPlan | Refused | None = None
    line: int | None = None
    unpriced: str | None = None


class Warm:
    """keepalive の時計（タスク番号の設計の 3.4）。仕事が終わらないままターンを終えた会話に、プロンプトキャッシュの寿命が切れる
    前に、会社の形の keepalive の文を渡す（wake.watch の idle）。会話の記録（transcript_path）にターンの行（人の文か答え。type が user か assistant）が
    足されたら、会話が動いた（裏の処理の知らせや人の文でターンが始まった）ので、この待ちでは送らない（そのターンの終わりに張り直した
    待ち受けが、その時の属性とログで決める。会話が動いたのは送らなくてよい形なので、ログには書かない）。ターンの行でない行（手が空いた
    会話の要約 away_summary など）では止めない（wakestate.turned）。
    端末（ports.term）の窓の会話の状態は見ない（裏の処理が動いている間は、ターンを終えていても working と出るので、見ると 1 本も送らない。
    2026-10-23 に my_notes の調べものが約 11 時間止まった間、keepalive は 0 本だった。my_notes のタスク f55a1b）。送る前に場所の属性を
    読み直し、work_unwanted が訳を返せば送らない。同じ会話が同じ仕事（tasks。裏の処理の id と work_of の並び）の間に続けて送るのは
    plan（keepalive_plan。借りるか買うかの部品の答え）が在れば、送る時刻は plan の due（無ければターンの終わりから conf の every 秒）、
    止めるのは plan の action が buy のとき。plan が無い（部品が無い・答えない）ときは conf の limit 本まで（wakestate.warm_state）。
    部品が答えるか強制の線 line が分かる（compact が真）なら、送る時刻に先に compact の判断を聞き（設計書
    docs/specs/2026-10-24-rent-or-buy-design.md の 6 の compact の指針。_compact）、打つなら keepalive は送らない。ended が真で強制の線が
    分かるなら、最初の周（ターンの終わり）に、文脈が強制の線に着いたかだけを 1 度見る（_turn_end。ターンの終わりには問わない）。送るたびと、止めた時と、鳴った時に work_unwanted の訳が出てやめた時と、
    時計が誤りで止まった時に、keepalive の行を残す。送ったら控えに印を付ける（wakestate.waiting_kept。keepalive のターンで --tree の
    長い待ちの時計を戻さない）。"""

    def __init__(self, turn: Turn, wait: Wait, terms: Terms, sight: placeattrs.Sight = placeattrs.Sight(), compact_with: CompactWith = compact_now) -> None:
        self.turn, self.got, self.payload, self.sight = turn, turn.got, turn.payload, sight
        self.tasks, self.running = wait.tasks, wait.running
        self.conf, self.line = terms.conf, terms.line
        self.plan = None if isinstance(terms.plan, Refused) else terms.plan
        self.fixed = terms.plan.why if isinstance(terms.plan, Refused) else None
        self.unpriced: WarmExtra = {"unpriced": terms.unpriced} if terms.unpriced else {}
        self.compact = bool(self.plan) or self.line is not None   # 部品が無くても、強制の線に着いた会話は送る時刻に compact する（compact_judge）
        self.ended = wait.ended and self.line is not None   # ターンの終わりの強制の線の判断（_turn_end）をまだしていない
        self.compact_note: str | None = None   # compact を打たなかった訳（部品の reason か聞けなかった訳。keepalive の行に添える）
        self.failed = False   # この待ちで compact を打てなかった（ターンの終わりに打てなかったら、同じ周の送る時刻に打ち直さない）
        self.compact_with = compact_with
        path = chat_talk.transcript(self.payload)
        assert path is not None   # 会話の記録の場所が分からなければ、keepalive を送らない（_unwarmed）
        self.path = path
        since, self.pos, self.off = sight.now(), self._size(), False
        self.due = (self.plan["due"] if self.plan else None) or since + self.conf["every"]

    def _size(self) -> int:
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0   # 記録がまだ無い・読めない（読めるようになった後の行は、全部を足された行と見る）

    def _moved(self) -> bool:
        """前に見た所から、会話の記録にターンの行が足されたか（wakestate.turned）。"""
        moved, self.pos = wakestate.turned(self.path, self.pos)
        return moved

    def _log(self, attrs: deptattrs.Attrs, **extra: typing.Unpack[WarmExtra]) -> None:
        warm_log(self.got, attrs, self.tasks, self.sight.now, **extra)

    def _skip(self, attrs: deptattrs.Attrs, detail: str) -> None:
        self.off = True   # この待ちでは、もう控えも記録も見ない
        self._log(attrs, status="skipped", detail=detail)

    def __call__(self) -> str | None:
        if self.off:
            return None
        try:
            return self._tick()
        except Exception as e:  # keepalive の誤りで待ち受けを落とさない（落ちると知らせと順番待ちが次のターンの終わりまで止まる）
            self.off = True
            filex.warn(f"注記: keepalive の時計が誤りで止まった。この待ちでは送らない（{type(e).__name__}: {e}）")
            with contextlib.suppress(Exception):
                self._log(deptattrs.NONE, status="skipped", detail=f"時計が誤りで止まった（{type(e).__name__}）")
            return None

    def _tick(self) -> str | None:
        if self._moved():
            self.off = True   # 会話が動いた。送らなくてよいのでログにも書かない（そのターンの終わりの待ち受けが改めて決める）
            return None
        if self.ended:
            self.ended = False
            said = self._turn_end()
            if said is not None:
                return said[0]
        return None if self.sight.now() < self.due else self._on_time()

    def _on_time(self) -> str | None:
        """送る時刻の判断。渡す文か None。送らないと決めた待ちは止め（off）、訳をログに残す。"""
        attrs = self.sight.attrs_of(self.got["cwd"])
        why = work_unwanted(self.got, attrs)
        if why:
            self._skip(attrs, why)
            return None
        state = wakestate.warm_state(self.got["inbox"], self.got["place"], self.got["session"], self.tasks)
        if state.stopped:
            self.off = True
            return None
        said = self._compact(attrs, state) if self.compact and not self.failed else None
        if said is not None:
            return said[0]
        if self._spent_enough(state):
            self._stop(attrs, state)
            return None
        judged: WarmExtra = {"compact": self.compact_note} if self.compact_note else {}
        return self._send(attrs, state, self.conf["text"], **judged)

    def _spent_enough(self, state: wakestate.WarmNote) -> bool:
        """この仕事の間は keepalive をもう送らなくてよいか。部品の答え（plan）が在ればその答え、無ければ送った本数の上限で決める。"""
        return self.plan["action"] == "buy" if self.plan else state.sent >= self.conf["limit"]

    def _stop(self, attrs: deptattrs.Attrs, state: wakestate.WarmNote) -> None:
        """この仕事の間は keepalive をもう送らないと控えに書き、訳をログに残す。"""
        self.off = True
        wakestate.warm_note(self.got["inbox"], self.got["place"], self.got["session"], self.tasks, dataclasses.replace(state, stopped=True))
        if self.plan:
            self._log(attrs, sent=state.sent, spent=state.spent, status="stopped", reason=self.plan["reason"],
                      detail=f"借りるか買うかの部品が止めると答えた（{self.plan['why']}）")
        else:
            row: WarmExtra = {"sent": state.sent, "limit": self.conf["limit"], "status": "stopped", "detail": "送る本数の上限に着いた",
                              **self.unpriced}
            self._log(attrs, **row)

    def _send(self, attrs: deptattrs.Attrs, state: wakestate.WarmNote, text: str, **extra: typing.Unpack[WarmExtra]) -> str:
        """text を送る（keepalive の文か compact の焦点の問い）。送った本数と費用の累計を控えに足し、ログに行を残す。"""
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        spent = state.spent + (self.plan["rent"] if self.plan else 0)
        wakestate.warm_note(inbox, place, session, self.tasks, wakestate.WarmNote(sent=state.sent + 1, spent=spent))
        wakestate.waiting_kept(inbox, place)
        row: WarmExtra = {"sent": state.sent + 1, **extra}
        if self.plan:
            row.update({"spent": spent, "reason": self.plan["reason"]})
        else:
            row.update({"limit": self.conf["limit"], "fixed": self.fixed, **self.unpriced})
        self._log(attrs, **row)
        return text

    def _turn_end(self) -> tuple[str | None] | None:
        """ターンの終わりの強制の線の判断。待ち受けが張った最初の周に 1 度だけ、文脈が強制の線に着いていれば問わずに打つ（_compact の
        forced_only）。打てば _compact と同じ組、ほかは None（送る時刻を待つ）。ターンの終わりには問わない（計画の 4.3。単独の要求が
        1 本増え、多くが空振りだった。区切りは会話が --compact で印す）。ログには打った時だけ書く（毎回のターンの終わりに書くとログが
        埋まる）。順番待ちにタスクが在れば見ない（check が HOLD を返して渡すのを待っているタスクより先に打たない）。"""
        attrs = self.sight.attrs_of(self.got["cwd"])
        if work_unwanted(self.got, attrs):
            return None   # 送る時刻に _tick が訳をログに残す
        if wakequeue.queued(self.got["inbox"], self.got["place"]):
            return None
        if not self.running and deliver.stop_verdict(self.payload, attrs, 0, installed.RUN):
            # 結果報告していないタスクが在り、裏の処理も無い: Stop フック（stops.stop_hook）がこのターンの終わりを差し戻している（ターンは終わっていない）か、
            # 入力の待ち行列に残った知らせで会話がすぐ再開する（再開しなければ Late が差し戻しを送る）。打たない
            # （2026-10-26 の見渡し。タスク番号 3ddd8e）
            return None
        state = wakestate.warm_state(self.got["inbox"], self.got["place"], self.got["session"], self.tasks)
        if state.stopped:
            return None
        return self._compact(attrs, state, forced_only=True)

    def _compact(self, attrs: deptattrs.Attrs, state: wakestate.WarmNote, forced_only: bool = False) -> tuple[str | None] | None:
        """送る時刻か、ターンの終わり（forced_only）の compact の判断（設計書 6 の compact の指針 1〜3）。打つか問うなら、Warm が返す物を
        1 つだけ入れた組（問いの文か、打ったなら None）。打たないなら None（keepalive の判断に進む。部品の訳は self.compact_note に置き、
        keepalive の行に添える）。ターンの終わりと、会話が終わり際と答えた（控えの ending。consult_answer）待ちでは、部品に聞かずに
        強制の線だけを見る（問わない。延期の上限を超えて問わずに打つこともしない）。"""
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        mine = wakestate.compact_state(inbox, place, session)
        kept = mine.kept()
        if forced_only or mine.ending:
            found = forced_buy(self.payload, self.line) or (
                None if forced_only else Refused("会話が仕事の終わり際と答えた（skip: end）待ちなので、強制の線のほかは compact しない"))
        else:
            found = compact_judge(self.payload, self.conf["ttl"], Consult(True, kept.deferred), line=self.line)
        if found is None:
            return None
        if isinstance(found, Refused) or found["action"] != "buy":
            self.compact_note = found.why if isinstance(found, Refused) else found.get("reason")
            return None
        if found.get("consult"):
            wakestate.compact_note(inbox, place, session, dataclasses.replace(kept, asked=True))
            return (self._send(attrs, state, CONSULT_TEXT, status="asked", compact=found.get("reason")),)
        return self._compact_now(attrs, kept, found.get("reason"), {"when": "turn-end"} if forced_only else {})

    def _compact_now(self, attrs: deptattrs.Attrs, kept: wakestate.CompactNote, reason: str | None, turn: TurnMark) -> tuple[None] | None:
        """判断で compact を打つ。印と控えを書いてから打ち、打てなければ外す。返す物は _compact と同じ。kept は延ばした回数と終わり際の控え、
        reason は部品か強制の線の訳、turn はログの行でターンの終わりの判断を送る時刻の判断と分ける印。"""
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        marks = {wakenames.COMPACT: session, wakenames.COMPACT_FOCUS: None}
        provision.mark(self.got["cwd"], self.got["root"], marks, gitx)
        wakestate.compact_note(inbox, place, session, dataclasses.replace(kept, judged=True, forced=reason == "forced"))
        try:   # 裏の処理が残る会話は、窓の会話の状態の代わりに、この待ちで会話が動いていないかを見る（compact_now の still）
            failed = self.compact_with(self.turn, attrs.over(marks), still=lambda: not self._moved())
        except Exception as e:  # 印を残すと keepalive が止まるので、打てなかったのと同じに扱って印を外す
            failed = f"{type(e).__name__}: {e}"
        if failed is None:
            self.off = True
            self._log(attrs, status="compacted", compact=reason, **turn)
            compact_log(self.got, attrs, self.sight.now, status="compacted", mouth="forced" if reason == "forced" else "keepalive",
                        focus=False, **turn)
            return (None,)   # compact の後の会話の始まりの待ち受けが、会話を起動する
        provision.mark(self.got["cwd"], self.got["root"], {wakenames.COMPACT: None, wakenames.COMPACT_FOCUS: None}, gitx)
        wakestate.compact_note(inbox, place, session, kept)
        if failed == MOVED:
            self.off = True   # 会話が動いた。送らなくてよいのでログにも書かない（_tick と同じ）
            return (None,)
        self.compact_note, self.failed = f"compact を打てなかった（{failed}）", True
        return None


LATE_WAIT = 30.0   # 待ち行列に残った知らせで会話が再開するのを待つ秒（ふつうはターンの終わりの直後に渡る。Late）
# 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
# terms: english-begin
LATE_NOTE = ("(A notice left in the input queue at the end of the turn did not resume the conversation, so the send-back that "
             "would have fired at the stop is sent here.)\n")
# terms: english-end


class Late:
    """止まる前の差し戻しを、待ち受けが遅れて送る口（wake.watch の idle）。Stop フック（stops.stop_hook）は、入力の待ち行列に
    積まれた知らせが残る間は差し戻さない（知らせが会話を再開させる。chat_talk.queued_inputs）。ただ、積まれたまま渡らない知らせもある
    （会話の記録で、Monitor の知らせや、取り出しの行を書かずに消えた知らせを見た）。そのときは差し戻しも止まった知らせも出ないまま
    部署が止まるので、ターンの終わりから LATE_WAIT 秒たっても会話の記録にターンの行が足されていなければ（still_since）、
    Stop フックと同じ差し戻し（stops.stop_reason。回数も止まった知らせも同じ控えで数える）を 1 度だけ送る。足されていれば、そのターンの
    終わりの Stop フックと待ち受けが決め直すので、この待ちでは送らない。"""

    def __init__(self, turn: Turn, sight: placeattrs.Sight = placeattrs.Sight(), nudge: Nudge | None = None) -> None:
        self.got, self.payload, self.sight, self.nudge = turn.got, turn.payload, sight, nudge
        self.since, self.still, self.done = sight.now(), still_since(chat_talk.transcript(turn.payload)), False

    def __call__(self) -> str | None:
        if self.done or self.sight.now() - self.since < LATE_WAIT:
            return None
        self.done = True
        try:
            attrs = self.sight.attrs_of(self.got["cwd"])
            assert self.still is not None   # 会話の記録の場所が分からなければ、この口を作らない（late_for）
            if not self.still() or not attrs.ask:
                return None
            if self.nudge is None:
                import stops   # 差し戻しの文と数え方は Stop フックと同じ物を使う。読むのはここに来たときだけ（待ち受けの起動を重くしない）
                self.nudge = stops.stop_reason
            reason = self.nudge(self.payload, self.got["cwd"], attrs)
        except Exception as e:  # 差し戻しを決められなくても待ち受けは止めない（止めると順番待ちを渡す者が居なくなる）。訳は待ち受けの出力に残す
            filex.warn(f"注記: 待ち行列に残った知らせで会話が再開しないので差し戻そうとしたが、決められない（{type(e).__name__}: {e}）")
            return None
        return LATE_NOTE + reason if reason else None


def late_for(turn: Turn, sight: placeattrs.Sight = placeattrs.Sight(), shells: Callable[[], int | None] = chat_proc.background_shells, again: bool = False) -> Late | None:
    """この待ち受けが差し戻しを遅れて送る（Late）なら Late、送らないなら None。送るのは、ターンの終わり（Stop）に、部署が結果報告の前か後の
    タスクを持ち、裏で動いている処理が無く（数が分からないときも）、入力の待ち行列に積まれた物が在って、Stop フックが差し戻さなかった
    ときだけ（chat_talk.resumers が待ち行列の数を返した形）。会話の記録の場所が分からなければ、会話が動いたかを見られないので送らない。
    again（待っている間に今の版の待ち受けに替わった。warm_for と同じ）なら送らない（ターンの終わりの時刻と記録の位置は前の版の
    待ち受けしか知らず、替わった時から測ると、もう動いている会話のターンの途中に差し戻しを入れうる）。"""
    payload = turn.payload
    if again or chat.event(payload) != "Stop" or not chat_talk.transcript(payload):
        return None
    attrs = sight.attrs_of(turn.got["cwd"])
    if not attrs.role or not attrs.ask or chat_talk.running_tasks(payload, shells) or not chat_talk.queued_inputs(payload):
        return None
    return Late(turn, sight)


def _drop_ending(got: WakePlan) -> None:
    """待ち受けの送った文で始まっていないターンが終わった: 新しい待ちなので、compact の控えの終わり際の skip（ending）を下ろす。"""
    mine = wakestate.compact_state(got["inbox"], got["place"], got["session"])
    if mine.ending:
        wakestate.compact_note(got["inbox"], got["place"], got["session"],
                               wakestate.CompactNote(asked=mine.asked, deferred=mine.deferred, judged=mine.judged))


def _background(payload: Payload, shells: Callable[[], int | None]) -> tuple[int | None, list[str]]:
    """ターンの終わりに裏で動いている処理の (数。分からなければ None, keepalive の控えの鍵にする並び。数しか分からなければ "count:<数>")。"""
    count = chat_talk.running_tasks(payload, shells)
    if not count:
        return count, []
    ids = chat_talk.running_ids(payload)
    return count, ids if ids is not None else [f"count:{count}"]


def _note_waiting(turn: Turn, attrs: deptattrs.Attrs, tasks: list[str], now: Callable[[], float]) -> None:
    """ターンの終わりに裏の処理 tasks を残したことを控えに書く。書けなくても待ち受けは続ける（--tree に長い待ちが出ないだけ）。"""
    got = turn.got
    try:
        wakestate.waiting_note(got["inbox"], got["place"],
                               wakestate.EndedTurn(got["session"], attrs.ask, tasks, now(), chat_talk.transcript(turn.payload)))
    except OSError as e:
        filex.warn(f"注記: 裏の処理を残したターンの控えを書けない（{e}）")


def _unwarmed(turn: Turn, attrs: deptattrs.Attrs, conf: Keepalive | None) -> str | None:
    """このターンの終わりから keepalive を送らない訳。送るなら空。conf は keepalive の設定（rent-or-buy の効かない場所では None）。"""
    if not conf:
        return "rent-or-buy を切っている（役か受け持ちの rent_or_buy = false）か、会社の形か寿命の値が読めない"
    why = work_unwanted(turn.got, attrs)
    if not why and not chat_talk.transcript(turn.payload):
        return "会話の記録の場所が分からず、会話が動いたかを見られない"
    return why


@dataclasses.dataclass(frozen=True)
class Shape:
    """keepalive を決めるのに、会社の形から読む口: conf_of は keepalive の設定（roleshape.keepalive_of）、line_of は強制の線（wake_compact.forced_line）。"""

    conf_of: KeepaliveOf = roleshape.keepalive_of
    line_of: LineOf = forced_line


def warm_for(turn: Turn, shape: Shape = Shape(), sight: placeattrs.Sight = placeattrs.Sight(), shells: Callable[[], int | None] = chat_proc.background_shells, again: bool = False) -> Warm | None:
    """この待ち受けが keepalive を送るなら Warm、送らないなら None。送るのは、その場所の役か受け持ちが rent-or-buy を切っておらず（rent_or_buy = false を書いていない）、会話の記録の
    場所が分かり、ターンの終わり（Stop）に、区切り・終わり・起動し直しの印が無く、仕事が終わっていない（受けたタスクがまだ閉じていないか、
    出したタスクか保留のタスクの返事を待つ。work_of）ときだけ。裏の処理が動いているかでは決めない（持ち主 2026-10-24「その裏作業が
    あればじゃなくて。ずっとのほうがいいんじゃないの」。my_notes のタスク 144229 と足し af82b2。司令塔は部署へタスクを出して結果報告を待ちながら
    ターンを終えるので、裏の処理はたいてい無い）。タスクを受けていない窓口も、出したタスクの返事を待つ間は送る。待つ物（tasks。控えの鍵）は、
    動いている裏の処理（_background）と work_of の並びで、替われば送った本数を数え直す。
    送らないときは、訳を watch.jsonl に keepalive の skipped の行で 1 行残す。残すのは次のターンの終わりだけ
    （ほかは keepalive に関わらない。全部に書くとログが埋まる）:
    - rent-or-buy の効く場所で、裏の処理か、閉じていない受けたタスク・出したタスク・保留のタスクが在る（印か会話の記録の場所で送らない）か、
      裏の処理が在って仕事が終わった
    - rent-or-buy を切った部署か、寿命の値が読めない部署で、結果報告していないタスクを受けて裏の処理を待つ
    ターンの終わりに裏の処理を残したかは、--tree が長く動かない部署を出すために、毎回控えに書く（wakestate.waiting_note）。again は前の版の
    待ち受けから、待っている間に替わった（hop）印で（起動の直後に替わった時は真にならない。main）、そのフックの入力は前の版が控えとログに書いた物なので、どちらも書き直さない。"""
    got, payload = turn.got, turn.payload
    if chat.event(payload) != "Stop":
        return None
    count, tasks = _background(payload, shells)
    attrs = sight.attrs_of(got["cwd"])
    if not again:
        _note_waiting(turn, attrs, tasks, sight.now)
    model = chat_talk.last_model(payload)
    rate = chat_price.read_rate(model)
    conf = shape.conf_of(got["cwd"], attrs, read=chat_price.CACHE_READ_RATE if rate is None else rate)   # 上限は会話のモデルの読みの値段で決める
    work = work_of(got, attrs) if conf else []   # ログを読む（awaited）のは keepalive を送りうる場所だけ
    why = _unwarmed(turn, attrs, conf)
    if why or conf is None:
        if not again and (conf and (count or work) or count and asking(attrs)):
            warm_log(got, attrs, tasks + work, sight.now, status="skipped", detail=why)
        return None
    state = wakestate.warm_state(got["inbox"], got["place"], got["session"], tasks + work)
    plan = keepalive_plan(payload, conf, state.spent, sight.now)
    line = shape.line_of(got, attrs)
    ended = not again and not ours(payload, conf)
    if ended:
        _drop_ending(got)
    return Warm(turn, Wait(tasks + work, count, ended), Terms(conf, plan, line, model if rate is None else None), sight)


def ours(payload: Payload, conf: Keepalive) -> bool:
    """終えたターンが、待ち受けの送った文（wake_compact.sent と、会社の形の keepalive の文）で始まったか（そのターンの終わりには、ターンの終わりの
    compact の判断を聞かない。keepalive は送る直前に聞き、問いの答えは consult_answer が読むので、聞くと同じ判断を重ねるか問いが続く）。
    会話の記録を読めなければ真（聞かない）。"""
    got = chat_talk.last_reply(payload)
    return got is None or sent(got[1]) or bool(conf["text"]) and conf["text"] in got[1]
