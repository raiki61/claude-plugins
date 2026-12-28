"""waitgate の字の読みの部品: 読み方の迷う所の旗と、旗を替えて読み直す read_both_ways。
迷う所は、コメントと読むか分からない #(COMMENTS。comment_at が読む)と、`$( )` の中のヒアドキュメントの閉じ方(EARLY_CLOSE。waitgate_ends の heredoc_end が読む)。
旗は読みの途中で替えるので、読む側は from import で名前を写さず、このモジュールの属性で引く(`import waitgate_flags as flags` と書き、`flags.COMMENTS` と読む)。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Literal


# 迷う # (comment_at)をコメントと読むか。read_both_ways が、読む読み(真)で止まらず迷う # を読んだ(COMMENTED)ときは、
# 読まない読み(偽)でも見る。迷わない # は、どちらの読みでもコメントか、どちらでも語の中の字に読む
COMMENTS = True
COMMENTED: list[int] = []
# 文字列ごとの、# の位置と読み方(hash_kinds)。read_both_ways が読むたびに空にする
HashKind = Literal["code", "comment", "unsure"]
KINDS: dict[str, dict[int, HashKind]] = {}


# `$( )` の中のヒアドキュメントを、終わりの語で始まり `)` を持つ行で閉じるか(bash の読み)。zsh は終わりの語だけの行でしか
# 閉じない。read_both_ways が両方の読みで見る。EARLY_CLOSED には、閉じる読みで実際に閉じた数を積む
EARLY_CLOSE = True
EARLY_CLOSED: list[int] = []


def read_both_ways(command: str, judge: Callable[[str], str | None]) -> str | None:
    """judge(command) の答え(止める訳。通すなら None)を、読み方を替えて求める。`$( )` の中のヒアドキュメントの閉じ方はシェルで違う(EARLY_CLOSE)ので、閉じる読みで止まらず、
    その読みで実際に閉じた所が在れば、閉じない読みでも見る。コメントと読んだ # がシェルではコメントでないことがある
    (comment_at)ので、コメントを読む読みで止まらず、コメントを読んだ所が在れば、読まない読みでも同じように見る。"""
    global EARLY_CLOSE, COMMENTS
    try:
        for COMMENTS in (True, False):
            del EARLY_CLOSED[:]
            del COMMENTED[:]
            KINDS.clear()
            EARLY_CLOSE = True
            reason = judge(command)
            if reason is None and EARLY_CLOSED:
                EARLY_CLOSE = False
                reason = judge(command)
            if reason is not None or not COMMENTED:
                break
    finally:
        EARLY_CLOSE, COMMENTS = True, True
        KINDS.clear()
    return reason
