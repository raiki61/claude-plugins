"""一覧の回で、閉じた PR と自分の番でない PR の場所を片付ける（tidy）。catchups.py（PR と issue を開く回）が呼ぶ。
PR の部署（prdept.open_pr が立てた、組み込みの役「PR」の部署）は、自分の番でなくなれば窓だけを閉じ（catchup_stepback.step_back。
会話と作業場は残す）、PR が閉じた・マージされたら --retire と同じ手で畳む（catchup_fold.fold_pr_departments）。部署でない場所（前の版が開いた
役の無い会話の作業場など）は、閉じた PR の物だけを、会話が居なければ片付け、会話が居れば触らずに名指す。この 3 つへの振り分けと、部署でない
場所の片付けを受け持つ。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。2026-12-10 に、PR の会話を /exit で終える道を
部署の道（窓を閉じる・畳む）に替えた（attach の窓には /exit を打てず、閉じた PR の会話が残った。タスク 957fdb）。
"""

from __future__ import annotations

import typing

import catchup_depts
import catchup_fold
import catchup_stepback
import cleans
from nodes import clean, provision, sessions
from ports import chat

if typing.TYPE_CHECKING:
    from cleantypes import PrRow
    from collections.abc import Sequence
    from porttypes import Place
    from wiring import Ports
    import config
    from rounds import Round


def tidy(rnd: Round, found: Sequence[Place], turn: catchup_stepback.Turn) -> list[str]:
    """一覧の回の片付け。返すのは報告の頭に置く行。読めない・畳めない物は、その場所の行にして続ける。
    - PR の部署: 自分の番（turn。catchup_stepback.Turn）に居ない開いている PR の物は窓を閉じ、閉じた・マージ済みの PR の物は畳む。
    - 部署でない場所（found のうち PR の部署でない物。作業の部署は呼ぶ側が外した）: 閉じた PR（MERGED・CLOSED）の物を片付ける
      （元の clone の linked worktree だけ。clean.candidates）。会話が居る場所・ローカルの作業の有る場所は残して名指す。"""
    repo, ports = rnd.repo, rnd.ports
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in rnd.cfg.accounts}
    except chat.Error as e:
        return [f"片付けを飛ばした（開いている会話を読めない: {e}）"]
    rows = catchup_depts.department_worktrees(found, ports, repo.source, pr=True)
    names = {branch: name for x, name in rows if (branch := x.get("branch"))}
    depts = [x for x, _ in rows if x.get("branch")]
    out = catchup_stepback.step_back(rnd, depts, names, turn)
    out += catchup_fold.fold_pr_departments(rnd, depts, names, [s for items in listed.values() for s in items])
    taken = {x["path"] for x, _ in rows}
    sess = sessions.collect(listed, ports.branch, ports.origin)
    changed = cleans._changed(repo)
    plain = [p for p in found if p.get("path") not in taken]
    for r in cleans._candidates(repo, ports, plain, {x["cwd"] for x in sess if x["cwd"]}, changed):
        line = _tidy_row(repo, ports, rnd.a.dry_run, r)
        if line:
            out.append(line)
    return out


def _tidy_row(repo: config.Repo, ports: Ports, dry_run: bool, r: PrRow) -> str | None:
    """tidy の部署でない閉じた PR の場所 1 つ分。報告の 1 行（触らない場所は None）。"""
    finished = r["state"] in clean.FINISHED
    if r["reason"] == "session" and finished:
        # 部署の会話でない会話（前の版が開いた役の無い会話・持ち主が自分で開いた会話）は、止めてよいかを決められないので終えない
        return f"{cleans._where(r)}: 閉じた PR だが、部署でない会話が開いているので残した（会話を閉じれば、次の回に片付ける）"
    if finished and r["reason"] in ("dirty", "unpushed"):
        return f"{cleans._where(r)}: 閉じた PR だが、ローカルの作業が有るので残した"
    if finished and r["reason"] == "local_files":
        return f"{cleans._where(r)}: 閉じた PR だが、写したファイルが写し元と違うので残した: {', '.join(r['files'])}"
    if not r["removable"]:
        return None
    if dry_run:
        return f"{cleans._where(r)}: 閉じた PR なので片付ける"
    got = clean.remove(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git)
    return f"{cleans._where(r)}: " + ("片付けた" if got["removed"] and got["branch_deleted"] else
                                   f"片付けた（{got['detail']}）" if got["removed"] else f"片付けられなかった（{got['detail']}）")
