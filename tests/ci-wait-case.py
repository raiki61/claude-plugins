#!/usr/bin/env python3
"""tests/ci-wait.py（main に入れた commit の CI の決着を待つツール）を、gh と git を偽物の runner にし、眠りと時計も偽物にして回す。

使い方: python3 tests/ci-wait-case.py <場合>
- green: 自分の commit を含まない run・取り消された run を飛ばし、途中の間は待ち、最初に決着した run が緑なら 0 で終わる
- red: 最初に決着した run が赤なら、後の run が途中でも 1 で終わり、落ちた試験を、1 つ前の決着した run でも落ちていた物と新しい物に分ける。
  ランナーを割り当てられなかった run は、1 つ前の決着した run に数えない
- healed: 最初に決着した run が赤でも、最新の決着した run が緑なら 0 で終わり、赤だった run と、間の commit の範囲を添える
- unstarted: ランナーを割り当てられなかった run は決着に数えず後の run を待ち、後の run が無ければ回し直して待つ
- blamed: 1 つ前の決着した run が緑で間の push が自分の 1 つだけの赤は、回し直すか後の run を待ち、同じ試験がまた落ちれば 10、緑なら 0 で終わる。
  別の試験が落ちた・試験の名前の無い落ち方をした・間にほかの push が在るなら、原因を決めずに 1。ランナーを割り当てられなかった回は、落ちた回に数えない
- giveup: main に入っていない commit と引数の誤りは 2、決着しないまま上限を過ぎた・GitHub を読めないは 3。利用制限と通信の失敗は読み直す
"""

import contextlib
import io
import json
import pathlib
import sys
from collections.abc import Collection, Mapping

import gh_runs
import module_file

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
wait = module_file.load(ROOT / "tests" / "ci-wait.py", "ci_wait")

MAIN = "abcdef"   # 偽物の main の commit の並び（古い順。SHA は字を 8 つ並べた物）。x は main に無い commit


def r(i: int, conclusion: str | None, sha: str, status: str = "completed", attempt: int = 1) -> dict[str, object]:
    return {"databaseId": i, "attempt": attempt, "status": status, "conclusion": conclusion, "event": "push", "headSha": sha * 8,
            "createdAt": f"2026-12-22T00:{i:02}:00Z", "updatedAt": f"2026-12-22T00:{i:02}:30Z", "url": f"https://example.invalid/runs/{i}"}


class Fake:
    """gh と git の偽物。looks は、見直しごとの gh run list の答え（run の並び〔新しい順〕か、gh を落とす標準エラーの字）で、尽きたら最後の物を
    返し続ける。failed は run の id（回で替わるなら、id と何回目か）ごとの落ちた試験の名前の並び、unstarted は step を走らせずに取り消された
    job だけの (run の id, 何回目か)。"""

    def __init__(self, *looks: list[dict[str, object]] | str, failed: Mapping[int | tuple[int, int], list[str]] | None = None,
                 unstarted: Collection[tuple[int, int]] = ()) -> None:
        self.looks, self.failed, self.unstarted, self.slept = list(looks), failed or {}, unstarted, 0.0
        self.reran: list[str] = []

    def git(self, argv: list[str]) -> tuple[int, str, str]:
        if argv[0] == "rev-parse":
            return 0, argv[-1][0] * 8 + "\n", ""
        if argv[0] == "merge-base":
            old, new = argv[-2][0], "f" if argv[-1] == "origin/main" else argv[-1][0]
            return (0 if old in MAIN and MAIN.index(old) <= MAIN.index(new) else 1), "", ""
        return 0, "", ""   # cat-file・fetch

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        if argv[0] == "git":
            return self.git(argv[3:])
        if argv[1:3] == ["run", "list"]:
            got = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
            return (1, "", got) if isinstance(got, str) else (0, json.dumps(got), "")
        if argv[1:3] == ["run", "rerun"]:
            self.reran.append(argv[3])
            return 0, "", ""
        attempt = int(argv[argv.index("--attempt") + 1]) if "--attempt" in argv else 1
        if argv[3] == "--job":
            names = self.failed.get((int(argv[4]), attempt)) or self.failed[int(argv[4])]
            return 0, "".join(f"test\trun\t2026-12-22T00:00:00Z   FAIL {n} — x\n" for n in names), ""
        i = int(argv[3])
        job = ({"databaseId": i, "name": "test", "conclusion": "cancelled", "steps": []} if (i, attempt) in self.unstarted else
               {"databaseId": i, "name": "test", "conclusion": "failure", "steps": [{"name": "run", "conclusion": "failure"}]})
        return 0, json.dumps({"jobs": [job]}), ""

    def sleep(self, seconds: float) -> None:
        self.slept += seconds


def go(fake: Fake, *argv: str) -> tuple[int, str]:
    runner: gh_runs.Runner = fake
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = wait.main(list(argv), runner=runner, sleep=fake.sleep, clock=lambda: fake.slept)
    return code, out.getvalue()


def check(cond: bool, msg: str) -> None:
    if not cond:
        print(f"NG {msg}")
        sys.exit(1)


def green() -> None:
    before = [r(2, "cancelled", "c"), r(1, "failure", "b")]
    fake = Fake([r(3, None, "d", "queued"), *before], [r(3, None, "d", "in_progress"), *before], [r(3, "success", "d"), *before])
    code, out = go(fake, "c")
    check(code == 0 and "runs/3" in out, f"自分の commit を含む、最初に決着した run の緑で終わらない: {code} {out}")
    check(fake.slept == 2 * wait.EVERY.total_seconds(), f"決着するまで見直していない: {fake.slept}")
    print("GREEN_OK")


def red() -> None:
    runs = [r(5, None, "e", "queued"), r(4, "failure", "d"), r(3, "cancelled", "c"), r(2, "failure", "b"), r(1, "failure", "a")]
    code, out = go(Fake(runs, failed={4: ["alpha", "beta"], 1: ["alpha"]}, unstarted=[(2, 1)]), "c")
    check(code == 1 and "runs/4" in out, f"最初に決着した run の赤で終わらない: {code} {out}")
    fresh, kept = [next(x for x in out.splitlines() if x.endswith(f": {name}")) for name in ("beta", "alpha")]
    check(out.index(fresh) < out.index(kept), f"落ちた試験を、新しい物と前から落ちていた物に分けない: {out}")
    check(f"git log {'a' * 8}..{'d' * 8}" in out, f"1 つ前の決着した run からの commit の範囲が無い: {out}")
    print("RED_OK")


def healed() -> None:
    code, out = go(Fake([r(4, "success", "e"), r(3, "failure", "d")], failed={3: ["alpha"]}), "c")
    check(code == 0 and "runs/4" in out and "runs/3" in out, f"赤の後に緑に戻った main を緑で終わらない: {code} {out}")
    check(f"git log {'d' * 8}..{'e' * 8}" in out, f"赤から緑までの commit の範囲が無い: {out}")
    print("HEALED_OK")


def unstarted() -> None:
    lost = r(3, "failure", "c")
    code, out = go(Fake([r(4, None, "d", "queued"), lost], [r(4, "success", "d"), lost], unstarted=[(3, 1)]), "c")
    check(code == 0 and "runs/4" in out, f"ランナーを割り当てられなかった run の後の run を待たない: {code} {out}")
    fake = Fake([lost], [lost], [r(3, "success", "c", attempt=2)], unstarted=[(3, 1)])
    code, out = go(fake, "c")
    check(code == 0 and fake.reran == ["3"], f"後の run が無いのに、1 度だけ回し直して待たない: {code} {fake.reran} {out}")
    print("UNSTARTED_OK")


def blamed() -> None:
    before, mine = r(1, "success", "b"), r(2, "failure", "c")
    again = r(2, None, "c", "in_progress", 2)
    for second, want in (("failure", wait.BLAMED), ("success", 0)):   # 回し直しの決着で分ける（緑なら揺れる試験）
        fake = Fake([mine, before], [again, before], [r(2, second, "c", attempt=2), before], failed={2: ["alpha"]})
        code, out = go(fake, "c")
        check(code == want and fake.reran == ["2"], f"回し直しの {second} で {want} にならない: {code} {fake.reran} {out}")
    fake = Fake([mine, before], [r(2, "failure", "c", attempt=2), before], failed={(2, 1): ["alpha"], (2, 2): ["beta"]})
    code, out = go(fake, "c")
    check(code == 1, f"回し直しで別の試験が落ちたのに、原因を決める: {code} {out}")
    fake = Fake([mine, before], [r(2, "failure", "c", attempt=2), before], failed={2: []})
    code, out = go(fake, "c")
    check(code == 1, f"試験の名前の無い落ち方なのに、原因を決める: {code} {out}")
    # 1 回目がランナーを割り当てられなかった回なら、2 回目が初めての赤なので、もう 1 度回し直して決める
    fake = Fake([mine, before], [r(2, "failure", "c", attempt=2), before], [r(2, "failure", "c", attempt=3), before],
                failed={2: ["alpha"]}, unstarted=[(2, 1)])
    code, out = go(fake, "c")
    check(code == wait.BLAMED and fake.reran == ["2", "2"], f"試した回の赤が 1 度だけなのに原因を決める: {code} {fake.reran} {out}")
    for name, want in (("alpha", wait.BLAMED), ("beta", 1)):   # 後の run が在れば、回し直さずにその決着を待つ
        fake = Fake([r(3, None, "d", "queued"), mine, before], [r(3, "failure", "d"), mine, before], failed={2: ["alpha"], 3: [name]})
        code, out = go(fake, "c")
        check(code == want and not fake.reran, f"後の run の {name} の赤で {want} にならない: {code} {fake.reran} {out}")
    code, out = go(Fake([r(3, "failure", "d"), r(2, "cancelled", "c"), before], failed={3: ["alpha"]}), "d")
    check(code == 1, f"間にほかの push が在るのに、原因を決める: {code} {out}")
    print("BLAMED_OK")


def giveup() -> None:
    done = [r(3, "success", "c")]
    for argv in (["x"], ["--help"], ["c", "d"]):
        code, out = go(Fake(done), *argv)
        check(code == 2, f"{argv} を 2 で止めない: {code} {out}")
    fake = Fake([r(3, None, "c", "queued")])
    code, out = go(fake, "c")
    check(code == 3 and fake.slept >= wait.LIMIT.total_seconds(), f"決着しないまま上限を過ぎても 3 で終わらない: {code} {fake.slept} {out}")
    code, out = go(Fake("HTTP 502"), "c")
    check(code == 3, f"GitHub を読めないのに 3 で終わらない: {code} {out}")
    code, out = go(Fake("API rate limit exceeded", "dial tcp: i/o timeout", done), "c")
    check(code == 0, f"利用制限と通信の失敗の後に読み直さない: {code} {out}")
    print("GIVEUP_OK")


if __name__ == "__main__":
    {"green": green, "red": red, "healed": healed, "unstarted": unstarted, "blamed": blamed, "giveup": giveup}[sys.argv[1]]()
