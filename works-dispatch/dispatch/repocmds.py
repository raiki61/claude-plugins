"""設定と会社（repo）を読んでから回す入口（repo_commands）。--land-order・--land・--task・--clean・--check と、PR と issue を開く回と、
それらの引数の組み合わせの確かめ。dispatch.py の main が、routing.py の段がどれも受け持たなかったときに呼ぶ。"""
import os

import calls
import catchups
import cleans
import config
import deptstart
import landgate
import landing
import landorder
import landtidy
import shapes
from routing import NEXT


def repo_commands(a, ports):
    """設定と会社（repo）を読んでから回す入口（--land-order・--land・--task・--clean・--check と、PR と issue を開く回）。"""
    # 部署の回（--task・--land）は、[[repos]] が無くても、代表の clone の場所から会社を決める（_department_repo）
    # --check は、[[repos]] が無ければ部署の回の前提だけを確かめる（_check）
    # --clean も部署の回と同じに決める（設定が無くても、--repo のパスか今いる場所の代表の clone の部署を片付ける）
    department = a.task is not None or a.land is not None or a.land_order is not None or a.clean
    try:
        cfg = config.load(a.config, os.environ, missing_ok=department or a.check)
        clone = shapes._clone_of(cfg, a.repo, ports) if a.check and cfg.repos else None
        repo = (shapes._department_repo(cfg, a.repo, ports, ports.cwd()) if department else
                None if a.check and (not cfg.repos or clone) else config.pick_repo(cfg, a.repo))
    except config.ConfigError as e:
        print(f"止めた: {e}")
        return 2
    rc = _open_flag_checks(a)
    if rc is not NEXT:
        return rc
    return _repo_entry(a, ports, cfg, repo, clone)


def _then_problem(a):
    """--then の使い方の誤り。無ければ None。"""
    if not a.pr or a.open_only or a.no_second:
        return ("--then は --pr と一緒にだけ使い、--open-only・--no-second とは一緒に使えない"
                "（--then は 2 ターン目の文の代わりにコマンドを打つ）")
    bad = [c for c in a.then if not c.strip().startswith("/") or "\n" in c or "\r" in c]
    return f"--then に渡せるのは 1 行のスラッシュコマンドだけ（/ で始まり、改行を含まない）: {bad[0]!r}" if bad else None


def _open_problem(a):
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


def _open_flag_checks(a):
    """PR と issue を開く回・--task の引数の組み合わせを確かめる（--then は前後の空白を落として a に書き戻す）。"""
    why = _open_problem(a)
    if why:
        print(f"止めた: {why}")
        return 2
    if a.then:
        a.then = [c.strip() for c in a.then]
    return NEXT


def _land_order_entry(a, ports, repo):
    """--land-order。終了の値を返す。"""
    if a.land is not None or a.task is not None or a.pr or a.issue is not None or a.clean or a.check:
        print("止めた: --land-order はほかの入口（--land・--task・--pr・--issue・--clean・--check）と一緒に使えない")
        return 2
    return landorder.main(repo, a.land_order, ports, a.config)


def _land_entry(a, ports, cfg, repo):
    """--land。終了の値を返す。"""
    if a.task is not None or a.pr or a.issue is not None or a.clean or a.check or a.no_second:
        print("止めた: --land はほかの入口（--task・--pr・--issue・--clean・--check・--no-second）と一緒に使えない")
        return 2
    fold = landtidy.Fold(cfg, cleans._department_rows, cleans.DEPT_REASONS)
    outer = landgate.Outer(ports, after=lambda rules, source, attrs, members=(): calls.fire(rules, source, ports, a, deptstart._task, attrs, members))
    return landing.main(landing.Request(repo, a.land, fold, a.config, a.keep_removal), outer, dry_run=a.dry_run)


def _repo_entry(a, ports, cfg, repo, clone):
    """読んだ設定と会社で、入口を 1 つ回す（どれも名指さなければ PR と issue を開く回）。"""
    if a.land_order is not None:
        return _land_order_entry(a, ports, repo)
    if a.land is not None:
        return _land_entry(a, ports, cfg, repo)
    if a.task is not None:
        return _task_entry(a, ports, cfg, repo)
    if a.clean:
        return cleans._clean(cfg, repo, a.apply, ports)
    if a.check:
        return _check_entry(ports, cfg, clone)
    return catchups._listing(a, cfg, repo, ports)


def _task_entry(a, ports, cfg, repo):
    """--task の入口。ほかの入口と混ぜず、名前と --branch と --brief が揃っているのを確かめて回す。"""
    if a.pr or a.issue is not None or a.clean or a.check or a.no_second:
        print("止めた: --task は --pr・--issue・--clean・--check・--no-second と一緒に使えない（1 回に 1 つの入口）")
        return 2
    if not (a.task.strip() and a.branch and a.brief):
        print("止めた: --task には、名前と --branch <ブランチ> と --brief <タスクのファイル> が要る")
        return 2
    return deptstart._task(cfg, repo, a, ports)


def _check_entry(ports, cfg, clone):
    """--check の入口。"""
    if clone and clone not in cfg.repos:
        # 設定の [[repos]] に無い代表の clone のパス。部署の回は [[repos]] 無しで立つので、その clone の部署の前提を確かめる
        # （2026-10-19 に works-factory の会社で「設定の repos に無い」で止まり、要らない [[repos]] を手で書いた）
        return shapes._check(cfg._replace(repos=(clone,)), ports, task=True,
                      lead=f"{clone.source} は設定の [[repos]] に無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                           "（部署の回は [[repos]] が無くても立つ。PR を開く回も使うなら [[repos]] に足す）")
    return shapes._check(cfg, ports)
