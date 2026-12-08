"""一覧の回で、会話を終える・閉じた PR と自分の番でない PR の場所を片付ける部品。catchups.py（PR と issue を開く回）が呼ぶ。
閉じた PR の場所の片付け（tidy）、自分の番でなくなった PR の会話を終えて作業場を閉じる（step_back）、会話を 1 つ終える（end_conversation）。
部署の窓を閉じる部品は catchup_depts.py、会話を開いて送る部品は catchup_open.py が持つ。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。
"""

import os

import catchup_depts
import cleans
from nodes import clean, provision, sessions, turn
from ports import chat, term


def pane_at(h, path):
    """作業フォルダがちょうど path で、herdr が Claude Code の会話を見ているペインの ID（無ければ None）。読めなければ HerdrError。"""
    return next((p["pane_id"] for p in h.panes()
                 if p.get("agent") == chat.AGENT and os.path.realpath(p.get("cwd") or "") == os.path.realpath(path)), None)


def end_conversation(ports, path):
    """その場所の会話を終える（turn.close_session）。(closed か close_failed, 訳)。herdr に会話のペインが無ければ
    （会話が herdr の外の端末に居るなど）終えない。"""
    try:
        pane = pane_at(ports.term, path)
    except term.Error as e:
        return "close_failed", f"{term.NAME} のペインを読めない（{e}）"
    if not pane:
        return "close_failed", f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話は終えない）"
    got = turn.close_session(pane, ports.term)
    if got == turn.ATTACHED:
        return "close_failed", (f"ペイン {pane} は裏の会話を開いた attach の窓なので /exit を打たない"
                                "（/exit は attach だけを閉じ、窓に会話の一覧の画面が残る。部署の会話なら --retire で畳む）")
    return got, None if got == "closed" else f"ペイン {pane} の会話が /exit で終わらなかった"


def local_work(ports, path, branch, rec):
    """ローカルにしか無い作業が有るか。HEAD が前に送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物
    （ローカルで積んだ物でない）。"""
    return ports.stashed(path, branch) if rec["head"] and ports.head_sha(path) == rec["head"] else ports.unpushed(path)


def tidy(cfg, repo, ports, dry_run, found, turn_numbers=None, sent=None, limited=frozenset()):
    """閉じた PR（MERGED・CLOSED）のブランチの場所を片付ける（一覧で回すときだけ）。元の clone の linked worktree だけを見る（clean.candidates）。
    会話が 1 つだけ開いていて、手すきでローカルの作業も無ければ、会話を終え、会話の一覧を取り直して居ないことを確かめてから消す。
    作業中・会話が 2 つ以上・ローカルの作業の有る場所は残して名指す。返すのは報告の頭に置く行。読めない・終えられない物は、その場所の
    行にして続ける。
    開いている PR で自分の番（turn_numbers。whose-turn の一覧。読めなければ main がその前に止まる）でない物は、step_back で会話を終えて
    作業場を閉じる（worktree は残す）。limited（whose-turn の limited）に入った PR は閉じずに名指す。"""
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
    except chat.Error as e:
        return [f"片付けを飛ばした（開いている会話を読めない: {e}）"]
    sess = sessions.collect(listed, ports.branch, ports.origin)
    changed = cleans._changed(repo)
    rows = cleans._candidates(repo, ports, found, {x["cwd"] for x in sess if x["cwd"]}, changed)
    out = []
    for r in rows:
        if r["reason"] == "pr_open" and turn_numbers is not None and r["number"] not in turn_numbers:
            out += step_back(repo, ports, dry_run, r, sess, sent or {}, r["number"] in limited)
            continue
        line = _tidy_row(cfg, repo, ports, dry_run, r, sess, changed)
        if line:
            out.append(line)
    return out


def _tidy_row(cfg, repo, ports, dry_run, r, sess, changed):
    """tidy の閉じた PR の場所 1 つ分。報告の 1 行（触らない場所は None）。"""
    finished = r["state"] in clean.FINISHED
    if r["reason"] == "session" and finished:
        line, r = _tidy_session(cfg, ports, dry_run, r, sess, changed)
        if line:
            return line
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


def _tidy_session(cfg, ports, dry_run, r, sess, changed):
    """会話が開いている閉じた PR の場所で、会話を終える。(残す・終えた報告の行か None, 片付ける印を付けた r)。"""
    mine = catchup_depts.sessions_at(sess, r["path"])
    files = changed(r["path"])
    head = clean.in_pr(r["path"], r["pr_head"], ports.head_sha, ports.is_ancestor)
    local = (not ports.is_clean(r["path"]) or ports.stashed(r["path"], r["branch"]) or not head or files)
    if len(mine) > 1:
        return f"{cleans._where(r)}: 閉じた PR だが、会話が {len(mine)} つ開いているので残した", r
    if any(x["status"] != "idle" for x in mine) or local:
        return f"{cleans._where(r)}: 閉じた PR だが、会話が作業中かローカルの作業が有るので残した", r
    if dry_run:
        return f"{cleans._where(r)}: 閉じた PR なので、会話を終えて片付ける", r
    closed, why = end_conversation(ports, r["path"])
    if closed != "closed":
        return f"{cleans._where(r)}: 閉じた PR の会話を終えられなかったので残した（{why}）", r
    try:
        left = catchup_depts.sessions_at([s for acc in cfg.accounts for s in ports.list_sessions(acc.config_dir)], r["path"])
    except chat.Error as e:
        return f"{cleans._where(r)}: 会話を終えた後の一覧を読めないので残した（{e}）", r
    if left:
        return f"{cleans._where(r)}: 会話を終えた後も、その場所に会話が見えるので残した", r
    return None, {**r, "head": head, "removable": True, "reason": None}


def step_back(repo, ports, dry_run, r, sess, sent, limited=False):
    """自分の番でなくなった開いている PR の場所で、dispatch が開いた会話を終えて herdr の作業場を閉じる（worktree は残す。自分の番に戻れば、
    一覧の回が同じ場所に新しい会話を立てる）。送り直し（fresh.decide の refresh）と同じく、会話が 1 つだけで手すき・未コミットの変更も
    ローカルにしか無い commit も無いときだけ。加えて、dispatch が一覧の回で送った会話（控えに一覧の回の印が有り、会話の起動が送った時より前）
    だけを閉じる。持ち主が自分で開いた会話と、--pr・--issue で開いた会話と、印を書く前の版の控えの会話には触らず、触らない訳を報告の
    行に書く（_not_listed_why）。limited（whose-turn がその PR の材料を取り切れなかった）なら、自分の番でないという判定が取りこぼしの上に立つので閉じない。返すのは報告の行。"""
    rec = catchup_depts.sent_record(sent.get(catchup_depts.sent_key(repo, r["number"])))
    mine = catchup_depts.sessions_at(sess, r["path"])
    if not mine:
        return []
    why = _not_listed_why(rec, mine)
    if why:
        return [f"{cleans._where(r)}: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（{why}）"]
    if limited:
        return [f"{cleans._where(r)}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので会話を残した"]
    path = r["path"]
    local = local_work(ports, path, r["branch"], rec)
    if mine[0]["status"] != "idle" or not ports.is_clean(path) or local:
        return [f"{cleans._where(r)}: 自分の番でない PR だが、会話が作業中かローカルの作業が有るので会話を残した"]
    if dry_run:
        return [f"{cleans._where(r)}: 自分の番でない PR なので、会話を終えて作業場を閉じる（worktree は残す）"]
    closed, why = end_conversation(ports, path)
    if closed != "closed":
        return [f"{cleans._where(r)}: 自分の番でない PR の会話を終えられなかったので残した（{why}）"]
    rel = clean.release(repo.source, path, ports.term)
    if rel["status"] == "close_failed":
        return [f"{cleans._where(r)}: 自分の番でない PR の会話を終えたが、作業場を閉じられなかった（{rel['detail']}）"]
    if rel["status"] == "none":
        return [f"{cleans._where(r)}: 自分の番でない PR なので会話を終えた（{term.NAME} の作業場は開いていなかった）"]
    return [f"{cleans._where(r)}: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）"]


def _not_listed_why(rec, mine):
    """その場所の会話（mine。1 つ以上）が、dispatch が一覧の回で送った会話と言い切れない訳。言い切れれば None。
    持ち主に閉じない訳が見えるように、step_back が報告の行に書く（2026-10-20 に、前の版で送った会話が訳を出さずに残った）。"""
    if len(mine) > 1:
        return f"同じローカルに会話が {len(mine)} つ開いている"
    if not isinstance(rec["at"], (int, float)):
        return "送った記録が無い。持ち主が自分で開いた会話か"
    if rec["open_only"]:
        return "送った記録に一覧の回の印 via: listing が無い。--open-only で開いた会話（持ち主が会話で手で打つ）"
    if not rec["listed"]:
        return "送った記録に一覧の回の印 via: listing が無い。--pr・--issue で開いた会話か、印を書く前の版で送った会話"
    if not isinstance(mine[0]["started"], (int, float)):
        return "会話の起動の時刻が分からない"
    if mine[0]["started"] > rec["at"]:
        return "記録より後に起動された会話。持ち主が自分で開いた会話か"
    return None
