"""返事の要らない知らせ（入口の dispatch.py --say）と、頼んだ後の足し・変更（--note）。どちらも宛先の会社のログに知らせを置き、
会話に渡すのは posts.py（handoff）に任せる。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import re
import subprocess
import typing

from kit import filex
import convos
import gitx
import inboxio
import installed
import askflow
import posts
import queues
import roleload
import roster
import deliver_target
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, tools, tree, wake
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, SessionId
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Mapping
    from companytypes import Company, Department
    from porttypes import Sessions
    from taskcore.viewtypes import LogRow, RowParty
    from wiring import Ports
    from waketypes import ItemNote
    from taskcore.wordtypes import NoteStatus, ToldStatus

    _Dest = tuple[convos.Talks, list[str], Company, Department]   # 引けた宛先: 会話を戻す材料・注記・会社・部署


def note_line(ask_id: AskId, note_id: AskId, sender: str, text: str, file: str) -> str:
    """今受けているタスクへの足しを、部署の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"タスクの足しです（タスク番号 {ask_id} への、{sender} から。足しの番号 {note_id}）: {body} "
            "今のタスクの進め方に入れて続ける（足しに別の結果報告はしない。今のタスクの結果報告にまとめる。中止なら、そこで止めて、"
            "どこまで済んだかを結果報告で返す）。")


def _sender(a: argparse.Namespace, ports: Ports, cwd: str, sessions_: Sessions) -> tuple[SessionId | None, str | None, RowParty]:
    """--note と --say を打った会話の (会話の id, 名前, ログの by)。名前は --from-name、打った場所の部署の名前、会話の一覧の名前の順。
    アカウントは --from-account、無ければ会話の一覧で引いた物。"""
    sid = chat.session_of(ports.env)
    found_account, found_name = ports.caller(sessions_)
    name = inboxio.requester_name(getattr(a, "via", None), a.from_name, sid) or roster.place_name(cwd, sid, ports) or found_name
    return sid, name, {"name": name, "account": a.from_account or found_account, "session": sid, "place": cwd}


def _inbox_company(inbox: InboxDir, companies: Iterable[Company], ports: Ports) -> Company | None:
    """受信箱 inbox を持つ会社（companies の 1 つ）。無ければ None。"""
    for c in companies:
        common = ports.git.common_dir(c["root"])
        if common and filex.same(deliver.inbox_of(common), inbox):
            return c
    return None


def _company_at(root: str | None, companies: Iterable[Company]) -> Company | None:
    """ルートのフォルダが root の会社（companies の 1 つ）。無ければ None。"""
    return next((c for c in companies if root and filex.same(c["root"], root)), None)


def _company_gate(ports: Ports, settings: str, company: Company, side: str, payload: Mapping[str, object]) -> tuple[list[str], str | None]:
    """note_gates の会社 1 つ分（side は company が足す先の to か、打った場所の from か。検査に渡す payload に足す）。(止めた訳の並び, 注記か None)。"""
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
    given = {**payload, "side": side, "version": installed.plugin_version()}
    try:
        with tools.place(company["root"], ports.git) as (place, said):
            code, out = deliver.gate(check, place, given, subprocess.run)
    except (gitx.GitError, OSError) as e:
        code, out, said = 1, str(e), None
    if code == 0:
        return [], said
    return [f"会社 {company['name']} の足しのゲート（会社の形の note_check: {check}）が通さなかった（終了の値 {code}）"] \
        + [f"  {x}" for x in out.splitlines()], said


def note_gates(ports: Ports, settings: str, here: Company | None, dest: Company | None, payload: Mapping[str, object]) -> tuple[list[str], list[str]]:
    """足し（--note）のゲート: 打った場所の会社（here。会社の一覧に無ければ None）と、足す先の会社（dest。順番待ちの在る会社か、タスクを
    受けている部署の会社）の会社の形の頭の note_check を、その会社の origin の既定のブランチの中身で走らせる（--ask の ask_check と同じ
    場所の作り方）。同じ会社は 1 度だけ。payload に from_company・to_company・side（from か to）・version を足して標準入力に渡す。
    (止めた訳の並び, 注記の並び)。止めた訳が空なら通した。会社の足しの決まり（my_notes の「## 持ち主の言葉」「## 司令塔の見立て」の
    見出しの印）を、その会社のフックが見えない所（ほかの会社の会話・フックの外・変数を挟んだコマンド）から打った足しにも効かせる
    （タスク 6b548f）。"""
    payload = {**payload, "from_company": here["name"] if here else None, "to_company": dest["name"] if dest else None}
    sides = [(dest, "to")] + ([(here, "from")] if here is not None and (dest is None or here["root"] != dest["root"]) else [])
    bad, said_all = [], []
    for company, side in sides:
        if company is None:
            continue
        refused, said = _company_gate(ports, settings, company, side, payload)
        bad += refused
        if said:
            said_all.append(said)
    return bad, said_all


def note(a: argparse.Namespace, ports: Ports, cwd: str, out: dict[str, str] | None = None) -> int:
    """--note <タスク番号>（--text か --brief）。タスク番号のタスクに、変更・足し・中止を届ける。順番待ちに積まれていれば、その件に足しを
    添える（渡すときにタスクの 1 行と一緒に出る）。部署が今受けている（未結果報告の）タスクなら、宛先の会社のログに足しの知らせ
    （kind note）を足し、部署の待ち受けが渡す（--say と同じ posts.handoff。ターンの途中ならターンの終わりの待ち受けが渡し、待ち受けが
    居なければ窓の無い会話は attach で戻し、手が空いた会話は裏で起動し直して、会話の始まりの待ち受けが渡す）。部署の窓には打たない
    （持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・d70b23）。打った場所・依頼元・宛先の
    受信箱のログに kind note で残す。終了の値を返す。a.given_id は外から渡した足しの番号（API の本文の id。送り直しを 1 つにする）、
    a.via は API から来た印（行の直下に via を書く）。out を渡せば、足しの番号を id に書く（API の値を返す入口が読む）。
    段: 打った場所と足しの番号を決める（_note_start）→ 順番待ちの件に添える（_note_queued）→ 回して閉じたタスクなら回した先へ
    打ち直す（_note_forwarded）→ 受けている部署のログに知らせを置く（_note_held）。"""
    n = _note_start(a, ports, cwd, out)
    if isinstance(n, int):
        return n
    item, more = queues.find_queued(a.note, a.config, ports, cwd, n.survey.companies)
    n.survey.notes.extend(more)
    if item is not None:
        return _note_queued(n, item)
    held = [(c, d) for c in n.survey.companies for d in c["departments"] if d["attrs"].ask == a.note]
    if not held or held[0][1]["attrs"].delivered == a.note:
        code = _note_forwarded(n, out)
        if code is not None:
            return code
    if not held:
        print("\n".join(n.survey.notes + [f"止めた: タスク番号 {a.note} はどの部署も受けておらず、どの順番待ちにも無い（会社が {term.NAME} に開いているか、"
                                   "タスク番号を確かめる）"]))
        return 2
    return _note_held(n, *held[0])


@dataclasses.dataclass(frozen=True)
class _By:
    """足しを打った会話: 会話の id（sid）・名前（name。無ければ None）・ログの行の from に書く物（row）。"""
    sid: SessionId | None
    name: str | None
    row: RowParty


@dataclasses.dataclass(frozen=True)
class _Note:
    """1 つの足し（--note）: 打った引数 a と場所 caller、見渡した会社と部署 survey（注記もここに足す）、打った場所の共通の .git common、
    本文 body、足しの番号 id、打った会話 by。"""
    a: argparse.Namespace
    caller: posts.Caller
    survey: roster.Survey
    common: str
    body: str
    id: AskId
    by: _By

    @property
    def inbox(self) -> InboxDir:
        """打った場所の会社の受信箱。"""
        return deliver.inbox_of(self.common)

    def gates(self, company: Company | None, name: str | None, role: str | None) -> tuple[list[str], list[str]]:
        """足しのゲート（note_gates）を、足す先の会社 company・部署の名前 name・役 role で通す。(止めた訳の並び, 注記の並び)。"""
        companies = self.survey.companies
        return note_gates(self.caller.ports, self.survey.settings, _company_at(gitx.root_of(self.common), companies), company,
                          {"note": self.id, "ask": self.a.note, "body": self.body, "from": self.by.name, "from_session": self.by.sid,
                           "to": name, "role": role})

    def line(self, path: str) -> str:
        """会話に渡す 1 行（本文のファイルは path）。"""
        return note_line(self.a.note, self.id, self.by.name or "名の無い会話", self.body, path)

    def row(self, status: NoteStatus, path: str, more: LogRow | None = None) -> LogRow:
        """ログに残す kind note の行。more は、届けた後に足すフィールド（届け方と宛先）。API から来た足しは、行の直下に via を書く。"""
        row: LogRow = {"id": self.id, "kind": "note", "ask": self.a.note, "at": self.caller.ports.now(), "status": status, "from": self.by.row,
                       "file": path}
        row.update(more or {})
        if getattr(self.a, "via", None):
            row["via"] = self.a.via
        return row


def _note_start(a: argparse.Namespace, ports: Ports, cwd: str, out: dict[str, str] | None) -> int | _Note:
    """--note の始まり: 足しの本文・打った場所の受信箱・会社の一覧・打った会話・足しの番号を読む。
    止めるときは終了の値、続けるなら段をまたいで使う値（_Note）を返す。"""
    body = askflow.text_of(a, "--note", "足し")
    if body is None:
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2
    try:
        survey = roster.survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    sid, name, by = _sender(a, ports, cwd, survey.sessions)
    note_id = getattr(a, "given_id", None) or deliver.new_id(ports.now())
    if out is not None:
        out["id"] = note_id
    return _Note(a, posts.Caller(ports, cwd, a.config), survey, common, body, note_id, _By(sid, name, by))


def _note_queued(n: _Note, item: wakequeue.Found) -> int:
    """順番待ちに在るタスクへの足し: 足しのゲートを通し、順番待ちの件の 1 行に足しを添えて積み直す。終了の値。"""
    a, ports, notes = n.a, n.caller.ports, n.survey.notes
    bad, said = n.gates(_inbox_company(wakequeue.inbox_of(item), n.survey.companies, ports), None, None)
    notes += said
    if bad:
        print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
        return 2
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.note} は順番待ち（{os.path.dirname(item['path'])}）に在る。渡すときの 1 行に足しを添える"]))
        return 0
    path = deliver.put(n.inbox, f"{n.id}-note.md", n.body)   # 件が指す前に書く
    line = n.line(path)
    told: ItemNote = {"id": n.id, "file": path, "from": n.by.name or "名の無い会話", "at": ports.now()}
    # 足しの行は件の added に足し、渡す側が件の 1 行の後ろに並べる（deliver.queued_text。件の 1 行の返し方は渡す側が組む）
    if not wakequeue.edit(item, lambda now: {**now, "added": [*(now.get("added") or []), line], "notes": [*(now.get("notes") or []), told]}):
        print("\n".join(notes + [f"止めた: タスク番号 {a.note} は、見つけた後に渡ったか、ほかの順番待ちへ移った。もう一度打つと、今の場所に足しを届ける"]))
        return 2
    queues.log_taken(item, n.row("queued", path), also=[n.inbox])
    print("\n".join(notes + [f"足し {n.id} → タスク番号 {a.note}（順番待ちに在る）  渡すときの 1 行に添えた", f"- 本文: {path}"]))
    return 0


def _note_forwarded(n: _Note, out: dict[str, str] | None) -> int | None:
    """受けている部署が無いか、もう結果報告したタスクが、回して閉じたタスク（--forward）なら、回した先をたどり、まだ終わっていない
    先に足す（社長室の足しが「もう結果報告した」で止まった）。回して閉じたタスクでなければ None（次の段が見る）。終了の値。"""
    a, notes, caller = n.a, n.survey.notes, n.caller
    leaves = queues.forwarded_to(a.note, caller.ports, caller.cwd, n.survey.companies)
    if leaves is None:
        return None
    if len(leaves) == 1:
        print("\n".join(notes + [f"タスク番号 {a.note} は回して閉じたタスクなので、回した先の番号 {leaves[0]} に足す"]))
        return note(argparse.Namespace(**{**vars(a), "note": leaves[0]}), caller.ports, caller.cwd, out)
    if not leaves:
        print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先もみな閉じた（足すなら新しいタスクとして "
                                 "--ask で頼む）"]))
        return 2
    print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先の開いているタスクが {len(leaves)} 件ある。"
                             "どれに足すかを決めて、その番号で打ち直す"] + [f"  {x}" for x in leaves]))
    return 2


def _note_held(n: _Note, company: Company, dept: Department) -> int:
    """部署 dept（会社 company）が受けているタスクへの足し: 足しのゲートを通し、宛先の会社のログに足しの知らせを置いて、部署の
    待ち受けに渡させる（posts.handoff）。打った場所・依頼元・宛先の受信箱のログに残す。終了の値。"""
    a, ports, notes = n.a, n.caller.ports, n.survey.notes
    where = f"{company['name']}/{dept['attrs'].name or dept['branch']}"
    if dept["attrs"].delivered == a.note:
        print("\n".join(notes + [f"止めた: {where} はタスク番号 {a.note} をもう結果報告した（足すなら新しいタスクとして --ask で頼む）"]))
        return 2
    bad, said = n.gates(company, dept["attrs"].name, dept["attrs"].role)
    notes += said
    if bad:
        print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
        return 2
    spot = wakequeue.Spot.of(deliver.inbox_at(company["root"], ports.git), ports.git.git_dir(dept["path"]))
    to, heard = convos.listener(spot.inbox if spot else None, company["name"], dept["attrs"].name)
    path = os.path.join(n.inbox, f"{n.id}-note.md")
    line = n.line(path)
    if not (to and spot):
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
    path = deliver.put(n.inbox, f"{n.id}-note.md", n.body)
    convos.start_reading(spot, notes)
    deliver.log(spot.inbox, wake.notice(to, wake.NOTE, wake.Letter(n.id, path, line), ports.now()))
    status: ToldStatus = "noticed"
    detail = posts.handoff(dept, heard, pane, spot, convos.Talks(n.survey.accounts, ports, n.survey.sessions, company["root"]))
    deliver.log_each([n.inbox, spot.inbox, dept["attrs"].boss_inbox],
                    n.row(status, path, {"detail": detail, "to": {"company": company["name"], "name": dept["attrs"].name, "path": dept["path"],
                                                                 "pane": pane, "wake": to}}))
    print("\n".join(notes + [f"足し {n.id} → {where}（タスク番号 {a.note}）  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 本文: {path}"]))
    return 0


def hand_untold(ports: Ports, cwd: str, ask_id: AskId | None, dry_run: bool) -> int | None:
    """--deliver の確かめ: 部署の場所 cwd が返すタスク ask_id への足しのうち、まだ会話に渡っていない物（wake.untold_notes）が在れば、
    足しをこの出力で会話に渡し、渡した印（wake.TOLD）をログに書いて、送らせずに 2。足しはターンの終わりの待ち受けが渡すので、同じ
    ターンで結果報告すると、足しを読まないままタスクを閉じる（2026-12-18、my_notes で 7 件。タスク 229441）。印を書くので、打ち直せば
    通り、ターンの終わりの待ち受けも同じ足しを 2 度は渡さない。dry_run は印を書かずに出す。無ければ None。"""
    common = ports.git.common_dir(cwd)
    inbox = deliver.inbox_of(common) if common and ask_id else None
    notes = wake.untold_notes(deliver.records(inbox), ask_id) if inbox and ask_id else []
    if not inbox or not notes:
        return None
    if not dry_run:
        deliver.log(inbox, wake.told_line(notes, list(dict.fromkeys(to for r in notes if isinstance(to := r.get("to"), str))), ports.now()))
    print("\n".join([f"送らなかった: タスク番号 {ask_id} への足しが {len(notes)} 件、まだこの会話に渡っていない（足しはターンの終わりに渡るので、"
                     "同じターンで結果報告すると読まないまま閉じる）。下の足しを読んで作業と要約に入れ、--deliver を打ち直す"
                     + ("（--dry-run なので渡した印は書いていない）" if dry_run else "（この足しはもう渡したので、打ち直せば通る）"),
                     wake.wake_text(notes)]))
    return 2


SAY_COMMAND = re.compile(r"^/[A-Za-z][\w:-]*(?:\s|$)")   # --say が断る、会話のコマンドの形（/model・/exit。名前の後に / が続くパスは当たらない）


def say_line(say_id: AskId, sender: str, text: str, file: str) -> str:
    """返事の要らない知らせ（--say）を、宛先の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"知らせです（{sender} から。タスク番号 {say_id}）: {body} "
            "返事は要らない（今の作業に入れて続ける。返すことがあれば、受けているタスクの結果報告に書くか、--ask で頼む）。")


def _find_dest(a: argparse.Namespace, ports: Ports, cwd: str) -> int | _Dest:
    """宛先の会社と部署を探す（引き方は --nudge と同じ。posts.find。役の無い会話の作業場も当たる）。(会話を戻す材料〔convos.Talks〕, 注記, 会社, 部署) を返す。読めなければ止めた行を出し、終了の値を返す。"""
    try:
        survey = roster.survey(a.config, ports)
        company, dept = posts.find(survey, a.say, posts.Caller(ports, cwd, a.config))
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver_target.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    return convos.Talks(survey.accounts, ports, survey.sessions, company["root"]), survey.notes, company, dept


def _dest_route(company: Company, dept: Department, where: str, notes: list[str], ports: Ports) -> int | posts.Route:
    """宛先に知らせを置く先（posts.Route）。引けない・役の無い・名前の無い場所なら止めた行を出し、終了の値を返す。"""
    dest_common = ports.git.common_dir(company["root"])
    spot = wakequeue.Spot.of(deliver.inbox_of(dest_common) if dest_common else None, ports.git.git_dir(dept["path"]))
    attrs = dept["attrs"]
    if spot is None:
        print("\n".join(notes + [f"止めた: {where} の受信箱か作業場の git の場所を引けない（知らせを置けない）"]))
        return 1
    if not attrs.role:
        print("\n".join(notes + [f"止めた: {where} は役の無い場所で、知らせを受ける待ち受けが張られない"
                                  + ("（--desk で席に付いた窓口に宛てる）" if dept.get("head_office") else
                                     "（前の版の dispatch が開いた PR の会話なら、その会話を閉じると、次の一覧の回がその PR の部署を開く）")]))
        return 2
    if not attrs.name:
        print("\n".join(notes + [f"止めた: {where} は部署の名前（company.name）が無く、待ち受けの宛先を作れない（置いても誰も読まない。--tree で"
                                  "部署の場所を確かめる）"]))
        return 1
    return posts.Route(company, dept, wakenames.address(company["name"], attrs.name), spot)


def _mark_listening(spot: wakequeue.Spot, notes: list[str]) -> None:
    """待ち受けの読み始めを決める。書けなければ notes に足す（止めない）。"""
    try:
        # 初めての待ち受けはログの終わりから読み始める。読んだ所が無ければ、知らせを足す前の終わりを書いておき、取りこぼさせない
        wakestate.start_at_end(spot.inbox, spot.place)
    except OSError as e:
        notes.append(f"待ち受けの読んだ所を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")


def _say_body(a: argparse.Namespace) -> str | None:
    """--say の知らせの本文。無いか、コマンドの形の字（/model・/exit など。知らせの文の中に入るだけで効かず、効いたと取り違える）なら、
    訳を出して None。"""
    body = askflow.text_of(a, "--say", "知らせ")
    if body is not None and SAY_COMMAND.match(body.lstrip()):
        print("止めた: --say はコマンド（/model・/exit など）を送らない（知らせの文の中に入るだけで効かない）。モデル・effort を替えるなら会社の形を直して --move、"
              "部署を畳むなら --retire、PR の会話を閉じるなら dispatch を引数なしで打つ。確かめの画面（許可など）は持ち主が答える")
        return None
    return body


def say(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--say <宛先>（--text か --brief）。タスクに結び付かない、返事の要らない知らせを、部署（--pr・--issue・一覧の回が開いた PR の部署も）・窓口に届ける。
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（タスク番号 23101c。窓口が PR の会話へのタスク・再開の合図・返しを直に打って
    いた）。窓には打たず、いつも宛先の会社のログに知らせ（kind say）を足し、待ち受けが裏で渡す（posts.handoff。持ち主 2026-11-01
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
    found = _find_dest(a, ports, cwd)
    if isinstance(found, int):
        return found
    return _say_to(a, cwd, body, deliver.inbox_of(common), found)


def _say_to(a: argparse.Namespace, cwd: str, body: str, inbox: InboxDir, found: _Dest) -> int:
    """say の、引けた宛先（found は _find_dest の答え）に知らせを置いて渡させる段。inbox は打った場所の受信箱。終了の値。"""
    talks, notes, company, dept = found
    ports = talks.ports
    sid, name, by = _sender(a, ports, cwd, talks.sessions or {})
    say_id = deliver.new_id(ports.now())
    where = f"{company['name']}/{dept['attrs'].name or dept.get('branch') or dept['path']}"
    route = _dest_route(company, dept, where, notes, ports)
    if isinstance(route, int):
        return route
    to, spot = route.to, route.spot
    heard = wakemark.listening(spot.inbox, to)
    path = os.path.join(inbox, f"{say_id}-say.md")
    line = say_line(say_id, name or "名の無い会話", body, path)
    pane = None if heard else convos.live_window(dept, ports)
    if a.dry_run:
        how = posts.how_handed(heard, dept, pane, spot)
        print("\n".join(notes + [f"知らせる先: {where}  ログに知らせを足す（窓には打たない。{how}）", f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, f"{say_id}-say.md", body)
    _mark_listening(spot, notes)
    deliver.log(spot.inbox, wake.notice(to, wake.SAY, wake.Letter(say_id, path, line), ports.now()))
    status: ToldStatus = "noticed"
    detail = posts.handoff(dept, heard, pane, spot, talks)
    deliver.log_each([inbox, spot.inbox],
              {"id": say_id, "kind": "say", "at": ports.now(), "status": status, "detail": detail, "from": by,
               "to": {"company": company["name"], "name": dept["attrs"].name, "branch": dept.get("branch"),
                      "path": dept["path"], "pane": pane, "wake": to}, "file": path})
    print("\n".join(notes + [f"知らせ {say_id} → {where}  {status}" + (f"（{detail}）" if detail else ""), f"- 本文: {path}"]))
    return 0
