"""herdr への口。dispatch で herdr を呼ぶのはこの 1 か所だけ（設計書のセクション 4）。呼ぶ道と答えの包みは herdr_call.py、herdr が返さない
処理の argv を読むのは herdr_argv.py に分けてある（どちらもこのファイルだけが使う）。

herdr は版が 0.x で互換を約束していない。herdr の文書は、ローカルの版の API を `herdr api schema` で確かめるよう求めている。
出力の形が変わって壊れたら、直すのはこの 3 本だけになる。出力の形は 2026-10-14 と 2026-10-15 に herdr 0.9.3 の実物で読んだ。

作業場の場所（元の clone の git worktree）も、作る・並べる・開く・消すをここに寄せる（worktrees・create_worktree・open_worktree・
remove_worktree）。ノードは「ブランチの場所」の言葉だけで書き、herdr の worktree の口の形を知らない。

書く関数は run・prompt・send_keys・rename_pane・rename_workspace・report_pane_metadata・report_workspace_metadata・move_workspace・create_worktree・open_worktree・remove_worktree・close_workspace・
report_activity で、
呼んでよいノードはチェック（tests/fences.py の D4 の表 WRITES）が構文木で見る。

読む口が返す値は、herdr の JSON をそのまま渡さず、ここで works-dispatch の形に組み直す（口の外は herdr の JSON の形を知らない）。
herdr がフィールドの名前や入れ子を変えても、直すのはこのファイルの中だけ（組み直す _pane・agent・front_processes・workspaces・
_place・_opened と、herdr の答えのフィールドを中で読む wait_ready・prompt・shell_in_front・foreground・workspace_labels・remove_worktree）。
形（鍵の名前は、--tree --json が部署のペインを出す名前〔nodes/tree.py の build が組む pane_id・label・agent・agent_status・
agent_session〕にそろえた。herdr の名前と同じ字の鍵も、herdr から読んだ値をここで 1 つずつ入れた物で、herdr の JSON の素通しではない）:
- ペイン（panes）: pane_id・workspace_id・cwd・label・agent（ペインで動く会話のツールの名前。会話の口の AGENT と比べる。無ければ
  None）・agent_status（会話の状態。idle・working・blocked・done・unknown）・agent_session（ペインに居る会話の id の字。無ければ None）
- 会話の情報（agent）: agent・agent_status（ペインと同じ意味）
- 前のプロセス（front_processes）: pid・argv
- 作業場（workspaces）・ブランチの場所（worktrees）・開いた場所（create_worktree・open_worktree）・消した場所（remove_worktree）は、各関数の説明
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import time
import typing

import herdr_argv
import herdr_call
from herdr_call import HerdrError
from kit import cmdrun

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from kit.cmdrun import Runner
    from porttypes import AgentStatus, Opened, Pane, PaneAgent, Place, Proc, PromptEnd, RemovedPlace, Workspace
    from herdrtypes import (AgentAnswer, OpenedAnswer, PaneList, ProcessAnswer, ProcessInfo, RawPane, RawProcess, RawWorkspace, RawWorktree,
                            RemovedAnswer, WorkspaceList, WorktreeList)

    ReadArgv = Callable[[int | str | None], list[str]]   # 処理の番号から起動の argv を読む口

STALLED = "agent_prompt_stalled"


NAME = "herdr"   # 使う人に見せる文で、この口の向こうのツールを呼ぶ名前（口の外の文はこれを差し込み、ツールの名前を書かない）
PANE_ENV = "HERDR_PANE_ID"   # ペインの中の処理に渡る、そのペインの id（裏の会話では別のペインを指すことがある）
Error = HerdrError   # 口の外が受ける名前（ports.term.Error）
_Path = typing.TypeVar("_Path", str, "str | None")   # _norm が受けた物と返す物は、どちらも在るか、どちらも無い


_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


def _pane(p: RawPane) -> Pane:
    """herdr のペインの 1 件を、口の形のペイン（冒頭の「形」）にする。herdr は会話の id を {value: …} の入れ子で持つので、
    字だけを取り出す。"""
    session = p.get("agent_session")
    return {"pane_id": p.get("pane_id"), "workspace_id": p.get("workspace_id"), "cwd": p.get("cwd"), "label": p.get("label"),
            "agent": p.get("agent"), "agent_status": p.get("agent_status"),
            "agent_session": session.get("value") if isinstance(session, dict) else None}


def panes(runner: Runner = _default_runner) -> list[Pane]:
    """ペインの並び（口の形のペイン）。読む口。"""
    got: PaneList = herdr_call.call(["herdr", "pane", "list"], runner)
    return [_pane(p) for p in got.get("panes", [])]


def workspace_labels(runner: Runner = _default_runner) -> dict[str, str | None]:
    return {w["workspace_id"]: w.get("label") for w in _workspace_list(runner)}


def _workspace_list(runner: Runner) -> list[RawWorkspace]:
    """herdr workspace list の並び。"""
    got: WorkspaceList = herdr_call.call(["herdr", "workspace", "list"], runner)
    return got.get("workspaces", [])


def workspaces(runner: Runner = _default_runner) -> list[Workspace]:
    """作業場の並び（herdr の並びの順）。1 件は {workspace_id, label, repo_root, path, linked, tokens}。repo_root は herdr がその作業場に
    持つリポジトリの元の clone のルート（linked worktree の作業場でも元の clone）で、herdr が git の印を持たない作業場（git worktree から
    でなく開いたもの）は None。path はその作業場の worktree の場所、linked は元の clone でない worktree（部署の作業場）か。
    tokens は作業場の印（workspace report-metadata で付けた物。出どころを混ぜた 名前 → 値）。
    形は 2026-10-16 に herdr 0.9.3 で読んだ（workspace list の worktree フィールドの repo_root。tokens は 2026-10-17 に同じ版で見た）。"""
    return [_workspace(w) for w in _workspace_list(runner)]


def _workspace(w: RawWorkspace) -> Workspace:
    """herdr の作業場の 1 件を、口の形の作業場にする。worktree と tokens は無い作業場が在る（null のことも在る）。"""
    wt = w.get("worktree") or {}
    return {"workspace_id": w["workspace_id"], "label": w.get("label"), "repo_root": _norm(wt.get("repo_root")),
            "path": _norm(wt.get("checkout_path")), "linked": bool(wt.get("is_linked_worktree")), "tokens": w.get("tokens") or {}}


def agent(target: str, runner: Runner = _default_runner) -> PaneAgent:
    """1 つのペインの会話の情報（口の形の {agent, agent_status}）。読む口。"""
    answer: AgentAnswer = herdr_call.call(["herdr", "agent", "get", target], runner)
    got = answer.get("agent") or {}
    return {"agent": got.get("agent"), "agent_status": got.get("agent_status")}


def methods(runner: Runner = _default_runner) -> set[str]:
    """ローカルの herdr の API のメソッドの名の集合（始める前の確かめに使う）。"""
    p = runner(["herdr", "api", "schema", "--json"])
    if p.returncode != 0:
        raise HerdrError(["herdr", "api", "schema"], (p.stderr or p.stdout).strip()[:300])
    return set(_method_names(json.loads(p.stdout)))


def _method_names(x: object) -> Iterator[str]:
    """API の schema の x の中に在る method の定数の名を順に返す。"""
    if isinstance(x, dict):
        m = x.get("method")
        if isinstance(m, dict) and isinstance(m.get("const"), str):
            yield m["const"]
        x = list(x.values())
    if isinstance(x, list):
        for v in x:
            yield from _method_names(v)


def claude_integration(config_dir: str, env: Mapping[str, str], runner: Runner = _default_runner) -> str:
    """その設定のフォルダの Claude Code に、herdr の連携のフックが入っているか（`herdr integration status` の claude の行の状態）。

    herdr は CLAUDE_CONFIG_DIR に従って <フォルダ>/hooks/herdr-agent-state.sh を見る。返すのは "current (v10)" や "not installed" の字。
    """
    argv = ["herdr", "integration", "status"]
    p = runner(argv, env={**env, "CLAUDE_CONFIG_DIR": config_dir})
    if p.returncode != 0:
        raise HerdrError(argv, (p.stderr or p.stdout).strip()[:300])
    for line in p.stdout.splitlines():
        if line.startswith("claude:"):
            return line[len("claude:"):].split(" (/")[0].strip()
    raise HerdrError(argv, f"claude の行が無い: {p.stdout[:200]!r}")


def _spawn(argv: Sequence[str]) -> None:
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def report_activity(pane: PaneId, text: str, ttl_ms: int, spawn: Callable[[Sequence[str]], object] = _spawn) -> None:
    """ペインのサイドバーの印 $act に text を送る。終わりを待たずに手放す（フックから呼ぶので、ツールの呼び出しを待たせない）。"""
    spawn(["herdr", "pane", "report-metadata", pane, "--source", "claude-activity",
           "--ttl-ms", str(ttl_ms), "--token", f"act={text}"])


def run(pane: PaneId, command: str, runner: Runner = _default_runner) -> None:
    """ペインのシェルにコマンドを打ち込み、Enter まで送る。書く口その 1。"""
    herdr_call.call(["herdr", "pane", "run", pane, command], runner, quiet_ok=True)


def rename_pane(pane: PaneId, label: str, runner: Runner = _default_runner) -> None:
    """ペインに名前（label）を付ける。書く口。名前は 1 つの argv で渡す（herdr は残りの引数を空白でつなぐが、1 つなら字のまま）。"""
    herdr_call.call(["herdr", "pane", "rename", pane, label], runner)


def rename_workspace(workspace: str, label: str, runner: Runner = _default_runner) -> None:
    """作業場に名前（label）を付ける。書く口。herdr のサイドバーの 1 行目は、ペインの名前でなくこの名前（2026-10-16 に 0.9.3 で見た）。"""
    herdr_call.call(["herdr", "workspace", "rename", workspace, label], runner)


@dataclasses.dataclass(frozen=True)
class PaneFace:
    """ペインの見せ方。表示名 display_agent・題名 title（None なら消す）と、付ける札 tokens（名前 → 値）・消す札 clear_tokens。
    1 回の report-metadata で、出どころ 1 つの分をまるごと置き換える。"""
    display_agent: str | None
    title: str | None
    tokens: Mapping[str, str]
    clear_tokens: Sequence[str] = ()


def report_pane_metadata(pane: PaneId, source: str, face: PaneFace, runner: Runner = _default_runner) -> None:
    """ペインの見せ方 face（PaneFace。--display-agent・--title・--token 名=値）を、出どころ source の分として付ける。書く口。
    herdr は出どころごとに値を持ち、同じ出どころで打ち直すと置き換わる。値が None の表示名・題名と、clear_tokens の札は消す
    （正本から消えた物を表示に残さない。何度打っても同じ結果）。成功しても何も出さない（2026-10-16 に herdr 0.9.3 で見た。
    --token と --clear-token、--clear-display-agent・--clear-title は 1 回の呼び出しに混ぜられた）。"""
    argv = ["herdr", "pane", "report-metadata", pane, "--source", source]
    argv += ["--display-agent", face.display_agent] if face.display_agent else ["--clear-display-agent"]
    argv += ["--title", face.title] if face.title else ["--clear-title"]
    _report(argv, face.tokens, face.clear_tokens, runner)


def _report(argv: list[str], tokens: Mapping[str, str], clear_tokens: Iterable[str], runner: Runner) -> None:
    """report-metadata の頭（argv）に、付ける札（--token 名=値。名前の順）と消す札（--clear-token）を足して打つ。"""
    argv = argv + [x for name, value in sorted(tokens.items()) for x in ("--token", f"{name}={value}")]
    argv += [x for name in clear_tokens for x in ("--clear-token", name)]
    herdr_call.call(argv, runner, quiet_ok=True)


def report_workspace_metadata(workspace: str, source: str, tokens: Mapping[str, str], clear_tokens: Iterable[str] = (), runner: Runner = _default_runner) -> None:
    """作業場の印（--token 名=値。サイドバーの作業場の行に $名前 で出す）を、出どころ source の分として付ける。書く口。
    同じ出どころで打ち直すと置き換わり、clear_tokens の印は消す（2026-10-17 に herdr 0.9.3 で、--clear-token が同じ出どころの
    印を消すのを見た）。"""
    argv = ["herdr", "workspace", "report-metadata", workspace, "--source", source]
    _report(argv, tokens, clear_tokens, runner)


def read(pane: PaneId, lines: int, runner: Runner = _default_runner, ansi: bool = False) -> str:
    """ペインの画面の終わりの lines 行（読むだけ。起動できなかった訳を報告に添えるのに使う）。JSON でなく画面の字のまま返る
    （2026-10-16 に herdr 0.9.3 で見た）。ansi なら色と薄字の制御の字（SGR）を付けたまま返す（claudex.typed が薄字を見分ける）。"""
    argv = ["herdr", "pane", "read", pane, "--lines", str(lines)] + (["--ansi"] if ansi else [])
    p = runner(argv)
    if p.returncode != 0:
        raise herdr_call.failed(argv, p)
    return p.stdout


def _argv(proc: RawProcess, read_argv: ReadArgv) -> list[str]:
    """herdr の foreground_processes の 1 件の argv。argv も cmdline も無ければ（herdr 0.9.5 の WSL）、pid から read_argv で読む。"""
    if proc.get("argv"):
        return list(proc["argv"])
    if proc.get("cmdline"):
        return proc["cmdline"].split()
    return read_argv(proc.get("pid"))


def _process_info(pane: PaneId, runner: Runner) -> ProcessInfo:
    """herdr pane process-info の process_info（無ければ {}）。"""
    got: ProcessAnswer = herdr_call.call(["herdr", "pane", "process-info", "--pane", pane], runner)
    return got.get("process_info", {})


def foreground(pane: PaneId, runner: Runner = _default_runner, read_argv: ReadArgv | None = None) -> list[str]:
    """ペインの前で動いているプロセスの起動したコマンドの並び（herdr pane process-info の foreground_processes の cmdline。herdr が
    返さなければ herdr_argv.proc_argv で読む）。読む口。"""
    info = _process_info(pane, runner)
    return [p.get("cmdline") or " ".join(_argv(p, read_argv or herdr_argv.proc_argv)) for p in info.get("foreground_processes") or []]


def front_processes(pane: PaneId, runner: Runner = _default_runner, read_argv: ReadArgv | None = None) -> list[Proc]:
    """ペインの前で動いているプロセスの並び（herdr pane process-info の foreground_processes を、口の形の {pid, argv} に。argv を
    herdr が返さなければ herdr_argv.proc_argv で読む）。読む口。"""
    info = _process_info(pane, runner)
    return [{"pid": p.get("pid"), "argv": _argv(p, read_argv or herdr_argv.proc_argv)} for p in info.get("foreground_processes") or []]


def send_keys(pane: PaneId, *keys: str, runner: Runner = _default_runner) -> None:
    """ペインにキーを送る（herdr pane send-keys。例 ctrl+c・enter）。書く口。"""
    herdr_call.call(["herdr", "pane", "send-keys", pane, *keys], runner, quiet_ok=True)


def shell_in_front(pane: PaneId, runner: Runner = _default_runner) -> bool:
    """ペインの前にシェルだけが居るか（起動したコマンドがまだ始まっていない・もう終わった）。"""
    info = _process_info(pane, runner)
    return info.get("foreground_process_group_id") == info.get("shell_pid")


# 会話が始まったと見る状態（wait_ready の until）。最初の文を付けて起動した会話と、戻した会話は、入力を待たずに動き出す
STARTED: tuple[AgentStatus, ...] = ("working", "idle", "done", "blocked")


def wait_ready(pane: PaneId, runner: Runner = _default_runner, pause: Callable[[], object] = lambda: time.sleep(0.5), until: Iterable[AgentStatus] = ()) -> AgentStatus:
    """起動した直後に、会話が見つかって入力を待つか、確認の画面（フォルダの信頼・ログインなど）で止まるまで待ち、状態を返す。
    until を渡すと、その状態のどれかを見た所で返す（herdr agent wait --until）。会話が始まったかだけを見る呼び手は STARTED を渡す。渡さないと、
    動き出した会話のターンと裏の処理が終わるまで返らない（2026-12-23 に、--move が窓口を起動した後、新しい会話の手が空くまで 29 分待った）。

    agent wait に --until を付けないと、idle・done・blocked のどれでも返る（herdr agent wait --help）。idle だけを待つと、
    確認の画面で止まった会話を永久に待ち、後ろの PR の起動まで止まる。

    herdr の agent wait は、まだ会話を見つけていないペインでは待たずに agent_not_found を返す（2026-10-14 に herdr 0.9.3 で見た）。
    そのときはペインの前のプロセスを見て、起動するコマンドが動いている間か、まだ始まっていない間は待ち直す。
    一度動いた後にシェルだけに戻ったら、会話が始まらなかったとして止める。期限は足さない。
    """
    started = False
    while True:
        try:
            got: AgentAnswer = herdr_call.call(["herdr", "agent", "wait", pane, *(x for s in until for x in ("--until", s))], runner)
            return got.get("agent", {}).get("agent_status", "idle")
        except HerdrError as e:
            if e.detail != "agent_not_found":
                raise
        if shell_in_front(pane, runner):
            if started:
                raise HerdrError(["herdr", "agent", "wait", pane], "起動するコマンドが終わり、会話が始まらなかった")
        else:
            started = True
        pause()


def prompt(target: str, text: str, wait: bool, runner: Runner = _default_runner, until: Iterable[AgentStatus] = ()) -> PromptEnd:
    """会話にプロンプトを送る。書く口その 2。文は argv の 1 つでそのまま渡し、シェルを通さない。

    wait が真なら、送った後に動き出したのを見てから止まるまで待ち、その状態（idle・done・blocked）を返す。
    until を渡すと、止まるまでではなく、その状態のどれかを見た所で返す（herdr agent prompt --until。例: 動き出したのだけを待つ
    ("working", "blocked")）。herdr の組み込みの見張りが返す agent_prompt_stalled は、誤りではなく "stalled" の状態として返す。
    wait が偽なら "sent"。
    """
    argv = ["herdr", "agent", "prompt", target, text] + (["--wait"] if wait else []) + \
        [x for s in (until if wait else ()) for x in ("--until", s)]
    try:
        result: AgentAnswer = herdr_call.call(argv, runner)
    except HerdrError as e:
        if e.detail == STALLED:
            return "stalled"
        raise
    if not wait:
        return "sent"
    return result.get("agent", {}).get("agent_status", "idle")


def _norm(path: _Path) -> _Path:
    """herdr から受け取ったパスを、ここで 1 回だけ os.path.normpath にそろえる。中ではそろえた形だけを使う。
    herdr が返すのは git の worktree list と同じ `/` 区切りで、Windows では os.path.join で作るパス（`\\` 区切り）と字が
    食い違い、同じ場所を別物とみなしていた（2026-10-15 の CI の windows の組）。比べる所は realpath を使うので、それとも矛盾しない。"""
    return os.path.normpath(path) if path else path


def _place(worktree: RawWorktree) -> Place:
    """herdr の worktree の 1 件を、場所の言葉（path・branch・linked・workspace・prunable）にする。"""
    return {"path": _norm(worktree.get("path")), "branch": None if worktree.get("is_detached") else worktree.get("branch"),
            "linked": bool(worktree.get("is_linked_worktree")), "workspace": worktree.get("open_workspace_id"),
            "prunable": bool(worktree.get("is_prunable"))}


def worktrees(source: str, runner: Runner = _default_runner) -> list[Place]:
    """元の clone（source）の worktree を全部（元の clone 自身も linked=False で入る）。読むだけで、作業場は開かない
    （2026-10-15 に herdr 0.9.3 で、herdr で開いていないリポジトリに打っても作業場が増えないことを見た）。"""
    got: WorktreeList = herdr_call.call(["herdr", "worktree", "list", "--cwd", source], runner)
    return [_place(w) for w in got.get("worktrees", [])]


def _opened(result: OpenedAnswer) -> Opened:
    """worktree create・open の結果から {path, branch, workspace_id, pane_id}。"""
    wt, workspace, pane = result.get("worktree"), result.get("workspace"), result.get("root_pane")
    if not wt or not wt.get("path"):
        raise HerdrError(["herdr", "worktree"], f"答えに worktree の path が無い: {result!r}"[:300])
    return {"path": _norm(wt["path"]), "branch": wt.get("branch"),
            "workspace_id": (workspace.get("workspace_id") if workspace else None) or wt.get("open_workspace_id"),
            "pane_id": pane.get("pane_id") if pane else None}


def create_worktree(source: str, branch: str, base: str, label: str, runner: Runner = _default_runner) -> Opened:
    """元の clone からブランチの worktree を作り、herdr の作業場を開く（前に出さない）。書く口。

    置き場は herdr の既定（設定の worktrees.directory の下の <リポジトリ>/<ブランチの slug>）に任せる。ローカルに同じ名前のブランチが有ればそれを開き、
    無ければ base から作る。元の clone が herdr で開いていなければ、herdr はその作業場も開く（2026-10-15 に 0.9.3 で見た）。
    --trust-repository は付けない。自分の持ち物のリポジトリでは要らなかった（2026-10-15 に 0.9.3 で見た）。herdr の文書は、
    持ち主が確かめたリポジトリにだけ付けるよう求めている。"""
    return _opened(herdr_call.call(["herdr", "worktree", "create", "--cwd", source, "--branch", branch, "--base", base,
                          "--label", label, "--no-focus"], runner))


def open_worktree(source: str, path: str, label: str, runner: Runner = _default_runner) -> Opened:
    """在る worktree の herdr の作業場を開く（もう開いていれば、その作業場を返す）。書く口。
    --path だけでは worktree_not_found になり、元の clone を --cwd で渡すと通った（2026-10-15 に 0.9.3 で見た）。"""
    return _opened(herdr_call.call(["herdr", "worktree", "open", "--cwd", source, "--path", path, "--label", label, "--no-focus"],
                         runner))


def remove_worktree(source: str, path: str, label: str, runner: Runner = _default_runner) -> RemovedPlace:
    """worktree の checkout を消し、その作業場も閉じる。書く口。herdr の remove は作業場の ID で指すので、開いていなければ開いてから消す。
    --force は付けない。未コミットの変更か git に足していないファイルが有れば、herdr は dirty_worktree_requires_force で断る
    （2026-10-15 に 0.9.3 で見た）。ローカルのブランチは消さない（herdr も残す）。{path, workspace_id} を返す。"""
    ws = _opened(herdr_call.call(["herdr", "worktree", "open", "--cwd", source, "--path", path, "--label", label, "--no-focus"],
                       runner))["workspace_id"]
    argv = ["herdr", "worktree", "remove", "--workspace", ws or ""]
    got: RemovedAnswer = herdr_call.call(argv, runner)
    return {"path": _norm(got.get("path")), "workspace_id": got.get("workspace_id")}


def move_workspace(workspace_id: str, insert_index: int, request: Callable[[str, Mapping[str, typing.Any]], object] = herdr_call.request) -> None:
    """作業場を、herdr の並びの insert_index の位置へ動かす（workspace.move）。insert_index は動かす前の並びで数え、その位置に
    今いる作業場の前に入る（自分の位置か、その次を渡すと動かない。2026-10-17 に herdr 0.9.3 で確かめた）。"""
    request("workspace.move", {"workspace_id": workspace_id, "insert_index": insert_index})


def close_workspace(workspace_id: str, runner: Runner = _default_runner) -> None:
    """herdr の作業場を閉じる。書く口。"""
    herdr_call.call(["herdr", "workspace", "close", workspace_id], runner, quiet_ok=True)
