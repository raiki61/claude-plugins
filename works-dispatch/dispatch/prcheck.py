"""PR を人に渡す前の確かめ: 会社の形の [land] の pr_check（コマンド）を部署の作業場で走らせ、通ったかと出力の終わりを文にする部品。

コマンドの中身は知らない（終わりの値と出力だけを見る）。git の pre-push フックと同じ形で、0 なら通し、0 以外なら止めて出力を見せる
（https://git-scm.com/docs/githooks#_pre_push ）。会社の形に書かなければ、何も求めない。何を確かめるか（レビューの記録・検査など）と、
その記録を読むツールの都合は、コマンドの側が持つ（持ち主 2026-12-23「dispatchがarsenal依存してるってこと？」「それはダメじゃないかな。
相互依存じゃん」。タスク 64b620）。

読むのは --land の取り込み方 pr（landing.py。PR を出すか push する前に止める）・打つ前のフック（prcheck_hook.py。PR を人に渡す gh の
コマンドを止める）・--deliver（delivers.py。結果報告に結果を書くだけで、止めない）。
"""

from __future__ import annotations

import typing

import landgate

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    Checker = Callable[[str, str, Mapping[str, str]], tuple[int, str]]   # (コマンド, 場所, 足す環境変数) → (終わりの値, 出力)。landgate.run_check

ITEM = "PR の前の確かめ"   # 結果報告に機械が足す項目の名前（取り込み方 pr で pr_check を書いた会社の部署）
# コマンドに渡す環境変数: 人に渡す PR の先頭の commit（作業場の HEAD と違うことがある）と、マージ先の ref（例 origin/main）
WORKS_PR_HEAD, WORKS_PR_BASE = "WORKS_PR_HEAD", "WORKS_PR_BASE"
TAIL = 20   # 見せる出力の終わりの行数


def result(command: str, place: str, base: str, head: str, checker: Checker = landgate.run_check) -> tuple[bool, str]:
    """command を place（部署の作業場のルート）で走らせる。(通ったか, 結果の文)。文は 1 行目に結果、続けて出力の終わりの TAIL 行。"""
    code, said = checker(command, place, {WORKS_PR_HEAD: head, WORKS_PR_BASE: base})
    tail = [f"  {x}" for x in said.splitlines() if x.strip()][-TAIL:]
    how = "通った" if code == 0 else f"通らなかった（終わりの値 {code}）"
    return code == 0, "\n".join([f"{how}: 会社の形の [land] の pr_check `{command}`（先頭 {head[:12]}）"] + tail)
