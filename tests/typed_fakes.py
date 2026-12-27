"""試験の部品: 本体の関数を偽物に差し替える口。偽物が本体の関数の型を満たすことを、型の検査に見せる。

標準の mock.patch.object は差し替える名前を字で受けるので、本体の引数が変わって偽物が古いままになっても、型の検査は何も言わない。
swap(モジュール, 本体の関数) は本体の関数の型を覚え、続けて渡す偽物をその型と比べる:

    with swap(ghcli, ghcli.gh)(fake_gh):
        ...
"""
from __future__ import annotations

import contextlib
import unittest
from collections.abc import Callable, Iterator
from types import ModuleType
from typing import Any, NoReturn, overload, TYPE_CHECKING, TypeVar
from unittest import mock

if TYPE_CHECKING:
    from functools import _lru_cache_wrapper

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., Any])
With = contextlib.AbstractContextManager[None]


# functools.lru_cache を付けた関数は、型の検査に引数の型が残らない（typeshed の _lru_cache_wrapper）ので、返す値だけを比べる
@overload
def swap(place: ModuleType, real: _lru_cache_wrapper[T]) -> Callable[[Callable[..., T]], With]: ...
@overload
def swap(place: ModuleType, real: F) -> Callable[[F], With]: ...
def swap(place: ModuleType, real: Callable[..., Any]) -> Callable[[Callable[..., Any]], With]:
    """place の中の関数 real を、with の間だけ、渡した偽物に替える。real は place から引いた物を渡す。
    差し替えている間に同じ関数をもう 1 度は差し替えられない（place に在るのは偽物で、本体の名前を引けない）。途中で答えを替えるなら、偽物の側で替える。"""
    name = real.__name__
    if getattr(place, name, None) is not real:
        raise ValueError(f"{place.__name__} の {name} は、渡した関数でない（{real.__module__} の物）")

    @contextlib.contextmanager
    def with_fake(fake: Callable[..., Any]) -> Iterator[None]:
        with mock.patch.object(place, name, fake):
            yield
    return with_fake


def keep(test: unittest.TestCase, fake: With) -> None:
    """差し替えを、その試験が終わるまで続ける（unittest の enterContext は Python 3.11 からで、型の検査の 3.10 に無い）。"""
    fake.__enter__()
    test.addCleanup(fake.__exit__, None, None, None)


def refuse(what: str) -> NoReturn:
    """呼ばれてはいけない偽物の中身。"""
    raise AssertionError(f"{what} を呼んだ")
