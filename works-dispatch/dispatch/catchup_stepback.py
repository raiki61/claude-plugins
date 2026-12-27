"""一覧の回で、自分の番でなくなった PR の部署の窓を閉じる（step_back）。受け持つのは、いつ窓だけを閉じて引き下がるか（自分の番の見分け Turn と、
閉じてよいペインの見分け）。会話・worktree・ブランチは残す（畳むのは catchup_fold.py）。catchup_depts.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import dataclasses
import typing

import catchup_busy
import catchup_depts
from nodes import clean, launch, role
from ports import chat, term

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Set
    from porttypes import Place, Session
    from rounds import Round


@dataclasses.dataclass(frozen=True)
class Turn:
    """whose-turn の答え: 自分の番の PR の番号（numbers）と、走査の上限に当たって材料を取り切れなかった PR の番号（limited）。limited の PR は、
    自分の番でないという答えを信じない。"""
    numbers: Set[int]
    limited: Set[int]


def step_back(rnd: Round, places: Iterable[Place], names: Mapping[str, str], turn: Turn) -> list[str]:
    """自分の番でなくなった開いている PR の部署の作業場（herdr の窓）を閉じる（一覧の回だけ）。rnd は入口の 1 回（rounds.Round）、
    places は部署の場所（catchup_depts.department_worktrees のうちブランチを開いている物）、names は {ブランチ: 部署の名前}、turn は Turn。
    部署の裏の会話・worktree・ブランチは残す（--retire しない。レビューの指摘を、事情を知った同じ会話へ --ask で回すため。次の --ask が作業場を開き直す: convos.revive）。
    閉じるのは、窓が開いていて、部署の場所の会話がどれも手すきか止まっていて、受けたタスクを結果報告し終え、順番待ちにタスクが無く、未コミットの
    変更もローカルにしか無い commit・stash も無いときだけ（2026-10-29 に example-app で、相手の番の PR の部署の窓が 8 つ開いたまま残った。
    持ち主「部署も同じ扱いにして」）。窓の前の attach の画面は Ctrl+Z でシェルに戻してから閉じる（launch.to_shell。裏の会話は止まらない）。
    whose-turn が材料を取り切れなかった PR（turn.limited）の窓は閉じない。返すのは報告の行。"""
    places = [p for p in places if p.get("workspace")]
    if not places:
        return []
    try:
        listed = rnd.talks()
    except chat.Error as e:
        return [f"部署の窓を閉じるのを飛ばした（開いている会話を読めない: {e}）"]
    out = []
    for p in sorted(places, key=lambda p: p["path"]):
        branch = p["branch"]
        assert branch is not None   # ブランチを開いている場所だけを渡す
        line = _step_back_one(rnd, p, branch, names[branch], turn, listed)
        if line:
            out.append(line)
    return out


def _step_back_one(rnd: Round, p: Place, branch: str, name: str, turn: Turn, listed: Iterable[Session]) -> str | None:
    """step_back の部署 1 つ分（branch は場所のブランチ）。報告の 1 行（触らない部署は None）。"""
    path, where = p["path"], f"部署「{name}」"
    try:
        got = rnd.ports.pr_for_branch(rnd.repo, branch)
    except clean.Unknown as e:
        return f"{where}: ブランチの PR を読めないので窓を残した（{e}）"
    if not got or got.get("state") != "OPEN" or got["number"] in turn.numbers:
        return None
    where = f"#{got['number']} {where}"
    if got["number"] in turn.limited:
        return f"{where}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので窓を残した"
    why = catchup_busy.busy(rnd.ports, path, catchup_depts.sessions_at(listed, path))
    if why:
        return f"{where}: 自分の番でない PR だが、{why}ので窓を残した"
    return _close_window(rnd, p, name, where)


def _close_window(rnd: Round, p: Place, name: str, where: str) -> str:
    """閉じてよい部署の窓を、ペインを確かめて閉じる。報告の 1 行。"""
    path, ports = p["path"], rnd.ports
    try:
        panes = [x["pane_id"] for x in ports.term.panes() if x.get("workspace_id") == p["workspace"]]
        other = [x for x in panes if not ports.term.shell_in_front(x)
                 and not any(" attach " in f" {c} " for c in ports.term.foreground(x))]
    except term.Error as e:
        return f"{where}: 自分の番でない PR だが、窓のペインを読めないので残した（{e}）"
    if other:
        return f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(other)} の前で attach の画面でない物が動いているので残した"
    if rnd.a.dry_run:
        return f"{where}: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）"
    stuck = [x for x in panes if not launch.to_shell(x, ports.term, ports.pause)]
    if stuck:
        return f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(stuck)} の attach の画面をシェルに戻せないので残した"
    rel = clean.release(rnd.repo.source, path, ports.term)
    return f"{where}: " + (f"自分の番でない PR だが、部署の窓を閉じられなかった（{rel['detail']}）" if rel["status"] == "close_failed" else
                           f"自分の番でない PR だが、部署の窓は {term.NAME} にもう開いていなかった" if rel["status"] == "none" else
                           f"自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。"
                           + (f"続きは --say '{name}' で知らせるか、次の一覧の回が開き直す）" if role.is_pr(ports.attrs(path)) else
                              f"返しは --ask '{name}' で回す）"))
