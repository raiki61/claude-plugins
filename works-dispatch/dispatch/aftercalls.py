"""出来事の後に、会社の形に書いたツールを順に呼ぶ合図。どの出来事に・どの並びを・どの依頼元で呼ぶかを持つ。1 本のツールの走らせ方と、
片づかない仕事の回し方は calls.py（invoke）。

- メインブランチに入れた後（fire）: [[land.after]]。--land が push し終えた後に呼ぶ。回したタスクの依頼元は、入れた部署の依頼元。
- 部署を立てた後（task_later・after_task）: [[task.after]]。--after-task で会話から切り離して裏で呼ぶ。回したタスクの依頼元は、その会社の窓口。

calls.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import os
import tomllib
import typing

import calls
import config
from kit import filex
import deptattrs
import gitx
import autoask
import starts
from nodes import deliver, land, role, tree

if typing.TYPE_CHECKING:
    import argparse
    from asktypes import StartDept
    from collections.abc import Iterable, Sequence
    from companytypes import AfterCall, Info
    from wiring import Ports


TASK_AFTER_LOG = "task-after.log"     # 受信箱の下の、部署を立てた後の合図の出力の置き場（打つたびに書き足す。task_later）
TASK_AFTER_LOCK = "task-after.lock"   # 受信箱の下の、部署を立てた後の合図が会社ごとに掛ける錠（after_task）


WORKS_LAND_MEMBERS = "WORKS_LAND_MEMBERS"   # 束の合図でツールに渡す、束の部署の名前の並び（改行で区切る。束の設計 9）


def fire(after: Sequence[AfterCall], root: str, asks: autoask.AutoAsk, attrs: deptattrs.Attrs, members: Sequence[deptattrs.Attrs] = ()) -> list[str]:
    """--land の合図: メインブランチに入れた後に [[land.after]] のツールを順に呼ぶ。出す行の並び（終了の値は --land に響かせない）。
    root は代表の clone のルート、asks（autoask.AutoAsk）は片づかない仕事を回す口。attrs はメインブランチに入れた部署の属性で、その依頼元を
    回すタスクの依頼元に、そのタスク（ask）を回すタスクの親（ログの cause）にする。
    members は束（束の設計 9）で一緒に入れた部署の属性の並び。ツールに部署の名前の並び（$WORKS_LAND_MEMBERS。改行で区切る）を渡し、
    どの部署の変更が原因か分からないので、乗った部署の受けているタスクも回すタスクの親に並べる（タスクの行の causes）。"""
    if not after:
        return []
    company = calls.Company.read(root, tree.read_info(root, config.folder_of(asks.args.config, os.environ), asks.ports.git))
    boss = {k: attrs.value(k) for k in ("ask", "boss", "boss-account", "boss-session", "boss-pane", "boss-inbox")}
    env = {WORKS_LAND_MEMBERS: "\n".join(m.name or "" for m in [attrs, *members])} if members else None
    causes = tuple(m.ask for m in members if m.ask and m.delivered != m.ask and m.ask != attrs.ask)
    return _signal(after, "メインブランチに入れた後", company, asks, calls.Origin(boss=boss, env=env, causes=causes))


def _signal(after: Iterable[AfterCall], when: str, company: calls.Company, asks: autoask.AutoAsk, origin: calls.Origin) -> list[str]:
    """合図の並び after のツールを順に呼んだ出す行の並び。when は行の頭に書く、いつの合図か。"""
    lines = []
    for x in after:
        rc, out = calls.invoke(company, calls.Request(role.current(company.shape, x["role"]), x["tool"], x.get("input") or {}), asks, origin)
        # 1 は、ツールが片づけず（知らせる物が在る、など。ツールの正しい終わり方）AI に回そうとして回せなかったか、空打ちなので回さなかったか、
        # ツールを走らせる場所を作れなかった。どれも訳は下の行に在る。前は 1 も「呼べなかった」と出し、ツールが壊れたように読めた（タスク c02eef）
        state = {0: "片づいた", calls.CALLED: "AI に回した", 2: "呼べなかった"}.get(rc, "AI に回さなかったか回せなかった（訳は下の行）")
        lines.append(f"合図（{when}）: {x['role']}/{x['tool']} {state}")
        lines += [f"  {line}" for item in out for line in item.splitlines()]
    return lines


def task_rules(info: Info) -> tuple[list[AfterCall], list[str]]:
    """会社の形の [[task.after]]（部署を立てた後に呼ぶツールの並び。形は [[land.after]] と同じ）。(並び, 注記の並び)。
    info は tree.read_info の答え。形の違う項目は注記に書いて外す。"""
    try:
        raw = tomllib.loads(text).get("task") if (text := info.get("text")) else None
    except tomllib.TOMLDecodeError:
        return [], []   # 読めない会社の形は tree.read_info が problems に書いている
    if raw is None:
        return [], []
    if not isinstance(raw, dict):
        return [], [f"{info.get('path')}: task が表で無い"]
    problems: list[str] = []
    return land._after(raw.get("after", []), info.get("path"), problems, "task.after"), problems


def task_later(a: argparse.Namespace, ports: Ports, source: str, place: str) -> str | None:
    """部署を新しく立てた後に、会社の形の [[task.after]] を、--after-task <部署の場所> で会話から切り離して裏で呼ぶ（終わりを待たない。
    ツールが --land まで打つと何分もかかるので、部署を立てる --task・--ask を待たせない。starts.due_later と同じ形）。出力は会社の受信箱の
    task-after.log に書き足す。打てなければ注記の 1 行、打てたら None を返す。"""
    try:
        common = ports.git.common_dir(source)
        assert common is not None   # 部署を立てた元の clone なので git の場所
        starts.dispatch_later(ports, source, ["--after-task", place, *starts.config_args(a)], os.path.join(deliver.inbox_of(common), TASK_AFTER_LOG),
                              f"部署 {os.path.basename(place)} を立てた後")
    except Exception as e:  # 部署はもう立った。合図を打てなくても、--task の終了の値を変えない
        return f"注記: 部署を立てた後の合図（[[task.after]]）を裏で打てなかった（{e}）。要れば dispatch.py --after-task {place} を手で打つ"
    return None


def after_task(a: argparse.Namespace, ports: Ports, task: StartDept) -> int:
    """--after-task <部署の場所>: その部署の会社の [[task.after]] のツールを順に呼ぶ。終了の値（0 呼んだか呼ぶ物が無い・2 場所が違う）。
    回したタスクの依頼元はその会社の窓口（依頼元を空で渡し、askboss.lent_boss が窓口に決める。立った部署の依頼元は、この合図を頼んでいない）。
    同じ会社の合図が裏で並んだら、待たずに後の方を飛ばす（先の方が同じツールを呼んでいる）。"""
    place = os.path.abspath(a.after_task)
    common = ports.git.common_dir(place)
    if not common:
        print(f"止めた: {place} は git の作業場で無い")
        return 2
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(a.config, os.environ), ports.git)
    after, notes = task_rules(info)
    lines = [f"注記: {n}" for n in notes]
    if not after:
        print("\n".join(lines + ["呼ぶ物は無い（会社の形に [[task.after]] が無い）"]))
        return 0
    inbox = deliver.inbox_of(common)
    os.makedirs(inbox, exist_ok=True)
    with filex.lock(os.path.join(inbox, TASK_AFTER_LOCK), wait=False) as got:
        if not got:
            print("\n".join(lines + ["飛ばした: 同じ会社の、部署を立てた後のほかの合図が呼んでいる"]))
            return 0
        company = calls.Company.read(root, info)
        name = ports.attrs(place).name or os.path.basename(place)
        lines += _signal(after, f"部署 {name} を立てた後", company, autoask.AutoAsk(a, ports, task), calls.Origin(boss={"boss": None}))
    print("\n".join(lines))
    return 0
