"""裏で走っている、終わりのある作業（run_in_background の Bash と PowerShell・Monitor・背景のサブエージェント）を数える。statusline/bg-count.sh が呼ぶ。

使い方:
    tiers_bg.py agents <会話の記録> <会話の Claude が起きた時刻（UNIX 秒）か空>   背景のサブエージェントの本数を出す（macOS と Linux。シェルは bg-count.sh が ps で数える）
    tiers_bg.py windows <会話の記録か空>                                           シェルとサブエージェントを合わせた本数を出す（Windows）

Windows では、Git Bash の ps が Windows の処理の番号・親・経過時間・コマンド行を出せないので、Win32 の関数で読む（vendor/winproc.py）。Git Bash は
処理を 1 つ起動するのが遅い（2027-01-01 に 1 回 30〜90 ミリ秒）ので、シェルとサブエージェントを 1 つの処理で数える。

bg-count.sh は macOS と Linux で PATH の python3 をそのまま使うので、古い Python（3.8）でも読める文法で書く。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
import time
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Iterable

# Claude Code が会話の直下に起動するシェルの印。Bash のツールと Monitor は、コマンドの頭で会話ごとのシェルの写しを読み込む。PowerShell のツールは、
# 打つ中身を環境変数で渡し、コマンド行にその環境変数の名前が残る（2027-01-01 に Windows の 2.1.358 で見た）
SHELLS = ("/shell-snapshots/snapshot-", "CLAUDE_CODE_SHELL_LAUNCHER_SCRIPT")
IGNORE = "herdr:ignore"   # 終わらない見張りに人が付ける印（決まりは bg-count.sh の頭）。PowerShell のツールでは打つ中身がコマンド行に無く、効かない
ENDED = re.compile(rb"<task-id>([0-9a-z]+)</task-id>.*?<status>(completed|failed|killed|stopped|cancelled)</status>", re.S)
STALE = 6 * 3600   # これより長く書かれていない下請けの記録は数えない（どの印も読めない形に変わった時の止め）
TAIL = 262144   # 下請けの記録の終わりから読むバイト


def _stamp(raw: bytes) -> str:
    """記録の 1 行に在る時刻の字。読めない行は空。"""
    try:
        return str(json.loads(raw).get("timestamp") or "")
    except ValueError:
        return ""


def _ended(transcript: str) -> dict[str, str]:
    """親の記録に在る、下請けの id → 終わりの知らせの最後の時刻（ISO 8601 の UTC の字のまま比べる。どれも Claude Code が書く同じ形）。"""
    ended: dict[str, str] = {}
    try:
        with open(transcript, "rb") as fh:
            for raw in fh:
                if b"<task-notification>" not in raw:
                    continue
                stamp = _stamp(raw)
                for task, _ in ENDED.findall(raw.replace(b"\\n", b"\n")):
                    key = task.decode()
                    if stamp > ended.get(key, ""):
                        ended[key] = stamp
    except OSError:   # noqa: S110 記録がまだ無い
        pass
    return ended


def _last_talk(path: str) -> typing.Any:
    """下請けの記録の最後の会話の行（assistant か user。後ろの attachment などの行は飛ばす）。無ければ None。"""
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - TAIL))
        rows = fh.read().splitlines()
    for raw in reversed(rows):
        try:
            row = json.loads(raw)
        except ValueError:   # noqa: S112 頭の切れた行か、書きかけの行
            continue
        if row.get("type") in ("assistant", "user"):
            return row
    return None


def _open(row: typing.Any) -> bool:
    """最後の会話の行 row が、まだ続きの在る下請けの物か。"""
    content = (row.get("message") or {}).get("content")
    parts = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
    kinds = [c.get("type") for c in parts]
    answered = row.get("type") == "assistant" and "text" in kinds and "tool_use" not in kinds
    stopped = row.get("type") == "user" and any(str(c.get("text") or "").startswith("[Request interrupted by user") for c in parts)
    return not (answered or stopped)


def _running(path: str, ended: dict[str, str], born_at: str) -> bool:
    """下請けの記録 path が、バックグラウンドで起動してまだ走っている物か（決まりは agents）。"""
    if time.time() - os.path.getmtime(path) > STALE:
        return False
    with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as m:
        if json.load(m).get("requestShape") != "background":
            return False
    last = _last_talk(path)
    if last is None:
        return False
    stamp, name = last.get("timestamp") or "", os.path.basename(path)[:-len(".jsonl")]
    told = ended.get(name[len("agent-"):]) if name.startswith("agent-") else None
    if (told is not None and told >= stamp) or (stamp and stamp[:19] < born_at):
        return False
    return _open(last)


def agents(transcript: str, born: float | None) -> int:
    """会話の記録 transcript（statusline の transcript_path）の隣の subagents/ のうち、バックグラウンドで起動して（meta の requestShape が
    background）まだ走っているサブエージェントの本数。born は会話の Claude のプロセスが起きた時刻（UNIX 秒。None なら見ない）。
    サブエージェントは Claude のプロセスの中で動き、プロセスに出ない。そこで「終わった」と言える印を、確かな順に見る。どれにも当たらなければ走っている。
      1. 親の記録の終わりの知らせ: Claude Code は下請けが終わると、親の記録に <task-notification>（status が completed・failed・killed など）を
         書く。それが下請けの最後の行と同じか後なら終わり。知らせの後に下請けが書き足していれば（SendMessage で続けた）、走っている。止めた（TaskStop・
         割り込み）下請けも killed の知らせで終わりと分かる（2026-10-14、example-app-work0 の会話で、最後の行が「[Request interrupted by user]」の
         止めた 1 本を、3 の決まりだけで見ていて 6 時間の区切りまで走っていると数えた）。
      2. プロセスより前: 下請けの最後の行が、今の Claude のプロセスが起きるより前なら終わり。下請けはプロセスより長く生きないので、Claude を
         落として開き直した時など、知らせが書かれずに終わった物もこれで外れる。
      3. 最後の会話の行が、文を書いてツールを呼んでいない assistant の行なら終わり（知らせが書かれる前の一瞬を埋める。stop_reason は空のことが
         あるので見ない。2026-10-13 の my_notes の会話）。Claude Code が止めた下請けの記録の終わりに書く「[Request interrupted by user]」（ツールの
         途中なら「… for tool use]」）の行も終わり。下請けが立てた孫の下請けは、終わりの知らせが 1 の親の記録でなく、立てた下請けに届く。立てた下請けごと
         止めると知らせはどこにも残らず、孫の終わりを言う物は孫の記録のこの行だけになる（2026-12-23、my_notes の部署「業務改革」の会話で、止めた孫
         1 本を 6 時間走っていると数え、ターンを終えた会話が herdr に 4 時間 working と出続けた。タスク d87ac6）。
    記録の形が読めない時は数えない（作業中に見え続けるより、待機に見える方へ倒す）。"""
    folder = os.path.join(os.path.dirname(transcript), os.path.basename(transcript)[:-len(".jsonl")], "subagents")
    names = [f for f in os.listdir(folder) if f.endswith(".jsonl")] if os.path.isdir(folder) else []
    if not names:
        return 0
    born_at = datetime.datetime.fromtimestamp(int(born), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") if born is not None else ""
    ended, n = _ended(transcript), 0
    for name in names:
        try:
            n += _running(os.path.join(folder, name), ended, born_at)
        except Exception:  # noqa: S112 読めない形の記録は数えない
            continue
    return n


def shells(commands: Iterable[str | None]) -> int:
    """会話の直下の処理のコマンド行 commands のうち、裏の作業のシェルの本数。"""
    return sum(1 for c in commands if c and any(mark in c for mark in SHELLS) and IGNORE not in c)


def windows(transcript: str) -> int:
    """Windows で、この処理を起動した会話の、シェルとサブエージェントの本数。会話の Claude が見つからなければ、シェルを数えずに訳を標準エラーに出す。"""
    from vendor import winproc
    chain, claude = winproc.claude_chain()
    procs = winproc.table()
    if claude is None:
        print(f"{time.strftime('%m-%dT%H:%M:%S')} {os.environ.get('HERDR_PANE_ID') or '?'} bg-count: 会話の Claude が見つからない"
              f"（親の名前: {'<'.join(procs[p].name for p in chain if p in procs)}）", file=sys.stderr)
        return agents(transcript, None) if transcript else 0
    # 親の番号は、前の会話の物を使い回した番号のことがある。ancestors は、子より後に起きた親をたどらない
    kids = [pid for pid, p in procs.items() if p.parent == claude and pid not in chain and winproc.ancestors(pid, procs)[1:2] == [claude]]
    return shells(map(winproc.command, kids)) + (agents(transcript, winproc.started(claude)) if transcript else 0)


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "agents":
        print(agents(argv[1], int(argv[2]) if argv[2].isdigit() else None))
    elif len(argv) == 2 and argv[0] == "windows":
        print(windows(argv[1]))
    else:
        print("使い方: tiers_bg.py agents <会話の記録> <起きた時刻> | windows <会話の記録>", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    try:
        code = main(sys.argv[1:])
        sys.stdout.flush()
    except OSError:   # 表示の回を Claude Code が途中で止めると、答えを読む側がもう居ない。終わるときにもう一度書こうとして誤りを残さない
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        code = 1
    sys.exit(code)
