"""coldread-gate.py の部品: 記録と状態の置き場(CLAUDE_CONFIG_DIR の下の coldread-gate/)・上限と時間切れの値・読み書きの失敗の知らせ・部品が共有する型(投稿先の綴り Target・本文の指紋 Fingerprint・assert_never)。

入口(coldread-gate.py)が __main__ で走るときの口の名前(MODE)も、入口がここに置く(読み役の記録が口ごとに数える。run_reader)。"""
from __future__ import annotations

import os
import sys
from typing import NewType, NoReturn

from vendor import claude_auth


def _lost(what: str, exc: object) -> None:
    """状態の読み書きが崩れたことを標準エラーに出す。止めないで続ける所でも、「読めなかった・書けなかった」を
    「何も無かった」と同じに見せない(docs/standards/machine-readable-values.md の決まり 4)。フックの標準エラーは
    Claude Code の記録(と --debug)に残る。"""
    try:
        sys.stderr.write("coldread-gate: %s: %s\n" % (what, exc))
    except (OSError, ValueError):  # noqa: S110
        pass   # 標準エラーも書けなければ、出す先が残っていない


Target = NewType("Target", str)             # 記録に残す投稿先の綴り(種別:リポジトリ:番号など。分からなければ "-")
Fingerprint = NewType("Fingerprint", str)   # 本文の指紋(coldread_postround の fingerprint)。投稿先の綴りとも本文とも比べない


def assert_never(value: NoReturn) -> NoReturn:
    """閉じた型(Literal など)の値で分けた分岐の最後に置く。型に値を足して分岐を書き忘れると、mypy がここで止める。typing.assert_never と同じ物で、
    あちらは Python 3.11 からなので(gates の下限は 3.9)、ここに書く(https://docs.python.org/3/library/typing.html#typing.assert_never )。"""
    raise AssertionError("在り得ない値: %r" % (value,))


MODE = ""   # 口の名前(引数なしは投稿のゲートで空)。入口が置く
CONFIG_DIR: str = claude_auth.config_dir(os.environ)   # 決め方の正本は共通の claude_auth（リポジトリの libs/claude-auth/ から vendor/ へ写す）
STATE_DIR = os.path.join(CONFIG_DIR, "coldread-gate")
SKIP_LOG = os.path.join(STATE_DIR, "skip.log")
DENY_LOG = os.path.join(STATE_DIR, "denies.log")
MISS_LOG = os.path.join(STATE_DIR, "misses.log")
STUCK_LOG = os.path.join(STATE_DIR, "stuck.log")
# 上限。これを超える文字列は正規表現の後方追跡(HEREDOC_RE)が重くなりうるので解析せず deny
MAX_LEN = int(os.environ.get("COLDREAD_MAX_LEN", "100000"))
READER_TIMEOUT = 210
GH_TIMEOUT = 12   # 画面取得の gh 呼び出し 1 回分
GH_BUDGET = 40    # 画面取得の合計。読み役の 210 とローカルの文書の控え(git 2 回・各 5 秒まで)と合わせてフックの timeout(275s)に収める——
                  # 超えるとフック自体が時間切れになり、投稿が無検査で通る(fail-open)
GH_PAGES = 5      # 会話の取得で辿る最大ページ数(1 ページ 100 件)
DENY_STREAK_WINDOW = 30 * 60
READER_LOG = os.path.join(STATE_DIR, "reader-usage.jsonl")
READER_NOTICES: set[str] = set()
