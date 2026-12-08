"""部署を 1 つ立てる回（入口の dispatch.py --task。--ask が宛先の部署を立てるときも同じ道を通る）。ブランチの場所を PR と同じ決まりで開き、
使用率でアカウントを選び、Claude Code の裏の会話を最初の文を付けて起動し、作業場の git の設定に部署の属性を書く（会社の形の設計 4.2・9.1）。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import json
import os
import re
import shlex

import calls
import config
import filex
import ghx
import gitx
import rolelaunch
import roleload
import roster
import wakenames
from nodes import accounts, assign, clean, launch, provision, role, sessions, sync, tree
from ports import chat, term


DEFAULT_ROLE = role.DEFAULT   # --role を渡さず、会社の形に default_role も無いときの役


def _trust_note(ports, account, source, path, accounts_):
    """元の clone の信頼の印を作業場に付ける。付けば None、付かなければ注記の文。"""
    try:
        trusted = ports.trust(account, source, path, accounts_)
    except OSError as e:
        trusted = f"書けない（{e}）"
    if trusted in ("inherited", "already"):
        return None
    return (f"どのアカウントも元の clone を信頼していないので、{chat.NAME} がフォルダの信頼の確認を出す" if trusted == "source_untrusted"
            else f"信頼の印を付けられない（{trusted}）。{chat.NAME} がフォルダの信頼の確認を出す")


def _branch_places(places):
    """worktree の並びから {ブランチ: 場所のパス}（linked worktree だけ）。"""
    return {p["branch"]: p["path"] for p in places if p.get("linked") and p.get("branch") and not p.get("prunable")}


def _contact(caller, account):
    """サブエージェントの最初の文の後ろに書き足す、連絡の道の 1 文。呼んだ会話と同じアカウントで、その名前が分かれば SendMessage。
    アカウントが違うと SendMessage が届かない（2026-10-16 に持ち主の手元で、別のアカウントの会話どうしで両方向とも
    「No agent named … is reachable」になり、各会話の一覧にも同じアカウントの会話しか出なかった）ので、タスク番号を通す --say で
    呼んだ会話へ送らせる（前は画面に書いて止まらせ、呼んだ側が herdr でこの画面に打ち込んで読んでいた。タスク番号 23101c）。呼んだ会話の
    名前が分からなければ --say の宛先も決められないので、画面に書いて止まらせる。"""
    if caller["name"] and caller["account"] == account:
        return f"報告は区切りごとに SendMessage で「{caller['name']}」へ送る（呼んだ会話と同じアカウントなので届く）。"
    if caller["name"]:
        return (f"報告は区切りごとに {roster.RUN} --say {shlex.quote(caller['name'])} --text <報告> で「{caller['name']}」へ送る"
                "（呼んだ会話とはアカウントが違い、SendMessage が届かない。--say が宛先を見つけられずに止めたら、画面に短く書いて止まる）。")
    why = "呼んだ会話が分からず" if not caller["account"] else "呼んだ会話の名前が分からず"
    return f"報告は区切りごとにこの画面に短く書いて止まる（{why}、SendMessage と --say の宛先を決められない）。"


def _brief_text(brief, caller, account, tail=None):
    """サブエージェントに最初に送る文（1 行）。tail は連絡の道の文の代わり（--ask は結果報告のコマンドでの返し方）。
    「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。タスクの文がそれを打ち消さないように）。"""
    return f"作業のタスクです。{brief} を読んで進めてください。" + (tail or _contact(caller, account))


def _task(cfg, repo, a, ports, extra_attrs=None, tail=None, refreshed=False):
    """部署を 1 つ立てる（会社の形の設計 9.1）。場所は PR と同じ決まり（provision.prepare_task。herdr が元の clone の子の作業場として
    worktree を作る）、アカウントは同じ割り振り（accounts.rank と assign.plan。1 件なので、使用率が上限に届かないアカウントのうち
    順の頭）。部署の属性を git に書き（provision.mark）、その作業場のペインで Claude Code の裏の会話を起動し（launch.start_background。
    裏の会話が自分で worktree を作らないよう、templates/department-settings.json で worktree.bgIsolation を none にする）、会話の一覧から
    会話の id を読んで属性に足し、同じペインで attach する（launch.attach）。表示名と札は --sync と同じ組み立て（sync）。

    置き場とブランチを下回りが決めるために、Claude Code に worktree を作らせず、先に作った worktree の中で起動する。WorktreeCreate のフックでも
    置き場とブランチは決められた（2026-10-16 に試した）が、フックはその会話の中の全部の worktree（サブエージェントの isolation など）を
    置き換え、フックの作った worktree は claude rm が消さずに断る。

    会社の形は、読む前に origin の既定のブランチを取り直してから読む（provision.refresh_shape。--dry-run では取り直さない）。refreshed は、
    呼んだ側（--ask）がもう取り直したこと。"""
    brief = os.path.abspath(os.path.expanduser(a.brief))
    if not os.path.isfile(brief):
        print(f"止めた: タスクのファイルが無い: {brief}")
        return 2
    run = _TaskStart(cfg, repo, a, ports, brief, extra_attrs, tail, refreshed)
    for stage in (run.read_shape, run.preflight, run.read_talks, run.pick_flags, run.check_names, run.read_caller,
                  run.rank_accounts, run.plan_row):
        stopped = stage()
        if stopped is not None:
            return stopped
    run.build_attrs()
    stopped = run.check_room()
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

    def __init__(self, cfg, repo, a, ports, brief, extra_attrs, tail, refreshed):
        self.cfg, self.repo, self.a, self.ports, self.brief = cfg, repo, a, ports, brief
        self.extra_attrs, self.tail, self.refreshed = extra_attrs, tail, refreshed

    def read_shape(self):
        """会社の形を読み、部署の役と受け持ちを決める。"""
        a, ports = self.a, self.ports
        # 役の項目（会社の形の [[roles]]）と gh のアカウント。会社の形は --tree と同じ読み方（会社の形の設計 4.7・4.8）
        self.cfg_path = config.path_of(a.config, os.environ)
        self.fetched = None if a.dry_run or self.refreshed else provision.refresh_shape(self.repo.source, ports.git)
        info = self.info = tree.read_info(self.repo.source, os.path.dirname(self.cfg_path), ports.git)
        shape = self.shape = roleload.load(info["path"], info["text"])
        role_name, why = (a.role, None) if a.role else role.default(shape, DEFAULT_ROLE)
        the_role, why = (None, why) if why else role.pick(shape, role_name, a.role is not None)
        if why:
            print(f"止めた: {why}")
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

    def preflight(self):
        """gh のアカウントを決め、始める前の確かめをして、注記を集める。"""
        a, shape, info = self.a, self.shape, self.info
        self.gh_user, gh_note = role.gh_user(self.repo.gh_user, shape)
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

    def read_talks(self):
        """アカウントごとの会話の一覧と、会社の場所の並びを読む。"""
        try:
            self.listed = {acc.name: self.ports.list_sessions(acc.config_dir) for acc in self.cfg.accounts}
            self.found = self.ports.places(self.repo)
        except (chat.Error, term.Error) as e:
            print(f"止めた: {e}")
            return 1
        return None

    def pick_flags(self):
        """起動するモデルと effort を決める。"""
        a, ports = self.a, self.ports
        # 部署だけのモデルと effort（--model・--effort。受け持ち・役の値より先に効く。rolelaunch.launch_spec）。渡さなかったフィールドは、立っている
        # 部署の場所を開き直す回（--move の起動し直し・--task の打ち直し）なら、その場所の属性に残る値を使う（会社の形の値へ戻さない）
        own = {"model": getattr(a, "model", None), "effort": getattr(a, "effort", None)}
        place = provision.find(self.found, a.branch)
        if place and not all(own.values()):
            try:
                kept = rolelaunch.own_of(ports.attrs(place["path"]))
            except (gitx.GitError, OSError):
                kept = {}
            own = {k: v or kept.get(k) for k, v in own.items()}
        self.own = own
        self.model, self.effort, flags_note = rolelaunch.launch_flags(self.the_role, ports.env, self.duty, own)
        if flags_note:
            self.notes.append(flags_note)
        return None

    def check_names(self):
        """同じ名前の会話と、--handover で継いだ名前を止める。ほかの会社で同じ名前の会話が居るアカウントを taken に持つ。"""
        a, ports, found = self.a, self.ports, self.found
        # 同じ名前の会話。止めた裏の会話（--move が起動し直す前の会話）は数えない。SendMessage の宛先はアカウントの中で、dispatch の
        # 宛て方（「会社/名前」）は会社の中で 1 つに決まれば足りる。同じ会社の中の重なりは止め、ほかの会社の重なりは、そのアカウントを
        # 避けて振る（部署の名前に会社の名前を付けない決まりのまま、会社ごとに同じ名前の受け持ちを並べて立てるため）
        alive = [(acc, s) for acc, items in self.listed.items() for s in items
                 if s.get("name") == a.task and s.get("state") not in ("done", "failed", "stopped")]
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

    def read_caller(self):
        """呼んだ会話（依頼元）と会話の並びを読み、使用率を取り直す。"""
        a, ports, cfg = self.a, self.ports, self.cfg
        found_account, found_name = ports.caller(self.listed)
        self.caller = {"account": a.from_account or found_account, "name": a.from_name or found_name}
        if not self.caller["account"]:
            self.notes.append(f"呼んだ会話が分からない（{chat.NAME} の外から走らせたか、その会話が一覧に見えない）ので、サブエージェントには画面に報告を"
                              "書かせる。SendMessage で受けたいなら --from-name と --from-account で渡す")
        self.sess = sessions.collect(self.listed, ports.branch, ports.origin)
        self.metered = [x.name for x in cfg.accounts if x.limits]
        if not a.dry_run:
            ports.refresh_limits(cfg, self.metered)
        return None

    def rank_accounts(self):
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
        ranked = accounts.rank(pool, ports.read_limits(cfg.limits_dir, self.metered), cfg.limit_percent, ports.now(),
                               accounts.count_running(listed), margin_minutes=cfg.hours_margin_minutes,
                               early_percent=cfg.early_percent, early_reset_hours=cfg.early_reset_hours)
        # 会社の形の役か受け持ちが名指したアカウント（account）は、使えれば順の頭へ。使えなければ使用率の順のまま、訳を注記に出す。
        # --move の起動し直し（only_account）では名指しを見ない（アカウントを替えるのは --move の受け持ち）
        self.wish, self.wisher = (None, None) if only else rolelaunch.launch_account(self.the_role, self.duty)
        if only:
            ranked = accounts.named(ranked, only)   # --move の名指しは、名指しのときだけ使うアカウントも使う
        wished = next((x for x in cfg.accounts if x.name == self.wish), None)
        self.ranked, self.wish_note = accounts.prefer(ranked, self.wish, accounts.count_open(listed.get(self.wish, [])), self.wisher,
                                                      wished.max_open if wished else 1, bool(wished and wished.named_only))
        if self.wish_note and not self.ranked:   # 名指しのときだけ使うアカウントの名指しが使えない。ほかのアカウントで立てずに止める
            print("\n".join(self.notes + [f"止めた: {self.wish_note}（使えるようになってから頼み直す。会話の数で止まったなら、設定の max_open を上げてもよい）"]))
            return 1
        if self.wish_note:
            self.notes.append(self.wish_note)
        return None

    def plan_row(self):
        """1 件の割り振り（assign.plan）。アカウントに振れなければ、訳を出して終了の値 0 で止める。"""
        a, cfg = self.a, self.cfg
        row = self.row = assign.plan(self.repo, [{"number": None, "kind": "task", "title": a.task, "head": a.branch}],
                                     sessions.open_keys(self.sess), {s["cwd"] for s in self.sess if s["cwd"]}, self.ranked,
                                     cfg.limit_percent, None, _branch_places(self.found))[0]
        row["label"] = a.task
        if row["outcome"] != "assigned":
            why = {"already_open": "そのブランチの場所で会話がもう開いている（会話を閉じるのは持ち主だけ）",
                   "no_account": "使用率が上限に届かず、使える時間帯の中のアカウントが無い"}[row["outcome"]]
            print("\n".join(self.notes + [f"部署 {a.task}  {a.branch}  -  {row['outcome']}（{why}）"]))
            return 0
        return None

    def build_attrs(self):
        """振ったアカウント・ペインの名前・部署の属性・連絡の道を決める。"""
        a, cfg, caller, the_role = self.a, self.cfg, self.caller, self.the_role
        account = self.account = self.row["account"]["name"]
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
                      wakenames.LAUNCHED: rolelaunch.launch_key(the_role, self.duty, self.own), **{k: v for k, v in (self.extra_attrs or {}).items() if v}}
        self.route = ("結果報告のコマンドで依頼元の窓へ" if self.tail else f"SendMessage で「{caller['name']}」へ"
                      if caller["name"] and caller["account"] == account else f"--say で「{caller['name']}」へ"
                      if caller["name"] else "区切りで画面に書いて止まる")

    def check_room(self):
        """ディスクの空きを確かめる（タスク 96620c）。作業場を新しく作る回だけ、作る前に止める。空きを読めないときは止めない。"""
        a = self.a
        existed = self.existed = bool(provision.find(self.found, a.branch))
        room = self.room = {"free": None, "checkout": None} if existed else self.ports.room(self.repo.source)
        self.need = provision.room_need(room["checkout"])
        self.short = provision.room_short(room["free"], self.need)
        if self.short and not a.dry_run:
            print("\n".join(self.notes + [f"止めた: {self.short}"]))
            return 1
        if not existed and room["free"] is None and not a.dry_run:
            self.notes.append("ディスクの空きを読めないので、確かめずに作業場を作る")
        return None

    def show_plan(self):
        """--dry-run: 立てる案を出して終了の値 0。"""
        a, row, own, duty, wish = self.a, self.row, self.own, self.duty, self.wish
        launch_settings = rolelaunch.settings_for(self.the_role, duty)
        pct = (launch_settings.get("env") or {}).get(chat.AUTO_COMPACT_PCT_ENV)
        print("\n".join(self.notes + [
            f"部署 {a.task}  {a.branch}  {self.account}  {provision.would(row, self.found)}",
            "- ディスクの空き: " + ("作業場を使い直すので確かめない" if self.existed else "読めない（止めない）" if self.room["free"] is None
                                    else f"{provision.room_text(self.room['free'], self.need)}（{'足りないので、実際の回は止める' if self.short else '足りる'}）"),
            f"- 起動するフォルダ: {row['path'] or '<作る作業場の場所>'}",
            f"- ペインの名前: {self.pane_label}／会話の名前: {a.task}",
            "- 部署の属性: " + "、".join(f"company.{k}={v}" for k, v in self.attrs.items() if v),
            f"- 連絡の道: {self.route}",
            f"- 会社の形: {self.info['path'] or '無い'}（--dry-run なので origin を取り直さず、手元の控えで読んだ）",
            "- 先に使うアカウント: " + (f"{wish}（{self.wisher}。{'使わない' if self.wish_note else '使う'}）" if wish else "名指し無し（使用率の順）"),
            f"- 役の起動の設定: モデル {self.model or '既定'}、effort {self.effort or '既定'}"
            + (f"（部署だけの値: {'、'.join(f'{k} {v}' for k, v in own.items() if v)}）" if any(own.values()) else "")
            + "、--settings の鍵 "
            + ", ".join(launch_settings)
            + (f"（自動の compact の割合 {pct}%。env の {chat.AUTO_COMPACT_PCT_ENV} で渡す）" if pct else "")
            + (f"（受け持ち {duty['name']} の settings を重ねた）" if duty and duty.get("settings") else ""),
            "- gh のアカウント: " + (f"{self.gh_user}（会話の Bash がコマンドごとに鍵を取り出し、GH_TOKEN に入れる）" if self.gh_user else "渡さない"),
            f"- 最初の文: {_brief_text(self.brief, self.caller, self.account, self.tail)}"]))
        return 0

    def prepare(self):
        """作業場を用意する（provision.prepare_task）。ブランチを作る元を読めなければ終了の値 1 で止める。"""
        a, ports, repo = self.a, self.ports, self.repo
        try:
            base = None if self.existed else (a.base or ports.default_branch(repo))
        except (ghx.GhError, gitx.GitError) as e:
            print(f"止めた: {e}（ブランチを作る元の既定のブランチを読めない。--base で渡す）")
            return 1
        prov = self.prov = provision.prepare_task(self.row, repo, base, ports.term, ports.git)
        if prov["detail"]:
            self.notes.append(prov["detail"])
        self.result = prov["status"]
        self.pane = prov["pane"]
        return None

    def start(self):
        """用意できた作業場に属性を書き、裏の会話を起動し、起動を送れたら窓につなぐ。"""
        self.mark_place()
        if self.launch() == "sent":
            self.attach()

    def mark_place(self):
        """信頼の印を付け、作業場の git の設定に部署の属性を書く。"""
        a, ports, repo, prov, attrs = self.a, self.ports, self.repo, self.prov, self.attrs
        untrusted = _trust_note(ports, self.row["account"], repo.source, prov["path"], self.cfg.accounts)
        if untrusted:
            self.notes.append(untrusted)
        try:
            provision.hide_claude_dir(repo.source, ports.git)
            # 本社の属性が部署に写って残ると、部署が窓口の会話を自分の会話と取り違える（まっさらな環境での 4 回目の試しの 3）。
            # 本社と同じ値のまま残っている属性のうち、今回書かない物は消す（provision.copied）
            # 立っている部署の場所を開き直したとき（--task の打ち直し・--move）は、属性は部署の物なので消さない（依頼元の受信箱
            # company.boss-inbox は、ふつう本社の物と同じ値なので、消されていた。d7d50c）
            office = {} if self.existed else ports.attrs(repo.source)
            # company.pid は --desk だけが本社に書く（--desk は部署の worktree で止まる）ので、部署の場所に在れば写った物。使い直した
            # 場所（前の版で作った PR の作業場など）でも消す（残ると部署が窓口の席と見られ、役の本文を受けない）
            copied = {**provision.copied(office, ports.attrs(prov["path"]), attrs), "pid": None}
            # 前の回の確認で止まった起動の印は消す（残ると、今から起動する会話もフックが印を見て attach を打ち、この後の attach と重なる）
            provision.mark(prov["path"], repo.source, {**copied, **attrs, provision.BLOCKED_START: None}, ports.git)
            if not ports.attrs(prov["path"]).get("base"):
                # この部署がメインブランチを知った位置（ブランチを作ったときの origin のメインブランチ）。--land の書き換えの取り合いのゲートが、ここより後に
                # ほかの部署が入れた行を、この部署のブランチが消していないかを見る。--land の後は入れた後のメインブランチに進む
                known = ports.git.rev(repo.source, f"refs/remotes/origin/{ports.default_branch(repo)}")
                if known:
                    provision.mark(prov["path"], repo.source, {"base": known}, ports.git)
            if attrs["lifecycle"] == gitx.PERSISTENT and a.branch and not self.existed and not ports.unpushed(prov["path"]):
                # always の部署の最初のブランチも、入れたブランチと同じに記録する。タスクごとにブランチを移るので、入れずに移った最初のブランチ（--brief で
                # 立てただけのブランチなど）も手元に残る。先頭が今のままなら、部署が移った後の --land か --clean --apply が消す。
                # 書くのは部署を立てたときだけ（開き直し〔--task の打ち直し・--move〕の先頭には、まだ入れていない commit が載りうる）。
                # 立てたときも、手元にしか無い commit の載ったブランチ（前に入れずに移ったブランチを開き直した）は書かない（消すと commit ごと失う）
                first = {**clean.landed_of(ports.attrs(prov["path"]), strict=True), a.branch: ports.git.rev(prov["path"], "HEAD")}
                provision.mark(prov["path"], repo.source, {clean.LANDED_BRANCHES: json.dumps(first, ensure_ascii=False)}, ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"部署の属性を書けなかった（{e}）。--tree に役・依頼元が出ず、--sync で札を付け直せず、--clean が部署を片付けない")

    def launch(self):
        """役と受け持ちの設定を書き、裏の会話を起動する。起動の結末（sent・blocked など）を返す。"""
        a, ports, row, prov = self.a, self.ports, self.row, self.prov
        row["label"] = self.pane_label
        settings = ports.department_settings()
        if (self.the_role or {}).get("settings") or (self.duty or {}).get("settings"):
            try:
                settings = rolelaunch.write_settings(ports.git.git_dir(prov["path"]), rolelaunch.settings_for(self.the_role, self.duty))
            except (OSError, TypeError) as e:
                self.notes.append(f"役 {self.role_name} と受け持ちの設定を書けなかったので、それらの設定なしで起動する（{e}）")
        got = launch.start_background(row, self.pane, a.task, settings, _brief_text(self.brief, self.caller, self.account, self.tail),
                                      ports.term, pause=ports.pause, model=self.model, effort=self.effort)
        if got["detail"]:
            self.notes.append(got["detail"])
        self.result = got["status"]
        if got["status"] == "blocked":
            # 確認に答えた後に始まる会話が、この印を見て自分を部署の会話として属性に書き、このペインに attach を打つ
            # （role_hook.take_seat。2026-12-06、my_notes のタスク 265241）
            try:
                provision.mark(prov["path"], self.repo.source, {provision.BLOCKED_START: json.dumps(
                    {"pane": self.pane, "command": row["account"].get("command")}, ensure_ascii=False)}, ports.git)
                self.notes.append("確認に答えて始まった会話は、自分を部署の会話として属性に書き、このペインに attach を打つ")
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"確認で止まった起動の印を書けなかった（{e}）。確認に答えて始まった会話は属性に書かれない")
        return got["status"]

    def attach(self):
        """起動した裏の会話を一覧で見つけ、id を属性に書いて窓につなぎ、表示名と札を付ける。"""
        a, ports, row, prov, pane = self.a, self.ports, self.row, self.prov, self.pane
        talk, why = _started(ports, row["account"].get("config_dir"), a.task, prov["path"], pane)
        if talk is None:
            self.result = "launch_failed"
            self.notes.append(why)
            return
        sid = chat.attach_id(talk)
        try:
            provision.mark(prov["path"], self.repo.source, {"session": talk["sessionId"], "job": sid, provision.BLOCKED_START: None},
                           ports.git)
        except (gitx.GitError, OSError) as e:
            self.notes.append(f"会話の id を属性に書けなかった（{e}）。--clean がこの部署を片付けない")
        got = launch.attach(row, pane, sid, ports.term)
        self.result = "started" if got["status"] == "attached" else got["status"]
        if got["detail"]:
            self.notes.append(f"裏の会話 {sid} は始まったが、窓につなげなかった（{got['detail']}）")
        # 表示名と札は、書いた属性を git から読み戻して付ける（--sync と同じ組み立て。名前は launch が付けた）
        written = ports.attrs(prov["path"])
        shown = sync.apply([sync.op(pane, written, self.many, current_label=self.pane_label)], ports.term)
        self.notes += [f"ペインに表示名と札を付けられなかった（{x['detail']}）" for x in shown if x["status"] != "done"]
        if prov.get("workspace"):
            shown = sync.apply_workspaces([sync.kind_op(prov["workspace"], role.seat(written, self.info["skills"], self.shape))], ports.term)
            self.notes += [f"作業場に席の印（寿命と会話）を付けられなかった（{x['detail']}）" for x in shown if x["status"] != "done"]
            self.notes += _order_company(self.repo.source, self.info["skills"], self.shape, ports)
        self.route += f"（会話 {sid}）"

    def finish(self):
        """新しく立てた部署の後の合図を呼び、結末を出して終了の値を返す。"""
        a, prov, pane = self.a, self.prov, self.pane
        if self.result == "started" and not self.existed:
            # 部署を新しく立てた後の合図（会社の形の [[task.after]]）。開き直し（--task の打ち直し・--move）では呼ばない
            after, bad = calls.task_rules(self.info)
            self.notes += [f"注記: {b}" for b in bad]
            if after:
                self.notes += [n for n in [calls.task_later(a, self.ports, self.repo.source, prov["path"])] if n]
        print("\n".join(self.notes + [f"部署 {a.task}  {a.branch}  {self.account}  {self.result}"] +
                        ([f"- ペイン {pane}（{self.pane_label}）、作業場 {prov['path']}、連絡の道: {self.route}"] if pane else [])))
        return 0 if self.result == "started" else 1   # 起きなかった（launch_failed・blocked など）を、呼んだ側（--ask・台本）に終了の値で知らせる


# 起動した裏の会話が会話の一覧に出るのを見る回数（1 回ごとに ports.pause）。Windows の `claude --bg` は、裏の会話を受ける
# 仕組み（background service）を起動するのに 2〜3 秒かかり、その間もペインの前のプロセスを見る口（shell_in_front）は戻ったと
# 答える（2026-10-16 に Windows 11 ARM64 の Claude Code 2.1.301 で、打ってから一覧に出るまで 2.7 秒を測った）。1 回だけ
# 見ると、立った会話を見落として launch_failed にし、attach を打たなかった（まっさらな環境での 4 回目の試しの 2）。
STARTED_LOOKS = 20


# `claude --bg` が起動した後にペインへ出す行（「backgrounded · <短い id> · <名前>」）。一覧より先に画面に出ることがある
BACKGROUNDED = re.compile(r"backgrounded\s*·\s*([0-9a-f]{6,})\s*·")


def _started(ports, config_dir, name, path, pane):
    """起動した裏の会話を、そのアカウントの会話の一覧（終わった物も）から、名前と場所で探す。(会話の 1 件, None) か
    (None, 訳)。出るまで STARTED_LOOKS 回まで見直す。見つからなければ、ペインの画面の終わりを訳に添える。"""
    tail = ""
    for look in range(STARTED_LOOKS):
        if look:
            ports.pause()
        try:
            items = ports.list_sessions(config_dir, include_done=True)
        except chat.Error as e:
            return None, f"起動した後に会話の一覧を読めない（{e}）"
        mine = [s for s in items if s.get("name") == name and s.get("cwd") and filex.inside(s["cwd"], path)]
        if mine:
            return max(mine, key=lambda s: s.get("startedAt") or 0), None
        try:
            screen = ports.term.read(pane, 6)
        except term.Error as e:
            screen = f"画面も読めない（{e}）"
        tail = " ".join(screen.split())[-300:]
        shown = BACKGROUNDED.search(screen)
        if shown:   # 画面には起きたと出た: 一覧のその id の会話を使う（名前の字が一覧で違って見えるときも拾う）
            hit = [s for s in items if (s.get("id") or "").startswith(shown.group(1))
                   or (s.get("sessionId") or "").startswith(shown.group(1))]
            if hit:
                return hit[0], None
    return None, f"打ち込んだが、会話の一覧に「{name}」の裏の会話が出ない（{STARTED_LOOKS} 回見た。画面の終わり: {tail}）"


def _order_company(source, skills, shape, ports):
    """立てた部署の会社の作業場を、仕事の流れの順に並べ直す（sync.flow_order。herdr は新しい作業場を後ろに足すので、always の部署を
    立てたときは前へ動かす）。ほかの会社の作業場は、会社の印を外して渡し、動かさない。並べ直せなかった訳の注記の並び。"""
    root = os.path.realpath(source)
    try:
        listed = [w if w.get("repo_root") and os.path.realpath(w["repo_root"]) == root else {**w, "repo_root": None}
                  for w in ports.term.workspaces()]
    except term.Error as e:
        return [f"作業場を流れの順に並べられなかった（{term.NAME} を読めない: {e}）"]
    def seat_of(path):
        attrs = ports.attrs(path)
        return role.seat(attrs, skills, shape), attrs.get("name")
    done = sync.apply_order(sync.flow_order(listed, seat_of, lambda r: skills), ports.term)
    return [f"作業場を流れの順に並べられなかった（{x['detail']}）" for x in done if x["status"] == "failed"]
