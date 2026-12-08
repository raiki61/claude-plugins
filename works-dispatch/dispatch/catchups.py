"""PR と issue を開く回（入口の dispatch.py の --pr・--issue と、引数なしの一覧で回すとき）。prs → sessions →（一覧で回すときは fresh）→
accounts → assign → provision・launch → turn → report の順にノードを呼び、/catchup と 2 ターン目の文を送る。一覧で回すときは、
送り直し・自分の番でなくなった PR の場所を閉じる（_step_back）・閉じた PR の場所の片付け（_tidy）・部署の扱い（窓を閉じる・スレッドを頼む・畳む。catchup_depts.py）もする。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import collections
import concurrent.futures
import os

import cleans
from catchup_depts import (ask_departments, department_past, department_worktrees, fold_departments, sent_key, sessions_at,
                           step_back_departments)
import config
import convos
import deptstart
import ghx
import gitx
import wiring
from nodes import accounts, assign, clean, cost, fresh, launch, provision, prs, report, role, sessions, tree, turn, wake
from ports import chat, term


THEN_IN = "type_in"   # --dry-run の結末の語: --then のコマンドを、開いている会話に立て直さずに打つ見込み


OPEN_ONLY = "open_only"   # 控えの via: --open-only で開いただけで、/catchup を送っていない（持ち主が手で打つ）


def _sent_record(v):
    """dispatch-sent.json の 1 件を {at, head, listed, open_only} にする。前の版は時刻だけを書いた。listed は一覧の回で送った印（via が listing）。
    印の無い控え（--pr・--issue で送った物と、印を書く前の版の物）は、出どころを言い切れないので listed を偽にする。
    open_only は --open-only で開いた印（via が open_only）。at と head は開いた時の物。"""
    if isinstance(v, (int, float)):
        return {"at": v, "head": None, "listed": False, "open_only": False}
    via = (v or {}).get("via")
    return {"at": (v or {}).get("at"), "head": (v or {}).get("head"), "listed": via == "listing", "open_only": via == OPEN_ONLY}


def _pane_at(h, path):
    """作業フォルダがちょうど path で、herdr が Claude Code の会話を見ているペインの ID（無ければ None）。読めなければ HerdrError。"""
    return next((p["pane_id"] for p in h.panes()
                 if p.get("agent") == chat.AGENT and os.path.realpath(p.get("cwd") or "") == os.path.realpath(path)), None)


def _end_conversation(ports, path):
    """その場所の会話を終える（turn.close_session）。(closed か close_failed, 訳)。herdr に会話のペインが無ければ
    （会話が herdr の外の端末に居るなど）終えない。"""
    try:
        pane = _pane_at(ports.term, path)
    except term.Error as e:
        return "close_failed", f"{term.NAME} のペインを読めない（{e}）"
    if not pane:
        return "close_failed", f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話は終えない）"
    got = turn.close_session(pane, ports.term)
    if got == turn.ATTACHED:
        return "close_failed", (f"ペイン {pane} は裏の会話を開いた attach の窓なので /exit を打たない"
                                "（/exit は attach だけを閉じ、窓に会話の一覧の画面が残る。部署の会話なら --retire で畳む）")
    return got, None if got == "closed" else f"ペイン {pane} の会話が /exit で終わらなかった"


def _earlier_report(cfg, ports, r, notes):
    """その PR の場所で前に開いた会話（全アカウントの、その場所の会話の記録。送り直しで終えた会話も、持ち主が閉じた会話も）のうち、
    報告の在るいちばん新しい物（/catchup だけで終えた会話は飛ばす）の報告を、場所の git の置き場（git が追わず、作業ツリーを汚さない。
    worktree を消せば一緒に消える）の works-dispatch/reports に残し（turn.keep_report）、そのパスを返す。前の会話が無いか、どの会話にも
    報告が無ければ None。"""
    talks = sorted(((at, os.path.join(chat.talk_dir(acc.config_dir, r["path"], ports.account_env), name), acc.config_dir)
                    for acc in cfg.accounts for at, name in chat.talks(acc.config_dir, r["path"], ports.account_env) or ()),
                   reverse=True)
    if not talks:
        return None
    try:
        place = ports.git.git_dir(r["path"])
        if not place:
            raise OSError("場所の git の置き場が読めない")
        for _, talk, config_dir in talks:
            kept = turn.keep_report(talk, os.path.join(place, "works-dispatch", "reports"),
                                    ports.catchup_command(config_dir) or ports.catchup_command(r["account"].get("config_dir")))
            if kept:
                return kept
        return None
    except (OSError, gitx.GitError) as e:
        notes.append(f"{_name(r)}: 前に開いた会話の報告を残せなかった（{e}）。新しい会話には渡さない")
        return None


def _local_work(ports, path, branch, rec):
    """手元にしか無い作業が有るか。HEAD が前に送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物
    （手元で積んだ物でない）。"""
    return ports.stashed(path, branch) if rec["head"] and ports.head_sha(path) == rec["head"] else ports.unpushed(path)


def _cost_note(est, limit_percent):
    if est is None:
        return ("1 件あたりの使用率をまだ測っていないので、選べるアカウントに 1 件ずつ順に配った"
                "（今回の /catchup の前後で測って覚え、次からはアカウントの残りに合わせて入れる）")
    parts = [f"{label} {round(est[w], 2)}%" for w, label in (("seven_day", "週"), ("five_hour", "5 時間")) if w in est]
    return (f"1 件あたりの使用率の見積もり（{est['runs']} 回の測りの中央値）: {'・'.join(parts)}。"
            f"各アカウントに、使用率が {limit_percent}% に届かない件数まで入れた")


def _talk_away_places(ports, places, listed):
    """部署の場所の並びのうち、herdr の窓は開いているのに会話が居ない（convos.talk_away）物の、ブランチ → (結果報告していないタスク番号
    〔wake.pending〕, そのタスクが回答待ち〔--wait〕か)（結果報告し終えていれば None）。listed は アカウントの名 → 会話の一覧。会話は --tree と同じに、作業フォルダが部署の場所の
    物のうち属性の id（company.session）の物、無ければ起きた時刻の新しい物で見る（/clear で属性の id が古くなっても見落とさない）。
    窓を読めなければ空（言葉を添えないだけで、ほかは今までどおり）。"""
    if not places:
        return {}
    try:
        panes = ports.term.panes()
    except term.Error:
        return {}
    out = {}
    for p in places:
        mine = [x for x in panes if p.get("workspace") and x.get("workspace_id") == p["workspace"]]
        attrs = ports.attrs(p["path"])
        here = sorted((s for items in listed.values() for s in items
                       if s.get("cwd") and os.path.realpath(s["cwd"]) == os.path.realpath(p["path"])),
                      key=lambda s: -(s.get("startedAt") or 0))
        talk = next((s for s in here if attrs.get("session") and s.get("sessionId") == attrs["session"]), None) or next(iter(here), None)
        if convos.talk_away({"panes": mine, "state": tree.session_state(talk)}, ports):
            held = wake.pending(attrs)
            # 回答待ち（--wait）のタスクは結果報告を促さない（--nudge も促さない。nudges.nudge_away）
            out[p["branch"]] = (held, attrs.get("waiting") == held) if held else None
    return out


def _issue_item(repo, number, ports, notes):
    """--issue の 1 件を、prs の 1 件と同じ形（kind が issue）にする。ブランチは issue に結んだブランチ（2 本以上なら最初の 1 本）。
    結んだブランチが見えなければ、issue を閉じる開いた PR のブランチ（ブランチから PR を作ると、GitHub はブランチの結びつきを PR に置き換える）。
    どちらも無ければ head は None で、provision の前に GitHub にブランチを作って結ぶ。"""
    info = ports.issue_info(repo, number)
    if info.get("state") not in (None, "OPEN"):
        return {"number": number, "kind": "issue", "title": info["title"], "head": None, "url": info.get("url"), "closed": True}
    branches = ports.issue_branches(repo, number)
    head = branches[0] if branches else None
    if branches[1:]:
        notes.append(f"issue #{number}: 結んだブランチがほかにも有る（使ったのは {head}）: {', '.join(branches[1:])}")
    for n in ([] if head else info["prs"]):
        pr = ports.pr_info(repo, n)
        if pr.get("state") == "OPEN" and not pr.get("fork"):
            head = pr["head"]
            notes.append(f"issue #{number}: 結んだブランチは見えないので、issue を閉じる PR #{n} のブランチ {head} を使う")
            break
    return {"number": number, "kind": "issue", "title": info["title"], "head": head, "url": info.get("url")}


def _listing(a, cfg, repo, ports):
    """PR と issue を開く回（--tree・--check・--land・--task などの早く返す回の後）。一覧で回すときは、送り直しと片付けもする。
    段は _Listing が持つ: 読む（gather）→ 部署の PR を外す（set_departments_aside）→ 開いている会話を見る（judge_talks）→
    アカウントに割り振る（plan）→ 開いて送る（open_assigned）→ 片付ける（tidy）。"""
    problems, notes = ports.preflight(cfg)
    notes = list(cfg.notes) + notes
    if problems:
        print("止めた（始める前の確かめで足りない物）:")
        print("\n".join(f"- {p}" for p in problems))
        return 2
    run = _Listing(a, cfg, repo, ports, notes)
    stopped = run.gather()
    if stopped is not None:
        return stopped
    if run.listing:
        run.set_departments_aside()
    run.judge_talks()
    run.plan()
    run.open_assigned()
    if run.listing:
        run.tidy()
    print("\n".join(report.lines(run.the_plan + run.held, run.results, run.notes)))
    return 0


class _Listing:
    """_listing の 1 回の状態（読んだ PR・会話・場所・送った控え・判定・割り振り・結末・報告の頭の行）と、その段。
    notes は _listing が作った list で、段は同じ list に足す（_issue_item・_earlier_report も同じ list に足す）。"""

    def __init__(self, a, cfg, repo, ports, notes):
        self.a, self.cfg, self.repo, self.ports, self.notes = a, cfg, repo, ports, notes
        self.listing = a.issue is None and not a.pr   # 一覧で回す（送り直しと片付けもする）
        self.limited = set()   # 走査の上限に当たった PR（whose-turn の limited。一覧で回すときだけ読む）
        self.owed_depts = []   # 返していない人のスレッドが残る部署の PR と部署の名前（一覧で回すときだけ）
        # 部署の物（一覧で回すときだけ set_departments_aside が埋める）
        self.depts, self.dept_places, self.dept_turn, self.past_places = {}, [], set(), []
        self.held = []   # 開かずに報告に並べる行

    def gather(self):
        """自分の番の PR（--pr・--issue なら名指しの物）・会話の一覧・場所を読む。止めるなら終了の値、続けるなら None。"""
        a, repo, ports = self.a, self.repo, self.ports
        try:
            if a.issue is not None:
                self.my_prs = [_issue_item(repo, a.issue, ports, self.notes)]
            elif a.pr:
                self.my_prs = [ports.pr_info(repo, n) for n in a.pr]
            else:
                self.my_prs, self.limited = ports.fetch_prs(repo)
            self.listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in self.cfg.accounts}
            self.found = ports.places(repo)
        except (prs.PrsError, chat.Error, ghx.GhError, term.Error) as e:
            print(f"止めた: {e}")
            return 1
        if self.my_prs and self.my_prs[0].get("closed"):
            # 閉じた issue にはブランチを作らない（作る前に止める）
            print("\n".join(report.lines([_held_row(self.my_prs[0], "issue_closed", {}, kind="issue")], {}, self.notes)))
            return 0
        return None

    def set_departments_aside(self):
        """一覧で回すとき、部署の PR を開く物と場所から外す（部署へ回す案内は notes に、スレッドの残る部署の PR は owed_depts に）。"""
        # 部署の作業場（--task が立てた worktree。属性 company.role を持つ）は部署の会話の物なので、一覧の回の送り直し・自分の番でない会話を
        # 閉じる・閉じた PR の片付けのどれにも使わない（2026-10-29 に guided-resolver で、部署の出した PR が自分の番の一覧に入り、送り直しの
        # /exit が部署の会話の窓を attach から外した）。部署は --clean・--retire が畳む。自分の番でなくなった部署の PR は、会話を残して
        # 窓だけを閉じる（step_back_departments）
        ports, found, my_prs = self.ports, self.found, self.my_prs
        rows = department_worktrees(found, ports, self.repo.source)
        depts = {x["branch"]: name for x, name in rows if x.get("branch")}   # 部署が今開いているブランチ → 部署の名前
        dept_places = [p for p in found if p.get("branch") in depts]
        self.dept_turn = {p["number"] for p in my_prs if p["head"] in depts}   # 自分の番に居る部署の PR（その窓は閉じない）
        heads = {p["head"] for p in my_prs}
        # 部署が前に開いていたブランチの PR も部署の物（department_past）。その部署の場所を、そのブランチの名前で並べる（窓に会話が居るかと
        # 部署の属性を読む口が、ブランチから場所を引く）
        past = {b: v for b, v in department_past(rows, found, ports).items() if b in heads}
        past_places = [{**x, "branch": b} for b, (_, x) in past.items()]
        away = _talk_away_places(ports, [x for x in dept_places if x["branch"] in heads] + past_places, self.listed)
        for p in [p for p in my_prs if p["head"] in depts or p["head"] in past]:
            self._department_note(p, depts, past, away)
        self.my_prs = [p for p in my_prs if p["head"] not in depts and p["head"] not in past]
        self.found = [p for p in found if p.get("branch") not in depts]
        self.depts, self.dept_places, self.past_places = depts, dept_places, past_places

    def _department_note(self, p, depts, past, away):
        """部署の PR 1 件: スレッドが残れば owed_depts に積み、残らなければ部署へ回す案内の行を notes に足す。"""
        name = depts[p["head"]] if p["head"] in depts else past[p["head"]][0]
        held, waits = away.get(p["head"]) or (None, False)
        gone = ("" if p["head"] not in away else
                f"。部署の窓に会話が居ない。タスク番号 {held} は回答待ちなので、順番待ちが在るときだけ --nudge '{name}' で戻す" if waits else
                f"。部署の窓に会話が居ない。タスク番号 {held} を結果報告していないので、--nudge '{name}' で戻して結果報告を促す" if held else
                "。部署の窓に会話は居ないが、受けたタスクは結果報告済みなので attach で戻さなくてよい（次の --ask が戻してから頼む）")
        if p.get("owed_threads"):
            # 返していない人のスレッドが残る部署の PR は、送った控えを読んだ後で部署に頼む（ask_departments）。窓に会話が居なければ
            # その案内も同じ行に添える（重ねて頼まない行だけでは、落ちた部署が見えない）
            self.owed_depts.append((p, name, gone))
            return
        whose = "の作業場のブランチ" if p["head"] in depts else "が前に作業場で開いていたブランチ"
        self.notes.append(f"#{p['number']}: 部署「{name}」{whose}なので開かない（レビューの返しは --ask '{name}' --text <タスク> で部署へ回す{gone}）")

    def judge_talks(self):
        """場所と会話を引き、/catchup だけ送る PR（catchup_only）と、会話の開いている PR の判定（refresh・verdicts・quiet・in_dept・
        direct）を決める。"""
        self.places = deptstart._branch_places(self.found)
        self.turn_numbers = {p["number"] for p in self.my_prs}   # 自分の番の PR（片付けで、自分の番でない PR の会話を見分ける）
        self.sess = sessions.collect(self.listed, self.ports.branch, self.ports.origin)
        self._find_catchup_only()
        # ブランチの場所の中で会話が開いている PR: 自分以外の動きが前に送った時より後に有れば、会話とペインを畳んで新しく立て直す
        self._load_sent()
        self.refresh, self.verdicts = {}, {}
        self.quiet, self.in_dept = set(), set()
        self.direct = {}   # --then で、開いている手すきの会話に立て直さずに打つ PR → (ペイン, sessions の行)
        keys = sessions.open_keys(self.sess)
        named = bool(self.a.pr)   # --pr で名指した PR は、会話が開いていても手すきで手元の作業が無ければ立て直して /catchup を打つ（タスク 2d6839）
        for p in (self.my_prs if self.a.issue is None else []):
            self._judge(p, keys, named)

    def _find_catchup_only(self):
        # 自分が作者でレビュアーの付いていない PR は、開くが /catchup だけ送る（2 ターン目の文はレビューの進め方なので送らない）
        self.acts, self.catchup_only = {}, set()
        for p in self.my_prs:
            if p.get("role") == "implementer" and p.get("kind", "pr") == "pr":
                try:
                    self.acts[p["number"]] = self.ports.activity(self.repo, p["number"])
                except ghx.GhError as e:
                    self.notes.append(f"#{p['number']}: {e}（レビュアーの有無が分からないので 2 ターン目まで送る）")
                if p["number"] in self.acts and fresh.own_unreviewed(p, self.acts[p["number"]]):
                    self.catchup_only.add(p["number"])

    def _load_sent(self):
        """送った控え（sent）を読む。読めなければ空として読み、控えを書き直さない（sent_ok が偽）。"""
        try:
            self.sent, self.sent_ok = self.ports.load_sent(self.cfg.limits_dir), True
        except ValueError as e:
            self.sent, self.sent_ok = {}, False
            self.notes.append(f"{e}。前に送った時刻が無いものとして読み、控えは書き直さない（直すか消すと、次の回から使う）")

    def _judge(self, p, keys, named):
        """PR 1 件の場所の会話を見て、判定を quiet・in_dept・verdicts・direct・refresh のどれかに書く（どれにも書かなければ開く）。"""
        path = self.places.get(p["head"])
        inside = sessions_at(self.sess, path) if path else []
        if named and path and self.ports.attrs(path).get("role"):
            # 部署の作業場（一覧の回は前で外す）。会話が居ても居なくても、部署の場所で PR の会話を立てず、部署の会話も終えない
            # （部署は --clean・--retire が畳む）
            self.in_dept.add(p["number"])
            return
        if not inside:
            self._judge_unopened(p, keys, named)
            return
        if self.a.open_only:
            # 開くだけの回は、開いている会話を終えて立て直さない（下の割り振りが already_open にする）
            self.notes.append(f"#{p['number']}: 会話がもう開いているので、--open-only は会話に触らずに残した")
            return
        if len(inside) > 1:
            self.verdicts[p["number"]] = "many_open"   # どの会話を終えてよいか決められないので、どれにも触らない
            return
        if self.a.then:
            self._judge_then(p, path, inside)
            return
        self._judge_refresh(p, path, inside, named)

    def _judge_unopened(self, p, keys, named):
        # 会話が開いていない PR: 前に送った後に動きが無ければ、開き直さない（回答待ちの PR を、持ち主が会話を閉じただけで
        # もう一度レビューしない。持ち主 2026-10-15）。--pr で名指したときは開く
        if named:
            return
        sent_rec = self.sent.get(sent_key(self.repo, p["number"]))
        if sent_rec is None or (self.repo.repo, p["head"]) in keys:
            return
        if p.get("owed_threads"):
            # 返していない人のスレッドが残る PR は、相手が動いていなくても開く（持ち主 2026-11-02。返さずに閉じると次の回でまた開く）
            self.notes.append(f"#{p['number']}: 返していない人のスレッドが {p['owed_threads']} 本あるので、前に送った後に相手の動きが無くても開く")
            return
        try:
            act = self.acts.get(p["number"]) or self.ports.activity(self.repo, p["number"])
        except ghx.GhError as e:
            self.notes.append(f"#{p['number']}: {e}（前に送った後の動きが分からないので開く）")
            return
        if fresh.quiet_since_sent(_sent_record(sent_rec), act):
            self.quiet.add(p["number"])

    def _judge_then(self, p, path, inside):
        # --then は、開いている会話を立て直さずにその会話へ打つ（前のレビューの報告が会話に残る。タスク 96bf89）。手元の作業が有っても
        # 会話を終えないので止めない。手すきかと入力フィールドの打ちかけの字は、1 本ずつ打つ直前にも見る（turn.in_order）
        if inside[0].get("status") != "idle":
            self.verdicts[p["number"]] = "busy"
            return
        try:
            pane = _pane_at(self.ports.term, path)
            why = f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話には打たない）"
        except term.Error as e:
            pane, why = None, f"{term.NAME} のペインを読めない（{e}）"
        if not pane:
            self.verdicts[p["number"]] = "send_failed"
            self.notes.append(f"#{p['number']}: --then のコマンドを打たなかった（{why}）")
            return
        self.direct[p["number"]] = (pane, inside[0])

    def _judge_refresh(self, p, path, inside, named):
        """会話が 1 つ開いている PR を、送り直す（refresh）か、そのままにする訳（verdicts）に決める（fresh.decide）。"""
        rec = _sent_record(self.sent.get(sent_key(self.repo, p["number"])))
        if rec["open_only"] and not named:
            # --open-only で開いた会話（持ち主が手で打つ前提）。印が残る間は、相手の新しい返事が有っても /catchup を送り直さない
            # （相手の動きは読まない。読めなくても送らないことは同じ）
            self.verdicts[p["number"]] = OPEN_ONLY
            return
        try:
            # 名指しの PR は相手の動きを見ずに決める（fresh.decide の named）ので読まない
            act = {} if named else self.acts.get(p["number"]) or self.ports.activity(self.repo, p["number"])
        except ghx.GhError as e:
            self.notes.append(f"#{p['number']}: {e}（送り直さない）")
            self.verdicts[p["number"]] = "unread_news"
            return
        local = _local_work(self.ports, path, p["head"], rec)
        v = fresh.decide(inside[0], act, rec["at"], self.ports.is_clean(path), local, sent_head=rec["head"], named=named)
        if v == "refresh":
            self.refresh[p["number"]] = inside[0]
        else:
            self.verdicts[p["number"]] = v

    def plan(self):
        """開かない PR を報告の行と部署への頼みに写し、残る PR をアカウントに割り振る（the_plan。使用率の測りの前の値は before）。"""
        a, cfg, ports = self.a, self.cfg, self.ports
        self.held += [_held_row(p, "no_news", self.places) for p in self.my_prs if p["number"] in self.quiet]
        self.held += [_held_row(p, "department", self.places) for p in self.my_prs if p["number"] in self.in_dept]
        self.notes += ask_departments(a, cfg, self.repo, ports, self.owed_depts,
                                      self.dept_places + self.past_places if self.listing else [], self.sent, self.sent_ok)
        self.my_prs = [p for p in self.my_prs if p["number"] not in self.quiet | self.in_dept]
        staying = [x for x in self.sess if not any(x is r for r in self.refresh.values())]
        self.metered = [x.name for x in cfg.accounts if x.limits]
        if not a.dry_run:
            ports.refresh_limits(cfg, self.metered)
        self.before = ports.read_limits(cfg.limits_dir, self.metered)
        ranked = accounts.rank(cfg.accounts, self.before, cfg.limit_percent, ports.now(), accounts.count_running(self.listed),
                               margin_minutes=cfg.hours_margin_minutes, early_percent=cfg.early_percent,
                               early_reset_hours=cfg.early_reset_hours)
        try:
            est = cost.estimate(ports.load_cost(cfg.limits_dir))
        except cost.CostError as e:
            est = None
            self.notes.append(f"{e}（まだ測っていないものとして割り振る）")
        self.the_plan = assign.plan(self.repo, self.my_prs, sessions.open_keys(staying), {s["cwd"] for s in staying if s["cwd"]}, ranked,
                                    cfg.limit_percent, est, self.places)
        if any(r["outcome"] in ("assigned", "no_account") for r in self.the_plan):
            self.notes.append(_cost_note(est, cfg.limit_percent))

    def open_assigned(self):
        """割り振った PR を開いて /catchup と 2 ターン目の文を送る（--dry-run なら見込みの結末だけ）。結末は results に。"""
        self.results = dict(self.verdicts)
        assigned = self._assigned()
        if self.a.open_only and assigned:
            self.notes.append("--open-only なので、開いた会話に /catchup も 2 ターン目の文も送らない（会話で手で打つ）")
        if self.a.dry_run:
            self._dry_run(assigned)
        else:
            self._open_and_send(assigned)

    def _assigned(self):
        """割り振った PR（--then で開いている会話に打つ物を除く）。PR には前に送った時の head と fork の PR かを書く。"""
        assigned = [r for r in self.the_plan if r["outcome"] == "assigned" and r["number"] not in self.direct]
        # fork の PR（head が別のリポジトリ）は作業場を作らない。whose-turn の一覧は fork かを持たないので、開く PR だけ問う
        for r in assigned:
            if r["kind"] == "pr":
                r["sent_head"] = _sent_record(self.sent.get(sent_key(self.repo, r["number"])))["head"]
            if r["kind"] == "pr" and not self.a.pr:
                try:
                    r["fork"] = bool(self.ports.pr_info(self.repo, r["number"]).get("fork"))
                except ghx.GhError as e:
                    self.notes.append(f"#{r['number']}: fork の PR かを読めない（{e}）")
        return assigned

    def _dry_run(self, assigned):
        self.results.update({n: THEN_IN for n in self.direct})
        for r in assigned:
            self.results[r["number"]] = "refresh" if r["number"] in self.refresh else provision.would(r, self.found)
            if r["kind"] == "issue" and not r["head"]:
                self.notes.append(f"issue #{r['number']}: 結んだブランチが無いので、既定のブランチからブランチを作って issue に結ぶ（gh issue develop）")

    def _open_and_send(self, assigned):
        """割り振った PR を開き（_open_one）、--open-only なら印だけ、--then ならコマンドを打ち、ほかは /catchup と 2 ターン目の文を送る。"""
        a, repo = self.a, self.repo
        ready = []
        try:
            gh_user = place_gh_user(repo, a.config, self.ports.git) if assigned else None
        except (gitx.GitError, OSError) as e:
            gh_user = None   # 会話の gh のアカウントを書けないだけで、PR を開くのは止めない
            self.notes.append(f"会社の形を読めないので、作業場に gh のアカウントを書かない（{e}）")
        for r in assigned:
            got = self._open_one(r, gh_user)
            if got:
                ready.append(got)
        if a.open_only:
            self._mark_open_only(ready)
            ready = []
        # issue から始めたものは 1 ターン目の /catchup まで（2 ターン目の文は PR のレビューの文なので送らない）
        second = {r["number"]: None if (a.no_second or r["kind"] == "issue" or r["number"] in self.catchup_only)
                  else repo.second_prompt for r, _ in ready}
        self.notes.extend(f"#{r['number']}: 自分が作者でレビュアーの付いていない PR なので、/catchup だけ送った"
                          for r, _ in ready if r["number"] in self.catchup_only and not (a.no_second or a.then))
        if a.then:
            # 開いた会話には /catchup の後に --then のコマンドを、開いていた会話には --then のコマンドだけを、1 本ずつ順に打つ
            # （2 ターン目の文は送らない）。ready から外し、下の 2 ターン目までの道に乗せない
            self._send_then(ready)
            ready = []
        if ready:
            self._send(ready, second)
            self._measure(ready, second)

    def _open_one(self, r, gh_user):
        """割り振った PR 1 件の場所を開いて会話を起動する。起動できれば (r, ペイン)、できなければ None（結末は results に）。"""
        if r["number"] in self.refresh and not self._end_old(r):
            return None
        if r["kind"] == "issue" and not r["head"] and not self._link_issue(r):
            return None
        prov = provision.prepare(r, self.repo, self.ports.term, self.ports.git)
        name = _name(r)
        if prov["detail"]:
            self.notes.append(f"{name}: {prov['detail']}")
        if prov["status"] != "ready":
            self.results[r["number"]] = prov["status"]
            return None
        r["path"] = prov["path"]
        self._mark_place(r, prov, name, gh_user)
        untrusted = deptstart._trust_note(self.ports, r["account"], self.repo.source, prov["path"], self.cfg.accounts)
        if untrusted:
            self.notes.append(f"{name}: {untrusted}")
        if (r["kind"] == "pr" and not prov["created"] and not (self.a.no_second or self.a.open_only or self.a.then)
                and r["number"] not in self.catchup_only):
            r["earlier"] = _earlier_report(self.cfg, self.ports, r, self.notes)   # 新しい会話を起動する前に（起動すると、それがいちばん新しい記録になる）
        got = launch.start(r, prov["pane"], self.ports.term)
        if got["status"] == "ready":
            return r, prov["pane"]
        self.results[r["number"]] = got["status"]
        self.notes.append(f"{name}: {got['detail']}")
        return None

    def _end_old(self, r):
        """送り直す PR の古い会話を終え、その場所の作業場を畳む。続けてよければ真（できなければ結末を close_failed にして偽）。"""
        # 古い会話を終え、その場所の作業場を畳む（checkout は残し、下の provision が同じ場所を開き直す）
        closed, why = _end_conversation(self.ports, r["path"])
        if closed != "closed":
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 送り直す前に古い会話を終えられなかった（{why}）")
            return False
        rel = clean.release(self.repo.source, r["path"], self.ports.term)
        if rel["status"] == "close_failed":
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 古い作業場を閉じられなかった（{rel['detail']}）")
            return False
        return True

    def _link_issue(self, r):
        """ブランチの無い issue に、既定のブランチからブランチを作って結び、r の head にする。結べなければ偽（結末は provision_failed）。"""
        repo, ports = self.repo, self.ports
        try:
            linked = provision.link_branch(repo, r["number"], ports.default_branch(repo), ports.gh, ports.gh_env(repo))
        except (ghx.GhError, gitx.GitError) as e:
            linked, why = [], str(e)
        else:
            why = "結んだ後の読み戻しで、issue に結んだブランチが見えない"
        if not linked:
            self.results[r["number"]] = "provision_failed"
            self.notes.append(f"issue #{r['number']}: ブランチを結べなかった（{why}）")
            return False
        r["head"] = linked[0]
        return True

    def _mark_place(self, r, prov, name, gh_user):
        """開いた PR の作業場の属性を整える: 本社から写った属性を消し、開いた印と gh のアカウントを書く。書けなければ notes に。"""
        repo, ports = self.repo, self.ports
        if prov["created"]:
            # 作ったばかりの PR の作業場に本社から写った属性を消す（残ると、そこで起動した PR の会話が窓口の役の本文を受ける）。本社が
            # worktree の id を書いた属性なら、読む側は写しを空と読むので、写しを丸ごと消す（drop_copies）。id の無い前の版の属性は、本社と同じ値の物を消す
            try:
                gone = provision.copied(ports.attrs(repo.source), ports.attrs(prov["path"]))
                if gone:
                    provision.mark(prov["path"], repo.source, gone, ports.git)
                else:
                    provision.drop_copies(prov["path"], ports.git)
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"{name}: 本社から写った属性を消せなかった（{e}）。この作業場の会話が本社の役の本文を受ける")
        try:
            # dispatch が開いた役の無い会話の作業場の印。その会話のターンの終わりに、--say の知らせだけを受ける待ち受けが張られる（wake_hook.plain_plan）
            if not ports.attrs(prov["path"]).get(wake.OPENED):
                provision.mark(prov["path"], repo.source, {wake.OPENED: r["kind"]}, ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"{name}: 作業場に開いた印を書けなかった（{e}）。この会話には --say の知らせが届かない")
        try:
            # 会話の gh のアカウント（role_hook.put_env が GH_TOKEN に入れる）。書かないと、会話の gh がその人の今のアカウントで動き、
            # 読めないリポジトリで /catchup が止まる（2026-11-05、guided-resolver の PR の作業場 9 つ。タスク 4a8deb）
            if gh_user and ports.attrs(prov["path"]).get("gh-user") != gh_user:
                provision.mark(prov["path"], repo.source, {"gh-user": gh_user}, ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"{name}: 作業場に gh のアカウント {gh_user} を書けなかった（{e}）。この会話の gh はその人の今のアカウントで動く")

    def _mark_open_only(self, ready):
        # 開くだけ。PR は控えに開いた印を書き、印が残る間は一覧の回が会話を送り直さない（at と head は開いた時の物。会話を閉じた後は、
        # 開いた後に相手の動きが有れば一覧の回が新しい会話を開いて /catchup を送り、控えをふつうの物に書き換える）
        for r, _ in ready:
            self.results[r["number"]] = "opened"
            if r["kind"] == "pr":
                self.sent[sent_key(self.repo, r["number"])] = {"at": self.ports.now(), "head": self.ports.head_sha(r["path"]), "via": OPEN_ONLY}
        if ready and self.sent_ok:
            self.ports.save_sent(self.cfg.limits_dir, self.sent)
        elif any(r["kind"] == "pr" for r, _ in ready):
            self.notes.append("控えを読めなかったので、--open-only で開いた印を書いていない。会話を開いたままにすると、相手の新しい返事が"
                              "付いた後の一覧の回が、その会話に /catchup を送り直す")

    def _send_then(self, ready):
        """--then のコマンドを打ち（_type_then）、控えを書き、/catchup の終わった PR のページを扱う。"""
        told, caught = _type_then(self.cfg, self.repo, self.ports, self.a.then, ready, self.direct, self.results, self.sent)
        self.notes += told
        if self.sent_ok:
            self.ports.save_sent(self.cfg.limits_dir, self.sent)
        opened = self.ports.open_pages(self.repo, caught) if caught else None
        if opened:
            self.notes.append(opened)

    def _send(self, ready, second):
        """起動した会話に /catchup と 2 ターン目の文を並べて送り（turn.catchup_then_second）、送れた PR の控えを書く。"""
        ports, listing = self.ports, self.listing
        # 送った時刻は 1 ターン目を送る直前（その後の動きを「新しい返事」と見る）、head はその時の場所の head（force-push の見分け）
        # 自分の番でなくなった PR の会話を閉じる（_step_back）のは、一覧の回で送った物だけなので、その印を付けておく
        stamp = {r["number"]: {"at": ports.now(), "head": ports.head_sha(r["path"]), **({"via": "listing"} if listing else {})}
                 for r, _ in ready}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(ready)) as pool:
            futures = {r["number"]: pool.submit(turn.catchup_then_second, r["number"], pane, second[r["number"]], ports.term,
                                                catchup=ports.catchup_command(r["account"].get("config_dir")),
                                                state=(lambda r=r: ports.state(r["account"].get("config_dir"), r["path"])),
                                                earlier=r.get("earlier"))
                       for r, pane in ready}
            self.results.update({n: f.result() for n, f in futures.items()})
        for r, _ in ready:
            if self.results.get(r["number"]) == "sent" and r["kind"] == "pr":
                self.sent[sent_key(self.repo, r["number"])] = stamp[r["number"]]
                if r["number"] in self.refresh:
                    self.results[r["number"]] = "refreshed"
        if self.sent_ok:
            ports.save_sent(self.cfg.limits_dir, self.sent)

    def _measure(self, ready, second):
        """送った後の使用率を測って 1 件あたりの見積もりの材料に足し、送り終えた PR の /catchup のページを扱う。"""
        cfg, ports = self.cfg, self.ports
        # 1 件あたりの使用率は、/catchup の終わりまで待った件だけで測る（待たずに送った件は、測る時にまだ使っていない）
        counts = collections.Counter(r["account"]["name"] for r, _ in ready if second[r["number"]] is not None)
        measured = [n for n in counts if n in self.metered]
        if measured:
            ports.refresh_limits(cfg, measured)
            try:
                ports.save_cost(cfg.limits_dir, cost.samples(self.before, ports.read_limits(cfg.limits_dir, measured), counts))
            except cost.CostError as e:
                self.notes.append(f"{e}（この回の測った値は書かなかった）")
        # 起動した会話には /catchup のページを開かせていない（launch の ATTENTION_CATCHUP_OPEN=0）。送り終えた件だけ、ここで 1 回扱う（旗が 1 なら開き、既定は path を報告に出す）
        opened = ports.open_pages(self.repo, [r["number"] for r, _ in ready
                                              if r["kind"] == "pr" and self.results.get(r["number"]) in ("sent", "refreshed")])
        if opened:
            self.notes.append(opened)

    def tidy(self):
        """一覧で回すとき: 閉じた PR と自分の番でない PR の場所を片付け（_tidy）、部署の窓を閉じ（step_back_departments）、部署を畳む。"""
        a, cfg, repo, ports = self.a, self.cfg, self.repo, self.ports
        self.notes += _tidy(cfg, repo, ports, a.dry_run, self.found, self.turn_numbers, self.sent, self.limited)
        # 前に開いていたブランチの PR が自分の番に居る部署は、今のブランチの PR が自分の番から外れても窓を閉じない
        waiting = {x["path"] for x in self.past_places}
        self.notes += step_back_departments(cfg, repo, ports, a.dry_run, [x for x in self.dept_places if x["path"] not in waiting],
                                            self.depts, self.dept_turn, self.limited)
        self.notes += fold_departments(a, cfg, repo, ports, self.dept_places, self.depts)


def _type_then(cfg, repo, ports, then, ready, direct, results, sent):
    """--then のコマンドを、PR ごとに 1 本ずつ前のターンの終わりを待って順に打つ（turn.in_order。PR どうしは並べて走らせる）。
    ready は起動したばかりの会話（/catchup <番号> を頭に足して打つ）、direct は開いていた手すきの会話（PR の番号 → (ペイン, sessions の行)。
    --then のコマンドだけを打つ）。結末の語を results に、/catchup の終わった開いたばかりの PR の送った印を sent に書き、何本目まで
    打ったかを PR ごとに控え（wiring.THEN_FILE）に書く。(報告の頭に足す行, /catchup の終わった PR の番号) を返す。"""
    dirs = {x.name: x.config_dir for x in cfg.accounts}
    jobs = {}   # PR の番号 → (ペイン, 打つコマンドの並び, その会話の場所, アカウントの設定の置き場, 開いたばかりか)
    for r, pane in ready:
        jobs[r["number"]] = (pane, [f"{ports.catchup_command(r['account'].get('config_dir'))} {r['number']}", *then], r["path"],
                             r["account"].get("config_dir"), True)
    for n, (pane, s) in direct.items():
        jobs[n] = (pane, list(then), s["cwd"], dirs.get(s["account"]), False)
    if not jobs:
        return [], []
    stamp = {r["number"]: {"at": ports.now(), "head": ports.head_sha(r["path"])} for r, _ in ready}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {n: pool.submit(turn.in_order, pane, cmds, ports.term,
                                  state=(lambda d=d, at=at: ports.state(d, at)))
                   for n, (pane, cmds, at, d, _) in jobs.items()}
        got = {n: f.result() for n, f in futures.items()}
    notes, caught = [], []
    for n, (word, typed) in sorted(got.items()):
        _, cmds, _, _, new = jobs[n]
        results[n] = word
        if new and (typed >= 2 or typed == 1 and word in ("busy", turn.TYPING)):
            # /catchup のターンは終わった（2 本目を打てた・打つ前に止めた）。ふつうの --pr と同じ控えを書く
            sent[sent_key(repo, n)] = stamp[n]
            caught.append(n)
        rest = cmds[typed:]
        notes.append(f"#{n}: " + ("開いた会話に /catchup と --then の計 " if new else "開いていた会話に --then の ") + f"{len(cmds)} 本のうち {typed} 本を打った"
                     + (f"（打っていない: {', '.join(rest)}。訳は {word}）" if rest else ""))
        try:
            ports.save_then(cfg.limits_dir, sent_key(repo, n), {"at": ports.now(), "commands": cmds, "typed": typed, "outcome": word,
                                                             "conversation": "opened" if new else "open"})
        except OSError as e:
            notes.append(f"#{n}: --then の控え {wiring.THEN_FILE} を書けなかった（{e}）。打った本数は上の行だけに残る")
    return notes, caught


def place_gh_user(repo, config_path, g):
    """その repo の作業場（部署・PR の作業場・本社）に書く gh のアカウント（属性 company.gh-user）。--task と同じ決め方
    （role.gh_user: dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user）。無ければ None。"""
    info = tree.read_info(repo.source, os.path.dirname(config.path_of(config_path, os.environ)), g)
    return role.gh_user(repo.gh_user, role.load(info["path"], info["text"]))[0]


def _name(row):
    return f"{'issue ' if row.get('kind') == 'issue' else ''}#{row['number']}"


def _held_row(p, outcome, places, kind="pr"):
    return {"number": p["number"], "kind": kind, "title": p["title"], "head": p["head"], "url": p.get("url"), "fork": False,
            "outcome": outcome, "account": None, "path": places.get(p["head"])}


def _tidy(cfg, repo, ports, dry_run, found, turn_numbers=None, sent=None, limited=frozenset()):
    """閉じた PR（MERGED・CLOSED）のブランチの場所を片付ける（一覧で回すときだけ）。元の clone の linked worktree だけを見る（clean.candidates）。
    会話が 1 つだけ開いていて、手すきで手元の作業も無ければ、会話を終え、会話の一覧を取り直して居ないことを確かめてから消す。
    作業中・会話が 2 つ以上・手元の作業の有る場所は残して名指す。返すのは報告の頭に置く行。読めない・終えられない物は、その場所の
    行にして続ける。
    開いている PR で自分の番（turn_numbers。whose-turn の一覧。読めなければ main がその前に止まる）でない物は、_step_back で会話を終えて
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
            out += _step_back(repo, ports, dry_run, r, sess, sent or {}, r["number"] in limited)
            continue
        line = _tidy_row(cfg, repo, ports, dry_run, r, sess, changed)
        if line:
            out.append(line)
    return out


def _tidy_row(cfg, repo, ports, dry_run, r, sess, changed):
    """_tidy の閉じた PR の場所 1 つ分。報告の 1 行（触らない場所は None）。"""
    finished = r["state"] in clean.FINISHED
    if r["reason"] == "session" and finished:
        line, r = _tidy_session(cfg, ports, dry_run, r, sess, changed)
        if line:
            return line
    if finished and r["reason"] in ("dirty", "unpushed"):
        return f"{cleans._where(r)}: 閉じた PR だが、手元の作業が有るので残した"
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
    mine = sessions_at(sess, r["path"])
    files = changed(r["path"])
    head = clean.in_pr(r["path"], r["pr_head"], ports.head_sha, ports.is_ancestor)
    local = (not ports.is_clean(r["path"]) or ports.stashed(r["path"], r["branch"]) or not head or files)
    if len(mine) > 1:
        return f"{cleans._where(r)}: 閉じた PR だが、会話が {len(mine)} つ開いているので残した", r
    if any(x["status"] != "idle" for x in mine) or local:
        return f"{cleans._where(r)}: 閉じた PR だが、会話が作業中か手元の作業が有るので残した", r
    if dry_run:
        return f"{cleans._where(r)}: 閉じた PR なので、会話を終えて片付ける", r
    closed, why = _end_conversation(ports, r["path"])
    if closed != "closed":
        return f"{cleans._where(r)}: 閉じた PR の会話を終えられなかったので残した（{why}）", r
    try:
        left = sessions_at([s for acc in cfg.accounts for s in ports.list_sessions(acc.config_dir)], r["path"])
    except chat.Error as e:
        return f"{cleans._where(r)}: 会話を終えた後の一覧を読めないので残した（{e}）", r
    if left:
        return f"{cleans._where(r)}: 会話を終えた後も、その場所に会話が見えるので残した", r
    return None, {**r, "head": head, "removable": True, "reason": None}


def _step_back(repo, ports, dry_run, r, sess, sent, limited=False):
    """自分の番でなくなった開いている PR の場所で、dispatch が開いた会話を終えて herdr の作業場を閉じる（worktree は残す。自分の番に戻れば、
    一覧の回が同じ場所に新しい会話を立てる）。送り直し（fresh.decide の refresh）と同じく、会話が 1 つだけで手すき・未コミットの変更も
    手元にしか無い commit も無いときだけ。加えて、dispatch が一覧の回で送った会話（控えに一覧の回の印が有り、会話の起動が送った時より前）
    だけを閉じる。持ち主が自分で開いた会話と、--pr・--issue で開いた会話と、印を書く前の版の控えの会話には触らず、触らない訳を報告の
    行に書く（_not_listed_why）。limited（whose-turn がその PR の材料を取り切れなかった）なら、自分の番でないという判定が取りこぼしの上に立つので閉じない。返すのは報告の行。"""
    rec = _sent_record(sent.get(sent_key(repo, r["number"])))
    mine = sessions_at(sess, r["path"])
    if not mine:
        return []
    why = _not_listed_why(rec, mine)
    if why:
        return [f"{cleans._where(r)}: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（{why}）"]
    if limited:
        return [f"{cleans._where(r)}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので会話を残した"]
    path = r["path"]
    local = _local_work(ports, path, r["branch"], rec)
    if mine[0]["status"] != "idle" or not ports.is_clean(path) or local:
        return [f"{cleans._where(r)}: 自分の番でない PR だが、会話が作業中か手元の作業が有るので会話を残した"]
    if dry_run:
        return [f"{cleans._where(r)}: 自分の番でない PR なので、会話を終えて作業場を閉じる（worktree は残す）"]
    closed, why = _end_conversation(ports, path)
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
    持ち主に閉じない訳が見えるように、_step_back が報告の行に書く（2026-10-20 に、前の版で送った会話が訳を出さずに残った）。"""
    if len(mine) > 1:
        return f"同じ手元に会話が {len(mine)} つ開いている"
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
