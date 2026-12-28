"""--tree の会社と部署の行に、ツール・順番待ち・今の形・開いているタスクを足す（annotate）。読むだけで、何も書かない。

calls.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import collections
import os
import time
import typing

import cleankeep
import deptattrs
import deliver_target
import gitx
import rolelaunch
import roleload
import shaperole
import health
import taskmarks
import unstick
import deliver_legacy
import wakequeue
import wakestate
from nodes import deliver, role, tree
from ports import chat
from taskcore import logrow

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Container, Iterable, Sequence
    from companytypes import Company, Department, Shape, Skill, ToolRow
    from gittypes import Git
    from porttypes import Sessions
    from taskcore.viewtypes import LogRow, RowParty


def _tool_rows(shape: Shape, skills: Iterable[Skill], records: Iterable[LogRow]) -> list[ToolRow]:
    """会社の形 shape の役のツールの行（--tree に出す）。外れの回数は受信箱のログ records の kind miss の行で数える。"""
    misses = collections.Counter((r.get("role"), r.get("tool")) for r in records if r.get("kind") == "miss")
    return [{"role": r["name"], "name": t["name"], "title": t["title"], "fallback_role": t["fallback_role"],
             "machine": r["machine"], "misses": misses[(r["name"], t["name"])],
             "account": _fallback_account(shape, skills, t["fallback_role"])}
            for r in shape["roles"].values() for t in r["tools"]]


def _annotate_dept(d: Department, inbox: InboxDir | None, here: GitDir | None, now: float) -> None:
    """部署の行 d に、順番待ちと今の形を足す（annotate）。here は部署の git ディレクトリ（受信箱が無ければ None）。"""
    attrs = d.get("attrs") or deptattrs.NONE
    spot = wakequeue.Spot.of(inbox, here)
    d["queue"] = len(spot.queued()) if spot else 0
    d["queue_dir"] = wakequeue.queue_dir(spot.inbox, spot.place) if spot else None
    d["dept_state"] = unstick.dept_state(d, {**unstick.stuck_facts(spot, d), "talk_away": d.get("talk_away"), "queue": d["queue"]})
    d["no_talk_id"] = bool(attrs.role) and not d.get("head_office") and not attrs.session
    d["long_wait"] = wakestate.long_wait(spot.inbox, spot.place, attrs, now) if spot else None
    d["finish_stuck"] = wakestate.finish_stuck(spot.inbox, spot.place, attrs, now) if spot else None


def _talk_names(companies: Sequence[Company], sessions: Sessions) -> set[str]:
    """部署でも窓口でもない、開いている会話の名前（会話の一覧の名前）の集まり。名付いた部署と窓口の会話は、一覧の名前が前の名前のままでも、
    --start は属性の名前で見る（roster.place_name）ので入れない。"""
    seated = {d["attrs"].session for c in companies for d in c["departments"] if d["attrs"].name}
    return {name for items in sessions.values() for s in items
            if (name := s.get("name")) and not chat.finished(s) and s.get("sessionId") not in seated}


def _written_names(company: Company, talks: Container[str]) -> dict[str, list[str]]:
    """会社の形に書いた会話の名前 → 書いた所の並び（頭の desk と、受け持ちの起動方法の report_to・by）。by には部署でない会話の名前も
    書けるので、開いている会話の名前 talks（_talk_names）に在る物は入れない。"""
    written = [(desk, "desk")] if (desk := company.get("desk_of")) else []
    for s in company["skills"]:
        if st := s.get("start"):
            written.append((st["report_to"], f"受け持ち「{s['name']}」の report_to"))
            written += [(n, f"受け持ち「{s['name']}」の by") for n in st["by"] or [] if n not in talks]
    places: dict[str, list[str]] = {}
    for name, place in written:
        places.setdefault(name, []).append(place)
    return places


def _lost_names(company: Company, companies: Sequence[Company], current: deliver_target.Current, talks: Container[str]) -> list[str]:
    """会社の形に書いた会話の名前のうち、今の窓口にも部署にも当たらない物の注記（名前ごとに 1 行）。引き方は、その名前を使う所
    （--start・会社の名前だけの宛先）と同じ deliver_target.find_standing。"""
    book = deliver_target.Book(companies, company["root"], current)
    notes = []
    for name, places in _written_names(company, talks).items():
        try:
            deliver_target.find_standing(book, name)
        except deliver_target.DeliverError as e:
            notes.append(f"会社の形に書いた会話の名前「{name}」を引けない（{e}）。書いた所: {'・'.join(places)}。会話の名前が替わったなら、"
                         "会社の形を今の名前に直す（report_to を引けない受け持ちは起動しない）")
    return notes


def annotate(companies: list[Company], settings: str, g: Git, sessions: Sessions) -> list[Company]:
    """--tree にタスク番号を足す: 会社ごとにツール（役・名前・title・外れの回数）を tools に、部署ごとに順番待ちの件数と置き場を queue・
    queue_dir に、部署の今の形（順番待ちが止まっているか・窓に会話が居ないか・受けたタスクを結果報告していないか。unstick.dept_state の
    (種類, 値)。窓に会話が居ないかは、先に置いた talk_away を見る）を dept_state に、部署の属性に会話の id（company.session）が無いかを
    no_talk_id に、裏の処理を残したターンの終わりから同じタスクのまま
    長く動いていないか（wakestate.long_wait）を long_wait に、終わりの印（--done）を持ったまま畳まれずに残っているか（wakestate.finish_stuck）を
    finish_stuck に。
    会社ごとの壊れの注記（裏の処理の失敗・誰も受けないタスク・ログの大きさ・周期の遅れ・一時の置き場の控え。health.py）と、会社の形に書いた会話の名前のうち引けない物（_lost_names。sessions は会話の一覧）を health に。
    会社の形の役を読んで外した物（roleload.load の problems）を problems に足す。"""
    current, talks = shaperole.current_role(settings, g), _talk_names(companies, sessions)
    for c in companies:
        common = g.common_dir(c["root"])
        inbox = deliver.inbox_of(common) if common else None
        info = tree.read_info(c["root"], settings, g)
        shape = roleload.load(info["path"], info["text"])
        # 会社の形の役で外した物（回す先の無いツールなど）も注記に出す。外しただけでは --land の合図が黙って呼ばれなくなるため
        c["problems"] = c.get("problems", []) + [p for p in shape["problems"] if p not in c.get("problems", [])]
        records = deliver.records(inbox) if inbox else []
        c["tools"] = _tool_rows(shape, c.get("skills", []), records)
        tree.contacts(c, shape)   # 受ける仕事ごとの宛て方と窓口
        c["inbox"] = inbox
        now = time.time()
        c["health"] = (health.inbox_notes(inbox, now) + health.due(c["skills"], records, now)
                       + (health.kept_tmp(os.path.join(common, *cleankeep.KEPT_TMP), now) if common else [])
                       + _lost_names(c, companies, current, talks) + _behind(c, inbox, g))
        for d in c["departments"]:
            _annotate_dept(d, inbox, g.git_dir(d["path"]) if inbox else None, now)
    asks_of(companies)
    return companies


def _fallback_account(shape: Shape, skills: Iterable[Skill], to: str) -> str | None:
    """片づかなかった仕事を回す先 to（役か受け持ちの名前）の部署を立てるときに、先に使うアカウント（rolelaunch.launch_account）。hand_over と
    同じく、to が役を持つ受け持ちの名前ならその受け持ちとその役、ほかは役で引く（役の無い受け持ちへは hand_over が役 to で
    ツールの名前の部署を立てるので、受け持ちの値は効かない）。--tree のツールの行に出す。"""
    duty = next((s for s in skills if s.get("name") == to and s.get("role")), None)
    the_role = shape["roles"].get(role.current(shape, (duty["role"] if duty else None) or to))
    return rolelaunch.launch_account(the_role, duty)[0]


def _held_asks(companies: Iterable[Company]) -> set[AskId]:
    """部署が受けていて、まだ結果報告していないタスク番号の集まり（保留にした物も）。"""
    attrs = [d.get("attrs") or deptattrs.NONE for c in companies for d in c["departments"]]
    return {x.ask for x in attrs if x.ask and x.delivered != x.ask} | {p["id"] for x in attrs for p in deliver.parked_of(x)}


def _behind(company: Company, inbox: InboxDir | None, g: Git) -> list[str]:
    """受けているタスクの属性がログより遅れている部署の注記（読むだけ。直すのは待ち受けと --due。taskmarks）。"""
    if not inbox:
        return []
    out = []
    for d in company["departments"]:
        attrs = d.get("attrs") or deptattrs.NONE
        try:
            marks = taskmarks.Receiver(d["path"], company["root"], inbox, g).behind(attrs)
        except gitx.AttrError as e:   # 部署 1 つの壊れた属性で、--tree の全部を止めない
            out.append(f"部署 {attrs.name or d['path']} の属性をログと比べられない（{e}）")
            continue
        if marks:
            out.append(f"部署 {attrs.name or d['path']} の属性がログより遅れている（合わせると: {taskmarks.told(marks)}）。待ち受けか --due が直す")
    return out


def _receiver(companies: Iterable[Company], to: RowParty) -> tuple[Company | None, bool]:
    """タスクの宛先 to の (会社。無ければ None, 宛先の部署がもう無い〔畳まれた・消えた〕か)。同じ名前の会社（同じリポジトリの別の clone）が
    並ぶので、宛先の部署の場所を持つ会社を先に、無ければ名前の合う最初の会社。"""
    named = [c for c in companies if c["name"] == to.get("company")]
    path = to.get("path")
    here = os.path.realpath(path) if path else None
    c = next((c for c in named if here and any(os.path.realpath(d["path"]) == here for d in c["departments"])), None)
    return c or (named[0] if named else None), c is None and bool(here)


RECEIVED = "渡った"   # 開いているタスクの、宛先の会社での状態: 順番待ちに無く、宛先の部署が在る


def _ask_state(company: Company, ask_id: AskId, gone: bool) -> str:
    """まだ閉じていないタスク 1 件の、宛先の会社での状態の字。"""
    inbox = company.get("inbox")
    item = wakequeue.find(inbox, ask_id) if inbox else None
    if not item:
        return "宛先の部署が無い（畳まれたか消えた。閉じる記録が無い）" if gone else RECEIVED
    line = [q.get("id") for q in wakequeue.listed(os.path.dirname(item["path"]))]
    return f"順番待ち {line.index(ask_id) + 1} 件目" if ask_id in line else "順番待ち"


def asks_of(companies: Sequence[Company]) -> None:
    """会社ごとに、まだ閉じていないタスク（deliver.open_asks。依頼元と宛先の会社のログを足し合わせて見るので、会社をまたぐタスクも
    出る）を、宛先の会社の asks に足す。1 件は {id, at, from, to, state, title}。state は「順番待ち n 件目」か「渡った」か、宛先の
    部署がもう無いときはそう書く（結果報告も中止も無いまま部署が畳まれたタスク。窓口が見て、要れば頼み直す）。"""
    inboxes = list(dict.fromkeys(x for c in companies if (x := c.get("inbox"))))
    records = sorted((r for x in inboxes for r in deliver.records(x)), key=lambda r: r.get("at") or 0)
    for c in companies:
        c["asks"] = []
    held = _held_asks(companies)
    for r in deliver.open_asks(records, held):
        i, to = r.get("id"), logrow.party_of(r.get("to"))
        there, gone = _receiver(companies, to)
        if there is not None and i:
            state = _ask_state(there, i, gone)
            there["asks"].append({"id": i, "at": r.get("at"), "from": logrow.party_of(r.get("from")).get("name"), "to": to.get("name"),
                              "state": state, "title": r.get("title") or deliver_legacy.ask_title(r.get("file"))})
            if state == RECEIVED and i not in held:   # ログと部署の属性の食い違い（どちらが正しいかは機械で決まらないので、知らせるだけ）
                there.setdefault("health", []).append(f"タスク番号 {i} はログでは部署 {to.get('name')} に渡ったが、どの部署も受けていない（閉じるなら --withdraw {i}）")
