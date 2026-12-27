"""一覧の回で、どの作業場と PR が部署の物かを見分ける。
- 部署の作業場を並べる（department_worktrees・department_past）・場所の下の会話を選ぶ（sessions_at）・そのうち部署の会話でない物を
  選ぶ（not_own）。
- 自分の番の PR のうち作業の部署の物を、一覧の回が開く物から外す（set_aside）。外した物は Depts に持ち、部署へ回す案内の行を返す。
見分けた後の扱いは持たない: 窓を閉じるのは catchup_stepback.py、スレッドを頼むのは catchup_ask.py、畳むのは catchup_fold.py。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。
"""

from __future__ import annotations

import dataclasses
import typing

import convos
from kit import filex
import unstick
from nodes import role, tree
from ports import term

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Sequence, Set
    from deptattrs import Attrs
    from plantypes import OpenItem, SessionRow
    from porttypes import Place, Session, Sessions
    from rounds import Round
    from wiring import Ports

    _Talk = typing.TypeVar("_Talk", Session, SessionRow)   # 会話の一覧の 1 件か、それを写した行（nodes/sessions.py）


def sessions_at(items: Iterable[_Talk], path: str) -> list[_Talk]:
    """会話の並びのうち、その場所かその下を作業フォルダにする物。"""
    return [s for s in items if (cwd := s.get("cwd")) and filex.inside(cwd, path)]


def not_own(ids: Iterable[str | None], attrs: Attrs) -> list[str]:
    """会話の id の並び ids のうち、部署の会話（属性 attrs の会話の id、company.session）でない物。id の無い会話は「?」。属性に id が無ければ、
    部署の会話と言い切れる物が無いので、どれも部署の会話でないと数える。"""
    return [i or "?" for i in ids if not attrs.session or i != attrs.session]


def department_worktrees(places: Iterable[Place], ports: Ports, source: str, pr: bool = False) -> list[tuple[Place, str]]:
    """worktree の並びのうち、作業の部署の作業場（属性 company.role を持つ linked worktree。元の clone は除く）の (場所, 部署の名前) の並び。
    pr が真なら PR の部署（役 PR の部署。role.is_pr・prdept.open_pr）だけを並べ、偽なら作業の部署だけ（PR の部署は一覧の回が
    PR と同じ道で開き・送り直し・片付けるので、作業の部署として脇へ置かない）。
    ブランチに居ない作業場は、消えかけ（prunable。フォルダが無い）でない物だけ（前に開いていたブランチを reflog から読むため）。"""
    out = []
    for p in places:
        if (not p.get("linked") or filex.same(p["path"], source)
                or not p.get("branch") and p.get("prunable")):
            continue
        attrs = ports.attrs(p["path"])
        if attrs.role and role.is_pr(attrs) == pr:
            out.append((p, attrs.name or p.get("branch") or p["path"]))
    return out


def department_past(rows: Iterable[tuple[Place, str]], places: Iterable[Place], ports: Ports) -> dict[str, tuple[str, Place]]:
    """部署の作業場が前に開いていたブランチ（HEAD の reflog。gitx.visited_branches）→ (部署の名前, 部署の場所)。今どれかの worktree が
    開いているブランチは除く（部署が今開いている物はその部署の今のブランチの側、ほかの worktree の物はその場所の物）。2 つ以上の部署が
    開いたブランチは、最後に居た部署の物。部署は 1 本のタスクの中で PR を出すたびに同じ作業場でブランチを替えることがあり、今のブランチ
    だけで見分けると、前に出した PR を部署の物でない PR として開き、部署がそのブランチに戻れなくなった（git は 1 つのブランチを 2 つの
    worktree で開かせない。2026-11-02 に example-app の部署「設計書の書き直し」の #2362・#2365。タスク 759276）。
    rows は department_worktrees の値、places は worktree の並び。"""
    taken = {p.get("branch") for p in places}
    best: dict[str, tuple[int, str, Place]] = {}
    for p, name in rows:
        if p.get("prunable"):   # フォルダの無い作業場は reflog も読めない
            continue
        for b, at in ports.visited(p["path"]).items():
            if b not in taken and (b not in best or at > best[b][0]):
                best[b] = (at, name, p)
    return {b: (name, p) for b, (_, name, p) in best.items()}


def _talk_away_places(ports: Ports, places: Sequence[Place], listed: Sessions) -> dict[str | None, tuple[str, bool] | None]:
    """部署の場所の並びのうち、herdr の窓は開いているのに会話が居ない（convos.talk_away）物の、ブランチ → (結果報告していないタスク番号
    〔wake.pending〕, そのタスクが回答待ち〔--wait〕か)（結果報告し終えていれば None）。listed は アカウントの名 → 会話の一覧。会話は --tree と同じに、作業フォルダが部署の場所の
    物のうち属性の id（company.session）の物、無ければ起きた時刻の新しい物で見る（/clear で属性の id が古くなっても見落とさない）。
    窓を読めなければ空（言葉を添えないだけで、ほかは今までどおり）。"""
    if not places:
        return {}
    try:
        panes = ports.term.panes()
    except term.Error:
        return {}
    out = {}
    for p in places:
        mine = [x for x in panes if p.get("workspace") and x.get("workspace_id") == p["workspace"]]
        attrs = ports.attrs(p["path"])
        here = sorted((s for items in listed.values() for s in items
                       if s.get("cwd") and filex.same(s["cwd"], p["path"])),
                      key=lambda s: -(s.get("startedAt") or 0))
        talk = next((s for s in here if attrs.session and s.get("sessionId") == attrs.session), None) or next(iter(here), None)
        if convos.talk_away({"panes": mine, "state": tree.session_state(talk)}, ports):
            # 結果報告していないタスクと回答待ち（--wait）かは、--tree・--nudge と同じ分類（unstick.dept_state）の答えを読む
            # （回答待ちのタスクは結果報告を促さない）。順番待ちの止まりは見ない（窓に会話が居ない部署の言葉だけ）ので、seen は talk_away だけ
            _, state = unstick.dept_state({"attrs": attrs}, {"talk_away": True})
            out[p["branch"]] = (state["task"], state["waiting"]) if state["task"] else None
    return out


@dataclasses.dataclass(frozen=True)
class Owed:
    """返していない人のスレッドが残る部署の PR。pr は prs の 1 件、name は部署の名前、gone は窓に会話が居ないときに行の後ろに添える案内。"""
    pr: OpenItem
    name: str
    gone: str


@dataclasses.dataclass(frozen=True)
class Depts:
    """一覧の回が開く物から外した、作業の部署の物。
    - names: 部署が今開いているブランチ → 部署の名前。places: その場所の並び。
    - past: 部署が前に開いていたブランチのうち自分の番の PR の物 → (部署の名前, 部署の場所)（department_past）。
    - turn: 自分の番に居る、部署が今開いているブランチの PR の番号（その窓は閉じない）。
    - owed: 返していない人のスレッドが残る部署の PR（Owed の並び）。"""
    names: dict[str, str] = dataclasses.field(default_factory=dict)
    places: list[Place] = dataclasses.field(default_factory=list)
    past: dict[str, tuple[str, Place]] = dataclasses.field(default_factory=dict)
    turn: Set[int] = frozenset()
    owed: list[Owed] = dataclasses.field(default_factory=list)

    def holds(self, p: OpenItem) -> bool:
        """PR p が部署の物か（今開いているブランチか、前に開いていたブランチの PR）。"""
        return p["head"] in self.names or p["head"] in self.past

    def past_places(self) -> list[Place]:
        """前に開いていたブランチの部署の場所を、そのブランチの名前で並べた物（窓に会話が居るかと部署の属性を読む口が、ブランチから場所を引く）。"""
        return [{**x, "branch": b} for b, (_, x) in self.past.items()]

    def closable(self) -> list[Place]:
        """自分の番から外れたら窓を閉じてよい部署の場所。前に開いていたブランチの PR が自分の番に居る部署は、今のブランチの PR が自分の番から
        外れても閉じない。"""
        waiting = {x["path"] for _, x in self.past.values()}
        return [x for x in self.places if x["path"] not in waiting]


def set_aside(rnd: Round, my_prs: Sequence[OpenItem], found: Sequence[Place], listed: Sessions) -> tuple[Depts, list[str]]:
    """自分の番の PR（my_prs）と場所（found）から、作業の部署の物を見分ける。(Depts, 部署へ回す案内の行)。listed は アカウントの名 → 会話の一覧。"""
    # 作業の部署の作業場（--task が立てた worktree。属性 company.role を持ち、役が PR でない物。role.is_pr）は部署の会話の物なので、
    # 一覧の回の送り直し・閉じた PR の片付けのどれにも使わない（2026-10-29 に example-app で、部署の出した PR が自分の番の一覧に入り、
    # 送り直しの /exit が部署の会話の窓を attach から外した）。部署は --clean・--retire が畳む。自分の番でなくなった部署の PR は、会話を
    # 残して窓だけを閉じる（catchup_stepback.step_back）。PR の部署（役 PR の部署）はこの回が開いた物なので外さない
    rows = department_worktrees(found, rnd.ports, rnd.repo.source)
    names = {branch: name for x, name in rows if (branch := x.get("branch"))}
    heads = {p["head"] for p in my_prs}
    past = {b: v for b, v in department_past(rows, found, rnd.ports).items() if b in heads}
    depts = Depts(names, [p for p in found if p.get("branch") in names], past, {p["number"] for p in my_prs if p["head"] in names})
    away = _talk_away_places(rnd.ports, [x for x in depts.places if x["branch"] in heads] + depts.past_places(), listed)
    owed, notes = [], []
    for p in filter(depts.holds, my_prs):
        head = p["head"]
        assert head is not None   # Depts.holds はブランチの名前で当てる
        name = names[head] if head in names else past[head][0]
        gone = _gone(name, away[head]) if head in away else ""
        if p.get("owed_threads"):
            # 返していない人のスレッドが残る部署の PR は、送った控えを読んだ後で部署に頼む（catchup_ask.ask_departments）。窓に会話が居なければ
            # その案内も同じ行に添える（重ねて頼まない行だけでは、落ちた部署が見えない）
            owed.append(Owed(p, name, gone))
            continue
        whose = "の作業場のブランチ" if head in names else "が前に作業場で開いていたブランチ"
        notes.append(f"#{p['number']}: 部署「{name}」{whose}なので開かない（レビューの返しは --ask '{name}' --text <タスク> で部署へ回す{gone}）")
    return dataclasses.replace(depts, owed=owed), notes


def _gone(name: str, task: tuple[str, bool] | None) -> str:
    """窓に会話が居ない部署の案内。task は _talk_away_places の値（結果報告していないタスク番号と回答待ちか。無ければ None）。"""
    held, waits = task or (None, False)
    if waits:
        return f"。部署の窓に会話が居ない。タスク番号 {held} は回答待ちなので、順番待ちが在るときだけ --nudge '{name}' で戻す"
    if held:
        return f"。部署の窓に会話が居ない。タスク番号 {held} を結果報告していないので、--nudge '{name}' で戻して結果報告を促す"
    return "。部署の窓に会話は居ないが、受けたタスクは結果報告済みなので attach で戻さなくてよい（次の --ask が戻してから頼む）"
