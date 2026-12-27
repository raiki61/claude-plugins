#!/usr/bin/env python3
"""--land のゲートの段（landing.py から分けた）。ローカルの検証を回す run_check・land_env、ゲートの段 gate（ローカルの検証か CI のブランチ）、
ローカルの検証が残した物を消す sweep、一時の場所を消す unstage と、--land の外とのやり取りの値 Outer を持つ。流れの順（landing.py）と束の道（landbatch.py）は持たない。"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import time
import typing
from collections.abc import Callable

from kit import filex
from nodes import deliver, land, landcheck
import gitx

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    import landing
    from gittypes import Git
    from landtypes import AfterLand, Checker, GateVerdict
    from wiring import Ports

RUN_PAUSE_S = 10  # ゲートのブランチに push した後、run が現れるのを見に行く間
# ローカルの検証に渡す環境変数の名前（land_env。gates の coldread-gate.py の LAND_TIP・LAND_KEY・LAND_BRANCH と同じ字）
WORKS_LAND_TIP, WORKS_LAND_KEY, WORKS_LAND_BRANCH = "WORKS_LAND_TIP", "WORKS_LAND_KEY", "WORKS_LAND_BRANCH"


def run_check(command: str, cwd: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """ローカルの検証のコマンドを cwd で回す。env は今の環境に足す変数（land_env）。(終わりの値, 出力)。"""
    p = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**deliver.child_env(), **(env or {})})
    return p.returncode, (p.stdout or "") + (p.stderr or "")


@dataclasses.dataclass(frozen=True)
class Outer:
    """--land が外とやり取りする口。ports は git・gh・herdr・claude の口、pause はゲートのブランチに push した後 run が現れるのを見に行く間の待ち、
    checker はローカルの検証のコマンドを回す関数、after は push し終えた後に合図（[[land.after]]）を呼ぶ関数（aftercalls.fire。出す行の並びを返す。
    無ければ None）。打った所（入口か試験）が決め、回し直しても替わらない。"""

    ports: Ports
    pause: Callable[[], object] = lambda: time.sleep(RUN_PAUSE_S)
    checker: Checker = run_check
    after: AfterLand | None = None


def land_env(tip: str, key: str, branch: str) -> dict[str, str]:
    """ローカルの検証に渡す環境変数（束の設計 5.3）。初見の読み手のゲート（gates の branch-check）が、推し量りより先に使う。
    tip は文書を読む commit（部署のブランチの先頭）、key は前の回の控えの鍵、branch は読み手の記録の帰属を引く部署のブランチ。"""
    return {WORKS_LAND_TIP: tip, WORKS_LAND_KEY: key, WORKS_LAND_BRANCH: branch}


def sweep(place: str, made: Iterable[str]) -> None:
    """ローカルの検証が部署の場所に作った、git に足していないファイル（py_compile の __pycache__ など）を消す。--clean が「git に足して
    いないファイルが有る」として部署を残さないため。消すのは検証の前に無かった物だけ（.gitignore に当たる物は数えず、触らない）。"""
    for rel in sorted(made):
        target = os.path.join(place, rel)
        try:
            os.remove(target)
        except OSError:  # noqa: S112 消せないファイルは飛ばす（片付けの失敗で止めない）
            continue
        folder = os.path.dirname(target)
        while not filex.same(folder, place):
            try:
                os.rmdir(folder)   # 空になったフォルダだけ消える
            except OSError:
                break
            folder = os.path.dirname(folder)


def unstage(source: str, stage: str, g: Git) -> None:
    """一時の場所を消す（git の worktree の記録とフォルダ）。消せなければ注記だけ出す。"""
    try:
        land.unstage(source, stage, g)
    except gitx.GitError as e:
        print(f"注記: 一時の場所 {stage} を消せなかった（{e}）")
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.exists(stage):   # 消し忘れを黙って残さない（OS の一時の置き場に溜まる）
        print(f"注記: 一時のフォルダ {stage} が消えずに残った。手で消す")


def gate(run: landing.Run, candidate: str, where: str, riders: Sequence[str] = ()) -> tuple[GateVerdict, str, list[str], str | None]:
    """ゲートの段: 候補 candidate を、ローカルの検証なら場所 where で回し、CI のブランチの形ならゲートのブランチに出して run を待つ。
    (結末, ゲートの名前, 失敗の要点, ゲートのブランチ〔ローカルの検証なら None〕)。ローカルの検証には、初見の読み手のゲート（gates の branch-check）が
    文書を読む commit（candidate。束なら重ねた先頭）と前の回の控えの鍵と帰属を引くブランチを、環境変数で渡す（束の設計 5.3）。
    riders は束に乗せた部署のブランチの並び。束なら控えの鍵に束の印を付け、ゲートのブランチの名前を全員のブランチと比べ、
    ゲートのブランチへの push を一時の場所 where から打つ（束の設計 5.2）。"""
    dept, rules, hub, g = run.dept, run.shape.rules, run.shape.hub, run.outer.ports.git
    key = f"{dept.work_branch} batch" if riders else dept.work_branch   # ブランチの名前は空白を含められないので、実在のブランチの鍵とぶつからない
    assert rules["gate"] is not None   # ゲートに出すのは ff-after-ci だけで、land.gate と land.check は読むときに確かめてある（land._check_mode）
    if rules["gate"] == land.GATE_CHECK:
        assert rules["check"] is not None
        before = g.untracked(where)
        code, said = run.outer.checker(rules["check"], where, land_env(candidate, key, dept.work_branch))
        if where == dept.path:
            sweep(where, g.untracked(where) - before)
        return ({"result": "green" if code == 0 else "red"}, f"ローカルの検証 {rules['check']}",
                landcheck.fail_points(said.splitlines()), None)
    ref = gate_ref(rules["gate"], dept.name, dept.work_branch, where, (run.shape.main, dept.work_branch, *riders))
    land.publish(where if riders else dept.path, candidate, ref, g)   # push は部署の作業場から（下の advance と同じ訳）。束は候補の木から
    print(f"ゲートに出した: {ref}（commit {candidate[:7]}）")
    verdict = land.wait_gate(hub, ref, candidate, run.outer.pause)
    label = f"CI {ref}" + (f" {verdict['run'].get('url')}" if verdict.get("run") else "")
    points = hub.gh.run_failure(hub.repo, verdict["run"]["id"], landcheck.FAIL_LINES, env=hub.env) \
        if verdict["result"] == "red" else []
    return verdict, label, points, ref


def gate_ref(gate: str, name: str, branch: str, where: str, taken: Sequence[str]) -> str:
    """CI のブランチの形のゲートが push する先を決める。taken（メインブランチと部署のブランチ）と同じ名前になるか、where の
    GitHub Actions の設定がその頭を書いていなければ ValueError。"""
    ref = land.gate_branch(gate, name, branch)
    if ref in taken:
        raise ValueError(f"ゲートのブランチ {ref} がメインブランチか部署のブランチと同じ名前になる（land.gate の頭を替える）")
    if not land.ci_on(where, gate):
        raise ValueError(f"ゲートのブランチ {ref} に push しても CI が起きない（.github/workflows のどれも "
                         f"{gate.split('*', 1)[0]} を書いていない）")
    return ref
