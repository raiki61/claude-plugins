"""名前にハイフンの在る台本（ci-watch.py・coldread-gate.py など、import 文で読めない物）を、パスからモジュールとして読む部品。

手順は Python の文書のもの（https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly ）。返すのは ModuleType で、
中の名前の型は型の検査に見えない。型を見せたい部品（gates/hooks/ の coldread_*.py など、import 文で読める物）は、入口を読んだ後に
その名前で import する（入口が置き場を sys.path に足すので、同じモジュールが返る）。"""
from __future__ import annotations

import importlib.util
import os
import sys
import types


def load(path: str | os.PathLike[str], name: str) -> types.ModuleType:
    """path の Python のファイルを、name のモジュールとして読む。同じ name で前に読んだ物は置き換える。"""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("Python のファイルとして読めない: %s" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module   # dataclass は、定義するモジュールを sys.modules から引く
    spec.loader.exec_module(module)
    return module
