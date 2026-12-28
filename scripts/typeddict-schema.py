#!/usr/bin/env python3
"""Python の型（TypedDict など）の JSON Schema を標準出力に出す: `typeddict-schema.py <モジュールの在るフォルダ> <モジュール> <型の名前>`。

ページの JS が読む JSON の形を、Python の型の 1 か所だけに書くための段で、scripts/js-types.sh が呼ぶ（続きの TypeScript への変換も、訳もそこに在る）。
変換は pydantic（https://docs.pydantic.dev/latest/api/type_adapter/ ）がする。読む型のモジュールは、型の部品をどれも実行時に読める形にしておく
（TYPE_CHECKING の下の import は、ここでは読まれない）。
"""

from __future__ import annotations

import importlib
import json
import sys
from typing import Any

from pydantic import TypeAdapter


def without_field_titles(schema: dict[str, Any]) -> dict[str, Any]:
    """pydantic が鍵ごとに付ける title（鍵の名の言い換え）を外す。在ると、鍵 1 つごとに別の名前の型ができる。"""
    for shape in (schema, *schema.get("$defs", {}).values()):
        for field in shape.get("properties", {}).values():
            field.pop("title", None)
    return schema


def main(folder: str, module: str, name: str) -> None:
    sys.path.insert(0, folder)
    shape = getattr(importlib.import_module(module), name)
    print(json.dumps(without_field_titles(TypeAdapter(shape).json_schema())))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main(*sys.argv[1:])
