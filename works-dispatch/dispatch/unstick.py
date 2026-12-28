"""順番待ちが渡らずに止まった部署を、窓に字を打たずに動かす部品。部署の今の形を 1 つに決め（dept_state。--tree の行と --nudge が
共に見る）、止まった訳を読み（stuck_why）、動かせない形なら動かす手の言葉を返し（seat_state から seat_lost・vacant_desk）、動かせる形なら
attach で戻すか裏の会話を起動し直す（wake_stuck・restart_quiet）。頼む（askflow.py）・知らせる（says.py）・催促する（nudges.py）・
部署を移す（movehold.py）・--tree（treeasks.annotate）の流れが共に使う。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 4f1797）。
"""

from __future__ import annotations

import os
import typing

import convos
import deptattrs
import treelines
import wakemark
import wakenames
import wakestate
from nodes import deliver, launch, wake
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId
    from companytypes import Department
    from stucktypes import DeptForm, DeptLook, DeptSeen, DeptState, SeatForm
    from wiring import Ports
    import config
    import wakequeue
    from waketypes import WaitNote
    from taskcore.wordtypes import NudgeStatus

STALLED = "渡す待ち受けが居ない"   # stuck_why の訳のうち、ターンを終えたのに渡す待ち受けが居ない物


# stuck_why の訳のうち、回答待ちのタスクが順番待ちを止めている物（--tree の行と同じ字。treelines.WAIT_BLOCKS）
WAIT_BLOCKS = treelines.WAIT_BLOCKS


def stuck_facts(spot: wakequeue.Spot | None, dept: Department) -> DeptSeen:
    """部署の順番待ちの止まり方の見立て {stalled, wait_blocks, held}。見る順は、ターンを終えたのに渡す待ち受けが居ない（wake.stalled。
    受けたままのタスクを持つ会話がもう居ない〔tree.talk_gone〕物を含む）→ 回答待ち（--wait）のタスクを持ったまま順番待ちが在る
    （wake.wait_blocks。今の版の待ち受けは保留にして渡すので、続いていれば待ち受けが居ないか前の版）→ 待ち受けは居るが渡さずに待っている
    （wake.held。ログの最後の行が held）で、前の物が当たれば後ろは見ない。置き場 spot が引けなければ（None）、どれも当たらない。"""
    if not spot:
        return {"stalled": False, "wait_blocks": None, "held": None}
    a, gone = dept.get("attrs") or deptattrs.NONE, dept.get("talk_gone")
    stalled = wake.stalled(spot, a, gone=gone)
    blocks = None if stalled else wake.wait_blocks(spot, a)
    held = None if stalled or blocks else wake.held(spot, dept["path"], a, gone)
    return {"stalled": stalled, "wait_blocks": blocks, "held": held}


# dept_state の種類のうち、順番待ちが渡らずに止まっている物（--nudge は wake_stuck で動かす。--tree の字と同じ並び。treelines.STUCK）
STUCK = treelines.STUCK


def dept_state(dept: DeptLook, seen: DeptSeen) -> tuple[DeptForm, DeptState]:
    """部署の今の形を 1 つに決める (種類, 値)。--tree の行（treeasks.annotate が部署の dept_state に置き、treelines が字にする）と、--nudge の
    すること（nudges.nudge が種類で手を引く）は、どちらもこの答えだけを見る。seen は stuck_facts の見立てに、talk_away（窓は在るのに会話が
    居ない。convos.talk_away）と queue（順番待ちの件数）を足した物。種類は、先に当たった物:
    1. 順番待ちが止まっている（STUCK の stalled・wait_blocks・held。stuck_facts の順）。
    2. 窓に会話が居ない: 受けたタスクを結果報告済み（away_done）・結果報告していないタスクが回答待ち（away_waiting）・ほか（away）。
    3. 窓に会話が居て、受けたタスクを結果報告していない部署（本社の窓口を除く）: 回答待ち（idle_waiting）・ほか（idle_holder）。
    4. どれでもない（fine）。
    値はどの種類も task（結果報告していないタスク番号か None）・waiting（task が回答待ちか）・waiting_why（--wait の訳）・away・queue を持ち、
    stalled は holder_gone（受けたままのタスクを持つ会話がもう居ない）・seat_vacant（本社の窓口の席の会話がもう居ない）・session を、
    wait_blocks は blocks（[タスク番号, 訳]）を、held は why（ログの held の訳）を足して持つ。"""
    a = dept.get("attrs") or deptattrs.NONE
    task = wake.pending(a)
    waiting = bool(task) and a.waiting == task
    x: DeptState = {"task": task, "waiting": waiting, "waiting_why": a.waiting_why, "away": bool(seen.get("talk_away")),
         "queue": seen.get("queue") or 0}
    if seen.get("stalled"):
        gone = bool(dept.get("talk_gone"))
        return "stalled", {**x, "holder_gone": gone and bool(task), "seat_vacant": gone and bool(dept.get("head_office")),
                           "session": a.session}
    if blocks := seen.get("wait_blocks"):
        return "wait_blocks", {**x, "blocks": list(blocks)}
    if held := seen.get("held"):
        return "held", {**x, "why": held}
    if x["away"]:
        return ("away_done" if not task else "away_waiting" if waiting else "away"), x
    if task and not dept.get("head_office"):
        return ("idle_waiting" if waiting else "idle_holder"), x
    return "fine", x


def stuck_text(kind: DeptForm, x: DeptState) -> str | None:
    """dept_state の答えが順番待ちの止まり（STUCK）なら、その訳の字（ログの nudged の why と --nudge の行に出す）。ほかは None。"""
    if kind == "stalled":
        return f"{STALLED}（受けたままのタスク {x['task']} を持つ会話 {x['session']} がもう居ない）" if x["holder_gone"] else STALLED
    if kind == "wait_blocks":
        return WAIT_BLOCKS.format(*x["blocks"])
    return f"待ち受けが渡さずに待っている（{x['why']}）" if kind == "held" else None


def stuck_why(spot: wakequeue.Spot, dept: Department) -> str | None:
    """部署の順番待ちが渡らずに止まっていれば、その訳（stuck_text）。止まっていなければ None。見分けは dept_state と同じ。"""
    return stuck_text(*dept_state(dept, stuck_facts(spot, dept)))


def seat_state(dept: Department, pane: PaneId | None) -> tuple[SeatForm | None, str | None]:
    """席の会話（属性の company.session）がもう居ない部署（tree.talk_gone）の、窓 pane の形。(形, 窓の会話の id か None)。形は:
    - desk_other・dept_other: 窓に、属性の会話と別の会話が居る（本社の窓口か部署か）。待ち受けは属性の会話の id の会話にしか張られない
      （wake_hook.plan）ので、その会話のターンの終わりにも張られない。
    - desk_no_window: 本社の窓口で、窓に会話が居ない（pane が None）。窓口の会話は手前の会話で、attach で戻せない。
    - desk_unknown: 本社の窓口で、窓は在るが会話の id が分からない（herdr が出していない）。
    ほか（席の会話が居る・窓の会話が属性の会話・部署で窓に会話が居ないか id が分からない）は None。部署なら attach で戻すか起動し直せば
    属性の会話に待ち受けが張られる。seat_lost と vacant_desk は、この形から言葉を組む。"""
    a = dept.get("attrs") or deptattrs.NONE
    other = next((p.get("agent_session") for p in dept.get("panes") or [] if pane and p.get("pane_id") == pane), None)
    if not dept.get("talk_gone") or (other and other == a.session):
        return None, other
    if other:
        return ("desk_other" if dept.get("head_office") else "dept_other"), other
    if not dept.get("head_office"):
        return None, None
    return ("desk_no_window" if pane is None else "desk_unknown"), None


def seat_lost(dept: Department, pane: PaneId | None) -> str | None:
    """受けたままのタスクを持つ会話がもう居ない部署で、1 行を打っても attach で戻しても待ち受けが張られない形（seat_state の
    desk_other・dept_other・desk_no_window）なら、その訳と動かす手。ほかは None。受けたままのタスクが結果報告されるまで待ち受けは
    次を渡さない（wake_hook の check）ので、席に付いた会話がそのタスクを済ませる。"""
    a = dept.get("attrs") or deptattrs.NONE
    held = wake.pending(a)
    seat, other = seat_state(dept, pane)
    if not held or seat not in ("desk_other", "dept_other", "desk_no_window"):
        return None
    brief = os.path.join(a.boss_inbox, f"{held}-ask.md") if a.boss_inbox else None
    task = f"受けたままのタスク {held}" + (f"（本文は {brief}）" if brief and os.path.isfile(brief) else "")
    if dept.get("head_office"):
        who = (f"窓 {pane} の会話 {other} は窓口の席に付いていないので、1 行を打っても待ち受けは張られない。その会話で"
               if seat == "desk_other" else "窓口の会話は手前の会話で attach では戻らない。本社で会話を開き、その会話で")
        return (f"{who} --desk を打って席に付き、{task}を済ませて --deliver で結果報告する（済ませる物が無ければ、その旨を結果報告する）。"
                "結果報告したターンの終わりに待ち受けが張られ、順番待ちを渡す")
    return (f"窓 {pane} の会話 {other} は部署の会話（{a.session}）でないので、1 行を打っても待ち受けは張られない。"
            f"窓の会話を確かめ、要らなければ終えてから --nudge で部署の会話を attach で戻す（戻った会話が{task}を続ける）")


def vacant_desk(dept: Department, pane: PaneId | None, spot: wakequeue.Spot | None = None) -> str | None:
    """本社の窓口の席の会話がもう居ない（seat_state の desk_ で始まる形）とき、窓口宛ての物がどう渡るか（渡らないか）と、窓に打たずに
    済ませる手の言葉。ほかは None（いつもの道。席の会話が居る・本社でない・窓の会話が席の会話のまま）。席に付いていない会話のターンの
    終わりにも窓口の待ち受けは張られない（wake_hook.plan）ので、「窓口の会話の次のターンの終わりに張られる」と言わない。その会話に、
    席が空いたときの待ち受け（wake_vacant.watch_vacant。wakemark.vacant_watcher）が居れば、届いた物とその会話が --desk で席に付く手を
    知らせる（spot は窓口の順番待ちの置き場。無ければその待ち受けは見ない）。"""
    a = dept.get("attrs") or deptattrs.NONE
    kind, other = seat_state(dept, pane)
    if kind not in ("desk_other", "desk_no_window", "desk_unknown"):
        return None
    seat = f"窓口の席の会話 {a.session or '-'} はもう終わっている"
    take = ("窓に打たずに済ませるなら、依頼元が --take <タスク番号> --ask <会社>/<受ける仕事> で順番待ちのタスクをほかの部署へ回す"
            "（受ける仕事と順番待ちは --tree に出る）")
    if kind == "desk_no_window":
        return f"{seat}。窓口の窓に会話が居ないので、本社で会話を起動して --desk で席に付くまで渡らない。{take}"
    if kind == "desk_unknown":
        return (f"{seat}。窓 {pane} の会話を特定できない（{term.NAME} が会話の id を出していない）。その会話が --desk で席に付くまで"
                f"渡らない。{take}")
    if spot and wakemark.vacant_watcher(spot.inbox, spot.place) == other:
        return (f"{seat}。窓 {pane} の会話 {other} は席に付いていないが、席が空いたときの待ち受けがその会話を再開させ、窓口宛ての物が"
                "届いたことと --desk で席に付く手を知らせる（その会話が --desk を打てば、そのターンの終わりの待ち受けが渡す）")
    return (f"{seat}。窓 {pane} の会話 {other} は席に付いていないので、その会話のターンの終わりにも窓口の待ち受けは張られない。"
            "その会話には、席が空いたときに再開させる待ち受けもまだ居ない"
            + ("（席が空いてからターンを終えていないか、前の版の works-dispatch）。" if os.name != "nt" else
               "（Windows では、席の会話の処理が動いているかを確かめる手段が無いので張らない）。")
            + take)


# 待ち受けが渡さずに待つ訳のうち、すぐ替わる物（待ち受けが 5 秒ごとに試し直して自分で抜ける）。この訳では会話を起動し直さない（待ち受けの
# /clear とぶつからないように）。中身は wake_window.clear_now の訳の頭（窓の入力フィールドが見えない・打ちかけの字が在る）。
# 子のタスクの回答待ちと裏の処理は、何時間も替わらないことがあるので入れない（今の版の待ち受けはこの 2 つでは止めずに渡す。ログにこの
# 訳が在れば前の版の待ち受けなので、会話を起動し直して今の版の待ち受けに張り替える。2026-10-18 に claude-plugins の割り振りが子のタスクの
# 回答待ちで半日止まり、--nudge が「訳がすぐ替わる」で何もしなかった）
PASSING = ("会話がまだ動いている", "窓の入力フィールド")


def _count_moved(moved: list[bool] | None, pane: PaneId | None) -> None:
    """部署を動かした（戻った窓 pane が在る）なら、並び moved に True を足す。"""
    if pane and moved is not None:
        moved.append(True)


def wake_stuck(dept: Department, where: str, spot: wakequeue.Spot, talks: convos.Talks, moved: list[bool] | None = None) -> list[str]:
    """順番待ちが渡らずに止まった部署（stuck_why）を、人の手なしに、窓に字を打たずに動かす。出す注記の並びを返す（止まっていなければ空）。
    - 受けたままのタスクを持つ会話がもう居なく、起動し直しても戻しても待ち受けが張られない形（seat_lost）なら、動かさずに手を返す。
      本社の窓口の席の会話がもう居なければ、受けたままのタスクが無くても同じく動かさず、vacant_desk の言葉を返す。
    - 窓に会話が居なければ（live_window）、attach で戻す（revive。戻った会話の始まりの待ち受けが渡す）。
    - 待ち受けが渡さない訳がすぐ替わる物（PASSING）なら動かさない（待ち受けが 5 秒ごとに試し直して自分で抜ける）。
    - ほかは、裏の会話を止めて attach で起動し直す（restart_quiet。戻った会話の始まりに今の版の待ち受けが張られて渡す）。会話が動いている・
      入力フィールドに人の打ちかけの字が在る・裏の処理を残しているときは起動し直さず、その訳を返す。
    以前は窓にプラグインの読み直し（/reload-plugins）と 1 行（ターンを 1 つ回す知らせ）を打っていた（2026-10-19 の 06:04 に割り振りへ打った
    1 行は、前の版の待ち受けが同じ訳でまた止めたので、読み直しを足した）。起動し直すと会話は今の版のプラグインを読み込むので、読み直しは
    要らない。窓に直に打たないのは持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」（タスク番号 9dccfe）。
    動かしたかは受信箱のログに kind nudged で残し、動かしたら moved（並び）に True を足す。以前は「部署の窓に 1 文打つ」と持ち主に
    打たせていた（2026-10-17 の割り振り・説明書）。"""
    why, ports = stuck_why(spot, dept), talks.ports
    if not why:
        return []
    head = f"宛先の部署 {where} の順番待ちが止まっていた（{why}）"
    first_id = next((q.get("id") for q in spot.queued()), None)

    def logged(status: NudgeStatus, detail: str) -> None:
        deliver.log(spot.inbox, {"id": first_id, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                                 "why": why, "status": status, "detail": detail})
    pane = convos.live_window(dept, ports)
    lost = seat_lost(dept, pane) or vacant_desk(dept, pane, spot)
    if lost:
        logged("failed", lost)
        return [f"{head}。{lost}"]
    if pane is None and dept.get("head_office"):
        said = "窓口の窓に会話が居ない。窓口は手前の会話で attach では戻せないので、本社のペインで窓口の会話を起動し直し、--desk で席に付ける"
        logged("failed", said)
        return [f"{head}。{said}"]
    if pane is None:
        pane, said = convos.revive(dept, talks)
        logged("revived" if pane else "failed", said)
        _count_moved(moved, pane)
        return [f"{head}。{said}"]
    if any(x in why for x in PASSING):
        return [f"{head}。訳がすぐ替わる物なので打たなかった（待ち受けが 5 秒ごとに試し直す）"]
    said, pane2 = restart_quiet(dept, spot, talks)
    logged("restarted" if pane2 else "failed", said)
    _count_moved(moved, pane2)
    return [f"{head}。{said}"]


# 裏の会話を止めてから attach で戻すまでに、会話の一覧で止まったのを見る回数（1 回ごとに pause）
STOP_LOOKS = 20


def _not_to_shell(pane: PaneId, ports: Ports) -> str | None:
    """部署の窓の attach の画面をシェルに戻す。戻せなければ、起動し直さない訳。"""
    said = f"部署の窓 {pane} をシェルに戻せないので起動し直さなかった"
    try:
        return None if launch.to_shell(pane, ports.term, ports.pause) else said
    except term.Error as e:
        return f"{said}（{e}）"


def restart_quiet(dept: Department, spot: wakequeue.Spot | None, talks: convos.Talks) -> tuple[str, PaneId | None]:
    """窓に会話が居るのに待ち受けが居ない（か前の版の待ち受けが渡さずに待つ）部署の裏の会話（claude --bg）を、窓に字を打たずに
    起動し直す: 窓の attach の画面をシェルに戻し（launch.to_shell）、claude stop で止め、attach で戻す（revive）。戻った会話の始まり
    （SessionStart）に今の版の待ち受けが張られ、ログの知らせと順番待ちを渡す。会話の記録は残り、続きから再開する。(言葉, 戻った窓か None)。
    以前は窓にプラグインの読み直し（/reload-plugins）と 1 行を打ってターンを回していたが、窓に直に打つと人の打ちかけや会話の
    状態とぶつかるので、打たずに裏で起動し直す（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe）。
    起動し直さない（訳を返す）のは、本社の窓口（手前の会話で attach で戻せない）・会話が動いているか確かめの画面で止まっている・
    入力フィールドに人の打ちかけの字が在る（attach の画面を閉じると消える）・前のターンが裏の処理を残した（止めると消える。処理が
    終われば知らせでターンが回り、ターンの終わりに待ち受けが張られる）とき。"""
    a, ports = dept["attrs"], talks.ports
    if dept.get("head_office"):
        return (dept.get("talk_gone") and vacant_desk(dept, convos.live_window(dept, ports), spot)
                or "窓口の会話は手前の会話なので、裏で起動し直せない。窓口の会話の次のターンの終わりに待ち受けが張られる"), None
    pane = convos.live_window(dept, ports)
    if pane is None:
        return convos.revive(dept, talks)[::-1]
    job = convos.job_id(dept, a.session, talks.sessions) if a.session else a.job
    if not job:
        return "部署の属性に会話の id（company.job・company.session）が無いので、裏で起動し直せない", None
    kept_as = _quiet_refusal(dept, spot, talks, pane)
    if kept_as:
        return kept_as, None
    why = _not_to_shell(pane, ports)
    # 窓の状態を見てから attach の画面を外すまでの間にターンが始まっていないかを、会話の一覧（busy・waiting）で見直す
    if not why and convos.busy_check(dept, talks.accounts, ports)():
        why = "窓を外す間に部署の会話のターンが始まったので起動し直さなかった（ターンの終わりに待ち受けが張られる）"
    if why:
        return _put_back(dept, talks, why)
    return _stop_and_revive(dept, job, talks)


def _stop_and_revive(dept: Department, job: JobId, talks: convos.Talks) -> tuple[str, PaneId | None]:
    """部署の裏の会話 job を claude stop で止めて attach で戻す。restart_quiet が返す (言葉, 戻った窓か None)。"""
    acc, ports = convos.account_of(dept, talks.accounts), talks.ports
    ok, said = ports.stop_session(acc.config_dir if acc else None, job)
    if not ok:
        return _put_back(dept, talks, f"部署の会話 {job} を止められなかった（{said}）")
    seen = "" if _wait_stopped(dept, acc, ports) else "（会話の一覧で止まったのを見られないまま attach で戻した）"
    back, why = convos.revive(dept, talks)
    if not back:
        return f"部署の会話 {job} を止めたが、戻せなかった（{why}）{seen}", None
    return (f"窓に字を打たずに、部署の裏の会話 {job} を止めて attach で起動し直した（戻った会話の始まりに今の版の待ち受けが張られ、渡す）{seen}"), back


def _quiet_refusal(dept: Department, spot: wakequeue.Spot | None, talks: convos.Talks, pane: PaneId) -> str | None:
    """窓の今の状態から、裏で起動し直さない訳（言葉）。起動し直してよければ None。"""
    a = dept["attrs"]
    name = a.name or os.path.basename(dept["path"])
    try:
        status = convos.talk_status(dept, pane, talks)
        typed = chat.typed(talks.ports.term.read(pane, 40, ansi=True))
    except term.Error as e:
        return f"窓 {pane} を読めないので起動し直さなかった（{e}）"
    if status not in ("idle", "done"):
        return f"部署の会話が{'確かめの画面で人の答えを待っている' if status == 'blocked' else '動いている'}ので起動し直さなかった（ターンの終わりに待ち受けが張られる）"
    if typed is None or (typed and not wakenames.own_typed(typed, a)):
        return (f"窓 {pane} の" + ("入力フィールドが見えない" if typed is None else "入力フィールドに人の打ちかけの字が在る")
                + f"ので起動し直さなかった（attach の画面を閉じると消える。字を送るか消してから --nudge {name}）")
    kept: WaitNote = wakestate.waiting_of(spot.inbox, spot.place) if spot else {}
    # 控えは、その場所の会話が裏の処理を残さずにターンを終えると消える。在れば、/clear で会話の id が替わっていても今の会話の物と見る
    if kept.get("tasks"):
        return ("部署の会話は前のターンで裏の処理を残している（止めると消える）ので起動し直さなかった。処理が終われば知らせでターンが回り、"
                "ターンの終わりに待ち受けが張られる")
    return None


def _put_back(dept: Department, talks: convos.Talks, said: str) -> tuple[str, None]:
    """窓を attach の画面から外した後で止めずに終える時は、窓を attach で戻す（会話もシェルも前に居ない窓を残さない）。(言葉, None)。"""
    back, why = convos.revive(dept, talks)
    return f"{said}。" + ("窓は attach で戻した" if back else why), None


def _wait_stopped(dept: Department, acc: config.Account | None, ports: Ports) -> bool:
    """止めた会話が会話の一覧で止まるのを待つ。止まったのを見られたか。"""
    for _ in range(STOP_LOOKS):
        try:
            items = ports.list_sessions(acc.config_dir if acc else None)
        except chat.Error:
            return False
        talk = convos.dept_talk(dept, items)
        if not talk or chat.finished(talk):
            return True
        ports.pause()
    return False
