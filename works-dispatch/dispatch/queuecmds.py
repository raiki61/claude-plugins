"""順番待ちのタスクを扱うコマンドの流れ。`--take`（取り出す・ほかの部署に頼み直す）・`--withdraw`（中止する）・`--first`（先頭に回す）。
タスクを積む段（askqueue.py）と、`--ask` の流れ（askflow.py）は持たない（`--take --ask` は askflow.ask を呼ぶ）。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import pathlib
import typing

import installed
from kit import filex
from kit.outcome import Refused
import deptattrs
import gitx
import askflow
import queues
import roster
import taskmarks
import deliver_front
import wakemark
import wakequeue
from nodes import deliver, wake
from ports import chat, term
from taskcore import ledger, logrow

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from gitcore import GitDir
    import todo
    from asktypes import StartDept
    from collections.abc import Sequence
    from companytypes import Company
    from taskcore.viewtypes import LogRow
    from wiring import Ports


GONE = "、見つけた後にほかが取ったか、ほかの順番待ちへ移した（もう一度打つと、今の場所を探し直す）"


def take(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int:
    """--take <タスク番号>。順番待ちの 1 件を、積んだ順を飛ばして取り出す（2d707e）。--ask を添えなければ、打った部署（その順番待ちの
    持ち主）が今受ける（待ち受けが渡すときと同じに、依頼元の属性を書いてタスクの 1 行を出す）。--ask <宛先>（と --task・--branch）を
    添えれば、タスク番号と依頼元をそのままに、ほかの部署に頼み直す（担当が手一杯のときに、受け持ちの名前の付いた作業へ回す。結果報告は
    元の依頼元に返る）。--text は回す側の添え書きで、元の本文の前に置く。取り出しと回した先はログに kind taken で残す。終了の値を返す。"""
    if a.ask is None:
        return _take_here(a, ports, cwd)
    item, notes = queues.find_queued(a.take, a.config, ports, cwd)
    if item is None:
        print("\n".join(notes + [f"止めた: タスク番号 {a.take} はどの順番待ちにも無い（もう渡ったか、中止された）"]))
        return 2
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.take} を順番待ち（{os.path.dirname(item['path'])}）から取り、{a.ask} に頼み直す"
                                 f"（依頼元 {deptattrs.Attrs.of(item.get('marks') or {}).boss or '-'} はそのまま）"]))
        return 0
    with wakequeue.hold(item) as held:   # 頼めなければ、抜けるときに元の順番待ちの同じ場所へ戻る
        if held is None:
            print("\n".join(notes + [f"止めた: タスク番号 {a.take} は{GONE}"]))
            return 2
        return _ask_again(a, ports, cwd, task, held)


def _ask_again(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, held: wakequeue.Held) -> int:
    """順番待ちから手元に取った件 held を、ほかの部署に頼み直す（--take --ask）。届けた段（askqueue の enqueue・deptstart の _receive）が、
    渡した hand で届いたことを知らせる。届かないまま返るか例外が出れば、件は元の順番待ちに戻る。終了の値を返す。"""
    item = held.item
    brief, body = item.get("file"), None
    added = [x for x in item.get("added") or [] if isinstance(x, str)]
    if a.text or added:
        try:
            body = pathlib.Path(brief or "").read_text(encoding="utf-8")   # 本文のファイルの無い件は、読めないのと同じに戻す
        except (OSError, TypeError) as e:
            print(f"止めた: タスク番号 {a.take} のタスクのファイルを読めないので、元の順番待ちに戻した（{e}）")
            return 2
        # 回す側の添え書き（担当が回したこと・避けるファイルなど）を元のタスクの本文の前に、積んだ後の足し（--note）を後ろに置く。
        # 足しは順番待ちの件にだけ在り、頼み直しは本文から新しいタスクを組むので、本文に移さないと回した先に届かない
        text = "\n\n---\n\n".join([body.rstrip("\n"), "\n".join(added)]) + "\n" if added else body
        common = ports.git.common_dir(cwd)
        brief = deliver.put(deliver.inbox_of(common) if common else wakequeue.inbox_of(item), f"{item.get('id')}-ask.md",
                            deliver_front.wrap(a.text, text) if a.text else text)
    marks = item.get("marks") or {}
    ns = argparse.Namespace(**{**vars(a), "brief": brief, "text": None, "ask_id": item.get("id"), "title": item.get("title"), "hand": held,
                               "from_boss": {k: v for k, v in marks.items() if k == "boss" or k.startswith("boss-")}})
    try:
        asked = askflow.send(ns, ports, cwd, task)
        # 終了の値が 0 以外でも、タスクが宛先に届いていれば（起動が確認の画面で止まった・窓につなげなかったなど）戻さない。戻すと同じタスクが 2 度渡る
        if asked.id:
            held.handed()
    finally:
        if not held.done:
            _restore_body(item, body)
    if not held.done:
        print(f"タスク番号 {a.take} を {a.ask} に頼み直せなかったので、元の順番待ちの同じ場所に戻した")
        return asked.code
    queues.log_taken(item, {"id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "to": {"ask": a.ask}, "name": a.task, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    return asked.code


def _restore_body(item: wakequeue.Found, body: str | None) -> None:
    """順番待ちに戻る件の、タスクのファイルを戻す。添え書きか足しを入れた本文は元のタスクのファイルと同じ名前に書くので、body（元の本文。
    何も入れていなければ None）に戻す（重ねて包まないように）。"""
    if body is None:
        return
    file = item["file"]
    assert file is not None   # body が在るのは、_ask_again がこのファイルを読めたとき
    try:
        pathlib.Path(file).write_text(body, encoding="utf-8")
    except OSError as e:
        print(f"注記: タスクのファイルを元の本文に戻せなかった（{e}）。添え書きか足しの入ったまま順番待ちに在る")


def _take_here(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    common = ports.git.common_dir(cwd)
    attrs = ports.attrs(cwd) if common else deptattrs.NONE
    if not common or not attrs.role:
        print(f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role が無い）。ほかの部署の順番待ちから回すなら --ask <宛先> を添える")
        return 2
    place_dir = ports.git.git_dir(cwd)
    assert common and place_dir   # 役の属性を読めた場所なので、git の場所
    inbox = deliver.inbox_of(common)
    with wakemark.ask_lock(inbox, place_dir):   # 待ち受けが同じ間に順番待ちのタスクを渡して、属性を書き換えないように
        return _take_locked(a, ports, cwd, common, place_dir)


def _take_locked(a: argparse.Namespace, ports: Ports, cwd: str, common: str, place_dir: GitDir) -> int:
    inbox, attrs = deliver.inbox_of(common), ports.attrs(cwd)
    held = wake.pending(attrs)
    if held:
        print(f"止めた: タスク番号 {held} をまだ結果報告していない（依頼元の属性は 1 組なので、結果報告してから取る。今のタスクを手放して回すなら、"
              f"ほかの部署から --take {a.take} --ask <宛先>）")
        return 2
    item = wakequeue.find(inbox, a.take)
    if item is None or os.path.dirname(item["path"]) != wakequeue.queue_dir(inbox, place_dir):
        print(f"止めた: タスク番号 {a.take} はこの部署の順番待ちに無い（ほかの部署の物を回すなら --ask <宛先> を添える）")
        return 2
    skipped = [q.get("id") for q in wakequeue.queued(inbox, place_dir)]
    skipped = skipped[:skipped.index(a.take)] if a.take in skipped else []
    if a.dry_run:
        print(f"タスク番号 {a.take} を順番待ちから取り、この部署で今受ける（先に積まれた {len(skipped)} 件を飛ばす）")
        return 0
    taken = _receive(ports, taskmarks.Receiver(cwd, gitx.root_of(common), inbox, ports.git), item, {
        "id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
        "to": {"name": attrs.name, "role": attrs.role}, "skipped": skipped, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    if isinstance(taken, int):
        return taken
    print("\n".join([f"タスク番号 {a.take} を順番待ちから取った（先に積まれた {len(skipped)} 件" + (f"〔{'・'.join(skipped)}〕" if skipped else "")
                      + "は順番待ちに残る）。このタスクを今受ける:", deliver.queued_text(taken, installed.RUN, wake.wake_text)]))
    return 0


def _receive(ports: Ports, here: taskmarks.Receiver, item: wakequeue.Found, row: LogRow) -> wakequeue.Found | int:
    """順番待ちの件 item を取り、取った行 row をログに、受けた印を部署の場所 here の属性に書く。取った時の件を返す。取れなければ訳を出して終了の値。"""
    # 同じタスクに会話を 2 本立てない（taskclaim。my_notes のタスク f0e56a）: ほかの部署が生きた lease を持つタスクは取らない
    import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
    book = taskclaim.Book([wakequeue.inbox_of(item), deptattrs.Attrs.of(item.get("marks") or {}).boss_inbox], ports.git, ports.env)
    claimed = taskclaim.take(item.get("id"), here.root, ports.git.branch(here.cwd), book)
    if isinstance(claimed, taskclaim.Held):
        print(f"止めた: {claimed.why}")
        return 1
    stamp = claimed.stamp if isinstance(claimed, taskclaim.Taken) else None
    got = here.receive(item, row, {taskclaim.ATTR: stamp}, queues.inboxes_for(item))
    if got is not None and not isinstance(got, Refused):
        return got
    why = "はほかが先に取った" if got is None else f"を順番待ちから消した（{got.why}）"
    print("\n".join([f"止めた: タスク番号 {item['id']} {why}"] + [f"注記: {x}" for x in [taskclaim.release(stamp, book) if stamp else None] if x]))
    return 2


def withdraw(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--withdraw <タスク番号>。順番待ちの 1 件を中止する（渡さずに消し、順番待ちの在る受信箱と依頼元の受信箱のログに kind withdrawn で
    残す。依頼元が中止を頼んだときや、段取りが同じタスクを別の道で出し直したとき）。順番待ちに無ければ、ログがまだ開いていると
    出すタスクを、中止の行を足して閉じる（_withdraw_stray）。終了の値を返す。"""
    try:
        companies, notes = roster.survey(a.config, ports).companies, list[str]()
    except term.Error as e:
        companies, notes = [], [f"{term.NAME} を読めないので、打った場所の会社と、そのログがたどれる会社だけを探した（{e}）"]
    item = queues.find_queued(a.withdraw, a.config, ports, cwd, companies)[0]
    if item is None:   # herdr に開いていない会社の順番待ちも、ログがたどれれば探す
        logs = queues.read_ledger(ports, cwd, companies)
        item = next((got for got in (wakequeue.find(x, a.withdraw) for x in logs.inboxes) if got), None)
        if item is None:
            return _withdraw_stray(a, ports, cwd, companies, logs, notes)
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.withdraw} を順番待ち（{os.path.dirname(item['path'])}）から中止する"]))
        return 0
    if not taskmarks.take_out(item, {"id": item.get("id"), "kind": "withdrawn", "at": ports.now(), "from": os.path.dirname(item["path"]),
                                     "by": {"session": chat.session_of(ports.env), "place": cwd}}, queues.inboxes_for(item)):
        print("\n".join(notes + [f"止めた: タスク番号 {a.withdraw} は{GONE}"]))
        return 2
    print("\n".join(notes + [f"タスク番号 {a.withdraw} を順番待ちから中止した（ログに残した）"]))
    return 0


def _withdraw_stray(a: argparse.Namespace, ports: Ports, cwd: str, companies: Sequence[Company], logs: todo.Logs, notes: list[str]) -> int:
    """順番待ちに無いのに、読んだログ logs（todo.Logs）の射影が開いている（順番待ち・進行中・回答待ち）と出すタスクを、中止の行を足して閉じる。
    ログに閉じる行の無いまま、順番待ちの件が消えた（--withdraw の無かった 2026-10-17 の朝に、段取りが my_notes の 6 件を手で
    動かした）か、受けた部署の作業場が結果報告せずに消えた（my_notes の 75aeee）タスクで、閉じないと --todo に開いている物として残り続ける。
    古い行は書き換えず、行を足す（docs/ledger.md）。順番待ちに無いだけでは閉じない: --take --ask が件を手元に持って頼み直している間も
    順番待ちには無いので、手元に持つ錠（wakequeue.in_hand）を取り、その中でログと順番待ちを読み直してから決める（_close_stray）。終了の値を返す。"""
    i = a.withdraw
    why = _not_open(logs, i)
    if why:
        print("\n".join(notes + [why]))
        return 2
    inboxes = {filex.folded(x): x for x in logs.inboxes if os.path.isdir(x)}   # 同じ受信箱の錠を、別の書き方のパスで 2 度取らない
    with contextlib.ExitStack() as locks:
        if not all([locks.enter_context(wakequeue.in_hand(x, i)) for x in inboxes.values()]):
            print("\n".join(notes + [f"止めた: タスク番号 {i} は、今ほかの処理が部署に渡しているか、ほかの部署へ頼み直している（--take --ask）。終わってからもう一度打つ"]))
            return 2
        logs = queues.read_ledger(ports, cwd, companies)
        why = _not_open(logs, i)
        if why:
            print("\n".join(notes + [why]))
            return 2
        return _close_stray(a, ports, cwd, logs, notes)


def _not_open(logs: todo.Logs, i: AskId) -> str | None:
    """ログ logs の射影で、タスク i が開いていなければ、中止できない訳の行。開いていれば None。"""
    t = ledger.build(logs.rows)["tasks"].get(i)
    if t is None:
        return f"止めた: タスク番号 {i} はどの順番待ちにも、読んだログにも無い（短い 6 桁でなく、長いタスク番号で渡す）"
    if t["state"] not in ("queued", "working", "waiting"):
        return f"止めた: タスク番号 {i} はどの順番待ちにも無く、ログではもう閉じている（{t['label']}）"
    return None


def _close_stray(a: argparse.Namespace, ports: Ports, cwd: str, logs: todo.Logs, notes: list[str]) -> int:
    """手元にも無いと確かめたタスクに、中止の行を足す。行には前の状態（was）と訳（why）を書く。順番待ちに在るか、受けた部署がまだそのタスクを
    受けていれば（属性のタスクがその番号で、まだ結果報告していない）閉じない。確かめと書き込みは、その部署の待ち受けと --ask と同じ錠の中でする
    （--ask は頼んだ行を書いてから件を積み、待ち受けは件を手元へ移してから属性を書くので、その間に確かめると、積んでいるか渡している最中の
    タスクを閉じてしまう）。終了の値を返す。"""
    i = a.withdraw
    t = ledger.build(logs.rows)["tasks"][i]
    place = ledger.received_at(logs.rows, i)
    there = place if place and os.path.isdir(place) else None
    common = ports.git.common_dir(there) if there else None
    lock = wakemark.ask_lock(deliver.inbox_of(common), ports.git.git_dir(there)) if there and common else contextlib.nullcontext()
    with lock:
        if any(wakequeue.find(x, i) for x in logs.inboxes):
            print("\n".join(notes + [f"止めた: タスク番号 {i} は、探した後に順番待ちに積まれた。もう一度打つと中止する"]))
            return 2
        if there and wake.pending(ports.attrs(there)) == i:
            print("\n".join(notes + [f"止めた: タスク番号 {i} は {place} の部署がまだ受けている（中止するなら、その旨を --note {i} で足す）"]))
            return 2
        why = ("順番待ちの置き場に無い" if t["state"] == "queued" else
               f"受けた作業場 {place} がもう無い" if place and not there else
               f"受けた作業場 {place} の部署は、今はこのタスクを受けていない" if place else "受けた作業場がログに無い")
        if a.dry_run:
            print("\n".join(notes + [f"タスク番号 {i} は、{why}ので、ログで「{t['label']}」と出るタスクを中止で閉じる"]))
            return 0
        # タスクの行の在る受信箱のそれぞれに足す（頼んだ会社と受けた会社）
        deliver.log_each([x for x in logs.inboxes if any(logrow.subject(r) == i for r in deliver.records(x))],
                  {"id": i, "kind": "withdrawn", "at": ports.now(), "was": t["state"], "why": why,
                   "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {i} は、{why}ので、ログで「{t['label']}」と出るタスクを中止で閉じた（ログに行を足した）"]))
    return 0


def first(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--first <タスク番号>。順番待ちの 1 件を、その順番待ちの先頭に回す（急ぐ物を先にする。渡すのは今までどおり待ち受けで、今のタスクの
    結果報告の後）。後から回した物ほど前に並ぶ。ログに kind reordered で、追い越した件と一緒に残す。終了の値を返す。"""
    item, notes = queues.find_queued(a.first, a.config, ports, cwd)
    if item is None:
        print("\n".join(notes + [f"止めた: タスク番号 {a.first} はどの順番待ちにも無い（もう渡ったか、中止された）"]))
        return 2
    line = [q.get("id") for q in wakequeue.listed(os.path.dirname(item["path"]))]
    passed = line[:line.index(a.first)] if a.first in line else []
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.first} を順番待ち（{os.path.dirname(item['path'])}）の先頭に回す（{len(passed)} 件を追い越す）"]))
        return 0
    if not wakequeue.edit(item, lambda now: {**now, "front": ports.now()}):
        print("\n".join(notes + [f"止めた: タスク番号 {a.first} は{GONE}"]))
        return 2
    queues.log_taken(item, {"id": item.get("id"), "kind": "reordered", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "passed": passed, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {a.first} を順番待ちの先頭に回した（{len(passed)} 件" + (f"〔{'・'.join(passed)}〕" if passed else "")
                              + "を追い越した。ログに残した）。今のタスクの結果報告の後に待ち受けが渡す"]))
    return 0
