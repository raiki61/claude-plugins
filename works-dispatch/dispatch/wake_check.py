"""待ち受け（wake_hook.py）の、ターンの終わりの確かめ（wake.watch の check）。checker が返す check は、compact の区切り・回答待ちの保留・
結果報告していないタスク・畳む・作業場を進める・空にする・区切り・起動し直す・取る・渡すの段を順に回して、タスクを渡すか空にするかを決める
（段は _Checker）。段の部品（作業場を進める・起動し直すかの判断など）は wake_handoff.py、keepalive の時計は wake_warm.py に在る。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import enum
import os
import typing

import installed
from kit import filex
from kit.outcome import Refused
import deptattrs
import gitx
import placeattrs
import wake_handoff
import wake_move
from ports import chat, chat_talk
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, wake
from wake_compact import compact_turn
from wake_knot import knot, open_children
from wake_spawn import Runs, Spawner, UntieError, retire_later
from wake_window import NOT_CLEARED_BACKGROUND, clear_now

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow
    from taskcore.ids import AskId
    from collections.abc import Callable, Sequence
    from delivertypes import Parked
    from wakequeue import Found
    from wakestate import Turn
    from waketypes import Ending, Verdict
    from taskcore.wordtypes import RetiringStatus


UNTIE_TRIES = 3   # 1 つの待ち受けが同じ輪のタスクを回す回数の上限（最初の回を含む。--take が 0 以外で終わったときだけ回し直す）


# _Checker の段が返す印: この段では決まらないので、次の段へ進む（None は「待つ」の答えなので別の印にする）
class _Stage(enum.Enum):
    GO = "go"


_GO: typing.Final = _Stage.GO


class _Checker:
    """checker が返す check と、check が回をまたいで持つ物（ログに 1 度だけ残した訳・回した輪・作業場を進めた文・取り直す時刻・
    畳むのを待つ間）。check は段を順に回す: compact の区切り（compact_turn）→ ほかのアカウントへ移す（_move。ターンの終わりごと）→
    回答待ちの保留（_park）→ 結果報告していないタスク
    （_unfinished）→ 畳む（_retire）→ 作業場を進める（_follow）→ 空にする（_clear）→ 区切り（_rest）→ 起動し直す → 取って受けた印を書く
    （_take）→ 渡す字を組む（_text）。"""

    def __init__(self, turn: Turn, hands: keys.Hands, runs: Runs, handoff: wake_handoff.Handoff, sight: placeattrs.Sight) -> None:
        self.turn, self.got, self.payload = turn, turn.got, turn.payload
        self.hands, self.runs, self.handoff, self.sight = hands, runs, handoff, sight
        # fresh の部署をすぐ替わる訳で空にできないときは、前の会話のまま次のタスクを渡さず wake.HOLD を返す（watch が間を置いて見直す）。
        # 順番待ちに次が在れば、渡さない訳を順番待ちの受信箱のログに 1 度だけ残す（段取りがログで見て、--nudge で動かせる）
        self.told: set[tuple[str | None, ...]] = set()
        self.untied: dict[str, list[Ending | None]] = {}
        self.follows: dict[str | None, str | None] = {}   # 順番待ちの先頭のタスク → 作業場を進めて添える文（follow）
        self.claim_waits: dict[str, tuple[float, Refused]] = {}   # ほかの部署が取っていて渡さなかったタスク → 次に取り直す時刻と、渡さなかった訳
        # (終わりの印を見た時刻, その時の会話の記録の大きさ)（裏の処理が残って畳むのを待つ間の猶予と、会話が動いたかを測る）
        self.finishing: tuple[float, int] | None = None
        self.settled = False   # 畳むのを待つのをやめたか、--retire を走らせた
        self.unmoved: tuple[str, bool] | None = None   # 予約した移しができなかった (訳, 予約が残るか)。まだ会話に知らせていない物

    def trouble(self, what: str, e: Exception) -> None:
        got, told = self.got, self.told
        why = str(e) if isinstance(e, UntieError) else f"{type(e).__name__}: {e}"
        try:
            waiting = wakequeue.queued(got["inbox"], got["place"])
            if waiting and (waiting[0].get("id"), what, why) not in told:
                told.add((waiting[0].get("id"), what, why))
                deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": self.sight.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": f"{what}（{why}）"})
        except Exception as e2:  # ログに書けなくても待ち受けは止めない。訳は待ち受けの出力に残す
            filex.warn(f"注記: {what}（{why}）。ログにも書けない（{type(e2).__name__}: {e2}）")

    def loose(self, attrs: deptattrs.Attrs) -> None:
        # 結果報告していないタスクを持ったまま止まっている間に、回答待ちが部署をまたいで輪になっていれば（knot）、輪のタスクを 1 つ作業の
        # 部署へ回す（untie）。輪の部署はどれも、今のタスクを結果報告するまで順番待ちを渡さないので、誰も動かない（2026-10-18 に claude-plugins
        # の割り振り・点検・見直しと、my_notes の調べもの・ノートの手入れで、段取りが --take でほどくまで 2〜6 時間止まった）。同じタスクを回すのは、
        # 前に回した --take が 0 以外で終わった（ほかの待ち受けと取り合って負けた・頼み直せずに順番待ちへ戻した）ときだけ、
        # 最初の回を含めて UNTIE_TRIES 回まで。輪を読めないなど何が起きても、待ち受けは止めない（止めると渡す待ち受けが居なく
        # なる）。ただし黙らず、訳を順番待ちの先頭のタスクの held の行でログに 1 度だけ残す（段取りが --tree とログで見る）
        got, untied = self.got, self.untied
        try:
            if not wakequeue.queued(got["inbox"], got["place"]):
                return
            children = open_children(got, attrs, read=wake_handoff.read_part(got))
            if not children:
                return
            edges = knot(got, attrs, children)
            if not edges:
                return
            tries = untied.get(edges[0][0], [])
            # 終わりは wake_spawn.Spawner.run_logged の口で見る（殻の .done は POSIX でだけ書かれる。Windows は Popen の poll）
            if tries and (len(tries) >= UNTIE_TRIES or tries[-1] and tries[-1].poll() in (None, 0)):
                return
        except Exception as e:
            return self.trouble("回答待ちの輪を確かめられない", e)
        try:
            ran = self.runs.unknot(got, edges)
        except Exception as e:
            self.trouble(f"回答待ちの輪（タスク番号 {edges[0][0]}）をほどけない", e)
            ran = None
        untied[edges[0][0]] = tries + [ran and ran[1]]   # 走らせられなかった回・落ちた回（None）も数え、次の確かめで回し直す

    def check(self) -> Verdict | None:
        """段を回した答え。予約した移しができなかった訳が在れば、会話に渡す字に添える（渡す字が無ければ、その訳だけで会話を再開させる）。知らせた印は
        渡す時に書くので、渡せる時を待つ間（HOLD）に終わったか、会話を空にした（end）なら、予約の残る限り、次のターンの終わりに知らせる。"""
        verdict = self._steps()
        if self.unmoved is None or verdict and verdict[0] != "wake":
            return verdict
        (why, kept), self.unmoved = self.unmoved, None
        self._mark_told()
        if verdict is None:
            import movetext   # 知らせる時だけ要る（待ち受けが起動で読む物を増やさない）
            return "wake", movetext.unmoved_text(why, kept)
        return "wake", f"（予約した移し〔--move〕ができなかった: {why}）\n{verdict[1]}"

    def _steps(self) -> Verdict | None:
        attrs = self.sight.attrs_of(self.got["cwd"])
        verdict = compact_turn(self.turn, attrs, self.hands) or self._move(attrs)
        if verdict:
            return verdict
        held = self._park(attrs)
        if held is None:
            return wake.HOLD   # 保留にできなかった。訳はログの held の行に残し、間を置いて試し直す
        attrs, parked = held   # parked: この回に回答待ちのまま保留にしたタスク（渡す字の頭に添える）
        ask = attrs.ask
        if ask and attrs.delivered != ask:
            return self._unfinished(attrs, ask)   # 未結果報告のタスクを持っている
        ended = self._retire(attrs)
        return self._next(attrs, parked) if ended is _GO else ended

    def _next(self, attrs: deptattrs.Attrs, parked: Parked | None) -> Verdict | None:
        """次のタスクを渡す前の段（作業場を進める・空にする・区切り・起動し直す）と、取って渡す段。check の答えを返す。"""
        step: Verdict | _Stage | None
        step, attrs, followed = self._follow(attrs)
        if step is not _GO:
            return step
        kept: list[str] = []   # 空にしないまま前の会話で次を渡す訳（渡す字の頭とログに添える。黙って前の会話のまま渡さない）
        step = self._clear(attrs, kept)
        if step is not _GO:
            return step
        unrested: list[str] = []   # 区切りで空にできなかった訳（次を渡すときに会話とログに添える。黙って前の会話のまま渡さない）
        step = self._rest(attrs, kept, unrested)
        if step is not _GO:
            return step
        key = None if kept else wake_handoff.restart_due(self.turn, attrs, self.handoff.key_of)   # 起動し直すと、子の返事を受ける会話が居なくなる
        if key and self.runs.restart(self.got, key):
            return "end", None   # 会社の形の起動の設定が替わったので起動し直した。起動し直した会話の待ち受けが、次を渡す
        verdict, item = self._take({**({"unrested": unrested[0]} if unrested else {}), **({"kept": kept[0]} if kept else {}),
                                    **({"followed": followed} if followed else {})})
        if item is None:
            return verdict
        return "wake", self._text(item, parked, kept, followed, unrested)

    def _park(self, attrs: deptattrs.Attrs) -> tuple[deptattrs.Attrs, Parked | None] | None:
        """回答待ちのタスクを持つ部署の順番待ちに次が在れば、錠の中で保留にする（park_waiting）。(読み直した属性, 保留にした件か None)。
        保留にできなければ None（check は wake.HOLD を返す）。"""
        got = self.got
        ask = attrs.ask
        if ask and attrs.delivered != ask and attrs.waiting == ask and wakequeue.queued(got["inbox"], got["place"]):
            with wakemark.ask_lock(got["inbox"], got["place"]):
                # 錠の中で読み直す（読んだ後に結果報告していれば、結果報告済みのタスクを保留に移さない）
                attrs = self.sight.attrs_of(got["cwd"])
                ask = attrs.ask
                if ask and attrs.delivered != ask and attrs.waiting == ask:
                    parked = wake_handoff.park_waiting(got, attrs, self.sight.now, self.trouble)
                    if parked is None:
                        return None
                    return self.sight.attrs_of(got["cwd"]), parked
        return attrs, None

    def _move(self, attrs: deptattrs.Attrs) -> Verdict | None:
        """ほかのアカウントへ移す段（_try_move）。予約が在るのに移せなければ、訳を会話に知らせるよう控える（unmoved。check が渡す）。訳は、移せなかった回が
        ログに足した moved の行から（同じ訳で行を足さなければ属性 company.move-failed から）読む。知らせるのは、予約ごとに 1 度（属性 company.move-told）と、
        予約が外れた時だけ（打ちかけの字のように訳の字が回ごとに替わっても、ターンの終わりのたびに会話を起動しない）。"""
        if not wake_move.reserved(attrs):
            return self._try_move(attrs)
        got = self.got
        pos = wakestate.size_of(os.path.join(got["inbox"], wakenames.LOG))
        verdict = self._try_move(attrs)
        if verdict is None:
            now = self.sight.attrs_of(got["cwd"])
            kept, why = wake_move.reserved(now), wake_move.unmoved_since(got, attrs, pos)
            if kept:
                why = None if now.move_told or now.restarting else why or wake_move.failed_why(now)   # 起動し直しが走る間は会話を起動しない
            self.unmoved = (why, kept) if why else self.unmoved
        return verdict

    def _mark_told(self) -> None:
        """今の予約で移せなかった訳を会話に知らせた印を書く。書けなくても知らせる（次のターンの終わりにもう 1 度知らせうるだけ）。"""
        try:
            provision.mark(self.got["cwd"], self.got["root"], {wakenames.MOVE_TOLD: "1"}, gitx)
        except (gitx.GitError, OSError) as e:
            filex.warn(f"注記: 予約した移しができなかった訳を知らせた印を書けない（{type(e).__name__}: {e}）")

    def _note_unmoved(self, why: str) -> None:
        """予約した移しをしなかった訳をログに残す（wake_move.note_unmoved）。書けなくても待ち受けは続ける。"""
        try:
            wake_move.note_unmoved(self.got, self.sight.attrs_of(self.got["cwd"]), why, self.sight.now())
        except (gitx.GitError, OSError) as e:
            filex.warn(f"注記: 予約した移しができなかった（{why}）。ログか属性に書けない（{type(e).__name__}: {e}）")

    def _try_move(self, attrs: deptattrs.Attrs) -> Verdict | None:
        """ターンの終わりにほかのアカウントへ移す段（wake_handoff.move_due）。移したら ("end", None)（移った先の会話の待ち受けが、
        タスクと知らせを渡す）、ほかは None。使用率の目安の腕（kind move）は、この会話が出した子のタスクの返事を待つ間は移さない
        （予約・時間帯・選ばない線の腕は、上限や時間帯で止まる前に移すので待たない）。"""
        found = wake_handoff.move_due(self.turn, attrs, self.handoff.key_of)
        if isinstance(found, Refused):
            self._note_unmoved(found.why)
            return None
        if not found:
            return None
        if found[2] == wake_handoff.EASY and open_children(self.got, attrs, read=wake_handoff.read_part(self.got)):
            return None   # 目安の腕は急がない。子の返事を待つ会話は移さない（起動し直すと、子の返事を受ける会話が居なくなる）
        wait = self._grace()
        return wait if wait is not _GO else self._restart_away(*found[:2])

    def _grace(self) -> Verdict | _Stage | None:
        """急ぐ移しの前に、会話が残した裏の処理を待つ段。もう移してよければ _GO、ほかは check の答え。
        裏の処理は新しい会話へ引き継げず、移すときに会話と一緒に止める。終われば知らせで次のターンが始まり、そのターンの終わりの待ち受けが移すので、
        ターンの終わりから猶予（wakestate.STOP_GRACE）の間は待ち、過ぎたら裏の処理ごと止めて移す（--move の側も同じ控えと猶予で止める。
        movestop.DeptTalk.stop）。2026-12-11 まで裏の処理が残る間は移さず、my_notes の部署 1 つは終わらない裏の処理を残して、予約がいつまでも
        移らなかった。"""
        if not self.payload.get("background_tasks"):
            return _GO
        idle = wakestate.idle_wait(self.got["inbox"], self.got["place"], self.got["session"])
        if idle is None:
            return None   # 会話が動いた（次のターンの終わりの待ち受けが決める）か、控えが無い
        return wake.HOLD if self.sight.now() - idle["at"] < wakestate.STOP_GRACE else _GO   # HOLD なら間を置いて見直す

    def _restart_away(self, key: str, light: bool) -> Verdict | None:
        """移すコマンドを走らせる段。移したら ("end", None)。予約の移しが訳の行を残さずに終わったら、そのことを残す。"""
        pos = wakestate.size_of(os.path.join(self.got["inbox"], wakenames.LOG))
        if self.runs.restart(self.got, key, light=light):
            return "end", None
        now = self.sight.attrs_of(self.got["cwd"])
        if wake_move.reserved(now) and not now.move_failed and wake_move.unmoved_since(self.got, now, pos) is None:
            self._note_unmoved("移すコマンド（--move --if-changed）が、訳の行を残さずに終わった。出力は受信箱の moves/ に在る")
        return None

    def _unfinished(self, attrs: deptattrs.Attrs, ask: AskId) -> Verdict | None:
        """結果報告していないタスク ask を持つ間の段（渡し直す・回答待ちの輪をほどく）。check の答えを返す。ほかのアカウントへ移すのは、
        この段の前の移す段（wake_handoff.move_due）。"""
        got, payload, now = self.got, self.payload, self.sight.now
        if wake_handoff.unseen(self.turn, attrs) and not any(r.get("kind") == "handed" and r.get("again") and r.get("id") == ask
                                                    and r.get("session") == got["session"] for r in deliver.records(got["inbox"])):
            # 同じ会話へ渡し直すのは 1 度まで（記録を読み違えても、ターンごとに同じタスクを重ねない）
            deliver.log(got["inbox"], {"id": ask, "kind": "handed", "at": now(), "place": got["cwd"], "session": got["session"],
                                       "again": "会話の記録にタスク番号が無い（渡した字が届かなかった）"})
            return "wake", wake_handoff.again_text(attrs, installed.RUN)
        if not payload.get("background_tasks"):
            # 結果報告の前に子の返事を待ってターンを終えた部署（always の担当なども）も、輪の途中に入りうる
            self.loose(attrs)
        return None

    def _retire(self, attrs: deptattrs.Attrs) -> Verdict | _Stage | None:
        """畳む部署が終わりと印した（--done）ターンの終わりに --retire を走らせる段。決まらなければ _GO。"""
        got, payload, now = self.got, self.payload, self.sight.now
        if self.settled or self.finishing and not attrs.finished:
            return None   # 畳むのを待つ間に印が外れた（人の文が始めたターンなど）。畳まず、空にもせず、次のターンの終わりに任せる
        if not (chat.event(payload) == "Stop" and attrs.finished and not wakequeue.queued(got["inbox"], got["place"])):
            return _GO
        # 畳む部署が終わりと印した（--done）。fresh の /clear より先に見る（空にすると印の会話が居なくなる）
        if payload.get("background_tasks"):
            verdict = self._wait_background()
            if verdict is not _GO:
                return verdict
        self.settled = True   # 走らせるのは 1 度（走らせられなければ印を外して訳を残す。retire_later）
        if retire_later(got, attrs, Spawner(self.runs.spawn, now)):
            return "end", None
        return _GO

    def _wait_background(self) -> Verdict | _Stage | None:
        """畳む前に、残った裏の処理を待つ段。もう畳んでよければ _GO、ほかは check の答え。
        裏の処理が残っていれば、終わりの知らせで始まる次のターンの終わりに畳む。ただし終わらない裏の処理（入力を待ったまま
        止まったコマンドなど）では次のターンが来ないので、wakestate.STOP_GRACE 秒を過ぎたら会話ごと止めて畳む（--done が結果報告・
        メインブランチへ入ったこと・回答待ちの無いことを確かめた後の処理で、タスクに要らない。2026-11-11 に my_notes の調べものが、
        読む物の無い cat が入力を待つ裏の処理を残し、約 1 日畳まれなかった。タスク番号 471732）。
        待つ間に会話が動いた（裏の処理の終わりの知らせで次のターンが始まった）なら、そのターンの終わりの待ち受けに任せる
        （このターンの終わりの裏の処理の一覧は古く、動いている会話を止めない）。会話の記録の場所が分からなければ待てないので、
        前と同じく次のターンの終わりに任せる。"""
        path = chat_talk.transcript(self.payload)
        if not path:
            return None
        if self.finishing and wakestate.turned(path, self.finishing[1])[0]:
            self.settled = True
            return None
        if not self.finishing:
            self.finishing = self.sight.now(), os.path.getsize(path) if os.path.exists(path) else 0
            self._log_retiring("waiting", self.finishing[0], f"裏の処理が残るので、終わるか {wakestate.STOP_GRACE // 60} 分たつまで畳むのを待つ")
        if self.sight.now() - self.finishing[0] < wakestate.STOP_GRACE:
            return wake.HOLD   # 間を置いて見直す（裏の処理が終われば、知らせで始まるターンの終わりの待ち受けに替わる）
        self._log_retiring("late", self.sight.now(), f"裏の処理が {wakestate.STOP_GRACE // 60} 分たっても終わらないので、会話ごと止めて畳む")
        return _GO

    def _log_retiring(self, status: RetiringStatus, at: float, detail: str) -> None:
        """裏の処理が残る部署を畳むのを待つ・待ち終えたことを、ログに kind retiring で残す。"""
        got, payload = self.got, self.payload
        deliver.log(got["inbox"], {"kind": "retiring", "status": status, "at": at, "place": got["cwd"], "session": got["session"],
                                   "tasks": chat_talk.running_ids(payload) or len(payload["background_tasks"]), "detail": detail})

    def _follow(self, attrs: deptattrs.Attrs) -> tuple[Verdict | _Stage, deptattrs.Attrs, str | None]:
        """順番待ちの先頭のタスクごとに 1 度、作業場をメインブランチの先頭へ進める段（follow・lag）。
        (check の答えか _GO, 読み直した属性, 渡す字に添える文か None)。"""
        # 空にする・区切りの判定より先に進める（起動するときに読むファイルが替われば、名指しの印で区切りの起動し直しに間に合わせる）。
        # 裏の処理が動いている間は、その足元のファイルを替えず、進めていないことと遅れを添える（lag。空にできずに待つなら、
        # 次のターンの終わりの待ち受けがまた試す。前の会話のまま渡すなら、会話は遅れを知って受ける）
        # 進めるのは順番待ちの先頭のタスクごとに 1 度（渡さずに待つ間は 5 秒ごとに見直すので、取り直しとログの行を重ねない）
        got, payload, follows = self.got, self.payload, self.follows
        waiting = wakequeue.queued(got["inbox"], got["place"])
        first = waiting[0].get("id") if waiting else None
        if waiting and first not in follows:
            follows[first] = (self.handoff.lag if payload.get("background_tasks") else self.handoff.follow)(got, attrs)
            if follows[first]:
                # 空にした・起動し直した会話の待ち受けが渡すときは、もう先頭を含むので handed の行に添わない。ここで残す
                deliver.log(got["inbox"], {"kind": "followed", "next": first, "at": self.sight.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": follows[first]})
                attrs = self.sight.attrs_of(got["cwd"])   # 起動し直す名指し（company.move-to）を印したかもしれない
                if attrs.move_to == attrs.account and not open_children(got, attrs, read=wake_handoff.read_part(got)):
                    # 起動し直すなら、先に空にしない（空にした後の会話の待ち受けが起動し直すので、/clear が無駄に 1 度挟まる）
                    key = wake_handoff.restart_due(self.turn, attrs, self.handoff.key_of)
                    if key and self.runs.restart(got, key):
                        return ("end", None), attrs, None   # 起動し直した会話の待ち受けが、次を渡す
        return _GO, attrs, (follows.get(first) if waiting else None)

    def _keep_for_children(self, children: Sequence[AskId], kept: list[str]) -> _Stage | None:
        """子のタスクの返事が残る部署の段。順番待ちが無ければ None（待つ）。在れば空にしない訳を kept に足して _GO。"""
        # 子のタスク（この会話が出して返事の来ていないタスク）が在る間は空にしない（持ち主の承認 dc0aa2: 受けたタスクも子のタスクも
        # 全部閉じたターンの終わりに空にする）。子の結果報告で起きたターンの終わりに、閉じていれば空にする（起動するときに印を外す。woken）。
        # 順番待ちの次のタスクは、空にしないまま前の会話で渡す（子の返事はこの会話で受ける）。前は渡さずに待ったので、子のタスクが
        # 止まった部署の順番待ちに積まれると、待ちが部署から部署へつながって半日止まった（2026-10-18、claude-plugins の割り振り）
        if not wakequeue.queued(self.got["inbox"], self.got["place"]):
            return None
        kept.append(f"この会話が出した子のタスク（タスク番号 {'・'.join(children)}）の返事を、この会話で受けるため")
        return _GO

    def _clear(self, attrs: deptattrs.Attrs, kept: list[str]) -> Verdict | _Stage | None:
        """役が fresh の部署を空にする段（must_clear）。空にしないまま前の会話で次を渡すなら、その訳を kept に足して _GO。"""
        got, payload, told = self.got, self.payload, self.told
        if not wake_handoff.must_clear(payload, attrs):
            return _GO
        children = open_children(got, attrs, read=wake_handoff.read_part(got))
        if children:
            return self._keep_for_children(children, kept)
        why = clear_now(self.turn, attrs, self.hands)
        if why is None:
            return "end", None   # 空にした後の会話の始まりの待ち受けが、次を渡す
        waiting = wakequeue.queued(got["inbox"], got["place"])
        if not waiting:
            return wake.HOLD
        if why != NOT_CLEARED_BACKGROUND:
            # すぐ替わる訳（会話が動いている・入力フィールドに字が在るなど）は、間を置いて空にするのを試し直す
            if (waiting[0].get("id"), why) not in told:
                told.add((waiting[0].get("id"), why))
                deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": self.sight.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": f"前の会話を空にできないので渡さずに待つ（{why}）"})
            return wake.HOLD
        # 裏の処理は終わるまで何時間もかかりうる（2026-10-18 に見直しで、自分の行に当たり続ける pgrep の待ちが終わらなかった）。
        # この待ち受けが持つ payload の裏の処理は、ターンの終わりの時の物で、待つ間に読み直せない
        kept.append(why)
        return _GO

    def _rest(self, attrs: deptattrs.Attrs, kept: Sequence[str], unrested: list[str]) -> Verdict | _Stage:
        """会話が自分で区切りと印した（--rest）ターンの終わりに、起動し直すか空にする段。空にできなければ訳を unrested に足して _GO。"""
        got, payload = self.got, self.payload
        # 区切りの印はこの会話が打った物だけ見る（前の会話の印が残っていても、持ち主と話している今の会話を起動し直さない）
        if kept or not (chat.event(payload) == "Stop" and attrs.rest and attrs.rest in (got["session"], "1")):
            return _GO
        key = wake_handoff.restart_due(self.turn, attrs, self.handoff.key_of, at_rest=True)
        if key and self.runs.restart(got, key):
            return "end", None   # 区切りで、会社の形の起動の設定が替わっていたので起動し直した。起動し直した会話の待ち受けが、次を渡す
        why = clear_now(self.turn, attrs, self.hands, marks={wakenames.REST: None})
        if why is None:
            return "end", None   # 会話が自分で区切りと印した（--rest）。空にした後の待ち受けが、次を渡す
        unrested.append(why)
        return _GO

    def _take(self, notes: LogRow) -> tuple[Verdict | None, Found | None]:
        """錠の中で順番待ちの次の 1 件のタスクを取って（claim）から件を順番待ちから取り、渡した行（notes を添える）と属性の印を書く段。(取らなかったときの check の
        答え, 取った件か None)。
        渡すと決まるまで、件は順番待ちに置いたままにする（取ってから戻すと、その間の --withdraw と --note が件を見つけられない）。"""
        got = self.got
        with wakemark.ask_lock(got["inbox"], got["place"]):
            # 錠の中で読み直す（上で読んだ後に、--ask が窓にタスクを打っているかもしれない）
            attrs = self.sight.attrs_of(got["cwd"])
            if wake.pending(attrs):
                return None, None
            waiting = self._not_yet_handed(attrs)
            if not waiting:
                return None, None
            stamp = self._claim(waiting[0])
            if isinstance(stamp, Refused):
                return wake.HOLD, None
            item = self._receive(waiting[0], stamp, notes)
        return (None, item) if item else (wake.HOLD, None)

    def _not_yet_handed(self, attrs: deptattrs.Attrs) -> list[Found]:
        """この部署の順番待ちの並び。この部署が受けたタスク（attrs の ask か、保留の物）の件は、属性を書いた直後に前の待ち受けが落ちて
        順番待ちに戻った物（wakequeue.hold）なので、渡さずに消す。"""
        mine = {attrs.ask, *(p["id"] for p in deliver.parked_of(attrs))}
        waiting = wakequeue.queued(self.got["inbox"], self.got["place"])
        for q in waiting:
            if q["id"] in mine:
                wakequeue.pull(q)
        return [q for q in waiting if q["id"] not in mine]

    def _receive(self, head: Found, stamp: str | None, notes: LogRow) -> Found | None:
        """順番待ちの先頭の件 head を取り、渡した行をログに、受けた印（取りの印 stamp も）をこの部署の属性に書く。見てから取るまでの間に、ほかが取ったか
        中止していたか、渡し終えた件が戻っていた物なら、取り（claim）を外して None（間を置いて次の先頭を見る）。"""
        got, now = self.got, self.sight.now
        # 次のタスクを受けたら、前の終わりの印は外す（終わりは、受けたタスクを済ませてから --done で印し直す）。取りの印は取れたときだけ
        # 書き、取らなかったときは前のタスクの物を消す
        row: LogRow = {"id": head["id"], "kind": "handed", "at": now(), "place": got["cwd"], "session": got["session"]}
        item = wake_handoff.receiver(got).receive(head, {**row, **notes}, {wakenames.FINISHED: None, "claim": stamp}, [got["inbox"]])
        if item is not None and not isinstance(item, Refused):
            return item
        left = stamp and self.handoff.release(got, head, stamp)
        if left:
            filex.warn(f"注記: {left}")
        if item is not None:
            deliver.log(got["inbox"], {"id": head["id"], "kind": "held", "at": now(), "place": got["cwd"], "session": got["session"],
                                       "detail": f"渡さずに順番待ちから消した（{item.why}）"})
        return None

    def _claim(self, head: Found) -> str | Refused | None:
        """順番待ちの先頭の件 head のタスクを取る。取れれば属性 company.claim に書く値、取らずに渡すなら None。同じタスクをほかの部署が
        生きた lease で取っていれば、渡さずに待つ訳（期限が切れるか、そのタスクが閉じれば渡す）。訳はタスクごとに 1 度だけログに残し、CLAIM_RETRY 秒は同じ訳で待つ。"""
        got, now, told = self.got, self.sight.now, self.told
        until, held = self.claim_waits.get(head["id"], (0, None))
        if held and now() < until:   # 取れなかった件は CLAIM_RETRY 秒ごとにだけ取り直す（ログを読み直す費用）
            return held
        stamp = self.handoff.claim(got, head)
        if not isinstance(stamp, Refused):
            return stamp
        self.claim_waits[head["id"]] = now() + wake_handoff.CLAIM_RETRY, stamp
        if (head["id"], "claim") not in told:
            told.add((head["id"], "claim"))
            deliver.log(got["inbox"], {"id": head["id"], "kind": "held", "at": now(), "place": got["cwd"],
                                       "session": got["session"], "detail": f"渡さずに待つ（{stamp.why}）"})
        return stamp

    def _text(self, item: Found, parked: Parked | None, kept: Sequence[str], followed: str | None, unrested: Sequence[str]) -> str:
        """取った件 item で会話を再開させる字（保留・空にしない訳・作業場を進めた文・区切りの訳を頭に添える）。"""
        text = deliver.queued_text(item, installed.RUN, wake.wake_text)   # 返し方のコマンドは、受ける部署の待ち受けの置き場で組む
        if parked:
            text = (f"（タスク番号 {parked['id']} は回答待ち〔{parked['why']}〕のまま、この部署の順番待ちに次のタスクが来たので、待ち受けが --park と"
                    f"同じに保留にした。答えが出たら --deliver <要約> --for {parked['id']} で依頼元 {parked.get('boss') or '-'} へ返す）\n" + text)
        if kept:
            text = (f"（前のタスクを結果報告した会話を空にしないまま渡す: {kept[0]}。前のタスクで出した子のタスクの返事や裏の処理の知らせが"
                    "届いたら、この会話で受ける。どれも閉じたターンの終わりに空にする）\n" + text)
        if followed:
            text = f"（{followed}）\n" + text
        if unrested:
            # 2026-10-18 に my_notes の段取りが、空にできない訳を知らないまま 1 時間に 12 回、前の会話のまま受けた
            text = (f"（区切り〔--rest〕で会話を空にできなかったので、前の会話のまま渡す: {unrested[0]}。区切りの印は残してあり、"
                    "次のターンの終わりにまた空にするのを試す）\n" + text)
        return text


def checker(turn: Turn, hands: keys.Hands = keys.Hands(), runs: Runs = Runs(), handoff: wake_handoff.Handoff = wake_handoff.Handoff(), sight: placeattrs.Sight = placeattrs.Sight()) -> Callable[[], Verdict | None]:
    """wake.watch に渡す check（タスク番号の設計 4.2 の順。段は _Checker）。hands は窓に /clear と /compact を打つ口の束（keys.Hands）、runs は
    dispatch.py を走らせる口（wake_spawn.Runs）、handoff は次のタスクを渡す前に部署を整える口（wake_handoff.Handoff）、sight は場所の属性と
    時刻を読む口（placeattrs.Sight）。"""
    return _Checker(turn, hands, runs, handoff, sight).check
