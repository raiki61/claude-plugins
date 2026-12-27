"""会社を決めて読み、herdr の表示をそろえる回（入口の dispatch.py --tree・--sync・--check）。部署の回（--task・--ask・--land・--tree）の
会社（代表の clone）を決める _department_repo もここ。会社の形が替わったときのフック shape_hook.py も sync_companies を呼ぶ。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import os
import time
import typing

from kit import filex
import config
import convos
import deptattrs
import gitx
import termsettings
import jsonio
import limits
import rentx
import roleload
import roster
import treeasks
import treelines
import tierx
from nodes import accounts, provision, role, sync, tools, tree
from ports import chat, term

if typing.TYPE_CHECKING:
    import argparse
    from accounttypes import Overview
    from collections.abc import Callable, Iterable, Sequence
    from companytypes import Company, Department, Shape, Skill
    from depttypes import PaneOp
    from porttypes import Sessions, Workspace
    from wiring import Ports


def _overview(accounts_: Sequence[config.Account], ports: Ports) -> list[Overview]:
    """アカウントごとの選び方（自動か名指しだけか・名指しで同時に立てる数）とモデルの別名の読み替え先。アカウントが 1 つで、named_only も
    max_open も読み替え先も無ければ空。"""
    shown = accounts.overview(accounts_, ports.account_env)
    return shown if len(shown) > 1 or any(x["named_only"] or x["max_open"] != 1 or x["models"] for x in shown) else []


def _department_repo(cfg: config.Config, name: str | None, ports: Ports, cwd: str) -> config.Repo:
    """部署の回（--task・--land）の repo。--repo が設定の [[repos]] の名前か source ならそれ。--repo がフォルダなら、その場所の
    git の共通の .git から代表の clone を決める（config.repo_at。[[repos]] に無ければ最小の repo）。--repo が無ければ今いる場所から
    同じに決める。決められなければ config.ConfigError。今いる場所が git でなく --repo も無いときも、設定の [[repos]] が在っても選ばずに
    止める（会社を名指さない打ち方で、設定の最初の会社に黙って部署を立てない。タスク f6e62c）。"""
    if name is not None:
        try:
            return config.pick_repo(cfg, name)
        except config.ConfigError:  # noqa: S110 名前で引けなければ、下の既定の選び方に落とす
            pass
        place = os.path.expanduser(name)
        if not os.path.isdir(place):
            raise config.ConfigError(f"--repo の {name} が、設定の [[repos]] の名前でも、在るフォルダでもない"
                                     "（代表の clone のパスを渡すか、その clone の中から打つ）")
    else:
        place = cwd
    root = ports.common_of(place)
    if root:
        return config.repo_at(cfg, root, ports.origin)
    raise config.ConfigError(f"{place} が git のリポジトリでないので、会社（代表の clone）を決められない"
                             "（その会社の代表の clone の中から打つか、--repo に代表の clone のパスか設定の [[repos]] の名前を渡す）")


def _company(a: argparse.Namespace, ports: Ports) -> int:
    """--tree と --sync。herdr の作業場から会社を出し、部署と属性と会社の情報を読んで組み立て（survey_companies）、--sync はその
    組み立てから付け直す（sync_companies）。dispatch の設定は無くてよい。有れば、アカウントごとの会話の一覧で部署の会話のアカウントを
    見て、設定の置き場の会社の情報を読む。"""
    if a.tree == a.sync:
        print("止めた: --tree か --sync のどちらか 1 つを付ける（--json は --tree と一緒に）")
        return 2
    if a.json and not a.tree or a.dry_run and not a.sync:
        print("止めた: --json は --tree と、--dry-run は --sync と一緒にだけ使う")
        return 2
    if a.sync:
        lines, rc = sync_companies(a.config, ports, a.dry_run)
        print("\n".join(lines))
        return rc
    try:
        accounts_, _, sessions_, companies, settings, notes = survey_companies(a.config, ports, plugins=True)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    for d in (d for c in companies for d in c["departments"]):
        d["talk_away"] = convos.talk_away(d, ports)   # 窓は在るのに会話が居ない（部署の形 dept_state が見るので、annotate の前に置く）
    treeasks.annotate(companies, settings, ports.git, sessions_)
    shown = _overview(accounts_, ports)
    if a.json:
        jsonio.dump({"companies": tree.as_json(companies), "accounts": shown, "notes": notes}, None)
        return 0
    print("\n".join(notes + treelines.lines(companies) + (accounts.overview_lines(shown) if shown else [])))
    return 0


def survey_companies(config_path: str | None, ports: Ports, only: str | None = None, plugins: bool = False) -> tuple[tuple[config.Account, ...], list[Workspace], Sessions, list[Company], str, list[str]]:
    """herdr の作業場から会社を出し（tree.roots）、会社ごとに部署（herdr アダプタの worktrees）と属性（git）と会社の情報を読んで
    組み立てる（tree.build）。only を渡せば、その代表の clone の会社だけ。(アカウントの並び, herdr の作業場の並び, 会話の一覧, 会社の並び,
    設定の置き場, 注記)。plugins が真なら、注記に termsettings.setting_notes（使えない版を指す設定など）と limits.expiry_notes
    （Keychain のトークンの期限）も足す（どちらも --tree だけが出す）。herdr を読めなければ term.Error。"""
    notes: list[str] = []
    cfg, accounts_, path = roster.load_accounts(config_path, notes)
    limits_dir = cfg.limits_dir if cfg else None
    if plugins:
        notes += termsettings.setting_notes(os.environ, [config.effective_config_dir(a, os.environ) for a in accounts_], limits_dir,
                                            cfg.accounts if cfg else ())
        notes += limits.expiry_notes(accounts_, os.environ)
    if limits_dir:
        notes += limits.problems(accounts_, os.path.expanduser(limits_dir), time.time())
    sessions_ = {}
    for acc in accounts_:
        try:
            sessions_[acc.name] = ports.list_sessions(acc.config_dir, include_done=True)
        except chat.Error as e:
            notes.append(f"アカウント {acc.name} の会話の一覧を読めないので、そのアカウントの会話を見ない（{e}）")
    panes, workspaces_ = ports.term.panes(), ports.term.workspaces()
    roots = tree.roots(workspaces_, panes, ports.common_of,
                       list(dict.fromkeys(s["cwd"] for items in sessions_.values() for s in items if s.get("cwd"))))
    if only:
        roots = [r for r in roots if filex.same(r, only)]
    settings = os.path.dirname(path)
    companies, unread = roster.companies_of(roots, panes, sessions_, settings, ports)
    notes += unread
    for d in (d for c in companies for d in c["departments"]):
        d["tool_place"] = not d["branch"] and tools.is_place(d["path"])   # 機械のツールを走らせる一時の worktree（--tree が「（ブランチ無し）」と分けて出す）
    return accounts_, workspaces_, sessions_, companies, settings, notes


def sync_companies(config_path: str | None, ports: Ports, dry_run: bool = False, only: str | None = None) -> tuple[list[str], int]:
    """--sync の中身。会社の形の役を部署と本社の属性に写し直し（_sync_roles）、付ける物を決めて（sync.plan）herdr に書く（sync.apply）。
    only を渡せば、その代表の clone の会社だけ（会社の形が替わったときのターンの終わりのフック。shape_hook.py）。(出す行の並び, 終了の値)。"""
    try:
        accounts_, workspaces_, _, companies, settings, notes = survey_companies(config_path, ports, only)
    except term.Error as e:
        return [f"止めた: {term.NAME} を読めない（{e}）"], 1
    try:
        repos = config.load(config_path, os.environ, missing_ok=True).repos
    except config.ConfigError:
        repos = ()   # 読めない訳は survey_companies が注記に出した。gh のアカウントは会社の形の gh_user だけで決める
    notes += _sync_roles(companies, settings, ports, dry_run, repos)
    ops, why = sync.plan(companies, len(accounts_) > 1)
    ws_ops = sync.workspace_ops(companies, workspaces_)
    moves = sync.flow_order(*_flow_inputs(companies, workspaces_))
    notes += why
    none = [] if ops or ws_ops else ["付け直す部署は無い（属性を持つ部署が無い）"]
    lines = [sync.workspace_line(o) for o in ws_ops] + [_op_line(o) for o in ops] + [sync.order_line(o) for o in moves]
    if dry_run:
        return notes + lines + none, 0
    done = sync.apply_workspaces(ws_ops, ports.term) + sync.apply(ops, ports.term) + sync.apply_order(moves, ports.term)
    return (notes + [f"{line}  {r['status']}" + (f"（{r['detail']}）" if r["detail"] else "") for line, r in zip(lines, done)] + none,
            1 if any(r["status"] != "done" for r in done) else 0)


def _flow_inputs(companies: Sequence[Company], workspaces_: Iterable[Workspace]) -> tuple[list[Workspace], Callable[[str], tuple[str | None, str | None]], Callable[[str], list[Skill]]]:
    """sync.flow_order に渡す (作業場の並び, 場所 → (席のキー, 部署の名前), ルート → 受け持ちの並び)。会社の並び（tree.build）の部署を使い、並べるのは
    その会社の作業場だけ（ほかの作業場は会社の印を外して渡す。--sync の only で絞った会社のほかは動かさない）。"""
    roots = {os.path.realpath(c["root"]): c for c in companies}
    seats = {os.path.realpath(d["path"]): (d.get("seat"), d["attrs"].name) for c in companies for d in c["departments"] if d.get("path")}
    listed: list[Workspace] = [w if (root := w.get("repo_root")) and os.path.realpath(root) in roots else {**w, "repo_root": None} for w in workspaces_]
    return (listed, lambda path: seats.get(os.path.realpath(path), (None, None)),
            lambda root: roots[os.path.realpath(root)].get("skills") or [])


def _sync_roles(companies: Iterable[Company], settings: str, ports: Ports, dry_run: bool, repos: Sequence[config.Repo] = ()) -> list[str]:
    """会社の形の役を、今いる部署と本社の属性に写し直す（会社の形を変えたら、--sync 1 回で全部の場所に行き渡らせる。--ask・
    --reorg --role を待たない）。属性 company.role が役の前の名前（former_names）なら今の名前に、company.fresh は役の context に（new なら付け、carry なら消す）。
    gh のアカウント（company.gh-user）は、--task と同じ決め方（place_gh_user。repos は dispatch の設定の [[repos]]）の値が在れば、
    役の無い PR の作業場と本社にも書く（PR を開く回と --desk が書く前の版で開いた場所に、抜けたまま残る。タスク 4a8deb）。値が無ければ
    今の値のまま（手で書いた物を消さない）。ツールの一時の場所には書かない。本社の属性が写って残った作業場（tree.copied_from）は、
    PR を開く回が作った作業場にするのと同じく、写しを消してから書く。
    companies の中の属性も書き換え、続く表示がそれを使う。出す行の並び。会社の形に無い役の場所は触らない。--dry-run なら書かずに、
    書く物だけを出す。"""
    out = []
    for c in companies:
        out += _sync_company_roles(c, settings, ports, dry_run, repos)
    return out


class _Office(typing.NamedTuple):
    """--sync が書き換える前の本社の属性。本社も同じ回で書き換わるので、写しかどうかは控えたこの値と比べる。"""
    attrs: deptattrs.Attrs
    written: dict[str, str]   # git に書いてあるまま（知らない名前の属性も持つ。写しを消すときに比べる）


def _sync_company_roles(c: Company, settings: str, ports: Ports, dry_run: bool, repos: Sequence[config.Repo]) -> list[str]:
    """_sync_roles の 1 社分。出す行の並び。"""
    out = []
    info = tree.read_info(c["root"], settings, ports.git)
    shape = roleload.load(info["path"], info["text"])
    listed = next((r.gh_user for r in repos if r.source and filex.same(r.source, c["root"])), None)
    gh_user = role.gh_user(listed, shape)[0]   # place_gh_user と同じ決め方（会社の形はここで読んだ物を使う）
    office = next((_Office(d["attrs"], ports.git.worktree_attrs(d["path"])) for d in c["departments"] if d["head_office"]), None)
    for d in c["departments"]:
        changes, why = _dept_role_changes(d, shape, gh_user, office, ports)
        if not changes:
            continue
        line = f"{c['name']} {d['attrs'].name or d['branch'] or d['path']}: " + "、".join(why)
        if not dry_run:
            try:
                provision.mark(d["path"], c["root"], changes, ports.git)
            except (gitx.GitError, OSError) as e:
                out.append(f"{line}  書けなかった（{e}）")
                continue
        d["attrs"] = d["attrs"].over(changes)
        if "role" in changes:
            d["role"] = changes["role"]   # 写しを消した場所は None
        d["seat"] = role.seat(d["attrs"], info["skills"], shape)
        out.append(line)
    return out


def _dept_role_changes(d: Department, shape: Shape, gh_user: str | None, office: _Office | None, ports: Ports) -> tuple[dict[str, str | None], list[str]]:
    """部署 d に書く属性の変わり（役・context・gh のアカウント）と、その訳の並び。office は書き換える前の本社の属性（_Office。無ければ None）。"""
    got = role.entry(shape, d["attrs"].role)
    changes: dict[str, str | None] = {}
    why: list[str] = []
    if got and d["attrs"].role != got["name"]:
        changes["role"] = got["name"]
        why.append(f"company.role {d['attrs'].role} → {got['name']}（役の前の名前を今の名前に）")
    want = role.FRESH if got and got["context"] == role.NEW else None
    if got and (d["attrs"].fresh or None) != want:
        changes["fresh"] = want
        why.append(f"company.fresh {d['attrs'].fresh or '-'} → {want or '（消す）'}（役 {got['name']} の context を写す）")
    if gh_user and d["attrs"].gh_user != gh_user and not d.get("tool_place"):
        here = deptattrs.NONE if d["head_office"] else ports.attrs(d["path"])
        if office and tree.copied_from(office.attrs, here):
            # 本社の属性の写し（id を書く前の版の本社から写った物）の上に gh-user だけを書くと、書いた worktree の id が写しの名前と
            # 役までこの場所の物に見せ、本社と同じ名前の場所が 2 つになる。PR を開く回が作った作業場にするのと同じく、写しを消して書く
            gone = provision.copied(office.written, ports.git.worktree_attrs(d["path"]), keep=("gh-user",))
            changes.update(gone)
            why.append(f"本社から写った属性 {', '.join('company.' + k for k in gone)} を消す")
        changes["gh-user"] = gh_user
        why.append(f"company.gh-user {d['attrs'].gh_user or '-'} → {gh_user}（会話の gh のアカウント）")
    return changes, why


def _op_line(o: PaneOp) -> str:
    shown = [f"名前 {o['label']}" if o["label"] else "名前はそのまま", f"表示名 {o['display_agent'] or '-'}",
             f"題名 {o['title'] or '-'}", "札 " + ("、".join(f"{k}={v}" for k, v in o["tokens"].items()) or "-")]
    return f"ペイン {o['pane']}: " + "  ".join(shown)


def _clone_of(cfg: config.Config, name: str | None, ports: Ports) -> config.Repo | None:
    """--check の --repo が、設定の [[repos]] の名前でも source でもない、git の中のフォルダなら、その代表の clone の repo（[[repos]] の
    物か、無ければ最小の repo。config.repo_at）。そうでなければ None（今までどおり pick_repo で選ぶか止める）。"""
    if not name or not os.path.isdir(os.path.expanduser(name)):
        return None
    try:
        config.pick_repo(cfg, name)
        return None
    except config.ConfigError:  # noqa: S110
        pass   # 名前でも source でもないので、フォルダから代表の clone を引く
    root = ports.common_of(os.path.expanduser(name))
    return config.repo_at(cfg, root, ports.origin) if root else None


def _tier_step(cfg: config.Config, ports: Ports, task: bool) -> tuple[list[str], int]:
    """先に要るツールの段（tiers）を点検する。(部署の回に要らない物の注記の並び, 止める終わりの値)。足りなければ案内を出して 2 を返す（設計 4.11）。
    部品が無ければ注記にして、今までの確かめを続ける。"""
    tier_notes: list[str] = []
    try:
        tiers = ports.tiers(list(dict.fromkeys(a.command for a in cfg.accounts)))
    except tierx.TierError as e:
        # 段の点検を回せないまま「足りない物は無い」と言わない（herdr が動いていなくても通ってしまう）
        print(f"足りない物（要るツールの段の点検を回せない）:\n- {e}")
        return tier_notes, 2
    if tiers is not None and task:
        tiers, no_gh = tierx.without_gh(tiers)
        tier_notes += [f"{line}（部署の回には要らない。PR を開く回と、gh を使う役の部署に要る）" for line in no_gh]
    if tiers is not None and not tiers.get("ok"):
        print("足りない物（要るツールの段の点検。手で入れてから --check を打ち直す）:")
        print("\n".join(tierx.report(tiers)))
        return tier_notes, 2
    return tier_notes, 0


def _session_problems(cfg: config.Config, ports: Ports) -> list[str]:
    """アカウントごとに開いている会話を読めるかを確かめ、読めない物の文の並びを返す。"""
    out = []
    for acc in cfg.accounts:
        try:
            ports.list_sessions(acc.config_dir)
        except chat.Error as e:
            out.append(f"アカウント {acc.name}: {e}（開いている会話を読む {chat.LIST_COMMAND} が通らない。{chat.NAME} を新しくする）")
    return out


def _check_notes(cfg: config.Config, ports: Ports, tier_notes: list[str], preflight_notes: list[str], lead: str | None) -> list[str]:
    """--check が出す注記の並び。設定・段の点検・前提の注記に、元の clone と rent-or-buy の注記を足し、先頭に lead（無くて設定に
    [[repos]] も無ければ、部署の回の前提だけを確かめた断り）を置く。"""
    # origin/HEAD が無い元の clone は、会社の形を作業ツリーから読む（止めずに直し方を出す）
    heads = [n for n in dict.fromkeys(tree.head_note(r.source, ports.git) for r in cfg.repos if r.source) if n]
    notes = list(cfg.notes) + tier_notes + preflight_notes + heads
    rent = rentx.missing_note()
    if rent:
        notes.append(rent)
    if lead:
        notes.insert(0, lead)
    elif not cfg.repos:
        notes.insert(0, "設定に [[repos]] が無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                        "（PR を開く回も使うなら python3 dispatch.py --init --repo OWNER/NAME --source <代表の clone> で下書きを作る）")
    return notes


def _check(cfg: config.Config, ports: Ports, task: bool | None = None, lead: str | None = None) -> int:
    """--check。task は部署の回の前提だけを確かめるか（省けば、設定に [[repos]] が無いとき）。lead は注記の先頭に置く 1 行。"""
    if task is None:
        task = not cfg.repos
    tier_notes, code = _tier_step(cfg, ports, task)
    if code:
        return code
    problems, notes = ports.preflight(cfg, task=task)
    notes = _check_notes(cfg, ports, tier_notes, notes, lead)
    problems += _session_problems(cfg, ports)
    shown = _overview(cfg.accounts, ports)
    if shown:
        notes += accounts.overview_lines(shown)
    print("\n".join(notes))
    if problems:
        print("足りない物:")
        print("\n".join(f"- {p}" for p in problems))
        return 2
    print("始める前の確かめ: 足りない物は無い")
    return 0
