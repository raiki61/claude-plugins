#!/usr/bin/env python3
"""絵（系の前後の図）が端末で崩れずに出るかを、幅と縦線と箱の対で検査する。

〈何を見るか〉AI が /catchup の説明の後ろに描く図（```text の中身）を受けて、
(1) 各行の幅が 60 桁以内か、(2) 行数が 14 行以内か（空行を含む。変更前と変更後の 2 つで 1 図）、
(3) `│` が縦線の列に揃っているか、(4) 罫線の箱 ┌┐ と └┘ の幅が合っているか、を出す。
図の意味（ラベルが説明の語か・線が本文の関係か）は見ない——それは描いた AI が確かめる。

〈桁の数え方〉東アジア幅 W / F を 2、それ以外を 1 で数える。罫線と矢印（│ ─ → ←）は
「曖昧幅」で 1 に数える。等幅の端末で図を使う前提なので、幅は端末の 60 桁の規則と同じ物差し。
桁は 0 始まり（行頭の文字が桁 0）。

〈縦線の列〉2 行以上に現れる `│` の桁を「縦線の列」と呼び、それ以外の桁にある `│` を「ずれ」
とする。列が 1 行にしかなければ、隣の行の線と繋がらないので崩れて見える。全角のラベルの後ろで
桁が 1 つずれるのが典型で、目視では気付きにくい。

〈箱〉同じ行の ┌ と ┐ を左から順に対にし、└ と ┘ も同じく対にして、i 番目どうしの幅を比べる。
入れ子や複数行にまたがる箱は厳密には追わない（簡易。無理に厳密にしない）。

〈使い方〉`python3 figure-check.py [file]`。file がなければ標準入力から読む。通れば
`通った（N 行、最大 M 桁）` で 0、落ちたら 1 件 1 行で出して 1。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import figure_check  # noqa: E402 — 本体

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    sys.exit(figure_check.main())
