#!/usr/bin/env python3
"""report ノード: 報告の行を作る純粋な関数（設計書のセクション 2 の 8）。外には書かない。

頭に注記（使用率の控えが無いアカウントなど）、続けて 1 件 1 行: `#<番号> <タイトル>  <ブランチ>  <アカウント>  <結末>`。
issue から始めたもの（kind が issue）は `issue #<番号> …` で始める。まだブランチが無ければブランチのフィールドは `-`。
結末の語は sent・refreshed・blocked・stalled・already_open・no_news・busy・dirty・unpushed・department・not_department・unread_news・
close_failed・no_account・provision_failed・branch_busy・pane_busy・launch_failed・send_failed・issue_closed・open_only・typing と、--open-only の
opened（作業場と会話を開いただけで、/catchup は送っていない）と、--dry-run の create（作業場を作る）・reuse（使い直す）・refresh（送り直す）・
type_in（--then のコマンドを、開いている会話に立て直さずに打つ）。--then の回の sent は、頼まれたコマンドを全部打った印（開いていた会話には
/catchup を打たない。打たないと頼まれた物なので、届かなかった物に数えない）。
終わりに、/catchup が届かなかった（--dry-run では届かない見込みの）PR を、1 本 1 行で訳と一緒に出す（skipped。黙って飛ばさない。
持ち主 2026-11-23「開いてっていったときに絶対にcatchupうつの修正させて」。タスク 2d6839）。--open-only で開いただけの PR（opened）は、
打たないと頼まれた物なので出さない（タスク 4f95ed）。
PR が 0 件なら「自分の番の PR は無い」の 1 行。

使い方: python3 nodes/report.py --plan <plan の JSON> [--results <番号→結末の JSON>]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import jsonio  # noqa: E402
from ports import chat, term  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from plantypes import OpenWord, PlanRow
    from smalltypes import PlanFile

# Windows の既定の標準出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

NONE = "自分の番の PR は無い"
SKIPPED = "PR のうち /catchup が届いていない物と訳:"
DELIVERED: tuple[OpenWord, ...] = ("sent", "refreshed", "create", "reuse", "refresh", "type_in")   # 届いた（--dry-run の 4 語は届く見込み）
UNASKED: tuple[OpenWord, ...] = ("opened",)   # --open-only で開いただけ。/catchup を打たないと頼まれたので、届かなかった物に数えない
AT_TOP = "訳は上の注記"
WHY: dict[OpenWord, str] = {
    "already_open": "同じブランチの会話がもう開いている。PR の作業場の外（代表の clone や別の場所）の会話と、--issue で開いた作業場の会話は終えない",
    "no_news": "前に /catchup を送った後に、相手の新しい返事（コメント・レビュー・commit）も head の変化も無い。打ち直すなら --pr <番号> で名指す",
    "busy": "作業場の会話が作業中か、確認の画面で答えを待っている。終えず、--then のコマンドも打たない",
    "dirty": "作業場に未コミットの変更か、git に足していないファイルが在る。会話を終えない",
    "unpushed": "作業場に、ローカルにしか無い commit か、そのブランチの stash が在る。会話を終えない",
    "department": "部署の作業場の会話なので終えない。レビューの返しは --ask <部署> --text <タスク> で部署へ回す",
    "not_department": "作業場に、PR の部署の会話でない会話（前の版が開いた役の無い会話・持ち主が自分で開いた会話）が居るので触らない。その会話を閉じれば、次の回に PR の部署を開く",
    "unread_news": f"前に送った後の相手の動きを GitHub から読めず、会話を立て直すかを決められなかった（{AT_TOP}）",
    "close_failed": f"立て直す前に、前の部署の会話を止められなかったか、作業場を閉じられなかった（{AT_TOP}）",
    "no_account": "使用率が上限に届かず、使える時間帯の中のアカウントが無い",
    "provision_failed": f"作業場を用意できなかった（{AT_TOP}）",
    "branch_busy": "代表の clone 自身がそのブランチを開いているので、作業場を作らない",
    "pane_busy": "ペインの前に、シェルでない物（エディタ・dev server・別の会話）が居る",
    "launch_failed": f"{chat.NAME} を起動できなかった（{AT_TOP}）",
    "blocked": "会話が確認の画面（フォルダの信頼・ログイン・許可など）で止まっている。画面で答えれば進む",
    "stalled": "会話に /catchup（か --then のコマンド）を打ったが、動き出さなかった",
    "send_failed": f"会話に /catchup か 2 ターン目の文か --then のコマンドを送れなかった（途中で窓が閉じた・{term.NAME} が落ちたなど）",
    "issue_closed": "issue が閉じているので、ブランチを作らない",
    "typing": "会話の入力フィールドに打ちかけの字が在るか、入力フィールドが見えないので、--then のコマンドを打たなかった（字を消さない）",
    "open_only": "--open-only で開いた会話（持ち主が会話で手で打つ前提）なので、送り直さない。打ち直すなら --pr <番号> で名指す",
}


def lines(plan: Sequence[PlanRow], results: Mapping[int, OpenWord], notes: list[str]) -> list[str]:
    out = list(notes)
    if not plan:
        return out + [NONE]
    for r in plan:
        head = "issue " if r.get("kind") == "issue" else ""
        account = r.get("account")
        who = (account.get("name") if account else None) or "-"
        out.append(f"{head}#{r['number']} {r['title']}  {r.get('head') or '-'}  {who}  {results.get(r['number'], r['outcome'])}")
    return out + skipped(plan, results)


def skipped(plan: Sequence[PlanRow], results: Mapping[int, OpenWord]) -> list[str]:
    """/catchup が届かなかった PR の 1 本 1 行（見出しの後に `- #<番号>: <訳>（<結末>）`）。全部届いたなら空。"""
    rows = []
    for r in plan:
        word = results.get(r["number"], r["outcome"])
        if word in DELIVERED or word in UNASKED or word == "assigned":
            continue
        head = "issue " if r.get("kind") == "issue" else ""
        rows.append(f"- {head}#{r['number']}: {WHY.get(word, AT_TOP)}（{word}）")
    return [SKIPPED] + rows if rows else []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--results")
    a = ap.parse_args(argv)
    results = {int(k): v for k, v in json.loads(pathlib.Path(a.results).read_text()).items()} if a.results else {}
    plan: PlanFile = typing.cast("PlanFile", jsonio.load(a.plan))   # jsonio.load が schema を確かめた、assign.py の書いた計画
    print("\n".join(lines(plan["plan"], results, [])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
