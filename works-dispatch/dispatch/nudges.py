"""止まって見える部署への催促（入口の dispatch.py --nudge）。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import os

import convos
import endings
import gitx
import orders
import roster
import unstick
import deliver_target
import wakemark
import wakequeue
from nodes import deliver, wake
from ports import chat, chat_talk, term


def nudge(a, ports, cwd):
    """--nudge <部署>。順番待ちが渡らずに止まった部署を動かす（wake_stuck）。--ask が止まった部署に積むときは同じことを自分でする
    ので、これはタスクを足さずに動かす口（段取りが --tree の「止まっている」を見て打つ）。順番待ちが止まっていなくても、窓に会話が居ない
    部署は戻し（nudge_away）、受けたタスクを結果報告しないまま手の空いた部署には結果報告を促す（nudge_idle）。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = roster.survey(a.config, ports)
        target = deliver_target.find_target(companies, gitx.root_of(common) if common else None, a.nudge, None, orders.current_role(settings, ports.git))
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver_target.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    company, dept = target["company"], target["department"]
    where = f"{company['name']}/{(dept or {}).get('attrs', {}).get('name') or a.nudge}"
    dest_common = ports.git.common_dir(company["root"])
    place_dir = ports.git.git_dir(dept["path"]) if dept else None
    if not (dest_common and place_dir):
        print("\n".join(notes + [f"止めた: 「{a.nudge}」という立っている部署が無い"]))
        return 2
    dest_inbox = deliver.inbox_of(dest_common)
    why = unstick.stuck_why(dest_inbox, place_dir, dept)
    if not why:
        n = len(wakequeue.queued(dest_inbox, place_dir))
        # 窓に会話が居なければ、順番待ちの有無によらず、--tree の「会話が居ない」（treelines.away_note）と同じ見分けで戻す。以前は順番待ちが
        # 在ると「止まっていない」で何もせず、--tree は「--nudge で戻して結果報告を促す」と出していた（2026-11-03、my_notes の業務改革。タスク番号 481ed4）
        to = convos.listener(dest_inbox, company["name"], dept["attrs"].get("name"))[0]
        if convos.talk_away(dept, ports):
            return nudge_away(a, dept, where, dest_inbox, accounts_, ports, sessions_, company["root"], notes, to)
        if wake.pending(dept["attrs"]) and not dept.get("head_office"):
            # 窓に会話が居て、受けたタスクを結果報告していない部署。以前は順番待ちが空だと「止まっていない」で何もせず、--tree が「止まっている」
            # （会話の一覧の state が blocked）と出す部署を動かす口が --say しか無かった（2026-11-21、my_notes。タスク番号 ba1e73）
            return nudge_idle(a, dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, company["root"], notes, to)
        print("\n".join(notes + [f"{where} の順番待ち（{n} 件）は止まっていない（" + ("待ち受けが渡す）" if n else "順番待ちが空）")]))
        return 0
    if a.dry_run:
        try:
            pane = convos.live_window(dept, ports)
            lost = unstick.seat_lost(dept, pane) or unstick.vacant_desk(dept, pane, dest_inbox, place_dir)
        except term.Error:
            lost = None
        print("\n".join(notes + [f"{where} の順番待ちが止まっている（{why}）。" + (
            f"--nudge では動かせない: {lost}" if lost else
            "窓に会話が居なければ attach で戻し、居れば窓に字を打たずに裏の会話を止めて attach で起動し直す")]))
        return 0
    moved = []
    print("\n".join(notes + unstick.wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, company["root"], moved)))
    return 0 if moved else 1


def asked_note(dept, accounts_, ports):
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


def nudge_idle(a, dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source, notes, to):
    """--nudge の、止まっていない（stuck_why が None）のに、窓に会話が居て受けたタスクを結果報告していない部署（本社の窓口を除く）。回答待ち
    （--wait）のタスクと、ターンの途中の会話は促さない。ほかは、nudge_away と同じ結果報告を促す 1 行（nudge_line）をログの知らせで置く。
    その場所の待ち受けが動いていれば（wakemark.watching）それが渡し、居なければ裏の会話を窓に字を打たずに起動し直す（restart_quiet。
    戻った会話の始まりの待ち受けが渡す）。会話が人の返事を待って止まっていれば、その問いも出す（asked_note）。ログに kind nudged で
    残す。終了の値を返す（部署の名前が無いか、裏の会話を起動し直さなければ 1）。タスク番号 ba1e73。"""
    held = wake.pending(dept["attrs"])
    if dept["attrs"].get(endings.WAITING) == held:
        print("\n".join(notes + [f"{where} の番号 {held} は回答待ち（{dept['attrs'].get(endings.WAITING_WHY) or '-'}）なので、結果報告を促さない"]))
        return 0
    busy = convos.busy_check(dept, accounts_, ports)
    if busy():
        print("\n".join(notes + [f"{where} の会話は" + ("確かめの画面で人の答えを待っている（部署の窓で答える）" if busy.waiting else "ターンの途中")
                                 + f"なので、タスク番号 {held} の結果報告を促さない（ターンの終わりに待ち受けが張られる）"]))
        return 0
    if not to:   # 部署の名前（company.name）が無い: 待ち受けの宛先が作れず、置いても誰も読まない（--dry-run でも同じに止める）
        print("\n".join(notes + [f"止めた: {where} は部署の名前（company.name）が無いので、タスク番号 {held} の結果報告を促す 1 行をログに置けない"]))
        return 1
    asked = asked_note(dept, accounts_, ports)
    notes = notes + ([asked] if asked else [])
    listening = wakemark.watching(dest_inbox, place_dir)
    if a.dry_run:
        print("\n".join(notes + [f"{where} の会話は手が空いていて、タスク番号 {held} をまだ結果報告していない。結果報告を促す 1 行をログに置き、"
                                 + ("その場所の待ち受けが渡す" if listening else
                                    "待ち受けが居ないので、窓に字を打たずに裏の会話を止めて attach で起動し直す（戻った会話の始まりの待ち受けが渡す）")]))
        return 0
    notes += convos.nudge_notice(dept, to, dest_inbox, ports, fell=False)
    if listening:
        deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": None,
                                 "why": "受けたタスクを結果報告していない", "status": "noticed", "detail": "結果報告を促す 1 行をログに置いた（待ち受けが渡す）"})
        print("\n".join(notes + [f"{where} の会話は手が空いていて、タスク番号 {held} をまだ結果報告していないので、その場所の待ち受けが促しの 1 行を渡す"]))
        return 0
    said, pane = unstick.restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                             "why": "受けたタスクを結果報告していない", "status": "restarted" if pane else "failed", "detail": said})
    print("\n".join(notes + [f"{where} の待ち受けが居ないので、{said}" if pane else
                             f"止めた: {where} の待ち受けが居ないが、裏の会話を起動し直さなかった（{said}）。促しの 1 行はログに残り、"
                             "会話の次のターンの終わりか次の始まりの待ち受けが渡す（訳が窓の打ちかけの字か読めない窓なら、窓を見てから打ち直す）"]))
    return 0 if pane else 1


def nudge_away(a, dept, where, dest_inbox, accounts_, ports, sessions_, source, notes, to):
    """--nudge の、止まっていない（stuck_why が None）のに窓に会話が居ない部署（talk_away）。結果報告していないタスクが回答待ち（--wait）で
    なければ、--ask が落ちた部署に頼むときと同じに、結果報告を促す 1 行（nudge_line）を宛先 to のログの知らせで置いてから attach で戻す
    （nudge_notice。戻った会話の始まりの待ち受けが渡す。窓には打たない。タスク番号 9dccfe・d70b23）（タスクが無くても、受けたままのタスクを済ませる会話を戻す口。PC の再起動で途中の
    部署が落ちると、順番待ちが空なら誰も戻さなかった）。結果報告し終えた部署は戻さない: する事が無く、次の --ask が戻してから依頼し、
    PR のマージを待つ部署は引数なしの dispatch が会話を戻さずに畳む。回答待ちのタスクも戻さない（順番待ちが在って渡せずに止まって
    いれば、手前の stuck_why が wake.wait_blocks で見て戻すので、ここに来るのは順番待ちが空か、今の版の待ち受けが保留にして渡す
    とき）。終了の値を返す。タスク番号 29b389・481ed4。"""
    held = wake.pending(dept["attrs"])
    n = len(wakequeue.queued(dest_inbox, ports.git.git_dir(dept["path"])))
    # 順番待ちが在るのに止まっていない（stuck_why が None）のは、裏の会話の待ち受けが動いていて渡す形（窓に attach の画面が無いだけ）
    queue = f"順番待ち（{n} 件）は裏の会話の待ち受けが渡す" if n else "順番待ちは空"
    if not held:
        print("\n".join(notes + [f"{where} の窓に会話は居ないが、受けたタスクは結果報告済みなので戻さない（次の --ask が attach で"
                                 f"戻してから頼む。{queue}）"]))
        return 0
    if dept["attrs"].get(endings.WAITING) == held:
        # 回答待ちのタスクに結果報告を促すと、待つと決めたタスクを急かす。渡さずに止まっていれば stuck_why が見て戻す（wake.wait_blocks）
        print("\n".join(notes + [f"{where} の窓に会話は居ないが、タスク番号 {held} は回答待ち（{dept['attrs'].get(endings.WAITING_WHY) or '-'}）なので戻さない（"
                                 + ("順番待ちは裏の会話の待ち受けがそのタスクを保留にして渡す）" if n else
                                    "順番待ちは空。順番待ちにタスクが来たら --ask が戻し、戻った会話の待ち受けがそのタスクを保留にして渡す）")]))
        return 0
    if a.dry_run:
        print("\n".join(notes + [f"{where} の窓に会話が居ない。タスク番号 {held} をまだ結果報告していないので、結果報告を促す 1 行をログに置いて"
                                 "attach で戻す（戻った会話の始まりの待ち受けが渡す。窓には打たない）"]))
        return 0
    notes += convos.nudge_notice(dept, to, dest_inbox, ports)
    pane, said = convos.revive(dept, accounts_, ports, sessions_, source)
    notes.append(said)
    if pane is None:
        deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": None,
                                 "why": "窓に会話が居ない", "status": "failed", "detail": said})
        print("\n".join(notes + [f"止めた: {where} の窓に会話が居ないが、戻せなかった（促す 1 行はログに残り、会話が戻れば"
                                 "その始まりの待ち受けが渡す）"]))
        return 1
    deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                             "why": "窓に会話が居ない", "status": "revived",
                             "detail": f"{said}。結果報告を促す 1 行をログに置いた"})
    print("\n".join(notes + [f"{where} の窓に会話が居なかったので戻し、タスク番号 {held} の結果報告を促す 1 行をログに置いた"
                             "（戻った会話の始まりの待ち受けが渡す）"]))
    return 0
