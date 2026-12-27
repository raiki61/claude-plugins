"""返事の要らない知らせ（入口の dispatch.py --say）と、頼んだ後の足し・変更（--note）。結果報告（delivers.py）と
main に入れた後の知らせ（landing.py）も、依頼元への宛て方（asker_route・route_plan・post_to_asker）をここから使う。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import argparse
import os
import re
import subprocess
import types

from kit import filex
import convos
import gitx
import inboxio
import installed
import orders
import queues
import roleload
import roster
import unstick
import deliver_target
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, tools, tree, wake
from ports import chat, term


def note_line(ask_id, note_id, sender, text, file):
    """今受けているタスクへの足しを、部署の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"タスクの足しです（タスク番号 {ask_id} への、{sender} から。足しの番号 {note_id}）: {body} "
            "今のタスクの進め方に入れて続ける（足しに別の結果報告はしない。今のタスクの結果報告にまとめる。中止なら、そこで止めて、"
            "どこまで済んだかを結果報告で返す）。")


def _sender(a, ports, cwd, sessions_):
    """--note と --say を打った会話の (会話の id, 名前, ログの by)。名前は --from-name、打った場所の部署の名前、会話の一覧の名前の順。
    アカウントは --from-account、無ければ会話の一覧で引いた物。"""
    sid = chat.session_of(ports.env)
    found_account, found_name = ports.caller(sessions_)
    name = inboxio.requester_name(getattr(a, "via", None), a.from_name, sid) or roster.place_name(cwd, sid, ports) or found_name
    return sid, name, {"name": name, "account": a.from_account or found_account, "session": sid, "place": cwd}


def _inbox_company(inbox, companies, ports):
    """受信箱 inbox を持つ会社（companies の 1 つ）。無ければ None。"""
    for c in companies:
        common = ports.git.common_dir(c["root"])
        if common and filex.same(deliver.inbox_of(common), inbox):
            return c
    return None


def _company_gate(ports, settings, company, here, dest, side, payload):
    """note_gates の会社 1 つ分（side は company が足す先の to か、打った場所の from か）。(止めた訳の並び, 注記か None)。"""
    try:
        info = tree.read_info(company["root"], settings, ports.git)
    except (gitx.GitError, OSError) as e:   # 会社の形を読めなければ、検査を緩めないように足さない
        return [f"会社 {company['name']} の会社の形を読めないので、足しのゲート（note_check）を確かめられず足さない（{e}）"], None
    shape = roleload.load(info["path"], info["text"])
    if shape["note_check_bad"]:
        return [f"会社 {company['name']} の会社の形の note_check の形が違うので、検査を緩めないように足さない（{shape['note_check_bad']}）"], None
    check = shape["note_check"]
    if not check:
        return [], None
    given = {**payload, "from_company": here["name"] if here else None, "to_company": dest["name"] if dest else None,
             "side": side, "version": installed.plugin_version()}
    try:
        with tools.place(company["root"], ports.git) as (place, said):
            code, out = deliver.gate(check, place, given, subprocess.run)
    except (gitx.GitError, OSError) as e:
        code, out, said = 1, str(e), None
    if code == 0:
        return [], said
    return [f"会社 {company['name']} の足しのゲート（会社の形の note_check: {check}）が通さなかった（終了の値 {code}）"] \
        + [f"  {x}" for x in out.splitlines()], said


def note_gates(ports, settings, companies, here_root, dest, payload):
    """足し（--note）のゲート: 打った場所の会社（here_root がルートの会社）と、足す先の会社（dest。順番待ちの在る会社か、タスクを
    受けている部署の会社）の会社の形の頭の note_check を、その会社の origin の既定のブランチの中身で走らせる（--ask の ask_check と同じ
    場所の作り方）。同じ会社は 1 度だけ。payload に from_company・to_company・side（from か to）・version を足して標準入力に渡す。
    (止めた訳の並び, 注記の並び)。止めた訳が空なら通した。会社の足しの決まり（my_notes の「## 持ち主の言葉」「## 司令塔の見立て」の
    見出しの印）を、その会社のフックが見えない所（ほかの会社の会話・フックの外・変数を挟んだコマンド）から打った足しにも効かせる
    （タスク 6b548f）。"""
    here = next((c for c in companies if here_root and filex.same(c["root"], here_root)), None)
    sides = [(dest, "to")] + ([(here, "from")] if here is not None and (dest is None or here["root"] != dest["root"]) else [])
    bad, said_all = [], []
    for company, side in sides:
        if company is None:
            continue
        refused, said = _company_gate(ports, settings, company, here, dest, side, payload)
        bad += refused
        if said:
            said_all.append(said)
    return bad, said_all


def note(a, ports, cwd, out=None):
    """--note <タスク番号>（--text か --brief）。タスク番号のタスクに、変更・足し・中止を届ける。順番待ちに積まれていれば、その件に足しを
    添える（渡すときにタスクの 1 行と一緒に出る）。部署が今受けている（未結果報告の）タスクなら、宛先の会社のログに足しの知らせ
    （kind note）を足し、部署の待ち受けが渡す（--say と同じ _say_handoff。ターンの途中ならターンの終わりの待ち受けが渡し、待ち受けが
    居なければ窓の無い会話は attach で戻し、手が空いた会話は裏で起動し直して、会話の始まりの待ち受けが渡す）。部署の窓には打たない
    （持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・d70b23）。打った場所・依頼元・宛先の
    受信箱のログに kind note で残す。終了の値を返す。a.given_id は外から渡した足しの番号（API の本文の id。送り直しを 1 つにする）、
    a.via は API から来た印（行の直下に via を書く）。out を渡せば、足しの番号を id に書く（API の値を返す入口が読む）。
    段: 打った場所と足しの番号を決める（_note_start）→ 順番待ちの件に添える（_note_queued）→ 回して閉じたタスクなら回した先へ
    打ち直す（_note_forwarded）→ 受けている部署のログに知らせを置く（_note_held）。"""
    code, n = _note_start(a, ports, cwd, out)
    if code is not None:
        return code
    item, more = queues.find_queued(a.note, a.config, ports, cwd, n.companies)
    n.notes += more
    if item is not None:
        return _note_queued(n, item)
    held = [(c, d) for c in n.companies for d in c["departments"] if d["attrs"].get("ask") == a.note]
    if not held or held[0][1]["attrs"].get("delivered") == a.note:
        code = _note_forwarded(n, out)
        if code is not None:
            return code
    if not held:
        print("\n".join(n.notes + [f"止めた: タスク番号 {a.note} はどの部署も受けておらず、どの順番待ちにも無い（会社が {term.NAME} に開いているか、"
                                   "タスク番号を確かめる）"]))
        return 2
    return _note_held(n, *held[0])


def _note_start(a, ports, cwd, out):
    """--note の始まり: 足しの本文・打った場所の受信箱・会社の一覧・打った会話・足しの番号を読む。
    (止めるときの終了の値, 段をまたいで使う値〔SimpleNamespace〕)。"""
    body = orders.text_of(a, "--note", "足し")
    if body is None:
        return 2, None
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2, None
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = roster.survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1, None
    inbox = deliver.inbox_of(common)
    sid, name, by = _sender(a, ports, cwd, sessions_)
    sender = name or "名の無い会話"
    note_id = getattr(a, "given_id", None) or deliver.new_id(ports.now())
    if out is not None:
        out["id"] = note_id
    via = {"via": a.via} if getattr(a, "via", None) else {}
    gate = {"note": note_id, "ask": a.note, "body": body, "from": name, "from_session": sid}
    return None, types.SimpleNamespace(a=a, ports=ports, cwd=cwd, body=body, common=common, accounts=accounts_, sessions=sessions_,
                                       companies=companies, settings=settings, notes=notes, inbox=inbox, name=name, by=by,
                                       sender=sender, note_id=note_id, via=via, gate=gate)


def _note_queued(n, item):
    """順番待ちに在るタスクへの足し: 足しのゲートを通し、順番待ちの件の 1 行に足しを添えて積み直す。終了の値。"""
    a, ports, notes = n.a, n.ports, n.notes
    bad, said = note_gates(ports, n.settings, n.companies, gitx.root_of(n.common),
                           _inbox_company(queues.queue_inbox(item), n.companies, ports), {**n.gate, "to": None, "role": None})
    notes += said
    if bad:
        print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
        return 2
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.note} は順番待ち（{os.path.dirname(item['path'])}）に在る。渡すときの 1 行に足しを添える"]))
        return 0
    if not wakequeue.pull(item):
        print("\n".join(notes + [f"止めた: タスク番号 {a.note} は今ちょうど渡った。もう一度打つと、受けた部署に足しを届ける"]))
        return 2
    path = deliver.put(n.inbox, f"{n.note_id}-note.md", n.body)
    line = note_line(a.note, n.note_id, n.sender, n.body, path)
    # 足しの行は件の added に足し、渡す側が件の 1 行の後ろに並べる（deliver.queued_text。件の 1 行の返し方は渡す側が組む）
    wakequeue.put_back({**item, "added": (item.get("added") or []) + [line],
                   "notes": (item.get("notes") or []) + [{"id": n.note_id, "file": path, "from": n.sender, "at": ports.now()}]})
    queues.log_taken(item, {"id": n.note_id, "kind": "note", "ask": a.note, "at": ports.now(), "status": "queued", "from": n.by,
                            "file": path, **n.via}, also=[n.inbox])
    print("\n".join(notes + [f"足し {n.note_id} → タスク番号 {a.note}（順番待ちに在る）  渡すときの 1 行に添えた", f"- 本文: {path}"]))
    return 0


def _note_forwarded(n, out):
    """受けている部署が無いか、もう結果報告したタスクが、回して閉じたタスク（--forward）なら、回した先をたどり、まだ終わっていない
    先に足す（社長室の足しが「もう結果報告した」で止まった）。回して閉じたタスクでなければ None（次の段が見る）。終了の値。"""
    a, notes = n.a, n.notes
    leaves = queues.forwarded_to(a.note, n.ports, n.cwd, n.companies)
    if leaves is None:
        return None
    if len(leaves) == 1:
        print("\n".join(notes + [f"タスク番号 {a.note} は回して閉じたタスクなので、回した先の番号 {leaves[0]} に足す"]))
        return note(argparse.Namespace(**{**vars(a), "note": leaves[0]}), n.ports, n.cwd, out)
    if not leaves:
        print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先もみな閉じた（足すなら新しいタスクとして "
                                 "--ask で頼む）"]))
        return 2
    print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先の開いているタスクが {len(leaves)} 件ある。"
                             "どれに足すかを決めて、その番号で打ち直す"] + [f"  {x}" for x in leaves]))
    return 2


def _note_held(n, company, dept):
    """部署 dept（会社 company）が受けているタスクへの足し: 足しのゲートを通し、宛先の会社のログに足しの知らせを置いて、部署の
    待ち受けに渡させる（_say_handoff）。打った場所・依頼元・宛先の受信箱のログに残す。終了の値。"""
    a, ports, notes = n.a, n.ports, n.notes
    where = f"{company['name']}/{dept['attrs'].get('name') or dept['branch']}"
    if dept["attrs"].get("delivered") == a.note:
        print("\n".join(notes + [f"止めた: {where} はタスク番号 {a.note} をもう結果報告した（足すなら新しいタスクとして --ask で頼む）"]))
        return 2
    bad, said = note_gates(ports, n.settings, n.companies, gitx.root_of(n.common), company,
                           {**n.gate, "to": dept["attrs"].get("name"), "role": dept["attrs"].get("role")})
    notes += said
    if bad:
        print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
        return 2
    dest_inbox = deliver.inbox_at(company["root"], ports.git)
    place_dir = ports.git.git_dir(dept["path"])
    to, heard = convos.listener(dest_inbox, company["name"], dept["attrs"].get("name"))
    path = os.path.join(n.inbox, f"{n.note_id}-note.md")
    line = note_line(a.note, n.note_id, n.sender, n.body, path)
    if not (to and dest_inbox and place_dir):
        print("\n".join(notes + [f"止めた: {where} の名前（company.name）・受信箱・作業場の git の場所のどれかを引けないので、足しの知らせを置けない"
                                 "（部署の窓には打たない。--tree で部署の場所を確かめる）"]))
        return 1
    pane = None if heard else convos.live_window(dept, ports)
    if a.dry_run:
        print("\n".join(notes + [f"足す先: {where}（タスク番号 {a.note} を受けている）  ログに知らせを足す（窓には打たない。"
                                 + ("待ち受けが渡す）" if heard else "窓に会話が居なければ attach で戻し、ターンの途中ならターンの"
                                    "終わりの待ち受けが、手が空いていれば裏で起動し直した会話の始まりの待ち受けが渡す）"),
                                 f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(n.inbox, f"{n.note_id}-note.md", n.body)
    convos.start_reading(dest_inbox, place_dir, notes)
    deliver.log(dest_inbox, wake.notice(to, n.note_id, wake.NOTE, path, line, ports.now()))
    status, detail = "noticed", _say_handoff(dept, heard, pane, dest_inbox, place_dir, n.accounts, ports, n.sessions,
                                             company["root"])
    queues.log_each([n.inbox, dest_inbox, dept["attrs"].get("boss-inbox")],
                    {"id": n.note_id, "kind": "note", "ask": a.note, "at": ports.now(), "status": status, "detail": detail, "from": n.by,
                     "to": {"company": company["name"], "name": dept["attrs"].get("name"), "path": dept["path"], "pane": pane,
                            "wake": to}, "file": path, **n.via})
    print("\n".join(notes + [f"足し {n.note_id} → {where}（タスク番号 {a.note}）  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 本文: {path}"]))
    return 0


def hand_untold(ports, cwd, ask_id, dry_run):
    """--deliver の確かめ: 部署の場所 cwd が返すタスク ask_id への足しのうち、まだ会話に渡っていない物（wake.untold_notes）が在れば、
    足しをこの出力で会話に渡し、渡した印（wake.TOLD）をログに書いて、送らせずに 2。足しはターンの終わりの待ち受けが渡すので、同じ
    ターンで結果報告すると、足しを読まないままタスクを閉じる（2026-12-18、my_notes で 7 件。タスク 229441）。印を書くので、打ち直せば
    通り、ターンの終わりの待ち受けも同じ足しを 2 度は渡さない。dry_run は印を書かずに出す。無ければ None。"""
    common = ports.git.common_dir(cwd)
    inbox = deliver.inbox_of(common) if common and ask_id else None
    notes = wake.untold_notes(deliver.records(inbox), ask_id) if inbox else []
    if not notes:
        return None
    if not dry_run:
        deliver.log(inbox, wake.told_line(notes, list(dict.fromkeys(r["to"] for r in notes)), ports.now()))
    print("\n".join([f"送らなかった: タスク番号 {ask_id} への足しが {len(notes)} 件、まだこの会話に渡っていない（足しはターンの終わりに渡るので、"
                     "同じターンで結果報告すると読まないまま閉じる）。下の足しを読んで作業と要約に入れ、--deliver を打ち直す"
                     + ("（--dry-run なので渡した印は書いていない）" if dry_run else "（この足しはもう渡したので、打ち直せば通る）"),
                     wake.wake_text(notes)]))
    return 2


SAY_COMMAND = re.compile(r"^/[A-Za-z][\w:-]*(?:\s|$)")   # --say が断る、会話のコマンドの形（/model・/exit。名前の後に / が続くパスは当たらない）


def say_line(say_id, sender, text, file):
    """返事の要らない知らせ（--say）を、宛先の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"知らせです（{sender} から。タスク番号 {say_id}）: {body} "
            "返事は要らない（今の作業に入れて続ける。返すことがあれば、受けているタスクの結果報告に書くか、--ask で頼む）。")


def _say_target(a, ports, cwd, cfg, companies, settings):
    """--say の宛先から (会社, 場所の 1 行（tree.build の物。役の無い会話の作業場も入る）)。引き方は --nudge と同じ（roster.find_place）。
    当たらなければ DeliverError。"""
    common = ports.git.common_dir(cwd)
    return roster.find_place(deliver_target.Book(companies, gitx.root_of(common) if common else None,
                                                 orders.current_role(settings, ports.git)), a.say, cfg, ports)


def _say_handoff(dept, heard, pane, dest_inbox, place_dir, accounts_, ports, sessions_, source):
    """ログに置いた --say の知らせが、どう渡るか（ログの detail と画面に出す言葉）。窓には打たない。
    - 待ち受けが居れば、待ち受けが渡す。
    - 窓口（本社の手前の会話）は、ターンの終わりに張られる待ち受けが渡す（裏で起動し直せない）。席の会話がもう居なければ、そうは
      ならないので、vacant_desk の言葉（席に付いていない会話を再開させる待ち受けが居るか、窓に打たずに済ませる手）を返す。
    - 部署で窓に会話が居なければ、attach で戻し（revive）、戻った会話の始まりの待ち受けが渡す。
    - 部署の会話がターンの途中なら、ターンの終わりの待ち受けが渡す。手が空いていれば、裏の会話を止めて attach で起動し直し
      （restart_quiet）、戻った会話の始まりの待ち受けが渡す。起動し直せない訳が在れば、その訳と、次のターンの終わりに渡ることを返す。"""
    if heard:
        return "待ち受けが渡す"
    if dept.get("head_office"):
        vacant = unstick.vacant_desk(dept, pane, dest_inbox, place_dir)
        return f"待ち受けが居ない。{vacant}" if vacant else \
            "待ち受けが居ない。窓口は手前の会話なので裏で起動し直さず、窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        back, said = convos.revive(dept, accounts_, ports, sessions_, source)
        return f"窓に会話が居なかった。{said}" + ("。戻った会話の始まりに待ち受けが渡す" if back else "。会話が戻れば、その始まりに待ち受けが渡す")
    try:
        status = (ports.term.agent(pane) or {}).get("agent_status")
    except term.Error:
        status = None
    if status in ("working", "blocked"):
        return "部署の会話がターンの途中なので、ターンの終わりの待ち受けが渡す"
    said, back = unstick.restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    return said if back else f"{said}。知らせはログに置いたので、部署の会話の次のターンの終わりに待ち受けが渡す"


def asker_route(sid, entry, companies, ports):
    """待ち受けの居ない、生きた依頼元の会話（--deliver の依頼元）へ知らせを置く先。{company, dept, to, inbox, place} か None。
    依頼元の会話は、部署の属性の会話（company.session）が sid の部署（本社の窓口を含む）か、会話の一覧の作業フォルダ（entry の cwd）の
    部署（本社は除く。本社には窓口のほかの会話も居る）で引く。宛先は「会社/名前」。役の無い場所・名前の無い部署・1 つに決まらないときは
    None（待ち受けが張られない）。"""
    hits = [(c, d) for c in companies or () for d in c["departments"] if sid and d["attrs"].get("session") == sid]
    cwd = (entry or {}).get("cwd")
    if not hits and cwd:
        here = os.path.realpath(cwd)
        hits = [(c, d) for c in companies or () for d in c["departments"]
                if not d.get("head_office") and (here + os.sep).startswith(os.path.realpath(d["path"]) + os.sep)]   # 作業場の中のフォルダの会話も
    if len(hits) != 1:
        return None
    company, dept = hits[0]
    common, place = ports.git.common_dir(company["root"]), ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (common and place and attrs.get("role") and attrs.get("name")):
        return None
    return {"company": company, "dept": dept, "to": wakenames.address(company["name"], attrs["name"]), "inbox": deliver.inbox_of(common),
            "place": place}


def route_plan(route, pane):
    """asker_route の先へ置いた知らせが、どう渡るかの見立て（--deliver --dry-run の言葉。_say_handoff と同じ分け方）。"""
    if route["dept"].get("head_office"):
        return unstick.vacant_desk(route["dept"], pane, route["inbox"], route["place"]) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居なければ attach で戻し、戻った会話の始まりの待ち受けが渡す"
    return "ターンの途中ならターンの終わりの待ち受けが渡し、手が空いていれば裏の会話を起動し直して、始まりの待ち受けが渡す"


def post_to_asker(route, ask_id, path, line, pane, accounts_, ports, sessions_, notes):
    """待ち受けの居ない依頼元の会話（asker_route）へ、結果報告の知らせをログに置き、--say と同じに待ち受けに渡させる（_say_handoff。
    窓には打たない。タスク番号 7714db）。ログの detail に書く言葉を返す。"""
    dept, inbox, place = route["dept"], route["inbox"], route["place"]
    convos.start_reading(inbox, place, notes)
    deliver.log(inbox, wake.notice(route["to"], ask_id, "deliver", path, line, ports.now()))
    heard = wakemark.listening(inbox, route["to"])   # 依頼元の名前（company.boss）と違う宛先の待ち受けが居れば、起動し直さない
    if not (heard or dept.get("head_office")):
        pane = convos.live_window(dept, ports)   # 依頼元の窓（boss_window）は印だけで選ぶので、落ちた会話を見分け直す
    return _say_handoff(dept, heard, pane, inbox, place, accounts_, ports, sessions_, route["company"]["root"])


def tell(to, inbox, msg_id, path, line, config, ports, cwd, notes):
    """宛先 to（「会社/名前」）の受信箱 inbox のログに知らせ（kind note）を置き、--say と同じに待ち受けに渡させる（_say_handoff。窓には
    打たない）。宛先の会話を引けなければ、知らせをログに置くだけにする（その宛先の待ち受けが張られたら届く。--deliver の依頼元の会話が
    終わったときと同じ）。(ログの status〔noticed か posted〕, detail)。--settle --answer が、持ち主の答えを結果報告の受け手へ届けるのに使う。"""
    notice = wake.notice(to, msg_id, wake.NOTE, path, line, ports.now())
    if wakemark.listening(inbox, to):
        deliver.log(inbox, notice)
        return "noticed", "待ち受けが渡す"
    try:
        cfg, accounts_, sessions_, _, companies, settings, more = roster.survey(config, ports)
        common = ports.git.common_dir(cwd)
        company, dept = roster.find_place(deliver_target.Book(companies, gitx.root_of(common) if common else None,
                                                              orders.current_role(settings, ports.git)), to, cfg, ports)
    except (term.Error, deliver_target.DeliverError) as e:
        deliver.log(inbox, notice)
        return "posted", f"宛先の会話を引けない（{e}）。知らせをログに置いた（{to} の待ち受けが張られたら届く）"
    notes += more
    place_dir = ports.git.git_dir(dept["path"])
    if not place_dir:
        deliver.log(inbox, notice)
        return "posted", f"{to} の作業場の git の場所を引けない。知らせをログに置いた（{to} の待ち受けが張られたら届く）"
    convos.start_reading(inbox, place_dir, notes)
    deliver.log(inbox, notice)
    pane = convos.live_window(dept, ports)
    return "noticed", _say_handoff(dept, None, pane, inbox, place_dir, accounts_, ports, sessions_, company["root"])


def _find_dest(a, ports, cwd):
    """宛先の会社と部署を探す。(終了の値か None, (アカウント・会話の一覧・注記・会社・部署) か None)。読めなければ止めた行を出す。"""
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = roster.survey(a.config, ports)
        company, dept = _say_target(a, ports, cwd, cfg, companies, settings)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1, None
    except deliver_target.DeliverError as e:
        print(f"止めた: {e}")
        return 2, None
    return None, (accounts_, sessions_, notes, company, dept)


def _dest_route(company, dept, where, notes, ports):
    """宛先の受信箱・作業場の git の場所・待ち受けの宛先。(終了の値か None, (dest_common, dest_inbox, place_dir, to) か None)。
    引けない・役の無い場所なら止めた行を出す。"""
    dest_common = ports.git.common_dir(company["root"])
    dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
    place_dir = ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (dest_inbox and place_dir):
        print("\n".join(notes + [f"止めた: {where} の受信箱か作業場の git の場所を引けない（知らせを置けない）"]))
        return 1, None
    if not attrs.get("role"):
        print("\n".join(notes + [f"止めた: {where} は役の無い場所で、知らせを受ける待ち受けが張られない"
                                  + ("（--desk で席に付いた窓口に宛てる）" if dept.get("head_office") else
                                     "（前の版の dispatch が開いた PR の会話なら、その会話を閉じると、次の一覧の回がその PR の部署を開く）")]))
        return 2, None
    return None, (dest_common, dest_inbox, place_dir, wakenames.address(company["name"], attrs.get("name")))


def _how_handed(heard, dept, pane, dest_inbox, place_dir):
    """--dry-run に出す、知らせがどう渡るかの言葉。"""
    if heard:
        return "待ち受けが渡す"
    if dept.get("head_office"):
        return unstick.vacant_desk(dept, pane, dest_inbox, place_dir) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居ないので、attach で戻した会話の始まりに待ち受けが渡す"
    return "ターンの終わりの待ち受けが渡す（手が空いた部署の会話は裏で起動し直す）"


def _mark_listening(dest_inbox, place_dir, notes):
    """待ち受けの読み始めを決める。書けなければ notes に足す（止めない）。"""
    try:
        # 初めての待ち受けはログの終わりから読み始める。読んだ所が無ければ、知らせを足す前の終わりを書いておき、取りこぼさせない
        wakestate.start_at_end(dest_inbox, place_dir)
    except OSError as e:
        notes.append(f"待ち受けの読んだ所を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")


def _say_body(a):
    """--say の知らせの本文。無いか、コマンドの形の字（/model・/exit など。知らせの文の中に入るだけで効かず、効いたと取り違える）なら、
    訳を出して None。"""
    body = orders.text_of(a, "--say", "知らせ")
    if body is not None and SAY_COMMAND.match(body.lstrip()):
        print("止めた: --say はコマンド（/model・/exit など）を送らない（知らせの文の中に入るだけで効かない）。モデル・effort を替えるなら会社の形を直して --move、"
              "部署を畳むなら --retire、PR の会話を閉じるなら dispatch を引数なしで打つ。確かめの画面（許可など）は持ち主が答える")
        return None
    return body


def say(a, ports, cwd):
    """--say <宛先>（--text か --brief）。タスクに結び付かない、返事の要らない知らせを、部署（--pr・--issue・一覧の回が開いた PR の部署も）・窓口に届ける。
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（タスク番号 23101c。窓口が PR の会話へのタスク・再開の合図・返しを直に打って
    いた）。窓には打たず、いつも宛先の会社のログに知らせ（kind say）を足し、待ち受けが裏で渡す（_say_handoff。持ち主 2026-11-01
    「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe）。宛先は「会社/名前」。役の無い場所には送らない
    （待ち受けが張られない。2026-12-10 に役の無い PR の会話の道を消した。タスク 957fdb）。
    コマンドの形の字は断る（_say_body）。打った場所と宛先の受信箱のログに kind say で残す。終了の値を返す。"""
    body = _say_body(a)
    if body is None:
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2
    rc, found = _find_dest(a, ports, cwd)
    if rc is not None:
        return rc
    return _say_to(a, ports, cwd, body, deliver.inbox_of(common), found)


def _say_to(a, ports, cwd, body, inbox, found):
    """say の、引けた宛先（found は _find_dest の答え）に知らせを置いて渡させる段。inbox は打った場所の受信箱。終了の値。"""
    accounts_, sessions_, notes, company, dept = found
    sid, name, by = _sender(a, ports, cwd, sessions_)
    say_id = deliver.new_id(ports.now())
    where = f"{company['name']}/{dept['attrs'].get('name') or dept.get('branch') or dept['path']}"
    rc, route = _dest_route(company, dept, where, notes, ports)
    if rc is not None:
        return rc
    dest_common, dest_inbox, place_dir, to = route
    heard = wakemark.listening(dest_inbox, to)
    path = os.path.join(inbox, f"{say_id}-say.md")
    line = say_line(say_id, name or "名の無い会話", body, path)
    pane = None if heard else convos.live_window(dept, ports)
    if a.dry_run:
        how = _how_handed(heard, dept, pane, dest_inbox, place_dir)
        print("\n".join(notes + [f"知らせる先: {where}  ログに知らせを足す（窓には打たない。{how}）", f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, f"{say_id}-say.md", body)
    _mark_listening(dest_inbox, place_dir, notes)
    deliver.log(dest_inbox, wake.notice(to, say_id, wake.SAY, path, line, ports.now()))
    status, detail = "noticed", _say_handoff(dept, heard, pane, dest_inbox, place_dir, accounts_, ports, sessions_, company["root"])
    queues.log_each([inbox, dest_inbox],
              {"id": say_id, "kind": "say", "at": ports.now(), "status": status, "detail": detail, "from": by,
               "to": {"company": company["name"], "name": dept["attrs"].get("name"), "branch": dept.get("branch"),
                      "path": dept["path"], "pane": pane, "wake": to}, "file": path})
    print("\n".join(notes + [f"知らせ {say_id} → {where}  {status}" + (f"（{detail}）" if detail else ""), f"- 本文: {path}"]))
    return 0
