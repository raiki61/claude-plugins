"""--settle: 持ち主が担当者の未解決の質問を閉じた印（種類 settled の行）を書く。入口の dispatch.py から呼ぶ。決めた事は docs/board.md。射影の読み手（boardview）は使うだけで、--board の待ち受けは持たない。

--settle <タスク番号>[#番号] … / --settle --before <日付> / --settle --copies: 持ち主が担当者の未解決の質問を閉じた印を、
その結果報告の置き場の受信箱のログに書く。--text に訳。ログは書き換えず、行を足すだけ。上へ返した写し（結果報告の [[open]] の of で元の問いを
指した物）と元は 1 つの問いとして束ね（taskcore.questions.groups）、どれを閉じても束の全部の結果報告に印を書く。--copies は、of の無かった頃に
写して返した問いのうち、写しの側だけ閉じて元の側が開いたまま残った物を拾って閉じる（taskcore.questions.stale_copies）。
--settle <問いの番号> --answer --text <答え>: 持ち主の答えを、問いを載せた結果報告を受けた会話（taskcore.questions._reply）へ届けてから閉じる
（ボードの「送る」。タスクの状態によらず届く。タスク c76400）。
"""

from __future__ import annotations

import dataclasses
import os
import typing

import boardview
import config
import convos
from kit import filex
import gitx
import inboxio
import posts
import todo
import wakenames
from nodes import deliver, wake
from ports import chat
from taskcore import ledger, remind
from taskcore import goal as G
from taskcore import questions as Q
from taskcore.logs import inbox_of_file
from taskcore.ids import AskId
from taskcore.questions import SETTLED, pick

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    import argparse
    from boardtypes import Mark, SettleOut
    from collections.abc import Callable, Mapping, Sequence
    from wiring import Ports
    from taskcore.viewtypes import LedgerView, LogRow, Question, RowParty, SettledAnswer


def below_of(view: LedgerView) -> Callable[[AskId | None], list[AskId]]:
    """タスク番号 → そのタスクの木の下（子と続き）の番号の並び。写しの検査（taskcore.questions.unlinked・stale_copies）に渡す。"""
    def below(i: AskId | None) -> list[AskId]:
        t = view["tasks"].get(i) if i else None
        return list(dict.fromkeys((t.get("children") or []) + (t.get("follows") or []))) if t else []
    return below


@dataclasses.dataclass(frozen=True)
class _Desk:
    """--settle を打った所。引数 a・外への口 ports・打った場所 cwd・その会社の共通の .git common。閉じた印の行には、どの置き場に書いても、
    打った場所と会話を書く。"""
    a: argparse.Namespace
    ports: Ports
    cwd: str
    common: str


@dataclasses.dataclass(frozen=True)
class _Asked:
    """ログから読んだ持ち主の問い。rows はログの行、view はその射影（ledger.build）、qs は問いの並び（写しは束ねてある）。"""
    rows: list[LogRow]
    view: LedgerView
    qs: list[Question]


@dataclasses.dataclass(frozen=True)
class _Picked:
    """閉じる問い。chosen は 問いの id → 問い、whys は 問いの id → 閉じる訳（--copies で拾った物だけ）。"""
    chosen: dict[str, Question] = dataclasses.field(default_factory=dict)
    whys: dict[str, str] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class _AnswerTo:
    """持ち主の答えの届け先。to は受けた会話の宛先（「会社/名前」）、inbox は答えの本文と知らせを置く受信箱（問いを載せた結果報告の置き場）。"""
    to: str
    inbox: InboxDir


COPIES_WHY = "写しの結果報告 {} の問いを閉じた後に、元の側が開いたまま残っていた（--settle --copies）"


def settle(a: argparse.Namespace, ports: Ports, cwd: str, out: SettleOut | None = None) -> int:
    """--settle。終了の値を返す。out を渡せば、閉じた数を closed、指した問いがみなもう閉じていたかを already に書く（API の値を返す入口が
    読む。閉じ直しは誤りに見せない。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）。写しで束ねた問い（taskcore.questions.groups。元と、of で元を指した写し）は、どれを指しても束の全部
    （元と写しの各々の結果報告）に閉じた印を書く。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    bad = _arg_problem(a)
    if bad:
        print(f"止めた: {bad}")
        return 2
    answer = getattr(a, "answer", False)
    # 打った場所が部署なら、その作業場が結果報告を書いたほかの会社の受信箱からもたどる（部署の会話に添えた問い〔roleopen.owner_open〕と同じ起点）
    _, rows = todo.inboxes_from(deliver.place_inboxes(common, ports.attrs(cwd)), ports.git.common_dir)
    view = ledger.build(rows)
    # 閉じるだけなら問いの字は要らない（数だけ holders から）。答えを届けるときは、届けた先が問いを見分けられるよう字も読む
    asked = _Asked(rows, view, boardview.questions(rows, view, **({} if answer else {"read": lambda _: None})))
    picked = _Picked()
    chosen = picked.chosen
    out = {} if out is None else out
    already = _pick_all(a, asked, picked)
    if already is None:
        return 2
    out["closed"], out["already"] = 0, bool(already) and not chosen
    if not chosen:
        print("閉じる問いは無い" + ("（もう閉じた問いには答えを届けない）" if answer else ""))
        return 0
    to = _answer_to(a, ports, chosen) if answer else None
    if answer and not to:
        return 2
    return _close(_Desk(a, ports, cwd, common), asked.qs, picked, to, out)


def _arg_problem(a: argparse.Namespace) -> str | None:
    """--settle の引数の組み合わせの誤りの訳か None。"""
    if not a.settle and not a.before and not getattr(a, "copies", False):
        return "閉じる問いの番号（結果報告かタスク番号。何番目かは #番号）か、--before <日付> か、--copies を付ける"
    if getattr(a, "answer", False) and (len(a.settle or []) != 1 or a.before or getattr(a, "copies", False) or not (a.text or "").strip()):
        return "--answer は、問いの番号 1 つと --text <持ち主の答え> と一緒にだけ使う（--before・--copies とは使わない）"
    return None


def _pick_all(a: argparse.Namespace, asked: _Asked, picked: _Picked) -> int | None:
    """番号・--before・--copies で閉じる問いを picked に集める。指した問いがみなもう閉じていた番号の数か、止めるなら None。"""
    already = _pick_targets(a.settle or [], asked.qs, picked.chosen)
    if already is None or a.before and not _pick_before(a.before, asked.qs, picked.chosen):
        return None
    if getattr(a, "copies", False):
        _pick_copies(asked, picked)
    return already


def _answer_to(a: argparse.Namespace, ports: Ports, chosen: Mapping[str, Question]) -> _AnswerTo | None:
    """--answer の届け先。問いが 1 つでないか、届け先（受信箱か、受けた会話の宛先〔_reply_to〕）が決まらなければ訳を出して None（止める）。"""
    if len(chosen) != 1:
        print(f"止めた: --answer は問い 1 つに答える。{a.settle[0]} に当たる閉じていない問いが {len(chosen)} 件ある（#番号で何番目かを指す）")
        return None
    q = next(iter(chosen.values()))
    if not q["file"]:
        print(f"止めた: 問いを載せた結果報告 {q['deliver']} の行に要約のファイル（file）が無く、答えを置く受信箱が決まらない。"
              "答えを依頼元に伝えてから、--answer なしで閉じる")
        return None
    inbox = inbox_of_file(q["file"])
    to = _reply_to(q, inbox, a, ports)
    if not to:
        print("止めた: 問いを載せた結果報告の行に、受けた会話の宛先（to.wake か to.name）が無いか、受けたのが会話を持たない外の依頼元なので、"
              "答えを届ける先が決まらない。答えを依頼元に伝えてから、--answer なしで閉じる")
        return None
    return _AnswerTo(to, inbox)


def _close(desk: _Desk, qs: Sequence[Question], picked: _Picked, to: _AnswerTo | None, out: SettleOut) -> int:
    """集めた問い picked（_Picked）を閉じる。qs は読んだ全部の問い。to が在れば、閉じる前に答えをそこへ届ける。--dry-run なら見立てだけ。終了の値。"""
    a, chosen = desk.a, picked.chosen
    marks, whole = _marks(picked, qs)
    linked = sum(1 for q in chosen.values() if len(q["members"]) > 1)
    if a.dry_run:
        _show_marks(marks, whole, chosen, linked)
        if to:
            print(f"答えを届ける先: {to.to}（問いを載せた結果報告を受けた会話）")
        return 0
    if to:
        q = next(iter(chosen.values()))
        # 届けると閉じるを、問いごとのロックの中で 1 組にする（2 つのタブから同時に送っても、届けるのは閉じていないと見た 1 本だけ）
        with filex.lock(os.path.join(to.inbox, f"{_answer_id(q)}{filex.LOCK_SUFFIX}")):
            if _closed_now(q, to.inbox):
                out["already"] = True
                print(f"{a.settle[0]} の問いはもう閉じている（もう閉じた問いには答えを届けない）")
                return 0
            sent = _send_answer(desk, q, to)
            out["answer_to"], out["answer_status"] = to.to, sent["status"]
            _write_marks(desk, marks, whole, sent)
    else:
        _write_marks(desk, marks, whole)
    out["closed"] = len(chosen)
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（結果報告 {len(marks)} 件"
          + (f"。うち {linked} 件は写しと元を一緒に閉じた" if linked else "") + "）。--board のページから消える")
    return 0


def _pick_targets(targets: Sequence[str], qs: Sequence[Question], chosen: dict[str, Question]) -> int | None:
    """--settle に渡した番号の問いのうち、閉じていない物を chosen（問いの id → 問い）に足す。返すのは、指した問いがみなもう閉じていた番号の数。
    番号が当たらないか、2 つ以上の結果報告に当たれば訳を出して None（止める）。"""
    already = 0
    for target in targets:
        got = pick(qs, target)
        hit = Q.hit(target.partition("#")[0].strip())
        ids = {m["deliver"] for q in got for m in q["members"] if hit(m["deliver"]) or hit(m["ask"])}   # 番号が当たった結果報告（束の代表でなく）
        if len(ids) > 1:
            print(f"止めた: {target} に当たる結果報告が {len(ids)} 件ある（長いタスク番号で渡す）: {'・'.join(sorted(ids))}")
            return None
        if not got:
            print(f"止めた: {target} に当たる、持ち主が担当者の未解決の質問がログに無い（結果報告かタスク番号。何番目かは #番号）")
            return None
        left = [q for q in got if not q["settled"]]
        if not left:
            already += 1
            print(f"{target} の問いはもう閉じている")
        chosen.update({q["id"]: q for q in left})
    return already


def _pick_before(before: str, qs: Sequence[Question], chosen: dict[str, Question]) -> bool:
    """--before の日時より前に届いた、閉じていない問いを chosen に足す。日時に読めなければ訳を出して偽（止める）。"""
    cut = remind.parse_on(before)
    if cut is None:
        print(f"止めた: --before {before} を日時に読めない（ローカルの時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）")
        return False
    chosen.update({q["id"]: q for q in qs if not q["settled"] and G.stamp(q["since"]) < cut})
    return True


def _pick_copies(asked: _Asked, picked: _Picked) -> None:
    """--copies: 写しの側だけ閉じて元の側が開いたまま残った問いを、訳と一緒に picked に足す。"""
    found = Q.stale_copies(asked.rows, below_of(asked.view))
    for q in asked.qs:
        if q["id"] in found and q["id"] not in picked.chosen:
            picked.chosen[q["id"]] = q
            picked.whys[q["id"]] = COPIES_WHY.format(found[q["id"]])


def _marks(picked: _Picked, qs: Sequence[Question]) -> tuple[dict[str, Mark], dict[str, bool]]:
    """(結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）, 結果報告の番号 → その持ち主の問いを全部閉じるか)。"""
    marks: dict[str, Mark] = {}   # 結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）
    for q in picked.chosen.values():
        for m in q["members"]:
            got = marks.setdefault(m["deliver"], {"ask": m["ask"], "file": m["file"], "n": set(), "why": picked.whys.get(q["id"])})
            got["n"].add(m["n"])
    count: dict[str, int] = {}
    for q in qs:
        for m in q["members"]:
            count[m["deliver"]] = count.get(m["deliver"], 0) + 1
    whole = {d: len(v["n"]) == count.get(d, 0) for d, v in marks.items()}
    return marks, whole


def _show_marks(marks: Mapping[str, Mark], whole: Mapping[str, bool], chosen: Mapping[str, Question], linked: int) -> None:
    """--dry-run: 閉じる問いを結果報告ごとに出す（書かない）。"""
    for d, v in marks.items():
        print(f"閉じる: 結果報告 {d}（タスク {v['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{n}" for n in sorted(v["n"])))
              + (f"（{v['why']}）" if v["why"] else ""))
    print(f"全 {len(chosen)} 件" + (f"（うち {linked} 件は写しと元を一緒に閉じる）" if linked else ""))


ANSWER_LINE = ("持ち主の答えです（{sender} から。タスク番号 {ask} の結果報告 {deliver} の持ち主の問い #{n}「{question}」への答え。答えの番号 {id}）: "
               "{body} 結果報告を受けた側として、この答えで次を決める（続きの仕事が要れば --ask で頼む。問いはこの答えで閉じた）。")


def _reply_to(q: Question, inbox: InboxDir, a: argparse.Namespace, ports: Ports) -> str | None:
    """持ち主の答えを届ける先（「会社/名前」）か None。問いを載せた結果報告を受けた会話（questions の reply。結果報告の行の to.wake）。
    to.wake の無い行（依頼元がこの部署自身で知らせずに閉じた結果報告など）は、結果報告の置き場 inbox の会社と to.name から組む。"""
    reply = q["reply"]
    if wake_to := reply.get("wake"):
        return wake_to
    if inboxio.is_outside(reply.get("name")):
        return None   # 外の依頼元は会話の待ち受けを持たず、答えを渡す先が無い（設計 docs/specs/2026-12-16-outside-requester-design.md の 4）
    name = reply.get("name")
    if not name:
        return None
    try:
        company = convos.inbox_company(inbox, config.folder_of(a.config, ports.env), ports.git)
    except (OSError, gitx.GitError):
        return None
    return wakenames.address(company, name) if company else None


def _answer_id(q: Question) -> AskId:
    """問いへの答えの番号。問い（束の代表の「結果報告の番号#番号」）から決まるので、1 つの問いに届ける答えは 1 本だけになる。"""
    return AskId(f"{q['deliver']}-q{q['n']}-answer")


def _closed_now(q: Question, inbox: InboxDir) -> bool:
    """問いが今閉じているか（ロックの中で、代表の結果報告の置き場 inbox のログを読み直す。--settle は束の全部の結果報告に閉じた印を書くので、
    代表の物を見れば足りる）。"""
    mark = Q.settled_of(deliver.records(inbox)).get(q["deliver"])
    return bool(mark and (mark["all"] or q["n"] in mark["n"]))


def _send_answer(desk: _Desk, q: Question, dest: _AnswerTo) -> SettledAnswer:
    """持ち主の答えの本文と、届け先 dest への知らせを、問いを載せた結果報告の置き場の受信箱に置く（posts.tell。待ち受けが渡す）。
    閉じる前に届けるので、閉じた印の後に届け損ねることは無い。届けた後に閉じ損ねて打ち直したときは、同じ答えの番号の知らせが
    もうログに在るので届け直さず、閉じるだけにする。閉じた印の行に足す {"to", "id", "file", "status", "detail"}。"""
    a, to, inbox = desk.a, dest.to, dest.inbox
    aid = _answer_id(q)
    path = os.path.join(inbox, f"{aid}-answer.md")
    sent = next((r for r in deliver.records(inbox) if r.get("id") == aid and r.get("to") == to and r.get("kind") == "note"), None)
    if sent:
        print(f"答え {aid} はもう {to} に届けてある（届け直さず、前に届けた答えの文のまま閉じる）")
        return {"to": to, "id": aid, "file": path, "status": "posted", "detail": "前に届けた答えの知らせがログに在る（届け直していない）"}
    text = a.text.strip()
    path = deliver.put(inbox, f"{aid}-answer.md", text + "\n")   # 知らせと同じ受信箱（受けた会社）に置く。--deliver が要約を依頼元の受信箱に置くのと同じ
    shown = text if "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{path} を読む。"
    line = ANSWER_LINE.format(sender=getattr(a, "from_name", None) or "--settle を打った会話", ask=q["ask"], deliver=q["deliver"], n=q["n"],
                              question=" ".join((q.get("text") or "（問いの字を読めなかった）").split()), id=aid, body=shown)
    notes: list[str] = []
    status, detail = posts.tell(to, inbox, wake.Letter(aid, path, line), posts.Caller(desk.ports, desk.cwd, a.config), notes)
    for x in notes:
        print(x)
    print(f"答え {aid} → {to}  {status}（{detail}）")
    return {"to": to, "id": aid, "file": path, "status": status, "detail": detail}


def _write_marks(desk: _Desk, marks: Mapping[str, Mark], whole: Mapping[str, bool], sent: SettledAnswer | None = None) -> None:
    """結果報告ごとに、閉じた印（種類 settled の行）を、その結果報告の置き場の受信箱のログ（無ければ打った場所の受信箱）に書く。
    sent は --answer で届けた答え（_send_answer の値）で、行の answer に書く。"""
    a, ports = desk.a, desk.ports
    here = deliver.inbox_of(desk.common)
    sid = chat.session_of(ports.env)
    why = " ".join((a.text or "").split())
    for d, v in marks.items():
        place = inbox_of_file(v["file"])
        inbox = place if place and os.path.isfile(os.path.join(place, deliver.LOG)) else here
        sender: RowParty = {"session": sid, "place": desk.cwd}
        row: LogRow = {"id": deliver.new_id(ports.now()), "kind": SETTLED, "at": ports.now(), "deliver": d, "ask": v["ask"],
               "n": None if whole[d] else sorted(v["n"]), "from": sender}
        if getattr(a, "from_name", None):   # 会話の外から外の口で閉じた物は外の依頼元の名前（inboxio.requester_name）
            sender["name"] = inboxio.requester_name(getattr(a, "via", None), a.from_name, sid)
        if getattr(a, "via", None):
            row["via"] = a.via
        if why or v["why"]:
            row["why"] = why or v["why"]
        if sent:
            row["answer"] = sent
        deliver.log(inbox, row)
