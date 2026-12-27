#!/usr/bin/env python3
"""--move の、前の会話を止めて移る先で起動し直す所（部署は --task と同じ道、窓口は同じペインで）と、起動し直さない形の見分け。
最初の文と、ログの why の字は movetext、待って見直す所は movehold、--if-changed の判断は moverestart、--move の入口と 1 回分の流れは move が持つ。
"""

import argparse
import functools
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
import config  # noqa: E402
from kit import filex  # noqa: E402
import gitx  # noqa: E402
import orders  # noqa: E402
import convos  # noqa: E402
import rolelaunch  # noqa: E402
import deliver_target  # noqa: E402
import movetext  # noqa: E402
import rounds  # noqa: E402
import wakenames  # noqa: E402
import wakestate  # noqa: E402
import windows  # noqa: E402
from nodes import accounts, deliver, keys, launch, provision, role, wake  # noqa: E402


# 起動し直しても残す依頼元の属性（--task が呼んだ会話で書き直す物）
KEEP = ("boss", "boss-account", "boss-session", "boss-pane", "boss-inbox")
# 前の裏の会話が止まったのを会話の一覧で見る回数（1 回ごとに ports.pause）
STOP_LOOKS = 20
NOT_NOW = wakenames.NOT_NOW   # 今は起動し直さない（ターンの途中・打ちかけの字）。待ち受けが次の区切りで試し直す
BUSY = ("working", "blocked")   # herdr が会話がターンの途中（動いている・確かめの画面で待つ）と見る状態。/exit を打たない


def blocker(ports, company, dept):
    """部署を起動し直せない訳（provision.task_blockers）か None。元の clone の worktree は herdr から読み、読めなければ空で見る
    （読めないことでは止めない）。前の会話を止める前に呼ぶ。窓口は起動し直せない訳を持たないので、herdr を読まない。"""
    if dept.get("head_office"):
        return None
    try:
        places = ports.term.worktrees(company["root"])
    except term.Error:
        places = []
    return provision.task_blockers(dept, places)


def _keep_failed(company, dept, chosen, ports):
    """早めの移しで移せなかった先 chosen を覚え、同じ先へは早めに移し直さない（区切りのたびに止めて戻すのを繰り返さない）。"""
    # 前に移せなかった先も覚えたまま足す（1 つだけ覚えると、2 つの先を交互に選び直す）。訳がアカウントに無くても覚える（accounts.kept）が、
    # 持ち主か窓口が名指し直せば外れる（move._Once.prepare）。窓の前に部署の会話でない会話が居て移せなかったとき（_foreign_front）も覚える
    provision.mark(dept["path"], company["root"], {wakenames.MOVE_KEPT: accounts.kept_with(dept["attrs"].get(wakenames.MOVE_KEPT), chosen)}, ports.git)


def _book(a, ports, company, dept, old, chosen):
    """今は起動し直せないので、後で起動し直すよう予約する。予約したことの字（訳の後ろに足す）。"""
    # ほかのアカウントへは、そのターンの終わりに待ち受けが移す（wake_handoff.move_due。名指さなければ、移す時に空いている
    # 物を選ぶ〔accounts.ANY〕）。今のアカウントを名指したなら、区切り（new の部署は次のタスクを渡す前、ほかは --rest のターンの終わり）
    # で同じアカウントのまま起動し直す
    provision.mark(dept["path"], company["root"], {wakenames.MOVE_TO: (a.account or accounts.ANY) if chosen != old else chosen}, ports.git)
    return ("。次の区切り（new の部署は次のタスクを渡す前、ほかはタスクを結果報告した後にその会話で --rest を打ったターンの終わり）で"
            "起動し直すよう印した" if chosen == old else "。そのターンの終わりに移すよう予約した") + f"（属性 company.{wakenames.MOVE_TO}）"


def relaunch(a, ports, task, cfg, company, dept, chosen, why, head, settings, notes, cwd=None, early_why=None, hold=None):
    """前の会話を止めて、アカウント chosen で起動し直し、ログに kind moved で残す。終了の値。cwd は --move を打った場所
    （その会話の外から打って、今は起動し直さないで終わったら、訳をその会話に知らせる）。early_why は区切りで早めに移す訳（ログに添える）。
    hold は起動する前に書く待ちの印（company.limit-hold）の字（None なら外す）。"""
    attrs = dept["attrs"]
    old = attrs.get("account")
    acc = {x.name: x for x in cfg.accounts}
    if head:
        rc, said = _move_desk(cfg, company, dept, acc[chosen], movetext.first_text(attrs, dept, old, chosen, why, head), ports, settings, acc.get(old), hold)
    else:
        rc, said = _move_dept(a, cfg, company, dept, acc.get(old), chosen, lambda at: movetext.first_text(at, dept, old, chosen, why, head),
                              ports, task, settings, hold)
    inbox = deliver.inbox_of(ports.git.common_dir(company["root"]))
    deliver.log(inbox, {"kind": "moved", "at": ports.now(), "name": attrs.get("name"), "path": dept["path"], "from": old,
                        "to": chosen, "why": why, "status": "done" if rc == 0 else "failed",
                        "detail": "。".join(x for x in (early_why, said) if x) or None})
    if why == movetext.EARLY and rc not in (0, NOT_NOW):
        _keep_failed(company, dept, chosen, ports)
    told = None
    if rc == NOT_NOW and not (a.if_changed or a.if_limited):
        said += _book(a, ports, company, dept, old, chosen)
        if cwd and not filex.inside(cwd, dept["path"]):
            told = _tell(inbox, company["name"], dept, old, chosen, said, ports)
    print("\n".join(notes + [f"{'窓口' if head else '部署'} {company['name']}/{attrs.get('name') or dept['branch']}: アカウント {old or '-'} → {chosen}  "
                             + ("起動し直した" if rc == 0 else "起動し直せなかった") + (f"（{said}）" if said else "")]
                     + ([told] if told else [])))
    return rc


def _tell(inbox, company_name, dept, old, chosen, said, ports):
    """今は起動し直さないで止めた訳を、起動し直そうとした会話にログの知らせで渡す（待ち受けが入力フィールドに打たずに会話へ渡すので、
    持ち主はその会話の窓で訳を見る）。待ち受けが居ないか張った跡も無ければ渡さない（--note と同じ見方）。出す行。"""
    to, heard = convos.listener(inbox, company_name, dept["attrs"].get("name"))
    if not (to and (heard or wakestate.has_history(inbox, ports.git.git_dir(dept["path"])))):
        return f"注記: {to or '名前の無い会話'} には待ち受けの跡が無いので、起動し直さなかった訳を知らせていない"
    if chosen == old:
        text = (f"知らせ（返事は要らない）: この会話を --move で同じアカウント {chosen} のまま起動し直そうとしたが、止めた（{said}）。"
                "次の区切り（new の部署は次のタスクを渡す前、ほかはタスクを結果報告した後にこの会話で dispatch.py --rest を打ったターンの"
                f"終わり）で、待ち受けが同じアカウント {chosen} のまま、会社の形の今の起動の設定で起動し直す")
    else:
        text = (f"知らせ（返事は要らない）: この会話を --move でアカウント {chosen} へ移して起動し直そうとしたが、止めた（{said}）。"
                "このターンの終わりに、待ち受けがほかのアカウントへ移し、新しい会話がタスクを続ける。"
                f"作業場の git ディレクトリ（git rev-parse --git-dir）の {wakenames.HANDOFF} に引継ぎ（完了したこと・次の手）を書いてから"
                "ターンを終えると、新しい会話がそこから続ける")
    try:
        deliver.log(inbox, wake.notice(to, None, wake.NOTE, None, text, ports.now()))
    except OSError as e:
        return f"注記: 止めた訳を {to} の会話に知らせられなかった（{e}）"
    return f"注記: 止めた訳を {to} の会話にログの知らせで渡した（持ち主はその会話の窓で見る）"


def _move_dept(a, cfg, company, dept, old_acc, chosen, text_of, ports, task, settings, hold=None):
    """部署の裏の会話を止め、--task と同じ道で移る先のアカウントの会話を起動する。(終了の値, 言葉)。text_of は属性から最初の文を作る。"""
    attrs = dept["attrs"]
    pane = next((p["pane_id"] for p in dept["panes"]), None)
    job = attrs.get("job") or attrs.get("session")
    stopped = (attrs.get("session"), job)   # 止める前の会話の id（止めた後に属性を読み直しても、止めた会話を指す）
    idle = idle_of(company, dept, attrs, ports)
    if idle and not a.if_limited and ports.now() - idle["at"] < wakestate.STOP_GRACE:
        # 裏の処理は新しい会話へ引き継げないので、会話と一緒に止める（_stop_dept_chat）。ターンの終わりから猶予の間は止めず
        # （予約になり、待ち受けが猶予の後に移す。wake_check の _move）、過ぎたら裏の処理ごと止める（終わらない裏の処理で移せなくならない）
        return NOT_NOW, (f"部署の会話は裏の処理を残してターンを終えているので、裏の処理が終わるか、ターンの終わりから "
                         f"{wakestate.STOP_GRACE // 60} 分たつまで止めない")
    failed, exited, shells = _stop_dept_chat(a, company, dept, old_acc, ports, attrs, pane, job, idle)
    if failed:
        return failed
    # 止めた後の属性で続ける。読んだ後、止めるまでの間に前の会話の待ち受けが順番待ちのタスクを渡していれば（属性のタスクと依頼元を
    # 書き替えてから会話を起動する）、渡した字は止めた会話と一緒に消えるので、そのタスクを最初の文で渡し、依頼元も今の物を残す
    try:
        attrs = ports.attrs(dept["path"]) or attrs
    except (gitx.GitError, OSError):  # noqa: S110 属性が読めなければ前に読んだ値のまま進む
        pass
    _clear_stopped_marks(company, dept, attrs, hold, ports)
    brief = os.path.join(ports.git.git_dir(dept["path"]), "move-brief.md")
    handoff, settle_handoff = movetext.handoff(os.path.dirname(brief))
    pathlib.Path(brief).write_text(text_of(attrs) + movetext.dropped_line(idle, shells) + handoff + "\n", encoding="utf-8")
    ns, tail = _move_task_args(a, company, dept, attrs, brief, chosen, ports, settings, [x.name for x in cfg.accounts], stopped)
    repo = config.repo_at(cfg, company["root"], ports.origin)
    rc = task(rounds.Round(ns, cfg, repo, ports), extra_attrs={k: attrs.get(k) for k in KEEP}, tail=tail)
    if rc == 0:
        settle_handoff()
        return 0, movetext.dropped_line(idle, shells).strip() or None   # ログの moved の行に、止めた裏の処理を残す
    back = _bring_back_chat(cfg, company, dept, attrs, old_acc, chosen, pane, job, ports, exited)
    return rc, "。".join(x for x in (back, movetext.shells_said(shells).strip()) if x)


def idle_of(company, dept, attrs, ports):
    """部署の会話が裏の処理を残してターンを終えた控え（wakestate.idle_wait）か None。読めなければ None（herdr の状態だけで見る）。"""
    try:
        return wakestate.idle_wait(deliver.inbox_of(ports.git.common_dir(company["root"])), ports.git.git_dir(dept["path"]), attrs.get("session"))
    except (gitx.GitError, OSError, TypeError):
        return None


def _stop_dept_chat(a, company, dept, old_acc, ports, attrs, pane, job, idle=None):
    """部署の裏の会話を止める（窓をシェルに戻し〔_clear_window〕、会話を止め、止まるのを待ち、残った裏の Bash を止める）。(止められなければ
    (終了の値, 言葉)・止めたら None, 窓の前の会話を /exit で終えたか, 裏の Bash を止めた結果〔ports.stop_shells。止めていなければ {}〕)。
    idle は会話が裏の処理を残してターンを終えた控え（idle_of）。"""
    kept = _not_now(a, dept, attrs, pane, ports, idle)
    if kept:
        return kept, False, {}
    cleared, exited = _clear_window(company, dept, attrs, pane, ports, idle) if pane else (None, False)
    if cleared:
        return cleared, exited, {}
    stuck, shells = _stop_job(old_acc, attrs, job, ports) if job else (None, {})
    return ((1, stuck) if stuck else None), exited, shells


def _stop_job(old_acc, attrs, job, ports):
    """裏の会話 job（短い id）を止め、止まるのを待ち、残った裏の Bash を止める。(止められない訳か None, 裏の Bash を止めた結果〔ports.stop_shells〕)。
    部署と、裏の会話を attach で映している窓口が使う。"""
    folder = old_acc.config_dir if old_acc else None
    ok, said = ports.stop_session(folder, job)
    if not ok:
        return f"前の会話 {job} を止められない（{said}）", {}
    for _ in range(STOP_LOOKS):
        try:
            items = ports.list_sessions(folder)
        except chat.Error:
            break
        if not any(chat.same_talk(s, (attrs.get("session"), job)) and s.get("state") not in ("done", "failed", "stopped") for s in items):
            break
        ports.pause()
    # 会話を止めた後に止める（先に止めると、終わった知らせで前の会話のターンが始まる）
    return None, ports.stop_shells(job)


def _not_now(a, dept, attrs, pane, ports, idle):
    """部署の窓の前を閉じる前の見直し。閉じてよければ None、ほかは (終了の値, 訳)。前の会話が部署の会話でなければ 1（_foreign_front）、
    ターンの途中か打ちかけの字が在れば NOT_NOW（予約になる）。"""
    # 窓の前の会話が部署の会話でなければ、ターンの途中かを見る前に断る（予約しない）。機械はその会話を閉じず、その会話の待ち受けも
    # 予約を拾わないので、予約すると「ターンの終わりに移す」が嘘になる（2026-12-21、my_notes の部署 ABCD で持ち主が 2 度待った）
    foreign = _foreign_front(dept, attrs, pane, ports) if pane else None
    if foreign:
        return 1, foreign
    talk = deliver_target.window(dept)
    if not talk or a.if_limited:
        return None   # 使用上限で止まった会話は、待っても動かないので移す
    # 部署の窓で持ち主と話す会話（社長室など）を、ターンの途中や打ちかけの字の上から止めない（窓口の /exit と同じ守り）
    try:
        held = _held(talk, ports, "部署", "止めない", attrs, idle)
    except term.Error as e:
        return 1, f"部署の窓 {talk} を読めない（{e}）"
    return (NOT_NOW, held) if held else None


def stop_talk(cfg, company, place, ports):
    """PR の部署（place。provision の場所の 1 件）の裏の会話を、--move と同じ手（_stop_dept_chat）で止め、属性の会話の id を消す。
    送り直し（catchups._end_old）が、新しい会話を立てる前に呼ぶ。止めたら None、止められなければ訳。前は窓に /exit を打って終えて
    いたが、attach の窓では打てず（/exit は attach だけを閉じる）、送り直しが止まった（タスク 957fdb）。"""
    attrs = ports.attrs(place["path"])
    acc = next((x for x in cfg.accounts if x.name == attrs.get("account")), None)
    try:
        panes = [x for x in ports.term.panes() if place.get("workspace") and x.get("workspace_id") == place["workspace"]]
    except term.Error as e:
        return f"部署の窓を読めない（{e}）"
    dept = {"path": place["path"], "branch": place.get("branch"), "attrs": attrs, "panes": panes}
    failed, _, shells = _stop_dept_chat(argparse.Namespace(if_limited=False), company, dept, acc, ports, attrs,
                                next((x["pane_id"] for x in panes), None), attrs.get("job") or attrs.get("session"))
    if failed:
        return failed[1]
    said = movetext.shells_said(shells).strip()
    if (shells or {}).get("left"):
        # 新しい会話を同じ作業場に立てない。シェルが終わって子だけが残ると、打ち直しは目印で見つけられないので、人が確かめる
        return said + "終わったのを確かめてから打ち直す"
    if said:
        print(f"注記: {place.get('branch') or place['path']}: {said}")
    try:
        provision.mark(place["path"], company["root"], {"session": None, "job": None}, ports.git)
    except (gitx.GitError, OSError) as e:
        return f"止めた会話の id を属性から消せない（{e}）"
    return None


def _clear_window(company, dept, attrs, pane, ports, idle=None):
    """部署の窓の前をシェルに戻す。(戻せなければ (終了の値, 言葉)・戻したら None, 前の会話を /exit で終えたか)。前が裏の会話を開いた
    attach なら閉じ（launch.to_shell）、前で部署自身の会話が裏でなく動いていれば（_own_talk）、窓口と同じく /exit を打って終える。
    後の claude stop は、裏の会話が無ければ
    止まったとみなす（chat.stop_session）。2026-12-09 に arsenal で、VM が落ちて裏の処理が消えた部署を、ほかの会話が窓に
    `claude --resume <id>` で手で開き直した後、--move が attach の画面だけを閉じに行き、4 回続けて移せなかった。idle は会話が裏の処理を
    残してターンを終えた控え（idle_of。_held が working をターンの途中と見ない）。"""
    try:
        kind, commands = launch.front_kind(pane, ports.term)
    except term.Error as e:
        return (1, f"部署の窓 {pane} を読めない（{e}）"), False
    if kind == launch.TALK and _own_talk(dept, attrs, pane, commands):
        held = _exit_held(pane, ports, "部署", attrs, idle)
        if held:
            return held, False
        sid = attrs.get("session")
        stuck = keys.exit_talk(pane, ports.term, ports.pause, lambda text: provision.mark(
            dept["path"], company["root"], {wakenames.TYPED: wakenames.typed_mark(sid, text)}, ports.git))
        return ((1, f"部署の窓 {pane} の前の会話を終えられない（{stuck}）") if stuck else None), True
    if not launch.to_shell(pane, ports.term, ports.pause):
        return (1, f"部署の窓 {pane} をシェルに戻せない（{launch.front_note(pane, ports.term)}）"), False
    return None, False


def _foreign_front(dept, attrs, pane, ports):
    """部署の窓の前で、部署の会話でない会話（_own_talk が偽）が動いていれば、移せない訳と窓で閉じる手（launch.front_note）。ほかは None。
    窓を読めなければ、読めない訳（_clear_window と同じく止める）。"""
    try:
        kind, commands = launch.front_kind(pane, ports.term)
    except term.Error as e:
        return f"部署の窓 {pane} を読めない（{e}）"
    if kind != launch.TALK or _own_talk(dept, attrs, pane, commands):
        return None
    return (f"部署の窓 {pane} の前で動く会話は、部署の会話（属性 company.session の {attrs.get('session') or '-'}）でないので、"
            f"機械は閉じない（{launch.front_note(pane, ports.term)}）")


def _own_talk(dept, attrs, pane, commands):
    """窓の前で動く会話が、部署自身の会話か（herdr がそのペインに見る会話の id か、前で動くコマンドの語〔`--resume=<id>` の形は = の後〕が、
    属性の会話の id か短い id と同じ）。字の一部が重なるだけでは見なさない。ほかの会話（持ち主が窓で開いた別の会話など）は終えない。"""
    ids = {x for x in (attrs.get("session"), attrs.get("job")) if x}
    seen = next((p.get("agent_session") for p in dept["panes"] if p.get("pane_id") == pane), None)
    words = {w.split("=")[-1] for c in commands for w in c.split()}
    return bool(ids) and (seen in ids or bool(words & ids))


def _clear_stopped_marks(company, dept, attrs, hold, ports):
    """止めた会話の印を属性から外す。"""
    # 新しい会話の待ち受けが、前の会話の id を見て待たないことの無いよう、会話の id を消してから起動する（--task が新しい id を書く）
    # 前の会話は止まったので、--if-changed の待ち受けの印も外す（新しい会話の待ち受けがすぐ渡す）。new の部署でタスクを結果報告し
    # 終えていれば、空にした印も書く（起動し直した会話は空なので、最初の文のターンの終わりに /clear を打たない）
    ask = attrs.get("ask")
    done = ask and attrs.get("delivered") == ask and attrs.get("fresh") == role.FRESH
    provision.mark(dept["path"], company["root"], {"session": None, "job": None, wakenames.RESTARTING: None, wakenames.RESTART_KEPT: None, wakenames.REST: None,
                                                   wakenames.MOVE_TO: None, wakenames.MOVE_KEPT: None, wakenames.MOVE_SKIPPED: None, wakenames.LIMIT_HOLD: hold,
                                                   **({"cleared": ask} if done else {})}, ports.git)


def _move_task_args(a, company, dept, attrs, brief, chosen, ports, settings, names=(), replaces=()):
    """--task の道へ渡す引数（Namespace）と、受けているタスクがあるときの結びの文。names は設定のアカウントの名前（依頼元のアカウントが
    その中に在るときだけ渡す。無い名前を渡すと --task の道が止める）。replaces は止めた前の会話の id（長い id と短い id）で、--task の道の
    同じ名前の会話の確かめ（deptstart.check_names）が、一覧に残る前の会話を別の会話と数えないよう渡す。id が分からなくても空の並びで渡し、
    起動し直しだと伝える（deptstart.plan_row が、同じ作業場のほかの会話で止めない）。"""
    ask = attrs.get("ask")
    pending = ask and attrs.get("delivered") != ask
    the_role, _ = orders.shape_role(company["root"], settings, attrs.get("role"), ports.git)
    # 返し方の文は、--task の道が起動するアカウントの置き場で組む（deptbrief.Brief.text）
    tail = functools.partial(deliver.tail, deliver.required_items(the_role)) if pending else None
    # 起動し直した会話の連絡の道（最初の文の報告の宛先と、出力の「連絡の道」）は、--move を打った会話でなく部署の依頼元（company.boss）。
    # 打った会話を宛先にすると、ほかの会社の窓口から移した部署が、同じ名前の別の会話へ報告を送った（2026-12-09、my_notes の部署 ABCD）
    # 名前とアカウントは両方そろったときだけ渡す（片方だけだと、もう片方を打った会話から読み、取り違える）
    boss_account = attrs.get("boss-account") if attrs.get("boss") and attrs.get("boss-account") in names else None
    ns = argparse.Namespace(**{**vars(a), "task": attrs.get("name"), "branch": dept["branch"], "brief": brief,
                               "role": attrs.get("role"), "persistent": attrs.get("lifecycle") == gitx.PERSISTENT,
                               "from_name": attrs.get("boss") if boss_account else None, "from_account": boss_account,
                               "only_account": chosen, "replaces": tuple(x for x in replaces if x), "base": None, "dry_run": False,
                               # 部署だけのモデルと effort は、属性に書いた物を --task の道が場所から読む（--move の --model の - は外す字）
                               "model": None, "effort": None})
    return ns, tail


def _bring_back_chat(cfg, company, dept, attrs, old_acc, chosen, pane, job, ports, exited=False):
    """新しい会話が立たなかったときの戻し。止めた前の会話を attach で戻し（窓の前の裏でない会話を /exit で終えていれば〔exited〕、
    窓口と同じく --resume で戻す。裏の会話は無いので attach では戻らない）、結果を言葉にする。"""
    # 新しい会話が立たなかった: 止めた前の会話を attach で戻す（裏の会話は止めても記録が残り、attach で前の続きから戻る）。
    # 新しい会話が立っていて窓につなぐ所だけ落ちたなら戻さない（同じ部署の会話を 2 つ立てない）
    try:
        risen = any(x.get("name") == attrs.get("name") and x.get("state") not in ("done", "failed", "stopped")
                    for x in ports.list_sessions(next((c.config_dir for c in cfg.accounts if c.name == chosen), None)))
    except chat.Error:
        risen = True   # 確かめられなければ戻さない
    if risen:
        back = "移る先のアカウントに同じ名前の会話が立っているか、確かめられないので戻さない"
    elif pane and exited and attrs.get("session"):
        back = launch.bring_back(pane, f"{old_acc.command if old_acc else chat.COMMAND} --resume {attrs['session']}", ports.term)
    elif pane and job:
        back = launch.bring_back(pane, chat.attach_command(old_acc.command if old_acc else None, job), ports.term)
    else:
        back = "戻す窓か会話の id が無い"
    if back is None:
        provision.mark(dept["path"], company["root"], {k: attrs.get(k) for k in ("session", "job", "account", wakenames.LAUNCHED, wakenames.BARE_START, "cleared")}, ports.git)
    how = "--resume" if exited else "attach"
    return "--task と同じ道で起動できなかった（上の出力を見る）。" + (f"前の会話を {how} で戻した" if back is None else f"前の会話も戻せなかった（{back}）")


def _move_desk(cfg, company, dept, acc, text, ports, settings, old_acc=None, hold=None):
    """窓口の会話を終え（_end_desk）、同じペインで移る先のアカウントの会話を窓口の名前（と役の起動の設定）で起動する。(終了の値, 言葉)。
    text は最初の文。"""
    attrs, root = dept["attrs"], company["root"]
    job = _desk_job(attrs, old_acc, ports)
    pane = _desk_pane(dept, attrs, ports, job)
    if pane is None:
        return 1, _no_desk_pane(job, old_acc)
    held = _exit_held(pane, ports, "窓口", attrs)
    if held:
        return held
    the_role, _ = orders.shape_role(root, settings, attrs.get("role"), ports.git)
    conf, warn = _desk_conf(root, the_role, attrs, ports)
    key = None if warn else rolelaunch.launch_key(the_role)   # 設定を書けなければ、起動した値を知らないと見る
    model, effort = rolelaunch.desk_flags(the_role)
    distrust = _desk_distrust(cfg, acc, root, ports)
    stuck, back_command, shells = _end_desk(pane, job, attrs, old_acc, (old_acc or acc).command, root, ports)
    if stuck:
        return 1, f"窓口の会話を終えられない（{stuck}）"
    # 前の会話は終わった。起動する値を書き、待ち受けと区切りの印を外す
    provision.mark(root, root, {wakenames.LAUNCHED: key, wakenames.LAUNCHING: "1",
                                wakenames.RESTARTING: None, wakenames.RESTART_KEPT: None, wakenames.REST: None, wakenames.MOVE_TO: None,
                                wakenames.MOVE_KEPT: None, wakenames.MOVE_SKIPPED: None, wakenames.LIMIT_HOLD: hold},
                   ports.git)
    handoff, settle_handoff = movetext.handoff(ports.git.git_dir(root))
    got = launch.start_named(acc.command, pane, attrs.get("name") or "窓口", text + movetext.shells_said(shells) + handoff, ports.term,
                             settings=conf, model=model, effort=effort)
    if got["status"] == "ready":
        settle_handoff()
        return 0, "。".join(x for x in (warn, distrust, movetext.shells_said(shells).strip()) if x) or None
    back = _desk_back(pane, back_command, got, root, attrs, key, ports)
    return 1, "。".join(x for x in (got["detail"] or got["status"], distrust, back) if x)


def _no_desk_pane(job, old_acc):
    """窓口の会話の居るペインが分からないときの言葉。job は窓口が裏の会話のときの短い id。"""
    if job:
        return (f"窓口の会話の居るペインが分からない（窓口は裏の会話 {job} で、それを開いた attach の画面がどのペインにも無い。"
                f"本社の窓で `{chat.attach_command(old_acc.command if old_acc else None, job)}` を打って開いてから打ち直す）")
    return ("窓口の会話の居るペインが分からない（--desk が書いた会話の処理 company.pid が前に居るペインも、会話の印が属性の会話 "
            "company.session のペインも無い。窓口の会話の中で --desk を打ち直してから打ち直す）")


def _desk_conf(root, the_role, attrs, ports):
    """窓口の役の起動の設定を書く。(設定のファイル。役に設定が無いか書けなければ None, 書けなかった訳か None)。"""
    try:
        return rolelaunch.write_desk_settings(ports.git.git_dir(root), the_role), None
    except (gitx.GitError, OSError, TypeError) as e:
        return None, f"役 {attrs.get('role')} の設定を書けなかったので、役の設定なしで起動した（{e}）"


def _desk_distrust(cfg, acc, root, ports):
    """移る先のアカウントが代表の clone をまだ信頼していなければ、部署を立てるときと同じ決まりで印を写す（確認の画面で止まらない）。
    写せない訳か None。"""
    try:
        trusted = ports.trust({"name": acc.name, "config_dir": acc.config_dir}, root, root, cfg.accounts)
    except OSError as e:
        trusted = f"書けない（{e}）"
    return None if trusted in ("inherited", "already") else f"アカウント {acc.name} に代表の clone の信頼の印を付けられない（{trusted}）"


def _desk_back(pane, back_command, got, root, attrs, key, ports):
    """新しい会話が立たなかったとき、前の会話を同じペインに戻す（窓口を消したままにしない。2026-10-17 に段取りが 22 分消えた）。戻した
    結果の言葉。got は起動の結果、key は起動を試した値（知らなければ None）。"""
    provision.mark(root, root, {wakenames.LAUNCHED: attrs.get(wakenames.LAUNCHED), wakenames.LAUNCHING: None}, ports.git)
    if got["status"] == "blocked":
        launch.close_confirm(pane, ports.term, ports.pause)
    back = launch.bring_back(pane, back_command, ports.term)
    if back is not None:
        return f"前の会話も戻せなかった（{back}）"
    if key is not None:
        # 戻した会話は前の設定のまま。同じ値で区切りのたびに起動し直しと戻しを繰り返さない（会社の形が替われば試し直す）
        provision.mark(root, root, {wakenames.RESTART_KEPT: key}, ports.git)
    return f"前の会話を {'attach' if chat.attach_view([back_command]) else '--resume'} で戻した"


def _desk_job(attrs, old_acc, ports):
    """窓口の会話が裏の会話（attach の画面で窓に映す）なら、その短い id。手前の会話か、一覧に見えなければ None。属性 company.job は、手前で
    開き直した後も前の値のまま残りうるので見ない。"""
    try:
        items = ports.list_sessions(old_acc.config_dir if old_acc else None)
    except chat.Error:
        return None
    return next((chat.attach_id(s) for s in items if s.get("kind") == "background" and attrs.get("session") == s.get("sessionId")), None)


def _end_desk(pane, job, attrs, old_acc, command, root, ports):
    """窓口の会話を終えて、窓をシェルに戻す。(終えられない訳か None, 前の会話へ戻るコマンド, 裏の Bash を止めた結果)。窓が裏の会話 job を開いた
    attach の画面なら、部署と同じく画面を閉じて会話を止める（/exit は attach だけを閉じ、会話が残る）。ほかは /exit を打つ。
    old_acc は前の会話のアカウント（分からなければ None。_desk_job が job を見つけた置き場で止める）、command は手前の会話へ --resume で戻るときの起動のコマンド。"""
    sid = attrs.get("session")
    try:
        attached = bool(job) and windows.holds_talk(ports.term.front_processes(pane), (), {job})
    except term.Error as e:
        return f"窓 {pane} を読めない（{e}）", None, {}
    if not attached:
        stuck = keys.exit_talk(pane, ports.term, ports.pause, lambda text: provision.mark(
            root, root, {wakenames.TYPED: wakenames.typed_mark(sid, text)}, ports.git))
        return stuck, f"{command} --resume {sid}", {}
    back_command = chat.attach_command(old_acc.command if old_acc else None, job)
    if not launch.to_shell(pane, ports.term, ports.pause):
        return f"窓 {pane} をシェルに戻せない（{launch.front_note(pane, ports.term)}）", back_command, {}
    stuck, shells = _stop_job(old_acc, attrs, job, ports)
    if stuck:
        launch.bring_back(pane, back_command, ports.term)   # 会話は生きているので、閉じた画面だけを戻す
    return stuck, back_command, shells


def _desk_pane(dept, attrs, ports, job=None):
    """窓口の会話の居るペイン。--desk が書いた会話の処理（company.pid）か、その裏の会話 job を開いた attach（窓の前に居るのは attach の処理で、
    company.pid の処理は裏に居る）が前に居るペイン（windows.holds_talk）を先に見て、無ければ herdr の
    会話の印（agent_session）が属性の会話の id（company.session）のペイン。印は、そのペインで前に動いた会話の id のまま残ることがある
    （2026-12-09 に my_notes の窓口で、VM が落ちた後に素の claude で起動して中で前の会話を戻した窓の印が、落ちる前の会話の id のまま
    残り、--move が窓を見つけられなかった）ので、窓口が裏の会話なら印では探さない（印の残る窓で動くほかの会話に /exit を打たない）。
    前のプロセスを読めないペインは飛ばす。"""
    pid = str(attrs.get("pid") or "")
    if pid.isdigit() or job:
        for p in dept["panes"]:
            try:
                if windows.holds_talk(ports.term.front_processes(p["pane_id"]), {int(pid)} if pid.isdigit() else (), {job} if job else ()):
                    return p["pane_id"]
            except term.Error:  # noqa: S112 前のプロセスを読めないペインは飛ばし、ほかのペインと会話の印で探す
                continue
    sid = None if job else attrs.get("session")
    return next((p["pane_id"] for p in dept["panes"] if sid and p.get("agent_session") == sid), None)


def _exit_held(pane, ports, who, attrs, idle=None):
    """窓の前の会話に /exit を打つ前の見直し。打ってよければ None、ほかは (終了の値, 訳)。今は打たない（_held。ターンの途中か人の打ちかけの字）
    なら NOT_NOW、窓を読めなければ 1。機械が打って入力フィールドに残ったコマンド（wakenames.own_typed）は Ctrl+U で消してから見直す
    （後ろに /exit を続けて打たない）。idle は部署の会話が裏の処理を残してターンを終えた控え（_held。窓口は渡さない）。"""
    try:
        held = _held(pane, ports, who, f"{chat.EXIT} を打たない", attrs, idle)
        box = None if held else chat.typed(ports.term.read(pane, 40, ansi=True))
        if wakenames.own_typed(box, attrs):
            box = keys.wipe_box(pane, ports.term, ports.pause)
        if box:   # 読み直す間に人が打ち足したか、消えなかった
            held = f"{who}の窓 {pane} の入力フィールドに字（「{box[:20]}」）が在るので{chat.EXIT} を打たない（持ち主が打ちかけの字を消さない）"
    except term.Error as e:
        return 1, f"{who}の窓 {pane} を読めない（{e}）"
    return (NOT_NOW, held) if held else None


def _held(pane, ports, who, act, attrs, idle=None):
    """窓の会話がターンの途中（herdr の状態が working か blocked）か、入力フィールドに人の打ちかけの字（薄字の候補と、機械が打って
    送られずに残ったコマンド〔wakenames.own_typed。attrs は部署か窓口の属性〕は数えない）が在れば、今は止めない訳。ほかは None。
    窓を読めなければ term.Error。idle は、会話が裏の処理を残してターンを終えた控え（wakestate.idle_wait）。herdr は裏の処理が動く間、
    ターンを終えた会話も working と出すので、控えが在れば working をターンの途中と見ない（2026-12-11 の my_notes の部署 ABC は、2026-12-09 から動く
    裏のサブエージェント 5 本を残してターンを終えたまま working と出て、--move の予約がいつまでも移らなかった）。"""
    status = (ports.term.agent(pane) or {}).get("agent_status")
    if status in BUSY and not (status == "working" and idle):
        return f"{who}の会話がターンの途中（{status}）なので{act}"
    box = chat.typed(ports.term.read(pane, 40, ansi=True))
    if box and not wakenames.own_typed(box, attrs):
        return f"{who}の窓 {pane} の入力フィールドに字（「{box[:20]}」）が在るので{act}（持ち主が打ちかけの字を消さない）"
    return None
