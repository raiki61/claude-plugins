"""test_deliver*.py が分けて使う、結果報告の試験の部品（部署の行・会社の行・良い要約の例）。試験は持たない。"""

from __future__ import annotations

import typing

from .typed import company, department  # noqa: F401  company は test_deliver*.py がここから取る

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from argparse import Namespace
    from asktypes import StartDept
    from companytypes import Department, DeptPane
    from rounds import Round


def dept_row(name: str | None = None, role: str | None = None, lifecycle: str | None = None, session: str | None = None,
             panes: Iterable[DeptPane] = (), branch: str | None = "b", path: str = "/x") -> Department:
    return department(path, branch, attrs={"name": name, "role": role, "lifecycle": lifecycle, "session": session}, panes=panes)


def duty_shape(duty: str, role: str, lifetime: str) -> str:
    """受け持ち 1 つと、それを受ける always の役 1 つを書いた会社の形。"""
    return (f'[[roles]]\nname = "{role}"\nlifetime = "always"\n'
            f'[[skills]]\nname = "{duty}"\nrole = "{role}"\nlifetime = "{lifetime}"\n')


def recording_task(seen: list[tuple[str | None, str | None, str | None]],
                   start: Callable[[Namespace, Mapping[str, str | None] | None], int] = lambda ns, extra_attrs: 1) -> StartDept:
    """askflow.ask などに渡す、部署の立て方の偽物。頼まれた (部署の名前, ブランチ, 役) を seen に足し、start が返す値（1 は立たなかった）で終わる。"""
    def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None,
             refreshed: bool = False) -> int:
        ns = rnd.a
        seen.append((ns.task, ns.branch, ns.role))
        return start(ns, extra_attrs)
    return task


GOOD = """+++
open = []
+++
## 結論
直した。
試験は緑。

## 決め手
「要約なしで終われない」 https://example.com/spec
"""
ONE_OPEN = '+++\n[[open]]\nquestion = "測り直す"\n+++'   # GOOD の頭書きを替える未解決の質問 1 件（担当者無し）
