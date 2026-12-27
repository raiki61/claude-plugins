#!/usr/bin/env python3
"""main に入れた commit の CI（.github/workflows/test.yml）の決着を待ち、緑か赤かと、赤のときの次の手を出す。

部署が --land で main に入れた後、結果報告の前に裏のコマンドで打つ（docs/adr/0080-deliver-after-main-ci-green.md）。試験は回さない
（回すのは GitHub の側で、ここは結果を読むだけ）。

使い方: python3 tests/ci-wait.py [<commit>]（省けば HEAD。origin/main に入っている commit だけを受ける）

見る run は、その commit を含む main の run のうち、最初に決着した（成功か失敗）物。main への push が続くと、待っている run は後の push の run に
替えられて取り消される（test.yml の concurrency）ので、その commit ちょうどの run は決着しないことがある。gh run watch は番号の決まった
run 1 つを待つ物、gh run list --commit は commit ちょうどの run だけを出す物で、替えられた先を追わないので、ここで選ぶ。
落ちた job がどれも、step を 1 つも走らせずに取り消された run（GitHub がランナーを割り当てられなかった回）は、commit を試していないので決着に
数えず、後の run を待つ。後の run が無ければ、回し直す手を出して終わる。
その run が赤でも、後の決着した run（その commit を含む）が緑なら、main はもう直っているので緑として終わり、commit が戻されていないかを見るよう書く。
赤なら、落ちた試験を、1 つ前の決着した run でも落ちていた物と、この run で新しく落ちた物に分けて出す。

run と job とログの読み方は tests/ci-watch.py の物を使う。利用制限と通信の失敗は、次の見直しで読み直す。

終了の値: 0 = 緑 / 1 = 赤か、回し直しが要る / 2 = 引数の誤りか、commit が main に入っていない / 3 = LIMIT のうちに決着しないか、GitHub を読めない
"""

import datetime
import importlib.util
import pathlib
import sys
import time

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ci_watch", ROOT / "tests" / "ci-watch.py")
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

WORKFLOW = {"id": "test.yml"}   # gh run list --workflow はファイルの名前でも引ける
EVERY = datetime.timedelta(minutes=1)   # 見直しの間隔
LIMIT = datetime.timedelta(hours=1)   # 待つ上限。走っている run 1 本と、その後ろで待つ run の 2 本分（1 本 9〜14 分ほど）に余りを足した長さ


def git(runner, *argv):
    return runner(["git", "-C", str(ROOT), *argv])


def contains(sha, head, runner):
    """commit sha が head の祖先（同じ commit も入る）か。head がローカルに無ければ、origin の main を取り直してから見る。"""
    if git(runner, "cat-file", "-e", f"{head}^{{commit}}")[0] != 0:
        git(runner, "fetch", "--quiet", "origin", "main")
    return git(runner, "merge-base", "--is-ancestor", sha, head)[0] == 0


def landed(name, runner):
    """引数の commit の (完全な SHA, None)。読めないか main に入っていなければ (None, 訳)。"""
    code, out, _ = git(runner, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
    if code != 0:
        return None, f"commit {name} を読めない"
    sha = out.strip()
    git(runner, "fetch", "--quiet", "origin", "main")
    if not contains(sha, "origin/main", runner):
        return None, f"commit {sha[:8]} は origin/main に入っていない（--land で入れてから打つ）"
    return sha, None


def untried(run, runner):
    """落ちた job がどれも、ランナーを割り当てられずに終わった run か（commit を試していないので、決着に数えない）。"""
    return run["conclusion"] in watch.RED and watch.unstarted_count(watch.bad_jobs(run["databaseId"], runner)) > 0


def look(sha, runner):
    """今の main の run を 1 回読む。{run: 最初に決着した run（無ければ None）, idle: ランナーを割り当てられなかった run（無ければ None）,
    healed: run が赤のとき、その後に緑で決着した一番新しい run（最新の決着した run が緑でなければ None）,
    older: sha を含まない決着した run の並び（新しい順）, going: sha を含む run がまだ途中か待ちか}。"""
    runs = sorted(watch.runs_of(WORKFLOW, runner), key=lambda r: watch.when(r["createdAt"]))   # 古い順
    ours = [r for r in runs if contains(sha, r["headSha"], runner)]
    settled = [r for r in runs if r["status"] == "completed" and r["conclusion"] in watch.RED + watch.GREEN]
    got = {"run": None, "idle": None, "healed": None, "older": [r for r in reversed(settled) if r not in ours],
           "going": any(r["status"] != "completed" for r in ours)}
    for r in settled:
        if r not in ours:
            continue
        if untried(r, runner):
            got["idle"] = r
            continue
        got["run"] = r
        break
    if got["run"] and got["run"]["conclusion"] in watch.RED and settled[-1]["conclusion"] in watch.GREEN:
        got["healed"] = settled[-1]
    return got


def names_of(run, runner):
    """run の落ちた試験の名前の集まり。緑か無ければ空、読めなければ None。"""
    if run is None or run["conclusion"] in watch.GREEN:
        return set()
    try:
        return watch.failed_names(watch.bad_jobs(run["databaseId"], runner), runner)[0]
    except RuntimeError:   # 名前は添え物で、赤の知らせは止めない（読めなかったと書く）
        return None


def red_lines(sha, got, runner):
    """赤のときに出す行。"""
    run, before = got["run"], next((r for r in got["older"] if not untried(r, runner)), None)
    now, old = names_of(run, runner), names_of(before, runner)
    lines = [f"main の CI が赤: run {run['databaseId']} {run['url']}（commit {sha[:8]} を含む、最初に決着した run）"]
    if now is None or old is None:
        lines.append("- 落ちた試験の名前を読めなかった。gh run view で、この run と 1 つ前の決着した run のログを比べる")
    else:
        lines.append(f"- この run で新しく落ちた試験 {len(now - old)} 件: {watch.shown(now - old) or 'なし'}")
        lines.append(f"- 1 つ前の決着した run でも落ちていた試験 {len(now & old)} 件: {watch.shown(now & old) or 'なし'}")
    if before:
        lines.append(f"- 1 つ前の決着した run は {before['databaseId']}（{before['conclusion']}）。間に入った commit は "
                     f"git log {before['headSha'][:8]}..{run['headSha'][:8]}")
    return lines + [
        "次の手（docs/adr/0080-deliver-after-main-ci-green.md の決定 3）:",
        "- 自分の commit が原因か、原因でないと言い切れない: 自分で直す。最初の手は自分の commit の git revert。commit のメッセージに run の番号 "
        f"{run['databaseId']} を書いて --land で入れ、このコマンドを打ち直す。緑になったとき、同じ赤のタスクが点検に開いていれば（--todo で見る）、直した commit を --note <そのタスク番号> で知らせる",
        "- この部署が点検で、ほかの部署の commit が原因: 入れた部署がまだ結果報告していなければ（--todo で見る）、ターンを終え、その部署からの --note の知らせ（直した commit か、原因でないと言い切れる訳）で再開する。"
        "済んでいれば自分で直す",
        "- 自分の commit が原因でないと言い切れる: dispatch.py --call \"CI の見張り\" ci-watch を打って点検に渡す。知らせ済みと出たら、開いている"
        "タスクを --todo で引き、無ければ --ask claude-plugins/点検 に run の URL を添えて頼む。開いていたタスクにも新しく渡したタスクにも、原因でないと言い切れる訳を --note <そのタスク番号> で必ず足す（点検はそれを待って直し始める）。結果報告の決め手に run の URL と言い切れる訳を、[[open]] の holder に点検のタスク番号を書いて、結果報告する。"
        "直し済みと出たら、出た commit を引数にしてこのコマンドを打ち直す。知らせる物は無いとだけ出たら、main はもう緑なので、このコマンドを打ち直す。"
        "読めなかった・読まなかった・途中の run の決着を待つと出たら、少し後に --call を打ち直す"]


def verdict(sha, got, runner):
    """1 回読んだ答え got から、(終了の値, 出す行の並び)。まだ待つなら None。"""
    run, idle = got["run"], got["idle"]
    if run and run["conclusion"] in watch.GREEN:
        return 0, [f"main の CI が緑: run {run['databaseId']} {run['url']}（commit {sha[:8]} を含む、最初に決着した run）"]
    if got["healed"]:
        green = got["healed"]
        return 0, [f"main の CI が緑: run {green['databaseId']} {green['url']}（commit {sha[:8]} を含む、最新の決着した run）",
                   f"- その前に run {run['databaseId']} {run['url']} が赤だった。git log {run['headSha'][:8]}..{green['headSha'][:8]} で、"
                   "自分の commit が戻されていないかを見る。戻されていれば、直して入れ直すか、戻されたことを結果報告に書く。同じ赤のタスクが点検に開いていれば（--todo で見る）、緑に戻ったと --note <そのタスク番号> で知らせる"]
    if run:
        return 1, red_lines(sha, got, runner)
    if idle and not got["going"]:
        return 1, [f"run {idle['databaseId']} {idle['url']} は、GitHub がランナーを割り当てられずに終わった（commit は試されていない）。"
                   f"gh run rerun {idle['databaseId']} --failed で回し直し、このコマンドを打ち直す"]
    return None


def main(argv, runner=watch.run, sleep=time.sleep, clock=time.monotonic):
    if len(argv) > 1 or any(a.startswith("-") for a in argv):
        print("使い方: python3 tests/ci-wait.py [<commit>]")
        return 2
    sha, why = landed(argv[0] if argv else "HEAD", runner)
    if why:
        print(f"止めた: {why}")
        return 2
    try:
        code, lines = wait(sha, runner, sleep, clock)
    except RuntimeError as e:
        print(f"GitHub を読めない: {e}。緑か赤かは分かっていないので、少し後にこのコマンドを打ち直す")
        return 3
    print("\n".join(lines))
    return code


def wait(sha, runner, sleep, clock):
    """commit sha を含む main の run が決着するまで、EVERY ごとに読み直す。→ (終了の値, 出す行の並び)。GitHub を読めなければ
    RuntimeError のまま投げる。"""
    end = clock() + LIMIT.total_seconds()
    while True:
        try:
            done, trouble = verdict(sha, look(sha, runner), runner), None
        except watch.Limited as e:   # 利用制限と通信の失敗は、次の見直しで読み直す
            done, trouble = None, e
        if done:
            return done
        if clock() >= end:
            return 3, [f"commit {sha[:8]} を含む main の run が、{LIMIT} のうちに決着しなかった" + (f"（{trouble}）" if trouble else "")
                       + "。gh run list --workflow test.yml --branch main で run の様子を見て、このコマンドを打ち直す"]
        sleep(EVERY.total_seconds())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
