#!/usr/bin/env python3
"""prs ノード: 自分の番の PR を集め、番号で名指した PR の自分の役割を読む（設計書のセクション 2 の 1）。外には書かない。

attention の whose-turn を works-dispatch へ写した `vendor/whose-turn/whose-turn.py`（読む部品の lib/ も同じ並びで写す）を `--json` で走らせ、「自分の番」のセクションの PR を全部取る。
集合と並びは whose-turn の報告と同じ。写しは scripts/shared-copies.py が正本と同じかを見張る。
名指した PR の役割（roles）も、同じ whose-turn.py の `--role` で取る。「自分の PR か」の決まり（作者か、担当として受けた人か）を whose-turn の
1 か所だけに持ち、一覧の道と --pr の道で答えを割らないため。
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
    from collections.abc import Mapping, Sequence
    from kit.cmdrun import Runner
    from porttypes import MinePr

WHOSE_TURN = pathlib.Path(__file__).resolve().parent.parent / "vendor" / "whose-turn" / "whose-turn.py"


class PrsError(Exception):
    pass


_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


def read(repo: str, runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> tuple[list[MinePr], set[int]]:
    """(自分の番の PR の並び, limited の番号の集合) を返す。env は gh のアカウントを替えるときだけ渡す（GH_TOKEN 入り）。None はこの
    プロセスの環境のまま。limited が番号の並びでなければ読めないとして止める（無いのを空と読むと、取りこぼしの上の判定で会話を閉じる）。"""
    out = _whose_turn(repo, ["--json"], runner, env)
    limited = out.get("limited")
    if not isinstance(limited, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in limited):
        raise PrsError(f"whose-turn --json（{repo}）の limited が番号の並びでない: {limited!r}"[:300])
    return _mine_prs(repo, out.get("prs")), set(limited)


def roles(repo: str, numbers: Sequence[int], runner: Runner = _default_runner, env: Mapping[str, str] | None = None) -> dict[int, str]:
    """番号の PR ごとの、自分の役割（一覧の PR の role と同じ値で、同じ決め方。閉じた PR でも読める）。
    1 件でも欠けたら読めないとして止める（欠けを「自分の PR でない」と読ませない）。"""
    out = _whose_turn(repo, [x for n in numbers for x in ("--role", str(n))], runner, env)
    listed = out.get("roles")
    got: dict[int, str] = {x["number"]: x["role"] for x in (listed if isinstance(listed, list) else ())
                           if isinstance(x, dict) and isinstance(x.get("number"), int) and isinstance(x.get("role"), str)}
    if not set(numbers) <= set(got):
        raise PrsError(f"whose-turn --role（{repo}）の roles に、名指した PR の役割が揃っていない: {listed!r}"[:300])
    return got


def _whose_turn(repo: str, args: Sequence[str], runner: Runner, env: Mapping[str, str] | None) -> dict[str, typing.Any]:
    """写した whose-turn を走らせた答えの JSON。失敗したか形が違えば PrsError。"""
    p = runner([sys.executable, str(WHOSE_TURN), "--repo", repo, *args], env=env)
    try:
        out = json.loads(p.stdout) if p.returncode == 0 else None
    except ValueError:
        out = None
    if not isinstance(out, dict) or out.get("schema") != jsonio.SCHEMA_VERSION:
        raise PrsError(f"whose-turn {args[0]}（{repo}）が読めない: {(p.stderr or p.stdout).strip()[:300]}")
    return out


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
