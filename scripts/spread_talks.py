"""herdr に開いている Claude Code の会話のうち、部署と窓口の会話に `/reload-plugins` を打つ（scripts/spread-plugins.py のすること 2）。

打つのは、場所の git の設定に company.role が在る会話だけ。持ち主の作業の会話に打つと herdr で done に替わり、ノイズになるため
（この決まりは組織の物なので、works-dispatch でなくここに置く）。ターンの途中の会話（herdr が idle・done と見ていない物）と、
入力フィールドに字が入っている会話は飛ばす。飛ばした会話は、works-dispatch のターンの終わりのフック（dispatch/refresh_hook.py）が、
その会話のターンの終わりの手の空いた時に替える。/clear では替わらない（2026-10-17 に Claude Code 2.1.302 で確かめた）。
herdr の形が変わったとき（claude の会話のペインが 0 個・知らない状態）は失敗に数える。

返す行は {"kind": "talk" か "reload", "text": 人に見せる文, "failed": 失敗か}。どのアカウントの物でもないので、アカウントは
呼ぶ側（spread_run.py の main）が None にして spread_steps.step の形に組み直す。
"""

from __future__ import annotations

import pathlib
import sys
import typing

# herdr への口・会話の手が空いたと見る状態・入力フィールドの打ちかけの見分けは、works-dispatch の物をそのまま使う（写すと割れる。
# 前は写しで、works-dispatch が Claude Code の薄字の候補を打った字と数えないよう直った後も、こちらは候補の出た会話を飛ばしていた）
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "works-dispatch" / "dispatch"))
import claudex  # noqa: E402
import herdr  # noqa: E402
from nodes import refresh  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Collection
    from kit.cmdrun import Runner as HerdrRunner
    from porttypes import Pane
    from spread_steps import Runner

RELOAD = refresh.RELOAD
# herdr が会話に付ける状態のうち知っている物。手の空いた物は refresh.IDLE、ターンの途中は refresh.BUSY。unknown は herdr が
# 状態をまだ決めていない会話（herdr 0.9.3 の実物の pane list に出る）で、ターンの途中と同じに飛ばす
KNOWN_STATUS = refresh.IDLE + refresh.BUSY + ("unknown",)


class Talk(typing.TypedDict):
    """1 つの会話の行（作るのは talk）。"""
    kind: str
    text: str
    failed: bool


def talk(kind: str, text: str, failed: bool) -> Talk:
    return {"kind": kind, "text": text, "failed": failed}


def is_company_place(cwd: str, runner: Runner) -> bool:
    """その場所が部署か窓口か（git の設定 company.role が在る）。"""
    code, out = runner(["git", "-C", cwd, "config", "--worktree", "--get", "company.role"])
    return code == 0 and bool(out.strip())


def status_skip(where: str, status: str | None) -> Talk | None:
    """herdr の状態で打たないときの行（打ってよい状態なら None）。"""
    if status not in KNOWN_STATUS:
        return talk("talk", f"{where}: herdr の知らない状態 {status!r} なので飛ばす（herdr の形が変わったか）", True)
    if status not in refresh.IDLE:
        return talk("talk", f"{where}: ターンの途中なので飛ばす（ターンの終わりに替わる）", False)
    return None


def input_skip(where: str, pane_id: str, herdr_run: HerdrRunner) -> Talk | None:
    """入力フィールドが見えないか字が在るときの行（空なら None）。"""
    try:
        box = claudex.typed(herdr.read(pane_id, 40, herdr_run, ansi=True))   # 薄字の候補は打った字と数えない
    except (herdr.Error, OSError) as e:
        return talk("talk", f"{where}: 画面を読めない（{e}）", True)
    if box is None:
        return talk("talk", f"{where}: 入力フィールドが見えないので飛ばす", False)
    if box:
        return talk("talk", f"{where}: 入力フィールドに字が在るので飛ばす", False)
    return None


def send_reload(where: str, pane_id: str, dry: bool, herdr_run: HerdrRunner) -> Talk:
    """/reload-plugins を打つ。行の 1 つ。"""
    if dry:
        return talk("reload", f"{where}: {RELOAD}（空打ち）", False)
    try:
        got = herdr.prompt(pane_id, RELOAD, False, herdr_run)
    except (herdr.Error, OSError) as e:
        got = str(e)
    ok = got == "sent"   # herdr の見張りが止めた打ち込みは "stalled" で返る（herdr.prompt）
    return talk("reload", f"{where}: {RELOAD} " + ("済" if ok else f"失敗（{got}）"), not ok)


def reload_talk(p: Pane, cwd: str, label: str | None, skip: Collection[str], dry: bool, runner: Runner, herdr_run: HerdrRunner) -> Talk | None:
    """場所 cwd の、1 つの会話のペインに /reload-plugins を打つか飛ばす。行の 1 つか、黙って飛ばすとき None。"""
    where = f"{label or p.get('workspace_id')}（{p['pane_id']}）"
    if label in skip:
        return talk("talk", f"{where}: ローカルの設定で除く", False)
    if not is_company_place(cwd, runner):
        return None   # 持ち主の作業の会話（部署でも窓口でもない）には打たない
    return (status_skip(where, p.get("agent_status")) or input_skip(where, p["pane_id"], herdr_run)
            or send_reload(where, p["pane_id"], dry, herdr_run))


def reload_talks(skip: Collection[str], dry: bool, runner: Runner, herdr_run: HerdrRunner | None = None) -> list[Talk]:
    """部署と窓口の会話に /reload-plugins を打つ。行の並び。git は runner（argv → (終了コード, 出力)）、herdr は herdr_run
    （argv → CompletedProcess。None なら herdr の既定）で呼ぶ。"""
    herdr_run = herdr_run or herdr._default_runner
    try:
        labels = herdr.workspace_labels(herdr_run)
        panes = herdr.panes(herdr_run)
    except (herdr.Error, OSError) as e:   # OSError は herdr が入っていない・起動できないとき
        return [talk("talk", f"herdr を読めない（{e}）", True)]
    talks = [p for p in panes if p.get("agent") == "claude"]
    if not talks:
        # 配るのは herdr に開いた会話（main に入れた部署か、--call を打った会話）から打つ前提で、その会話自身が 1 つは居る。
        # claude の会話のペインが 0 個なのは、herdr の形（agent の名前か値）が変わったとき
        return [talk("talk", f"herdr のペインに claude の会話が 1 つも無い（herdr pane list の agent の形が変わったか。ペイン {len(panes)} 個）", True)]
    got = (reload_talk(p, cwd, labels.get(p.get("workspace_id") or ""), skip, dry, runner, herdr_run) for p in talks if (cwd := p.get("cwd")))
    return [s for s in got if s]
