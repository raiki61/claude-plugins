"""外のコマンド（git・gh など）を、上限の秒つきで 1 回走らせる下回り。attention の呼び口はみなここを通す。

決まり:
- 戻り値は Done（code・out・err）。起動できない・時間切れは code が None で、err にその訳を入れる。例外にしない
  ——呼び手ごとに「止める」「材料を減らして続ける」を決めるので、ここでは決めない。
- 標準出力だけが要り、失敗を全部 None で受ける呼び手（材料を減らして続ける側）は output を使う。
- 標準入力は、input を渡さなければ閉じる（hook や認証の問いが入力待ちで固まらない）。
- 文字で読むときは UTF-8 に固定し、読めない字は置き換える。Windows の既定は locale の code page（cp1252 など）で、
  日本語の出力が化けるか UnicodeDecodeError で落ちる（実測 2026-09-13: CI の windows-latest）。text=False ならバイトのまま。
- env は環境に足す変数（環境ごと渡すのでなく、今の環境の上に重ねる）。

写しで持つ ghcli（works-dispatch の vendor/ に写しが在る）だけは、写しの組を増やさないよう、ここを読まずに自分で gh を呼ぶ。
"""

import os
import subprocess
from typing import NamedTuple, Optional, Union

__all__ = ["Done", "run", "output"]


class Done(NamedTuple):
    code: Optional[int]  # 終了コード。起動できない・時間切れは None
    out: Union[str, bytes]
    err: Union[str, bytes]


def run(args, cwd=None, timeout=60, env=None, input=None, text=True):
    """args を走らせて Done を返す。timeout=None は待ち続ける（途中で殺すと書きかけが残る書く操作用）。"""
    empty = "" if text else b""
    enc = {"encoding": "utf-8", "errors": "replace"} if text else {}
    io = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    try:
        r = subprocess.run(  # noqa: S603 — 引数は呼び手のリテラルと path・番号だけ
            list(args), cwd=cwd, capture_output=True, timeout=timeout,
            env={**os.environ, **env} if env else None, **io, **enc)
    except subprocess.TimeoutExpired:
        return Done(None, empty, f"{timeout} 秒で応答がない")
    except (OSError, ValueError, subprocess.SubprocessError) as e:  # ValueError は引数の NUL 文字など
        return Done(None, empty, f"{type(e).__name__}: {e}")
    return Done(r.returncode, r.stdout, r.stderr)


def output(args, cwd=None, timeout=60, env=None):
    """args を走らせて、終わりが 0 なら標準出力、失敗・起動できない・時間切れなら None。止めずに材料を減らして続ける呼び手用。"""
    done = run(args, cwd=cwd, timeout=timeout, env=env)
    return done.out if done.code == 0 else None
