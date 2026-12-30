#!/usr/bin/env python3
"""--move の、移る先で新しい会話を起動する所（部署は --task と同じ道、窓口は同じペインで）と、起動し直した結果の残し方（ログ・予約・知らせ）。
前の会話の終え方と戻し方は movestop、最初の文とログの why の字は movetext が持つ。起動し直すかと移る先は、呼ぶ側（move と、--if-changed の
moverestart）が決めて Order で渡す。

- 部署: --task と同じ道（deptstart._task）で同じ名前・ブランチ・役の会話を、移る先のアカウントで起動する。依頼元の属性（company.boss など）は
  そのまま残す。
- 本社の窓口: 同じペインで `<移る先のコマンド> --name <窓口の名前> [--model …] [--effort …] [--settings <役の設定のファイル>] <最初の文>` を
  打つ。窓口の役に起動の設定（会社の形の [roles.settings]）が有れば、代表の clone の .git の場所に書いて --settings で渡す（--task が部署に
  渡すのと同じ設定。部署だけの鍵は重ねない）。model・effort は役の値（effort の inherit は旗を付けない）。起動した値は属性 company.launched に
  書き、company.launching を付ける（起きた会話の --desk が launching を外し、launched を残す）。起きた会話は窓口の席に座り（前の会話が
  終わっていて、名前が窓口の名前なので、会話の始まりのフックが役の本文を足す）、最初の文のとおり --desk を打って属性を自分に付け替える。
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
import config  # noqa: E402
from kit import filex  # noqa: E402
import deptattrs  # noqa: E402
import gitx  # noqa: E402
import convos  # noqa: E402
import rolelaunch  # noqa: E402
import movestop  # noqa: E402
import movetext  # noqa: E402
import rounds  # noqa: E402
import shaperole  # noqa: E402
import wakenames  # noqa: E402
import wakestate  # noqa: E402
from nodes import accounts, deliver, launch, provision, role, wake  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from asktypes import StartDept
    from collections.abc import Sequence
    from companytypes import Department
    from depttypes import LaunchStatus, PaneResult
    from movetypes import MovedCompany
    from roster import Survey
    from wiring import Ports


# 起動し直しても残す依頼元の属性（--task が呼んだ会話で書き直す物）
KEEP = ("boss", "boss-account", "boss-session", "boss-pane", "boss-inbox")
NOT_NOW = wakenames.NOT_NOW   # 今は起動し直さない（ターンの途中・打ちかけの字）。待ち受けが次の区切りで試し直す


@dataclasses.dataclass(frozen=True)
class Command:
    """打たれた --move 1 回: 引数（a）・外への口（ports）・打った場所（cwd。その会話の外から打って、今は起動し直さないで終わったら、訳を
    その会話に知らせる）・部署を立てる道（task。deptstart._task）。どれも打った時に決まり、見直しの間は替わらない。"""
    a: argparse.Namespace
    ports: Ports
    cwd: str
    task: StartDept


@dataclasses.dataclass(frozen=True)
class Order:
    """決めた移し: 移る先のアカウント（chosen。今のアカウントなら同じアカウントのまま起動し直す）・訳（why。ログの why）・区切りで早めに移す
    訳（early_why。ログに添える）・起動する前に書く待ちの印（hold。company.limit-hold の字。None なら外す）。"""
    chosen: str
    why: str
    early_why: str | None = None
    hold: str | None = None


def blocker(ports: Ports, company: MovedCompany, dept: Department) -> str | None:
    """部署を起動し直せない訳（provision.task_blockers）か None。元の clone の worktree は herdr から読み、読めなければ空で見る
    （読めないことでは止めない）。前の会話を止める前に呼ぶ。窓口は起動し直せない訳を持たないので、herdr を読まない。"""
    if dept.get("head_office"):
        return None
    try:
        places = ports.term.worktrees(company["root"])
    except term.Error:
        places = []
    return provision.task_blockers(dept.get("branch"), places)


def _book(command: Command, target: movestop.Target, chosen: str) -> str:
    """今は起動し直せないので、後で起動し直すよう予約する。予約したことの字（訳の後ろに足す）。"""
    # ほかのアカウントへは、そのターンの終わりに待ち受けが移す（wake_handoff.move_due。名指さなければ、移す時に空いている
    # 物を選ぶ〔accounts.ANY〕）。今のアカウントを名指したなら、区切り（new の部署は次のタスクを渡す前、ほかは --rest のターンの終わり）
    # で同じアカウントのまま起動し直す
    # 前の予約で残した訳の控えは外す（新しい予約が同じ訳で移せなくても、ログと会話に出す。wake_check の _move）
    target.mark({wakenames.MOVE_TO: (command.a.account or accounts.ANY) if chosen != target.old else chosen,
                 wakenames.MOVE_FAILED: None, wakenames.MOVE_SKIPPED: None, wakenames.MOVE_TOLD: None}, command.ports)
    return ("。次の区切り（new の部署は次のタスクを渡す前、ほかはタスクを結果報告した後にその会話で --rest を打ったターンの終わり）で"
            "起動し直すよう印した" if chosen == target.old else "。そのターンの終わりに移すよう予約した。裏の処理が残っていれば、それが終わ" +
            ("ったターンの終わりに移る" if target.head else f"るか {wakestate.STOP_GRACE // 60} 分たってから移る")) + f"（属性 company.{wakenames.MOVE_TO}）"


def relaunch(command: Command, survey: Survey, target: movestop.Target, order: Order) -> int:
    """前の会話を止めて、order のアカウントで起動し直し、ログに kind moved で残す（_log_moved）。終了の値。"""
    a, ports, old, chosen = command.a, command.ports, target.old, order.chosen
    rc, said = (_move_desk if target.head else _move_dept)(command, survey, target, order)
    inbox = target.inbox(ports)
    _log_moved(command, target, order, rc, "。".join(x for x in (order.early_why, said) if x) or None)
    if order.why == movetext.EARLY and rc not in (0, NOT_NOW):
        # 移せなかった先を覚え、同じ先へは早めに移し直さない（区切りのたびに止めて戻すのを繰り返さない）。前に移せなかった先も覚えたまま足す
        # （1 つだけ覚えると、2 つの先を交互に選び直す）。訳がアカウントに無くても覚える（accounts.kept）が、持ち主か窓口が名指し直せば外れる
        # （move._Once.prepare）。窓の前に部署の会話でない会話が居て移せなかったとき（movestop）も覚える
        target.mark({wakenames.MOVE_KEPT: accounts.kept_with(target.attrs.move_kept, chosen)}, ports)
    told = _tell_undone(inbox, target, said, ports) if a.if_changed and rc not in (0, NOT_NOW) else None
    if rc == NOT_NOW and not (a.if_changed or a.if_limited):
        said = (said or "") + _book(command, target, chosen)
        if command.cwd and not filex.inside(command.cwd, target.dept["path"]):
            told = _tell(inbox, target, chosen, said, ports)
    print("\n".join(survey.notes + [f"{target.kind} {target.where}: アカウント {old or '-'} → {chosen}  "
                                    + ("起動し直した" if rc == 0 else "起動し直せなかった") + (f"（{said}）" if said else "")]
                     + ([told] if told else [])))
    return rc


def _log_moved(command: Command, target: movestop.Target, order: Order, rc: int, detail: str | None) -> None:
    """起動し直した・起動し直せなかったことを、ログに kind moved で残す。待ち受けの --if-changed が今は起動し直さない（NOT_NOW）で終わった
    ときは、同じ訳を 1 度だけ残す。待ち受けは予約の在る間、ターンの終わりごと（渡せる時を待つ間は数秒ごと）に試し直すので、訳が替わらない間は残した行が今の形を言い続けている
    （2026-12-23 に my_notes で同じ行が 1,515 行並んだ。タスク d87ac6）。残した訳は属性 company.move-failed に書く。移さないと決めた訳
    （company.move-skipped）と分けるのは、あちらは移すかの判断が回ごとに外し・書き替えるため。受けているタスクが替われば同じ訳でもまた残す。
    人が打った --move は、打った回ごとに残す。"""
    attrs, old, ports = target.attrs, target.old, command.ports
    retried = command.a.if_changed and rc == NOT_NOW
    seen = f"{old}/{order.chosen}/{attrs.ask}/{detail}"
    if retried and attrs.move_failed == seen:
        return
    deliver.log(target.inbox(ports), {"kind": "moved", "at": ports.now(), "name": attrs.name, "path": target.dept["path"], "from": old,
                                      "to": order.chosen, "why": order.why, "status": "done" if rc == 0 else "failed", "detail": detail})
    if retried:
        target.mark({wakenames.MOVE_FAILED: seen}, ports)


def _tell(inbox: InboxDir, target: movestop.Target, chosen: str, said: str, ports: Ports) -> str:
    """今は起動し直さないで止めた訳を、起動し直そうとした会話にログの知らせで渡す（待ち受けが入力フィールドに打たずに会話へ渡すので、
    持ち主はその会話の窓で訳を見る）。待ち受けが居ないか張った跡も無ければ渡さない（--note と同じ見方）。出す行。"""
    if chosen == target.old:
        text = (f"知らせ（返事は要らない）: この会話を --move で同じアカウント {chosen} のまま起動し直そうとしたが、止めた（{said}）。"
                "次の区切り（new の部署は次のタスクを渡す前、ほかはタスクを結果報告した後にこの会話で dispatch.py --rest を打ったターンの"
                f"終わり）で、待ち受けが同じアカウント {chosen} のまま、会社の形の今の起動の設定で起動し直す")
    else:
        text = (f"知らせ（返事は要らない）: この会話を --move でアカウント {chosen} へ移して起動し直そうとしたが、止めた（{said}）。"
                "このターンの終わりに、待ち受けがほかのアカウントへ移し、新しい会話がタスクを続ける。"
                f"作業場の git ディレクトリ（git rev-parse --git-dir）の {wakenames.HANDOFF} に引継ぎ（完了したこと・次の手）を書いてから"
                "ターンを終えると、新しい会話がそこから続ける")
    return _notify(inbox, target, text, ports)


def _tell_undone(inbox: InboxDir, target: movestop.Target, said: str | None, ports: Ports) -> str | None:
    """予約した移しで、前の会話を終えた後に新しい会話を起動できなかったなら（予約の印はもう外れている）、訳を戻した会話にログの知らせで渡す。出す行。
    前の会話を終える前に止まった回は、待ち受けがログの moved の行から知らせる（wake_check の _move）ので、None。"""
    if target.attrs.move_to in (None, target.old):
        return None
    try:
        now = ports.attrs(target.dept["path"])
    except (gitx.GitError, OSError) as e:
        return f"注記: 部署の属性を読めないので、移せなかった訳を会話に知らせていない（{e}）"
    return None if now and now.move_to else _notify(inbox, target, movetext.unmoved_text(said or "上の出力を見る", False), ports)


def _notify(inbox: InboxDir, target: movestop.Target, text: str, ports: Ports) -> str:
    """起動し直せなかった訳の知らせ text を、target の会話宛てにログに置く。待ち受けの居る会話か、張った跡の在る会話にだけ置く。出す行。"""
    to, heard = convos.listener(inbox, target.company["name"], target.attrs.name)
    place = ports.git.git_dir(target.dept["path"])
    if not (to and (heard or place and wakestate.has_history(inbox, place))):
        return f"注記: {to or '名前の無い会話'} には待ち受けの跡が無いので、起動し直さなかった訳を知らせていない"
    try:
        deliver.log(inbox, wake.notice(to, wake.NOTE, wake.Letter(None, None, text), ports.now()))
    except OSError as e:
        return f"注記: 止めた訳を {to} の会話に知らせられなかった（{e}）"
    return f"注記: 止めた訳を {to} の会話にログの知らせで渡した（持ち主はその会話の窓で見る）"


def _account(cfg: config.Config, name: str | None) -> config.Account | None:
    """設定のアカウント（config.Account）。無ければ None。"""
    return next((x for x in cfg.accounts if x.name == name), None)


def _config(survey: Survey) -> config.Config:
    """読めた設定。設定を読めない回は、呼ぶ側（move._Once.check_values・moverestart._restart_refused）が先に止める。"""
    assert survey.cfg is not None
    return survey.cfg


def _move_dept(command: Command, survey: Survey, target: movestop.Target, order: Order) -> tuple[int, str | None]:
    """部署の裏の会話を止め、--task と同じ道で移る先のアカウントの会話を起動する。(終了の値, 言葉)。"""
    ports, cfg, attrs = command.ports, _config(survey), target.attrs
    talk = movestop.DeptTalk(target, _account(cfg, target.old), ports)
    idle = talk.idle()
    ended = talk.stop(command.a.if_limited, idle)
    if ended.refused:
        return ended.refused
    # 止めた後の属性で続ける。読んだ後、止めるまでの間に前の会話の待ち受けが順番待ちのタスクを渡していれば（属性のタスクと依頼元を
    # 書き替えてから会話を起動する）、渡した字は止めた会話と一緒に消えるので、そのタスクを最初の文で渡し、依頼元も今の物を残す
    try:
        attrs = ports.attrs(target.dept["path"]) or attrs
    except (gitx.GitError, OSError):  # noqa: S110 属性が読めなければ前に読んだ値のまま進む
        pass
    target.mark(_stopped_marks(attrs, order.hold), ports)
    folder = ports.git.git_dir(target.dept["path"])
    assert folder is not None   # 上で属性（git の設定）を書けた作業場なので、git の場所が在る
    brief = os.path.join(folder, "move-brief.md")
    handoff, settle_handoff = movetext.handoff(folder)
    dropped = movetext.dropped_line(idle, ended.shells)
    pathlib.Path(brief).write_text(movetext.first_text(attrs, target.dept, target.old, order.chosen, order.why) + dropped + handoff + "\n",
                                   encoding="utf-8")
    # 受けていてまだ結果報告していないタスクが在れば、最初の文を返し方（deliver.tail）で結ぶ。返し方の文は、--task の道が起動するアカウントの
    # 置き場で組む（deptbrief.Brief.text）
    the_role, _ = shaperole.shape_role(target.root, survey.settings, attrs.role or "", ports.git)
    tail = functools.partial(deliver.tail, deliver.required_items(the_role)) if attrs.ask and attrs.delivered != attrs.ask else None
    # replaces は止めた前の会話の id（長い id と短い id）で、--task の道の同じ名前の会話の確かめ（deptstart.check_names）が、一覧に残る前の
    # 会話を別の会話と数えないよう渡す。id が分からなくても空の並びで渡し、起動し直しだと伝える（deptstart.plan_row が、同じ作業場のほかの
    # 会話で止めない）。止める前の属性から取る（止めた後に属性を読み直しても、止めた会話を指す）
    ns = argparse.Namespace(**{**vars(command.a), **_task_values(attrs, [x.name for x in cfg.accounts]),
                               "branch": target.dept["branch"], "brief": brief, "only_account": order.chosen,
                               "replaces": tuple(x for x in (target.attrs.session, talk.job) if x)})
    repo = config.repo_at(cfg, target.root, ports.origin)
    rc = command.task(rounds.Round(ns, cfg, repo, ports), extra_attrs={k: attrs.value(k) for k in KEEP}, tail=tail)
    if rc == 0:
        settle_handoff()
        return 0, dropped.strip() or None   # ログの moved の行に、止めた裏の処理を残す
    back = _dept_back(talk, ended.exited, attrs, _account(cfg, order.chosen))
    return rc, "。".join(x for x in (back, movetext.shells_said(ended.shells).strip()) if x)


def _stopped_marks(attrs: deptattrs.Attrs, hold: str | None) -> dict[str, str | None]:
    """部署の会話を止めた後に、属性から外す印（None）と書く印。attrs は止めた後の属性、hold は待ちの印の字。"""
    # 新しい会話の待ち受けが、前の会話の id を見て待たないことの無いよう、会話の id を消してから起動する（--task が新しい id を書く）
    # 前の会話は止まったので、--if-changed の待ち受けの印も外す（新しい会話の待ち受けがすぐ渡す）。new の部署でタスクを結果報告し
    # 終えていれば、空にした印も書く（起動し直した会話は空なので、最初の文のターンの終わりに /clear を打たない）
    ask = attrs.ask
    done = ask and attrs.delivered == ask and attrs.fresh == role.FRESH
    return {"session": None, "job": None, wakenames.RESTARTING: None, wakenames.RESTART_KEPT: None, wakenames.REST: None,
            wakenames.MOVE_TO: None, wakenames.MOVE_KEPT: None, wakenames.MOVE_SKIPPED: None, wakenames.MOVE_FAILED: None, wakenames.MOVE_TOLD: None,
            wakenames.LIMIT_HOLD: hold,
            **({"cleared": ask} if done else {})}


def _task_values(attrs: deptattrs.Attrs, names: Sequence[str]) -> dict[str, object]:
    """--task の道へ渡す引数のうち、部署の属性から決まる物（と、起動し直しでは渡さない物）。names は設定のアカウントの名前（依頼元の
    アカウントがその中に在るときだけ渡す。設定に無いアカウントでは、同じアカウントの会話かを見分けられない）。"""
    # 起動し直した会話の連絡の道（最初の文の報告の宛先と、出力の「連絡の道」）は、--move を打った会話でなく部署の依頼元（company.boss）。
    # 打った会話を宛先にすると、ほかの会社の窓口から移した部署が、同じ名前の別の会話へ報告を送った（2026-12-09、my_notes の部署 ABCD）
    # 名前とアカウントは両方そろったときだけ渡す（片方だけだと、もう片方を打った会話から読み、取り違える）
    boss_account = attrs.boss_account if attrs.boss and attrs.boss_account in names else None
    return {"task": attrs.name, "role": attrs.role, "persistent": attrs.lifecycle == gitx.PERSISTENT,
            "from_name": attrs.boss if boss_account else None, "from_account": boss_account, "base": None, "dry_run": False,
            # 部署だけのモデルと effort は、属性に書いた物を --task の道が場所から読む（--move の --model の - は外す字）
            "model": None, "effort": None}


def _risen(name: str | None, account: config.Account | None, ports: Ports) -> bool:
    """移る先のアカウント account に、名前 name の新しい会話が立っているか。確かめられなければ真（前の会話を戻さない側に倒す）。"""
    try:
        return any(x.get("name") == name and not chat.finished(x)
                   for x in ports.list_sessions(account.config_dir if account else None))
    except chat.Error:
        return True


def _dept_back(talk: movestop.DeptTalk, exited: bool, attrs: deptattrs.Attrs, account: config.Account | None) -> str:
    """部署の新しい会話が立たなかったときの戻し。止めた前の会話 talk を戻し（DeptTalk.bring_back）、結果を言葉にする。account は移る先。"""
    # 新しい会話が立っていて窓につなぐ所だけ落ちたなら戻さない（同じ部署の会話を 2 つ立てない）
    if _risen(attrs.name, account, talk.ports):
        back: str | None = "移る先のアカウントに同じ名前の会話が立っているか、確かめられないので戻さない"
    else:
        back = talk.bring_back(exited, attrs)
    if back is None:
        talk.target.mark({k: attrs.value(k) for k in ("session", "job", "account", wakenames.LAUNCHED, wakenames.BARE_START, "cleared")}, talk.ports)
    how = "--resume" if exited else "attach"
    return "--task と同じ道で起動できなかった（上の出力を見る）。" + (f"前の会話を {how} で戻した" if back is None else f"前の会話も戻せなかった（{back}）")


def _move_desk(command: Command, survey: Survey, target: movestop.Target, order: Order) -> tuple[int, str | None]:
    """窓口の会話を終え（DeskTalk.end）、同じペインで移る先のアカウントの会話を窓口の名前（と役の起動の設定）で起動する。(終了の値, 言葉)。"""
    attrs, root, ports, cfg = target.attrs, target.root, command.ports, _config(survey)
    acc = _account(cfg, order.chosen)
    assert acc is not None   # 設定のアカウントから選んだ物
    talk = movestop.find_desk(target, _account(cfg, target.old), ports)
    folder = ports.git.git_dir(root)
    lost = talk.cannot_end() or (None if folder else f"代表の clone {root} の git ディレクトリを読めないので、窓口の会話を終えない（引継ぎを渡せない）")
    if lost:
        return 1, lost
    assert folder is not None and talk.pane is not None   # どちらも無ければ、上の lost で止めた
    held = talk.exit_held()
    if held:
        return held
    ready = _desk_ready(command, survey, target, acc, folder)
    ended = talk.end()
    if ended.refused:
        return ended.refused
    # 前の会話は終わった。起動する値を書き、待ち受けと区切りの印を外す
    target.mark({wakenames.LAUNCHED: ready.key, wakenames.LAUNCHING: "1",
                 wakenames.RESTARTING: None, wakenames.RESTART_KEPT: None, wakenames.REST: None, wakenames.MOVE_TO: None,
                 wakenames.MOVE_KEPT: None, wakenames.MOVE_SKIPPED: None, wakenames.MOVE_FAILED: None, wakenames.MOVE_TOLD: None,
                 wakenames.LIMIT_HOLD: order.hold}, ports)
    handoff, settle_handoff = movetext.handoff(folder)
    text = movetext.first_text(attrs, target.dept, target.old, order.chosen, order.why) + movetext.shells_said(ended.shells) + handoff
    told = launch.Talk(attrs.name or "窓口", ready.conf, text, model=ready.model, effort=ready.effort)
    got = launch.start_named(acc.command, talk.pane, told, ports.term)
    if got["status"] == "ready":
        settle_handoff()
        return 0, "。".join(x for x in (ready.warn, ready.distrust, movetext.shells_said(ended.shells).strip()) if x) or None
    back = _desk_back(talk, talk.way_back(ended.exited, talk.target.attrs.session, acc.command), got, ready.key)
    return 1, "。".join(x for x in (got["detail"] or got["status"], ready.distrust, back) if x)


@dataclasses.dataclass(frozen=True)
class _DeskReady:
    """窓口の新しい会話を起動する値。conf は役の設定のファイル、key は起動する設定の字（書けなければ、起動した値を知らないと見て None）、
    warn と distrust は、設定と信頼の印を書けなかった訳。"""
    conf: str | None
    key: str | None
    model: str | None
    effort: str | None
    warn: str | None
    distrust: str | None


def _desk_ready(command: Command, survey: Survey, target: movestop.Target, acc: config.Account, folder: str) -> _DeskReady:
    """前の会話を終える前にする用意。窓口の役の設定を代表の clone の git ディレクトリ folder に書き、移る先のアカウント acc に信頼の印を写す。"""
    ports, root, role_name = command.ports, target.root, target.attrs.role
    the_role, _ = shaperole.shape_role(root, survey.settings, role_name or "", ports.git)
    conf = warn = None
    try:
        conf = rolelaunch.write_desk_settings(folder, the_role)
    except (gitx.GitError, OSError, TypeError) as e:
        warn = f"役 {role_name} の設定を書けなかったので、役の設定なしで起動した（{e}）"
    key = None if warn else rolelaunch.launch_key(the_role)
    model, effort = rolelaunch.desk_flags(the_role)
    untrusted = rolelaunch.distrust(ports, {"config_dir": acc.config_dir}, root, root, _config(survey).accounts)
    distrust = untrusted and f"アカウント {acc.name} に代表の clone の信頼の印を付けられない（{untrusted}）"
    return _DeskReady(conf, key, model, effort, warn, distrust)


def _desk_back(talk: movestop.DeskTalk, back_command: str, got: PaneResult[LaunchStatus], key: str | None) -> str:
    """新しい会話が立たなかったとき、前の会話 talk を同じペインに戻す（窓口を消したままにしない。2026-10-17 に段取りが 22 分消えた）。戻した
    結果の言葉。back_command は前の会話へ戻るコマンド（way_back）、got は起動の結果、key は起動を試した値（知らなければ None）。"""
    target, ports = talk.target, talk.ports
    assert talk.pane is not None   # この会話を起動したペイン（_move_desk）
    target.mark({wakenames.LAUNCHED: target.attrs.launched, wakenames.LAUNCHING: None}, ports)
    if got["status"] == "blocked":
        launch.close_confirm(talk.pane, ports.term, ports.pause)
    back = launch.bring_back(talk.pane, back_command, ports.term)
    if back is not None:
        return f"前の会話も戻せなかった（{back}）"
    if key is not None:
        # 戻した会話は前の設定のまま。同じ値で区切りのたびに起動し直しと戻しを繰り返さない（会社の形が替われば試し直す）
        target.mark({wakenames.RESTART_KEPT: key}, ports)
    return f"前の会話を {'attach' if chat.attach_view([back_command]) else '--resume'} で戻した"
