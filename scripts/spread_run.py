"""配るツール（scripts/spread-plugins.py）の本体: 設定を読み、全アカウントに配って版を照合し、会話に読み直させ、古い版を片付けて、結果を出す。

することと決まりは spread-plugins.py の頭。入口の名前にはハイフンが在って import 文で読めないので、試験はこの本体を import し、渡す偽物を
main の引数の型と型の検査で比べる。
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tomllib
import typing

import spread_account
import spread_config
import spread_prune
import spread_steps
import spread_talks
import spread_versions
from spread_account import Account

if typing.TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from kit.cmdrun import Runner as HerdrRunner
    from spread_account import Copy
    from spread_steps import Runner
    from spread_types import Step

__all__ = ["ROOT", "main", "marketplace_name"]

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Prune(typing.Protocol):
    """spread_prune.prune を、main が呼ぶ形。"""

    def __call__(self, accounts: Iterable[spread_config.Target], dry: bool, /) -> Iterable[Step]: ...


def marketplace_name(root: pathlib.Path = ROOT) -> str:
    name: str = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["name"]
    return name


def spread(targets: Iterable[Account], dry: bool, keep_out: Collection[str]) -> tuple[list[Step], list[Copy]]:
    """アカウント（spread_account.Account）の並びに配る。(step の並び, 写しの揃った物の並び)。"""
    steps: list[Step] = []
    whole: list[Copy] = []
    for target in targets:
        got, ok = target.spread(dry, keep_out)
        steps.extend(got)
        whole.extend(ok)
    return steps, whole


def to_respread(steps: Iterable[Step], whole: Iterable[Copy], want: Mapping[str, Collection[str]]) -> set[str]:
    """配り直すアカウントの名前の集まり: 版のずれたアカウント（main を読めず want が空なら無い）と plugin update か install の落ちたアカウント。"""
    return spread_versions.drifted(whole, want) | {
        s["account"] for s in steps if s["kind"] in ("update", "install") and s["failed"] and s["account"] is not None}


def forgive(steps: Iterable[Step], accounts: Collection[str]) -> None:
    """配り直すアカウントの 1 回目の失敗を、失敗に数えない（配り直しの結果で数える）。"""
    for s in steps:
        if s["account"] in accounts and s["failed"]:
            s["failed"] = False
            s["text"] += "（配り直す）"


def spread_and_check(market: str, settings: spread_config.Settings, runner: Runner) -> list[Step]:
    """全アカウントに配り、要るアカウントだけ 1 回配り直し、版を main と照合する。step の並び。"""
    dry, keep_out = settings.dry, settings.no_install
    targets = [Account(name, market, spread_account.claude_env(folder), runner) for name, folder in settings.accounts]
    steps, whole = spread(targets, dry, keep_out)
    # main は配った後に読む（配る間に main へ入った版を、入った版が新しいのにそろわないと数えないため）
    main = spread_versions.read_main(market, ROOT, runner) if whole else spread_versions.Main({})
    # 配る間に main が進むと、先に配ったアカウントは前の版のまま残る（2026-10-17 に works-dispatch 0.37.0 で実測）。同じ設定の
    # フォルダの別の会話が marketplace の clone を取り直している間は、plugin update が「Plugin source not found」で落ちる
    # （2026-10-20 に p3 で実測。後で見ると取り直した clone が在った）。版のずれたアカウントと plugin update か install の落ちたアカウント
    # だけ 1 回配り直し、main を読み直して照合する（配り直すアカウントは、1 回目の失敗を数えず配り直しの結果で数える）
    again = to_respread(steps, whole, main.want)
    if again:
        forgive(steps, again)
        got, ok = spread([a for a in targets if a.name in again], dry, keep_out)
        steps += got
        whole = [c for c in whole if c.account not in again] + ok
        if whole:
            main = spread_versions.read_main(market, ROOT, runner)
    if not whole:
        return steps
    if main.error:
        steps.append(spread_steps.step(None, "main", main.error, True))
    steps += spread_versions.check(whole, main.want)
    if not main.error:
        spread_versions.reconcile(steps, whole, main, keep_out)
    return steps


def main(stdin: typing.TextIO = sys.stdin, runner: Runner = spread_steps.run, env: Mapping[str, str] = os.environ, local: str = spread_config.LOCAL,
         herdr_run: HerdrRunner | None = None, prune: Prune = spread_prune.prune) -> int:
    try:
        market, settings = marketplace_name(), spread_config.read(stdin, env, local)
    except (OSError, ValueError, KeyError, tomllib.TOMLDecodeError) as e:
        print(f"止めた: 入力か設定を読めない（{e}）")
        return 2
    steps = spread_and_check(market, settings, runner)
    steps += [spread_steps.step(None, t["kind"], t["text"], t["failed"]) for t in spread_talks.reload_talks(settings.skip, settings.dry, runner, herdr_run)]
    # 読み直しを打った後に片付ける（読み直した会話の前の版は、この回か次の回に消える）
    steps += prune(settings.accounts, settings.dry)
    bad = [s["text"] for s in steps if s["failed"]]
    # 失敗の行は終わりに並べ直す（works-dispatch が作業に回すタスクには出力の終わりしか載らない）
    print("\n".join([s["text"] for s in steps] + ([f"失敗 {len(bad)} 件:"] + [f"- {x}" for x in bad] if bad else ["配った"])))
    return 1 if bad else 0

