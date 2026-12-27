"""待ち受け（wake_hook.py）の、ターンの終わりの確かめ（wake.watch の check）。checker が返す check は、compact の区切り・回答待ちの保留・
結果報告していないタスク・畳む・作業場を進める・空にする・区切り・起動し直す・取る・渡すの段を順に回して、タスクを渡すか空にするかを決める
（段は _Checker）。段の部品（作業場を進める・起動し直すかの判断など）は wake_handoff.py、keepalive の時計は wake_warm.py に在る。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

import os
import subprocess
import time

from kit import filex
import gitx
import placeattrs
import roleshape
import wake_handoff
from ports import chat, chat_talk
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, provision, wake
from wake_compact import compact_turn
from wake_knot import knot, open_children
from wake_spawn import RUN, Spawner, UntieError, restart_first, retire_later, untie
from wake_window import NOT_CLEARED_BACKGROUND, clear_now


UNTIE_TRIES = 3   # 1 つの待ち受けが同じ輪のタスクを回す回数の上限（最初の回を含む。--take が 0 以外で終わったときだけ回し直す）


# _Checker の段が返す印: この段では決まらないので、次の段へ進む（None は「待つ」の答えなので別の印にする）
_GO = object()


class _Checker:
    """checker が返す check と、check が回をまたいで持つ物（ログに 1 度だけ残した訳・回した輪・作業場を進めた文・取り直す時刻・
    畳むのを待つ間）。check は段を順に回す: compact の区切り（compact_turn）→ ほかのアカウントへ移す（_move。ターンの終わりごと）→
    回答待ちの保留（_park）→ 結果報告していないタスク
    （_unfinished）→ 畳む（_retire）→ 作業場を進める（_follow）→ 空にする（_clear）→ 区切り（_rest）→ 起動し直す → 取る（_take）→
    渡す（_hand）。"""

    def __init__(self, got, payload, hands, attrs_of, now, spawn, restart, key_of, unknot, follow, lag, claim):
        self.got, self.payload, self.hands, self.attrs_of, self.now = got, payload, hands, attrs_of, now
        self.spawn, self.restart, self.key_of, self.unknot, self.follow, self.lag, self.claim = (
            spawn, restart, key_of, unknot, follow, lag, claim)
        # fresh の部署をすぐ替わる訳で空にできないときは、前の会話のまま次のタスクを渡さず wake.HOLD を返す（watch が間を置いて見直す）。
        # 順番待ちに次が在れば、渡さない訳を順番待ちの受信箱のログに 1 度だけ残す（段取りがログで見て、--nudge で動かせる）
        self.told, self.untied, self.follows = set(), {}, {}   # follows: 順番待ちの先頭のタスク → 作業場を進めて添える文（follow）
        self.claim_waits = {}   # ほかの部署が取っていて渡さなかったタスク → 次に取り直す時刻
        self.finishing = []   # [終わりの印を見た時刻, その時の会話の記録の大きさ]（裏の処理が残って畳むのを待つ間の猶予と、会話が動いたかを測る）。
                              # 待つのをやめたか --retire を走らせたら [None]

    def trouble(self, what, e):
        got, told = self.got, self.told
        why = str(e) if isinstance(e, UntieError) else f"{type(e).__name__}: {e}"
        try:
            waiting = wakequeue.queued(got["inbox"], got["place"])
            if waiting and (waiting[0].get("id"), what, why) not in told:
                told.add((waiting[0].get("id"), what, why))
                deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": self.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": f"{what}（{why}）"})
        except Exception as e2:  # ログに書けなくても待ち受けは止めない。訳は待ち受けの出力に残す
            filex.warn(f"注記: {what}（{why}）。ログにも書けない（{type(e2).__name__}: {e2}）")

    def loose(self, attrs):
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
            ran = self.unknot(got, edges)
        except Exception as e:
            self.trouble(f"回答待ちの輪（タスク番号 {edges[0][0]}）をほどけない", e)
            ran = None
        untied[edges[0][0]] = tries + [ran and ran[1]]   # 走らせられなかった回・落ちた回（None）も数え、次の確かめで回し直す

    def check(self):
        got, payload = self.got, self.payload
        attrs = self.attrs_of(got["cwd"])
        verdict = compact_turn(got, payload, attrs, self.hands) or self._move(attrs)
        if verdict:
            return verdict
        held = self._park(attrs)
        if held is None:
            return wake.HOLD   # 保留にできなかった。訳はログの held の行に残し、間を置いて試し直す
        attrs, parked = held   # parked: この回に回答待ちのまま保留にしたタスク（渡す字の頭に添える）
        ask = attrs.get("ask")
        if ask and attrs.get("delivered") != ask:
            return self._unfinished(attrs, ask)   # 未結果報告のタスクを持っている
        verdict = self._retire(attrs)
        return self._next(attrs, parked) if verdict is _GO else verdict

    def _next(self, attrs, parked):
        """次のタスクを渡す前の段（作業場を進める・空にする・区切り・起動し直す）と、取って渡す段。check の答えを返す。"""
        verdict, attrs, followed = self._follow(attrs)
        if verdict is not _GO:
            return verdict
        kept = []   # 空にしないまま前の会話で次を渡す訳（渡す字の頭とログに添える。黙って前の会話のまま渡さない）
        verdict = self._clear(attrs, kept)
        if verdict is not _GO:
            return verdict
        unrested = []   # 区切りで空にできなかった訳（次を渡すときに会話とログに添える。黙って前の会話のまま渡さない）
        verdict = self._rest(attrs, kept, unrested)
        if verdict is not _GO:
            return verdict
        key = None if kept else wake_handoff.restart_due(self.got, self.payload, attrs, self.key_of)   # 起動し直すと、子の返事を受ける会話が居なくなる
        if key and self.restart(self.got, key):
            return "end", None   # 会社の形の起動の設定が替わったので起動し直した。起動し直した会話の待ち受けが、次を渡す
        verdict, item = self._take()
        if verdict is not _GO:
            return verdict
        return "wake", self._hand(item, parked, kept, followed, unrested)

    def _park(self, attrs):
        """回答待ちのタスクを持つ部署の順番待ちに次が在れば、錠の中で保留にする（park_waiting）。(読み直した属性, 保留にした件か None)。
        保留にできなければ None（check は wake.HOLD を返す）。"""
        got = self.got
        ask = attrs.get("ask")
        if ask and attrs.get("delivered") != ask and attrs.get(deliver.WAITING) == ask and wakequeue.queued(got["inbox"], got["place"]):
            with wakemark.ask_lock(got["inbox"], got["place"]):
                # 錠の中で読み直す（読んだ後に結果報告していれば、結果報告済みのタスクを保留に移さない）
                attrs = self.attrs_of(got["cwd"])
                ask = attrs.get("ask")
                if ask and attrs.get("delivered") != ask and attrs.get(deliver.WAITING) == ask:
                    parked = wake_handoff.park_waiting(got, attrs, self.now, self.trouble)
                    if parked is None:
                        return None
                    return self.attrs_of(got["cwd"]), parked
        return attrs, None

    def _move(self, attrs):
        """ターンの終わりにほかのアカウントへ移す段（wake_handoff.move_due）。移したら ("end", None)（移った先の会話の待ち受けが、
        タスクと知らせを渡す）、ほかは None。使用率の目安の腕（kind move）は、この会話が出した子のタスクの返事を待つ間は移さない
        （予約・時間帯・選ばない線の腕は、上限や時間帯で止まる前に移すので待たない）。"""
        found = wake_handoff.move_due(self.got, self.payload, attrs, self.key_of)
        if found and found[2] == wake_handoff.EASY and open_children(self.got, attrs, read=wake_handoff.read_part(self.got)):
            return None   # 目安の腕は急がない。子の返事を待つ会話は移さない（起動し直すと、子の返事を受ける会話が居なくなる）
        if found and self.payload.get("background_tasks"):
            # 急ぐ移しで、会話が裏の処理を残してターンを終えた。裏の処理は新しい会話へ引き継げず、移すときに会話と一緒に止める。
            # 終われば知らせで次のターンが始まり、そのターンの終わりの待ち受けが移すので、ターンの終わりから猶予（wakestate.STOP_GRACE）の
            # 間は待ち、過ぎたら裏の処理ごと止めて移す（--move の側も同じ控えと猶予で止める。movelaunch._move_dept）。2026-12-11 まで
            # 裏の処理が残る間は移さず、my_notes の部署 ABC は終わらない裏の処理を残して、予約がいつまでも移らなかった
            idle = wakestate.idle_wait(self.got["inbox"], self.got["place"], self.got["session"])
            if idle is None:
                return None   # 会話が動いた（次のターンの終わりの待ち受けが決める）か、控えが無い
            if self.now() - idle["at"] < wakestate.STOP_GRACE:
                return wake.HOLD   # 間を置いて見直す
        return ("end", None) if found and self.restart(self.got, found[0], light=found[1]) else None

    def _unfinished(self, attrs, ask):
        """結果報告していないタスク ask を持つ間の段（渡し直す・回答待ちの輪をほどく）。check の答えを返す。ほかのアカウントへ移すのは、
        この段の前の移す段（wake_handoff.move_due）。"""
        got, payload, now = self.got, self.payload, self.now
        if wake_handoff.unseen(got, payload, attrs) and not any(r.get("kind") == "handed" and r.get("again") and r.get("id") == ask
                                                    and r.get("session") == got["session"] for r in deliver.records(got["inbox"])):
            # 同じ会話へ渡し直すのは 1 度まで（記録を読み違えても、ターンごとに同じタスクを重ねない）
            deliver.log(got["inbox"], {"id": ask, "kind": "handed", "at": now(), "place": got["cwd"], "session": got["session"],
                                       "again": "会話の記録にタスク番号が無い（渡した字が届かなかった）"})
            return "wake", wake_handoff.again_text(attrs, RUN)
        if not payload.get("background_tasks"):
            # 結果報告の前に子の返事を待ってターンを終えた部署（always の担当なども）も、輪の途中に入りうる
            self.loose(attrs)
        return None

    def _retire(self, attrs):
        """畳む部署が終わりと印した（--done）ターンの終わりに --retire を走らせる段。決まらなければ _GO。"""
        got, payload, now, finishing = self.got, self.payload, self.now, self.finishing
        if finishing and (finishing[0] is None or not attrs.get(wakenames.FINISHED)):
            return None   # 畳むのを待つ間に印が外れた（人の文が始めたターンなど）。畳まず、空にもせず、次のターンの終わりに任せる
        if not (chat.event(payload) == "Stop" and attrs.get(wakenames.FINISHED) and not wakequeue.queued(got["inbox"], got["place"])):
            return _GO
        # 畳む部署が終わりと印した（--done）。fresh の /clear より先に見る（空にすると印の会話が居なくなる）
        if payload.get("background_tasks"):
            verdict = self._wait_background()
            if verdict is not _GO:
                return verdict
        finishing[:] = [None]   # 走らせるのは 1 度（走らせられなければ印を外して訳を残す。retire_later）
        if retire_later(got, attrs, Spawner(self.spawn, now)):
            return "end", None
        return _GO

    def _wait_background(self):
        """畳む前に、残った裏の処理を待つ段。もう畳んでよければ _GO、ほかは check の答え。
        裏の処理が残っていれば、終わりの知らせで始まる次のターンの終わりに畳む。ただし終わらない裏の処理（入力を待ったまま
        止まったコマンドなど）では次のターンが来ないので、wakestate.STOP_GRACE 秒を過ぎたら会話ごと止めて畳む（--done が結果報告・
        メインブランチへ入ったこと・回答待ちの無いことを確かめた後の処理で、タスクに要らない。2026-11-11 に my_notes の調べものが、
        読む物の無い cat が入力を待つ裏の処理を残し、約 1 日畳まれなかった。タスク番号 471732）。
        待つ間に会話が動いた（裏の処理の終わりの知らせで次のターンが始まった）なら、そのターンの終わりの待ち受けに任せる
        （このターンの終わりの裏の処理の一覧は古く、動いている会話を止めない）。会話の記録の場所が分からなければ待てないので、
        前と同じく次のターンの終わりに任せる。"""
        finishing, path = self.finishing, chat_talk.transcript(self.payload)
        if not path:
            return None
        if finishing and wakestate.turned(path, finishing[1])[0]:
            finishing[:] = [None]
            return None
        if not finishing:
            finishing.extend([self.now(), os.path.getsize(path) if os.path.exists(path) else 0])
            self._log_retiring("waiting", finishing[0], f"裏の処理が残るので、終わるか {wakestate.STOP_GRACE // 60} 分たつまで畳むのを待つ")
        if self.now() - finishing[0] < wakestate.STOP_GRACE:
            return wake.HOLD   # 間を置いて見直す（裏の処理が終われば、知らせで始まるターンの終わりの待ち受けに替わる）
        self._log_retiring("late", self.now(), f"裏の処理が {wakestate.STOP_GRACE // 60} 分たっても終わらないので、会話ごと止めて畳む")
        return _GO

    def _log_retiring(self, status, at, detail):
        """裏の処理が残る部署を畳むのを待つ・待ち終えたことを、ログに kind retiring で残す。"""
        got, payload = self.got, self.payload
        deliver.log(got["inbox"], {"kind": "retiring", "status": status, "at": at, "place": got["cwd"], "session": got["session"],
                                   "tasks": chat_talk.running_ids(payload) or len(payload["background_tasks"]), "detail": detail})

    def _follow(self, attrs):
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
            follows[first] = (self.lag if payload.get("background_tasks") else self.follow)(got, attrs)
            if follows[first]:
                # 空にした・起動し直した会話の待ち受けが渡すときは、もう先頭を含むので handed の行に添わない。ここで残す
                deliver.log(got["inbox"], {"kind": "followed", "next": first, "at": self.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": follows[first]})
                attrs = self.attrs_of(got["cwd"])   # 起動し直す名指し（company.move-to）を印したかもしれない
                if attrs.get(wakenames.MOVE_TO) == attrs.get("account") and not open_children(got, attrs, read=wake_handoff.read_part(got)):
                    # 起動し直すなら、先に空にしない（空にした後の会話の待ち受けが起動し直すので、/clear が無駄に 1 度挟まる）
                    key = wake_handoff.restart_due(got, payload, attrs, self.key_of)
                    if key and self.restart(got, key):
                        return ("end", None), attrs, None   # 起動し直した会話の待ち受けが、次を渡す
        return _GO, attrs, (follows.get(first) if waiting else None)

    def _keep_for_children(self, children, kept):
        """子のタスクの返事が残る部署の段。順番待ちが無ければ None（待つ）。在れば空にしない訳を kept に足して _GO。"""
        # 子のタスク（この会話が出して返事の来ていないタスク）が在る間は空にしない（持ち主の承認 dc0aa2: 受けたタスクも子のタスクも
        # 全部閉じたターンの終わりに空にする）。子の結果報告で起きたターンの終わりに、閉じていれば空にする（起動するときに印を外す。woken）。
        # 順番待ちの次のタスクは、空にしないまま前の会話で渡す（子の返事はこの会話で受ける）。前は渡さずに待ったので、子のタスクが
        # 止まった部署の順番待ちに積まれると、待ちが部署から部署へつながって半日止まった（2026-10-18、claude-plugins の割り振り）
        if not wakequeue.queued(self.got["inbox"], self.got["place"]):
            return None
        kept.append(f"この会話が出した子のタスク（タスク番号 {'・'.join(children)}）の返事を、この会話で受けるため")
        return _GO

    def _clear(self, attrs, kept):
        """役が fresh の部署を空にする段（must_clear）。空にしないまま前の会話で次を渡すなら、その訳を kept に足して _GO。"""
        got, payload, told = self.got, self.payload, self.told
        if not wake_handoff.must_clear(payload, attrs):
            return _GO
        children = open_children(got, attrs, read=wake_handoff.read_part(got))
        if children:
            return self._keep_for_children(children, kept)
        why = clear_now(got, payload, attrs, self.hands)
        if why is None:
            return "end", None   # 空にした後の会話の始まりの待ち受けが、次を渡す
        waiting = wakequeue.queued(got["inbox"], got["place"])
        if not waiting:
            return wake.HOLD
        if why != NOT_CLEARED_BACKGROUND:
            # すぐ替わる訳（会話が動いている・入力フィールドに字が在るなど）は、間を置いて空にするのを試し直す
            if (waiting[0].get("id"), why) not in told:
                told.add((waiting[0].get("id"), why))
                deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": self.now(), "place": got["cwd"],
                                           "session": got["session"], "detail": f"前の会話を空にできないので渡さずに待つ（{why}）"})
            return wake.HOLD
        # 裏の処理は終わるまで何時間もかかりうる（2026-10-18 に見直しで、自分の行に当たり続ける pgrep の待ちが終わらなかった）。
        # この待ち受けが持つ payload の裏の処理は、ターンの終わりの時の物で、待つ間に読み直せない
        kept.append(why)
        return _GO

    def _rest(self, attrs, kept, unrested):
        """会話が自分で区切りと印した（--rest）ターンの終わりに、起動し直すか空にする段。空にできなければ訳を unrested に足して _GO。"""
        got, payload = self.got, self.payload
        # 区切りの印はこの会話が打った物だけ見る（前の会話の印が残っていても、持ち主と話している今の会話を起動し直さない）
        if kept or not (chat.event(payload) == "Stop" and attrs.get(wakenames.REST) and attrs[wakenames.REST] in (got["session"], "1")):
            return _GO
        key = wake_handoff.restart_due(got, payload, attrs, self.key_of, at_rest=True)
        if key and self.restart(got, key):
            return "end", None   # 区切りで、会社の形の起動の設定が替わっていたので起動し直した。起動し直した会話の待ち受けが、次を渡す
        why = clear_now(got, payload, attrs, self.hands, marks={wakenames.REST: None})
        if why is None:
            return "end", None   # 会話が自分で区切りと印した（--rest）。空にした後の待ち受けが、次を渡す
        unrested.append(why)
        return _GO

    def _take(self):
        """錠の中で順番待ちから次の 1 件を取り、タスクを取って（claim）属性に印を書く段。(check の答えか _GO, 取った件か None)。"""
        got, now, told = self.got, self.now, self.told
        with wakemark.ask_lock(got["inbox"], got["place"]):
            # 錠の中で読み直す（上で読んだ後に、--ask が窓にタスクを打っているかもしれない）
            if wake.pending(self.attrs_of(got["cwd"])):
                return None, None
            item = wakequeue.take(got["inbox"], got["place"])
            if item is None:
                return None, None
            # 同じタスクをほかの部署が生きた lease で取っていれば渡さず、順番待ちの同じ場所に戻して待つ（期限が切れるか、そのタスクが
            # 閉じれば渡す）。訳はタスクごとに 1 度だけログに残す
            if now() < self.claim_waits.get(item.get("id"), 0):   # 取れなかった件は CLAIM_RETRY 秒ごとにだけ取り直す（ログを読み直す費用）
                wakequeue.enqueue(got["inbox"], got["place"], item)   # take は path を外して返すので、同じ置き場・同じ名前に積み直す（積んだ順も同じ）
                return wake.HOLD, None
            answer, stamp, why = self.claim(got, item)
            if answer == "held":
                self.claim_waits[item.get("id")] = now() + wake_handoff.CLAIM_RETRY
                wakequeue.enqueue(got["inbox"], got["place"], item)
                if (item.get("id"), "claim") not in told:
                    told.add((item.get("id"), "claim"))
                    deliver.log(got["inbox"], {"id": item.get("id"), "kind": "held", "at": now(), "place": got["cwd"],
                                               "session": got["session"], "detail": f"渡さずに待つ（{why}）"})
                return wake.HOLD, None
            # 次のタスクを受けたら、前の終わりの印は外す（終わりは、受けたタスクを済ませてから --done で印し直す）。取りの印は取れたときだけ
            # 書き、取らなかったときは前のタスクの物を消す
            provision.mark(got["cwd"], got["root"], {**(item.get("marks") or {}), wakenames.FINISHED: None,
                                                     "claim": stamp if answer == "taken" else None}, gitx)
        return _GO, item

    def _hand(self, item, parked, kept, followed, unrested):
        """取った件 item を渡したことをログの handed の行に残し、会話を再開させる字（保留・空にしない訳・作業場を進めた文・区切りの訳を頭に添える）を返す。"""
        got = self.got
        deliver.log(got["inbox"], {"id": item.get("id"), "kind": "handed", "at": self.now(), "place": got["cwd"],
                                   "session": got["session"], **({"unrested": unrested[0]} if unrested else {}),
                                   **({"kept": kept[0]} if kept else {}), **({"followed": followed} if followed else {})})
        text = deliver.queued_text(item, RUN, wake.wake_text)   # 返し方のコマンドは、受ける部署の待ち受けの置き場で組む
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


def checker(got, payload, hands=keys.Hands(), attrs_of=placeattrs.read, now=time.time,
            spawn=subprocess.Popen, restart=restart_first, key_of=roleshape.launch_key, unknot=untie,
            follow=wake_handoff.follow_main, lag=wake_handoff.lag_note, claim=wake_handoff.claim_item):
    """wake.watch に渡す check（タスク番号の設計 4.2 の順。段は _Checker）。hands は窓に /clear と /compact を打つ口の束（keys.Hands）。spawn は --retire を起動する口。
    restart は起動し直す口（restart_first）、key_of は会社の形の今の model・effort を読む口（roleshape.launch_key）。
    unknot は回答待ちの輪をほどく口（untie。(got, 輪のタスクの並び) を受ける）。follow は always の部署の作業場をメインブランチの先頭へ
    進める口（follow_main。(got, 属性) を受け、渡す字に添える文か None を返す）。lag は会話の裏の処理が動いていて進めないときに
    代わりに呼ぶ口（lag_note。同じ形）。claim は渡す前にタスクを取る口（claim_item。ほかの部署が生きた lease を持てば渡さずに待つ）。"""
    return _Checker(got, payload, hands, attrs_of, now, spawn, restart, key_of, unknot, follow, lag, claim).check
