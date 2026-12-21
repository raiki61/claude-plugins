"""会話の処理（Claude Code のプロセス）を ps で読む。止めた会話が残した裏の Bash を止めるのもここ（stop_shells。書く口はこれだけ）。この処理の親をたどる・番号の処理が今動いているか・一時停止か・起きた時刻・
裏で走る Bash の数。会話の一覧や会話の記録は claudex.py と claudex_talk.py。
"""

import os
import re
import signal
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


# 裏の Bash を止める合図と、合図の後に終わるのを待つ秒。SIGTERM を受けて自分の子を片づける処理（my_notes の tools/process_group.py は
# 10 秒待つ）が片づけ終わるまで待ってから、SIGKILL を送る。SIGKILL の無い Windows では ps も無いので、ここまで来ない
STOP_SIGNALS = ((signal.SIGTERM, 12), (getattr(signal, "SIGKILL", signal.SIGTERM), 3))
STOP_LOOK = 0.2   # 終わったかを見直す間の秒


def _groups(runner):
    """動いている処理の (番号, 処理の組の番号, コマンド) の並び。終わって親に拾われていない処理（状態 Z）は除く。ps を読めなければ None。"""
    try:
        p = runner(["ps", "-A", "-o", "pid=,pgid=,stat=,command="])
    except OSError:
        return None
    if p.returncode != 0:
        return None
    rows = [line.split(None, 3) for line in p.stdout.splitlines()]
    return [(int(r[0]), int(r[1]), r[3]) for r in rows if len(r) == 4 and r[0].isdigit() and r[1].isdigit() and not r[2].startswith("Z")]


def stop_shells(mark, runner=_default_runner, kill=None, sleep=time.sleep, me=None, posix=os.name != "nt"):
    """止めた会話が残した Bash のツールのシェルを、処理の組ごと止める。{"stopped": 止めた組の数, "left": 止まらなかった組の番号の並び}。
    ps を読めない所（Windows など）では、残っているかも分からないので None。

    裏の会話の裏のシェルは、会話の処理を止めても残る。Claude Code が、会話の次の処理へ引き継ぐために残す（2.1.196 から。
    https://code.claude.com/docs/en/agent-view の「The supervisor process」の "the background shell commands and background subagents
    Claude started in it carry over to its next process"）。mark は、その会話の Bash のコマンドだけに在る字（会話ごとの TMPDIR の
    パス。role_hook.put_tmpdir が足す）。親の番号でなく字で探すのは、残ったシェルの親は init に替わり、会話の処理が前に 1 度
    入れ替わっていれば止める前からそうだから。Bash のツールのシェルは処理の組の頭なので、組に合図を送れば中のコマンドも止まる。
    自分で別の組を作った孫は、親が合図を受けて止めなければ残る。この処理を起動したシェルは止めない。"""
    rows = _groups(runner) if posix else None
    if rows is None:
        return None
    mine = set(ancestors(runner, me))
    found = {group for pid, group, command in rows if pid == group and SNAPSHOT in command and mark in command and pid not in mine}
    left = set(found)
    for sig, seconds in STOP_SIGNALS:
        for group in left:
            try:
                (kill or os.killpg)(group, sig)
            except OSError:  # noqa: S110 もう終わった組か、送れない組。残ったかは下で読み戻す
                pass
        for _ in range(round(seconds / STOP_LOOK)):
            if not left:
                break
            rows = _groups(runner)
            left = left if rows is None else left & {group for _, group, _ in rows}
            if left:
                sleep(STOP_LOOK)
    return {"stopped": len(found - left), "left": sorted(left)}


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
            secs = elapsed(parts[1])
            if secs is not None:
                out[int(parts[0])] = now - secs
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
    secs = elapsed(procs[found][1])
    return found, (None if secs is None else now - secs)


def in_process(pid, chain=ancestors, parent=os.getppid):
    """pid（字でもよい）が、この処理の親をたどった中に在るか。--desk が書いた会話の処理の番号を、フックが同じ会話の処理か見分けるのに
    使う（フックは会話の処理〔Claude Code〕の子で走る）。ps が通らない所（Windows）では親の 1 つだけを見る。"""
    return bool(pid) and str(pid) in {str(p) for p in [parent(), *chain()]}
