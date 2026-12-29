"""止まって見える部署への催促（入口の dispatch.py --nudge）。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import dataclasses
import os
import typing

import convos
import posts
import roster
import unstick
import deliver_target
import wakemark
import wakequeue
from nodes import deliver, wake
from ports import chat, chat_talk, term

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, PaneId
    import argparse
    from collections.abc import Callable, Sequence
    from companytypes import Department
    from wiring import Ports
    import config
    from stucktypes import DeptForm, DeptSeen, DeptState
    from taskcore.wordtypes import NudgeStatus


@dataclasses.dataclass(frozen=True)
class _Nudge:
    """催促する部署 1 つと、その今の形。where は見せる名前（会社/部署）、to は待ち受けの宛先（部署の名前が無ければ None）、spot は
    順番待ちの置き場、talks は会話を見て戻す物、kind と x は unstick.dept_state の答え、notes は先に出す注記の並び、dry_run は手を出さずに見せるだけか。"""
    dept: Department
    where: str
    to: str | None
    spot: wakequeue.Spot
    talks: convos.Talks
    kind: DeptForm
    x: DeptState
    notes: list[str]
    dry_run: bool

    @property
    def held(self) -> AskId | None:
        """部署が受けて、まだ結果報告していないタスク番号。"""
        return wake.pending(self.dept["attrs"])

    def log(self, pane: PaneId | None, why: str, status: NudgeStatus, detail: str) -> None:
        """受けたままのタスクへ催促したことを、受信箱のログに kind nudged で残す。"""
        deliver.log(self.spot.inbox, {"id": self.held, "kind": "nudged", "at": self.talks.ports.now(), "place": self.dept["path"], "pane": pane,
                                      "why": why, "status": status, "detail": detail})

    def say(self, line: str) -> None:
        """注記と 1 行を出す。"""
        print("\n".join(self.notes + [line]))


def nudge(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--nudge <部署>。部署の今の形（unstick.dept_state。--tree の行と同じ見分け）で、表 NUDGE から手を引く。終了の値を返す。
    - 順番待ちが渡らずに止まっていれば動かす（_stuck。unstick.wake_stuck）。--ask が止まった部署に積むときは同じことを自分でするので、
      これはタスクを足さずに動かす口（段取りが --tree の「止まっている」を見て打つ）。
    - 窓に会話が居ない部署は、受けたタスクを結果報告していなければ戻して結果報告を促す（nudge_away）。結果報告済みか、そのタスクが
      回答待ちなら戻さない。
    - 窓に会話が居て、受けたタスクを結果報告しないまま手の空いた部署（本社の窓口を除く）には結果報告を促す（nudge_idle）。回答待ちなら
      促さない。"""
    try:
        survey = roster.survey(a.config, ports)
        # 宛先の引き方は --say と同じ（部署の名前・「会社/名前」・PR の番号・「ブランチ」か「会社/ブランチ」。roster.find_place）
        company, dept = posts.find(survey, a.nudge, posts.Caller(ports, cwd, a.config))
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver_target.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    notes = survey.notes
    if not dept["attrs"].role and not dept.get("head_office"):
        # 役の無い場所（前の版の dispatch が開いた PR の会話の作業場など。ブランチか PR の番号で当たる）。受けたタスクも順番待ちも無いので、促す物が無い
        print("\n".join(notes + [f"止めた: 「{a.nudge}」は役の無い場所（{dept.get('branch') or dept['path']}）で、受けたタスクが無いので"
                                 "促す物が無い"]))
        return 2
    where = f"{company['name']}/{dept['attrs'].name or a.nudge}"
    dest_common = ports.git.common_dir(company["root"])
    place_dir = ports.git.git_dir(dept["path"])
    spot = wakequeue.Spot.of(deliver.inbox_of(dest_common) if dest_common else None, place_dir)
    if spot is None:
        print("\n".join(notes + [f"止めた: 「{a.nudge}」という立っている部署が無い"]))
        return 2
    seen: DeptSeen = {**unstick.stuck_facts(spot, dept), "talk_away": convos.talk_away(dept, ports), "queue": len(spot.queued())}
    kind, x = unstick.dept_state(dept, seen)
    talks = convos.Talks(survey.accounts, ports, survey.sessions, company["root"])
    to = convos.listener(spot.inbox, company["name"], dept["attrs"].name)[0]
    return NUDGE[kind](_Nudge(dept, where, to, spot, talks, kind, x, notes, a.dry_run))


def _say(n: _Nudge, line: str) -> int:
    """注記と 1 行を出して 0 を返す（動かさない手）。"""
    n.say(line)
    return 0


def _stuck(n: _Nudge) -> int:
    """順番待ちが渡らずに止まった部署（unstick.STUCK）を動かす（unstick.wake_stuck）。--dry-run は、--nudge では動かせない形
    （unstick.seat_lost・vacant_desk）ならその手を、ほかは動かし方を出す。"""
    why = unstick.stuck_text(n.kind, n.x)
    if n.dry_run:
        try:
            pane = convos.live_window(n.dept, n.talks.ports)
            lost = unstick.seat_lost(n.dept, pane) or unstick.vacant_desk(n.dept, pane, n.spot)
        except term.Error:
            lost = None
        return _say(n, f"{n.where} の順番待ちが止まっている（{why}）。" + (
            f"--nudge では動かせない: {lost}" if lost else
            "窓に会話が居なければ attach で戻し、居れば窓に字を打たずに裏の会話を止めて attach で起動し直す"))
    moved: list[bool] = []
    print("\n".join(n.notes + unstick.wake_stuck(n.dept, n.where, n.spot, n.talks, moved)))
    return 0 if moved else 1


def _away_done(n: _Nudge) -> int:
    """窓に会話が居ないが、受けたタスクは結果報告済みの部署。戻さない: する事が無く、次の --ask が戻してから依頼し、PR のマージを待つ
    部署は引数なしの dispatch が会話を戻さずに畳む。順番待ちが在って止まっていなければ、裏の会話の待ち受けが渡す（窓に attach の画面が
    無いだけ）。"""
    queue = f"順番待ち（{n.x['queue']} 件）は裏の会話の待ち受けが渡す" if n.x["queue"] else "順番待ちは空"
    return _say(n, f"{n.where} の窓に会話は居ないが、受けたタスクは結果報告済みなので戻さない（次の --ask が attach で戻してから頼む。{queue}）")


def _away_waiting(n: _Nudge) -> int:
    """窓に会話が居ないが、結果報告していないタスクが回答待ち（--wait）の部署。待つと決めたタスクを急かさないので戻さない（順番待ちが
    渡らずに止まっていれば、形は wait_blocks で _stuck が戻す。ここに来るのは順番待ちが空か、今の版の待ち受けが保留にして渡すとき）。"""
    head = f"{n.where} の窓に会話は居ないが、タスク番号 {n.x['task']} は回答待ち（{n.x['waiting_why'] or '-'}）なので戻さない（"
    return _say(n, head + ("順番待ちは裏の会話の待ち受けがそのタスクを保留にして渡す）" if n.x["queue"] else
                           "順番待ちは空。順番待ちにタスクが来たら --ask が戻し、戻った会話の待ち受けがそのタスクを保留にして渡す）"))


def _idle_waiting(n: _Nudge) -> int:
    """窓に会話が居て、結果報告していないタスクが回答待ち（--wait）の部署。結果報告を促さない。"""
    return _say(n, f"{n.where} の番号 {n.x['task']} は回答待ち（{n.x['waiting_why'] or '-'}）なので、結果報告を促さない")


def _fine(n: _Nudge) -> int:
    """止まっていない部署。"""
    q = n.x["queue"]
    return _say(n, f"{n.where} の順番待ち（{q} 件）は止まっていない（" + ("待ち受けが渡す）" if q else "順番待ちが空）"))


def asked_note(dept: Department, accounts_: Sequence[config.Account], ports: Ports) -> str | None:
    """部署の会話が人の返事を待って止まっている（会話の一覧の state が blocked で、status が確かめの画面〔waiting〕でない。Claude Code の
    文書の「blocked always means the session needs something from you」。会話が問いを出してターンを終えた形）なら、その問い（最後の答えの頭）を
    出す 1 行。ほかは None。--tree の「止まっている」はこの state で、タスクを結果報告していない部署は、問いが窓にしか出ず依頼元へ届かない
    （2026-11-21、my_notes の部署が、自分で壊したフックで全部のツールを止め、窓で「この 1 コマンドを打って」と頼んだまま 5 日止まった）。"""
    acc = convos.account_of(dept, accounts_)
    try:
        talk = convos.dept_talk(dept, ports.list_sessions(acc.config_dir if acc else None))
    except chat.Error:
        return None
    if not talk or talk.get("state") != "blocked" or talk.get("status") == chat.WAITING or not talk.get("sessionId"):
        return None
    path = os.path.join(chat_talk.talk_dir(acc.config_dir if acc else None, dept["path"], ports.account_env), f"{talk['sessionId']}.jsonl")
    said = chat_talk.last_text(chat_talk.payload_of(talk["sessionId"], path))
    return ("部署の会話は人の返事を待って止まっている（会話の一覧の state が blocked）。最後の答えの頭: "
            + (f"「{said}」" if said else f"（会話の記録 {path} の終わりに字の答えが見つからない）")
            + "。問いに答えられるのが依頼元か持ち主なら、そちらで答えを用意してから --say で渡す")


def nudge_idle(n: _Nudge) -> int:
    """--nudge の、部署の形が idle_holder（窓に会話が居て、回答待ちでないタスクを結果報告していない。本社の窓口を除く）の部署。ターンの
    途中の会話は促さない。ほかは、nudge_away と同じ結果報告を促す 1 行（nudge_line）をログの知らせで置く。
    その場所の待ち受けが動いていれば（wakemark.watching）それが渡し、居なければ裏の会話を窓に字を打たずに起動し直す（restart_quiet。
    戻った会話の始まりの待ち受けが渡す）。会話が人の返事を待って止まっていれば、その問いも出す（asked_note）。ログに kind nudged で
    残す。終了の値を返す（部署の名前が無いか、裏の会話を起動し直さなければ 1）。"""
    busy = convos.busy_check(n.dept, n.talks.accounts, n.talks.ports)
    if busy():
        return _say(n, f"{n.where} の会話は" + ("確かめの画面で人の答えを待っている（部署の窓で答える）" if busy.waiting else "ターンの途中")
                    + f"なので、タスク番号 {n.held} の結果報告を促さない（ターンの終わりに待ち受けが張られる）")
    if not n.to:   # 部署の名前（company.name）が無い: 待ち受けの宛先が作れず、置いても誰も読まない（--dry-run でも同じに止める）
        n.say(f"止めた: {n.where} は部署の名前（company.name）が無いので、タスク番号 {n.held} の結果報告を促す 1 行をログに置けない")
        return 1
    asked = asked_note(n.dept, n.talks.accounts, n.talks.ports)
    n = dataclasses.replace(n, notes=n.notes + ([asked] if asked else []))
    listening = wakemark.watching(n.spot.inbox, n.spot.place)
    if n.dry_run:
        return _say(n, f"{n.where} の会話は手が空いていて、タスク番号 {n.held} をまだ結果報告していない。結果報告を促す 1 行をログに置き、"
                    + ("その場所の待ち受けが渡す" if listening else
                       "待ち受けが居ないので、窓に字を打たずに裏の会話を止めて attach で起動し直す（戻った会話の始まりの待ち受けが渡す）"))
    n.notes.extend(convos.nudge_notice(n.dept, n.to, n.spot.inbox, n.talks.ports, fell=False))
    why = "受けたタスクを結果報告していない"
    if listening:
        n.log(None, why, "noticed", "結果報告を促す 1 行をログに置いた（待ち受けが渡す）")
        return _say(n, f"{n.where} の会話は手が空いていて、タスク番号 {n.held} をまだ結果報告していないので、その場所の待ち受けが促しの 1 行を渡す")
    said, pane = unstick.restart_quiet(n.dept, n.spot, n.talks)
    n.log(pane, why, "restarted" if pane else "failed", said)
    n.say(f"{n.where} の待ち受けが居ないので、{said}" if pane else
          f"止めた: {n.where} の待ち受けが居ないが、裏の会話を起動し直さなかった（{said}）。促しの 1 行はログに残り、"
          "会話の次のターンの終わりか次の始まりの待ち受けが渡す（訳が窓の打ちかけの字か読めない窓なら、窓を見てから打ち直す）")
    return 0 if pane else 1


def nudge_away(n: _Nudge) -> int:
    """--nudge の、部署の形が away（窓に会話が居なく、回答待ちでないタスクを結果報告していない）の部署。--ask が落ちた部署に頼むときと
    同じに、結果報告を促す 1 行（nudge_line）を部署の待ち受けの宛先のログの知らせで置いてから attach で戻す（nudge_notice。戻った会話の
    始まりの待ち受けが渡す。窓には打たない）。順番待ちが空でも、受けたままのタスクを済ませる会話を戻す口。終了の値を返す。"""
    if n.dry_run:
        return _say(n, f"{n.where} の窓に会話が居ない。タスク番号 {n.held} をまだ結果報告していないので、結果報告を促す 1 行をログに置いて"
                    "attach で戻す（戻った会話の始まりの待ち受けが渡す。窓には打たない）")
    n.notes.extend(convos.nudge_notice(n.dept, n.to, n.spot.inbox, n.talks.ports))
    pane, said = convos.revive(n.dept, n.talks)
    n.notes.append(said)
    why = "窓に会話が居ない"
    if pane is None:
        n.log(None, why, "failed", said)
        n.say(f"止めた: {n.where} の窓に会話が居ないが、戻せなかった（促す 1 行はログに残り、会話が戻れば"
              "その始まりの待ち受けが渡す）")
        return 1
    n.log(pane, why, "revived", f"{said}。結果報告を促す 1 行をログに置いた")
    return _say(n, f"{n.where} の窓に会話が居なかったので戻し、タスク番号 {n.held} の結果報告を促す 1 行をログに置いた"
                "（戻った会話の始まりの待ち受けが渡す）")


# 部署の形（unstick.dept_state の種類）ごとの --nudge の手。どの種類にも 1 つずつ在る（無い種類は KeyError で落ちる）
NUDGE: dict[DeptForm, Callable[[_Nudge], int]] = {
    "stalled": _stuck, "wait_blocks": _stuck, "held": _stuck,
    "away": nudge_away,
    "away_waiting": _away_waiting,
    "away_done": _away_done,
    "idle_holder": nudge_idle,
    "idle_waiting": _idle_waiting,
    "fine": _fine,
}
