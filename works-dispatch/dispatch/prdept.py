"""dispatch が開く PR・issue の部署を立てる口（open_pr）。一覧の回・--pr・--issue（catchups._open_one）が呼ぶ。
部署を立てる段は --task と同じ deptstart._TaskStart を使い、PR の部署に要らない段（タスクのファイル・始める前の確かめ・依頼元・
アカウントの割り振り）を飛ばす。2026-12-10 に、PR・issue の会話を役の無い前で動く会話から部署にした（使用上限で移す・--move で
起動し直す・--retire で畳む道に乗せ、どのアカウントの会話にも --say が渡るようにするため。タスク 957fdb）。
deptstart.py から分けた（行の数の線。docs/standards/module-boundaries.md の決まり 5）。
"""

from __future__ import annotations

import contextlib
import io
import typing

import deptbrief
import deptstart
from nodes import role

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from depttypes import PlaceStatus, Prepared, StartWord
    from plantypes import PlanRow
    from porttypes import Term
    from rounds import Round


def pr_name(number: int) -> str:
    """PR・issue の部署の名前（「#<番号>」。PR と issue は番号を分け合うので、1 つのリポジトリの中で重ならない）。"""
    return f"#{number}"


def open_pr(rnd: Round, row: PlanRow, prov: Prepared, gh_user: str | None) -> tuple[StartWord | PlaceStatus, list[str]]:
    """PR・issue の部署を立てる。rnd は入口の 1 回（rounds.Round）。
    作業場は呼んだ側が provision.prepare で開いた物（prov）、アカウントは呼んだ側の割り振り（row の
    account）、gh のアカウントは呼んだ側が会社の形と設定から決めた物（gh_user）。役は組み込みの「PR」（roleload.builtin_roles。会社の形が
    同じ名前の役を書けばそれ）、名前は pr_name、寿命は畳む部署。PR の部署かは役だけで見分ける（role.is_pr）。部署の属性を書き、
    最初の文を付けずに裏の会話を起動して、同じペインで attach し（--task と同じ段）、窓に会話が出て入力を待つまで待つ（_window_ready。
    --open-only の回は窓に打たないので待たない）。
    /catchup と 2 ターン目の文は、呼んだ側がその窓に打つ。(結末の語〔started・pane_busy・blocked・launch_failed など〕, 注記の並び)。"""
    name = pr_name(row["number"])
    start = rnd.typed(role=role.PR, task=name, branch=row["head"], brief=None, persistent=False, dry_run=False, from_account=None,
                      from_name=None, model=None, effort=None, base=None)
    run = deptstart._TaskStart(start, deptbrief.Brief(), refreshed=True)
    said, stopped = io.StringIO(), None
    with contextlib.redirect_stdout(said):   # 止めた訳は画面でなく、開く回の報告の注記に出す
        for stage in (run.read_shape, lambda: _preflight(run, gh_user), run.read_talks, run.pick_flags, run.check_names):
            stopped = stage()
            if stopped is not None:
                break
    told = [x for x in said.getvalue().splitlines() if x.strip()]
    if stopped is not None:
        return "launch_failed", getattr(run, "notes", []) + told
    account, pane = row["account"], prov["pane"]
    assert account is not None and pane is not None   # 呼んだ側が、アカウントを割り振り、場所を用意できた PR だけを渡す
    if account["name"] in run.taken:
        run.notes.append(f"「{name}」という名前の会話がほかの会社でアカウント {account['name']} にも開いている"
                         "（dispatch の宛て方は会社ごとなので止めない。SendMessage の宛先は 1 つに決まらない）")
    run.caller = {"account": None, "name": None}   # 依頼元は無い（タスクを受けない部署）
    run.row, run.prov, run.pane, run.existed = row, prov, pane, not prov["created"]
    run.build_attrs()
    run.start()
    if run.result == "started" and not rnd.a.open_only:   # --open-only は窓に打たないので待たない（持ち主が手で打つ）
        run.result = _window_ready(rnd.ports.term, pane, run.notes)
    return run.result, run.notes + told


def _window_ready(term: Term, pane: PaneId, notes: list[str]) -> StartWord:
    """attach を打った窓に会話が出て、入力を待つまで待つ（herdr.wait_ready。期限は足さない）。結末の語（started・blocked・launch_failed）。
    呼んだ側はこの窓に /catchup と --then のコマンドを herdr の agent prompt で打つ。attach を打った直後は herdr がまだ窓の会話を
    見つけておらず、打つと agent_not_found で断られる（2026-12-16 に example-app の #3033 で、--pr を 3 回打って 3 回とも send_failed
    になった。タスク 472c7a）。"""
    try:
        state = term.wait_ready(pane)
    except term.Error as e:
        notes.append(f"裏の会話は始まったが、窓 {pane} に会話が出なかった（{e}）")
        return "launch_failed"
    return "blocked" if state == "blocked" else "started"


def _preflight(run: deptstart._TaskStart, gh_user: str | None) -> None:
    """--task の preflight の代わり。始める前の確かめは開く回が済ませたので、gh のアカウントと注記だけを決める。"""
    run.gh_user = gh_user
    run.repo = run.repo._replace(gh_user=gh_user)
    run.cfg = run.cfg._replace(repos=(run.repo,))
    run.notes = list(run.info["notes"]) + list(run.shape["problems"]) + role.warnings(run.the_role)
    return None
