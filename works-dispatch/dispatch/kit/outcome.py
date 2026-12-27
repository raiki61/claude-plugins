"""値を返せないときに、値の代わりに返す訳（Refused）と、外のコマンドが無くて先へ進めない誤り（CommandMissing）。

値か訳のどちらか 1 つだけを返す関数は、`(値, None)` か `(None, 訳)` の組でなく、返り値の型を `値の型 | Refused` にする（値も訳も無いことが在るなら
`| None` も足す）。値と訳がどちらも字のときでも型で分かれるので、呼ぶ側が `isinstance(got, Refused)` で確かめずに値として使うと、型の検査 mypy が
止める。値と訳の両方が在る・どちらも無い組は書けない。形は「不正な状態を表せなくする」（Make illegal states unrepresentable。
https://blog.janestreet.com/effective-ml-revisited/ ）と、mypy の文書が勧める、isinstance で絞る型の合わせ（Union types。
https://mypy.readthedocs.io/en/stable/kinds_of_types.html#union-types ）。

値と一緒に注記を返す（どちらも在ることが在る）関数には使わない。NamedTuple でなく dataclass にするのは、組として 2 つに分けて受ける
書き方（`値, 訳 = …`）を通さないため。
"""

from __future__ import annotations

import dataclasses

__all__ = ["CommandMissing", "Refused"]


@dataclasses.dataclass(frozen=True)
class Refused:
    """値を返せない訳（why。人に見せる字）。"""

    why: str


class CommandMissing(FileNotFoundError):
    """外のコマンドが PATH に無い（cmdrun.run が上げる）。str() は、どのコマンドが無いかと直し方の 1 行で、入口がそのまま人に見せる。

    FileNotFoundError の一種なので、コマンドが無くても続ける所の `except OSError` はそのまま受ける。"""
