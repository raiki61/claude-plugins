#!/usr/bin/env python3
"""main に入れた commit の CI（.github/workflows/test.yml）の決着を待ち、緑か赤かと、赤のときの次の手を出す。

--land が、部署のブランチを main に入れた後の検証として回す（会社の形の [land] の verify。docs/adr/0081-land-reverts-its-own-red.md）。--land の
外で main の CI を見直すときだけ、手で打つ。試験は回さない（回すのは GitHub の側で、ここは結果を読むだけ）。

使い方: python3 tests/ci-wait.py [<commit>]（省けば HEAD。origin/main に入っている commit だけを受ける）

見る run は、その commit を含む main の run のうち、最初に決着した（成功か失敗）物。main への push が続くと、待っている run は後の push の run に
替えられて取り消される（test.yml の concurrency）ので、その commit ちょうどの run は決着しないことがある。gh run watch は番号の決まった
run 1 つを待つ物、gh run list --commit は commit ちょうどの run だけを出す物で、替えられた先を追わないので、ここで選ぶ。
落ちた job がどれも、step を 1 つも走らせずに取り消された run（GitHub がランナーを割り当てられなかった回）は、commit を試していないので決着に
数えず、後の run を待つ。後の run が無ければ、落ちた job を回し直して（gh run rerun --failed）待つ。
その run が赤でも、後の決着した run（その commit を含む）が緑なら、main はもう直っているので緑として終わり、commit が戻されていないかを見るよう書く。
赤で、1 つ前の決着した run が緑、その間の push が自分の 1 つだけなら、原因は自分の push か、揺れる試験（同じ中身で通ったり落ちたりする試験）
しか無い。後の run が在ればその決着を、無ければ落ちた job の回し直しを待ち、同じ試験がまた落ちれば自分の push が原因と決めて BLAMED で終わる
（--land の入れた後の検証として走れば、--land がこの値を見て commit を戻す。works-dispatch の docs/land.md の verify）。
ほかの赤は原因を決めず、落ちた試験を、1 つ前の決着した run でも落ちていた物と、この run で新しく落ちた物に分けて出す。

run と job とログの読み方は tests/gh_runs.py の物を使う。利用制限と通信の失敗は、次の見直しで読み直す。

終了の値: 0 = 緑 / 10 = 赤で、原因は自分の push / 1 = 赤で、原因を決められない / 2 = 引数の誤りか、commit が main に入っていない / 3 = LIMIT のうちに決着しないか、GitHub を読めない
"""
from __future__ import annotations

import dataclasses
import datetime
import pathlib
import sys
import time
import typing
from collections.abc import Callable, Sequence

import gh_runs
from gh_runs import Run, Runner

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]

WORKFLOW = "test.yml"   # gh run list --workflow はファイルの名前でも引ける
EVERY = datetime.timedelta(minutes=1)   # 見直しの間隔
BLAMED = 10   # 終了の値: 原因は自分の push（works-dispatch の landverify.BLAMED と同じ字）
LIMIT = datetime.timedelta(hours=1)   # 待つ上限。走っている run 1 本と、その後ろで待つ run の 2 本分（1 本 9〜14 分ほど）に余りを足した長さ


class NotLanded(ValueError):
    """引数の commit を読めないか、main に入っていない。"""


class Verdict(typing.NamedTuple):
    """終わるときの答え。"""

    code: int   # 終了の値
    lines: list[str]


@dataclasses.dataclass(frozen=True)
class Look:
    """main の run を 1 回読んだ答え（look）。"""

    run: Run | None      # 最初に決着した run
    idle: Run | None     # ランナーを割り当てられなかった run
    healed: Run | None   # run が赤のとき、その後に緑で決着した一番新しい run（最新の決着した run が緑でなければ None）
    older: Sequence[Run]   # 自分の commit を含まない決着した run の並び（新しい順）
    going: bool          # 自分の commit を含む run がまだ途中か待ちか
    alone: bool          # run が赤で、1 つ前の決着した run が緑、その間の push が run の 1 つだけか
    again: Run | None    # run の後に決着した一番新しい run（無ければ None）


def git(runner: Runner, *argv: str) -> tuple[int, str, str]:
    return runner(["git", "-C", str(ROOT), *argv])


def contains(sha: str, head: str, runner: Runner) -> bool:
    """commit sha が head の祖先（同じ commit も入る）か。head がローカルに無ければ、origin の main を取り直してから見る。"""
    if git(runner, "cat-file", "-e", f"{head}^{{commit}}")[0] != 0:
        git(runner, "fetch", "--quiet", "origin", "main")
    return git(runner, "merge-base", "--is-ancestor", sha, head)[0] == 0


def landed(name: str, runner: Runner) -> str:
    """引数の commit の完全な SHA。読めないか main に入っていなければ NotLanded。"""
    code, out, _ = git(runner, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
    if code != 0:
        raise NotLanded(f"commit {name} を読めない")
    sha = out.strip()
    git(runner, "fetch", "--quiet", "origin", "main")
    if not contains(sha, "origin/main", runner):
        raise NotLanded(f"commit {sha[:8]} は origin/main に入っていない（--land で入れてから打つ）")
    return sha


def untried(run: Run, runner: Runner) -> bool:
    """落ちた job がどれも、ランナーを割り当てられずに終わった run か（commit を試していないので、決着に数えない）。"""
    return run.red and gh_runs.unstarted_count(gh_runs.bad_jobs(run.id, runner, run.attempt)) > 0


def look(sha: str, runner: Runner) -> Look:
    """今の main の run を 1 回読む。"""
    runs = sorted(gh_runs.runs_of(WORKFLOW, runner), key=lambda r: r.created)   # 古い順
    ours = [r for r in runs if contains(sha, r.sha, runner)]
    settled = [r for r in runs if r.decided]
    idle = first = None
    for r in settled:
        if r not in ours:
            continue
        if untried(r, runner):
            idle = r
            continue
        first = r
        break
    healed = settled[-1] if first and first.red and settled[-1].green else None
    older = [r for r in reversed(settled) if r not in ours]
    alone = bool(first and first.red and older and older[0].green
                 and {r.sha for r in runs if older[0].created < r.created <= first.created} == {first.sha})
    again = settled[-1] if first and settled[-1] is not first else None
    return Look(first, idle, healed, older, any(not r.done for r in ours), alone, again)


class Reruns:
    """落ちた job の回し直し。同じ run の同じ回は 1 度だけ頼む（頼んだ直後の一覧は、まだ前の回の決着を返す）。"""

    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self.asked: set[tuple[int, int]] = set()

    def ask(self, run: Run) -> None:
        if (run.id, run.attempt) in self.asked:
            return
        self.asked.add((run.id, run.attempt))
        try:
            gh_runs.gh(["run", "rerun", str(run.id), "--failed"], self.runner)
        except gh_runs.Limited:
            self.asked.discard((run.id, run.attempt))   # 次の見直しで頼み直す
            raise
        except RuntimeError as e:   # ほかの部署が同じ run をもう回し直している。決着は次の見直しで読む
            print(f"run {run.id} の回し直しを頼めなかった（{e}）。決着を待つ", flush=True)


def blamed(got: Look, runner: Runner, reruns: Reruns) -> bool | None:
    """run の赤の原因が自分の push か。まだ分からず待つなら None。同じ試験が 2 度落ちたときだけ原因と決める（別の試験が落ちた・試験の名前の
    無い落ち方をした・名前を読めないなら、揺れやランナーの都合と見分けられないので決めない）。"""
    run = got.run
    if run is None or not got.alone:
        return False
    try:
        other = tests_of(got.again, got.again.attempt, runner) if got.again else tried_before(run, runner)
        if other is not None:
            return bool(other & tests_of(run, run.attempt, runner))
    except gh_runs.Limited:
        raise
    except RuntimeError:
        return False
    if not got.going:
        reruns.ask(run)
    return None


def tests_of(run: Run, attempt: int, runner: Runner) -> set[str]:
    """run の attempt 回目で落ちた試験の名前の集まり（試験の名前の無い落ち方は入れない）。"""
    return {name for job in gh_runs.bad_jobs(run.id, runner, attempt) if job.steps for name in gh_runs.job_tests(job, runner, attempt)}


def tried_before(run: Run, runner: Runner) -> set[str] | None:
    """run の今の回より前に、commit を試した一番新しい回で落ちた試験の名前の集まり。ランナーを割り当てられなかった回は飛ばし、試した回が無ければ None。"""
    for attempt in range(run.attempt - 1, 0, -1):
        if not gh_runs.unstarted_count(gh_runs.bad_jobs(run.id, runner, attempt)):
            return tests_of(run, attempt, runner)
    return None


def names_of(run: Run | None, runner: Runner) -> set[str] | None:
    """run の落ちた試験の名前の集まり。緑か無ければ空、読めなければ None。"""
    if run is None or run.green:
        return set()
    try:
        return gh_runs.failed_names(gh_runs.bad_jobs(run.id, runner), runner)[0]
    except RuntimeError:   # 名前は添え物で、赤の知らせは止めない（読めなかったと書く）
        return None


def blamed_lines(sha: str, run: Run, before: Run, runner: Runner) -> list[str]:
    """赤の原因が自分の push のときに出す行。"""
    return [f"main の CI が赤で、原因は commit {sha[:8]} を入れた push: run {run.id} {run.url}",
            f"- 落ちた試験: {gh_runs.shown(names_of(run, runner) or set()) or '名前を読めなかった'}",
            f"- 1 つ前の決着した run {before.id} は緑で、間の push はこの 1 つだけ。回し直しか後の run でも、同じ試験が落ちた",
            f"次の手: git log {before.sha[:8]}..{run.sha[:8]} の commit を戻す（--land の入れた後の検証として走ったなら、--land が戻す）"]


def red_lines(sha: str, run: Run, older: Sequence[Run], runner: Runner) -> list[str]:
    """最初に決着した run が赤のときに出す行。older は Look の older。"""
    before = next((r for r in older if not untried(r, runner)), None)
    now, old = names_of(run, runner), names_of(before, runner)
    lines = [f"main の CI が赤: run {run.id} {run.url}（commit {sha[:8]} を含む、最初に決着した run）"]
    if now is None or old is None:
        lines.append("- 落ちた試験の名前を読めなかった。gh run view で、この run と 1 つ前の決着した run のログを比べる")
    else:
        lines.append(f"- この run で新しく落ちた試験 {len(now - old)} 件: {gh_runs.shown(now - old) or 'なし'}")
        lines.append(f"- 1 つ前の決着した run でも落ちていた試験 {len(now & old)} 件: {gh_runs.shown(now & old) or 'なし'}")
    if before:
        lines.append(f"- 1 つ前の決着した run は {before.id}（{before.conclusion}）。間に入った commit は "
                     f"git log {before.sha[:8]}..{run.sha[:8]}")
    return lines + [
        "次の手（docs/adr/0080-deliver-after-main-ci-green.md の決定 3）:",
        "- 自分の commit が原因か、原因でないと言い切れない: 自分で直す。最初の手は自分の commit の git revert。commit のメッセージに run の番号 "
        f"{run.id} を書いて --land で入れ直す（入れた後の CI は --land が見る）。緑になったとき、同じ赤のタスクが点検に開いていれば（--todo で見る）、直した commit を --note <そのタスク番号> で知らせる",
        "- この部署が点検で、ほかの部署の commit が原因: 入れた部署がまだ結果報告していなければ（--todo で見る）、ターンを終え、その部署からの --note の知らせ（直した commit か、原因でないと言い切れる訳）で再開する。"
        "済んでいれば自分で直す",
        "- 自分の commit が原因でないと言い切れる: dispatch.py --call \"CI の見張り\" ci-watch を打って点検に渡す。知らせ済みと出たら、開いている"
        "タスクを --todo で引き、無ければ --ask claude-plugins/点検 に run の URL を添えて頼む。開いていたタスクにも新しく渡したタスクにも、原因でないと言い切れる訳を --note <そのタスク番号> で必ず足す（点検はそれを待って直し始める）。結果報告の決め手に run の URL と言い切れる訳を、[[open]] の holder に点検のタスク番号を書いて、結果報告する。"
        "直し済みと出たら、出た commit を引数にしてこのコマンドを打ち直す。知らせる物は無いとだけ出たら、main はもう緑なので、このコマンドを打ち直す。"
        "読めなかった・読まなかった・途中の run の決着を待つと出たら、少し後に --call を打ち直す"]


def verdict(sha: str, got: Look, runner: Runner, reruns: Reruns) -> Verdict | None:
    """1 回読んだ答え got から、終わるときの答え。まだ待つなら None。"""
    run, idle, green = got.run, got.idle, got.healed
    if run and run.green:
        return Verdict(0, [f"main の CI が緑: run {run.id} {run.url}（commit {sha[:8]} を含む、最初に決着した run）",
                           *([f"- {run.attempt} 回目の回しで緑になった。前の回の赤は、揺れる試験かランナーの不足（gh run view {run.id} --attempt 1）"]
                             if run.attempt > 1 else [])])
    if run and green:
        return Verdict(0, [f"main の CI が緑: run {green.id} {green.url}（commit {sha[:8]} を含む、最新の決着した run）",
                           f"- その前に run {run.id} {run.url} が赤だった。git log {run.sha[:8]}..{green.sha[:8]} で、"
                           "自分の commit が戻されていないかを見る。戻されていれば、直して入れ直すか、戻されたことを結果報告に書く。同じ赤のタスクが点検に開いていれば（--todo で見る）、緑に戻ったと --note <そのタスク番号> で知らせる"])
    if run:
        mine = blamed(got, runner, reruns)
        return None if mine is None else Verdict(BLAMED, blamed_lines(sha, run, got.older[0], runner)) if mine \
            else Verdict(1, red_lines(sha, run, got.older, runner))
    if idle and not got.going:
        reruns.ask(idle)
    return None


def main(argv: Sequence[str], runner: Runner = gh_runs.run, sleep: Callable[[float], object] = time.sleep,
         clock: Callable[[], float] = time.monotonic) -> int:
    if len(argv) > 1 or any(a.startswith("-") for a in argv):
        print("使い方: python3 tests/ci-wait.py [<commit>]")
        return 2
    try:
        sha = landed(argv[0] if argv else "HEAD", runner)
    except NotLanded as e:
        print(f"止めた: {e}")
        return 2
    try:
        code, lines = wait(sha, runner, sleep, clock)
    except RuntimeError as e:
        print(f"GitHub を読めない: {e}。緑か赤かは分かっていないので、少し後にこのコマンドを打ち直す")
        return 3
    print("\n".join(lines))
    return code


def wait(sha: str, runner: Runner, sleep: Callable[[float], object], clock: Callable[[], float]) -> Verdict:
    """commit sha を含む main の run が決着するまで、EVERY ごとに読み直す。GitHub を読めなければ
    RuntimeError のまま投げる。"""
    end, reruns = clock() + LIMIT.total_seconds(), Reruns(runner)
    while True:
        done: Verdict | None = None
        trouble: gh_runs.Limited | None = None
        try:
            done = verdict(sha, look(sha, runner), runner, reruns)
        except gh_runs.Limited as e:   # 利用制限と通信の失敗は、次の見直しで読み直す
            trouble = e
        if done:
            return done
        if clock() >= end:
            return Verdict(3, [f"commit {sha[:8]} を含む main の run が、{LIMIT} のうちに決着しなかった" + (f"（{trouble}）" if trouble else "")
                       + "。gh run list --workflow test.yml --branch main で run の様子を見て、このコマンドを打ち直す"])
        sleep(EVERY.total_seconds())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
