#!/usr/bin/env python3
"""wake ノード: タスクと結果報告の知らせを、宛先の会話の待ち受けで起動して届ける（タスク番号の設計
docs/specs/2026-10-17-reception-design.md の 3・4 章）。人の打つ入力フィールドに字を打ち込まない。
持つのは待ち受けの本体（watch）・知らせ（notice・mine）・順番待ちと待ち受けの状態の見立て（stalled・wait_blocks・held）。
ファイルは、印と錠が wakemark、控えと読んだ所が wakestate、順番待ちが wakequeue、属性の名前と鍵が wakenames に在る。

- 待ち受け（watch）: 部署と窓口の会話のターンの終わり・始まりに、Claude Code のフック（asyncRewake）が裏で起動する台本（入口は
  wake_hook.py）。その場所の会社の受信箱のログ（log.jsonl）を前に読んだ所から先だけ見る。宛先が自分の知らせの行が在れば、
  結果報告（kind deliver）はその 1 行を、順番待ち（kind queued）は入口の check が渡すタスクを stderr に出して 2 で終わる。宛先違いの行は
  会話に渡さない。
- 知らせ（notice）: 送る側が宛先の会社のログに {to: 「会社/名前」, id, kind, file, text, at} を 1 行足す。to が文字列の行だけが
  知らせ（ほかの行の to は、宛先の中身を持つ辞書）。
- 印（wakemark）: 待ち受けは受信箱の wake/<場所の鍵>.json に {names, session, owner, pid, token, place, since} を書き、動いている間は BEAT 秒
  ごとに更新の時刻を進める。送る側は、宛先の名前を持つ印の会話が生きていれば（alive。POSIX は owner の処理が在る、Windows は
  更新が FRESH 秒以内）知らせの行を足す（listening）。ターンの途中で待ち受けが居なくても、ターンの終わりに張り直した待ち受けが読む。
  会話が終わると Claude Code は待ち受けに TERM を送るので、入口は印を消して終わる（release）。
- 1 つの場所に待ち受けは 1 つ: 新しい待ち受けが印の token を書き替え、前の待ち受けはそれを見て 0 で終わる。新しい物は GRACE 秒
  待ってからログを読み始める（前の物が読み終えた所から続ける）。読んだ所は wake/<場所の鍵>.pos（ログの何バイト目まで）。初めての
  場所は、待ち受けを張った時のログの終わりから読む。読んだ所のファイルが在ること（has_history）が、その場所に待ち受けが居た跡。
  ログの読めない行は飛ばして先を読む（1 行のために、後の知らせを全部の会話で止めない）。会話に知らせるのは本社の待ち受けだけ
  （_bad_news）。読んだ所を書けない間（ディスクの空きが無いなど）は、落ちずに同じ行から読み直す（_advance）。
- 順番待ち（wakequeue）: 受信箱の queue/<場所の鍵>/<タスク番号>.json に 1 件 1 ファイル（enqueue）。タスク番号は時刻で始まるので、名前の順が
  積んだ順。先頭に回した件（front。--first）は、回した時刻の新しい順にその前に並ぶ。取るのは待ち受けの入口だけ（take）。
- タスクの錠: 部署の受けているタスク（属性 company.ask と依頼元）を書き換える道（待ち受けの take・--ask の窓への打ち込み・--take）は、
  受信箱の wake/<場所の鍵>.lock の錠（wakemark.ask_lock）を取ってから属性を読み直し、未結果報告のタスクが無いときだけ書く。
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
import typing

from kit import filex
import deptattrs
import wakemark
import wakenames
import wakestate
from taskcore import logs

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    import wakequeue
    from collections.abc import Callable, Container, Iterable, Mapping, Sequence
    from taskcore.viewtypes import LogRow
    from waketypes import Verdict, WakeOut
    from taskcore.wordtypes import RowKind

POLL = 1.0          # ログを見る間（秒）
BEAT = 5.0          # 印の更新の時刻を進める間（秒）
GRACE = 2.0         # 新しい待ち受けが、前の待ち受けが終わるのを待つ秒（前の物は POLL ごとに印を見る）
KINDS = {"ask": "タスク", "deliver": "結果報告", "queued": "タスク", "note": "タスクの足し", "say": "知らせ"}
HOLD: Verdict = ("hold", None)  # check の返り: 今は渡さず、BEAT ごとに check を呼び直す（fresh の部署を空にできるまで待つ）
QUEUED: typing.Final = "queued"   # 順番待ちに積んだ知らせの種類（待ち受けは check で渡すタスクを決める）
NOTE: typing.Final = "note"       # 今受けているタスクへの足し（--note）。結果報告と同じに text をそのまま渡す（ターンの途中なら、ターンの終わりの待ち受けが渡す）
SAY: typing.Final = "say"         # タスクに結び付かない、返事の要らない知らせ（--say）。足しと同じに text をそのまま渡す
TOLD: typing.Final = "told"       # ログの種類: 待ち受けが知らせ（結果報告・足し・--say など。順番待ちのタスクは handed）を会話に渡した（told_line）


def pending(attrs: deptattrs.Attrs) -> AskId | None:
    """部署が受けたタスクをまだ結果報告していなければ、そのタスク番号。ほかは None。"""
    held = attrs.ask
    return held if held and attrs.delivered != held else None


def stalled(spot: wakequeue.Spot, attrs: deptattrs.Attrs, now: float | None = None, posix: bool = os.name != "nt", gone: bool = False) -> bool:
    """順番待ちが渡されずに止まっているか: 順番待ちが在り、部署は今のタスクを結果報告済み（かタスクが無い）なのに、渡す待ち受けが動いて
    いない。待ち受けはターンの終わりに張られるので、会話がターンを終えて止まったまま待ち受けが居なければ、次のターンが来るまで誰も渡さない
    （2026-10-17 に my_notes のノートの手入れで約 70 分止まった）。gone（属性の会話がもう居ない。tree.talk_gone）なら、今のタスクを
    結果報告していなくても止まっているとみる（ターンの終わりに待ち受けを張る会話が居ない）。"""
    held = attrs.ask
    if held and attrs.delivered != held and not gone:
        return False   # 今のタスクのターンの終わりに待ち受けが張られる
    return bool(spot.queued()) and not wakemark.watching(spot.inbox, spot.place, now, posix)


def wait_blocks(spot: wakequeue.Spot, attrs: deptattrs.Attrs, now: float | None = None, posix: bool = os.name != "nt") -> tuple[str, str] | None:
    """部署が回答待ち（--wait。属性 company.waiting が今のタスク）のタスクを結果報告せずに持ち、順番待ちが在り、それを保留にして渡す待ち受け
    （印に PARKS の在る今の版の待ち受け。wake_handoff.park_waiting）が動いていなければ、その (タスク番号, 訳)。ほかは None。
    今の版の待ち受けが動いていれば、順番待ちの知らせを見て保留にして渡すので、止まっていない（--ask が積んだ直後に --nudge と同じ
    手で会話を起動し直さない）。待ち受けが居ないか、前の版の待ち受けなら、回答待ちの間は誰も渡さない。"""
    ask = pending(attrs)
    if not ask or attrs.waiting != ask or not spot.queued():
        return None
    if wakemark.watching(spot.inbox, spot.place, now, posix) and (wakemark.read_mark(spot.inbox, spot.place) or {}).get(wakemark.PARKS):
        return None
    return ask, attrs.waiting_why or "回答待ち"


def held(spot: wakequeue.Spot, cwd: str, attrs: deptattrs.Attrs = deptattrs.NONE, gone: bool = False) -> str | None:
    """順番待ちが在り、部署は今のタスクを結果報告済み（かタスクが無い）で、その場所の待ち受けが動いているのに渡さずに待っている（ログの
    その場所の、今の待ち受けの会話の行のうち最後の渡した handed か渡さずに待つ held の行が held）なら、その訳。ほかは None。
    待ち受けは渡せない訳が替わるまでログに書き直さないので、行が古くても待ち続けている。--take で取ったタスクは handed を残さないので、
    結果報告済みかと今の待ち受けの会話の行かで、古い held を数えない。cwd は部署の場所（ログの行の place は待ち受けの会話の場所で、
    部署の場所の下のフォルダでもよい）。gone は stalled と同じ（属性の会話がもう居なければ、結果報告していないタスクが在っても見る）。"""
    if attrs.ask and attrs.delivered != attrs.ask and not gone:
        return None
    mark = wakemark.read_mark(spot.inbox, spot.place)
    if not spot.queued() or not mark or not wakemark.watching(spot.inbox, spot.place):
        return None
    here = os.path.realpath(cwd)
    last: LogRow | None = None
    path = os.path.join(spot.inbox, wakenames.LOG)
    try:
        rows = typing.cast("list[LogRow]", filex.read_rows(path))
    except OSError:
        return None
    for got in rows:
        at = os.path.realpath(got.get("place") or "")
        if (got.get("kind") in ("held", "handed") and got.get("place") and (at == here or at.startswith(here + os.sep))
                and got.get("session") == mark.get("session")):
            last = got
    return (last.get("detail") or "渡さずに待っている") if last and last.get("kind") == "held" else None


@dataclasses.dataclass(frozen=True)
class Letter:
    """ログの知らせで会話に渡す 1 通。id は知らせの番号（結果報告ならタスク番号）、path は本文のファイル、line は会話に渡す 1 行
    （順番待ちに積んだ知らせのように、渡す側が後で 1 行を組む物は None）。"""
    id: AskId | None
    path: str | None
    line: str | None


def notice(to: str, kind: RowKind, letter: Letter, now: float) -> LogRow:
    """宛先の会社のログに足す、知らせ letter（Letter）の 1 行。"""
    return {"to": to, "id": letter.id, "kind": kind, "file": letter.path, "text": letter.line, "at": now}


def mine(record: LogRow, names: Container[str]) -> bool:
    """宛先が自分の知らせか。知らせは to が字で、種類が知らせの種類（KINDS。タスク・結果報告・順番待ち・足し・知らせ）の行だけ（記録の行に字の
    to を書いても、空の知らせで会話を再開させない）。"""
    to = record.get("to")
    return isinstance(to, str) and to in names and record.get("kind") in KINDS


def read_new(log: str, pos: int, end: int | None = None) -> tuple[list[LogRow], int, list[filex.BadLine]]:
    """ログの pos バイト目から先（end を渡せば end バイト目まで）の、書き終わった行（改行まで）の並びと、読み終えた所と、読めない行の
    並び（filex.read_jsonl の bad）。読めない行は飛ばし、読み終えた所はその先へ進める（知らせるのは _bad_news）。"""
    try:
        got = filex.read_jsonl(log, pos, end)
    except OSError:
        return [], pos, []
    return typing.cast("list[LogRow]", got.rows), got.pos, got.bad


def told_line(records: Iterable[LogRow], names: Iterable[str], now: float) -> LogRow:
    """待ち受けが知らせを会話に渡した印のログの 1 行（種類 TOLD。ids に渡した知らせの番号、names に待ち受けの宛先）。送る側の行の
    status（noticed）は「待ち受けが渡す」見込みで、渡った後も書き換わらないので、渡ったかはこの行で見分ける（2026-12-10、
    --say の知らせ 4 件が 1〜2 秒で渡っていたのに、ログが noticed だけなので渡っていないと読まれた。タスク 1ff462）。
    to は持たない（to が字の行は知らせと読まれる。mine）。"""
    return {"kind": TOLD, "ids": [r.get("id") for r in records], "names": list(names), "at": now}


def untold(records: Sequence[LogRow], notices: Iterable[LogRow]) -> list[LogRow]:
    """notices（records の中の知らせの行）のうち、records でその行より後に、渡した印（TOLD）の行が（知らせの番号と宛先の組で）無い物。
    知らせを会話に渡したかは TOLD の行だけで決める（told_line）。待ち受けのほかに --deliver も、ターンの途中に届いた足しを出力で
    会話に渡して TOLD の行を書く（untold_notes）ので、待ち受けはその行が後に在る知らせを 2 度は渡さない。見るのは渡された records
    の中だけ（待ち受けなら、その回に読んだ範囲。TOLD の行がその範囲の外に在れば、知らせは 2 度渡るが、失われはしない）。"""
    ids = {id(r) for r in notices}
    told: set[tuple[str | None, object]] = set()
    out: list[LogRow] = []
    for r in records[::-1]:
        if r.get("kind") == TOLD:
            told.update((i, n) for i in r.get("ids") or [] for n in r.get("names") or [])
        elif id(r) in ids and (r.get("id"), r.get("to")) not in told:   # 知らせの行の to は字
            out.append(r)
    return out[::-1]


def untold_notes(records: Sequence[LogRow], ask_id: AskId) -> list[LogRow]:
    """タスク ask_id への足し（--note。部署が受けている間にログの知らせで置いた物）のうち、まだ会話に渡っていない知らせの行の並び。
    足しはターンの終わりの待ち受けが渡すので、同じターンのうちに結果報告して畳む部署には、届いていても一度も渡らない（2026-12-18、
    my_notes で 3 つのタスクへの足し 7 件が、結果報告の前に届いたまま読まれずに閉じた。タスク 229441）。--deliver はこれが在れば
    送らずに足しを出す。"""
    sent = {r.get("id") for r in records if r.get("kind") == NOTE and r.get("ask") == ask_id and isinstance(r.get("to"), dict)}
    return untold(records, [r for r in records if r.get("kind") == NOTE and isinstance(r.get("to"), str) and r.get("id") in sent])


def wake_text(records: Iterable[LogRow | wakequeue.Item]) -> str:
    """会話に渡す字（知らせ 1 件に 1 行）。送る側の 1 行が無ければ、タスク番号・種類・本文のパスから作る。"""
    lines = []
    for x in records:
        r = typing.cast("LogRow", x)   # 順番待ちの件も、ここで読む id・file はログの行と同じ形
        text = " ".join(str(r.get("text") or "").split())
        kind = r.get("kind") or ""
        lines.append(text or f"{KINDS.get(kind, kind or '知らせ')}です（タスク番号 {r.get('id') or '-'}）: "
                             f"{r.get('file') or '-'} を読む")
    return "\n".join(lines)


def _bad_news(inbox: InboxDir, place: GitDir, log: str, bad: Sequence[filex.BadLine]) -> str:
    """ログの読めない行（read_new の bad）を会話に渡す字。渡すのは本社（代表の clone。窓口の席）の待ち受けだけで、ほかの場所では空。
    同じログを全部の待ち受けが読むので、どこでも渡すと、全部の部署が同じ知らせを依頼元へ重ねて送る（2027-01-01 に my_notes で 7 つの部署。
    タスク aad950）。読んだ所はその行の先へ進むので、同じ行は 1 度だけ渡る。窓口の会話が居なければ、次に席に付いた会話の待ち受けが、
    席の読んだ所から読んで渡す。"""
    if not bad or not filex.same(place, logs.common_of_inbox(inbox)):
        return ""
    return ("works-dispatch の待ち受け: " + filex.bad_text(log, bad)
            + "。読めない行は飛ばし、後の知らせは渡している。この知らせは窓口にだけ渡る。読めない行が運んだ知らせや記録は誰にも渡っていないので、"
              "行の頭のタスク番号から打った会話を探し、要る物なら打ち直してもらう")


def _finish(verdict: Verdict, err: WakeOut) -> int:
    kind, text = verdict
    if kind == "wake" and text:
        err.write(text + "\n")
        err.flush()
        return 2
    return 0


def _names_at(names: Iterable[str], since: Mapping[str, int], pos: int) -> tuple[list[str], int | None]:
    """ログの pos バイト目で自分宛てと見る宛先と、その見方が替わる次の位置（無ければ None）。since（{宛先: 位置}）の宛先は、その位置
    より後の行だけを自分宛てと見る（--handover で継いだ宛先。その位置より前は、前の部署が読んだか、後継の宛先へ写し直した物）。"""
    later = [at for to, at in since.items() if to in names and at > pos]
    return [n for n in names if not (n in since and since[n] > pos)], (min(later) if later else None)


@dataclasses.dataclass(frozen=True)
class Clock:
    """待ち続ける間に周ごとに見る外: 時刻 now・間を置く口 pause・待ち受けの親の処理の番号 parent（席の owner と違えば、会話の処理が落ちた）。"""

    now: Callable[[], float] = time.time
    pause: Callable[[float], object] = time.sleep
    parent: Callable[[], int] = os.getppid


@dataclasses.dataclass(frozen=True)
class Asks:
    """待つ間に聞く口。どれも None なら聞かない。
    check は、読み始める時と、自分宛ての順番待ちの知らせ（queued）を見るたびに（同じ回にほかの知らせが在れば、そちらを先に会話へ
    渡して呼ばない）呼ぶ関数で、("wake", 字)（その字で会話を再開させる）・
    ("end", None)（0 で終わる。会話を空にしたなど）・HOLD（渡せる時を待つ。BEAT ごとに呼び直す）・None（待ち続ける）を返す。
    ready は会話が字を受けられるかを返す関数（None なら常に受けられる）。受けられない間は、印を張ったままログを読まず check も
    呼ばない（読んだ所を進めないので、受けられるようになってから同じ行で起動する）。idle は、渡す知らせが無い周ごとに呼ぶ関数で、
    字を返せばその字で会話を再開させる（keepalive。wake_warm.Warm）。None を返せば待ち続ける。"""

    check: Callable[[], Verdict | None] | None = None
    ready: Callable[[], object] | None = None
    idle: Callable[[], str | None] | None = None


def watch(seat: wakemark.Seat, token: str, err: WakeOut, asks: Asks = Asks(), clock: Clock = Clock()) -> int:
    """待ち受けの本体。終了の値（2 は会話に渡す字を err に出した。0 は替わった・会話が居なくなった・場所が消えた・check が終わらせた）。
    seat は待つ席（wakemark.Seat）。その owner は待ち受けを起動した会話の処理（Claude Code）の番号で、clock の parent() がそれと違えば
    （会話の処理が落ちて親が替わった）終わる。since の宛先は、ログのその位置より後の行だけを自分宛てと見る（_names_at）。
    場所（place。部署の worktree の git の置き場）が消えたら、印を消して終わる。印は受信箱（inbox）に在るので場所が消えても残り、
    抜けないとフックの期限（hooks.json の 7 日）まで待ち続け、その間は裏の会話が止まらない（タスク b90cb0）。
    asks は待つ間に聞く口（Asks）、clock は時計と間と親の処理（Clock）。"""
    wakemark.claim(seat, token, clock.now())
    clock.pause(GRACE)
    w = _Watch(seat, token, err, asks, clock)
    while True:
        done = w.step()
        if done is not None:
            return done


class _Watch:
    """watch の 1 回分の状態（読んだ位置・渡せる時を待っているか・最後に印に触った時）と、周ごとの段。step が 1 周で、終わるなら終了の値を、
    続けるなら None を返す。clock は watch に渡された物で、段の中でもそのまま呼ぶ（呼ぶ順と回数を変えない）。"""

    def __init__(self, seat: wakemark.Seat, token: str, err: WakeOut, asks: Asks, clock: Clock) -> None:
        self.seat, self.token, self.err, self.asks, self.clock = seat, token, err, asks, clock
        self.inbox, self.place = seat.inbox, seat.place
        self.log = os.path.join(self.inbox, wakenames.LOG)
        pos = wakestate.read_pos(self.inbox, self.place)
        if pos is None:
            pos = wakestate.size_of(self.log)
            filex.replace(wakestate.pos_path(self.inbox, self.place), str(pos))
        self.pos = pos
        self.holding, self.first = False, asks.check is not None   # first: 読み始めの check をまだ呼んでいない
        self.beat = clock.now()

    def step(self) -> int | None:
        """1 周。終わる値か、続けるなら None。"""
        out = self._gone()
        if out is not None:
            return out
        if self.asks.ready is not None and not self.asks.ready():
            self._idle_beat()
            return None
        out = self._first_check()
        if out is not None:
            return out
        out = self._read_log()
        if out is not None:
            return out
        return self._beat_and_idle()

    def _gone(self) -> int | None:
        """待ち受けが要らなくなったか（新しい待ち受けに替わった・部署の場所が消えた・会話の処理が落ちた）。要らなければ 0。"""
        got = wakemark.read_mark(self.inbox, self.place)
        if not got or got.get("token") != self.token:
            return 0   # 新しい待ち受けに替わった
        if not os.path.isdir(self.place):
            wakemark.release(self.inbox, self.place, self.token)
            return 0   # 部署の場所が消えた（畳まれた）。渡す先が無い
        if self.clock.parent() != self.seat.owner:
            wakemark.release(self.inbox, self.place, self.token)
            return 0
        return None

    def _idle_beat(self) -> None:
        """会話が字を受けられない周: 印を張ったまま、BEAT ごとに印に触って待つ（ログは読まない）。"""
        if self.clock.now() - self.beat >= BEAT:
            wakemark.touch_mark(self.inbox, self.place)
            self.beat = self.clock.now()
        self.clock.pause(POLL)

    def _first_check(self) -> int | None:
        """読み始めの check（1 回だけ）。終わらせる答えなら終了の値、そうでなければ None。"""
        if self.first and self.asks.check:
            self.first = False
            verdict = self.asks.check()
            self.holding = verdict == HOLD
            if verdict and not self.holding:
                return _finish(verdict, self.err)
        return None

    def _read_log(self) -> int | None:
        """ログの新しい行を読み、自分宛ての知らせか check の答えが在れば会話へ渡す。渡して終わるなら終了の値、そうでなければ None。"""
        log = self.log
        size = wakestate.size_of(log)
        if size < self.pos:
            self.pos = size   # ログを作り直した
        if size > self.pos:
            now_names, cut = _names_at(self.seat.names, self.seat.since or {}, self.pos)
            records, pos, bad = read_new(log, self.pos, cut)
            if not self._advance(pos):   # 出す前に進める（同じ行で 2 度起動しない）
                return None
            hits = untold(records, [r for r in records if mine(r, now_names)])   # --deliver が先に渡した足しは渡さない
            said = [r for r in hits if r.get("kind") != QUEUED]
            broken = _bad_news(self.inbox, self.place, log, bad)
            # 知らせ（said）が在れば先に会話へ渡し、順番待ちはそのターンの終わりに見る（同じ回に見ると、知らせを受ける前に空にしうる）
            verdict = self.asks.check() if self.asks.check and hits and not said else None
            self.holding = self.holding or verdict == HOLD
            if verdict and verdict[0] == "end" and not said and not broken:
                return 0
            if said:
                self._note_told(said, now_names)
            text = "\n".join(x for x in [wake_text(said) if said else "", broken,
                                          verdict[1] if verdict and verdict[0] == "wake" else ""] if x)
            if text:
                return _finish(("wake", text), self.err)
        return None

    def _advance(self, pos: int) -> bool:
        """読んだ所を pos に進めたか。書けなければ（ディスクの空きが無いなど）進めずに偽を返し、次の周に同じ所から読み直す。ここで落ちると、
        空きが戻っても、次のターンまで知らせを渡す者が居ない。"""
        try:
            filex.replace(wakestate.pos_path(self.inbox, self.place), str(pos))
        except OSError as e:
            filex.warn(f"注記: 待ち受けがログを読んだ所を書けない（{e.strerror or type(e).__name__}）。書けるまで、知らせを渡さずに待つ")
            return False
        self.pos = pos
        return True

    def _note_told(self, said: Iterable[LogRow], now_names: Iterable[str]) -> None:
        """知らせ said を会話に渡した印の行をログに足す。書けなくても渡すことは止めない（印の行が無いだけで、知らせは会話に届く）。"""
        try:
            filex.append_line(self.log, json.dumps(told_line(said, now_names, time.time()), ensure_ascii=False, sort_keys=True))
        except OSError:  # noqa: S110
            pass

    def _beat_and_idle(self) -> int | None:
        """BEAT ごとの印の更新（渡せる時を待っていれば check も）と、渡す知らせが無い周の idle。字が返れば会話を再開させる終了の値、無ければ待って None。"""
        if self.clock.now() - self.beat >= BEAT:
            if self.holding and self.asks.check:
                verdict = self.asks.check()
                self.holding = verdict == HOLD
                if verdict and not self.holding:
                    return _finish(verdict, self.err)
            wakemark.touch_mark(self.inbox, self.place)
            self.beat = self.clock.now()
        said = self.asks.idle() if self.asks.idle else None
        if said:
            return _finish(("wake", said), self.err)
        self.clock.pause(POLL)
        return None


# 会話から切り離してコマンドを走らせる殻（POSIX）。外の sh はすぐ終わり、中の ( … ) & は親を失って init の子になる。会話の処理を止めると
# Claude Code はフックの子孫も止めるので、フックの子のまま走らせた --move は、自分が止めた前の会話と一緒に止まり、何も書かずに消えた
# （2026-10-17 の my_notes の段取り。16:03 と 16:54 に moves/ の出力が 0 バイトのまま、窓口が消えた。部署の --move の跡も同じ）
# done は走らせる前に空で作る（空なら走っている途中、無ければこの殻の外で走らせた物。--tree が終わりの値の無い物を見分ける。health.py）
DETACH = 'log=$1; done=$2; shift 2; : >"$done"; ( "$@" >"$log" 2>&1 </dev/null; echo $? >"$done" ) &'


def detached(argv: Iterable[str], log: str, done: str) -> list[str]:
    """argv を会話から切り離して走らせる sh の並び。出力は log に、終わりの値は done に書く。"""
    return ["/bin/sh", "-c", DETACH, "sh", log, done, *argv]
