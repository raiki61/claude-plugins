#!/usr/bin/env python3
"""prs ノード: 自分の番の PR を集める（設計書のセクション 2 の 1）。外には書かない。

attention の whose-turn を works-dispatch へ写した `vendor/whose-turn/whose-turn.py`（読む部品の lib/ も同じ並びで写す）を `--json` で走らせ、「自分の番」のセクションの PR を全部取る。
集合と並びは whose-turn の報告と同じ。写しは scripts/shared-copies.py が正本と同じかを見張る。
あわせて limited（判定の材料が走査の上限に当たった open な PR の番号。prs に無い PR も含む）を取る。

使い方: python3 nodes/prs.py --repo OWNER/NAME [--out <パス>]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from kit import cmdrun  # noqa: E402
import jsonio  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from kit.cmdrun import Runner
    from porttypes import MinePr

WHOSE_TURN = pathlib.Path(__file__).resolve().parent.parent / "vendor" / "whose-turn" / "whose-turn.py"


class PrsError(Exception):
    pass


_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


def read(repo: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> tuple[list[MinePr], set[int]]:
    """(自分の番の PR の並び, limited の番号の集合) を返す。env は gh のアカウントを替えるときだけ渡す（GH_TOKEN 入り）。None はこの
    プロセスの環境のまま。limited が番号の並びでなければ読めないとして止める（無いのを空と読むと、取りこぼしの上の判定で会話を閉じる）。"""
    argv = [sys.executable, str(WHOSE_TURN), "--repo", repo, "--json"]
    p = runner(argv, env=env)
    try:
        out = json.loads(p.stdout) if p.returncode == 0 else None
    except ValueError:
        out = None
    if not isinstance(out, dict) or out.get("schema") != jsonio.SCHEMA_VERSION:
        raise PrsError(f"whose-turn --json（{repo}）が読めない: {(p.stderr or p.stdout).strip()[:300]}")
    limited = out.get("limited")
    if not isinstance(limited, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in limited):
        raise PrsError(f"whose-turn --json（{repo}）の limited が番号の並びでない: {limited!r}"[:300])
    return _mine_prs(repo, out.get("prs")), set(limited)


def _mine_prs(repo: str, prs: object) -> list[MinePr]:
    """whose-turn の prs を、番号を持つ物の並びと確かめて返す。違えば、並びを空と読ませないために読めないとして止める。"""
    if not isinstance(prs, list) or not all(isinstance(p, dict) and isinstance(p.get("number"), int) for p in prs):
        raise PrsError(f"whose-turn --json（{repo}）の prs が PR の並びでない: {prs!r}"[:300])
    return typing.cast("list[MinePr]", prs)   # ほかのフィールドは、写しの正本の whose-turn が決める形


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    got, limited = read(a.repo)
    jsonio.dump({"prs": got, "limited": sorted(limited)}, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
