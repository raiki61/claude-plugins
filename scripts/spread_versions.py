"""配った後に、入ったプラグインの版と数を main（origin/main）と照合する、配るツール（scripts/spread-plugins.py のすること 1）の部品。"""

from __future__ import annotations

import functools
import json
import typing

import spread_steps

if typing.TYPE_CHECKING:
    import pathlib
    from collections.abc import Collection, Iterable, Mapping
    from spread_account import Copy
    from spread_steps import Runner
    from spread_types import Step

__all__ = ["Main", "check", "drifted", "read_main", "reconcile"]

SHA_LEN = 12   # version の無いプラグインの版にする commit の SHA の長さ（Claude Code の決まり。spread-plugins.py の頭の 1）


class Main(typing.NamedTuple):
    """main に在るプラグイン。"""
    want: dict[str, set[str]]  # {id: 済と見る版の集まり}。読めなかったら空
    error: str | None = None   # 読めなかった訳
    fetched: bool = True       # 読む前の git fetch が済んだか


class OriginMain:
    """リポジトリ root の origin/main を読む口。読めなければ ValueError。"""

    def __init__(self, root: pathlib.Path, runner: Runner) -> None:
        self.root, self.runner = root, runner

    def fetch(self) -> bool:
        return self.runner(["git", "-C", str(self.root), "fetch", "--quiet", "origin", "main"])[0] == 0

    def git(self, *argv: str) -> str:
        code, out = self.runner(["git", "-C", str(self.root), *argv])
        if code != 0:
            raise ValueError(out.strip()[:200])
        return out

    def read_json(self, path: str) -> typing.Any:
        return json.loads(self.git("show", f"origin/main:{path}"))

    def sha(self, *argv: str) -> str:
        got = self.git(*argv).strip()
        if len(got) < SHA_LEN:
            raise ValueError(f"commit の SHA を読めない（git {' '.join(argv)}）")
        return got[:SHA_LEN]

    @functools.cached_property
    def head(self) -> str:
        return self.sha("rev-parse", "origin/main")

    def versions(self, folder: str) -> set[str]:
        """プラグインのフォルダの、済と見る版の集まり。plugin.json に version が在ればその 1 つ、無ければ origin/main の SHA と、フォルダを
        最後に触った commit の SHA の頭 12 字。"""
        version = self.read_json(f"{folder}/.claude-plugin/plugin.json").get("version")
        if version is not None:
            return {version}
        return {self.head, self.sha("log", "-1", "--format=%H", "origin/main", "--", folder)}


def read_main(market: str, root: pathlib.Path, runner: Runner = spread_steps.run) -> Main:
    """main のプラグインを読む。先に fetch する（fetch が切れてもローカルの origin/main で照合する。--land の push の後なら
    ローカルの origin/main も入れた commit を指す）。全アカウントに配った後に呼ぶ。"""
    main = OriginMain(root, runner)
    fetched = main.fetch()
    try:
        plugins = [(p, p.get("source")) for p in main.read_json(".claude-plugin/marketplace.json").get("plugins", [])]
        # ほかのリポジトリを指す項目（source が object）は版を照合しない（spread-plugins.py の頭の 1）
        return Main({f"{p['name']}@{market}": main.versions(src[2:]) for p, src in plugins
                     if isinstance(src, str) and src.startswith("./")}, None, fetched)
    except (ValueError, TypeError, KeyError, AttributeError) as e:   # 受ける形は Account.offered と同じ（plugins が null・項目が文字列などの TypeError も読めないに数える）
        return Main({}, f"main の版を読めない（{e}）", fetched)


def drifted(whole: Iterable[Copy], want: Mapping[str, Collection[str]]) -> set[str]:
    """写しの揃ったプラグインのうち、版が main の {id: 版の集まり} とそろわない物の在るアカウントの名前の集まり（main に無いプラグインは見ない）。"""
    return {c.account for c in whole if c.id in want and c.version not in want[c.id]}


def check(whole: Iterable[Copy], want: Mapping[str, Collection[str]]) -> list[Step]:
    """写しの揃ったプラグインの版を main の {id: 版の集まり} と照合する。step の並び。「済」と出すのは版が main と同じときだけ
    （古い版を済と数えない）。main に無いプラグイン（marketplace から外した物）は版を照合しない。"""
    steps = []
    for c in whole:
        head = f"{c.account}: claude plugin {c.verb} {c.id} "
        if c.id in want and c.version not in want[c.id]:
            main = " か ".join(sorted(map(str, want[c.id])))
            steps.append(spread_steps.step(c.account, "version", head + f"失敗（版が main とそろわない: 入った版 {c.version}・main {main}）", True))
        else:
            steps.append(spread_steps.step(c.account, "version", head + f"済（{c.version}）", False))
    return steps


def missing(account: str, steps: Iterable[Step], whole: Iterable[Copy], want: Iterable[str], keep_out: Collection[str]) -> list[str]:
    """main に在るのに、そのアカウントに入っていないプラグインの id の並び（入れない物 keep_out を除く）。"""
    have = {c.id for c in whole if c.account == account} | {s["id"] for s in steps if s["account"] == account and s["kind"] == "left"}
    return sorted(i for i in want if i not in have and i.rsplit("@", 1)[0] not in keep_out)


def reconcile(steps: list[Step], whole: Collection[Copy], main: Main, keep_out: Collection[str]) -> None:
    """版を main と照合できた後に、アカウントごとに main の全部が入ったかを見る（steps を書き換え、行を足す）。
    marketplace の更新か clone の確かめが抜けたアカウントで main に在る物が入っていなければ失敗の行を足し、入った版が main と
    そろったアカウント（fetch が済んだ回だけ）は marketplace の更新の失敗を数えない。"""
    # 打ち直しても marketplace の更新が落ちたアカウントでも、入った版が全部 main と同じなら目的は果たしている。同じ設定のフォルダの
    # 別の会話が clone を取り直している間は打ち直しもぶつかって落ち、その会話の取り直しで版はそろう（2026-10-17 に main で実測）
    # main に在って入れない物（no_install）を除き、main の全部が入ったアカウントだけを数える。更新の落ちた clone は main で
    # 足したプラグインを載せないので、入れる手も失敗も出ず、入った物だけを見ると「配った」と出ていた
    # clone が無くて入っていない物を確かめずに進んだアカウント（offered）も、main の一覧で照合する（照合しないと、main で
    # 足したプラグインを入れないまま「配った」と出て、次に main へ入れるまで入らない）
    even = {c.account for c in whole if c.id in main.want} - drifted(whole, main.want)
    blind = {s["account"] for s in steps if s["kind"] == "offered" and s["account"] is not None}
    for n in sorted(even | blind):
        fell = [s for s in steps if s["account"] == n and s["kind"] == "marketplace-update" and s["failed"]]
        miss = missing(n, steps, whole, main.want, keep_out)
        if miss and (fell or n in blind):
            why = "marketplace の更新が落ち" if fell else "marketplace の clone が無く"
            steps.append(spread_steps.step(n, "install", f"{n}: {why}、main に在る {'・'.join(miss)} が入っていない", not fell))
            continue
        # fetch が落ちたならローカルの origin/main は古いかもしれず、そろったとは言えないので許さない
        if n not in even or not main.fetched:
            continue
        for s in fell:
            s["failed"] = False
        if fell:
            steps.append(spread_steps.step(n, "marketplace-update",
                                           f"{n}: marketplace の更新は落ちたが、入った版は main とそろったので失敗に数えない", False))
