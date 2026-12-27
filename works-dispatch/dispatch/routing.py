"""コマンドの振り分け。dispatch.py の main が呼ぶ段（引数の組み合わせを確かめ、受け持つ入口を回して終了の値を返す。受け持たなければ NEXT を返す）の並び。
引数の表（_parser）と main は dispatch.py、値を返す入口の部品は apicmds.py、設定と会社を読んでから回す入口は repocmds.py が持つ。"""
import os

import api_core
import apicmds
import board
import boardsettle
import calls
import catchup_depts
import cleans
import compacts
import convos
import delivers
import deptstart
import desks
import endings
import goals
import handover
import inboxio
import inits
import mcp_stdio
import move
import nudges
import orders
import queuecmds
import reminds
import rentfx
import reorg
import retire
import rolelaunch
import says
import shapes
import starts
import todo
from ports import chat

# 段が返す「この段の入口ではないので、次の段へ」の印。入口の関数は None も返しうる（そのまま終了の値 0 になる）ので、None と分ける
NEXT = object()


def handover_mixed(a, ap):
    """--handover にほかの引数を足したか（足したなら、止めた訳を出して真）。"""
    flag = {x.dest: x.option_strings[0] for x in ap._actions if x.option_strings}
    with_ = [flag.get(k, k) for k, v in vars(a).items() if k not in ("handover", "dry_run", "config") and v != ap.get_default(k)]
    if with_:
        print(f"止めた: --handover は {'・'.join(with_)} と一緒に使えない（引き継ぎだけを打ち、完了してからほかのコマンドを打つ）")
        return True
    return False


def model_effort_checks(a, ports):
    """--model・--effort を、受ける入口と一緒に、正しい値で渡したかを確かめる。"""
    if a.model is None and a.effort is None:
        return NEXT
    # 部署だけのモデルと effort（rolelaunch.OWN_MODEL）。部署を立てる口（--task・--ask）と、立っている部署の値を替える --move だけが受ける
    if (a.task is None and a.ask is None and a.move is None or a.take is not None or a.start is not None or a.due
            or a.call is not None or a.after_task is not None):
        print("止めた: --model・--effort は --task か --ask（部署を新しく立てるとき）か --move と一緒にだけ使う")
        return 2
    if a.move is not None and (a.if_limited or a.if_changed):
        print("止めた: --model・--effort は --if-limited・--if-changed と一緒に使わない（--move <部署> --model … で値を替える）")
        return 2
    why = rolelaunch.own_problem(a.model, a.effort, clear=a.move is not None)
    if why:
        print(f"止めた: {why}")
        return 2
    return NEXT


def first_commands(a, ports):
    """--rent-effect・--init と、それらの前に止める引数（--since・--until・--input・もう無い --md）。"""
    if (a.since or a.until) and not a.rent_effect:
        print("止めた: --since と --until は --rent-effect と一緒にだけ使う")
        return 2
    if a.rent_effect:
        return rentfx.main(a.since, a.until, a.json)
    if a.init:
        return inits._init(a, ports)
    if a.input is not None and a.call is None:
        print("止めた: --input は --call と一緒にだけ使う")
        return 2
    if a.md:
        print("止めた: --md はもう無い。--board はログだけを読む（docs/board.md）")
        return 2
    return NEXT


def goal_commands(a, ports):
    """目標・領域のコマンド（_goal）と、それらとだけ一緒に使う引数の確かめ。"""
    goal_cmds = [n for n, v in (("--goal", a.goal), ("--goal-set", a.goal_set), ("--goal-update", a.goal_update),
                                ("--goal-link", a.goal_link), ("--goals", a.goals), ("--area-add", a.area_add),
                                ("--area-set", a.area_set), ("--area-link", a.area_link), ("--areas", a.areas), ("--goal-move", a.goal_move))
                 if v is not None and v is not False]
    if len(goal_cmds) > 1:
        print(f"止めた: {'・'.join(goal_cmds)} は一緒に使えない（1 つずつ打つ）")
        return 2
    if goal_cmds:
        return apicmds.goal(a, ports, goal_cmds[0])
    if (a.under is not None or a.single) and a.ask is None:
        print("止めた: --under・--single は --ask と、目標のコマンド（--goal・--goal-set・--goal-link）と一緒にだけ使う")
        return 2
    if a.area is not None and a.ask is None:
        print("止めた: --area は --ask と、--area-link・--goal-move と一緒にだけ使う")
        return 2
    goal_only = [f for f, v in (("--goal-source", a.goal_source), ("--goal-status", a.goal_status), ("--by-owner", a.by_owner),
                                ("--order", a.order), ("--momentum", a.momentum), ("--momentum-note", a.momentum_note), ("--about", a.about),
                                ("--title", a.goal_title), ("--done-when", a.done_when), ("--area-status", a.area_status))
                 if v is not None and v is not False]
    if goal_only:
        print(f"止めた: {'・'.join(goal_only)} は目標・領域のコマンド（--goal・--goal-set・--goal-update・--goal-link・--area-add・--area-set など）"
              "と一緒にだけ使う")
        return 2
    if (a.on is not None or a.after) and a.remind is None:
        print("止めた: --on と --after は --remind・--goal・--goal-set と一緒にだけ使う")
        return 2
    return NEXT


def remind_call_start_move(a, ports):
    """--remind・--remind-done・--call・--after-task・--start・--due・--move。"""
    if a.remind is not None:
        return reminds.put(a, ports, os.getcwd())
    if a.remind_done is not None:
        return reminds.close(a, ports, os.getcwd())
    if a.call is not None:
        return calls.call(a, ports, os.getcwd(), deptstart._task)
    if a.after_task is not None:
        return calls.after_task(a, ports, deptstart._task)
    if a.start is not None or a.due:
        return _start_or_due(a, ports)
    if a.move is not None:
        return _move(a, ports)
    return NEXT


def _start_or_due(a, ports):
    """--start か --due。終了の値を返す。"""
    if a.start is not None and a.due:
        print("止めた: --start と --due は一緒に使えない（--start は 1 つを今、--due は周期の来た物を全部）")
        return 2
    return starts.start_now(a, ports, os.getcwd(), deptstart._task) if a.start is not None else starts.due_all(a, ports, deptstart._task, fold=lambda root: catchup_depts.fold_company(a, ports, root))


def _move(a, ports):
    """--move（--from が在れば、そのアカウントの全部）。終了の値を返す。"""
    why = move_flag_problem(a)
    if why:
        print(f"止めた: {why}")
        return 2
    return (move.move_from if a.move_from else move.move)(a, ports, os.getcwd(), deptstart._task)


def move_flag_problem(a):
    """--move の引数の組み合わせの誤り（無ければ None）。--from は部署の名前を書かずに打つ（--move --from <アカウント>）。"""
    if a.mid_task and not a.if_changed:
        return "--mid-task は --move <部署か窓口> --if-changed と一緒にだけ使う（待ち受けが付ける）"
    if not a.move and not a.move_from:
        return "--move には部署か窓口の名前か、--from <アカウント> が要る"
    if a.move_from and (a.move or a.account or a.if_limited or a.if_changed or a.model or a.effort):
        return ("--move --from <アカウント> は部署の名前・--account・--if-limited・--if-changed・--model・--effort と一緒に使わない"
                "（移す先は会話ごとに使用率の順で選ぶ）")
    return None


def handover_and_flags(a, ports):
    """--handover と、その前後に止める引数（--move・--ask・--wait・--deliver とだけ一緒に使う物）。"""
    if (a.account or a.if_limited or a.if_changed or a.move_from or a.mid_task) and a.move is None:
        print("止めた: --account・--if-limited・--if-changed・--mid-task・--from は --move と一緒にだけ使う")
        return 2
    if a.forward and (a.ask is None or a.take is not None):
        print("止めた: --forward は --ask と一緒にだけ使う（--take --ask はタスク番号と依頼元をそのまま回すので要らない）")
        return 2
    if a.park and a.wait is None:
        print("止めた: --park は --wait と一緒にだけ使う")
        return 2
    if a.handover is not None:
        return handover.handover(a, ports, ports.cwd())
    why = _deliver_flags_refused(a)
    if why:
        print(f"止めた: {why}")
        return 2
    return NEXT


def _deliver_flags_refused(a):
    """--deliver と一緒に使う引数（--for・--again）の組み合わせを断る訳。断らなければ None。"""
    if a.for_ask is not None and a.deliver is None:
        return "--for は --deliver と一緒にだけ使う"
    if a.again and a.deliver is None:
        return "--again は --deliver と一緒にだけ使う"
    if a.again and a.for_ask is not None:
        return "--again と --for は一緒に使わない（--for の返しは今のタスクを閉じないので、--again は要らない）"
    return None


def todo_claim_token(a, ports):
    """--todo・--claim・--heartbeat・--release・--token と、--board・--settle・--ask・--note とだけ一緒に使う引数の確かめ。"""
    if (a.all or a.html or a.state or a.to) and a.todo is None:
        print("止めた: --all・--html・--state・--to は --todo と一緒にだけ使う")
        return 2
    if a.todo is not None:
        return todo.todo(a, ports, os.getcwd())
    if (a.port is not None or a.detach or a.restart) and not a.board:
        print("止めた: --port・--detach・--restart は --board と一緒にだけ使う")
        return 2
    if (a.before is not None or a.copies or a.answer) and a.settle is None:
        print("止めた: --before・--copies・--answer は --settle と一緒にだけ使う")
        return 2
    return _claim_token(a, ports)


def _claim_token(a, ports):
    """--claim・--heartbeat・--release・--token・--assignee・--id の確かめ（--todo と --board・--settle の引数の後）。"""
    claims = [(op, v) for op, v in (("acquire", a.claim), ("renew", a.heartbeat), ("release", a.release)) if v is not None]
    if len(claims) > 1:
        print("止めた: --claim・--heartbeat・--release は 1 つずつ打つ")
        return 2
    if (a.claimant is not None or a.ttl is not None or a.fence is not None) and not claims:
        print("止めた: --claimant・--ttl・--fence は --claim・--heartbeat・--release と一緒にだけ使う")
        return 2
    if claims:
        return apicmds.claim(a, ports, *claims[0])
    if a.scope is not None and a.token is None:
        print("止めた: --scope は --token new と一緒にだけ使う")
        return 2
    if a.token is not None:
        return apicmds.token(a)
    why = _ask_marks_refused(a)
    if why:
        print(f"止めた: {why}")
        return 2
    return _outside_names(a, ports)


def _ask_marks_refused(a):
    """--assignee・--id の値と組み合わせを断る訳。断らなければ None。"""
    if a.assignee is not None and (a.ask is None or not api_core.FULL_NAME_RE.match(a.assignee)):
        return "--assignee は --ask と一緒に、<トークンの名前か local>/<名前>（[a-z0-9._-] の 1〜64 字）の形で渡す"
    if a.given_id is not None and (a.ask is None and a.note is None or not api_core.ID_RE.match(a.given_id)):
        return "--id は --ask か --note と一緒に、YYYYMMDD-HHMMSS-<16 進の 6 字> の形で渡す"
    return None


def _outside_names(a, ports):
    """外の依頼元（Claude Code の会話を持たない依頼元。--via と --from-name）の確かめと、部署と窓口の名前が外の依頼元の形（inboxio.outside_name の
    「<口>:<名前>」）を取らないことの確かめ（外の依頼元の宛先と会話の待ち受けの宛先を重ねない。設計 docs/specs/2026-12-16-outside-requester-design.md の 3）。"""
    if a.via is not None:
        if a.ask is None and a.note is None and a.settle is None:
            print("止めた: --via は --ask・--note・--settle と一緒にだけ使う")
            return 2
        if not chat.session_of(ports.env) and not inboxio.valid_name(a.from_name):
            print("止めた: --via で会話の外から打つときは、--from-name <名前>（[a-z0-9._-] の 1〜64 字。依頼元の名前は「<口>:<名前>」になる）が要る")
            return 2
    for flag, name in (("--task", a.task), ("--name", a.name), ("--desk", a.desk)):
        if name and inboxio.is_outside(name):
            print(f"止めた: {flag} {name} は外の依頼元の名前の形（<{'・'.join(inboxio.VIA)}>:<名前>）なので、部署と窓口の名前に使えない")
            return 2
    return NEXT


def api_and_orders(a, ports):
    """--mcp・--board・--settle と、タスクのやりとり（--take・--withdraw・--first・--nudge・--note・--say・--ask）。"""
    if a.mcp:
        where = mcp_stdio.place(ports.env, os.getcwd())
        return mcp_stdio.serve(ports, where, lambda inbox_for: api_core.Core(*apicmds.api_entries(where, env=ports.env, mcp=True), inbox_for,
                                                                              env=ports.env, spawn=mcp_stdio.spawn))
    if a.board:
        return board.serve(a, ports, os.getcwd(), api=lambda inbox_for: api_core.Core(*apicmds.api_entries(os.getcwd()), inbox_for, env=ports.env))
    if a.settle is not None:
        out = {}
        rc = boardsettle.settle(a, ports, os.getcwd(), out)
        apicmds.result(a, **out)
        return rc
    return _orders(a, ports)


def _queue_orders(a, ports, cwd):
    """順番待ちを動かす口（--take・--withdraw・--first・--nudge）。"""
    if a.take is not None:
        return queuecmds.take(a, ports, cwd, deptstart._task)
    if a.withdraw is not None:
        return queuecmds.withdraw(a, ports, cwd)
    if a.first is not None:
        return queuecmds.first(a, ports, cwd)
    if a.nudge is not None:
        return nudges.nudge(a, ports, cwd)
    return NEXT


def _orders(a, ports):
    """タスクのやりとり（--take・--withdraw・--first・--nudge・--note・--say・--ask）。"""
    cwd = os.getcwd()
    rc = _queue_orders(a, ports, cwd)
    if rc is not NEXT:
        return rc
    if a.note is not None:
        out = {}
        rc = says.note(a, ports, cwd, out)
        apicmds.result(a, **out)
        return rc
    if a.say is not None:
        return says.say(a, ports, cwd)
    if a.ask is not None:
        return _ask(a, ports)
    return NEXT


def _ask(a, ports):
    """--ask（orders.ask）。目標の結び忘れを先に止め、送れたら --due を裏で打つ（starts.due_later）。"""
    cwd = os.getcwd()
    if a.under is not None and a.single:
        print("止めた: --under（目標に結ぶ）と --single（どの目標にも結ばない）は一緒に使わない")
        return 2
    rule, why = goals.for_ask(a, ports, cwd)   # 結び忘れの規則（判じるのは orders._ask。cause を決めた後）
    if why:
        print(why)
        return 2
    sent = {}
    rc = orders.ask(a, ports, cwd, deptstart._task, sent=sent, goal=rule)
    apicmds.result(a, id=sent.get("id"), to=sent.get("to"))
    if rc == 0 and not a.dry_run:
        starts.due_later(a, ports, cwd, "タスク")
    return rc


def _deliver_here(a, ports, cwd):
    """--deliver。通れば（--dry-run でなければ）--due を裏で打つ。終了の値を返す。"""
    rc = delivers.deliver_summary(a, ports, cwd)
    if rc == 0 and not a.dry_run:
        starts.due_later(a, ports, cwd, "結果報告")
    return rc


def own_place_commands(a, ports):
    """打った会話の部署の場所で読む口（--deliver・--wait・--rest・--compact・--done）。"""
    if not (a.deliver is not None or a.wait is not None or a.rest or a.compact is not None or a.done):
        return NEXT
    # 場所に結び付く口は、打った会話の部署の場所で読む（会話がシェルでほかの部署の場所へ移って打っても。convos.own_place）
    cwd, moved = convos.own_place(ports, os.getcwd())
    if moved:
        print(moved)
    if a.deliver is not None:
        return _deliver_here(a, ports, cwd)
    if a.wait is not None:
        return endings.wait_for_input(a, ports, cwd)
    if a.rest:
        return endings.rest_here(a, ports, cwd)
    if a.compact is not None:
        return compacts.compact_here(a, ports, cwd)
    return endings.finish_here(a, ports, cwd)   # 残るのは --done


def _stray_company_flags(a):
    """部署と会社の形の口の、相手のコマンドの無い引数。止める訳か None。"""
    if a.keep_removal and a.land is None:
        return "--keep-removal は --land と一緒にだけ使う"
    reorg_args = [n for n, v in (("--name", a.name), ("--ephemeral", a.ephemeral), ("--boss", a.boss),
                                 ("--boss-account", a.boss_account), ("--seat", a.seat)) if v]
    if reorg_args:
        return f"{', '.join(reorg_args)} は --reorg と一緒にだけ使う"
    if a.local and not (a.init_company or a.tree or a.sync or a.json):
        return "--local は --init-company と一緒にだけ使う"
    return None


def _text_or_desk_refused(a):
    """ここまで残った --text と、--reorg と --desk の併せ打ちを断る訳。断らなければ None。"""
    if a.text is not None:
        return "--text は --ask と一緒にだけ使う"
    if a.reorg and a.desk is not None:
        return "--reorg と --desk は一緒に使えない（部署は --reorg、本社の窓口は --desk）"
    return None


def company_commands(a, ports):
    """部署と会社の形の口（--retire・--reorg・--desk・--tree・--sync・--init-company）と、その前に止める引数。"""
    if a.retire is not None:
        return retire.retire(a, ports, os.getcwd(), cleans._department_rows, cleans.DEPT_REASONS, deptstart._task)
    why = _text_or_desk_refused(a)
    if why:
        print(f"止めた: {why}")
        return 2
    if a.reorg or a.desk is not None:
        return reorg.reorg(a, ports, ports.cwd()) if a.reorg else desks.desk(a, ports, ports.cwd())
    why = _stray_company_flags(a)
    if why:
        print(f"止めた: {why}")
        return 2
    if a.tree or a.sync or a.json:
        return shapes._company(a, ports)
    if a.init_company:
        return inits._init_company(a, ports, ports.cwd())
    return NEXT
