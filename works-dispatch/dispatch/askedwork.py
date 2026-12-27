"""部署がほかへ頼んだタスクのうち、答えの出ていない物を、受信箱のログから引く。--done が断る訳（asked_open）と、結果報告の後の差し戻しを
待つ訳（handed_open）に使う。どのログを読むかと、どの行をこの部署が頼んだと見るかを持つ。

endings.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import os
import typing

from kit import filex
import deptattrs
import gitx
import todo
from nodes import deliver
from taskcore import ledger, logrow, logs, remind, states, todoview

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from collections.abc import Iterable
    from gittypes import Git
    from taskcore.viewtypes import LogRow


def asked_open(inbox: InboxDir, attrs: deptattrs.Attrs, cwd: str) -> list[str]:
    """この部署（名前と場所）が頼んで、まだ返事（結果報告）の来ていないタスク番号の並び。タスクの行は頼んだ側の会社の受信箱に残る。
    この部署の結果報告で、未解決の質問の担当者に書いたタスク番号（handed_over）は除く。"""
    handed = handed_over(inbox, attrs, cwd)
    return [i for r in deliver.open_asks(deliver.records(inbox)) if asked_here(r, attrs, cwd) and (i := r.get("id")) and i not in handed]


def asked_here(row: LogRow, attrs: deptattrs.Attrs, top: str) -> bool:
    """ログのタスクの行 row を、この部署（名前と作業場 top）が出したか。行の場所は頼んだ会話の部署の場所で、作業場の下のフォルダのことも在る（前の版の行は --ask を打った所）ので、下のフォルダも当てる。"""
    sender = logrow.party_of(row.get("from"))
    if sender.get("name") != attrs.name or not sender.get("place"):
        return False
    return filex.inside(sender["place"], top)


def received_inboxes(rows: Iterable[LogRow], top: str) -> list[InboxDir]:
    """この部署（作業場 top）が受けたタスクの依頼元の受信箱の並び。rows はローカルの会社の受信箱のログの行。受けたタスクは、待ち受けが渡した行
    （kind が handed。場所は渡した部署の作業場）と、部署を立てたタスクの行と後継へ移った行（宛先の場所 to.path）で当て、
    そのタスク番号の行が指す受信箱（本文のファイルの置き場と依頼元の受信箱。ledger.inboxes_in）を返す。ほかの会社から受けたタスクの結果報告の行は、その会社の受信箱に在る。"""
    def took(r: LogRow) -> bool:
        place, path = r.get("place") if r.get("kind") == "handed" else None, logrow.party_of(r.get("to")).get("path")
        return any(isinstance(x, str) and x != "" and filex.inside(x, top) for x in (place, path))
    got = {r.get("id") for r in rows if r.get("id") and took(r)}
    return logs.inboxes_in([r for r in rows if r.get("id") in got])


def handed_over(inbox: InboxDir | None, attrs: deptattrs.Attrs, top: str | None = None) -> set[str]:
    """この部署（名前）が結果報告の未解決の質問の担当者（結果報告の行の holders の ask）に書いたタスク番号の集まり。今のタスクの結果報告に限らず、順番待ちから
    受けた前のタスクの結果報告・--again で返し直した結果報告・--for で返した結果報告の分も足す（--todo のログ〔ledger.build〕も --for の行の担当者を追う）。
    届かなかった結果報告（status が failed）は数えない。結果報告の行は依頼元の受信箱（attrs の boss-inbox）に在るので、inbox と両方を見る。
    結果報告の行の場所は打った所（作業場の下のフォルダのこともある）なので、名前で当てる（タスクの側は asked_open が場所でも当てる）。
    担当者に書いたタスクの返事は、部署が畳まれても受信箱に届き、--todo がその番号で追うので、この部署が残って受けなくてよい（2026-10-20 に
    my_notes の作業の部署が、役の本文どおり業務改革への測りのタスクを担当者に書いて結果報告したのに、--done に断られて畳めなかった。
    タスク番号 20261020-054702-182900）。
    前に受けたタスクの依頼元がほかの会社なら、その結果報告の行はその会社の受信箱にだけ在り、今の依頼元の受信箱（boss-inbox）とも違うので、
    作業場 top を渡されたときは、この部署が受けたタスクの依頼元の受信箱（received_inboxes）も見る（2026-12-06 に claude-plugins の
    部署「仕組み」が、my_notes から受けたタスク 3d08a5 の結果報告で担当者に書いたタスク 5e268b を数えてもらえず、点検から受けた次の
    タスクの後の --done に断られた。タスク番号 20261206-051921-10c396）。"""
    local = deliver.records(inbox) if inbox and os.path.isdir(inbox) else []
    more = received_inboxes(local, top) if top else []
    rows = logs.merge(*[deliver.records(x) for x in dict.fromkeys([inbox, *deliver.place_inboxes(None, attrs), *more]) if x and os.path.isdir(x)])
    return {ask for r in rows
            if r.get("kind") == "deliver" and r.get("status") != "failed" and logrow.party_of(r.get("from")).get("name") == attrs.name
            for q in r.get("holders") or [] if isinstance(q, dict) and (ask := q.get("ask"))}


def _asked_since(rows: Iterable[LogRow], attrs: deptattrs.Attrs, cwd: str) -> list[AskId]:
    """行の並び rows のうち、この部署が今のタスク（attrs の ask）を受けてから出したタスクの番号の並び。cause が今のタスクの物（結果報告の前に
    出した物）と、cause が無く、今のタスクを結果報告した後に出した物（--ask は結果報告の後には cause を書かない。cause_of）。"""
    ask = attrs.ask
    # 今のタスクを結果報告した時（結果報告の行は依頼元の受信箱に在る）。cause の無いタスクは、この時より後に出した物だけ数える
    after = min((r.get("at") or 0 for r in rows if states.is_report(r) and r["ask"] == ask), default=None)

    def of_this(r: LogRow) -> bool:
        return r.get("cause") == ask or "cause" in r and r["cause"] is None and after is not None and (r.get("at") or 0) >= after
    return [i for r in rows if r.get("kind") == "ask" and (i := r.get("id")) and not isinstance(r.get("to"), str)
            and of_this(r) and asked_here(r, attrs, cwd)]


def handed_open(common: str | None, attrs: deptattrs.Attrs, cwd: str, g: Git = gitx) -> list[str]:
    """この部署が今のタスク（attrs の ask）を受けてから出したタスク（_asked_since）のうち、ログの射影（taskcore/ledger）で答えがまだ出ていない物（todoview.awaited）の
    タスク番号の並び。返事（結果報告）が来ても、返事の未解決の質問の担当者のタスクが終わっていなければ答えは出ていない（--todo にも開いているタスクとして出る）。
    入れられない訳を別のタスクに預けた部署（--land を窓口や段取りに依頼し、その返事が「持ち主の回答待ち」の番号を担当者に書いて返った形）を、
    預けた先の答えが出るまで差し戻さないのに使う（2026-10-19 に my_notes の写しの部署が、段取りに預けた後も 3 回差し戻された。
    タスク番号 2a2001）。前のタスクを受けていた間に出した物と、ほかの部署のタスクは数えない。
    会社をまたいでログをたどるので、ブランチが入っていないときだけ呼び、ローカルの受信箱に出したタスクが無ければたどらない。"""
    # ローカルと依頼元の受信箱だけで出したタスクが無ければ、会社をまたいでたどらない
    starts = [x for x in deliver.place_inboxes(common, attrs) if os.path.isdir(x)]
    if not _asked_since(logs.merge(*[deliver.records(x) for x in starts]), attrs, cwd):
        return []
    _, rows = todo.inboxes_from(starts, g.common_dir)
    view = ledger.build(rows, questions_of=todo.questions, reminders=remind.project(rows))
    return [i for i in dict.fromkeys(_asked_since(rows, attrs, cwd)) if todoview.awaited(view, i)]
