"""PR と issue を開く回（入口の dispatch.py の --pr・--issue と、引数なしの一覧で回すとき）。prs → sessions →（一覧で回すときは fresh）→
accounts → assign → provision → PR の部署を立てる（prdept.open_pr）→ turn → report の順に呼び、/catchup と 2 ターン目の文を送る。
その 1 回の状態と段は _Listing が持つ。PR・issue ごとに、組み込みの役「PR」の部署（名前は「#<番号>」）を立てる（2026-12-10 に、役の無い
前で動く会話から替えた。タスク 957fdb）。送った控えはその部署の属性に書く（catchup_sent.sent_of）。
決まりは部品に分けて持つ: どれが作業の部署の物か（catchup_depts.py）・開いている会話をどう扱うか（catchup_judge.py）・部署の窓を閉じる時
（catchup_stepback.py）・スレッドを部署に頼む時（catchup_ask.py）・部署を畳む時（catchup_fold.py）・部署でない場所の片付け（catchup_tidy.py）・
送った控えの形（catchup_sent.py）。issue の 1 件・前の報告・--then を打つ部品は catchup_open.py。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import collections
import concurrent.futures
import functools
import typing

import catchup_ask
import catchup_depts
import catchup_fold
import catchup_judge
import catchup_open
import catchup_sent
import catchup_stepback
import catchup_tidy
import deptstart
import ghx
import gitx
import movestop
import prdept
from nodes import accounts, assign, clean, cost, provision, prs, report, sessions, turn
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Iterable, Mapping, Sequence
    from depttypes import Prepared
    from movetypes import StoppedPlace
    from plantypes import OpenItem, OpenWord, PlanRow
    from porttypes import Place, Term
    from rounds import Round


THEN_IN: typing.Final = "type_in"   # --dry-run の結末の語: --then のコマンドを、開いている会話に立て直さずに打つ見込み


def _listing(rnd: Round) -> int:
    """PR と issue を開く回（--tree・--check・--land・--task などの早く返す回の後）。rnd は入口の 1 回（rounds.Round）。一覧で回すときは、送り直しと片付けもする。
    段は _Listing が持つ: 読む（gather）→ 作業の部署の PR を外す（set_departments_aside）→ 開いている会話を見る（judge_talks）→
    アカウントに割り振る（plan）→ 開いて送る（open_assigned）→ 片付ける（tidy）。"""
    problems, notes = rnd.ports.preflight(rnd.cfg)
    notes = list(rnd.cfg.notes) + notes
    if problems:
        print("止めた（始める前の確かめで足りない物）:")
        print("\n".join(f"- {p}" for p in problems))
        return 2
    run = _Listing(rnd, notes)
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


def _busy_panes(h: Term, place: Place | StoppedPlace) -> list[str]:
    """その場所の作業場のペインのうち、前でシェルでも裏の会話の attach の画面でもない物（clean.release が閉じるのを断る物。attach の画面は
    送り直しが先に閉じる）の ID の並び。読めなければ term.Error。"""
    return [x["pane_id"] for x in h.panes() if place.get("workspace") and x.get("workspace_id") == place["workspace"]
            and not h.shell_in_front(x["pane_id"]) and not chat.attach_view(h.foreground(x["pane_id"]))]


class _Listing:
    """_listing の 1 回の状態（読んだ PR・会話・場所・判定・割り振り・結末・報告の頭の行）と、その段。
    notes は _listing が作った list で、段は同じ list に足す（catchup_open.issue_item・catchup_open.earlier_report も同じ list に足す）。"""

    def __init__(self, rnd: Round, notes: list[str]) -> None:
        self.rnd, self.a, self.cfg, self.repo, self.ports, self.notes = rnd, rnd.a, rnd.cfg, rnd.repo, rnd.ports, notes
        self.listing = self.a.issue is None and not self.a.pr   # 一覧で回す（送り直しと片付けもする）
        self.my_prs: Sequence[OpenItem] = []   # 開く PR か issue（gather が読む）
        self.limited: set[int] = set()   # 走査の上限に当たった PR（whose-turn の limited。一覧で回すときだけ読む）
        self.depts = catchup_depts.Depts()   # 作業の部署の物（一覧で回すときだけ set_departments_aside が埋める）
        self.held: list[PlanRow] = []   # 開かずに報告に並べる行

    def gather(self) -> int | None:
        """自分の番の PR（--pr・--issue なら名指しの物）・会話の一覧・場所を読む。止めるなら終了の値、続けるなら None。"""
        a, repo, ports = self.a, self.repo, self.ports
        try:
            if a.issue is not None:
                self.my_prs = [catchup_open.issue_item(repo, a.issue, ports, self.notes)]
            elif a.pr:
                self.my_prs = catchup_open.named_items(repo, a.pr, ports)
            else:
                self.my_prs, self.limited = ports.fetch_prs(repo)
            self.listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in self.cfg.accounts}
            self.found = ports.places(repo)
        except (prs.PrsError, chat.Error, ghx.GhError, term.Error) as e:
            print(f"止めた: {e}")
            return 1
        if self.my_prs and self.my_prs[0].get("closed"):
            # 閉じた issue にはブランチを作らない（作る前に止める）
            print("\n".join(report.lines([catchup_open.held_row(self.my_prs[0], "issue_closed", {}, kind="issue")], {}, self.notes)))
            return 0
        return None

    def set_departments_aside(self) -> None:
        """一覧で回すとき、作業の部署の PR を開く物と場所から外す（部署へ回す案内は notes に）。"""
        self.depts, told = catchup_depts.set_aside(self.rnd, self.my_prs, self.found, self.listed)
        self.notes += told
        self.my_prs = [p for p in self.my_prs if not self.depts.holds(p)]
        self.found = [p for p in self.found if p.get("branch") not in self.depts.names]

    def judge_talks(self) -> None:
        """場所と会話を引き、開いている会話から PR ごとの扱いを決める（judged。catchup_judge.Judge）。"""
        self.places = deptstart._branch_places(self.found)
        self.turn_numbers = {p["number"] for p in self.my_prs}   # 自分の番の PR（片付けで、自分の番でない PR の部署を見分ける）
        self.sess = sessions.collect(self.listed, self.ports.branch, self.ports.origin)
        self.judged = catchup_judge.Judge(self.rnd, self.places, self.sess, self.notes)
        self.judged.judge(self.my_prs)

    def plan(self) -> None:
        """開かない PR を報告の行と部署への頼みに写し、残る PR をアカウントに割り振る（the_plan。使用率の測りの前の値は before）。"""
        a, cfg, ports = self.a, self.cfg, self.ports
        self.held += [catchup_open.held_row(p, "no_news", self.places) for p in self.my_prs if p["number"] in self.judged.quiet]
        self.held += [catchup_open.held_row(p, "department", self.places) for p in self.my_prs if p["number"] in self.judged.in_dept]
        self.notes += catchup_ask.ask_departments(self.rnd, self.depts.owed, self.depts.places + self.depts.past_places())
        self.my_prs = [p for p in self.my_prs if p["number"] not in self.judged.quiet | self.judged.in_dept]
        staying = [x for x in self.sess if not any(x is r for r in self.judged.refresh.values())]
        self.metered = [x.name for x in cfg.accounts if x.limits]
        if not a.dry_run:
            ports.refresh_limits(cfg, self.metered)
        self.before = ports.read_limits(cfg.limits_dir, self.metered)
        ranked = accounts.rank(cfg.accounts, self.before, cfg, ports.now(), accounts.count_running(self.listed))
        try:
            est = cost.estimate(ports.load_cost(cfg.limits_dir))
        except cost.CostError as e:
            est = None
            self.notes.append(f"{e}（まだ測っていないものとして割り振る）")
        self.the_plan = assign.plan(self.repo, self.my_prs, assign.Opened(sessions.open_keys(staying), {s["cwd"] for s in staying if s["cwd"]}),
                                    assign.Pool(ranked, cfg.limit_percent, est), self.places)
        if any(r["outcome"] in ("assigned", "no_account") for r in self.the_plan):
            self.notes.append(catchup_open.cost_note(est, cfg.limit_percent))

    def open_assigned(self) -> None:
        """割り振った PR を開いて /catchup と 2 ターン目の文を送る（--dry-run なら見込みの結末だけ）。結末は results に。"""
        self.results: dict[int, OpenWord] = dict(self.judged.verdicts)
        assigned = self._assigned()
        if self.a.open_only and assigned:
            self.notes.append("--open-only なので、開いた会話に /catchup も 2 ターン目の文も送らない（会話で手で打つ）")
        if self.a.dry_run:
            self._dry_run(assigned)
        else:
            self._open_and_send(assigned)

    def _assigned(self) -> list[PlanRow]:
        """割り振った PR（--then で開いている会話に打つ物を除く）。PR には前に送った時の head と fork の PR かを書く。"""
        assigned = [r for r in self.the_plan if r["outcome"] == "assigned" and r["number"] not in self.judged.direct]
        # fork の PR（head が別のリポジトリ）は作業場を作らない。whose-turn の一覧は fork かを持たないので、開く PR だけ問う
        for r in assigned:
            if r["kind"] == "pr":
                r["sent_head"] = catchup_sent.sent_of(self.judged.attrs(self.places.get(r["head"] or "")))["head"]
            if r["kind"] == "pr" and not self.a.pr:
                try:
                    r["fork"] = bool(self.ports.pr_info(self.repo, r["number"]).get("fork"))
                except ghx.GhError as e:
                    self.notes.append(f"#{r['number']}: fork の PR かを読めない（{e}）")
        return assigned

    def _dry_run(self, assigned: Iterable[PlanRow]) -> None:
        self.results.update({n: THEN_IN for n in self.judged.direct})
        for r in assigned:
            self.results[r["number"]] = "refresh" if r["number"] in self.judged.refresh else provision.would(r, self.found)
            if r["kind"] == "issue" and not r["head"]:
                self.notes.append(f"issue #{r['number']}: 結んだブランチが無いので、既定のブランチからブランチを作って issue に結ぶ（gh issue develop）")

    def _open_and_send(self, assigned: Sequence[PlanRow]) -> None:
        """割り振った PR を開き（_open_one）、--open-only なら印だけ、--then ならコマンドを打ち、ほかは /catchup と 2 ターン目の文を送る。"""
        a, repo = self.a, self.repo
        ready = []
        try:
            gh_user = catchup_open.place_gh_user(repo, a.config, self.ports.git) if assigned else None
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
        second = {r["number"]: None if (a.no_second or r["kind"] == "issue" or r["number"] in self.judged.catchup_only)
                  else repo.second_prompt for r, _ in ready}
        self.notes.extend(f"#{r['number']}: 自分の PR でレビュアーが付いていないので、/catchup だけ送った"
                          for r, _ in ready if r["number"] in self.judged.catchup_only and not (a.no_second or a.then))
        if a.then:
            # 開いた会話には /catchup の後に --then のコマンドを、開いていた会話には --then のコマンドだけを、1 本ずつ順に打つ
            # （2 ターン目の文は送らない）。ready から外し、下の 2 ターン目までの道に乗せない
            self._send_then(ready)
            ready = []
        if ready:
            self._send(ready, second)
            self._measure(ready, second)

    def _open_one(self, r: PlanRow, gh_user: str | None) -> tuple[PlanRow, PaneId] | None:
        """割り振った PR 1 件の場所を開いて PR の部署を立てる（prdept.open_pr）。立てば (r, 部署の窓のペイン)、立たなければ None
        （結末は results に）。"""
        if r["number"] in self.judged.refresh and not self._end_old(r):
            return None
        if r["kind"] == "issue" and not r["head"] and not self._link_issue(r):
            return None
        prov = provision.prepare(r, self.repo, self.ports.term, self.ports.git)
        name = catchup_open.name(r)
        if prov["detail"]:
            self.notes.append(f"{name}: {prov['detail']}")
        if prov["status"] != "ready":
            self.results[r["number"]] = prov["status"]
            return None
        path, pane = prov["path"], prov["pane"]
        assert path is not None and pane is not None   # ready の場所は、場所もペインも在る
        r["path"] = path
        self._drop_copies(prov, path, name)
        if (r["kind"] == "pr" and not prov["created"] and not (self.a.no_second or self.a.open_only or self.a.then)
                and r["number"] not in self.judged.catchup_only):
            r["earlier"] = catchup_open.earlier_report(self.cfg, self.ports, r, self.notes)   # 新しい会話を起動する前に（起動すると、それがいちばん新しい記録になる）
        got, told = prdept.open_pr(self.rnd, r, prov, gh_user)
        self.notes += [f"{name}: {x}" for x in told]
        if got == "started":
            return r, pane
        self.results[r["number"]] = got
        return None

    def _end_old(self, r: PlanRow) -> bool:
        """送り直す PR の部署の会話を止め（--move と同じ手。movestop.stop_talk）、その場所の作業場を畳む。続けてよければ真
        （できなければ結末を close_failed にして偽）。"""
        # 部署の会話を止め、その場所の作業場を畳む（checkout と部署の属性は残し、下の provision と部署の起動が同じ場所を開き直す）
        place: Place | StoppedPlace = provision.find(self.found, r["head"]) or {"path": catchup_open.place_of(r)}
        # 作業場を閉じられないなら、会話を止める前に断る（止めた後に閉じられず、会話の無い窓が残るのを防ぐ）
        try:
            busy = _busy_panes(self.ports.term, place)
        except term.Error as e:
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 送り直す前に部署の窓を読めなかった（{e}）")
            return False
        if busy:
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 部署の作業場のペイン {', '.join(busy)} の前でシェルでない物が動いているので、会話を止めずに残した")
            return False
        why = movestop.stop_talk(self.cfg, {"root": self.repo.source}, place, self.ports)
        if why:
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 送り直す前に部署の会話を止められなかった（{why}）")
            return False
        rel = clean.release(self.repo.source, catchup_open.place_of(r), self.ports.term)
        if rel["status"] == "close_failed":
            self.results[r["number"]] = "close_failed"
            self.notes.append(f"#{r['number']}: 古い作業場を閉じられなかった（{rel['detail']}）")
            return False
        return True

    def _link_issue(self, r: PlanRow) -> bool:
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

    def _drop_copies(self, prov: Prepared, path: str, name: str) -> None:
        """作ったばかりの PR の作業場から、本社から写った属性を消す。消せなければ notes に。部署の属性は、この後の部署の起動が書く。"""
        repo, ports = self.repo, self.ports
        if prov["created"]:
            # 作ったばかりの PR の作業場に本社から写った属性を消す（残ると、そこで起動した PR の会話が窓口の役の本文を受ける）。本社が
            # worktree の id を書いた属性なら、読む側は写しを空と読むので、写しを丸ごと消す（drop_copies）。id の無い前の版の属性は、本社と同じ値の物を消す
            try:
                gone = provision.copied(ports.git.worktree_attrs(repo.source), ports.git.worktree_attrs(path))
                if gone:
                    self.rnd.mark(path, gone)
                else:
                    provision.drop_copies(path, ports.git)
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"{name}: 本社から写った属性を消せなかった（{e}）。この作業場の会話が本社の役の本文を受ける")

    def _mark_sent(self, r: PlanRow, stamp: Mapping[str, str | None]) -> None:
        """PR の部署の属性に、送った控え（catchup_sent.sent_marks の形）を書く。書けなければ notes に。"""
        try:
            self.rnd.mark(catchup_open.place_of(r), stamp)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"#{r['number']}: 部署の属性に送った控えを書けなかった（{e}）。次の一覧の回は、前に送った時刻が無いものとして読む")

    def _mark_open_only(self, ready: Iterable[tuple[PlanRow, PaneId]]) -> None:
        # 開くだけ。PR は部署の属性に開いた印を書き、印が残る間は一覧の回が会話を送り直さない（at と head は開いた時の物。会話を閉じた後は、
        # 開いた後に相手の動きが有れば一覧の回が新しい会話を開いて /catchup を送り、控えをふつうの物に書き換える）
        for r, _ in ready:
            self.results[r["number"]] = "opened"
            if r["kind"] == "pr":
                self._mark_sent(r, catchup_sent.sent_marks(self.ports.now(), self.ports.head_sha(catchup_open.place_of(r)), catchup_sent.OPEN_ONLY))

    def _send_then(self, ready: Sequence[tuple[PlanRow, PaneId]]) -> None:
        """--then のコマンドを打ち（catchup_open.type_then）、控えを書き、/catchup の終わった PR のページを扱う。"""
        stamp = {r["number"]: catchup_sent.sent_marks(self.ports.now(), self.ports.head_sha(catchup_open.place_of(r))) for r, _ in ready}
        told, caught = catchup_open.type_then(self.rnd, ready, self.judged.direct, self.results)
        self.notes += told
        for r, _ in ready:
            if r["number"] in caught and r["kind"] == "pr":
                self._mark_sent(r, stamp[r["number"]])   # /catchup のターンが終わった物だけ。ふつうの --pr と同じ控え
        opened = self.ports.open_pages(self.repo, caught) if caught else None
        if opened:
            self.notes.append(opened)

    def _send(self, ready: Sequence[tuple[PlanRow, PaneId]], second: Mapping[int, str | None]) -> None:
        """起動した会話に /catchup と 2 ターン目の文を並べて送り（turn.catchup_then_second）、送れた PR の控えを書く。"""
        ports, listing = self.ports, self.listing
        # 送った時刻は 1 ターン目を送る直前（その後の動きを「新しい返事」と見る）、head はその時の場所の head（force-push の見分け）。
        # 一覧の回で送った物には、その印を付けておく
        stamp = {r["number"]: catchup_sent.sent_marks(ports.now(), ports.head_sha(catchup_open.place_of(r)), catchup_sent.LISTING if listing else None)
                 for r, _ in ready}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(ready)) as pool:
            talks = {r["number"]: turn.Talk(pane, ports.term, functools.partial(ports.state, catchup_open.account_of(r).get("config_dir"), catchup_open.place_of(r)))
                     for r, pane in ready}
            futures = {r["number"]: pool.submit(turn.catchup_then_second, talks[r["number"]], r["number"], second[r["number"]],
                                                catchup=catchup_open.catchup_of(ports, r), earlier=r.get("earlier"))
                       for r, _ in ready}
            self.results.update({n: f.result() for n, f in futures.items()})
        for r, _ in ready:
            if self.results.get(r["number"]) == "sent" and r["kind"] == "pr":
                self._mark_sent(r, stamp[r["number"]])
                if r["number"] in self.judged.refresh:
                    self.results[r["number"]] = "refreshed"

    def _measure(self, ready: Sequence[tuple[PlanRow, PaneId]], second: Mapping[int, str | None]) -> None:
        """送った後の使用率を測って 1 件あたりの見積もりの材料に足し、送り終えた PR の /catchup のページを扱う。"""
        cfg, ports = self.cfg, self.ports
        # 1 件あたりの使用率は、/catchup の終わりまで待った件だけで測る（待たずに送った件は、測る時にまだ使っていない）
        counts = collections.Counter(catchup_open.account_of(r)["name"] for r, _ in ready if second[r["number"]] is not None)
        measured = [n for n in counts if n in self.metered]
        if measured:
            ports.refresh_limits(cfg, measured)
            try:
                ports.save_cost(cfg.limits_dir, cost.samples(self.before, ports.read_limits(cfg.limits_dir, measured), counts))
            except cost.CostError as e:
                self.notes.append(f"{e}（この回の測った値は書かなかった）")
        # 起動した会話には /catchup のページを開かせていない（launch の ATTENTION_CATCHUP_OPEN=0）。送り終えた件だけ、ここで 1 回、フォーカスを取らずに開く（旗が 0 なら開かず path を報告に出す）
        opened = ports.open_pages(self.repo, [r["number"] for r, _ in ready
                                              if r["kind"] == "pr" and self.results.get(r["number"]) in ("sent", "refreshed")])
        if opened:
            self.notes.append(opened)

    def tidy(self) -> None:
        """一覧で回すとき: 閉じた PR の場所と PR の部署を片付け、自分の番でない PR の部署の窓を閉じ（catchup_tidy.tidy）、作業の部署の窓を
        閉じ（catchup_stepback.step_back）、作業の部署を畳む。"""
        depts, turn = self.depts, catchup_stepback.Turn(self.turn_numbers, self.limited)
        self.notes += catchup_tidy.tidy(self.rnd, self.found, turn)
        self.notes += catchup_stepback.step_back(self.rnd, depts.closable(), depts.names, catchup_stepback.Turn(depts.turn, self.limited))
        self.notes += catchup_fold.fold_departments(self.rnd, depts.places, depts.names)
