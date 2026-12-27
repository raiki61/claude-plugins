"""結果報告の流れ（入口の dispatch.py --deliver。会社の形の設計 4.5・4.10 の 3・9.2）。

--deliver <要約のファイル>（deliver_summary）: 部署の場所から、要約の項目がそろっているかを確かめ（欠けていれば送らずに欠けた項目を返す）、
役に結果報告の検査（会社の形の deliver_check）が在れば走らせ（0 以外で終われば送らずに検査の出力を返す。deliver.gate）、
依頼元の受信箱に置き、依頼元（「依頼元の会社/company.boss」。引けなければ company.boss-session の会話）の待ち受けが居ればその
ログに知らせの 1 行を足す。居なければ、窓に打たずに依頼元の会話の宛先へログの知らせを置き、--say と同じに待ち受けに渡させる
（posts.asker_route・posts.post_to_asker）。属性に結果報告済み（company.delivered）を書く。
--for <タスク番号> を添えれば、--forward で回して閉じたタスクの依頼元（ログの forwarded の行）か、cause 付きの --ask で回した子のタスクの
元のタスクの依頼元（元のタスクの kind ask の行）へ返し、今受けているタスクは閉じない。この部署が回した行が無く、番号が前に結果報告した
タスク（company.delivered）なら、その結果報告と同じ依頼元へ、そのタスクの続きとして返す（_pick_told）。

orders.py から分けた（orders.py と landing.py が互いを import する循環を解くため。結果報告の後のメインブランチのそろえ〔deliver_close.follow_main〕が
landafter〔旧 landing〕を読む。タスク 431aaa）。Stop フック（orders.py stop）はこのファイルを読まない。
返すタスクの引き当てと写しの検査は deliver_find.py、依頼元への届け方は deliver_reach.py、送った後の閉じ方は deliver_close.py が持つ。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import subprocess
import sys
import typing

import config
import deptattrs
import endings
import gitx
import installed
import askboss
import prcheck
import relays
import says
import shaperole
import todo
import deliver_close
import deliver_find
import deliver_front
import deliver_reach
from nodes import deliver, handover, land, tools, tree

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from collections.abc import Sequence
    from companytypes import Role
    from delivertypes import Heir
    from wakequeue import Item
    from wiring import Ports
    from taskcore.wordtypes import DeliverStatus


def deliver_summary(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--deliver。終了の値を返す（2 は要約の項目が足りず送らなかった）。--for <タスク番号> なら、--forward で回して閉じたタスクか、cause
    付きの --ask で回した子のタスクの元のタスクの依頼元へ、前に結果報告したタスクならその結果報告と同じ依頼元へ返し、今受けているタスク
    （company.ask）は閉じない。
    段（_Delivery を順に渡す。どれかが終了の値を返せば、そこで止まる）: 返すタスクを決める（_pick_task）→ 要約を読む（_read_summary）→
    頭書きと見出しの形（_check_form）→ 項目と持ち主の問いの写し（_check_items）→ 依頼元の引き継ぎを読み替える（_follow_heir）→
    担当者（_check_holders）→ 結果報告の検査（_run_deliver_check）→ 依頼元が自分なら閉じる（_deliver_to_self）→ 依頼元への届け方
    （_find_reach）→ 置いて知らせる（_send_summary）。"""
    attrs = ports.attrs(cwd)
    if not attrs.role:
        print(f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。結果報告は頼まれた部署の場所から返す")
        return 2
    d = _Delivery(a, ports, cwd, attrs)
    for stage in (_pick_task, _read_summary, _check_form, _check_items, _follow_heir, _check_holders, _run_deliver_check,
                  _deliver_to_self, _find_reach):
        code = stage(d)
        if code is not None:
            return code
    return _send_summary(d)


class _Delivery:
    """--deliver の 1 回で段をまたいで持つ値。段が、決めた値をここに書いて次の段へ渡す。"""

    def __init__(self, a: argparse.Namespace, ports: Ports, cwd: str, attrs: deptattrs.Attrs) -> None:
        self.a = a
        self.dept = deliver_close.Dept(ports, cwd, ports.git.common_dir(cwd), attrs)
        self.returned = deliver_close.Returned(attrs)   # 返すタスク（_pick_task と _follow_heir が替える）
        self.told: str | None = None   # --for で前に結果報告したタスクの続きを返すときの、出す 1 行（_pick_told）
        self.text: str   # 要約のファイルの中身（_read_summary が読む）
        self.settings = config.folder_of(a.config, os.environ)
        self.the_role: Role | None = None   # 会社の形の役（_check_form が読む）
        self.report: deliver.Report   # 送る結果報告（_check_form が読む）
        self.notes: list[str] = []   # 最後に出す行の並び
        self.inbox: InboxDir | None = None   # 依頼元の受信箱（_follow_heir が引く）
        self.heir: Heir | None = None   # 引き継ぎの後継（_follow_heir が引く）
        self.reach: deliver_reach.Reach   # 依頼元への届け方（_find_reach が決める）

    @property
    def attrs(self) -> deptattrs.Attrs:
        """返すタスクと依頼元に読み替えた属性。"""
        return self.returned.attrs

    @property
    def place(self) -> str:
        """部署の作業場のルート。"""
        return self.dept.ports.git.toplevel(self.dept.cwd) or self.dept.cwd


def _pick_task(d: _Delivery) -> int | None:
    """返すタスクを決める: --for が保留のタスクなら、タスクと依頼元を保留の件の物に、回したタスクなら回した行の物に替える。--for が無ければ、今受けている
    タスクが無いか、もう結果報告したタスクなら止め、返すタスクへのまだ渡っていない足しが在れば渡して止める（says.hand_untold）。止めるなら終了の値。"""
    attrs = d.attrs
    for_ask = getattr(d.a, "for_ask", None)
    shelved = next((p for p in endings.parked_of(attrs) if p["id"] == for_ask), None) if for_ask else None
    if shelved:
        # 保留にしたタスク（--wait --park）へ返す: タスクと依頼元を保留の件の物に替える（今受けているタスクは閉じない）
        d.returned = deliver_close.Returned(attrs.over({"ask": shelved["id"], **{k: shelved.get(k) for k in askboss.BOSS_KEYS}}), for_ask, shelved)
    elif for_ask:
        return _pick_for(d, for_ask)
    elif not attrs.ask and endings.parked_of(attrs):
        print("止めた: 今受けているタスクが無い。保留にしたタスク（" + "、".join(p["id"] for p in endings.parked_of(attrs))
              + "）へ返すなら、その番号を --for に渡す")
        return 2
    elif getattr(d.a, "again", False) and attrs.delivered != attrs.ask:
        print(deliver_find.again_unsure(attrs))
        return 2
    elif attrs.ask and attrs.delivered == attrs.ask and not getattr(d.a, "again", False):
        print(deliver_find.delivered_already(attrs))
        return 2
    return says.hand_untold(d.dept.ports, d.dept.cwd, d.returned.ask_id, d.a.dry_run)   # --for の回した先へ返す回は上で抜ける（その足しは --note が回した先へ回す）


def _pick_for(d: _Delivery, for_ask: AskId) -> int | None:
    """--for <タスク番号>（保留のタスクでない物）: --forward で回して閉じたタスクの forwarded の行か、cause 付きの --ask で回した子の
    タスクの行を引き、タスクと依頼元をその行の物に替える。この部署が回した行を引けず、番号がこの部署が最後に結果報告したタスク
    （company.delivered。今のタスクでない物）なら、その結果報告の続きとして返す（_pick_told）。どれでもなければ止めて 2。
    引く順は回した行が先: 番号が回した行と前の結果報告の両方に当たるときは、回した行の返し（for の付いた行）にする。"""
    git, common, attrs = d.dept.ports.git, d.dept.common, d.attrs
    record = deliver_find.forwarded_ask(deliver.inbox_of(common), for_ask) if common else None
    # 引くのはこの部署が出したタスクの行（forwarded・cause 付きの ask）で、この会社の受信箱に書くので、結果報告の行を引く起点（place_inboxes）は使わない
    rows = todo.inboxes_from([deliver.inbox_of(common)], git.common_dir)[1] if common else []
    caused = None if record else deliver_find.caused_ask(rows, for_ask)
    record = record or caused
    why = deliver_find.sent_elsewhere(record, rows, for_ask, attrs, d.place) if record else None
    if (not record or why) and for_ask == attrs.delivered and for_ask != attrs.ask:
        return _pick_told(d, for_ask)   # ほかの部署が回した行は、この部署の返し先でない
    if why:
        print(why)
        return 2
    if not record:
        print(f"止めた: タスク番号 {for_ask} を回した行がログに無い（この会社の受信箱の kind forwarded の行も、cause 付きの kind ask の行と"
              "その元のタスクの行も無い）。--for には、--ask … --forward で回した元の番号か回した先の番号、または cause 付きの --ask で"
              "回した子の番号かその元の番号を渡す")
        return 2
    if caused and record["id"] not in deliver.closed_ids(rows):
        # 依頼元への知らせの行は元の番号を閉じたと読まれる。元のタスクを受けている部署がまだ結果報告していないなら、その結果報告で返す
        print(f"止めた: タスク番号 {for_ask} の元のタスク（タスク番号 {record['id']}）がまだ結果報告されていない。--for は元のタスクを結果報告した後に"
              "届いた子のタスクの答えを返す口なので、答えは元のタスクの結果報告に含めて返す")
        return 2
    d.returned = deliver_close.Returned(deliver_find.for_attrs(attrs, record), for_ask)
    return None


def _pick_told(d: _Delivery, for_ask: AskId) -> int | None:
    """--for に、この部署が最後に結果報告したタスク（company.delivered）を渡し、その後に別のタスクを受けているとき: 結果報告したタスクの続きを、
    その結果報告と同じ依頼元へ返す（--again と同じく、そのタスクへの 2 通目の結果報告としてログに書く）。依頼元は、属性が今のタスクの物に
    書き替わっているので、ログのそのタスクの結果報告の行（この作業場から出した最後の物）の宛先から引く。今受けているタスクは閉じない。
    引けなければ止めて 2。"""
    attrs = d.attrs
    starts = deliver.place_inboxes(d.dept.common, attrs)
    rows = todo.inboxes_from(starts, d.dept.ports.git.common_dir)[1] if starts else []
    record = deliver_find.told_ask(rows, for_ask, attrs, d.place)
    if not record:
        print(f"止めた: タスク番号 {for_ask} をこの作業場から結果報告した行が、たどれる受信箱のログに無い（返す先の依頼元を引けない）。"
              "依頼元へは --say <依頼元の宛先> --text <知らせ> で知らせる")
        return 2
    # for_ask は渡さず、2 通目の結果報告として書く（--for の返しの行にしない）。今のタスクを閉じないのは closed_marks が見る
    d.returned = deliver_close.Returned(deliver_find.for_attrs(attrs, record))
    d.told = f"タスク番号 {for_ask}（前に結果報告したタスク）の続きとして返す" + (f"。今受けているタスク {attrs.ask} は閉じない" if attrs.ask else "")
    return None


def _read_summary(d: _Delivery) -> int | None:
    """要約のファイル（- なら標準入力）を読む。読めなければ止めて 2。"""
    a = d.a
    try:
        d.text = sys.stdin.read() if a.deliver == "-" else \
            pathlib.Path(os.path.expanduser(a.deliver)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"止めた: 要約のファイルを読めない（{e}）")
        return 2
    return None


def _refuse(lines: list[str]) -> int:
    """要約を送らずに止まる（直しと打ち直しを分けさせる REDO を最後の行に出す）。"""
    print("\n".join(lines + [deliver_front.REDO]))
    return 2


def _check_form(d: _Delivery) -> int | None:
    """会社の形から役を読み、要約の頭書き（機械が読むフィールド）と見出しの形を確かめる。違えば送らずに 2。"""
    ports, common, role_name = d.dept.ports, d.dept.common, d.attrs.role
    assert role_name is not None   # 役の無い場所は deliver_summary が止める
    d.the_role, problems = shaperole.shape_role(gitx.root_of(common) if common else None, d.settings, role_name, ports.git)
    required = deliver.required_items(d.the_role)
    data, body, bad = deliver_front.front(d.text)
    bad += deliver_front.front_problems(data, deliver_front.DELIVER_FIELDS)
    items = deliver.parse(body, set(required) | set(deliver.DEFAULT_ITEMS))
    if deliver.PREAMBLE in items:
        bad.append("最初の見出しの前に字がある（どの項目にも入らないので送れない）。見出しの下に移す")
    if deliver.OPEN in items:
        bad.append(deliver_front.OPEN_IN_BODY)
    if deliver.REVIEW in items and (deliver.REVIEW in required or "review" in data):
        bad.append(deliver_front.REVIEW_IN_BODY)   # 「見直し」を求めない役が、決まった項目の外の見出しとして書いた物は通す
    if bad:
        return _refuse(["送らなかった: 要約の頭書き（機械が読むフィールド）か見出しの形が違う"] + [f"  {x}" for x in bad] + [deliver_front.DELIVER_FORMAT])
    d.report = deliver.Report(ports.branch(d.dept.cwd), items, required, data.get("open"), data.get("review"))
    d.notes = list(problems) + ([d.told] if d.told else [])
    return None


def _check_items(d: _Delivery) -> int | None:
    """持ち主の問いの写しを元の問いに結び、頭書きの open と review を項目に書き、ブランチの項目を埋めて、必須の項目と役の
    ゲートの鍵を確かめる。足りなければ送らずに 2。"""
    items, required, branch = d.report.items, d.report.required, d.report.branch
    bad = deliver_find.copy_problems(d.report.questions, d.attrs, d.dept.ports, d.dept.cwd)   # of を束の id に引くので、要約の本文とログの holders を作るより前に見る
    if bad:
        return _refuse(["送らなかった: 持ち主の問いの写しを元の問いに結べない（同じ問いを 2 か所で持つと、片方を閉じても片方が残る）"]
                       + [f"  {x}" for x in bad] + [deliver_front.DELIVER_FORMAT])
    _head_items(d.report)
    if deliver.BRANCH_ITEM in required and not items.get(deliver.BRANCH_ITEM) and branch:
        items[deliver.BRANCH_ITEM] = branch
    missing = deliver.check(items, required)
    why = shaperole.gate_keys(d.the_role, "送らなかった")
    if why:
        return _refuse(d.notes + [f"送らなかった: {why}"])
    if missing:
        return _refuse(d.notes + ["送らなかった: 要約に足りない項目がある: " + "、".join(missing),
                                f"- 必須の項目（{d.attrs.role}）: " + "・".join(required)
                                + f"。{deliver.OPEN}の外は見出し（## 結論）で書く。結論は 3 行以内、決め手には原典の URL",
                                deliver_front.DELIVER_FORMAT])
    if seen := _pr_check_line(d):
        items[prcheck.ITEM] = seen
    return None


def _head_items(report: deliver.Report) -> None:
    """頭書きの open と review を、要約の項目に書く。"""
    if report.questions is not None:
        report.items[deliver.OPEN] = deliver_front.render_open(report.questions)
    if report.review is not None:
        report.items[deliver.REVIEW] = deliver_front.render_review(report.review)


def _pr_check_line(d: _Delivery) -> str | None:
    """取り込み方 pr の会社（main へは人のレビューの後に入れる）で、会社の形に pr_check が在り、部署のブランチにメインブランチより先の commit が
    在れば、それを走らせた結果の文（prcheck.result）。部署が書いた字でなく機械が確かめるので、窓口は結果報告のこの項目で見る。
    [land] に誤りが在れば、確かめていないと書く。ほかの会社・先の commit の無いブランチは None。通らなくても結果報告は止めない。"""
    g = d.dept.ports.git
    if not d.dept.common or not d.report.branch:
        return None
    info = tree.read_info(gitx.root_of(d.dept.common), d.settings, g)
    rules = land.read_rules(info.get("path"), d.attrs.role, info.get("text"))
    if rules["problems"]:
        return "確かめていない: 会社の形の [land] を読めない（" + " / ".join(rules["problems"]) + "）"
    if rules["mode"] != "pr" or not rules["pr_check"]:
        return None
    place = d.place
    try:
        base = "origin/" + (rules["main"] or g.default_branch(place))
    except gitx.GitError:
        return None
    head = g.rev(place, "HEAD")
    if not head or g.is_ancestor(place, head, base):
        return None
    return prcheck.result(rules["pr_check"], place, base, head)[1]


def _follow_heir(d: _Delivery) -> int | None:
    """依頼元の部署が --handover で受け持ちを移していれば、依頼元を後継に読み替える。止めない。"""
    attrs = d.attrs
    inbox = d.inbox = attrs.boss_inbox
    heir = handover.successor(deliver.records(inbox), {"name": attrs.boss, "session": attrs.boss_session,
                                                       "account": attrs.boss_account, "pane": attrs.boss_pane},
                              attrs.ask) if inbox and os.path.isdir(inbox) else None
    path = heir.get("path") if heir else None
    if path and os.path.isdir(path):
        heir = handover.renamed(heir, d.dept.ports.attrs(path))   # 後継が後で名前を替えていれば、今の名前で返して検査する
    d.heir = heir
    if heir:
        # 依頼元の部署が --handover で受け持ちを移した: 後継へ返す（前の会話の窓に打ち込まない。nodes/handover.py）。担当者の検査と
        # 結果報告の検査より前に読み替える（依頼元が持つ疑問は後継が持つ。--for・保留のタスクへの返しも、タスクと依頼元を替えた後に読み替える）
        d.notes.append(f"依頼元 {attrs.boss or '-'} は引き継ぎ {heir['via']} で {heir['name']} へ移ったので、{heir['name']} へ返す")
        d.returned = dataclasses.replace(d.returned, attrs=attrs.over({"boss": heir["name"], "boss-session": heir["session"],
                                                                        "boss-account": heir["account"], "boss-pane": heir["pane"]}))
    return None


def _check_holders(d: _Delivery) -> int | None:
    """役に holders が有れば、未解決の質問の担当者（と、担当者に書いたタスク番号がログに在るか）を確かめる。足りなければ送らずに 2。"""
    relays = d.the_role.get("holders") if d.the_role else None
    if relays is None:
        return None
    heir, questions = d.heir, d.report.questions
    # 後継が中継の会話（holders）でも、移すより前に前の部署が頼んだこのタスクでは依頼元として担当者に書ける（ほかのタスクでは書けない）
    own = [r for r in relays if not heir or r != heir["name"]]
    bad = deliver_front.holder_problems(questions, own, d.attrs.boss) + deliver.unsure_problems(d.report.items)
    if not bad and any(deliver_front.ASK_ID.fullmatch((q.get("holder") or "").strip()) for q in questions or []):
        bad = deliver_front.unknown_asks(questions, deliver_find.ledger_asks(d.attrs, d.dept.ports, d.dept.cwd))
    if bad:
        return _refuse(d.notes + ["送らなかった: 未解決の質問の担当者が足りない（役の holders の検査）"] + [f"  {x}" for x in bad]
                       + [deliver_front.DELIVER_FORMAT])
    return None


def _run_deliver_check(d: _Delivery) -> int | None:
    """役に結果報告の検査（deliver_check）が在れば作業場で走らせる。0 以外で終われば送らずに 2。"""
    check = d.the_role.get("deliver_check") if d.the_role else None
    if not check:
        return None
    attrs, report, place = d.attrs, d.report, d.place
    code, out = deliver.gate(check, place, {"role": attrs.role, "ask": attrs.ask, "boss": attrs.boss, "branch": report.branch, "place": place,
                                            "items": report.items, "open": report.questions or [], "summary": report.text(),
                                            "version": installed.plugin_version()},
                             subprocess.run)
    if code != 0:
        return _refuse(d.notes + [f"送らなかった: 結果報告の検査が通らなかった（終了の値 {code}）: {check}"]
                       + [f"  {x}" for x in out.splitlines()]
                       + [f"- 検査の台本 {x} がこの作業場に無い（会社の形は origin のメインブランチから読むが、検査は作業場で走る）。"
                          "ブランチをメインブランチの上にリベースしてから（git fetch origin && git rebase origin/main）打ち直す"
                          for x in deliver.absent_files(check, place)]
                       + [f"- 検査は会社の形の役 {attrs.role} の deliver_check。上の訳を直す"])
    d.notes.append(f"結果報告の検査が通った: {check}")
    return None


def _deliver_to_self(d: _Delivery) -> int | None:
    """依頼元がこの部署自身なら、知らせずに閉じる（deliver_self）。そうでなければ None。"""
    dept = d.dept
    if dept.common and d.inbox and deliver_close.to_self(dept.mine, d.attrs, deliver.inbox_of(dept.common)):
        return deliver_close.deliver_self(d.a, dept, d.returned, d.report, d.notes)
    return None


def _find_reach(d: _Delivery) -> int | None:
    """依頼元への届け方を決める（deliver_reach.find）。決められなければ、訳はもう出ているので 1。"""
    reach = deliver_reach.find(d.a.config, d.dept.ports, d.attrs, d.inbox, d.notes)
    if not reach:
        return 1
    d.reach = reach
    return None


def _send_summary(d: _Delivery) -> int:
    """要約を依頼元の受信箱に置き、決めた届け方で知らせて、ログに結果報告の行を書く。--dry-run なら見立てを出すだけ。終了の値。"""
    ports, cwd, attrs, ask_id, report, reach = d.dept.ports, d.dept.cwd, d.attrs, d.returned.ask_id, d.report, d.reach
    sender = attrs.name or os.path.basename(os.path.normpath(cwd))
    file_id = deliver.new_id(ports.now())   # 結果報告ごとに別のファイル（打ち直しで前の要約を消さない）
    target = os.path.join(reach.inbox, f"{file_id}-deliver.md")
    line = deliver.deliver_line(ask_id, sender, report, target) + relays.relay_hint(reach.inbox, ask_id)
    if d.a.dry_run:
        print("\n".join(d.notes + [f"送り先: {attrs.boss or '-'}  {reach.plan()}", f"受信箱: {target}", f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(reach.inbox, os.path.basename(target), report.text())
    status, detail = reach.tell(ask_id, path, line, ports, d.notes)
    deliver.log(reach.inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": ports.now(), "status": status, "detail": detail,
                              "from": {"name": attrs.name, "account": attrs.account, "session": attrs.session,
                                       "branch": report.branch, "place": cwd},
                              "to": {"name": attrs.boss, "account": attrs.boss_account, "session": reach.sid, "pane": reach.pane,
                                     "wake": reach.wake},
                              "file": path, "holders": deliver_front.holders_of(report.questions), "review": report.review,
                              **d.returned.row_fields()})
    return _close_out(d, status, [f"結果報告 {file_id} → {attrs.boss or '依頼元'}  {status}" + (f"（{detail}）" if detail else ""),
                                  f"- 要約: {path}"])


def _close_out(d: _Delivery, status: DeliverStatus, said: list[str]) -> int:
    """届いたら結果報告済みの印を書き、代表の clone のメインブランチをそろえ、結果 said を注記の後に出す。終了の値。"""
    notes, dept = d.notes, d.dept
    notes += deliver_close.sent_to(dept, d.reach.inbox)
    delivered = status in ("sent", deliver_close.POSTED, deliver_close.OUTSIDE)
    if delivered:
        notes += deliver_close.closed_marks(dept, d.returned)
    if dept.common:
        notes += deliver_close.follow_main(gitx.root_of(dept.common), d.settings, d.attrs.role, dept.ports.git)
    if status == deliver_close.POSTED:
        notes.append("依頼元の会話が見つからないか、待ち受けが張られない会話なので、要約と知らせを依頼元の受信箱に置いて結果報告済みにした（次のタスクを受けられる）。"
                     "依頼元の代わりに読む人（窓口など）が要れば、受信箱のログのこの行から要約を渡す")
    elif status != "sent":
        notes.append("要約は受信箱に置いたが、依頼元に知らせられなかったので結果報告済みにしない。依頼元が分かる形（依頼元の会話が一覧に見える・依頼元の名前が在る）になったら打ち直す")
    print("\n".join(notes + said))
    return 0 if delivered else 1


def gate_queued(queue: Sequence[Item], the_role: Role | None, to: str, root: str, ports: Ports) -> list[str]:
    """順番待ちの件（wakequeue.queued の並び）を、受ける部署（宛先 to。「会社/名前」）の役の ask_check で確かめる（--ask と同じ検査を、
    --handover が後継の役で回す）。通らない件の訳の並び。"""
    check = the_role.get("ask_check") if the_role else None
    if not the_role or not check or not queue:
        return []
    bad: list[str] = []
    try:
        with tools.place(root, ports.git) as (place, _):
            for q in queue:
                try:
                    if q["file"] is None:
                        raise TypeError("本文のファイルの場所が無い")
                    with open(q["file"], encoding="utf-8") as f:
                        body = f.read()
                except (OSError, KeyError, TypeError) as e:
                    bad.append(f"順番待ちの {q.get('id')} の本文を読めない（{e}）")
                    continue
                data = deliver_front.front(body)[0]
                code, out = deliver.gate(check, place, {"to": to, "role": the_role.get("name"), "body": body,
                                                        "ask": q["id"], "type": deliver_front.ask_type_of(data),
                                                        "from": (q.get("marks") or {}).get("boss-session"),
                                                        "version": installed.plugin_version()}, subprocess.run)
                if code != 0:
                    bad.append(f"順番待ちの {q['id']} が後継の役の ask_check（{check}）を通らない（終了の値 {code}）: "
                               + " / ".join(out.splitlines()[-3:]))
    except (gitx.GitError, OSError) as e:
        bad.append(f"後継の役の ask_check を走らせる場所を作れなかった（{e}）")
    return bad
