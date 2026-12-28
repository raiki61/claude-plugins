"""test_dispatch*.py などの試験が共に使う物: 偽物の herdr・gh・Ports（FakeHerdr・FakeGh・FakePorts）、設定の作り方（make_cfg・fake_cfg）、
入口 dispatch.main を回す run_main。"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import pathlib
import re
import shlex
import subprocess
import typing

from taskcore.ids import JobId, SessionId
from . import fakegit
from .gitworld import WorktreeHerdr, make_world
import config
import dispatch

import gitx
import herdr as real_herdr
import wiring
from nodes import clean
from porttypes import Session
from . import scratch
from .portstubs import GhStub
from .typed import acted, given, odd_talk

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Container, Iterable, Mapping, Sequence
    from typing import Any
    from accounttypes import AccountPlace, Probed
    from nodes.cost import History
    from porttypes import AgentStatus, BranchPr, IssueInfo, IssueState, MinePr, PaneAgent, Place, PrActivity, PrInfo, Proc, PromptEnd, Sessions, Workspace
    from talktypes import StoppedShells
    from vendor.multi_account_lib.usage import Snapshot


# 部署の裏の会話を起動した打ち込み（`<アカウントのコマンド> --bg [--resume <id>] --name <名前> ...`）。1 つ目の組はアカウントのコマンド
BG_START = re.compile(r"^(\S+) --bg (?:--resume \S+ )?--name ")


def bg_starts(ports: FakePorts) -> list[tuple[str, str]]:
    """裏の会話を起動した打ち込みの (ペイン, 会話の名前) の並び（打った順）。"""
    return [(w[1], shlex.split(w[2])[shlex.split(w[2]).index("--name") + 1]) for w in ports.term.writes
            if w[0] == "run" and BG_START.match(w[2])]


def _account_dir_matches(command: str, config_dir: str | None) -> bool:
    """試験の設定は、アカウント a<N> のコマンドを claude-a<N>、設定のフォルダを c<N> にする（_write_cfg・worlds.TaskWorld）。"""
    return os.path.basename(str(config_dir)) == "c" + command.rsplit("-a", 1)[-1]


def make_cfg(world: Callable[[], tuple[str, str]] = make_world) -> tuple[str, str]:
    """(設定のパス, worktree の置き場) を返す。元の clone は gitx_source(設定のパス)。world は元の clone を作る関数（偽物の git の
    世界は fake_cfg）。"""
    src, root = world()
    return _write_cfg(src, root), root


def fake_cfg() -> tuple[str, str, fakegit.FakeGit]:
    """make_cfg と同じ形の設定を、偽物の git の世界（fakegit.world）の上に作る。(設定のパス, worktree の置き場, git の偽物)。"""
    g, src, root = fakegit.world()
    return _write_cfg(src, root), root, g


def _write_cfg(src: str, root: str) -> str:
    d = pathlib.Path(root).parent
    (d / "second.md").write_text("二手目", encoding="utf-8")
    (d / "c.toml").write_text(f"""
limits_dir = '{d}/limits'
accounts = [{{ name = "a1", command = "claude-a1", config_dir = '{d}/c1' }}]
[[repos]]
repo = "o/r"
second_prompt_file = '{d}/second.md'
source = '{src}'
copy_files = ["frontend/.env.local"]
""", encoding="utf-8")
    return str(d / "c.toml")


class Talking(Session, total=False):
    """偽物の会話の一覧の 1 件。pane は会話の居るペイン（/exit を受けると一覧から消える）。"""

    pane: str


class Issue(typing.TypedDict, total=False):
    """偽物の GitHub の issue 1 件。"""

    title: typing.Required[str]
    state: IssueState
    branches: list[str]
    prs: list[int]


class FakeHerdr(WorktreeHerdr):
    """場所の口は本物の git worktree（WorktreeHerdr）、会話の口はローカルの表。"""

    def __init__(self, fail_run_for: Iterable[str] = (), root: str | None = None, g: fakegit.FakeGit | fakegit.Repos | None = None) -> None:
        super().__init__(root, g)
        self._fail = set(fail_run_for)
        self.talking: set[str] = set()   # 前に会話が居るペイン（/exit を受けるとシェルに戻る）
        self.busy: set[str] = set()      # 前にシェルでない物（エディタ・dev server）が居るペイン
        self.exited: set[str] = set()    # /exit を受けて会話が終わったペイン
        self.front: dict[str, list[str]] = {}    # ペイン → 前で動いているコマンドの並び（foreground）。無ければ、会話が居ればその会話、居なければシェル
        self.front_pid: dict[str, int] = {}   # ペイン → 前で動いている処理の番号（front_processes）。無ければ None
        self.attached: set[str] = set()  # `<コマンド> attach <id>` で裏の会話の画面を開いたペイン（Ctrl+Z でシェルに戻る）

    def run(self, pane: str, command: str) -> None:
        self.writes.append(("run", pane, command))
        if pane in self._fail:
            raise real_herdr.Error(["herdr", "pane", "run"], "pane_not_found")
        words = command.split()
        if len(words) == 3 and words[1] == "attach":   # 裏の会話の画面が窓の前に出る（launch.attach）
            self.talking.add(pane)
            self.front[pane] = words
            self.attached.add(pane)

    def shell_in_front(self, pane: str) -> bool:
        return pane not in self.talking and pane not in self.busy

    def rename_pane(self, pane: str, label: str) -> None:
        self.writes.append(("rename_pane", pane, label))

    def rename_workspace(self, workspace: str, label: str) -> None:
        self.writes.append(("rename_workspace", workspace, label))

    def report_pane_metadata(self, pane: str, source: str, face: real_herdr.PaneFace) -> None:
        self.writes.append(("report_pane_metadata", pane, face.display_agent, face.title, dict(face.tokens), list(face.clear_tokens)))

    def report_workspace_metadata(self, workspace: str, source: str, tokens: Mapping[str, str], clear_tokens: Iterable[str] = ()) -> None:
        self.writes.append(("report_workspace_metadata", workspace, dict(tokens), list(clear_tokens)))

    def workspaces(self) -> list[Workspace]:
        return []   # 作業場の並びを見る試験は、並びを持つ偽物（test_company.CompanyHerdr など）で回す

    def move_workspace(self, workspace_id: str, insert_index: int) -> None:
        self.writes.append(("move_workspace", workspace_id, insert_index))

    screen = ""   # read が返す画面の終わり

    def foreground(self, pane: str) -> list[str]:
        return self.front.get(pane, ["claude"] if pane in self.talking else ["/bin/sh"])

    def front_processes(self, pane: str) -> list[Proc]:
        return [{"pid": self.front_pid.get(pane), "argv": self.foreground(pane)}]

    def send_keys(self, pane: str, *keys: str) -> None:
        self.writes.append(("send_keys", pane, *keys))
        if "ctrl+z" in keys and pane in self.attached:   # attach の画面を閉じるとシェルが戻る（会話は裏で続く）
            self.attached.discard(pane)
            self.talking.discard(pane)
            self.front.pop(pane, None)

    def read(self, pane: str, lines: int, *, ansi: bool = False) -> str:
        return self.screen

    def wait_ready(self, pane: str, *, pause: Callable[[], object] = lambda: None, until: Iterable[AgentStatus] = ()) -> AgentStatus:
        return "idle"

    def agent(self, target: str) -> PaneAgent:
        return {"agent": "claude", "agent_status": "idle"}

    def prompt(self, target: str, text: str, wait: bool, *, until: Iterable[AgentStatus] = ()) -> PromptEnd:
        self.writes.append(("prompt", target, text, wait))
        if text == "/exit":
            self.talking.discard(target)
            self.exited.add(target)
            for p in self._panes:
                if p["pane_id"] == target:
                    p["agent"] = None
        return "idle" if wait else "sent"


# 試験の Ports が本物の herdr とログインのシェルを呼ばないための偽物（試験の中で上書きするものはそちらが勝つ）
QUIET = {"herdr_integration": lambda cdir, env: "current (v10)", "login_config_dir": lambda: None, "worktrees": lambda source: [],
         "task_flags": lambda: [], "tier_check": lambda launchers, env=None: {"schema": 1, "tier": 2, "ok": True, "missing": 0, "checks": []}}


def quiet(**kw: Any) -> dict[str, Any]:
    """Ports に渡す引数。QUIET に kw を被せ、始める前の確かめの手（wiring.Probes のフィールド）は probes にまとめる。"""
    kw = {**QUIET, **kw}
    probes = {f.name: kw.pop(f.name) for f in dataclasses.fields(wiring.Probes) if f.name in kw}
    return {"probes": wiring.Probes(**probes), **kw}


def quiet_ports(**kw: Any) -> wiring.Ports:
    return wiring.Ports(**quiet(**kw))


class FakePorts(wiring.Ports):
    """本物の Ports の読む口のうち、claude・gh・whose-turn を偽物にする。git は本物（一時のフォルダ。git に偽物〔fakegit.FakeGit〕を
    渡せばその偽物）、herdr は偽物。"""

    term: FakeHerdr
    gh: FakeGh

    def __init__(self, prs: Iterable[MinePr], problems: Iterable[str] = (), herdr: FakeHerdr | None = None, git: fakegit.FakeGit | fakegit.Repos | None = None) -> None:
        super().__init__(**quiet(herdr_methods=lambda: set(), shell_has=lambda c: True, gh_ok=lambda repo, env=None: True))
        self._prs = list(prs)
        self._limited: set[int] = set()   # whose-turn の limited
        self._problems = list(problems)
        self.term = herdr or FakeHerdr(g=git)
        self.git = git or gitx
        self.gh = FakeGh(self)
        self.issues: dict[int, Issue] = {}
        self.source: str | None = None   # 元の clone（FakeGh が origin にブランチを作るのに使う）
        self.spawned: list[tuple[Sequence[str], str, str, Mapping[str, str]]] = []   # 切り離して走らせたコマンド（argv・場所・出力のファイル・環境）。試験では走らせない
        self.refreshed: list[list[str]] = []   # 使用率を取り直したアカウントの名前の並び（取り直しごと）
        self.saved_cost: History | None = None   # 書かれた 1 件あたりの使用率
        self.slept: list[float] = []   # --move --if-limited が待った秒
        self._cwd: str | None = None

    def spawn(self, argv: Sequence[str], cwd: str, log: str, env: Mapping[str, str]) -> None:
        self.spawned.append((argv, cwd, log, env))

    free = 1 << 50   # ディスクの空き（部署を立てる前の確かめ。試験の機械の空きに左右されないよう、既定は十分に大きい）

    def free_bytes(self, paths: Iterable[str]) -> int:
        return self.free

    tmps: Sequence[tuple[str, int]] = ()   # 会話の一時の置き場の (会話の名前, バイト) の並び（空きが足りずに止める文に添える）

    def big_tmps(self, accounts_: Iterable[config.Account], listed: Sessions) -> list[tuple[str, int]]:
        return list(self.tmps)

    def preflight(self, cfg: config.Config, task: bool = False) -> tuple[list[str], list[str]]:
        self.preflight_task = task
        return list(self._problems), []

    def fetch_prs(self, repo: config.Repo) -> tuple[list[MinePr], set[int]]:
        return self._prs, self._limited

    agents: Iterable[Talking] = ()   # claude agents --json の並び（アカウントを問わない）
    stopped: Sequence[str] = ()   # claude stop で止めた会話の id（stop_session）

    def list_sessions(self, config_dir: str | None, include_done: bool = False) -> list[Session]:
        # 会話の行に "pane" が有れば、そのペインが /exit を受けた後は一覧から消える。ペインに打った裏の会話の起動（BG_START）は、
        # そのアカウントの一覧に手すきの裏の会話として出る。claude stop で止めた会話は、include_done のときだけ state が stopped で出る
        stopped = set(self.stopped)
        got: list[Session] = [self._as_stopped(x) if {x.get("id"), x.get("sessionId")} & stopped else x
                              for x in self.agents if x.get("pane") not in self.term.exited]
        return [x for x in got + self.background(config_dir) if include_done or x.get("state") != "stopped"]

    @staticmethod
    def _as_stopped(talk: Talking) -> Session:
        """claude stop で止めた会話の、一覧の行。"""
        gone = talk.copy()
        gone["state"] = "stopped"
        gone.pop("status", None)   # 終わった裏の会話に status は無い
        return gone

    def background(self, config_dir: str | None) -> list[Session]:
        """このアカウントのペインに打った裏の会話の起動から作る、会話の一覧の行（id は bg<打った順>、長い id は bg<打った順>-full）。"""
        got: list[Session] = []
        for i, w in enumerate(x for x in self.term.writes if x[0] == "run" and BG_START.match(x[2])):
            words = shlex.split(w[2])
            if not _account_dir_matches(words[0], config_dir):
                continue
            cwd = next((p["cwd"] for p in self.term.panes() if p["pane_id"] == w[1]), None) or ""
            sid = f"bg{i}"
            row: Session = {"id": JobId(sid), "sessionId": SessionId(f"{sid}-full"), "name": words[words.index("--name") + 1], "cwd": cwd,
                            "kind": "background", "startedAt": 10 ** 13 + i}   # 試験の場の会話より後に起きた
            stopped = {sid, f"{sid}-full"} & set(self.stopped)
            got.append({**row, "state": "stopped"} if stopped else odd_talk({**row, "state": "idle", "status": "idle"}))
        return got

    def stop_session(self, config_dir: str | None, job: str) -> tuple[bool, str]:
        self.stopped = [*self.stopped, job]
        return True, ""

    shells: StoppedShells | None = {"stopped": 0, "left": []}   # 止めた会話が残した裏の Bash を止めた結果（stop_shells。読めなければ None）

    def stop_shells(self, job: str) -> StoppedShells | None:
        return self.shells

    acts: Mapping[int, PrActivity] = {}   # 番号 → PR の動き（無ければレビュアーが居て、動きの無い PR）

    def activity(self, repo: config.Repo, number: int) -> PrActivity:
        return self.acts.get(number, acted())

    branch_prs: Mapping[str, BranchPr | typing.Literal["unknown"]] = {}   # ブランチ → そのブランチの PR（{number, state, head_sha}。片付け）。"unknown" は読めない＝消さない。無ければ PR が無い

    def pr_for_branch(self, repo: config.Repo, branch: str) -> BranchPr | None:
        got = self.branch_prs.get(branch)
        if got == "unknown":
            raise clean.Unknown("読めない")
        return got

    def places(self, repo: config.Repo) -> list[Place]:
        return self.term.worktrees(repo.source)

    def pr_info(self, repo: config.Repo, number: int) -> PrInfo:
        return {"number": number, "title": f"t{number}", "head": f"feat/{number}", "url": f"u{number}", "state": "OPEN", "fork": False}

    others: Container[int] = ()   # 人の PR の番号（自分の役割がレビュアー。ほかは自分の PR）

    def pr_roles(self, repo: config.Repo, numbers: Sequence[int]) -> dict[int, str]:
        return {n: "reviewer" if n in self.others else "implementer" for n in numbers}

    # issues: issue の番号 → {title, branches, prs}（インスタンスごと）

    def issue_info(self, repo: config.Repo, number: int) -> IssueInfo:
        i = self.issues[number]
        return {"number": number, "title": i["title"], "url": f"i{number}", "state": i.get("state", "OPEN"),
                "prs": i.get("prs", [])}

    def issue_branches(self, repo: config.Repo | None, number: int) -> list[str]:
        return list(self.issues[number].get("branches", []))

    def default_branch(self, repo: config.Repo) -> str:
        return "main"

    limits_seq: list[dict[str, Snapshot | None]] | None = None  # 読むたびに 1 つずつ返す控え（None なら全部「控え無し」）

    def read_limits(self, limits_dir: str, names: Iterable[str]) -> dict[str, Snapshot | None]:
        if self.limits_seq:
            return self.limits_seq.pop(0)
        return {n: None for n in names}

    def refresh_limits(self, cfg: config.Config, names: Container[str], force: bool = True, budget: float | None = None) -> dict[str, Probed]:
        self.refreshed.append(sorted(a.name for a in cfg.accounts if a.name in names))
        return {}

    cost_history: History = {"seven_day": [], "five_hour": []}

    def load_cost(self, limits_dir: str) -> History:
        return self.cost_history

    def save_cost(self, limits_dir: str, samples: History) -> None:
        self.saved_cost = samples

    def now(self) -> float:
        return 0

    def cwd(self) -> str:
        # 打った場所。既定は git の外（試験を走らせた場所のリポジトリに部署を立てない）。部署の回（--task・--land・--clean）は打った場所か
        # --repo で会社を決め、git の外からは止まるので、会社の中から打つ試験は _cwd に代表の clone か部署の場所を置く
        if self._cwd is None:
            self._cwd = scratch(prefix="dispatch-cwd-")
        return self._cwd

    def pause(self) -> None:
        pass

    on_sleep: Callable[[float], object] | None = None   # --move --if-limited の待ちの間に起きることを、試験が差し込む（呼ぶたびに待った秒を渡す）

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        if len(self.slept) > 5:
            raise AssertionError(f"--move --if-limited の待ちが終わらない（待った秒: {self.slept}）")
        if self.on_sleep:
            self.on_sleep(seconds)

    trust_outcome = "inherited"
    opened: list[int] | None = None   # open_pages に渡された番号（呼ばれなければ None）

    def open_pages(self, repo: config.Repo, numbers: Iterable[int]) -> str | None:
        self.opened = list(numbers)
        return f"開いた: {numbers}" if numbers else None

    def catchup_command(self, config_dir: str | None) -> str | None:
        return "/attention:catchup"

    def trust(self, account: AccountPlace, source: str, clone: str, others: Iterable[config.Account] = ()) -> str:
        self.term.writes.append(("trust", os.path.basename(str(account["config_dir"])), source, clone))
        return self.trust_outcome


class FakeGh(GhStub):
    """issue にブランチを結ぶ書く口の偽物。結ぶと、ports.issues のその issue にブランチが 1 本増え、origin にもブランチができる。
    merged は GitHub で main にマージ済みの PR を持つ commit（merged_pr_of が答える。既定は無し）。"""

    def __init__(self, ports: FakePorts) -> None:
        self.ports = ports
        self.developed: list[tuple[str, int, str]] = []
        self.merged: dict[str, int] = {}   # commit → マージ済みの PR
        self.merged_into: dict[str, list[tuple[int, str]]] = {}   # commit → main 以外へマージ済みの PR の (番号, マージ先) の並び（merged_prs_of が答える）

    def env_for(self, user: str, base_env: Mapping[str, str]) -> dict[str, str]:
        return {**base_env, "GH_TOKEN": f"token-of-{user}"}

    def merged_pr_of(self, repo: str, sha: str, base: str, *, env: Mapping[str, str] | None = None) -> int | None:
        return self.merged.get(sha)

    def merged_prs_of(self, repo: str, sha: str, *, env: Mapping[str, str] | None = None) -> list[tuple[int, str]]:
        """ほかのブランチへのマージも含む (番号, マージ先) の並び。既定は merged の物（main へのマージ）と、merged_into の物。"""
        return ([(self.merged[sha], "main")] if sha in self.merged else []) + list(self.merged_into.get(sha, []))

    def issue_develop(self, repo: str, number: int, base: str, *, env: Mapping[str, str] | None = None) -> None:
        self.developed.append((repo, number, base))
        name = f"{number}-fix"
        self.ports.issues[number].setdefault("branches", []).append(name)
        g = self.ports.git
        if isinstance(g, fakegit.FakeGit):   # ローカルの origin/<base> を origin の新しいブランチに push した形
            g.origin[name] = g.tracking[base]
            return
        subprocess.run(["git", "-C", given(self.ports.source), "push", "-q", "origin", f"refs/remotes/origin/{base}:refs/heads/{name}"],
                       check=True, capture_output=True)

    def issue_branches(self, repo: str, number: int, *, env: Mapping[str, str] | None = None) -> list[str]:
        return self.ports.issue_branches(None, number)


def gitx_source(cfg_path: str) -> str:
    return config.load(cfg_path, env={}).repos[0].source


def pr(n: int) -> MinePr:
    return {"number": n, "title": f"t{n}", "head": f"feat/{n}", "url": f"u{n}", "role": "implementer", "days": 0, "owed_threads": 0}


def run_main(argv: Sequence[str], ports: wiring.Ports) -> tuple[int | None, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dispatch.main(argv, ports=ports)
    return rc, buf.getvalue()


def by_number(out: str) -> dict[str, str]:
    return {l.split()[0]: l for l in out.splitlines() if l.startswith("#")}
