"""作業場が先に消えた部署（lost）を見つけて畳む部品。--retire が名前で部署を引けなかったときと、--clean の一覧が使う。

部署は作業場（worktree）とそこに書いた属性（git config --worktree の company.*）で数えるので、作業場が先に消えると、部署の記録も一緒に
消え、残った会話・端末の作業場は部署の一覧（nodes/tree.build）に出ず、--retire も --done も引けなかった（2026-12-09、arsenal の
部署 3 つ。窓口が部署の PR を gh pr merge --squash --delete-branch で入れ、gh が PR のブランチを持つ linked worktree を
git worktree remove で消した。タスク番号 c8c864）。残る物を、作業場の場所を鍵に、ほかの持ち主から集める:
- 端末の作業場（ports.term.workspaces）: 消えた場所を checkout に持つ作業場。元の clone（repo_root）と名札（label。部署の名前）を持つ。
- 会話（ports.list_sessions）: 作業フォルダ（cwd）が消えた場所の会話。会話の名前は部署の名前。
- ペイン: その作業場のペインか、その会話を開いたペイン。

畳むのは、--retire と同じ順（ペインをシェルに戻す → 会話を止める → 会話の一時の置き場を写して会話を消す → 端末の作業場を閉じる）。
作業場もブランチも消えているので、--retire の残す訳（未コミットの変更・メインブランチに入っていないブランチなど）は確かめる物が無い。
畳んだ後に、メインブランチに入ったローカルのブランチを消す（clean.tidy_branches。入っていないブランチは残す）。
"""

from __future__ import annotations

import os
import typing

from kit import filex
from nodes import clean, launch
from ports import chat

if typing.TYPE_CHECKING:
    from cleantypes import Lost, Talk
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from porttypes import Pane, Sessions, Workspace
    from wiring import Ports

# 止めた会話が止まったのを読み戻す回数（1 回ごとに ports.pause。retire.STOP_LOOKS と同じ）
STOP_LOOKS = 20


def find(workspaces: Iterable[Workspace], panes: Sequence[Pane], sessions: Sessions, config_dirs: Mapping[str, str | None], exists: Callable[[str], bool] = os.path.isdir) -> list[Lost]:
    """作業場が消えた部署の並び。workspaces は ports.term.workspaces、panes は ports.term.panes、sessions はアカウントの名前 →
    会話の一覧（ports.list_sessions。終わった物も）、config_dirs はアカウントの名前 → 設定のフォルダ。exists(場所) は場所が在るか。
    1 件は {path, root（元の clone。端末の作業場が無ければ None）, workspace（端末の作業場の id か None）, label, panes, sessions}。
    sessions の 1 件は会話の一覧の 1 件に account と config_dir を足した物。"""
    lost: dict[str, Lost] = {}
    for w in workspaces:
        path = w.get("path")
        if w.get("linked") and path and not exists(path):
            lost.setdefault(os.path.realpath(path), {"path": path, "root": None, "workspace": None, "label": None,
                                                     "panes": [], "sessions": []}).update(
                {"root": w.get("repo_root"), "workspace": w["workspace_id"], "label": w.get("label")})
    for account, items in sessions.items():
        for s in items:
            if not s.get("cwd") or exists(s["cwd"]):
                continue
            # 会話の作業フォルダが消えた作業場の下（サブフォルダ）でも、その作業場の 1 件に寄せる
            cwd = os.path.realpath(s["cwd"])
            key = next((k for k in lost if cwd == k or cwd.startswith(k + os.sep)), cwd)
            lost.setdefault(key, {"path": s["cwd"], "root": None, "workspace": None, "label": None, "panes": [], "sessions": []})[
                "sessions"].append({**s, "account": account, "config_dir": config_dirs.get(account)})
    for e in lost.values():
        ids = {s.get("sessionId") for s in e["sessions"]} - {None}
        e["panes"] = [p for p in panes if (e["workspace"] and p.get("workspace_id") == e["workspace"])
                      or p.get("agent_session") in ids]
    return list(lost.values())


def jobs(e: Lost) -> list[str]:
    """lost の 1 件の会話の id（短い id、無ければ長い id）の並び。"""
    return [j for j in (s.get("id") or s.get("sessionId") for s in e["sessions"]) if j]


def names(e: Lost) -> set[str]:
    """lost の 1 件を宛てる名前の集合（端末の作業場の名札・会話の名前・会話の短い id と長い id）。"""
    got = {e["label"]} | {x for s in e["sessions"] for x in (s.get("name"), s.get("id"), s.get("sessionId"))}
    return {x for x in got if x}


def title(e: Lost) -> str:
    """lost の 1 件を人に見せる名前（名札か会話の名前、無ければ場所）。"""
    return e["label"] or next((s["name"] for s in e["sessions"] if s.get("name")), None) or e["path"]


def of_root(lost: Iterable[Lost], root: str) -> list[Lost]:
    """元の clone root の lost の並び（端末の作業場で元の clone が分かる物だけ）。"""
    return [e for e in lost if e["root"] and filex.same(e["root"], root)]


def retire(e: Lost, source: str, ports: Ports) -> tuple[bool, str]:
    """lost の 1 件を畳む: ペインをシェルに戻し、動いている会話を止めてから、残りを clean.retire_lost で消す。source は会話の一時の置き場を
    写す先の元の clone（cleankeep.keep_tmp）。(畳めたか, 訳か畳んだ中身)。書く口。止められない・写せない・消せない物が在れば、そこで
    止めて残す（打ち直せば、残った物から続く）。"""
    for pane in e["panes"]:
        if not launch.to_shell(pane["pane_id"], ports.term, ports.pause):
            return False, f"窓 {pane['pane_id']} をシェルに戻せない（{launch.front_note(pane['pane_id'], ports.term)}）"
    for s in e["sessions"]:
        job = s.get("id") or s.get("sessionId")
        if not clean.ended(s):
            assert job is not None   # 動いている会話は、会話の一覧に短い id か長い id が載る
            ok, said = ports.stop_session(s["config_dir"], job)
            if not ok:
                return False, f"会話 {job} を止められない（{said}）"
            if not _stopped(s, ports):
                return False, f"会話 {job} を止めたが、{STOP_LOOKS} 回読み戻しても止まらない"
    return clean.retire_lost(e, source, clean.Removers(ports.term, ports.git, chat, ports.account_env))


def _stopped(s: Talk, ports: Ports) -> bool:
    """止めた会話 s が、会話の一覧で止まった（一覧から消えた・終わった・処理の番号が無い）か。STOP_LOOKS 回まで読み戻す。"""
    for _ in range(STOP_LOOKS):
        try:
            now = next((x for x in ports.list_sessions(s["config_dir"], include_done=True)
                        if x.get("sessionId") == s.get("sessionId")), None)
        except chat.Error:
            now = s
        if now is None or clean.ended(now) or not now.get("pid"):
            return True
        ports.pause()
    return False
