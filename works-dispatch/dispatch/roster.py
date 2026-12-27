"""herdr に開いている会社と部署を読み、頼んだ場所の名前を引く部品。--ask・--deliver の流れ（orders.py）と、組み直し（reorg.py）・
引き継ぎ（handover.py）など入口の層のほかの流れが共に読む。

orders.py から下ろした（orders.py と reorg.py が互いを import する循環を解くため。タスク 431aaa）。
"""

from __future__ import annotations

import os
import pathlib
import re
import sys
import typing

from kit import procx
import config
import deliver_target
import ghx
import installed
from nodes import provision, tree
from ports import chat, term

if typing.TYPE_CHECKING:
    from companytypes import Company, Department
    from deptattrs import Attrs
    from porttypes import Pane, Session, Sessions
    from collections.abc import Iterable, Mapping, Sequence
    from wiring import Ports


def load_accounts(config_path: str | None, notes: list[str]) -> tuple[config.Config | None, tuple[config.Account, ...], str]:
    """dispatch の設定を読む。(設定か None, アカウントの並び, 設定のパス)。読めなければ既定のアカウント 1 つとして見て、設定のファイルが
    在れば読めない訳を notes に足す（survey と shapes.survey_companies の読み方）。"""
    path = config.path_of(config_path, os.environ)
    try:
        cfg = config.load(config_path, os.environ, missing_ok=True)
    except config.ConfigError as e:
        if os.path.exists(path):
            notes.append(f"dispatch の設定を読めないので、既定のアカウント 1 つとして見る（{e}）")
        return None, (config.Account("default", chat.COMMAND),), path
    return cfg, cfg.accounts, path


class Survey(typing.NamedTuple):
    """herdr に開いている会社と部署を 1 回で読んだ物（survey の答え）。同じ時に読んだ物どうしでないと名前と会話を引き合わせられないので、
    組のまま渡す。cfg は設定（読めなければ None）、sessions は会話の一覧（アカウントの名前 → 並び）、companies は会社の並び（tree.build）、
    settings は設定の置き場、notes は注記。"""
    cfg: config.Config | None
    accounts: tuple[config.Account, ...]
    sessions: Sessions
    panes: list[Pane]
    companies: list[Company]
    settings: str
    notes: list[str]


def survey(config_path: str | None, ports: Ports) -> Survey:
    """herdr に開いている会社と部署を読む（shapes.survey_companies と同じ読み方）。Survey を返す。herdr を読めなければ term.Error。"""
    notes: list[str] = []
    cfg, accounts_, path = load_accounts(config_path, notes)
    sessions_ = {}
    for acc in accounts_:
        try:
            sessions_[acc.name] = ports.list_sessions(acc.config_dir, include_done=True)
        except chat.Error as e:
            notes.append(f"アカウント {acc.name} の会話の一覧を読めないので、そのアカウントの会話を見ない（{e}）")
            continue
        odd = chat.unknown_values(sessions_[acc.name])
        if odd:
            notes.append(f"アカウント {acc.name} の会話の一覧（{chat.LIST_COMMAND}）に、読み方を知らない値がある: "
                         f"{', '.join(f'{k} が {n} 件' for k, n in sorted(odd.items()))}（claudex.py の KNOWN_STATUS・KNOWN_STATE と読む所を見直す）")
    panes = ports.term.panes()
    roots = tree.roots(ports.term.workspaces(), panes, ports.common_of,
                       list(dict.fromkeys(s["cwd"] for items in sessions_.values() for s in items if s.get("cwd"))))
    settings = os.path.dirname(path)
    companies, unread = companies_of(roots, panes, sessions_, settings, ports)
    return Survey(cfg, accounts_, sessions_, panes, companies, settings, notes + unread)


def companies_of(roots: Sequence[str], panes: Sequence[Pane], sessions_: Sessions | None, settings: str, ports: Ports) -> tuple[list[Company], list[str]]:
    """会社のルートの並び（tree.roots）から、会社ごとの部署を組み立てる（tree.build）。(会社の並び, 注記の並び)。worktree を並べられない
    会社は部署を空にし、訳を注記に書く（survey と shapes.survey_companies が同じ読み方をする）。"""
    places_of, notes = {}, []
    for root in roots:
        try:
            places_of[root] = ports.term.worktrees(root)
        except term.Error as e:
            places_of[root] = []
            notes.append(f"{root}: worktree を並べられない（{e}）")
    return tree.build(roots, places_of, tree.Seen(panes, sessions_), ports.attrs, lambda root: tree.read_info(root, settings, ports.git)), notes


# --say・--nudge の宛先の「#番号」か「会社/#番号」（PR の番号）
PR_TARGET = re.compile(r"^(?:(?P<company>.+)/)?#(?P<number>\d+)$")


def find_place(book: deliver_target.Book, target: str, cfg: config.Config | None, ports: Ports) -> tuple[Company, Department]:
    """--say・--nudge の宛先から (会社, 場所の 1 行)。場所の 1 行は tree.build の部署の 1 行で、--pr・--issue で開いた役の無い会話の
    作業場も入る。book は deliver_target.Book。引く順は次のとおり。
    1. PR の番号（「#番号」か「会社/#番号」）: その PR のブランチの作業場。会社を書かなければ打った会社を先に引き、無ければ開いている
       ほかの会社から引く（_pr_place）。
    2. 部署の名前・前の名前・「会社/名前」・会社の名前（その会社の窓口。deliver_target.find_target）。
    3. 作業場のブランチの名前（「ブランチ」か「会社/ブランチ」。_branch_place）。
    役で当たって立っている部署が無いときは止める（--say・--nudge は部署を立てない）。当たらなければ deliver_target.DeliverError。"""
    target = target.strip()
    pr = PR_TARGET.match(target)
    if pr:
        return _pr_place(pr, book, cfg, ports)
    try:
        got = deliver_target.find_target(book, target)
        if got["department"] is not None:
            return got["company"], got["department"]
        why = f"「{target}」の役の部署が立っていない（--say・--nudge は部署を立てない。頼むなら --ask で頼む）"
    except deliver_target.DeliverError as e:
        why = str(e)
    hit = _branch_place(book.companies, target)
    if hit is not None:
        return hit
    raise deliver_target.DeliverError(f"{why}。ブランチの名前（「ブランチ」か「会社/ブランチ」）の作業場も無い（宛先は --tree で見る）")


def _branch_place(companies: Sequence[Company], target: str) -> tuple[Company, Department] | None:
    """作業場のブランチの名前の宛先から (会社, 場所の 1 行)。当たらなければ None。ブランチの名前は「/」を含む（work/2074-… など）ので、
    宛先の全部をブランチの名前として引き、次に左の「/」から順に、前を会社の名前・後ろをブランチの名前として引く（「会社/ブランチ」。
    deliver_target.slashed と同じ試し方）。同じ試しで 2 つ以上当たれば止める。"""
    tries = [(None, target)] + [(target[:i], target[i + 1:]) for i, ch in enumerate(target) if ch == "/"]
    for company_name, branch in tries:
        pool = companies if company_name is None else deliver_target.company_pool(companies, company_name)
        hits = [(c, d) for c in pool for d in c["departments"] if branch and d.get("branch") == branch]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise deliver_target.DeliverError(f"ブランチ {branch} の作業場が 2 つ以上ある（{'、'.join(c['name'] for c, _ in hits)}）。"
                                              "部署の名前か「会社/ブランチ」で宛てる")
    return None


def _pr_in_named(pr: re.Match[str], book: deliver_target.Book, cfg: config.Config, ports: Ports) -> tuple[Company, Department]:
    """会社を書いた宛先（pr は PR_TARGET の当たり）の (会社, その PR のブランチの作業場の 1 行)。その会社で 1 つに決まらなければ DeliverError。"""
    number = pr.group("number")
    company = deliver_target.pr_company(pr.group("company"), pr.string, book)
    head = _pr_head(company, number, cfg, ports)
    hits = [d for d in company["departments"] if head and d.get("branch") == head]
    if len(hits) != 1:
        raise deliver_target.DeliverError(f"PR #{number} のブランチ {head or '-'} の作業場が {company['name']} に"
                                          + ("無い（--pr で開いてから打つ）" if not hits else "2 つ以上ある"))
    return company, hits[0]


def _pr_hits(group: Iterable[Company], number: str, cfg: config.Config, ports: Ports, unread: list[str]) -> list[tuple[Company, Department]]:
    """group の会社のうち PR のブランチの作業場を持つ (会社, 作業場の 1 行) の並び。PR を読めない会社の名前は unread に足す。"""
    hits = []
    for company in group:
        try:
            head = _pr_head(company, number, cfg, ports)
        except deliver_target.DeliverError:
            unread.append(company["name"])   # その番号の PR が無い会社も、ここに入る
            continue
        hits += [(company, d) for d in company["departments"] if head and d.get("branch") == head]
    return hits


def _pr_place(pr: re.Match[str], book: deliver_target.Book, cfg: config.Config | None, ports: Ports) -> tuple[Company, Department]:
    """PR の番号の宛先（pr は PR_TARGET の当たり）から (会社, その PR のブランチの作業場の 1 行)。会社を書いた宛先はその会社だけを引く。書かない「#番号」は、
    打った会社を先に引き、当たらなければ開いているほかの会社のうち、その番号の PR のブランチの作業場を持つ物を引く（PR の番号は
    リポジトリごとなので、ほかの会社の PR を、打った会社の PR として引いて断っていた。2026-12-10、claude-plugins の本社から
    example-app の #3291 に宛てた回。タスク 1ff462）。2 つ以上の会社で当たれば止める。当たらなければ DeliverError。"""
    number = pr.group("number")
    if cfg is None:
        raise deliver_target.DeliverError(f"設定を読めないので、PR #{number} のリポジトリを決められない（部署の名前かブランチの名前で宛てる）")
    if pr.group("company"):
        return _pr_in_named(pr, book, cfg, ports)
    here = book.home()
    unread: list[str] = []
    for group in (here, [c for c in book.companies if c not in here]):
        hits = _pr_hits(group, number, cfg, ports, unread)
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise deliver_target.DeliverError(f"PR #{number} のブランチの作業場が 2 つ以上ある（{'、'.join(c['name'] for c, _ in hits)}）。"
                                              "「会社/#番号」で宛てる")
    raise deliver_target.DeliverError(f"PR #{number} のブランチの作業場が、{term.NAME} に開いている会社のどれにも無い（--pr で開いてから打つ）"
                                      + (f"。PR を読めなかった会社: {'、'.join(unread)}" if unread else ""))


def _pr_head(company: Company, number: str, cfg: config.Config, ports: Ports) -> str:
    """会社のリポジトリの PR のブランチの名前（head）。PR が読めない・fork の PR なら DeliverError。"""
    try:
        info = ports.pr_info(config.repo_at(cfg, company["root"], ports.origin), int(number))
    except ghx.GhError as e:
        raise deliver_target.DeliverError(f"PR #{number} を読めない（{e}）") from e
    if info["fork"]:
        # fork の PR のブランチの名前は別のリポジトリの物で、この会社の同じ名前のブランチ（main など）と取り違える
        raise deliver_target.DeliverError(f"PR #{number} は fork の PR で、ブランチの名前から作業場を引けない"
                                          "（開いた作業場のブランチの名前で宛てる）")
    return info["head"]


FALLEN = tree.FALLEN   # 会話の一覧の状態のうち、会話が落ちている物


def place_name(here: str, sid: str | None, ports: Ports) -> str | None:
    """頼んだ場所の名前（属性 company.name）か None。窓口と部署の待ち受けはこの名前で宛先を受ける（wake_hook.plan）ので、依頼元の
    名前に会話の一覧の名前より先に使う（一覧の名前は替わりうる。段取りが会話の名前 my-notes-d7 で依頼し、結果報告が待ち受けに届かず
    窓に打ち込まれた。my_notes のタスク 20261017-032608-18b5f5）。本社（代表の clone）は持ち主のほかの会話も居るので、--desk が書いた
    会話（company.session）か、その会話の処理（company.pid）の中から頼んだときだけ。窓口が /clear で会話を空にすると会話の id が
    替わり、待ち受けが company.session を書き直すまでの間は id が合わない（その間のタスクが会話の一覧の名前 my-notes-d7 で依頼元を
    書き、結果報告が窓に直に打ち込まれ続けた。my_notes のタスク 20261017-054115-5bc0b0）ので、処理でも見る（wake_hook.plan と同じ見分け方）。"""
    attrs = ports.attrs(here)
    if not attrs.role or not attrs.name:
        return None
    place, common = ports.git.git_dir(here), ports.git.common_dir(here)
    desk = provision.desk_seat(place, common, attrs)
    return attrs.name if not desk or (sid and attrs.session == sid) or ports.same_process(attrs.pid) else None


def attrs_talk(attrs: Attrs, env: Mapping[str, str] | None = None, short: bool = False) -> tuple[str | None, dict[str, str | None]]:
    """talk_id の決まりのうち、部署の属性と打った会話の環境変数だけで決まる 1〜3。会社の木を読まずに属性だけを持つ所（endings.py）も使う。"""
    if attrs.session:
        return attrs.session, {}
    if env is not None and attrs.job and chat.job_of(env) == attrs.job:
        own = chat.session_of(env)
        if own:
            return own, {"session": own}
    if short and attrs.job:
        return attrs.job, {}
    return None, {}


def talk_id(dept: Department, env: Mapping[str, str] | None = None, sessions: Sessions | None = None, short: bool = False) -> tuple[str | None, dict[str, str | None]]:
    """部署の会話の id を決める唯一の決まり。(id か None, 部署の属性へ書き戻せる物の dict)。見る順は決まっていて、渡された材料だけを見る:
    1. 属性の会話の id（company.session）。書き戻す物は無い。
    2. env（打った会話の環境変数）が有り、打った会話の裏の処理の短い id（chat.job_of）が属性の短い id（company.job）と同じなら、打った
       会話の id（chat.session_of）。書き戻す物は {"session": id}。ほかの会話が部署の場所で打った id は使わない（部署の会話を見失う）。
    3. short が真なら、属性の短い id（company.job）。書き戻す物は無い。
    4. sessions（会話の一覧。アカウントの名 → 並び）が有れば、部署の場所の裏の会話（place_talk）。書き戻す物は会話の id・短い id・
       アカウント。
    どれでも決まらなければ (None, {})。書き戻すかは呼ぶ側が決める。ファイルも外のコマンドも読まない。"""
    known, wrote = attrs_talk(dept["attrs"], env, short)
    if known:
        return known, wrote
    found = place_talk(dept, sessions) if sessions is not None else None
    if found:
        account, entry = found
        return entry["sessionId"], {"session": entry["sessionId"], "job": chat.attach_id(entry), "account": account}
    return None, {}


def place_talk(dept: Department, sessions_: Sessions | None) -> tuple[str, Session] | None:
    """会話の一覧（アカウントの名 → 並び。終わった物も含む）のうち、作業フォルダが部署の場所の裏の会話の (アカウントの名, 1 件)。
    属性にアカウントが残っていれば、そのアカウントの一覧だけを見る。動いている（作業中か回答待ち）物を先に、次に名前が部署の名前の
    物を先に、その中で起きた時刻の新しい物。本社（窓口）は選ばない（代表の clone には持ち主のほかの会話も居る）。無ければ None。"""
    if dept.get("head_office"):
        return None
    here = os.path.realpath(dept["path"])
    mine = dept["attrs"].account
    hits = [(name, x) for name, items in (sessions_ or {}).items() if not mine or name == mine for x in items
            if x.get("kind") == "background" and x.get("sessionId") and x.get("cwd") and os.path.realpath(x["cwd"]) == here]
    live = [h for h in hits if h[1].get("state") in ("working", "blocked")]
    named = [h for h in (live or hits) if h[1].get("name") == dept["attrs"].name]
    return max(named or live or hits, key=lambda h: h[1].get("startedAt") or 0, default=None)


DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")


# 部署に「この字で返せ」と渡す dispatch.py の起動コマンド。今動いている Python で、パスは / 区切りで引用符を付ける
# （Windows の Claude Code の Bash のツールは Git Bash で、\ と空白のパスがそのままでは崩れ、python3 が無いこともある）
RUN = procx.command_text((sys.executable, DISPATCH_PY))


def run_for(config_dir: str | None, env: Mapping[str, str] = os.environ) -> str:
    """アカウント（Claude Code の設定のフォルダ config_dir。None は設定に書いていないアカウントで、env の CLAUDE_CONFIG_DIR か ~/.claude。
    config.config_dir_of）の会話に「この字で打て」と渡す、dispatch.py を起動する字。
    そのアカウントの入れた物の控えが指す、このプラグインの置き場の dispatch.py（installed.entries_of）。この処理がプラグインの置き場の外
    （リポジトリの checkout）で動いている・控えが読めない・このプラグインが入っていないときは RUN。部署を立てる会話と、立てた部署の
    会話のアカウントが違うと、RUN は立てる側のアカウントの置き場を指す（2026-12-17 の 1 週間に、結果報告まで届いたタスクの半分ほどで
    依頼元と受け手のアカウントが違った。タスク 0e4a5d）。"""
    here = pathlib.Path(DISPATCH_PY)
    if len(here.parents) < 6 or here.parents[4].name != "cache":
        return RUN
    try:
        entries = installed.entries_of(pathlib.Path(config.config_dir_of(config_dir, env)) / "plugins" / installed.RECORD, f"{here.parents[2].name}@{here.parents[3].name}")
    except (OSError, ValueError, AttributeError):
        return RUN
    there = next((p for p in (pathlib.Path(e["installPath"]) / here.parent.name / here.name for e in entries) if p.is_file()), None)
    return procx.command_text((sys.executable, there)) if there else RUN
