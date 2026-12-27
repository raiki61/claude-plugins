#!/usr/bin/env python3
"""dispatch の試験を、試験のクラスを小さい組に分け、組ごとに別のプロセスで並べて回す。中身は `python3 -B -m unittest discover` と同じ試験。

なぜ要るか: 試験の時間のほとんどは、試験が起動した git などの子のプロセスを待つ時間で、Python は CPU をほぼ使わない
（2026-10-20 に 1 つのプロセスで 21 分、CPU 7.9%）。待ちなので、並べればそのまま縮む。
プロセスを分けるのは、試験が os.environ を mock.patch.dict で替えるため（スレッドで並べると、ほかの試験の環境が混ざる）。
1 つの組（同じクラスの、続いた CHUNK 件までの試験）を 1 つのプロセスで順に回す。大きいクラスを分けるのは、1 つのクラスの時間が
全体の時間の下限になるため（分ける前は test_deliver.Flow の 1 つで 205 秒）。setUpClass と同じモジュールの作り置き（gitworld の
_template）は、組ごとに作り直す（どの試験も、作り置きの中身に頼らずに通る形で書いてある）。組ごとに新しいプロセスを起動し
（max_tasks_per_child=1）、前の組の試験が残したモジュールの状態・patch・cwd を次の組へ持ち越さない。
読めなかったモジュール（unittest の _FailedTest）は子へ渡さずに親で回し、元の ImportError の文をそのまま出す。

使い方: python3 -B works-dispatch/dispatch/tests/parallel.py [-j N] [試験の名前 ...]
  -j を省けば DISPATCH_TEST_WORKERS、それも無ければ 4（ルートの CLAUDE.md の「並べすぎない」に合わせる）。-j 1 で直列。
  試験の名前（例 test_land・test_land_queue.Queue）を渡せば、その試験だけを回す。
最後の行は unittest と同じ「OK」か「FAILED (...)」。終わりの値は、全部緑で 0、赤があれば 1。
集めた試験の数と走った数が合わなければ赤にする（プロセスが落ちて試験が黙って抜けるのを止めるため）。
試験の一時の物は回ごとの 1 つの親（tests/__init__.py の ROOT）の下に作らせ、終わりに親に物が残っていれば赤にする（消し忘れを止めるため）。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib
import io
import os
import pathlib
import sys
import time
import typing
import unittest

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from types import ModuleType

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent   # discover の -t（パッケージの頂き。works-dispatch.dispatch.tests.test_x の形で読む）
PACKAGE = ".".join(HERE.relative_to(ROOT).parts)
FAILED = "_FailedTest"   # unittest が、読めなかったモジュールの代わりに置く試験のクラスの名前（公開の名前は無い）
CHUNK = 8   # 1 つの組の試験の数の上限

Group = tuple[str, list[str]]   # 1 つのプロセスで回す組（組の名前, 試験の id の並び）


def _cases(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _cases(t)
        else:
            yield t


def collect(names: Sequence[str] = ()) -> tuple[list[Group], int, list[unittest.TestCase]]:
    """([(組の名前（モジュール.クラス）, 試験の id の並び)], 試験の数, 読めなかったモジュールの試験の並び)。"""
    loader = unittest.TestLoader()
    if names:
        suite = unittest.TestSuite(loader.loadTestsFromName(n if n.startswith(PACKAGE) else f"{PACKAGE}.{n}") for n in names)
    else:
        suite = loader.discover(str(HERE), top_level_dir=str(ROOT))
    groups: dict[str, list[str]] = {}
    broken: list[unittest.TestCase] = []
    for case in _cases(suite):
        if type(case).__name__ == FAILED:   # id から引き直せないので、親で回す
            broken.append(case)
            continue
        key = f"{type(case).__module__}.{type(case).__qualname__}"
        groups.setdefault(key, []).append(case.id())
    chunks = [(k, ids[i:i + CHUNK]) for k, ids in groups.items() for i in range(0, len(ids), CHUNK)]
    # 試験の多い組から先に回す（重い組が最後に残って 1 つだけ走る時間を減らす）
    chunks.sort(key=lambda c: -len(c[1]))
    return chunks, sum(len(v) for v in groups.values()), broken


def run_group(ids: Iterable[str]) -> tuple[int, list[str], int, float]:
    """子のプロセスで、試験の id の並びを回す。(走った数, 赤の文の並び, 見送りの数, 秒)。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    start = time.monotonic()
    suite = unittest.TestSuite(unittest.TestLoader().loadTestsFromName(i) for i in ids)
    out = io.StringIO()
    result = unittest.TextTestRunner(stream=out, verbosity=0).run(suite)
    bad = [f"{kind}: {test.id()}\n{text}" for kind, items in (("FAIL", result.failures), ("ERROR", result.errors),
                                                            ("UNEXPECTED SUCCESS", [(t, "") for t in result.unexpectedSuccesses]))
           for test, text in items]
    return result.testsRun, bad, len(result.skipped), time.monotonic() - start


class Tally:
    """回した結果の足し合わせ: 走った数・赤の文の並び・見送りの数・組ごとの秒。"""

    def __init__(self) -> None:
        self.ran = self.skipped = 0
        self.bad: list[str] = []
        self.slow: list[tuple[float, str]] = []

    def add(self, name: str, ran: int, bad: list[str], skipped: int, secs: float) -> None:
        self.ran += ran
        self.bad += bad
        self.skipped += skipped
        self.slow.append((secs, name))


def run_broken(broken: Sequence[unittest.TestCase]) -> list[str]:
    """読めなかったモジュールの試験を親で回し、元の ImportError の文を返す。"""
    if not broken:
        return []
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(unittest.TestSuite(broken))
    return [f"ERROR: {test.id()}\n{text}" for test, text in result.errors + result.failures]


def run_groups(groups: Sequence[Group], workers: int, tally: Tally) -> None:
    """組ごとに新しいプロセスで並べて回し、結果を tally に足す。"""
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, workers), max_tasks_per_child=1) as pool:
        futures = {pool.submit(run_group, ids): name for name, ids in groups}
        for f in concurrent.futures.as_completed(futures):
            try:
                tally.add(futures[f], *f.result())
            except Exception as e:   # 子のプロセスが落ちた（BrokenProcessPool など）。その組の試験は走っていない
                tally.bad.append(f"ERROR: {futures[f]}\n子のプロセスが落ちた: {e!r}")


def print_runs(tally: Tally, took: float, groups: int, workers: int) -> None:
    """赤の文と、遅い組と、走った数を出す。"""
    for text in tally.bad:
        print("=" * 70)
        print(text)
    print("-" * 70)
    print("遅い組: " + ", ".join(f"{name.rsplit('.', 2)[-2]}.{name.rsplit('.', 1)[-1]} {secs:.0f}s"
                                  for secs, name in sorted(tally.slow, reverse=True)[:5]))
    print(f"Ran {tally.ran} tests in {took:.3f}s（{groups} 組・{workers} プロセス）")


def broken_promises(pkg: ModuleType, ran: int, want: int) -> list[str]:
    """試験の中身の外で赤にする訳の文: 黙って抜けた試験・一時の置き場の消し忘れ。"""
    out = []
    if ran != want:
        out.append(f"集めた試験は {want} 件なのに、走ったのは {ran} 件")
    left = pkg.leftovers(pkg.ROOT) if pkg.OWNED else []
    if left:   # 試験か製品のコード（--land の一時の場所など）が一時の物を消し忘れた。親はプロセスの終わりに消える
        out.append(f"試験の後に一時の置き場に残った物が {len(left)} 件ある（作った所で消す。試験なら scratch か with を使う）: "
                   + "・".join(left[:10]) + (" ほか" if len(left) > 10 else ""))
    return out


def main(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("-j", type=int, default=int(os.environ.get("DISPATCH_TEST_WORKERS") or 4))
    p.add_argument("names", nargs="*")
    args = p.parse_args(argv)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    pkg = importlib.import_module(PACKAGE)   # 回の一時の親を作り、子のプロセスへ TMPDIR で渡す（tests/__init__.py）
    groups, want, broken = collect(args.names)
    start, tally = time.monotonic(), Tally()
    tally.bad += run_broken(broken)
    run_groups(groups, args.j, tally)
    print_runs(tally, time.monotonic() - start, len(groups), args.j)
    outside = broken_promises(pkg, tally.ran, want)
    print("\n".join([*outside, ""]))
    if tally.bad or outside:
        print(f"FAILED (failures={len(tally.bad) + len(outside)})")
        return 1
    print("OK" + (f" (skipped={tally.skipped})" if tally.skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
