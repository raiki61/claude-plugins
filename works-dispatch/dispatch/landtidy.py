#!/usr/bin/env python3
"""--land が入れた後にする部署の片付け（landing.py から分けた）。入れた部署と、前の --land が残した部署を畳む tidy と、その見立てを出す foresee と、どの worktree も
開いていない、メインブランチに入ったローカルのブランチを消して（clean.stale_branches）出す行 branch_line（--clean も使う）を持つ。流れの順（landing.py）は持たない。"""

from __future__ import annotations

import dataclasses
import os
import typing
from collections.abc import Callable

from ports import chat
import gitx
from nodes import clean, provision

if typing.TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    import config
    import landplace
    from cleantypes import DeptRow, Removed, SweptBranch
    from porttypes import Place
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Fold:
    """部署を片付けられるかの決め手。cfg は dispatch の設定（会話を引くアカウント）、rows は設定と worktree の並びから部署の行を読む関数
    （cleans._department_rows）、reasons は行の残す訳を人に見せる文（cleans.DEPT_REASONS）。--clean と同じ決め方を --land に渡す物なので、
    揃えて替わる。"""

    cfg: config.Config
    rows: Callable[[config.Config, config.Repo, Ports, Sequence[Place]], tuple[list[DeptRow], list[str]]]
    reasons: Mapping[str, str]


def _survey(fold: Fold, ports: Ports, dept: landplace.Dept) -> tuple[DeptRow | None, Iterator[DeptRow]]:
    """部署の行を読み、注記を出す。(入れた部署 dept の行〔候補に無ければ None〕, 前の --land が残した部署〔印 company.landed の有る部署〕の
    うち片付けられる行を順に読む物)。"""
    all_rows, notes = fold.rows(fold.cfg, dept.repo, ports, dept.found)
    for n in notes:
        print(n)
    me = os.path.realpath(dept.path)
    row = next((r for r in all_rows if os.path.realpath(r["path"]) == me), None)
    left = (r for r in all_rows if os.path.realpath(r["path"]) != me and r["removable"] and ports.attrs(r["path"]).landed)
    return row, left


def _who(r: DeptRow) -> str:
    return r["name"] or r["branch"] or r["path"]


def tidy(fold: Fold, ports: Ports, dept: landplace.Dept, landed: str) -> int:
    """入れた部署を片付ける（--clean の部署の決まりと部品）。片付けられない畳む部署には、入れた印 company.landed（入れた commit）を
    書いて残す。前の --land が残した部署（印の有る部署）も、片付けられる形になっていれば片付ける。終わりの値は入れた部署の分だけ。"""
    row, left = _survey(fold, ports, dept)
    code = _tidy_own(fold.reasons, ports, dept, row, landed)
    for r in left:
        got = _retire_place(dept.repo, ports, r)
        print(f"前の --land で残した部署 {_who(r)} を片付けた" if got["removed"]
              else f"前の --land で残した部署 {_who(r)} を片付けられなかった: {got['detail']}")
    for swept in clean.stale_branches(dept.source, True, ports.git):
        print(branch_line(swept))
    return code


def foresee(fold: Fold, ports: Ports, dept: landplace.Dept) -> None:
    """tidy が片付ける物と残す物の見立てを出す（印を書かず、片付けない）。"""
    row, left = _survey(fold, ports, dept)
    print(_planned(row, fold.reasons))
    for r in left:
        print(f"前の --land で残した部署 {_who(r)} も片付ける")
    print("入れた後、入れたブランチを origin から消す（origin の先頭が入れる commit の祖先で、関わる開いた PR が無ければ）")
    for swept in clean.stale_branches(dept.source, False, ports.git):
        print(branch_line(swept))


def _retire_place(repo: config.Repo, ports: Ports, r: DeptRow) -> Removed:
    """部署の場所 1 つを畳む（clean.retire）。"""
    return clean.retire(r, repo.source, provision.label(repo, r["branch"]), clean.Removers(ports.term, ports.git, chat, ports.account_env))


NOT_LISTED = ("片付けの候補にならない。会話の属性 company.session も company.job も無い部署は、部署の会話の中から --done を打つと id が"
              "書かれる")


def _kept(row: DeptRow, reasons: Mapping[str, str]) -> str:
    """片付けられない部署の行 row の、残す訳の文。"""
    assert row["reason"] is not None   # 片付けられない行はいつも訳を持つ（clean.departments）
    return reasons[row["reason"]]


def _planned(row: DeptRow | None, reasons: Mapping[str, str]) -> str:
    """空打ちで、部署の行 row の部署をどうするかの行。"""
    if row is None:
        return f"部署は残す（{NOT_LISTED}）"
    if row["removable"]:
        return "入れた後、部署を片付ける（--clean と同じ部品）"
    if row["reason"] == "persistent":
        return f"部署は残す（{_kept(row, reasons)}）"
    return f"部署は残し、入れた印（company.landed）を書く（{_kept(row, reasons)}）"


def _retire_own(repo: config.Repo, ports: Ports, row: DeptRow) -> int:
    """入れた部署を片付ける。終わりの値（片付けられなければ 1）。"""
    got = _retire_place(repo, ports, row)
    print("部署を片付けた" if got["removed"] else f"部署を片付けられなかった: {got['detail']}")
    return 0 if got["removed"] else 1


def _mark_landed(ports: Ports, dept: landplace.Dept, why: str, landed: str) -> None:
    """今は片付けられない部署に入れた印（company.landed）を書き、残した訳 why と後の片付き方を出す。"""
    try:
        provision.mark(dept.path, dept.source, {"landed": landed}, ports.git)
        later = "片付けられる形になれば（会話が止まった後など）、次の --land（どの部署でも）か --clean --apply が片付ける"
    except (gitx.GitError, OSError) as e:
        later = f"入れた印を書けなかった（{e}）ので、次の --land は拾わない。片付けられる形になれば --clean --apply で片付ける"
    print(f"部署は残した（{why}）。{later}")


def _tidy_own(reasons: Mapping[str, str], ports: Ports, dept: landplace.Dept, row: DeptRow | None, landed: str) -> int:
    """tidy の入れた部署自身の分。片付ける・残す・入れた印を書く。終わりの値（片付けられなければ 1）。"""
    if row is None:
        print(f"部署は残した（{NOT_LISTED}）")
    elif row["removable"]:
        return _retire_own(dept.repo, ports, row)
    elif row["reason"] == "persistent":
        # always の部署は作業場を残す。入れたブランチは、部署が次のタスクでブランチを移った後に、どの worktree も開いていない、メインブランチに
        # 入ったブランチとして消える（clean.stale_branches）
        print(f"部署は残した（{_kept(row, reasons)}）。入れたブランチは、部署が次のブランチに移った後の --land か --clean --apply が消す")
    else:
        _mark_landed(ports, dept, _kept(row, reasons), landed)
    return 0


SWEEP_SAID = {"deleted": "消した", "would": "消せる", "moved": "並べた後に先頭が動いたので残した", "failed": "git が断った（次に回す）"}


def branch_line(r: SweptBranch) -> str:
    """clean.stale_branches の 1 行を人に見せる 1 行。"""
    return f"作業場の無いローカルのブランチ {r['branch']}（中身はメインブランチに在る）: {SWEEP_SAID[r['status']]}"
