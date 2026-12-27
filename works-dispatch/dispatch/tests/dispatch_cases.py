"""test_dispatch*.py などの試験が共に使う物: 偽物の herdr・gh・Ports（FakeHerdr・FakeGh・FakePorts）、設定の作り方（make_cfg・fake_cfg）、
入口 dispatch.main を回す run_main。"""

import contextlib
import dataclasses
import io
import os
import pathlib
import re
import shlex
import subprocess

from . import DISPATCH
from . import fakegit
from .test_provision import WorktreeHerdr, git, make_world
import config
import dispatch
import ghx
import gitx
import herdr as real_herdr
import wiring
from nodes import clean
from . import scratch


# 部署の裏の会話を起動した打ち込み（`<アカウントのコマンド> --bg [--resume <id>] --name <名前> ...`）。1 つ目の組はアカウントのコマンド
BG_START = re.compile(r"^(\S+) --bg (?:--resume \S+ )?--name ")


def bg_starts(ports):
    """裏の会話を起動した打ち込みの (ペイン, 会話の名前) の並び（打った順）。"""
    return [(w[1], shlex.split(w[2])[shlex.split(w[2]).index("--name") + 1]) for w in ports.term.writes
            if w[0] == "run" and BG_START.match(w[2])]


def _account_dir_matches(command, config_dir):
    """試験の設定は、アカウント a<N> のコマンドを claude-a<N>、設定のフォルダを c<N> にする（_write_cfg・worlds.TaskWorld）。"""
    return os.path.basename(str(config_dir)) == "c" + command.rsplit("-a", 1)[-1]


def make_cfg(world=make_world):
    """(設定のパス, worktree の置き場) を返す。元の clone は gitx_source(設定のパス)。world は元の clone を作る関数（偽物の git の
    世界は fake_cfg）。"""
    src, root = world()
    return _write_cfg(src, root), root


def fake_cfg():
    """make_cfg と同じ形の設定を、偽物の git の世界（fakegit.world）の上に作る。(設定のパス, worktree の置き場, git の偽物)。"""
    g, src, root = fakegit.world()
    return _write_cfg(src, root), root, g


def _write_cfg(src, root):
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


class FakeHerdr(WorktreeHerdr):
    """場所の口は本物の git worktree（WorktreeHerdr）、会話の口はローカルの表。"""

    def __init__(self, fail_run_for=(), root=None, g=None):
        super().__init__(root, g)
        self._fail = set(fail_run_for)
        self.talking = set()   # 前に会話が居るペイン（/exit を受けるとシェルに戻る）
        self.busy = set()      # 前にシェルでない物（エディタ・dev server）が居るペイン
        self.exited = set()    # /exit を受けて会話が終わったペイン
        self.front, self.front_pid = {}, {}
        self.attached = set()  # `<コマンド> attach <id>` で裏の会話の画面を開いたペイン（Ctrl+Z でシェルに戻る）

    def run(self, pane, command):
        self.writes.append(("run", pane, command))
        if pane in self._fail:
            raise real_herdr.Error(["herdr", "pane", "run"], "pane_not_found")
        words = command.split()
        if len(words) == 3 and words[1] == "attach":   # 裏の会話の画面が窓の前に出る（launch.attach）
            self.talking.add(pane)
            self.front[pane] = words
            self.attached.add(pane)

    def shell_in_front(self, pane):
        return pane not in self.talking and pane not in self.busy

    def rename_pane(self, pane, label):
        self.writes.append(("rename_pane", pane, label))

    def rename_workspace(self, workspace, label):
        self.writes.append(("rename_workspace", workspace, label))

    def report_pane_metadata(self, pane, source, face):
        self.writes.append(("report_pane_metadata", pane, face.display_agent, face.title, dict(face.tokens), list(face.clear_tokens)))

    def report_workspace_metadata(self, workspace, source, tokens, clear_tokens=()):
        self.writes.append(("report_workspace_metadata", workspace, dict(tokens), list(clear_tokens)))

    def workspaces(self):
        return []   # 作業場の並びを見る試験は、並びを持つ偽物（test_company.CompanyHerdr など）で回す

    def move_workspace(self, workspace, index):
        self.writes.append(("move_workspace", workspace, index))

    screen = ""   # read が返す画面の終わり
    front = {}    # ペイン → 前で動いているコマンドの並び（foreground）。無ければ、会話が居ればその会話、居なければシェル

    def foreground(self, pane):
        return self.front.get(pane, ["claude"] if pane in self.talking else ["/bin/sh"])

    front_pid = {}   # ペイン → 前で動いている処理の番号（front_processes）。無ければ None

    def front_processes(self, pane):
        return [{"pid": self.front_pid.get(pane), "argv": self.foreground(pane)}]

    def send_keys(self, pane, *keys):
        self.writes.append(("send_keys", pane, *keys))
        if "ctrl+z" in keys and pane in self.attached:   # attach の画面を閉じるとシェルが戻る（会話は裏で続く）
            self.attached.discard(pane)
            self.talking.discard(pane)
            self.front.pop(pane, None)

    def read(self, pane, lines, ansi=False):
        return self.screen

    def wait_ready(self, pane, until=()):
        return "idle"

    def agent(self, pane):
        return {"agent": "claude", "agent_status": "idle"}

    def prompt(self, target, text, wait, until=()):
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


def quiet(**kw):
    """Ports に渡す引数。QUIET に kw を被せ、始める前の確かめの手（wiring.Probes のフィールド）は probes にまとめる。"""
    kw = {**QUIET, **kw}
    probes = {f.name: kw.pop(f.name) for f in dataclasses.fields(wiring.Probes) if f.name in kw}
    return {"probes": wiring.Probes(**probes), **kw}


def quiet_ports(**kw):
    return dispatch.Ports(**quiet(**kw))


class FakePorts(dispatch.Ports):
    """本物の Ports の読む口のうち、claude・gh・whose-turn を偽物にする。git は本物（一時のフォルダ。git に偽物〔fakegit.FakeGit〕を
    渡せばその偽物）、herdr は偽物。"""

    def __init__(self, prs, problems=(), herdr=None, git=None):
        super().__init__(**quiet(herdr_methods=lambda: set(), shell_has=lambda c: True, gh_ok=lambda repo, env=None: True))
        self._prs = prs
        self._limited = set()   # whose-turn の limited
        self._problems = list(problems)
        self.term = herdr or FakeHerdr(g=git)
        self.git = git or gitx
        self.gh = FakeGh(self)
        self.issues = {}
        self.source = None   # 元の clone（FakeGh が origin にブランチを作るのに使う）
        self.spawned = []   # 切り離して走らせたコマンド（argv・場所・出力のファイル・環境）。試験では走らせない

    def spawn(self, argv, cwd, log, env):
        self.spawned.append((argv, cwd, log, env))

    free = 1 << 50   # ディスクの空き（部署を立てる前の確かめ。試験の機械の空きに左右されないよう、既定は十分に大きい）

    def free_bytes(self, paths):
        return self.free

    tmps = ()   # 会話の一時の置き場の (会話の名前, バイト) の並び（空きが足りずに止める文に添える）

    def big_tmps(self, accounts, listed):
        return list(self.tmps)

    def preflight(self, cfg, task=False):
        self.preflight_task = task
        return list(self._problems), []

    def fetch_prs(self, repo):
        return self._prs, self._limited

    agents = ()   # claude agents --json の並び（アカウントを問わない）
    stopped = ()   # claude stop で止めた会話の id（stop_session）

    def list_sessions(self, config_dir, include_done=False):
        # 会話の行に "pane" が有れば、そのペインが /exit を受けた後は一覧から消える。ペインに打った裏の会話の起動（BG_START）は、
        # そのアカウントの一覧に手すきの裏の会話として出る。claude stop で止めた会話は、include_done のときだけ state が stopped で出る
        stopped = set(self.stopped)
        got = [{**x, "state": "stopped", "status": "stopped"} if {x.get("id"), x.get("sessionId")} & stopped else x
               for x in self.agents if x.get("pane") not in self.term.exited]
        return [x for x in got + self.background(config_dir) if include_done or x.get("state") != "stopped"]

    def background(self, config_dir):
        """このアカウントのペインに打った裏の会話の起動から作る、会話の一覧の行（id は bg<打った順>、長い id は bg<打った順>-full）。"""
        got = []
        for i, w in enumerate(x for x in self.term.writes if x[0] == "run" and BG_START.match(x[2])):
            words = shlex.split(w[2])
            if not _account_dir_matches(words[0], config_dir):
                continue
            cwd = next((p["cwd"] for p in self.term.panes() if p["pane_id"] == w[1]), None)
            sid = f"bg{i}"
            state = "stopped" if {sid, f"{sid}-full"} & set(self.stopped) else "idle"
            got.append({"id": sid, "sessionId": f"{sid}-full", "name": words[words.index("--name") + 1], "cwd": cwd,
                        "kind": "background", "state": state, "status": state, "startedAt": 10 ** 13 + i})   # 試験の場の会話より後に起きた
        return got

    def stop_session(self, config_dir, job):
        self.stopped = [*self.stopped, job]
        return True, ""

    shells = {"stopped": 0, "left": []}   # 止めた会話が残した裏の Bash を止めた結果（stop_shells。読めなければ None）

    def stop_shells(self, job):
        return self.shells

    acts = {}   # 番号 → PR の動き（無ければレビュアーが居て、動きの無い PR）

    def activity(self, repo, number):
        return self.acts.get(number, {"reviewers": True, "last_other": None})

    branch_prs = {}   # ブランチ → そのブランチの PR（{number, state, head_sha}。片付け）。"unknown" は読めない＝消さない。無ければ PR が無い

    def pr_for_branch(self, repo, branch):
        got = self.branch_prs.get(branch)
        if got == "unknown":
            raise clean.Unknown("読めない")
        return got

    def places(self, repo):
        return self.term.worktrees(repo.source)

    def pr_info(self, repo, number):
        return {**pr(number), "state": "OPEN", "fork": False}

    # issues: issue の番号 → {title, branches, prs}（インスタンスごと）

    def issue_info(self, repo, number):
        i = self.issues[number]
        return {"number": number, "title": i["title"], "url": f"i{number}", "state": i.get("state", "OPEN"),
                "prs": i.get("prs", [])}

    def issue_branches(self, repo, number):
        return list(self.issues[number].get("branches", []))

    def default_branch(self, repo):
        return "main"

    limits_seq = None  # 読むたびに 1 つずつ返す控え（None なら全部「控え無し」）

    def read_limits(self, limits_dir, names):
        if self.limits_seq:
            return self.limits_seq.pop(0)
        return {n: None for n in names}

    def refresh_limits(self, cfg, names):
        self.refreshed = getattr(self, "refreshed", []) + [list(names)]

    cost_history = {"seven_day": [], "five_hour": []}

    def load_cost(self, limits_dir):
        return self.cost_history

    def save_cost(self, limits_dir, samples):
        self.saved_cost = samples

    def now(self):
        return 0

    def cwd(self):
        # 打った場所。既定は git の外（試験を走らせた場所のリポジトリに部署を立てない）。部署の回（--task・--land・--clean）は打った場所か
        # --repo で会社を決め、git の外からは止まるので、会社の中から打つ試験は _cwd に代表の clone か部署の場所を置く
        if not hasattr(self, "_cwd"):
            self._cwd = scratch(prefix="dispatch-cwd-")
        return self._cwd

    def pause(self):
        pass

    on_sleep = None   # --move --if-limited の待ちの間に起きることを、試験が差し込む（呼ぶたびに待った秒を渡す）

    def sleep(self, seconds):
        self.slept = getattr(self, "slept", []) + [seconds]
        if len(self.slept) > 5:
            raise AssertionError(f"--move --if-limited の待ちが終わらない（待った秒: {self.slept}）")
        if self.on_sleep:
            self.on_sleep(seconds)

    trust_outcome = "inherited"
    opened = None   # open_pages に渡された番号（呼ばれなければ None）

    def open_pages(self, repo, numbers):
        self.opened = list(numbers)
        return f"開いた: {numbers}" if numbers else None

    def catchup_command(self, config_dir):
        return "/attention:catchup"

    def trust(self, account, source, clone, others=()):
        self.term.writes.append(("trust", account["name"], source, clone))
        return self.trust_outcome


class FakeGh:
    """issue にブランチを結ぶ書く口の偽物。結ぶと、ports.issues のその issue にブランチが 1 本増え、origin にもブランチができる。
    merged は GitHub で main にマージ済みの PR を持つ commit（merged_pr_of が答える。既定は無し）。"""
    GhError = ghx.GhError

    def __init__(self, ports):
        self.ports = ports
        self.developed = []
        self.merged = {}   # commit → マージ済みの PR
        self.merged_into = {}   # commit → main 以外へマージ済みの PR の (番号, マージ先) の並び（merged_prs_of が答える）

    def env_for(self, user, base_env):
        return {**base_env, "GH_TOKEN": f"token-of-{user}"}

    def merged_pr_of(self, repo, sha, base, env=None):
        return self.merged.get(sha)

    def merged_prs_of(self, repo, sha, env=None):
        """ほかのブランチへのマージも含む (番号, マージ先) の並び。既定は merged の物（main へのマージ）と、merged_into の物。"""
        return ([(self.merged[sha], "main")] if sha in self.merged else []) + list(self.merged_into.get(sha, []))

    def issue_develop(self, repo, number, base, env=None):
        self.developed.append((repo, number, base))
        name = f"{number}-fix"
        self.ports.issues[number].setdefault("branches", []).append(name)
        src, g = self.ports.source, self.ports.git
        if isinstance(g, fakegit.FakeGit):   # ローカルの origin/<base> を origin の新しいブランチに push した形
            g.origin[name] = g.tracking[base]
            return
        subprocess.run(["git", "-C", src, "push", "-q", "origin", f"refs/remotes/origin/{base}:refs/heads/{name}"],
                       check=True, capture_output=True)

    def issue_branches(self, repo, number, env=None):
        return self.ports.issue_branches(None, number)


def gitx_source(cfg_path):
    return config.load(cfg_path, env={}).repos[0].source


def pr(n):
    return {"number": n, "title": f"t{n}", "head": f"feat/{n}", "url": f"u{n}", "role": "implementer", "days": 0}


def run_main(argv, ports):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dispatch.main(argv, ports=ports)
    return rc, buf.getvalue()


def by_number(out):
    return {l.split()[0]: l for l in out.splitlines() if l.startswith("#")}
