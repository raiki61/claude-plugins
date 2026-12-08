"""会話の処理（Claude Code のプロセス）を ps で読む。この処理の親をたどる・番号の処理が今動いているか・一時停止か・起きた時刻・
裏で走る Bash の数。ps を読むだけで、何も書かない。会話の一覧や会話の記録は claudex.py と claudex_talk.py。
"""

import os
import re
import time

import cmdrun



_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


# Claude Code の Bash のツールが起動するシェルの印（コマンドの頭で、会話ごとのシェルの写しを読み込む。2026-10-17 に 2.1.301 で見た）
SNAPSHOT = "/shell-snapshots/snapshot-"


def _is_claude(command):
    head = (command.split() or [""])[0]
    return os.path.basename(head) == "claude" or "/claude/versions/" in head


def background_shells(me=None, runner=_default_runner):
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


def ancestors(runner=_default_runner, pid=None):
    """この処理（pid を渡せばその処理）から親をたどった pid の並び（自分を含む）。ps が通らなければ空。"""
    try:
        p = runner(["ps", "-A", "-o", "pid=,ppid="])
    except OSError:
        return []
    parent = {}
    for line in (p.stdout or "").splitlines() if p.returncode == 0 else []:
        cols = line.split()
        if len(cols) == 2 and cols[0].isdigit() and cols[1].isdigit():
            parent[int(cols[0])] = int(cols[1])
    chain, cur = [], os.getpid() if pid is None else pid
    while cur and cur not in chain:
        chain.append(cur)
        cur = parent.get(cur)
    return chain


def running(pid, runner=_default_runner):
    """その番号の処理が今動いている Claude Code か（ps -p でコマンドを読む。番号が使い回されたほかの処理は数えない）。ps が通らない所
    （Windows）では分からないので False。"""
    if not str(pid or "").isdigit():
        return False
    try:
        p = runner(["ps", "-p", str(pid), "-o", "command="])
    except OSError:
        return False
    return p.returncode == 0 and _is_claude((p.stdout or "").strip())


def paused(pid, runner=_default_runner):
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


def elapsed(text):
    """ps の etime（[[日-]時:]分:秒）を秒に。読めなければ None。"""
    days, _, rest = text.strip().rpartition("-")
    try:
        nums = [int(x) for x in rest.split(":")]
        return (int(days) if days else 0) * 86400 + sum(n * 60 ** i for i, n in enumerate(reversed(nums)))
    except ValueError:
        return None


def start_times(runner=_default_runner, now=None):
    """動いている処理の {番号: 起きた時刻〔秒〕}（ps の etime から。host と同じ読み方）。ps の無い Windows や、ps が通らなければ空。"""
    if os.name == "nt":
        return {}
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
            elapsed = elapsed(parts[1])
            if elapsed is not None:
                out[int(parts[0])] = now - elapsed
    return out


def host(runner=_default_runner, me=None, now=None):
    """このフックを起動した Claude Code の会話の (処理の番号, 起きた時刻〔秒〕)。分からなければ (None, None)。
    起きた時刻は ps の etime（起きてからの時間）から出す（ps の lstart は言語の設定で字が替わるので読まない）。ps の無い Windows では
    (None, None)。"""
    if os.name == "nt":
        return None, None
    try:
        p = runner(["ps", "-A", "-o", "pid=,ppid=,etime=,command="])
    except OSError:
        return None, None
    if p.returncode != 0:
        return None, None
    now = time.time() if now is None else now
    procs = {}
    for line in p.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            procs[int(parts[0])] = (int(parts[1]), parts[2], parts[3] if len(parts) > 3 else "")
    chain, pid = [], me or os.getpid()
    while pid in procs and pid not in chain and pid > 1:
        chain.append(pid)
        pid = procs[pid][0]
    found = next((x for x in chain if _is_claude(procs[x][2])), None)
    if found is None:
        return None, None
    elapsed = elapsed(procs[found][1])
    return found, (None if elapsed is None else now - elapsed)


def in_process(pid, chain=ancestors, parent=os.getppid):
    """pid（字でもよい）が、この処理の親をたどった中に在るか。--desk が書いた会話の処理の番号を、フックが同じ会話の処理か見分けるのに
    使う（フックは会話の処理〔Claude Code〕の子で走る）。ps が通らない所（Windows）では親の 1 つだけを見る。"""
    return bool(pid) and str(pid) in {str(p) for p in [parent(), *chain()]}
