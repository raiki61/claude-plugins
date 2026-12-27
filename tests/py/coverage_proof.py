#!/usr/bin/env python3
"""上位互換の証明（被覆の包含）: ルートの台本（tests/run.sh と tests/run/ の部品）の 1 つのセクションが検証器の中で通した行が、
この置き場（python3 -m pytest tests/py）が通した行の和に含まれるかを coverage.py で測る。台本のセクションを pytest へ移して消す前に
撃つ（台本を消す条件の 4。規範は docs/adr/0067）。2026-12-09 に review-record.py のセクションを消す前に撃った（タスク bab6a2）。

使い方: python3 tests/py/coverage_proof.py <置き場> --section <始まりの行> <終わりの行> --entry <検証器>
        [--coverage-from <coverage.py の在る置き場>] [--only-new] [-- <pytest に足す引数>…]
- --section: 台本の中のセクションの境目の行を字のまま渡す（例: 'echo "research-record.py"' 'echo "doctor-record.py"'。終わりの行は
  セクションに入らない）。台本は部品まで置き換えた 1 本の形で読む（tests/run_parts.py）
- --entry: 測る検証器の入口（リポジトリのルートからのパス。例: convergence-loops/scripts/research-record.py）。測る行は、入口と、
  入口が同じ置き場から直にか間接に import する部品の全部
- 旧い側は、台本の頭からセクションの終わりまでを本物の bash で回す（expect_output が "$@" を展開して検証器を起動する形も、冒頭の
  unset PYTHONOPTIMIZE などの環境もそのまま）。新しい側は pytest を回す。どちらも python の起動ごとに sitecustomize から
  coverage.py を始め（COVERAGE_PROCESS_START）、子プロセス（台本の検査・煙テスト）も測る。旧い側は、このツールを動かす python を
  PATH の先頭に置いて回し、台本が選ぶ python がそれと違えば止める（両側を同じ解釈系で測る）
- --only-new: 旧い側を回し直さず、<置き場>/old の測りを使う（赤の腕を、同じ旧い側の測りに当てるため）。測った時の入力
  （台本のセクションの終わりまで・入口のプラグインの置き場の全部のファイル・python と coverage.py の版）のハッシュが今と違えば止める
- -- の後の引数は、新しい側から検査を選び外すためだけに渡す（赤の腕）。何も選び外していなければ止める
- 撃つのは CI の手で起動する job（.github/workflows/cover-moved.yml）。台本のセクションをローカルで回さない（docs/adr/0077）
- 終了: 0 = 含まれる / 1 = はみ出た行がある（行と、それを通した台本の検査の引数を出す）/ 2 = 空振りかツールの不備
  （どちらかの側が赤・測った行が 0・セクションの境目が無い・何も選び外していない・旧い側の測りの版違い・想定外の例外）
"""
from __future__ import annotations

import argparse
import hashlib
import modulefinder
import os
import pathlib
import shutil
import subprocess
import sys
import traceback
import typing
from collections.abc import Iterable, Mapping, Sequence

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "tests"))
import pytest_nodes  # noqa: E402  ——pytest の結果を JSON で受ける 1 か所（tests/pytest_nodes.py）
import run_parts  # noqa: E402  ——tests/run.sh を部品（tests/run/）まで置き換えた 1 本の台本として読む（tests/run_parts.py）

if typing.TYPE_CHECKING:
    import coverage   # 実行のときは --coverage-from の置き場を足してから読む（main）
Section = typing.Tuple[str, str]   # セクションの始まりの行と終わりの行


class Finder(modulefinder.ModuleFinder):
    """標準の modulefinder は、__init__.py の無い置き場（名前空間パッケージ。プラグインの vendor/ など）の import で AttributeError で落ちるので、
    見つからなかった import（ModuleFinder が飛ばす物）に数える"""

    def find_module(self, name: str, path: str | None, parent: modulefinder.Module | None = None,
                    ) -> tuple[typing.IO[typing.Any] | None, str | None, tuple[str, str, int]]:
        try:
            return super().find_module(name, path, parent)
        except AttributeError as broken:
            raise ImportError(name) from broken


def sibling_modules(entry: pathlib.Path) -> set[pathlib.Path]:
    """entry（Python のファイル）と、それが同じ置き場から直にか間接に import するファイルのパスの集合。
    名前表の並べ直しの検査（test_repo_code.py）も、これで正本の置き場を求める"""
    finder = Finder(path=[str(entry.parent)])
    finder.run_script(str(entry))
    files = {pathlib.Path(at).resolve() for m in finder.modules.values() if (at := getattr(m, "__file__", None))}
    return {f for f in files if f.parent == entry.parent.resolve()}


def targets(entry: pathlib.Path) -> list[pathlib.Path]:
    """測る行の在るファイル: 検証器の入口と、それが同じ置き場から import する部品の全部（間接の import も含む）。一覧を手で持たず、
    標準の modulefinder で入口の import をたどって求める（https://docs.python.org/3/library/modulefinder.html ）。手で持つと、
    入口から部品を分けるたびに、足し忘れた部品の行が包含の測りから黙って落ちる"""
    return sorted(sibling_modules(entry))


# 先に sys.path の後ろの sitecustomize を走らせる（Homebrew の python はそれで site-packages を足す。覆うと pytest が消える）。
# --entry の検証器の起動だけに、読む記録の引数で文脈の名前を付ける（<work> の下は素の名前・ルートの下は repo:。はみ出た行を通した検査が分かる）
SITE = r'''import importlib.machinery, importlib.util, os, sys
_here = os.path.dirname(os.path.abspath(__file__))
_next = importlib.machinery.PathFinder.find_spec(
    "sitecustomize", [p for p in sys.path if os.path.abspath(p or os.curdir) != _here])
if _next is not None:
    _next.loader.exec_module(importlib.util.module_from_spec(_next))
if os.environ.get("COVERAGE_PROCESS_START"):
    import coverage
    # pip で入れた coverage.py（7.13 から）は site-packages の .pth が先に process_startup を呼ぶので、ここでの呼び出しは None を返す
    cov = coverage.process_startup() or coverage.Coverage.current()
    if cov is not None and sys.argv[0].replace("\\", "/").endswith("/" + os.environ.get("COVPROOF_ENTRY", "\0")):
        # Windows の引数は \ 区切り。前置きの照合と残りの名前は / にそろえる（文脈の名前を OS によらず同じ形にする）
        marks = [(os.environ.get(k, "\0").replace("\\", "/") + "/", to) for k, to in (("COVPROOF_WORK", ""), ("COVPROOF_ROOT", "repo:"))]
        names = []
        for a in sys.argv[1:]:
            s = a.replace("\\", "/")
            for m, to in marks:
                if s.startswith(m):
                    a = to + s[len(m):]
                    break
            names.append(a)
        cov.switch_context("argv:" + " ".join(names))
'''


def rc(out: pathlib.Path, side: str, files: Iterable[pathlib.Path]) -> pathlib.Path:
    # 動的な文脈は sitecustomize の switch_context で付ける（sysmon の core は動的な文脈を持てないので ctrace）。
    # dynamic_context = test_function は使えない——include の外（テストの関数）のフレームを tracer が見ないので付かない（実測）
    path = out / f"{side}.coveragerc"
    path.write_text(f"[run]\ncore = ctrace\nparallel = true\ndata_file = {out / side / '.coverage'}\ncontext = {side}\n"
                    "include =\n" + "".join(f"    {t}\n" for t in files), encoding="utf-8")
    return path


def env_for(out: pathlib.Path, side: str, cov_from: Iterable[str], entry: str) -> dict[str, str]:
    site = out / "site"
    site.mkdir(exist_ok=True)
    (site / "sitecustomize.py").write_text(SITE, encoding="utf-8")
    paths = [str(site), *cov_from, *filter(None, [os.environ.get("PYTHONPATH")])]
    return {**os.environ, "COVERAGE_PROCESS_START": str(rc(out, side, targets(REPO / entry))), "COVPROOF_ENTRY": entry,
            "PYTHONPATH": os.pathsep.join(paths)}


def bounds(lines: Sequence[str], section: Section) -> tuple[int, int]:
    """台本の行の並びの中の、セクションの始まりの行と終わりの行の位置（どちらも 1 つずつ、この順に在ること）"""
    begin, end = section
    if lines.count(begin) != 1 or lines.count(end) != 1 or lines.index(end) < lines.index(begin):
        raise SystemExit(f"台本にセクションの境目 {section} がこの順で 1 つずつ無い——境目の行は字のまま渡す")
    return lines.index(begin), lines.index(end)


def inputs_digest(root: pathlib.Path, section: Section, entry: str, extra: Iterable[str]) -> str:
    """旧い側の測りが依る入力（旧い側が回す台本の範囲・入口のプラグインの置き場の全部のファイルと extra の文字列）のハッシュ。
    セクションが読む記録や雛形がプラグインのどこに在るかは知らないので、置き場ごと見る（入力を広く取ると、無関係な変更でも
    旧い側を回し直させるだけで、変わった入力の古い測りを通すことはない）"""
    lines = run_parts.script_lines(root)
    _, b = bounds(lines, section)
    plugin = root / pathlib.PurePosixPath(entry).parts[0]
    files = sorted(p for p in plugin.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    parts = [("tests/run.sh", "\n".join(lines[:b]).encode("utf-8")),
             *((f.relative_to(root).as_posix(), f.read_bytes()) for f in files),
             *((f"extra{i}", e.encode("utf-8")) for i, e in enumerate(extra))]
    h = hashlib.sha256()
    for name, data in parts:
        h.update(b"%s\0%d\0" % (name.encode("utf-8"), len(data)) + data)
    return h.hexdigest()


def run_old(out: pathlib.Path, env: Mapping[str, str], section: Section) -> subprocess.CompletedProcess[bytes]:
    path = os.pathsep.join([os.path.dirname(sys.executable), env.get("PATH", "")])
    # 台本は PATH の python3（無ければ python）で検証器を起動する
    picked = shutil.which("python3", path=path) or shutil.which("python", path=path)
    if not picked or not os.path.samefile(picked, sys.executable):
        stop(f"台本が選ぶ python（{picked}）がこのツールを動かす {sys.executable} と違う——両側を同じ解釈系で測れない")
    lines = run_parts.script_lines(REPO)
    a, b = bounds(lines, section)
    # 台本の頭は、最後の行の直前で立つ RUN_DONE が無いまま 0 で抜けた回を 2 にする（tests/run.sh の done-guard）。セクションの終わりで
    # 抜けるのは途中の抜けでないので、抜ける前に立てる
    text = [*lines[:a], 'export COVPROOF_WORK="$WORK" COVPROOF_ROOT="$ROOT"', *lines[a:b], "RUN_DONE=1", 'exit "$fail"', ""]
    (out / "old.sh").write_text("\n".join(text), encoding="utf-8")
    # source なので $0 は台本のパスのまま（台本は $0 から ROOT を出す）
    bash = shutil.which("bash") or "bash"
    return subprocess.run([bash, "-c", 'source "$1"', str(REPO / "tests" / "run.sh"), str(out / "old.sh")],
                          env={**env, "PATH": path}, cwd=REPO, capture_output=True)


def run_new(env: Mapping[str, str], extra: Iterable[str]) -> tuple[subprocess.CompletedProcess[bytes], pytest_nodes.Result | None]:
    """新しい側の pytest ——（CompletedProcess, 結果の JSON）。選び外した件数は要約の「N deselected」でなく結果の JSON（tests/pytest_nodes.py）で受ける"""
    return pytest_nodes.run([sys.executable, "-m", "pytest", str(HERE), "-q", "-p", "no:cacheprovider", *extra], cwd=REPO, env=env)


def deselected(pytest_args: Sequence[str], res: pytest_nodes.Result | None, summary: str) -> int:
    """選び外した件数。-- の後の引数を渡したのに 0 なら止める（赤の腕の空振り）。結果の JSON が無ければ止める"""
    if res is None:
        stop(f"新しい側の pytest の結果（tests/pytest_nodes.py の JSON）を読めない: {summary[-2000:]}")
    n = res.deselected
    if pytest_args and not n:
        stop(f"-- の後の引数 {pytest_args} で新しい側から何も選び外していない（node id は tests/py をルートに書く）: {summary[-2000:]}")
    return n


def stop(msg: str, got: subprocess.CompletedProcess[bytes] | None = None) -> typing.NoReturn:
    print(msg)
    if got is not None:
        print(got.stdout.decode("utf-8", "replace")[-4000:], got.stderr.decode("utf-8", "replace")[-4000:], sep="\n")
    sys.exit(2)


def measured(out: pathlib.Path, side: str) -> coverage.CoverageData:
    import coverage
    data = coverage.CoverageData(basename=str(out / side / ".coverage"))
    parts = list((out / side).glob(".coverage.*"))
    if parts:
        coverage.Coverage(config_file=str(out / f"{side}.coveragerc")).combine(strict=True)
    data.read()
    return data


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=pathlib.Path)
    p.add_argument("--section", nargs=2, required=True, metavar=("BEGIN", "END"))
    p.add_argument("--entry", required=True)
    # 子は cwd=REPO で PYTHONPATH を読むので、相対のままだと親と別の場所を指す
    p.add_argument("--coverage-from", action="append", default=[], type=lambda s: str(pathlib.Path(s).resolve()))
    p.add_argument("--only-new", action="store_true")
    p.add_argument("pytest_args", nargs="*")
    return p.parse_args()


def emptied(folder: pathlib.Path) -> pathlib.Path:
    """folder を、中のファイルを消した空の置き場にして返す"""
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.iterdir():
        f.unlink()
    return folder


def check_old(out: pathlib.Path, digest: str) -> None:
    """--only-new が使う旧い側の測りが在り、今と同じ入力で取られたことを確かめる。違えば止める"""
    mark = out / "old" / "inputs"
    if not any((out / "old").glob(".coverage*")) or not mark.is_file():
        stop(f"--only-new なのに {out / 'old'} に旧い側の測り（か、測った時の入力の印 inputs）が無い")
    if mark.read_text(encoding="utf-8") != digest:
        stop("旧い側の測りが、今の台本・入口のプラグインの置き場・python・coverage.py と別の版で取られた——旧い側を回し直せ")


def measure_old(out: pathlib.Path, digest: str, env: Mapping[str, str], section: Section) -> None:
    """旧い側（台本のセクション）を回して測り、測った時の入力の印を残す。赤なら止める"""
    got = run_old(out, env, section)
    (out / "old.log").write_bytes(got.stdout + got.stderr)
    if got.returncode != 0:
        stop(f"旧い側（台本のセクション）が赤で終わった（終了 {got.returncode}）——包含を言える状態でない", got)
    (out / "old" / "inputs").write_text(digest, encoding="utf-8")


def main() -> None:
    a = parse_args()
    sys.path[:0] = a.coverage_from
    try:
        import coverage
    except ImportError:
        stop("coverage.py を import できない——入れるか、--coverage-from で置き場を渡せ")
    out = a.out.resolve()
    emptied(out / "new")
    section: Section = (a.section[0], a.section[1])
    entry = pathlib.PurePosixPath(a.entry).as_posix()
    if not (REPO / entry).is_file():
        stop(f"--entry の {entry} がリポジトリのルートの下に無い")
    # 回す前に取る（回している間に変わった物を掴まない）。old/ の中に置くので、旧い側を回し直すたびに消える
    digest = inputs_digest(REPO, section, entry, (sys.version, coverage.__version__))
    if a.only_new:
        check_old(out, digest)
    else:
        emptied(out / "old")
        measure_old(out, digest, env_for(out, "old", a.coverage_from, entry), section)
    got, res = run_new(env_for(out, "new", a.coverage_from, entry), a.pytest_args)
    (out / "new.log").write_bytes(got.stdout + got.stderr)
    if got.returncode != 0:
        stop(f"新しい側（pytest）が赤で終わった（終了 {got.returncode}）——包含を言える状態でない", got)
    print(f"新しい側から選び外した検査 {deselected(a.pytest_args, res, got.stdout.decode('utf-8', 'replace'))} 件")
    print(f"coverage.py {coverage.__version__}")
    sys.exit(1 if judge(measured(out, "old"), measured(out, "new"), targets(REPO / entry)) else 0)


def judge(old: coverage.CoverageData, new: coverage.CoverageData, files: Iterable[pathlib.Path]) -> int:
    """旧い側の行が新しい側の行に含まれるかを出し、はみ出た行の数を返す（files は測る行の在るファイル）"""
    seen = {c.split("|", 1)[1] for c in old.measured_contexts() if "|argv:" in c}
    print(f"旧い側の検証器の起動の引数 {len(seen)} 通り")
    excess = 0
    for t in files:
        o, n = set(old.lines(str(t)) or ()), set(new.lines(str(t)) or ())
        if not o or not n:
            stop(f"{t.name}: 測った行が 0（旧い側 {len(o)}・新しい側 {len(n)}）——測りが空振りしている")
        print(f"{t.relative_to(REPO)}: 旧い側 {len(o)} 行・新しい側 {len(n)} 行・はみ出し {len(o - n)} 行・"
              f"新しい側だけ {len(n - o)} 行")
        ctx = old.contexts_by_lineno(str(t))
        for line in sorted(o - n):
            print(f"  はみ出し {t.name}:{line} ← {', '.join(sorted(c.split('|', 1)[-1] for c in ctx.get(line, [])))}")
        excess += len(o - n)
    return excess


def guarded_main() -> None:
    """終了コードの境界: 文を渡した SystemExit（素のままだと 1）と想定外の例外を、はみ出し（1）と分けて 2 に倒す"""
    try:
        main()
    except SystemExit as e:
        if e.code is None or isinstance(e.code, int):
            raise
        print(e.code)
        sys.exit(2)
    except Exception:
        traceback.print_exc()
        sys.exit(2)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    guarded_main()
