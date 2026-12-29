"""口の束（Ports）の組み立て（composition root）。入口（dispatch.py）と単独で呼ばれるノード（nodes/accounts.py の main）が、外への口
（ports の term・chat と gitx・ghx・tierx・vscode）をここで束ねて流れに渡す。流れとノードは束を引数で受け、どのツールが口の向こうに
居るかを知らない。

始める前の確かめ（Ports.preflight）は、口の向こうのツールそれぞれの版・設定・連携を見るので、ツールの名前と設定の場所を知ってよい
（チェック D9〔tests/fences.py〕の外す所）。ツールを替えるときは ports とここを直す。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import shlex
import subprocess
import time
import typing

import config
from kit import filex
import deptattrs
import ghx
import gitx
import tierx
from ports import chat, term
from vendor import login_shell

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId
    from collections.abc import Callable, Container, Iterable, Mapping, Sequence
    from accounttypes import AccountPlace, Probed
    from talktypes import StoppedShells
    from porttypes import BranchPr, Gh, MinePr, Place, PrActivity, PrInfo, Room, Session, Sessions, TalkState, TalkStatus, Term
    from smalltypes import TierResult
    from vendor.multi_account_lib.usage import Snapshot
    from nodes.cost import History

    TierCheckUp = Callable[..., TierResult]   # (起動コマンドの並び, env=環境) → 段の点検の結果
    GhOk = Callable[..., bool]                # (リポジトリ, env=環境) → gh で読めるか
    ShellRunner = Callable[..., subprocess.CompletedProcess[str]]   # subprocess.run と同じ引数で呼ぶ
    from gittypes import Git

# ローカルの herdr の API に要るメソッド（herdr の文書は、ローカルの版の API を api schema で確かめるよう求めている）。PR を開く道が使う物。
# pane.process_info はコマンドを打つ前にペインの前がシェルかを見る口（herdr pane process-info）
HERDR_METHODS = {"agent.prompt", "agent.get", "agent.wait", "pane.list", "pane.send_text", "pane.process_info", "workspace.list",
                 "workspace.close", "worktree.list", "worktree.create", "worktree.open", "worktree.remove"}
# 部署（--task・--ask・--sync）にだけ要るメソッド（ペインと作業場に名前と札を付ける・画面を読む・入力フィールドに残った字に Enter を足す）
TASK_HERDR_METHODS = {"pane.rename", "pane.report_metadata", "pane.read", "pane.send_keys", "workspace.rename"}


MARK = "@@CLAUDE_CONFIG_DIR="
COST_FILE = "dispatch-cost.json"  # 1 件あたりの使用率の測り（cost ノード）。使用率の控えと同じ置き場
THEN_FILE = "dispatch-then.json"  # PR ごとに最後に --then で打たせたコマンドと、何本目まで打ったか（タスク 96bf89。読むのは人だけ）


def _login_config_dir(env: Mapping[str, str] = os.environ, runner: ShellRunner = subprocess.run, platform: str | None = None) -> str | None:
    """作業場のペインで新しく起きるログインのシェルが持つ CLAUDE_CONFIG_DIR（無ければ None）。

    config_dir を書かないアカウントは、ペインのシェルで素のまま起きる。dispatch を走らせている会話の CLAUDE_CONFIG_DIR は
    その会話のアカウントのもので、ペインのものではないので、渡さずにシェルを起動し、シェルの設定が入れる値だけを読む。
    シェルが起動のときに出す挨拶などと混ざらないよう、印で挟んだ所だけを読む。
    POSIX のシェルが無い所（Windows）では、ペインのシェルの値を外から読む手が無いので、既定のフォルダ（None）とする。
    """
    shell = login_shell.posix_shell(env, platform)
    if shell is None:
        return None
    child = {k: v for k, v in env.items() if k != "CLAUDE_CONFIG_DIR"}
    p = runner([shell, "-lic", f'printf "\\n{MARK}%s@@\\n" "${{CLAUDE_CONFIG_DIR-}}"'], capture_output=True, text=True, encoding="utf-8", errors="replace", env=child)
    for line in (p.stdout or "").splitlines():
        if line.startswith(MARK) and line.endswith("@@"):
            return line[len(MARK):-2] or None
    return None


def env_command(name: str, value: str, command: str, windows: bool | None = None) -> str:
    """環境変数を 1 つ入れてコマンドを打つ 1 行。Windows（の PowerShell）は `名前=値 コマンド` の形を打てないので、`$env:名前` に入れてから打つ
    形にする（入れた値はその PowerShell の窓に残る）。"""
    if os.name == "nt" if windows is None else windows:
        return f"$env:{name}='{value}'; {command}"
    return f"{name}={shlex.quote(str(value))} {command}"


# 会話から切り離してコマンドを走らせ、出力を書き足す殻（POSIX。nodes/wake.py の DETACH の、終わりの値を書かず出力を書き足す形）
APPEND_DETACH = 'log=$1; shift; ( "$@" >>"$log" 2>&1 </dev/null ) &'


@dataclasses.dataclass(frozen=True)
class Probes:
    """始める前の確かめ（Ports.preflight・tiers）が、外のツールの版・設定・連携を見る手。確かめだけが使い、流れとノードは使わない。
    herdr_methods はローカルの herdr の API のメソッドの集合、herdr_integration(設定のフォルダ, 環境) は連携の状態の字、task_flags は PATH の
    claude に無い旗の並び、shell_has(コマンド) はペインと同じ種類のシェル（-lic）で見つかるか（シェルの関数も数える）、
    gh_ok(リポジトリ, env) は gh で読めるか、tier_check(起動コマンドの並び, env) は段の点検。"""
    herdr_methods: Callable[[], set[str]] = dataclasses.field(default_factory=lambda: term.methods)
    herdr_integration: Callable[[str, dict[str, str]], str] = dataclasses.field(default_factory=lambda: term.claude_integration)
    task_flags: Callable[[], list[str]] = dataclasses.field(default_factory=lambda: chat.missing_flags)
    shell_has: Callable[[str], bool] = dataclasses.field(default_factory=lambda: login_shell.shell_has)
    gh_ok: GhOk = dataclasses.field(default_factory=lambda: ghx.can_read)
    tier_check: TierCheckUp = dataclasses.field(default_factory=lambda: tierx.check)


class Ports:
    """外への口を 1 つに束ねる。試験は同じ名前の口を持つ偽物を渡す。書く口は herdr のモジュールそのもので、launch と turn だけが使う。"""

    def __init__(self, probes: Probes | None = None, env: Mapping[str, str] | None = None, gh_env: Callable[[config.Repo], dict[str, str] | None] | None = None, login_config_dir: Callable[[], str | None] | None = None, worktrees: Callable[[str], list[Place]] | None = None) -> None:
        self._probes = probes or Probes()
        self._login_config_dir = login_config_dir or (lambda: _login_config_dir(self.env))
        self._account_env: dict[str, str] | None = None
        self.env = os.environ if env is None else env
        self._gh_env = gh_env
        self._gh_envs: dict[str, dict[str, str]] = {}
        self._worktrees = worktrees
        self.term: Term = term
        self.git: Git = gitx
        self.gh: Gh = ghx

    @property
    def account_env(self) -> dict[str, str]:
        """アカウントの設定のフォルダを決めるための環境。CLAUDE_CONFIG_DIR だけを、ペインの新しいログインのシェルの値に替える（_login_config_dir）。"""
        if self._account_env is None:
            self._account_env = chat.account_env(self.env, self._login_config_dir())
        return self._account_env

    def gh_env(self, repo: config.Repo) -> dict[str, str] | None:
        """そのリポジトリで gh を呼ぶ子の環境。gh_user が無ければ None（このプロセスの環境のまま）。鍵はアカウントごとに 1 度だけ取り出す。"""
        if self._gh_env:
            return self._gh_env(repo)
        if not repo.gh_user:
            return None
        if repo.gh_user not in self._gh_envs:
            self._gh_envs[repo.gh_user] = ghx.env_for(repo.gh_user, dict(self.env))
        return self._gh_envs[repo.gh_user]

    def preflight(self, cfg: config.Config, task: bool = False) -> tuple[list[str], list[str]]:
        """始める前の確かめ。(足りない物, 注記)。task はサブエージェント（--task）の回で、/catchup と 2 ターン目の文を見ない代わりに、
        サブエージェントに要る物（ペインの名前・会話の名前）を足りない物にする。ほかの回では、それらは注記にとどめる。"""
        problems: list[str] = []
        notes: list[str] = []
        task_only = problems if task else notes
        self._pre_herdr(problems, task_only)
        missing_flags = self._probes.task_flags()
        if missing_flags:
            task_only.append(f"PATH の claude が {', '.join(missing_flags)} を持たない（部署（--task）は、名前を付けた裏の会話として、"
                             "その会話にだけ効く設定を渡して起動する。Claude Code を新しくする）")
        for repo in cfg.repos:
            if not task and not (repo.second_prompt or "").strip():
                problems.append(f"{repo.repo}: 2 ターン目の文が空（設定の [[repos]] の second_prompt_file に書いたファイルに、送る文を書く）")
        for a in cfg.accounts:
            self._pre_account(cfg, a, task, problems, notes)
        import limits
        notes += limits.problems(cfg.accounts, cfg.limits_dir, time.time())
        self._pre_trust(cfg, notes)
        self._pre_herdr_config(cfg, task_only, notes)
        for repo in cfg.repos:
            self._pre_clone(repo, problems, notes)
        for repo in cfg.repos:
            self._pre_gh(repo, task, problems)
        return problems, notes

    def _pre_herdr(self, problems: list[str], task_only: list[str]) -> None:
        """preflight の herdr: ローカルの herdr の API に要るメソッドが在るか。"""
        try:
            have = self._probes.herdr_methods()
            missing = HERDR_METHODS - have
            if missing:
                problems.append(f"ローカルの herdr の API に {', '.join(sorted(missing))} が無い（herdr の版を確かめる）")
            if TASK_HERDR_METHODS - have:
                task_only.append(f"ローカルの herdr の API に {', '.join(sorted(TASK_HERDR_METHODS - have))} が無い"
                                 "（部署（--task）のペインに名前と札を付けられない。herdr を新しくする）")
        except (term.Error, OSError, ValueError) as e:
            problems.append(f"herdr に届かない: {e}")

    def _pre_account(self, cfg: config.Config, a: config.Account, task: bool, problems: list[str], notes: list[str]) -> None:
        """preflight のアカウント 1 つ: 起動のコマンド・herdr の連携・/catchup のコマンド・使用率の控え。"""
        if not self._probes.shell_has(a.command):
            problems.append(f"アカウント {a.name} の起動のコマンド {a.command} がシェルで見つからない")
        cdir = config.effective_config_dir(a, self.account_env)
        try:
            state = self._probes.herdr_integration(cdir, dict(self.env))
        except (term.Error, OSError) as e:
            state = f"読めない（{e}）"
        if not state.startswith("current"):
            notes.append(f"アカウント {a.name} に herdr の連携が入っていない: {state}（作業中の判定は無くても動く。"
                         f"herdr を立ち上げ直したときに会話を戻すのに要る。入れる: {env_command('CLAUDE_CONFIG_DIR', cdir, 'herdr integration install claude')}）")
        found = chat.catchup_commands(cdir)
        if not task and len(found) != 1:
            problems.append(f"アカウント {a.name}（{cdir}）で /catchup のコマンドが 1 つに決まらない"
                            f"（skills/catchup/SKILL.md か commands/catchup.md を持つプラグイン: {', '.join(found) or '無し'}）")
        if a.limits and not (pathlib.Path(cfg.limits_dir) / f"{a.name}.json").is_file():
            notes.append(f"アカウント {a.name} の使用率の控えが無い（使用率が分からないものとして順の最後に置く）")

    def _pre_trust(self, cfg: config.Config, notes: list[str]) -> None:
        """preflight の信頼: どのアカウントも信頼していない元の clone を注記に足す。"""
        # 信頼はアカウントをまたいで広げる（Ports.trust）ので、知らせるのはどのアカウントも信頼していない元の clone だけ
        from ports import chat_trust
        for repo in cfg.repos:
            if not any(chat_trust.is_trusted(chat_trust.trust_file(a.config_dir, self.account_env), repo.source) for a in cfg.accounts):
                notes.append(f"どのアカウントも {repo.source} を信頼していない（ブランチごとの作業場で毎回フォルダの信頼の確認が出る。"
                             f"どれか 1 つのアカウントで一度 {repo.source} に Claude Code を起動し、信頼すると、ほかのアカウントにも広げて出なくなる。"
                             f"画面で起動できない会話（人の居ない会話）からは、{chat_trust.trust_file(cfg.accounts[0].config_dir, self.account_env) if cfg.accounts else '.claude.json'}"
                             f" の projects[\"{os.path.realpath(repo.source)}\"].hasTrustDialogAccepted を true にする（鍵はシンボリックリンクを解いたパス。"
                             "そのアカウントの会話が動いていると、古い中身で書き戻されて消えることがある）。Claude Code の文書が手で信頼する形として書く物で、"
                             "信頼すると、その clone の .claude の設定・フックが確かめ無しに効く。中身を信頼できる clone だけにする）")

    def _pre_herdr_config(self, cfg: config.Config, task_only: list[str], notes: list[str]) -> None:
        """preflight の herdr の設定: 作業場の行の $kind と、タブバー・フックが指すこのプラグインのスクリプト。"""
        import termsettings
        herdr_toml = termsettings.herdr_config_path(self.env)
        if not termsettings.spaces_show_kind(herdr_toml):
            task_only.append(f"herdr の設定 {herdr_toml} の作業場の行（[ui.sidebar.spaces] の rows）に $kind が無い（部署の作業場の行に、"
                             "always · new／always · carry／tmp の印が出ない）。rows のどこかに { token = \"$kind\" } を置く。"
                             f"[ui.sidebar.spaces] が無ければ、次を足して herdr server reload-config を打つ:\n{termsettings.SPACES_ROWS}")
        notes += termsettings.plugin_notes(herdr_toml, [config.effective_config_dir(a, self.account_env) for a in cfg.accounts], cfg.limits_dir,
                                           cfg.accounts)

    def _pre_clone(self, repo: config.Repo, problems: list[str], notes: list[str]) -> None:
        """preflight の元の clone 1 つ: このリポジトリの本体の clone か・herdr が worktree を並べられるか・写すファイルが在るか。"""
        if self.git.origin_repo(repo.source) != repo.repo:
            problems.append(f"{repo.repo}: 元の clone {repo.source} が、このリポジトリの clone でない")
        elif not self.git.is_main_worktree(repo.source):
            problems.append(f"{repo.repo}: 元の clone {repo.source} が linked worktree で、本体の checkout でない"
                            "（git rev-parse の git-dir と git-common-dir が違う。source には本体の clone を書く）")
        else:
            try:
                self.places(repo)
            except (term.Error, OSError) as e:
                problems.append(f"{repo.repo}: herdr が元の clone {repo.source} の worktree を並べられない（{e}）")
        for rel in repo.copy_files:
            if not os.path.isfile(os.path.join(config.copy_root(repo), rel)):
                notes.append(f"{repo.repo}: 写すファイルが {config.copy_root(repo)} に無い: {rel}")

    def _pre_gh(self, repo: config.Repo, task: bool, problems: list[str]) -> None:
        """preflight の gh 1 つ: リポジトリの gh の鍵が取れるか、（部署の回でなければ）gh がリポジトリを読めるか。"""
        try:
            env = self.gh_env(repo)
        except ghx.GhError as e:
            problems.append(f"{repo.repo}: {e}" + ("。部署の会話に渡す gh のアカウント（会社の形か設定の gh_user）の鍵が要る。"
                                                   "鍵を GH_TOKEN で渡しているなら gh_user を書かない" if task else ""))
            return
        if task:
            return   # 部署の回は GitHub を読まない（メインブランチの名前はローカルの origin/HEAD から。ローカルの bare リポジトリでも立つ）
        if not self._probes.gh_ok(repo.repo, env=env):
            problems.append(f"gh が {repo.repo} を読めない。whose-turn が自分の番の PR を集められない"
                            "（gh auth status で、このリポジトリを読めるアカウントが有効かを確かめる）")

    def tiers(self, launchers: Iterable[str]) -> TierResult:
        """要るツールの段の点検（tiers プラグイン）の結果。部品が無ければ tierx.TierError。起動コマンドの点検（ログインと設定のフォルダ）は、
        ペインで起きるシェルの CLAUDE_CONFIG_DIR で見る（account_env）。"""
        return self._probes.tier_check(launchers, env=self.account_env)

    def fetch_prs(self, repo: config.Repo) -> tuple[list[MinePr], set[int]]:
        """(自分の番の PR の並び, whose-turn の limited の番号の集合)。"""
        from nodes import prs
        return prs.read(repo.repo, env=self.gh_env(repo))

    def pr_roles(self, repo: config.Repo, numbers: Sequence[int]) -> dict[int, str]:
        """番号の PR ごとの、自分の役割（一覧の PR の role と同じ決め方）。"""
        from nodes import prs
        return prs.roles(repo.repo, numbers, env=self.gh_env(repo))

    def list_sessions(self, config_dir: str | None, include_done: bool = False) -> list[Session]:
        return chat.sessions(config_dir, base_env=self.account_env, include_done=include_done)

    def pause(self) -> None:
        """窓の前にシェルか会話の画面が戻るのを、もう 1 度見るまでの間。"""
        time.sleep(1)

    def sleep(self, seconds: float) -> None:
        """--move --if-limited が、移る先が無いか一時の混み合いと見て、次に見直すまで待つ間。"""
        time.sleep(seconds)

    def department_settings(self) -> str:
        """部署の裏の会話にだけ効かせる設定のファイル（--settings。worktree.bgIsolation を none にし、先に作った作業場で働かせる）。"""
        return str(pathlib.Path(__file__).resolve().parent / "templates" / "department-settings.json")

    def branch(self, cwd: str) -> str | None:
        return self.git.branch(cwd)

    def origin(self, cwd: str) -> str | None:
        return self.git.origin_repo(cwd)

    def is_clean(self, cwd: str) -> bool:
        return self.git.is_clean(cwd)

    def unpushed(self, cwd: str, landed: Callable[[], object] | None = None) -> bool:
        return self.git.unpushed(cwd, landed=landed)

    def pr_info(self, repo: config.Repo, number: int) -> PrInfo:
        return ghx.pr_info(repo.repo, number, env=self.gh_env(repo))

    def places(self, repo: config.Repo) -> list[Place]:
        """元の clone の worktree の並び（herdr アダプタの worktrees。元の clone 自身も linked=False で入る）。"""
        if self._worktrees:
            return self._worktrees(repo.source)
        return self.term.worktrees(repo.source)

    def stashed(self, cwd: str, branch: str | None) -> bool:
        return self.git.stashed(cwd, branch)

    def head_sha(self, cwd: str) -> str | None:
        return self.git.head_sha(cwd)

    def is_ancestor(self, cwd: str, a: str, b: str) -> bool:
        return self.git.is_ancestor(cwd, a, b)

    def applied_in(self, cwd: str, sha: str, upstream: str) -> bool:
        return self.git.applied_in(cwd, sha, upstream)

    def pr_for_branch(self, repo: config.Repo, branch: str) -> BranchPr | None:
        """そのブランチの PR（{number, state, head_sha}・None）。読めなければ clean.Unknown（片付けは消さない側に倒す）。"""
        try:
            return ghx.pr_for_branch(repo.repo, branch, env=self.gh_env(repo))
        except ghx.GhError as e:
            from nodes import clean
            raise clean.Unknown(str(e))

    def default_branch(self, repo: config.Repo) -> str:
        """メインブランチの名前。GitHub に問わず、代表の clone のローカルの origin/HEAD（無ければ origin に問う）から取る（gitx.default_branch。
        部署の回をローカルの bare リポジトリでも動かすため）。読めなければ gitx.GitError。"""
        return self.git.default_branch(repo.source)

    def read_limits(self, limits_dir: str, names: Iterable[str]) -> dict[str, Snapshot | None]:
        from vendor.multi_account_lib import usage
        return usage.read_usage(limits_dir, names)

    def refresh_limits(self, cfg: config.Config, names: Container[str], force: bool = True, budget: float | None = None) -> dict[str, Probed]:
        """名指したアカウントの使用率を API に問い合わせて取り直す（出力 0 トークン。失敗は probe.log）。
        force は控えの古さに依らず全部。偽なら、古いアカウントだけ（limits.py の probe と同じ）。budget は全体の時間の上限（秒）。
        返すのはアカウントの名 → 取り直しの結果（limits_probe.probe_all の返り）。"""
        import limits_probe
        return limits_probe.probe_all([a for a in cfg.accounts if a.name in names], cfg.limits_dir, self.now(),
                                      limits_probe.Asker(self.env), limits_probe.Scope(force=force, budget=budget))

    def load_cost(self, limits_dir: str) -> History:
        from nodes import cost
        return cost.load(pathlib.Path(limits_dir) / COST_FILE)

    def save_cost(self, limits_dir: str, samples: History) -> None:
        from nodes import cost
        cost.save(pathlib.Path(limits_dir) / COST_FILE, samples)

    def catchup_command(self, config_dir: str | None) -> str | None:
        """そのアカウントで送る catchup のコマンドの名前。始める前の確かめで 1 つに決まることを見てある。"""
        cdir = config.effective_config_dir(config.Account("", "", config_dir), self.account_env)
        found = chat.catchup_commands(cdir)
        return found[0] if len(found) == 1 else None

    def open_pages(self, repo: config.Repo, numbers: Iterable[int]) -> str | None:
        """送り終えた PR の /catchup のページのうち書かれているものを、ATTENTION_CATCHUP_OPEN=0 でなければ、attention の拡張に頼んでフォーカスを取らずに VS Code の窓に開く（vscode.open_pages）。"""
        import vscode
        return vscode.open_pages([p for p in (vscode.page_path(repo.repo, n) for n in numbers) if p.is_file()], self.env)

    def caller(self, listed: Sessions) -> chat.CallerTalk:
        """このコマンドを走らせている会話。Claude Code の中から走っていなければ、どちらも None。"""
        from ports import chat_proc
        return chat.caller(listed, chat.session_of(self.env), chat_proc.ancestors())

    def caller_pid(self, listed: Sessions) -> int | None:
        """このコマンドを走らせている会話の処理（Claude Code）の番号。一覧に見えなければ None。"""
        from ports import chat_proc
        return chat.caller_pid(listed, chat.session_of(self.env), chat_proc.ancestors())

    def stop_session(self, config_dir: str | None, job: JobId) -> tuple[bool, str]:
        """そのアカウントの裏の会話を止める（--move が起動し直す前に）。(止まったか, claude の言葉)。"""
        return chat.stop_session(config_dir, job, base_env=self.account_env)

    def run_account(self, line: str, cwd: str) -> tuple[bool, str]:
        """アカウントのコマンドを頭に置いた 1 行を、フォルダ cwd の利用者のログインのシェルで走らせる（chat.account_shell）。書く口。打った会話の
        ペインの印と、その会社の gh の鍵（role_hook が入れる）は渡さない。"""
        return chat.account_shell(line, cwd, {k: v for k, v in self.env.items() if k not in (term.PANE_ENV, "GH_TOKEN")})

    def stop_shells(self, job: JobId) -> StoppedShells | None:
        """止めた裏の会話 job が残した裏の Bash を止める（claudex_proc.stop_shells）。会話の Bash の TMPDIR は会話の一時の置き場の中
        （role_hook.put_tmpdir）なので、そのパスの終わりを目印にする（設定のフォルダの書き方〔~・symlink〕の違いを見ない）。"""
        import cleankeep
        from ports import chat_proc
        return chat_proc.stop_shells(os.path.join(os.sep, "jobs", job, "tmp", cleankeep.TMPDIR_NAME))

    def same_process(self, pid: int | str | None) -> bool:
        """その番号の処理が、このコマンドを走らせている処理の親をたどった中に在るか（claudex_proc.in_process）。"""
        from ports import chat_proc
        return chat_proc.in_process(pid)

    def running_chat(self, pid: int | str | None) -> bool:
        """その番号の処理が今動いている Claude Code か（--desk が、窓口の席に座っている会話が動いているかを見る）。"""
        from ports import chat_proc
        return chat_proc.running(pid)

    def paused_chat(self, pid: int | str | None) -> str | None:
        """その番号の処理が一時停止なら、その端末の名前（claudex_proc.paused）。動いているか居なければ None。"""
        from ports import chat_proc
        return chat_proc.paused(pid)

    def trust(self, account: AccountPlace, source: str, clone: str, others: Iterable[config.Account] = ()) -> str:
        """元の clone をこのアカウントかほかのアカウント（others。設定の accounts）のどれかが信頼済みなら、ブランチの場所（worktree）にも
        信頼の印を付ける（claudex_trust.inherit_trust）。"""
        from ports import chat_trust
        return chat_trust.inherit_trust(chat_trust.trust_file(account.get("config_dir"), self.account_env), source, clone,
                                     [chat_trust.trust_file(o.config_dir, self.account_env) for o in others])

    def activity(self, repo: config.Repo, number: int) -> PrActivity:
        """PR の動き（ghx.pr_activity）。自分のログイン名は 1 度だけ問い合わせる。"""
        env = self.gh_env(repo)
        if not hasattr(self, "_me"):
            self._me = ghx.login(env=env)
        return ghx.pr_activity(repo.repo, number, self._me, env=env)

    def save_then(self, limits_dir: str, key: str, record: object) -> None:
        """--then の控え（THEN_FILE）の key の 1 件を record に書き替える（ほかの PR の物は残す）。今の控えが読めなければ、
        その 1 件だけの控えに書き直す（読むのは人だけで、送り直しの判断には使わない）。"""
        path = pathlib.Path(limits_dir) / THEN_FILE
        got = filex.read_dict(path) or {}
        got[key] = record
        filex.write_json(path, got, indent=1, sort_keys=True)

    def state(self, config_dir: str | None, path: str) -> TalkStatus | TalkState | None:
        """そのフォルダの中の会話の状態を Claude Code 自身に問う（claude agents --json の status。idle・busy・waiting など）。
        会話が見えない・読めなければ None。"""
        try:
            items = self.list_sessions(config_dir)
        except chat.Error:
            return None
        got = [i.get("status") or i.get("state") for i in items if filex.inside(i.get("cwd") or "", path)]
        return got[0] if len(got) == 1 else None

    def now(self) -> float:
        return time.time()

    def room(self, source: str) -> Room:
        """部署を立てる前の空きの確かめに読む値 {free, checkout}。free は元の clone とホームの在るディスクの空きの小さい方（free_bytes）。
        checkout は元の clone の HEAD の木の大きさ（gitx.tree_bytes。読めなければ None）。"""
        return {"free": self.free_bytes([source, str(pathlib.Path.home())]), "checkout": self.git.tree_bytes(source)}

    def big_tmps(self, accounts_: Iterable[config.Account], listed: Sessions) -> list[tuple[str, int]]:
        """会話の一時の置き場の [(会話の名前か短い id, バイト)]（大きい順。止まった会話の物も入り、名前が分からなければ短い id で出る）。listed は アカウントの名 → 会話の一覧。"""
        rows = {}
        import tmproom
        for a in accounts_:
            names = {s.get("id"): s.get("name") for s in listed.get(a.name, [])}
            for job, path in chat.job_tmps(a.config_dir, self.account_env):
                rows[path] = (names.get(job) or f"会話 {job}", tmproom.measure(path).get(path, 0))
        return sorted(rows.values(), key=lambda r: -r[1])

    def free_bytes(self, paths: Iterable[str]) -> int | None:
        """paths の在るディスクの空き（バイト）の一番小さい値。どれも読めなければ None。"""
        seen: dict[int, int] = {}
        import shutil
        for p in paths:
            try:
                seen.setdefault(os.stat(p).st_dev, shutil.disk_usage(p).free)
            except OSError:  # noqa: S112
                continue   # 読めない場所は比べない。どれも読めなければ None を返し、呼ぶ側は止めずに「読めない」と出す
        return min(seen.values()) if seen else None

    def spawn(self, argv: Sequence[str], cwd: str, log: str, env: Mapping[str, str]) -> None:
        """argv を打った会話から切り離して走らせ、終わりを待たない。出力はファイル log に書き足す。POSIX では外の sh がすぐ終わり、
        中の処理は init の子になる（会話の処理が止まっても一緒に止まらない。nodes/wake.py の DETACH と同じ形）。"""
        if os.name != "nt":
            subprocess.Popen(["/bin/sh", "-c", APPEND_DETACH, "sh", log, *argv], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).wait()
            return
        with open(log, "a", encoding="utf-8") as f:
            subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)

    def cwd(self) -> str:
        """このコマンドを打った場所（部署の回と --init-company が、--repo の無いときに会社を決める所）。"""
        return os.getcwd()

    def common_of(self, cwd: str) -> str | None:
        """その場所の属するリポジトリの元の clone のルート（git の共通の .git から）。git でなければ None。"""
        got = self.git.common_dir(cwd)
        return self.git.root_of(got) if got else None

    def attrs(self, path: str) -> deptattrs.Attrs:
        """部署（worktree）の git の属性 company.<名前>。"""
        return deptattrs.Attrs.of(self.git.worktree_attrs(path))

    def visited(self, path: str) -> dict[str, int]:
        """その worktree の HEAD が居たことのあるブランチ → 最後に居た時刻（git の HEAD の reflog から。gitx.visited_branches）。"""
        return self.git.visited_branches(path)
