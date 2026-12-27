"""waitgate の字の読みの部品: 中身をシェルが走らせる形の見分け。引用符の中身を走らせる `bash -c '…'`・`eval "…"`(SHELL_ARGUMENT・
shell_argument_before)と、ヒアドキュメントの中身を走らせる `bash <<EOF`(SHELL_STDIN)。"""
from __future__ import annotations

import re
from collections.abc import Sequence


# 後に続く引用符の中身をシェルとして走らせるもの(`bash -c '…'`、`eval "…"`)
# 値を取る -o・-O(`bash -o pipefail -c`・`bash -euo pipefail -c`)の値と、長いオプション(`bash --norc -c`)も飛ばす。
# パスで呼ぶシェル(`/bin/bash -c`)も同じに見る(写した元から足した)。ksh も見る(前は `ksh -c '…'` の中を読まず、ループを通していた)
# -o の値は - で始めない。始めてよいと `-o -o -o …` の割り方が語の数の指数で増え、当たらないときに読み終えずフックの時間切れで通る
_SHELL_OPTS = r"(?:(?:-\w*[oO]\s+\w[\w-]*|--[\w-]*|-\w+)\s+)*"
_SHELL = r"(?:[^\s;&|(`'\"]*/)?(?:ba|z|da|k)?sh"
SHELL_ARGUMENT = re.compile(r"(?:^|[\s;&|(`])(?:" + _SHELL + r"\s+" + _SHELL_OPTS + r"-\w*c\w*|eval)\s*$")
# SHELL_ARGUMENT の当たりの末尾の語と、シェルの語の後に置ける -o・-O の値(shell_argument_before が後ろから戻るのに使う)
SHELL_ARGUMENT_WORD = re.compile(r"(?:-\w*c\w*|eval)$")
VALUE_OPTION = re.compile(r"-\w*[oO]")
OPTION_VALUE = re.compile(r"[\w-]+")
SHELL_ARGUMENT_REACH = 1000   # シェルの語と `-c` の間に置ける語の数の上限(ふつうは数個)
# ヒアドキュメントを読むのがシェルか(`bash <<EOF`)
# `bash -s -- a b <<X`・`bash - <<X` も中身を走らせる(`-s` の後の語は走る文に渡す引数。`bash - x` は x を走らせる)
SHELL_STDIN = re.compile(r"(?:^|[\s;&|(`])" + _SHELL + r"(?:\s+" + _SHELL_OPTS
                         + r"(?:-\w*s\w*(?:\s+--)?(?:\s+[^\s;&|()<>'\"`\\-][^\s;&|()<>'\"`\\]*)*|-)?)?\s*$")


def shell_argument_before(out: Sequence[str], solid: int) -> bool:
    """out(executed_text が組んでいる途中の出力。solid は空白だけでない最後の片の次の位置)の末尾が、次の引用符をシェル
    として走らせる形(SHELL_ARGUMENT)か。

    出力の全体を引用符ごとに探すと、引用符の数 × 長さの手間になり、50KB ほどのコマンドで hooks.json の時間の上限
    (30 秒)を超える(時間切れのフックは止めずに通す)。SHELL_ARGUMENT の当たりの中で、シェルの語の後の語は `-` で始まるか、
    `-o`・`-O` の値(`[\\w-]+`)だけなので、末尾から語をそこまで戻り、戻った先の語から後だけを探す(答えは全体を探すのと同じ)。
    戻る語が SHELL_ARGUMENT_REACH を超えたら、読めないとして落とす(フックの失敗は止める側に倒れる)。"""
    size = 16
    while True:
        start = max(solid - size, 0)
        words = "".join(out[start:solid]).split()
        # words[0] は片の途中から始まりうるので、決めるのに words[0] を使わずに済んだときか、頭まで読んだときに止める
        last = len(words) - 1
        if last >= 1 or start == 0:
            if not words or not SHELL_ARGUMENT_WORD.search(words[last]):
                return False
        at = last
        while at > 0 and (words[at].startswith("-") or (OPTION_VALUE.fullmatch(words[at])
                                                         and VALUE_OPTION.fullmatch(words[at - 1]))):
            at -= 1
            if last - at > SHELL_ARGUMENT_REACH:
                raise ValueError("`bash -c`・`eval` の形を探す語が多すぎて読めない")
        if at >= 2 or start == 0:
            return bool(SHELL_ARGUMENT.search(" ".join(words[at:])))
        size *= 4
