"""会話の処理（Claude Code のプロセス）を ps で読む（ps の無い Windows では kit/winproc.py で読む）。止めた会話が残した裏の Bash を止めるのもここ（stop_shells。書く口はこれだけ）。この処理の親をたどる・番号の処理が今動いているか・一時停止か・起きた時刻・
裏で走る Bash の数。会話の一覧や会話の記録は claudex.py と claudex_talk.py。
"""

from __future__ import annotations

import dataclasses
import functools
import os
import re
import signal
import time
import typing

from kit import cmdrun

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from kit.cmdrun import Runner
    from talktypes import StoppedShells


_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


# Claude Code の Bash のツールが起動するシェルの印（コマンドの頭で、会話ごとのシェルの写しを読み込む。2026-10-17 に 2.1.301 で見た）
SNAPSHOT = "/shell-snapshots/snapshot-"


def _is_claude(command: str) -> bool:
    head = (command.split() or [""])[0]
    return os.path.basename(head) == "claude" or "/claude/versions/" in head


# Windows の実行ファイルの名前が Claude Code の物か。入れた claude.exe か、版ごとの置き場（~/.local/share/claude/versions/）の、版を名前にした物
_CLAUDE_EXE = re.compile(r"claude\.exe|\d+\.\d+\.\d+(\.exe)?", re.I)


def _by_winproc(runner: Runner) -> bool:
    """処理を winproc で読む所か（Windows で、ps の起動を差し替えられていない）。"""
    return os.name == "nt" and runner is _default_runner


def _winproc_chain(pid: int | None) -> tuple[list[int], int | None]:
    """Windows で、この処理（pid を渡せばその処理）から親をたどった番号の並びと、その中で最初の Claude Code の番号（無ければ None）。
    Git Bash は、Git Bash の処理から起動した処理の親を、起動してすぐ終わる処理にするので、Bash のツールで打ったコマンドの親の鎖は会話の処理まで
    届かない。そのときは Claude Code が子に渡す会話の処理の番号（PID_ENV）から続ける。"""
    from claudex_hook import PID_ENV
    from kit import winproc
    procs = winproc.table()
    chain = winproc.ancestors(os.getpid() if pid is None else pid, procs)
    found = next((x for x in chain if _CLAUDE_EXE.fullmatch(procs[x].name)), None)
    told = os.environ.get(PID_ENV, "")
    if found is None and pid is None and told.isdigit() and int(told) in procs and _CLAUDE_EXE.fullmatch(procs[int(told)].name):
        found = int(told)
        chain += winproc.ancestors(found, procs)
    return chain, found


def background_shells(me: int | None = None, runner: Runner = _default_runner) -> int | None:
    """このフックを起動した Claude Code の会話が、裏で走らせている Bash（run_in_background）の数。分からなければ None。
    Stop フックの入力に裏の処理の一覧（background_tasks）の無い版のための代わり（一覧が在れば running_tasks がそちらを使う）。
    ターンが終わった時に会話のプロセスの子に残っている Bash のツールのシェル（コマンドに SNAPSHOT を含む）を数える。ターンの終わりには前で走らせた Bash は
    終わっているので、残っているのは裏の物。プロセスの一覧は ps で読むので、ps の無い Windows では None。"""
    if os.name == "nt":
        return None
    p = runner(["ps", "-A", "-o", "pid=,ppid=,command="])
    if p.returncode != 0:
        return None
    procs = {}
    for line in p.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            procs[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    chain, pid = [], me or os.getpid()
    while pid in procs and pid not in chain and pid > 1:
        chain.append(pid)
        pid = procs[pid][0]
    host = next((x for x in chain if _is_claude(procs[x][1])), None)
    if host is None:
        return None
    return sum(1 for pid, (ppid, command) in procs.items() if ppid == host and SNAPSHOT in command and pid not in chain)


# 裏の Bash を止める合図と、合図の後に終わるのを待つ秒。SIGTERM を受けて自分の子を片づける処理（my_notes の tools/process_group.py は
# 10 秒待つ）が片づけ終わるまで待ってから、SIGKILL を送る。SIGKILL の無い Windows では ps も無いので、ここまで来ない
STOP_SIGNALS = ((signal.SIGTERM, 12), (getattr(signal, "SIGKILL", signal.SIGTERM), 3))
STOP_LOOK = 0.2   # 終わったかを見直す間の秒


def _processes(runner: Runner) -> dict[int, tuple[int, int, str]] | None:
    """動いている処理の {番号: (親の番号, 処理の組の番号, コマンド)}。終わって親に拾われていない処理（状態 Z）は除く。ps を読めなければ None。"""
    try:
        p = runner(["ps", "-A", "-o", "pid=,ppid=,pgid=,stat=,command="])
    except OSError:
        return None
    if p.returncode != 0:
        return None
    rows = [line.split(None, 4) for line in p.stdout.splitlines()]
    return {int(r[0]): (int(r[1]), int(r[2]), r[4]) for r in rows
            if len(r) == 5 and all(x.isdigit() for x in r[:3]) and not r[3].startswith("Z")}


def _shell_of(command: str, mark: str) -> bool:
    """Bash のツールのシェルで、会話の TMPDIR が mark で終わるか。初めの export だけを見る（コマンドの字に、ほかの会話の置き場が出てもよい）。"""
    got = re.search(r"export TMPDIR=('[^']*'|[^\s;&]*)", command) if SNAPSHOT in command else None
    return got is not None and got.group(1).strip("'").endswith(mark)


def _shell_groups(procs: Mapping[int, tuple[int, int, str]], mark: str, mine: set[int]) -> dict[int, set[int]]:
    """mark の会話のシェルごとの {シェルの番号: そのシェルと子孫の処理の組}。自分の組を作るコマンド（setsid など）が在るので、親子を
    たどれるうちに集める。mine（この処理とその親）の居る組は入れない。"""
    spared = {procs[pid][1] for pid in mine if pid in procs}
    out = {}
    for root, (_, group, command) in procs.items():
        if root != group or root in mine or not _shell_of(command, mark):
            continue
        family, more = {root}, {root}
        while more:
            more = {pid for pid, (parent, _, _) in procs.items() if parent in more} - family
            family |= more
        out[root] = {procs[pid][1] for pid in family} - spared
    return out


def _send(group: int, sig: int) -> None:
    os.killpg(group, sig)


@dataclasses.dataclass(frozen=True)
class Hands:
    """処理を止めるときに外へ伸ばす手。runner は ps を読む起動、kill(組の番号, 合図) は合図を送る、sleep(秒) は終わったかを見直すまで待つ。
    合図を送っては ps で読み戻すので、3 つは同じ処理の一覧を相手にする。"""
    runner: Runner = _default_runner
    kill: Callable[[int, int], object] = _send
    sleep: Callable[[float], object] = time.sleep


def _wait_groups(left: set[int], seconds: float, hands: Hands) -> set[int]:
    """処理の組の番号の集合 left が消えるのを seconds 秒まで見て待ち、残った組を返す。ps を読めない回は前のままと見る。"""
    for _ in range(round(seconds / STOP_LOOK)):
        if not left:
            break
        procs = _processes(hands.runner)
        left = left if procs is None else left & {group for _, group, _ in procs.values()}
        if left:
            hands.sleep(STOP_LOOK)
    return left


def stop_shells(mark: str, hands: Hands = Hands(), me: int | None = None, posix: bool = os.name != "nt") -> StoppedShells | None:
    """止めた会話が残した Bash のツールのシェルを、子孫の処理の組ごと止める。{"stopped": 子孫まで止まったシェルの数, "left": 止まらなかった組の番号の
    並び}。ps を読めない所（Windows など）では、残っているかも分からないので None。

    裏の会話の裏のシェルは、会話の処理を止めても残る。Claude Code が、会話の次の処理へ引き継ぐために残す（2.1.196 から。
    https://code.claude.com/docs/en/agent-view の「The supervisor process」の "the background shell commands and background subagents
    Claude started in it carry over to its next process"）。mark は、その会話の Bash に足してある TMPDIR のパスの終わり
    （role_hook.put_tmpdir）。親の番号でなく字で探すのは、残ったシェルの親は init に替わり、会話の処理が前に 1 度入れ替わっていれば
    止める前からそうだから。親が先に終わって init の子になっていた孫の、別の組は見つけられない。この処理を起動したシェルは止めない。"""
    procs = _processes(hands.runner) if posix else None
    if procs is None:
        return None
    shells = _shell_groups(procs, mark, set(ancestors(hands.runner, me)))
    left = set().union(*shells.values())
    for sig, seconds in STOP_SIGNALS:
        for group in left:
            try:
                hands.kill(group, sig)
            except OSError:  # noqa: S110 もう終わった組か、送れない組。残ったかは下で読み戻す
                pass
        left = _wait_groups(left, seconds, hands)
    return {"stopped": sum(not groups & left for groups in shells.values()), "left": sorted(left)}


def ancestors(runner: Runner = _default_runner, pid: int | None = None) -> list[int]:
    """この処理（pid を渡せばその処理）から親をたどった pid の並び（自分を含む）。ps が通らなければ空。"""
    if _by_winproc(runner):
        return _winproc_chain(pid)[0]
    try:
        p = runner(["ps", "-A", "-o", "pid=,ppid="])
    except OSError:
        return []
    parent = {}
    for line in (p.stdout or "").splitlines() if p.returncode == 0 else []:
        cols = line.split()
        if len(cols) == 2 and cols[0].isdigit() and cols[1].isdigit():
            parent[int(cols[0])] = int(cols[1])
    chain: list[int] = []
    cur = os.getpid() if pid is None else pid
    while cur and cur not in chain:
        chain.append(cur)
        cur = parent.get(cur, 0)
    return chain


def running(pid: int | str | None, runner: Runner = _default_runner) -> bool:
    """その番号の処理が今動いている Claude Code か（ps -p でコマンドを、Windows では実行ファイルの名前を読む。番号が使い回されたほかの
    処理は数えない）。ps が通らなければ分からないので False。"""
    if not str(pid or "").isdigit():
        return False
    if _by_winproc(runner):
        from kit import winproc
        got = winproc.table().get(int(str(pid)))
        return got is not None and _CLAUDE_EXE.fullmatch(got.name) is not None
    try:
        p = runner(["ps", "-p", str(pid), "-o", "command="])
    except OSError:
        return False
    return p.returncode == 0 and _is_claude((p.stdout or "").strip())


def paused(pid: int | str | None, runner: Runner = _default_runner) -> str | None:
    """その番号の処理が一時停止（ps の状態 T。端末の Ctrl+Z などで止まった物）なら、その処理の端末の名前（ps の tty。macOS の s023 は
    ttys023 と書く。端末の無い処理は "-"）。動いているか、もう居ないか、分からなければ None。止まった Claude Code は /exit を受けない
    ので、--desk が終え方（fg で戻して /exit）を添えるのに使う（タスク番号 d46e09。ps の状態の字は https://man7.org/linux/man-pages/man1/ps.1.html の
    PROCESS STATE CODES）。"""
    if not str(pid or "").isdigit():
        return None
    try:
        p = runner(["ps", "-p", str(pid), "-o", "stat=,tty="])
    except OSError:
        return None
    stat, _, tty = (p.stdout or "").strip().partition(" ") if p.returncode == 0 else ("", "", "")
    if not stat.startswith("T"):
        return None
    tty = tty.strip()
    return ("tty" + tty if re.fullmatch(r"s\d+", tty) else tty) if tty and tty not in ("?", "??") else "-"


def elapsed(text: str) -> int | None:
    """ps の etime（[[日-]時:]分:秒）を秒に。読めなければ None。"""
    days, _, rest = text.strip().rpartition("-")
    try:
        nums = [int(x) for x in rest.split(":")]
        return (int(days) if days else 0) * 86400 + sum(n * 60 ** i for i, n in enumerate(reversed(nums)))
    except ValueError:
        return None


def start_times(runner: Runner = _default_runner, now: float | None = None) -> dict[int, float]:
    """動いている処理の {番号: 起きた時刻〔秒〕}（ps の etime から。host と同じ読み方）。ps が通らなければ空。Windows では、権限が
    無くて読めない処理（システムの物など）は入らない。"""
    if _by_winproc(runner):
        from kit import winproc
        return {x: born for x in winproc.table() if (born := winproc.started(x)) is not None}
    try:
        p = runner(["ps", "-A", "-o", "pid=,etime="])
    except OSError:
        return {}
    if p.returncode != 0:
        return {}
    now = time.time() if now is None else now
    out = {}
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit():
            secs = elapsed(parts[1])
            if secs is not None:
                out[int(parts[0])] = now - secs
    return out


def _aged_processes(text: str) -> dict[int, tuple[int, str, str]]:
    """ps の出力（pid・ppid・etime・command）を {処理の番号: (親の番号, 起きてからの時間, コマンド)} にする。"""
    procs = {}
    for line in text.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            procs[int(parts[0])] = (int(parts[1]), parts[2], parts[3] if len(parts) > 3 else "")
    return procs


def _claude_above(procs: Mapping[int, tuple[int, str, str]], pid: int) -> int | None:
    """pid から親をたどって、最初の Claude Code の処理の番号。無ければ None。"""
    chain = []
    while pid in procs and pid not in chain and pid > 1:
        chain.append(pid)
        pid = procs[pid][0]
    return next((x for x in chain if _is_claude(procs[x][2])), None)


def host(runner: Runner = _default_runner, me: int | None = None, now: float | None = None) -> tuple[int | None, float | None]:
    """このフックを起動した Claude Code の会話の (処理の番号, 起きた時刻〔秒〕)。分からなければ (None, None)。
    起きた時刻は ps の etime（起きてからの時間）から出す（ps の lstart は言語の設定で字が替わるので読まない）。"""
    if _by_winproc(runner):
        from kit import winproc
        above = _winproc_chain(me)[1]
        return above, (None if above is None else winproc.started(above))
    try:
        p = runner(["ps", "-A", "-o", "pid=,ppid=,etime=,command="])
    except OSError:
        return None, None
    if p.returncode != 0:
        return None, None
    now = time.time() if now is None else now
    procs = _aged_processes(p.stdout)
    found = _claude_above(procs, me or os.getpid())
    if found is None:
        return None, None
    secs = elapsed(procs[found][1])
    return found, (None if secs is None else now - secs)


@functools.cache
def _host_at_first() -> tuple[int | None, float | None]:
    """初めに呼ばれた時の host。会話の処理が終わった後は親をたどれないので、居る間に覚える。"""
    return host()


def hook_parent() -> int:
    """このフックを起動した会話の処理の番号（待ち受けの印の owner）。会話の処理（Claude Code）が終われば、初めに返した番号と違う値になる
    （待ち受けが、渡す先の会話が居なくなったと見分ける）。POSIX は os.getppid()（親が終われば OS が親を替える）。Windows の os.getppid() は、
    フックと会話の処理の間に挟まる、フックと一緒に終わる Git Bash のシェルの番号で、親が終わっても替わらない。そこで親をたどって見つけた会話の
    処理の番号を返し、その処理がもう居なければ 0 を返す。会話の処理を初めから見つけられないときは、Claude Code が渡した番号（PID_ENV）の処理が
    もう居なければ 0、ほかはこの処理自身の番号（待ち受けが動いている間は、会話が生きていると見る）。"""
    if os.name != "nt":
        return os.getppid()
    from claudex_hook import PID_ENV
    from kit import procx, winproc
    talk, born = _host_at_first()
    if talk is None:
        told = os.environ.get(PID_ENV, "")
        return 0 if told.isdigit() and not procx.alive(int(told)) else os.getpid()
    return talk if procx.alive(talk) and winproc.started(talk) == born else 0


def in_process(pid: int | str | None, chain: Callable[[], Iterable[int]] = ancestors, parent: Callable[[], int] = os.getppid) -> bool:
    """pid（字でもよい）が、この処理の親をたどった中に在るか。--desk が書いた会話の処理の番号を、フックが同じ会話の処理か見分けるのに
    使う（フックは会話の処理〔Claude Code〕の子で走る）。ps が通らない所では親の 1 つだけを見る。"""
    return bool(pid) and str(pid) in {str(p) for p in [parent(), *chain()]}
