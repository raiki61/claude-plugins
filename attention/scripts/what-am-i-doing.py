#!/usr/bin/env python3
"""いま自分が居るセッションで何が起きたかを、記録から取り出して時系列に並べる。

〈目的〉並行して開いたセッションに戻ったとき、**その場に居なかった人でも同じ所まで
追いつける**材料を出す。判定（何のスレッドか・次の一手）はしない——それは読む人か
/what-am-i-doing の AI の仕事。

〈なぜ記録から取るか〉会話は長くなると要約されて前半が消える。記録の側には依頼も返答も
ツールの使用も全部残っていて、要約を挟まないので痩せない。**「何を頼まれたか」だけでは
追いつけない**——「それに対して何をしたか」が要る。だから往復で並べる。

〈返答は冒頭だけ〉各ターンの返答は全文ではなく冒頭を取る。全文を並べると記録の写しに
なり、読む方が会話を遡るのと変わらなくなる。冒頭には結論が来る書き方を前提にしている
（そうでない書き方のセッションでは、ここは弱い手がかりになる）。

〈題が古びること〉Claude Code は序盤に付けた題（aiTitle）を後から更新しない。実測: 話題が
PR の棚卸しからプラグイン作りへ移った後も題は「PR残件確認」のままだった。題は出すが頼らない。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import what_am_i_doing  # noqa: E402 — 本体

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    try:
        sys.exit(what_am_i_doing.main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"what-am-i-doing.py が想定外の例外で停止: {type(e).__name__}: {e}")
