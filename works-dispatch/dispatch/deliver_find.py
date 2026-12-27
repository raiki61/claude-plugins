"""結果報告（--deliver）が返すタスクを引き当てる部品と、要約に入れる前の写しの検査（--for の引き当て・結果報告済みの止め・担当者に書けるタスク番号・
持ち主の問いの写し）。段の並びと送り方は delivers.py、送った後の閉じ方は deliver_close.py が持つ。流れから呼ばれる部品。
"""

from __future__ import annotations

import os
import typing

import askboss
import deptattrs
import gitx
import todo
from nodes import deliver
from taskcore import ledger, logrow, logs, remind, states
from taskcore import questions as Q

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from collections.abc import Sequence
    from delivertypes import OpenQuestion
    from taskcore.viewtypes import LogRow, RowParty
    from wiring import Ports


def forwarded_ask(inbox: InboxDir, ask_id: AskId) -> LogRow | None:
    """--deliver --for の引き当て: 受信箱のログから、回した元のタスク（id）か回した先のタスク（child）が ask_id の forwarded の行の
    最後の 1 件。無ければ None。"""
    rows = [r for r in deliver.records(inbox) if r.get("kind") == "forwarded" and ask_id in (r.get("id"), r.get("child"))]
    return rows[-1] if rows else None


def caused_ask(rows: Sequence[LogRow], ask_id: AskId) -> LogRow | None:
    """--deliver --for の 2 つ目の引き当て: cause 付きの --ask で回した子のタスク（受けたタスクを閉じずに、未解決の質問などをほかの部署へ
    回した物）。ask_id が子の番号（kind ask の行の id）か、子を出した元の番号（その行の cause）なら、子の行の cause_boss（--ask が
    書く）か、それが無ければ元の番号の kind ask の行（依頼元の受信箱のログに在る。依頼元が部署でない会話でも、別の会社でも在る）から
    依頼元を組み立て、forwarded の行と同じ形（id と boss）で返す。無ければ None。rows は会社をまたいでたどったログの行（todo.inboxes_from）。"""
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("cause")]
    # 子の番号に当たる行を先に見る（cause で当てると、子がさらに回した孫の行を拾う）。同じタスク番号の行が何本も在れば最初の行
    # （--take で回し直した行は、回し直した部署が受けているタスクを cause に書く）
    children = [r for r in asks if r.get("id") == ask_id] or [r for r in asks if r.get("cause") == ask_id]
    if not children:
        return None
    origin = children[0]["cause"]
    lent = children[0].get("cause_boss")
    if isinstance(lent, dict):
        return {"id": origin, "boss": lent, "from": children[0].get("from")}
    # cause_boss を書く前の版の行: 元のタスクの行の依頼元（ログの行のファイルの置き場や作業場からたどれた受信箱に在る物だけ）
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("id") == origin and r.get("file") and r.get("from")]
    if not asks:
        return None
    sender = logrow.party_of(asks[-1]["from"])
    return {"id": origin, "from": children[0].get("from"),
            "boss": {"name": sender.get("name"), "session": sender.get("session"), "account": sender.get("account"),
                                   "pane": None, "inbox": logs.inbox_of_file(asks[-1]["file"])}}


def sent_elsewhere(record: LogRow, rows: Sequence[LogRow], ask_id: AskId, attrs: deptattrs.Attrs, top: str) -> str | None:
    """--deliver --for で引き当てた行（forwarded の行か、cause 付きの子のタスクの行）を書いたのがこの部署でなければ、止める訳を返す。
    この部署なら None。この部署かは、行の from の名前が属性 company.name か前の名前（company.former-names。--handover で継いだ名前も
    入る）と同じか、from の場所がこの作業場（top）の中かで見る（from の無い前の版の行は通す）。ほかの部署が回したタスク番号を --for に渡すと、その部署の依頼元へ届く（2026-10-18 の割り振り。点検から
    受けたタスク 481db2 の要約を --for 481db2 で返そうとし、届け先が割り振り自身に決まった。my_notes の段取りのタスク b54685）。"""
    sender = record.get("from")
    if not isinstance(sender, dict) or _sent_here(sender, attrs, top):
        return None
    place = sender.get("place")
    lines = [f"止めた: タスク番号 {ask_id} を回したのはこの部署（{attrs.name or top}）でなく {sender.get('name') or place or '-'}。--for は、"
             "この部署が回したタスクの答えを、この部署の依頼元へ返す口。この部署が受けたタスクの答えは、そのタスクを受けている間に --for を"
             "付けずに --deliver で返す"]
    done = [r for r in rows if states.is_report(r) and r["ask"] == ask_id]
    if done:
        lines.append(f"- タスク番号 {ask_id} は、{logrow.party_of(done[-1].get('from')).get('name') or '-'} が結果報告 {done[-1].get('id')} で返して閉じている。"
                     "この要約は送らない")
    return "\n".join(lines)


def _sent_here(sender: RowParty, attrs: deptattrs.Attrs, top: str) -> bool:
    """ログの行の from（辞書）がこの部署か: from の名前が属性 company.name か前の名前（company.former-names）と同じか、from の場所が
    この作業場（top）の中か。"""
    if attrs.name and sender.get("name") in [attrs.name] + gitx.former_names(attrs):
        return True
    place = sender.get("place")
    return bool(place and top and (os.path.normpath(place) == os.path.normpath(top)
                                   or os.path.normpath(place).startswith(os.path.normpath(top) + os.sep)))


def told_ask(rows: Sequence[LogRow], ask_id: AskId, attrs: deptattrs.Attrs, top: str) -> LogRow | None:
    """--deliver --for に、この部署が前に結果報告したタスクを渡したときの引き当て: rows（会社をまたいでたどったログの行）のうち、この部署が
    出した、タスク ask_id の本物の結果報告の行（states.is_report）の最後の 1 件から、その宛先を依頼元にした forwarded の行と同じ形
    （id と boss）を返す。依頼元の受信箱は、要約を置いたファイルの置き場。無ければ None。"""
    sent = [r for r in rows if states.is_report(r) and r["ask"] == ask_id and isinstance(r.get("from"), dict)
            and _sent_here(logrow.party_of(r["from"]), attrs, top) and isinstance(r.get("to"), dict) and r.get("file")]
    if not sent:
        return None
    to = logrow.party_of(sent[-1]["to"])
    return {"id": ask_id, "boss": {"name": to.get("name"), "session": to.get("session"), "account": to.get("account"),
                                   "pane": to.get("pane"), "inbox": logs.inbox_of_file(sent[-1]["file"])}}


def again_unsure(attrs: deptattrs.Attrs) -> str:
    """--deliver --again を、今受けているタスク（company.ask）をまだ結果報告していないときに打ったときの、止める訳。--again は結果報告した
    タスクの続きを返す口なので、今のタスクの答えか、前に結果報告したタスク（company.delivered）の続きかを、打つ側に決めさせる。前は
    今のタスクへ黙って送り、前のタスクの続きの要約が、後から渡されたタスクの結果報告としてそのタスクを閉じた（2026-12-10。タスク 957fdb の続きが
    タスク d245a9 を閉じた。タスク 8d766c）。"""
    ask, done = attrs.ask, attrs.delivered
    now = f"今受けているタスク（タスク番号 {ask}）はまだ結果報告していない" if ask else "今受けているタスクが無い"
    lines = [f"止めた: --again は今のタスクを結果報告した後の続きを返す口だが、{now}。どのタスクへの要約かを決めて打ち直す"]
    if ask:
        lines.append(f"- 今のタスク {ask} の答えなら: --again を外す")
    if done and done != ask:
        lines.append(f"- 前に結果報告したタスク {done} の続きなら: --again の代わりに --for {done} を付ける（{done} の依頼元へ返し、今のタスクは閉じない）")
    return "\n".join(lines)


def delivered_already(attrs: deptattrs.Attrs) -> str:
    """今受けているタスク（company.ask）を結果報告した後に、--again も --for も無く --deliver を打ったときの、止める訳。前は黙って同じタスク番号へ
    2 通目を送り、ほかのタスクの要約が完了したタスクの結果報告として依頼元に届いた（2026-10-18 の割り振り。タスク番号 311e99 の結果報告の 26 秒後に、
    別のタスク 481db2 の要約を --for を付けずに送った。my_notes の段取りのタスク b54685）。"""
    ask = attrs.ask
    inbox = attrs.boss_inbox
    if inbox and os.path.isdir(inbox) and any(r.get("kind") == "forwarded" and r.get("id") == ask for r in deliver.records(inbox)):
        return (f"止めた: 今のタスク（タスク番号 {ask}）は --forward で回して閉じた。回した先の結果か問いを返すなら --for {ask} を付けて打ち直す"
                "（--again は要らない）")
    lines = [f"止めた: 今のタスク（タスク番号 {ask}）はもう結果報告した。この要約がそのタスクの続き（結果報告の後に出た、判断の要ること・直し）なら、"
             "下のタスクの本文と送った要約を見比べてから --again を付けて打ち直す。ほかのタスクの答えなら、そのタスク番号を --for に渡す"
             "（この部署が --forward で回して閉じたタスクか、この部署がタスクを受けている間に --ask で回したタスク）。この部署が前に受けたタスクの要約は送らない"
             "（そのタスクは、受けていた間の結果報告か、回した先の部署の結果報告で閉じている）"]
    if inbox and os.path.isdir(inbox):
        body = os.path.join(inbox, f"{ask}-ask.md")
        if os.path.isfile(body):
            lines.append(f"- タスクの本文: {body}")
        sent = [r for r in deliver.records(inbox) if states.is_report(r) and r["ask"] == ask and r.get("file")]
        if sent:
            lines.append(f"- 送った要約: {sent[-1]['file']}")
    return "\n".join(lines)


def for_attrs(attrs: deptattrs.Attrs, record: LogRow) -> deptattrs.Attrs:
    """回して閉じたタスクへ結果報告するときの属性: 受けたタスクと依頼元を forwarded の行の物に替える（ほかの属性は今の場所の物）。"""
    return attrs.over({"ask": record["id"], **{k: (record.get("boss") or {}).get(f) for k, f in askboss.BOSS_FIELDS.items()}})


def ledger_asks(attrs: deptattrs.Attrs, ports: Ports, cwd: str) -> set[str]:
    """ログの、届いたタスクと閉じていないリマインダーの番号の集まり（結果報告の未解決の質問の担当者を確かめる）。打った場所の会社と依頼元の
    受信箱から、--todo と同じく行が指すほかの会社の受信箱へたどる（ほかの会社に回したタスクも担当者に書ける）。届かなかったタスク（failed）は
    --todo が閉じた物と見て追わないので入れない。リマインダーは、後でしか起きない事を追う疑問の担当者に書け、閉じるまで --todo が
    続きとして追う。閉じたリマインダーは追う物が無いので入れない（my_notes のタスク 20261020-195701-cbef3b）。"""
    common = ports.git.common_dir(cwd)
    starts = deliver.place_inboxes(common, attrs)
    rows = todo.inboxes_from(starts, ports.git.common_dir)[1]
    view = ledger.build(rows, reminders=remind.project(rows))
    return ({i for i, t in view["tasks"].items() if t["state"] != "failed"}
            | {i for i, r in view["reminders"].items() if not r["closed"]})


def copy_problems(questions: Sequence[OpenQuestion] | None, attrs: deptattrs.Attrs, ports: Ports, cwd: str) -> list[str]:
    """持ち主の問いの写しの検査（タスク 327e3d）。頭書きの [[open]] の of（上へ返す問いの元）を、たどったログで束の id（元の問いの「結果報告の
    番号#番号」。taskcore/questions.resolve）に引いて questions の中に書き戻し、引けない物と、今のタスク（attrs の ask）の下のタスクの結果報告の
    閉じていない持ち主の問いのうち、of でも前の結果報告でも指していない物（questions.unlinked）を、止める訳の並びで返す。写して返した問いと元を
    機械が同じ問いと知らないと、写しを閉じても元が開いたまま --board の回答待ちに残る（example-app の窓口の結果報告 93beed）。--for で
    回した子の答えを返すときも、attrs の ask は元のタスクなので同じに見る。"""
    common = ports.git.common_dir(cwd)
    starts = deliver.place_inboxes(common, attrs)
    if not starts:
        return []
    rows = todo.inboxes_from(starts, ports.git.common_dir)[1]
    out: list[str] = []
    for n, q in enumerate(questions or [], 1):
        if isinstance(q.get("of"), str) and q["of"].strip():
            root = Q.resolve(rows, q["of"].strip())
            if isinstance(root, Q.Unmatched):
                out.append(f"頭書きの open の {n} 件目の of {q['of'].strip()}: {root.why}")
            else:
                q["of"] = root
    ask_id = attrs.ask
    if out or not ask_id:
        return out
    view = ledger.build(rows)
    task = view["tasks"].get(ask_id)
    below = list(dict.fromkeys(task["children"] + task["follows"])) if task else []
    linked = {q["of"] for q in questions or [] if isinstance(q.get("of"), str)}
    for g in Q.unlinked(rows, below, ask_id, linked):
        m = next(m for m in g["members"] if m["ask"] in below)
        out.append(f"下のタスク {m['ask']} の結果報告 {m['deliver']} の持ち主の問い #{m['n']} が閉じていない（{m['file'] or '要約のファイル不明'}）。"
                   f"上へ返すなら、その問いを [[open]] に書き、of = \"{m['deliver']}#{m['n']}\" で元を指す（文は書き直してよい）。"
                   f"自分で答えたか要らなくなったなら、--settle {m['deliver']}#{m['n']} --text <訳> で閉じてから打ち直す")
    return out
