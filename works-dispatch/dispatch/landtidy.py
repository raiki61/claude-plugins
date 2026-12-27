#!/usr/bin/env python3
"""--land が入れた後にする部署の片付け（landing.py から分けた）。入れた部署と、前の --land が残した部署を畳む tidy と、どの worktree も
開いていない、メインブランチに入ったローカルのブランチを消して（clean.stale_branches）出す行 branch_line（--clean も使う）を持つ。流れの順（landing.py）は持たない。"""

import os

from ports import chat
import gitx
from nodes import clean, provision


def tidy(cfg, repo, ports, found, path, rows, reasons, landed, dry_run=False):
    """入れた部署を片付ける（--clean の部署の決まりと部品）。片付けられない畳む部署には、入れた印 company.landed（入れた commit）を
    書いて残す。前の --land が残した部署（印の有る部署）も、片付けられる形になっていれば片付ける。終わりの値は入れた部署の分だけ。
    dry_run なら、片付けるか残すかの見立てを出すだけ（印を書かず、片付けない）。"""
    notes = []
    all_rows = rows(cfg, repo, ports, found, notes)
    for n in notes:
        print(n)
    me = os.path.realpath(path)
    row = next((r for r in all_rows if os.path.realpath(r["path"]) == me), None)
    code = _tidy_own(repo, ports, path, row, reasons, landed, dry_run)
    for r in all_rows:
        if os.path.realpath(r["path"]) == me or not r["removable"] or not ports.attrs(r["path"]).get("landed"):
            continue
        who = r["name"] or r["branch"] or r["path"]
        if dry_run:
            print(f"前の --land で残した部署 {who} も片付ける")
            continue
        got = _retire_place(repo, ports, r)
        print(f"前の --land で残した部署 {who} を片付けた" if got["removed"]
              else f"前の --land で残した部署 {who} を片付けられなかった: {got['detail']}")
    if dry_run:
        print("入れた後、入れたブランチを origin から消す（origin の先頭が入れる commit の祖先で、関わる開いた PR が無ければ）")
    for r in clean.stale_branches(repo.source, not dry_run, ports.git):
        print(branch_line(r))
    return code


def _retire_place(repo, ports, r):
    """部署の場所 1 つを畳む（clean.retire）。"""
    return clean.retire(r, repo.source, provision.label(repo, r["branch"]), clean.Removers(ports.term, ports.git, chat, ports.account_env))


def _planned(row, reasons):
    """空打ちで、部署の行 row の部署をどうするかの行。"""
    if row["removable"]:
        return "入れた後、部署を片付ける（--clean と同じ部品）"
    if row["reason"] == "persistent":
        return f"部署は残す（{reasons[row['reason']]}）"
    return f"部署は残し、入れた印（company.landed）を書く（{reasons[row['reason']]}）"


def _retire_own(repo, ports, row):
    """入れた部署を片付ける。終わりの値（片付けられなければ 1）。"""
    got = _retire_place(repo, ports, row)
    print("部署を片付けた" if got["removed"] else f"部署を片付けられなかった: {got['detail']}")
    return 0 if got["removed"] else 1


def _mark_landed(repo, ports, path, row, reasons, landed):
    """今は片付けられない部署に入れた印（company.landed）を書き、残した訳と後の片付き方を出す。"""
    try:
        provision.mark(path, repo.source, {"landed": landed}, ports.git)
        later = "片付けられる形になれば（会話が止まった後など）、次の --land（どの部署でも）か --clean --apply が片付ける"
    except (gitx.GitError, OSError) as e:
        later = f"入れた印を書けなかった（{e}）ので、次の --land は拾わない。片付けられる形になれば --clean --apply で片付ける"
    print(f"部署は残した（{reasons[row['reason']]}）。{later}")


def _tidy_own(repo, ports, path, row, reasons, landed, dry_run):
    """tidy の入れた部署自身の分。片付ける・残す・入れた印を書く。終わりの値（片付けられなければ 1）。"""
    if row is None:
        print(f"部署は残{'す' if dry_run else 'した'}（片付けの候補にならない。会話の属性 company.session も company.job も無い部署は、部署の会話の中から --done を打つと id が書かれる）")
    elif dry_run:
        print(_planned(row, reasons))
    elif row["removable"]:
        return _retire_own(repo, ports, row)
    elif row["reason"] == "persistent":
        # always の部署は作業場を残す。入れたブランチは、部署が次のタスクでブランチを移った後に、どの worktree も開いていない、メインブランチに
        # 入ったブランチとして消える（clean.stale_branches）
        print(f"部署は残した（{reasons[row['reason']]}）。入れたブランチは、部署が次のブランチに移った後の --land か --clean --apply が消す")
    else:
        _mark_landed(repo, ports, path, row, reasons, landed)
    return 0


SWEEP_SAID = {"deleted": "消した", "would": "消せる", "moved": "並べた後に先頭が動いたので残した", "failed": "git が断った（次に回す）"}


def branch_line(r):
    """clean.stale_branches の 1 行を人に見せる 1 行。"""
    return f"作業場の無いローカルのブランチ {r['branch']}（中身はメインブランチに在る）: {SWEEP_SAID[r['status']]}"
