"""片付けの値の形。作るのは nodes/clean.py（PR の場所と部署の行・消した結果・ローカルのブランチの行）と retirelost.py（作業場が先に消えた
部署）で、読むのは cleans.py・catchup_tidy.py・landtidy.py・retire.py などの、片付けて報告する流れ。

どれも実行時は普通の dict で、ここは型だけを持つ。会話の口は、片付けが使う所だけを Protocol にする（試験は同じ名前の口を持つ偽物を渡す）。
"""

from __future__ import annotations

import typing

from porttypes import Session

if typing.TYPE_CHECKING:
    from taskcore.ids import TalkId
    from collections.abc import Mapping
    from porttypes import Pane, PrState


# 消さない訳。PR の場所: ブランチが無い・PR が無い・PR の状態が分からない・PR が開いている・会話が居る・写し元と違うファイル。部署: 常駐・
# 動いている・順番待ち・結果報告していないタスク・入っていない・回答待ち。両方: 未コミット・未 push
KeepReason = typing.Literal["no_branch", "no_pr", "pr_state_unknown", "pr_open", "session", "local_files", "persistent", "running", "queued",
                            "open_ask", "not_merged", "waiting", "dirty", "unpushed"]


class CleanRow(typing.TypedDict):
    """消す候補の行に共通のフィールド（clean.remove が読む）。reason は消さない訳の語（消してよければ None）、head は候補に選んだ時に確かめた
    ローカルのブランチの先頭（部署の行には無い）、pr_head はそれが無いときに比べる先頭。"""

    path: str
    branch: str | None
    pr_head: str | None
    removable: bool
    reason: KeepReason | None
    head: typing.NotRequired[str | None]


class PrRow(CleanRow):
    """PR の場所の行（clean.candidates）。files は写し元と中身の違う copy_files。"""

    number: int | None
    state: PrState | None
    files: list[str]


class Talk(Session, total=False):
    """会話の一覧の 1 件に、そのアカウントの設定のフォルダを足した物。"""

    config_dir: str | None


class DeptRow(CleanRow):
    """部署の行（clean.departments）。waiting は reason が waiting のときのタスク番号、former は同じ場所の終わった前の会話。"""

    name: str | None
    account: str | None
    session: TalkId | None
    config_dir: str | None
    state: str
    pid: int | None
    waiting: list[str]
    former: list[Talk]


class Removed(typing.TypedDict):
    """場所を消した結果（clean.remove・clean.retire）。"""

    path: str
    branch: str | None
    removed: bool
    branch_deleted: bool
    detail: str | None


class Released(typing.TypedDict):
    """作業場を閉じた結果（clean.release）。status は closed・none・close_failed。"""

    status: typing.Literal["closed", "none", "close_failed"]
    workspace: str | None
    detail: str | None


SweepStatus = typing.Literal["deleted", "would", "moved", "failed"]


class SweptBranch(typing.TypedDict):
    """どの worktree も開いていないローカルのブランチ 1 つの扱い（clean.stale_branches）。status は deleted・would・moved・failed。"""

    branch: str
    status: SweepStatus


class Lost(typing.TypedDict):
    """作業場が先に消えた部署（retirelost.find）。root は元の clone で、端末の作業場が無ければ None。"""

    path: str
    root: str | None
    workspace: str | None
    label: str | None
    panes: list[Pane]
    sessions: list[Talk]



class CleanChat(typing.Protocol):
    """片付けが会話の口に求める物。"""

    def job_tmp(self, config_dir: str | None, session_id: TalkId, env: Mapping[str, str] | None, /) -> str: ...

    def remove_session(self, config_dir: str | None, session_id: TalkId, /, *, base_env: Mapping[str, str] | None) -> tuple[bool, str]: ...
