"""返事の要らない知らせ（入口の dispatch.py --say）と、頼んだ後の足し・変更（--note）。結果報告（delivers.py）と
main に入れた後の知らせ（landing.py）も、依頼元への宛て方（asker_route・route_plan・post_to_asker）をここから使う。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import argparse
import os
import re
import subprocess
import types

import config
import convos
import ghx
import gitx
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
from nodes import deliver, provision, tools, tree, wake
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
    name = a.from_name or roster.place_name(cwd, sid, ports) or found_name
    return sid, name, {"name": name, "account": a.from_account or found_account, "session": sid, "place": cwd}


def _inbox_company(inbox, companies, ports):
    """受信箱 inbox を持つ会社（companies の 1 つ）。無ければ None。"""
    for c in companies:
        common = ports.git.common_dir(c["root"])
        if common and os.path.realpath(deliver.inbox_of(common)) == os.path.realpath(inbox):
            return c
    return None


def note_gates(ports, settings, companies, here_root, dest, payload):
    """足し（--note）のゲート: 打った場所の会社（here_root がルートの会社）と、足す先の会社（dest。順番待ちの在る会社か、タスクを
    受けている部署の会社）の会社の形の頭の note_check を、その会社の origin の既定のブランチの中身で走らせる（--ask の ask_check と同じ
    場所の作り方）。同じ会社は 1 度だけ。payload に from_company・to_company・side（from か to）・version を足して標準入力に渡す。
    (止めた訳の並び, 注記の並び)。止めた訳が空なら通した。会社の足しの決まり（my_notes の「## 持ち主の言葉」「## 司令塔の見立て」の
    見出しの印）を、その会社のフックが見えない所（ほかの会社の会話・フックの外・変数を挟んだコマンド）から打った足しにも効かせる
    （タスク 6b548f）。"""
    here = next((c for c in companies if here_root and os.path.realpath(c["root"]) == os.path.realpath(here_root)), None)
    sides = [(dest, "to")] + ([(here, "from")] if here is not None and (dest is None or here["root"] != dest["root"]) else [])
    bad, said_all = [], []
    for company, side in sides:
        if company is None:
            continue
        try:
            info = tree.read_info(company["root"], settings, ports.git)
        except (gitx.GitError, OSError) as e:   # 会社の形を読めなければ、検査を緩めないように足さない
            bad.append(f"会社 {company['name']} の会社の形を読めないので、足しのゲート（note_check）を確かめられず足さない（{e}）")
            continue
        shape = roleload.load(info["path"], info["text"])
        if shape["note_check_bad"]:
            bad.append(f"会社 {company['name']} の会社の形の note_check の形が違うので、検査を緩めないように足さない（{shape['note_check_bad']}）")
            continue
        check = shape["note_check"]
        if not check:
            continue
        given = {**payload, "from_company": here["name"] if here else None, "to_company": dest["name"] if dest else None,
                 "side": side, "version": installed.plugin_version()}
        try:
            with tools.place(company["root"], ports.git) as (place, said):
                code, out = deliver.gate(check, place, given, subprocess.run)
        except (gitx.GitError, OSError) as e:
            code, out, said = 1, str(e), None
        if said:
            said_all.append(said)
        if code != 0:
            bad += [f"会社 {company['name']} の足しのゲート（会社の形の note_check: {check}）が通さなかった（終了の値 {code}）"] \
                + [f"  {x}" for x in out.splitlines()]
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
    wakequeue.put_back({**item, "line": f"{item.get('line') or wake.wake_text([item])}\n{line}",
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
    dest_common = ports.git.common_dir(company["root"])
    dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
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
    status, detail = "noticed", _say_handoff(dept, heard, pane, False, dest_inbox, place_dir, n.accounts, ports, n.sessions,
                                             company["root"])
    queues.log_each([n.inbox, dest_inbox, dept["attrs"].get("boss-inbox")],
                    {"id": n.note_id, "kind": "note", "ask": a.note, "at": ports.now(), "status": status, "detail": detail, "from": n.by,
                     "to": {"company": company["name"], "name": dept["attrs"].get("name"), "path": dept["path"], "pane": pane,
                            "wake": to}, "file": path, **n.via})
    print("\n".join(notes + [f"足し {n.note_id} → {where}（タスク番号 {a.note}）  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 本文: {path}"]))
    return 0


SAY_PR = re.compile(r"^(?:(?P<company>.+)/)?#(?P<number>\d+)$")   # --say の宛先の「#番号」か「会社/#番号」（PR の番号）


SAY_COMMAND = re.compile(r"^/[A-Za-z][\w:-]*(?:\s|$)")   # --say が断る、会話のコマンドの形（/model・/exit。名前の後に / が続くパスは当たらない）


def say_line(say_id, sender, text, file):
    """返事の要らない知らせ（--say）を、宛先の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"知らせです（{sender} から。タスク番号 {say_id}）: {body} "
            "返事は要らない（今の作業に入れて続ける。返すことがあれば、受けているタスクの結果報告に書くか、--ask で頼む）。")


def _say_target(a, ports, cwd, cfg, companies, settings):
    """--say の宛先から (会社, 部署の 1 行（tree.build の物）)。当たらなければ DeliverError。引く順は、PR の番号（「#番号」か
    「会社/#番号」。その PR のブランチの作業場）、部署の名前・前の名前・「会社/名前」・会社の名前（その会社の窓口。deliver_target.find_target）、
    作業場のブランチの名前（--pr・--issue で開いた、役の無い会話の作業場も引ける）。役で当たって立っている部署が無いときは止める
    （--say は部署を立てない）。"""
    common = ports.git.common_dir(cwd)
    here_root = gitx.root_of(common) if common else None
    target = a.say.strip()
    pr = SAY_PR.match(target)
    if pr:
        name = pr.group("company")
        pool = [c for c in companies if ((c["name"] == name or os.path.basename(os.path.normpath(c["root"])) == name) if name
                                         else here_root and os.path.realpath(c["root"]) == os.path.realpath(here_root))]
        if not pool:
            raise deliver_target.DeliverError(f"「{target}」の会社が {term.NAME} に開いていない" + (
                "" if name else "（ほかの会社の PR なら「会社/#番号」で宛てる）"))
        company = deliver_target.one_company(pool, pool[0]["name"])
        if cfg is None:
            raise deliver_target.DeliverError(f"設定を読めないので、PR #{pr.group('number')} のリポジトリを決められない"
                                       "（部署の名前かブランチの名前で宛てる）")
        try:
            info = ports.pr_info(config.repo_at(cfg, company["root"], ports.origin), int(pr.group("number"))) or {}
        except ghx.GhError as e:
            raise deliver_target.DeliverError(f"PR #{pr.group('number')} を読めない（{e}）") from e
        if info.get("fork"):
            # fork の PR のブランチの名前は別のリポジトリの物で、この会社の同じ名前のブランチ（main など）と取り違える
            raise deliver_target.DeliverError(f"PR #{pr.group('number')} は fork の PR で、ブランチの名前から作業場を引けない"
                                       "（開いた作業場のブランチの名前で宛てる）")
        head = info.get("head")
        hits = [d for d in company["departments"] if head and d.get("branch") == head]
        if len(hits) != 1:
            raise deliver_target.DeliverError(f"PR #{pr.group('number')} のブランチ {head or '-'} の作業場が {company['name']} に"
                                       + ("無い（--pr で開いてから打つ）" if not hits else "2 つ以上ある"))
        return company, hits[0]
    try:
        got = deliver_target.find_target(companies, here_root, target, None, orders.current_role(settings, ports.git))
        if got["department"] is not None:
            return got["company"], got["department"]
        why = f"「{target}」の役の部署が立っていない（--say は部署を立てない。頼むなら --ask で頼む）"
    except deliver_target.DeliverError as e:
        why = str(e)
    hits = [(c, d) for c in companies for d in c["departments"] if d.get("branch") == target]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise deliver_target.DeliverError(f"ブランチ {target} の作業場が 2 つ以上ある（{'、'.join(c['name'] for c, _ in hits)}）。"
                                   "部署の名前か「会社/#番号」で宛てる")
    raise deliver_target.DeliverError(f"{why}。ブランチの名前の作業場も無い（宛先は --tree で見る）")


def _say_handoff(dept, heard, pane, plain, dest_inbox, place_dir, accounts_, ports, sessions_, source):
    """ログに置いた --say の知らせが、どう渡るか（ログの detail と画面に出す言葉）。窓には打たない。
    - 待ち受けが居れば、待ち受けが渡す。
    - 役の無い会話（--pr・--issue で開いた物）は、ターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが
      渡す（手前の会話なので、裏で起動し直せない）。
    - 窓口（本社の手前の会話）は、ターンの終わりに張られる待ち受けが渡す（裏で起動し直せない）。席の会話がもう居なければ、そうは
      ならないので、vacant_desk の言葉（席に付いていない会話を再開させる待ち受けが居るか、窓に打たずに済ませる手）を返す。
    - 部署で窓に会話が居なければ、attach で戻し（revive）、戻った会話の始まりの待ち受けが渡す。
    - 部署の会話がターンの途中なら、ターンの終わりの待ち受けが渡す。手が空いていれば、裏の会話を止めて attach で起動し直し
      （restart_quiet）、戻った会話の始まりの待ち受けが渡す。起動し直せない訳が在れば、その訳と、次のターンの終わりに渡ることを返す。"""
    if heard:
        return "待ち受けが渡す"
    if plain:
        return ("待ち受けが居ない。その会話の次のターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが渡す"
                + ("（窓に会話が居ない）" if pane is None else ""))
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
    """待ち受けの居ない、生きた依頼元の会話（--deliver の依頼元）へ知らせを置く先。{company, dept, to, inbox, place, plain} か None。
    依頼元の会話は、部署の属性の会話（company.session）が sid の部署（本社の窓口を含む）か、会話の一覧の作業フォルダ（entry の cwd）の
    部署（本社は除く。本社には窓口のほかの会話も居る）で引く。宛先は、役の在る場所なら「会社/名前」、dispatch が開いた役の無い作業場なら
    場所の鍵（--say と同じ。wakenames.place_address）。役の無い本社の会話・名前の無い部署・1 つに決まらないときは None（待ち受けが張られない）。"""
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
    if not (common and place) or (attrs.get("role") and not attrs.get("name")) or (not attrs.get("role") and dept.get("head_office")):
        return None
    to = wakenames.address(company["name"], attrs["name"]) if attrs.get("role") else wakenames.place_address(place)
    return {"company": company, "dept": dept, "to": to, "inbox": deliver.inbox_of(common), "place": place, "plain": not attrs.get("role")}


def route_plan(route, pane):
    """asker_route の先へ置いた知らせが、どう渡るかの見立て（--deliver --dry-run の言葉。_say_handoff と同じ分け方）。"""
    if route["plain"]:
        return "その会話の次のターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが渡す"
    if route["dept"].get("head_office"):
        return unstick.vacant_desk(route["dept"], pane, route["inbox"], route["place"]) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居なければ attach で戻し、戻った会話の始まりの待ち受けが渡す"
    return "ターンの途中ならターンの終わりの待ち受けが渡し、手が空いていれば裏の会話を起動し直して、始まりの待ち受けが渡す"


def post_to_asker(route, ask_id, path, line, pane, accounts_, ports, sessions_, notes):
    """待ち受けの居ない依頼元の会話（asker_route）へ、結果報告の知らせをログに置き、--say と同じに待ち受けに渡させる（_say_handoff。
    窓には打たない。タスク番号 7714db）。ログの detail に書く言葉を返す。"""
    dept, inbox, place = route["dept"], route["inbox"], route["place"]
    if route["plain"] and not dept["attrs"].get(wakenames.OPENED):
        try:
            # 前の版の dispatch や手で開いた作業場には、開いた印が無い。印が無いと待ち受けが張られない（wake_hook.plain_plan）
            provision.mark(dept["path"], route["company"]["root"], {wakenames.OPENED: "deliver"}, ports.git)
        except (gitx.GitError, OSError) as e:
            notes.append(f"依頼元の作業場に待ち受けの印を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")
    convos.start_reading(inbox, place, notes)
    deliver.log(inbox, wake.notice(route["to"], ask_id, "deliver", path, line, ports.now()))
    heard = wakemark.listening(inbox, route["to"])   # 依頼元の名前（company.boss）と違う宛先の待ち受けが居れば、起動し直さない
    if not (heard or route["plain"] or dept.get("head_office")):
        pane = convos.live_window(dept, ports)   # 依頼元の窓（boss_window）は印だけで選ぶので、落ちた会話を見分け直す
    return _say_handoff(dept, heard, pane, route["plain"], inbox, place, accounts_, ports, sessions_, route["company"]["root"])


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
    """宛先の受信箱・作業場の git の場所・役の無い会話か・待ち受けの宛先。(終了の値か None, (dest_common, dest_inbox, place_dir, plain, to) か None)。
    引けない・本社の役の無い会話なら止めた行を出す。"""
    dest_common = ports.git.common_dir(company["root"])
    dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
    place_dir = ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (dest_inbox and place_dir):
        print("\n".join(notes + [f"止めた: {where} の受信箱か作業場の git の場所を引けない（知らせを置けない）"]))
        return 1, None
    plain = not attrs.get("role")
    if plain and dept.get("head_office"):
        print("\n".join(notes + [f"止めた: {where} は役の無い本社（代表の clone）で、知らせを受ける待ち受けが張られない（--desk で席に付いた窓口に宛てる）"]))
        return 2, None
    to = wakenames.place_address(place_dir) if plain else wakenames.address(company["name"], attrs.get("name"))
    return None, (dest_common, dest_inbox, place_dir, plain, to)


def _how_handed(heard, dept, pane, plain, dest_inbox, place_dir):
    """--dry-run に出す、知らせがどう渡るかの言葉。"""
    if heard:
        return "待ち受けが渡す"
    if dept.get("head_office"):
        return unstick.vacant_desk(dept, pane, dest_inbox, place_dir) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居ないので、" + ("その場所で次に始まる会話の始まりに待ち受けが渡す" if plain
                                      else "attach で戻した会話の始まりに待ち受けが渡す")
    return ("その会話の次のターンの終わりに張られる待ち受けが渡す" if plain
            else "ターンの終わりの待ち受けが渡す（手が空いた部署の会話は裏で起動し直す）")


def _mark_listening(dept, plain, dest_common, dest_inbox, place_dir, ports, notes):
    """役の無い会話の作業場に開いた印を書き、待ち受けの読み始めを決める。書けなければ notes に足す（止めない）。"""
    try:
        if plain and not dept["attrs"].get(wakenames.OPENED):
            # 前の版の dispatch が開いた作業場や手で開いた作業場には、開いた印が無い。印が無いと待ち受けが張られない（wake_hook.plain_plan）
            provision.mark(dept["path"], gitx.root_of(dest_common), {wakenames.OPENED: "say"}, ports.git)
        # 初めての待ち受けはログの終わりから読み始める。読んだ所が無ければ、知らせを足す前の終わりを書いておき、取りこぼさせない
        wakestate.start_at_end(dest_inbox, place_dir)
    except (gitx.GitError, OSError) as e:
        notes.append(f"作業場に待ち受けの印か読んだ所を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")


def say(a, ports, cwd):
    """--say <宛先>（--text か --brief）。タスクに結び付かない、返事の要らない知らせを、部署・窓口・--pr や --issue で開いた会話に届ける。
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（タスク番号 23101c。窓口が PR の会話へのタスク・再開の合図・返しを直に打って
    いた）。窓には打たず、いつも宛先の会社のログに知らせ（kind say）を足し、待ち受けが裏で渡す（_say_handoff。持ち主 2026-11-01
    「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe）。宛先は、部署なら「会社/名前」、役の無い会話なら場所の鍵
    （wakenames.place_address）。役の無い会話の作業場に開いた印（company.opened）が無ければ書く（待ち受けが張られるように）。
    コマンドの形の字（/model・/exit など）は断る（知らせの文の中に入るだけで効かず、効いたと取り違える）。打った場所と宛先の受信箱のログに kind say で残す。終了の値を返す。"""
    body = orders.text_of(a, "--say", "知らせ")
    if body is None:
        return 2
    if SAY_COMMAND.match(body.lstrip()):
        print("止めた: --say はコマンド（/model・/exit など）を送らない（知らせの文の中に入るだけで効かない）。モデル・effort を替えるなら会社の形を直して --move、"
              "部署を畳むなら --retire、PR の会話を閉じるなら dispatch を引数なしで打つ。確かめの画面（許可など）は持ち主が答える")
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2
    rc, found = _find_dest(a, ports, cwd)
    if rc is not None:
        return rc
    accounts_, sessions_, notes, company, dept = found
    inbox = deliver.inbox_of(common)
    sid, name, by = _sender(a, ports, cwd, sessions_)
    say_id = deliver.new_id(ports.now())
    where = f"{company['name']}/{dept['attrs'].get('name') or dept.get('branch') or dept['path']}"
    rc, route = _dest_route(company, dept, where, notes, ports)
    if rc is not None:
        return rc
    dest_common, dest_inbox, place_dir, plain, to = route
    heard = wakemark.listening(dest_inbox, to)
    path = os.path.join(inbox, f"{say_id}-say.md")
    line = say_line(say_id, name or "名の無い会話", body, path)
    pane = None if heard else convos.live_window(dept, ports)
    if a.dry_run:
        how = _how_handed(heard, dept, pane, plain, dest_inbox, place_dir)
        print("\n".join(notes + [f"知らせる先: {where}  ログに知らせを足す（窓には打たない。{how}）", f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, f"{say_id}-say.md", body)
    _mark_listening(dept, plain, dest_common, dest_inbox, place_dir, ports, notes)
    deliver.log(dest_inbox, wake.notice(to, say_id, wake.SAY, path, line, ports.now()))
    status, detail = "noticed", _say_handoff(dept, heard, pane, plain, dest_inbox, place_dir, accounts_, ports, sessions_,
                                             company["root"])
    queues.log_each([inbox, dest_inbox],
              {"id": say_id, "kind": "say", "at": ports.now(), "status": status, "detail": detail, "from": by,
               "to": {"company": company["name"], "name": dept["attrs"].get("name"), "branch": dept.get("branch"),
                      "path": dept["path"], "pane": pane, "wake": to}, "file": path})
    print("\n".join(notes + [f"知らせ {say_id} → {where}  {status}" + (f"（{detail}）" if detail else ""), f"- 本文: {path}"]))
    return 0
