"""待ち受け（wake_hook.py）が、席の空いた本社（代表の clone の窓口の席）で、席に付いていない会話に張る待ち受け。席が空いたかを
見分けて plan を作る（vacant_plan）のと、窓口宛ての物が届いたら席に付く手を知らせる（watch_vacant）。席に付いた会話の待ち受けは持たない。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import os
import typing

from kit import filex
import config
import deptattrs
import gitx
import placeattrs
from ports import chat_proc, term
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, keys, tree, wake
import installed
from wake_window import talk_window

if typing.TYPE_CHECKING:
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Mapping
    from porttypes import Payload
    from waketypes import VacantState, WakeOut, WakePlan


# 会話の処理が動いているかを見る口。Windows では無い（chat_proc.running がいつも偽を返す）
RUNNING = chat_proc.running if os.name != "nt" else None


def vacant_plan(payload: Payload, env: Mapping[str, str] = os.environ, attrs_of: deptattrs.Reader = placeattrs.read, parent: Callable[[], int] = os.getppid, running: Callable[[str | None], bool] | None = RUNNING) -> WakePlan | None:
    """席の空いた本社（代表の clone の窓口の席）で、席に付いていない会話の待ち受けの plan か None。plan が None を返した会話にだけ聞く。
    席が空いたと見るのは、--desk が書いた会話の処理（company.pid）がもう Claude Code として動いておらず、席の待ち受けの印の会話も
    生きていないとき。--nudge・--ask が外から見る unstick.seat_state（会話の一覧の talk_gone と窓の会話の id で比べる）と分けているのは、
    これが席に付いていない会話自身のフックの中で、会話の一覧も herdr の窓も読まずに、席の処理と印だけで決めるため。
    処理の番号の無い席（前の版の --desk が書いた物）は、席の会話が動いているかを確かめられないので見ない
    （--desk も番号の無い席は動いていると見ずに取らせるので、ここで空いたと見ると、動いている窓口の席を別の会話に取らせうる）。
    この待ち受けはタスクも知らせも渡さず、窓口宛ての物が届いたら、席が空いていることと --desk で席に付く手を会話に知らせる
    （watch_vacant）。窓口の会話を持ち主が /exit などで終え、同じ窓で別の会話を起動したまま --desk を打たないと、窓口の待ち受けが
    張られず、窓口宛てのタスクが順番待ちに積まれたまま誰にも知らされなかった（2026-11-28、example-app の本社。タスク番号 cbc737）。
    Windows では張らない（running が None。返しも None）。会話の処理が動いているかを見る口（chat_proc.running）が Windows ではいつも偽を返し、席の待ち受けの印の
    生死（wakemark.alive）も印の更新の時刻でしか見ないので、動いている窓口の席を空いたと見てしまう（wakemark.vacant_watcher も Windows では None）。"""
    if running is None:
        return None
    cwd = payload.get("cwd") or os.getcwd()
    sid = payload.get("session_id")
    attrs = attrs_of(cwd)
    if not (sid and attrs.role and attrs.name and attrs.session and attrs.pid) or attrs.session == sid:
        return None
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place or not filex.same(common, place):
        return None   # 本社（代表の clone）だけ。部署の場所のほかの会話は、部署の会話を戻せば済む（unstick.seat_lost）
    inbox = deliver.inbox_of(common)
    if not os.path.isdir(inbox) or running(attrs.pid):
        return None
    held = wakemark.read_mark(inbox, place)
    if held and wakemark.alive(held):
        return None
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(attrs.config, env), gitx)
    company = tree.company_name(root, info)
    return {"cwd": cwd, "root": root, "inbox": inbox, "place": place, "names": wakenames.addresses(company, attrs, gitx.former_names(attrs)),
            "session": sid, "owner": parent(), "company": company, "desk": attrs.name, "seat": attrs.session, "vacant": True}


# 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
# terms: english-begin
VACANT_NOTE = ("(works-dispatch: this conversation runs in the head office of company `{company}`, which is the seat of the front desk "
               "`{desk}`. The seated conversation `{seat}` has ended and this conversation has not taken the seat, so asks and notices "
               "for the front desk reach no one. New ones arrived: {ids} ({queued} ask(s) wait in the queue). If this conversation serves "
               "as the front desk (the owner opened it in the front desk's window and did not say otherwise), run `{run} --desk` now; the "
               "watcher at the end of this turn then hands the queue and the notices. If it must not take the seat, do not run it; tell "
               "the owner in one line that the seat is vacant and the asks wait (`{run} --tree` lists them; an asker can move one with "
               "`--take <id> --ask <company>/<role>`). You are told once per id.)")
# terms: english-end


def _vacant_begin(got: WakePlan, hands: keys.Hands, now: Callable[[], float]) -> tuple[str, VacantState, str] | None:
    """席の空いた待ち受けの始め。張らないとき（ペインの前の会話でない・控えを書けない）は None、張るなら (印, 控えの状態, ログの道)。"""
    inbox, place = got["inbox"], got["place"]
    try:
        if talk_window(got["cwd"], hands.h, [hands.me()]) is None:
            return None
    except term.Error:
        return None
    log = os.path.join(inbox, wakenames.LOG)
    token = wakemark.new_token()
    kept = wakestate.read_vacant(inbox, place)
    mine_ = kept if kept.get("session") == got["session"] else {}
    # 初めての会話は、席の待ち受けが読んだ所から読む（席の会話が終わってからこの会話が張るまでに届いた知らせも知らせる）
    seat_pos = wakestate.read_pos(inbox, place)
    state: VacantState = {"token": token, "session": got["session"], "owner": got["owner"], "pid": os.getpid(), "since": now(),
             "pos": mine_.get("pos", wakestate.size_of(log) if seat_pos is None else seat_pos), "told": list(mine_.get("told") or [])}
    if not _vacant_save(inbox, place, state):
        return None   # 控えを書けない（ディスクが一杯など）と、同じタスク番号を何度も知らせうるので張らない
    return token, state, log


def _vacant_save(inbox: InboxDir, place: GitDir, state: VacantState) -> bool:
    """席の空いた待ち受けの控えを書く。書けなければ False。"""
    try:
        wakestate.write_vacant(inbox, place, state)
    except OSError:
        return False
    return True


def _seat_taken(got: WakePlan, attrs_of: deptattrs.Reader) -> bool:
    """席に会話が付いたか（属性の会話が替わったか）。属性を読めない回は席が替わったか分からないので False（待ち受けを続ける・知らせる側に倒す）。"""
    try:
        return attrs_of(got["cwd"]).session != got["seat"]
    except (gitx.GitError, OSError):
        return False


def _vacant_new(got: WakePlan, state: VacantState, log: str) -> tuple[list[str], int]:
    """順番待ちとログから、まだ知らせていないタスク番号を集める。返しは (新しい番号, 読む前のログの位置)。state["pos"] を進める。"""
    inbox, place = got["inbox"], got["place"]
    ids, pos = [q["id"] for q in wakequeue.queued(inbox, place) if q.get("id")], state["pos"]
    if wakestate.size_of(log) > pos:
        records, state["pos"], _ = wake.read_new(log, pos)
        ids += [i for r in records if wake.mine(r, got["names"]) and (i := r.get("id"))]
    return [i for i in dict.fromkeys(ids) if i not in state["told"]], pos


def watch_vacant(got: WakePlan, err: WakeOut, hands: keys.Hands = keys.Hands(), clock: wake.Clock = wake.Clock(), attrs_of: deptattrs.Reader = placeattrs.read) -> int:
    """席の空いた本社の、席に付いていない会話の待ち受け（vacant_plan）。終了の値（2 は会話に渡す字を err に出した）。
    この会話が herdr のペインの前に居る会話でなければ（talk_window。hands は窓を読む口の束 keys.Hands。clock は待つ間の時計と間と親の処理 wake.Clock。会話の中から起動した claude -p の試しなど）張らない。
    窓口宛ての順番待ちのタスクと、ログに足された窓口宛ての知らせ（wake.mine）のうち、この会話にまだ知らせていないタスク番号があれば、
    VACANT_NOTE で会話を再開させる（同じタスク番号は 1 度だけ。知らせたタスク番号とログを読んだ所は控え wakestate.vacant_path に会話ごとに残す）。
    タスクも知らせも渡さず、席の待ち受けの読んだ所（wakestate.pos_path）も進めない（席に付いた会話の待ち受けが、順番待ちとログから渡す）。
    抜けるのは、新しい待ち受けに替わった・人の文で止めた（pause_here）・会話の処理が落ちた・席に会話が付いた（属性の会話が替わった）とき。
    席に付いたかを unstick.seat_state で見ないのは、張った時に覚えた席の会話（got の seat）から属性が替わったかだけを、会話の一覧を
    読まずに待ちの間ずっと見るため（seat_state は外から 1 回、会話の一覧と窓の会話で比べる）。"""
    inbox, place, now = got["inbox"], got["place"], clock.now
    begun = _vacant_begin(got, hands, now)
    if begun is None:
        return 0
    token, state, log = begun
    beat = now()
    while True:
        if (wakestate.read_vacant(inbox, place) or {}).get("token") != token or clock.parent() != got["owner"]:
            return 0
        if now() - beat >= wake.BEAT:
            beat = now()
            if _seat_taken(got, attrs_of):
                return 0   # 席に会話が付いた（この会話か、ほかの会話）。付いた会話の待ち受けが渡す
        code = _vacant_tell(got, state, log, err, attrs_of)
        if code is not None:
            return code
        clock.pause(wake.POLL)


def _vacant_tell(got: WakePlan, state: VacantState, log: str, err: WakeOut, attrs_of: deptattrs.Reader) -> int | None:
    """窓口宛てにまだ知らせていないタスク番号が在れば、控えに残してから err に知らせを出して 2。待ち受けを抜けるなら 0、待ち続けるなら None。"""
    inbox, place = got["inbox"], got["place"]
    new, pos = _vacant_new(got, state, log)
    if new and _seat_taken(got, attrs_of):
        return 0   # ターンの途中に席に会話が付いた（BEAT より前）。付いた会話の待ち受けが渡す
    state["told"] += new
    if (new or state["pos"] != pos) and not _vacant_save(inbox, place, state):
        return 0   # 知らせたタスク番号を残せないと、次の待ち受けが同じタスク番号をまた知らせるので、知らせずに抜ける
    if not new:
        return None
    err.write(VACANT_NOTE.format(company=got["company"], desk=got["desk"], seat=got["seat"], ids=", ".join(new),
                                 queued=len(wakequeue.queued(inbox, place)), run=installed.RUN) + "\n")
    err.flush()
    return 2
