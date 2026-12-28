"""中継（shim）を書く・直す: 宣言されたプログラムと同じ名前の bash の台本を、CLAUDE_PLUGIN_DATA の下の置き場に置く。

なぜ中継か・なぜ打つ前にも直すかは launch_auth.py の頭。
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import shlex

import kit
import own

__all__ = ["direct", "mend", "place"]

HERE = pathlib.Path(__file__).resolve().parent

# 中継の中身。最初の引数がファイルでなければ（bun install・bun test など）Python を起動せず、中継の置き場を PATH から抜いて本物を打つ。
# 子にも抜いた PATH を渡すので、起動したツールの中の同じプログラムは中継を通らない。
# 置き場は、書いた時のパスの字でなく、打たれたこの中継のパス（BASH_SOURCE）から取り、PATH の要素と、物理の同じ物か（test の -ef。
# 同じ装置と inode）で比べる。字で比べた形（2026-12-15 まで）は、置き場を symlink 越しのパスで書いた中継が本物のパスの要素を抜けず、
# 中継 → run → 中継 … と止まらなかった（偽の HOME の会話が書いた中継で、このアカウントの全会話の arsenal が止まった）
SHIM = """#!/usr/bin/env bash
# launch-auth が置いた {program} の中継。会話の開始と、指す launch_auth.py が無くなった時に書き直す（手で直さない。訳は src の頭）
self=${{BASH_SOURCE[0]}}
case $self in */*) here=${{self%/*}} ;; *) here=. ;; esac
src={source}
path= rest=$PATH:
while [ -n "$rest" ]; do
  p=${{rest%%:*}} rest=${{rest#*:}}
  [ -z "$p" ] || [ "$p" -ef "$here" ] || path=${{path:+$path:}}$p
done
export PATH=$path
if [ -f "${{1-}}" ]; then exec bash {runner} "$src" run --shim "$self" {program} "$@"; fi
exec {program} "$@"
"""


def place(bindir: pathlib.Path, names: list[str]) -> None:
    """bindir に names の中継を書き、ほかの中継を消す。bindir を作れなければ OSError。"""
    bindir.mkdir(parents=True, exist_ok=True)
    _drop(_undeclared(bindir, names))   # 宣言から消えたプログラムの中継は残さない
    _put(bindir, names)


def mend(bindir: pathlib.Path, names: list[str]) -> None:
    """置き場 bindir が在れば、names のうち、中継が無いか指す先の消えた物だけを、この版で書き直す。names に無いプログラムの中継は、指す先の
    消えた物だけを消す。

    中継の置き場は同じアカウントの会話で 1 つで、中継は書いた版の launch_auth.py を指す。会話の途中で launch-auth を更新して古い版が
    消えると、PATH に中継を持つ会話の `<プログラム> <ファイル>` が全部止まり、会話の途中で新しいプログラムを宣言するツールを入れると、
    その中継が無い。/reload-plugins は会話の開始のフックを走らせないので、打つ前のフック（/reload-plugins で読み直される）で直す。
    指す先の在る今の形の中継は書き直さない（版の違う会話どうしが互いに書き直し合わない）。自分を呼び続ける前の形（_stale）は、
    指す先が在っても書き直す。宣言から消えたプログラムの中継は、指す先の在るうちは本物へ渡すだけなので会話の開始に任せ、使えなくなった物
    （_stale）はここで消す（残すと、そのプログラムでファイルを起動する 1 行が、宣言と関わりの無い物まで全部止まる）。"""
    if bindir.is_dir():   # 無ければ、中継を置いた会話も PATH に足した会話も無いので、直す物も無い
        _drop([shim for shim in _undeclared(bindir, names) if _stale(shim)])
        _put(bindir, [name for name in sorted(names) if _stale(bindir / name)])


def direct(program: str) -> str:
    """中継を通さずに、中継と同じ入口を直に打つ形（`<プログラム> <ファイル> …` の頭の <プログラム> と替える字）。"""
    return "bash %s %s run %s" % (*_entry(), program)


def _entry() -> tuple[str, str]:
    """中継が打つ、この版の入口の 2 つのファイル（run-python.sh と launch_auth.py）の、シェルに書ける字。"""
    runner, source = (shlex.quote(kit.bash_path(str(HERE / name))) for name in ("run-python.sh", "launch_auth.py"))
    return runner, source


def _undeclared(bindir: pathlib.Path, names: list[str]) -> list[pathlib.Path]:
    """bindir の中継のうち、names に無いプログラムの物（. で始まる物は、ほかの会話が置き換える前の書きかけなので入れない）。読めなければ空。"""
    try:
        return [shim for shim in bindir.iterdir() if shim.name not in names and not shim.name.startswith(".")]
    except OSError:
        return []


def _drop(gone: list[pathlib.Path]) -> None:
    """中継 gone を消す。消せない物は残す（次のフックがまた見る）。"""
    for shim in gone:
        with contextlib.suppress(OSError):
            shim.unlink()


def _put(bindir: pathlib.Path, names: list[str]) -> None:
    """bindir に names の中継を、この版の launch_auth.py を指す形で書く。同じ CLAUDE_PLUGIN_DATA を別の会話が同じ時に書き直すことが
    あるので、1 つの中継の誤りで、ほかの中継と PATH の行を止めない。"""
    runner, source = _entry()
    for name in names:
        try:
            kit.replace(bindir / name, SHIM.format(program=name, runner=runner, source=source), 0o755)
        except OSError as e:   # Windows で別の会話が打っている中継は置き換えられない。前の中身のまま使う
            own.say("%s の中継を書き直せなかった（%s）" % (name, e))


def _stale(shim: pathlib.Path) -> bool:
    """中継を書き直すか。無い・読めない、src の行が無いか指す launch_auth.py が無い、置き場をパスの字で書いた（bin= の行が在る。
    2026-12-15 より前の形で、置き場が symlink 越しのパスだと自分を呼び続ける）、のどれか。"""
    try:
        lines = shim.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return True
    target = _target(lines)
    return target is None or not os.path.isfile(kit.native_path(target)) or any(line.startswith("bin=") for line in lines)


def _target(lines: list[str]) -> str | None:
    """中継の行 lines の src の行が指すパス。src の行が無い・1 語に読めなければ None。"""
    for line in lines:
        if line.startswith("src="):
            with contextlib.suppress(ValueError):
                words = shlex.split(line[len("src="):])
                return words[0] if len(words) == 1 else None
    return None
