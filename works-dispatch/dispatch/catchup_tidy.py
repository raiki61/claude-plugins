"""一覧の回で、閉じた PR と自分の番でない PR の場所を片付ける部品。catchups.py（PR と issue を開く回）が呼ぶ。
PR の部署（prdept.open_pr が立てた、組み込みの役「PR」の部署）は、自分の番でなくなれば窓だけを閉じ（catchup_depts.step_back_departments。
会話と作業場は残す）、PR が閉じた・マージされたら --retire と同じ手で畳む（fold_pr_departments）。部署でない場所（前の版が開いた役の無い
会話の作業場など）は、閉じた PR の物だけを、会話が居なければ片付け、会話が居れば触らずに名指す（tidy）。
部署の窓を閉じる部品は catchup_depts.py、会話を開いて送る部品は catchup_open.py が持つ。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。2026-12-10 に、PR の会話を /exit で終える道を
部署の道（窓を閉じる・畳む）に替えた（attach の窓には /exit を打てず、閉じた PR の会話が残った。タスク 957fdb）。
"""

import argparse
import os

from kit import filex
import catchup_depts
import cleans
import config
import retire
from nodes import clean, provision, sessions, tree
from ports import chat, term


def pane_at(h, path):
    """作業フォルダがちょうど path で、herdr が Claude Code の会話を見ているペインの ID（無ければ None）。読めなければ HerdrError。"""
    return next((p["pane_id"] for p in h.panes()
                 if p.get("agent") == chat.AGENT and filex.same(p.get("cwd") or "", path)), None)


def busy_panes(h, place):
    """その場所の作業場のペインのうち、前でシェルでも裏の会話の attach の画面でもない物（clean.release が閉じるのを断る物。attach の画面は
    送り直しが先に閉じる）の ID の並び。読めなければ term.Error。"""
    return [x["pane_id"] for x in h.panes() if place.get("workspace") and x.get("workspace_id") == place["workspace"]
            and not h.shell_in_front(x["pane_id"]) and not chat.attach_view(h.foreground(x["pane_id"]))]


def local_work(ports, path, branch, rec):
    """ローカルにしか無い作業が有るか。HEAD が前に送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物
    （ローカルで積んだ物でない）。"""
    return ports.stashed(path, branch) if rec["head"] and ports.head_sha(path) == rec["head"] else ports.unpushed(path)


def tidy(a, cfg, repo, ports, found, turn_numbers, limited=frozenset()):
    """一覧の回の片付け。返すのは報告の頭に置く行。読めない・畳めない物は、その場所の行にして続ける。
    - PR の部署: 自分の番（turn_numbers。whose-turn の一覧）に居ない開いている PR の物は窓を閉じ、閉じた・マージ済みの PR の物は畳む。
      limited（whose-turn がその PR の材料を取り切れなかった）の PR の部署は窓を閉じない。
    - 部署でない場所（found のうち PR の部署でない物。作業の部署は呼ぶ側が外した）: 閉じた PR（MERGED・CLOSED）の物を片付ける
      （元の clone の linked worktree だけ。clean.candidates）。会話が居る場所・ローカルの作業の有る場所は残して名指す。"""
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
    except chat.Error as e:
        return [f"片付けを飛ばした（開いている会話を読めない: {e}）"]
    rows = catchup_depts.department_worktrees(found, ports, repo.source, pr=True)
    names = {x["branch"]: name for x, name in rows if x.get("branch")}
    depts = [x for x, _ in rows if x.get("branch")]
    out = catchup_depts.step_back_departments(cfg, repo, ports, a.dry_run, depts, names, turn_numbers, limited)
    out += fold_pr_departments(a, repo, ports, depts, names, [s for items in listed.values() for s in items])
    taken = {x["path"] for x, _ in rows}
    sess = sessions.collect(listed, ports.branch, ports.origin)
    changed = cleans._changed(repo)
    plain = [p for p in found if p.get("path") not in taken]
    for r in cleans._candidates(repo, ports, plain, {x["cwd"] for x in sess if x["cwd"]}, changed):
        line = _tidy_row(repo, ports, a.dry_run, r)
        if line:
            out.append(line)
    return out


def _tidy_row(repo, ports, dry_run, r):
    """tidy の部署でない閉じた PR の場所 1 つ分。報告の 1 行（触らない場所は None）。"""
    finished = r["state"] in clean.FINISHED
    if r["reason"] == "session" and finished:
        # 部署の会話でない会話（前の版が開いた役の無い会話・持ち主が自分で開いた会話）は、止めてよいかを決められないので終えない
        return f"{cleans._where(r)}: 閉じた PR だが、部署でない会話が開いているので残した（会話を閉じれば、次の回に片付ける）"
    if finished and r["reason"] in ("dirty", "unpushed"):
        return f"{cleans._where(r)}: 閉じた PR だが、ローカルの作業が有るので残した"
    if finished and r["reason"] == "local_files":
        return f"{cleans._where(r)}: 閉じた PR だが、写したファイルが写し元と違うので残した: {', '.join(r['files'])}"
    if not r["removable"]:
        return None
    if dry_run:
        return f"{cleans._where(r)}: 閉じた PR なので片付ける"
    got = clean.remove(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git)
    return f"{cleans._where(r)}: " + ("片付けた" if got["removed"] and got["branch_deleted"] else
                                   f"片付けた（{got['detail']}）" if got["removed"] else f"片付けられなかった（{got['detail']}）")


def fold_pr_departments(a, repo, ports, places, names, listed):
    """PR が閉じた・マージされた PR の部署（places。PR の部署の場所のうちブランチを開いている物、names は {ブランチ: 部署の名前}）を、
    --retire と同じ手（retire.retire）で畳む。会話が作業中か回答待ち・順番待ち・未コミットの変更・ローカルにしか無い commit
    （catchup_depts._department_busy）・窓の入力フィールドの打ちかけの字・同じ場所の部署のほかの会話の在る部署は残して名指す。
    PR の無いブランチ（PR を出す前の issue の部署）と開いている PR の部署は触らない。返すのは報告の行。"""
    out = []
    # 宛先の会社は --ask と待ち受けと同じ名前（会社の形の name、無ければフォルダの名前。tree.company_name）
    company = tree.company_name(repo.source, tree.read_info(repo.source, config.folder_of(a.config, os.environ), ports.git))
    for p in sorted(places, key=lambda p: p["path"]):
        line = _fold_pr_one(a, repo, ports, p, names[p["branch"]], company, listed)
        if line:
            out.append(line)
    return out


def _fold_pr_one(a, repo, ports, p, name, company, listed):
    """fold_pr_departments の部署 1 つ分。報告の 1 行（PR の無いブランチと開いている PR の部署は None）。"""
    try:
        got = ports.pr_for_branch(repo, p["branch"])
    except clean.Unknown as e:
        return f"部署「{name}」: ブランチの PR を読めないので畳まない（{e}）"
    if not got or got.get("state") not in clean.FINISHED:
        return None
    where = f"#{got['number']} 部署「{name}」"
    try:
        attrs = ports.attrs(p["path"])
        mine = catchup_depts.sessions_at(listed, p["path"])
        other = [s.get("sessionId") or "?" for s in mine if s.get("sessionId") != attrs.get("session")]
        why = (catchup_depts._department_busy(ports, p["path"], mine, landed=lambda: True)
               or catchup_depts._typing(ports, p.get("workspace"))
               or (other and f"同じ場所に部署の会話のほかの会話（{', '.join(other)}）が開いている"))
    except (OSError, term.Error) as e:
        why = f"畳んでよいかを読めない（{e}）"
    if why:
        return f"{where}: 閉じた PR だが、{why}ので畳まない（畳むなら --retire '{company}/{name}'）"
    if a.dry_run:
        return f"{where}: 閉じた PR なので、部署を畳む（--retire と同じ手）"
    rc, said = catchup_depts._quiet(retire.retire, argparse.Namespace(**{**vars(a), "retire": f"{company}/{name}"}), ports,
                                    repo.source, cleans._department_rows, cleans.DEPT_REASONS)
    return f"{where}: " + ("閉じた PR なので、部署を畳んだ" if rc == 0 else f"閉じた PR だが、部署を畳めなかった（{said}）")
