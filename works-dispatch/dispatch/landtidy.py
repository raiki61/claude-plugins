#!/usr/bin/env python3
"""--land が入れた後にする部署の片付け（landing.py から分けた）。入れた部署と、前の --land が残した部署を畳む tidy と、always の部署の
入れ終えたブランチを消す sweep_branches（--clean も使う）を持つ。流れの順（landing.py）は持たない。"""

import json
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
    if not dry_run:
        for line in sweep_branches(repo, ports, found, apply=True):
            print(line)
    return code


def _retire_place(repo, ports, r):
    """部署の場所 1 つを畳む（clean.retire）。"""
    return clean.retire(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git, chat, ports.account_env)


def _tidy_own(repo, ports, path, row, reasons, landed, dry_run):
    """tidy の入れた部署自身の分。片付ける・残す・入れた印を書く。終わりの値（片付けられなければ 1）。"""
    if row is None:
        print(f"部署は残{'す' if dry_run else 'した'}（片付けの候補にならない。会話の属性 company.session も company.job も無い部署は、部署の会話の中から --done を打つと id が書かれる）")
    elif dry_run:
        if row["removable"]:
            print("入れた後、部署を片付ける（--clean と同じ部品）")
        elif row["reason"] == "persistent":
            print(f"部署は残す（{reasons[row['reason']]}）")
        else:
            print(f"部署は残し、入れた印（company.landed）を書く（{reasons[row['reason']]}）")
    elif row["removable"]:
        got = _retire_place(repo, ports, row)
        print("部署を片付けた" if got["removed"] else f"部署を片付けられなかった: {got['detail']}")
        return 0 if got["removed"] else 1
    elif row["reason"] == "persistent":
        print(f"部署は残した（{reasons[row['reason']]}）。{_mark_persistent(repo, ports, path, row, landed)}")
    else:
        try:
            provision.mark(path, repo.source, {"landed": landed}, ports.git)
            later = "片付けられる形になれば（会話が止まった後など）、次の --land（どの部署でも）か --clean --apply が片付ける"
        except (gitx.GitError, OSError) as e:
            later = f"入れた印を書けなかった（{e}）ので、次の --land は拾わない。片付けられる形になれば --clean --apply で片付ける"
        print(f"部署は残した（{reasons[row['reason']]}）。{later}")
    return 0


def _mark_persistent(repo, ports, path, row, landed):
    """always の部署に、入れたブランチと commit を書く。報告に添える「あとで」の文。"""
    # always の部署は作業場を残す。入れたブランチは、部署が次のタスクでブランチを移った後に消す（sweep_branches）ので、ブランチと入れた commit を書く
    later = "入れたブランチは、部署が次のブランチに移った後の --land か --clean --apply が消す"
    if row["branch"]:
        try:
            # 書くのは部署のブランチの先頭（束で入れたときは、メインブランチの側の写しが部署のブランチの先頭と違う）。
            # ゲートを待つ間に部署が commit を足していれば、先頭は入れた物に含まれない。書くと、入っていない commit ごとブランチが消える
            tip = ports.git.rev(path, "HEAD")
            if ports.git.is_ancestor(path, tip, landed):
                landed_map = {**clean.landed_of(ports.attrs(path), strict=True), row["branch"]: tip}
                provision.mark(path, repo.source, {clean.LANDED_BRANCHES: json.dumps(landed_map, ensure_ascii=False)}, ports.git)
            else:
                later = f"ブランチ {row['branch']} に入れた後の commit が在るので、入れたブランチとは書かない（続きを入れれば消える）"
        except (gitx.GitError, OSError) as e:
            later = f"入れたブランチを書けなかった（{e}）ので、ローカルのブランチ {row['branch']} は手で消す"
    return later


SWEEP_SAID = {"deleted": "消した", "open": "まだ開いている（部署が次のブランチに移った後に消す）", "would": "消せる",
              "moved": "入れた後に commit が有るので消さず、記録から外した", "failed": "git が断った（次に回す）"}


def sweep_branches(repo, ports, found, apply):
    """always の部署が入れ終えた前のローカルのブランチを消し（clean.sweep_landed）、残す物を属性に書き戻す。出す行の並び。"""
    rows = clean.sweep_landed(found, ports.attrs, repo.source, apply, ports.git)
    out, written = [], set()
    for r in rows:
        if r["status"] != "open":
            out.append(f"always の部署 {r['name'] or r['path']} の入れ終えたブランチ {r['branch']}: {SWEEP_SAID[r['status']]}")
        if apply and r["path"] not in written:
            try:
                if clean.landed_of(ports.attrs(r["path"]), strict=True) == r["keep"]:
                    continue
                written.add(r["path"])
                provision.mark(r["path"], repo.source,
                               {clean.LANDED_BRANCHES: json.dumps(r["keep"], ensure_ascii=False) if r["keep"] else None}, ports.git)
            except (gitx.GitError, OSError) as e:
                out.append(f"always の部署 {r['name'] or r['path']} の入れたブランチの記録を書き戻せなかった（{e}）")
    return out
