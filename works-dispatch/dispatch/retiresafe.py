"""畳む部署の成果が、部署を消しても残るか（部署の先頭を、ローカルのほかのブランチか origin のブランチが持つか）の見分け。--retire（retire.py）が
止める前と消す直前に、--clean の一覧（cleans.py）が残す訳に添える在りかに使う。何も消さない（ローカルに無い origin の先頭を取るだけ）。
"""

from __future__ import annotations

import typing

import gitx

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from gittypes import Git
    from cleantypes import CleanRow
    from wiring import Ports


# 部署の行の残す訳のうち、部署の先頭をローカルのほかのブランチが持てば失う物が無い物（kept_here）
HELD = ("unpushed", "not_merged", "no_branch")


def kept_here(row: CleanRow, ports: Ports) -> list[str]:
    """部署の行（reason が HELD のどれか）の先頭を、部署のブランチのほかにローカルのブランチ（控えの backup/<ブランチ> など）が持っていれば、
    そのブランチの名前の並び。持たない・ほかの訳で残す・未コミットの変更か git に足していないファイルか部署のブランチの stash が在るなら空。
    --retire が消すのは作業場と部署のブランチだけなので、ほかのブランチが先頭を持てば、ローカルにしか無い commit も消えない（2026-11-01、
    example-app の試作の部署 trial-ci。持ち主が控えのブランチを作ってから --retire を打ったが、ローカルにしか無い commit で残った。
    タスク番号 bc8c0b。持ち主の決め 2026-11-03、タスク番号 d70b23）。--clean の一覧と --done は今までどおり残す（控えを作ったと決めたのは人なので、
    人が打つ --retire だけで畳む）。"""
    head = row.get("pr_head")
    if row.get("reason") not in HELD or not head:
        return []
    path, branch = row["path"], row.get("branch")
    if not ports.is_clean(path) or ports.git.stashed(path, branch or "(no branch)"):
        return []
    return ports.git.holding_branches(path, head, branch)


def on_origin(row: CleanRow, g: Git, merged: Sequence[tuple[int, str]] = ()) -> tuple[str | None, str | None]:
    """メインブランチに入っていない部署の行（reason が not_merged）の先頭が、origin のどれかのブランチに在るか（parked_on。merged は
    leftovers.merged_into の並び）。(ブランチ, None) か (None, 残す訳)。ローカルの origin/* の控えは古いことがあるので、origin に問い合わせる。"""
    branch = row["branch"]
    try:
        there = parked_on(row["path"], row["pr_head"], branch, g, merged)
    except gitx.GitError as e:
        return None, f"ブランチがメインブランチに入っておらず、origin のブランチを読めない（{e}）"
    if there:
        return there, None
    return None, (f"ブランチがメインブランチに入っておらず、origin のどのブランチにもローカルのブランチの先頭 {(row['pr_head'] or '-')[:9]} が無い"
                  + f"。入れずに畳むなら、git push origin {branch} でローカルのブランチの先頭を origin に残してから打ち直す")


def main_of(path: str, g: Git) -> str | None:
    """既定のブランチの名前。読めなければ None。"""
    try:
        return g.default_branch(path)
    except gitx.GitError:
        return None


def parked_on(path: str, sha: str | None, branch: str | None, g: Git, merged: Sequence[tuple[int, str]] = ()) -> str | None:
    """部署の先頭 sha を持つ origin のブランチ（先頭か、その祖先に sha が在る）。部署のブランチ branch が同じ先頭で在れば、それを先に
    返す。ほかはブランチの名前の順で、メインブランチは最後。無ければ None。origin を読めなければ GitError。ローカルに無い先頭は取ってから比べる（書く口）。
    部署の PR が main でなくほかの部署のブランチに入り（積み重ねた PR）、GitHub が head のブランチを消しても、成果はそのブランチに
    残る（2026-10-29、example-app の #2240 が feat/base-docs に入り、--retire が push を求めた。タスク番号 5f175e）。
    squash で入った形（sha がどこからも辿れない）は、merged（leftovers.merged_into の (PR の番号, マージ先のブランチ) の並び）のマージ先が
    origin に在れば、そのブランチを返す（2026-11-01、example-app の #2280 が feat/base に squash で入り、
    --retire が push を求めた。タスク番号 bc8c0b）。"""
    heads = g.remote_heads(path)
    if not sha:
        return None
    if branch and heads.get(branch) == sha:
        return branch
    missing = sorted(b for b, top in heads.items() if not g.rev(path, top))
    if missing:
        g.fetch_heads(path, missing)
    main = g.default_branch(path)   # メインブランチは最後に見る（ローカルの origin/main の控えが古いと、入った部署もここへ来る）
    return (next((b for b in sorted(heads, key=lambda b: (b == main, b))
                  if g.rev(path, heads[b]) and g.is_ancestor(path, sha, heads[b])), None)
            or next((base for _, base in merged if base in heads), None))
