#!/usr/bin/env python3
"""リマインダーの流れ（入口の dispatch.py から呼ぶ）。射影と見る時の判じは taskcore/remind、形と決めた事は docs/ledger.md の「リマインダー」。

--remind <何を見るか> --on <日時> / --after <タスク番号>（put）: 打った部署か窓口を担当者に、見る日か、閉じるのを待つタスク（どちらか先に
  来た方で見る時が来る）をログに kind remind の行で残す。条件を文でしか書けない待ち（「次に X が起きたら」）は、見直す日を --on に付ける。
--remind-done <タスク番号>（close）: 見たリマインダーを閉じる（kind remind-done）。
--due の中（notify）: 見る時が来て、まだ知らせていないリマインダーを、担当者の待ち受けへログの知らせ（kind note）で 1 度だけ渡し、
  kind reminded の行で知らせたと残す。担当者の部署が立っていなければ（畳まれた畳む部署など。知らせを拾う待ち受けが無い）、
  知らせの代わりに --ask と同じ道で頼む（route と asker）。返事の期限（taskcore/blocked）を過ぎたタスクも、同じ渡し方で依頼元に
  1 度だけ知らせる（notify_late）。--due はタスクと結果報告のたびに裏で走る（starts.due_later）。--todo は見る時の来た物を出す。
"""

from __future__ import annotations

import os
import typing

import installed
import config
import gitx
import askboss
import convos
import roster
import shaperole
import todo
from ports import chat
import deliver_target
import wakenames
from nodes import deliver, wake
from taskcore import blocked, ledger, logrow, remind

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, SessionId
    from taskcore.logs import InboxDir
    import argparse
    import autoask
    from collections.abc import Callable, Iterable, Mapping
    from companytypes import Company
    from taskcore.viewtypes import LogRow, Reminder, TaskView
    from wiring import Ports

    # 渡す物・試し打ちか → (出す行, 頼んだタスクの番号か None)。None は、知らせで渡す（asker）
    Reach = Callable[["Call", bool], tuple[str, AskId | None] | None]


class Call(typing.NamedTuple):
    """担当者 holder（「会社/名前」）に 1 度だけ渡す 1 件。what は何の知らせか、id は指す番号（リマインダーかタスク）、why は時が来た訳、
    line は会話に渡す文。"""

    what: str
    id: AskId
    holder: str
    why: str
    line: str


def _resolve(tasks: Iterable[AskId], short: str) -> tuple[AskId | None, int]:
    hits = [i for i in tasks if i == short or i.endswith("-" + short)]
    return hits[0] if len(hits) == 1 else None, len(hits)


def _text_and_on(a: argparse.Namespace) -> tuple[str, float | None] | None:
    """--remind の文と --on の日時。(文, 日時か None)。形の誤りは止めた行を出して None を返す。"""
    text = " ".join((a.remind or "").split())
    if not text:
        print("止めた: 何を見るかを --remind に書く")
        return None
    if a.on is None and not a.after:
        print("止めた: 見る日（--on <YYYY-MM-DD か YYYY-MM-DDTHH:MM>）か、閉じるのを待つタスク（--after <タスク番号>）を付ける。"
              "条件を文でしか書けない待ち（「次に X が起きたら」）は、見直す日を --on に付ける")
        return None
    on = None
    if a.on is not None:
        on = remind.parse_on(a.on)
        if on is None:
            print(f"止めた: --on {a.on} を日時に読めない（ローカルの時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）")
            return None
    return text, on


def _my_place(ports: Ports, cwd: str) -> tuple[str, SessionId | None, str] | None:
    """受信箱の元の .git・会話の id・待ち受けの名前。(common, sid, name)。決まらなければ止めた行を出して None。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の部署か窓口の場所から打つ）")
        return None
    sid = chat.session_of(ports.env)
    name = roster.place_name(cwd, sid, ports)
    if not name:
        print("止めた: 知らせを受けられるのは名前の有る部署か窓口の会話だけ（待ち受けはそこにだけ張られる）。部署か窓口の場所から打つ")
        return None
    return common, sid, name


def _after_ids(a: argparse.Namespace, inbox: InboxDir, ports: Ports) -> list[AskId] | None:
    """--after で待つタスク番号を、ログの長い番号に解く。解けない・もう閉じているときは止めた行を出して None。"""
    after: list[AskId] = []
    if a.after:
        _, rows = todo.inboxes_from([inbox], ports.git.common_dir)
        tasks = ledger.build(rows)["tasks"]
        for short in a.after:
            got, n = _resolve(tasks, short)
            if got is None:
                print(f"止めた: タスク番号 {short} がログに" + ("無い" if not n else f" {n} 件ある（長いタスク番号で渡す）"))
                return None
            if tasks[got]["state"] in remind.CLOSED:
                print(f"止めた: タスク番号 {got} はもう閉じている（{tasks[got]['label']}）。今見る")
                return None
            after.append(got)
    return after


def put(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--remind。終了の値を返す。"""
    got = _text_and_on(a)
    if got is None:
        return 2
    text, on = got
    place = _my_place(ports, cwd)
    if place is None:
        return 2
    common, sid, name = place
    inbox = deliver.inbox_of(common)
    after = _after_ids(a, inbox, ports)
    if after is None:
        return 2
    # 会社の名前は待ち受けと同じ読み方で決める（wake_hook.plan。設定の置き場の会社の形も読む。違えば知らせが届かない）
    settings = config.folder_of(ports.attrs(cwd).config, ports.env)
    holder = wakenames.address(convos.inbox_company(inbox, settings, ports.git), name)
    rid = deliver.new_id(ports.now())
    waits = remind.waits_for({"on": on, "after": after})
    if a.dry_run:
        print(f"リマインダーを立てる: {text}（{waits}）。担当者 {holder}")
        return 0
    deliver.log(inbox, {"id": rid, "kind": remind.REMIND, "at": ports.now(), "text": text, "holder": holder, "on": on, "after": after,
                        "from": {"name": name, "session": sid, "place": cwd}})
    print(f"リマインダーを立てた: タスク番号 {rid}（{waits}）。見る時が来たら、タスクか結果報告の後に裏で走る --due が {holder} の待ち受けに"
          f"知らせる（--todo にも出る）。見たら --remind-done {rid} で閉じる")
    return 0


def close(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--remind-done <タスク番号>。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の部署か窓口の場所から打つ）")
        return 2
    inboxes, _ = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)
    for inbox in inboxes:
        rems = remind.project(deliver.records(inbox))
        got, n = _resolve(rems, a.remind_done)
        if n > 1:
            print(f"止めた: タスク番号 {a.remind_done} のリマインダーが {n} 件ある（長いタスク番号で渡す）")
            return 2
        if got is None:
            continue
        if rems[got]["closed"]:
            print(f"タスク番号 {got} のリマインダーはもう閉じている")
            return 0
        if a.dry_run:
            print(f"タスク番号 {got} のリマインダーを閉じる: {rems[got]['text']}")
            return 0
        deliver.log(inbox, {"id": got, "kind": remind.REMIND_DONE, "at": ports.now(),
                            "by": {"session": chat.session_of(ports.env), "place": cwd}})
        print(f"タスク番号 {got} のリマインダーを閉じた: {rems[got]['text']}")
        return 0
    print(f"止めた: タスク番号 {a.remind_done} のリマインダーが、打った場所の会社とたどれる会社のログに無い")
    return 2


def due(rems: Mapping[AskId, Reminder], tasks: Mapping[AskId, TaskView], now: float) -> list[tuple[Reminder, str]]:
    """開いていて、見る時が来た (リマインダー, 訳) の並び（知らせたかは問わない。--todo が出す）。"""
    return [(r, why) for r in rems.values() for why in [remind.came(r, tasks, now)] if why]


def route(holder: str, book: deliver_target.Book) -> tuple[str, str] | None:
    """担当者 holder（「会社/名前」）に、名簿 book（deliver_target.Book）で引いて届ける道。None なら担当者の名前の部署か窓口が立っているので、今までどおり担当者の待ち受けへ
    ログの知らせで渡す。立っていなければ (宛先, 訳)。宛先は次の順で決める。
    - 担当者の名前が会社の形の until-idle の受け持ち（頼まれたときに部署を立て、手が空いたら畳む受け持ち）なら、その受け持ち。--ask と同じく、
      受け持ちの名前の部署が立つ。
    - 担当者の名前が役で、その役の always の部署が別の名前で立っているなら、その部署。
    - それ以外（タスクごとに立てる部署・作業など、名前で立て直せない部署）は、担当者の会社の窓口。
    担当者の会社が端末に開いていないなどで宛先が決まらなければ None（知らせだけ書く）。"""
    company, _, name = holder.rpartition("/")
    try:
        got = deliver_target.find_target(book, holder)
    except deliver_target.DeliverError:
        return None
    d = got.get("department")
    if d is not None:
        now = d["attrs"].name
        if now == name or name in gitx.former_names(d["attrs"]):
            return None
        return f"{company}/{now}", f"担当者 {holder} の名前の部署が無く、同じ役の部署 {now} が立っているので、そこに頼む"
    if got.get("asked") and not got.get("per_ask"):   # until-idle の受け持ち（per-ask はタスクごとの部署なので担当者の名前で立たない）
        return holder, f"担当者の部署が立っていないので、until-idle の受け持ち {name} に頼んで部署を立てる"
    try:
        deliver_target.find_target(book, company)
    except deliver_target.DeliverError:
        return None
    return company, f"担当者 {holder} の部署が立っておらず、名前で立て直せないので、会社 {company} の窓口に頼む"


def asker(company: Company, found: roster.Survey, asks: autoask.AutoAsk) -> Reach:
    """notify に渡す、担当者の部署が立っていないリマインダーをタスクにする関数（company は --due が見ている会社、found は会社と部署を読んだ答え
    〔roster.Survey〕、asks は送る口〔autoask.AutoAsk〕）。(渡す物, 試し打ちか) → (出す行, タスク番号か None)
    か None（担当者の部署が立っているか、宛先か依頼元が決まらないので、知らせで渡す）。タスクは --due の外から打った形で、starts.fire と
    同じ口で送る。依頼元は担当者の会社の窓口で、結果報告は窓口の待ち受けに届く。タスクが通らなければ (出す行, None) を返し、
    reminded の行を書かずに次の --due で頼み直す。"""
    git = asks.ports.git
    book = deliver_target.Book(found.companies, company["root"], shaperole.current_role(found.settings, git))

    def reach(call: Call, dry_run: bool) -> tuple[str, AskId | None] | None:
        how, named = route(call.holder, book), f"{call.what} タスク番号 {call.id}"
        if how is None:
            return None
        to, why = how
        boss = askboss.desk_boss(call.holder.rpartition("/")[0], book.companies, book.here, book.current, git)
        if boss is None:
            return None
        if dry_run:
            return f"頼む: {named} を {to} に（{why}）", None
        ask_id = deliver.new_id(asks.ports.now())
        asked, _ = asks.send(company["root"], to, text=call.line, ask_id=ask_id, forward=False, title=f"{call.what}（タスク番号 {call.id}）", from_boss=boss)
        if asked.id is None:
            return f"頼めなかった: {named} を {to} に（終了の値 {asked.code}。次の --due で頼み直す）", None
        return f"頼んだ: {named} を {to} に タスク番号 {ask_id}（{why}）", ask_id
    return reach


def _notify_one(inbox: InboxDir, call: Call, about: AskId | None, now: float, dry_run: bool, reach: Reach | None) -> str:
    """渡す物 call を担当者に渡し、出す 1 行を返す。about は知らせの行の id（リマインダーの番号。タスクの番号を書くとタスクの更新の時刻が
    進むので、返事の期限では None）。reminded の行は渡せたときだけ残す（頼めなかった・dry_run なら書かない）。"""
    asked = reach(call, dry_run) if reach else None
    if asked:
        said, child = asked
        if child:
            deliver.log(inbox, {"id": call.id, "kind": remind.REMINDED, "at": now, "why": call.why, "child": child})
        return said
    told = f"{call.what} タスク番号 {call.id}（{call.why}）を {call.holder} に"
    if dry_run:
        return f"知らせる: {told}"
    deliver.log(inbox, wake.notice(call.holder, wake.NOTE, wake.Letter(about, None, call.line), now))
    deliver.log(inbox, {"id": call.id, "kind": remind.REMINDED, "at": now, "why": call.why})
    return f"知らせた: {told}"


def notify(inbox: InboxDir, common_dir: Callable[[str], str | None], now: float, dry_run: bool = False, reach: Reach | None = None) -> list[str]:
    """--due の中で、その会社の受信箱のリマインダーのうち、見る時が来てまだ知らせていない物を、担当者の待ち受けへログの知らせで渡す。
    知らせの行そのものが知らせた印で（remind.project）、2 度は知らせない（RFC 9074 の VALARM の ACKNOWLEDGED と同じく、受けたかを
    返さない知らせは送った時に印す）。続けて kind reminded の行に来た訳を残す。reach（asker の返す関数）がタスクにした物は、知らせの
    行を書かず、reminded の行にタスク番号（child）を残す。タスクが通らなかった物は reminded を書かず、次の --due で頼み直す。dry_run なら書かずに、知らせる物を言うだけ。出す行の並びを返す。"""
    rems = {i: r for i, r in remind.project(deliver.records(inbox)).items() if not r["closed"] and not r["reminded"]}
    if not rems:
        return []
    tasks: Mapping[AskId, TaskView] = {}
    if any(r["after"] for r in rems.values()):
        _, rows = todo.inboxes_from([inbox], common_dir)
        tasks = ledger.build(rows)["tasks"]
    out = []
    for r, why in due(rems, tasks, now):
        if r["holder"]:
            line = (f"リマインダーです（タスク番号 {r['id']}。{why}）: {r['text']}。見たら {installed.RUN} --remind-done {r['id']} で閉じる"
                    "（まだ早ければ閉じて、見る日を替えて --remind で立て直す）")
            out.append(_notify_one(inbox, Call("リマインダー", r["id"], r["holder"], why, line), r["id"], now, dry_run, reach))
    return out


def _asker(row: LogRow, common_dir: Callable[[str], str | None]) -> tuple[str | None, str | None]:
    """タスクの行 row の依頼元の (名前, 会社の受信箱)。依頼元（boss）を書いていない前の版の行では、打った側と、その作業場の会社の受信箱（作業場が
    もう無ければ、本文を置いた受信箱）。"""
    boss = row.get("boss")
    if boss is not None:
        return logrow.party_of(boss).get("name"), logrow.party_of(boss).get("inbox")
    sender = logrow.party_of(row.get("from"))
    place = sender.get("place")
    common = common_dir(place) if place and os.path.isdir(place) else None
    return sender.get("name"), deliver.inbox_of(common) if common else os.path.dirname(row.get("file") or "")


def notify_late(inbox: InboxDir, company: str, common_dir: Callable[[str], str | None], now: float, dry_run: bool = False, reach: Reach | None = None) -> list[str]:
    """--due の中で、会社 company の受信箱に在るタスクのうち、返事の期限を過ぎた物（blocked.late）を、依頼元の部署か窓口に、1 回の頼みにつき 1 度だけ
    知らせる。同じタスクの行は受けた会社のログにも在るので、依頼元の会社の受信箱を見る回だけが知らせる。渡し方はリマインダーと同じ（_notify_one）で、
    依頼元の部署が立っていなければ reach が既定の担当者（route の順）に頼む。出す行の並びを返す。"""
    if not blocked.late(deliver.records(inbox), now, untold=True):
        return []   # ほかの会社のログをたどるのは、知らせる物が在りそうなときだけ
    out = []
    for x in blocked.late(todo.inboxes_from([inbox], common_dir).rows, now, untold=True):
        name, home = _asker(x.ask, common_dir)
        if not name or home != inbox:
            continue
        to = logrow.party_of(x.ask.get("to"))
        why = f"返事の期限 {remind.stamp(x.due)} を過ぎた"
        line = (f"頼んだタスクの返事がまだ来ていない（タスク番号 {x.id}「{x.ask.get('title') or '題なし'}」、宛先 {to.get('company') or '-'}/{to.get('name') or '-'}。{why}）。"
                f"様子を {installed.RUN} --todo {x.id} で見て、止まっていれば --nudge <部署> で動かし、要らなくなっていれば --withdraw {x.id} で閉じる。"
                "この知らせは 1 度だけ")
        out.append(_notify_one(inbox, Call("返事の期限", x.id, wakenames.address(company, name), why, line), None, now, dry_run, reach))
    return out
