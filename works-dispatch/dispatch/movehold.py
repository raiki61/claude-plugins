#!/usr/bin/env python3
"""--move --if-limited が使用上限で移さずに待つ所。待ちの印を書いて見直す時刻を決め（hold）、待った後に止まった会話へ続きの知らせを渡し（go_on）、
待っている間に部署か窓口が消えたか・会話が動き出したかを見る。起動し直す所は movelaunch、会話の終え方は movestop が持つ。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat  # noqa: E402
from kit import timex  # noqa: E402
import gitx  # noqa: E402
import convos  # noqa: E402
import unstick  # noqa: E402
import movestop  # noqa: E402
import wakequeue  # noqa: E402
import movetext  # noqa: E402
import wakemark  # noqa: E402
import wakenames  # noqa: E402
from nodes import accounts, deliver, provision, wake  # noqa: E402
from taskcore.ids import AskId, PaneId

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Sequence
    from companytypes import Department
    from movetypes import MovedCompany, WaitAgain, Watched
    from taskcore.viewtypes import LogRow
    from vendor.multi_account_lib.ranking import Row
    from wiring import Ports
    from taskcore.wordtypes import NudgeStatus


# --if-limited が移さずに待つとき、次に見直すまでの最短と最長の秒。最短はフックが続けて走らない間（limit_hook.AGAIN）と同じにする
# （待った後に続けたターンがまた断られたら、フックがまた走って待ち直す）。最長の間で見直すのは、控えの取り直しや設定の替わりで
# 選べるアカウントが見込みより早く空くことがあるため
WAIT = 600
LONGEST = 3600
GONE_ON = "使用上限か使える時間帯で止まった会話を、待った後に同じアカウントで続けた"   # ログの nudged の行の why
GONE = "待っている間に部署か窓口が消えた"   # ログの moved の行の why（status は skipped。待つのをやめた）
WAITING: typing.Final = "waiting"   # ログの moved の行の status: 移さずに待ち始めた（待った後に、起動し直すか、同じ会話に続きの知らせを渡す）
# 待った後に、止まった会話へログで渡す続きの知らせ（{account} は今のアカウント）
GO_ON = ("続きの知らせです: 前のターンは、提供元が要求を断った誤り（使用上限・使える時間帯の外・同時の要求の超過など）で途中で止まった。"
         "アカウント {account} がまた使えるようになったので、止まった所から続ける。もう続けて済ませていれば、何もせずにこのターンを終える")


@dataclasses.dataclass(frozen=True)
class Waiting:
    """使用上限で待つ 1 回の --move。target は待つ部署か窓口、token は待ちの印（company.limit-hold）にこの処理が書いた字（まだ書いていなければ
    None）、notes は先に出す注記の並び。"""
    target: movestop.Target
    token: str | None
    notes: list[str]

    def say(self, line: str) -> None:
        """注記と 1 行を出す。"""
        print("\n".join(self.notes + [line]))


def watched(dept: Department, company: MovedCompany) -> Watched:
    """待つ部署か窓口の、待った後に消えたかを見る値（gone に渡す）。"""
    return {"place": dept["path"], "root": company["root"], "name": dept["attrs"].name or dept.get("branch")}


def gone(held: Watched, token: str, ports: Ports) -> int | None:
    """待っている部署か窓口が消えた（作業場が無いか、部署の属性 company.role が無い）なら、ログに kind moved・status skipped で訳を
    残して 0。待ちの印（company.limit-hold）がもう token でなければ、_once と同じく何もせずに 0。居て印もそのままか、作業場の属性を
    読めなければ None（読めないのは一時の誤りと見て待ち続ける）。宛先は herdr の一覧から引くので、畳まれた部署は引けず、その誤りを
    一時の誤りと見て 10 分ごとに見直し続けた（works-factory で約 2254 分。タスク番号 5b5019）。そこで herdr を通さずに作業場を見る。"""
    place = held["place"]
    if os.path.isdir(place):
        try:
            attrs = ports.attrs(place)
        except (gitx.GitError, OSError):
            return None
        if not attrs and os.path.exists(os.path.join(place, ".git")):
            return None   # git の読み取りが落ちると属性は空で返る。作業場の git が在る間は、読めなかったと見る
        if attrs.role:
            if attrs.limit_hold == token:
                return None
            print(f"待つのをやめた: {held['name']} の待ちの印（company.{wakenames.LIMIT_HOLD}）が替わった（会話のターンが誤りなく終わったか、"
                  "起動し直したか、後から止まった回の --move が待ちを引き継いだ）")
            return 0
        why = "作業場の部署の属性（company.role）が無い"
    else:
        why = "作業場が無い"
    detail = f"待つのをやめた: 待っている間に {held['name']} が消えた（{why}。畳まれたか片付けられた）"
    try:
        common = ports.git.common_dir(held["root"])
        assert common is not None, f"{held['root']} の git の場所を読めない"
        deliver.log(deliver.inbox_of(common),
                    {"kind": "moved", "at": ports.now(), "name": held["name"], "path": place, "from": None, "to": None,
                     "why": GONE, "status": "skipped", "detail": detail})
    except Exception as e:   # noqa: BLE001
        print(f"ログに書けなかった（{type(e).__name__}: {e}）", file=sys.stderr)
    print(detail)
    return 0


def pane_of(dept: Department, ports: Ports) -> PaneId | None:
    """止まった会話の居るペイン。窓口は属性の会話の居るペイン、部署は会話の居る窓（convos.live_window）。無ければ None。"""
    if dept.get("head_office"):
        sid = dept["attrs"].session
        return next((p["pane_id"] for p in dept["panes"] if sid and p.get("agent_session") == sid), None)
    return convos.live_window(dept, ports)


def stay(w: Waiting, pane: PaneId | None, talks: convos.Talks) -> int | WaitAgain | None:
    """待った後に、窓の会話に手を出さない訳が在れば、その終わり方（会話が動いていれば待つのをやめて 0、入力フィールドに字が在れば
    待ち直す）。手を出してよければ None。窓を読めなければ term.Error。"""
    if pane is None:
        return None
    ports = talks.ports
    status = convos.talk_status(w.target.dept, pane, talks)
    if status in movestop.BUSY:
        _unhold(w, ports)
        w.say(f"待つのをやめた: {w.target.where} の会話はもう動いている（{status}）")
        return 0
    box = chat.typed(ports.term.read(pane, 40, ansi=True))
    if wakenames.own_typed(box, w.target.attrs):
        box = ""   # 機械が打って残ったコマンド（wakenames.own_typed）は、会話を止めれば一緒に消える
    if box:
        now = ports.now()
        w.say(f"待つ: {w.target.where} の窓 {pane} の入力フィールドに字（「{box[:20]}」）が在る（持ち主が打ちかけの字を消さない）"
              f"。{timex.local(now + WAIT, '%H:%M')} に見直す")
        return {"until": now + WAIT, "token": w.token}
    return None


def _unhold(w: Waiting, ports: Ports) -> None:
    """待ちの印がまだこの処理の字なら外す（後から待ち始めた --move の字は消さない）。"""
    try:
        now_mark = ports.attrs(w.target.dept["path"]).limit_hold
    except (gitx.GitError, OSError):
        return
    if now_mark == w.token:
        w.target.mark({wakenames.LIMIT_HOLD: None}, ports)


def _tries(inbox: InboxDir, path: str, now: float) -> int:
    """作業場 path で、続きの知らせを渡そうとした最近（LONGEST の 3 倍の間）の回数。続きの知らせの後もまた断られ続けるときに、待つ間を延ばす。"""
    return sum(1 for r in deliver.records(inbox) if r.get("kind") == "nudged" and r.get("why") == GONE_ON
               and r.get("place") == path and isinstance(r.get("at"), (int, float)) and now - r["at"] < 3 * LONGEST)


def hold(w: Waiting, ports: Ports, ranked: Sequence[Row], mine: Row | None, why: str) -> WaitAgain:
    """--if-limited で移さずに待つ（w は Waiting、mine は今のアカウントの見立て）。初めて待つ（w.token が None）ときは、待ちの印（company.limit-hold）をこの処理の字で書き（前に待って
    いた処理は、印が替わったのを見てやめる）、ログに kind moved・status waiting で残す。{"until", "token"}。"""
    company, dept, token = w.target.company, w.target.dept, w.token
    attrs = dept["attrs"]
    now = ports.now()
    inbox = w.target.inbox(ports)
    # 続きの知らせの後もまた断られ続ける（使用率の控えに出ない上限など）なら、渡す間を 2 倍ずつ延ばす（LONGEST まで）
    until = min(max(accounts.next_look(ranked, now, WAIT), now + WAIT * 2 ** _tries(inbox, dept["path"], now)), now + LONGEST)
    if token is None:
        token = f"{os.getpid()}-{int(now)}"
        provision.mark(dept["path"], company["root"], {wakenames.LIMIT_HOLD: token}, ports.git)
        deliver.log(inbox,
                    {"kind": "moved", "at": now, "name": attrs.name, "path": dept["path"], "from": attrs.account,
                     "to": None, "why": movetext.CLOSED if mine and mine["shut"] else movetext.LIMITED, "status": WAITING, "detail": why})
    at = timex.local(until, "%H:%M")
    w.say(f"待つ: {why}。{at} に見直す（ほかのアカウントが空けば移し、今のアカウントが使えれば同じ会話に続きの知らせを渡す）")
    return {"until": until, "token": token, "held": watched(dept, company)}


def go_on(w: Waiting, talks: convos.Talks, mine: Row) -> int | WaitAgain:
    """待った後に、止まった会話（部署か窓口。w は Waiting）へ続きの知らせ（GO_ON）を渡す。窓には打たず（持ち主 2026-11-01「herdrが逆に直でうたれると
    まずい。裏で送ってほしい」。タスク番号 9dccfe・7714db）、宛先「会社/名前」へのログの知らせ（kind say）で置き、待ち受けに渡させる
    （_hand_go_on）。知らせは待ちの印の字（w.token）をタスク番号にして 1 度だけ置き、起動し直せずに待ち直した回は置き直さない。ログに
    kind nudged で残す。会話が動いていれば置かずにやめ、入力フィールドに人の打ちかけの字が在れば待ち直す（起動し直すと消える）。
    終了の値か待ち。"""
    company, dept, ports = w.target.company, w.target.dept, talks.ports
    attrs = dept["attrs"]
    pane = pane_of(dept, ports)
    waiting = stay(w, pane, talks)
    if waiting is not None:
        return waiting
    inbox = w.target.inbox(ports)
    ask = attrs.ask if attrs.ask and attrs.delivered != attrs.ask else None
    row: LogRow = {"id": ask, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane, "why": GONE_ON}
    place = ports.git.git_dir(dept["path"])
    if attrs.name and place:
        to = wakenames.address(company["name"], attrs.name)
        if not any(r.get("kind") == wake.SAY and r.get("id") == w.token and r.get("to") == to for r in deliver.records(inbox)):
            convos.start_reading(wakequeue.Spot(inbox, place), w.notes)
            deliver.log(inbox, wake.notice(to, wake.SAY, wake.Letter(AskId(w.token) if w.token else None, None, GO_ON.format(account=mine["name"])), ports.now()))
        status, said = _hand_go_on(dept, talks, pane, wakequeue.Spot(inbox, place), to)
    else:
        status, said = "failed", "部署の名前（company.name）か作業場の git の場所が無いので、続きの知らせの宛先を作れない"
    deliver.log(inbox, {**row, "status": status, "detail": said})
    if status == "failed":
        # 渡せなかった（戻せない・起動し直せない）: 印を残して待ち直す（試した回に数えるので、待つ間は延びていく）。知らせはログに残る
        now = ports.now()
        until = now + min(WAIT * 2 ** _tries(inbox, dept["path"], now), LONGEST)
        w.say(f"待つ: {w.target.where} の止まった会話に続きの知らせを渡せなかった（{said}）。{timex.local(until, '%H:%M')} に見直す")
        return {"until": until, "token": w.token}
    w.say(f"{w.target.where}: 止まった会話への、アカウント {mine['name']} のまま続ける知らせをログに置いた（窓には打たない。{said}）")
    _unhold(w, ports)
    return 0


def _hand_go_on(dept: Department, talks: convos.Talks, pane: PaneId | None, spot: wakequeue.Spot, to: str) -> tuple[NudgeStatus, str]:
    """ログに置いた続きの知らせを渡す待ち受けが、宛先 to に居る形にする。(ログの status, 言葉)。誤りで終わったターンでは Stop のフックが
    走らず、止まった会話に待ち受けは居ないので、部署なら、窓に会話が居なければ attach で戻し（convos.revive）、居れば裏の会話を起動し直して
    attach で開き（unstick.restart_quiet）、戻った会話の始まりの待ち受けが渡す。窓口は手前の会話で裏で起動し直せないので、
    置くだけにする（窓口の会話の次のターンの終わりに張られる待ち受けが渡す）。"""
    if wakemark.listening(spot.inbox, to):
        return "noticed", "待ち受けが渡す"
    if dept.get("head_office"):
        return "noticed", "窓口は手前の会話で裏で起動し直せないので、窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        back, said = convos.revive(dept, talks)
        return "revived" if back else "failed", said
    said, back = unstick.restart_quiet(dept, spot, talks)
    return "restarted" if back else "failed", said
