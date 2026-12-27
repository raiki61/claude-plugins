"""部署を 1 つ立てる回（入口の dispatch.py --task。--ask が宛先の部署を立てるときも同じ道を通る）。ブランチの場所を PR と同じ決まりで開き、
使用率でアカウントを選び、Claude Code の裏の会話を最初の文を付けて起動し、作業場の git の設定に部署の属性を書く（会社の形の設計 4.2・9.1）。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import json
import os
import typing

import aftercalls
import config
import deptbrief
import deptfind
import deptorder
from kit import filex
from kit.outcome import Refused
import ghx
import gitx
import rolelaunch
import roleload
import roster
import wakenames
from nodes import accounts, assign, launch, provision, role, sessions, sync, tree
from ports import chat, term

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from companytypes import Own
    from depttypes import PlaceStatus, StartWord, TalkRef
    from plantypes import PlanItem, PlanRow, TaskRow
    from porttypes import Place
    from rounds import Round
    from wiring import Ports


DEFAULT_ROLE = role.DEFAULT   # --role を渡さず、会社の形に default_role も無いときの役


def _branch_places(places: Iterable[Place]) -> dict[str, str]:
    """worktree の並びから {ブランチ: 場所のパス}（linked worktree だけ）。"""
    return {b: p["path"] for p in places if p.get("linked") and (b := p.get("branch")) and not p.get("prunable")}


def _task(rnd: Round, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
    """部署を 1 つ立てる（会社の形の設計 9.1）。rnd は入口の 1 回（rounds.Round）。
    場所は PR と同じ決まり（provision.prepare_task。herdr が元の clone の子の作業場として
    worktree を作る）、アカウントは同じ割り振り（accounts.rank と assign.plan。1 件なので、使用率が上限に届かないアカウントのうち
    順の頭）。部署の属性を git に書き（provision.mark）、その作業場のペインで Claude Code の裏の会話を起動し（launch.start_background。
    裏の会話が自分で worktree を作らないよう、templates/department-settings.json で worktree.bgIsolation を none にする）、会話の一覧から
    会話の id を読んで属性に足し、同じペインで attach する（launch.attach）。表示名と札は --sync と同じ組み立て（sync）。

    置き場とブランチを下回りが決めるために、Claude Code に worktree を作らせず、先に作った worktree の中で起動する。WorktreeCreate のフックでも
    置き場とブランチは決められた（2026-10-16 に試した）が、フックはその会話の中の全部の worktree（サブエージェントの isolation など）を
    置き換え、フックの作った worktree は claude rm が消さずに断る。

    会社の形は、読む前に origin の既定のブランチを取り直してから読む（provision.refresh_shape。--dry-run では取り直さない）。refreshed は、
    呼んだ側（--ask）がもう取り直したこと。extra_attrs は部署の属性に足す物、tail は返し方の文を組む関数（deptbrief.Brief）。"""
    a = rnd.a
    brief = os.path.abspath(os.path.expanduser(a.brief))
    if not os.path.isfile(brief):
        print(f"止めた: タスクのファイルが無い: {brief}")
        return 2
    run = _TaskStart(rnd, deptbrief.Brief(brief, tail), extra_attrs, refreshed)
    for stage in (run.read_shape, run.preflight, run.read_talks, run.pick_flags, run.check_names, run.read_caller,
                  run.rank_accounts, run.plan_row, run.build_attrs, run.check_room):   # build_attrs は止めない（None を返す）
        stopped = stage()
        if stopped is not None:
            return stopped
    if a.dry_run:
        return run.show_plan()
    stopped = run.prepare()
    if stopped is not None:
        return stopped
    if run.prov["status"] == "ready":
        run.start()
    return run.finish()


class _TaskStart:
    """_task の 1 回の状態（会社の形・役・会話の一覧・場所・選んだアカウント・部署の属性・作業場・結末・注記）と、その段。
    止める段は終了の値を返し、続ける段は None を返す。注記（notes）は preflight が作り、後の段が足していく。"""

    def __init__(self, rnd: Round, brief: deptbrief.Brief, extra_attrs: Mapping[str, str | None] | None = None, refreshed: bool = False) -> None:
        self.cfg, self.repo, self.a, self.ports = rnd.cfg, rnd.repo, rnd.a, rnd.ports   # cfg と repo は preflight がこの会社だけの物に替える
        self.brief, self.extra_attrs, self.refreshed = brief, extra_attrs, refreshed
        self.received = False   # 最初の文がこの部署に届いたか（_receive）

    def read_shape(self) -> int | None:
        """会社の形を読み、部署の役と受け持ちを決める。"""
        a, ports = self.a, self.ports
        # 役の項目（会社の形の [[roles]]）と gh のアカウント。会社の形は --tree と同じ読み方（会社の形の設計 4.7・4.8）
        self.cfg_path = config.path_of(a.config, os.environ)
        self.fetched = None if a.dry_run or self.refreshed else provision.refresh_shape(self.repo.source, ports.git)
        info = self.info = tree.read_info(self.repo.source, os.path.dirname(self.cfg_path), ports.git)
        # 結末の行の部署は「会社/名前」で出す（--retire と同じ形。どの会社に立てたかを打った人が見る。タスク f6e62c）
        self.where = f"{tree.company_name(self.repo.source, info)}/{a.task}"
        shape = self.shape = roleload.load(info["path"], info["text"])
        role_name, why = (a.role, None) if a.role else role.default(shape, DEFAULT_ROLE)
        the_role = Refused(why) if why else role.pick(shape, role_name, a.role is not None)
        if isinstance(the_role, Refused):
            print(f"止めた: {the_role.why}")
            return 2
        self.role_name, self.the_role = role_name, the_role
        # 部署の名前で引いた受け持ち（[[skills]]。名前が同じ物か、「<受け持ち>：<何をするか>」の受け持ちの物。role.duty_of）に model・effort・
        # settings が有れば、役の値より先に効く（settings は役の設定の上に重ねる）。effort の inherit は、呼んだ会話の今の effort
        self.duty = role.duty_of(info["skills"], a.task)
        # 受け持ちの席の役（担当）は、受け持ちの名前でしか立てない。--persistent を名指した回（--move の起動し直しなど）は問わない
        why = None if a.persistent else role.seat_problem(shape, role_name, the_role, info["skills"], a.task)
        if why:
            print(f"止めた: {why}")
            return 2
        # 寿命が always（役か受け持ちの lifetime。role.lifetime_at）なら --persistent と同じ。until-idle・per-ask の受け持ちの部署は畳む部署で立てる
        self.persistent = a.persistent or bool(the_role) and role.lifetime_at(the_role, info["skills"], a.task) == role.ALWAYS
        return None

    def preflight(self) -> int | None:
        """gh のアカウントを決め、始める前の確かめをして、注記を集める。"""
        a, shape, info = self.a, self.shape, self.info
        self.gh_user, gh_note = role.gh_user(self.repo.gh_user, shape), role.gh_user_note(self.repo.gh_user, shape)
        self.repo = self.repo._replace(gh_user=self.gh_user)
        # 始める前の確かめは、部署を立てるこの repo だけを見る（設定の [[repos]] に無い repo も、ほかの repo の足りない物で止めない）
        cfg = self.cfg = self.cfg._replace(repos=(self.repo,))
        names = [x.name for x in cfg.accounts]
        if a.from_account and a.from_account not in names:
            print(f"止めた: --from-account の {a.from_account} が設定の accounts に無い（{', '.join(names)}）")
            return 2
        problems, notes = self.ports.preflight(cfg, task=True)
        self.notes = (list(cfg.notes) + [n for n in [self.fetched] if n] + info["notes"] + shape["problems"]
                      + [p for p in info["problems"] if p not in shape["problems"]]
                      + [n for n in [gh_note] if n]
                      + role.warnings(self.the_role) + notes)
        if problems:
            print("止めた（始める前の確かめで足りない物）:")
            print("\n".join(f"- {p}" for p in problems))
            return 2
        return None

    def read_talks(self) -> int | None:
        """アカウントごとの会話の一覧と、会社の場所の並びを読む。"""
        try:
            self.listed = {acc.name: self.ports.list_sessions(acc.config_dir) for acc in self.cfg.accounts}
            self.found = self.ports.places(self.repo)
        except (chat.Error, term.Error) as e:
            print(f"止めた: {e}")
            return 1
        return None

    def pick_flags(self) -> int | None:
        """起動するモデルと effort を決める。"""
        a, ports = self.a, self.ports
        # 部署だけのモデルと effort（--model・--effort。受け持ち・役の値より先に効く。rolelaunch.launch_spec）。渡さなかったフィールドは、立っている
        # 部署の場所を開き直す回（--move の起動し直し・--task の打ち直し）なら、その場所の属性に残る値を使う（会社の形の値へ戻さない）
        own: Own = {"model": getattr(a, "model", None), "effort": getattr(a, "effort", None)}
        place = provision.find(self.found, a.branch)
        if place and not all(own.values()):
            try:
                kept = rolelaunch.own_of(ports.attrs(place["path"]))
            except (gitx.GitError, OSError):
                kept = {"model": None, "effort": None}
            own = {"model": own["model"] or kept["model"], "effort": own["effort"] or kept["effort"]}
        self.own = own
        (self.model, self.effort), flags_note = rolelaunch.launch_flags(self.the_role, ports.env, self.duty, own)
        if flags_note:
            self.notes.append(flags_note)
        return None

    def check_names(self) -> int | None:
        """同じ名前の会話と、--handover で継いだ名前を止める。ほかの会社で同じ名前の会話が居るアカウントを taken に持つ。"""
        a, ports, found = self.a, self.ports, self.found
        # --move が起動し直す前に止めた、この部署自身の会話（a.replaces の id。chat.same_talk）は、一覧に残っていても会話の一覧から外す
        # （ほかの会話でなく、止めて終わりかけの同じ部署。同じ名前の会話にも、アカウントの並びの動いている会話の数にも数えない。止めた後も
        # 20 秒を超えて一覧に残り、移しが 3 度続けて「同じ名前の会話」で止まった。2026-12-11、java-port の部署「移植」）
        replaced = getattr(a, "replaces", None) or ()
        self.listed = {acc: [s for s in items if not chat.same_talk(s, replaced)] for acc, items in self.listed.items()}
        # 同じ名前の会話。SendMessage の宛先はアカウントの中で、dispatch の
        # 宛て方（「会社/名前」）は会社の中で 1 つに決まれば足りる。同じ会社の中の重なりは止め、ほかの会社の重なりは、そのアカウントを
        # 避けて振る（部署の名前に会社の名前を付けない決まりのまま、会社ごとに同じ名前の受け持ちを並べて立てるため）
        alive = [(acc, s) for acc, items in self.listed.items() for s in items
                 if s.get("name") == a.task and not chat.finished(s)]
        here = [acc for acc, s in alive if s.get("cwd") and any(filex.inside(s["cwd"], p["path"]) for p in found if p.get("path"))]
        if here:
            print(f"止めた: 「{a.task}」という名前の会話がこの会社にもう開いている（アカウント {', '.join(sorted(set(here)))}）。"
                  "宛先が 1 つに決まらないので、別の名前で頼む")
            return 1
        try:
            heir = [w["path"] for w in ports.git.listed_worktrees(self.repo.source) if a.task in gitx.inherited_names(ports.attrs(w["path"]))]
        except (gitx.GitError, OSError):
            heir = []   # 場所を読めなければ、ここでは止めない（宛先を引く --ask が、同じ名前の場所が 2 つ以上あれば止める）
        if heir:
            print(f"止めた: 「{a.task}」は、この会社の部署（{'、'.join(heir)}）が --handover で継いだ名前。その名前宛てのタスクと結果報告の返し先は"
                  "継いだ部署に当たるので、別の名前で頼む")
            return 1
        self.taken = {acc for acc, _ in alive}
        return None

    def read_caller(self) -> int | None:
        """呼んだ会話（依頼元）と会話の並びを読み、使用率を取り直す。"""
        a, ports, cfg = self.a, self.ports, self.cfg
        found_account, found_name = ports.caller(self.listed)
        self.caller: TalkRef = {"account": a.from_account or found_account, "name": a.from_name or found_name}
        if not self.caller["account"]:
            self.notes.append(f"呼んだ会話が分からない（{chat.NAME} の外から走らせたか、その会話が一覧に見えない）ので、サブエージェントには画面に報告を"
                              "書かせる。SendMessage で受けたいなら --from-name と --from-account で渡す")
        self.sess = sessions.collect(self.listed, ports.branch, ports.origin)
        self.metered = [x.name for x in cfg.accounts if x.limits]
        if not a.dry_run:
            ports.refresh_limits(cfg, self.metered)
        return None

    def rank_accounts(self) -> int | None:
        """振れるアカウントを使用率の順に並べ、会社の形が名指したアカウントを先にする。"""
        a, ports, cfg, listed, taken = self.a, self.ports, self.cfg, self.listed, self.taken
        # --move はアカウントを名指して起動し直す（only_account）。ほかの回は、使用率の順の頭
        only = getattr(a, "only_account", None)
        pool = [x for x in cfg.accounts if x.name == only] or cfg.accounts
        if taken:
            free = [x for x in pool if x.name not in taken]
            if not free:
                print(f"止めた: 「{a.task}」という名前の会話がほかの会社でもう開いていて（アカウント {', '.join(sorted(taken))}）、"
                      "振れるアカウントがほかに無い。同じアカウントでは SendMessage の宛先が 1 つに決まらないので、"
                      "設定の accounts にアカウントを足すか、その会話が終わってから頼む")
                return 1
            self.notes.append(f"「{a.task}」という名前の会話がほかの会社でアカウント {', '.join(sorted(taken))} に開いているので、"
                              "そのアカウントを避けて振る")
            pool = free
        ranked = accounts.rank(pool, ports.read_limits(cfg.limits_dir, self.metered), cfg, ports.now(), accounts.count_running(listed))
        # 会社の形の役か受け持ちが名指したアカウント（account）は、使えれば順の頭へ。使えなければ使用率の順のまま、訳を注記に出す。
        # --move の起動し直し（only_account）では名指しを見ない（アカウントを替えるのは --move の受け持ち）
        self.wish: str | None = None
        self.wisher: str | None = None
        if not only:
            self.wish, self.wisher = rolelaunch.launch_account(self.the_role, self.duty)
        if only:
            ranked = accounts.named(ranked, only)   # --move の名指しは、名指しのときだけ使うアカウントも使う
        wished = next((x for x in cfg.accounts if x.name == self.wish), None)
        self.ranked, self.wish_note = accounts.prefer(ranked, accounts.Wish(
            self.wish, accounts.count_open(listed.get(self.wish, []) if self.wish else []), self.wisher, wished.max_open if wished else 1,
            bool(wished and wished.named_only)))
        if self.wish_note and not self.ranked:   # 名指しのときだけ使うアカウントの名指しが使えない。ほかのアカウントで立てずに止める
            print("\n".join(self.notes + [f"止めた: {self.wish_note}（使えるようになってから頼み直す。会話の数で止まったなら、設定の max_open を上げてもよい）"]))
            return 1
        if self.wish_note:
            self.notes.append(self.wish_note)
        return None

    def plan_row(self) -> int | None:
        """1 件の割り振り（assign.plan）。起動しない結末（会話がもう開いている・振れるアカウントが無い）なら、訳を出して終了の値 1 で止める
        （finish と同じく、会話が起きなかったことを呼んだ側に終了の値で知らせる）。"""
        a, cfg = self.a, self.cfg
        # --move の起動し直し（a.replaces が在る。止めた会話の id が分からなければ空の並び）は、部署の会話を 1 つ入れ替えるだけで、作業場の
        # 会話を増やさない。部署の会話が起動した claude -p や SDK の会話（切り離したレビューなど）は、止めた後も同じ作業場で動き続け、
        # 会話の一覧には人の会話と同じ形で載るので、それらを開いている会話と数えて止めない。部署の会話が残っていれば check_names が止める
        others = [] if getattr(a, "replaces", None) is not None else self.sess
        item: PlanItem[None] = {"number": None, "kind": "task", "title": a.task, "head": a.branch}
        rows: list[TaskRow] = assign.plan(self.repo, [item],
                                     assign.Opened(sessions.open_keys(others), {s["cwd"] for s in others if s["cwd"]}),
                                     assign.Pool(self.ranked, cfg.limit_percent), _branch_places(self.found))
        self.row: TaskRow | PlanRow = rows[0]
        row = self.row
        row["label"] = a.task
        if row["outcome"] != "assigned":
            why = {"already_open": "そのブランチの場所で会話がもう開いている（会話を閉じるのは持ち主だけ）",
                   "no_account": "使用率が上限に届かず、使える時間帯の中のアカウントが無い"}[row["outcome"]]
            print("\n".join(self.notes + [f"部署 {self.where}  {a.branch}  -  {row['outcome']}（{why}）"]))
            return 1
        return None

    def build_attrs(self) -> None:
        """振ったアカウント・ペインの名前・部署の属性・連絡の道を決める。"""
        a, cfg, caller, the_role = self.a, self.cfg, self.caller, self.the_role
        chosen = self.row["account"]
        assert chosen is not None   # 起動しない行（振れるアカウントが無い）は plan_row と、PR を開く側（catchups.py）が先に外す
        self.chosen = chosen
        account = self.account = chosen["name"]
        self.run = roster.run_for(chosen.get("config_dir"), self.ports.env)   # 最初の文のコマンドは、起動するアカウントの置き場で組む
        self.many = len(cfg.accounts) > 1
        self.pane_label = sync.label(a.task, account, self.many)
        # 部署の属性（正本）。依頼元は呼んだ会話。分からない物は書かない
        self.attrs = {"role": self.role_name, "lifecycle": gitx.PERSISTENT if self.persistent else gitx.EPHEMERAL, "fresh": role.FRESH if the_role and the_role["context"] == role.NEW else None,
                      "account": account,
                      "name": a.task, "boss": caller["name"], "boss-account": caller["account"], "gh-user": self.gh_user,
                      # 既定の置き場でない dispatch の設定を使ったときだけ、その場所（役を足すフックが、設定の置き場の会社の形を探すため）
                      "config": None if self.cfg_path == config.path_of(None, {}) else self.cfg_path,
                      # 起動したときの会社の形の model・effort（new の部署の待ち受けが、今の値と比べて起動し直すかを決める）
                      rolelaunch.OWN_MODEL: self.own["model"], rolelaunch.OWN_EFFORT: self.own["effort"],
                      wakenames.LAUNCHED: rolelaunch.launch_key(the_role, self.duty, self.own),
                      # 最初の文を付けずに起動するか（PR の部署。Brief.path が None）。起動したばかりの会話の待ち受けが、来ない最初の文を待たない
                      wakenames.BARE_START: "1" if self.brief.path is None else None,
                      **{k: v for k, v in (self.extra_attrs or {}).items() if v}}
        self.route = self.brief.route(caller, account)

    def check_room(self) -> int | None:
        """ディスクの空きを確かめる（タスク 96620c）。作業場を新しく作る回だけ、作る前に止める。空きを読めないときは止めない。"""
        a = self.a
        existed = self.existed = bool(provision.find(self.found, a.branch))
        room = self.room = {"free": None, "checkout": None} if existed else self.ports.room(self.repo.source)
        self.need = provision.room_need(room["checkout"])
        self.short = provision.room_short(room["free"], self.need)
        if self.short and not a.dry_run:
            print("\n".join(self.notes + [f"止めた: {self.short}{provision.big_text(self.ports.big_tmps(self.cfg.accounts, self.listed))}"]))
            return 1
        if not existed and room["free"] is None and not a.dry_run:
            self.notes.append("ディスクの空きを読めないので、確かめずに作業場を作る")
        return None

    def show_plan(self) -> int:
        """--dry-run: 立てる案を出して終了の値 0。"""
        a, row, own, duty, wish = self.a, self.row, self.own, self.duty, self.wish
        launch_settings = rolelaunch.settings_for(self.the_role, duty)
        pct = (launch_settings.get("env") or {}).get(chat.AUTO_COMPACT_PCT_ENV)
        print("\n".join(self.notes + [
            f"部署 {self.where}  {a.branch}  {self.account}  {provision.would(row, self.found)}",
            "- ディスクの空き: " + ("作業場を使い直すので確かめない" if self.existed else "読めない（止めない）" if self.room["free"] is None
                                    else f"{provision.room_text(self.room['free'], self.need)}（{'足りないので、実際の回は止める' if self.short else '足りる'}）"),
            f"- 起動するフォルダ: {row['path'] or '<作る作業場の場所>'}",
            f"- ペインの名前: {self.pane_label}／会話の名前: {a.task}",
            "- 部署の属性: " + "、".join(f"company.{k}={v}" for k, v in self.attrs.items() if v),
            f"- 連絡の道: {self.route}",
            f"- 会社の形: {self.info['path'] or '無い'}（--dry-run なので origin を取り直さず、ローカルの控えで読んだ）",
            "- 先に使うアカウント: " + (f"{wish}（{self.wisher}。{'使わない' if self.wish_note else '使う'}）" if wish else "名指し無し（使用率の順）"),
            f"- 役の起動の設定: モデル {self.model or '既定'}、effort {self.effort or '既定'}"
            + (f"（部署だけの値: {'、'.join(f'{k} {v}' for k, v in own.items() if v)}）" if any(own.values()) else "")
            + "、--settings の鍵 "
            + ", ".join(launch_settings)
            + (f"（自動の compact の割合 {pct}%。env の {chat.AUTO_COMPACT_PCT_ENV} で渡す）" if pct else "")
            + (f"（受け持ち {duty['name']} の settings を重ねた）" if duty and duty.get("settings") else ""),
            "- gh のアカウント: " + (f"{self.gh_user}（会話の Bash がコマンドごとに鍵を取り出し、GH_TOKEN に入れる）" if self.gh_user else "渡さない"),
            f"- 最初の文: {self.brief.text(self.caller, self.account, self.run)}"]))
        return 0

    def prepare(self) -> int | None:
        """作業場を用意する（provision.prepare_task）。ブランチを作る元を読めなければ終了の値 1 で止める。"""
        a, ports, repo = self.a, self.ports, self.repo
        try:
            base = None if self.existed else (a.base or ports.default_branch(repo))
        except (ghx.GhError, gitx.GitError) as e:
            print(f"止めた: {e}（ブランチを作る元の既定のブランチを読めない。--base で渡す）")
            return 1
        prov = self.prov = provision.prepare_task({"head": self.row["head"], "label": a.task}, repo, base, ports.term, ports.git)
        if prov["detail"]:
            self.notes.append(prov["detail"])
        self.result: StartWord | PlaceStatus = prov["status"]
        self.pane = prov["pane"]
        return None

    def start(self) -> None:
        """用意できた作業場に属性を書き、裏の会話を起動し、起動を送れたら窓につなぐ。

        --ask のタスク（extra_attrs の ask）を誰が持つかは、作業場の属性 company.ask の 1 つで決まる: 終わった後にこの作業場に在れば
        この部署が持ち、無ければ持たない。起動した会話が始まりに読むので起動の前に書き（書けなければ起動しない）、届いていないと分かれば消す
        （例外で抜けるときも）。打ち込んだ後に会話が起きたかを確かめられなければ、届いたとみなして残す（消すと 2 つの部署が持ちうる）。ログの sent・取り（taskclaim）・順番待ちに戻すかは、どれもこの属性に従う（asknew._log_new）。"""
        path, pane = self.prov["path"], self.prov["pane"]
        assert path is not None and pane is not None   # 用意できた（ready の）場所には、パスもペインも在る
        self.path, self.window = path, pane
        task = (self.extra_attrs or {}).get("ask")
        try:
            self.mark_place()
            if task and self.ports.attrs(path).ask != task:
                self.result = "launch_failed"
                self.notes.append("受けたタスクの番号を部署の属性に書けないので、会話を起動しなかった")
            elif self.launch() == "sent":
                self.attach()
        finally:
            if task and not self.received and self.ports.attrs(path).ask in (None, task):   # 書く前に失敗すれば、前のタスクの番号が残っている
                self._let_go()

    def _receive(self) -> None:
        """最初の文が部署に届いた（会話が始まった・確認の画面に人が答えれば始まる・始まっていないと言い切れない）。順番待ちから手元に取って頼み直した件（--take --ask。
        wakequeue.Held）なら、届いたその場で知らせる。ここから後は、どう終わっても部署がタスクを持つ。"""
        self.received = True
        hand = getattr(self.a, "hand", None)
        if hand:
            hand.handed()

    def _let_go(self) -> None:
        """タスクが部署に届いていないと分かったので、受けた印（属性 company.ask）を消す。"""
        try:
            provision.mark(self.path, self.repo.source, {"ask": None}, self.ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"起動しなかった部署の属性から、受けたタスクの番号を消せなかった（{e}）。この部署が受けたと記録される")

    def mark_place(self) -> None:
        """信頼の印を付け、作業場の git の設定に部署の属性を書く。"""
        ports, repo, path, attrs = self.ports, self.repo, self.path, self.attrs
        distrust = rolelaunch.distrust(ports, self.chosen, repo.source, path, self.cfg.accounts)
        if distrust:
            why = "どのアカウントも元の clone を信頼していないので、" if distrust == "source_untrusted" else f"信頼の印を付けられない（{distrust}）。"
            self.notes.append(f"{why}{chat.NAME} がフォルダの信頼の確認を出す")
        try:
            provision.hide_claude_dir(repo.source, ports.git)
            # 本社の属性が部署に写って残ると、部署が窓口の会話を自分の会話と取り違える（まっさらな環境での 4 回目の試しの 3）。
            # 本社と同じ値のまま残っている属性のうち、今回書かない物は消す（provision.copied）
            # 立っている部署の場所を開き直したとき（--task の打ち直し・--move）は、属性は部署の物なので消さない（依頼元の受信箱
            # company.boss-inbox は、ふつう本社の物と同じ値なので、消されていた。d7d50c）
            office = {} if self.existed else ports.git.worktree_attrs(repo.source)
            # company.pid は --desk だけが本社に書く（--desk は部署の worktree で止まる）ので、部署の場所に在れば写った物。使い直した
            # 場所（前の版で作った PR の作業場など）でも消す（残ると部署が窓口の席と見られ、役の本文を受けない）
            copied = {**provision.copied(office, ports.git.worktree_attrs(path), attrs), "pid": None}
            # 前の回の確認で止まった起動の印は消す（残ると、今から起動する会話もフックが印を見て attach を打ち、この後の attach と重なる）
            # 前の会話の id も消す（起動した会話の id は attach が書く）。前の id が残ったまま始まった会話を、会話の始まりのフックは手で
            # 起動した会話と見て、起動した値（company.launched）を消す（roleseat.hand_seat）
            provision.mark(path, repo.source, {**copied, **attrs, "session": None, "job": None, provision.BLOCKED_START: None}, ports.git)
            placed = ports.attrs(path)   # 書いた後の場所の属性
            if not role.is_pr(placed) and not placed.base:   # PR の部署は main に入れない
                # この部署がメインブランチを知った位置（ブランチを作ったときの origin のメインブランチ）。--land の書き換えの取り合いのゲートが、ここより後に
                # ほかの部署が入れた行を、この部署のブランチが消していないかを見る。--land の後は入れた後のメインブランチに進む
                known = ports.git.rev(repo.source, f"refs/remotes/origin/{ports.default_branch(repo)}")
                if known:
                    provision.mark(path, repo.source, {"base": known}, ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"部署の属性を書けなかった（{e}）。--tree に役・依頼元が出ず、--sync で札を付け直せず、--clean が部署を片付けない"
                              "。前の会話の id が残っていれば、起動した会話は手で起動した物と見られ、次の区切りで起動し直される")

    def launch(self) -> StartWord | PlaceStatus:
        """役と受け持ちの設定を書き、裏の会話を起動する。起動の結末（sent・blocked など）を返す。"""
        a, ports, path = self.a, self.ports, self.path
        self.row["label"] = self.pane_label
        settings = ports.department_settings()
        if self.the_role and self.the_role.get("settings") or self.duty and self.duty.get("settings"):
            try:
                folder = ports.git.git_dir(path)
                if folder is None:
                    raise OSError(f"{path} の git ディレクトリを読めない")
                settings = rolelaunch.write_settings(folder, rolelaunch.settings_for(self.the_role, self.duty))
            except (OSError, TypeError) as e:
                self.notes.append(f"役 {self.role_name} と受け持ちの設定を書けなかったので、それらの設定なしで起動する（{e}）")
        talk = launch.Talk(a.task, settings, self.brief.text(self.caller, self.account, self.run), model=self.model, effort=self.effort)
        got = launch.start_background({"account": self.chosen, "label": self.pane_label}, self.window, talk, ports.term, launch.Shell(pause=ports.pause))
        if got["detail"]:
            self.notes.append(got["detail"])
        self.result = got["status"]
        if got["status"] == "blocked":
            self._receive()   # 起動のコマンドは最初の文を持って待っていて、人が答えれば会話が始まる
            # 確認に答えた後に始まる会話が、この印を見て自分を部署の会話として属性に書き、このペインに attach を打つ
            # （roleseat.take_seat。2026-12-06、my_notes のタスク 265241）
            try:
                provision.mark(path, self.repo.source, {provision.BLOCKED_START: json.dumps(
                    {"pane": self.pane, "command": self.chosen.get("command")}, ensure_ascii=False)}, ports.git)
                self.notes.append("確認に答えて始まった会話は、自分を部署の会話として属性に書き、このペインに attach を打つ")
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"確認で止まった起動の印を書けなかった（{e}）。確認に答えて始まった会話は属性に書かれない")
        return got["status"]

    def attach(self) -> None:
        """起動した裏の会話を一覧で見つけ、id を属性に書いて窓につなぎ、表示名と札を付ける。"""
        a, ports, path, pane = self.a, self.ports, self.path, self.window
        talk = deptfind.started(ports, self.chosen.get("config_dir"), a.task, path, pane)
        if isinstance(talk, Refused):
            if isinstance(talk, deptfind.Unsure):
                self._receive()
            self.result = "launch_failed"
            self.notes.append(talk.why)
            return
        self._receive()
        sid = chat.attach_id(talk)
        assert sid is not None   # 一覧の会話には、短い id か会話の id が在る
        try:
            provision.mark(path, self.repo.source, {"session": talk["sessionId"], "job": sid, provision.BLOCKED_START: None},
                           ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"会話の id を属性に書けなかった（{e}）。--clean がこの部署を片付けない")
        got = launch.attach({"account": self.chosen}, pane, sid, ports.term)
        self.result = "started" if got["status"] == "attached" else got["status"]
        if got["detail"]:
            self.notes.append(f"裏の会話 {sid} は始まったが、窓につなげなかった（{got['detail']}）")
        self._label()
        self.route += f"（会話 {sid}）"

    def _label(self) -> None:
        """窓と作業場に、表示名と札を付ける。書いた属性を git から読み戻して組む（--sync と同じ組み立て。名前は launch が付けた）。"""
        ports, pane = self.ports, self.window
        written = ports.attrs(self.path)
        shown = sync.apply([sync.op(pane, written, self.many, current_label=self.pane_label)], ports.term)
        self.notes += [f"ペインに表示名と札を付けられなかった（{x['detail']}）" for x in shown if x["status"] != "done"]
        if workspace := self.prov.get("workspace"):
            sealed = sync.apply_workspaces([sync.kind_op(workspace, role.seat(written, self.info["skills"], self.shape))], ports.term)
            self.notes += [f"作業場に席の印（寿命と会話）を付けられなかった（{x['detail']}）" for x in sealed if x["status"] != "done"]
            self.notes += deptorder.order_company(self.repo.source, self.info["skills"], self.shape, ports)

    def finish(self) -> int:
        """新しく立てた部署の後の合図を呼び、結末を出して終了の値を返す。"""
        a, prov, pane = self.a, self.prov, self.pane
        if self.result == "started" and not self.existed:
            # 部署を新しく立てた後の合図（会社の形の [[task.after]]）。開き直し（--task の打ち直し・--move）では呼ばない
            after, bad = aftercalls.task_rules(self.info)
            self.notes += [f"注記: {b}" for b in bad]
            if after:
                self.notes += [n for n in [aftercalls.task_later(a, self.ports, self.repo.source, self.path)] if n]
        print("\n".join(self.notes + [f"部署 {self.where}  {a.branch}  {self.account}  {self.result}"] +
                        ([f"- ペイン {pane}（{self.pane_label}）、作業場 {prov['path']}、連絡の道: {self.route}"] if pane else [])))
        return 0 if self.result == "started" else 1   # 起きなかった（launch_failed・blocked など）を、呼んだ側（--ask・台本）に終了の値で知らせる
