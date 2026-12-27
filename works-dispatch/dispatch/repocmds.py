"""設定と会社（repo）を読んでから回す口の引数と段（commands）: --land-order・--land・--task・--clean・--check と、PR と issue を開く回。ほかの口の
段がどれも受け持たなかったときに、dispatch.py が最後に回す（引数なしの一覧の回もここ）。"""

from __future__ import annotations

import os
import typing

import routing

if typing.TYPE_CHECKING:
    import config
    import argparse
    from wiring import Ports


def options_open(ap: argparse.ArgumentParser) -> None:
    """引数の定義: PR と issue を開く回。"""
    ap.add_argument("--pr", type=int, action="append", metavar="N",
                    help="自分の番の一覧を使わず、この番号の PR だけを開く（繰り返して複数）")
    ap.add_argument("--issue", type=int, metavar="N",
                    help="この issue に結んだブランチの場所を開き（無ければブランチを作って結ぶ）、/catchup N まで送って止める")
    ap.add_argument("--no-second", action="store_true", help="2 ターン目の文を送らず、/catchup だけで止める")
    ap.add_argument("--open-only", action="store_true",
                    help="--pr か --issue と一緒に: 作業場と会話を開くだけで、/catchup も 2 ターン目の文も送らない（会話で手で打つ）")
    ap.add_argument("--then", action="append", metavar="コマンド",
                    help="--pr と一緒に: その PR の会話に、このスラッシュコマンドを前のターンが終わってから 1 本ずつ順に打つ（繰り返して複数。"
                         "会話が開いて手すきなら立て直さずにその会話に、開いていなければ開いて /catchup の後に。2 ターン目の文は送らない）")


def options_upkeep(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 始める前の確かめ・片付け。"""
    ap.add_argument("--check", action="store_true", help="始める前の確かめだけを走らせ、足りない物と直し方を出す")
    ap.add_argument("--clean", action="store_true", help="元の clone の worktree のうち消してよいものを並べる")
    ap.add_argument("--apply", action="store_true", help="--clean と一緒に: 並べたものを本当に消す")


def options_task(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 部署を立てる（--task。幾つかは --ask と一緒にも使う）。"""
    ap.add_argument("--task", metavar="名前", help="部署を 1 つ起動する。名前は会話・ペイン・作業場の名前になる（--branch と --brief が要る）")
    ap.add_argument("--branch", help="--task と一緒に: 部署のブランチ（在れば開き、無ければ作る）")
    ap.add_argument("--brief", help="--task と一緒に: 部署に最初に読ませるタスクのファイル")
    ap.add_argument("--base", help="--task と一緒に: ブランチを新しく作るときの元にする origin のブランチ（省けば既定のブランチ）")
    from ports import chat
    ap.add_argument("--from-name", help=f"--task か --ask と一緒に: 呼んだ会話の名前（{chat.NAME} の中から走らせれば自分で探す）")
    ap.add_argument("--from-account", help="--task か --ask と一緒に: 呼んだ会話のアカウントの名（同上）")
    from nodes import role
    ap.add_argument("--role", help=f"--task と一緒に: 部署の役（省けば会社の形の default_role、無ければ {role.DEFAULT}）")
    ap.add_argument("--persistent", action="store_true",
                    help="--task と一緒に: always の部署にする（--clean で畳まず、次のタスクを同じ部署で受ける。省けば畳む部署）")


def options_land(ap: argparse.ArgumentParser) -> None:
    """引数の定義: メインブランチへ入れる。"""
    ap.add_argument("--land", metavar="部署", help="部署の成果を、会社の形の [land] の決まりでメインブランチに入れる（ゲートを待ち、緑なら fast-forward）")
    ap.add_argument("--land-order", nargs="*", metavar="部署",
                    help="メインブランチへ入れる列（会社の形の [land] の queue）を出す。部署の名前かブランチを並べれば、その順に先に入れる"
                         "（判断役が決める。- だけなら指定を消して申し出た順に戻す。決め手は docs/land.md の「入れる順を決める」）")


def options_keep_removal(ap: argparse.ArgumentParser) -> None:
    """引数の定義: --land のゲートを通す旗。"""
    ap.add_argument("--keep-removal", action="store_true",
                    help="--land と一緒に: 部署がメインブランチを知った後にほかの部署が入れた行を、このブランチが消していても入れる（わざと消すとき）")


def stray_keep_removal(a: argparse.Namespace, ports: object) -> object:
    """--land の無い --keep-removal を止める。"""
    return routing.checked("--keep-removal は --land と一緒にだけ使う" if a.keep_removal and a.land is None else None)


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """設定と会社（repo）を読んでから回す入口（--land-order・--land・--task・--clean・--check と、PR と issue を開く回）。"""
    # 部署の回（--task・--land）は、[[repos]] が無くても、代表の clone の場所から会社を決める（_department_repo）
    # --check は、[[repos]] が無ければ部署の回の前提だけを確かめる（_check）
    # --clean も部署の回と同じに決める（設定が無くても、--repo のパスか今いる場所の代表の clone の部署を片付ける）
    department = a.task is not None or a.land is not None or a.land_order is not None or a.clean
    import config
    try:
        cfg = config.load(a.config, os.environ, missing_ok=department or a.check)
        import shapes
        clone = shapes._clone_of(cfg, a.repo, ports) if a.check and cfg.repos else None
        repo = (shapes._department_repo(cfg, a.repo, ports, ports.cwd()) if department else
                None if a.check and (not cfg.repos or clone) else config.pick_repo(cfg, a.repo))
    except config.ConfigError as e:
        return routing.refused(e)
    rc = _open_flag_checks(a)
    if rc is not routing.NEXT:
        return rc
    return _repo_entry(a, ports, cfg, repo, clone)


def _then_problem(a: argparse.Namespace) -> str | None:
    """--then の使い方の誤り。無ければ None。"""
    if not a.pr or a.open_only or a.no_second:
        return ("--then は --pr と一緒にだけ使い、--open-only・--no-second とは一緒に使えない"
                "（--then は 2 ターン目の文の代わりにコマンドを打つ）")
    bad = [c for c in a.then if not c.strip().startswith("/") or "\n" in c or "\r" in c]
    return f"--then に渡せるのは 1 行のスラッシュコマンドだけ（/ で始まり、改行を含まない）: {bad[0]!r}" if bad else None


def _open_problem(a: argparse.Namespace) -> str | None:
    """PR と issue を開く回・--task の引数の組み合わせの誤り。無ければ None。"""
    if a.apply and not a.clean:
        return "--apply は --clean と一緒にだけ使う"
    if a.issue is not None and a.pr:
        return "--issue と --pr は一緒に使えない（1 回に 1 つの入口）"
    if a.open_only and not (a.pr or a.issue is not None):
        return "--open-only は --pr か --issue と一緒にだけ使う（一覧の回は、開いてと名指していない PR に /catchup を打たずに開かない）"
    if a.open_only and a.no_second:
        return "--open-only と --no-second は一緒に使えない（--open-only は /catchup も送らない。/catchup だけ送るなら --no-second だけ）"
    why = _then_problem(a) if a.then else None
    if why:
        return why
    task_args = [n for n, v in (("--branch", a.branch), ("--brief", a.brief), ("--base", a.base), ("--from-name", a.from_name),
                                ("--from-account", a.from_account), ("--role", a.role), ("--persistent", a.persistent)) if v]
    return f"{', '.join(task_args)} は --task と一緒にだけ使う" if a.task is None and task_args else None


def _open_flag_checks(a: argparse.Namespace) -> object:
    """PR と issue を開く回・--task の引数の組み合わせを確かめる（--then は前後の空白を落として a に書き戻す）。"""
    why = _open_problem(a)
    if why:
        return routing.refused(why)
    if a.then:
        a.then = [c.strip() for c in a.then]
    return routing.NEXT


def _land_order_entry(a: argparse.Namespace, ports: Ports, repo: config.Repo) -> int:
    """--land-order。終了の値を返す。"""
    if a.land is not None or a.task is not None or a.pr or a.issue is not None or a.clean or a.check:
        return routing.refused("--land-order はほかの入口（--land・--task・--pr・--issue・--clean・--check）と一緒に使えない")
    import landorder
    return landorder.main(repo, a.land_order, ports, a.config)


def _land_entry(a: argparse.Namespace, ports: Ports, cfg: config.Config, repo: config.Repo) -> int:
    """--land。終了の値を返す。"""
    if a.task is not None or a.pr or a.issue is not None or a.clean or a.check or a.no_second:
        return routing.refused("--land はほかの入口（--task・--pr・--issue・--clean・--check・--no-second）と一緒に使えない")
    import cleans
    import landtidy
    fold = landtidy.Fold(cfg, cleans._department_rows, cleans.DEPT_REASONS)
    import autoask
    import deptstart
    asks = autoask.AutoAsk(a, ports, deptstart._task)
    import aftercalls
    import landgate
    outer = landgate.Outer(ports, after=lambda rules, source, attrs, members=(): aftercalls.fire(rules, source, asks, attrs, members))
    import landing
    return landing.main(landing.Request(repo, a.land, fold, a.config, a.keep_removal), outer, dry_run=a.dry_run)


def _repo_entry(a: argparse.Namespace, ports: Ports, cfg: config.Config, repo: config.Repo | None, clone: config.Repo | None) -> int:
    """読んだ設定と会社で、入口を 1 つ回す（どれも名指さなければ PR と issue を開く回）。"""
    if repo is None:   # 会社を決めずに回すのは --check だけ（commands）
        return _check_entry(ports, cfg, clone)
    if a.land_order is not None:
        return _land_order_entry(a, ports, repo)
    if a.land is not None:
        return _land_entry(a, ports, cfg, repo)
    if a.task is not None:
        return _task_entry(a, ports, cfg, repo)
    if a.clean:
        import cleans
        return cleans._clean(cfg, repo, a.apply, ports)
    if a.check:
        return _check_entry(ports, cfg, clone)
    import catchups
    import rounds
    return catchups._listing(rounds.Round(a, cfg, repo, ports))


def _task_entry(a: argparse.Namespace, ports: Ports, cfg: config.Config, repo: config.Repo) -> int:
    """--task の入口。ほかの入口と混ぜず、名前と --branch と --brief が揃っているのを確かめて回す。"""
    if a.pr or a.issue is not None or a.clean or a.check or a.no_second:
        return routing.refused("--task は --pr・--issue・--clean・--check・--no-second と一緒に使えない（1 回に 1 つの入口）")
    if not (a.task.strip() and a.branch and a.brief):
        return routing.refused("--task には、名前と --branch <ブランチ> と --brief <タスクのファイル> が要る")
    import deptstart
    import rounds
    return deptstart._task(rounds.Round(a, cfg, repo, ports))


def _check_entry(ports: Ports, cfg: config.Config, clone: config.Repo | None) -> int:
    """--check の入口。"""
    import shapes
    if clone and clone not in cfg.repos:
        # 設定の [[repos]] に無い代表の clone のパス。部署の回は [[repos]] 無しで立つので、その clone の部署の前提を確かめる
        # （2026-10-19 に works-factory の会社で「設定の repos に無い」で止まり、要らない [[repos]] を手で書いた）
        return shapes._check(cfg._replace(repos=(clone,)), ports, task=True,
                      lead=f"{clone.source} は設定の [[repos]] に無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                           "（部署の回は [[repos]] が無くても立つ。PR を開く回も使うなら [[repos]] に足す）")
    return shapes._check(cfg, ports)
