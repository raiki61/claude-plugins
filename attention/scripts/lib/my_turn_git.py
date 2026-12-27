"""PR の先頭への追いつき（my-turn-prep.py）の、git の呼び口。

git と外のコマンドを 1 回走らせる口（run・git・must_git）と、止めるときの例外 Stop。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from kit import extcmd, localgit  # 外のコマンドを上限の秒つきで走らせる下回りと、ローカルの git の部品（CONFIG_SANE）


# 止めた訳のキー（/my-turn のスキルが読む JSON の stop）
StopCode = Literal["git-failed", "gh-failed", "not-pr-branch", "dirty", "fetch-failed", "ahead", "diverged", "ff-failed"]


class Stop(Exception):
    def __init__(self, code: StopCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def run(args: Sequence[str], timeout: float | None = 120) -> tuple[int, str]:
    """外部コマンドを 1 回走らせる。(終了の値, 標準出力)。起動できない・時間切れは (-1, "")。"""
    done = extcmd.run(args, timeout=timeout)
    return (-1 if done.code is None else done.code), done.out


def git(*args: str) -> tuple[int, str]:
    """git を走らせる。読み手の設定のうち出力の形を変える物（改名の探し方など）は localgit.CONFIG_SANE で既定に戻す
    （/what-am-i-doing・/catchup と同じ形で読む）。"""
    return run(["git", *localgit.CONFIG_SANE, *args])


def must_git(*args: str) -> str:
    rc, out = git(*args)
    if rc != 0:
        sub = list(args)
        while sub[:1] == ["-c"]:  # 頭の -c <設定> は飛ばし、どのコマンドが失敗したかを言う
            sub = sub[2:]
        raise Stop("git-failed", "git %s が失敗しました。作業場が git のリポジトリか確かめてください" % " ".join(sub[:2]))
    return out
