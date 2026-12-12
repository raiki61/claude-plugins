"""片付け（入口の dispatch.py --clean）。元の clone の linked worktree のうち消してよいものを並べ、--apply を付けた時だけ消す（nodes/clean.py）。
部署の一覧（_department_rows）と消さない訳（DEPT_REASONS）は、部署を畳む --retire と PR を開く回の片付けも使う。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import os

import cleankeep
import config
import endings
import ghx
import gitx
import landtidy
import retire
import retirelost
import wakenames
import wakequeue
import wakestate
from nodes import clean, deliver, provision, tools
from ports import chat, term


def _candidates(repo, ports, found, cwds, changed):
    """閉じた PR の場所の片付けの候補（clean.candidates）。"""
    return clean.candidates(found, lambda b: ports.pr_for_branch(repo, b), cwds, ports.is_clean, ports.stashed, ports.head_sha,
                            source=repo.source, changed=changed, is_ancestor=ports.is_ancestor)


def _where(r):
    return f"#{r['number']} {r['branch']}" if r["number"] is not None else f"- {r['branch'] or '（ブランチ無し）'}"


def _changed(repo):
    return lambda path: clean.changed_copies(path, config.copy_root(repo), repo.copy_files)


def _department_rows(cfg, repo, ports, found, notes, assume_stopped=()):
    """部署（--task が立てた worktree）の片付けの候補（clean.departments）。会話は全アカウントの一覧（終わった物も）で引く。
    メインブランチは origin の既定のブランチのローカルの控え。ブランチが入ったかは endings.landed で見る（マージ済みの PR も入ったとみなす）。
    読めなければ、部署は並べない（消さない側に倒す）。assume_stopped の会話の id
    （sessionId か短い id）は、止まった物とみなす（--retire が、止める前に会話のほかに残す訳が無いかを見る）。"""
    try:
        listed = {acc.name: (acc, ports.list_sessions(acc.config_dir, include_done=True)) for acc in cfg.accounts}
        main = ports.default_branch(repo)
    except (chat.Error, ghx.GhError, gitx.GitError) as e:
        notes.append(f"部署の片付けを飛ばした（会話の一覧か既定のブランチを読めない: {e}）")
        return []
    look = _DeptLookup(ports, listed, main, assume_stopped)
    return clean.departments(found, ports.attrs, look.session_of, ports.is_clean,
                             lambda path: ports.unpushed(path, landed=lambda: look.kept_on_github(path)), look.landed, ports.head_sha,
                             source=repo.source, queued=look.queued, waiting=look.waiting, talks=look.talks())


class _DeptLookup:
    """_department_rows が clean.departments へ渡す引き方（会話・順番待ち・入ったか）。gh に問う物は部署の場所ごとに控える。"""

    def __init__(self, ports, listed, main, assume_stopped):
        self.ports, self.listed, self.main, self.assume_stopped = ports, listed, main, assume_stopped
        self.merged, self.into = {}, {}

    def entry(self, acc, s):
        return {**s, "config_dir": acc.config_dir,
                **({"state": "stopped"} if {s.get("sessionId"), s.get("id")} & set(self.assume_stopped) else {})}

    def session_of(self, attrs, path):
        if attrs.get("session"):
            return next((self.entry(acc, s) for acc, items in self.listed.values() for s in items if s.get("sessionId") == attrs["session"]), None)
        # 長い id（company.session）が無い部署は、短い id（company.job。会話の一覧の id）で引く。job は前の裏の会話のまま残りうるので、
        # 部署の場所でほかの会話が動いていればそちらを返す（動いているとみなして畳まない）
        here = [self.entry(acc, s) for acc, items in self.listed.values() for s in items
                if s.get("cwd") and os.path.realpath(s["cwd"]) == os.path.realpath(path)]
        live = [s for s in here if not clean.ended(s)]
        return next(iter(live), None) or next((s for s in here if s.get("id") == attrs.get("job")), None)

    def talks(self):
        # 全アカウントの会話（終わった物も）。clean.departments が部署の前の会話（--move で前のアカウントに止めて残した物）を引く
        return [self.entry(acc, s) for acc, items in self.listed.values() for s in items]

    def queued(self, path):
        ports = self.ports
        common, place = ports.git.common_dir(path), ports.git.git_dir(path)
        return bool(common and place and wakequeue.queued(deliver.inbox_of(common), place))

    def landed(self, path):   # gh に問うことがあるので、部署の場所ごとに 1 度だけ
        ports = self.ports
        if path not in self.merged:
            self.merged[path] = endings.landed(path, self.main, ports.attrs(path), ports.git, ports.gh)
        return self.merged[path]

    def kept_on_github(self, path):
        # マージ済みの PR に入った commit は GitHub に残る。メインブランチでなく、ほかの部署のブランチへ squash で入った PR も
        # 同じ（その先は not_merged として --retire が origin のマージ先を確かめる。タスク番号 bc8c0b）
        ports = self.ports
        if self.landed(path):
            return True
        if path not in self.into:
            self.into[path] = bool(endings.merged_into(path, ports.attrs(path), ports.git, ports.gh))
        return self.into[path]

    def waiting(self, path, attrs):   # この部署が頼んで返事の来ていないタスク（--done が断るのと同じ見方。タスク番号 e7bbd1・d70b23）
        ports = self.ports
        common = ports.git.common_dir(path)
        return endings.asked_open(deliver.inbox_of(common), attrs, ports.git.toplevel(path) or path) if common else []


DEPT_REASONS = {"persistent": "always の部署は畳まない", "running": "会話がまだ動いている", "dirty": "未コミットの変更が有る", "unpushed": "ローカルにしか無い commit か stash が有る",
                "not_merged": "ブランチがメインブランチに入っていない", "no_branch": "ブランチに乗っていない",
                "queued": "順番待ちにタスクが在る（待ち受けが渡す次のタスクを済ませてから畳む。会話が止まっていれば --nudge <部署> で戻す）",
                "open_ask": "受けたタスクをまだ結果報告していない（会話が止まっていれば --nudge <部署> で戻す）",
                "waiting": "この部署が頼んだ返事がまだ来ていない（返事を待たずに畳むなら --retire <部署>。返事は受信箱に届き、--todo で追える）"}


def _running_note(d, attrs, ports):
    """会話がまだ動いているので残す部署の訳に足す、段取りが止めるかを決める手がかり。返事を待つ部署（waiting）には待つタスク番号を足す
    （ほかの訳の部署には足さない）。"""
    if d["reason"] == "waiting":
        return f"。タスク番号 {'・'.join(d['waiting'])}"
    if d["reason"] != "running":
        return ""
    if attrs.get(wakenames.RETIRE_KEPT):
        return f"。終わりの印で畳もうとして残った: {attrs[wakenames.RETIRE_KEPT]}"
    if attrs.get(wakenames.FINISHED):
        return f"。終わりの印が有る（ターンの終わりに畳む。裏の処理が残れば、終わるか {wakestate.STOP_GRACE // 60} 分たってから畳む）"
    name = d["name"] or d["branch"]
    got = endings.leftover(d["path"], attrs, ports.git, ports.gh)
    if got is None:
        return ""
    if got[0] == "waiting":
        return f"。タスクは結果報告済みで、この部署が頼んだ返事を待っている（タスク番号 {'・'.join(got[1])}）"
    if got[0] == "handed":
        return (f"。タスクは結果報告済みだが、ブランチがメインブランチに入っていない。この部署がタスクを受けてから出したタスクの答えがまだ出ていない"
                f"（タスク番号 {'・'.join(got[1])}。--todo で追える。入れる手を預けたのでなければ --land {name}）")
    if got[0] == "unlanded":
        return _unlanded_note(d, attrs, ports, name, got[1])
    return f"。タスクは結果報告済みで、終わりの印（--done）が無い。止めて畳むなら --retire {name}"


def _unlanded_note(d, attrs, ports, name, base):
    """結果報告済みでブランチが入れ先（base）に入っていない部署の訳。入れ先の先頭が別のブランチに入っていればそれを添える。"""
    try:
        # 入れ先のブランチの先頭は GitHub が作った commit（マージの commit など）でローカルに無いことがあるので、取ってから比べる
        parked = retire.parked_on(d["path"], d["pr_head"], d["branch"], ports.git, fetch=True,
                                  merged=endings.merged_into(d["path"], attrs, ports.git, ports.gh))
    except gitx.GitError:
        parked = None   # origin を読めなければ、入れ損ねの訳のまま出す
    if parked == base:
        return (f"。タスクは結果報告済みで、部署の先頭は origin の {parked} に入っている（ローカルの origin/{parked} の控えが古い。"
                f"git fetch origin で揃う）。畳むなら --retire {name}")
    if parked:
        return (f"。タスクは結果報告済みで、部署の先頭は origin の {parked} に入っている（{base} へはまだ）。"
                + (f"入れるなら --land {name}。" if parked == d["branch"] else "") + f"入れずに畳むなら --retire {name}（push は要らない）")
    return (f"。タスクは結果報告済みだが、ブランチがメインブランチ（origin/{base}）に入っていない（入れ損ねか、入れる手を待っている。消すと成果を失う）。"
            f"入れるなら --land {name}。入れずに畳むなら（タスクを中止したときなど）、ブランチを origin に push してから --retire {name}"
            "（ブランチは origin に残る）")


def _tool_places(repo, ports, apply):
    """機械のツールを走らせる一時の worktree（tools.place）を並べ、apply なら作った処理がもう居ない物を消す（tools.sweep。ツールを走らせる
    たびにも消す。未コミットの変更と、どのブランチにも無い先頭の commit は、消す前に tools.KEPT_REF の下に残す）。(消せなかった数, 消せる物が在ったか)。"""
    listed = [e for e in ports.git.listed_worktrees(repo.source) if tools.is_place(e["path"])]
    stale = set(tools.leftovers(listed))
    for e in listed:
        if e["path"] not in stale and (e["locked"] or "").startswith(tools.OWNER):
            print(f"ツールの一時の場所 {e['path']}  残す（ツールが走っている）")
            continue
        got = tools.judge(e, ports.git, repo.source)
        if e["path"] not in stale:
            # 鍵が無い（前の版が作った）か、ほかの訳の鍵: 走っているかを確かめられないので消さない。手で消すときも commit を失わない手順を添える
            print(f"ツールの一時の場所 {e['path']}  残す（" + ("鍵が無い" if e["locked"] is None else f"鍵の訳が「{e['locked']}」")
                  + "。ツールが走っているかもしれないので消さない。走っていなければ"
                  + ("、未コミットの変更が在るので中を見てから" if got["dirty"] else "")
                  + (f"、先に git -C {repo.source} update-ref {tools.KEPT_REF}{got['keep']} {got['keep']} で先頭の commit を残してから"
                     if got["keep"] else "")
                  + f" git -C {repo.source} worktree remove -f -f {e['path']} で消す）")
            continue
        print(f"ツールの一時の場所 {e['path']}  消せる（作った処理がもう居ない" + (
            f"。未コミットの変更を commit にして {tools.KEPT_REF} の下に残してから消す" if got["dirty"] else
            f"。どのブランチにも無い先頭の commit を {tools.KEPT_REF}{got['keep']} に残してから消す" if got["keep"] else "") + "）")
    removable = bool(stale)
    if not apply or not removable:
        return 0, removable
    done, bad = tools.sweep(repo.source, ports.git)
    for got in done:
        print(f"ツールの一時の場所 {got['path']} 消した" + (
            f"（未コミットの変更を {tools.KEPT_REF}{got['keep']} に残した。中身は git -C {repo.source} show --stat {got['keep']} で見る）"
            if got["dirty"] else f"（先頭の commit を {tools.KEPT_REF}{got['keep']} に残した）" if got["keep"] else ""))
    for path, _, why in bad:
        print(f"ツールの一時の場所 {path} 消せなかった: {why}")
    return len(bad), True


AGENT_REASONS = {"locked": "鍵が掛かっている（サブエージェントが最初の走りの途中か、人が掛けた）", "session": "会話の作業フォルダがその中",
                 "dirty": "未コミットの変更か git に足していないファイルが有る",
                 "unpushed": "メインブランチに入っていない commit（rebase・cherry-pick で同じ差分が入った commit は入ったとみなす）か、merge の commit か、"
                             "そのブランチの上の stash が有る",
                 "recent": f"{clean.AGENT_IDLE_MIN} 分の内に触った（再開したサブエージェントが使っているかもしれない）"}


def _agent_places(repo, ports, apply, cwds, notes):
    """Claude Code のサブエージェントの作業場（<元の clone>/.claude/worktrees/agent-*）を並べ、apply なら変更もメインブランチに入っていない
    commit も無い物を消す（clean.agent_rows・clean.remove_agent。rebase・cherry-pick で同じ差分が入った commit は入ったとみなす。gitx.applied_in）。(消せなかった数, 消せる物が在ったか, 並べた数)。メインブランチを読めなければ、
    並べずに注記を足す。"""
    listed = [e for e in ports.git.listed_worktrees(repo.source) if clean.is_agent_place(e["path"], repo.source)]
    if not listed:
        return 0, False, 0
    try:
        main = f"origin/{ports.default_branch(repo)}"
    except (ghx.GhError, gitx.GitError) as e:
        notes.append(f"サブエージェントの作業場の片付けを飛ばした（既定のブランチを読めない: {e}）")
        return 0, False, 0
    rows = clean.agent_rows(listed, repo.source, cwds, ports.is_clean, ports.stashed,
                            lambda path, sha: ports.applied_in(path, sha, main), lambda path: clean.touched_at(path, ports.git),
                            ports.now())
    for r in rows:
        print(f"サブエージェントの作業場 {r['path']}  " + ("消せる" if r["removable"] else f"残す（{AGENT_REASONS[r['reason']]}）"))
    removable = any(r["removable"] for r in rows)
    if not apply:
        return 0, removable, len(rows)
    failed = 0
    for r in (r for r in rows if r["removable"]):
        got = clean.remove_agent(r, repo.source, ports.git)
        print(f"サブエージェントの作業場 {r['path']} {'消した' if got['removed'] else '消せなかった'}"
              + (f": {got['detail']}" if got["detail"] else ""))
        failed += not got["removed"]
    return failed, removable, len(rows)


def _boards_note(path, ports):
    """消せる場所に graphloops の盤面が在れば、写す先を添える注記（無ければ空の字）。"""
    got = cleankeep.boards_of(path, ports.git)
    return f"（graphloops の盤面は {got[1]} に写してから消す）" if got else ""


def _prune_kept(repo, ports):
    """--clean --apply のたびに、会話の一時の置き場の写し（共通の .git の company/kept-tmp）の古い物と上限を超えた分を消す（cleankeep.prune_kept。
    前の版は写すときにしか消さず、部署を畳まない間は期限を過ぎた写しが残った）。消した数を 1 行出す（0 なら出さない）。
    1 日より新しい写しは上限の超えでは消さない（同じ回に畳んだ部署の写しは、claude rm の後に残るただ 1 つの写しなので）。"""
    common = ports.git.common_dir(repo.source)
    if not common:
        return
    kept = os.path.join(common, *cleankeep.KEPT_TMP)
    now = ports.now()
    fresh = tuple(p for t, p in cleankeep.kept_entries(kept) if now - t < 86400)
    gone = cleankeep.prune_kept(kept, now, keep=fresh)
    if gone:
        print(f"一時の置き場の写し {kept} の古い物か上限（{cleankeep.KEPT_LIMIT // (1024 * 1024)} MiB）を超えた分を {gone} つ消した"
              f"（{cleankeep.KEPT_DAYS} 日より古い物と、合計が上限を超えた分の 1 日より古い物）")


def _clean(cfg, repo, apply, ports):
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
        found = ports.places(repo)
    except (chat.Error, term.Error) as e:
        print(f"止めた: {e}（開いている会話か元の clone の worktree を読めないので、何も消さない）")
        return 1
    notes = []
    depts = _department_rows(cfg, repo, ports, found, notes)
    dept_paths = {os.path.realpath(d["path"]) for d in depts}
    branches = clean.stale_branches(repo.source, apply, ports.git)
    swept = [landtidy.branch_line(r) for r in branches]
    _print_departments(depts, ports)
    _print_lost(cfg, repo, ports, listed, notes)
    if notes or swept:
        print("\n".join(notes + swept))
    failed, stale = _tool_places(repo, ports, apply)
    cwds = {s.get("cwd") for items in listed.values() for s in items if s.get("cwd")}
    agent_notes = []
    agent_failed, agents, agent_count = _agent_places(repo, ports, apply, cwds, agent_notes)
    if agent_notes:
        print("\n".join(agent_notes))
    failed += agent_failed
    if apply:
        failed += _retire_departments(depts, repo, ports)
        _prune_kept(repo, ports)
    found = [p for p in found if os.path.realpath(p.get("path") or "") not in dept_paths and not tools.is_place(p.get("path"))
             and not clean.is_agent_place(p.get("path"), repo.source)]
    removable = stale or agents or any(d["removable"] for d in depts) or any(r["status"] == "would" for r in branches)
    return _clean_places(cfg, repo, apply, ports, found, cwds, (depts, agent_count, removable), failed)


def _print_departments(depts, ports):
    """部署の行（消せる・残す）を出す。"""
    for d in depts:
        kept = len(cleankeep.tmp_entries(chat.job_tmp(d["config_dir"], d["session"], ports.account_env))) if d["removable"] and d["session"] else 0
        print(f"部署 {d['name'] or '-'} {d['branch'] or '（ブランチ無し）'}  {d['state']}  "
              + (("消せる" + (f"（会話の一時の置き場の {kept} 件は、共通の .git の company/kept-tmp/ に写してから消す）" if kept else "")
                  + (f"（前の会話 {'・'.join(x.get('id') or x.get('sessionId') or '-' for x in d['former'])} も消す）" if d.get("former") else "")
                  + _boards_note(d["path"], ports))
                 if d["removable"] else f"残す（{DEPT_REASONS[d['reason']]}{_running_note(d, ports.attrs(d['path']), ports)}）"))


def _print_lost(cfg, repo, ports, listed, notes):
    """作業場が先に消えた部署（retirelost）のうち、この元の clone の物を出す。片付けは --apply でもせず、--retire に任せる（会話を止めるのは
    --retire だけがする）。読めなければ訳を notes に足す。元の clone は端末の作業場が覚えている物で決めるので、端末の作業場も閉じて会話だけが
    残った物と、終わった会話（listed は動く会話だけ）は出さない。それらは --retire <会話の id> で畳む。"""
    try:
        lost = retirelost.of_root(retirelost.find(ports.term.workspaces(), ports.term.panes(), listed,
                                                  {acc.name: acc.config_dir for acc in cfg.accounts}), repo.source)
    except term.Error as e:
        notes.append(f"作業場が先に消えた部署を探せなかった（{e}）")
        return
    for e in lost:
        talks = "・".join(retirelost.jobs(e)) or "無し"
        aim = e["label"] or next(iter(retirelost.jobs(e)), e["path"])
        print(f"部署 {retirelost.title(e)}  作業場 {e['path']} が先に消えた（会話 {talks}）  残す（畳むなら --retire {aim}）")


def _retire_departments(depts, repo, ports):
    """消せる部署を消す（--apply）。消せなかった件数。"""
    failed = 0
    for d in (d for d in depts if d["removable"]):
        got = clean.retire(d, repo.source, provision.label(repo, d["branch"]), ports.term, ports.git, chat, ports.account_env)
        print(f"部署 {d['name'] or '-'} {'消した' if got['removed'] else '消せなかった'}" + (f": {got['detail']}" if got["detail"] else ""))
        failed += not got["removed"]
    return failed


def _clean_places(cfg, repo, apply, ports, found, cwds, seen, failed):
    """_clean の PR の作業場の段。seen は (部署の行, 会話の置き場の数, 消せる物が有るか)。終わりの値を返す。"""
    depts, agent_count, removable = seen
    # 設定の [[repos]] に無い会社: PR の作業場は見ない（PR の状態を GitHub に問うのは、PR を開く回に使うリポジトリだけ）
    known = any(os.path.realpath(r.source) == os.path.realpath(repo.source) for r in cfg.repos)
    rows = _candidates(repo, ports, found, cwds, _changed(repo)) if known else []
    if not rows:
        if not depts and not agent_count:
            print(f"元の clone {repo.source} の worktree は無い" if known else
                  f"元の clone {repo.source} に部署は無い（設定の [[repos]] に無いので、PR の作業場は見ない）")
        if not apply and removable:
            print("消すには --clean --apply を付けて打ち直す")
        return 1 if failed else 0
    for r in rows:
        mark = ("消せる" + _boards_note(r["path"], ports)) if r["removable"] else f"残す（{r['reason']}{': ' + ', '.join(r['files']) if r['files'] else ''}）"
        print(f"{_where(r)}  {r['state'] or '-'}  {mark}")
    if not apply:
        if removable or any(r["removable"] for r in rows):
            print("消すには --clean --apply を付けて打ち直す")
        return 0
    for r in (r for r in rows if r["removable"]):
        got = clean.remove(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git)
        print(f"{_where(r)} {'消した' if got['removed'] else '消せなかった'}" + (f": {got['detail']}" if got["detail"] else ""))
        failed += not got["removed"]
    return 1 if failed else 0
