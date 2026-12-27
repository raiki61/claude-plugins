"""coldread-gate.py の部品: 入口を import で読んだとき(試験)に、部品の名前を全部、入口の名前として引けるようにする窓口。
フックが起動したときは読まない(要る部品だけを coldread_run が読む)。"""
from __future__ import annotations

import glob
import importlib
import os
import sys
import types
from typing import Any

_ABSENT = object()


def _part_names() -> list[str]:
    """隣の coldread_*.py のうち、この窓口のほかの全部。"""
    here = os.path.dirname(os.path.abspath(__file__))
    names = [os.path.basename(path)[:-len(".py")] for path in sorted(glob.glob(os.path.join(glob.escape(here), "coldread_*.py")))]
    return [name for name in names if name != __name__]


class _Entry(types.ModuleType):
    """入口の名前を差し替える(試験の g.X = … や mock.patch.object(g, "X"))と、同じ物を持つ部品の名前も替える。
    1 本のファイルだった頃は名前の置き場が 1 つで、差し替えがどの関数にも効いた。分けた後も同じ効き方にする。"""
    _parts: tuple[types.ModuleType, ...]

    def __setattr__(self, name: str, value: object) -> None:
        old = vars(self).get(name, _ABSENT)
        super().__setattr__(name, value)
        if old is not _ABSENT:
            for part in self._parts:
                if vars(part).get(name, _ABSENT) is old:
                    setattr(part, name, value)

    def __delattr__(self, name: str) -> None:
        old = vars(self).get(name, _ABSENT)
        super().__delattr__(name)
        if old is not _ABSENT:
            for part in self._parts:
                if vars(part).get(name, _ABSENT) is old:
                    delattr(part, name)


def open_names(names: dict[str, Any]) -> None:
    """名前の置き場 names(入口の globals())に、部品の名前を全部写し、入口のモジュールを _Entry にする。

    部品は、呼ばれるたびに読み直す。1 つのプロセスで入口を 2 度読む(試験が別の置き場の写しを読むなど)と、前に読んだ
    部品(別の置き場の物や、値を差し替えた物)を使い回してしまうため。1 本のファイルだった頃と同じく、読み込みごとに別の中身にする。"""
    part_names = _part_names()
    for name in part_names:
        sys.modules.pop(name, None)
    parts = tuple(importlib.import_module(name) for name in part_names)
    for part in parts:
        for key, value in vars(part).items():
            if not key.startswith("__"):
                names.setdefault(key, value)
    names["_parts"] = parts
    entry = _module_of(names)
    if entry is not None:
        entry.__class__ = _Entry


def _module_of(names: dict[str, Any]) -> types.ModuleType | None:
    """名前の置き場が names であるモジュールの物を探す。import で読んだときは sys.modules に在る。importlib の
    module_from_spec で読んだとき(試験)は sys.modules に入らないので、読み込みの途中の呼び出し元(exec_module)の
    ローカルから、名前の置き場がこの names である物を探す。見つからなければ None(差し替えは入口の名前にだけ効く)。"""
    mod = sys.modules.get(names["__name__"])
    if mod is not None and vars(mod) is names:
        return mod
    frame: types.FrameType | None = sys._getframe(1)
    while frame is not None:
        for value in list(frame.f_locals.values()):
            if isinstance(value, types.ModuleType) and vars(value) is names:
                return value
        frame = frame.f_back
    return None
