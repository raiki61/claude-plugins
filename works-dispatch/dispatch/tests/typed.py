"""試験の部品: 無いことの有る値から在る値を取り出す・本体の辞書の形（TypedDict）の材料を、要る所だけ書いて作る。

本体の形にフィールドが増えたら、型の検査（scripts/typecheck.sh）がここの 1 か所を止める。試験ごとに形の足りない辞書を書かない。
"""

from __future__ import annotations

import typing

from taskcore.ids import JobId, PaneId, SessionId
from . import scratch
from deptattrs import Attrs
from gitcore import GitDir
from kit.outcome import Refused
from taskcore.logs import InboxDir

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from companytypes import Company, Department, DeptPane, DeptSession, Info, Lifetime, Role, Settings, Shape, Skill, Start, Tool, ToolSchema
    from renttypes import RentAnswer
    from typing import Unpack
    from porttypes import AgentStatus, BranchPr, Pane, Payload, Place, PrActivity, PrInfo, PrState, Session, Workspace
    from taskcore.viewtypes import RowParty
    from waketypes import WakePlan

T = typing.TypeVar("T")
R = typing.TypeVar("R")


def scratch_inbox() -> InboxDir:
    """一時の受信箱のフォルダ。"""
    return InboxDir(scratch())


def scratch_place() -> GitDir:
    """一時の、作業場の git の置き場のフォルダ（中身は見ない。鍵としてだけ使う試験のため）。"""
    return GitDir(scratch())


def given(value: T | None) -> T:
    """在るはずの値。None なら試験を赤にする（TestCase.assertIsNotNone では、型の検査が「在る」と分からない）。"""
    if value is None:
        raise AssertionError("値が無い")
    return value


def taken(value: T | Refused | None) -> T:
    """取れたはずの値（kit.outcome の形の返り値から）。無いか、取れない訳なら試験を赤にする。"""
    if isinstance(value, Refused):
        raise AssertionError(f"取れなかった: {value.why}")
    return given(value)


def refusal(value: object) -> str:
    """取れないはずの訳の字（kit.outcome の形の返り値から）。訳でなければ試験を赤にする。"""
    if not isinstance(value, Refused):
        raise AssertionError(f"訳でない: {value!r}")
    return value.why


def party(value: RowParty | str | None) -> RowParty:
    """ログの行の from・to・by の、相手を表で書いた形（字で書く種類の行と、値の無い行なら試験を赤にする）。"""
    if value is None or isinstance(value, str):
        raise AssertionError(f"相手が表でない: {value!r}")
    return value


def pane(pane_id: str, *, workspace_id: str | None = None, cwd: str | None = None, label: str | None = None, agent: str | None = None,
         agent_status: AgentStatus | None = None, agent_session: str | None = None) -> Pane:
    """端末のペイン 1 つ（herdr.panes の 1 件）。"""
    return {"pane_id": PaneId(pane_id), "workspace_id": workspace_id, "cwd": cwd, "label": label, "agent": agent, "agent_status": agent_status,
            "agent_session": SessionId(agent_session) if agent_session else None}


def odd_talk(row: Mapping[str, object]) -> Session:
    """会話の一覧の 1 件のうち、読み方を知らない字の state や status を持つ物（外の答えなので、型の外の字も来る。claudex.unknown_values）。"""
    return typing.cast("Session", row)


def dept_pane(pane_id: str, *, label: str | None = None, agent: str | None = None, agent_status: AgentStatus | None = None,
              agent_session: str | None = None) -> DeptPane:
    """部署のペイン 1 つ（会社の木の中の形）。"""
    return {"pane_id": PaneId(pane_id), "label": label, "agent": agent, "agent_status": agent_status, "agent_session": SessionId(agent_session) if agent_session else None}


def dept_session(*, id: str | None = None, sessionId: str | None = None, name: str | None = None, account: str | None = None,
                 kind: str | None = None, state: str | None = None, status: str | None = None, cwd: str | None = None) -> DeptSession:
    """部署の会話 1 つ（会社の木の中の形）。"""
    return {"id": JobId(id) if id else None, "sessionId": SessionId(sessionId) if sessionId else None, "name": name, "account": account, "kind": kind, "state": state, "status": status, "cwd": cwd}


def department(path: str = "/x", branch: str | None = "b", *, attrs: Mapping[str, str | None] | Attrs = Attrs(), head_office: bool = False,
               state: str = "none", session: DeptSession | None = None, sessions: int = 0, panes: Iterable[DeptPane] = (),
               workspace: str | None = None, talk_gone: bool = False, seat: str | None = None, name: str | None = None,
               role: str | None = None, account: str | None = None, boss: str | None = None) -> Department:
    """部署 1 つ（会社の木の中の形）。名前・役・アカウント・依頼元は、渡さなければ属性 attrs の物。"""
    own = attrs if isinstance(attrs, Attrs) else Attrs.of(attrs)
    return {"path": path, "branch": branch, "head_office": head_office, "workspace": workspace, "state": state, "session": session,
            "sessions": sessions, "talk_gone": talk_gone, "panes": list(panes), "attrs": own, "role": role or own.role, "seat": seat,
            "account": account or own.account, "name": name or own.name, "boss": boss or own.boss}


def company(name: str, root: str, *departments: Department, skills: Iterable[Skill] = (), info_source: str | None = None,
            info_path: str | None = None, description: str | None = None, desk_of: str | None = None, problems: Iterable[str] = ()) -> Company:
    """会社 1 つと部署（会社の木の形）。"""
    return {"root": root, "name": name, "info_source": info_source, "info_path": info_path, "description": description, "skills": list(skills),
            "desk_of": desk_of, "problems": list(problems), "departments": list(departments)}


def start_of(every: str | None = None, *, report_to: str = "", brief: str | None = None, text: str | None = None,
             by: list[str] | None = None) -> Start:
    """受け持ちの起動方法（[skills.start] を読んだ形）。"""
    return {"report_to": report_to, "brief": brief, "text": text, "every": every, "by": by}


def skill(name: str, *, id: str | None = None, description: str | None = None, role: str | None = None, model: str | None = None,
          effort: str | None = None, account: str | None = None, rent_or_buy: bool | None = None, paths: list[str] | None = None,
          start: Start | None = None, lifetime: Lifetime = "until-idle", settings: Settings | None = None) -> Skill:
    """受け持ち 1 つ（[[skills]] を読んだ形）。"""
    return {"id": id, "name": name, "description": description, "role": role, "model": model, "effort": effort, "settings": settings,
            "account": account, "rent_or_buy": rent_or_buy, "paths": paths, "start": start, "lifetime": lifetime}


def role(name: str, *, instructions: str | None = None, model: str | None = None, effort: str | None = None, account: str | None = None,
         settings: Settings | None = None, deliver: list[str] | None = None, deliver_check: str | None = None, ask_check: str | None = None,
         lifetime: Lifetime | None = None, context: str | None = None, rent_or_buy: bool | None = None, machine: bool = False,
         tools: Iterable[Tool] = (), holders: list[str] | None = None, ask_holders: list[str] | None = None, odd: Iterable[str] = ()) -> Role:
    """役 1 つ（[[roles]] を読んだ形）。"""
    return {"name": name, "instructions": instructions, "model": model, "effort": effort, "account": account, "settings": settings,
            "deliver": deliver, "deliver_check": deliver_check, "ask_check": ask_check, "lifetime": lifetime, "context": context,
            "rent_or_buy": rent_or_buy, "machine": machine, "tools": list(tools), "holders": holders, "ask_holders": ask_holders,
            "odd": list(odd)}


def tool(name: str, command: str = "true", *, title: str | None = None, description: str | None = None, schema: ToolSchema | None = None,
         paths: Iterable[str] = (), fallback_role: str = "") -> Tool:
    """役のツール 1 つ（[[roles.tools]] を読んだ形）。"""
    return {"name": name, "title": title, "description": description, "inputSchema": schema if schema is not None else {}, "command": command,
            "paths": list(paths), "fallback_role": fallback_role}


def shape(*roles: Role, gh_user: str | None = None, shared: str | None = None, default_role: str | None = None, desk_role: str | None = None,
          note_check: str | None = None, note_check_bad: str | None = None, former: Mapping[str, str] | None = None,
          problems: Iterable[str] = ()) -> Shape:
    """会社の形の役の側（roleload.load の答え）。"""
    return {"roles": {r["name"]: r for r in roles}, "builtin": {}, "gh_user": gh_user, "shared": shared, "default_role": default_role,
            "desk_role": desk_role, "note_check": note_check, "note_check_bad": note_check_bad, "former": dict(former or {}),
            "problems": list(problems)}


def info(name: str | None = None, *, source: str | None = None, path: str | None = None, text: str | None = None,
         description: str | None = None, desk: str | None = None, skills: Iterable[Skill] = (), problems: Iterable[str] = (),
         notes: Iterable[str] = (), keys: Iterable[str] = ()) -> Info:
    """会社の情報（nodes/tree.py の read_info の答え）。"""
    return {"source": source, "path": path, "text": text, "name": name, "description": description, "desk": desk, "skills": list(skills),
            "problems": list(problems), "notes": list(notes), "keys": list(keys)}


def wake_plan(cwd: str, inbox: InboxDir, place: GitDir = GitDir(""), *, session: str | None = "s1", root: str = "", names: Iterable[str] = (), owner: int = 0,
              company: str = "co", job: str | None = None) -> WakePlan:
    """待ち受けの席（wake_hook.plan の答え）。"""
    return {"cwd": cwd, "inbox": inbox, "session": SessionId(session) if session else None, "root": root, "place": place, "names": list(names), "owner": owner,
            "company": company, "job": JobId(job) if job else None}


def without(payload: Payload, *keys: str) -> Payload:
    """フックの入力から、keys のフィールドを抜いた物（そのフィールドの無い版の入力）。"""
    return typing.cast("Payload", {k: v for k, v in payload.items() if k not in keys})


def pr_info(number: int, *, title: str = "t", head: str = "b", url: str | None = None, state: PrState | None = "OPEN", fork: bool = False) -> PrInfo:
    """PR 1 件（ghx.pr_info の答え）。"""
    return {"number": number, "title": title, "head": head, "url": url, "state": state, "fork": fork}


def branch_pr(number: int, state: PrState, head_sha: str | None = None, base: str | None = None, url: str | None = None) -> BranchPr:
    """ブランチの PR（ghx.pr_for_branch の答え）。"""
    return {"number": number, "state": state, "head_sha": head_sha, "base": base, "url": url}


def acted(last_other: float | None = None, head_sha: str | None = None, reviewers: bool = True) -> PrActivity:
    """PR の動き（ghx.pr_activity の答え）。既定は、レビュアーが居て動きの無い PR。"""
    return {"reviewers": reviewers, "last_other": last_other, "head_sha": head_sha}


def workspace(workspace_id: str, *, label: str | None = None, repo_root: str | None = None, path: str | None = None, linked: bool = False,
              tokens: dict[str, str] | None = None) -> Workspace:
    """端末の作業場 1 つ（herdr.workspaces の 1 件）。"""
    return {"workspace_id": workspace_id, "label": label, "repo_root": repo_root, "path": path, "linked": linked, "tokens": tokens or {}}


def place(path: str, branch: str | None, *, linked: bool = True, workspace: str | None = None, prunable: bool = False) -> Place:
    """ブランチの場所 1 つ（herdr.worktrees の 1 件）。"""
    return {"path": path, "branch": branch, "linked": linked, "workspace": workspace, "prunable": prunable}


def answered(**answer: Unpack[RentAnswer]) -> RentAnswer:
    """借りるか買うかの部品が答えられたときの、口の答え（renttypes.RentHeard）。"""
    return answer


def noted(log: list[T], item: T, answer: R) -> R:
    """item を log に足し、answer を返す（呼ばれた引数を控える偽物を、式 1 つで書くため）。"""
    log.append(item)
    return answer
